"""Local ffmpeg-backed video frames for the Studio's direct panel path."""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from pathlib import Path
from typing import BinaryIO, Callable

MAX_VIDEO_FPS = 30
FRAME_INTERVAL_SECONDS = 1 / MAX_VIDEO_FPS

FFMPEG_ENV_VAR = "STUDIO_FFMPEG"
FFMPEG_FALLBACK_PATHS = (
    "/opt/homebrew/bin/ffmpeg",
    "/usr/local/bin/ffmpeg",
    "/opt/local/bin/ffmpeg",
    "/usr/bin/ffmpeg",
)


class VideoError(RuntimeError):
    def __init__(self, message: str, *, kind: str = "decoder") -> None:
        super().__init__(message)
        self.kind = kind


class VideoStartupTimeout(VideoError):
    def __init__(self) -> None:
        super().__init__("The clip took too long to produce a frame. Choose another clip and try again.", kind="startup_timeout")


def pacing_delay(elapsed_seconds: float, fps: int = MAX_VIDEO_FPS) -> float:
    """Return the remaining wall-clock time for one output frame slot."""
    if fps < 1 or fps > MAX_VIDEO_FPS:
        raise VideoError(f"fps must be between 1 and {MAX_VIDEO_FPS}")
    return max(0.0, (1 / fps) - elapsed_seconds)


def find_ffmpeg() -> str:
    """Resolve an ffmpeg executable without depending on the launch PATH.

    The canonical Studio runs under launchd, whose default
    ``/usr/bin:/bin:/usr/sbin:/sbin`` never contains Homebrew's directory, so
    ``shutil.which`` alone reports a missing executable that is in fact
    installed.  ``STUDIO_FFMPEG`` overrides discovery for a non-standard
    install; otherwise PATH is tried first and the known local install
    directories second.
    """
    override = os.environ.get(FFMPEG_ENV_VAR, "").strip()
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
        raise VideoError(
            f"FFmpeg is unavailable because {FFMPEG_ENV_VAR} does not point to an executable. "
            "Correct it and recheck.",
            kind="decoder_unavailable",
        )
    found = shutil.which("ffmpeg")
    if found:
        return found
    for path in FFMPEG_FALLBACK_PATHS:
        candidate = Path(path)
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    raise VideoError(
        f"FFmpeg is unavailable. Install FFmpeg or set {FFMPEG_ENV_VAR}, then recheck.",
        kind="decoder_unavailable",
    )


def decoder_readiness() -> dict[str, str | bool]:
    """Return a browser-safe readiness result using playback's resolver."""
    try:
        find_ffmpeg()
    except VideoError as exc:
        return {"ready": False, "message": str(exc)}
    return {"ready": True, "message": "FFmpeg is ready."}


def ffmpeg_command(
    source: Path,
    width: int,
    height: int,
    fps: int = MAX_VIDEO_FPS,
    executable: str = "ffmpeg",
) -> list[str]:
    """Return the bounded-rate, full-canvas JPEG stream command.

    JPEG is the panel's already-proven image payload and can also be displayed
    directly by the browser preview.  ``-stream_loop -1`` makes a local clip
    loop without introducing a panel-side playback assumption.
    """
    if fps < 1 or fps > MAX_VIDEO_FPS:
        raise VideoError(f"fps must be between 1 and {MAX_VIDEO_FPS}")
    return [
        executable, "-nostdin", "-v", "error", "-stream_loop", "-1",
        "-i", str(source),
        "-vf", (
            f"fps={fps},scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2"
        ),
        "-an", "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "3", "pipe:1",
    ]


class VideoFrameStream:
    """A cancellable stream of complete JPEG frames from one local video file."""

    def __init__(
        self,
        source: str | Path,
        width: int,
        height: int,
        *,
        fps: int = MAX_VIDEO_FPS,
        popen_factory: Callable[..., subprocess.Popen] = subprocess.Popen,
    ) -> None:
        self.source = _local_path(source)
        if not self.source.is_file():
            raise VideoError(f"video file not found: {self.source}")
        self.executable = find_ffmpeg()
        self.command = ffmpeg_command(self.source, width, height, fps, self.executable)
        try:
            self.process = popen_factory(
                self.command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
            )
        except OSError as exc:
            raise VideoError(
                "FFmpeg could not start. Check its installation or STUDIO_FFMPEG setting.",
                kind="decoder_start",
            ) from exc
        if self.process.stdout is None:
            raise VideoError("FFmpeg did not provide a frame stream.", kind="decoder_start")
        self._stream: BinaryIO = self.process.stdout

    def next_frame(self) -> bytes:
        """Block until one complete JPEG image is available or playback fails."""
        frame = _read_jpeg(self._stream)
        if frame is not None:
            return frame
        raise VideoError("No readable video stream was found in this clip.", kind="unreadable_clip")

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)


async def read_first_frame(stream: object, timeout_seconds: float = 10.0) -> bytes:
    """Read the first frame with a hard startup bound, closing on timeout.

    `stream` intentionally follows the existing FakeVideo factory contract:
    it only needs `next_frame()` and `close()`.
    """
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    try:
        frame = await asyncio.wait_for(
            asyncio.to_thread(stream.next_frame), timeout=timeout_seconds
        )
    except asyncio.TimeoutError as exc:
        stream.close()
        raise VideoStartupTimeout() from exc
    except asyncio.CancelledError:
        stream.close()
        raise
    if not isinstance(frame, bytes) or not frame.startswith(b"\xff\xd8") or not frame.endswith(b"\xff\xd9"):
        raise VideoError("No readable video stream was found in this clip.", kind="unreadable_clip")
    return frame


def _read_jpeg(stream: BinaryIO) -> bytes | None:
    """Read one JPEG from an MJPEG pipe, tolerating leading pipe noise."""
    data = bytearray()
    previous: int | None = None
    started = False
    while True:
        byte = stream.read(1)
        if not byte:
            return None
        value = byte[0]
        if not started:
            if previous == 0xFF and value == 0xD8:
                data.extend((previous, value))
                started = True
                previous = None
            else:
                previous = value
            continue
        data.append(value)
        if len(data) >= 2 and data[-2:] == b"\xff\xd9":
            return bytes(data)


def _local_path(source: str | Path) -> Path:
    """Accept the quoted form users commonly paste from a shell command."""
    value = str(source).strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        value = value[1:-1]
    return Path(value).expanduser().resolve()

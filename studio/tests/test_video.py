import io
from pathlib import Path
from unittest.mock import patch

import pytest

from studio.video import (
    FFMPEG_ENV_VAR,
    MAX_VIDEO_FPS,
    VideoError,
    VideoFrameStream,
    _read_jpeg,
    ffmpeg_command,
    find_ffmpeg,
    pacing_delay,
)


def _no_env(monkeypatch):
    monkeypatch.delenv(FFMPEG_ENV_VAR, raising=False)


def test_find_ffmpeg_prefers_path_when_the_launch_environment_has_it(monkeypatch):
    _no_env(monkeypatch)
    with patch("studio.video.shutil.which", return_value="/somewhere/bin/ffmpeg"):
        assert find_ffmpeg() == "/somewhere/bin/ffmpeg"


def test_find_ffmpeg_falls_back_to_a_known_install_when_path_lacks_it(monkeypatch, tmp_path):
    _no_env(monkeypatch)
    installed = tmp_path / "ffmpeg"
    installed.write_text("#!/bin/sh\n")
    installed.chmod(0o755)

    with patch("studio.video.shutil.which", return_value=None), \
         patch("studio.video.FFMPEG_FALLBACK_PATHS", (str(installed),)):
        assert find_ffmpeg() == str(installed)


def test_find_ffmpeg_reports_a_precise_error_when_genuinely_missing(monkeypatch, tmp_path):
    _no_env(monkeypatch)
    with patch("studio.video.shutil.which", return_value=None), \
         patch("studio.video.FFMPEG_FALLBACK_PATHS", (str(tmp_path / "absent"),)):
        with pytest.raises(VideoError, match="ffmpeg was not found on PATH or at"):
            find_ffmpeg()


def test_find_ffmpeg_honours_an_explicit_override(monkeypatch, tmp_path):
    installed = tmp_path / "custom-ffmpeg"
    installed.write_text("#!/bin/sh\n")
    installed.chmod(0o755)
    monkeypatch.setenv(FFMPEG_ENV_VAR, str(installed))

    with patch("studio.video.shutil.which", return_value=None):
        assert find_ffmpeg() == str(installed)

    monkeypatch.setenv(FFMPEG_ENV_VAR, str(tmp_path / "absent"))
    with pytest.raises(VideoError, match="not an executable file"):
        find_ffmpeg()


def test_video_frame_stream_runs_the_discovered_executable(monkeypatch, tmp_path):
    _no_env(monkeypatch)
    source = tmp_path / "clip.mp4"
    source.touch()
    recorded = {}

    class FakeProcess:
        stdout = io.BytesIO(b"\xff\xd8frame\xff\xd9")
        stderr = io.BytesIO()
        def poll(self): return 0

    def fake_popen(command, **kwargs):
        recorded["command"] = command
        return FakeProcess()

    with patch("studio.video.shutil.which", return_value=None), \
         patch("studio.video.FFMPEG_FALLBACK_PATHS", ("/opt/homebrew/bin/ffmpeg",)), \
         patch("studio.video.os.access", return_value=True), \
         patch("studio.video.Path.is_file", return_value=True):
        stream = VideoFrameStream(source, 1280, 480, popen_factory=fake_popen)

    assert stream.executable == "/opt/homebrew/bin/ffmpeg"
    assert recorded["command"][0] == "/opt/homebrew/bin/ffmpeg"


def test_ffmpeg_command_caps_the_stream_at_configured_rate(tmp_path):
    command = ffmpeg_command(tmp_path / "clip.mp4", 1280, 480)

    assert "-stream_loop" in command
    assert "-1" in command
    assert f"fps={MAX_VIDEO_FPS}" in command[command.index("-vf") + 1]
    assert command[-1] == "pipe:1"


def test_ffmpeg_command_accepts_configured_rate_and_rejects_above_cap(tmp_path):
    command = ffmpeg_command(tmp_path / "clip.mp4", 1280, 480, MAX_VIDEO_FPS)
    assert f"fps={MAX_VIDEO_FPS}" in command[command.index("-vf") + 1]
    with pytest.raises(VideoError, match=f"between 1 and {MAX_VIDEO_FPS}"):
        ffmpeg_command(tmp_path / "clip.mp4", 1280, 480, MAX_VIDEO_FPS + 1)


def test_pacing_delay_keeps_a_fast_local_decoder_at_configured_rate():
    assert pacing_delay(0.0) == pytest.approx(1 / MAX_VIDEO_FPS)
    assert pacing_delay(0.02) == pytest.approx((1 / MAX_VIDEO_FPS) - 0.02)
    assert pacing_delay(0.04) == 0


def test_read_jpeg_returns_one_frame_and_leaves_the_next_frame():
    first = b"noise\xff\xd8first\xff\xd9"
    second = b"\xff\xd8second\xff\xd9"
    stream = io.BytesIO(first + second)

    assert _read_jpeg(stream) == b"\xff\xd8first\xff\xd9"
    assert _read_jpeg(stream) == second


def test_video_frame_stream_validates_local_file_before_starting_ffmpeg(tmp_path):
    with pytest.raises(VideoError, match="video file not found"):
        VideoFrameStream(tmp_path / "missing.mp4", 1280, 480)


def test_video_frame_stream_reads_jpeg_from_ffmpeg(tmp_path):
    source = tmp_path / "clip.mp4"
    source.touch()

    class FakeProcess:
        def __init__(self):
            self.stdout = io.BytesIO(b"\xff\xd8frame\xff\xd9")
            self.stderr = io.BytesIO()
        def poll(self): return 0

    with patch("studio.video.shutil.which", return_value="/opt/homebrew/bin/ffmpeg"):
        stream = VideoFrameStream(source, 1280, 480, popen_factory=lambda *args, **kwargs: FakeProcess())

    assert stream.next_frame() == b"\xff\xd8frame\xff\xd9"


def test_video_frame_stream_accepts_a_pasted_shell_quoted_path(tmp_path):
    source = tmp_path / "clip with spaces.mov"
    source.touch()

    class FakeProcess:
        stdout = io.BytesIO(b"\xff\xd8frame\xff\xd9")
        stderr = io.BytesIO()
        def poll(self): return 0

    with patch("studio.video.shutil.which", return_value="/opt/homebrew/bin/ffmpeg"):
        stream = VideoFrameStream(f"'{source}'", 1280, 480, popen_factory=lambda *args, **kwargs: FakeProcess())

    assert stream.source == source.resolve()

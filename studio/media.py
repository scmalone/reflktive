"""Loopback-only staging for the one video file selected in the browser picker.

The Studio deliberately does not keep a media library.  Exactly one staged file
exists at a time, it lives in a private per-run temporary directory, its
absolute path is never sent to the browser, and it is removed on Stop, on a
playback error, and when the last client disconnects.
"""
from __future__ import annotations

import shutil
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Optional

MAX_STAGED_BYTES = 2 * 1024 * 1024 * 1024
COPY_CHUNK_BYTES = 1024 * 1024


class MediaStagingError(RuntimeError):
    pass


@dataclass(frozen=True)
class StagedMedia:
    """One staged clip. `filename` is the display name; `path` stays server-side."""

    media_id: str
    filename: str
    path: Path


class MediaStaging:
    """Holds at most one staged video for the active playback session."""

    def __init__(self, root: Optional[Path] = None) -> None:
        self._root = root
        self._current: Optional[StagedMedia] = None

    @property
    def current(self) -> Optional[StagedMedia]:
        return self._current

    def stage(self, filename: str, source: BinaryIO) -> StagedMedia:
        """Copy `source` into private storage, replacing any previous clip."""
        display = _display_name(filename)
        self.clear()
        media_id = uuid.uuid4().hex
        target = self._ensure_root() / f"{media_id}{Path(display).suffix.lower()}"
        written = 0
        try:
            with target.open("wb") as handle:
                while True:
                    chunk = source.read(COPY_CHUNK_BYTES)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > MAX_STAGED_BYTES:
                        raise MediaStagingError(
                            f"the selected file is larger than the {MAX_STAGED_BYTES // (1024 ** 3)} GiB staging limit"
                        )
                    handle.write(chunk)
            if written == 0:
                raise MediaStagingError("the selected file is empty")
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        self._current = StagedMedia(media_id, display, target)
        return self._current

    def resolve(self, media_id: str) -> StagedMedia:
        """Return the staged clip for `media_id`, or explain that it is gone."""
        current = self._current
        if current is None or not isinstance(media_id, str) or media_id != current.media_id:
            raise MediaStagingError("that video is no longer staged; choose the file again")
        return current

    def clear(self) -> None:
        """Delete the staged clip. Safe to call when nothing is staged."""
        if self._current is not None:
            self._current.path.unlink(missing_ok=True)
            self._current = None

    def _ensure_root(self) -> Path:
        if self._root is None:
            self._root = Path(tempfile.mkdtemp(prefix="studio-video-"))
        self._root.mkdir(parents=True, exist_ok=True)
        return self._root


def _display_name(filename: str) -> str:
    """Reduce a browser-supplied name to a bare filename, never a path."""
    raw = str(filename or "").strip().replace("\\", "/")
    name = Path(raw).name
    if not name or name in {".", ".."}:
        raise MediaStagingError("a video file must be selected")
    return name

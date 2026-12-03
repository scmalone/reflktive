"""Stable local runtime paths and exclusive panel ownership."""
from __future__ import annotations

import fcntl
import os
from pathlib import Path


def data_dir() -> Path:
    override = os.environ.get("THERMALRIGHT_DISPLAY_DATA_DIR")
    return Path(override) if override else Path.home() / "Library/Application Support/Thermalright Display"


PANEL_DRIVERS = ("native",)


def panel_driver() -> str:
    """The native helper is the only supported panel runtime."""
    value = os.environ.get("THERMALRIGHT_PANEL_DRIVER", "native")
    if value == "trcc":
        raise ValueError("TRCC runtime is retired; unset THERMALRIGHT_PANEL_DRIVER or use native")
    if value not in PANEL_DRIVERS:
        raise ValueError(f"THERMALRIGHT_PANEL_DRIVER must be one of {PANEL_DRIVERS}, got {value!r}")
    return value


def scene_path() -> Path:
    return data_dir() / "scene.json"


class DeviceLock:
    def __init__(self, device: str):
        self.device = device
        safe = device.replace(":", "-")
        self.path = data_dir() / "locks" / f"{safe}.lock"
        self._file = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self.path.open("a+")
        try:
            fcntl.flock(self._file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self._file.close()
            self._file = None
            raise RuntimeError(f"panel {self.device} is already owned by another sender") from exc
        self._file.seek(0)
        self._file.truncate()
        self._file.write(f"pid={os.getpid()}\n")
        self._file.flush()

    def close(self) -> None:
        if self._file is not None:
            fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)
            self._file.close()
            self._file = None

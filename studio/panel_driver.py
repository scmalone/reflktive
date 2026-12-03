# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) TRCC Linux Contributors
# Copyright (c) 2026 Scott Malone
#
# Adapted from TRCC Linux v9.9.10 (https://github.com/Lexonight1/thermalright-trcc-linux),
# GPL-3.0-or-later: src/trcc/adapters/device/hid_lcd.py (Type 2 handshake and
# frame), src/trcc/adapters/device/_base.py (handshake retry) and
# src/trcc/adapters/device/transport.py (HidApiTransport, cython binding).
# Modified by Scott Malone, 2026-09-24: reduced to the one panel this project
# drives (0416:5302, PM 128), no Type 3, streaming-firmware path, keepalive,
# reconnect policy or rendering. This file is GPL-licensed, not MIT like
# the rest of the repository. See README.md, License.
"""Minimal HID driver for the Thermalright Trofeo Vision panel (0416:5302).

The wire, as TRCC speaks it to this panel:

- Handshake: a 512-byte report, magic ``DA DB DC DD``, command 1 at byte 12.
  The panel answers 512 bytes with the magic, 1 at byte 12, SUB at byte 4 and
  PM at byte 5. PM 128 is this panel: 1280x480, JPEG frames.
- Frame: a 20-byte header (magic, command 2, 0, width, height, 2, JPEG
  length) and the JPEG, zero-padded to a multiple of 512, written as
  512-byte reports. hidapi needs report ID 0 prefixed to every write.
"""
from __future__ import annotations

import struct
import time
from typing import Any, Callable, Optional

MAGIC = b"\xda\xdb\xdc\xdd"
REPORT_SIZE = 512
HANDSHAKE_ATTEMPTS = 3
HANDSHAKE_TIMEOUT_MS = 5000
_PRE_INIT_S = 0.050
_POST_INIT_S = 0.200
_RETRY_DELAY_S = 0.5
_POST_FRAME_S = 0.001

# PM byte -> native resolution, for the panels this driver has been proven on.
RESOLUTIONS = {128: (1280, 480)}


class PanelDriverError(RuntimeError):
    """The panel could not be reached, identified, or written."""


def init_packet() -> bytes:
    header = MAGIC + bytes(8) + b"\x01\x00\x00\x00" + bytes(4)
    return header.ljust(REPORT_SIZE, b"\x00")


def parse_handshake(resp: bytes) -> tuple[int, int, tuple[int, int]]:
    """Return ``(pm, sub, resolution)`` from the panel's handshake reply."""
    if len(resp) < 20 or resp[:4] != MAGIC or resp[12] != 0x01:
        raise PanelDriverError(f"invalid handshake reply ({len(resp)} bytes: {resp[:16].hex()})")
    pm, sub = resp[5], resp[4]
    if pm not in RESOLUTIONS:
        raise PanelDriverError(f"unsupported panel PM={pm} SUB={sub}")
    return pm, sub, RESOLUTIONS[pm]


def frame_packet(jpeg: bytes, width: int, height: int) -> bytes:
    if jpeg[:2] != b"\xff\xd8":
        raise PanelDriverError("frame is not a JPEG")
    header = MAGIC + b"\x02\x00\x00\x00" + struct.pack("<HH", width, height)
    header += b"\x02\x00\x00\x00" + struct.pack("<I", len(jpeg))
    raw = header + jpeg
    padded = (len(raw) + REPORT_SIZE - 1) // REPORT_SIZE * REPORT_SIZE
    return raw.ljust(padded, b"\x00")


def chunks(packet: bytes) -> list[bytes]:
    return [packet[offset:offset + REPORT_SIZE] for offset in range(0, len(packet), REPORT_SIZE)]


def _default_device() -> Any:
    import hid  # cython-hidapi (PyPI "hidapi"), used under its BSD license

    return hid.device()


def _default_enumerate(vid: int, pid: int) -> list[dict]:
    import hid

    return hid.enumerate(vid, pid)


class PanelDriver:
    """One open HID connection to the panel."""

    def __init__(
        self,
        vid: int,
        pid: int,
        *,
        device_factory: Callable[[], Any] = _default_device,
        enumerate: Callable[[int, int], list[dict]] = _default_enumerate,
    ):
        self.vid = vid
        self.pid = pid
        self._device_factory = device_factory
        self._enumerate = enumerate
        self._device: Optional[Any] = None
        self.resolution: Optional[tuple[int, int]] = None
        self.release_number: Optional[int] = None

    def connect(self) -> tuple[int, int]:
        infos = self._enumerate(self.vid, self.pid)
        self.release_number = infos[0].get("release_number") if infos else None
        device = self._device_factory()
        try:
            device.open(self.vid, self.pid, None)
        except OSError as exc:
            raise PanelDriverError(f"cannot open HID device {self.vid:04x}:{self.pid:04x}: {exc}") from exc
        device.set_nonblocking(0)
        self._device = device
        last_error: Optional[Exception] = None
        for attempt in range(HANDSHAKE_ATTEMPTS):
            try:
                time.sleep(_PRE_INIT_S)
                self._write(init_packet())
                time.sleep(_POST_INIT_S)
                reply = bytes(device.read(REPORT_SIZE, HANDSHAKE_TIMEOUT_MS) or b"")
                _, _, self.resolution = parse_handshake(reply)
                return self.resolution
            except Exception as exc:
                last_error = exc
                if attempt < HANDSHAKE_ATTEMPTS - 1:
                    time.sleep(_RETRY_DELAY_S)
        raise PanelDriverError(f"handshake failed after {HANDSHAKE_ATTEMPTS} attempts: {last_error}")

    def send(self, jpeg: bytes) -> None:
        if self._device is None or self.resolution is None:
            raise PanelDriverError("panel not connected")
        packet = frame_packet(jpeg, *self.resolution)
        for index, chunk in enumerate(chunks(packet)):
            if self._write(chunk) < len(chunk):
                raise PanelDriverError(f"short write at chunk {index}")
        time.sleep(_POST_FRAME_S)

    def close(self) -> None:
        if self._device is not None:
            try:
                self._device.close()
            finally:
                self._device = None
                self.resolution = None

    def _write(self, report: bytes) -> int:
        written = self._device.write(b"\x00" + report)
        if written < 0:
            raise PanelDriverError("HID write failed")
        return written

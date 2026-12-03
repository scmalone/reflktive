#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Scott Malone
# Uses studio/panel_driver.py (adapted from TRCC Linux, GPL-3.0-or-later),
# so this file is GPL-licensed, not MIT like the rest of the repository.
# See README.md, License.
"""Native panel helper: a resolution announcement and acknowledged frame paths, without TRCC imports.

Holds one HID connection, prints ``RESOLUTION <w> <h>``, then sends one JPEG
frame per stdin line (a file path), answering ``OK`` or ``ERROR`` and deleting
each file. A failed send exits so ``FrameSender`` can start a fresh helper.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Launched by absolute path from FrameSender; make the project root importable.
PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from studio import panel_driver
from studio.panel_driver import PanelDriver
from studio.runtime import DeviceLock


def main() -> None:
    if len(sys.argv) != 2:
        print("usage: native_panel_sender.py <device-key>", file=sys.stderr)
        sys.exit(2)
    device = sys.argv[1]
    vid, pid = (int(part, 16) for part in device.split(":"))

    lock = DeviceLock(device)
    lock.acquire()
    driver = PanelDriver(vid, pid)
    try:
        width, height = driver.connect()
        release = driver.release_number
        print(
            f"native panel driver: {device} release_number="
            f"{'unknown' if release is None else f'0x{release:04x}'}",
            file=sys.stderr,
            flush=True,
        )
        print(f"RESOLUTION {width} {height}", flush=True)
        for line in sys.stdin:
            path = Path(line.strip())
            if not line.strip():
                continue
            try:
                jpeg = path.read_bytes()
                driver.send(jpeg)
            except Exception as exc:
                print(f"ERROR {exc}", flush=True)
                raise
            finally:
                path.unlink(missing_ok=True)
            print(f"OK sent {len(jpeg)} bytes", flush=True)
    finally:
        driver.close()
        lock.close()


if __name__ == "__main__":
    main()

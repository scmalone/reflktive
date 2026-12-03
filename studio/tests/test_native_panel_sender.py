# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Scott Malone
# Tests studio/native_panel_sender.py, which uses the GPL-licensed
# studio/panel_driver.py. See README.md, License.
from __future__ import annotations

import io
from types import SimpleNamespace

import pytest

from studio import native_panel_sender
from studio.panel_driver import PanelDriverError

JPEG = b"\xff\xd8jpeg\xff\xd9"


class FakeDriver:
    def __init__(self, fail_on=None):
        self.sent: list[bytes] = []
        self.closed = False
        self.fail_on = fail_on
        self.release_number = 0x0407

    def connect(self):
        return (1280, 480)

    def send(self, jpeg):
        if jpeg == self.fail_on:
            raise PanelDriverError("short write at chunk 3")
        self.sent.append(jpeg)

    def close(self):
        self.closed = True


def run_main(monkeypatch, capsys, driver, lines):
    events = []
    monkeypatch.setattr(native_panel_sender, "DeviceLock", lambda device: SimpleNamespace(
        acquire=lambda: events.append("lock"), close=lambda: events.append("unlock")))
    monkeypatch.setattr(native_panel_sender, "PanelDriver", lambda vid, pid: driver)
    monkeypatch.setattr(native_panel_sender.sys, "argv", ["native_panel_sender.py", "0416:5302"])
    monkeypatch.setattr(native_panel_sender.sys, "stdin", io.StringIO("".join(lines)))
    error = None
    try:
        native_panel_sender.main()
    except Exception as exc:  # the helper re-raises after reporting ERROR
        error = exc
    return capsys.readouterr().out.splitlines(), events, error


def test_prints_resolution_then_ok_per_frame_and_deletes_each_file(tmp_path, monkeypatch, capsys):
    frames = []
    for index in range(2):
        path = tmp_path / f"frame{index}.png"
        path.write_bytes(JPEG + bytes([index]))
        frames.append(path)
    driver = FakeDriver()

    out, events, error = run_main(monkeypatch, capsys, driver, [f"{p}\n" for p in frames])

    assert error is None
    assert out[0] == "RESOLUTION 1280 480"
    assert [line.split()[0] for line in out[1:]] == ["OK", "OK"]
    assert driver.sent == [JPEG + b"\x00", JPEG + b"\x01"]
    assert not any(p.exists() for p in frames)
    assert events == ["lock", "unlock"]
    assert driver.closed


def test_a_failed_send_reports_error_deletes_the_file_and_exits(tmp_path, monkeypatch, capsys):
    frame = tmp_path / "frame.png"
    frame.write_bytes(JPEG)
    driver = FakeDriver(fail_on=JPEG)

    out, events, error = run_main(monkeypatch, capsys, driver, [f"{frame}\n", f"{frame}\n"])

    assert isinstance(error, PanelDriverError)
    assert out == ["RESOLUTION 1280 480", "ERROR short write at chunk 3"]
    assert not frame.exists()
    assert events == ["lock", "unlock"]
    assert driver.closed


def test_blank_lines_are_ignored(tmp_path, monkeypatch, capsys):
    frame = tmp_path / "frame.png"
    frame.write_bytes(JPEG)
    driver = FakeDriver()

    out, _, error = run_main(monkeypatch, capsys, driver, ["\n", f"{frame}\n", "  \n"])

    assert error is None
    assert len(driver.sent) == 1
    assert out[1].startswith("OK ")


def test_usage_without_a_device_key(monkeypatch):
    monkeypatch.setattr(native_panel_sender.sys, "argv", ["native_panel_sender.py"])
    with pytest.raises(SystemExit) as exc:
        native_panel_sender.main()
    assert exc.value.code == 2


def test_the_helper_never_imports_trcc():
    source = (native_panel_sender.__file__)
    text = open(source).read() + open(native_panel_sender.panel_driver.__file__).read()
    assert "import trcc" not in text
    assert "from trcc" not in text

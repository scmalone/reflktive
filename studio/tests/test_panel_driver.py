# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) TRCC Linux Contributors
# Copyright (c) 2026 Scott Malone
# Tests the driver adapted from TRCC Linux v9.9.10 without importing TRCC.
# See studio/panel_driver.py and README.md, License.
from __future__ import annotations

import struct

import pytest

from studio import panel_driver
from studio.panel_driver import (
    PanelDriver,
    PanelDriverError,
    chunks,
    frame_packet,
    init_packet,
    parse_handshake,
)

JPEG = b"\xff\xd8" + bytes(range(256)) * 3 + b"\xff\xd9"


def handshake_reply(pm: int = 128, sub: int = 1) -> bytes:
    resp = bytearray(512)
    resp[0:4] = b"\xda\xdb\xdc\xdd"
    resp[4] = sub
    resp[5] = pm
    resp[12] = 0x01
    return bytes(resp)


class FakeHidDevice:
    """Stands in for cython-hidapi's ``hid.device``."""

    def __init__(self, replies=None, short_write_at=None):
        self.replies = list(replies if replies is not None else [handshake_reply()])
        self.writes: list[bytes] = []
        self.opened = None
        self.blocking = None
        self.closed = False
        self.short_write_at = short_write_at

    def open(self, vid, pid, serial=None):
        self.opened = (vid, pid, serial)

    def set_nonblocking(self, flag):
        self.blocking = flag == 0

    def write(self, data):
        self.writes.append(bytes(data))
        if self.short_write_at is not None and len(self.writes) - 1 == self.short_write_at:
            return len(data) - 2
        return len(data)

    def read(self, length, timeout_ms=0):
        return list(self.replies.pop(0)) if self.replies else []

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(panel_driver.time, "sleep", lambda seconds: None)


def make_driver(device: FakeHidDevice, enumerate=lambda vid, pid: []) -> PanelDriver:
    return PanelDriver(0x0416, 0x5302, device_factory=lambda: device, enumerate=enumerate)


def test_init_packet_is_magic_then_command_one_zero_padded_to_512():
    packet = init_packet()
    assert len(packet) == 512
    assert packet[:4] == b"\xda\xdb\xdc\xdd"
    assert packet[4:12] == bytes(8)
    assert packet[12:16] == b"\x01\x00\x00\x00"
    assert packet[16:] == bytes(496)


def test_parse_handshake_reads_pm_sub_and_this_panels_resolution():
    assert parse_handshake(handshake_reply(128, 1)) == (128, 1, (1280, 480))


@pytest.mark.parametrize(
    "reply",
    [
        b"",
        b"\x00" * 512,
        handshake_reply()[:12],
        handshake_reply()[:12] + b"\x00" + handshake_reply()[13:],
    ],
)
def test_parse_handshake_rejects_a_bad_reply(reply):
    with pytest.raises(PanelDriverError):
        parse_handshake(reply)


def test_parse_handshake_rejects_a_panel_it_does_not_know():
    with pytest.raises(PanelDriverError, match="PM=58"):
        parse_handshake(handshake_reply(58, 0))


def test_frame_packet_is_a_20_byte_header_then_the_jpeg_padded_to_512():
    packet = frame_packet(JPEG, 1280, 480)
    assert packet[:4] == b"\xda\xdb\xdc\xdd"
    assert packet[4:8] == b"\x02\x00\x00\x00"
    assert struct.unpack("<HH", packet[8:12]) == (1280, 480)
    assert packet[12:16] == b"\x02\x00\x00\x00"
    assert struct.unpack("<I", packet[16:20]) == (len(JPEG),)
    assert packet[20:20 + len(JPEG)] == JPEG
    assert len(packet) % 512 == 0
    assert packet[20 + len(JPEG):] == bytes(len(packet) - 20 - len(JPEG))


def test_frame_packet_refuses_a_payload_that_is_not_a_jpeg():
    with pytest.raises(PanelDriverError, match="JPEG"):
        frame_packet(b"\x89PNG\r\n\x1a\n", 1280, 480)


def test_chunks_are_512_bytes_each():
    packet = frame_packet(JPEG, 1280, 480)
    parts = chunks(packet)
    assert [len(part) for part in parts] == [512] * (len(packet) // 512)
    assert b"".join(parts) == packet


def test_connect_opens_blocking_handshakes_and_returns_the_resolution():
    device = FakeHidDevice()
    driver = make_driver(device)
    assert driver.connect() == (1280, 480)
    assert device.opened == (0x0416, 0x5302, None)
    assert device.blocking is True
    assert device.writes == [b"\x00" + init_packet()]


def test_connect_records_the_firmware_release_number():
    driver = make_driver(FakeHidDevice(), enumerate=lambda vid, pid: [{"release_number": 0x0407}])
    driver.connect()
    assert driver.release_number == 0x0407


def test_release_number_is_none_when_enumerate_finds_nothing():
    driver = make_driver(FakeHidDevice())
    driver.connect()
    assert driver.release_number is None


def test_connect_retries_a_bad_reply_then_gives_up_after_three():
    device = FakeHidDevice(replies=[b"", b"", b""])
    with pytest.raises(PanelDriverError, match="3 attempts"):
        make_driver(device).connect()
    assert len(device.writes) == 3


def test_connect_succeeds_on_a_later_attempt():
    device = FakeHidDevice(replies=[b"", handshake_reply()])
    assert make_driver(device).connect() == (1280, 480)
    assert len(device.writes) == 2


def test_send_writes_each_chunk_as_a_513_byte_report_with_id_zero():
    device = FakeHidDevice()
    driver = make_driver(device)
    driver.connect()
    device.writes.clear()

    driver.send(JPEG)

    expected = [b"\x00" + part for part in chunks(frame_packet(JPEG, 1280, 480))]
    assert device.writes == expected


def test_send_raises_on_a_short_write():
    device = FakeHidDevice(short_write_at=2)
    driver = make_driver(device)
    driver.connect()
    with pytest.raises(PanelDriverError, match="short write"):
        driver.send(JPEG)


def test_send_before_connect_raises():
    with pytest.raises(PanelDriverError, match="not connected"):
        make_driver(FakeHidDevice()).send(JPEG)


def test_close_closes_the_device():
    device = FakeHidDevice()
    driver = make_driver(device)
    driver.connect()
    driver.close()
    assert device.closed


# -- Parity with TRCC: the same bytes reach hidapi for the same JPEG --------

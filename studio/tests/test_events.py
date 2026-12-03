import dataclasses
import json

import pytest

from studio.events import (
    EVENT_KINDS,
    Event,
    InvalidEventError,
    event_from_dict,
    event_to_dict,
)


def test_event_defaults_fill_at_and_payload():
    event = event_from_dict({"source_id": "demo", "kind": "update"}, now=1000.0)
    assert event.source_id == "demo"
    assert event.kind == "update"
    assert event.at == 1000.0
    assert event.payload == {}


def test_event_keeps_explicit_at_and_payload():
    event = event_from_dict(
        {"source_id": "demo", "kind": "update", "at": 5, "payload": {"n": 1}},
        now=1000.0,
    )
    assert event.at == 5.0
    assert isinstance(event.at, float)
    assert event.payload == {"n": 1}


def test_event_is_frozen_with_all_eight_kinds():
    event = Event(source_id="demo", kind="update", at=1.0)
    with pytest.raises(dataclasses.FrozenInstanceError):
        event.at = 2.0
    assert EVENT_KINDS == (
        "update",
        "error",
        "unavailable",
        "session_start",
        "session_stop",
        "waiting",
        "resumed",
        "done",
    )


def test_session_style_source_ids_are_accepted():
    event = event_from_dict(
        {"source_id": "agent:claude-code:abc_123-456.def", "kind": "session_start"},
        now=0.0,
    )
    assert event.source_id == "agent:claude-code:abc_123-456.def"


def test_source_id_may_be_128_characters():
    event = event_from_dict({"source_id": "a" * 128, "kind": "update"}, now=0.0)
    assert event.source_id == "a" * 128


def _deep_payload(depth):
    payload = {}
    for _ in range(depth):
        payload = {"x": payload}
    return payload


@pytest.mark.parametrize(
    "data",
    [
        [],
        "event",
        None,
        {"kind": "update"},
        {"source_id": 7, "kind": "update"},
        {"source_id": "Demo", "kind": "update"},
        {"source_id": ".hidden", "kind": "update"},
        {"source_id": "has space", "kind": "update"},
        {"source_id": "", "kind": "update"},
        {"source_id": "a" * 129, "kind": "update"},
        {"source_id": "demo\n", "kind": "update"},
        {"source_id": "demo"},
        {"source_id": "demo", "kind": "exploded"},
        {"source_id": "demo", "kind": True},
        {"source_id": "demo", "kind": "update", "payload": [1]},
        {"source_id": "demo", "kind": "update", "payload": "n"},
        {"source_id": "demo", "kind": "update", "payload": {"x": {1, 2}}},
        {"source_id": "demo", "kind": "update", "payload": {"x": float("nan")}},
        {"source_id": "demo", "kind": "update", "payload": {"x": float("inf")}},
        {"source_id": "demo", "kind": "update", "payload": _deep_payload(100_000)},
        {"source_id": "demo", "kind": "update", "at": True},
        {"source_id": "demo", "kind": "update", "at": "now"},
        {"source_id": "demo", "kind": "update", "at": float("nan")},
        {"source_id": "demo", "kind": "update", "at": float("inf")},
        {"source_id": "demo", "kind": "update", "extra": 1},
    ],
)
def test_event_from_dict_rejects_invalid(data):
    with pytest.raises(InvalidEventError):
        event_from_dict(data, now=1000.0)


def test_invalid_event_error_is_a_valueerror_with_a_readable_message():
    with pytest.raises(InvalidEventError) as excinfo:
        event_from_dict({"source_id": "demo", "kind": "update", "junk": 1}, now=0.0)
    assert isinstance(excinfo.value, ValueError)
    assert "junk" in str(excinfo.value)


def test_payload_over_16kib_rejected():
    big = {"pad": "x" * 16384}
    encoded = json.dumps(big, separators=(",", ":")).encode("utf-8")
    assert len(encoded) > 16384
    with pytest.raises(InvalidEventError):
        event_from_dict({"source_id": "demo", "kind": "update", "payload": big}, now=0.0)


def test_payload_exactly_16kib_accepted():
    payload = {"a": "x" * 16376}
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    assert len(encoded) == 16384
    event = event_from_dict({"source_id": "demo", "kind": "update", "payload": payload}, now=0.0)
    assert event.payload == payload


def test_event_to_dict_is_the_exact_inverse():
    original = {
        "source_id": "agent:claude-code:s1",
        "kind": "waiting",
        "at": 12.5,
        "payload": {"job": "tests"},
    }
    event = event_from_dict(original, now=0.0)
    assert event_to_dict(event) == original


def test_event_to_dict_round_trips_through_event_from_dict():
    event = event_from_dict({"source_id": "demo", "kind": "error"}, now=7.0)
    assert event_from_dict(event_to_dict(event), now=0.0) == event

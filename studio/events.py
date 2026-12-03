from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field

# Session sources look like `agent:claude-code:<session-id>`.
_SOURCE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_.:-]{0,127}$")

# Compact-JSON UTF-8 budget for a single event payload.
MAX_PAYLOAD_BYTES = 16384

_ALLOWED_KEYS = {"source_id", "kind", "at", "payload"}

EVENT_KINDS = (
    "update",
    "error",
    "unavailable",
    "session_start",
    "session_stop",
    "waiting",
    "resumed",
    "done",
)


class InvalidEventError(ValueError):
    pass


@dataclass(frozen=True)
class Event:
    source_id: str
    kind: str
    at: float
    payload: dict = field(default_factory=dict, hash=False)


def event_from_dict(data: object, *, now: float) -> Event:
    """Validate one incoming event dict, defaulting `at` to `now` and
    `payload` to `{}`."""
    if not isinstance(data, dict):
        raise InvalidEventError("event must be a JSON object")

    unknown = sorted(str(key) for key in set(data) - _ALLOWED_KEYS)
    if unknown:
        raise InvalidEventError(f"unknown event keys: {', '.join(unknown)}")

    source_id = data.get("source_id")
    if not isinstance(source_id, str) or not _SOURCE_ID_PATTERN.fullmatch(source_id):
        raise InvalidEventError(
            "source_id must be a string matching "
            "^[a-z0-9][a-z0-9_.:-]{0,127}$"
        )

    kind = data.get("kind")
    if kind not in EVENT_KINDS:
        raise InvalidEventError(
            f"kind must be one of: {', '.join(EVENT_KINDS)}"
        )

    payload = data.get("payload", {})
    if not isinstance(payload, dict):
        raise InvalidEventError("payload must be a JSON object")
    try:
        encoded = json.dumps(
            payload, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise InvalidEventError(f"payload must be JSON-serializable: {exc}") from exc
    if len(encoded) > MAX_PAYLOAD_BYTES:
        raise InvalidEventError(
            f"payload must not exceed {MAX_PAYLOAD_BYTES} bytes as compact JSON"
        )

    at = data.get("at", now)
    if isinstance(at, bool) or not isinstance(at, (int, float)):
        raise InvalidEventError("at must be a finite number of epoch seconds")
    try:
        finite = math.isfinite(at)
    except OverflowError:
        finite = False
    if not finite:
        raise InvalidEventError("at must be a finite number of epoch seconds")

    return Event(source_id=source_id, kind=kind, at=float(at), payload=payload)


def event_to_dict(event: Event) -> dict:
    """The exact inverse of `event_from_dict`: its result parses back to an
    equal Event."""
    return {
        "source_id": event.source_id,
        "kind": event.kind,
        "at": event.at,
        "payload": event.payload,
    }

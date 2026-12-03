"""Load, rebase and replay recorded or fixture event files.

`load_events` parses a JSONL file of events; `rebase` shifts its timestamps
onto a new clock (timed or instant); `replay_into_registry` feeds the result
straight into a `SourceRegistry` for tests; `replay_to_url` pushes it into a
running Studio's `POST /events`.
"""
from __future__ import annotations

import asyncio
import json
import math
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Awaitable, Callable

from studio.events import Event, InvalidEventError, event_from_dict, event_to_dict


class ReplayFileError(ValueError):
    """A replay file is missing, unreadable, or not a valid event log."""


class ReplayError(RuntimeError):
    """A running Studio refused or could not receive a replay."""


def load_events(path) -> list[Event]:
    """Parse one JSON object per non-blank line into validated events.

    Every line needs an explicit `at`, and `at` values must be
    non-decreasing. Errors name the 1-based physical line number.
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ReplayFileError(f"cannot read {path}: {exc}") from exc

    events: list[Event] = []
    previous_at: float | None = None
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except ValueError as exc:
            raise ReplayFileError(
                f"line {line_number}: not valid JSON: {exc}"
            ) from exc
        if not isinstance(data, dict):
            raise ReplayFileError(f"line {line_number}: not a JSON object")
        if "at" not in data:
            raise ReplayFileError(f'line {line_number}: missing "at"')
        try:
            event = event_from_dict(data, now=0.0)
        except InvalidEventError as exc:
            raise ReplayFileError(
                f"line {line_number}: invalid event: {exc}"
            ) from exc
        if previous_at is not None and event.at < previous_at:
            raise ReplayFileError(
                f"line {line_number}: at {event.at} is earlier than the "
                f"previous event's {previous_at}"
            )
        previous_at = event.at
        events.append(event)

    if not events:
        raise ReplayFileError("no events")
    return events


def rebase(
    events: list[Event],
    *,
    now: float,
    speed: float = 1.0,
    instant: bool = False,
) -> list[tuple[float, Event]]:
    """Map a loaded file onto a new clock.

    Timed: offset `(e.at - first.at) / speed` from `now`. Instant: every
    offset is 0 and `at = now - (last.at - e.at)`, rebuilding the file's
    final state as of `now`.
    """
    if not math.isfinite(speed) or speed <= 0:
        raise ValueError(f"speed must be finite and above 0, got {speed!r}")
    if not events:
        return []

    first_at = events[0].at
    last_at = events[-1].at
    rebased: list[tuple[float, Event]] = []
    for event in events:
        if instant:
            offset = 0.0
            at = now - (last_at - event.at)
        else:
            offset = (event.at - first_at) / speed
            at = now + offset
        rebased.append(
            (
                offset,
                Event(
                    source_id=event.source_id,
                    kind=event.kind,
                    at=at,
                    payload=event.payload,
                ),
            )
        )
    return rebased


async def replay_into_registry(
    events: list[Event],
    registry,
    *,
    speed: float = 1.0,
    instant: bool = False,
    sleep: Callable[[float], Awaitable] = asyncio.sleep,
) -> None:
    """Replay into a `SourceRegistry` in real time, accelerated, or
    instantly, sleeping the offset delta between consecutive events."""
    rebased = rebase(events, now=registry.clock(), speed=speed, instant=instant)
    previous_offset = 0.0
    for offset, event in rebased:
        delta = offset - previous_offset
        if delta > 0:
            await sleep(delta)
        previous_offset = offset
        registry.ingest(event)


def _post_json(url: str, payload: dict) -> tuple[int, str]:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except urllib.error.URLError as exc:
        raise ReplayError(f"could not reach {url}: {exc.reason}") from exc


def replay_to_url(
    events: list[Event],
    base_url: str,
    *,
    speed: float = 1.0,
    instant: bool = False,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    post: Callable[[str, dict], tuple[int, str]] | None = None,
) -> None:
    """Replay into a running Studio's `POST /events`.

    Instant mode posts `{"events": [...]}` batches of at most 100. Timed
    mode posts the events that share an offset together, also in batches of
    at most 100, sleeping the deltas between offsets. A non-200 response
    raises `ReplayError` with the status and body, and stops.
    """
    if post is None:
        post = _post_json
    rebased = rebase(events, now=clock(), speed=speed, instant=instant)
    url = f"{base_url.rstrip('/')}/events"

    previous_offset = 0.0
    index = 0
    while index < len(rebased):
        offset = rebased[index][0]
        delta = offset - previous_offset
        if delta > 0:
            sleep(delta)
        previous_offset = offset

        group_end = index
        while group_end < len(rebased) and rebased[group_end][0] == offset:
            group_end += 1
        group = rebased[index:group_end]
        for start in range(0, len(group), 100):
            batch = [
                event_to_dict(event)
                for _, event in group[start : start + 100]
            ]
            status, body = post(url, {"events": batch})
            if status != 200:
                raise ReplayError(
                    f"replay to {url} failed: HTTP {status}: {body}"
                )
        index = group_end

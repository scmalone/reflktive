"""Sessions aggregator source: the agent-session list on this machine.

Unlike the other built-ins this source never touches the network. It reads
the live `SourceRegistry`: every event an agent hook POSTs to `/events`
under a `source_id` like `agent:claude-code:<session-id>` lands in the
registry, and this source folds those snapshots into `rows` — one per
session — for the sessions widget. `run_sources` attaches the registry via
`attach` (sources that have the method get it); tests inject a
`snapshots_fn` stub instead, so no sleeps and no clock waits.

Status mapping (from each snapshot's `last_kind` and `state`):
`waiting` -> "waiting on input", `done` -> "done", `session_stop` or an
`idle` state -> "ended", anything else -> "working". `last_kind` leads so a
session that went quiet keeps its status: an agent parked on a prompt sends
no further events, and mapping stale to "working" would be wrong.

Poll never raises on a bad snapshot: malformed snapshots produce rows with
empty (None) fields, which the widget renders as em dashes.
"""
from __future__ import annotations

import math
import time
from typing import Callable

from studio.sources.model import SourceSnapshot

DEFAULT_ENDED_TTL_SECONDS = 600.0
DEFAULT_MAX_ROWS = 8

STATUS_WAITING = "waiting on input"
STATUS_DONE = "done"
STATUS_ENDED = "ended"
STATUS_WORKING = "working"

ROW_FIELDS = ("harness", "model", "session_name")


class SessionsSource:
    source_id = "sessions"
    interval_seconds = 2
    stale_after = 10

    def __init__(
        self,
        snapshots_fn: Callable[[], dict[str, SourceSnapshot]] | None = None,
        *,
        clock: Callable[[], float] = time.time,
        ended_ttl_seconds: float = DEFAULT_ENDED_TTL_SECONDS,
        max_rows: int = DEFAULT_MAX_ROWS,
    ):
        self._snapshots_fn = snapshots_fn
        self._registry = None
        self._clock = clock
        self.ended_ttl_seconds = ended_ttl_seconds
        self.max_rows = max_rows

    def attach(self, registry) -> None:
        """Called by `run_sources` with the live registry."""
        self._registry = registry

    def poll(self) -> dict:
        return {"kind": "update", "payload": {"rows": self.rows()}}

    def rows(self) -> list[dict]:
        now = float(self._clock())
        snapshots = self._snapshots()
        rows = []
        if isinstance(snapshots, dict):
            for source_id, snapshot in snapshots.items():
                if not isinstance(source_id, str) or not source_id.startswith("agent:"):
                    continue
                try:
                    rows.append(self._row(source_id, snapshot))
                except Exception:
                    # Never raise on a bad snapshot: an em-dash row the owner
                    # can question beats a failed poll.
                    rows.append(self._row(source_id, None))
        rows.sort(key=self._sort_key, reverse=True)
        rows = [
            row
            for row in rows
            if not self._expired(row, now, self.ended_ttl_seconds)
        ]
        return rows[: self.max_rows]

    def _snapshots(self):
        if self._snapshots_fn is not None:
            return self._snapshots_fn()
        if self._registry is None:
            return {}
        return self._registry.snapshots()

    def _row(self, source_id: str, snapshot: object) -> dict:
        data = getattr(snapshot, "data", None)
        if not isinstance(data, dict):
            data = {}
        return {
            "session": source_id,
            "harness": _text(data.get("harness")),
            "model": _text(data.get("model")),
            "session_name": _text(data.get("session_name")),
            "status": _status(snapshot),
            "updated_at": _timestamp(getattr(snapshot, "updated_at", None)),
        }

    @staticmethod
    def _sort_key(row: dict) -> tuple:
        # Descending by updated_at; a missing timestamp sorts last.
        timestamp = row["updated_at"]
        return (timestamp is not None, timestamp if timestamp is not None else 0.0)

    @staticmethod
    def _expired(row: dict, now: float, ttl: float) -> bool:
        timestamp = row["updated_at"]
        return (
            row["status"] == STATUS_ENDED
            and timestamp is not None
            and now - timestamp > ttl
        )


def _status(snapshot: object) -> str:
    last_kind = getattr(snapshot, "last_kind", None)
    if last_kind == "waiting":
        return STATUS_WAITING
    if last_kind == "done":
        return STATUS_DONE
    if last_kind == "session_stop":
        return STATUS_ENDED
    if getattr(snapshot, "state", None) == "idle":
        return STATUS_ENDED
    return STATUS_WORKING


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _timestamp(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    return float(value) if finite else None

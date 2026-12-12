from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Callable

from studio.events import Event
from studio.sources.model import SourceSnapshot

logger = logging.getLogger(__name__)

DEFAULT_STALE_AFTER_SECONDS = 300.0

# Kinds whose payload merges into the stored data. `error` sets the error
# field instead, and every other kind (today `unavailable`) keeps data as-is.
_DATA_KINDS = frozenset(
    {"update", "session_start", "waiting", "resumed", "done"}
)


@dataclass
class _Entry:
    stale_after: float
    idle_after: float | None
    data: dict = field(default_factory=dict)
    updated_at: float | None = None
    last_kind: str | None = None
    error: str | None = None


class SourceRegistry:
    """Holds the latest state of every data source and derives each one's
    activity state from the injected `clock`."""

    def __init__(self, clock: Callable[[], float] = time.time):
        self.clock = clock
        self._entries: dict[str, _Entry] = {}
        self._removed: dict[str, float] = {}
        self._subscribers: list[Callable[[Event, SourceSnapshot], None]] = []

    def register(
        self,
        source_id: str,
        *,
        stale_after: float = DEFAULT_STALE_AFTER_SECONDS,
        idle_after: float | None = None,
    ) -> None:
        self._removed.pop(source_id, None)
        entry = self._entries.get(source_id)
        if entry is None:
            self._entries[source_id] = _Entry(
                stale_after=stale_after, idle_after=idle_after
            )
        else:
            entry.stale_after = stale_after
            entry.idle_after = idle_after

    def ingest(self, event: Event) -> SourceSnapshot:
        entry = self._entries.get(event.source_id)
        if entry is None:
            self.register(event.source_id)
            entry = self._entries[event.source_id]
        entry.updated_at = event.at
        entry.last_kind = event.kind
        if event.kind == "error":
            entry.error = str(event.payload.get("message", "error"))
        else:
            entry.error = None
            if event.kind in _DATA_KINDS:
                entry.data = {**entry.data, **event.payload}

        snapshot = self._snapshot(event.source_id, self.clock())
        for subscriber in list(self._subscribers):
            try:
                subscriber(event, snapshot)
            except Exception:
                logger.exception("source subscriber failed; continuing")
        return snapshot

    def remove(self, source_id: str) -> None:
        """Drop a source and its data. Existing widgets show the loss."""
        self._entries.pop(source_id, None)
        self._removed[source_id] = self.clock()

    def render_snapshots(self) -> dict[str, SourceSnapshot]:
        """Include unavailable views for removed sources without listing them as live."""
        return {
            **self.snapshots(),
            **{source_id: SourceSnapshot(source_id, "unavailable", updated_at=at)
               for source_id, at in self._removed.items()},
        }

    def subscribe(
        self, callback: Callable[[Event, SourceSnapshot], None]
    ) -> Callable[[], None]:
        self._subscribers.append(callback)

        def unsubscribe() -> None:
            try:
                self._subscribers.remove(callback)
            except ValueError:
                pass

        return unsubscribe

    def snapshot(self, source_id: str) -> SourceSnapshot:
        return self._snapshot(source_id, self.clock())

    def snapshots(self) -> dict[str, SourceSnapshot]:
        # One clock reading for every state, so a set of snapshots can never
        # disagree about "now".
        now = self.clock()
        return {
            source_id: self._snapshot(source_id, now)
            for source_id in self._entries
        }

    def _snapshot(self, source_id: str, now: float) -> SourceSnapshot:
        entry = self._entries.get(source_id)
        if entry is None:
            return SourceSnapshot(source_id=source_id, state="unavailable")
        if entry.updated_at is None:
            state = "unavailable"
        elif entry.last_kind == "unavailable":
            state = "unavailable"
        elif entry.last_kind == "error":
            state = "error"
        elif entry.last_kind == "session_stop":
            state = "idle"
        elif entry.idle_after is not None and now - entry.updated_at > entry.idle_after:
            state = "idle"
        else:
            state = "active"
        # U21: silence past stale_after no longer changes the state (nothing
        # on the glass says "stale"); it only sets `expired` for the display
        # ladder. It covers every state an update can leave, as stale did.
        expired = state != "unavailable" and now - entry.updated_at > entry.stale_after
        return SourceSnapshot(
            source_id=source_id,
            state=state,
            data=dict(entry.data),
            updated_at=entry.updated_at,
            last_kind=entry.last_kind,
            error=entry.error,
            expired=expired,
        )

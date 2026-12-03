from __future__ import annotations

from dataclasses import dataclass, field

SOURCE_STATES = ("active", "idle", "unavailable", "error")


@dataclass(frozen=True)
class SourceSnapshot:
    source_id: str
    state: str
    data: dict = field(default_factory=dict, hash=False)
    updated_at: float | None = None
    last_kind: str | None = None
    error: str | None = None
    # U21: "stale" is retired as a state, but a source silent past its
    # `stale_after` is still `expired`. Nothing renders it; the display
    # ladder (rules, the waiting interrupt) treats an expired source as not
    # matching, exactly as it treated "stale" before.
    expired: bool = False


def snapshot_to_dict(snapshot: SourceSnapshot) -> dict:
    return {
        "source_id": snapshot.source_id,
        "state": snapshot.state,
        "data": snapshot.data,
        "updated_at": snapshot.updated_at,
        "last_kind": snapshot.last_kind,
        "error": snapshot.error,
        "expired": snapshot.expired,
    }

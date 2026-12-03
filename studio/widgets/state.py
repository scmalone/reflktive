"""D1 activity-state view: what a region shows about its source's state.

`source_view` maps a region plus the render context to a `SourceView`, or
None when the region has nothing to say about sources: no region, a kind
with no bound source (`bound_source_id`), no context, or a source the
context has never heard of. Templates render a None view exactly as base
does, so a widget whose source Studio has never heard of changes nothing on
screen.
"""
from __future__ import annotations

from dataclasses import dataclass

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.widget_specs import bound_source_id


@dataclass(frozen=True)
class SourceView:
    state: str
    pill: str | None = None
    reason: str | None = None


def source_view(region: Region | None, context: RenderContext | None) -> SourceView | None:
    if region is None or context is None:
        return None
    source_id = bound_source_id(region.widget, region.settings)
    if source_id is None:
        return None
    snapshot = context.sources.get(source_id)
    if snapshot is None:
        return None
    if snapshot.state == "idle":
        return SourceView(state="idle", pill="Idle")
    if snapshot.state == "error":
        # U21: failures name themselves; "stale" no longer exists.
        reason = _failure_text(snapshot.error)
        return SourceView(state="error", pill=reason or "Error", reason=reason)
    if snapshot.state == "unavailable":
        reason = "No data yet" if snapshot.updated_at is None else "Source unavailable"
        return SourceView(state="unavailable", reason=reason)
    return SourceView(state="active")


_PILL_MAX_CHARS = 48


def _failure_text(message: object) -> str | None:
    text = message.strip() if isinstance(message, str) else ""
    # The registry stores "error" when an error event carries no message.
    if not text or text.lower() == "error":
        return None
    return text if len(text) <= _PILL_MAX_CHARS else text[: _PILL_MAX_CHARS - 1].rstrip() + "…"

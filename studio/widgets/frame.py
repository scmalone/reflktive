"""Observatory frame: the header, body and footer around a widget.

The u2 design (`docs/design/assets/widget-explorations/u2-*.png`, owner pick
2026-11-06 in `DECISIONS.md`) puts every everyday widget inside a quiet
instrument frame: an accent tick and title on the left, a meta line on the
right, a hairline under them, and a muted footer pair. The CSS theme layer
cannot add structure the markup lacks, so the six Observatory widgets wrap
their existing body with `frame()`.

The body is passed through unchanged and keeps its own classes, so a widget's
layout and its CSS stay where they were. Every string here is plain text and
escaped once; an empty string drops its element rather than rendering an
empty one. `tone` only colors the footer dot, and is restricted to the four
tokens the stylesheet knows.
"""
from __future__ import annotations

import html

_TONES = frozenset({"ok", "warn", "crit", "good", "muted"})


def frame(
    body: str,
    *,
    title: str,
    meta: str = "",
    foot_left: str = "",
    foot_right: str = "",
    tone: str = "",
) -> str:
    head = (
        '<div class="obs-head">'
        f'<span class="obs-id"><span class="obs-tick"></span>{html.escape(title)}</span>'
        + (f'<span class="obs-meta">{html.escape(meta)}</span>' if meta else "")
        + "</div>"
    )
    foot = ""
    if foot_left or foot_right:
        dot = (
            f'<span class="obs-dot" data-tone="{tone}"></span>'
            if tone in _TONES
            else ""
        )
        foot = (
            '<div class="obs-foot">'
            f'<span class="obs-foot-left">{dot}{html.escape(foot_left)}</span>'
            f'<span class="obs-foot-right">{html.escape(foot_right)}</span>'
            "</div>"
        )
    return f'<div class="obs-frame">{head}<div class="obs-body">{body}</div>{foot}</div>'


def age_text(now: float, updated_at: float | None) -> str:
    """How long ago a snapshot arrived, floored to keep the claim true."""
    if updated_at is None:
        return ""
    seconds = max(0.0, now - updated_at)
    if seconds < 10:
        return "Updated just now"
    if seconds < 60:
        return f"Updated {int(seconds)}s ago"
    if seconds < 3600:
        return f"Updated {int(seconds // 60)}m ago"
    return f"Updated {int(seconds // 3600)}h ago"


def count_text(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count} {singular if count == 1 else plural or singular + 's'}"

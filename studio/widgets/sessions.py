"""Sessions list widget: one row per agent session on this machine.

Like U11's source-bound kinds, snapshot data does not flow through the
settings merge, so the dispatch passes the `RenderContext` and the rows are
read from `context.sources["sessions"].data["rows"]` — built by
`studio.sources.sessions.SessionsSource`. Rows carry `updated_at` for
ordering and TTL pruning; the widget never renders it (no elapsed time).

The source sorts by recency and caps rows; the widget re-sorts by status
priority (U21: waiting on input > working > done > ended, recency kept
within a group) and applies `maxRows`. Rows show a short harness name and
the session name, never the model. Missing fields arrive as None and render
as an em dash — a visible row the owner can question beats a silently
missing one.
"""
from __future__ import annotations

import html

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.widget_specs import default_settings
from studio.widgets.frame import count_text, frame

EMPTY_FIELD = "&mdash;"
SOURCE_ID = "sessions"
_DEFAULT_MAX_ROWS = 8
# U33: a half-width slot (width_percent < 100) shows name-first rows, at most
# this many, then a "+N more" line; the five that fit at 640x480 with
# 60-character names are measured by the U33 browser gate.
HALF_ROWS = 5
_SUB_SEPARATOR = " \u00b7 "
# U21 display-name table: lowercased harness text -> short label, matched
# as a whole-word prefix ("claude code" and the hooks' "claude-code" ->
# Claude; "pinecone" stays as is).
HARNESS_SHORT_NAMES = (
    ("claude", "Claude"),
    ("codex", "Codex"),
    ("zcode", "ZCode"),
    ("pi", "Pi"),
)
# Status priority for the sort; an unknown status sorts after these.
STATUS_ORDER = ("waiting on input", "working", "done", "ended")


def short_harness(raw: str) -> str:
    lowered = raw.strip().lower()
    for prefix, short in HARNESS_SHORT_NAMES:
        if lowered.startswith(prefix) and (
            len(lowered) == len(prefix) or not lowered[len(prefix)].isalnum()
        ):
            return short
    return raw


def priority_sorted(rows: list) -> list:
    def rank(row: object) -> int:
        status = row.get("status") if isinstance(row, dict) else None
        if not isinstance(status, str) or not status:
            status = "working"  # the renderer's default for a missing status
        return STATUS_ORDER.index(status) if status in STATUS_ORDER else len(STATUS_ORDER)

    return sorted(rows, key=rank)  # sorted() is stable: recency kept within a group


def render_sessions(
    region: Region, context: RenderContext | None = None, width_percent: int = 100
) -> str:
    settings = default_settings("sessions") | region.settings
    half = width_percent < 100
    # No elapsed time anywhere in this widget (U12 contract): the meta line
    # is a static descriptor, never an age.
    qualifying = priority_sorted(_context_rows(context))
    limit = _limit(settings)
    if half:
        limit = min(limit, HALF_ROWS)
    rows = qualifying[:limit]
    row_html = _half_row_html if half else _row_html
    body = "".join(row_html(row) for row in rows)
    if half and len(qualifying) > len(rows):
        body += f'<div class="session-more">+{len(qualifying) - len(rows)} more</div>'
    layout = "half" if half else "full"
    framed = (
        f'<div class="w-inner mode-{region.sizeMode} sessions-fill" data-layout="{layout}">'
        f'<div class="sessions-list">{body}</div></div>'
    )
    waiting = sum(
        1
        for row in qualifying
        if isinstance(row, dict) and row.get("status") == "waiting on input"
    )
    if not qualifying:
        foot_left, tone = "No sessions yet", "muted"
    elif waiting:
        foot_left, tone = f"{waiting} waiting on input", "warn"
    else:
        foot_left, tone = "Nothing waiting", "ok"
    return frame(
        framed,
        title="AI sessions",
        meta="Recent activity",
        foot_left=foot_left,
        foot_right=count_text(len(qualifying), "session") if qualifying else "",
        tone=tone,
    )


def _snapshot(context: RenderContext | None):
    return context.sources.get(SOURCE_ID) if context is not None else None


def _context_rows(context: RenderContext | None) -> list:
    snapshot = _snapshot(context)
    if snapshot is None:
        return []
    rows = snapshot.data.get("rows") if isinstance(snapshot.data, dict) else None
    return rows if isinstance(rows, list) else []


def _limit(settings: dict) -> int:
    try:
        limit = int(settings.get("maxRows", _DEFAULT_MAX_ROWS))
    except (TypeError, ValueError):
        return _DEFAULT_MAX_ROWS
    return max(1, limit)


def _row_html(row: dict) -> str:
    row = row if isinstance(row, dict) else {}
    status = row.get("status")
    if not isinstance(status, str) or not status:
        status = "working"
    harness = row.get("harness")
    if isinstance(harness, str) and harness:
        harness = short_harness(harness)
    cells = (
        f'<span class="session-harness">{_cell(harness)}</span>'
        f'<span class="session-name">{_cell(row.get("session_name"))}</span>'
    )
    return (
        f'<div class="session-row" data-status="{html.escape(status)}">'
        f'{cells}<span class="session-status">{html.escape(status)}</span></div>'
    )


def _half_row_html(row: dict) -> str:
    row = row if isinstance(row, dict) else {}
    status = row.get("status")
    if not isinstance(status, str) or not status:
        status = "working"
    sub = f'<span class="session-status">{html.escape(status)}</span>'
    harness = row.get("harness")
    if isinstance(harness, str) and harness:
        sub += _SUB_SEPARATOR + html.escape(short_harness(harness))
    return (
        f'<div class="session-row" data-status="{html.escape(status)}">'
        f'<span class="session-name">{_cell(row.get("session_name"))}</span>'
        f'<span class="session-sub">{sub}</span></div>'
    )


def _cell(value: object) -> str:
    return html.escape(value) if isinstance(value, str) and value else EMPTY_FIELD

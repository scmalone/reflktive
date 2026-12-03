"""Timer widget (U23): a ring countdown with an optional Pomodoro cycle.

No source: the countdown state lives in `studio.timers` and the server puts
one view per timer region in `context.timers`, keyed by region index, for
the displayed scene. With no context, or no view for this region, the
widget renders idle from its own settings. At zero a plain timer (or the
cycle's last focus) turns into the green done card; phase changes only
toast, never show the card.

Binding design: docs/design/timer.md (look A, ring). Shape copied from
`push_data.py`: one public render function, small private helpers, plain
f-string HTML, every text value escaped once.
"""
from __future__ import annotations

import html
import time

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.timers import (
    SEPARATOR,
    format_duration,
    format_seconds,
    idle_view,
    phase_seconds,
    rounds_of,
    timer_config,
)

RING_RADIUS = 45


def render_timer(
    region: Region,
    context: RenderContext | None = None,
    slot_index: int = 0,
    width_percent: int = 100,
) -> str:
    config = timer_config(region.settings)
    view = context.timers.get(slot_index) if context is not None else None
    if not isinstance(view, dict):
        view = idle_view(config)
    layout = "full" if width_percent >= 100 else "half"
    label = str(config["label"]).strip()
    status = view["status"]
    root = (
        f'<div class="w-inner mode-{region.sizeMode} timer-fill" '
        f'data-status="{html.escape(status)}" data-layout="{layout}">'
    )
    if status == "done":
        return f"{root}{_done_card(config, view, label)}</div>"
    return f"{root}{_ring(config, view)}{_side(config, view, label)}</div>"


def _clock_text(epoch: float) -> str:
    t = time.localtime(epoch)
    return f"{t.tm_hour % 12 or 12}:{t.tm_min:02d} {'AM' if t.tm_hour < 12 else 'PM'}"


def _ring(config: dict, view: dict) -> str:
    total = view["total"]
    left = view["seconds_left"]
    fraction = 1.0 if view["status"] == "idle" or total <= 0 else min(1.0, max(0.0, left / total))
    digits = format_seconds(left)
    kicker = ""
    if config["cycle"]:
        phase = "Break" if view["phase"] == "break" else "Focus"
        text = f"{phase} {SEPARATOR} round {view['round']} of {rounds_of(config)}"
        kicker = f'<div class="timer-kicker">{html.escape(text)}</div>'
    long_digits = ' data-long="1"' if len(digits) > 5 else ""
    return (
        f'<div class="timer-ring" data-fraction="{fraction:.3f}">'
        '<svg viewBox="0 0 100 100" aria-hidden="true">'
        f'<circle class="timer-track" cx="50" cy="50" r="{RING_RADIUS}"/>'
        f'<circle class="timer-arc" cx="50" cy="50" r="{RING_RADIUS}" pathLength="100" '
        f'stroke-dasharray="{fraction * 100:.2f} 100" transform="rotate(-90 50 50)"/>'
        "</svg>"
        f'<div class="timer-center">{kicker}'
        f'<div class="timer-digits"{long_digits}>{html.escape(digits)}</div>'
        f'<div class="timer-total">{html.escape("of " + format_seconds(total))}</div>'
        "</div></div>"
    )


def _next_text(config: dict, view: dict) -> str:
    if view["phase"] == "break":
        return f"Next: focus, round {view['round'] + 1} of {rounds_of(config)}"
    if view["round"] >= rounds_of(config):
        return "Next: done"
    return f"Next: {format_duration(phase_seconds(config, 'break'))} break"


def _side(config: dict, view: dict, label: str) -> str:
    parts = []
    if label:
        parts.append(f'<div class="timer-label">{html.escape(label)}</div>')
    status = view["status"]
    if status == "running" and view.get("ends_at") is not None:
        text = f"ends {_clock_text(view['ends_at'])}"
    elif status == "paused":
        text = "paused"
    else:
        text = "ready"
    parts.append(f'<div class="timer-status">{html.escape(text)}</div>')
    if config["cycle"]:
        parts.append(f'<div class="timer-next">{html.escape(_next_text(config, view))}</div>')
    return f'<div class="timer-side">{"".join(parts)}</div>'


def _done_card(config: dict, view: dict, label: str) -> str:
    title = f"{label or 'Timer'} {SEPARATOR} done"
    total = format_seconds(phase_seconds(config, "focus"))
    finished = ""
    if view.get("done_at") is not None:
        finished = f'<div class="timer-done-at">{html.escape("finished " + _clock_text(view["done_at"]))}</div>'
    return (
        '<div class="timer-done">'
        f'<div class="timer-done-title">{html.escape(title)}</div>'
        f'<div class="timer-done-total">{html.escape(total)}</div>'
        f"{finished}</div>"
    )

"""U23 timer widget: rendered through `widget_html`, so the dispatch branch and
the `slot_index` forwarding are covered. Views come from a real `TimerStore`
on an injected clock, the same shape the server puts in the context.
"""
from __future__ import annotations

import re
import time

from studio.scene import Region
from studio.sources.context import RenderContext


class FakeClock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def clock_text(epoch: float) -> str:
    t = time.localtime(epoch)
    return f"{t.tm_hour % 12 or 12}:{t.tm_min:02d} {'AM' if t.tm_hour < 12 else 'PM'}"


def render(settings=None, *, view=None, width=100, slot=0, context=True) -> str:
    from studio.widgets import widget_html

    region = Region(widget="timer", settings=settings or {})
    ctx = None
    if context:
        ctx = RenderContext(now=0.0, timers={slot: view} if view is not None else {})
    return widget_html(region, ctx, width_percent=width, slot_index=slot)


def store_view(settings, *actions, advance_to=None):
    """Drive a store for `settings` through `actions` (each `(at, action)`),
    then read the view at `advance_to`."""
    from studio.timers import TimerStore, timer_config

    clock = FakeClock(1000.0)
    store = TimerStore(None, clock)
    config = timer_config(Region(widget="timer", settings=settings).settings)
    for at, action in actions:
        clock.now = at
        store.control("1:0", action, config)
    if advance_to is not None:
        clock.now = advance_to
    return store.view("1:0", config)


def text_of(html: str, cls: str) -> str | None:
    match = re.search(rf'class="{cls}"[^>]*>([^<]*)<', html)
    return match.group(1) if match else None


# --- idle and formats ---------------------------------------------------------


def test_no_context_renders_the_idle_ring_from_the_settings():
    html = render({"label": "Deep work"}, context=False)

    assert 'class="w-inner mode-contain timer-fill"' in html
    assert 'data-status="idle"' in html
    assert 'data-layout="full"' in html
    assert 'data-fraction="1.000"' in html
    assert text_of(html, "timer-digits") == "25:00"
    assert text_of(html, "timer-total") == "of 25:00"
    assert text_of(html, "timer-label") == "Deep work"
    assert text_of(html, "timer-status") == "ready"


def test_idle_with_a_context_but_no_view_is_the_same_idle_render():
    assert render({"label": "Deep work"}) == render({"label": "Deep work"}, context=False)


def test_digits_under_a_minute():
    html = render({"minutes": 0.1})

    assert text_of(html, "timer-digits") == "0:06"
    assert text_of(html, "timer-total") == "of 0:06"


def test_digits_under_an_hour_round_seconds_up():
    view = store_view({"minutes": 25}, (1000.0, "start"), advance_to=1377.5)

    html = render({"minutes": 25}, view=view)

    assert text_of(html, "timer-digits") == "18:43"


def test_digits_at_1122_seconds():
    view = store_view({"minutes": 25}, (1000.0, "start"), advance_to=1378.0)

    html = render({"minutes": 25}, view=view)

    assert text_of(html, "timer-digits") == "18:42"
    assert 'data-fraction="0.748"' in html


def test_digits_from_an_hour():
    html = render({"minutes": 65})

    assert text_of(html, "timer-digits") == "1:05:00"
    assert text_of(html, "timer-total") == "of 1:05:00"


# --- layouts and labels -------------------------------------------------------


def test_half_layout_below_full_width():
    html = render({"label": "Tea"}, width=50)

    assert 'data-layout="half"' in html
    assert text_of(html, "timer-label") == "Tea"


def test_blank_label_renders_no_label_element():
    html = render({"label": ""})
    plain = render({"label": "Tea"})

    assert "timer-label" not in html
    assert "timer-label" in plain


def test_label_is_escaped_once():
    html = render({"label": "<b>&x</b>"})

    assert text_of(html, "timer-label") == "&lt;b&gt;&amp;x&lt;/b&gt;"
    assert "<b>" not in html


# --- statuses -----------------------------------------------------------------


def test_running_status_names_the_end_time():
    view = store_view({"minutes": 25}, (1000.0, "start"), advance_to=1010.0)

    html = render({"minutes": 25}, view=view)

    assert 'data-status="running"' in html
    assert text_of(html, "timer-status") == f"ends {clock_text(2500.0)}"


def test_paused_status():
    view = store_view({"minutes": 25}, (1000.0, "start"), (1100.0, "pause"), advance_to=5000.0)

    html = render({"minutes": 25}, view=view)

    assert 'data-status="paused"' in html
    assert text_of(html, "timer-status") == "paused"
    assert text_of(html, "timer-digits") == "23:20"


def test_plain_timer_has_no_kicker_or_next_line():
    html = render({"minutes": 25})

    assert "timer-kicker" not in html
    assert "timer-next" not in html
    assert "timer-digits" in html


# --- cycle mode ---------------------------------------------------------------


CYCLE = {"cycle": True, "minutes": 25, "breakMinutes": 5, "rounds": 4}


def test_cycle_idle_kicker_and_next_break():
    html = render(CYCLE)

    assert text_of(html, "timer-kicker") == "Focus · round 1 of 4"
    assert text_of(html, "timer-next") == "Next: 5 min break"


def test_cycle_break_kicker_and_next_focus():
    view = store_view(CYCLE, (1000.0, "start"), advance_to=2600.0)

    html = render(CYCLE, view=view)

    assert text_of(html, "timer-kicker") == "Break · round 1 of 4"
    assert text_of(html, "timer-next") == "Next: focus, round 2 of 4"
    assert text_of(html, "timer-total") == "of 5:00"


def test_cycle_last_focus_says_next_done():
    settings = CYCLE | {"rounds": 1}

    html = render(settings)

    assert text_of(html, "timer-kicker") == "Focus · round 1 of 1"
    assert text_of(html, "timer-next") == "Next: done"


def test_cycle_next_break_under_a_minute_uses_digits():
    html = render({"cycle": True, "minutes": 0.1, "breakMinutes": 0.1, "rounds": 2})

    assert text_of(html, "timer-next") == "Next: 0:06 break"


# --- done card ----------------------------------------------------------------


def test_done_card_with_a_label():
    view = store_view({"minutes": 25, "label": "Deep work"}, (1000.0, "start"), advance_to=2600.0)

    html = render({"minutes": 25, "label": "Deep work"}, view=view)

    assert 'data-status="done"' in html
    assert text_of(html, "timer-done-title") == "Deep work · done"
    assert text_of(html, "timer-done-total") == "25:00"
    assert text_of(html, "timer-done-at") == f"finished {clock_text(2500.0)}"
    assert "timer-ring" not in html


def test_done_card_without_a_label():
    view = store_view({"minutes": 25}, (1000.0, "start"), advance_to=2600.0)

    html = render({"minutes": 25}, view=view)

    assert text_of(html, "timer-done-title") == "Timer · done"


def test_done_card_after_the_cycle_last_focus():
    settings = {"cycle": True, "minutes": 0.1, "breakMinutes": 0.1, "rounds": 2}
    view = store_view(settings, (1000.0, "start"), advance_to=1020.0)

    html = render(settings, view=view)

    assert text_of(html, "timer-done-title") == "Timer · done"
    assert text_of(html, "timer-done-total") == "0:06"


# --- dispatch -----------------------------------------------------------------


def test_slot_index_selects_the_view_for_that_region():
    view = store_view({"minutes": 25}, (1000.0, "start"), advance_to=1010.0)

    html = render({"minutes": 25}, view=view, slot=1)
    other = render({"minutes": 25}, view=None, slot=1)

    assert 'data-status="running"' in html
    assert 'data-status="idle"' in other


def test_slot_index_leaves_every_other_kind_unchanged():
    import types
    from datetime import datetime
    from unittest.mock import patch

    from studio.widget_specs import WIDGET_SPECS
    from studio.widgets import widget_html

    ctx = RenderContext(now=0.0)
    fixed = types.SimpleNamespace(now=lambda: datetime(2026, 9, 14, 14, 5, 9))
    with patch("studio.widgets.clock.datetime", fixed):
        for kind in sorted(WIDGET_SPECS):
            if kind == "timer":
                continue
            region = Region(widget=kind)
            assert widget_html(region, ctx, width_percent=50, slot_index=1) == widget_html(
                region, ctx, width_percent=50
            ), kind


# --- U29: side text wraps and shrinks instead of clipping --------------------


def test_widgets_css_wraps_and_shrinks_timer_text_lines():
    from pathlib import Path

    css = (Path(__file__).resolve().parent.parent / "static" / "widgets.css").read_text()

    def rule(selector):
        match = re.search(re.escape(selector) + r"\{([^}]*)\}", css)
        assert match, selector
        return match.group(1)

    for selector in (".timer-label", ".timer-status", ".timer-next", ".timer-done-title"):
        text = rule(selector)
        assert "overflow-wrap:anywhere" in text, selector
        assert "-webkit-line-clamp:2" in text, selector
        assert "nowrap" not in text and "text-overflow" not in text, selector
        assert "max(16px," in text and "cqh" in text, selector

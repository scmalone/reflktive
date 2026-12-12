"""Observatory frame: the header, meta and footer around the six widgets.

The u2 design puts every everyday widget inside a quiet instrument frame
(`docs/design/assets/widget-explorations/u2-*.png`). These tests pin the
frame's structure, the per-widget words it carries, and the rule that an
empty value renders no element rather than an empty one. Widget bodies are
covered by each widget's own test file; the sparkline data lives in
`test_system_health.py` and the source's history in `test_system_source.py`.
"""
from __future__ import annotations

import types
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot
from studio.widgets import widget_html
from studio.widgets.frame import age_text, count_text, frame

NOW = 1000.0
FIXED_NOW = datetime(2026, 9, 14, 14, 5, 9)
CSS_PATH = Path(__file__).resolve().parent.parent / "static" / "widgets.css"


def ctx(source_id: str, data: dict, *, updated_at: float | None = 990.0, now: float = NOW,
        timers: dict | None = None) -> RenderContext:
    return RenderContext(
        now=now,
        sources={
            source_id: SourceSnapshot(
                source_id=source_id, state="active", data=data, updated_at=updated_at
            )
        },
        timers=timers or {},
    )


def clock_html(**settings) -> str:
    fake = types.SimpleNamespace(now=lambda: FIXED_NOW)
    with patch("studio.widgets.clock.datetime", fake):
        return widget_html(Region(widget="clock", settings=settings))


# --- the frame primitive ------------------------------------------------------


def test_frame_renders_the_head_body_and_foot_in_order():
    html = frame(
        "<p>body</p>",
        title="Title",
        meta="Meta",
        foot_left="Left",
        foot_right="Right",
        tone="ok",
    )
    assert html.startswith('<div class="obs-frame">')
    assert html.index("obs-head") < html.index("obs-body") < html.index("obs-foot")
    assert '<span class="obs-tick"></span>Title' in html
    assert '<span class="obs-meta">Meta</span>' in html
    assert '<span class="obs-dot" data-tone="ok"></span>Left' in html
    assert '<span class="obs-foot-right">Right</span>' in html
    assert "<p>body</p>" in html


def test_frame_escapes_every_text_value():
    html = frame("<p>b</p>", title="<t>", meta="<m>", foot_left="<l>", foot_right="<r>")
    for escaped in ("&lt;t&gt;", "&lt;m&gt;", "&lt;l&gt;", "&lt;r&gt;"):
        assert escaped in html
    assert "<t>" not in html and "<m>" not in html


def test_empty_meta_and_footer_render_no_element():
    html = frame("<p>b</p>", title="Title")
    assert "obs-meta" not in html
    assert "obs-foot" not in html
    # A footer with one side still renders both spans, so the flex pair
    # keeps its layout.
    one = frame("<p>b</p>", title="Title", foot_left="Left")
    assert "obs-foot" in one and '<span class="obs-foot-right"></span>' in one


def test_an_unknown_tone_draws_no_dot():
    html = frame("<p>b</p>", title="T", foot_left="L", tone="nope")
    assert "obs-dot" not in html


def test_age_text_floors_and_names_its_unit():
    assert age_text(NOW, None) == ""
    assert age_text(NOW, NOW) == "Updated just now"
    assert age_text(NOW, NOW - 9.9) == "Updated just now"
    assert age_text(NOW, NOW - 10) == "Updated 10s ago"
    assert age_text(NOW, NOW - 59.9) == "Updated 59s ago"
    assert age_text(NOW, NOW - 60) == "Updated 1m ago"
    assert age_text(NOW, NOW - 3660) == "Updated 1h ago"


def test_count_text_singular_and_plural():
    assert count_text(1, "session") == "1 session"
    assert count_text(2, "session") == "2 sessions"
    assert count_text(1, "story", "stories") == "1 story"
    assert count_text(3, "story", "stories") == "3 stories"


# --- clock --------------------------------------------------------------------


def test_clock_frame_carries_the_date_and_the_zone():
    html = clock_html()
    assert '<span class="obs-id"><span class="obs-tick"></span>Time</span>' in html
    assert '<span class="obs-meta">Monday, September 14</span>' in html
    assert '<span class="obs-foot-right">Local time</span>' in html
    assert "obs-foot-left" in html  # the zone abbreviation, machine-dependent


def test_clock_without_the_date_has_no_meta_line():
    html = clock_html(showDate=False)
    assert "obs-meta" not in html
    assert "Monday, September 14" not in html


# --- system health ------------------------------------------------------------


def test_health_frame_names_the_age_the_summary_and_the_network():
    metrics = {
        "cpu": {"percent": 20.0, "cores": 15},
        "memory": {"percent": 90.0, "used_gb": 28.8, "total_gb": 32.0},
        "network": {"down_bps": 1250000.0, "up_bps": 2300.0},
    }
    html = widget_html(
        Region(widget="system_health"), ctx("system", {"metrics": metrics})
    )
    assert '<span class="obs-meta">Updated 10s ago</span>' in html
    assert '<span class="obs-dot" data-tone="warn"></span>Memory above 85%' in html
    assert '<span class="obs-foot-right">↓ 1.3 MB/s ↑ 2.3 KB/s</span>' in html


def test_health_frame_says_healthy_when_no_threshold_trips():
    metrics = {"cpu": {"percent": 20.0, "cores": 15}}
    html = widget_html(
        Region(widget="system_health"), ctx("system", {"metrics": metrics})
    )
    assert '<span class="obs-dot" data-tone="ok"></span>Everything looks healthy' in html


# --- sessions -----------------------------------------------------------------


def test_sessions_frame_reports_waiting_and_the_count():
    rows = [
        {"session": "a", "harness": "claude-code", "session_name": "a", "status": "waiting on input", "updated_at": 990.0},
        {"session": "b", "harness": "codex", "session_name": "b", "status": "done", "updated_at": 989.0},
    ]
    html = widget_html(Region(widget="sessions"), ctx("sessions", {"rows": rows}))
    assert '<span class="obs-meta">Recent activity</span>' in html
    assert '<span class="obs-dot" data-tone="warn"></span>1 waiting on input' in html
    assert '<span class="obs-foot-right">2 sessions</span>' in html


def test_sessions_frame_never_renders_an_age():
    # The U12 contract: no elapsed time anywhere in this widget.
    rows = [{"session": "a", "session_name": "a", "status": "working", "updated_at": 990.0}]
    html = widget_html(Region(widget="sessions"), ctx("sessions", {"rows": rows}))
    assert "Updated" not in html


# --- ai usage -----------------------------------------------------------------


def test_usage_frame_names_the_age_and_the_provider_count():
    rings = [
        {"provider": "claude", "label": "5h", "percent": 62},
        {"provider": "codex", "label": "7d", "percent": 35},
    ]
    html = widget_html(Region(widget="ai_usage"), ctx("ai_usage", {"rings": rings}))
    assert '<span class="obs-meta">Current allowance used</span>' in html
    assert '<span class="obs-foot-left">Updated 10s ago</span>' in html
    assert '<span class="obs-foot-right">2 providers</span>' in html


def test_usage_frame_without_readings_says_so():
    html = widget_html(Region(widget="ai_usage"))
    assert '<span class="obs-foot-left">No readings yet</span>' in html
    assert "obs-foot-right" in html


# --- news ---------------------------------------------------------------------


def test_news_frame_names_the_feeds_and_the_story_count():
    stories = [
        {"feed": "ars", "source": "Ars Technica", "title": "One", "summary": "S", "published": 990.0},
        {"feed": "electrek", "source": "Electrek", "title": "Two", "summary": "S", "published": 980.0},
    ]
    html = widget_html(Region(widget="news"), ctx("news", {"stories": stories}))
    assert '<span class="obs-meta">Updated 10s ago</span>' in html
    assert '<span class="obs-foot-left">Ars Technica · Electrek</span>' in html
    assert '<span class="obs-foot-right">2 stories</span>' in html


def test_news_frame_with_every_feed_off_says_so():
    html = widget_html(
        Region(widget="news", settings={"feedArs": False, "feedElectrek": False})
    )
    assert '<span class="obs-meta">Feeds off</span>' in html
    assert "obs-foot" not in html  # no feed name and no count to show


# --- timer --------------------------------------------------------------------


def _timer_view(**overrides) -> dict:
    view = {
        "status": "running",
        "phase": "focus",
        "round": 2,
        "seconds_left": 240.0,
        "total": 300.0,
        "ends_at": 1060.0,
        "done_at": None,
    }
    view.update(overrides)
    return view


def test_timer_frame_moves_the_cycle_phase_out_of_the_ring():
    html = widget_html(
        Region(widget="timer", settings={"cycle": True, "rounds": 4, "minutes": 5}),
        RenderContext(now=NOW, timers={0: _timer_view()}),
    )
    assert '<span class="obs-meta">Focus · round 2 of 4</span>' in html
    assert "timer-kicker" not in html
    assert '<span class="obs-dot" data-tone="ok"></span>Running' in html
    assert '<span class="obs-foot-right">Started at ' in html


def test_timer_frame_idle_says_ready():
    html = widget_html(Region(widget="timer"))
    assert '<span class="obs-dot" data-tone="muted"></span>Ready' in html
    assert "obs-foot-right" in html  # empty span keeps the pair


def test_timer_frame_done_keeps_the_finished_time_in_the_card_only():
    html = widget_html(
        Region(widget="timer"),
        RenderContext(now=NOW, timers={0: _timer_view(status="done", done_at=990.0)}),
    )
    assert '<span class="obs-dot" data-tone="good"></span>Done' in html
    assert "Started at" not in html


# --- stylesheet ---------------------------------------------------------------


@pytest.mark.parametrize(
    "selector",
    [".obs-frame{", ".obs-head{", ".obs-id{", ".obs-meta{", ".obs-body{", ".obs-foot{", ".obs-dot{", ".sys-spark{"],
)
def test_widgets_css_defines_the_frame(selector):
    assert selector in CSS_PATH.read_text()


def test_frame_moves_the_state_pill_and_fallback_note_clear_of_the_bars():
    css = CSS_PATH.read_text()
    assert ".widget:has(.obs-frame) > .state-pill{top:62px}" in css
    assert ".widget:has(.obs-frame) > .fallback-note{bottom:44px}" in css

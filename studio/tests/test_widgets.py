import re
import types
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from studio.scene import Region
from studio.widgets import widget_html, PHOTOS

# Golden strings pinned to the U6 restyled clock, rendered at a fixed
# 2026-09-14 14:05:09. Each renderer's default output is asserted against
# these literals verbatim.
GOLDEN = {
    "clock": '<div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>Time</span><span class="obs-meta">Monday, September 14</span></div><div class="obs-body"><div class="w-inner mode-contain" data-layout="full"><div class="clock"><div class="clock-time">2:05<span class="clock-seconds">:09</span><span class="clock-ampm">PM</span></div></div></div></div><div class="obs-foot"><span class="obs-foot-left">CDT</span><span class="obs-foot-right">Local time</span></div></div>',
    "ai_usage": '<div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>AI usage</span><span class="obs-meta">Current allowance used</span></div><div class="obs-body"><div class="w-inner mode-contain usage-fill"><div class="usage-card">\n          <div class="usage-kicker">Usage</div>\n          <div class="usage-rings"></div>\n        </div></div></div><div class="obs-foot"><span class="obs-foot-left">No readings yet</span><span class="obs-foot-right"></span></div></div>',
    "photo": '<div class="photo-frame" data-align-h="center" data-align-v="center">\n      <img class="w-inner mode-contain" src="sample-photos/nature-mountain-lake.jpg" alt="Mountain lake">\n    </div>',
    "video": '<div class="w-inner mode-contain media-placeholder">\n          <div class="media-icon">▶</div><div>Video plays in Takeover mode</div>\n        </div>',
    "video_stream": '<div class="w-inner mode-contain media-placeholder stream-placeholder">\n          <div>Live streaming is unavailable</div>\n        </div>',
    "plugin": '<div class="w-inner mode-contain media-placeholder plugin-placeholder">\n          <div class="media-icon">✦</div><div>Custom plugins are unavailable</div>\n        </div>',
    # No pre-refactor base: pinned at introduction (U12).
    "sessions": '<div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>AI sessions</span><span class="obs-meta">Recent activity</span></div><div class="obs-body"><div class="w-inner mode-contain sessions-fill" data-layout="full"><div class="sessions-list"></div></div></div><div class="obs-foot"><span class="obs-foot-left"><span class="obs-dot" data-tone="muted"></span>No sessions yet</span><span class="obs-foot-right"></span></div></div>',
    # Pinned at introduction (U17): with no context, the no-data empty state.
    "push_data": '<div class="w-inner mode-contain push-fill"><div class="push-title">main</div><div class="push-empty">No data pushed to push:main</div><div class="push-empty">POST /events (see the README)</div></div>',
    # Pinned at introduction (U19): with no context, the waiting empty state.
    "system_health": '<div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>System health</span><span class="obs-meta">Waiting for stats</span></div><div class="obs-body"><div class="w-inner mode-contain sys-fill"><div class="sys-empty">Waiting for system stats</div></div></div><div class="obs-foot"><span class="obs-foot-left">No readings yet</span><span class="obs-foot-right"></span></div></div>',
    # Pinned at introduction (U25): with no context, the no-stories line.
    "news": '<div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>News</span></div><div class="obs-body"><div class="w-inner mode-contain news-fill news-focus" data-layout="full" data-long="clamp"><div class="news-empty">No stories from these feeds yet</div></div></div><div class="obs-foot"><span class="obs-foot-left">Ars Technica · Electrek</span><span class="obs-foot-right"></span></div></div>',
    # Pinned at introduction (U28): with no context, the not-loaded line.
    "sports_scores": '<div class="w-inner mode-contain sports-fill" data-layout="full"><div class="sports-empty">Scores not loaded yet</div></div>',
    # Pinned at introduction (U23): with no context, the idle ring.
    "timer": '<div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>Timer</span></div><div class="obs-body"><div class="w-inner mode-contain timer-fill" data-status="idle" data-layout="full"><div class="timer-ring" data-fraction="1.000"><svg viewBox="0 0 100 100" aria-hidden="true"><circle class="timer-track" cx="50" cy="50" r="45"/><circle class="timer-arc" cx="50" cy="50" r="45" pathLength="100" stroke-dasharray="100.00 100" transform="rotate(-90 50 50)"/></svg><div class="timer-center"><div class="timer-digits">25:00</div><div class="timer-total">of 25:00</div></div></div><div class="timer-side"><div class="timer-status">ready</div></div></div></div><div class="obs-foot"><span class="obs-foot-left"><span class="obs-dot" data-tone="muted"></span>Ready</span><span class="obs-foot-right"></span></div></div>',
}

FIXED_NOW = datetime(2026, 9, 14, 14, 5, 9)
# The clock footer names the host's zone, so CI (UTC) and the owner's Mac
# (CDT) disagree on that one span. Fill the host's name instead of pinning it.
HOST_ZONE = FIXED_NOW.astimezone().tzname() or ""


def render(region: Region) -> str:
    clock = types.SimpleNamespace(now=lambda: FIXED_NOW)
    with patch("studio.widgets.clock.datetime", clock):
        return widget_html(region)


def test_clock_widget_renders_the_new_clock_structure():
    html = widget_html(Region(widget="clock"))
    assert '<div class="clock">' in html
    assert re.search(r'class="clock-time">\d{1,2}:\d{2}', html)


def test_clock_default_has_no_label_but_an_explicit_label_still_renders():
    from studio.widget_specs import WIDGET_SPECS

    field = next(f for f in WIDGET_SPECS["clock"].settings if f.key == "label")
    assert field.default == ""
    assert 'class="clock-time"' in widget_html(Region(widget="clock"))
    assert "clock-label" not in widget_html(Region(widget="clock"))
    assert '<div class="clock-label">Local time</div>' in widget_html(
        Region(widget="clock", settings={"label": "Local time"})
    )


def test_clock_24h_renders_bare_clock_time_without_meridiem():
    html = render(Region(widget="clock", settings={"format": "24h", "showSeconds": False, "showDate": False, "label": ""}))
    assert '<div class="clock"><div class="clock-time">14:05</div></div></div>' in html
    assert "clock-ampm" not in html


def test_clock_12h_renders_a_small_clock_ampm_span():
    html = render(Region(widget="clock", settings={"format": "12h", "showSeconds": False}))
    assert '<div class="clock-time">2:05<span class="clock-ampm">PM</span></div>' in html


def test_clock_show_seconds_adds_a_smaller_clock_seconds_span():
    html = render(Region(widget="clock", settings={"format": "24h"}))
    assert '<div class="clock-time">14:05<span class="clock-seconds">:09</span></div>' in html


def test_clock_without_seconds_omits_the_clock_seconds_span():
    html = render(Region(widget="clock", settings={"format": "24h", "showSeconds": False}))
    assert "clock-seconds" not in html
    assert ":09" not in html


def test_clock_show_date_puts_the_long_date_in_the_frame_meta():
    html = render(Region(widget="clock"))
    assert '<div class="clock">' in html
    # Observatory: the date moved from under the time to the header meta
    # (DECISIONS.md 2026-12-07); showDate still controls it.
    assert '<span class="obs-meta">Monday, September 14</span>' in html
    assert "clock-date" not in html


def test_clock_without_date_omits_the_meta_line():
    html = render(Region(widget="clock", settings={"showDate": False}))
    assert "obs-meta" not in html
    assert "Mon, Sep 14" not in html


def test_clock_label_setting_renders_a_clock_label_element():
    html = render(Region(widget="clock", settings={"label": "Kitchen"}))
    assert '<div class="clock-label">Kitchen</div>' in html


def test_clock_with_an_empty_label_renders_no_clock_label():
    html = render(Region(widget="clock", settings={"label": ""}))
    assert '<div class="clock">' in html
    assert "clock-label" not in html


def test_photo_widget_uses_selected_photo_and_size_mode():
    html = widget_html(Region(widget="photo", photoIndex=1, sizeMode="stretch", alignH="start", alignV="end"))
    assert PHOTOS[1]["file"] in html
    assert "mode-stretch" in html
    assert 'data-align-h="center"' in html  # old alignment values render centered
    assert 'data-align-v="center"' in html


def test_photo_widget_renders_no_debug_caption():
    html = widget_html(Region(widget="photo"))
    assert "photo-caption" not in html


def test_photo_widget_defaults_to_first_photo():
    html = widget_html(Region(widget="photo"))
    assert PHOTOS[0]["file"] in html


def test_palette_widget_placeholders_render_without_external_data():
    for widget, marker in {
        "weather": "weather-template",
        "ai_usage": "usage-card",
        "video": "media-placeholder",
        "video_stream": "stream-placeholder",
        "plugin": "plugin-placeholder",
    }.items():
        assert marker in widget_html(Region(widget=widget))


@pytest.mark.parametrize("kind", sorted(GOLDEN))
def test_default_output_is_identical_to_base(kind):
    expected = GOLDEN[kind]
    if kind == "clock":
        expected = expected.replace(">CDT<", f">{HOST_ZONE}<")
    assert render(Region(widget=kind)) == expected


def test_unknown_widget_kind_renders_the_photo_widget():
    assert render(Region(widget="mystery")) == GOLDEN["photo"]


def test_clock_format_24h_drops_the_meridiem():
    html = render(Region(widget="clock", settings={"format": "24h"}))
    assert ">14:05<" in html
    assert "PM" not in html


# --- U15 context-driven weather rendering ---

def _weather_ctx(data, state="active"):
    from studio.sources.context import RenderContext
    from studio.sources.model import SourceSnapshot

    return RenderContext(
        now=1000.0,
        sources={
            "weather": SourceSnapshot(
                source_id="weather", state=state, data=dict(data), updated_at=990.0
            )
        },
    )


WEATHER_DATA = {
    "temperature": 55.2,
    "condition": "clear",
    "is_day": True,
    "wind_mph": 7.6,
    "place": "Chicago",
}


def test_weather_renders_the_new_structure_from_the_context():
    html = widget_html(Region(widget="weather"), _weather_ctx(WEATHER_DATA))
    assert 'class="eyebrow"' not in html  # U34: no label by default
    assert '<div class="location">Chicago</div>' in html
    assert '<div class="temp">55.2<span class="unit">°</span></div>' in html
    # U26: the condition line is the registry label, and the card carries
    # the full-scene background with the day variant marked.
    assert '<div class="condition">Sunny</div>' in html
    assert '<div class="weather-scene" data-condition="clear" data-night="false"' in html
    assert 'data-template="Default"' in html
    assert '<div class="metrics">Wind 7.6 mph</div>' in html  # U21 form


def test_weather_without_a_context_renders_an_empty_card():
    html = widget_html(Region(widget="weather"))
    assert "Weather unavailable" in html
    assert 'class="eyebrow"' not in html  # U34: no default label
    assert 'class="temp"' not in html
    assert '<div class="location"></div>' in html
    assert "wind " not in html.lower()


def test_weather_with_an_empty_snapshot_renders_the_unavailable_treatment():
    """U26: a snapshot with no usable condition shows the quiet unavailable
    scene and label, not a blank line."""
    html = widget_html(Region(widget="weather"), _weather_ctx({}))
    assert 'class="eyebrow"' not in html
    assert 'data-condition="unavailable"' in html
    assert "Weather unavailable" in html
    assert 'class="temp"' not in html


def test_weather_shows_wind_only_when_showwind_allows_it():
    html = widget_html(Region(widget="weather"), _weather_ctx(WEATHER_DATA))
    assert '<div class="metrics">Wind 7.6 mph</div>' in html  # U21 form

    hidden = widget_html(
        Region(widget="weather", settings={"showWind": False}),
        _weather_ctx(WEATHER_DATA),
    )
    assert "wind " not in hidden.lower()
    assert '<div class="temp">55.2<span class="unit">°</span></div>' in hidden


def test_weather_label_setting_fills_the_label_element():
    html = widget_html(
        Region(widget="weather", settings={"label": "Outside"}),
        _weather_ctx(WEATHER_DATA),
    )
    assert '<div class="eyebrow">Outside</div>' in html


def test_weather_source_data_is_not_reachable_through_settings():
    # temperature is not a setting anymore: a scene value for it is dropped
    # by sanitize (migrating to the defaults), and only the context's data
    # can put a number on the card.
    region = Region(widget="weather", settings={"temperature": 40})
    assert region.settings == {
        "label": "", "showWind": True, "template": "Default", "animation": "Animated", "scenery": "Automatic",
        "animateCurrentIcon": False,
    }
    html = widget_html(region, _weather_ctx(WEATHER_DATA))
    assert '<div class="temp">55.2<span class="unit">°</span></div>' in html


def test_weather_omits_elements_for_mistyped_source_values():
    html = widget_html(
        Region(widget="weather"),
        _weather_ctx({"temperature": "hot", "condition": None, "wind_mph": "gusty", "place": 5}),
    )
    assert 'class="temp"' not in html
    assert "Weather unavailable" in html
    assert "wind " not in html.lower()
    assert '<div class="location"></div>' in html
    assert 'class="eyebrow"' not in html
    assert 'data-condition="unavailable"' in html


def test_weather_ignores_unknown_source_data_keys():
    html = widget_html(Region(widget="weather"), _weather_ctx({"humidity": 50}))
    assert "humidity" not in html
    assert 'class="temp"' not in html
    assert 'data-condition="unavailable"' in html


def test_weather_escapes_markup_from_source_data():
    # A condition outside the registry renders the unavailable treatment
    # (its raw text never reaches HTML), and the place kicker escapes.
    html = widget_html(
        Region(widget="weather"),
        _weather_ctx({"condition": "<b>x</b>", "place": "<script>alert(1)</script>"}),
    )
    assert "<script>" not in html
    assert "<b>x</b>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "Weather unavailable" in html


# --- U26 weather symbols -----------------------------------------------------

def test_weather_night_variant_uses_the_night_label_and_flag():
    data = dict(WEATHER_DATA, is_day=False)
    html = widget_html(Region(widget="weather"), _weather_ctx(data))
    assert '<div class="weather-scene" data-condition="clear" data-night="true"' in html
    assert '<div class="condition">Clear</div>' in html


def test_weather_scene_carries_procedural_layers_and_wall_clock_phase():
    html = widget_html(
        Region(widget="weather"), _weather_ctx(dict(WEATHER_DATA, condition="showers"))
    )
    assert 'data-condition="showers"' in html
    assert 'class="weather-cloud weather-motion"' in html
    assert 'class="weather-rain weather-motion"' in html
    assert 'class="weather-condition-icon"' in html
    # The wall-clock phase initializer rides along as a static script.
    assert "<script>" in html and "Date.now()" in html


def test_weather_dark_palette_conditions_mark_the_card():
    html = widget_html(
        Region(widget="weather"), _weather_ctx(dict(WEATHER_DATA, condition="snow"))
    )
    assert 'data-template="Default"' in html
    assert '<div class="condition">Snow</div>' in html


def test_weather_unusable_condition_keeps_the_data_lines_flowing():
    data = {"temperature": 61.0, "condition": 42, "is_day": True,
            "wind_mph": 12.0, "place": "Chicago", "temp_hi": 68.0, "temp_lo": 52.0}
    html = widget_html(Region(widget="weather"), _weather_ctx(data))
    assert 'data-condition="unavailable"' in html
    assert '<div class="condition">Unavailable</div>' in html
    assert '<div class="temp">61<span class="unit">°</span></div>' in html
    assert '<div class="metrics">Wind 12 mph</div>' in html


def test_weather_without_a_snapshot_has_no_scene_element():
    html = widget_html(Region(widget="weather"))
    assert "weather-scene" not in html
    assert "Weather unavailable" in html  # accepted explicit empty state


def test_ai_usage_label_setting_fills_the_kicker():
    html = render(Region(widget="ai_usage", settings={"label": "Token burn"}))
    assert 'class="usage-kicker">Token burn<' in html


def test_ai_usage_without_context_renders_only_stable_chrome():
    # No context, no data path: the U4 state treatment covers missing data,
    # and the widget itself must render nothing data-dependent.
    html = widget_html(Region(widget="ai_usage"))
    assert 'class="usage-kicker">Usage<' in html
    assert '<div class="usage-rings"></div>' in html
    assert "<svg" not in html


def test_text_setting_with_markup_is_escaped():
    html = render(Region(widget="weather", settings={"label": "<script>alert(1)</script>"}))
    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


# --- U4 source-data values ---

def _source_ctx(kind, data, state="active"):
    from studio.sources.context import RenderContext
    from studio.sources.model import SourceSnapshot

    return RenderContext(
        now=1000.0,
        sources={
            kind: SourceSnapshot(
                source_id=kind, state=state, data=data, updated_at=990.0
            )
        },
    )


def test_ai_usage_renders_one_ring_per_data_ring_from_the_context():
    html = widget_html(
        Region(widget="ai_usage"),
        _source_ctx(
            "ai_usage",
            {
                "rings": [
                    {"provider": "codex", "window": "five_hour", "label": "5h", "percent": 62.0},
                    {"provider": "claude", "window": "balance", "label": "Balance", "percent": 80},
                ]
            },
        ),
    )
    assert html.count('<svg class="usage-ring"') == 2
    assert 'aria-label="codex 5h"' in html
    assert 'aria-label="claude Balance"' in html
    assert '<text class="usage-ring-value" x="50" y="64">62</text>' in html
    assert '<text class="usage-ring-value" x="50" y="64">80</text>' in html
    assert ">5h</text>" in html
    assert ">Balance</text>" in html


def test_ai_usage_ring_stroke_uses_the_provider_color_variable():
    html = widget_html(
        Region(widget="ai_usage"),
        _source_ctx(
            "ai_usage",
            {
                "rings": [
                    {"provider": "codex", "window": "five_hour", "label": "5h", "percent": 62.0},
                    {"provider": "claude", "window": "five_hour", "label": "5h", "percent": 12},
                ]
            },
        ),
    )
    assert 'style="stroke:var(--ring-codex, #8b96a5)"' in html
    assert 'style="stroke:var(--ring-claude, #8b96a5)"' in html


def test_ai_usage_rings_come_from_the_context_not_the_settings():
    # Region.__post_init__ sanitizes settings against the schema, and the
    # dispatch passes only the context: settings can never carry rings.
    region = Region(
        widget="ai_usage",
        settings={"rings": [{"provider": "codex", "label": "5h", "percent": 99}]},
    )
    assert "rings" not in region.settings
    assert "<svg" not in widget_html(region)


def test_ai_usage_drops_rings_without_a_usable_percent():
    html = widget_html(
        Region(widget="ai_usage"),
        _source_ctx(
            "ai_usage",
            {
                "rings": [
                    {"provider": "codex", "window": "five_hour", "label": "5h"},
                    {"provider": "codex", "window": "seven_day", "label": "7d", "percent": 101},
                    {"provider": "codex", "window": "weekly", "label": "7d", "percent": -1},
                    {"provider": "codex", "window": "balance", "label": "Balance", "percent": "62"},
                    {"provider": "claude", "window": "five_hour", "label": "5h", "percent": 7},
                ]
            },
        ),
    )
    assert html.count('<svg class="usage-ring"') == 1
    assert ">7</text>" in html


def test_ai_usage_ignores_a_non_list_rings_value():
    html = widget_html(Region(widget="ai_usage"), _source_ctx("ai_usage", {"rings": "junk"}))
    assert "<svg" not in html
    assert 'class="usage-kicker">Usage<' in html


def test_ai_usage_escapes_ring_text_and_reduces_the_provider_to_a_css_ident():
    html = widget_html(
        Region(widget="ai_usage"),
        _source_ctx(
            "ai_usage",
            {
                "rings": [
                    {
                        "provider": "evil;x",
                        "window": "five_hour",
                        "label": "5<script>",
                        "percent": 50,
                    }
                ]
            },
        ),
    )
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    # The provider is echoed escaped in the aria-label, but the CSS custom
    # property only ever sees a sanitized identifier.
    assert 'aria-label="evil;x 5&lt;script&gt;"' in html
    assert "var(--ring-evilx, #8b96a5)" in html


# --- U14 fail-closed usage text ---

def test_ai_usage_error_state_renders_the_unavailable_line_and_keeps_the_kicker():
    # U14: fail-closed means an error snapshot never carries rings, so the
    # card must say so in words instead of leaving only the dimmed kicker.
    html = widget_html(
        Region(widget="ai_usage"),
        _source_ctx("ai_usage", {"message": "quota-axi failed"}, state="error"),
    )
    assert '<div class="usage-unavailable">Usage unavailable</div>' in html
    assert 'class="usage-kicker">Usage<' in html


def test_ai_usage_rings_present_render_as_before_without_the_unavailable_line():
    rings = [
        {"provider": "codex", "window": "five_hour", "label": "5h", "percent": 62.0}
    ]
    active = widget_html(
        Region(widget="ai_usage"), _source_ctx("ai_usage", {"rings": rings})
    )
    assert active.count('<svg class="usage-ring"') == 1
    assert '<text class="usage-ring-value" x="50" y="64">62</text>' in active
    assert "usage-unavailable" not in active
    # Defensive: the source's fail-closed design guarantees error snapshots
    # carry no rings, but if one ever did, the rings own the card.
    errored = widget_html(
        Region(widget="ai_usage"),
        _source_ctx("ai_usage", {"rings": rings, "message": "boom"}, state="error"),
    )
    assert errored.count('<svg class="usage-ring"') == 1
    assert "usage-unavailable" not in errored


def test_ai_usage_stale_and_idle_snapshots_do_not_show_the_unavailable_line():
    # Lean: the explicit line is for `error` only; degraded states with
    # dimmed rings content keep their card as today.
    for state in ("stale", "idle"):
        html = widget_html(
            Region(widget="ai_usage"), _source_ctx("ai_usage", {}, state=state)
        )
        assert "usage-unavailable" not in html
        assert 'class="usage-kicker">Usage<' in html


def test_ai_usage_absent_context_output_is_the_default_render():
    # U4's dimmed-chrome treatment owns the missing-context states, so the
    # no-context render is the pinned default (now inside the frame).
    assert widget_html(Region(widget="ai_usage")) == GOLDEN["ai_usage"]


# --- U12 sessions widget ---

STUDIO_DIR = Path(__file__).resolve().parents[1]


def _sessions_ctx(rows):
    from studio.sources.context import RenderContext
    from studio.sources.model import SourceSnapshot

    return RenderContext(
        now=1000.0,
        sources={
            "sessions": SourceSnapshot(
                source_id="sessions",
                state="active",
                data={"rows": rows},
                updated_at=998.0,
            )
        },
    )


ROW_WAITING = {
    "session": "agent:a:1", "harness": "claude-code", "model": "opus",
    "session_name": "refactor-auth", "status": "waiting on input",
    "updated_at": 990.0,
}
ROW_WORKING = {
    "session": "agent:b:1", "harness": "codex", "model": "gpt",
    "session_name": "ship-week", "status": "working", "updated_at": 995.0,
}
ROW_ENDED = {
    "session": "agent:c:1", "harness": "pi", "model": "glm",
    "session_name": "old-run", "status": "ended", "updated_at": 300.0,
}


def test_sessions_widget_renders_rows_with_statuses_and_waiting_highlight():
    html = widget_html(
        Region(widget="sessions"), _sessions_ctx([ROW_WAITING, ROW_WORKING, ROW_ENDED])
    )
    assert html.count('class="session-row"') == 3
    assert 'data-status="waiting on input"' in html
    assert 'data-status="working"' in html
    assert 'data-status="ended"' in html
    assert 'class="session-harness">Claude<' in html  # U21 short name
    assert "opus" not in html  # U21: no model
    assert 'class="session-name">refactor-auth<' in html
    assert 'class="session-status">waiting on input<' in html
    assert 'class="session-status">ended<' in html


def test_sessions_widget_marks_only_waiting_rows_for_the_highlight():
    html = widget_html(Region(widget="sessions"), _sessions_ctx([ROW_WAITING, ROW_WORKING]))
    waiting_start = html.index('data-status="waiting on input"')
    working_start = html.index('data-status="working"')
    assert waiting_start < working_start
    assert html.count("session-row") == 2


def test_sessions_widget_renders_em_dashes_for_missing_fields():
    html = widget_html(
        Region(widget="sessions"),
        _sessions_ctx([{"session": "agent:bare:1", "status": "working"}]),
    )
    assert html.count("&mdash;") == 2  # harness, name (U21 dropped the model)
    assert "None" not in html


def test_sessions_widget_escapes_markup_from_rows():
    html = widget_html(
        Region(widget="sessions"),
        _sessions_ctx([{**ROW_WORKING, "session_name": "<script>alert(1)</script>"}]),
    )
    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_sessions_widget_applies_max_rows_as_a_second_guard():
    html = widget_html(
        Region(widget="sessions", settings={"maxRows": 2}),
        _sessions_ctx([ROW_WORKING, ROW_WAITING, ROW_ENDED]),
    )
    assert html.count("session-row") == 2


def test_sessions_widget_renders_no_elapsed_time_anywhere():
    html = widget_html(
        Region(widget="sessions"), _sessions_ctx([ROW_WAITING, ROW_ENDED])
    )
    assert html.count("session-row") == 2
    lowered = html.lower()
    assert "elapsed" not in lowered
    assert "updated" not in lowered
    assert "min old" not in lowered


def test_sessions_widget_without_context_renders_an_empty_list():
    html = widget_html(Region(widget="sessions"))
    assert 'class="sessions-list"' in html
    assert "session-row" not in html


def test_sessions_widget_ignores_a_context_without_a_sessions_snapshot():
    from studio.sources.context import RenderContext

    html = widget_html(Region(widget="sessions"), RenderContext(now=1000.0))
    assert 'class="sessions-list"' in html
    assert "session-row" not in html


def test_sessions_waiting_highlight_selector_lives_in_widgets_css():
    css = (STUDIO_DIR / "static" / "widgets.css").read_text()
    assert '.session-row[data-status="waiting on input"]' in css


def test_widgets_css_defines_the_unavailable_line_on_the_unavailable_title_scale():
    # The line must be readable across the room (U14), so the rule needs an
    # explicit font-size — same scale as .state-unavailable-title.
    css = (STUDIO_DIR / "static" / "widgets.css").read_text()
    rule = css.split(".usage-unavailable{", 1)[1].split("}", 1)[0]
    assert "font-size:" in rule


def test_builtin_photos_are_the_tracked_cc0_set():
    from studio import asset_routes

    assert len(PHOTOS) == 9
    first = asset_routes.SAMPLE_PHOTOS_DIR / PHOTOS[0]["file"].removeprefix("sample-photos/")
    assert first.is_file()
    assert [p["file"].split("/")[-1].split("-")[0] for p in PHOTOS] == ["nature"] * 5 + ["pet"] * 4


def test_photo_widget_out_of_range_index_falls_back_to_first():
    html = widget_html(Region(widget="photo", photoIndex=99))
    assert PHOTOS[0]["file"] in html


def _rings_ctx(*providers):
    return _source_ctx(
        "ai_usage",
        {
            "rings": [
                {"provider": p, "window": "w", "label": "5h", "percent": 40} for p in providers
            ]
        },
    )


def test_usage_kicker_names_the_provider_once_in_place_of_the_page_line():
    html = widget_html(Region(widget="ai_usage"), _rings_ctx("claude", "claude"))
    assert 'class="usage-kicker">Claude<' in html
    assert "page" not in html and "usage-provider" not in html


def test_usage_kicker_joins_two_providers_and_escapes_them():
    html = widget_html(Region(widget="ai_usage"), _rings_ctx("codex", "claude"))
    assert 'class="usage-kicker">Codex · Claude<' in html
    assert "<b>" not in widget_html(Region(widget="ai_usage"), _rings_ctx("<b>x"))


def test_usage_kicker_keeps_a_customised_label():
    region = Region(widget="ai_usage", settings={"label": "Token burn"})
    assert 'class="usage-kicker">Token burn<' in widget_html(region, _rings_ctx("claude"))

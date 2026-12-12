"""U21 Gate 2 tuning: the live widget set per docs/design/gate2-tuning.md.

One section per packet section. Every test here describes behavior that
does not exist on the base commit.
"""
import re
from pathlib import Path

import pytest

from studio.scene import Canvas, Region, Scene, Split
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot
from studio.templates import compose_canvas_html

CSS = (Path(__file__).resolve().parent.parent / "static" / "widgets.css").read_text()


def _css_rule(selector: str) -> str:
    match = re.search(re.escape(selector) + r"\{([^}]*)\}", CSS)
    assert match, f"no CSS rule for {selector}"
    return match.group(1)


def _last_rule(selector: str) -> str:
    # Some selectors are restated in later blocks (weather's pre-U15 stub);
    # the last one in source order is what renders.
    matches = re.findall(re.escape(selector) + r"\{([^}]*)\}", CSS)
    assert matches, f"no CSS rule for {selector}"
    return matches[-1]


def _ctx(now=1000.0, **snapshots):
    return RenderContext(
        now=now,
        sources={
            source_id: SourceSnapshot(
                source_id=source_id, state=state, data=data, updated_at=updated_at, error=error
            )
            for source_id, (state, data, updated_at, error) in snapshots.items()
        },
    )


# --- 1. Clock size setting ---------------------------------------------------


def test_clock_spec_has_a_size_setting_defaulting_to_100():
    from studio.widget_specs import WIDGET_SPECS

    size = {f.key: f for f in WIDGET_SPECS["clock"].settings}["size"]
    assert (size.type, size.default, size.minimum, size.maximum) == ("number", 100, 40, 200)


def test_clock_size_60_emits_the_scale_variable():
    from studio.widgets.clock import render_clock

    html = render_clock(Region(widget="clock", settings={"size": 60}))
    assert 'style="--clock-scale:0.6"' in html


def test_clock_size_100_is_byte_identical_to_no_setting():
    from studio.widgets.clock import render_clock

    with_default = render_clock(Region(widget="clock", settings={"size": 100}))
    without = render_clock(Region(widget="clock"))
    # Seconds can tick between the two renders; compare without the digits.
    strip = lambda s: re.sub(r"\d", "", s)
    assert strip(with_default) == strip(without)
    assert "--clock-scale" not in with_default


def test_clock_time_font_scales_from_the_variable():
    assert "calc(var(--clock-font-size) * var(--clock-scale, 1)" in _css_rule(".clock-time")


# --- 2. Sessions redesign ----------------------------------------------------


def _sessions_ctx(rows):
    return _ctx(sessions=("active", {"rows": rows}, 990.0, None))


def _row(name, status="working", harness="Claude Code", model="opus"):
    return {"session": f"agent:{name}", "harness": harness, "model": model,
            "session_name": name, "status": status, "updated_at": 900.0}


@pytest.mark.parametrize("raw, short", [
    ("Claude Code", "Claude"), ("claude-code", "Claude"), ("claude", "Claude"), ("CODEX", "Codex"),
    ("codex cli", "Codex"), ("pi", "Pi"), ("ZCode", "ZCode"), ("Gemini CLI", "Gemini CLI"),
])
def test_harness_short_names(raw, short):
    from studio.widgets.sessions import short_harness

    assert short_harness(raw) == short


def test_harness_prefix_matches_on_a_word_boundary_only():
    from studio.widgets.sessions import short_harness

    assert short_harness("pinecone") == "pinecone"


def test_priority_sort_is_stable_within_status_groups():
    from studio.widgets.sessions import priority_sorted

    rows = [_row("a", "ended"), _row("b", "working"), _row("c", "done"),
            _row("d", "waiting on input"), _row("e", "working")]
    assert [r["session_name"] for r in priority_sorted(rows)] == ["d", "b", "e", "c", "a"]


def test_session_rows_render_short_harness_sorted_and_without_model():
    from studio.widgets.sessions import render_sessions

    html = render_sessions(
        Region(widget="sessions"),
        _sessions_ctx([_row("ended-one", "ended"), _row("busy", "working"),
                       _row("asking", "waiting on input")]),
    )
    order = [html.index(name) for name in ("asking", "busy", "ended-one")]
    assert order == sorted(order)
    assert ">Claude<" in html
    assert "opus" not in html and "session-model" not in html


def test_session_rows_cap_at_max_rows_with_no_more_line():
    from studio.widgets.sessions import render_sessions

    rows = [_row(f"s{i}") for i in range(5)]
    five = render_sessions(Region(widget="sessions"), _sessions_ctx(rows))
    assert five.count('class="session-row"') == 5
    two = render_sessions(Region(widget="sessions", settings={"maxRows": 2}), _sessions_ctx(rows))
    assert two.count('class="session-row"') == 2
    assert "more" not in two


def test_session_css_wraps_names_and_autofits_rows():
    name = _css_rule(".session-name")
    assert "-webkit-line-clamp:2" in name
    assert "text-overflow" not in name and "nowrap" not in name
    row = _css_rule(".session-row")
    assert "container-type:size" in row
    # U33 adds .session-more, scoped to the half-width layout.
    assert ".session-more{" not in re.sub(r'\.w-inner\[data-layout="half"\] \.session-more\{', "", CSS)


# --- 3. Usage ring paging ----------------------------------------------------


def _rings(n):
    return [{"provider": "claude", "label": f"R{i}", "percent": 10.0 * i} for i in range(1, n + 1)]


def _usage(n, now=1000.0, settings=None):
    from studio.widgets.ai_usage import render_ai_usage

    context = _ctx(now=now, ai_usage=("active", {"rings": _rings(n)}, 990.0, None))
    return render_ai_usage(Region(widget="ai_usage", settings=settings or {}), context)


def test_ai_usage_spec_has_page_seconds():
    from studio.widget_specs import WIDGET_SPECS

    field = {f.key: f for f in WIDGET_SPECS["ai_usage"].settings}["pageSeconds"]
    assert (field.type, field.default, field.minimum, field.maximum) == ("number", 10, 3, 120)


def test_four_rings_page_two_at_a_time():
    page1 = _usage(4, now=1000.0)  # 1000 // 10 = 100 -> page 0
    assert page1.count('class="usage-ring"') == 2
    assert ">R1<" in page1 and ">R2<" in page1 and ">R3<" not in page1
    assert "page" not in page1 and ">Claude<" in page1
    page2 = _usage(4, now=1010.0)
    assert ">R3<" in page2 and ">R4<" in page2 and ">R1<" not in page2
    assert "page" not in page2 and ">Claude<" in page2


def test_two_rings_render_without_paging():
    html = _usage(2)
    assert html.count('class="usage-ring"') == 2
    assert "page" not in html


def test_ring_text_scales_from_the_ring_base_unit():
    # U29: inside the 100-unit viewBox, the ring's own font-size is the base
    # unit of its drawn size and both texts are em proportions of it — the
    # U14 mockup proportions, no longer written as fixed px.
    assert "font-size:1px" in _css_rule(".usage-ring")
    value = _css_rule(".usage-ring-value")
    assert "34em" in value and "34px" not in value
    label = _css_rule(".usage-ring-label")
    assert "12em" in label and "12px" not in label


# --- 4. 24 px states and the retirement of "stale" ---------------------------


def test_state_sizes_and_floor_moves():
    assert "--state-pill-font-size:24px" in CSS
    assert "font-size:max(17px,min(26px,12cqh))" in _css_rule(".session-status")
    # U29: the wind line is a floor-plus-container formula, not a fixed pin
    # (U34 raised its ceiling and cqh share with the details column).
    # First match: later grouped tone rules only restate the color.
    assert "font-size:max(16px,min(34px,5.6cqh))" in _css_rule(".weather-wind")


def test_stale_is_not_a_source_state():
    from studio.sources.model import SOURCE_STATES

    assert "stale" not in SOURCE_STATES
    assert 'data-source-state="stale"' not in CSS


def test_aged_update_keeps_its_state():
    from studio.events import Event
    from studio.sources.registry import SourceRegistry

    clock = [1000.0]
    registry = SourceRegistry(clock=lambda: clock[0])
    registry.register("demo", stale_after=10.0)
    registry.ingest(Event(source_id="demo", kind="update", at=1000.0, payload={"x": 1}))
    clock[0] = 1_000_000.0
    assert registry.snapshot("demo").state == "active"


def _weather_region(fallback=""):
    return Scene(canvas=Canvas(), split=Split(),
                 regions=(Region(widget="weather", fallback=fallback), None), layout="full")


def test_error_pill_names_the_failure():
    html = compose_canvas_html(
        _weather_region(),
        _ctx(weather=("error", {"temperature": 60}, 900.0, "weather fetch failed")),
    )
    assert '<div class="state-pill">weather fetch failed</div>' in html


def test_fallback_note_names_the_failure_never_stale():
    html = compose_canvas_html(
        _weather_region(fallback="clock"),
        _ctx(weather=("error", {}, 900.0, "weather fetch failed")),
    )
    assert "weather · error: weather fetch failed · showing fallback" in html
    assert "stale" not in html


def test_old_active_data_renders_no_stale_treatment():
    html = compose_canvas_html(
        _weather_region(fallback="clock"),
        _ctx(now=1_000_000.0, weather=("active", {"temperature": 60}, 900.0, None)),
    )
    assert "stale" not in html and "old" not in html and "fallback-note" not in html


# --- 5. Weather hi-lo --------------------------------------------------------


REPORT = {
    "current": {"temperature_2m": 66.2, "weather_code": 2, "wind_speed_10m": 12.9},
    "daily": {"time": ["2026-09-22"], "temperature_2m_max": [70.4], "temperature_2m_min": [51.6]},
}


def test_weather_request_asks_for_the_local_daily_range():
    from studio.sources.weather import _forecast_url

    url = _forecast_url("41.88,-87.63")
    assert "&daily=weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset&forecast_days=5&timezone=auto" in url


def test_weather_payload_carries_hi_lo():
    from studio.sources.weather import _payload_from_report

    payload = _payload_from_report(REPORT)
    assert payload["temp_hi"] == 70.4 and payload["temp_lo"] == 51.6


def test_weather_payload_without_daily_stays_valid():
    from studio.sources.weather import _payload_from_report

    payload = _payload_from_report({"current": REPORT["current"]})
    assert "temp_hi" not in payload and payload["temperature"] == 66.2


def _weather_html(data, settings=None):
    from studio.widgets.weather import render_weather

    return render_weather(
        Region(widget="weather", settings=settings or {}),
        _ctx(weather=("active", data, 990.0, None)),
    )


def test_weather_legacy_range_does_not_invent_a_forecast():
    result = _weather_html({"temperature": 55, "temp_hi": 70.4, "temp_lo": 51.6, "wind_mph": 8.0})
    assert '<div class="metrics">Wind 8 mph</div>' in result
    assert 'Forecast unavailable' in result and 'class="cell"' not in result
    assert 'wind ' not in _weather_html({"temperature":55, "wind_mph":8}, {"showWind":False})


def test_demo_weather_carries_hi_lo():
    from studio.sources.fixtures import DemoWeatherSource

    payload = DemoWeatherSource(lambda: 1000.0).poll()["payload"]
    assert isinstance(payload["temp_hi"], float) and isinstance(payload["temp_lo"], float)


# --- 6. SystemSource lazy first contact (poll side) --------------------------


def test_first_system_poll_primes_and_reports_no_cpu_value():
    from studio.tests.test_system_source import FakePS
    from studio.sources.system import SystemSource

    ps = FakePS()
    source = SystemSource(ps=ps, clock=lambda: 1000.0)
    assert ps.cpu_percent_calls == []
    first = source.poll()["payload"]["metrics"]["cpu"]
    assert first["percent"] is None and first["cores"] == 15
    second = source.poll()["payload"]["metrics"]["cpu"]
    assert second["percent"] == 42.4


def test_rules_can_no_longer_name_the_stale_state():
    from studio.display import _parse_rule

    assert isinstance(_parse_rule({"if": {"source": "weather", "state": "stale"}, "show": 2}), str)


def test_expired_source_matches_no_rule_but_fresh_one_does():
    from studio.events import Event
    from studio.sources.registry import SourceRegistry

    clock = [1000.0]
    registry = SourceRegistry(clock=lambda: clock[0])
    registry.ingest(Event(source_id="agent:x", kind="update", at=1000.0))
    assert registry.snapshot("agent:x").expired is False
    clock[0] = 1400.0  # past the 300 s default
    snap = registry.snapshot("agent:x")
    assert (snap.state, snap.expired) == ("active", True)


def test_weather_forecast_preserves_supplied_precision():
    result = _weather_html({"temperature":55, "forecast":[{"date":"2026-10-21", "condition":"rain", "high":70.5, "low":51.5}]})
    assert '70.5°' in result and '51.5°' in result


def test_clock_draws_against_its_own_box_not_the_canvas():
    root = CSS[CSS.index(":root{--clock-font-size:") + len(":root{"):]
    root = root[:root.index("}")]
    assert "cqh" in root and "cqw" in root
    assert "vh" not in root and "vw" not in root
    assert "container-type:size" in _css_rule(".clock")
    date = _last_rule(".clock-date")
    assert "overflow-wrap:anywhere" in date and "cqh" in date
    assert "nowrap" not in date and "text-overflow" not in date


# Weather's old CSS-string test is superseded by native-size, long-name and
# overlap checks in archive/2026-12-04-scripts/acceptance-weather-templates-browser.py.


def test_usage_unavailable_wraps_and_shrinks():
    assert "container-type:size" in _css_rule(".usage-card")
    rule = _css_rule(".usage-unavailable")
    assert "font-size:max(16px,min(44px,9.2cqh))" in rule
    assert "overflow-wrap:anywhere" in rule and "-webkit-line-clamp:2" in rule
    assert "nowrap" not in rule and "text-overflow" not in rule


# --- Glass sizing from the 2026-10-20 sitting --------------------------------


def test_session_rows_grow_to_fill_a_sparse_region():
    # A lone session used to sit in a 96px row, about a fifth of the 480px
    # glass. Rows now grow toward their share of the region (capped so two
    # rows still split it) and the text scales with the row.
    row = _css_rule(".session-row")
    assert "flex:1 1 96px" in row and "max-height:" in row
    half_name = re.search(r'\[data-layout="half"\] \.session-name\{([^}]*)\}', CSS).group(1)
    assert "min(28px" not in half_name
    half_sub = re.search(r'\[data-layout="half"\] \.session-sub\{([^}]*)\}', CSS).group(1)
    assert "font-size:16px" not in half_sub and "cqh" in half_sub

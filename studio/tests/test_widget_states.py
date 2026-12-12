"""U4 acceptance: activity-state rendering for source-bound widgets.

The BASE_CANVAS literals at the bottom of this file were captured from base
8fc6cb0 output for every widget kind in full and split layouts, with the
widget clock patched to FIXED_NOW. Composing with no context, an empty
context, or a context holding only an unrelated source must stay
byte-identical to those literals. U15 redesigned the weather widget, so its
two literals now include the accepted scenery attribute and template renderer's no-data output. The six
Observatory kinds were recaptured on 2026-12-07 when their frame (header,
body, footer) was added; the other kinds are unchanged since 8fc6cb0.
"""
import re
import types
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from studio.scene import Canvas, Region, Scene, Split
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot
from studio.templates import compose_canvas_html
from studio.widget_specs import WIDGET_KINDS
from studio.widgets.state import SourceView, source_view

FIXED_NOW = datetime(2026, 9, 14, 14, 5, 9)
# The clock footer names the host's zone; the literals were captured on the
# owner's Mac (CDT). Fill the host's name so CI (UTC) compares the same bytes.
HOST_ZONE = FIXED_NOW.astimezone().tzname() or ""
CSS_PATH = Path(__file__).resolve().parent.parent / "static" / "widgets.css"


def snap(state, *, updated_at=1000.0, data=None, source_id="weather"):
    return SourceSnapshot(
        source_id=source_id, state=state, data=dict(data or {}), updated_at=updated_at
    )


def context(now=1000.0, **sources):
    return RenderContext(now=now, sources=sources)


def scene_with(kind, layout):
    region = Region(widget=kind)
    if layout == "full":
        return Scene(canvas=Canvas(), split=Split(), regions=(region, None), layout="full")
    return Scene(canvas=Canvas(), split=Split(), regions=(region, region), layout="split")


def compose_patched(scene, context=None):
    clock = types.SimpleNamespace(now=lambda: FIXED_NOW)
    with patch("studio.widgets.clock.datetime", clock):
        return compose_canvas_html(scene, context)


def base_canvas(key: str) -> str:
    """The captured literal with the host's own clock zone filled in."""
    literal = BASE_CANVAS[key]
    return literal.replace(">CDT<", f">{HOST_ZONE}<") if key.startswith("clock|") else literal


UNRELATED = context(
    now=1000.0,
    other=snap("active", updated_at=900.0, data={"temperature": 999}, source_id="other"),
)

EVERY_SOURCE = context(
    now=1000.0,
    weather=snap("active", updated_at=990.0),
    ai_usage=snap("active", updated_at=990.0, source_id="ai_usage"),
)


@pytest.mark.parametrize("layout", ["full", "split"])
@pytest.mark.parametrize("kind", sorted(WIDGET_KINDS))
def test_composing_with_a_context_matches_base_output(kind, layout):
    base = base_canvas(f"{kind}|{layout}")
    scene = scene_with(kind, layout)
    assert compose_patched(scene) == base
    assert compose_patched(scene, RenderContext()) == base
    assert compose_patched(scene, UNRELATED) == base


def test_base_canvas_has_exactly_one_full_and_one_split_literal_per_kind():
    # A new kind adds its two literals in the same change (U17 added
    # push_data); a retired kind takes its literals with it.
    expected = {f"{kind}|{layout}" for kind in WIDGET_KINDS for layout in ("full", "split")}
    assert set(BASE_CANVAS) == expected


@pytest.mark.parametrize("kind", ["clock", "photo"])
def test_unbound_kind_with_every_source_present_renders_as_base(kind):
    assert compose_patched(scene_with(kind, "full"), EVERY_SOURCE) == base_canvas(f"{kind}|full")


def test_source_view_is_none_outside_a_bound_live_source():
    assert source_view(None, context(weather=snap("active"))) is None
    assert source_view(Region(widget="weather"), None) is None
    assert source_view(Region(widget="clock"), context(weather=snap("active"))) is None
    assert source_view(Region(widget="mystery"), context(weather=snap("active"))) is None
    assert source_view(Region(widget="weather"), context()) is None


def test_active_source_has_no_pill():
    view = source_view(Region(widget="weather"), context(weather=snap("active")))
    assert view == SourceView(state="active", pill=None, reason=None)


def test_idle_source_pills_idle():
    view = source_view(Region(widget="weather"), context(weather=snap("idle")))
    assert view == SourceView(state="idle", pill="Idle")


@pytest.mark.parametrize("age", [301, 3600, 172800])
def test_old_active_data_has_no_age_pill(age):
    # U21: "stale" is retired; age alone is never announced.
    view = source_view(
        Region(widget="weather"),
        context(now=1000.0, weather=snap("active", updated_at=1000.0 - age)),
    )
    assert view == SourceView(state="active")


def test_error_source_pills_error():
    view = source_view(Region(widget="weather"), context(weather=snap("error")))
    assert view == SourceView(state="error", pill="Error")


def test_unavailable_before_any_data_reasons_no_data_yet():
    view = source_view(
        Region(widget="weather"), context(weather=snap("unavailable", updated_at=None))
    )
    assert view == SourceView(state="unavailable", reason="No data yet")


def test_unavailable_after_an_event_reasons_source_unavailable():
    view = source_view(
        Region(widget="weather"), context(weather=snap("unavailable", updated_at=900.0))
    )
    assert view == SourceView(state="unavailable", reason="Source unavailable")


def weather_scene_in(state, **kwargs):
    return scene_with("weather", "full"), context(weather=snap(state, **kwargs))


def test_active_state_marks_the_region_and_keeps_base_content():
    scene, ctx = weather_scene_in("active", updated_at=990.0)
    html = compose_patched(scene, ctx)
    assert 'data-slot="0" data-source-state="active"' in html
    assert "state-pill" not in html
    # Base content with no snapshot data is the empty card (label-free since U34).
    assert 'data-template="Default"' in html
    assert 'class="eyebrow"' not in html
    assert 'class="temp"' not in html


def test_error_state_keeps_the_last_value_under_the_error_pill():
    scene, ctx = weather_scene_in("error", updated_at=990.0, data={"temperature": 55})
    html = compose_patched(scene, ctx)
    assert 'data-source-state="error"' in html
    assert '<div class="state-pill">Error</div>' in html
    assert '<div class="temp">55<span class="unit">°</span></div>' in html


def test_unavailable_state_replaces_the_content():
    scene, ctx = weather_scene_in("unavailable", updated_at=None)
    html = compose_patched(scene, ctx)
    assert (
        '<div class="w-inner mode-contain"><div class="state-unavailable">'
        '<div class="state-unavailable-title">Unavailable</div>'
        '<div class="state-unavailable-reason">No data yet</div></div></div>'
    ) in html
    assert "weather-card" not in html
    assert 'class="temp"' not in html
    assert "state-pill" not in html


# --- U17: a push_data region's state follows its own push:<dataset> ---


def push_region(dataset):
    return Region(widget="push_data", settings={"dataset": dataset})


def push_context(**states):
    """`push_context(extra=("error", 600.0))` holds `push:extra` in that
    state, updated at that time; now is 1000."""
    return RenderContext(
        now=1000.0,
        sources={
            f"push:{name}": snap(state, updated_at=updated_at, source_id=f"push:{name}")
            for name, (state, updated_at) in states.items()
        },
    )


def test_push_data_error_pill_follows_the_region_dataset():
    ctx = push_context(extra=("error", 990.0))
    assert source_view(push_region("extra"), ctx) == SourceView(state="error", pill="Error")


def test_push_data_unavailable_follows_the_region_dataset():
    ctx = push_context(extra=("unavailable", 900.0))
    assert source_view(push_region("extra"), ctx) == SourceView(
        state="unavailable", reason="Source unavailable"
    )


def test_push_data_never_seen_dataset_has_no_view():
    ctx = push_context(main=("active", 990.0))
    assert source_view(push_region("main"), ctx) == SourceView(state="active")
    assert source_view(push_region("ghost"), ctx) is None


def test_push_data_errored_region_composes_with_its_own_pill():
    scene = Scene(
        canvas=Canvas(), split=Split(),
        regions=(push_region("main"), push_region("extra")), layout="split",
    )
    html = compose_patched(scene, push_context(extra=("error", 600.0), main=("active", 990.0)))
    assert 'data-slot="0" data-source-state="active"' in html
    assert 'data-slot="1" data-source-state="error"' in html
    assert html.count('<div class="state-pill">Error</div>') == 1


def test_widgets_css_scales_the_state_pill_from_one_variable():
    css = CSS_PATH.read_text()
    assert ":root{--state-pill-font-size:24px}" in css
    pill = css[css.index(".state-pill{"):]
    pill = pill[: pill.index("}")]
    assert "font-size:var(--state-pill-font-size)" in pill
    assert re.search(r"padding:[^;}]*em", pill)
    assert re.search(r"border-radius:[^;}]*em", pill)


def test_widgets_css_dims_idle_and_error_content():
    css = CSS_PATH.read_text()
    for state in ("idle", "error"):
        # A framed widget dims its body, not the frame's header and footer.
        assert (
            f'.widget[data-source-state="{state}"] > .w-inner,'
            f'.widget[data-source-state="{state}"] > .obs-frame .obs-body{{opacity:.45}}'
        ) in css
    assert 'data-source-state="stale"' not in css


def test_widgets_css_colors_and_replacement_styles():
    css = CSS_PATH.read_text()
    assert "#ff7b72" in css
    assert ".state-unavailable{" in css
    assert ".state-unavailable-title{" in css
    assert ".state-unavailable-reason{" in css


# Captured from base 8fc6cb0 with the clock patched to FIXED_NOW
# (see module docstring); keys are "<kind>|<layout>". The ai_usage
# literals were re-captured for U11's ring redesign (agent/
# 2026-09-17-u11-usage-rings): the default widget is now the stable
# chrome — label kicker plus an empty ring row — with no context.
BASE_CANVAS = {
    'ai_usage|full': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas full" style="width:1280px;height:480px">\n          <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 100%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>AI usage</span><span class="obs-meta">Current allowance used</span></div><div class="obs-body"><div class="w-inner mode-contain usage-fill"><div class="usage-card">\n          <div class="usage-kicker">Usage</div>\n          <div class="usage-rings"></div>\n        </div></div></div><div class="obs-foot"><span class="obs-foot-left">No readings yet</span><span class="obs-foot-right"></span></div></div></div>\n        </div>\n</body></html>',
    'ai_usage|split': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas vertical split" style="width:1280px;height:480px">\n      <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 50%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>AI usage</span><span class="obs-meta">Current allowance used</span></div><div class="obs-body"><div class="w-inner mode-contain usage-fill"><div class="usage-card">\n          <div class="usage-kicker">Usage</div>\n          <div class="usage-rings"></div>\n        </div></div></div><div class="obs-foot"><span class="obs-foot-left">No readings yet</span><span class="obs-foot-right"></span></div></div></div>\n      <div class="divider"></div>\n      <div class="region widget" id="region-1" data-align-h="center" data-align-v="center" data-slot="1" style="flex:0 0 50%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>AI usage</span><span class="obs-meta">Current allowance used</span></div><div class="obs-body"><div class="w-inner mode-contain usage-fill"><div class="usage-card">\n          <div class="usage-kicker">Usage</div>\n          <div class="usage-rings"></div>\n        </div></div></div><div class="obs-foot"><span class="obs-foot-left">No readings yet</span><span class="obs-foot-right"></span></div></div></div>\n    </div>\n</body></html>',
    'clock|full': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas full" style="width:1280px;height:480px">\n          <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 100%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>Time</span><span class="obs-meta">Monday, September 14</span></div><div class="obs-body"><div class="w-inner mode-contain" data-layout="full"><div class="clock"><div class="clock-time">2:05<span class="clock-seconds">:09</span><span class="clock-ampm">PM</span></div></div></div></div><div class="obs-foot"><span class="obs-foot-left">CDT</span><span class="obs-foot-right">Local time</span></div></div></div>\n        </div>\n</body></html>',
    'clock|split': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas vertical split" style="width:1280px;height:480px">\n      <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 50%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>Time</span><span class="obs-meta">Mon, Sep 14</span></div><div class="obs-body"><div class="w-inner mode-contain" data-layout="half"><div class="clock"><div class="clock-time">2:05<span class="clock-seconds">:09</span><span class="clock-ampm">PM</span></div></div></div></div><div class="obs-foot"><span class="obs-foot-left">CDT</span><span class="obs-foot-right">Local time</span></div></div></div>\n      <div class="divider"></div>\n      <div class="region widget" id="region-1" data-align-h="center" data-align-v="center" data-slot="1" style="flex:0 0 50%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>Time</span><span class="obs-meta">Mon, Sep 14</span></div><div class="obs-body"><div class="w-inner mode-contain" data-layout="half"><div class="clock"><div class="clock-time">2:05<span class="clock-seconds">:09</span><span class="clock-ampm">PM</span></div></div></div></div><div class="obs-foot"><span class="obs-foot-left">CDT</span><span class="obs-foot-right">Local time</span></div></div></div>\n    </div>\n</body></html>',
    'news|full': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas full" style="width:1280px;height:480px">\n          <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 100%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>News</span></div><div class="obs-body"><div class="w-inner mode-contain news-fill news-focus" data-layout="full" data-long="clamp"><div class="news-empty">No stories from these feeds yet</div></div></div><div class="obs-foot"><span class="obs-foot-left">Ars Technica · Electrek</span><span class="obs-foot-right"></span></div></div></div>\n        </div>\n</body></html>',
    'news|split': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas vertical split" style="width:1280px;height:480px">\n      <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 50%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>News</span></div><div class="obs-body"><div class="w-inner mode-contain news-fill news-focus" data-layout="half" data-long="clamp"><div class="news-empty">No stories from these feeds yet</div></div></div><div class="obs-foot"><span class="obs-foot-left">Ars Technica · Electrek</span><span class="obs-foot-right"></span></div></div></div>\n      <div class="divider"></div>\n      <div class="region widget" id="region-1" data-align-h="center" data-align-v="center" data-slot="1" style="flex:0 0 50%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>News</span></div><div class="obs-body"><div class="w-inner mode-contain news-fill news-focus" data-layout="half" data-long="clamp"><div class="news-empty">No stories from these feeds yet</div></div></div><div class="obs-foot"><span class="obs-foot-left">Ars Technica · Electrek</span><span class="obs-foot-right"></span></div></div></div>\n    </div>\n</body></html>',
    # Pinned at the sports_scores kind's introduction (U28): with no context,
    # an empty context, or only an unrelated source, the not-loaded empty state.
    'sports_scores|full': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas full" style="width:1280px;height:480px">\n          <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 100%"><div class="w-inner mode-contain sports-fill" data-layout="full"><div class="sports-empty">Scores not loaded yet</div></div></div>\n        </div>\n</body></html>',
    'sports_scores|split': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas vertical split" style="width:1280px;height:480px">\n      <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 50%"><div class="w-inner mode-contain sports-fill" data-layout="half"><div class="sports-empty">Scores not loaded yet</div></div></div>\n      <div class="divider"></div>\n      <div class="region widget" id="region-1" data-align-h="center" data-align-v="center" data-slot="1" style="flex:0 0 50%"><div class="w-inner mode-contain sports-fill" data-layout="half"><div class="sports-empty">Scores not loaded yet</div></div></div>\n    </div>\n</body></html>',
    'photo|full': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas full" style="width:1280px;height:480px">\n          <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 100%"><div class="photo-frame" data-align-h="center" data-align-v="center">\n      <img class="w-inner mode-contain" src="sample-photos/nature-mountain-lake.jpg" alt="Mountain lake">\n    </div></div>\n        </div>\n</body></html>',
    'photo|split': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas vertical split" style="width:1280px;height:480px">\n      <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 50%"><div class="photo-frame" data-align-h="center" data-align-v="center">\n      <img class="w-inner mode-contain" src="sample-photos/nature-mountain-lake.jpg" alt="Mountain lake">\n    </div></div>\n      <div class="divider"></div>\n      <div class="region widget" id="region-1" data-align-h="center" data-align-v="center" data-slot="1" style="flex:0 0 50%"><div class="photo-frame" data-align-h="center" data-align-v="center">\n      <img class="w-inner mode-contain" src="sample-photos/nature-mountain-lake.jpg" alt="Mountain lake">\n    </div></div>\n    </div>\n</body></html>',
    'plugin|full': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas full" style="width:1280px;height:480px">\n          <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 100%"><div class="w-inner mode-contain media-placeholder plugin-placeholder">\n          <div class="media-icon">✦</div><div>Custom plugins are unavailable</div>\n        </div></div>\n        </div>\n</body></html>',
    'plugin|split': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas vertical split" style="width:1280px;height:480px">\n      <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 50%"><div class="w-inner mode-contain media-placeholder plugin-placeholder">\n          <div class="media-icon">✦</div><div>Custom plugins are unavailable</div>\n        </div></div>\n      <div class="divider"></div>\n      <div class="region widget" id="region-1" data-align-h="center" data-align-v="center" data-slot="1" style="flex:0 0 50%"><div class="w-inner mode-contain media-placeholder plugin-placeholder">\n          <div class="media-icon">✦</div><div>Custom plugins are unavailable</div>\n        </div></div>\n    </div>\n</body></html>',
    # Pinned at the push_data kind's introduction (U17): with no context, an
    # empty context, or only an unrelated source, the no-data empty state.
    'push_data|full': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas full" style="width:1280px;height:480px">\n          <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 100%"><div class="w-inner mode-contain push-fill"><div class="push-title">main</div><div class="push-empty">No data pushed to push:main</div><div class="push-empty">POST /events (see the README)</div></div></div>\n        </div>\n</body></html>',
    'push_data|split': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas vertical split" style="width:1280px;height:480px">\n      <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 50%"><div class="w-inner mode-contain push-fill"><div class="push-title">main</div><div class="push-empty">No data pushed to push:main</div><div class="push-empty">POST /events (see the README)</div></div></div>\n      <div class="divider"></div>\n      <div class="region widget" id="region-1" data-align-h="center" data-align-v="center" data-slot="1" style="flex:0 0 50%"><div class="w-inner mode-contain push-fill"><div class="push-title">main</div><div class="push-empty">No data pushed to push:main</div><div class="push-empty">POST /events (see the README)</div></div></div>\n    </div>\n</body></html>',
    # Captured at the sessions kind's introduction (U12): with no context,
    # an empty context, or only an unrelated source, the list renders empty.
    'sessions|full': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas full" style="width:1280px;height:480px">\n          <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 100%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>AI sessions</span><span class="obs-meta">Recent activity</span></div><div class="obs-body"><div class="w-inner mode-contain sessions-fill" data-layout="full"><div class="sessions-list"></div></div></div><div class="obs-foot"><span class="obs-foot-left"><span class="obs-dot" data-tone="muted"></span>No sessions yet</span><span class="obs-foot-right"></span></div></div></div>\n        </div>\n</body></html>',
    'sessions|split': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas vertical split" style="width:1280px;height:480px">\n      <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 50%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>AI sessions</span><span class="obs-meta">Recent activity</span></div><div class="obs-body"><div class="w-inner mode-contain sessions-fill" data-layout="half"><div class="sessions-list"></div></div></div><div class="obs-foot"><span class="obs-foot-left"><span class="obs-dot" data-tone="muted"></span>No sessions yet</span><span class="obs-foot-right"></span></div></div></div>\n      <div class="divider"></div>\n      <div class="region widget" id="region-1" data-align-h="center" data-align-v="center" data-slot="1" style="flex:0 0 50%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>AI sessions</span><span class="obs-meta">Recent activity</span></div><div class="obs-body"><div class="w-inner mode-contain sessions-fill" data-layout="half"><div class="sessions-list"></div></div></div><div class="obs-foot"><span class="obs-foot-left"><span class="obs-dot" data-tone="muted"></span>No sessions yet</span><span class="obs-foot-right"></span></div></div></div>\n    </div>\n</body></html>',
    # Pinned at the system_health kind's introduction (U19): with no context,
    # an empty context, or only an unrelated source, the waiting empty state.
    'system_health|full': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas full" style="width:1280px;height:480px">\n          <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 100%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>System health</span><span class="obs-meta">Waiting for stats</span></div><div class="obs-body"><div class="w-inner mode-contain sys-fill"><div class="sys-empty">Waiting for system stats</div></div></div><div class="obs-foot"><span class="obs-foot-left">No readings yet</span><span class="obs-foot-right"></span></div></div></div>\n        </div>\n</body></html>',
    'system_health|split': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas vertical split" style="width:1280px;height:480px">\n      <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 50%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>System health</span><span class="obs-meta">Waiting for stats</span></div><div class="obs-body"><div class="w-inner mode-contain sys-fill"><div class="sys-empty">Waiting for system stats</div></div></div><div class="obs-foot"><span class="obs-foot-left">No readings yet</span><span class="obs-foot-right"></span></div></div></div>\n      <div class="divider"></div>\n      <div class="region widget" id="region-1" data-align-h="center" data-align-v="center" data-slot="1" style="flex:0 0 50%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>System health</span><span class="obs-meta">Waiting for stats</span></div><div class="obs-body"><div class="w-inner mode-contain sys-fill"><div class="sys-empty">Waiting for system stats</div></div></div><div class="obs-foot"><span class="obs-foot-left">No readings yet</span><span class="obs-foot-right"></span></div></div></div>\n    </div>\n</body></html>',
    # Pinned at the timer kind's introduction (U23): with no context, the
    # idle ring from the defaults (25:00, ready).
    'timer|full': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas full" style="width:1280px;height:480px">\n          <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 100%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>Timer</span></div><div class="obs-body"><div class="w-inner mode-contain timer-fill" data-status="idle" data-layout="full"><div class="timer-ring" data-fraction="1.000"><svg viewBox="0 0 100 100" aria-hidden="true"><circle class="timer-track" cx="50" cy="50" r="45"/><circle class="timer-arc" cx="50" cy="50" r="45" pathLength="100" stroke-dasharray="100.00 100" transform="rotate(-90 50 50)"/></svg><div class="timer-center"><div class="timer-digits">25:00</div><div class="timer-total">of 25:00</div></div></div><div class="timer-side"><div class="timer-status">ready</div></div></div></div><div class="obs-foot"><span class="obs-foot-left"><span class="obs-dot" data-tone="muted"></span>Ready</span><span class="obs-foot-right"></span></div></div></div>\n        </div>\n</body></html>',
    'timer|split': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas vertical split" style="width:1280px;height:480px">\n      <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 50%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>Timer</span></div><div class="obs-body"><div class="w-inner mode-contain timer-fill" data-status="idle" data-layout="half"><div class="timer-ring" data-fraction="1.000"><svg viewBox="0 0 100 100" aria-hidden="true"><circle class="timer-track" cx="50" cy="50" r="45"/><circle class="timer-arc" cx="50" cy="50" r="45" pathLength="100" stroke-dasharray="100.00 100" transform="rotate(-90 50 50)"/></svg><div class="timer-center"><div class="timer-digits">25:00</div><div class="timer-total">of 25:00</div></div></div><div class="timer-side"><div class="timer-status">ready</div></div></div></div><div class="obs-foot"><span class="obs-foot-left"><span class="obs-dot" data-tone="muted"></span>Ready</span><span class="obs-foot-right"></span></div></div></div>\n      <div class="divider"></div>\n      <div class="region widget" id="region-1" data-align-h="center" data-align-v="center" data-slot="1" style="flex:0 0 50%"><div class="obs-frame"><div class="obs-head"><span class="obs-id"><span class="obs-tick"></span>Timer</span></div><div class="obs-body"><div class="w-inner mode-contain timer-fill" data-status="idle" data-layout="half"><div class="timer-ring" data-fraction="1.000"><svg viewBox="0 0 100 100" aria-hidden="true"><circle class="timer-track" cx="50" cy="50" r="45"/><circle class="timer-arc" cx="50" cy="50" r="45" pathLength="100" stroke-dasharray="100.00 100" transform="rotate(-90 50 50)"/></svg><div class="timer-center"><div class="timer-digits">25:00</div><div class="timer-total">of 25:00</div></div></div><div class="timer-side"><div class="timer-status">ready</div></div></div></div><div class="obs-foot"><span class="obs-foot-left"><span class="obs-dot" data-tone="muted"></span>Ready</span><span class="obs-foot-right"></span></div></div></div>\n    </div>\n</body></html>',
    'video|full': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas full" style="width:1280px;height:480px">\n          <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 100%"><div class="w-inner mode-contain media-placeholder">\n          <div class="media-icon">▶</div><div>Video plays in Takeover mode</div>\n        </div></div>\n        </div>\n</body></html>',
    'video|split': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas vertical split" style="width:1280px;height:480px">\n      <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 50%"><div class="w-inner mode-contain media-placeholder">\n          <div class="media-icon">▶</div><div>Video plays in Takeover mode</div>\n        </div></div>\n      <div class="divider"></div>\n      <div class="region widget" id="region-1" data-align-h="center" data-align-v="center" data-slot="1" style="flex:0 0 50%"><div class="w-inner mode-contain media-placeholder">\n          <div class="media-icon">▶</div><div>Video plays in Takeover mode</div>\n        </div></div>\n    </div>\n</body></html>',
    'video_stream|full': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas full" style="width:1280px;height:480px">\n          <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 100%"><div class="w-inner mode-contain media-placeholder stream-placeholder">\n          <div>Live streaming is unavailable</div>\n        </div></div>\n        </div>\n</body></html>',
    'video_stream|split': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas vertical split" style="width:1280px;height:480px">\n      <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 50%"><div class="w-inner mode-contain media-placeholder stream-placeholder">\n          <div>Live streaming is unavailable</div>\n        </div></div>\n      <div class="divider"></div>\n      <div class="region widget" id="region-1" data-align-h="center" data-align-v="center" data-slot="1" style="flex:0 0 50%"><div class="w-inner mode-contain media-placeholder stream-placeholder">\n          <div>Live streaming is unavailable</div>\n        </div></div>\n    </div>\n</body></html>',
    'weather|full': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas full" style="width:1280px;height:480px">\n          <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 100%"><div class="w-inner mode-contain weather-fill" data-layout="full"><div class="weather-template default  degraded   full" data-template="Default" data-motion="Animated" data-scenery="" data-night="false"><div class="veil"></div><header><div><div class="location"></div></div><div class="date">Local time unavailable</div></header><div class="empty"><strong>Weather unavailable</strong><span>Waiting for a successful source update.</span><span>No current readings or forecast.</span></div></div></div></div>\n        </div>\n</body></html>',
    'weather|split': '<!doctype html>\n<html><head><meta charset="utf-8">\n<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n<div class="canvas vertical split" style="width:1280px;height:480px">\n      <div class="region widget" id="region-0" data-align-h="center" data-align-v="center" data-slot="0" style="flex:0 0 50%"><div class="w-inner mode-contain weather-fill" data-layout="half"><div class="weather-template default  degraded   half" data-template="Default" data-motion="Animated" data-scenery="" data-night="false"><div class="veil"></div><header><div><div class="location"></div></div><div class="date">Local time unavailable</div></header><div class="empty"><strong>Weather unavailable</strong><span>Waiting for a successful source update.</span><span>No current readings or forecast.</span></div></div></div></div>\n      <div class="divider"></div>\n      <div class="region widget" id="region-1" data-align-h="center" data-align-v="center" data-slot="1" style="flex:0 0 50%"><div class="w-inner mode-contain weather-fill" data-layout="half"><div class="weather-template default  degraded   half" data-template="Default" data-motion="Animated" data-scenery="" data-night="false"><div class="veil"></div><header><div><div class="location"></div></div><div class="date">Local time unavailable</div></header><div class="empty"><strong>Weather unavailable</strong><span>Waiting for a successful source update.</span><span>No current readings or forecast.</span></div></div></div></div>\n    </div>\n</body></html>',
}


# --- U29: unavailable reason and interrupt name wrap against their box -------


def test_widgets_css_wraps_unavailable_reason_and_interrupt_name():
    css = CSS_PATH.read_text()
    start = css.index(".widget{")
    assert "container-type:size" in css[start:css.index("}", start)]
    start = css.index(".state-unavailable-reason{")
    rule = css[start:css.index("}", start)]
    assert "font-size:max(16px,min(18px,3.8cqh))" in rule
    assert "overflow-wrap:anywhere" in rule and "-webkit-line-clamp:2" in rule
    start = css.index(".interrupt-notice{")
    assert "container-type:size" in css[start:css.index("}", start)]
    start = css.index(".interrupt-name{")
    name = css[start:css.index("}", start)]
    assert "font-size:max(16px,min(64px,13.4cqh))" in name
    assert "overflow-wrap:anywhere" in name and "-webkit-line-clamp:2" in name
    assert "nowrap" not in name and "text-overflow" not in name

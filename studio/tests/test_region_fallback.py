"""U5 region fallback: data model, op, render behavior, and Console wiring.

When a region's primary source degrades (error, unavailable; U21 retired stale), a
configured fallback widget's body replaces the primary body and a one-line
reason marker names the primary kind and state; the primary returns when the
source recovers. Idle never triggers fallback (U4's dimmed primary is
correct there), and the U4 unavailable block only shows when no fallback is
configured.
"""
from pathlib import Path

import pytest
from studio.ops import apply_op, InvalidOpError
from studio.scene import Scene
from studio.templates import compose_canvas_html


def _weather_full():
    return apply_op(Scene.default(), {"type": "dropWidget", "widget": "weather", "target": "center"})


def _with_fallback(scene, value, region=0):
    return apply_op(scene, {"type": "setRegionFallback", "region": region, "value": value})


def _scene_dict(region_kwargs):
    return {
        "canvas": {"width": 1280, "height": 480},
        "layout": "full",
        "regions": [
            {
                "widget": "weather",
                "sizeMode": "contain",
                "alignH": "center",
                "alignV": "center",
                "photoIndex": 0,
                **region_kwargs,
            }
        ],
    }


def _ctx(**snapshots):
    from studio.sources.context import RenderContext
    from studio.sources.model import SourceSnapshot

    return RenderContext(
        now=1000.0,
        sources={
            source_id: SourceSnapshot(
                source_id=source_id,
                state=state,
                data=data or {},
                updated_at=updated_at,
            )
            for source_id, (state, data, updated_at) in snapshots.items()
        },
    )


# --- Data model: the fallback field and its sanitization ---


def test_region_defaults_to_no_fallback():
    from studio.scene import Region

    assert Region().fallback == ""
    assert Region(widget="weather").fallback == ""
    scene = Scene.from_dict(_scene_dict({}))
    assert scene.regions[0].fallback == ""


@pytest.mark.parametrize("kind", ["clock", "weather", "ai_usage"])
def test_region_from_dict_keeps_a_fallback_capable_kind(kind):
    scene = Scene.from_dict(_scene_dict({"fallback": kind}))
    assert scene.regions[0].fallback == kind


@pytest.mark.parametrize("value", ["bogus", "clock2", "", None, 42, True])
def test_region_from_dict_sanitizes_unknown_fallback_values_to_empty(value):
    raw = {} if value is None else {"fallback": value}
    scene = Scene.from_dict(_scene_dict(raw))
    assert scene.regions[0].fallback == ""


@pytest.mark.parametrize("kind", ["photo", "video", "video_stream", "plugin", "agent"])
def test_region_from_dict_sanitizes_non_capable_kinds_to_empty(kind):
    scene = Scene.from_dict(_scene_dict({"fallback": kind}))
    assert scene.regions[0].fallback == ""


def test_fallback_capable_set_is_computed_from_source_ids_plus_clock():
    # Computed, not hardcoded: a same-wave unit that adds a source-bound
    # widget joins the set without an edit here; media, plugin, and the
    # unbound agent kind never become fallback targets.
    from studio.scene import FALLBACK_CAPABLE
    from studio.widget_specs import WIDGET_SPECS

    assert {kind for kind, spec in WIDGET_SPECS.items() if spec.source_id} <= FALLBACK_CAPABLE
    assert "clock" in FALLBACK_CAPABLE
    assert not {"photo", "video", "video_stream", "plugin", "agent"} & FALLBACK_CAPABLE


def test_scene_round_trip_preserves_a_configured_fallback():
    scene = _with_fallback(_weather_full(), "clock")
    assert Scene.from_dict(scene.to_dict()) == scene
    assert Scene.from_json(scene.to_json()) == scene


# --- Op: setRegionFallback ---


def test_set_region_fallback_accepts_a_capable_kind_and_keeps_the_rest():
    scene = _weather_full()
    new_scene = _with_fallback(scene, "clock")
    assert new_scene.regions[0].fallback == "clock"
    assert new_scene.regions[0].settings == {"label": "", "showWind": True, "template": "Default", "animation": "Animated", "scenery": "Automatic"}  # weather defaults (label empty since U34)
    assert scene.regions[0].fallback == ""  # input scene untouched


def test_set_region_fallback_empty_value_clears_the_fallback():
    scene = _with_fallback(_weather_full(), "clock")
    cleared = _with_fallback(scene, "")
    assert cleared.regions[0].fallback == ""
    assert Scene.from_dict(cleared.to_dict()) == cleared


@pytest.mark.parametrize("value", ["bogus", "photo", "video", "video_stream", "plugin", "agent", None])
def test_set_region_fallback_rejects_values_that_are_not_capable_kinds(value):
    with pytest.raises(InvalidOpError, match="fallback-capable"):
        _with_fallback(_weather_full(), value)


def test_set_region_fallback_rejects_an_empty_region():
    with pytest.raises(InvalidOpError, match="region 1 is empty"):
        apply_op(Scene.default(), {"type": "setRegionFallback", "region": 1, "value": "clock"})


def test_set_region_fallback_rejects_an_out_of_range_region():
    with pytest.raises(InvalidOpError, match="region must be 0 or 1"):
        _with_fallback(_weather_full(), "clock", region=2)


# --- Render: the fallback body, the reason marker, and the state pill ---


def test_error_primary_shows_the_fallback_body_reason_and_error_pill():
    scene = _with_fallback(_weather_full(), "clock")
    html = compose_canvas_html(scene, _ctx(weather=("error", {}, 990.0)))
    assert 'data-slot="0" data-source-state="error"' in html
    assert 'class="clock-time"' in html
    assert (
        '<div class="fallback-note" data-fallback-state="error">weather · error · showing fallback</div>'
        in html
    )
    assert '<div class="state-pill">Error</div>' in html


def test_unavailable_primary_with_fallback_shows_the_fallback_body_and_no_pill():
    scene = _with_fallback(_weather_full(), "clock")
    html = compose_canvas_html(scene, _ctx(weather=("unavailable", {}, 900.0)))
    assert 'data-slot="0" data-source-state="unavailable"' in html
    assert 'class="clock-time"' in html
    assert "weather-template" not in html
    assert (
        '<div class="fallback-note" data-fallback-state="unavailable">'
        'weather · unavailable: Source unavailable · showing fallback</div>'
        in html
    )
    assert "state-unavailable" not in html  # U4 block skipped in favor of the fallback
    assert "state-pill" not in html  # unavailable has no pill; none is invented


def test_a_fresh_update_restores_the_primary_body():
    scene = _with_fallback(_weather_full(), "clock")
    html = compose_canvas_html(scene, _ctx(weather=("active", {"temperature": 55}, 990.0)))
    assert "weather-template" in html
    assert '<div class="temp">55<span class="unit">°</span></div>' in html
    assert 'class="clock-time"' not in html
    assert "fallback-note" not in html


def test_idle_state_keeps_the_primary_and_does_not_trigger_the_fallback():
    scene = _with_fallback(_weather_full(), "clock")
    html = compose_canvas_html(scene, _ctx(weather=("idle", {}, 990.0)))
    assert "weather-template" in html
    assert '<div class="state-pill">Idle</div>' in html
    assert 'class="clock-time"' not in html
    assert "fallback-note" not in html


def test_unavailable_without_fallback_keeps_the_u4_block():
    scene = _weather_full()
    html = compose_canvas_html(scene, _ctx(weather=("unavailable", {}, 900.0)))
    assert (
        '<div class="w-inner mode-contain"><div class="state-unavailable">'
        '<div class="state-unavailable-title">Unavailable</div>'
        '<div class="state-unavailable-reason">Source unavailable</div></div></div>'
    ) in html
    assert "fallback-note" not in html


def test_old_active_data_keeps_the_primary_with_no_pill_or_note():
    # U21: "stale" is retired; old data is not announced.
    html = compose_canvas_html(_weather_full(), _ctx(weather=("active", {}, 10.0)))
    assert "weather-template" in html
    assert "state-pill" not in html
    assert "fallback-note" not in html


def test_a_source_bound_fallback_widget_reads_its_own_source():
    scene = _with_fallback(
        apply_op(Scene.default(), {"type": "dropWidget", "widget": "ai_usage", "target": "center"}),
        "weather",
    )
    html = compose_canvas_html(
        scene,
        _ctx(ai_usage=("error", {}, 990.0), weather=("active", {"temperature": 55}, 990.0)),
    )
    assert "usage-card" not in html
    assert "weather-template" in html
    assert '<div class="temp">55<span class="unit">°</span></div>' in html
    assert (
        '<div class="fallback-note" data-fallback-state="error">ai_usage · error · showing fallback</div>'
        in html
    )


def test_a_non_capable_fallback_on_a_directly_built_region_renders_the_primary():
    # Direct Region construction skips region_from_dict's sanitization, so
    # the renderer guards on capability instead of rendering garbage.
    from studio.scene import Canvas, Region, Split

    scene = Scene(
        canvas=Canvas(),
        split=Split(),
        regions=(Region(widget="weather", fallback="photo"), None),
        layout="full",
    )
    html = compose_canvas_html(scene, _ctx(weather=("error", {}, 600.0)))
    assert "weather-template" in html
    assert "fallback-note" not in html


def test_split_regions_fallback_independently():
    scene = apply_op(Scene.default(), {"type": "dropWidget", "widget": "weather", "target": "left"})
    scene = apply_op(scene, {"type": "dropWidget", "widget": "ai_usage", "target": "right"})
    scene = _with_fallback(scene, "clock", region=0)
    html = compose_canvas_html(
        scene,
        _ctx(weather=("error", {}, 600.0), ai_usage=("active", {}, 990.0)),
    )
    assert 'data-slot="0" data-source-state="error"' in html
    assert 'data-slot="1" data-source-state="active"' in html
    assert 'class="clock-time"' in html
    assert "usage-card" in html
    assert html.count("fallback-note") == 1


def _push_split(fallback="clock"):
    # U17: region 0 binds push:main, region 1 binds push:extra; only region 1
    # has a fallback configured.
    from studio.scene import Region, Split, Canvas

    return Scene(
        canvas=Canvas(),
        split=Split(),
        regions=(
            Region(widget="push_data", settings={"dataset": "main"}),
            Region(widget="push_data", settings={"dataset": "extra"}, fallback=fallback),
        ),
        layout="split",
    )


def test_push_data_region_falls_back_while_its_own_dataset_is_errored():
    html = compose_canvas_html(
        _push_split(),
        _ctx(**{
            "push:main": ("active", {"fields": {"a": 1}}, 990.0),
            "push:extra": ("error", {"fields": {"b": 2}}, 600.0),
        }),
    )
    assert 'data-slot="1" data-source-state="error"' in html
    assert 'class="clock-time"' in html
    assert "push_data · error · showing fallback</div>" in html
    assert html.count("fallback-note") == 1
    assert 'class="push-key">b<' not in html
    assert 'class="push-key">a<' in html


def test_push_data_region_keeps_its_rows_while_another_dataset_is_errored():
    html = compose_canvas_html(
        _push_split(),
        _ctx(**{
            "push:main": ("error", {"fields": {"a": 1}}, 600.0),
            "push:extra": ("active", {"fields": {"b": 2}}, 990.0),
        }),
    )
    assert 'data-slot="1" data-source-state="active"' in html
    assert 'class="push-key">b<' in html
    assert "fallback-note" not in html
    assert "clock-time" not in html


# --- Console select and CSS ---


def test_console_has_a_fallback_select_wired_to_the_set_region_fallback_op():
    # U17: the literal FALLBACK_CAPABLE pin moved to the parity test in
    # test_widget_specs.py, which compares the Console array to the server set.
    # U22: the field label is the consumer name for the fallback setting.
    app = (Path(__file__).resolve().parent.parent / "static" / "app.js").read_text()
    assert "<label>If unavailable, show</label>" in app
    assert "type: 'setRegionFallback'" in app


def test_console_fallback_rejection_is_logged_and_reverts_without_a_dedicated_surface():
    app = (Path(__file__).resolve().parent.parent / "static" / "app.js").read_text()
    assert "msg.op === 'setRegionFallback'" in app


def test_widgets_css_defines_the_fallback_note_on_the_state_pill_font_scale():
    css = (Path(__file__).resolve().parent.parent / "static" / "widgets.css").read_text()
    assert ".fallback-note{" in css
    assert "var(--state-pill-font-size)" in css

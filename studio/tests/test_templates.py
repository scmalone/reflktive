from pathlib import Path

import pytest
from studio.scene import Canvas, Region, Scene, Split
from studio.ops import apply_op
from studio.templates import compose_scene_html, compose_canvas_html, compose_scene_thumbnail_html


def test_console_variant_contains_empty_drop_canvas_by_default():
    scene = Scene.default()
    html = compose_scene_html(scene, "A")
    assert "empty-canvas-label" in html
    assert "/static/console.css" in html
    assert "/static/widgets.css" in html


def test_console_variant_contains_one_full_screen_widget():
    scene = apply_op(Scene.default(), {"type": "dropWidget", "widget": "clock", "target": "center"})
    html = compose_scene_html(scene, "A")
    assert 'id="region-0"' in html
    assert "clock-time" in html
    assert 'style="flex:0 0 100%"' in html


def test_workbench_variant_contains_two_regions():
    scene = Scene.default()
    scene = apply_op(scene, {"type": "dropWidget", "widget": "clock", "target": "left"})
    scene = apply_op(scene, {"type": "dropWidget", "widget": "photo", "target": "right"})
    html = compose_scene_html(scene, "B")
    assert 'id="region-0"' in html
    assert 'id="region-1"' in html
    assert "/static/workbench.css" in html


def test_split_percent_reflected_in_region_flex_style():
    scene = Scene.default()
    scene = apply_op(scene, {"type": "dropWidget", "widget": "clock", "target": "left"})
    scene = apply_op(scene, {"type": "dropWidget", "widget": "photo", "target": "right"})
    html = compose_scene_html(scene, "A")
    assert html.count("flex:0 0 50%") == 2


def test_unknown_variant_raises():
    scene = Scene.default()
    with pytest.raises(ValueError):
        compose_scene_html(scene, "Z")


def test_compose_canvas_html_has_regions_and_widgets_css_only():
    scene = apply_op(Scene.default(), {"type": "dropWidget", "widget": "photo", "target": "center"})
    html = compose_canvas_html(scene)
    assert 'id="region-0"' in html
    assert "/static/widgets.css" in html
    assert "console.css" not in html
    assert "workbench.css" not in html
    assert 'class="A"' not in html
    assert 'class="B"' not in html
    assert 'style="width:1280px;height:480px"' in html


# --- S01B: saved-scene thumbnail composition ---


def test_thumbnail_composition_scales_the_full_resolution_render_down():
    scene = apply_op(Scene.default(), {"type": "dropWidget", "widget": "clock", "target": "center"})
    html = compose_scene_thumbnail_html(scene, None, 1280, 480, 320, 120)
    assert 'id="region-0"' in html
    assert "clock-time" in html
    assert "/static/widgets.css" in html
    assert 'width:320px;height:120px' in html  # the outer body is the thumbnail's own size
    assert 'width:1280px;height:480px' in html  # the inner canvas is rendered at full resolution
    assert 'transform:scale(0.25,0.25)' in html


def test_thumbnail_composition_does_not_record_a_failing_widget(monkeypatch):
    import studio.templates as templates

    original = templates.widget_html

    def fake(region, *args, **kwargs):
        if region.widget == "photo":
            raise RuntimeError("boom")
        return original(region, *args, **kwargs)

    monkeypatch.setattr(templates, "widget_html", fake)
    templates._render_failures.clear()
    scene = Scene(canvas=Canvas(), split=Split(), regions=(Region(widget="photo"), None), layout="full")
    html = compose_scene_thumbnail_html(scene, None, 1280, 480, 320, 120)
    assert 'data-render-error="1"' in html  # still draws the placeholder
    assert not templates.render_failed(0)  # but records nothing (record=False)
    templates._render_failures.clear()


def test_thumbnail_composition_uses_the_caller_dimensions_regardless_of_the_scenes_own_canvas():
    scene = Scene(canvas=Canvas(width=99, height=33), split=Split(), regions=(None, None), layout="empty")
    html = compose_scene_thumbnail_html(scene, None, 1280, 480, 320, 120)
    assert "99px" not in html
    assert "33px" not in html
    assert 'width:1280px;height:480px' in html


def test_region_divs_carry_widget_class_and_alignment_attributes():
    scene = apply_op(Scene.default(), {"type": "dropWidget", "widget": "clock", "target": "center"})
    html = compose_canvas_html(scene)
    assert 'class="region widget"' in html
    assert 'data-align-h="center"' in html
    assert 'data-align-v="center"' in html


def test_region_div_reflects_non_default_alignment():
    from dataclasses import replace

    scene = apply_op(Scene.default(), {"type": "dropWidget", "widget": "clock", "target": "center"})
    scene = replace(
        scene, regions=(replace(scene.regions[0], alignH="start", alignV="end"), None)
    )
    html = compose_canvas_html(scene)
    assert 'id="region-0" data-align-h="start" data-align-v="end"' in html


def test_widgets_css_defines_bare_canvas_layout():
    css_path = Path(__file__).resolve().parent.parent / "static" / "widgets.css"
    css = css_path.read_text()
    assert ".canvas{" in css or ".canvas {" in css
    assert ".canvas.horizontal{" in css or ".canvas.horizontal {" in css
    assert ".region{" in css or ".region {" in css
    assert ".divider{" in css or ".divider {" in css


def test_widgets_css_scales_the_clock_from_one_variable():
    css_path = Path(__file__).resolve().parent.parent / "static" / "widgets.css"
    css = css_path.read_text()
    assert ":root{--clock-font-size:" in css
    # U21: the size setting multiplies through --clock-scale (default 1).
    assert ".clock-time{font-size:calc(var(--clock-font-size) * var(--clock-scale, 1))" in css


def test_browser_preview_uses_landscape_panel_aspect_ratio_and_review_scale():
    index = (Path(__file__).resolve().parent.parent / "index.html").read_text()
    assert "width:min(90%,960px)" in index
    assert "aspect-ratio:8/3" in index


def test_studio_defaults_to_console_and_keeps_workbench_as_reference():
    index = (Path(__file__).resolve().parent.parent / "index.html").read_text()
    app = (Path(__file__).resolve().parent.parent / "static" / "app.js").read_text()
    assert 'href="/static/console.css"' in index
    assert 'data-variant="A" aria-pressed="true"' in index
    assert 'data-variant="B" aria-pressed="false"' in index
    assert "const variantQueryNames = { a: 'A', console: 'A', b: 'B', workbench: 'B' }" in app
    assert "url.searchParams.set('variant', 'workbench')" in app


def test_console_canvas_editor_contract_has_flat_strip_and_draft_controls():
    # U22: the grouped palette (Information/Media/Custom) became one flat
    # widget strip; the draft controls live in the canvas under-strip. The
    # drag/replace/remove and save/discard ops are unchanged.
    app = (Path(__file__).resolve().parent.parent / "static" / "app.js").read_text()
    css = (Path(__file__).resolve().parent.parent / "static" / "console.css").read_text()
    assert "const PALETTE_GROUPS" not in app
    # S06: the flat strip became the Add Widget browser (search over the registry).
    assert "function widgetBrowserHTML" in app
    assert "type: 'dropWidget'" in app
    assert "type: 'moveWidget'" in app
    assert "type: 'removeWidget'" in app
    assert "Math.abs(ratio - 0.5) < SPLIT_CENTER_BAND / 2" in app
    assert "type: 'saveScene'" in app
    assert "type: 'discardScene'" in app
    assert ".canvas-drop-zone" in css
    assert ".canvas-widget-hit{z-index:3" in css
    assert "pointer-events:auto" in css
    assert ".palette-card" in css


# --- U4 activity-state markup ---

def _split_weather_ai_usage():
    from studio.scene import Canvas, Region, Split

    return Scene(
        canvas=Canvas(),
        split=Split(),
        regions=(Region(widget="weather"), Region(widget="ai_usage")),
        layout="split",
    )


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


def test_region_div_carries_source_state_after_data_slot():
    scene = apply_op(Scene.default(), {"type": "dropWidget", "widget": "weather", "target": "center"})
    html = compose_canvas_html(scene, _ctx(weather=("active", {}, 990.0)))
    assert 'data-slot="0" data-source-state="active" style="flex:0 0 100%"' in html


def test_idle_source_adds_a_pill_after_the_widget_content():
    scene = apply_op(Scene.default(), {"type": "dropWidget", "widget": "weather", "target": "center"})
    html = compose_canvas_html(scene, _ctx(weather=("idle", {}, 990.0)))
    assert '<div class="state-pill">Idle</div>' in html
    assert html.index("weather-template") < html.index("state-pill")


def test_unavailable_source_replaces_the_widget_content():
    scene = apply_op(Scene.default(), {"type": "dropWidget", "widget": "weather", "target": "center"})
    html = compose_canvas_html(scene, _ctx(weather=("unavailable", {}, 900.0)))
    assert (
        '<div class="w-inner mode-contain"><div class="state-unavailable">'
        '<div class="state-unavailable-title">Unavailable</div>'
        '<div class="state-unavailable-reason">Source unavailable</div></div></div>'
    ) in html
    assert "weather-template" not in html


def test_split_slots_carry_their_own_source_state():
    scene = _split_weather_ai_usage()
    html = compose_canvas_html(
        scene,
        _ctx(weather=("active", {}, 990.0), ai_usage=("unavailable", {}, None)),
    )
    assert 'data-slot="0" data-source-state="active"' in html
    assert 'data-slot="1" data-source-state="unavailable"' in html
    assert "usage-card" not in html
    assert "weather-template" in html


def test_context_without_a_view_keeps_region_markup_identical():
    scene = apply_op(Scene.default(), {"type": "dropWidget", "widget": "clock", "target": "center"})
    assert compose_canvas_html(scene, _ctx(weather=("active", {}, 990.0))) == compose_canvas_html(scene)


# --- U13 render seam: the overlay_html parameter ---


# compose_canvas_html's output for the scene below on base 941eb42, captured
# before the overlay parameter existed. Calling it with no overlay argument
# must keep producing exactly these bytes (the byte-compatibility promise).
_U13_BASE_CANVAS_GOLDEN = (
    '<!doctype html>\n<html><head><meta charset="utf-8">\n'
    '<link rel="stylesheet" href="/static/widgets.css">\n</head><body>\n'
    '<div class="canvas full" style="width:1280px;height:480px">\n'
    '          <div class="region widget" id="region-0" data-align-h="center" '
    'data-align-v="center" data-slot="0" style="flex:0 0 100%">'
    '<div class="photo-frame" data-align-h="center" data-align-v="center">\n'
    '      <img class="w-inner mode-contain" src="sample-photos/nature-mountain-lake.jpg" '
    'alt="Mountain lake">\n    </div></div>\n        </div>\n</body></html>'
)


def _u13_photo_scene():
    return apply_op(Scene.default(), {"type": "dropWidget", "widget": "photo", "target": "center"})


def test_compose_canvas_html_without_an_overlay_is_byte_identical_to_base():
    scene = _u13_photo_scene()
    assert compose_canvas_html(scene) == _U13_BASE_CANVAS_GOLDEN
    assert compose_canvas_html(scene, None) == _U13_BASE_CANVAS_GOLDEN
    assert compose_canvas_html(scene, None, "") == _U13_BASE_CANVAS_GOLDEN


def test_compose_canvas_html_places_the_overlay_inside_the_canvas():
    scene = _u13_photo_scene()
    overlay = '<div class="interrupt-notice">Agent needs input</div>'

    html = compose_canvas_html(scene, None, overlay)

    assert overlay in html
    assert html.index("region-0") < html.index("interrupt-notice")
    assert html.index("interrupt-notice") < html.index("</body>")


def test_compose_canvas_html_places_the_overlay_inside_an_empty_canvas():
    scene = Scene.default()
    overlay = '<div class="work-toast">done</div>'

    html = compose_canvas_html(scene, None, overlay)

    assert overlay in html
    assert html.index("empty-canvas-label") < html.index("work-toast")
    assert html.index("work-toast") < html.index("</body>")


def test_widgets_css_defines_the_interrupt_notice_and_work_toast_overlays():
    css_path = Path(__file__).resolve().parent.parent / "static" / "widgets.css"
    css = css_path.read_text()
    assert ".interrupt-notice{position:absolute;inset:0" in css
    assert ".work-toast{position:absolute" in css
    # Amber accent shared with the sessions waiting highlight.
    assert "#ffb454" in css.split(".interrupt-notice", 1)[1].split("}", 1)[0]


def test_unrecorded_canvas_compose_is_byte_identical_to_the_panel_compose():
    scene = apply_op(Scene.default(), {"type": "dropWidget", "widget": "clock", "target": "center"})
    assert compose_canvas_html(scene, record=False) == compose_canvas_html(scene)

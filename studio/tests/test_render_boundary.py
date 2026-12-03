"""U20 part 1: a raising widget renders a placeholder in its own region.

One raising renderer used to fail the whole compose, so `/render` returned a
500 and the tick screenshotted the error page onto the glass.
"""
import json
import logging

import pytest
from fastapi.testclient import TestClient

import studio.templates as templates
from studio.scene import Canvas, Region, Scene, Split
from studio.server import create_app
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot
from studio.sources.registry import SourceRegistry
from studio.store import SceneStore
from studio.templates import compose_canvas_html


@pytest.fixture(autouse=True)
def _clean_failures():
    getattr(templates, "_render_failures", {}).clear()
    yield
    getattr(templates, "_render_failures", {}).clear()


def _raise_for(monkeypatch, *kinds):
    original = templates.widget_html

    def fake(region, *args, **kwargs):
        if region.widget in kinds:
            raise RuntimeError(f"{region.widget} exploded")
        return original(region, *args, **kwargs)

    monkeypatch.setattr(templates, "widget_html", fake)


def _split(left: Region, right: Region) -> Scene:
    return Scene(canvas=Canvas(), split=Split(), regions=(left, right), layout="split")


def _region_markup(html: str, index: int) -> str:
    start = html.index(f'id="region-{index}"')
    end = html.find('id="region-', start + 1)
    return html[start:] if end == -1 else html[start:end]


def test_raising_widget_renders_placeholder_and_other_region_survives(monkeypatch):
    _raise_for(monkeypatch, "photo")
    html = compose_canvas_html(_split(Region(widget="clock"), Region(widget="photo")))
    left, right = _region_markup(html, 0), _region_markup(html, 1)
    assert "clock-time" in left
    assert "data-render-error" not in left
    assert 'data-render-error="1"' in right
    assert '<div class="state-unavailable-title">Widget error</div>' in right
    assert '<div class="state-unavailable-reason">photo</div>' in right
    assert "exploded" not in html


def test_raising_full_layout_widget_renders_placeholder(monkeypatch):
    _raise_for(monkeypatch, "clock")
    scene = Scene(canvas=Canvas(), split=Split(), regions=(Region(widget="clock"), None), layout="full")
    html = compose_canvas_html(scene)
    assert 'data-render-error="1"' in html
    assert "Widget error" in html


def test_raising_stateful_widget_keeps_source_state_attribute(monkeypatch):
    _raise_for(monkeypatch, "weather")
    context = RenderContext(
        now=1000.0,
        sources={"weather": SourceSnapshot(source_id="weather", state="active", data={}, updated_at=990.0)},
    )
    scene = Scene(canvas=Canvas(), split=Split(), regions=(Region(widget="weather"), None), layout="full")
    html = compose_canvas_html(scene, context)
    assert 'data-source-state="active"' in html
    assert 'data-render-error="1"' in html
    assert '<div class="state-unavailable-reason">weather</div>' in html


def test_raising_fallback_widget_renders_placeholder(monkeypatch):
    _raise_for(monkeypatch, "clock")
    context = RenderContext(
        now=1000.0,
        sources={"weather": SourceSnapshot(source_id="weather", state="error", data={}, updated_at=990.0)},
    )
    scene = Scene(
        canvas=Canvas(), split=Split(),
        regions=(Region(widget="weather", fallback="clock"), None), layout="full",
    )
    html = compose_canvas_html(scene, context)
    assert 'data-render-error="1"' in html
    assert '<div class="state-unavailable-reason">clock</div>' in html
    assert "fallback-note" in html


def test_traceback_logged_once_until_the_region_recovers(monkeypatch, caplog):
    _raise_for(monkeypatch, "photo")
    scene = _split(Region(widget="clock"), Region(widget="photo"))
    with caplog.at_level(logging.DEBUG, logger="studio.templates"):
        compose_canvas_html(scene)
        compose_canvas_html(scene)
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1
    assert "region 1" in errors[0].getMessage() and "photo" in errors[0].getMessage()

    monkeypatch.undo()
    compose_canvas_html(scene)
    assert not templates.render_failed(1)

    _raise_for(monkeypatch, "photo")
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="studio.templates"):
        compose_canvas_html(scene)
    assert len([r for r in caplog.records if r.levelno >= logging.ERROR]) == 1


def test_console_compose_does_not_touch_the_panel_record(monkeypatch):
    from studio.templates import compose_scene_html

    _raise_for(monkeypatch, "photo")
    html = compose_scene_html(_split(Region(widget="clock"), Region(widget="photo")), "A")
    assert 'data-render-error="1"' in html
    assert not templates.render_failed(1)


def test_shrinking_layout_drops_records_for_removed_slots(monkeypatch):
    _raise_for(monkeypatch, "photo")
    compose_canvas_html(_split(Region(widget="clock"), Region(widget="photo")))
    assert templates.render_failed(1)
    full = Scene(canvas=Canvas(), split=Split(), regions=(Region(widget="clock"), None), layout="full")
    compose_canvas_html(full)
    assert not templates.render_failed(1)


def test_env_switch_injects_a_failure_for_the_named_kind(monkeypatch):
    monkeypatch.setenv("THERMALRIGHT_TEST_RAISE_WIDGET", "photo")
    html = compose_canvas_html(_split(Region(widget="clock"), Region(widget="photo")))
    assert 'data-render-error="1"' in _region_markup(html, 1)
    assert "data-render-error" not in _region_markup(html, 0)


def _app(tmp_path, scene_dict):
    (tmp_path / "slots.json").write_text(
        json.dumps({"active": 1, "slots": [scene_dict] * 4})
    )
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    app = create_app(
        store,
        render_hook=lambda: b"fake-png",
        source_registry=SourceRegistry(clock=lambda: 1000.0),
        rules_path=None,
        scene_tick_seconds=0,
    )
    return TestClient(app, base_url="http://127.0.0.1")


SPLIT_CLOCK_PHOTO = {
    "layout": "split",
    "regions": [{"widget": "clock", "settings": {}}, {"widget": "photo", "settings": {}}],
}


def test_render_endpoint_returns_200_when_one_widget_raises(tmp_path, monkeypatch):
    _raise_for(monkeypatch, "photo")
    client = _app(tmp_path, SPLIT_CLOCK_PHOTO)
    response = client.get("/render")
    assert response.status_code == 200
    assert "clock-time" in response.text
    assert 'data-render-error="1"' in response.text


def test_why_reports_render_error_for_the_last_compose(tmp_path, monkeypatch):
    _raise_for(monkeypatch, "photo")
    client = _app(tmp_path, SPLIT_CLOCK_PHOTO)
    client.get("/render")
    rows = client.get("/why").json()["regions"]
    assert [row["render_error"] for row in rows] == [False, True]


def _thumb_app(tmp_path, scene_dict, hook=None):
    (tmp_path / "slots.json").write_text(
        json.dumps({"active": 1, "slots": [scene_dict] + [None] * 3})
    )
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    app = create_app(
        store,
        render_hook=lambda: b"fake-png",
        editor_frame_hook=hook or (lambda markup, width, height: b"\x89PNG-thumb"),
        source_registry=SourceRegistry(clock=lambda: 1000.0),
        rules_path=None,
        scene_tick_seconds=0,
    )
    return TestClient(app, base_url="http://127.0.0.1")


def test_a_failing_saved_slot_thumbnail_does_not_touch_the_panel_render_boundary(tmp_path, monkeypatch):
    """A saved scene whose widget raises answers `unavailable` (503), never
    a 500 and never an `available` screenshot of the placeholder (S01B
    correction round 1: a widget failure must not be served as a successful
    thumbnail), and leaves `/why`'s render-error boundary, which only the
    panel compose (`record=True`) ever writes, untouched."""
    _raise_for(monkeypatch, "photo")
    client = _thumb_app(tmp_path, {"layout": "full", "regions": [{"widget": "photo", "settings": {}}, None]})

    before = client.get("/why").json()["regions"]
    assert before[0]["render_error"] is False  # nothing has composed with record=True yet

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
    revision = initial["sceneSlots"]["thumbnails"][0]["revision"]
    response = client.get(f"/scene-thumbnails/1?revision={revision}")
    assert response.status_code == 503  # unavailable, never a 500 and never an invented placeholder image

    after = client.get("/why").json()["regions"]
    assert after[0]["render_error"] is False  # the thumbnail's failure was never recorded


def test_unrecorded_compose_leaves_the_panel_failure_record_alone(monkeypatch):
    """The editor preview composes drafts with `record=False`: it neither
    writes nor clears what `/why` reports about the glass."""
    _raise_for(monkeypatch, "photo")
    scene = _split(Region(widget="clock"), Region(widget="photo"))

    html = compose_canvas_html(scene, record=False)
    assert 'data-render-error="1"' in _region_markup(html, 1)  # still draws the placeholder
    assert not templates.render_failed(1)  # but records nothing

    compose_canvas_html(scene)  # the panel compose records the failure
    assert templates.render_failed(1)

    full = Scene(canvas=Canvas(), split=Split(), regions=(Region(widget="clock"), None), layout="full")
    compose_canvas_html(full, record=False)  # a healthy, smaller draft
    assert templates.render_failed(1)  # the panel's record is not pruned or cleared

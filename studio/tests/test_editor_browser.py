"""Browser smoke test: the Open canvas editor the way the owner uses it.

Each test starts one in-process Studio on a free port with a temporary data
directory, drives it with real Chromium, and renders with the real renderer.
The panel sender is a counting sink, never hardware, and no test touches
canonical Studio (port 8910). The Python tests check the server; these check
that the editor scripts load without errors and that its controls reach the server.

Needs Playwright's Chromium (`python -m playwright install chromium`); the
video test also needs FFmpeg and skips without it. Deeper editor scenarios
live in `scripts/acceptance-studio-open-canvas-browser.py`, which CI runs.
"""
from __future__ import annotations

import json
import os
import socket
import threading
import time
from datetime import datetime
from pathlib import Path

import httpx
import pytest
import uvicorn

from studio import render, sandbox_browser
from studio.media import MediaStaging
from studio.scene import Region
from studio.server import create_app
from studio.store import SceneStore
from studio.templates import compose_preview_region_html
from studio.video import VideoError, decoder_readiness

playwright_api = pytest.importorskip("playwright.sync_api")

WAIT_MS = 15_000


class Sink:
    """Counts frames the panel sender would have sent."""

    def __init__(self) -> None:
        self.frames: list[bytes] = []
        self.lock = threading.Lock()

    def send(self, frame: bytes) -> None:
        with self.lock:
            self.frames.append(frame)

    def count(self) -> int:
        with self.lock:
            return len(self.frames)


class FakeVideo:
    """Stands in for the FFmpeg decoder once a clip is staged."""

    frame = b"\xff\xd8synthetic-browser-test\xff\xd9"

    def __init__(self, *args, **kwargs) -> None:
        self.closed = False

    def next_frame(self) -> bytes:
        if self.closed:
            raise VideoError("stream closed")
        time.sleep(0.03)
        return self.frame

    def close(self) -> None:
        self.closed = True


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _seed_two_scenes(data) -> None:
    """Slot 1: a clock. Slot 2: weather. Slot 1 is on display."""
    def scene(widget: str) -> dict:
        return {
            "canvas": {"width": 1280, "height": 480},
            "split": {"orientation": "vertical", "percent": 50},
            "regions": [{"widget": widget, "sizeMode": "contain", "alignH": "center",
                         "alignV": "center", "photoIndex": 0, "settings": {}}, None],
            "layout": "full",
        }
    (data / "slots.json").write_text(json.dumps({
        "active": 1, "revision": 0, "slots": [scene("clock"), scene("weather"), None, None],
    }))


def _seed_preview_scenes(data) -> None:
    """Slot 1: system health, full width. Slot 2: sessions left, clock right.
    Both previewable kinds and one that has no safe example are on screen."""
    def region(widget: str) -> dict:
        return {"widget": widget, "sizeMode": "contain", "alignH": "center",
                "alignV": "center", "photoIndex": 0, "settings": {}}

    def scene(regions: list, layout: str) -> dict:
        return {
            "canvas": {"width": 1280, "height": 480},
            "split": {"orientation": "vertical", "percent": 50},
            "regions": regions + [None] * (2 - len(regions)),
            "layout": layout,
        }
    (data / "slots.json").write_text(json.dumps({
        "active": 1, "revision": 0,
        "slots": [scene([region("system_health")], "full"),
                  scene([region("sessions"), region("clock")], "split"),
                  None, None],
    }))


class Studio:
    def __init__(self, base: str, data, sink: Sink) -> None:
        self.base = base
        self.data = data
        self.sink = sink

    def wait_for_sink(self, condition, message: str, timeout: float = 8.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.sink.lock:
                if condition(self.sink.frames):
                    return
            time.sleep(0.05)
        raise AssertionError(message)

    def wait_for_frames(self, before: int) -> None:
        self.wait_for_sink(lambda frames: len(frames) > before, "no frame reached the panel sender")


@pytest.fixture(scope="module")
def browser():
    # The macOS sandbox needs single-process Chromium; elsewhere this is
    # a normal launch. The suite-wide conftest turns the flag off for stubs.
    in_sandbox = bool(os.environ.get("SANDBOX_RUNTIME"))
    previous = sandbox_browser.IN_SANDBOX
    sandbox_browser.IN_SANDBOX = in_sandbox
    try:
        with playwright_api.sync_playwright() as playwright:
            try:
                launched = sandbox_browser.launch(playwright)
            except Exception as exc:
                pytest.skip(f"Chromium is not available: {exc}")
            yield launched
            launched.close()
    finally:
        sandbox_browser.IN_SANDBOX = previous
        render.shutdown()


def _show_observatory_widget(page, region, width_percent, context=None):
    css = (Path(__file__).resolve().parents[1] / "static" / "widgets.css").read_text()
    markup = compose_preview_region_html(region, context, width_percent)
    page.set_content(markup.replace(
        '<link rel="stylesheet" href="/static/widgets.css">', f"<style>{css}</style>"
    ))
    root = page.locator("#region-0")
    assert root.bounding_box()["width"] == 1280 * width_percent / 100
    assert root.bounding_box()["height"] == 480
    return root


def _assert_inside(element, container):
    inner, outer = element.bounding_box(), container.bounding_box()
    assert inner["x"] >= outer["x"] and inner["y"] >= outer["y"], (inner, outer)
    assert inner["x"] + inner["width"] <= outer["x"] + outer["width"], (inner, outer)
    assert inner["y"] + inner["height"] <= outer["y"] + outer["height"], (inner, outer)


def test_weather_photo_credits_clear_the_forecast(observatory_page):
    from studio.sources.context import RenderContext
    from studio.sources.model import SourceSnapshot

    now = datetime(2026, 12, 12, 18, 18).timestamp()
    data = {
        "place": "Gary, Indiana, United States", "provider": "open-meteo", "timezone": "America/Chicago",
        "observed_at": now - 180, "temperature": 50.8, "condition": "clear", "feels_like": 41.7,
        "humidity_pct": 62, "wind_mph": 15.1, "uv_index": 2.3,
        "forecast": [{"date": f"2026-12-{day}", "condition": "rain", "high": 53.8, "low": 34.6}
                     for day in range(12, 17)],
        "locale_photo": {
            "key": "a" * 64, "artist": "WeaponizingArchitecture", "license": "CC BY-SA 4.0",
            "license_url": "https://creativecommons.org/licenses/by-sa/4.0",
            "source": "https://commons.wikimedia.org/wiki/File:Gary,_Indiana_(2022).jpg",
        },
    }
    context = RenderContext(now=now, sources={"weather": SourceSnapshot("weather", "active", data=data)})
    for width in (50, 100):
        root = _show_observatory_widget(observatory_page, Region(widget="weather"), width, context)
        footer = root.locator(".reading-time")
        forecast = root.locator(".forecast").bounding_box()
        current = root.locator(".current").bounding_box()
        assert current["y"] + current["height"] + 8 <= forecast["y"]
        assert forecast["y"] + forecast["height"] + 8 <= footer.bounding_box()["y"]
        _assert_inside(footer, root)
        _assert_inside(root.locator(".forecast .low").last, root.locator(".forecast"))
        assert footer.locator(".photo-credit").get_by_text("CC BY-SA 4.0").is_visible()


@pytest.fixture
def observatory_page(browser, monkeypatch):
    monkeypatch.setattr(sandbox_browser, "IN_SANDBOX", bool(os.environ.get("SANDBOX_RUNTIME")))
    page = sandbox_browser.new_page(browser, viewport={"width": 1280, "height": 480})
    yield page
    page.close()


def test_observatory_clock_fits_at_size_limits(observatory_page, monkeypatch):
    from studio.widget_specs import WIDGET_SPECS
    from studio.widgets import clock

    class FixedTime(datetime):
        @classmethod
        def now(cls):
            return cls(2026, 9, 28, 23, 58, 59)

    monkeypatch.setattr(clock, "datetime", FixedTime)
    styles = next(field.choices for field in WIDGET_SPECS["clock"].settings if field.key == "style")
    page = observatory_page
    for width in (100, 50):
        for style in styles:
            for size, clock_format in ((200, "24h"), (200, "12h"), (40, "12h")):
                region = Region(widget="clock", settings={
                    "style": style, "size": size, "format": clock_format,
                    "label": "W" * 40, "showSeconds": True, "showDate": True,
                })
                root = _show_observatory_widget(page, region, width)
                assert root.locator(".clock-label").text_content() == "W" * 40
                assert root.locator(".clock-seconds").text_content() == ":59"
                date = "Monday, September 28" if width == 100 else "Mon, Sep 28"
                assert root.locator(".obs-meta").text_content() == date
                for item in root.locator(".clock-label, .clock-time, .clock-seconds, .clock-ampm").all():
                    _assert_inside(item, root.locator(".obs-body"))
                    assert item.evaluate("el => parseFloat(getComputedStyle(el).fontSize)") >= 16
                _assert_inside(root.locator(".obs-meta"), root.locator(".obs-head"))
                assert root.locator(".clock-label").evaluate("el => el.scrollHeight === el.clientHeight")
        lone_times = []
        for size in (40, 100, 200):
            root = _show_observatory_widget(page, Region(widget="clock", settings={
                "size": size, "format": "24h", "showSeconds": False, "showDate": False,
            }), width)
            time_text = root.locator(".clock-time")
            _assert_inside(time_text, root.locator(".obs-body"))
            lone_times.append(time_text.bounding_box()["height"])
        assert lone_times[0] < lone_times[1] < lone_times[2]


def test_observatory_sessions_pills_fit_with_long_names(observatory_page):
    from studio.tests.test_sessions_half import _ctx, _row

    statuses = ("waiting on input", "working", "done", "ended")
    page = observatory_page
    for width in (100, 50):
        for count in (3, 12):
            rows = [
                _row(f"Investigate rendering with a very long session title {i}", statuses[i % 4])
                for i in range(count)
            ]
            region = Region(widget="sessions", settings={"maxRows": count})
            root = _show_observatory_widget(page, region, width, _ctx(rows))
            assert root.locator(".session-row").count() == (min(5, count) if width == 50 else count)
            visible_statuses = set(statuses[:3] if count == 3 else statuses)
            if width == 50 and count > 5:
                visible_statuses = {"waiting on input", "working"}
                assert root.locator(".session-more").text_content() == f"+{count - 5} more"
            assert set(root.locator(".session-status").all_text_contents()) == visible_statuses
            for row in root.locator(".session-row").all():
                pill = row.locator(".session-status")
                name = row.locator(".session-name")
                _assert_inside(pill, row)
                _assert_inside(name, row)
                assert pill.evaluate("el => parseFloat(getComputedStyle(el).fontSize)") >= 18
                assert name.evaluate("el => el.scrollHeight === el.clientHeight")
                if width == 50:
                    assert name.bounding_box()["y"] + name.bounding_box()["height"] <= pill.bounding_box()["y"]
                else:
                    assert name.bounding_box()["x"] + name.bounding_box()["width"] <= pill.bounding_box()["x"]


@pytest.mark.parametrize("width", (100, 50))
def test_push_data_stressed_rows_fit(observatory_page, width):
    from studio.tests.test_push_data import push_ctx

    keys = [f"metric_{i:02}_with_a_long_name" for i in range(15)]
    fields = {key: "Build is ready on all workers. " * 9 for key in keys}
    region = Region(widget="push_data", settings={
        "maxRows": 12, "title": "Build farm",
    })
    root = _show_observatory_widget(
        observatory_page, region, width, push_ctx({"title": "Incoming title", "fields": fields})
    )
    assert root.locator(".push-title").text_content() == "Build farm"
    rows = root.locator(".push-row:visible").all()
    assert 0 < len(rows) <= 12
    if width == 50:
        assert len(rows) < 12
        assert rows[-1].locator(".push-value").evaluate("el => getComputedStyle(el).fontSize") == "16px"
    more = root.locator(".push-more")
    assert more.text_content() == f"+{15 - len(rows)} more"
    _assert_inside(more, root)
    bottom = 0
    for row, key in zip(rows, keys):
        _assert_inside(row, root)
        box = row.bounding_box()
        assert box["y"] >= bottom
        bottom = box["y"] + box["height"]
        assert row.locator(".push-key").text_content() == key
        assert row.locator(".push-value").text_content() == fields[key]
        for text in row.locator(".push-key, .push-value").all():
            _assert_inside(text, row)
            assert text.evaluate("""el => el.scrollWidth <= el.clientWidth &&
                el.scrollHeight <= el.clientHeight && parseFloat(getComputedStyle(el).fontSize) >= 16""")
        assert row.locator(".push-key").evaluate("""el => {
            const range = document.createRange();
            range.selectNodeContents(el);
            return range.getClientRects().length === 1;
        }""")


@pytest.mark.parametrize("width", (100, 50))
@pytest.mark.parametrize("needs_wrap", (False, True))
def test_sports_next_opponent_fits(observatory_page, width, needs_wrap):
    from studio.tests.test_sports_scores import DAY, ctx, payload, team

    opponent = "Demo Timberwolves of Minnesota"
    if needs_wrap:
        opponent = " ".join([opponent] * 4)
    next_game = {"start": DAY, "opponent": opponent, "opponent_abbr": "MIN"}
    data = payload([team("phx", "Suns", "basketball", next=next_game)])
    root = _show_observatory_widget(observatory_page, Region(widget="sports_scores"), width, ctx(data=data))
    line = root.locator(".sports-next .sports-line" if width == 100 else ".sports-off .sports-meta")
    assert f"at {opponent}" in line.text_content()
    _assert_inside(line, root)
    assert line.evaluate("""el => el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight &&
        getComputedStyle(el).textOverflow !== 'ellipsis' &&
        parseFloat(getComputedStyle(el).fontSize) >= 16""")

    if needs_wrap:
        assert line.get_attribute("data-wrap") == ""
        assert line.evaluate("el => getComputedStyle(el).fontSize") == "16px"
    else:
        assert line.get_attribute("data-wrap") is None


@pytest.mark.parametrize("width", (100, 50))
@pytest.mark.parametrize(("kind", "copy"), (
    ("video", "Video plays in Takeover mode"),
    ("video_stream", "Live streaming is unavailable"),
    ("plugin", "Custom plugins are unavailable"),
))
def test_media_placeholder_copy(observatory_page, width, kind, copy):
    root = _show_observatory_widget(observatory_page, Region(widget=kind), width)
    label = root.locator(".media-placeholder > div").last
    assert label.text_content() == copy
    assert root.get_by_text("LIVE", exact=True).count() == 0
    _assert_inside(label, root)


@pytest.fixture
def studio(tmp_path, monkeypatch, request):
    monkeypatch.setattr(sandbox_browser, "IN_SANDBOX", bool(os.environ.get("SANDBOX_RUNTIME")))
    data = tmp_path / "data"
    data.mkdir()
    if getattr(request, "param", None) == "two_scenes":
        _seed_two_scenes(data)
    if getattr(request, "param", None) == "preview_scenes":
        _seed_preview_scenes(data)
    if getattr(request, "param", None) == "schedule_rule":
        (data / "rules.json").write_text(json.dumps({
            "rules": [
                {"if": {"time": {"start": "09:00", "end": "17:00",
                                 "days": ["mon", "tue", "wed", "thu", "fri"]}},
                 "show": 2}
            ]
        }))
    if getattr(request, "param", None) == "old_alignment":
        scene = {"canvas": {"width": 1280, "height": 480},
                 "split": {"orientation": "vertical", "percent": 50},
                 "regions": [{"widget": "photo", "sizeMode": "contain", "alignH": "start",
                              "alignV": "end", "photoIndex": 0, "settings": {}}, None],
                 "layout": "full"}
        (data / "slots.json").write_text(json.dumps(
            {"active": 1, "revision": 0, "slots": [scene, None, None, None]}))
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(data))
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    sink = Sink()

    def editor_hook(markup: str, width: int, height: int) -> bytes:
        markup = markup.replace("<head>", f'<head><base href="{base}/">', 1)
        return render.render_html_to_png(markup, width, height)

    app = create_app(
        SceneStore(path=data / "scene.json"),
        frame_sender=sink,
        render_hook=lambda: render.render_url_to_png(base + "/render", 1280, 480),
        editor_frame_hook=editor_hook,
        video_stream_factory=FakeVideo,
        media_staging=MediaStaging(root=data / "staged"),
        sources=[],
        scene_tick_seconds=0,
        rules_path=data / "rules.json",
        feedback_dir=data / "feedback",
        providers_state_path=data / "providers-state.json",
    )
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started, "the test Studio did not start"
    try:
        yield Studio(base, data, sink)
    finally:
        # Let an in-flight frame operation finish before closing the port.
        time.sleep(0.3)
        server.should_exit = True
        thread.join(timeout=10)


@pytest.fixture
def page(browser, studio):
    """The editor page, loaded and connected. Fails the test on any page
    error or console error."""
    errors: list[str] = []
    tab = sandbox_browser.new_page(browser, viewport={"width": 1440, "height": 1000})
    tab.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
    tab.on("console", lambda msg: errors.append(f"console: {msg.text}") if msg.type == "error" else None)
    tab.goto(studio.base + "/", wait_until="load")
    tab.wait_for_function("() => !!document.querySelector('.open-canvas') && !!scene && !!editorSrc",
                          timeout=WAIT_MS)
    # A test that drives a request the server refuses on purpose names the
    # console line Chromium logs for it; anything else is still a failure.
    tab.expected_console_errors = []
    yield tab
    tab.close()
    assert [e for e in errors if not any(s in e for s in tab.expected_console_errors)] == []


def wait(tab, expression: str) -> None:
    tab.wait_for_function(expression, timeout=WAIT_MS)


def test_a_fresh_install_opens_an_empty_canvas_with_nothing_to_undo(page):
    assert page.evaluate("() => scene.layout") == "empty"
    assert page.evaluate("() => editorSrc.startsWith('data:image/')") is True
    assert page.evaluate("() => document.getElementById('ocUndo').disabled") is True


def test_placing_a_widget_reaches_the_panel_and_undo_restores_the_empty_scene(page, studio):
    before = studio.sink.count()
    page.click("[data-oc-layout-full]")
    page.click('[data-oc-pick="clock"]')
    wait(page, "() => scene.layout === 'full' && scene.regions[0]?.widget === 'clock'")
    # The canvas shows the draft's own render, and the frame reaches the panel.
    wait(page, "() => !!editorSrc && document.getElementById('preview')?.src === editorSrc")
    studio.wait_for_frames(before)
    assert "clock" in httpx.get(studio.base + "/render").text

    page.click("#ocUndo")
    wait(page, "() => scene.layout === 'empty'")


def test_a_setting_edit_saves_and_survives_a_reload(page, studio):
    page.click("[data-oc-layout-full]")
    page.click('[data-oc-pick="clock"]')
    wait(page, "() => scene.regions[0]?.widget === 'clock'")
    page.click('[data-oc-region="0"]')
    label = page.locator('[data-oc-setting][data-setting-key="label"]')
    label.fill("Kitchen")
    label.press("Tab")
    wait(page, "() => scene.regions[0].settings.label === 'Kitchen'")

    page.reload(wait_until="load")
    wait(page, "() => !!scene && scene.regions[0]?.settings.label === 'Kitchen'")
    assert SceneStore(path=studio.data / "scene.json").scene.regions[0].settings["label"] == "Kitchen"


@pytest.mark.parametrize("studio", ["two_scenes"], indirect=True)
def test_choosing_another_scene_switches_the_display_and_undo_switches_back(page, studio):
    wait(page, "() => sceneSlots.active === 1 && scene.regions[0]?.widget === 'clock'")
    before = studio.sink.count()
    assert page.locator("#ocScene").is_visible()
    page.select_option("#ocScene", "2")
    wait(page, "() => sceneSlots.selected === 2 && sceneSlots.active === 2 && displayedSlot() === 2")
    studio.wait_for_frames(before)
    assert "weather" in httpx.get(studio.base + "/render").text

    page.click("#ocUndo")
    wait(page, "() => sceneSlots.active === 1 && displayedSlot() === 1")


def test_a_video_plays_on_the_panel_and_stop_returns_to_the_scene(page, studio):
    if not decoder_readiness()["ready"]:
        pytest.skip("FFmpeg is not installed")
    page.click("[data-oc-layout-full]")
    page.click('[data-oc-pick="clock"]')
    wait(page, "() => scene.regions[0]?.widget === 'clock'")

    upload = httpx.post(studio.base + "/video-source", files={
        "file": ("clip.mp4", b"synthetic-video", "video/mp4"),
    })
    assert upload.status_code == 200, upload.text
    page.evaluate("op => sendOp(op)", {"type": "startVideo", "media_id": upload.json()["media_id"]})
    wait(page, "() => video.state === 'playing' && !!document.getElementById('ocStopVideo')")
    studio.wait_for_sink(lambda frames: FakeVideo.frame in frames,
                         "no video frame reached the panel sender")

    page.click("#ocStopVideo")
    wait(page, "() => video.state !== 'playing'")
    studio.wait_for_sink(lambda frames: frames[-1] != FakeVideo.frame,
                         "Stop left the video frame on the panel")


@pytest.mark.parametrize("studio", ["schedule_rule"], indirect=True)
def test_a_schedule_rule_renders_in_the_behavior_list(page):
    page.click(".oc-menu summary")
    page.click("#debugSwitch")
    page.click('[data-space-go="behavior"]')
    page.get_by_role("heading", name="Automation", exact=True).wait_for()
    page.locator(".rule-list").wait_for()
    text = page.locator(".rule-list").inner_text()
    assert "09:00-17:00" in text
    assert "Mon, Tue, Wed, Thu, Fri" in text
    assert "Show Scene B" in text


def test_markup_overlay_saves_an_annotated_preview(page, studio):
    page.click("[data-oc-layout-full]")
    page.click('[data-oc-pick="clock"]')
    wait(page, "() => scene.regions[0]?.widget === 'clock'")
    wait(page, "() => { const p = document.getElementById('preview'); return !!p && !p.hidden && !!p.src && p.src.startsWith('data:image/'); }")
    page.click("[data-oc-markup]")
    page.locator(".oc-markup-modal").wait_for(state="visible")
    wait(page, "() => { const img = document.querySelector('[data-markup-image]'); return !!img && img.complete && img.naturalWidth > 0; }")
    box = page.locator("[data-markup-canvas]").bounding_box()
    page.mouse.move(box["x"] + 30, box["y"] + 30)
    page.mouse.down()
    page.mouse.move(box["x"] + 160, box["y"] + 80, steps=6)
    page.mouse.up()
    page.click("[data-markup-save]")
    wait(page, "() => (document.querySelector('[data-markup-status]')?.textContent || '').includes('Saved')")
    saved = list((studio.data / "feedback").glob("markup-*.png"))
    assert len(saved) == 1
    assert saved[0].read_bytes().startswith(b"\x89PNG")
    assert saved[0].with_suffix(".json").is_file()


def test_advanced_mode_menus_spaces_and_drawers_open_and_close(page):
    page.click(".oc-menu summary")
    page.click("#debugSwitch")
    wait(page, "() => !!document.querySelector('.console')")

    # The settings gear opens the Advanced pocket with the Why section.
    page.click("#settingsGear")
    page.click("#advancedOpen")
    pocket = page.locator(".advanced-pocket")
    pocket.wait_for(state="visible")
    # The Why section fills in once /why answers.
    wait(page, "() => document.querySelector('.advanced-pocket').textContent.includes('Why is this showing?')")
    page.click("#advancedClose")
    pocket.wait_for(state="hidden")

    # The truth bar opens and closes the Why drawer.
    page.click("#truthWhy")
    page.locator(".why-drawer").wait_for(state="visible")
    page.click("#whyClose")
    page.locator(".why-drawer").wait_for(state="detached")

    # Each space renders its own view and Studio comes back.
    page.click('[data-space-go="behavior"]')
    page.get_by_role("heading", name="Automation", exact=True).wait_for()
    page.click('[data-space-go="system"]')
    page.locator("#systemHeading").wait_for()
    page.click('[data-space-go="sources"]')
    page.get_by_role("heading", name="Sources", exact=True).wait_for()
    page.click('[data-space-go="studio"]')
    wait(page, "() => activeSpace === 'studio' && !!document.querySelector('.scenes')")

    # At a narrow width the Inspector is a drawer that Escape closes.
    page.set_viewport_size({"width": 1000, "height": 900})
    page.click("#inspectorToggle")
    wait(page, "() => inspectorOpen && inspectorDrawer() !== null")
    page.keyboard.press("Escape")
    wait(page, "() => !inspectorOpen")

    page.click("#debugSwitch")
    wait(page, "() => !!document.querySelector('.open-canvas')")


def test_a_failing_provider_list_does_not_spin_the_sources_space(page):
    # A 200 with a body that is not JSON fails response.json() without a
    # browser console error, so the page fixture's error check stays clean.
    page.route("**/providers", lambda route: route.fulfill(
        status=200, body="providers unavailable", content_type="text/plain"))
    page.click('[data-oc-space="sources"]')
    wait(page, "() => !!document.querySelector('[data-space-view=\"sources\"]')")
    renders = page.evaluate("""async () => {
        const original = window.render;
        let calls = 0;
        window.render = function (...args) { calls += 1; return original.apply(this, args); };
        await new Promise(resolve => setTimeout(resolve, 900));
        window.render = original;
        return calls;
    }""")
    assert renders < 20, f"the Sources space re-rendered {renders} times in 0.9 s"
    assert page.evaluate("() => providerListFailed") is True


# --- Widget editor pass (2026-12-05) ---------------------------------------

def place(page, kind: str) -> None:
    """Full display, then the widget from Add widget, selected."""
    page.click("[data-oc-layout-full]")
    page.click(f'[data-oc-pick="{kind}"]')
    wait(page, f"() => scene.regions[0]?.widget === '{kind}'")


def setting(page, key: str):
    return page.evaluate("key => scene.regions[0].settings[key]", key)


def pressed(page, selector: str) -> bool:
    return page.locator(selector).get_attribute("aria-pressed") == "true"


def saved_note_visible(page) -> bool:
    return page.locator(".oc-saved:not([hidden])").count() > 0


def test_no_alignment_or_more_settings_anywhere_in_the_everyday_panels(page):
    for kind in ("clock", "weather", "system_health", "timer", "photo", "news"):
        if kind == "clock":
            place(page, kind)
        else:
            page.click("[data-oc-replace]")
            page.click(f'[data-oc-pick="{kind}"]')
            wait(page, f"() => scene.regions[0]?.widget === '{kind}'")
        text = page.locator(".oc-selected").inner_text().lower()
        assert "more settings" not in text and "alignment" not in text
        assert page.locator(".oc-more, [data-oc-more]").count() == 0
        assert page.locator("[data-oc-region-field='alignH'], [data-oc-region-field='alignV']").count() == 0


def test_quick_start_cards_give_way_to_settings_below_the_preview(page):
    page.set_viewport_size({"width": 1280, "height": 800})
    names = page.locator(".oc-shelf-card strong").all_inner_texts()
    assert names == ["Weather", "Clock", "Timer", "Photo", "System health"]
    place(page, "clock")
    assert page.locator(".oc-shelf").count() == 0
    for width, height in ((1280, 800), (1440, 960), (1024, 768), (640, 900), (390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        settings = page.locator(".oc-selected").bounding_box()
        canvas = page.locator(".oc-canvas-card").bounding_box()
        preview = page.locator(".oc-preview-wrap").bounding_box()
        gap = settings["y"] - (canvas["y"] + canvas["height"])
        assert 0 <= gap <= 16
        assert abs(settings["x"] - canvas["x"]) <= 1
        assert abs(settings["width"] - canvas["width"]) <= 1
        assert abs(canvas["height"] - preview["height"]) <= 1
        assert abs(preview["height"] - preview["width"] * 3 / 8) <= 1
        assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
        assert page.evaluate("() => document.documentElement.scrollTop") == 0
        size = page.get_by_role("group", name="Size", exact=True).bounding_box()
        assert size["y"] + size["height"] <= height
    page.click("#ocUndo")
    wait(page, "() => scene.layout === 'empty'")
    assert page.locator(".oc-shelf").count() == 1


def test_top_bar_has_full_and_split_buttons_and_a_more_menu(page):
    assert page.locator("[data-oc-layout-full]").is_visible() and page.locator("[data-oc-layout-split]").is_visible()
    assert page.locator("#ocLayout").count() == 0
    assert page.locator(".oc-titlebar > .oc-titlebar-actions > button[data-oc-space='sources']").is_visible()
    page.click(".oc-menu summary")
    assert page.locator(".oc-menu-list button[data-oc-space='sources']").count() == 0
    assert page.locator(".oc-menu-list button[data-oc-space='behavior']").is_visible()
    assert page.locator(".oc-menu-list #debugSwitch").count() == 1
    # A fresh install shows no Scene control; the Add widget card carries the first action.
    assert page.locator("#ocScene").count() == 0 and page.locator("#ocAddWidget").is_visible()
    assert page.locator(".oc-add-card").is_visible() and "Add widget" in page.locator(".oc-add-card").inner_text()
    page.click("[data-oc-layout-split]")
    page.locator(".oc-chooser").wait_for(state="visible")  # splitting opens Add widget for the new half


def test_clock_panel_choices_show_their_selection_and_save(page):
    place(page, "clock")
    page.click('[data-oc-region="0"]')
    assert page.locator(".oc-selected-title h2").inner_text() == "Clock"
    assert page.locator(".oc-selected-title span").inner_text() == "Full display"
    assert page.locator("[data-oc-replace]").inner_text() == "Change widget"
    assert page.locator("[data-oc-card]").count() == 7
    assert pressed(page, '[data-oc-card][data-card-value="Standard"]')
    page.click('[data-oc-card][data-card-value="CRT scanline"]')
    wait(page, "() => scene.regions[0].settings.style === 'CRT scanline'")
    wait(page, "() => document.querySelector('[data-oc-card][data-card-value=\"CRT scanline\"]').getAttribute('aria-pressed') === 'true'")
    assert saved_note_visible(page)
    assert pressed(page, '[data-setting-key="format"][data-value="12h"]')
    page.click('[data-setting-key="format"][data-value="24h"]')
    wait(page, "() => scene.regions[0].settings.format === '24h'")
    assert pressed(page, '[data-setting-key="format"][data-value="24h"]')
    assert pressed(page, '[data-setting-key="size"][data-value="100"]')
    page.click('[data-setting-key="size"][data-value="140"]')
    wait(page, "() => scene.regions[0].settings.size === 140")
    labels = page.locator('[data-setting-key="size"]').all_inner_texts()
    assert labels == ["Small", "Medium", "Large", "Extra large"]
    sw = page.locator('[data-oc-switch][data-setting-key="showSeconds"]')
    assert sw.get_attribute("aria-checked") == "true"
    sw.click()
    wait(page, "() => scene.regions[0].settings.showSeconds === false")
    assert sw.get_attribute("aria-checked") == "false"
    title = page.locator('input[data-setting-key="label"]')
    assert title.get_attribute("placeholder") == "Optional"
    assert page.get_by_role("textbox", name="Title", exact=True).count() == 1
    assert page.locator("#oc-fallback-0").count() == 0  # fallback only for outside services


def test_clock_size_that_matches_no_button_shows_the_nearest_without_rewriting(page):
    place(page, "clock")
    page.evaluate("() => sendOp({type: 'setWidgetSetting', region: 0, key: 'size', value: 150})")
    wait(page, "() => scene.regions[0].settings.size === 150")
    assert pressed(page, '[data-setting-key="size"][data-value="140"]')
    assert setting(page, "size") == 150


def test_weather_panel_location_prompt_styles_and_austin_scenery(page):
    place(page, "weather")
    page.locator("[data-oc-weather-location]").first.wait_for(state="visible")
    assert page.locator("[data-oc-weather-location]").first.inner_text() == "Set your location"
    assert page.locator('[data-setting-key="scenery"]').count() == 0 or not page.locator('[data-oc-when="austin"]').is_visible()
    assert pressed(page, '[data-oc-card][data-card-value="Default"]')
    assert page.locator('[data-oc-when="default-weather"]').is_visible()
    page.click('[data-oc-card][data-card-value="Austin skyline"]')
    wait(page, "() => scene.regions[0].settings.template === 'Austin skyline'")
    page.locator('[data-oc-when="austin"]').wait_for(state="visible")
    assert not page.locator('[data-oc-when="default-weather"]').is_visible()
    page.click('[data-setting-key="scenery"][data-value="Sunny"]')
    wait(page, "() => scene.regions[0].settings.scenery === 'Sunny'")
    page.click('[data-oc-card][data-card-value="Alpine light"]')
    wait(page, "() => scene.regions[0].settings.template === 'Alpine light'")
    assert not page.locator('[data-oc-when="austin"]').is_visible()
    page.click('[data-oc-card][data-card-value="Default"]')
    page.click('[data-setting-key="animation"][data-value="Paused"]')
    wait(page, "() => scene.regions[0].settings.animation === 'Paused'")
    assert pressed(page, '[data-setting-key="animation"][data-value="Paused"]')
    icon_motion = page.locator('[data-oc-switch][data-setting-key="animateCurrentIcon"]')
    assert icon_motion.get_attribute("aria-checked") == "false"
    icon_motion.click()
    wait(page, "() => scene.regions[0].settings.animateCurrentIcon === true")
    icon_motion.click()
    wait(page, "() => scene.regions[0].settings.animateCurrentIcon === false")
    sw = page.locator('[data-oc-switch][data-setting-key="showWind"]')
    sw.click()
    wait(page, "() => scene.regions[0].settings.showWind === false")
    assert page.locator("#oc-fallback-0").is_visible()
    assert page.locator(".oc-selected .oc-field").last.locator("#oc-fallback-0").count() == 1


def test_weather_set_your_location_opens_the_sources_location_setup(page, studio):
    place(page, "weather")
    page.locator('[data-card-key="template"][data-card-value="Automatic"]').click()
    wait(page, "() => scene.regions[0].settings.template === 'Automatic'")
    page.locator("[data-oc-weather-location]").first.click()
    wait(page, "() => activeSpace === 'sources'")
    page.locator("#weatherPlaceSearch").wait_for(state="visible")
    tracking = page.locator("#weatherFollowDevice")
    assert not tracking.is_checked()
    assert page.locator("#weatherOnlinePhoto").is_disabled()
    tracking.check()
    assert page.locator("#weatherOnlinePhoto").is_enabled()
    assert not page.locator("#weatherOnlinePhoto").is_checked()
    tracking.uncheck()
    assert page.locator("#weatherOnlinePhoto").is_disabled()


def test_weather_with_a_saved_place_shows_it_with_a_change_link(page, studio):
    (studio.data / "source-settings.json").write_text(json.dumps(
        {"weather": {"location": "30.2672,-97.7431", "place": "Austin, Texas"}}))
    place(page, "weather")
    wait(page, "() => document.querySelector('[data-oc-weather-slot]')?.textContent.includes('Austin, Texas')")
    assert page.locator("[data-oc-weather-slot] [data-oc-weather-location]").inner_text() == "Change"


def test_system_health_metric_buttons_tiles_and_seconds_per_page_rule(page):
    place(page, "system_health")
    buttons = page.locator("[data-oc-metric]")
    assert buttons.all_inner_texts() == ["CPU", "Memory", "Battery", "Disk", "Network"]
    assert all(b.get_attribute("aria-pressed") == "true" for b in buttons.all())
    assert pressed(page, '[data-setting-key="perPage"][data-value="auto"]')
    assert not page.locator('[data-oc-when="paged"]').is_visible()  # five tiles fit one full-width page
    page.click('[data-setting-key="perPage"][data-value="2"]')
    wait(page, "() => scene.regions[0].settings.perPage === '2'")
    page.locator('[data-oc-when="paged"]').wait_for(state="visible")
    assert page.locator('[data-oc-when="paged"] label').inner_text().startswith("Seconds per page")
    page.click('[data-oc-metric="disk"]')
    wait(page, "() => scene.regions[0].settings.metrics === 'cpu,memory,battery,network'")
    assert not pressed(page, '[data-oc-metric="disk"]')
    for key in ("memory", "battery", "network"):
        page.click(f'[data-oc-metric="{key}"]')
    wait(page, "() => scene.regions[0].settings.metrics === 'cpu'")
    page.click('[data-oc-metric="cpu"]')  # the last tile stays on
    assert setting(page, "metrics") == "cpu"
    assert not page.locator('[data-oc-when="paged"]').is_visible()
    assert page.locator('[data-setting-key="cpuWarn"]').count() == 0
    assert page.locator("#oc-fallback-0").count() == 0


def test_timer_panel_quick_minutes_modes_and_work_and_rest_fields(page):
    place(page, "timer")
    assert page.locator('[data-setting-key="minutes"][data-oc-choice]').all_inner_texts() == ["5", "15", "25", "45"]
    assert pressed(page, '[data-setting-key="minutes"][data-value="25"]')
    page.click('[data-setting-key="minutes"][data-value="15"]')
    wait(page, "() => scene.regions[0].settings.minutes === 15")
    assert pressed(page, '[data-setting-key="minutes"][data-value="15"]')
    assert saved_note_visible(page)
    assert page.locator('[data-oc-timer="start"]').is_visible()
    assert pressed(page, '[data-setting-key="cycle"][data-value="false"]')
    for key in ("breakMinutes", "rounds", "autoStart"):
        assert not page.locator(f'[data-setting-key="{key}"]').first.is_visible()
    page.click('[data-setting-key="cycle"][data-value="true"]')
    wait(page, "() => scene.regions[0].settings.cycle === true")
    for key in ("breakMinutes", "rounds", "autoStart"):
        assert page.locator(f'[data-setting-key="{key}"]').first.is_visible()
    assert "Start next phase automatically" in page.locator(".oc-selected").inner_text()
    page.click('[data-setting-key="cycle"][data-value="false"]')
    wait(page, "() => scene.regions[0].settings.cycle === false")
    assert not page.locator('[data-setting-key="rounds"]').first.is_visible()
    assert "Notify when done" in page.locator(".oc-selected").inner_text()
    assert page.locator('[data-setting-key="doneMinutes"]').count() == 0
    assert page.locator("#oc-fallback-0").count() == 0


def test_photo_panel_selected_states_and_size_names(page):
    place(page, "photo")
    assert page.locator("[data-oc-photo-index]").count() == 9
    assert pressed(page, '[data-oc-photo-index="0"]')
    page.click('[data-oc-photo-index="3"]')
    wait(page, "() => scene.regions[0].photoIndex === 3")
    assert pressed(page, '[data-oc-photo-index="3"]') and not pressed(page, '[data-oc-photo-index="0"]')
    assert page.locator("[data-oc-fit]").all_inner_texts() == [
        "Show whole photo", "Fill and crop", "Stretch", "Original size"]
    assert pressed(page, '[data-oc-fit="contain"]')
    page.click('[data-oc-fit="stretch"]')
    wait(page, "() => scene.regions[0].sizeMode === 'stretch'")
    assert pressed(page, '[data-oc-fit="stretch"]') and not pressed(page, '[data-oc-fit="contain"]')
    assert "Fit" not in page.locator(".oc-selected").inner_text().split()


def test_shelf_and_chooser_use_the_same_widget_names(page):
    assert "Photo" in page.locator(".oc-shelf-card strong").all_inner_texts()
    assert "Sample photos" not in page.locator(".oc-shelf").inner_text()
    page.click("#ocAddWidget")
    cards = page.locator(".oc-choice strong").all_inner_texts()
    assert "Clock" in cards and "Time" not in cards


@pytest.mark.parametrize("studio", ["old_alignment"], indirect=True)
def test_a_saved_scene_with_old_alignment_values_renders_centered(page, studio):
    wait(page, "() => scene.regions[0]?.widget === 'photo'")
    assert page.locator("[data-oc-region-field='alignH']").count() == 0
    html = httpx.get(studio.base + "/render").text
    assert 'data-align-h="center"' in html and 'data-align-v="center"' in html
    assert 'data-align-h="start"' not in html and 'data-align-v="end"' not in html



def test_provider_stepper_tests_cancels_and_enables(page, studio, monkeypatch):
    from studio.providers.fetch import FetchError

    answers = [FetchError("http_404"), {"stargazers_count": 7, "open_issues_count": 1, "forks_count": 2}]

    def fake_fetch(url, headers):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr("studio.providers.fetch.fetch_json", fake_fetch)
    state_file = studio.data / "providers-state.json"
    page.click(".oc-menu summary")
    page.click("#debugSwitch")
    wait(page, "() => !!document.querySelector('.console')")
    page.click('[data-space-go="sources"]')
    card = page.locator('[data-provider-card="github-repo"]')
    card.wait_for(state="visible")
    card.locator("[data-provider-open]").click()
    page.locator('[data-provider-stepper="github-repo"]').wait_for(state="visible")
    assert "api.github.com" in page.locator("[data-provider-stepper]").inner_text()
    page.click("[data-provider-next]")
    # Step 2: a bad value is refused as typed, and nothing is stored.
    page.fill("#providerField-repo", "no-slash")
    page.click("[data-provider-next]")
    page.locator('[data-provider-error="repo"]').wait_for(state="visible")
    # Step 3: a failing test shows the code and the fix, never a body.
    page.fill("#providerField-repo", "owner/name")
    page.click("[data-provider-next]")
    page.click("[data-provider-test]")
    page.locator('[data-provider-result="http_404"]').wait_for(state="visible")
    assert page.locator("[data-provider-next]").is_disabled()
    page.click("[data-provider-test]")
    page.locator('[data-provider-result="ok"]').wait_for(state="visible")
    assert "stars: 7" in page.locator("[data-provider-stepper]").inner_text()
    assert not state_file.exists()
    # Cancel leaves nothing durable and nothing polling.
    page.click("[data-provider-cancel]")
    assert not state_file.exists()
    assert "push:github-repo" not in httpx.get(studio.base + "/sources").json()["sources"]
    # Run it again and enable.
    page.locator('[data-provider-card="github-repo"] [data-provider-open]').click()
    page.click("[data-provider-next]")
    page.fill("#providerField-repo", "owner/name")
    page.click("[data-provider-next]")
    answers.append({"stargazers_count": 8})
    page.click("[data-provider-test]")
    page.locator('[data-provider-result="ok"]').wait_for(state="visible")
    page.click("[data-provider-next]")
    page.click("[data-provider-enable]")
    page.locator('[data-provider-result="enabled"]').wait_for(state="visible")
    rows = {r["id"]: r for r in httpx.get(studio.base + "/providers").json()["providers"]}
    assert rows["github-repo"]["state"] == "enabled"
    assert json.loads(state_file.read_text())["github-repo"]["settings"] == {"repo": "owner/name"}
    # Placement: the widget lands bound to the provider's dataset.
    page.click('[data-provider-place="center"]')
    page.locator("[data-provider-placed]").wait_for(state="visible")
    wait(page, "() => scene.regions[0]?.widget === 'push_data' && scene.regions[0].settings.dataset === 'github-repo'")
    assert page.evaluate("scene.regions[0].settings.title") == "GitHub repo stats"
    # Untouched boolean and choice settings start from their manifest defaults.
    drafts = page.evaluate("""() => providerDraftDefaults({settings: [
      {key: 'on', type: 'boolean', default: true, required: false},
      {key: 'mode', type: 'choice', default: 'b', required: false},
      {key: 'name', type: 'text', default: '', required: true}]})""")
    assert drafts == {"on": True, "mode": "b"}


def test_import_and_remove_a_local_provider_in_sources(page, studio, monkeypatch):
    calls = []

    def fake_fetch(url, headers):
        assert url == "https://data.example.test/fixture"
        calls.append(url)
        return {"value": 417}

    monkeypatch.setattr("studio.providers.fetch.fetch_json", fake_fetch)
    manifest = {"version": 1, "id": "local-demo", "title": "Local demo",
                "request": {"url": "https://data.example.test/fixture"},
                "map": {"fields": {"value": "$.value"}}}
    installed = studio.data / "providers" / "local-demo" / "manifest.json"
    approval = studio.data / "providers-state.json"
    page.expected_console_errors = ["400 (Bad Request)", "409 (Conflict)"]
    page.click(".oc-menu summary")
    page.click("#debugSwitch")
    page.click('[data-space-go="sources"]')
    bundled = page.locator('[data-provider-card="github-repo"]')
    bundled.wait_for()
    assert not bundled.locator("[data-provider-remove]").count()

    def choose(content):
        with page.expect_file_chooser() as picked:
            page.click("[data-provider-choose]")
        picked.value.set_files({"name": "manifest.json", "mimeType": "application/json", "buffer": content})

    page.click("[data-provider-add]")
    choose(json.dumps(manifest).encode())
    page.click("[data-provider-manage-cancel]")
    assert not installed.exists() and calls == []
    page.click("[data-provider-add]")
    choose(b"{invalid")
    page.click("[data-provider-confirm]")
    notice = page.locator("[data-provider-management-notice]")
    playwright_api.expect(notice).to_have_text("invalid JSON")
    assert not installed.exists()
    choose(json.dumps(manifest).encode())
    page.click("[data-provider-confirm]")
    card = page.locator('[data-provider-card="local-demo"]')
    playwright_api.expect(card).to_have_attribute("data-provider-state", "installed")
    assert installed.is_file() and not approval.exists() and calls == []

    page.click("[data-provider-add]")
    choose(json.dumps(manifest).encode())
    page.click("[data-provider-confirm]")
    playwright_api.expect(notice).to_have_text("That provider ID is already in use.")
    page.click("[data-provider-manage-cancel]")
    card.locator("[data-provider-open]").click()
    page.click("[data-provider-next]")
    page.click("[data-provider-next]")
    page.click("[data-provider-test]")
    playwright_api.expect(page.locator("[data-provider-stepper]")).to_contain_text("value: 417")
    assert len(calls) == 1 and not approval.exists()
    page.click("[data-provider-next]")
    page.click("[data-provider-enable]")
    page.locator('[data-provider-result="enabled"]').wait_for()
    page.click('[data-provider-place="center"]')
    wait(page, "() => scene.regions[0]?.settings.dataset === 'local-demo'")
    page.click("[data-provider-cancel]")
    page.click('[data-space-go="studio"]')
    page.click("#saveScene")
    wait(page, """async () => (await (await fetch('/render')).text()).includes('417')""")
    page.click('[data-space-go="sources"]')

    card.locator("[data-provider-remove]").click()
    page.click("[data-provider-manage-cancel]")
    playwright_api.expect(card).to_have_attribute("data-provider-state", "enabled")
    assert installed.is_file()
    card.locator("[data-provider-remove]").click()
    page.click("[data-provider-confirm]")
    playwright_api.expect(notice).to_have_text("Provider removed.")
    card.wait_for(state="detached")
    assert not installed.exists() and "local-demo" not in json.loads(approval.read_text())
    assert "push:local-demo" not in httpx.get(studio.base + "/sources").json()["sources"]
    html = httpx.get(studio.base + "/render").text
    assert 'class="state-unavailable-reason">Source unavailable' in html and "417" not in html


def test_scene_control_appears_with_a_second_scene_and_new_scene_creates_it(page):
    assert page.locator("#ocScene").count() == 0
    page.click("[data-oc-layout-full]")
    page.click('[data-oc-pick="clock"]')
    wait(page, "() => sceneSlots.saved.filter(Boolean).length === 1")
    assert page.locator("#ocScene").count() == 0
    page.click(".oc-menu summary")
    page.click("[data-oc-new-scene]")
    page.locator("#ocScene").wait_for(state="visible")
    wait(page, "() => sceneSlots.selected === 2")
    assert "Scene B" in page.locator("#ocScene option:checked").inner_text()
    assert page.locator("[data-oc-new-scene]").count() == 0
    page.select_option("#ocScene", "1")
    wait(page, "() => sceneSlots.selected === 1")


@pytest.mark.parametrize("studio", ["preview_scenes"], indirect=True)
def test_preview_states_are_debug_only_examples_that_never_reach_the_panel(page, studio):
    """S11: a simulated example drawn by the server for the selected region.

    Debug only, at the region's true pixel size, labelled outside the image,
    and it moves nothing: no scene change, no op, no frame to the panel.
    """
    # The everyday editor has no preview control; it lives under Advanced.
    assert page.locator("#previewState").count() == 0
    page.click(".oc-menu summary")
    page.click("#debugSwitch")
    wait(page, "() => !!document.querySelector('.console')")
    page.click(".canvas-widget-hit.full-hit")
    wait(page, "() => selectedRegionIndex() === 0 && !!document.querySelector('#previewState')")
    wait(page, "() => !!previewStates && !!document.querySelector('#previewState [data-preview-state]')")

    # The server's matrix is the only list of states the editor offers.
    offered = page.evaluate("() => Array.from(document.querySelectorAll('#previewState [data-preview-state]')).map(b => b.dataset.previewState)")
    assert offered == page.evaluate("() => previewStates.system_health")
    assert "threshold_alert" in offered

    scene_before = page.evaluate("() => JSON.stringify(scene)")
    revision_before = page.evaluate("() => scene.revision")
    frames_before = studio.sink.count()
    page.evaluate("() => { window.__ops = []; const real = sendOp; window.sendOp = op => { window.__ops.push(op); return real(op); }; }")

    page.click('#previewState [data-preview-state="threshold_alert"]')
    wait(page, "() => document.querySelector('#previewState [data-preview-phase]')?.dataset.previewPhase === 'ok'")

    image = page.evaluate("""() => {
        const img = document.querySelector('#previewState img');
        return { w: img.naturalWidth, h: img.naturalHeight, attr: [img.getAttribute('width'), img.getAttribute('height')], alt: img.alt, src: img.src.slice(0, 22) };
    }""")
    assert (image["w"], image["h"]) == (1280, 480)
    assert image["attr"] == ["1280", "480"]
    assert image["src"] == "data:image/png;base64,"
    assert "Simulated" in image["alt"]
    # The honesty label is page text outside the image, not drawn into it.
    assert page.locator("#previewState .pv-sim").text_content() == "Simulated"
    caption = page.locator("#previewState .pv-caption").text_content()
    for part in ("Preview state", "System health", "Threshold alert", "1280 × 480 px"):
        assert part in caption, (part, caption)

    # Nothing durable moved.
    assert page.evaluate("() => JSON.stringify(scene)") == scene_before
    assert page.evaluate("() => scene.revision") == revision_before
    assert page.evaluate("() => dirty") is False
    assert page.evaluate("() => window.__ops") == []
    assert studio.sink.count() == frames_before

    # Exit drops the simulated content without touching the draft.
    page.click("#previewState [data-preview-exit]")
    wait(page, "() => !document.querySelector('#previewState img') && document.querySelector('#previewState [data-preview-phase]')?.dataset.previewPhase === 'idle'")
    assert page.evaluate("() => JSON.stringify(scene)") == scene_before

    # Live is the panel's own output: the simulated example is gone there.
    page.click('.mode-switch [data-mode="live"]')
    wait(page, "() => mode === 'live' && document.getElementById('previewState').innerHTML === ''")
    page.click('.mode-switch [data-mode="edit"]')
    wait(page, "() => mode === 'edit' && !document.querySelector('#previewState img') && !!document.querySelector('#previewState [data-preview-state]')")

    # A half-width region draws at its own true size.
    page.click('[data-scene-slot="2"]')
    wait(page, "() => sceneSlots.selected === 2")
    page.click(".canvas-widget-hit.slot-hit.slot-0")
    wait(page, "() => selectedRegionIndex() === 0 && scene.regions[0].widget === 'sessions'")
    wait(page, "() => !!document.querySelector('#previewState [data-preview-state]')")
    page.click('#previewState [data-preview-state="normal"]')
    wait(page, "() => document.querySelector('#previewState [data-preview-phase]')?.dataset.previewPhase === 'ok'")
    half = page.evaluate("() => { const img = document.querySelector('#previewState img'); return [img.naturalWidth, img.naturalHeight]; }")
    assert half == [640, 480]

    # Leaving Advanced removes the control with the simulated content.
    page.click("#debugSwitch")
    wait(page, "() => !document.querySelector('.console')")
    assert page.locator("#previewState").count() == 0


@pytest.mark.parametrize("studio", ["preview_scenes"], indirect=True)
def test_preview_states_explain_an_unsupported_widget_and_a_failed_request(page, studio):
    page.click(".oc-menu summary")
    page.click("#debugSwitch")
    wait(page, "() => !!document.querySelector('.console')")
    page.click('[data-scene-slot="2"]')
    wait(page, "() => sceneSlots.selected === 2")
    page.click(".canvas-widget-hit.slot-hit.slot-1")
    wait(page, "() => scene.regions[1]?.widget === 'clock' && !!document.querySelector('#previewState')")
    # A widget with no checked-in example says so instead of drawing a stand-in.
    note = page.locator("#previewState .pv-note")
    note.wait_for(state="visible")
    assert "No preview states exist for Clock yet" in note.text_content()
    assert page.locator("#previewState img").count() == 0

    # A refused render shows the reason and no image at all.
    page.click(".canvas-widget-hit.slot-hit.slot-0")
    wait(page, "() => scene.regions[0]?.widget === 'sessions'")
    wait(page, "() => !!document.querySelector('#previewState [data-preview-state]')")
    frames_before = studio.sink.count()
    page.expected_console_errors.append("503")
    page.route("**/editor-preview-state",
               lambda route: route.fulfill(status=503, content_type="application/json",
                                           body=json.dumps({"detail": "the renderer is busy"})))
    page.click('#previewState [data-preview-state="normal"]')
    wait(page, "() => document.querySelector('#previewState [data-preview-phase]')?.dataset.previewPhase === 'error'")
    alert = page.locator("#previewState .pv-error")
    assert alert.get_attribute("role") == "alert"
    text = alert.text_content()
    assert "the renderer is busy" in text and "No stand-in is shown" in text
    assert page.locator("#previewState img").count() == 0
    assert studio.sink.count() == frames_before

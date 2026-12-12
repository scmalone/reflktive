"""S10: synthetic widget-state previews over the real Python renderer.

The endpoint is stateless and loopback-only. These tests prove the request
shape is an allowlist, the frame is drawn at the panel's real content size
from the selected draft's own settings, the data is a checked-in fixture
rather than the live registry, and nothing about Live, the sender, timers,
media, the saved scene or the panel's failure history changes.
"""
from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
from contextlib import suppress
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

import studio.templates as templates
from studio.events import Event
from studio.preview_fixtures import build_preview
from studio.scene import Scene
from studio.server import create_app
from studio.state_previews import (
    PREVIEW_MAX_BODY_BYTES,
    PREVIEW_MIN_INTERVAL_SECONDS,
    PREVIEW_REASON_BUSY,
    PREVIEW_REASON_RENDER_FAILED,
    PREVIEW_REASON_SETTINGS_INVALID,
    PREVIEW_REASON_SUPERSEDED,
    PREVIEW_REASON_WIDGET_FAILED,
)
from studio.sources.registry import SourceRegistry
from studio.store import SceneStore


@pytest.fixture(autouse=True)
def _clean_render_failures():
    getattr(templates, "_render_failures", {}).clear()
    yield
    getattr(templates, "_render_failures", {}).clear()


class RecordingHook:
    """The preview renderer stand-in: records the markup it was asked to
    draw and can block or fail on request."""

    def __init__(self, frame: bytes = b"\x89PNG-preview"):
        self.calls: list[tuple[str, int, int]] = []
        self.frame = frame
        self.fail: BaseException | None = None
        self.gate: threading.Event | None = None
        self.entered = threading.Event()

    def __call__(self, markup: str, width: int, height: int) -> bytes:
        self.calls.append((markup, width, height))
        self.entered.set()
        if self.gate is not None:
            assert self.gate.wait(10), "preview hook gate was never released"
        if self.fail is not None:
            raise self.fail
        return self.frame


def _scene(scene: dict) -> Scene:
    return Scene.from_dict(scene)


def make_app(
    tmp_path,
    draft: dict,
    *,
    saved: dict | None = None,
    hook: RecordingHook | None = None,
    registry: SourceRegistry | None = None,
    render_hook=None,
    **kwargs,
):
    """One Studio app whose saved slot 1 and selected draft can differ, so a
    test can prove the endpoint reads the draft rather than the saved scene."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    saved = draft if saved is None else saved
    (tmp_path / "slots.json").write_text(
        json.dumps({"active": 1, "slots": [saved, None, None, None]})
    )
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    store.scene = _scene(draft)  # an unsaved draft; `dirty` becomes true

    hook = hook or RecordingHook()
    sent: list[bytes] = []

    class FakeSender:
        def send(self, frame: bytes) -> None:
            sent.append(frame)

    app = create_app(
        store,
        render_hook=render_hook or (lambda: b"fake-live-frame"),
        frame_sender=FakeSender(),
        source_registry=registry or SourceRegistry(clock=lambda: 1000.0),
        rules_path=None,
        scene_tick_seconds=0,
        editor_frame_hook=hook,
        **kwargs,
    )
    return SimpleNamespace(
        client=TestClient(app, base_url="http://127.0.0.1"), app=app, store=store, hook=hook, sent=sent
    )


def preview(client: TestClient, region: int = 0, state: str = "normal"):
    return client.post("/editor-preview-state", json={"region": region, "state": state})


async def preview_async(client: httpx.AsyncClient, region: int = 0, state: str = "normal"):
    return await client.post(
        "/editor-preview-state", json={"region": region, "state": state}
    )


def asgi_client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    )


async def wait_until_entered(hook: RecordingHook) -> None:
    while not hook.entered.is_set():
        await asyncio.sleep(0.01)


def full_scene(widget: str, settings: dict | None = None) -> dict:
    return {
        "layout": "full",
        "regions": [{"widget": widget, "settings": settings or {}}, None],
    }


def split_scene(left: dict | None, right: dict | None) -> dict:
    return {"layout": "split", "regions": [left, right]}


def markup_of(env) -> str:
    assert env.hook.calls, "the renderer was never called"
    return env.hook.calls[-1][0]


# --- allowlist and request shape ---------------------------------------------


def test_only_the_owner_approved_kind_state_pairs_are_accepted(tmp_path):
    env = make_app(tmp_path, full_scene("news"))
    assert preview(env.client, state="normal").status_code == 200

    for state in ("long_content", "idle", "timer_running", "placeholder", "bogus", ""):
        response = preview(env.client, state=state)
        assert response.status_code == 400, state
        assert "not supported" in response.json()["detail"]

    clock = make_app(tmp_path / "clock", full_scene("clock"))
    response = preview(clock.client, state="normal")
    assert response.status_code == 400
    assert "clock" in response.json()["detail"]
    assert clock.hook.calls == []

    # Media, photo and plugin kinds are outside the matrix: no arbitrary
    # fixture input, no playback, no plugin template HTML.
    for kind in ("video", "video_stream", "photo", "plugin"):
        unsupported = make_app(tmp_path / kind, full_scene(kind))
        response = preview(unsupported.client, state="normal")
        assert response.status_code == 400, kind
        assert kind in response.json()["detail"]
        assert unsupported.hook.calls == []


def test_request_body_is_an_allowlist_of_region_and_state(tmp_path):
    env = make_app(tmp_path, full_scene("news"))
    bodies = [
        {"region": 0},
        {"state": "normal"},
        {"region": 0, "state": "normal", "url": "file:///etc/passwd"},
        {"region": 0, "state": "normal", "path": "/etc/passwd"},
        {"region": 0, "state": "normal", "html": "<b>injected</b>"},
        {"region": True, "state": "normal"},
        {"region": "0", "state": "normal"},
        {"region": 0, "state": 5},
        {"region": 0, "state": "file:///etc/passwd"},
        {"region": 0, "state": "x" * 1000},
    ]
    for body in bodies:
        response = env.client.post("/editor-preview-state", json=body)
        assert response.status_code == 400, body
    assert env.hook.calls == []


def test_a_body_over_the_cap_is_refused_before_parsing(tmp_path):
    env = make_app(tmp_path, full_scene("news"))
    response = env.client.post(
        "/editor-preview-state", content=b"x" * (PREVIEW_MAX_BODY_BYTES + 1)
    )
    assert response.status_code == 413
    assert env.hook.calls == []


def test_a_non_json_body_is_refused(tmp_path):
    env = make_app(tmp_path, full_scene("news"))
    response = env.client.post("/editor-preview-state", content=b"not json")
    assert response.status_code == 400
    assert response.json()["detail"] == "body is not valid JSON"


def test_only_regions_in_the_current_layout_are_valid(tmp_path):
    full = make_app(tmp_path / "full", full_scene("news"))
    assert preview(full.client, region=1).status_code == 400
    assert preview(full.client, region=5).status_code == 400

    empty = make_app(tmp_path / "empty", {"layout": "empty", "regions": [None, None]})
    assert preview(empty.client, region=0).status_code == 400

    left_empty = make_app(
        tmp_path / "left-empty", split_scene(None, {"widget": "news", "settings": {}})
    )
    assert preview(left_empty.client, region=0).status_code == 400
    assert preview(left_empty.client, region=1).status_code == 200


def test_non_loopback_clients_are_refused(tmp_path):
    env = make_app(tmp_path, full_scene("news"))
    outside = TestClient(env.app, base_url="http://127.0.0.1", client=("203.0.113.5", 50000))
    response = outside.post(
        "/editor-preview-state", json={"region": 0, "state": "normal"}
    )
    assert response.status_code == 403
    assert env.hook.calls == []


def test_browser_origin_requests_are_refused(tmp_path):
    """A web page in the owner's browser also reaches loopback; its POST
    carries an Origin header, while a local program sends none. Refuse it
    before reading the body, same as `/events`."""
    env = make_app(tmp_path, full_scene("news"))
    response = env.client.post(
        "/editor-preview-state",
        json={"region": 0, "state": "normal"},
        headers={"Origin": "https://example.invalid"},
    )
    assert response.status_code == 403
    assert "browser-origin" in response.json()["detail"]
    assert env.hook.calls == []


def test_the_consoles_own_page_may_post_but_no_other_origin(tmp_path):
    """S11: the Console is a web page, so its fetch carries an Origin. The
    endpoint accepts that only when the Origin is the loopback host the
    request was sent to; a foreign site, another port, or a rebinding name
    stays refused before any render."""
    env = make_app(tmp_path, full_scene("news"))
    body = {"region": 0, "state": "normal"}

    def post(origin, host):
        return env.client.post(
            "/editor-preview-state",
            json=body,
            headers={"Origin": origin, "Host": host},
        )

    assert post("http://127.0.0.1:8910", "127.0.0.1:8910").status_code == 200
    assert post("http://localhost:8910", "localhost:8910").status_code == 200
    assert post("http://[::1]:8910", "[::1]:8910").status_code == 200
    calls = len(env.hook.calls)
    refused = [
        post("https://example.invalid", "127.0.0.1:8910"),
        post("http://127.0.0.1:9999", "127.0.0.1:8910"),
        post("http://evil.example:8910", "evil.example:8910"),
        post("null", "127.0.0.1:8910"),
    ]
    assert [r.status_code for r in refused] == [403, 403, 400, 403]  # Host gate rejects the rebinding name first.
    assert len(env.hook.calls) == calls


def test_supported_states_are_listed_for_the_console(tmp_path):
    env = make_app(tmp_path, full_scene("news"))
    response = env.client.get("/editor-preview-states")
    assert response.status_code == 200
    assert response.json() == {
        "states": {
            "system_health": ["normal", "threshold_alert", "unavailable"],
            "sessions": ["normal", "unavailable"],
            "ai_usage": ["normal", "error"],
            "news": ["normal", "error"],
            "weather": ["day", "night", "rain", "snow", "thunderstorm", "stale", "error", "unavailable", "incomplete_forecast"],
        }
    }
    outside = TestClient(env.app, base_url="http://127.0.0.1", client=("203.0.113.5", 50000))
    assert outside.get("/editor-preview-states").status_code == 403
    assert env.hook.calls == []


# --- draft, size and settings fidelity ---------------------------------------


def test_the_frame_is_drawn_from_the_selected_draft_not_the_saved_slot(tmp_path):
    env = make_app(
        tmp_path,
        full_scene("ai_usage", {"label": "Draft usage"}),
        saved=full_scene("ai_usage", {"label": "Saved usage"}),
    )
    response = preview(env.client, state="normal")
    assert response.status_code == 200
    assert "Draft usage" in markup_of(env)
    assert "Saved usage" not in markup_of(env)
    assert env.store.dirty is True  # the draft is real and unsaved


def test_full_and_half_frames_use_the_panel_content_sizes(tmp_path):
    full = make_app(tmp_path / "full", full_scene("news"))
    response = preview(full.client, state="normal")
    assert response.status_code == 200
    payload = response.json()
    assert (payload["width"], payload["height"]) == (1280, 480)
    assert full.hook.calls[-1][1:] == (1280, 480)
    assert "width:1280px;height:480px" in markup_of(full)
    assert "flex:0 0 100%" in markup_of(full)

    half = make_app(
        tmp_path / "half", split_scene({"widget": "news", "settings": {}}, None)
    )
    response = preview(half.client, state="normal")
    assert response.status_code == 200
    payload = response.json()
    assert (payload["width"], payload["height"]) == (640, 480)
    assert half.hook.calls[-1][1:] == (640, 480)
    assert "flex:0 0 50%" in markup_of(half)

    right = make_app(
        tmp_path / "right",
        split_scene(None, {"widget": "ai_usage", "settings": {"label": "Right half"}}),
    )
    response = preview(right.client, region=1, state="normal")
    assert response.status_code == 200
    assert (response.json()["width"], response.json()["height"]) == (640, 480)
    assert "Right half" in markup_of(right)


def test_the_preview_uses_the_drafts_own_canvas_size(tmp_path):
    """S10-005: a draft can carry a non-default canvas (main.py adopts the
    panel's negotiated resolution). The frame must use it, not Canvas()
    defaults, or it is not the widget at its real panel width."""
    full_scene_dict = full_scene("news")
    full_scene_dict["canvas"] = {"width": 1024, "height": 600}
    full = make_app(tmp_path / "full", full_scene_dict)
    response = preview(full.client, state="normal")
    assert response.status_code == 200
    assert (response.json()["width"], response.json()["height"]) == (1024, 600)
    assert full.hook.calls[-1][1:] == (1024, 600)
    assert "width:1024px;height:600px" in markup_of(full)

    half_scene_dict = split_scene({"widget": "news", "settings": {}}, None)
    half_scene_dict["canvas"] = {"width": 1024, "height": 600}
    half = make_app(tmp_path / "half", half_scene_dict)
    response = preview(half.client, state="normal")
    assert response.status_code == 200
    assert (response.json()["width"], response.json()["height"]) == (512, 600)
    assert half.hook.calls[-1][1:] == (512, 600)


def test_sessions_max_rows_is_read_and_never_raised(tmp_path):
    small = make_app(
        tmp_path / "small",
        full_scene("sessions", {"maxRows": 2}),
    )
    response = preview(small.client, state="normal")
    assert response.status_code == 200
    assert response.json()["rows"] == 2
    assert markup_of(small).count('class="session-row"') == 2

    large = make_app(
        tmp_path / "large",
        full_scene("sessions", {"maxRows": 20}),
    )
    response = preview(large.client, state="normal")
    assert response.status_code == 200
    assert response.json()["rows"] == 4  # the fixture's own four rows
    assert markup_of(large).count('class="session-row"') == 4


def test_sessions_rows_reported_match_the_drawn_markup_at_half_width(tmp_path):
    env = make_app(
        tmp_path,
        split_scene({"widget": "sessions", "settings": {"maxRows": 2}}, None),
    )
    response = preview(env.client, state="normal")
    assert response.status_code == 200
    markup = markup_of(env)
    assert response.json()["rows"] == markup.count('class="session-row"') == 2


def test_sessions_max_rows_zero_is_reported_from_the_drawn_markup(tmp_path):
    # 0 fails the schema's minimum and sanitizes to the default (8); the
    # fixture has four rows. The response must name what was drawn.
    env = make_app(tmp_path, full_scene("sessions", {"maxRows": 0}))
    response = preview(env.client, state="normal")
    assert response.status_code == 200
    markup = markup_of(env)
    assert response.json()["rows"] == markup.count('class="session-row"')
    assert response.json()["rows"] == 4

    # A setting mutated in place after construction bypasses sanitization.
    # The widget clamps it to one row; the response must follow the markup.
    env.store.scene.regions[0].settings["maxRows"] = 0
    response = preview(env.client, state="normal")
    assert response.status_code == 200
    markup = markup_of(env)
    assert response.json()["rows"] == markup.count('class="session-row"') == 1


def test_news_settings_are_preserved(tmp_path):
    env = make_app(
        tmp_path,
        full_scene(
            "news",
            {"look": "rows", "showAges": False, "feedElectrek": False},
        ),
    )
    response = preview(env.client, state="normal")
    assert response.status_code == 200
    markup = markup_of(env)
    assert "news-rows" in markup
    assert "news-age" not in markup
    assert "Electrek" not in markup


def test_threshold_alert_derives_amber_and_red_from_the_drafts_own_thresholds(tmp_path):
    settings = {
        "metrics": "cpu,memory,disk,battery",
        "cpuWarn": 40,
        "cpuCrit": 60,
        "memoryWarn": 50,
        "memoryCrit": 70,
        "diskWarn": 30,
        "diskCrit": 50,
        "batteryWarn": 30,
        "batteryCrit": 20,
    }
    env = make_app(tmp_path, full_scene("system_health", settings))
    slots_before = (tmp_path / "slots.json").read_text()

    response = preview(env.client, state="threshold_alert")
    assert response.status_code == 200
    markup = markup_of(env)
    assert 'data-level="warn"' in markup
    assert 'data-level="crit"' in markup
    # The values are the draft's own lines, not the S04 frame's fixed numbers.
    assert 'data-metric="cpu" data-level="warn"' in markup
    assert '<div class="sys-value">40%</div>' in markup
    assert 'data-metric="memory" data-level="crit"' in markup
    assert '<div class="sys-value">70%</div>' in markup
    # Reading is not editing: neither memory nor disk changed.
    assert env.store.scene.regions[0].settings["cpuWarn"] == 40
    assert env.store.scene.regions[0].settings["memoryCrit"] == 70
    assert (tmp_path / "slots.json").read_text() == slots_before


@pytest.mark.parametrize(
    "settings",
    [
        {"metrics": "cpu"},
        {"metrics": "network"},
        {"metrics": ""},
        {
            "metrics": "cpu,memory",
            "cpuWarn": 50,
            "cpuCrit": 50,
            "memoryWarn": 60,
            "memoryCrit": 60,
        },
    ],
)
def test_threshold_alert_unreachable_for_these_settings_is_reported(tmp_path, settings):
    env = make_app(tmp_path, full_scene("system_health", settings))
    response = preview(env.client, state="threshold_alert")
    assert response.status_code == 422
    assert "unavailable for these settings" in response.json()["detail"]
    assert env.hook.calls == []
    for key, value in settings.items():
        assert env.store.scene.regions[0].settings[key] == value


# --- data isolation and side effects -----------------------------------------


def test_preview_uses_checked_in_fixtures_not_the_live_source_registry(tmp_path):
    registry = SourceRegistry(clock=lambda: 1000.0)
    registry.ingest(
        Event(
            source_id="news",
            kind="update",
            at=1000.0,
            payload={
                "stories": [
                    {
                        "feed": "ars",
                        "source": "Ars Technica",
                        "title": "REAL SECRET HEADLINE",
                        "summary": "REAL SECRET SUMMARY",
                        "published": 999.0,
                    }
                ]
            },
        )
    )
    env = make_app(tmp_path, full_scene("news"), registry=registry)
    response = preview(env.client, state="normal")
    assert response.status_code == 200
    markup = markup_of(env)
    assert "REAL SECRET" not in markup
    assert "Demo lab builds a quieter desk fan" in markup


def test_preview_never_saves_the_draft_or_writes_the_scene_files(tmp_path):
    env = make_app(
        tmp_path,
        full_scene("news", {"look": "rows"}),
        saved=full_scene("news", {"look": "focus"}),
    )
    slots_before = (tmp_path / "slots.json").read_text()
    scene_before = env.store.scene
    selected_before = env.store.selected_slot
    dirty_before = env.store.dirty

    assert preview(env.client, state="normal").status_code == 200
    assert preview(env.client, state="error").status_code == 200

    assert (tmp_path / "slots.json").read_text() == slots_before
    assert env.store.scene == scene_before
    assert env.store.selected_slot == selected_before
    assert env.store.dirty == dirty_before


def test_preview_never_reads_or_mutates_the_timer_store(tmp_path):
    timers_path = tmp_path / "timers.json"
    timers_path.write_text(json.dumps({"version": 1, "timers": {}}))
    env = make_app(tmp_path, full_scene("news"), timers_path=timers_path)
    before = timers_path.read_text()

    def forbidden(*args, **kwargs):
        raise AssertionError("the preview touched the timer store")

    env.app.state.timers.view = forbidden
    env.app.state.timers.sync = forbidden

    response = preview(env.client, state="normal")
    assert response.status_code == 200
    assert timers_path.read_text() == before


def test_preview_never_sends_a_frame_or_broadcasts(tmp_path, monkeypatch):
    env = make_app(tmp_path, full_scene("news"))
    broadcasts: list[object] = []

    async def no_broadcast(*args, **kwargs):
        broadcasts.append(args)

    monkeypatch.setattr("studio.web.broadcast_safe", no_broadcast)

    response = preview(env.client, state="normal")
    assert response.status_code == 200
    assert env.sent == []
    assert broadcasts == []


def test_two_clients_requesting_different_states_get_their_own_frame(tmp_path):
    env = make_app(tmp_path, full_scene("news"))

    async def scenario():
        async with asgi_client(env.app) as first, asgi_client(env.app) as second:
            normal = await preview_async(first, state="normal")
            error = await preview_async(second, state="error")
        return normal, error

    normal, error = asyncio.run(scenario())

    assert normal.status_code == 200 and error.status_code == 200
    assert normal.json()["state"] == "normal"
    assert normal.json()["fixture"] == "s10-news-normal-v1"
    assert error.json()["state"] == "error"
    assert error.json()["fixture"] == "s10-news-error-v1"

    normal_markup, error_markup = (call[0] for call in env.hook.calls)
    assert "state-pill" not in normal_markup
    assert "state-pill" in error_markup
    assert "all feeds failed" in error_markup
    # The error fixture retains the last synthetic story under the pill.
    assert "Demo lab builds a quieter desk fan" in error_markup


# --- failure and scheduling isolation ----------------------------------------


def test_a_renderer_failure_is_explicit_and_isolated_from_live(tmp_path):
    env = make_app(tmp_path, full_scene("news"))
    env.hook.fail = RuntimeError("preview boom /synthetic/user/private/path")

    response = preview(env.client, state="normal")
    assert response.status_code == 503
    assert response.json()["detail"] == PREVIEW_REASON_RENDER_FAILED
    assert "private" not in response.text
    assert env.sent == []
    assert templates._render_failures == {}
    why = env.client.get("/why").json()
    assert why["display"]["last_render_error"] is None


def test_a_widget_that_raises_mid_compose_is_an_error_not_an_invented_image(
    tmp_path, monkeypatch
):
    original = templates.widget_html

    def exploding(region, *args, **kwargs):
        if region.widget == "news":
            raise RuntimeError("news exploded")
        return original(region, *args, **kwargs)

    monkeypatch.setattr(templates, "widget_html", exploding)
    env = make_app(tmp_path, full_scene("news"))

    response = preview(env.client, state="normal")
    assert response.status_code == 503
    assert response.json()["detail"] == PREVIEW_REASON_WIDGET_FAILED
    assert env.hook.calls == []  # the placeholder was never screenshotted
    assert env.sent == []
    assert templates._render_failures == {}
    assert env.client.get("/why").json()["display"]["last_render_error"] is None


def test_a_configured_fallback_does_not_bypass_the_render_error_placeholder(
    tmp_path, monkeypatch
):
    """S10-004: a fallback is a data-state feature, not an exception path.
    When the primary widget raises mid-compose the boundary still marks the
    placeholder, and the endpoint reports unavailable rather than a 200 with
    fallback content that was never the requested state."""
    original = templates.widget_html

    def exploding(region, *args, **kwargs):
        if region.widget == "news":
            raise RuntimeError("news exploded")
        return original(region, *args, **kwargs)

    monkeypatch.setattr(templates, "widget_html", exploding)
    scene = full_scene("news")
    scene["regions"][0]["fallback"] = "clock"
    env = make_app(tmp_path, scene)

    region = env.store.scene.regions[0]
    spec = build_preview(region, "normal", 100)
    markup = templates.compose_preview_region_html(
        spec.region, spec.context, spec.width_percent
    )
    assert 'data-render-error="1"' in markup
    assert "Widget error" in markup

    response = preview(env.client, state="normal")
    assert response.status_code == 503
    assert response.json()["detail"] == PREVIEW_REASON_WIDGET_FAILED
    assert env.hook.calls == []


def test_a_configured_fallback_is_used_for_a_degraded_data_state(tmp_path):
    """The intentional fallback path still works: a fixture whose snapshot is
    in error draws the fallback with its note, and no error marker."""
    scene = full_scene("news")
    scene["regions"][0]["fallback"] = "clock"
    env = make_app(tmp_path, scene)

    response = preview(env.client, state="error")
    assert response.status_code == 200
    markup = markup_of(env)
    assert 'data-fallback-state="error"' in markup
    assert 'data-render-error="1"' not in markup


def test_a_malformed_setting_is_a_safe_422_not_a_bare_500(tmp_path):
    """S10-008: settings are sanitized on load, so this needs an in-place
    mutation to reach the renderer. The endpoint must still answer with a
    safe reason, never an uncaught TypeError/ValueError 500."""
    env = make_app(tmp_path, full_scene("system_health"))
    env.store.scene.regions[0].settings["cpuWarn"] = "high"

    response = preview(env.client, state="threshold_alert")
    assert response.status_code == 422
    assert response.json()["detail"] == PREVIEW_REASON_SETTINGS_INVALID
    assert env.hook.calls == []


def test_cancelling_one_coalesced_request_does_not_cancel_the_shared_render(
    tmp_path,
):
    """S10-001: a closed browser tab cancels one waiter, never the shared
    Task the other coalesced waiters are awaiting."""
    env = make_app(tmp_path, full_scene("news"))
    env.hook.gate = threading.Event()
    env.hook.entered.clear()

    async def scenario():
        async with asgi_client(env.app) as client:
            creator = asyncio.create_task(preview_async(client, state="normal"))
            await wait_until_entered(env.hook)
            waiters = [
                asyncio.create_task(preview_async(client, state="normal"))
                for _ in range(2)
            ]
            await asyncio.sleep(0.1)  # let both join `preview_inflight`
            creator.cancel()
            with suppress(asyncio.CancelledError):
                await creator
            waiters[0].cancel()
            with suppress(asyncio.CancelledError):
                await waiters[0]
            env.hook.gate.set()
            return await waiters[1]

    response = asyncio.run(scenario())
    assert response.status_code == 200
    assert response.json()["state"] == "normal"
    assert len(env.hook.calls) == 1


def test_identical_requests_coalesce_into_one_render(tmp_path):
    env = make_app(tmp_path, full_scene("news"))
    env.hook.gate = threading.Event()
    env.hook.entered.clear()

    async def scenario():
        async with asgi_client(env.app) as client:
            first = asyncio.create_task(preview_async(client, state="normal"))
            await wait_until_entered(env.hook)
            others = [
                asyncio.create_task(preview_async(client, state="normal"))
                for _ in range(2)
            ]
            await asyncio.sleep(0.1)  # let the other two reach `preview_inflight`
            env.hook.gate.set()
            return [await first, *[await task for task in others]]

    responses = asyncio.run(scenario())
    assert [response.status_code for response in responses] == [200, 200, 200]
    assert len(env.hook.calls) == 1


def test_back_to_back_preview_renders_are_rate_limited(tmp_path):
    """S10-002: a second preview does not start immediately after the first;
    a client cannot keep the single renderer busy by re-firing on completion."""
    env = make_app(tmp_path, full_scene("news"))
    assert preview(env.client, state="normal").status_code == 200
    started = time.monotonic()
    assert preview(env.client, state="error").status_code == 200
    assert time.monotonic() - started >= PREVIEW_MIN_INTERVAL_SECONDS * 0.7


def test_a_superseded_draft_is_dropped_instead_of_drawn(tmp_path):
    env = make_app(tmp_path, full_scene("news"))
    env.hook.gate = threading.Event()
    env.hook.entered.clear()

    async def scenario():
        async with asgi_client(env.app) as client:
            holder = asyncio.create_task(preview_async(client, state="normal"))
            await wait_until_entered(env.hook)  # the holder owns the preview lock
            waiter = asyncio.create_task(preview_async(client, state="error"))
            await asyncio.sleep(0.1)  # let the waiter block on the preview lock
            # The editor changes the draft while the second request waits.
            env.store.scene = _scene(full_scene("news", {"look": "rows"}))
            env.hook.gate.set()
            return await holder, await waiter

    holder_response, waiter_response = asyncio.run(scenario())
    # The holder's frame was drawn after the edit landed, so its bytes are
    # stale too; both requests get 409 rather than one shipping old settings.
    assert holder_response.status_code == 409
    assert holder_response.json()["detail"] == PREVIEW_REASON_SUPERSEDED
    assert waiter_response.status_code == 409
    assert waiter_response.json()["detail"] == PREVIEW_REASON_SUPERSEDED
    assert len(env.hook.calls) == 1


def test_in_flight_previews_are_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr("studio.state_previews.PREVIEW_MAX_INFLIGHT", 1)
    env = make_app(tmp_path, full_scene("system_health"))
    env.hook.gate = threading.Event()
    env.hook.entered.clear()

    async def scenario():
        async with asgi_client(env.app) as client:
            holder = asyncio.create_task(preview_async(client, state="normal"))
            await wait_until_entered(env.hook)
            busy = await preview_async(client, state="threshold_alert")
            env.hook.gate.set()
            return await holder, busy

    holder_response, busy = asyncio.run(scenario())
    assert busy.status_code == 429
    assert busy.json()["detail"] == PREVIEW_REASON_BUSY
    assert holder_response.status_code == 200


def test_the_response_names_the_fixture_kind_state_and_size(tmp_path):
    env = make_app(tmp_path, full_scene("ai_usage"))
    response = preview(env.client, state="normal")
    assert response.status_code == 200
    payload = response.json()
    assert payload["kind"] == "ai_usage"
    assert payload["state"] == "normal"
    assert payload["fixture"] == "s10-ai-usage-normal-v1"
    assert payload["width"] == 1280 and payload["height"] == 480
    assert payload["mime"] == "image/png"
    assert payload["simulated"] is True
    assert base64.b64decode(payload["image_b64"]) == env.hook.frame

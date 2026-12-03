"""U20 part 2: a failed render never reaches the glass.

Playwright does not raise on an HTTP 5xx, so a failing `/render` page used to
be screenshotted and pushed to the panel. Now the renderer refuses non-200
pages, and every publisher skips the panel on that failure: the glass keeps
the last frame it received.
"""
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import studio.render as render
from studio.render import RenderFailedError
from studio.server import create_app
from studio.store import SceneStore


class StubPage:
    def __init__(self, response):
        self.response = response
        self.screenshots = 0
        self.closed = False

    def goto(self, url, wait_until):
        return self.response

    def screenshot(self):
        self.screenshots += 1
        return b"png"

    def close(self):
        self.closed = True


def _stub_browser(monkeypatch, response):
    page = StubPage(response)
    browser = SimpleNamespace(new_page=lambda viewport: page)
    monkeypatch.setattr(render, "_get_browser", lambda: browser)
    return page


def test_url_render_refuses_a_500_page(monkeypatch):
    page = _stub_browser(monkeypatch, SimpleNamespace(status=500))
    with pytest.raises(RenderFailedError, match="500"):
        render._render_url_to_png_sync("http://127.0.0.1:1/render", 10, 10)
    assert page.screenshots == 0
    assert page.closed


def test_url_render_refuses_a_missing_response(monkeypatch):
    page = _stub_browser(monkeypatch, None)
    with pytest.raises(RenderFailedError):
        render._render_url_to_png_sync("http://127.0.0.1:1/render", 10, 10)
    assert page.screenshots == 0


def test_url_render_screenshots_a_200_page(monkeypatch):
    page = _stub_browser(monkeypatch, SimpleNamespace(status=200))
    assert render._render_url_to_png_sync("http://127.0.0.1:1/render", 10, 10) == b"png"
    assert page.screenshots == 1


def test_render_failed_error_is_not_a_runtime_error():
    # The ws handler re-raises any RuntimeError that is not a disconnect.
    assert not issubclass(RenderFailedError, RuntimeError)


class SwitchableRenderer:
    def __init__(self):
        self.failing = True
        self.calls = 0

    def __call__(self) -> bytes:
        self.calls += 1
        if self.failing:
            raise RenderFailedError(500)
        return b"good-png-%d" % self.calls


class FakeSender:
    def __init__(self):
        self.sent = []

    def send(self, png_bytes: bytes) -> None:
        self.sent.append(png_bytes)


def _make_app(tmp_path, renderer, tick):
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    sender = FakeSender()
    app = create_app(store, render_hook=renderer, frame_sender=sender, scene_tick_seconds=tick)
    return app, sender


def test_tick_publishes_nothing_while_render_fails_then_recovers(tmp_path):
    renderer = SwitchableRenderer()
    app, sender = _make_app(tmp_path, renderer, tick=0.02)
    with TestClient(app, base_url="http://127.0.0.1"):
        time.sleep(0.2)
        failing_calls = renderer.calls
        assert failing_calls > 2, "the tick must keep ticking through failures"
        assert sender.sent == []
        renderer.failing = False
        time.sleep(0.2)
    assert sender.sent and all(frame.startswith(b"good-png") for frame in sender.sent)


def test_connect_while_failing_sends_scene_without_preview(tmp_path):
    renderer = SwitchableRenderer()
    app, sender = _make_app(tmp_path, renderer, tick=0)
    client = TestClient(app, base_url="http://127.0.0.1")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        msg = ws.receive_json()
        assert msg["preview_b64"] is None
        assert "scene" in msg
        error = msg["display"]["last_render_error"]
        assert "500" in error["message"] and error["at_epoch"] > 0
    assert sender.sent == []


def test_edit_while_live_fails_sends_state_only_and_the_next_live_render_clears_the_error(tmp_path):
    # S01-preview: an edit no longer renders Live, so it neither triggers nor
    # clears a Live render failure; recovery arrives with the next Live render.
    renderer = SwitchableRenderer()
    app, sender = _make_app(tmp_path, renderer, tick=0)
    client = TestClient(app, base_url="http://127.0.0.1")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        calls = renderer.calls
        ws.send_json({"type": "dropWidget", "widget": "clock", "target": "center"})
        msg = ws.receive_json()
        assert msg["scene"]["regions"][0]["widget"] == "clock"
        assert "preview_b64" not in msg
        assert renderer.calls == calls  # the edit rendered nothing for Live
        assert sender.sent == []

        renderer.failing = False
        ws.send_json({"type": "setWidget", "region": 0, "widget": "photo"})
        msg = ws.receive_json()
        assert "preview_b64" not in msg
        assert renderer.calls == calls
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        msg = ws.receive_json()
        assert msg["preview_b64"]
        assert msg["display"]["last_render_error"] is None


class SizedJpegPage(StubPage):
    """Screenshots shrink as quality drops, like a real JPEG encoder."""

    def __init__(self, response, sizes):
        super().__init__(response)
        self.sizes = sizes
        self.calls = []

    def screenshot(self, **kwargs):
        self.calls.append(kwargs)
        self.screenshots += 1
        return b"\xff\xd8" + bytes(self.sizes[kwargs["quality"]] - 2)


def _stub_jpeg_browser(monkeypatch, sizes):
    page = SizedJpegPage(SimpleNamespace(status=200), sizes)
    monkeypatch.setattr(render, "_get_browser", lambda: SimpleNamespace(new_page=lambda viewport: page))
    return page


def test_jpeg_render_uses_quality_95_when_it_fits(monkeypatch):
    page = _stub_jpeg_browser(monkeypatch, {95: 200_000})
    frame = render._render_url_to_jpeg_sync("http://127.0.0.1:1/render", 1280, 480, 450_000)
    assert frame[:2] == b"\xff\xd8" and len(frame) == 200_000
    assert page.calls == [{"type": "jpeg", "quality": 95}]
    assert page.closed


def test_jpeg_render_steps_quality_down_until_it_fits(monkeypatch):
    sizes = {95: 600_000, 85: 500_000, 75: 440_000, 60: 1, 45: 1, 30: 1}
    page = _stub_jpeg_browser(monkeypatch, sizes)
    frame = render._render_url_to_jpeg_sync("http://127.0.0.1:1/render", 1280, 480, 450_000)
    assert len(frame) == 440_000
    assert [call["quality"] for call in page.calls] == [95, 85, 75]


def test_jpeg_render_returns_the_last_attempt_when_nothing_fits(monkeypatch):
    sizes = {95: 900_000, 85: 800_000, 75: 700_000, 60: 600_000, 45: 550_000, 30: 500_000}
    page = _stub_jpeg_browser(monkeypatch, sizes)
    frame = render._render_url_to_jpeg_sync("http://127.0.0.1:1/render", 1280, 480, 450_000)
    assert len(frame) == 500_000
    assert [call["quality"] for call in page.calls] == [95, 85, 75, 60, 45, 30]


def test_jpeg_render_refuses_a_500_page(monkeypatch):
    page = SizedJpegPage(SimpleNamespace(status=500), {})
    monkeypatch.setattr(render, "_get_browser", lambda: SimpleNamespace(new_page=lambda viewport: page))
    with pytest.raises(RenderFailedError):
        render._render_url_to_jpeg_sync("http://127.0.0.1:1/render", 1280, 480, 450_000)
    assert page.screenshots == 0

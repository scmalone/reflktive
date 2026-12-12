"""U35: persistent animated-scene frame path without physical panel writes."""
import io
import asyncio
import threading
import time
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from studio import render
from studio.scene import Scene, Region
from studio.server import create_app
from studio.web import broadcast_safe
from studio.store import SceneStore
from studio.widget_specs import WIDGET_SPECS
from studio.widgets import has_animated_widget


def test_live_page_skips_unchanged_html_caps_jpeg_and_relaunches(monkeypatch):
    pages = []

    class Page:
        def __init__(self):
            self.html = []
            self.qualities = []
            self.closed = False

        def set_content(self, html, wait_until):
            self.html.append(html)

        def screenshot(self, *, type, quality):
            self.qualities.append(quality)
            return b"x" * (120 if quality == 95 else 40)

        def close(self):
            self.closed = True

    class Browser:
        def __init__(self):
            self.connected = True

        def is_connected(self):
            return self.connected

        def new_page(self, *, viewport):
            page = Page()
            pages.append(page)
            return page

    browser = Browser()
    monkeypatch.setattr(render, "_get_browser", lambda: browser)
    live = render.LivePage(1280, 480, max_bytes=50)
    live.set("<p>one</p>")
    live.set("<p>one</p>")
    assert live.frame_jpeg() == b"x" * 40
    assert pages[0].html == ["<p>one</p>"]
    assert pages[0].qualities == [95, 85]
    browser.connected = False
    browser = Browser()
    live.set("<p>one</p>")
    assert len(pages) == 2
    assert pages[1].html == ["<p>one</p>"]
    live.close()
    assert pages[1].closed


def test_live_page_retries_failed_content_and_refuses_oversized_jpeg(monkeypatch):
    class Page:
        def __init__(self):
            self.html = []
            self.fail_once = True
        def set_content(self, html, wait_until):
            if html == "two" and self.fail_once:
                self.fail_once = False
                raise RuntimeError("transient set_content failure")
            self.html.append(html)
        def screenshot(self, *, type, quality):
            return b"x" * 40
        def close(self):
            pass
    page = Page()
    browser = type("Browser", (), {"new_page": lambda self, viewport: page})()
    monkeypatch.setattr(render, "_get_browser", lambda: browser)
    live = render.LivePage(1280, 480, max_bytes=20)
    live.set("one")
    with pytest.raises(RuntimeError, match="transient"):
        live.set("two")
    live.set("two")
    assert page.html == ["one", "two"]
    with pytest.raises(render.LiveFrameTooLarge):
        live.frame_jpeg()


def test_live_page_recovers_when_only_the_page_closes(monkeypatch):
    pages = []
    class Page:
        def __init__(self):
            self.closed = False
            self.html = []
        def is_closed(self):
            return self.closed
        def set_content(self, html, wait_until):
            self.html.append(html)
        def screenshot(self, *, type, quality):
            if self.closed:
                raise RuntimeError("page closed")
            return b"jpeg"
        def close(self):
            self.closed = True
    class Browser:
        def new_page(self, *, viewport):
            page = Page()
            pages.append(page)
            return page
    browser = Browser()
    monkeypatch.setattr(render, "_get_browser", lambda: browser)
    live = render.LivePage(1280, 480)
    live.set("animated")
    pages[0].close()
    assert live.frame_jpeg() == b"jpeg"
    assert len(pages) == 2 and pages[1].html == ["animated"]


def test_slow_live_preview_client_has_a_bounded_send():
    class SlowClient:
        async def send_json(self, payload):
            await asyncio.sleep(10)
    slow = SlowClient()
    clients = [slow]
    started = time.monotonic()
    asyncio.run(broadcast_safe({"preview_b64": "jpeg"}, clients[:], clients, timeout=0.03))
    assert time.monotonic() - started < 0.2
    assert clients == []


def test_only_displayed_animated_regions_enable_live():
    WIDGET_SPECS["clock"] = replace(WIDGET_SPECS["clock"], animated=True)
    scene = replace(Scene.default(), layout="full", regions=(Region(widget="clock"), None))
    assert has_animated_widget(scene)
    assert not has_animated_widget(Scene.default())
    WIDGET_SPECS["clock"] = replace(WIDGET_SPECS["clock"], animated=False)
    assert not has_animated_widget(scene)


def test_live_loop_publishes_jpeg_and_static_tick_stays_png(tmp_path):
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    store.scene = replace(Scene.default(), layout="full", regions=(Region(widget="clock"), None))
    store.save_now()  # S01-preview: Live shows saved scenes only
    sent = []
    class Sender:
        def send(self, frame):
            sent.append(frame)

    counter = 0
    def live_frame(html, width, height):
        nonlocal counter
        counter += 1
        return b"\xff\xd8" + str(counter).encode()

    app = create_app(store, render_hook=lambda: b"png", frame_sender=Sender(),
                     live_frame_hook=live_frame, scene_tick_seconds=0.05, live_target_fps=15)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        time.sleep(0.16)
        assert sent and all(frame == b"png" for frame in sent)
        WIDGET_SPECS["clock"] = replace(WIDGET_SPECS["clock"], animated=True)
        time.sleep(0.35)
        live = client.get("/api/status").json()["live"]
        assert live["active"] and live["target_fps"] == 15
        assert sum(frame.startswith(b"\xff\xd8") for frame in sent) >= 3
        WIDGET_SPECS["clock"] = replace(WIDGET_SPECS["clock"], animated=False)
        time.sleep(0.15)
        assert sent[-1] == b"png"


def test_no_panel_keeps_animated_scene_on_png_tick(tmp_path):
    WIDGET_SPECS["clock"] = replace(WIDGET_SPECS["clock"], animated=True)
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    store.scene = replace(Scene.default(), layout="full", regions=(Region(widget="clock"), None))
    store.save_now()  # S01-preview: Live shows saved scenes only
    rendered = []
    def render_png():
        rendered.append(True)
        return b"png"
    app = create_app(store, render_hook=render_png, scene_tick_seconds=0.05)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        time.sleep(0.2)
        assert len(rendered) >= 3
        assert not client.get("/api/status").json()["live"]["active"]


def test_video_takes_the_stream_then_live_resumes(tmp_path):
    WIDGET_SPECS["clock"] = replace(WIDGET_SPECS["clock"], animated=True)
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    store.scene = replace(Scene.default(), layout="full", regions=(Region(widget="clock"), None))
    store.save_now()  # S01-preview: Live shows saved scenes only
    sent = []
    class Sender:
        def send(self, frame):
            sent.append(frame)
    class Stream:
        def __init__(self, *args, **kwargs):
            self.closed = False
        def next_frame(self):
            time.sleep(0.01)
            return b"\xff\xd8video\xff\xd9"
        def close(self):
            self.closed = True
    app = create_app(store, render_hook=lambda: b"png", frame_sender=Sender(),
                     live_frame_hook=lambda *args: b"\xff\xd8live",
                     video_stream_factory=Stream, scene_tick_seconds=0.05)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        upload = client.post("/video-source", files={"file": ("clip.mov", io.BytesIO(b"synthetic"), "video/quicktime")})
        media_id = upload.json()["media_id"]
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            ws.receive_json()
            time.sleep(0.2)
            assert b"\xff\xd8live" in sent
            ws.send_json({"type": "startVideo", "media_id": media_id})
            time.sleep(0.2)
            assert b"\xff\xd8video\xff\xd9" in sent
            first_video = sent.index(b"\xff\xd8video\xff\xd9")
            assert b"\xff\xd8live" not in sent[first_video:]
            ws.send_json({"type": "stopVideo"})
            time.sleep(0.2)
            assert b"\xff\xd8live" in sent[first_video + 1:]


def test_switch_between_animated_scenes_drops_old_capture(tmp_path):
    WIDGET_SPECS["clock"] = replace(WIDGET_SPECS["clock"], animated=True)
    WIDGET_SPECS["photo"] = replace(WIDGET_SPECS["photo"], animated=True)
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    store.scene = replace(Scene.default(), layout="full", regions=(Region(widget="clock"), None))
    store.save_now()  # S01-preview: Live shows saved scenes only
    started = threading.Event()
    release = threading.Event()
    sent = []
    class Sender:
        def send(self, frame):
            sent.append(frame)
    def live_frame(markup, *args):
        if "clock-time" in markup and not started.is_set():
            started.set()
            release.wait(timeout=2)
        return b"\xff\xd8clock" if "clock-time" in markup else b"\xff\xd8photo"
    app = create_app(store, render_hook=lambda: b"png", frame_sender=Sender(),
                     live_frame_hook=live_frame, scene_tick_seconds=0.05)
    with TestClient(app, base_url="http://127.0.0.1"):
        assert started.wait(timeout=1)
        store.scene = replace(Scene.default(), layout="full", regions=(Region(widget="photo"), None))
        store.save_now()  # S01-preview: Live shows saved scenes only
        release.set()
        time.sleep(0.25)
    assert b"\xff\xd8clock" not in sent
    assert b"\xff\xd8photo" in sent


def test_slow_sender_falls_back_to_tick_once(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr("studio.server.LIVE_FALLBACK_SECONDS", 0.4)
    WIDGET_SPECS["clock"] = replace(WIDGET_SPECS["clock"], animated=True)
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    store.scene = replace(Scene.default(), layout="full", regions=(Region(widget="clock"), None))
    store.save_now()  # S01-preview: Live shows saved scenes only
    sent = []
    fallback_ack = threading.Event()
    class SlowSender:
        def send(self, frame):
            time.sleep(0.2)
            sent.append(frame)
            if frame == b"png":
                fallback_ack.set()
    app = create_app(store, render_hook=lambda: b"png", frame_sender=SlowSender(),
                     live_frame_hook=lambda *args: b"\xff\xd8live",
                     scene_tick_seconds=0.05)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        # Wait for the fallback ACK; capture eligibility can change before a
        # pending slow send finishes (the first PNG ACK was measured at 1.027 s).
        assert fallback_ack.wait(timeout=2.0), "fallback PNG was never acknowledged"
        assert not client.get("/api/status").json()["live"]["active"]
        assert any(frame == b"png" for frame in sent)
    assert caplog.text.count("using scene tick") == 1


def test_late_sustained_slowdown_falls_back_without_lifetime_average(tmp_path, monkeypatch):
    monkeypatch.setattr("studio.server.LIVE_FALLBACK_SECONDS", 0.4)
    WIDGET_SPECS["clock"] = replace(WIDGET_SPECS["clock"], animated=True)
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    store.scene = replace(Scene.default(), layout="full", regions=(Region(widget="clock"), None))
    store.save_now()  # S01-preview: Live shows saved scenes only
    class Sender:
        delay = 0.0
        def send(self, frame):
            time.sleep(self.delay)
    sender = Sender()
    app = create_app(store, render_hook=lambda: b"png", frame_sender=sender,
                     live_frame_hook=lambda *args: b"\xff\xd8live", scene_tick_seconds=0.05)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        time.sleep(1.5)
        assert client.get("/api/status").json()["live"]["active"]
        sender.delay = 0.2
        time.sleep(1.4)
        assert not client.get("/api/status").json()["live"]["active"]

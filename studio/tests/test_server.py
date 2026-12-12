import asyncio
import base64
import io
import json
import re
import signal
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from studio.events import Event
from studio.frame_sender import FrameSenderClosedError
from studio.media import MediaStaging
from studio.sources import SourceRegistry
from studio.sources.context import RenderContext
from studio.store import SceneStore
from studio.server import (
    create_app,
    _next_panel_retry_delay,
    PANEL_RETRY_MAX_SECONDS,
    PANEL_SEND_TIMEOUT_SECONDS,
)
from studio.thumbnails import (
    THUMBNAIL_REASON_RENDER_FAILED,
    THUMBNAIL_REASON_UNAVAILABLE,
    THUMBNAIL_REASON_WIDGET_FAILED,
)
from studio.web import broadcast_safe
from studio import templates
from studio.templates import compose_canvas_html
from studio.tests.editor_source import editor_source

RULES_FIXTURE = Path(__file__).parent / "fixtures" / "rules" / "rules.json"


def make_client(tmp_path, render_calls=None, sent_frames=None, frame_sender=None):
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)

    def render_hook() -> bytes:
        if render_calls is not None:
            render_calls.append(True)
        return b"fake-png"

    class FakeSender:
        def send(self, png_bytes: bytes) -> None:
            if sent_frames is not None:
                sent_frames.append(png_bytes)

    app = create_app(
        store,
        render_hook=render_hook,
        frame_sender=frame_sender if frame_sender is not None else FakeSender(),
    )
    return TestClient(app, base_url="http://127.0.0.1"), store


def test_get_root_serves_index_html(tmp_path):
    client, _ = make_client(tmp_path)
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]


def test_get_static_serves_css(tmp_path):
    client, _ = make_client(tmp_path)
    resp = client.get("/static/console.css")
    assert resp.status_code == 200


def test_static_route_rejects_path_traversal(tmp_path):
    client, _ = make_client(tmp_path)
    resp = client.get("/static/../server.py")
    assert resp.status_code == 404


def test_sample_photos_route_rejects_path_traversal(tmp_path):
    client, _ = make_client(tmp_path)
    resp = client.get("/sample-photos/../../studio/server.py")
    assert resp.status_code == 404


def test_websocket_connect_sends_scene_without_any_op(tmp_path):
    render_calls = []
    sent_frames = []
    client, store = make_client(tmp_path, render_calls, sent_frames)

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        msg = ws.receive_json()
        assert "error" not in msg
        assert msg["scene"] == store.scene.to_dict()
        assert msg["dirty"] is False
        assert msg["device"]["state"] == "connected"
        assert "preview_b64" in msg
        assert msg["preview_mime"] == "image/png"
        assert base64.b64decode(msg["preview_b64"]) == b"fake-png"

    assert len(render_calls) == 1
    assert sent_frames == [b"fake-png"]


def test_panel_starts_connecting_then_reports_retry_and_fresh_ack(tmp_path):
    class RecoveringSender:
        def __init__(self):
            self.calls = 0

        def send(self, _frame):
            self.calls += 1
            if self.calls == 1:
                time.sleep(0.05)
                raise FrameSenderClosedError("no panel")

    sender = RecoveringSender()
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    app = create_app(
        store,
        render_hook=lambda: b"fake-png",
        frame_sender=sender,
        panel_connected_at_start=False,
        scene_tick_seconds=0.02,
        panel_retry_initial_seconds=0.01,
        sources=[],
    )

    with TestClient(app, base_url="http://127.0.0.1") as client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            initial = ws.receive_json()
            assert initial["device"]["state"] == "connecting"
            assert initial["device"]["last_acknowledged_at_epoch"] is None
            retry = receive_until(ws, lambda msg: msg.get("device", {}).get("state") == "retrying")[-1]
            assert "retrying" in retry["device"]["message"]
            recovered = receive_until(ws, lambda msg: msg.get("device", {}).get("state") == "connected")[-1]
            assert recovered["device"]["last_acknowledged_at_epoch"] is not None

    assert sender.calls >= 2


def test_panel_retry_backoff_doubles_to_and_stays_at_maximum():
    assert _next_panel_retry_delay(0.5, 0.5) == 1.0
    assert _next_panel_retry_delay(16.0, 1.0) == PANEL_RETRY_MAX_SECONDS
    assert _next_panel_retry_delay(PANEL_RETRY_MAX_SECONDS, 1.0) == PANEL_RETRY_MAX_SECONDS


def test_stop_during_panel_handshake_sends_latest_scene_not_queued_video(tmp_path):
    class SlowHandshakeSender:
        def __init__(self):
            self.started = threading.Event()
            self.release = threading.Event()
            self.sent = []

        def connect(self):
            self.started.set()
            self.release.wait(2)

        def send_connected(self, frame):
            self.sent.append(frame)

    class OneFrameStream:
        def next_frame(self):
            return b"\xff\xd8video-frame\xff\xd9"

        def close(self):
            pass

    sender = SlowHandshakeSender()
    staging = MediaStaging(root=tmp_path / "staged")
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    app = create_app(
        store, render_hook=lambda: b"saved-scene", frame_sender=sender,
        media_staging=staging,
        video_stream_factory=lambda *args, **kwargs: OneFrameStream(),
        panel_connected_at_start=False, scene_tick_seconds=0, sources=[],
    )

    with TestClient(app, base_url="http://127.0.0.1") as client:
        media = client.post(
            "/video-source",
            files={"file": ("clip.mov", io.BytesIO(b"video"), "video/quicktime")},
        ).json()
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            ws.receive_json()
            assert sender.started.wait(1)
            ws.send_json({"type": "startVideo", "media_id": media["media_id"]})
            receive_until(ws, lambda msg: msg.get("video", {}).get("state") == "playing")
            ws.send_json({"type": "stopVideo"})
            receive_until(ws, lambda msg: msg.get("video", {}).get("state") == "stopped")
            sender.release.set()
            deadline = time.monotonic() + 1
            while not sender.sent and time.monotonic() < deadline:
                time.sleep(0.001)

    assert sender.sent == [b"saved-scene"]


def test_slow_panel_handshake_has_its_own_budget_before_send_watchdog(tmp_path):
    class SlowHandshakeSender:
        def __init__(self):
            self.connected = threading.Event()
            self.send_started = threading.Event()
            self.closed = 0

        def connect(self):
            time.sleep(0.08)  # longer than the frame's 0.03s ACK budget
            self.connected.set()

        def send_connected(self, _frame):
            assert self.connected.is_set()
            self.send_started.set()
            time.sleep(0.12)  # stalls only after handshake, then trips its watchdog

        def close(self):
            self.closed += 1

    sender = SlowHandshakeSender()
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    app = create_app(
        store, render_hook=lambda: b"fake-png", frame_sender=sender,
        panel_connected_at_start=False, scene_tick_seconds=0,
        panel_send_timeout_seconds=0.03, panel_send_abort_grace_seconds=0.01,
        sources=[],
    )

    with TestClient(app, base_url="http://127.0.0.1") as client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            initial = ws.receive_json()
            assert initial["device"]["state"] == "connecting"
            assert sender.send_started.wait(1)
            retry = receive_until(ws, lambda msg: msg.get("device", {}).get("state") == "retrying")[-1]
            assert retry["device"]["code"] == "send_timeout"

    assert sender.connected.is_set()
    assert sender.closed == 1


def test_cached_connection_does_not_flap_status_during_healthy_sends(tmp_path):
    class StableSender:
        def __init__(self):
            self.ready = False

        @property
        def connection_ready(self):
            return self.ready

        def connect(self):
            self.ready = True
            return (1280, 480)

        def send_connected(self, _frame):
            pass

    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    app = create_app(
        store, render_hook=lambda: b"fake-png", frame_sender=StableSender(),
        panel_connected_at_start=False, scene_tick_seconds=0.02, sources=[],
    )

    with TestClient(app, base_url="http://127.0.0.1") as client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            receive_until(ws, lambda msg: msg.get("device", {}).get("state") == "connected")
            later = [ws.receive_json() for _ in range(4)]

    assert all(msg.get("device", {}).get("state") != "connecting" for msg in later)


def test_websocket_apply_op_broadcasts_new_scene(tmp_path):
    render_calls = []
    sent_frames = []
    client, store = make_client(tmp_path, render_calls, sent_frames)

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()  # initial scene sent on connect

        ws.send_json({"type": "setWidget", "region": 0, "widget": "clock"})
        msg = ws.receive_json()
        assert msg["scene"]["regions"][0]["widget"] == "clock"
        assert msg["dirty"] is True
        # S01-preview: an edit is a draft change, not a Live frame.
        assert "preview_b64" not in msg
        assert "preview_mime" not in msg

    assert store.scene.regions[0].widget == "clock"
    assert len(render_calls) == 1  # connect only; the op rendered nothing for Live
    assert sent_frames == [b"fake-png"]


def test_websocket_broadcasts_to_second_connected_client(tmp_path):
    client, _ = make_client(tmp_path)

    with client.websocket_connect("ws://127.0.0.1/ws") as ws1, client.websocket_connect("ws://127.0.0.1/ws") as ws2:
        ws1.receive_json()  # ws1's own initial scene
        ws2.receive_json()  # ws2's own initial scene

        ws1.send_json({"type": "dropWidget", "widget": "clock", "target": "left"})
        msg1 = ws1.receive_json()
        msg2 = ws2.receive_json()
        assert msg1["scene"]["regions"][0]["widget"] == "clock"
        assert msg2["scene"]["regions"][0]["widget"] == "clock"
        assert "preview_b64" not in msg1  # draft state only; Live frames are separate
        assert "preview_b64" not in msg2


def test_websocket_invalid_op_returns_error_without_broadcast(tmp_path):
    render_calls = []
    client, store = make_client(tmp_path, render_calls)

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()  # initial scene sent on connect
        initial_calls = len(render_calls)

        ws.send_json({"type": "setWidget", "region": 0, "widget": "not-a-real-widget"})
        msg = ws.receive_json()
        assert "error" in msg

    assert store.scene.regions[0] is None  # unchanged
    assert len(render_calls) == initial_calls  # no render for the rejected op


def test_websocket_rejected_set_widget_setting_names_the_op(tmp_path):
    client, store = make_client(tmp_path)

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()  # initial scene sent on connect
        ws.send_json({"type": "dropWidget", "widget": "clock", "target": "center"})
        ws.receive_json()

        ws.send_json({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "x" * 200})
        msg = ws.receive_json()
        assert msg["op"] == "setWidgetSetting"
        assert "maximum length" in msg["error"]


def test_websocket_rejected_set_widget_names_the_op(tmp_path):
    client, store = make_client(tmp_path)

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()  # initial scene sent on connect

        ws.send_json({"type": "setWidget", "region": 9, "widget": "clock"})
        msg = ws.receive_json()
        assert msg["op"] == "setWidget"
        assert "error" in msg


def test_websocket_rejected_slot_ops_name_their_own_op(tmp_path):
    client, store = make_client(tmp_path)

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()  # initial scene sent on connect

        ws.send_json({"type": "saveSceneToSlot", "slot": 9})
        msg = ws.receive_json()
        assert msg["op"] == "saveSceneToSlot"
        assert "error" in msg

        ws.send_json({"type": "switchSceneSlot", "slot": 9})
        msg = ws.receive_json()
        assert msg["op"] == "switchSceneSlot"
        assert "error" in msg


def test_sample_photos_route_serves_file(tmp_path, monkeypatch):
    # The repo no longer tracks the personal sample photos (U31 F6): serve a
    # tiny synthetic JPEG from a temp directory so a fresh clone passes.
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "a.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 16 + b"\xff\xd9")
    monkeypatch.setattr("studio.asset_routes.SAMPLE_PHOTOS_DIR", photos)
    client, _ = make_client(tmp_path)
    resp = client.get("/sample-photos/a.jpg")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/jpeg"
    assert resp.content[:2] == b"\xff\xd8"


def test_render_endpoint_returns_canvas_only_html(tmp_path):
    client, _ = make_client(tmp_path)
    resp = client.get("/render")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "/static/widgets.css" in resp.text
    assert "console.css" not in resp.text
    assert "workbench.css" not in resp.text
    assert 'class="A"' not in resp.text
    assert 'class="B"' not in resp.text


def test_get_widget_specs_serves_the_settings_schema_payload(tmp_path):
    from studio.spec_payload import widget_specs_payload

    client, _ = make_client(tmp_path)
    resp = client.get("/widget-specs")
    assert resp.status_code == 200
    assert resp.json() == widget_specs_payload()


def test_websocket_frame_sender_closed_error_does_not_crash_loop(tmp_path):
    class ExplodingSender:
        def __init__(self):
            self.calls = 0

        def send(self, png_bytes: bytes) -> None:
            self.calls += 1
            raise FrameSenderClosedError("pipe closed")

    sender = ExplodingSender()
    client, store = make_client(tmp_path, frame_sender=sender)

    def receive_scene(ws):
        while True:
            message = ws.receive_json()
            if "scene" in message:
                return message

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        receive_scene(ws)  # initial scene sent on connect

        ws.send_json({"type": "setWidget", "region": 0, "widget": "clock"})
        msg = receive_scene(ws)
        assert msg["scene"]["regions"][0]["widget"] == "clock"

        # loop keeps serving after the FrameSenderClosedError
        ws.send_json({"type": "setWidget", "region": 0, "widget": "photo"})
        msg2 = receive_scene(ws)
        assert msg2["scene"]["regions"][0]["widget"] == "photo"

    assert sender.calls == 1  # the initial connect frame only; edits never reach the sender
    assert store.scene.regions[0].widget == "photo"


def test_save_and_discard_are_explicit_draft_operations(tmp_path):
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    app = create_app(store, render_hook=lambda: b"fake-png")

    with TestClient(app, base_url="http://127.0.0.1") as client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            assert ws.receive_json()["dirty"] is False
            ws.send_json({"type": "dropWidget", "widget": "clock", "target": "center"})
            assert ws.receive_json()["dirty"] is True
            ws.send_json({"type": "saveScene"})
            assert ws.receive_json()["dirty"] is False
            assert store.slots_path.exists()
            ws.send_json({"type": "dropWidget", "widget": "weather", "target": "center"})
            assert ws.receive_json()["dirty"] is True
            ws.send_json({"type": "discardScene"})
            message = ws.receive_json()
            assert message["dirty"] is False
            assert message["scene"]["regions"][0]["widget"] == "clock"


def test_no_panel_mode_reports_preview_only(tmp_path):
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    app = create_app(store, render_hook=lambda: b"fake-png")

    with TestClient(app, base_url="http://127.0.0.1") as client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            assert ws.receive_json()["device"]["state"] == "preview-only"


def test_broadcast_safe_drops_dead_client_without_raising():
    class FakeWs:
        def __init__(self, name, fail=False):
            self.name = name
            self.fail = fail
            self.received = []

        async def send_json(self, payload):
            if self.fail:
                raise RuntimeError("connection dead")
            self.received.append(payload)

    healthy = FakeWs("healthy")
    dead = FakeWs("dead", fail=True)
    clients = [healthy, dead]

    asyncio.run(broadcast_safe({"scene": "x"}, list(clients), clients))

    assert healthy.received == [{"scene": "x"}]
    assert dead not in clients
    assert healthy in clients


def test_abrupt_websocket_close_stops_video_and_clears_staging(tmp_path):
    class ForeverStream:
        def __init__(self, *args, **kwargs):
            self.closed = False

        def next_frame(self) -> bytes:
            return b"\\xff\\xd8jpeg\\xff\\xd9"

        def close(self) -> None:
            self.closed = True

    stream = ForeverStream()
    staging = MediaStaging(root=tmp_path / "staged")
    staged = staging.stage("clip.mov", io.BytesIO(b"video-bytes"))
    staging.prepare(staged.media_id, stream, stream.next_frame())
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    app = create_app(
        store,
        render_hook=lambda: b"fake-png",
        frame_sender=SimpleNamespace(send=lambda frame: None),
        video_stream_factory=lambda *args, **kwargs: stream,
        media_staging=staging,
    )
    ws_route = next(route for route in app.routes if getattr(route, "path", None) == "/ws")

    class AbruptWebSocket:
        headers = {}  # Non-browser client: no Origin header.
        def __init__(self):
            self.messages = []
            self.receives = iter(
                [
                    {"type": "connectionPing", "nonce": "test-nonce"},
                    {"type": "startVideo", "media_id": staged.media_id},
                ]
            )

        async def accept(self):
            pass

        async def send_json(self, payload):
            self.messages.append(payload)

        async def receive_json(self):
            try:
                return next(self.receives)
            except StopIteration as exc:
                raise RuntimeError("WebSocket is not connected") from exc

    websocket = AbruptWebSocket()
    asyncio.run(ws_route.endpoint(websocket))

    assert stream.closed
    assert staging.current is None
    assert any(message.get("video", {}).get("state") == "starting" for message in websocket.messages)
    assert {"type": "connectionPong", "nonce": "test-nonce"} in websocket.messages


def test_panel_send_timeout_seconds_is_unchanged_at_two_seconds():
    """The 2026-09-14 reconnect-repair packet is explicitly not authorized
    to weaken this: it is validated by #24's physical acknowledged-send
    timing evidence for an already-connected helper's steady-state send,
    a different failure mode than the cold-connect case this packet fixes.
    studio/tests/test_scene_tick.py's
    test_a_timed_out_panel_send_is_aborted_and_the_next_frame_can_send and
    test_close_aborts_a_blocked_send_without_allowing_a_late_restart (in
    test_frame_sender.py) exercise the behavior this constant gates; this
    just pins the value itself against an accidental change."""
    assert PANEL_SEND_TIMEOUT_SECONDS == 2.0


# --- U8 display controller: /render shows the displayed scene, /rules ---


class FakeClock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def scene_with_label(label: str) -> dict:
    return {
        "layout": "full",
        "regions": [{"widget": "clock", "settings": {"label": label}}],
    }


def make_labeled_store(tmp_path) -> SceneStore:
    """A store whose slots carry distinct clock labels, so /render HTML and
    scene dicts identify which slot is on display."""
    slots = {
        "active": 1,
        "slots": [
            scene_with_label(label)
            for label in ("Slot One", "Slot Two", "Slot Three", "Slot Four")
        ],
    }
    (tmp_path / "slots.json").write_text(json.dumps(slots))
    return SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)


def make_rules_app(tmp_path, rules_path=RULES_FIXTURE, registry=None):
    store = make_labeled_store(tmp_path)
    app = create_app(
        store,
        render_hook=lambda: b"fake-png",
        source_registry=registry,
        rules_path=rules_path,
    )
    return TestClient(app, base_url="http://127.0.0.1"), store, app


def test_render_shows_the_rule_slot_scene_and_leaves_the_editing_scene_alone(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    client, store, _ = make_rules_app(tmp_path, registry=registry)

    resp = client.get("/render")
    assert "Slot One" in resp.text  # no rule has matched yet

    client.post("/events", json={"source_id": "agent:claude-code", "kind": "session_stop"})

    resp = client.get("/render")
    assert "Slot Two" in resp.text  # rule 1 matches: agent:claude-code is idle
    assert "Slot One" not in resp.text
    # The scene the owner edits is untouched by the rule.
    assert store.scene.regions[0].settings["label"] == "Slot One"

    client.post("/events", json={"source_id": "agent:claude-code", "kind": "resumed"})

    resp = client.get("/render")
    assert "Slot One" in resp.text  # the condition cleared: back to the active slot
    assert "Slot Two" not in resp.text


def test_render_with_rules_path_none_is_store_scene_identity_and_frozen_clock_oracle(
    tmp_path,
):
    """With no rules file, the displayed scene IS the store's scene (identity,
    not text equality) and /render equals the compose oracle at the same
    frozen clock. The scene is a weather widget: the clock widget embeds
    `datetime.now()` text, which would make even identical scenes render
    different bytes across calls."""
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    slots = {
        "active": 1,
        "slots": [
            {
                "layout": "full",
                "regions": [{"widget": "weather", "settings": {"place": "Oracle City"}}],
            },
            None,
            None,
            None,
        ],
    }
    (tmp_path / "slots.json").write_text(json.dumps(slots))
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    app = create_app(
        store,
        render_hook=lambda: b"fake-png",
        source_registry=registry,
        rules_path=None,
    )
    client = TestClient(app, base_url="http://127.0.0.1")

    assert app.state.display.displayed_scene() is store.scene

    resp = client.get("/render")
    oracle = compose_canvas_html(
        store.scene,
        RenderContext(now=registry.clock(), sources=registry.snapshots()),
    )
    assert resp.text == oracle


def test_get_rules_serves_parsed_rules_from_the_fixture(tmp_path):
    client, _, _ = make_rules_app(tmp_path)

    resp = client.get("/rules")

    assert resp.status_code == 200
    assert resp.json() == {
        "rules": [
            {"if": {"source": "agent:claude-code", "state": "idle"}, "show": 2},
            {"if": {"source": "weather", "state": "error"}, "show": 3},
        ],
        "warnings": [],
    }


def test_get_rules_serves_a_schedule_rule(tmp_path):
    rules_path = tmp_path / "rules.json"
    rules_path.write_text(
        json.dumps(
            {
                "rules": [
                    {
                        "if": {
                            "time": {
                                "start": "09:00",
                                "end": "17:00",
                                "days": ["mon", "tue", "wed", "thu", "fri"],
                            }
                        },
                        "show": 2,
                    }
                ]
            }
        )
    )
    client, _, _ = make_rules_app(tmp_path, rules_path=rules_path)

    resp = client.get("/rules")

    assert resp.status_code == 200
    assert resp.json() == {
        "rules": [
            {
                "if": {
                    "time": {
                        "start": "09:00",
                        "end": "17:00",
                        "days": ["mon", "tue", "wed", "thu", "fri"],
                    }
                },
                "show": 2,
            }
        ],
        "warnings": [],
    }


def test_get_rules_lists_warnings_and_no_filesystem_paths(tmp_path):
    rules_path = tmp_path / "rules.json"
    rules_path.write_text(
        json.dumps(
            {
                "rules": [
                    {"if": {"source": "s", "state": "active"}, "show": 9},
                    {"if": {"source": "s", "state": "idle"}, "show": 2},
                ]
            }
        )
    )
    client, _, _ = make_rules_app(tmp_path, rules_path=rules_path)

    resp = client.get("/rules")

    payload = resp.json()
    assert payload["rules"] == [{"if": {"source": "s", "state": "idle"}, "show": 2}]
    assert len(payload["warnings"]) == 1
    assert "rule 0" in payload["warnings"][0]
    assert str(rules_path) not in resp.text
    assert "rules.json" not in resp.text


def test_rules_endpoint_rejects_non_loopback_clients(tmp_path):
    _, _, app = make_rules_app(tmp_path)
    outside = TestClient(app, base_url="http://127.0.0.1", client=("203.0.113.5", 50000))

    resp = outside.get("/rules")

    assert resp.status_code == 403


# --- U9 manual override: showSlot / resumeAutomation ops + display payload ---


def make_override_client(tmp_path, registry, render_calls=None, sent_frames=None,
                         *, video_stream_factory=None, staging=None):
    store = make_labeled_store(tmp_path)

    def render_hook() -> bytes:
        if render_calls is not None:
            render_calls.append(True)
        return b"fake-png"

    kwargs = {}
    if video_stream_factory is not None:
        kwargs["video_stream_factory"] = video_stream_factory
    if staging is not None:
        kwargs["media_staging"] = staging

    class FakeSender:
        def send(self, png_bytes: bytes) -> None:
            if sent_frames is not None:
                sent_frames.append(png_bytes)

    app = create_app(
        store,
        render_hook=render_hook,
        frame_sender=FakeSender(),
        source_registry=registry,
        rules_path=RULES_FIXTURE,
        **kwargs,
    )
    return TestClient(app, base_url="http://127.0.0.1"), store, app


def idle_registry() -> SourceRegistry:
    """agent:claude-code idle, so the fixture's rule 0 claims slot 2."""
    registry = SourceRegistry(clock=FakeClock())
    registry.register("agent:claude-code", stale_after=300.0)
    registry.ingest(Event(source_id="agent:claude-code", kind="session_stop", at=1000.0))
    return registry


def test_initial_payload_carries_the_display_key(tmp_path):
    client, _, _ = make_override_client(tmp_path, idle_registry())

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        msg = ws.receive_json()
        assert msg["display"] == {
            "tier": "rule-match", "slot": 2, "override": False,
            "interrupt": {"active": False, "source": None, "dismissible": True},
            "toast": {"active": False},
            "last_render_error": None,
            "alerts": {"interrupt_enabled": True, "toast_enabled": True,
             "status_alert_enabled": True, "status_toast_enabled": True,
             "scores_goal_toast_enabled": True, "scores_final_toast_enabled": True},
        }


def test_show_slot_op_pins_the_override_and_broadcasts_immediately(tmp_path):
    render_calls = []
    client, store, app = make_override_client(tmp_path, idle_registry(), render_calls)

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()  # initial payload
        connects = len(render_calls)

        ws.send_json({"type": "showSlot", "slot": 4})
        msg = ws.receive_json()

        assert msg["display"] == {
            "tier": "manual-override", "slot": 4, "override": True,
            "interrupt": {"active": False, "source": None, "dismissible": True},
            "toast": {"active": False},
            "last_render_error": None,
            "alerts": {"interrupt_enabled": True, "toast_enabled": True,
             "status_alert_enabled": True, "status_toast_enabled": True,
             "scores_goal_toast_enabled": True, "scores_final_toast_enabled": True},
        }
        assert msg["preview_mime"] == "image/png"
        assert base64.b64decode(msg["preview_b64"]) == b"fake-png"
        # Runtime state only: the editor scene is untouched by the pin.
        assert msg["scene"]["regions"][0]["settings"]["label"] == "Slot One"
        assert msg["dirty"] is False
        assert app.state.display.override_active is True
        # Mirrors switchSceneSlot's locked render+publish, so "immediately"
        # is real: exactly one render happened for this op.
        assert len(render_calls) == connects + 1

    resp = client.get("/render")
    assert "Slot Four" in resp.text
    assert "Slot One" not in resp.text


def test_show_slot_with_a_bad_slot_is_rejected_and_pins_nothing(tmp_path):
    client, store, app = make_override_client(tmp_path, idle_registry())

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()  # initial payload

        ws.send_json({"type": "showSlot", "slot": 9})
        error = ws.receive_json()
        assert error["op"] == "showSlot"
        assert "slot" in error["error"]

        # Exactly one message answered the rejected op: the next broadcast is
        # the response to the following valid op, nothing queued behind it.
        ws.send_json({"type": "saveScene"})
        following = ws.receive_json()
        assert "error" not in following
        assert following["dirty"] is False

    assert app.state.display.override_active is False
    assert store.scene.regions[0].settings["label"] == "Slot One"


def test_resume_automation_op_hands_control_back_to_the_rules(tmp_path):
    client, store, app = make_override_client(tmp_path, idle_registry())

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()  # initial payload
        ws.send_json({"type": "showSlot", "slot": 4})
        assert ws.receive_json()["display"]["override"] is True

        ws.send_json({"type": "resumeAutomation"})
        msg = ws.receive_json()

        assert msg["display"] == {
            "tier": "rule-match", "slot": 2, "override": False,
            "interrupt": {"active": False, "source": None, "dismissible": True},
            "toast": {"active": False},
            "last_render_error": None,
            "alerts": {"interrupt_enabled": True, "toast_enabled": True,
             "status_alert_enabled": True, "status_toast_enabled": True,
             "scores_goal_toast_enabled": True, "scores_final_toast_enabled": True},
        }
        assert app.state.display.override_active is False
        # No save/discard side effects: the draft state and editor scene are
        # exactly as the pin left them.
        assert msg["scene"]["regions"][0]["settings"]["label"] == "Slot One"

    resp = client.get("/render")
    assert "Slot Two" in resp.text  # the rule reclaims
    assert "Slot Four" not in resp.text


def test_show_slot_during_video_defers_the_frame_but_updates_the_payload(tmp_path):
    """While video owns the frame stream the pin is recorded and announced,
    but no scene PNG is rendered or sent into the JPEG stream."""
    render_calls = []
    sent_frames = []
    staging = MediaStaging(root=tmp_path / "staged")

    class EndlessStream:
        def __init__(self, *args, **kwargs):
            self.closed = False

        def next_frame(self) -> bytes:
            return b"\xff\xd8jpeg\xff\xd9"

        def close(self) -> None:
            self.closed = True

    client, store, app = make_override_client(
        tmp_path, idle_registry(), render_calls, sent_frames,
        video_stream_factory=lambda *args, **kwargs: EndlessStream(),
        staging=staging,
    )

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()  # initial payload
        media = client.post(
            "/video-source",
            files={"file": ("clip.mov", io.BytesIO(b"video-bytes"), "video/quicktime")},
        ).json()
        ws.send_json({"type": "startVideo", "media_id": media["media_id"]})
        assert ws.receive_json()["video"]["state"] == "starting"

        connects = len(render_calls)
        png_sends = sent_frames.count(b"fake-png")
        ws.send_json({"type": "showSlot", "slot": 4})

        def receive_display_only():
            while True:
                message = ws.receive_json()
                if "error" in message:
                    raise AssertionError(f"showSlot was rejected during video: {message}")
                if "display" in message and "preview_b64" not in message:
                    return message

        msg = receive_display_only()
        assert msg["display"] == {
            "tier": "manual-override", "slot": 4, "override": True,
            "interrupt": {"active": False, "source": None, "dismissible": True},
            "toast": {"active": False},
            "last_render_error": None,
            "alerts": {"interrupt_enabled": True, "toast_enabled": True,
             "status_alert_enabled": True, "status_toast_enabled": True,
             "scores_goal_toast_enabled": True, "scores_final_toast_enabled": True},
        }
        assert len(render_calls) == connects  # no render during video
        assert sent_frames.count(b"fake-png") == png_sends  # no scene frame either

        following = ws.receive_json()
        assert following["video"]["state"] == "playing"  # video was not stopped

        ws.send_json({"type": "stopVideo"})
        while True:
            stopped = ws.receive_json()
            if stopped.get("video", {}).get("state") == "stopped":
                break
        # After video stops the pinned slot is what renders.
        assert stopped["display"] == {
            "tier": "manual-override", "slot": 4, "override": True,
            "interrupt": {"active": False, "source": None, "dismissible": True},
            "toast": {"active": False},
            "last_render_error": None,
            "alerts": {"interrupt_enabled": True, "toast_enabled": True,
             "status_alert_enabled": True, "status_toast_enabled": True,
             "scores_goal_toast_enabled": True, "scores_final_toast_enabled": True},
        }
        assert app.state.display.displayed_scene().regions[0].settings["label"] == "Slot Four"


def test_console_shows_the_override_strip_and_wired_show_controls():
    app_js = editor_source()
    css = (Path(__file__).resolve().parent.parent / "static" / "console.css").read_text()
    # Per-slot Show buttons that send showSlot directly (never the dirty prompt).
    assert "scene-slot-show" in app_js
    assert "data-show-slot" in app_js
    assert "type: 'showSlot'" in app_js
    # The pinned strip and its resume control.
    assert "overrideStripHTML" in app_js
    assert "Manual override" in app_js
    assert "id=\"resumeAutomation\"" in app_js
    assert "type: 'resumeAutomation'" in app_js
    # The display payload key is consumed into its own state var.
    assert "displayInfo" in app_js
    assert "msg.display" in app_js
    assert ".override-strip" in css


# --- U13: agent-waiting interrupt, work toast, display payload ---


def make_u13_app(
    tmp_path,
    registry=None,
    *,
    rules_path=None,
    settings_path=None,
    tick=1.0,
    stream_factory=None,
):
    store = SceneStore(path=tmp_path / "u13-scene.json", schedule=lambda delay, fn: None)
    kwargs = {
        "render_hook": lambda: b"fake-png",
        "source_registry": registry,
        "rules_path": rules_path,
        "settings_path": settings_path,
        "scene_tick_seconds": tick,
    }
    if stream_factory is not None:
        kwargs["video_stream_factory"] = stream_factory
        kwargs["media_staging"] = MediaStaging(root=tmp_path / "u13-staged")
    return create_app(store, **kwargs)


WAITING_EVENT = {
    "source_id": "agent:test:demo",
    "kind": "waiting",
    "payload": {
        "harness": "claude-code",
        "model": "test-model",
        "session_name": "Deploy staging",
    },
}


def test_ws_initial_payload_carries_the_display_key(tmp_path):
    client, _ = make_client(tmp_path)

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        msg = ws.receive_json()

    # U9's immediate evaluation decides once at connect, so the initial key
    # already carries the live ladder decision rather than the pre-decision
    # null tier a no-rules app would otherwise report.
    assert msg["display"] == {
        "tier": "active-slot",
        "slot": 1,
        "override": False,
        "interrupt": {"active": False, "source": None, "dismissible": True},
        "toast": {"active": False},
        "last_render_error": None,
        "alerts": {"interrupt_enabled": True, "toast_enabled": True,
             "status_alert_enabled": True, "status_toast_enabled": True,
             "scores_goal_toast_enabled": True, "scores_final_toast_enabled": True},
    }


def test_ws_tick_broadcast_carries_the_live_display_key(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    app = make_u13_app(tmp_path, registry, tick=0.02)
    client = TestClient(app, base_url="http://127.0.0.1")

    with client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            ws.receive_json()  # initial payload
            client.post("/events", json=WAITING_EVENT)
            deadline = time.monotonic() + 5.0
            payload = None
            while time.monotonic() < deadline:
                msg = ws.receive_json()
                if msg.get("display", {}).get("interrupt", {}).get("active"):
                    payload = msg
                    break
            assert payload is not None, "no tick broadcast carried the active interrupt"
            assert payload["display"] == {
                "tier": "agent-waiting",
                "slot": 1,
                "override": False,
                "interrupt": {
                    "active": True,
                    "source": "agent:test:demo",
                    "dismissible": True,
                },
                "toast": {"active": False},
                "last_render_error": None,
                "alerts": {"interrupt_enabled": True, "toast_enabled": True,
             "status_alert_enabled": True, "status_toast_enabled": True,
             "scores_goal_toast_enabled": True, "scores_final_toast_enabled": True},
            }


def test_render_shows_the_full_canvas_interrupt_notice_naming_the_session(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    app = make_u13_app(tmp_path, registry)
    client = TestClient(app, base_url="http://127.0.0.1")

    client.post("/events", json=WAITING_EVENT)
    resp = client.get("/render")

    assert '<div class="interrupt-notice">' in resp.text
    assert "Agent needs input" in resp.text
    assert "Deploy staging" in resp.text
    assert "claude-code" in resp.text
    assert "test-model" in resp.text
    assert "work-toast" not in resp.text


def test_render_notice_clears_on_resumed(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    app = make_u13_app(tmp_path, registry)
    client = TestClient(app, base_url="http://127.0.0.1")

    client.post("/events", json=WAITING_EVENT)
    assert "interrupt-notice" in client.get("/render").text

    client.post(
        "/events",
        json={"source_id": "agent:test:demo", "kind": "resumed"},
    )
    assert "interrupt-notice" not in client.get("/render").text


def test_render_shows_the_toast_naming_the_session_then_it_expires(tmp_path):
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    app = make_u13_app(tmp_path, registry)
    client = TestClient(app, base_url="http://127.0.0.1")

    client.post(
        "/events",
        json={
            "source_id": "agent:test:demo",
            "kind": "done",
            "payload": {"session_name": "Deploy staging"},
        },
    )
    resp = client.get("/render")
    assert '<div class="work-toast">' in resp.text
    assert "Deploy staging finished work" in resp.text
    assert "interrupt-notice" not in resp.text

    clock.now = 1030.0  # default toast_seconds is 30: the window just closed
    assert "work-toast" not in client.get("/render").text


def test_render_toast_for_an_unnamed_session_uses_the_generic_copy(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    app = make_u13_app(tmp_path, registry)
    client = TestClient(app, base_url="http://127.0.0.1")

    client.post(
        "/events",
        json={"source_id": "agent:test:anon", "kind": "done"},
    )

    resp = client.get("/render")
    assert "an agent session finished work" in resp.text


def test_settings_path_seeds_the_controller_settings(tmp_path):
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(json.dumps({"toast_seconds": 5}))

    app = make_u13_app(tmp_path, settings_path=settings_path)

    assert app.state.display.settings["toast_seconds"] == 5.0
    assert app.state.display.settings["interrupt_dismissible"] is True


def test_settings_path_none_leaves_every_default_in_place(tmp_path):
    app = make_u13_app(tmp_path)

    assert app.state.display.settings == {
        "toast_seconds": 30.0,
        "interrupt_clear_on_resume": True,
        "interrupt_dismissible": True,
        "interrupt_enabled": True,
        "toast_enabled": True,
        "status_alert_enabled": True,
        "status_toast_enabled": True,
        "scores_goal_toast_enabled": True,
        "scores_final_toast_enabled": True,
    }


def test_dismissInterrupt_op_clears_the_claim_and_broadcasts(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    app = make_u13_app(tmp_path, registry)
    client = TestClient(app, base_url="http://127.0.0.1")
    client.post("/events", json=WAITING_EVENT)

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
        assert initial["display"]["interrupt"]["active"] is True
        ws.send_json({"type": "dismissInterrupt", "source": "agent:test:demo"})
        msg = ws.receive_json()
        assert "error" not in msg
        assert msg["display"]["interrupt"]["active"] is False

    assert "interrupt-notice" not in client.get("/render").text


def test_dismissInterrupt_rejection_names_the_op(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    app = make_u13_app(tmp_path, registry)
    client = TestClient(app, base_url="http://127.0.0.1")

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "dismissInterrupt", "source": "agent:test:demo"})
        msg = ws.receive_json()

    assert msg["op"] == "dismissInterrupt"
    assert "no active" in msg["error"]


def test_dismissInterrupt_is_rejected_when_not_dismissible(tmp_path):
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(json.dumps({"interrupt_dismissible": False}))
    registry = SourceRegistry(clock=FakeClock())
    app = make_u13_app(tmp_path, registry, settings_path=settings_path)
    client = TestClient(app, base_url="http://127.0.0.1")
    client.post("/events", json=WAITING_EVENT)

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
        assert initial["display"]["interrupt"]["dismissible"] is False
        ws.send_json({"type": "dismissInterrupt", "source": "agent:test:demo"})
        msg = ws.receive_json()

    assert msg["op"] == "dismissInterrupt"
    assert msg["error"]
    # The claim survives the rejected dismissal.
    assert "interrupt-notice" in client.get("/render").text


def test_the_tick_stops_video_when_the_interrupt_claims(tmp_path):
    """5A: the interrupt outranks playback. The tick body runs every second
    even while video owns the frame stream, so it is where a claim that
    arrives mid-playback gets noticed — nothing renders during video, so the
    decision must be recomputed there, not read from the stale trace."""

    class ForeverStream:
        def __init__(self, *args, **kwargs):
            self.closed = False

        def next_frame(self) -> bytes:
            time.sleep(0.005)
            return b"\xff\xd8jpeg\xff\xd9"

        def close(self) -> None:
            self.closed = True

    streams = []

    def make_stream(*args, **kwargs):
        stream = ForeverStream()
        streams.append(stream)
        return stream

    app = make_u13_app(tmp_path, tick=0.02, stream_factory=make_stream)
    client = TestClient(app, base_url="http://127.0.0.1")

    with client:
        upload = client.post(
            "/video-source",
            files={"file": ("clip.mov", io.BytesIO(b"video-bytes"), "video/quicktime")},
        )
        media_id = upload.json()["media_id"]
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            ws.receive_json()
            ws.send_json({"type": "startVideo", "media_id": media_id})
            time.sleep(0.1)
            assert streams and not streams[-1].closed, "video never started"

            client.post("/events", json=WAITING_EVENT)
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and not streams[-1].closed:
                time.sleep(0.02)

            assert streams[-1].closed, (
                "the scene tick did not stop a playing video after the "
                "agent-waiting interrupt claimed"
            )


# --- U10: GET /why — the "why is this showing?" inspector --------------------


WEATHER_FALLBACK_SCENE = {
    "layout": "full",
    "regions": [{"widget": "weather", "fallback": "clock", "settings": {}}],
}


def make_why_app(
    tmp_path,
    registry,
    *,
    scene=WEATHER_FALLBACK_SCENE,
    rules_path=RULES_FIXTURE,
    render_calls=None,
    stem="why",
):
    """An app whose scene and every saved slot are `scene`, so the region
    rows describe the same weather region whatever tier claims the display.
    Each call gets its own subdirectory: slots.json always sits beside
    scene.json under a fixed name."""
    store_dir = tmp_path / stem
    store_dir.mkdir(parents=True, exist_ok=True)
    (store_dir / "slots.json").write_text(
        json.dumps({"active": 1, "slots": [scene, scene, scene, scene]})
    )
    store = SceneStore(path=store_dir / "scene.json", schedule=lambda delay, fn: None)

    def render_hook() -> bytes:
        if render_calls is not None:
            render_calls.append(True)
        return b"fake-png"

    app = create_app(
        store,
        render_hook=render_hook,
        source_registry=registry,
        rules_path=rules_path,
    )
    return TestClient(app, base_url="http://127.0.0.1"), store, app


def test_why_payload_shape_decision_display_and_null_rows(tmp_path):
    """The payload carries the fresh decision trace, the ws display dict, and
    one entry per region of the displayed scene; an unbound kind (clock) and
    an empty slot read null for source/state/pill/reason instead of crashing."""
    scene = {"layout": "split", "regions": [{"widget": "clock", "settings": {}}, None]}
    registry = SourceRegistry(clock=FakeClock(1000.0))
    client, _, _ = make_why_app(tmp_path, registry, scene=scene, rules_path=None)

    resp = client.get("/why")

    assert resp.status_code == 200
    payload = resp.json()
    assert payload["now"] == 1000.0
    assert payload["decision"] == {
        "tier": "active-slot",
        "rule": None,
        "slot": 1,
        "reason": "no rule matched; showing the active slot",
        "evaluated": [],
    }
    assert payload["display"] == {
        "tier": "active-slot",
        "slot": 1,
        "override": False,
        "interrupt": {"active": False, "source": None, "dismissible": True},
        "toast": {"active": False},
        "last_render_error": None,
        "alerts": {"interrupt_enabled": True, "toast_enabled": True,
             "status_alert_enabled": True, "status_toast_enabled": True,
             "scores_goal_toast_enabled": True, "scores_final_toast_enabled": True},
    }
    assert payload["regions"] == [
        {"index": 0, "widget": "clock", "source": None, "state": None,
         "pill": None, "reason": None, "fallback": "", "fallback_active": False, "render_error": False},
        {"index": 1, "widget": None, "source": None, "state": None,
         "pill": None, "reason": None, "fallback": "", "fallback_active": False, "render_error": False},
    ]


def test_why_region_row_reads_the_live_snapshot_and_evaluated_rules(tmp_path):
    """A bound region with a snapshot names its source and live state, and
    the decision lists every evaluated rule in order with its match."""
    rules_path = tmp_path / "why-rules.json"
    rules_path.write_text(json.dumps({"rules": [
        {"if": {"source": "agent:claude-code", "state": "idle"}, "show": 2},
        {"if": {"source": "weather", "state": "active"}, "show": 2},
    ]}))
    registry = SourceRegistry(clock=FakeClock(1000.0))
    registry.ingest(Event(source_id="weather", kind="update", at=1000.0))
    client, _, _ = make_why_app(tmp_path, registry, rules_path=rules_path)

    payload = client.get("/why").json()

    assert payload["decision"]["tier"] == "rule-match"
    assert payload["decision"]["slot"] == 2
    assert payload["decision"]["evaluated"] == [
        {"rule": 0, "matched": False},
        {"rule": 1, "matched": True},
    ]
    assert payload["regions"] == [
        {"index": 0, "widget": "weather", "source": "weather", "state": "active",
         "pill": None, "reason": None, "fallback": "clock", "fallback_active": False, "render_error": False},
    ]


def test_why_fallback_active_only_on_the_degraded_states(tmp_path):
    """fallback_active is true exactly while the source sits in a state that
    swaps in the fallback body (error/unavailable since U21, the set templates.py
    uses); active, idle, and a region without a fallback say false."""
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    client, _, _ = make_why_app(tmp_path, registry, rules_path=None, stem="fallback")
    bare_client, _, _ = make_why_app(
        tmp_path,
        registry,
        rules_path=None,
        scene={"layout": "full", "regions": [{"widget": "weather", "settings": {}}]},
        stem="no-fallback",
    )

    def row():
        return client.get("/why").json()["regions"][0]

    def bare_row():
        return bare_client.get("/why").json()["regions"][0]

    # error: covered, with the pill; a fallback-less region never claims one.
    registry.ingest(Event(source_id="weather", kind="error", at=1000.0))
    error_row = row()
    assert error_row["state"] == "error"
    assert error_row["pill"] == "Error"
    assert error_row["fallback"] == "clock"
    assert error_row["fallback_active"] is True
    assert bare_row()["fallback"] == ""
    assert bare_row()["fallback_active"] is False

    # active again: not covered.
    registry.ingest(Event(source_id="weather", kind="update", at=1000.0))
    assert row()["state"] == "active"
    assert row()["fallback_active"] is False

    # old data (U21 retired stale): not covered, no pill.
    clock.now = 1361.0
    aged_row = row()
    assert aged_row["state"] == "active"
    assert aged_row["pill"] is None
    assert aged_row["fallback_active"] is False

    # idle: not covered — idle never swaps in the fallback body.
    registry.ingest(Event(source_id="weather", kind="session_stop", at=1361.0))
    idle_row = row()
    assert idle_row["state"] == "idle"
    assert idle_row["fallback_active"] is False

    # unavailable: covered, with the view's own reason.
    registry.ingest(Event(source_id="weather", kind="unavailable", at=1361.0))
    unavailable_row = row()
    assert unavailable_row["state"] == "unavailable"
    assert unavailable_row["reason"] == "Source unavailable"
    assert unavailable_row["fallback_active"] is True


def test_why_names_the_bound_push_dataset_as_a_push_data_region_source(tmp_path):
    """U17: a push_data region's source is push:<its dataset setting>, and its
    state is that dataset's, not a shared one."""
    scene = {"layout": "split", "regions": [
        {"widget": "push_data", "settings": {"dataset": "main"}},
        {"widget": "push_data", "settings": {"dataset": "extra"}},
    ]}
    registry = SourceRegistry(clock=FakeClock(1000.0))
    registry.ingest(
        Event(source_id="push:extra", kind="update", at=600.0, payload={"fields": {"a": 1}})
    )
    client, _, _ = make_why_app(tmp_path, registry, scene=scene, rules_path=None, stem="push")

    regions = client.get("/why").json()["regions"]

    assert [(r["widget"], r["source"], r["state"], r["pill"]) for r in regions] == [
        ("push_data", "push:main", None, None),
        ("push_data", "push:extra", "active", None),  # U21: old data is not "stale"
    ]


def test_why_endpoint_rejects_non_loopback_clients(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    _, _, app = make_why_app(tmp_path, registry)
    outside = TestClient(app, base_url="http://127.0.0.1", client=("203.0.113.5", 50000))

    resp = outside.get("/why")

    assert resp.status_code == 403


def test_why_recomputes_the_decision_fresh_and_renders_nothing(tmp_path):
    """Each call decides from the live snapshots: a rule that starts matching
    between two calls flips the payload's tier without any render (the same
    recompute /render does, never a draw)."""
    render_calls = []
    registry = SourceRegistry(clock=FakeClock(1000.0))
    client, _, _ = make_why_app(
        tmp_path, registry, rules_path=RULES_FIXTURE,
        render_calls=render_calls, stem="fresh",
    )

    first = client.get("/why").json()
    assert first["decision"]["tier"] == "active-slot"
    assert first["decision"]["evaluated"] == [
        {"rule": 0, "matched": False},
        {"rule": 1, "matched": False},
    ]
    renders = len(render_calls)

    # Weather turning erroneous starts matching rule 1 between the calls.
    client.post("/events", json={
        "source_id": "weather", "kind": "error", "payload": {"message": "boom"}})

    second = client.get("/why").json()
    assert second["decision"]["tier"] == "rule-match"
    assert second["decision"]["slot"] == 3
    assert second["decision"]["evaluated"] == [
        {"rule": 0, "matched": False},
        {"rule": 1, "matched": True},
    ]
    # Deciding is not rendering: /why never draws a frame.
    assert len(render_calls) == renders


def test_console_shows_the_why_section_and_refresh_control():
    app_js = editor_source()
    css = (Path(__file__).resolve().parent.parent / "static" / "console.css").read_text()
    # The section: state vars + HTML function + fetch, U8 rules-section style,
    # fetched from /why.
    assert "whySectionHTML" in app_js
    assert "Why is this showing?" in app_js
    assert "fetch('/why')" in app_js
    # The manual Refresh control in the section header.
    assert 'id="refreshWhy"' in app_js
    # Region rows name the source and say so when there is none; the
    # fallback clause joins the same row while a fallback is covering.
    assert "no source" in app_js
    assert "showing" in app_js
    # The top tiers evaluate no rules; the copy says so instead of vanishing.
    assert "no rules evaluated at this tier" in app_js
    # The interrupt row names the payload's source id.
    assert "is waiting for input" in app_js
    # Refresh also fires on display transitions: the interrupt/toast
    # transition is computed exactly once per message and shared with the
    # strip patch, never consumed twice.
    assert "interruptChanged" in app_js
    assert "if (displayChanged || interruptChanged || whyDrawerOpen || activeSpace === 'behavior' || activeSpace === 'sources') refreshWhy();" in app_js
    # The box styling copies the automation box.
    assert ".A .why-box" in css


def test_scene_preview_mime_follows_jpeg_frame_bytes(tmp_path):
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    jpeg = b"\xff\xd8fake-jpeg\xff\xd9"
    sent = []

    class FakeSender:
        def send(self, frame: bytes) -> None:
            sent.append(frame)

    client = TestClient(create_app(store, render_hook=lambda: jpeg, frame_sender=FakeSender()), base_url="http://127.0.0.1")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        msg = ws.receive_json()
        assert msg["preview_mime"] == "image/jpeg"
        assert base64.b64decode(msg["preview_b64"]) == jpeg
        ws.send_json({"type": "setWidget", "region": 0, "widget": "clock"})
        assert "preview_b64" not in ws.receive_json()  # an edit is not a Live frame
    assert sent == [jpeg]


# --- S01-state: selected editor slot, fallback slot, saved-only display ---


def quiet_registry() -> SourceRegistry:
    """No rule from the fixture matches, so the fallback slot wins."""
    return SourceRegistry(clock=FakeClock())


def state_client(tmp_path, registry=None):
    render_calls, sent_frames = [], []
    client, store, app = make_override_client(
        tmp_path, registry or quiet_registry(), render_calls, sent_frames
    )
    return client, store, app, render_calls, sent_frames


def test_select_scene_slot_changes_selection_only_and_never_sends(tmp_path):
    client, store, app, renders, sent = state_client(tmp_path, idle_registry())

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
        assert initial["display"]["tier"] == "rule-match"
        assert initial["display"]["slot"] == 2
        assert initial["sceneSlots"]["selected"] == 1
        renders_before = len(renders)

        ws.send_json({"type": "selectSceneSlot", "slot": 3})
        msg = ws.receive_json()

        assert "error" not in msg
        assert msg["sceneSlots"]["selected"] == 3
        assert msg["sceneSlots"]["active"] == 1  # the fallback is untouched
        assert msg["scene"]["regions"][0]["settings"]["label"] == "Slot Three"
        assert msg["dirty"] is False
        assert "preview_b64" not in msg
        assert len(renders) == renders_before
        assert app.state.display.trace()["tier"] == "rule-match"
        assert app.state.display.trace()["slot"] == 2
        assert json.loads(store.slots_path.read_text())["active"] == 1

        # A live override still sends after a selection.
        ws.send_json({"type": "showSlot", "slot": 4})
        ws.receive_json()
    # Sender counts settle once the socket closes: the connect frame plus the
    # override frame; the selection itself sent nothing.
    assert len(sent) == 2


def test_select_scene_slot_does_not_stop_video(tmp_path):
    class EndlessStream:
        def __init__(self, *args, **kwargs):
            self.closed = False

        def next_frame(self) -> bytes:
            return b"\xff\xd8jpeg\xff\xd9"

        def close(self) -> None:
            self.closed = True

    streams = []

    def factory(*args, **kwargs):
        streams.append(EndlessStream())
        return streams[-1]

    renders, sent = [], []
    client, store, app = make_override_client(
        tmp_path, quiet_registry(), renders, sent,
        video_stream_factory=factory,
        staging=MediaStaging(root=tmp_path / "staged"),
    )
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        media = client.post(
            "/video-source",
            files={"file": ("clip.mov", io.BytesIO(b"video-bytes"), "video/quicktime")},
        ).json()
        ws.send_json({"type": "startVideo", "media_id": media["media_id"]})
        assert ws.receive_json()["video"]["state"] == "starting"
        deadline = time.monotonic() + 5
        while not streams:
            assert time.monotonic() < deadline, "video never started"
            time.sleep(0.01)

        ws.send_json({"type": "selectSceneSlot", "slot": 2})
        while True:
            msg = ws.receive_json()
            if "sceneSlots" in msg and msg["sceneSlots"]["selected"] == 2:
                break
        assert "error" not in msg
        assert "video" not in msg or msg["video"]["state"] != "stopped"
        assert not streams[-1].closed  # selection did not stop the video

        ws.send_json({"type": "stopVideo"})
        while ws.receive_json().get("video", {}).get("state") != "stopped":
            pass
        assert streams[-1].closed  # only the explicit Stop does
    assert store.selected_slot == 2
    assert store.active_slot == 1


def test_select_scene_slot_refuses_a_dirty_switch(tmp_path):
    client, store, app, renders, sent = state_client(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "dropWidget", "widget": "weather", "target": "center"})
        ws.receive_json()
        ws.send_json({"type": "selectSceneSlot", "slot": 2})
        err = ws.receive_json()
        assert err["op"] == "selectSceneSlot"
        assert "unsaved" in err["error"]
        ws.send_json({"type": "selectSceneSlot", "slot": 9})
        assert ws.receive_json()["op"] == "selectSceneSlot"
    assert len(sent) == 1  # connect only; the edit and the refused selections sent nothing
    assert store.selected_slot == 1
    assert store.dirty


def test_switch_scene_slot_keeps_its_legacy_result(tmp_path):
    client, store, app, renders, sent = state_client(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "switchSceneSlot", "slot": 2})
        msg = ws.receive_json()
        assert msg["sceneSlots"]["selected"] == 2
        assert msg["sceneSlots"]["active"] == 2
        assert msg["display"]["slot"] == 2  # fallback wins, Live changes
    assert len(sent) == 2
    assert json.loads(store.slots_path.read_text())["active"] == 2


def test_set_fallback_slot_persists_and_rerenders_when_fallback_wins(tmp_path):
    client, store, app, renders, sent = state_client(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
        assert initial["display"]["slot"] == 1
        ws.send_json({"type": "selectSceneSlot", "slot": 2})
        ws.receive_json()

        ws.send_json({"type": "setFallbackSlot", "slot": 3})
        msg = ws.receive_json()

        assert msg["sceneSlots"]["active"] == 3
        assert msg["sceneSlots"]["selected"] == 2
        assert msg["display"]["tier"] == "active-slot"
        assert msg["display"]["slot"] == 3
    assert len(sent) == 2  # connect plus the re-evaluated fallback frame
    assert json.loads(store.slots_path.read_text())["active"] == 3
    assert store.selected_slot == 2


def test_set_fallback_slot_does_not_touch_live_when_a_rule_wins(tmp_path):
    client, store, app, renders, sent = state_client(tmp_path, idle_registry())
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        renders_before = len(renders)
        ws.send_json({"type": "setFallbackSlot", "slot": 4})
        msg = ws.receive_json()
        assert msg["sceneSlots"]["active"] == 4
        assert msg["display"]["tier"] == "rule-match"
        assert msg["display"]["slot"] == 2
        assert len(renders) == renders_before
        ws.send_json({"type": "setFallbackSlot", "slot": 9})
        assert ws.receive_json()["op"] == "setFallbackSlot"
    assert len(sent) == 1  # connect only: a winning rule keeps Live untouched
    assert json.loads(store.slots_path.read_text())["active"] == 4


def test_selected_slot_survives_stop_video_and_reconnect(tmp_path):
    client, store, app, renders, sent = state_client(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "selectSceneSlot", "slot": 3})
        ws.receive_json()
        ws.send_json({"type": "stopVideo"})
        stopped = ws.receive_json()
        assert stopped["sceneSlots"]["selected"] == 3
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        again = ws.receive_json()
        assert again["sceneSlots"]["selected"] == 3
        assert again["scene"]["regions"][0]["settings"]["label"] == "Slot Three"
        assert again["display"]["slot"] == 1


def test_two_clients_mirror_one_selected_slot(tmp_path):
    client, store, app, renders, sent = state_client(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws1, client.websocket_connect("ws://127.0.0.1/ws") as ws2:
        ws1.receive_json()
        ws2.receive_json()
        ws1.send_json({"type": "selectSceneSlot", "slot": 2})
        first = ws1.receive_json()
        second = ws2.receive_json()
    assert first["sceneSlots"]["selected"] == second["sceneSlots"]["selected"] == 2
    assert second["scene"]["regions"][0]["settings"]["label"] == "Slot Two"
    assert store.active_slot == 1


def test_save_off_display_writes_the_selected_slot_and_leaves_live_alone(tmp_path):
    client, store, app, renders, sent = state_client(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "selectSceneSlot", "slot": 2})
        ws.receive_json()
        ws.send_json({"type": "dropWidget", "widget": "weather", "target": "center"})
        ws.receive_json()
        ws.send_json({"type": "saveScene"})
        saved = ws.receive_json()
        assert saved["dirty"] is False
        assert saved["sceneSlots"]["selected"] == 2
    assert len(sent) == 1  # connect only; selection, edit and Save sent nothing
    written = json.loads(store.slots_path.read_text())
    assert written["active"] == 1
    assert written["slots"][1]["regions"][0]["widget"] == "weather"
    assert written["slots"][0]["regions"][0]["settings"]["label"] == "Slot One"
    app.state.display.displayed_scene()
    assert app.state.display.trace()["slot"] == 1


def test_save_to_fallback_copy_keeps_the_selected_draft_dirty(tmp_path):
    client, store, app, renders, sent = state_client(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "selectSceneSlot", "slot": 2})
        ws.receive_json()
        ws.send_json({"type": "dropWidget", "widget": "weather", "target": "center"})
        ws.receive_json()
        ws.send_json({"type": "saveSceneToSlot", "slot": 1})
        copied = ws.receive_json()
        assert copied["dirty"] is True
        assert copied["sceneSlots"]["selected"] == 2
        ws.send_json({"type": "saveSceneToSlot", "slot": 2})
        assert ws.receive_json()["dirty"] is False


def edit_label(ws, text):
    ws.send_json({"type": "setWidgetSetting", "region": 0, "key": "label", "value": text})
    return ws.receive_json()


def test_save_on_display_ends_the_hold_and_the_next_render_shows_the_saved_slot(tmp_path):
    # Rule shows slot 2; the editor selects and edits slot 2 (the displayed slot).
    client, store, app, renders, sent = state_client(tmp_path, idle_registry())
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "selectSceneSlot", "slot": 2})
        ws.receive_json()
        edit_label(ws, "Edited Two")
        sends_before_save = len(sent)
        ws.send_json({"type": "saveScene"})
        assert ws.receive_json()["dirty"] is False
    assert len(sent) == sends_before_save  # Save itself sends nothing
    assert "Edited Two" in client.get("/render").text  # the normal render path
    app.state.display.displayed_scene()
    assert app.state.display.trace()["tier"] == "rule-match"
    assert app.state.display.trace()["slot"] == 2
    assert app.state.display.displayed_scene().regions[0].settings["label"] == "Edited Two"


def test_save_on_display_reaches_the_sender_on_the_next_tick(tmp_path):
    holder, sent = {}, []

    def render_hook() -> bytes:
        scene = holder["app"].state.display.displayed_scene()
        return scene.regions[0].settings["label"].encode()

    class FakeSender:
        def send(self, png_bytes: bytes) -> None:
            sent.append(png_bytes)

    store = make_labeled_store(tmp_path)
    app = holder["app"] = create_app(
        store, render_hook=render_hook, frame_sender=FakeSender(),
        source_registry=idle_registry(), rules_path=RULES_FIXTURE,
        scene_tick_seconds=0.02,
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            ws.receive_json()
            ws.send_json({"type": "selectSceneSlot", "slot": 2})
            ws.receive_json()
            edit_label(ws, "Edited Two")
            ws.send_json({"type": "saveScene"})
            while ws.receive_json().get("dirty") is not False:
                pass
            mark = len(sent)
            deadline = time.monotonic() + 5
            while len(sent) <= mark:
                assert time.monotonic() < deadline, "no frame after Save"
                time.sleep(0.01)
    assert sent[-1] == b"Edited Two"  # the saved, displayed slot's content


def test_save_off_display_never_reaches_the_sender(tmp_path):
    holder, sent = {}, []

    def render_hook() -> bytes:
        scene = holder["app"].state.display.displayed_scene()
        return scene.regions[0].settings["label"].encode()

    class FakeSender:
        def send(self, png_bytes: bytes) -> None:
            sent.append(png_bytes)

    store = make_labeled_store(tmp_path)
    app = holder["app"] = create_app(
        store, render_hook=render_hook, frame_sender=FakeSender(),
        source_registry=idle_registry(), rules_path=RULES_FIXTURE,
        scene_tick_seconds=0.02,
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            ws.receive_json()
            ws.send_json({"type": "selectSceneSlot", "slot": 3})
            ws.receive_json()
            edit_label(ws, "Edited Three")
            ws.send_json({"type": "saveScene"})
            while ws.receive_json().get("dirty") is not False:
                pass
            mark = len(sent)
            deadline = time.monotonic() + 5
            while len(sent) < mark + 3:
                assert time.monotonic() < deadline, "tick stopped"
                time.sleep(0.01)
    assert set(sent[mark:]) == {b"Slot Two"}  # the rule's slot, never the saved edit


def test_copy_to_the_displayed_slot_updates_what_live_will_show_and_stays_dirty(tmp_path):
    client, store, app, renders, sent = state_client(tmp_path)  # fallback 1 displayed
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "selectSceneSlot", "slot": 2})
        ws.receive_json()
        edit_label(ws, "Copy")
        ws.send_json({"type": "saveSceneToSlot", "slot": 1})
        copied = ws.receive_json()
        assert copied["dirty"] is True
        assert copied["sceneSlots"]["selected"] == 2
        ws.send_json({"type": "discardScene"})
        ws.receive_json()
    assert len(sent) == 1  # connect only: edit, copy and discard sent nothing
    assert store.slots_scene(1).regions[0].settings["label"] == "Copy"
    assert store.slots_scene(2).regions[0].settings["label"] == "Slot Two"
    assert "Copy" in client.get("/render").text  # the displayed saved slot changed


def test_copy_to_an_undisplayed_slot_leaves_live_content_alone_and_stays_dirty(tmp_path):
    client, store, app, renders, sent = state_client(tmp_path)  # fallback 1 displayed
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "selectSceneSlot", "slot": 2})
        ws.receive_json()
        edit_label(ws, "Copy")
        ws.send_json({"type": "saveSceneToSlot", "slot": 3})
        copied = ws.receive_json()
        assert copied["dirty"] is True
        ws.send_json({"type": "discardScene"})
        ws.receive_json()
    assert len(sent) == 1  # connect only: edit, copy and discard sent nothing
    assert store.slots_scene(3).regions[0].settings["label"] == "Copy"
    page = client.get("/render").text
    assert "Slot One" in page and "Copy" not in page


def test_why_names_the_saved_fallback_slot_not_the_selection(tmp_path):
    client, store, app, renders, sent = state_client(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "selectSceneSlot", "slot": 3})
        ws.receive_json()
    why = client.get("/why").json()
    assert why["decision"]["tier"] == "active-slot"
    assert why["decision"]["slot"] == 1
    assert why["display"]["slot"] == 1


def test_why_and_display_report_the_underlying_slot_during_an_interrupt(tmp_path):
    registry = quiet_registry()
    client, store, app, renders, sent = state_client(tmp_path, registry)
    with client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            ws.receive_json()
            ws.send_json({"type": "selectSceneSlot", "slot": 3})
            ws.receive_json()
            assert client.post("/events", json=WAITING_EVENT).status_code in (200, 202)
            why = client.get("/why").json()
    assert why["decision"]["tier"] == "agent-waiting"
    assert why["decision"]["slot"] == 1
    assert why["decision"]["underlying"]["tier"] == "active-slot"
    assert why["display"]["tier"] == "agent-waiting"
    assert why["display"]["slot"] == 1


def test_every_builtin_photo_resolves_through_the_route(tmp_path):
    from studio.widgets.photo import PHOTOS

    client, _ = make_client(tmp_path)
    for photo in PHOTOS:
        resp = client.get("/" + photo["file"])
        assert resp.status_code == 200, photo["file"]
        assert resp.headers["content-type"] == "image/jpeg"


def test_missing_sample_photo_is_404_and_render_still_200(tmp_path):
    client, _ = make_client(tmp_path)
    assert client.get("/sample-photos/nope.jpg").status_code == 404
    assert client.get("/render").status_code == 200


# --- S01-preview: the editor preview channel ---
#
# `preview_b64`/`preview_mime` are the actual Live frame; `editor_preview_*`
# is the selected draft, rendered apart from the sender and the live loop.

CLOCK_LABEL = re.compile(r'<div class="clock-label">([^<]*)</div>')


class EditorHook:
    """Stands in for the editor renderer: records each request and answers
    with bytes that name the draft label it was asked to draw."""

    def __init__(self):
        self.calls = []
        self.fail = None
        self.gate = None  # a threading.Event the next calls wait on
        self.entered = threading.Event()

    def __call__(self, markup, width, height):
        match = CLOCK_LABEL.search(markup)
        label = match.group(1) if match else ""
        self.calls.append(label)
        self.entered.set()
        if self.gate is not None:
            self.gate.wait(10)
        if self.fail is not None:
            raise self.fail
        return b"\x89PNG-editor|" + label.encode()


def editor_client(tmp_path, registry=None, *, hook=None, render_hook=None, **kwargs):
    """Tick off by default so frame counts stay exact. Tests with more than
    one socket enter `with env.client:` so every socket shares one event loop,
    as under uvicorn."""
    kwargs.setdefault("scene_tick_seconds", 0)
    hook = hook or EditorHook()
    renders, sent = [], []

    def default_render() -> bytes:
        renders.append(True)
        return b"fake-png"

    class FakeSender:
        def send(self, png_bytes: bytes) -> None:
            sent.append(png_bytes)

    store = make_labeled_store(tmp_path)
    app = create_app(
        store,
        render_hook=render_hook or default_render,
        frame_sender=FakeSender(),
        source_registry=registry or quiet_registry(),
        rules_path=RULES_FIXTURE,
        editor_frame_hook=hook,
        **kwargs,
    )
    return SimpleNamespace(
        client=TestClient(app, base_url="http://127.0.0.1"), store=store, app=app, hook=hook, renders=renders, sent=sent
    )



def acknowledged_sends(env):
    """An initial websocket payload can precede its asynchronous sender ACK.
    Each socket's connect sends its own initial frame, so with two sockets a
    second ACK can land after the first: wait until the count holds still."""
    deadline = time.monotonic() + 2
    while not env.sent and time.monotonic() < deadline:
        time.sleep(0.001)
    assert env.sent, "initial frame was never acknowledged"
    count, quiet_since = len(env.sent), time.monotonic()
    deadline = quiet_since + 2
    while time.monotonic() - quiet_since < 0.1 and time.monotonic() < deadline:
        time.sleep(0.005)
        if len(env.sent) != count:
            count, quiet_since = len(env.sent), time.monotonic()
    return count


def receive_until(ws, predicate, *, seconds=10.0):
    """Collect messages up to and including the first match. A watchdog turns
    a message that never comes into a failure instead of a hung suite."""
    def expired(signum, frame):
        raise AssertionError("no matching websocket message arrived")

    seen = []
    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        while True:
            seen.append(ws.receive_json())
            if predicate(seen[-1]):
                return seen
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def editor_label(msg) -> str:
    return base64.b64decode(msg["editor_preview_b64"]).split(b"|", 1)[1].decode()


def await_editor(ws, label=None):
    """Messages before the editor preview (labelled `label`), then that one."""
    seen = receive_until(
        ws,
        lambda m: "editor_preview_b64" in m
        and (label is None or (m["editor_preview_b64"] and editor_label(m) == label)),
    )
    return seen[:-1], seen[-1]


def set_label(ws, text):
    ws.send_json({"type": "setWidgetSetting", "region": 0, "key": "label", "value": text})


def test_initial_payload_carries_the_live_frame_and_the_editor_preview_apart(tmp_path):
    env = editor_client(tmp_path, idle_registry())  # rule shows slot 2; slot 1 is selected

    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()

    assert base64.b64decode(initial["preview_b64"]) == b"fake-png"
    assert initial["preview_mime"] == "image/png"
    assert editor_label(initial) == "Slot One"  # the selected draft, not the shown slot
    assert initial["editor_preview_mime"] == "image/png"
    assert initial["editor_preview_error"] is None
    assert initial["scene"]["regions"][0]["settings"]["label"] == "Slot One"
    assert initial["display"]["slot"] == 2
    assert env.sent == [b"fake-png"]  # the editor frame never reaches the sender
    assert env.hook.calls == ["Slot One"]


def test_select_edit_save_and_discard_refresh_only_the_editor_preview(tmp_path):
    env = editor_client(tmp_path)
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        sends, renders = acknowledged_sends(env), len(env.renders)

        def step(op, label):
            ws.send_json(op)
            before, editor = await_editor(ws, label)
            for msg in [*before, editor]:
                assert "preview_b64" not in msg, "a draft step published a live frame"
                assert "video" not in msg, "a draft step touched video state"
            assert editor["editor_preview_error"] is None
            assert editor["editor_preview_mime"] == "image/png"
            return before

        before = step({"type": "selectSceneSlot", "slot": 3}, "Slot Three")
        assert before[0]["sceneSlots"]["selected"] == 3
        assert before[0]["sceneSlots"]["active"] == 1

        before = step(
            {"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Draft A"}, "Draft A"
        )
        assert before[0]["dirty"] is True
        assert before[0]["scene"]["regions"][0]["settings"]["label"] == "Draft A"

        before = step({"type": "saveScene"}, "Draft A")
        assert before[0]["dirty"] is False

        step({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Draft B"}, "Draft B")
        before = step({"type": "discardScene"}, "Draft A")  # back to the saved composition
        assert before[0]["dirty"] is False
        assert before[0]["scene"]["regions"][0]["settings"]["label"] == "Draft A"

        assert len(env.sent) == sends and len(env.renders) == renders
        # A live override still sends.
        ws.send_json({"type": "showSlot", "slot": 4})
        live = receive_until(ws, lambda m: "preview_b64" in m)[-1]
        assert base64.b64decode(live["preview_b64"]) == b"fake-png"
    assert len(env.sent) == sends + 1


def test_edit_while_a_rule_switches_sends_no_draft_pixels(tmp_path):
    registry, sent, holder = quiet_registry(), [], {}
    hook = EditorHook()

    def render_hook() -> bytes:
        scene = holder["app"].state.display.displayed_scene()
        return scene.regions[0].settings["label"].encode()

    class FakeSender:
        def send(self, png_bytes: bytes) -> None:
            sent.append(png_bytes)

    store = make_labeled_store(tmp_path)
    app = holder["app"] = create_app(
        store, render_hook=render_hook, frame_sender=FakeSender(), source_registry=registry,
        rules_path=RULES_FIXTURE, scene_tick_seconds=0.02, editor_frame_hook=hook,
    )
    live_labels = []
    with TestClient(app, base_url="http://127.0.0.1") as client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            ws.receive_json()
            set_label(ws, "DRAFT PIXELS")  # slot 1 is selected and is also the shown fallback
            _, editor = await_editor(ws, "DRAFT PIXELS")
            assert editor["editor_preview_error"] is None
            assert app.state.display.trace()["tier"] == "active-slot"
            assert app.state.display.trace()["slot"] == 1
            assert app.state.display.displayed_scene().regions[0].settings["label"] == "Slot One"

            registry.ingest(Event(source_id="agent:claude-code", kind="session_stop", at=1000.0))
            seen = receive_until(
                ws,
                lambda m: m.get("preview_b64")
                and base64.b64decode(m["preview_b64"]) == b"Slot Two",
            )
            live_labels = [
                base64.b64decode(m["preview_b64"]) for m in seen if m.get("preview_b64")
            ]
            assert app.state.display.trace()["tier"] == "rule-match"
            assert app.state.display.trace()["slot"] == 2
    assert b"DRAFT PIXELS" not in sent
    assert b"DRAFT PIXELS" not in live_labels
    assert set(sent) <= {b"Slot One", b"Slot Two"}
    assert store.dirty  # the draft is intact, only unsent


def test_editor_render_failure_is_isolated_from_live_failure_accounting(tmp_path):
    templates._render_failures.clear()
    env = editor_client(tmp_path)
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        sends = acknowledged_sends(env)

        env.hook.fail = RuntimeError("editor boom")
        set_label(ws, "Will fail")
        _, failed = await_editor(ws)
        assert failed["editor_preview_b64"] is None
        assert failed["editor_preview_mime"] is None
        assert "editor boom" in failed["editor_preview_error"]
        assert templates._render_failures == {}

        ws.send_json({"type": "showSlot", "slot": 4})
        live = receive_until(ws, lambda m: "preview_b64" in m)[-1]
        assert base64.b64decode(live["preview_b64"]) == b"fake-png"  # Live is unaffected
        assert live["display"]["last_render_error"] is None
        assert "editor_preview_error" not in live

        env.hook.fail = None
        set_label(ws, "Recovered")
        _, ok = await_editor(ws, "Recovered")
        assert ok["editor_preview_error"] is None
    assert len(env.sent) == sends + 1  # only the override frame


def test_live_render_failure_does_not_blank_the_editor_preview(tmp_path):
    from studio.render import RenderFailedError

    failing = {"on": False}

    def render_hook() -> bytes:
        if failing["on"]:
            raise RenderFailedError("page did not load")
        return b"fake-png"

    env = editor_client(tmp_path, render_hook=render_hook)
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        failing["on"] = True
        ws.send_json({"type": "showSlot", "slot": 4})
        live = receive_until(ws, lambda m: "preview_b64" in m)[-1]
        assert live["preview_b64"] is None  # last live frame kept, truthfully unchanged
        assert "page did not load" in live["display"]["last_render_error"]["message"]
        assert "editor_preview_b64" not in live

        set_label(ws, "Still drawn")
        _, editor = await_editor(ws, "Still drawn")
        assert editor["editor_preview_error"] is None


def test_edit_requests_are_bounded_and_superseded_drafts_are_dropped(tmp_path):
    env = editor_client(tmp_path)
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        assert env.hook.calls == ["Slot One"]
        env.hook.gate = threading.Event()
        env.hook.entered.clear()

        set_label(ws, "Edit 1")
        assert env.hook.entered.wait(5)  # Edit 1 is in flight and blocked
        for n in range(2, 7):
            set_label(ws, f"Edit {n}")
        # Let the server take all five edits before the first render finishes.
        receive_until(ws, lambda m: m.get("scene", {}).get("regions", [{}])[0].get("settings", {}).get("label") == "Edit 6")
        env.hook.gate.set()

        _, editor = await_editor(ws)
        assert editor_label(editor) == "Edit 6"  # the stale Edit 1 frame was dropped
    # In flight (Edit 1) plus the single replacement; nothing queued per edit.
    assert env.hook.calls[1:] == ["Edit 1", "Edit 6"]


def test_editor_render_waits_while_the_live_render_holds_the_lock(tmp_path):
    order, live_started, release = [], threading.Event(), threading.Event()
    state = {"slow": False}

    def render_hook() -> bytes:
        if state["slow"]:
            order.append("live-start")
            live_started.set()
            release.wait(5)
            order.append("live-end")
        return b"fake-png"

    class OrderedHook(EditorHook):
        def __call__(self, markup, width, height):
            order.append("editor")
            return super().__call__(markup, width, height)

    env = editor_client(tmp_path, render_hook=render_hook, hook=OrderedHook())
    with env.client, env.client.websocket_connect("ws://127.0.0.1/ws") as first, env.client.websocket_connect("ws://127.0.0.1/ws") as second:
        first.receive_json()
        second.receive_json()
        order.clear()
        state["slow"] = True
        first.send_json({"type": "showSlot", "slot": 4})  # Live holds the render lock
        assert live_started.wait(5)
        set_label(second, "Queued behind Live")
        time.sleep(0.15)
        assert "editor" not in order, "the editor rendered while Live held the lock"
        release.set()
        await_editor(second, "Queued behind Live")
    assert order == ["live-start", "live-end", "editor"]


def test_two_clients_mirror_the_draft_and_the_editor_preview(tmp_path):
    env = editor_client(tmp_path)
    with env.client, env.client.websocket_connect("ws://127.0.0.1/ws") as tab_a, env.client.websocket_connect("ws://127.0.0.1/ws") as tab_b:
        tab_a.receive_json()
        first = tab_b.receive_json()
        assert "device" in first and editor_label(first) == "Slot One"
        sends = acknowledged_sends(env)

        set_label(tab_a, "From tab A")
        for ws in (tab_a, tab_b):
            before, editor = await_editor(ws, "From tab A")
            assert before[0]["scene"]["regions"][0]["settings"]["label"] == "From tab A"
            assert before[0]["dirty"] is True

        set_label(tab_b, "From tab B")  # either tab's edits mirror back
        for ws in (tab_a, tab_b):
            before, _ = await_editor(ws, "From tab B")
            assert before[0]["scene"]["regions"][0]["settings"]["label"] == "From tab B"

        tab_a.send_json({"type": "saveScene"})
        for ws in (tab_a, tab_b):
            before, _ = await_editor(ws, "From tab B")
            assert before[0]["dirty"] is False

        tab_a.send_json({"type": "selectSceneSlot", "slot": 3})  # a selection in one tab
        for ws in (tab_a, tab_b):
            before, _ = await_editor(ws, "Slot Three")
            assert before[0]["sceneSlots"]["selected"] == 3
            assert before[0]["sceneSlots"]["active"] == 1  # the fallback is untouched
    assert len(env.sent) == sends


def test_switch_scene_slot_refreshes_the_editor_without_a_video_stop_message(tmp_path):
    env = editor_client(tmp_path)
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "switchSceneSlot", "slot": 3})
        before, editor = await_editor(ws, "Slot Three")
        assert any(m.get("sceneSlots", {}).get("selected") == 3 for m in before)
        assert all("video" not in m for m in [*before, editor])


def test_without_an_editor_hook_an_edit_sends_state_only(tmp_path):
    client, _ = make_client(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
        assert not any(key.startswith("editor_") for key in initial)
        ws.send_json({"type": "dropWidget", "widget": "clock", "target": "center"})
        msg = ws.receive_json()
        assert msg["dirty"] is True
        assert "preview_b64" not in msg and "video" not in msg


# --- S01-preview correction round 1 ---


def test_a_hung_editor_hook_does_not_hold_up_the_initial_payload(tmp_path, monkeypatch):
    from studio import editor_preview

    monkeypatch.setattr(editor_preview, "EDITOR_CONNECT_WAIT_SECONDS", 0.2)
    hook = EditorHook()
    hook.gate = threading.Event()  # the editor renderer hangs until released
    env = editor_client(tmp_path, hook=hook)
    try:
        with env.client, env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
            started = time.monotonic()
            initial = receive_until(ws, lambda m: "video" in m, seconds=3.0)[-1]
            assert time.monotonic() - started < 2.0
            # Live fields are present; the editor state is marked, not blank.
            assert base64.b64decode(initial["preview_b64"]) == b"fake-png"
            assert initial["scene"]["regions"][0]["settings"]["label"] == "Slot One"
            assert initial["editor_preview_b64"] is None
            assert initial["editor_preview_mime"] is None
            assert "still drawing" in initial["editor_preview_error"]

            hook.gate.set()  # the existing editor broadcast fills it in
            _, filled = await_editor(ws, "Slot One")
            assert filled["editor_preview_error"] is None
    finally:
        hook.gate.set()


def test_a_recent_editor_failure_is_not_redrawn_on_every_connect(tmp_path, monkeypatch):
    from studio import editor_preview

    monkeypatch.setattr(editor_preview, "EDITOR_FAILURE_RETRY_SECONDS", 0.3)
    env = editor_client(tmp_path)
    env.hook.fail = RuntimeError("editor boom")
    with env.client:
        with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
            first = ws.receive_json()
        assert "editor boom" in first["editor_preview_error"]
        assert len(env.hook.calls) == 1
        with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
            second = ws.receive_json()
        assert "editor boom" in second["editor_preview_error"]
        assert second["editor_preview_b64"] is None
        assert len(env.hook.calls) == 1  # the cached failure, no new render

        time.sleep(0.4)
        env.hook.fail = None
        with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
            third = ws.receive_json()
        assert third["editor_preview_error"] is None
        assert len(env.hook.calls) == 2  # retried after the interval


def test_a_failure_before_the_initial_payload_leaks_no_client(tmp_path, monkeypatch):
    env = editor_client(tmp_path)
    calls = []
    original = env.store.scene_slots_payload

    def failing_once():
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError("pre-payload boom")
        return original()

    monkeypatch.setattr(env.store, "scene_slots_payload", failing_once)
    with env.client:
        try:
            with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
                ws.receive_json()
        except Exception:
            pass
        assert env.app.state.ws_clients == []
        assert env.app.state.editor_initializing == set()
        with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:  # the server still serves
            assert ws.receive_json()["editor_preview_error"] is None


def test_an_editor_worker_that_dies_marks_the_editor_preview_failed(tmp_path, monkeypatch):
    from studio import web

    env = editor_client(tmp_path)
    armed = []
    real = web.broadcast_safe

    async def dying_broadcast(payload, *args, **kwargs):
        # The worker's own publish of a good preview fails once, outside
        # `render_editor_preview`.
        if armed and payload.get("editor_preview_b64"):
            armed.clear()
            raise RuntimeError("worker boom")
        return await real(payload, *args, **kwargs)

    monkeypatch.setattr(web, "broadcast_safe", dying_broadcast)
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        armed.append(True)
        set_label(ws, "Never published")
        _, failed = await_editor(ws)
        assert failed["editor_preview_b64"] is None  # no stale draft image kept
        assert failed["editor_preview_mime"] is None
        assert failed["editor_preview_error"]
        set_label(ws, "Recovered")
        _, ok = await_editor(ws, "Recovered")
        assert ok["editor_preview_error"] is None


def test_save_of_the_displayed_active_slot_reaches_live_and_the_sender(tmp_path):
    # No rule matches: the displayed scene is the saved fallback slot (tier
    # active-slot) and the editor has that same slot selected.
    holder, sent = {}, []

    def render_hook() -> bytes:
        return holder["app"].state.display.displayed_scene().regions[0].settings["label"].encode()

    class FakeSender:
        def send(self, png_bytes: bytes) -> None:
            sent.append(png_bytes)

    store = make_labeled_store(tmp_path)
    app = holder["app"] = create_app(
        store, render_hook=render_hook, frame_sender=FakeSender(),
        source_registry=quiet_registry(), rules_path=RULES_FIXTURE,
        scene_tick_seconds=0.02,
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            ws.receive_json()
            assert app.state.display.trace()["tier"] == "active-slot"
            assert store.selected_slot == store.active_slot
            set_label(ws, "Edited One")
            time.sleep(0.2)  # several ticks while the draft is dirty
            assert b"Edited One" not in sent  # the draft never reaches Live
            ws.send_json({"type": "saveScene"})
            deadline = time.monotonic() + 5
            while b"Edited One" not in sent:
                assert time.monotonic() < deadline, "the saved slot never reached the sender"
                time.sleep(0.01)
        assert app.state.display.trace()["tier"] == "active-slot"  # no override was needed
        assert "Edited One" in client.get("/render").text


# --- S01B: saved scene thumbnails ---


class ThumbnailHook:
    """Stands in for the thumbnail/editor renderer: records each request and
    answers with bytes naming the label it was asked to draw, so a test can
    tell which saved scene a thumbnail came from without a real screenshot."""

    def __init__(self):
        self.calls = []
        self.fail = None
        self.gate = None  # a threading.Event the next call waits on

    def __call__(self, markup, width, height):
        match = CLOCK_LABEL.search(markup)
        label = match.group(1) if match else ""
        self.calls.append((label, width, height))
        if self.gate is not None:
            self.gate.wait(10)
        if self.fail is not None:
            raise self.fail
        return b"\x89PNG-thumb|" + label.encode()


def thumb_client(tmp_path, *, hook=None, **kwargs):
    hook = hook or ThumbnailHook()
    sent = []

    class FakeSender:
        def send(self, png_bytes: bytes) -> None:
            sent.append(png_bytes)

    store = make_labeled_store(tmp_path)
    kwargs.setdefault("scene_tick_seconds", 0)
    app = create_app(
        store,
        render_hook=lambda: b"fake-png",
        frame_sender=FakeSender(),
        source_registry=quiet_registry(),
        rules_path=None,
        editor_frame_hook=hook,
        **kwargs,
    )
    return SimpleNamespace(client=TestClient(app, base_url="http://127.0.0.1"), store=store, app=app, hook=hook, sent=sent)


def thumbnails_of(payload) -> dict:
    return {entry["slot"]: entry for entry in payload["sceneSlots"]["thumbnails"]}


def test_thumbnail_metadata_starts_pending_for_every_saved_slot(tmp_path):
    env = thumb_client(tmp_path)
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
    thumbs = thumbnails_of(initial)
    assert len(thumbs) == 4
    for slot in range(1, 5):
        assert thumbs[slot]["state"] == "pending"
        assert thumbs[slot]["revision"] is not None
        assert thumbs[slot]["captured_at_epoch"] is None
    # Connecting draws the selected draft's editor preview (S01-preview, a
    # separate channel at full resolution); it must not also draw a thumbnail.
    assert not any(call[1:] == (320, 120) for call in env.hook.calls)


def test_scene_thumbnail_route_renders_each_of_the_four_saved_slots(tmp_path):
    env = thumb_client(tmp_path)
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
    thumbs = thumbnails_of(initial)
    for slot, label in enumerate(("Slot One", "Slot Two", "Slot Three", "Slot Four"), start=1):
        revision = thumbs[slot]["revision"]
        response = env.client.get(f"/scene-thumbnails/{slot}?revision={revision}")
        assert response.status_code == 200
        assert response.content == b"\x89PNG-thumb|" + label.encode()
        assert response.headers["cache-control"] == "no-store"
    thumb_calls = [call for call in env.hook.calls if call[1:] == (320, 120)]
    assert [call[0] for call in thumb_calls] == ["Slot One", "Slot Two", "Slot Three", "Slot Four"]


def test_scene_thumbnail_of_a_never_saved_slot_is_204(tmp_path):
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)  # no slots.json: all empty

    class FakeSender:
        def send(self, png_bytes: bytes) -> None:
            pass

    app = create_app(
        store, render_hook=lambda: b"fake-png", frame_sender=FakeSender(),
        source_registry=quiet_registry(), rules_path=None, editor_frame_hook=ThumbnailHook(),
        scene_tick_seconds=0,
    )
    client = TestClient(app, base_url="http://127.0.0.1")
    response = client.get("/scene-thumbnails/1?revision=anything")
    assert response.status_code == 204
    assert response.headers["cache-control"] == "no-store"


def test_scene_thumbnail_rejects_an_invalid_slot(tmp_path):
    env = thumb_client(tmp_path)
    for bad in (0, 5, -1):
        response = env.client.get(f"/scene-thumbnails/{bad}?revision=anything")
        assert response.status_code == 400


def test_scene_thumbnail_requires_a_revision(tmp_path):
    env = thumb_client(tmp_path)
    response = env.client.get("/scene-thumbnails/1")
    assert response.status_code == 400


def test_scene_thumbnail_rejects_a_stale_revision(tmp_path):
    env = thumb_client(tmp_path)
    response = env.client.get("/scene-thumbnails/1?revision=not-the-current-one")
    assert response.status_code == 409


def test_scene_thumbnail_rejects_non_loopback_clients(tmp_path):
    env = thumb_client(tmp_path)
    outside = TestClient(env.app, base_url="http://127.0.0.1", client=("203.0.113.5", 50000))
    response = outside.get("/scene-thumbnails/1?revision=anything")
    assert response.status_code == 403


def test_thumbnail_reflects_the_saved_slot_not_a_dirty_draft(tmp_path):
    env = thumb_client(tmp_path)
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
        revision_before = thumbnails_of(initial)[1]["revision"]
        set_label(ws, "Unsaved Edit")
        edited = ws.receive_json()
        assert edited["dirty"] is True
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        again = ws.receive_json()
    assert thumbnails_of(again)[1]["revision"] == revision_before  # the draft never moved it
    response = env.client.get(f"/scene-thumbnails/1?revision={revision_before}")
    assert response.status_code == 200
    assert response.content == b"\x89PNG-thumb|Slot One"  # the saved label, not "Unsaved Edit"


def test_save_invalidates_only_the_saved_slots_thumbnail(tmp_path):
    env = thumb_client(tmp_path)
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
        before = thumbnails_of(initial)
        set_label(ws, "Edited One")
        ws.receive_json()
        ws.send_json({"type": "saveScene"})
        saved = receive_until(ws, lambda m: "sceneSlots" in m)[-1]
    after = thumbnails_of(saved)
    assert after[1]["revision"] != before[1]["revision"]  # slot 1 (selected) changed
    assert after[1]["state"] == "pending"  # not re-rendered yet
    for slot in (2, 3, 4):
        assert after[slot]["revision"] == before[slot]["revision"]  # untouched


def test_save_to_slot_copy_invalidates_only_the_target_slot(tmp_path):
    env = thumb_client(tmp_path)
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
        before = thumbnails_of(initial)
        set_label(ws, "Copied Onto Two")
        ws.receive_json()
        ws.send_json({"type": "saveSceneToSlot", "slot": 2})
        saved = receive_until(ws, lambda m: "sceneSlots" in m)[-1]
    after = thumbnails_of(saved)
    assert after[2]["revision"] != before[2]["revision"]
    for slot in (1, 3, 4):
        assert after[slot]["revision"] == before[slot]["revision"]  # draft never saved to slot 1


def test_renderer_failure_marks_the_thumbnail_unavailable_with_a_safe_reason(tmp_path):
    """A real renderer exception (a Chromium crash, a missing file, a
    plugin's own error text) never reaches the client verbatim — only one
    of the small allowlisted, non-identifying reasons does (correction
    round 1, finding: raw exception text leaked through the 503 detail)."""
    hook = ThumbnailHook()
    hook.fail = RuntimeError("renderer boom naming /synthetic/user/private/path.mov")
    env = thumb_client(tmp_path, hook=hook)
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
    revision = thumbnails_of(initial)[1]["revision"]
    response = env.client.get(f"/scene-thumbnails/1?revision={revision}")
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail == THUMBNAIL_REASON_RENDER_FAILED
    assert "renderer boom" not in detail and "/synthetic/user" not in detail
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        after = ws.receive_json()
    assert thumbnails_of(after)[1]["state"] == "unavailable"


def test_a_widget_that_raises_mid_compose_is_unavailable_not_an_invented_placeholder(tmp_path, monkeypatch):
    """A saved scene containing a widget that raises while composing (real
    content a plugin/media widget cannot safely render, not a renderer
    transport failure) must answer `unavailable`, never screenshot the
    placeholder `_Boundary.widget()` draws and call it `available`
    (correction round 1, finding: `data-render-error` placeholders were
    served as successful thumbnails)."""
    monkeypatch.setenv("THERMALRIGHT_TEST_RAISE_WIDGET", "clock")  # every seeded slot uses "clock"
    env = thumb_client(tmp_path)
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
    revision = thumbnails_of(initial)[1]["revision"]
    response = env.client.get(f"/scene-thumbnails/1?revision={revision}")
    assert response.status_code == 503
    assert response.json()["detail"] == THUMBNAIL_REASON_WIDGET_FAILED
    # Never screenshotted the placeholder at thumbnail size (the editor
    # channel's own connect-time render, at full resolution, is unrelated).
    assert not any(call[1:] == (320, 120) for call in env.hook.calls)
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        after = ws.receive_json()
    assert thumbnails_of(after)[1]["state"] == "unavailable"


def test_a_renderer_without_a_hook_configured_is_unavailable(tmp_path):
    store = make_labeled_store(tmp_path)

    class FakeSender:
        def send(self, png_bytes: bytes) -> None:
            pass

    app = create_app(
        store, render_hook=lambda: b"fake-png", frame_sender=FakeSender(),
        source_registry=quiet_registry(), rules_path=None, scene_tick_seconds=0,
    )  # no editor_frame_hook at all
    client = TestClient(app, base_url="http://127.0.0.1")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
    revision = thumbnails_of(initial)[1]["revision"]
    response = client.get(f"/scene-thumbnails/1?revision={revision}")
    assert response.status_code == 503
    assert response.json()["detail"] == THUMBNAIL_REASON_UNAVAILABLE


def test_two_browsers_both_see_the_thumbnail_state_change_after_a_render(tmp_path):
    env = thumb_client(tmp_path)
    with env.client as client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws1, client.websocket_connect("ws://127.0.0.1/ws") as ws2:
            initial1 = ws1.receive_json()
            ws2.receive_json()
            revision = thumbnails_of(initial1)[1]["revision"]
            client.get(f"/scene-thumbnails/1?revision={revision}")
            updated1 = receive_until(ws1, lambda m: thumbnails_of(m).get(1, {}).get("state") == "available")[-1]
            updated2 = receive_until(ws2, lambda m: thumbnails_of(m).get(1, {}).get("state") == "available")[-1]
    assert thumbnails_of(updated1)[1]["captured_at_epoch"] is not None
    assert thumbnails_of(updated2)[1]["captured_at_epoch"] is not None


def test_thumbnail_requests_never_write_slots_json(tmp_path):
    env = thumb_client(tmp_path)
    slots_path = tmp_path / "slots.json"
    before = slots_path.read_bytes()
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
    for slot, entry in thumbnails_of(initial).items():
        env.client.get(f"/scene-thumbnails/{slot}?revision={entry['revision']}")
    assert slots_path.read_bytes() == before


def test_thumbnail_requests_never_reach_the_sender_or_touch_live(tmp_path):
    env = thumb_client(tmp_path)
    with env.client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
    baseline_sent = list(env.sent)  # the normal initial-connect render, unrelated to thumbnails
    for slot, entry in thumbnails_of(initial).items():
        env.client.get(f"/scene-thumbnails/{slot}?revision={entry['revision']}")
    assert env.sent == baseline_sent  # no thumbnail ever reached the panel sender


def test_concurrent_requests_for_the_same_slot_coalesce_into_one_render(tmp_path):
    hook = ThumbnailHook()
    hook.gate = threading.Event()
    env = thumb_client(tmp_path, hook=hook)
    with env.client as client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            initial = ws.receive_json()
        revision = thumbnails_of(initial)[1]["revision"]
        results = []

        def fetch():
            results.append(client.get(f"/scene-thumbnails/1?revision={revision}"))

        threads = [threading.Thread(target=fetch) for _ in range(3)]
        for thread in threads:
            thread.start()
        def thumb_calls():
            return [call for call in hook.calls if call[1:] == (320, 120)]

        deadline = time.monotonic() + 5
        while not thumb_calls() and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.1)  # give any (wrongly) duplicate render a chance to start
        hook.gate.set()
        for thread in threads:
            thread.join(10)
    assert len(thumb_calls()) == 1  # three concurrent requests, one render
    assert all(r.status_code == 200 for r in results)


def test_a_request_coalesced_onto_a_superseded_render_gets_409_not_stale_bytes(tmp_path):
    """correction round 1, finding: a request can coalesce onto another
    request's already-in-flight (and already-stale) render, whose internal
    retry resolves to a *later* revision than this caller's own entry check
    validated. The route must re-check the final result's revision against
    what this caller actually asked for and answer 409, never silently ship
    bytes for a revision the caller never requested.

    Sequence: an OLD request for revision R1 starts rendering and blocks on
    the hook's gate (holding the process-wide thumbnail render lock). While
    it is blocked, slot 1 is saved twice (R1 -> R2 -> R3). A NEW request for
    R2 (valid at the moment it was issued) arrives while OLD is still
    in-flight and wrongly coalesces onto OLD's future (keyed by slot only).
    When the gate is released, OLD resolves to R1 (self-consistent with its
    own request) while NEW's internal mismatch-retry discovers content has
    moved to R3 by the time it gets a turn, renders *that*, and returns R3 -
    a revision NEW never asked for and the route's own entry check never
    validated. NEW must get 409, not 200 with R3's bytes."""
    hook = ThumbnailHook()
    hook.gate = threading.Event()
    env = thumb_client(tmp_path, hook=hook)

    def current_revision(ws) -> str:
        return thumbnails_of(ws.receive_json())[1]["revision"]

    def thumb_calls():
        return [call for call in hook.calls if call[1:] == (320, 120)]

    with env.client as client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            r1 = current_revision(ws)  # "Slot One"

        old_result = {}

        def fetch_old():
            old_result["response"] = client.get(f"/scene-thumbnails/1?revision={r1}")

        old_thread = threading.Thread(target=fetch_old)
        old_thread.start()
        deadline = time.monotonic() + 5
        while not thumb_calls() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert thumb_calls(), "the OLD request never reached the renderer"

        # Save #1: R1 -> R2. A NEW request for R2 is valid when it is issued.
        env.store.apply({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Save Two"})
        env.store.save_now()
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            r2 = current_revision(ws)
        assert r2 != r1

        new_result = {}

        def fetch_new():
            new_result["response"] = client.get(f"/scene-thumbnails/1?revision={r2}")

        new_thread = threading.Thread(target=fetch_new)
        new_thread.start()
        time.sleep(0.2)  # let NEW reach its await and coalesce onto OLD's future

        # Save #2: R2 -> R3, while OLD and NEW are both still blocked on the gate.
        env.store.apply({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Save Three"})
        env.store.save_now()
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            r3 = current_revision(ws)
        assert r3 not in (r1, r2)

        hook.gate.set()
        old_thread.join(10)
        new_thread.join(10)

    old_response = old_result["response"]
    new_response = new_result["response"]
    assert old_response.status_code == 200
    assert old_response.content == b"\x89PNG-thumb|Slot One"  # R1's own content, self-consistent
    assert new_response.status_code == 409  # never 200 with R3's bytes for a request that asked for R2
    rendered_labels = {call[0] for call in thumb_calls()}
    assert rendered_labels == {"Slot One", "Save Three"}  # R2 was superseded before it was ever rendered


def test_console_shows_the_s05a_scene_rail_edit_live_and_truth_bar():
    """S05a: the Console's source carries the accepted selected/live truth.

    A fast static check beside the browser gate: the rail reads the editor
    selection, selecting is editor-only, Edit/Live is a client-only view, the
    saved-composition thumbnails come from S01B, and the truth bar only ever
    reports what the runtime says about delivery.
    """
    static = Path(__file__).resolve().parent.parent / "static"
    app_js = editor_source()
    css = (static / "console.css").read_text()

    # The rail follows `sceneSlots.selected` and selects editor-only.
    assert "sceneSlots.selected" in app_js
    assert "type: 'selectSceneSlot'" in app_js
    assert "type: 'switchSceneSlot'" not in app_js
    # Neutral names and truthful badges, including the interrupt's underlying
    # scene (never "On display" for the slot beneath the notice).
    assert "SCENE_LETTERS" in app_js
    assert "scene-badge" in app_js
    assert "Underlying scene" in app_js
    assert "On display" in app_js
    assert "Fallback" in app_js
    assert "'Draft'" in app_js or ">Draft<" in app_js
    # S01B thumbnails by revision, fetched off the tick, with an explicit
    # unavailable state and Retry.
    assert "/scene-thumbnails/" in app_js
    assert "syncThumbnails" in app_js
    assert "scene-thumb-unavailable" in app_js
    assert "scene-thumb-retry" in app_js
    # Edit/Live is a client-only view mode.
    assert "data-mode=\"${value}\"" in app_js or "data-mode=" in app_js
    assert "Edit preview" in app_js
    assert "Live panel output" in app_js
    # A draft-only timer has no runtime controls until Save.
    assert "timer-unsaved" in app_js
    # The truth bar: cause, device and acknowledged-frame evidence only.
    assert "truth-bar" in app_js
    assert "data-delivery" in app_js
    assert "Last acknowledged frame" in app_js
    assert "Not sent to a panel" in app_js
    assert "Delivery unknown" in app_js
    assert "id=\"truthWhy\"" in app_js
    # S05A-001: a video takeover is the output, so the bar and the rail report
    # the scene underneath and never claim it is on display.
    assert "Video playing" in app_js
    assert "function videoOutputActive" in app_js
    assert "sceneIsUnderneath" in app_js
    # S05A-002: the bar follows every message, not only a tier transition, so
    # a device-only acknowledgment cannot leave it stale.
    assert "syncTruthBar" in app_js
    assert "truthSignatureNow" in app_js
    # S05A-003: an old acknowledgment is not a green delivery claim.
    assert "ACK_FRESH_SECONDS" in app_js
    assert "s ago)" in app_js
    # S05A-005: no reported slot is stated as unknown, and the interrupt
    # outranks a recorded manual-override tier in heading and cause.
    assert "Display unknown" in app_js
    assert "function outputTruth" in app_js
    # S05A-009: rebuilding the rail restores focus to the action that had it.
    assert "railFocusSelector" in app_js
    # Styling for the new badges, mode switch and bar only.
    assert ".truth-bar" in css
    assert ".scene-badge" in css
    assert ".mode-switch" in css

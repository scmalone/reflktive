import base64
import json
import threading
import time

from fastapi.testclient import TestClient

from studio.scene import Canvas, Region, Scene, Split
from studio.server import create_app
from studio.store import SceneStore


def full(widget: str, **settings) -> Scene:
    return Scene(
        canvas=Canvas(),
        split=Split(orientation="vertical", percent=50),
        regions=(Region(widget=widget, settings=settings), None),
        layout="full",
    )


def make_client(tmp_path, scenes=None, *, render_hook=None, tick=1.0):
    (tmp_path / "slots.json").write_text(json.dumps({
        "active": 1,
        "revision": 0,
        "slots": [scene.to_dict() if scene else None for scene in (scenes or [None, None, None, None])],
    }))
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    sent = []

    class FakeSender:
        def send(self, frame: bytes) -> None:
            sent.append(frame)

    app = create_app(
        store,
        render_hook=render_hook or (lambda: b"fake-png"),
        frame_sender=FakeSender(),
        scene_tick_seconds=tick,
    )
    return TestClient(app, base_url="http://127.0.0.1"), store, sent


def recv_until(ws, predicate, limit=8):
    for _ in range(limit):
        message = ws.receive_json()
        if predicate(message):
            return message
    raise AssertionError("expected websocket message never arrived")


def test_initial_payload_carries_revision_and_history(tmp_path):
    client, _, _ = make_client(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        message = ws.receive_json()
        assert message["compositionRevision"] == 0
        assert message["history"] == {"canUndo": False, "length": 0, "limit": 20}


def test_normal_commit_broadcasts_persists_and_renders(tmp_path):
    client, store, sent = make_client(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({
            "type": "normalCommit",
            "opId": "op-1",
            "revision": 0,
            "slot": 1,
            "op": {"type": "setWidget", "region": 0, "widget": "clock"},
        })
        accepted = recv_until(ws, lambda m: m.get("opId") == "op-1")
        assert accepted["compositionRevision"] == 1
        assert accepted["history"]["canUndo"] is True
        assert accepted["scene"]["regions"][0]["widget"] == "clock"
        assert accepted["display"]["override"] is False
        frame = recv_until(ws, lambda m: "preview_b64" in m)
        assert base64.b64decode(frame["preview_b64"]) == b"fake-png"
        assert sent and sent[-1] == b"fake-png"
    written = json.loads(store.slots_path.read_text())
    assert written["revision"] == 1
    assert written["slots"][0]["regions"][0]["widget"] == "clock"


def test_stale_normal_commit_returns_current_state_and_changes_nothing(tmp_path):
    client, store, sent = make_client(tmp_path, [full("clock"), None, None, None])
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({
            "type": "normalCommit", "opId": "one", "revision": 0, "slot": 1,
            "op": {"type": "setWidget", "region": 0, "widget": "photo"},
        })
        recv_until(ws, lambda m: m.get("opId") == "one")
        recv_until(ws, lambda m: "preview_b64" in m)
        time.sleep(0.1)
        sends_before = len(sent)
        ws.send_json([1, 2])  # a non-object message must not end the socket
        ws.send_json({
            "type": "normalCommit", "opId": "two", "revision": 0, "slot": 1,
            "op": {"type": "setWidget", "region": 0, "widget": "weather"},
        })
        rejected = recv_until(ws, lambda m: m.get("opId") == "two")
        assert rejected["code"] == "stale-revision"
        assert rejected["scene"]["regions"][0]["widget"] == "photo"
        assert rejected["compositionRevision"] == 1
        time.sleep(0.1)
        assert len(sent) == sends_before
    assert store.scene.regions[0].widget == "photo"


def test_duplicate_normal_commit_applies_once(tmp_path):
    client, store, sent = make_client(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        payload = {
            "type": "normalCommit", "opId": "same", "revision": 0, "slot": 1,
            "op": {"type": "setWidget", "region": 0, "widget": "clock"},
        }
        ws.send_json(payload)
        recv_until(ws, lambda m: m.get("opId") == "same")
        recv_until(ws, lambda m: "preview_b64" in m)
        time.sleep(0.1)
        sends_before = len(sent)
        ws.send_json(payload)
        duplicate = recv_until(ws, lambda m: m.get("opId") == "same" and m.get("duplicate"))
        assert duplicate["duplicate"] is True
        assert duplicate["revision"] == 1
        assert len(sent) == sends_before
    assert store.revision == 1


def test_unsaved_legacy_draft_blocks_normal_commit(tmp_path):
    client, store, _ = make_client(tmp_path, [full("clock"), None, None, None])
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Debug"})
        recv_until(ws, lambda m: m.get("dirty") is True)
        ws.send_json({
            "type": "normalCommit", "opId": "blocked", "revision": store.revision, "slot": 1,
            "op": {"type": "setWidget", "region": 0, "widget": "photo"},
        })
        rejected = recv_until(ws, lambda m: m.get("opId") == "blocked")
        assert rejected["code"] == "unsaved-debug-draft"
        assert rejected["scene"]["regions"][0]["widget"] == "clock"
    assert store.dirty


def test_normal_undo_restores_composition_and_history_availability(tmp_path):
    client, store, _ = make_client(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({
            "type": "normalCommit", "opId": "one", "revision": 0, "slot": 1,
            "op": {"type": "setWidget", "region": 0, "widget": "clock"},
        })
        recv_until(ws, lambda m: m.get("opId") == "one")
        ws.send_json({"type": "normalUndo", "opId": "undo", "revision": store.revision})
        undone = recv_until(ws, lambda m: m.get("opId") == "undo")
        assert undone["history"]["canUndo"] is False
        assert undone["scene"]["layout"] == "empty"
        assert undone["compositionRevision"] == 2
    assert store.scene.layout == "empty"


def test_undo_restores_the_prior_fallback_after_advanced_editor_selection(tmp_path):
    client, store, _ = make_client(tmp_path, [full("clock"), full("photo"), None, None])
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "selectSceneSlot", "slot": 2})
        recv_until(ws, lambda m: m.get("sceneSlots", {}).get("selected") == 2)
        assert store.active_slot == 1
        ws.send_json({
            "type": "normalCommit", "opId": "edit", "revision": store.revision, "slot": 2,
            "op": {"type": "setWidget", "region": 0, "widget": "clock"},
        })
        accepted = recv_until(ws, lambda m: m.get("opId") == "edit")
        assert accepted["display"]["slot"] == 2
        ws.send_json({"type": "normalUndo", "opId": "undo", "revision": store.revision})
        undone = recv_until(ws, lambda m: m.get("opId") == "undo")
        assert undone["sceneSlots"]["selected"] == 2
        assert undone["display"]["slot"] == 1
        assert undone["scene"]["regions"][0]["widget"] == "photo"

        ws.send_json({
            "type": "normalCommit", "opId": "switch", "revision": store.revision,
            "slot": 2, "activateSlot": 2,
        })
        recv_until(ws, lambda m: m.get("opId") == "switch")
        ws.send_json({"type": "setFallbackSlot", "slot": 3})
        recv_until(ws, lambda m: m.get("sceneSlots", {}).get("active") == 3)
        ws.send_json({"type": "normalUndo", "opId": "undo-switch", "revision": store.revision})
        undone = recv_until(ws, lambda m: m.get("opId") == "undo-switch")
        assert undone["display"]["slot"] == 3


def test_selecting_a_scene_discards_a_tick_frame_captured_before_selection(tmp_path):
    block = threading.Event()
    captured = threading.Event()
    release = threading.Event()

    def render():
        slot = store.active_slot
        if block.is_set() and slot == 1:
            captured.set()
            assert release.wait(5)
        return f"slot-{slot}".encode()

    client, store, _ = make_client(
        tmp_path, [full("clock"), full("photo"), None, None],
        render_hook=render, tick=0.03,
    )
    with client, client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        block.set()
        try:
            assert captured.wait(3)
            ws.send_json({
                "type": "normalCommit", "opId": "switch", "revision": store.revision,
                "slot": 1, "activateSlot": 2,
            })
            accepted = recv_until(ws, lambda m: m.get("opId") == "switch")
            assert accepted["display"]["slot"] == 2
        finally:
            release.set()
        frame = recv_until(ws, lambda m: m.get("preview_b64") and m.get("compositionRevision") == 1)
        assert base64.b64decode(frame["preview_b64"]) == b"slot-2"


def test_resume_epoch_keeps_output_clear_when_undoing_a_selection(tmp_path):
    client, store, _ = make_client(tmp_path, [full("clock"), full("photo"), None, None])
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({
            "type": "normalCommit", "opId": "one", "revision": 0, "slot": 1,
            "activateSlot": 2,
        })
        recv_until(ws, lambda m: m.get("opId") == "one")
        ws.send_json({"type": "showSlot", "slot": 2})
        recv_until(ws, lambda m: m.get("display", {}).get("override") is True)
        ws.send_json({"type": "resumeAutomation"})
        resumed = recv_until(ws, lambda m: m.get("display", {}).get("override") is False)
        assert resumed["display"]["slot"] == 2
        ws.send_json({"type": "normalUndo", "opId": "undo", "revision": store.revision})
        undone = recv_until(ws, lambda m: m.get("opId") == "undo")
        assert undone["display"]["override"] is False
        assert undone["display"]["slot"] == undone["sceneSlots"]["selected"] == 1


def test_normal_widget_thumbnail_route_renders_and_caches(tmp_path):
    calls = []

    def editor_hook(markup, width, height):
        calls.append((markup, width, height))
        return b"thumb-png"

    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    app = create_app(
        store,
        render_hook=lambda: b"fake-png",
        editor_frame_hook=editor_hook,
        frame_sender=None,
    )
    client = TestClient(app, base_url="http://127.0.0.1")
    first = client.get("/normal-widget-thumbnails/weather?template=Alpine%20light")
    assert first.status_code == 200
    assert first.content == b"thumb-png"
    assert first.headers["content-type"].startswith("image/png")
    assert calls[0][1:] == (320, 120)
    second = client.get("/normal-widget-thumbnails/weather?template=Alpine%20light")
    assert second.status_code == 200
    assert len(calls) == 1
    assert client.get("/normal-widget-thumbnails/weather?template=Nope").status_code == 400
    assert client.get("/normal-widget-thumbnails/not-a-widget").status_code == 404


def test_legacy_save_failure_keeps_the_draft_and_reports_the_op(tmp_path, monkeypatch):
    client, store, _ = make_client(tmp_path, [full("clock"), None, None, None])
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Draft"})
        recv_until(ws, lambda m: m.get("dirty") is True)
        monkeypatch.setattr(
            store, "_persist_slots",
            lambda *args, **kwargs: (_ for _ in ()).throw(OSError("disk full")),
        )
        ws.send_json({"type": "saveScene"})
        error = recv_until(ws, lambda m: m.get("op") == "saveScene" and m.get("error"))
        assert "still in the draft" in error["error"]
        assert store.dirty
        assert store.scene.regions[0].settings["label"] == "Draft"

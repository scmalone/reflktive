"""Server-level coverage for the picker/staging playback path.

These exercise the seam that let the launchd ffmpeg failure reach the user
unreported: a `startVideo` op whose stream construction fails must answer the
client with the reason, and must not leave a staged clip behind.
"""
import io

from fastapi.testclient import TestClient

from studio.media import MediaStaging
from studio.server import create_app
from studio.store import SceneStore
from studio.video import VideoError


def make_client(tmp_path, *, stream_factory=None):
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    staging = MediaStaging(root=tmp_path / "staged")

    class FakeSender:
        def send(self, png_bytes: bytes) -> None:
            pass

    app = create_app(
        store,
        render_hook=lambda: b"fake-png",
        frame_sender=FakeSender(),
        video_stream_factory=stream_factory or _fake_stream_factory,
        media_staging=staging,
    )
    return TestClient(app, base_url="http://127.0.0.1"), staging


class FakeStream:
    def __init__(self, *args, **kwargs):
        self.frames = [b"\xff\xd8one\xff\xd9", b"\xff\xd8two\xff\xd9"]
        self.closed = False

    def next_frame(self) -> bytes:
        if self.frames:
            return self.frames.pop(0)
        raise VideoError("clip ended")

    def close(self) -> None:
        self.closed = True


def _fake_stream_factory(*args, **kwargs):
    return FakeStream()


def _upload(client, name=b"clip.mov", data=b"video-bytes"):
    return client.post("/video-source", files={"file": (name.decode(), io.BytesIO(data), "video/quicktime")})


def test_video_source_stages_the_selection_and_returns_only_its_name(tmp_path):
    client, staging = make_client(tmp_path)

    resp = _upload(client)

    assert resp.status_code == 200
    body = resp.json()
    assert body["filename"] == "clip.mov"
    assert set(body) == {"media_id", "filename"}
    assert staging.current is not None
    assert staging.current.path.read_bytes() == b"video-bytes"


def test_video_source_rejects_an_empty_selection(tmp_path):
    client, staging = make_client(tmp_path)

    resp = _upload(client, data=b"")

    assert resp.status_code == 400
    assert "empty" in resp.json()["detail"]
    assert staging.current is None


def test_start_video_plays_the_staged_clip_and_reports_only_its_name(tmp_path):
    client, staging = make_client(tmp_path)
    media_id = _upload(client).json()["media_id"]

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()  # initial scene
        ws.send_json({"type": "startVideo", "media_id": media_id})
        starting = ws.receive_json()
        assert starting["video"] == {"state": "starting", "filename": "clip.mov", "fps": 30}

        playing = ws.receive_json()
        assert playing["video"]["state"] == "playing"
        assert playing["video"]["filename"] == "clip.mov"
        assert "path" not in playing["video"]
        assert playing["preview_mime"] == "image/jpeg"


def test_start_video_reports_a_stream_failure_and_discards_the_clip(tmp_path):
    def failing_factory(*args, **kwargs):
        raise VideoError("ffmpeg was not found on PATH or at /opt/homebrew/bin/ffmpeg")

    client, staging = make_client(tmp_path, stream_factory=failing_factory)
    media_id = _upload(client).json()["media_id"]

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "startVideo", "media_id": media_id})
        assert "ffmpeg was not found" in ws.receive_json()["error"]

    assert staging.current is None


def test_start_video_rejects_an_unstaged_media_id(tmp_path):
    client, _ = make_client(tmp_path)

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "startVideo", "media_id": "never-staged"})
        assert "no longer staged" in ws.receive_json()["error"]


def test_stop_video_restores_the_scene_and_removes_the_staged_clip(tmp_path):
    client, staging = make_client(tmp_path)
    media_id = _upload(client).json()["media_id"]
    staged_path = staging.current.path

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "startVideo", "media_id": media_id})
        ws.receive_json()  # starting

        ws.send_json({"type": "stopVideo"})
        while True:
            message = ws.receive_json()
            if message.get("video", {}).get("state") == "stopped":
                break
        assert message["preview_mime"] == "image/png"
        assert message["scene"]["canvas"]["width"] > 0

    assert staging.current is None
    assert not staged_path.exists()


# --- S01-preview: video takeover versus the editor preview ---

import base64  # noqa: E402
import time  # noqa: E402

from studio.sources import SourceRegistry  # noqa: E402
from studio.tests.test_server import (  # noqa: E402
    RULES_FIXTURE,
    EditorHook,
    await_editor,
    editor_label,
    make_labeled_store,
    receive_until,
    set_label,
)


class EndlessStream:
    """A clip that keeps playing until it is closed."""

    def __init__(self, *args, **kwargs):
        self.closed = False

    def next_frame(self) -> bytes:
        if self.closed:
            raise VideoError("stream closed")
        time.sleep(0.01)
        return b"\xff\xd8endless\xff\xd9"

    def close(self) -> None:
        self.closed = True


def video_editor_env(tmp_path):
    streams, sent = [], []

    def factory(*args, **kwargs):
        streams.append(EndlessStream())
        return streams[-1]

    class FakeSender:
        def send(self, png_bytes: bytes) -> None:
            sent.append(png_bytes)

    staging = MediaStaging(root=tmp_path / "staged")
    hook = EditorHook()
    app = create_app(
        make_labeled_store(tmp_path),
        render_hook=lambda: b"fake-png",
        frame_sender=FakeSender(),
        video_stream_factory=factory,
        media_staging=staging,
        source_registry=SourceRegistry(),
        rules_path=RULES_FIXTURE,
        editor_frame_hook=hook,
        scene_tick_seconds=0,
    )
    client = TestClient(app, base_url="http://127.0.0.1")
    media_id = _upload(client).json()["media_id"]
    return client, app, staging, streams, sent, media_id


def start_playing(ws, media_id):
    ws.send_json({"type": "startVideo", "media_id": media_id})
    receive_until(ws, lambda m: m.get("video", {}).get("state") == "playing")


def test_edit_save_and_discard_leave_a_playing_video_alone(tmp_path):
    client, app, staging, streams, sent, media_id = video_editor_env(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        start_playing(ws, media_id)
        scene_frames_before = [frame for frame in sent if frame == b"fake-png"]

        for op, label in (
            ({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "During video"}, "During video"),
            ({"type": "saveScene"}, "During video"),
            ({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Second draft"}, "Second draft"),
            ({"type": "discardScene"}, "During video"),
        ):
            ws.send_json(op)
            before, editor = await_editor(ws, label)
            for msg in before:
                assert msg.get("video", {}).get("state") != "stopped", "an edit step stopped video"
                assert msg.get("preview_mime") != "image/png", "a scene frame replaced the video"
            assert editor["editor_preview_error"] is None
            assert streams[-1].closed is False
            assert staging.current is not None

        # Playback continues after the last step.
        receive_until(ws, lambda m: m.get("video", {}).get("state") == "playing")
        assert len(streams) == 1
        assert [frame for frame in sent if frame == b"fake-png"] == scene_frames_before
        assert all(frame.startswith(b"\xff\xd8") or frame == b"fake-png" for frame in sent)
        assert app.state.display.trace()["tier"] in {"active-slot", "rule-match"}

        # Explicit Stop ends playback and Live resolves the saved scene.
        ws.send_json({"type": "stopVideo"})
        stopped = receive_until(ws, lambda m: m.get("video", {}).get("state") == "stopped")[-1]
        assert stopped["preview_mime"] == "image/png"
        assert base64.b64decode(stopped["preview_b64"]) == b"fake-png"
        assert streams[-1].closed is True
        assert staging.current is None


def test_reconnect_after_stop_shows_the_live_frame_and_the_held_draft(tmp_path):
    client, app, staging, streams, sent, media_id = video_editor_env(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        start_playing(ws, media_id)
        set_label(ws, "Unsaved over video")
        await_editor(ws, "Unsaved over video")
        ws.send_json({"type": "stopVideo"})
        receive_until(ws, lambda m: m.get("video", {}).get("state") == "stopped")
    # Reload: a new socket gets the actual Live frame and the same held draft.
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
        assert initial["dirty"] is True
        assert initial["video"] == {"state": "stopped"}
        assert base64.b64decode(initial["preview_b64"]) == b"fake-png"
        assert editor_label(initial) == "Unsaved over video"


def test_a_second_client_connecting_during_video_publishes_no_scene_frame(tmp_path):
    client, app, staging, streams, sent, media_id = video_editor_env(tmp_path)
    with client, client.websocket_connect("ws://127.0.0.1/ws") as first:
        first.receive_json()
        start_playing(first, media_id)
        scene_frames = [frame for frame in sent if frame == b"fake-png"]
        with client.websocket_connect("ws://127.0.0.1/ws") as second:
            initial = second.receive_json()
            assert initial["video"]["state"] == "playing"
            assert editor_label(initial) == "Slot One"
            assert initial["preview_b64"] is None  # no stale scene frame offered as Live
        assert [frame for frame in sent if frame == b"fake-png"] == scene_frames
        assert streams[-1].closed is False
        assert staging.current is not None


def test_switch_scene_slot_during_video_keeps_playing(tmp_path):
    client, app, staging, streams, sent, media_id = video_editor_env(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        start_playing(ws, media_id)
        scene_frames = [frame for frame in sent if frame == b"fake-png"]
        ws.send_json({"type": "switchSceneSlot", "slot": 3})
        before, editor = await_editor(ws, "Slot Three")
        assert any(m.get("sceneSlots", {}).get("selected") == 3 for m in before)
        assert all(m.get("video", {}).get("state") != "stopped" for m in [*before, editor])
        assert streams[-1].closed is False
        assert staging.current is not None
        assert [frame for frame in sent if frame == b"fake-png"] == scene_frames

import asyncio
import http.server
import json
import os
import subprocess
import threading
import time
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studio.recorder import EventRecorder
from studio.server import create_app
from studio.sources import SourceRegistry
from studio.store import SceneStore


class FakeClock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def make_app(tmp_path, registry=None, **kwargs):
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    return create_app(
        store,
        render_hook=lambda: b"fake-png",
        source_registry=registry,
        **kwargs,
    )


def make_client(tmp_path, registry=None, **client_kwargs):
    app = make_app(tmp_path, registry)
    return TestClient(app, base_url="http://127.0.0.1", **client_kwargs), app


def test_post_events_single_accepted(tmp_path):
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    client, app = make_client(tmp_path, registry)

    resp = client.post(
        "/events",
        json={"source_id": "demo", "kind": "update", "payload": {"n": 1}},
    )

    assert resp.status_code == 200
    assert resp.json() == {"accepted": 1}
    snap = registry.snapshot("demo")
    assert snap.state == "active"
    assert snap.data == {"n": 1}
    assert snap.updated_at == 1000.0
    assert app.state.sources is registry


def test_post_events_batch_accepted_and_ingested_in_order(tmp_path):
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    client, _ = make_client(tmp_path, registry)

    resp = client.post(
        "/events",
        json={
            "events": [
                {"source_id": "demo", "kind": "update", "payload": {"n": 1}},
                {"source_id": "demo", "kind": "update", "payload": {"m": 2}},
            ]
        },
    )

    assert resp.status_code == 200
    assert resp.json() == {"accepted": 2}
    assert registry.snapshot("demo").data == {"n": 1, "m": 2}


def test_post_events_batch_is_all_or_nothing_on_one_invalid_item(tmp_path):
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    client, _ = make_client(tmp_path, registry)

    resp = client.post(
        "/events",
        json={
            "events": [
                {"source_id": "demo", "kind": "update"},
                {"source_id": "BAD ID", "kind": "update"},
            ]
        },
    )

    assert resp.status_code == 400
    assert resp.json()["detail"].startswith("1: ")
    assert registry.snapshots() == {}


def test_post_events_batch_over_100_items_rejected(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    client, _ = make_client(tmp_path, registry)
    events = [{"source_id": f"s{i}", "kind": "update"} for i in range(101)]

    resp = client.post("/events", json={"events": events})

    assert resp.status_code == 400
    assert registry.snapshots() == {}


def test_post_events_exactly_100_items_accepted(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    client, _ = make_client(tmp_path, registry)
    events = [{"source_id": f"s{i}", "kind": "update"} for i in range(100)]

    resp = client.post("/events", json={"events": events})

    assert resp.status_code == 200
    assert resp.json() == {"accepted": 100}


@pytest.mark.parametrize(
    "body",
    [
        [1, 2],
        "event",
        42,
        None,
        {"events": {"not": "a list"}},
        {"events": []},
    ],
)
def test_post_events_malformed_bodies_rejected(tmp_path, body):
    registry = SourceRegistry(clock=FakeClock())
    client, _ = make_client(tmp_path, registry)

    resp = client.post("/events", json=body)

    assert resp.status_code == 400
    assert registry.snapshots() == {}


def test_post_events_batch_with_extra_top_level_keys_rejected(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    client, _ = make_client(tmp_path, registry)

    resp = client.post(
        "/events",
        json={"events": [{"source_id": "demo", "kind": "update"}], "junk": 1},
    )

    assert resp.status_code == 400
    assert registry.snapshots() == {}


def test_post_events_non_json_body_rejected(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    client, _ = make_client(tmp_path, registry)

    resp = client.post(
        "/events", content=b"{nope", headers={"content-type": "application/json"}
    )

    assert resp.status_code == 400
    assert "detail" in resp.json()


def test_post_events_invalid_single_object_reports_index_zero(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    client, _ = make_client(tmp_path, registry)

    resp = client.post(
        "/events", json={"source_id": "demo", "kind": "update", "junk": 1}
    )

    assert resp.status_code == 400
    assert resp.json()["detail"].startswith("0: ")


def test_events_and_sources_endpoints_reject_non_loopback_clients(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    client, _ = make_client(tmp_path, registry, client=("203.0.113.5", 50000))

    post = client.post("/events", json={"source_id": "demo", "kind": "update"})
    get = client.get("/sources")

    assert post.status_code == 403
    assert get.status_code == 403
    assert registry.snapshots() == {}


def test_get_sources_reflects_ingested_event_then_staleness(tmp_path):
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    client, _ = make_client(tmp_path, registry)
    client.post(
        "/events", json={"source_id": "demo", "kind": "update", "payload": {"n": 1}}
    )

    payload = client.get("/sources").json()

    assert payload["now"] == 1000.0
    assert payload["sources"]["demo"]["state"] == "active"
    assert payload["sources"]["demo"]["data"] == {"n": 1}
    assert payload["sources"]["demo"]["updated_at"] == 1000.0
    assert payload["sources"]["demo"]["last_kind"] == "update"

    clock.now = 2000.0
    payload = client.get("/sources").json()

    assert payload["now"] == 2000.0
    # U21: old data keeps its state; silence past stale_after sets `expired`.
    assert payload["sources"]["demo"]["state"] == "active"
    assert payload["sources"]["demo"]["expired"] is True


def test_lifespan_starts_and_stops_a_source_runner_within_grace(tmp_path):
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    polled = threading.Event()
    # Never set: the runner parks here after its first poll until shutdown
    # cancels it. An asyncio event (not a blocked thread) because the
    # TestClient portal waits for default-executor threads on teardown.
    release_sleep = asyncio.Event()

    class HookedSource:
        source_id = "lifespan-src"
        interval_seconds = 3600.0
        stale_after = 300.0

        def poll(self):
            polled.set()
            return {"kind": "update"}

    async def parked_sleep(delay):
        await release_sleep.wait()

    app = make_app(
        tmp_path,
        registry,
        sources=[HookedSource()],
        source_sleep=parked_sleep,
    )

    entered_at = time.monotonic()
    with TestClient(app, base_url="http://127.0.0.1"):
        assert polled.wait(5.0), "lifespan runner never polled its source"
    shutdown_seconds = time.monotonic() - entered_at

    assert registry.snapshot("lifespan-src").state == "active"
    assert shutdown_seconds < 5.0  # default grace is 2.0s; shutdown must not hang


def test_render_passes_registry_snapshot_context(tmp_path, monkeypatch):
    from studio.sources import RenderContext

    clock = FakeClock(1234.5)
    registry = SourceRegistry(clock=clock)
    captured = {}

    def fake_compose(scene, context=None, overlay_html=""):
        captured["scene"] = scene
        captured["context"] = context
        return "<html>fake</html>"

    monkeypatch.setattr("studio.server.compose_canvas_html", fake_compose)
    client, _ = make_client(tmp_path, registry)
    client.post("/events", json={"source_id": "demo", "kind": "update"})

    resp = client.get("/render")

    assert resp.status_code == 200
    context = captured["context"]
    assert isinstance(context, RenderContext)
    assert context.now == 1234.5
    assert context.sources["demo"].state == "active"


def recorded_lines(recorder: EventRecorder, clock: FakeClock) -> list[dict]:
    filename = f"events-{date.fromtimestamp(clock.now).isoformat()}.jsonl"
    text = (recorder.directory / filename).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def test_event_recorder_records_pushed_events(tmp_path):
    clock = FakeClock(1757900000.0)
    registry = SourceRegistry(clock=clock)
    recorder = EventRecorder(tmp_path / "events", clock=clock)
    app = make_app(tmp_path, registry, event_recorder=recorder)
    client = TestClient(app, base_url="http://127.0.0.1")

    resp = client.post(
        "/events",
        json={"source_id": "demo", "kind": "update", "payload": {"n": 1}},
    )

    assert resp.status_code == 200
    lines = recorded_lines(recorder, clock)
    assert len(lines) == 1
    assert lines[0]["source_id"] == "demo"
    assert lines[0]["kind"] == "update"
    assert lines[0]["at"] == 1757900000.0


def test_event_recorder_records_pull_source_events(tmp_path):
    clock = FakeClock(1757900000.0)
    registry = SourceRegistry(clock=clock)
    recorder = EventRecorder(tmp_path / "events", clock=clock)
    polled = threading.Event()
    # Never set: the runner parks here after its first poll until shutdown
    # cancels it (see the lifespan test above for why this is an asyncio
    # event rather than a blocked thread).
    release_sleep = asyncio.Event()

    class HookedSource:
        source_id = "pull-src"
        interval_seconds = 3600.0
        stale_after = 300.0

        def poll(self):
            polled.set()
            return {"kind": "update", "payload": {"n": 1}}

    async def parked_sleep(delay):
        await release_sleep.wait()

    app = make_app(
        tmp_path,
        registry,
        sources=[HookedSource()],
        source_sleep=parked_sleep,
        event_recorder=recorder,
    )

    with TestClient(app, base_url="http://127.0.0.1"):
        assert polled.wait(5.0), "lifespan runner never polled its source"

    lines = recorded_lines(recorder, clock)
    assert len(lines) == 1
    assert lines[0]["source_id"] == "pull-src"
    assert lines[0]["kind"] == "update"
    assert lines[0]["at"] == 1757900000.0


def test_without_event_recorder_nothing_is_subscribed(tmp_path):
    clock = FakeClock(1757900000.0)
    registry = SourceRegistry(clock=clock)
    # Built but never handed to create_app: if the app subscribed it, the
    # first ingest would create recorder.directory.
    recorder = EventRecorder(tmp_path / "events", clock=clock)
    client, _ = make_client(tmp_path, registry)

    resp = client.post(
        "/events", json={"source_id": "demo", "kind": "update"}
    )

    assert resp.status_code == 200
    assert not recorder.directory.exists()


# --- U13: the notify-studio.sh hook script delivers one event over loopback ---


HOOK_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "notify-studio.sh"


class _StubEventsHandler(http.server.BaseHTTPRequestHandler):
    received: list[dict] = []
    status: int = 200

    def do_POST(self):
        length = int(self.headers.get("content-length", 0))
        body = self.rfile.read(length)
        _StubEventsHandler.received.append(json.loads(body.decode("utf-8")))
        self.send_response(_StubEventsHandler.status)
        self.end_headers()
        self.wfile.write(b'{"accepted": 1}')

    def log_message(self, *args):
        pass


def run_hook(*args, port: int) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["/bin/zsh", str(HOOK_SCRIPT), *args],
        env={**os.environ, "THERMALRIGHT_STUDIO_PORT": str(port)},
        capture_output=True,
        text=True,
        timeout=15,
    )


def test_notify_studio_script_posts_the_contracted_event():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _StubEventsHandler)
    _StubEventsHandler.received = []
    _StubEventsHandler.status = 200
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = run_hook(
            "claude-code", "sess-1", "waiting", "opus", "Deploy staging",
            port=server.server_address[1],
        )
    finally:
        server.shutdown()
        server.server_close()

    assert result.returncode == 0, result.stderr
    assert _StubEventsHandler.received == [
        {
            "source_id": "agent:claude-code:sess-1",
            "kind": "waiting",
            "payload": {
                "harness": "claude-code",
                "model": "opus",
                "session_name": "Deploy staging",
            },
        }
    ]


def test_notify_studio_script_omits_empty_optional_fields():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _StubEventsHandler)
    _StubEventsHandler.received = []
    _StubEventsHandler.status = 200
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = run_hook("codex", "sess-2", "done", port=server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()

    assert result.returncode == 0, result.stderr
    assert _StubEventsHandler.received == [
        {
            "source_id": "agent:codex:sess-2",
            "kind": "done",
            "payload": {"harness": "codex"},
        }
    ]


def test_notify_studio_script_fails_when_the_endpoint_rejects():
    assert HOOK_SCRIPT.exists(), "notify-studio.sh must exist for this to be red"
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _StubEventsHandler)
    _StubEventsHandler.received = []
    _StubEventsHandler.status = 500
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = run_hook("pi", "sess-3", "resumed", port=server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()

    # 126/127 would mean the script never ran; the failure must be curl's.
    assert result.returncode not in (126, 127), (
        f"the script did not run (exit {result.returncode}): {result.stderr}"
    )
    assert result.returncode != 0, "an HTTP error must fail the hook script"


# --- U17: /events refuses browser origins and oversized bodies ---

ORIGIN_DETAIL = "browser-origin requests are refused; post from a local program"
BODY_CAP = 4 * 1024 * 1024
PUSH_EVENT = {"source_id": "push:main", "kind": "update", "payload": {"fields": {"a": 1}}}


@pytest.mark.parametrize("origin", ["http://example.com", "null", "http://127.0.0.1:8910"])
def test_post_events_refuses_any_origin_header_and_ingests_nothing(tmp_path, origin):
    registry = SourceRegistry(clock=FakeClock())
    client, _ = make_client(tmp_path, registry)

    resp = client.post("/events", json=PUSH_EVENT, headers={"Origin": origin})

    assert resp.status_code == 403
    assert resp.json()["detail"] == ORIGIN_DETAIL
    assert client.get("/sources").json()["sources"] == {}


def test_post_events_origin_check_runs_before_the_body_is_parsed(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    client, _ = make_client(tmp_path, registry)

    resp = client.post(
        "/events",
        content=b"{nope",
        headers={"Origin": "http://example.com", "content-type": "text/plain"},
    )

    assert resp.status_code == 403
    assert resp.json()["detail"] == ORIGIN_DETAIL


def test_post_events_loopback_refusal_still_wins_over_the_origin_refusal(tmp_path):
    # Green on base by design: a regression pin that the new check sits
    # after _require_loopback.
    registry = SourceRegistry(clock=FakeClock())
    client, _ = make_client(tmp_path, registry, client=("203.0.113.5", 50000))

    resp = client.post("/events", json=PUSH_EVENT, headers={"Origin": "http://example.com"})

    assert resp.status_code == 403
    assert resp.json()["detail"] == "loopback clients only"
    assert registry.snapshots() == {}


def test_post_events_refuses_a_declared_content_length_over_4_mib(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    client, _ = make_client(tmp_path, registry)

    body = b" " * (BODY_CAP + 1)
    resp = client.post("/events", content=body, headers={"content-type": "application/json"})

    assert resp.status_code == 413
    assert registry.snapshots() == {}


def test_post_events_refuses_a_streamed_body_over_4_mib_without_content_length(tmp_path):
    registry = SourceRegistry(clock=FakeClock())
    client, _ = make_client(tmp_path, registry)

    def chunks():
        for _ in range(5):
            yield b" " * (1024 * 1024)

    resp = client.post("/events", content=chunks(), headers={"content-type": "application/json"})

    assert resp.status_code == 413
    assert registry.snapshots() == {}


def test_post_events_stops_reading_a_chunked_body_once_it_passes_the_cap(tmp_path):
    # Drives the ASGI app directly so the body arrives in 1 MiB messages
    # with no Content-Length: the fifth message crosses 4 MiB, so the
    # server must answer 413 without asking for the sixth.
    registry = SourceRegistry(clock=FakeClock())
    app = make_app(tmp_path, registry)
    pulled = []
    sent = []

    async def receive():
        pulled.append(True)
        return {"type": "http.request", "body": b" " * (1024 * 1024), "more_body": len(pulled) < 10}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "POST", "scheme": "http", "path": "/events", "raw_path": b"/events",
        "root_path": "", "query_string": b"",
        "headers": [(b"host", b"127.0.0.1"), (b"content-type", b"application/json")],
        "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 8910),
    }
    asyncio.run(app(scope, receive, send))

    start = next(message for message in sent if message["type"] == "http.response.start")
    assert start["status"] == 413
    assert len(pulled) == 5
    assert registry.snapshots() == {}


def test_post_events_accepts_a_body_of_exactly_4_mib(tmp_path):
    # Green on base by design: the cap is "over 4 MiB", not "at".
    registry = SourceRegistry(clock=FakeClock())
    client, _ = make_client(tmp_path, registry)

    encoded = json.dumps(PUSH_EVENT).encode("utf-8")
    body = encoded + b" " * (BODY_CAP - len(encoded))
    resp = client.post("/events", content=body, headers={"content-type": "application/json"})

    assert resp.status_code == 200
    assert registry.snapshot("push:main").data == {"fields": {"a": 1}}

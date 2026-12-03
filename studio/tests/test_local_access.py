"""Reject attacker-selected Host authorities before application access."""
import pytest
from starlette.websockets import WebSocketDisconnect
from studio.tests.test_server_video import make_client


@pytest.mark.parametrize("host", [
    "r2-host.invalid", "127.0.0.1.evil.invalid", "localhost.evil.invalid",
    "user@127.0.0.1", "127.0.0.1:65536", "127.0.0.1:invalid",
    "127.0.0.1:", "localhost:0", "127.0.0.1/path", "127.0.0.1,localhost", "", "::1",
])
def test_untrusted_host_cannot_read_or_stage_without_origin(tmp_path, host):
    client, staging = make_client(tmp_path)
    for path in ["/", "/sources", "/render", "/api/status"]:
        assert client.get(path, headers={"host": host}).status_code == 400
    response = client.post("/video-source", headers={"host": host},
                           files={"file": ("synthetic.mp4", b"synthetic")})
    assert response.status_code == 400
    assert staging.current is None
    with pytest.raises(WebSocketDisconnect) as rejected:
        with client.websocket_connect("ws://127.0.0.1/ws", headers={"host": host}):
            pytest.fail("untrusted host accepted")
    assert rejected.value.code == 1008


def test_duplicate_host_is_rejected(tmp_path):
    client, _ = make_client(tmp_path)
    response = client.get("/sources", headers=[("host", "localhost"), ("host", "r2-host.invalid")])
    assert response.status_code == 400


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]", "localhost:18951", "[::1]:18951"])
def test_supported_loopback_hosts_work_without_origin(tmp_path, host):
    client, _ = make_client(tmp_path)
    assert client.get("/sources", headers={"host": host}).status_code == 200
    with client.websocket_connect("ws://127.0.0.1/ws", headers={"host": host}) as ws:
        assert "scene" in ws.receive_json()


def test_missing_host_is_rejected():
    import asyncio
    from studio.local_access import LocalHostMiddleware

    sent = []

    async def downstream(scope, receive, send):
        pytest.fail("request without Host reached the application")

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(message):
        sent.append(message)

    asyncio.run(LocalHostMiddleware(downstream)({"type": "http", "headers": []}, receive, send))
    assert sent[0]["status"] == 400

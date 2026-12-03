"""Origin checks precede websocket state delivery and media staging."""
import pytest
from starlette.websockets import WebSocketDisconnect
from studio.tests.test_server_video import make_client


@pytest.mark.parametrize("origin", [
    "http://foreign.invalid", "http://localhost:18999", "http://127.0.0.1:18999",
    "null", "", "https://testserver", "http://testserver", "http://[broken",
    "http://127.0.0.1:70000", "http://127.0.0.1.evil.invalid",
    "http://user@127.0.0.1", "http://127.0.0.1/", "http://127.0.0.1?x=1",
    "http://127.0.0.1#fragment",
])
def test_foreign_or_malformed_origin_cannot_read_state_or_stage_media(tmp_path, origin):
    client, staging = make_client(tmp_path)
    with pytest.raises(WebSocketDisconnect) as rejected:
        with client.websocket_connect("ws://127.0.0.1/ws", headers={"origin": origin}):
            pytest.fail("foreign websocket was accepted")
    assert rejected.value.code == 1008
    response = client.post("http://127.0.0.1/video-source", headers={"origin": origin},
                           files={"file": ("synthetic.mp4", b"synthetic")})
    assert response.status_code == 403
    assert staging.current is None
    assert not (tmp_path / "staged").exists()


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "[::1]", "127.0.0.1:18933"])
def test_exact_studio_origin_can_read_state_and_stage_media(tmp_path, host):
    client, staging = make_client(tmp_path)
    headers = {"origin": "http://" + host}
    with client.websocket_connect("ws://" + host + "/ws", headers=headers) as ws:
        assert "scene" in ws.receive_json()
    response = client.post("http://" + host + "/video-source", headers=headers,
                           files={"file": ("synthetic.mp4", b"synthetic")})
    assert response.status_code == 200
    assert staging.current is not None


def test_non_browser_originless_clients_remain_supported(tmp_path):
    client, staging = make_client(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        assert "scene" in ws.receive_json()
    assert client.post("/video-source", files={"file": ("synthetic.mp4", b"synthetic")}).status_code == 200
    assert staging.current is not None

import json
import time
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from studio.server import create_app
from studio.sources.weather import OpenMeteoSource
from studio.store import SceneStore
from studio.tests.test_weather_source import RECORDED


def test_weather_save_preserves_other_sections_and_wakes_configured_source(tmp_path, monkeypatch):
    import studio.sources.public_settings as settings

    monkeypatch.setattr(settings, "data_dir", lambda: tmp_path)
    settings_path = tmp_path / "source-settings.json"
    settings_path.write_text(json.dumps({"unknown": {"kept": True}, "sports": {"enabled": False, "teams": []}}))
    urls = []
    source = OpenMeteoSource(fetch_json=lambda url: urls.append(url) or RECORDED)
    app = create_app(SceneStore(path=tmp_path / "scene.json"), sources=[source], scene_tick_seconds=0)

    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post("/source-settings/weather", json={"location": "30.2672,-97.7431", "place": "Austin, Texas"})
        assert response.status_code == 200
        assert response.json()["saved"] is True
        saved = json.loads(settings_path.read_text())
        assert saved["unknown"] == {"kept": True}
        assert saved["sports"] == {"enabled": False, "teams": []}
        assert saved["weather"] == {"location": "30.2672,-97.7431", "place": "Austin, Texas"}
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            snapshot = client.get("/sources").json()["sources"]["weather"]
            if snapshot["last_kind"] == "update":
                break
            time.sleep(0.01)
        assert snapshot["last_kind"] == "update"

    assert len(urls) == 1
    assert "latitude=30.2672&longitude=-97.7431" in urls[0]


def test_malformed_existing_source_settings_are_not_overwritten(tmp_path, monkeypatch):
    import studio.sources.public_settings as settings

    monkeypatch.setattr(settings, "data_dir", lambda: tmp_path)
    path = tmp_path / "source-settings.json"
    path.write_text("{broken")
    source = OpenMeteoSource(fetch_json=lambda _: RECORDED)
    app = create_app(SceneStore(path=tmp_path / "scene.json"), sources=[source], scene_tick_seconds=0)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post("/source-settings/weather", json={"location": "30,-97", "place": "Austin"})
    assert response.status_code == 409
    assert path.read_text() == "{broken"


def test_geocoder_is_bounded_and_foreign_origins_are_refused(tmp_path, monkeypatch):
    from studio import server

    calls = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def geturl(self):
            return "https://geocoding-api.open-meteo.com/v1/search"

        def read(self, size):
            calls.append(("read", size))
            return json.dumps({"results": [
                {"name": "Austin", "admin1": "Texas", "country": "United States", "latitude": 30.2672, "longitude": -97.7431},
                {"name": "Austin", "admin1": "Minnesota", "country": "United States", "latitude": 43.6666, "longitude": -92.9746},
            ]}).encode()

    def fake_urlopen(url, timeout):
        calls.append((url, timeout))
        return Response()

    monkeypatch.setattr(server.urllib.request, "urlopen", fake_urlopen)
    app = create_app(SceneStore(path=tmp_path / "scene.json"), sources=[], scene_tick_seconds=0)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        foreign = client.get("/source-settings/weather/search?q=Austin", headers={"Origin": "https://attacker.example"})
        assert foreign.status_code == 403
        assert calls == []
        response = client.get("/source-settings/weather/search?q=Austin")
    assert response.status_code == 200
    assert len(response.json()["matches"]) == 2
    assert response.json()["matches"][0]["place"] == "Austin, Texas, United States"
    url, timeout = calls[0]
    assert urlsplit(url).netloc == "geocoding-api.open-meteo.com"
    assert parse_qs(urlsplit(url).query)["count"] == ["5"]
    assert timeout == 5
    assert calls[1] == ("read", 65537)

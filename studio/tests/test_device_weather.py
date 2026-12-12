import json
import time

from fastapi.testclient import TestClient

from studio.server import create_app
from studio.sources.device_weather import DeviceWeatherSource
from studio.sources.weather import OpenMeteoSource
from studio.store import SceneStore
from studio.tests.test_weather_source import RECORDED


def _fix(city, region, latitude, longitude):
    return {"status": "located", "city": city, "region": region, "country": "US",
            "latitude": latitude, "longitude": longitude}


def test_device_weather_confirms_a_new_city_and_clears_on_revocation(tmp_path, monkeypatch):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    (tmp_path / "source-settings.json").write_text('{"weather":{"follow_device":true}}')
    austin = _fix("Austin", "TX", 30.2672, -97.7431)
    chicago = _fix("Chicago", "IL", 41.881, -87.623)
    readings = iter([austin, chicago, austin, chicago, chicago, {"status": "denied"}])
    prompts = []
    urls = []

    def locate(*, prompt):
        prompts.append(prompt)
        return next(readings)

    def forecast(url):
        urls.append(url)
        return RECORDED

    source = DeviceWeatherSource(locate=locate, fetch_weather=forecast, find_city=lambda *_: None)
    source.reload_settings(prompt=True)
    assert source.poll()["kind"] == "error"
    assert prompts == []
    source.set_demand(True)
    assert [source.poll()["payload"]["place"] for _ in range(5)] == ["Austin, TX"] * 4 + ["Chicago, IL"]
    assert "latitude=30.3&longitude=-97.7" in urls[0]
    assert len(urls) == 2
    assert prompts == [True, False, False, False, False]
    assert source.poll()["payload"] == {"message": "macOS location access is off"}
    source.set_demand(False)
    assert source.poll()["kind"] == "error"
    assert len(prompts) == 6


def test_automatic_widget_updates_without_an_editor_connection(tmp_path, monkeypatch):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    (tmp_path / "source-settings.json").write_text(json.dumps({"weather": {
        "follow_device": True, "place": "Saved Austin", "location": "30.3,-97.7",
    }}))
    scene = {"canvas": {"width": 1280, "height": 480}, "split": {"orientation": "vertical", "percent": 50},
             "regions": [{"widget": "weather", "settings": {"template": "Automatic"}},
                         {"widget": "weather", "settings": {"template": "Default"}}], "layout": "split"}
    (tmp_path / "slots.json").write_text(json.dumps({"active": 1, "slots": [scene]}))
    current = _fix("Cedar Park", "TX", 30.5, -97.8)
    ordinary = OpenMeteoSource(fetch_json=lambda _: RECORDED)
    automatic = DeviceWeatherSource(
        locate=lambda **_: current,
        fetch_weather=lambda _: RECORDED,
    )
    automatic.interval_seconds = 0.04
    app = create_app(SceneStore(tmp_path / "scene.json"), sources=[ordinary, automatic],
                     scene_tick_seconds=0.05)

    # No page or WebSocket is connected. The runtime must update the render.
    with TestClient(app, base_url="http://127.0.0.1") as client:
        def render_with(expected):
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                markup = client.get("/render").text
                if expected in markup and "Saved Austin" in markup:
                    return markup
                time.sleep(0.025)
            raise AssertionError(f"Runtime render never showed {expected}")

        markup = render_with("Cedar Park, TX")
        assert "/weather-templates/austin/skyline-" in markup
        current = _fix("Chicago", "IL", 41.9, -87.6)
        markup = render_with("Chicago, IL")
        assert "/weather-templates/chicago/skyline-" in markup
        current = {"status": "denied"}
        markup = render_with("macOS location access is off")
        assert "Cedar Park, TX" not in markup
        assert "Chicago, IL" not in markup

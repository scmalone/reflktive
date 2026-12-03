"""Console on/off toggles for the agent interrupt and the finished-work toast.

Owner request 2026-09-22: switch both off from the Studio UI, not only from
settings.json at startup. The switches apply live and persist to the
settings file so a restart keeps them.
"""
import json

import pytest
from fastapi.testclient import TestClient

from studio.display import DEFAULT_SETTINGS, InvalidOpError, load_settings, save_settings
from studio.events import Event
from studio.server import create_app
from studio.sources import SourceRegistry
from studio.store import SceneStore
from studio.tests.test_display import FakeClock, make_agent_controller


def test_both_alerts_default_on():
    assert DEFAULT_SETTINGS["interrupt_enabled"] is True
    assert DEFAULT_SETTINGS["toast_enabled"] is True


def test_interrupt_off_ignores_a_waiting_session(tmp_path):
    _, registry, controller = make_agent_controller(tmp_path, settings={"interrupt_enabled": False})
    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1000.0))
    controller.displayed_scene()
    assert controller.trace()["tier"] != "agent-waiting"
    assert controller.interrupt_state()["active"] is False


def test_turning_the_interrupt_back_on_restores_a_still_waiting_session(tmp_path):
    _, registry, controller = make_agent_controller(tmp_path, settings={"interrupt_enabled": False})
    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1000.0))
    controller.set_setting("interrupt_enabled", True)
    controller.displayed_scene()
    assert controller.trace()["tier"] == "agent-waiting"


def test_toast_off_hides_the_finished_work_toast(tmp_path):
    _, registry, controller = make_agent_controller(tmp_path, settings={"toast_enabled": False})
    registry.ingest(Event(source_id="agent:test:demo", kind="done", at=1000.0))
    assert controller.toast_active is False


@pytest.mark.parametrize("key, value", [
    ("interrupt_enabled", "no"), ("toast_enabled", 1), ("toast_seconds", True),
    ("toast_seconds", -1), ("bogus", True),
])
def test_set_setting_rejects_bad_keys_and_values(tmp_path, key, value):
    _, _, controller = make_agent_controller(tmp_path)
    with pytest.raises(InvalidOpError):
        controller.set_setting(key, value)


def test_save_settings_round_trips_and_keeps_other_keys(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"toast_seconds": 12}))
    settings = load_settings(path)
    settings["interrupt_enabled"] = False
    save_settings(path, settings)
    reloaded = load_settings(path)
    assert reloaded["interrupt_enabled"] is False
    assert reloaded["toast_seconds"] == 12
    assert reloaded["toast_enabled"] is True


def _app(tmp_path):
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    settings_path = tmp_path / "settings.json"
    app = create_app(
        store,
        render_hook=lambda: b"png",
        source_registry=SourceRegistry(clock=FakeClock(1000.0)),
        rules_path=None,
        settings_path=settings_path,
        scene_tick_seconds=0,
    )
    return TestClient(app, base_url="http://127.0.0.1"), settings_path


def test_display_payload_carries_the_alert_switches(tmp_path):
    client, _ = _app(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        alerts = ws.receive_json()["display"]["alerts"]
    assert alerts == {"interrupt_enabled": True, "toast_enabled": True,
             "status_alert_enabled": True, "status_toast_enabled": True,
             "scores_goal_toast_enabled": True, "scores_final_toast_enabled": True}


def test_set_display_setting_op_applies_live_and_persists(tmp_path):
    client, settings_path = _app(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "setDisplaySetting", "key": "toast_enabled", "value": False})
        msg = ws.receive_json()
    assert msg["display"]["alerts"]["toast_enabled"] is False
    assert json.loads(settings_path.read_text())["toast_enabled"] is False


def test_set_display_setting_op_rejects_bad_input_by_name(tmp_path):
    client, settings_path = _app(tmp_path)
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "setDisplaySetting", "key": "interrupt_enabled", "value": "off"})
        msg = ws.receive_json()
    assert msg["op"] == "setDisplaySetting" and "error" in msg
    assert not settings_path.exists()

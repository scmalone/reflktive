"""U23 timer runtime: pure actions, `advance`, notices and the store.

Every test injects the clock; nothing sleeps for a countdown. New names are
imported inside each test so each one fails on base for its own reason.
"""
from __future__ import annotations

import json
import time


class FakeClock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def cfg(**overrides) -> dict:
    from studio.timers import timer_config

    return timer_config(overrides)


# --- config -----------------------------------------------------------------


def test_timer_config_merges_settings_over_the_spec_defaults():
    from studio.timers import timer_config

    config = timer_config({"minutes": 10, "label": "Tea"})

    assert config == {
        "minutes": 10, "label": "Tea", "cycle": False, "breakMinutes": 5,
        "rounds": 4, "autoStart": True, "toast": True, "doneMinutes": 5,
    }


def test_phase_seconds_reads_focus_and_break_lengths():
    from studio.timers import phase_seconds

    config = cfg(minutes=25, breakMinutes=5)

    assert phase_seconds(config, "focus") == 1500
    assert phase_seconds(config, "break") == 300


# --- actions ----------------------------------------------------------------


def test_start_from_idle_runs_round_one_focus():
    from studio.timers import idle_state, start

    config = cfg(minutes=25)
    state = start(idle_state(config), config, 1000.0)

    assert state == {
        "status": "running", "phase": "focus", "round": 1,
        "ends_at": 2500.0, "config": config,
    }


def test_start_from_done_restarts_round_one():
    from studio.timers import start

    config = cfg(minutes=1)
    done = {"status": "done", "phase": "focus", "round": 1, "done_at": 900.0, "config": config}

    state = start(done, config, 1000.0)

    assert state["status"] == "running"
    assert state["round"] == 1
    assert state["ends_at"] == 1060.0


def test_start_from_paused_resumes_with_the_remaining_seconds():
    from studio.timers import start

    config = cfg(cycle=True)
    paused = {"status": "paused", "phase": "break", "round": 2, "remaining": 42.0, "config": config}

    state = start(paused, config, 1000.0)

    assert state == {
        "status": "running", "phase": "break", "round": 2,
        "ends_at": 1042.0, "config": config,
    }


def test_start_while_running_changes_nothing():
    from studio.timers import start

    config = cfg()
    running = {"status": "running", "phase": "focus", "round": 1, "ends_at": 2000.0, "config": config}

    assert start(running, config, 1000.0) == running


def test_pause_keeps_the_seconds_left():
    from studio.timers import pause

    config = cfg()
    running = {"status": "running", "phase": "focus", "round": 1, "ends_at": 1100.5, "config": config}

    assert pause(running, config, 1000.0) == {
        "status": "paused", "phase": "focus", "round": 1, "remaining": 100.5, "config": config,
    }


def test_pause_is_a_no_op_unless_running():
    from studio.timers import idle_state, pause

    config = cfg()
    paused = {"status": "paused", "phase": "focus", "round": 1, "remaining": 5.0, "config": config}
    done = {"status": "done", "phase": "focus", "round": 1, "done_at": 900.0, "config": config}

    assert pause(idle_state(config), config, 1000.0) == idle_state(config)
    assert pause(paused, config, 1000.0) == paused
    assert pause(done, config, 1000.0) == done


def test_reset_returns_every_status_to_idle():
    from studio.timers import idle_state, reset

    config = cfg()
    states = [
        {"status": "running", "phase": "focus", "round": 1, "ends_at": 2000.0, "config": config},
        {"status": "paused", "phase": "break", "round": 2, "remaining": 5.0, "config": config},
        {"status": "done", "phase": "focus", "round": 1, "done_at": 900.0, "config": config},
        idle_state(config),
    ]

    for state in states:
        assert reset(state, config, 1000.0) == idle_state(config)


# --- advance ----------------------------------------------------------------


def test_plain_timer_completes_to_done_at_its_end_time():
    from studio.timers import advance

    config = cfg(minutes=1, label="Tea")
    running = {"status": "running", "phase": "focus", "round": 1, "ends_at": 1060.0, "config": config}

    before, early = advance(running, config, 1059.9)
    state, notices = advance(running, config, 1061.0)

    assert before == running and early == []
    assert state == {"status": "done", "phase": "focus", "round": 1, "done_at": 1060.0, "config": config}
    assert notices == [("Timer done · Tea", 1060.0)]


def test_done_notice_without_a_label():
    from studio.timers import advance

    config = cfg(minutes=1, label="  ")
    running = {"status": "running", "phase": "focus", "round": 1, "ends_at": 1060.0, "config": config}

    _, notices = advance(running, config, 1060.0)

    assert notices == [("Timer done", 1060.0)]


def test_done_card_holds_for_done_minutes_then_goes_idle():
    from studio.timers import advance, idle_state

    config = cfg(doneMinutes=5)
    done = {"status": "done", "phase": "focus", "round": 1, "done_at": 1000.0, "config": config}

    held, _ = advance(done, config, 1299.0)
    expired, notices = advance(done, config, 1300.0)

    assert held == done
    assert expired == idle_state(config)
    assert notices == []


def test_done_minutes_zero_goes_straight_to_idle_but_still_notices():
    from studio.timers import advance, idle_state

    config = cfg(minutes=1, doneMinutes=0)
    running = {"status": "running", "phase": "focus", "round": 1, "ends_at": 1060.0, "config": config}

    state, notices = advance(running, config, 1060.0)

    assert state == idle_state(config)
    assert notices == [("Timer done", 1060.0)]


def test_a_changed_config_resets_to_idle_without_a_notice():
    from studio.timers import advance, idle_state

    old = cfg(minutes=25)
    new = cfg(minutes=10)
    running = {"status": "running", "phase": "focus", "round": 1, "ends_at": 5000.0, "config": old}

    state, notices = advance(running, new, 1000.0)

    assert state == idle_state(new)
    assert notices == []


def test_cycle_focus_ends_into_a_running_break_with_auto_start():
    from studio.timers import advance

    config = cfg(cycle=True, minutes=25, breakMinutes=5, rounds=4)
    running = {"status": "running", "phase": "focus", "round": 1, "ends_at": 1000.0, "config": config}

    state, notices = advance(running, config, 1010.0)

    assert state == {"status": "running", "phase": "break", "round": 1, "ends_at": 1300.0, "config": config}
    assert notices == [("Break · 5 min", 1000.0)]


def test_cycle_break_ends_into_the_next_focus_round():
    from studio.timers import advance

    config = cfg(cycle=True, minutes=25, breakMinutes=5, rounds=4)
    running = {"status": "running", "phase": "break", "round": 1, "ends_at": 1000.0, "config": config}

    state, notices = advance(running, config, 1000.0)

    assert state == {"status": "running", "phase": "focus", "round": 2, "ends_at": 2500.0, "config": config}
    assert notices == [("Focus · round 2 of 4", 1000.0)]


def test_cycle_without_auto_start_waits_paused_with_the_full_phase():
    from studio.timers import advance

    config = cfg(cycle=True, breakMinutes=0.1, autoStart=False)
    running = {"status": "running", "phase": "focus", "round": 1, "ends_at": 1000.0, "config": config}

    state, notices = advance(running, config, 5000.0)

    assert state == {"status": "paused", "phase": "break", "round": 1, "remaining": 6.0, "config": config}
    assert notices == [("Break · 0:06", 1000.0)]


def test_cycle_last_round_focus_ends_done():
    from studio.timers import advance

    config = cfg(cycle=True, rounds=2)
    running = {"status": "running", "phase": "focus", "round": 2, "ends_at": 1000.0, "config": config}

    state, notices = advance(running, config, 1000.0)

    assert state == {"status": "done", "phase": "focus", "round": 2, "done_at": 1000.0, "config": config}
    assert notices == [("Timer done", 1000.0)]


def test_fractional_rounds_behave_as_their_integer_part():
    from studio.timers import advance

    config = cfg(cycle=True, rounds=2.5)
    running = {"status": "running", "phase": "focus", "round": 2, "ends_at": 1000.0, "config": config}

    state, _ = advance(running, config, 1000.0)

    assert state["status"] == "done"


def test_catch_up_crosses_several_phases_in_one_call():
    from studio.timers import advance

    # 1-minute focus, 1-minute break, 2 rounds: focus1 ends 1060, break1
    # ends 1120, focus2 ends 1180 (done), done card expires at 1180 + 60.
    config = cfg(cycle=True, minutes=1, breakMinutes=1, rounds=2, doneMinutes=1, label="Deep")
    running = {"status": "running", "phase": "focus", "round": 1, "ends_at": 1060.0, "config": config}

    mid, mid_notices = advance(running, config, 1170.0)
    late, late_notices = advance(running, config, 1200.0)

    assert mid == {"status": "running", "phase": "focus", "round": 2, "ends_at": 1180.0, "config": config}
    assert mid_notices == [("Break · 1 min", 1060.0), ("Focus · round 2 of 2", 1120.0)]
    assert late == {"status": "done", "phase": "focus", "round": 2, "done_at": 1180.0, "config": config}
    assert late_notices[-1] == ("Timer done · Deep", 1180.0)


def test_toast_off_silences_every_notice():
    from studio.timers import advance

    config = cfg(cycle=True, minutes=1, breakMinutes=1, rounds=2, toast=False)
    running = {"status": "running", "phase": "focus", "round": 1, "ends_at": 1060.0, "config": config}

    state, notices = advance(running, config, 5000.0)

    assert state["status"] == "idle"
    assert notices == []


# --- store ------------------------------------------------------------------


def test_store_notice_is_the_latest_and_drops_stale_ones():
    from studio.timers import TimerStore

    clock = FakeClock(1000.0)
    store = TimerStore(None, clock)
    config = cfg(minutes=1, label="Tea")
    store.control("1:0", "start", config)

    clock.now = 1061.0
    store.sync({"1:0": config})

    assert store.notice(1061.0, 30) == "Timer done · Tea"
    assert store.notice(1089.9, 30) == "Timer done · Tea"
    assert store.notice(1090.0, 30) is None


def test_store_catch_up_after_long_downtime_flashes_nothing_stale():
    from studio.timers import TimerStore

    clock = FakeClock(1000.0)
    store = TimerStore(None, clock)
    config = cfg(minutes=1)
    store.control("1:0", "start", config)

    clock.now = 9000.0
    store.sync({"1:0": config})

    assert store.notice(9000.0, 30) is None


def test_store_control_rejects_an_unknown_action():
    import pytest
    from studio.timers import TimerStore

    store = TimerStore(None, FakeClock())

    with pytest.raises(ValueError, match="unknown timer action"):
        store.control("1:0", "explode", cfg())


def test_store_view_is_idle_for_an_unknown_key():
    from studio.timers import TimerStore

    store = TimerStore(None, FakeClock())

    view = store.view("1:0", cfg(minutes=25))

    assert view["status"] == "idle"
    assert view["phase"] == "focus"
    assert view["round"] == 1
    assert view["seconds_left"] == 1500
    assert view["total"] == 1500


def test_store_view_reports_running_seconds_left_and_end_time():
    from studio.timers import TimerStore

    clock = FakeClock(1000.0)
    store = TimerStore(None, clock)
    config = cfg(minutes=25)
    store.control("2:1", "start", config)
    clock.now = 1100.0

    view = store.view("2:1", config)

    assert view["status"] == "running"
    assert view["seconds_left"] == 1400.0
    assert view["total"] == 1500
    assert view["ends_at"] == 2500.0


def test_store_view_with_a_changed_config_reads_idle():
    from studio.timers import TimerStore

    store = TimerStore(None, FakeClock())
    store.control("1:0", "start", cfg(minutes=25))

    view = store.view("1:0", cfg(minutes=10))

    assert view["status"] == "idle"
    assert view["seconds_left"] == 600


def test_sync_deletes_keys_that_no_longer_hold_a_timer():
    from studio.timers import TimerStore

    store = TimerStore(None, FakeClock())
    store.control("1:0", "start", cfg())
    store.control("1:1", "start", cfg())

    store.sync({"1:1": cfg()})

    assert store.view("1:0", cfg())["status"] == "idle"
    assert store.view("1:1", cfg())["status"] == "running"
    assert store.keys() == ["1:1"]


def test_save_and_load_round_trip(tmp_path):
    from studio.timers import TimerStore

    path = tmp_path / "timers.json"
    clock = FakeClock(1000.0)
    config = cfg(minutes=25, label="Deep work")
    store = TimerStore(path, clock)
    store.control("1:0", "start", config)

    data = json.loads(path.read_text())
    reloaded = TimerStore(path, clock)
    reloaded.load()

    assert data["version"] == 1
    assert data["timers"]["1:0"]["status"] == "running"
    assert reloaded.view("1:0", config)["status"] == "running"
    assert reloaded.view("1:0", config)["ends_at"] == 2500.0


def test_save_is_atomic_and_leaves_no_temp_file(tmp_path, monkeypatch):
    from pathlib import Path

    from studio.timers import TimerStore

    path = tmp_path / "timers.json"
    replaced = []
    real_replace = Path.replace

    def spy(self, target):
        replaced.append((self.name, Path(target).name))
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", spy)
    TimerStore(path, FakeClock()).control("1:0", "start", cfg())

    assert replaced == [("timers.json.tmp", "timers.json")]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["timers.json"]


def test_load_of_a_missing_file_is_empty(tmp_path):
    from studio.timers import TimerStore

    store = TimerStore(tmp_path / "timers.json", FakeClock())
    store.load()

    assert store.keys() == []


def test_load_of_a_corrupt_file_is_empty_with_one_warning(tmp_path, caplog):
    from studio.timers import TimerStore

    path = tmp_path / "timers.json"
    path.write_text("{not json")
    store = TimerStore(path, FakeClock())

    with caplog.at_level("WARNING"):
        store.load()

    assert store.keys() == []
    assert len([r for r in caplog.records if "timers.json" in r.getMessage()]) == 1


def test_load_drops_only_the_invalid_entries(tmp_path, caplog):
    from studio.timers import TimerStore

    path = tmp_path / "timers.json"
    config = cfg()
    path.write_text(json.dumps({"version": 1, "timers": {
        "1:0": {"status": "running", "phase": "focus", "round": 1, "ends_at": 2000.0, "config": config},
        "1:1": {"status": "running", "phase": "focus", "round": 1, "config": config},
        "2:0": {"status": "sleeping", "phase": "focus", "round": 1, "config": config},
        "bad": "not a dict",
    }}))
    store = TimerStore(path, FakeClock())

    with caplog.at_level("WARNING"):
        store.load()

    assert store.keys() == ["1:0"]
    assert len([r for r in caplog.records if "dropping timer" in r.getMessage()]) == 3


def test_sync_saves_only_when_something_changed(tmp_path):
    from studio.timers import TimerStore

    path = tmp_path / "timers.json"
    clock = FakeClock(1000.0)
    config = cfg(minutes=1)
    store = TimerStore(path, clock)
    store.control("1:0", "start", config)
    stamp = path.stat().st_mtime_ns

    store.sync({"1:0": config})
    unchanged = path.stat().st_mtime_ns
    clock.now = 1061.0
    store.sync({"1:0": config})

    assert unchanged == stamp
    assert json.loads(path.read_text())["timers"]["1:0"]["status"] == "done"


# --- server -----------------------------------------------------------------


def make_timer_app(tmp_path, regions, *, layout=None, clock=None, timers_path=None, tick=1.0, editor_frame_hook=None):
    from studio.server import create_app
    from studio.sources import SourceRegistry
    from studio.store import SceneStore

    scene_path = tmp_path / "scene.json"
    scene_path.write_text(json.dumps({
        "layout": layout or ("full" if len(regions) == 1 else "split"),
        "regions": regions,
    }))
    store = SceneStore(path=scene_path, schedule=lambda delay, fn: None)
    registry = SourceRegistry(clock=clock or FakeClock())
    return create_app(
        store,
        render_hook=lambda: b"fake-png",
        source_registry=registry,
        scene_tick_seconds=tick,
        timers_path=timers_path,
        editor_frame_hook=editor_frame_hook,
        sources=[],
    )


def timer_region(**settings) -> dict:
    return {"widget": "timer", "settings": settings}


def test_timerControl_start_pause_reset_through_the_websocket(tmp_path):
    from fastapi.testclient import TestClient

    clock = FakeClock(1000.0)
    app = make_timer_app(tmp_path, [timer_region(label="Deep work")], clock=clock)
    client = TestClient(app, base_url="http://127.0.0.1")

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
        assert initial["timers"] == {"0": {"status": "idle", "phase": "focus", "round": 1, "seconds_left": 1500}}
        ws.send_json({"type": "timerControl", "region": 0, "action": "start"})
        started = ws.receive_json()
        clock.now = 1100.0
        ws.send_json({"type": "timerControl", "region": 0, "action": "pause"})
        paused = ws.receive_json()
        ws.send_json({"type": "timerControl", "region": 0, "action": "reset"})
        reset = ws.receive_json()

    assert "error" not in started
    assert started["timers"]["0"]["status"] == "running"
    assert started["dirty"] is False
    assert paused["timers"]["0"] == {"status": "paused", "phase": "focus", "round": 1, "seconds_left": 1400}
    assert reset["timers"]["0"]["status"] == "idle"
    assert reset["dirty"] is False


def test_selected_preview_updates_timer_and_weather_without_a_scene_edit(tmp_path):
    import base64
    import pytest
    from fastapi.testclient import TestClient
    from studio.events import Event

    clock = FakeClock(1000.0)
    app = make_timer_app(
        tmp_path, [timer_region(), {"widget": "weather"}], clock=clock, tick=0.02,
        editor_frame_hook=lambda markup, width, height: markup.encode(),
    )
    app.state.sources.ingest(Event("weather", "update", clock(), {"temperature": 71}))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            initial = ws.receive_json()
            revision = initial["compositionRevision"]
            initial_markup = base64.b64decode(initial["editor_preview_b64"])
            assert b'data-status="idle"' in initial_markup
            assert b'class="temp">71' in initial_markup
            ws.send_json({"type": "timerControl", "region": 0, "action": "start"})
            for _ in range(24):
                update = ws.receive_json()
                if update.get("editor_preview_b64"):
                    markup = base64.b64decode(update["editor_preview_b64"])
                    if b'data-status="running"' in markup:
                        break
            else:
                pytest.fail("The Studio preview stayed idle after starting the timer")
            clock.now += 2.0
            for _ in range(24):
                update = ws.receive_json()
                if update.get("editor_preview_b64") and base64.b64decode(update["editor_preview_b64"]) != markup:
                    assert update["editor_preview_revision"] == revision
                    break
            else:
                pytest.fail("The Studio preview did not count down without a scene edit")
            app.state.sources.ingest(Event("weather", "update", clock(), {"temperature": 76}))
            for _ in range(24):
                update = ws.receive_json()
                if b'class="temp">76' in base64.b64decode(update.get("editor_preview_b64") or ""):
                    assert update["editor_preview_revision"] == revision
                    break
            else:
                pytest.fail("The Studio preview did not pick up the new weather reading")


def test_timerControl_leaves_the_scene_file_and_draft_untouched(tmp_path):
    from fastapi.testclient import TestClient

    app = make_timer_app(tmp_path, [timer_region()])
    client = TestClient(app, base_url="http://127.0.0.1")
    before = (tmp_path / "scene.json").read_text()

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "timerControl", "region": 0, "action": "start"})
        msg = ws.receive_json()

    assert msg["dirty"] is False
    assert (tmp_path / "scene.json").read_text() == before


def test_timerControl_refuses_a_region_that_is_not_a_timer(tmp_path):
    from fastapi.testclient import TestClient

    app = make_timer_app(tmp_path, [timer_region(), {"widget": "clock"}])
    client = TestClient(app, base_url="http://127.0.0.1")

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "timerControl", "region": 1, "action": "start"})
        msg = ws.receive_json()

    assert msg["op"] == "timerControl"
    assert "not a timer" in msg["error"]


def test_timerControl_refuses_an_unknown_action(tmp_path):
    from fastapi.testclient import TestClient

    app = make_timer_app(tmp_path, [timer_region()])
    client = TestClient(app, base_url="http://127.0.0.1")

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "timerControl", "region": 0, "action": "explode"})
        msg = ws.receive_json()

    assert msg["op"] == "timerControl"
    assert "unknown timer action" in msg["error"]


def test_timerControl_refuses_a_region_outside_the_layout(tmp_path):
    from fastapi.testclient import TestClient

    app = make_timer_app(tmp_path, [timer_region()])
    client = TestClient(app, base_url="http://127.0.0.1")

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "timerControl", "region": 1, "action": "start"})
        msg = ws.receive_json()

    assert msg["op"] == "timerControl"
    assert "not a timer" in msg["error"]


def test_render_shows_the_running_timer_and_why_names_it(tmp_path):
    from fastapi.testclient import TestClient

    clock = FakeClock(1000.0)
    app = make_timer_app(tmp_path, [timer_region(minutes=25)], clock=clock)
    client = TestClient(app, base_url="http://127.0.0.1")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "timerControl", "region": 0, "action": "start"})
        ws.receive_json()
    clock.now = 1100.0

    html = client.get("/render").text
    why = client.get("/why").json()

    assert 'data-status="running"' in html
    assert '<div class="timer-digits">23:20</div>' in html
    assert why["regions"][0]["timer"] == {
        "status": "running", "phase": "focus", "round": 1, "seconds_left": 1400,
    }


def test_why_has_no_timer_field_for_other_kinds(tmp_path):
    from fastapi.testclient import TestClient

    app = make_timer_app(tmp_path, [timer_region(), {"widget": "clock"}])
    why = TestClient(app, base_url="http://127.0.0.1").get("/why").json()

    assert "timer" in why["regions"][0]
    assert "timer" not in why["regions"][1]


def test_completion_shows_the_done_card_and_the_timer_toast(tmp_path):
    from fastapi.testclient import TestClient

    clock = FakeClock(1000.0)
    app = make_timer_app(tmp_path, [timer_region(minutes=0.1, label="Tea")], clock=clock)
    client = TestClient(app, base_url="http://127.0.0.1")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "timerControl", "region": 0, "action": "start"})
        ws.receive_json()
    clock.now = 1007.0

    html = client.get("/render").text

    assert 'data-status="done"' in html
    assert '<div class="work-toast">Timer done · Tea</div>' in html


def test_timer_toast_ignores_the_agent_toast_switch(tmp_path):
    from fastapi.testclient import TestClient

    clock = FakeClock(1000.0)
    app = make_timer_app(tmp_path, [timer_region(minutes=0.1, label="Tea")], clock=clock)
    app.state.display.set_setting("toast_enabled", False)
    client = TestClient(app, base_url="http://127.0.0.1")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "timerControl", "region": 0, "action": "start"})
        ws.receive_json()
    clock.now = 1007.0

    assert "Timer done · Tea" in client.get("/render").text


def test_the_scene_tick_completes_a_timer_with_no_render_request(tmp_path):
    from fastapi.testclient import TestClient

    clock = FakeClock(1000.0)
    app = make_timer_app(tmp_path, [timer_region(minutes=0.1, label="Tea")], clock=clock, tick=0.05)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            ws.receive_json()
            ws.send_json({"type": "timerControl", "region": 0, "action": "start"})
            ws.receive_json()
        clock.now = 1007.0
        deadline = time.monotonic() + 3.0
        while app.state.timers.notice(1007.0, 30) is None and time.monotonic() < deadline:
            time.sleep(0.02)

        assert app.state.timers.notice(1007.0, 30) == "Timer done · Tea"


def test_a_timer_keeps_counting_while_its_layout_is_off_the_glass(tmp_path):
    from fastapi.testclient import TestClient

    clock = FakeClock(1000.0)
    app = make_timer_app(tmp_path, [timer_region(minutes=0.1, label="Tea")], clock=clock)
    client = TestClient(app, base_url="http://127.0.0.1")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "timerControl", "region": 0, "action": "start"})
        ws.receive_json()
        ws.send_json({"type": "showSlot", "slot": 2})
        ws.receive_json()
    clock.now = 1007.0

    html = client.get("/render").text

    assert "timer-fill" not in html
    assert '<div class="work-toast">Timer done · Tea</div>' in html


def test_removing_the_timer_forgets_its_state(tmp_path):
    from fastapi.testclient import TestClient

    app = make_timer_app(tmp_path, [timer_region()])
    client = TestClient(app, base_url="http://127.0.0.1")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "timerControl", "region": 0, "action": "start"})
        ws.receive_json()
        ws.send_json({"type": "setWidget", "region": 0, "widget": "clock"})
        ws.receive_json()
        # S01-state: a draft removal does not forget the live timer; Save does.
        client.get("/why")
        assert "0:0" not in app.state.timers._states and "1:0" in app.state.timers._states
        ws.send_json({"type": "saveScene"})
        ws.receive_json()
        client.get("/why")
        assert app.state.timers._states == {}
        ws.send_json({"type": "setWidget", "region": 0, "widget": "timer"})
        ws.receive_json()
        ws.send_json({"type": "saveScene"})
        ws.receive_json()
        assert client.get("/why").json()["regions"][0]["timer"]["status"] == "idle"


def test_timers_persist_across_a_restart(tmp_path):
    from fastapi.testclient import TestClient

    clock = FakeClock(1000.0)
    path = tmp_path / "timers.json"
    app = make_timer_app(tmp_path, [timer_region(minutes=25)], clock=clock, timers_path=path)
    with TestClient(app, base_url="http://127.0.0.1").websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "timerControl", "region": 0, "action": "start"})
        ws.receive_json()

    clock.now = 1100.0
    restarted = make_timer_app(tmp_path, [timer_region(minutes=25)], clock=clock, timers_path=path)
    html = TestClient(restarted, base_url="http://127.0.0.1").get("/render").text

    assert path.exists()
    assert 'data-status="running"' in html
    assert '<div class="timer-digits">23:20</div>' in html


# --- S01-state: timers read saved scenes only --------------------------------


def two_slot_timer_app(tmp_path, clock=None, **kwargs):
    from studio.server import create_app
    from studio.sources import SourceRegistry
    from studio.store import SceneStore

    saved = {"layout": "full", "regions": [timer_region(label="Saved", minutes=25)]}
    other = {"layout": "full", "regions": [timer_region(label="Other", minutes=10)]}
    plain = {"layout": "full", "regions": [{"widget": "clock", "settings": {}}]}
    (tmp_path / "slots.json").write_text(
        json.dumps({"active": 1, "slots": [saved, other, plain, None]})
    )
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    app = create_app(
        store,
        render_hook=lambda: b"fake-png",
        source_registry=SourceRegistry(clock=clock or FakeClock()),
        scene_tick_seconds=1.0,
        timers_path=kwargs.get("timers_path"),
    )
    return app, store


def test_draft_timer_setting_edit_does_not_reset_or_mutate_a_live_timer(tmp_path):
    from fastapi.testclient import TestClient

    clock = FakeClock(1000.0)
    app, store = two_slot_timer_app(tmp_path, clock)
    client = TestClient(app, base_url="http://127.0.0.1")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "timerControl", "region": 0, "action": "start"})
        assert ws.receive_json()["timers"]["0"]["status"] == "running"
        clock.now = 1060.0
        ws.send_json({"type": "setWidgetSetting", "region": 0, "key": "minutes", "value": 5})
        edited = ws.receive_json()
        assert edited["dirty"] is True
        # The live timer still counts the saved 25 minute run, not the draft.
        assert edited["timers"]["0"]["status"] == "running"
        assert edited["timers"]["0"]["seconds_left"] == 1440
        assert app.state.timers._states["1:0"]["status"] == "running"


def test_draft_removed_timer_keeps_the_live_timer_running(tmp_path):
    from fastapi.testclient import TestClient

    clock = FakeClock(1000.0)
    app, store = two_slot_timer_app(tmp_path, clock)
    client = TestClient(app, base_url="http://127.0.0.1")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "timerControl", "region": 0, "action": "start"})
        ws.receive_json()
        ws.send_json({"type": "removeWidget", "region": 0})
        removed = ws.receive_json()
        assert removed["dirty"] is True
        assert removed["timers"]["0"]["status"] == "running"
        assert "1:0" in app.state.timers._states


def test_unsaved_new_timer_is_not_controllable_until_saved(tmp_path):
    from fastapi.testclient import TestClient

    app, store = two_slot_timer_app(tmp_path)
    client = TestClient(app, base_url="http://127.0.0.1")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "selectSceneSlot", "slot": 3})
        ws.receive_json()
        ws.send_json({"type": "setWidget", "region": 0, "widget": "timer"})
        draft = ws.receive_json()
        assert draft["dirty"] is True
        ws.send_json({"type": "timerControl", "region": 0, "action": "start"})
        rejected = ws.receive_json()
        assert rejected["op"] == "timerControl"
        assert "not a timer" in rejected["error"]
        assert "3:0" not in app.state.timers._states
        ws.send_json({"type": "saveScene"})
        ws.receive_json()
        ws.send_json({"type": "timerControl", "region": 0, "action": "start"})
        started = ws.receive_json()
        assert "error" not in started
        assert "3:0" in app.state.timers._states


def test_timer_control_targets_the_selected_slots_saved_timer(tmp_path):
    from fastapi.testclient import TestClient

    app, store = two_slot_timer_app(tmp_path)
    client = TestClient(app, base_url="http://127.0.0.1")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        initial = ws.receive_json()
        assert initial["timers"]["0"]["seconds_left"] == 1500
        ws.send_json({"type": "selectSceneSlot", "slot": 2})
        selected = ws.receive_json()
        assert selected["timers"]["0"]["seconds_left"] == 600
        ws.send_json({"type": "timerControl", "region": 0, "action": "start"})
        started = ws.receive_json()
        assert started["timers"]["0"]["status"] == "running"
        assert app.state.timers._states["2:0"]["status"] == "running"
        assert app.state.timers._states.get("1:0", {}).get("status", "idle") == "idle"


def test_saved_timer_change_resets_only_after_save(tmp_path):
    from fastapi.testclient import TestClient

    clock = FakeClock(1000.0)
    app, store = two_slot_timer_app(tmp_path, clock)
    client = TestClient(app, base_url="http://127.0.0.1")
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "timerControl", "region": 0, "action": "start"})
        ws.receive_json()
        ws.send_json({"type": "setWidgetSetting", "region": 0, "key": "minutes", "value": 5})
        ws.receive_json()
        assert client.get("/why").json()["regions"][0]["timer"]["status"] == "running"
        ws.send_json({"type": "saveScene"})
        ws.receive_json()
        # Saving changed the saved config, so the timer now reads as reset.
        assert client.get("/why").json()["regions"][0]["timer"]["status"] == "idle"

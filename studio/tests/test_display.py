"""U8 display controller: rules-file parsing and the display decision ladder.

The U13 section covers the Studio settings home (`load_settings`), the
agent-waiting interrupt tier (event log, claim/release, dismissal), and the
work-returned toast window.
"""
import json
import logging
from datetime import datetime

import pytest

from studio.display import DAY_NAMES, DEFAULT_SETTINGS, DisplayController, load_rules, load_settings
from studio.events import Event
from studio.ops import InvalidOpError
from studio.scene import Scene
from studio.sources import SourceRegistry
from studio.store import SceneStore


class FakeClock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def scene_with_label(label: str) -> Scene:
    return Scene.from_dict(
        {
            "layout": "full",
            "regions": [{"widget": "clock", "settings": {"label": label}}],
        }
    )


def make_store(tmp_path, active: int = 1) -> SceneStore:
    """A store whose four slots hold distinguishable clock-label scenes."""
    labels = ("Slot One", "Slot Two", "Slot Three", "Slot Four")
    slots = {
        "active": active,
        "slots": [scene_with_label(label).to_dict() for label in labels],
    }
    (tmp_path / "slots.json").write_text(json.dumps(slots))
    return SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)


def make_registry(source_id: str = "agent:test", *, clock: FakeClock | None = None):
    """A registry whose one source is currently `active` at the fake now."""
    clock = clock or FakeClock()
    registry = SourceRegistry(clock=clock)
    registry.register(source_id, stale_after=300.0)
    registry.ingest(Event(source_id=source_id, kind="update", at=clock.now))
    return registry


def make_controller(store, rules, registry) -> DisplayController:
    return DisplayController(store, rules, registry.clock, snapshots=registry.snapshots)


def displayed_label(controller: DisplayController) -> str:
    return controller.displayed_scene().regions[0].settings["label"]


# --- rules file parsing ---


def test_load_rules_parses_valid_rules(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text(
        json.dumps(
            {
                "rules": [
                    {"if": {"source": "agent:test", "state": "idle"}, "show": 2},
                    {"if": {"source": "weather", "state": "error"}, "show": 3},
                ]
            }
        )
    )

    rules, warnings = load_rules(path)

    assert rules == [
        {"if": {"source": "agent:test", "state": "idle"}, "show": 2},
        {"if": {"source": "weather", "state": "error"}, "show": 3},
    ]
    assert warnings == []


def test_load_rules_missing_file_is_zero_rules(tmp_path):
    assert load_rules(tmp_path / "absent.json") == ([], [])
    assert load_rules(None) == ([], [])


def test_load_rules_skips_each_malformed_variant_with_a_warning(tmp_path):
    path = tmp_path / "rules.json"
    good = {"if": {"source": "agent:test", "state": "idle"}, "show": 2}
    path.write_text(
        json.dumps(
            {
                "rules": [
                    "not a dict",
                    {"if": {"source": "s", "state": "active"}, "show": 2, "note": "extra key"},
                    {"if": {"source": "s", "state": "sleeping"}, "show": 2},
                    {"if": {"source": "s", "state": "active"}, "show": 5},
                    {"if": {"state": "active"}, "show": 2},
                    {"if": "active", "show": 2},
                    {"if": {"source": "s", "state": "active"}, "show": "2"},
                    good,
                ]
            }
        )
    )

    rules, warnings = load_rules(path)

    assert rules == [good]
    assert len(warnings) == 7
    for index in (0, 1, 2, 3, 4, 5, 6):
        assert any(w.startswith(f"rule {index}:") for w in warnings), warnings


def test_load_rules_unreadable_or_misshapen_file_is_zero_rules_with_a_warning(tmp_path):
    bad_json = tmp_path / "broken.json"
    bad_json.write_text("{not json")
    assert load_rules(bad_json) == ([], ["rules file ignored: not valid JSON"])

    not_a_dict = tmp_path / "list.json"
    not_a_dict.write_text(json.dumps(["rules"]))
    assert load_rules(not_a_dict) == ([], ['rules file ignored: expected {"rules": [...]}'])

    rules_key_not_a_list = tmp_path / "scalar.json"
    rules_key_not_a_list.write_text(json.dumps({"rules": "nope"}))
    assert load_rules(rules_key_not_a_list) == (
        [],
        ['rules file ignored: expected {"rules": [...]}'],
    )


# --- decision ladder ---


def test_matching_rule_displays_the_rule_slot_scene_without_touching_the_editor(tmp_path):
    store = make_store(tmp_path)
    registry = make_registry()
    controller = make_controller(
        store, [{"if": {"source": "agent:test", "state": "active"}, "show": 2}], registry
    )

    assert displayed_label(controller) == "Slot Two"
    assert store.scene is store.slots_scene(store.active_slot)
    assert store.scene.regions[0].settings["label"] == "Slot One"


def test_first_matching_rule_wins_in_list_order(tmp_path):
    store = make_store(tmp_path)
    registry = make_registry()
    controller = make_controller(
        store,
        [
            {"if": {"source": "agent:test", "state": "active"}, "show": 3},
            {"if": {"source": "agent:test", "state": "active"}, "show": 2},
        ],
        registry,
    )

    assert displayed_label(controller) == "Slot Three"
    assert controller.trace()["rule"] == 0
    assert controller.trace()["slot"] == 3


def test_no_matching_rule_falls_to_the_active_slot(tmp_path):
    store = make_store(tmp_path, active=2)
    registry = make_registry()
    controller = make_controller(
        store, [{"if": {"source": "agent:test", "state": "idle"}, "show": 1}], registry
    )

    scene = controller.displayed_scene()

    assert scene is store.scene
    assert controller.trace()["tier"] == "active-slot"


def test_rule_without_a_live_snapshot_does_not_match(tmp_path):
    store = make_store(tmp_path)
    registry = make_registry()
    rule = {"if": {"source": "agent:test", "state": "active"}, "show": 2}

    # No snapshot lookup injected at all: nothing can match.
    bare = DisplayController(store, [rule], FakeClock())
    assert bare.displayed_scene() is store.scene

    # A live registry that has never heard of the rule's source: no match.
    controller = make_controller(
        store, [{"if": {"source": "ghost", "state": "active"}, "show": 2}], registry
    )
    assert controller.displayed_scene() is store.scene
    assert controller.trace()["evaluated"] == [{"rule": 0, "matched": False}]


def test_displayed_scene_reverts_when_the_source_leaves_the_rule_state(tmp_path):
    store = make_store(tmp_path)
    clock = FakeClock(1000.0)
    registry = make_registry(clock=clock)
    controller = make_controller(
        store, [{"if": {"source": "agent:test", "state": "active"}, "show": 2}], registry
    )

    assert displayed_label(controller) == "Slot Two"

    clock.now = 1400.0  # past stale_after=300: the source is now stale
    assert registry.snapshot("agent:test").expired  # U21: expired, no longer "stale"
    assert controller.displayed_scene() is store.scene
    assert controller.trace()["tier"] == "active-slot"

    clock.now = 1000.0  # fresh again: the rule applies once more
    assert displayed_label(controller) == "Slot Two"


# Scope: the selected slot is NOT the displayed one (the rule shows slot 2, the
# editor works on slot 1), so Save changes nothing on the glass. Saving the slot
# that is on display reaches Live through the normal render; see
# test_server.py::test_save_on_display_* and
# test_save_of_the_displayed_active_slot_reaches_live_and_the_sender.
def test_a_dirty_draft_does_not_hold_the_rule_slot_and_saving_changes_nothing_on_glass(tmp_path):
    store = make_store(tmp_path)
    registry = make_registry()
    controller = make_controller(
        store, [{"if": {"source": "agent:test", "state": "active"}, "show": 2}], registry
    )
    assert displayed_label(controller) == "Slot Two"

    store.apply({"type": "dropWidget", "widget": "weather", "target": "center"})
    assert store.dirty
    scene = controller.displayed_scene()
    assert scene is not store.scene  # S01-preview: the draft never reaches the ladder
    assert displayed_label(controller) == "Slot Two"
    assert controller.trace()["tier"] == "rule-match"
    assert controller.trace()["evaluated"] != []

    store.save_now()
    assert not store.dirty
    assert displayed_label(controller) == "Slot Two"


def test_zero_rules_display_is_exactly_the_store_scene(tmp_path):
    store = make_store(tmp_path)
    controller = make_controller(store, [], make_registry())

    assert controller.displayed_scene() is store.scene


# --- trace ---


def test_trace_shape_after_a_rule_match(tmp_path):
    store = make_store(tmp_path)
    registry = make_registry()
    controller = make_controller(
        store,
        [
            {"if": {"source": "agent:test", "state": "idle"}, "show": 4},
            {"if": {"source": "agent:test", "state": "active"}, "show": 2},
        ],
        registry,
    )

    controller.displayed_scene()

    assert controller.trace() == {
        "tier": "rule-match",
        "rule": 1,
        "slot": 2,
        "reason": "agent:test is active; showing slot 2",
        "evaluated": [
            {"rule": 0, "matched": False},
            {"rule": 1, "matched": True},
        ],
    }


def test_trace_shape_after_the_active_slot_decision_with_and_without_a_draft(tmp_path):
    store = make_store(tmp_path)
    registry = make_registry()
    controller = make_controller(
        store, [{"if": {"source": "ghost", "state": "active"}, "show": 2}], registry
    )

    controller.displayed_scene()
    assert set(controller.trace()) == {"tier", "rule", "slot", "reason", "evaluated"}
    assert controller.trace()["rule"] is None
    assert controller.trace()["slot"] == 1  # the saved fallback slot
    assert controller.trace()["reason"]

    store.apply({"type": "dropWidget", "widget": "weather", "target": "center"})
    controller.displayed_scene()
    assert set(controller.trace()) == {"tier", "rule", "slot", "reason", "evaluated"}
    assert controller.trace()["tier"] == "active-slot"  # a draft changes nothing
    assert controller.trace()["rule"] is None
    assert controller.trace()["slot"] == 1


def test_trace_reflects_the_latest_displayed_scene_call(tmp_path):
    store = make_store(tmp_path)
    registry = make_registry()
    controller = make_controller(
        store, [{"if": {"source": "agent:test", "state": "active"}, "show": 2}], registry
    )

    controller.displayed_scene()
    assert controller.trace()["tier"] == "rule-match"

    registry.ingest(Event(source_id="agent:test", kind="session_stop", at=1000.0))
    controller.displayed_scene()
    assert controller.trace()["tier"] == "active-slot"


# --- U9 manual override ---


def test_show_slot_pins_the_override_and_evaluates_immediately(tmp_path):
    """`show_slot` records the override trace on the spot: correct tier and
    slot before any render or other `displayed_scene()` call touches it."""
    store = make_store(tmp_path)
    registry = make_registry()
    controller = make_controller(
        store, [{"if": {"source": "agent:test", "state": "active"}, "show": 2}], registry
    )

    controller.show_slot(3)

    assert controller.override_active is True
    assert controller.trace() == {
        "tier": "manual-override",
        "rule": None,
        "slot": 3,
        "reason": "manual override",
        "evaluated": [],
    }
    assert displayed_label(controller) == "Slot Three"
    # Runtime state only: the editor scene, the dirty flag, and slots.json
    # are untouched by the pin.
    assert controller.displayed_scene() is store.slots_scene(3)
    assert store.scene.regions[0].settings["label"] == "Slot One"
    assert store.dirty is False


def test_show_slot_validates_one_through_four_like_the_store(tmp_path):
    store = make_store(tmp_path)
    controller = make_controller(store, [], make_registry())

    for bad in (0, 5, -1, True, "2", None):
        with pytest.raises(ValueError):
            controller.show_slot(bad)
    assert controller.override_active is False  # a rejected slot pins nothing
    assert controller.trace()["reason"] == "no decision made yet"


def test_override_beats_a_matching_rule_until_resume(tmp_path):
    store = make_store(tmp_path)
    registry = make_registry()
    controller = make_controller(
        store, [{"if": {"source": "agent:test", "state": "active"}, "show": 2}], registry
    )
    assert displayed_label(controller) == "Slot Two"  # the rule claims first

    controller.show_slot(4)
    assert displayed_label(controller) == "Slot Four"
    assert controller.trace()["tier"] == "manual-override"
    assert controller.trace()["slot"] == 4

    controller.resume_automation()
    assert controller.override_active is False
    assert displayed_label(controller) == "Slot Two"  # the rule reclaims


def test_override_holds_while_the_draft_is_dirty_until_resume(tmp_path):
    """The pin and a pending draft are independent: the draft changes neither
    the pin nor what resume falls back to."""
    store = make_store(tmp_path)
    registry = make_registry()
    controller = make_controller(
        store, [{"if": {"source": "agent:test", "state": "active"}, "show": 2}], registry
    )
    store.apply({"type": "dropWidget", "widget": "weather", "target": "center"})
    assert store.dirty
    assert displayed_label(controller) == "Slot Two"  # the rule, not the draft
    assert controller.trace()["tier"] == "rule-match"

    controller.show_slot(3)
    assert displayed_label(controller) == "Slot Three"  # not the dirty draft
    assert controller.trace()["tier"] == "manual-override"
    assert store.dirty  # the draft is still pending; the pin changed nothing

    controller.resume_automation()
    assert displayed_label(controller) == "Slot Two"  # the rule reclaims, draft still pending
    assert controller.trace()["tier"] == "rule-match"
    assert store.dirty


def test_resume_automation_without_an_override_is_a_clean_no_op(tmp_path):
    store = make_store(tmp_path, active=2)
    controller = make_controller(store, [], make_registry())

    controller.resume_automation()

    assert controller.override_active is False
    assert controller.displayed_scene() is store.scene
    assert controller.trace()["tier"] == "active-slot"


# --- U13: the Studio settings home (settings.json) ---


def assert_no_warnings(caplog):
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_load_settings_missing_file_yields_defaults(tmp_path, caplog):
    with caplog.at_level(logging.WARNING):
        assert load_settings(None) == DEFAULT_SETTINGS
        assert load_settings(tmp_path / "absent.json") == DEFAULT_SETTINGS
    assert_no_warnings(caplog)
    assert DEFAULT_SETTINGS == {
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


def test_load_settings_malformed_json_warns_once_and_yields_defaults(tmp_path, caplog):
    path = tmp_path / "settings.json"
    path.write_text("{not json")

    with caplog.at_level(logging.WARNING):
        assert load_settings(path) == DEFAULT_SETTINGS

    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "not valid JSON" in warnings[0].getMessage()


def test_load_settings_wrong_shape_warns_once_and_yields_defaults(tmp_path, caplog):
    for text in ('["toast_seconds"]', "42", '"settings"'):
        path = tmp_path / "settings.json"
        path.write_text(text)
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            assert load_settings(path) == DEFAULT_SETTINGS
        warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert len(warnings) == 1, text
        assert "settings file ignored" in warnings[0].getMessage()


def test_load_settings_unknown_keys_warn_once_and_are_ignored(tmp_path, caplog):
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"toast_seconds": 5, "theme": "dark", "volume": 11})
    )

    with caplog.at_level(logging.WARNING):
        settings = load_settings(path)

    assert settings == {
        "toast_seconds": 5.0,
        "interrupt_clear_on_resume": True,
        "interrupt_dismissible": True,
        "interrupt_enabled": True,
        "toast_enabled": True,
        "status_alert_enabled": True,
        "status_toast_enabled": True,
        "scores_goal_toast_enabled": True,
        "scores_final_toast_enabled": True,
    }
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    message = warnings[0].getMessage()
    assert "unknown" in message
    assert "theme" in message and "volume" in message


def test_load_settings_wrong_typed_values_warn_once_each_and_keep_defaults(
    tmp_path, caplog
):
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "toast_seconds": "soon",
                "interrupt_clear_on_resume": "yes",
                "interrupt_dismissible": 1,
            }
        )
    )

    with caplog.at_level(logging.WARNING):
        assert load_settings(path) == DEFAULT_SETTINGS

    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 3
    joined = " ".join(w.getMessage() for w in warnings)
    for key in ("toast_seconds", "interrupt_clear_on_resume", "interrupt_dismissible"):
        assert key in joined


def test_load_settings_negative_toast_seconds_warns_and_keeps_the_default(
    tmp_path, caplog
):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"toast_seconds": -1}))

    with caplog.at_level(logging.WARNING):
        settings = load_settings(path)

    assert settings["toast_seconds"] == 30.0
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "toast_seconds" in warnings[0].getMessage()


def test_load_settings_valid_values_round_trip_without_warnings(tmp_path, caplog):
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "toast_seconds": 0,
                "interrupt_clear_on_resume": False,
                "interrupt_dismissible": False,
            }
        )
    )

    with caplog.at_level(logging.WARNING):
        assert load_settings(path) == {
            "toast_seconds": 0.0,
            "interrupt_clear_on_resume": False,
            "interrupt_dismissible": False,
            "interrupt_enabled": True,
            "toast_enabled": True,
            "status_alert_enabled": True,
            "status_toast_enabled": True,
            "scores_goal_toast_enabled": True,
            "scores_final_toast_enabled": True,
        }
    assert_no_warnings(caplog)


# --- U13: the agent-waiting interrupt tier ---


def make_agent_controller(
    tmp_path,
    rules=None,
    *,
    clock=None,
    settings=None,
    stale_after=300.0,
):
    """A store + registry + controller wired the way `create_app` wires them,
    with the registry feeding the controller's event log."""
    store = make_store(tmp_path)
    clock = clock or FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    controller = DisplayController(
        store,
        rules or [],
        clock,
        snapshots=registry.snapshots,
        settings=settings,
    )
    registry.register("agent:test:demo", stale_after=stale_after)
    registry.subscribe(controller.on_event)
    return store, registry, controller


def test_a_waiting_event_claims_the_interrupt_tier(tmp_path):
    store, registry, controller = make_agent_controller(tmp_path)

    registry.ingest(
        Event(
            source_id="agent:test:demo",
            kind="waiting",
            at=1000.0,
            payload={
                "harness": "codex",
                "model": "test-model",
                "session_name": "Deploy staging",
            },
        )
    )

    assert controller.displayed_scene() is store.scene
    assert controller.trace() == {
        "tier": "agent-waiting",
        "rule": None,
        "slot": 1,  # the saved fallback slot underneath the interrupt
        "reason": "Deploy staging is waiting for input",
        "evaluated": [],
        "underlying": {
            "tier": "active-slot",
            "rule": None,
            "reason": "no rule matched; showing the active slot",
        },
    }


def test_a_waiting_session_without_a_name_traces_the_source_id(tmp_path):
    store, registry, controller = make_agent_controller(tmp_path)

    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1000.0))

    controller.displayed_scene()
    assert controller.trace()["reason"] == "agent:test:demo is waiting for input"


def test_resumed_releases_the_claim_and_the_tier_below_reclaims(tmp_path):
    rules = [{"if": {"source": "agent:test:demo", "state": "active"}, "show": 2}]
    store, registry, controller = make_agent_controller(tmp_path, rules)

    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1000.0))
    # S01-state: the scene under the interrupt is the saved slot that wins
    # underneath (here the rule's slot 2), no longer the editor scene.
    assert controller.displayed_scene().regions[0].settings["label"] == "Slot Two"
    assert controller.trace()["tier"] == "agent-waiting"
    assert controller.trace()["slot"] == 2

    registry.ingest(Event(source_id="agent:test:demo", kind="resumed", at=1005.0))
    assert displayed_label(controller) == "Slot Two"
    assert controller.trace()["tier"] == "rule-match"
    assert controller.trace()["slot"] == 2


@pytest.mark.parametrize("kind", ["resumed", "done", "session_stop", "session_start"])
def test_each_later_agent_event_kind_ends_the_claim(tmp_path, kind):
    store, registry, controller = make_agent_controller(tmp_path)

    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1000.0))
    assert controller.trace()["tier"] is None  # no decision made yet
    assert controller.displayed_scene()
    assert controller.trace()["tier"] == "agent-waiting"

    registry.ingest(Event(source_id="agent:test:demo", kind=kind, at=1001.0))
    controller.displayed_scene()
    assert controller.trace()["tier"] == "active-slot"


def test_the_interrupt_claims_over_a_dirty_draft_and_a_matching_rule(tmp_path):
    rules = [{"if": {"source": "agent:test:demo", "state": "active"}, "show": 2}]
    store, registry, controller = make_agent_controller(tmp_path, rules)
    store.apply({"type": "dropWidget", "widget": "weather", "target": "center"})
    assert store.dirty

    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1000.0))
    scene, trace = controller.displayed_scene(), controller.trace()
    assert trace["tier"] == "agent-waiting"
    assert scene is not store.scene  # the saved rule slot is underneath; the draft never is
    assert trace["underlying"]["tier"] == "rule-match"

    # Released: the tier below (the rule, here) reclaims.
    registry.ingest(Event(source_id="agent:test:demo", kind="resumed", at=1005.0))
    controller.displayed_scene()
    assert controller.trace()["tier"] == "rule-match"


def test_the_most_recent_waiting_wins_and_the_others_are_counted(tmp_path):
    store, registry, controller = make_agent_controller(tmp_path)
    registry.register("agent:test:other", stale_after=300.0)

    registry.ingest(
        Event(source_id="agent:test:demo", kind="waiting", at=1000.0,
              payload={"session_name": "Older session"})
    )
    registry.ingest(
        Event(source_id="agent:test:other", kind="waiting", at=1010.0,
              payload={"session_name": "Newer session"})
    )

    controller.displayed_scene()
    assert controller.trace()["tier"] == "agent-waiting"
    assert controller.trace()["reason"] == (
        "Newer session is waiting for input (+1 more waiting)"
    )


def test_an_out_of_order_older_event_does_not_supersede_the_waiting(tmp_path):
    store, registry, controller = make_agent_controller(tmp_path)

    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1010.0))
    registry.ingest(Event(source_id="agent:test:demo", kind="session_start", at=1005.0))

    controller.displayed_scene()
    assert controller.trace()["tier"] == "agent-waiting"


def test_non_agent_sources_never_claim_the_interrupt_or_start_the_toast(tmp_path):
    store, registry, controller = make_agent_controller(tmp_path)

    registry.ingest(Event(source_id="weather", kind="waiting", at=1000.0))
    registry.ingest(Event(source_id="weather", kind="done", at=1001.0))

    controller.displayed_scene()
    assert controller.trace()["tier"] == "active-slot"
    assert controller.toast_active is False


def test_dismiss_mutes_the_waiting_until_a_newer_one_arrives(tmp_path):
    store, registry, controller = make_agent_controller(tmp_path)
    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1000.0))
    assert controller.displayed_scene()
    assert controller.trace()["tier"] == "agent-waiting"

    controller.dismiss("agent:test:demo")
    controller.displayed_scene()
    assert controller.trace()["tier"] == "active-slot"

    # The same waiting stays muted.
    controller.displayed_scene()
    assert controller.trace()["tier"] == "active-slot"

    # A NEWER waiting from the same source re-claims.
    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1005.0))
    controller.displayed_scene()
    assert controller.trace()["tier"] == "agent-waiting"


def test_dismiss_rejects_a_source_with_no_active_waiting(tmp_path):
    store, registry, controller = make_agent_controller(tmp_path)

    with pytest.raises(InvalidOpError):
        controller.dismiss("agent:test:demo")  # never waited

    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1000.0))
    registry.ingest(Event(source_id="agent:test:demo", kind="resumed", at=1005.0))
    with pytest.raises(InvalidOpError):
        controller.dismiss("agent:test:demo")  # the waiting is already gone

    with pytest.raises(InvalidOpError):
        controller.dismiss("weather")  # not an agent source


def test_dismiss_of_an_already_muted_waiting_rejects(tmp_path):
    store, registry, controller = make_agent_controller(tmp_path)
    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1000.0))
    controller.dismiss("agent:test:demo")

    with pytest.raises(InvalidOpError):
        controller.dismiss("agent:test:demo")


def test_dismiss_rejects_when_the_interrupt_is_not_dismissible(tmp_path):
    store, registry, controller = make_agent_controller(
        tmp_path, settings={"interrupt_dismissible": False}
    )
    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1000.0))
    assert controller.displayed_scene()
    assert controller.trace()["tier"] == "agent-waiting"

    with pytest.raises(InvalidOpError):
        controller.dismiss("agent:test:demo")


def test_clear_on_resume_releases_a_stale_waiting_session(tmp_path):
    clock = FakeClock(1000.0)
    store, registry, controller = make_agent_controller(
        tmp_path, clock=clock, stale_after=300.0
    )
    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1000.0))
    assert controller.displayed_scene()
    assert controller.trace()["tier"] == "agent-waiting"

    clock.now = 1400.0  # past stale_after: the waiting session went stale
    assert registry.snapshot("agent:test:demo").expired  # U21: expired, no longer "stale"
    controller.displayed_scene()
    assert controller.trace()["tier"] == "active-slot"


def test_clear_on_resume_false_keeps_a_stale_waiting_session_claimed(tmp_path):
    clock = FakeClock(1000.0)
    store, registry, controller = make_agent_controller(
        tmp_path, clock=clock, stale_after=300.0,
        settings={"interrupt_clear_on_resume": False},
    )
    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1000.0))

    clock.now = 1400.0
    assert registry.snapshot("agent:test:demo").expired  # U21: expired, no longer "stale"
    controller.displayed_scene()
    assert controller.trace()["tier"] == "agent-waiting"


# --- U13: the work-returned toast window ---


def test_toast_active_only_within_the_window_after_a_done(tmp_path):
    clock = FakeClock(1000.0)
    store, registry, controller = make_agent_controller(tmp_path, clock=clock)

    assert controller.toast_active is False
    registry.ingest(Event(source_id="agent:test:demo", kind="done", at=1000.0))

    clock.now = 1000.0
    assert controller.toast_active is True
    clock.now = 1029.9
    assert controller.toast_active is True
    clock.now = 1030.0  # clock() - last_done_at == toast_seconds: expired
    assert controller.toast_active is False


def test_toast_seconds_zero_disables_the_toast(tmp_path):
    clock = FakeClock(1000.0)
    store, registry, controller = make_agent_controller(
        tmp_path, clock=clock, settings={"toast_seconds": 0}
    )

    registry.ingest(Event(source_id="agent:test:demo", kind="done", at=1000.0))

    assert controller.toast_active is False


def test_a_newer_done_restarts_the_window_and_older_ones_are_ignored(tmp_path):
    clock = FakeClock(1000.0)
    store, registry, controller = make_agent_controller(tmp_path, clock=clock)
    registry.register("agent:test:other", stale_after=300.0)

    registry.ingest(Event(source_id="agent:test:demo", kind="done", at=1000.0))
    registry.ingest(Event(source_id="agent:test:demo", kind="done", at=990.0))  # late
    registry.ingest(Event(source_id="agent:test:other", kind="done", at=1020.0))

    clock.now = 1010.0  # inside the 1020 done's window, outside the 1000 one
    assert controller.toast_active is True
    clock.now = 1050.0
    assert controller.toast_active is False


def test_interrupt_and_toast_state_shape_for_the_console_payload(tmp_path):
    store, registry, controller = make_agent_controller(
        tmp_path, settings={"interrupt_dismissible": False}
    )

    assert controller.interrupt_state() == {
        "active": False, "source": None, "dismissible": False,
    }
    assert controller.toast_notice() == {"active": False, "session_name": None}

    registry.ingest(
        Event(source_id="agent:test:demo", kind="waiting", at=1000.0,
              payload={"harness": "codex", "model": "m", "session_name": "Ship it"})
    )
    assert controller.interrupt_state() == {
        "active": True, "source": "agent:test:demo", "dismissible": False,
    }
    assert controller.interrupt_notice() == {
        "source": "agent:test:demo",
        "session_name": "Ship it",
        "harness": "codex",
        "model": "m",
    }

    registry.ingest(
        Event(source_id="agent:test:demo", kind="done", at=1005.0)
    )
    assert controller.interrupt_state()["active"] is False
    assert controller.toast_notice() == {
        "active": True, "session_name": "Ship it",
    }


# --- S01-state: display selection reads saved scenes and one slot identity ---


def test_fallback_shows_the_saved_fallback_slot_not_the_selected_one(tmp_path):
    store = make_store(tmp_path)  # fallback 1
    controller = make_controller(store, [], make_registry())
    store.select_slot(3)

    assert displayed_label(controller) == "Slot One"
    assert controller.trace()["tier"] == "active-slot"
    assert controller.trace()["slot"] == 1


def test_fallback_trace_reports_the_saved_slot_when_selection_matches(tmp_path):
    store = make_store(tmp_path, active=2)
    controller = make_controller(store, [], make_registry())

    assert displayed_label(controller) == "Slot Two"
    assert controller.trace()["slot"] == 2


def test_set_fallback_changes_what_the_fallback_tier_shows(tmp_path):
    store = make_store(tmp_path)
    controller = make_controller(store, [], make_registry())
    store.set_fallback(4)

    assert displayed_label(controller) == "Slot Four"
    assert controller.trace()["slot"] == 4


def test_interrupt_reports_the_fallback_slot_underneath_and_its_cause(tmp_path):
    store, registry, controller = make_agent_controller(tmp_path)
    store.select_slot(3)
    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1000.0))

    assert displayed_label(controller) == "Slot One"
    trace = controller.trace()
    assert trace["tier"] == "agent-waiting"
    assert trace["slot"] == 1
    assert trace["underlying"]["tier"] == "active-slot"
    assert trace["underlying"]["rule"] is None


def test_interrupt_reports_the_rule_slot_underneath(tmp_path):
    rules = [{"if": {"source": "agent:test:other", "state": "active"}, "show": 2}]
    store, registry, controller = make_agent_controller(tmp_path, rules)
    registry.register("agent:test:other", stale_after=300.0)
    registry.ingest(Event(source_id="agent:test:other", kind="update", at=1000.0))
    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1000.0))

    assert displayed_label(controller) == "Slot Two"
    trace = controller.trace()
    assert (trace["tier"], trace["slot"]) == ("agent-waiting", 2)
    assert trace["underlying"]["tier"] == "rule-match"
    assert trace["underlying"]["rule"] == 0


def test_interrupt_over_a_manual_override_reports_the_override_slot_then_returns(tmp_path):
    store, registry, controller = make_agent_controller(tmp_path)
    controller.show_slot(4)
    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1000.0))

    assert displayed_label(controller) == "Slot Four"
    trace = controller.trace()
    assert (trace["tier"], trace["slot"]) == ("agent-waiting", 4)
    assert trace["underlying"]["tier"] == "manual-override"

    registry.ingest(Event(source_id="agent:test:demo", kind="resumed", at=1005.0))
    assert displayed_label(controller) == "Slot Four"
    assert controller.trace()["tier"] == "manual-override"
    assert "underlying" not in controller.trace()


def test_interrupt_over_a_dirty_draft_reports_the_saved_fallback_underneath(tmp_path):
    store, registry, controller = make_agent_controller(tmp_path)
    store.select_slot(3)
    store.apply({"type": "dropWidget", "widget": "weather", "target": "center"})
    registry.ingest(Event(source_id="agent:test:demo", kind="waiting", at=1000.0))

    assert controller.displayed_scene() is not store.scene
    trace = controller.trace()
    assert trace["tier"] == "agent-waiting"
    assert trace["underlying"]["tier"] == "active-slot"
    assert trace["slot"] == store.active_slot  # the saved fallback, never the draft


def test_dirty_show_uses_the_saved_version_and_resume_keeps_the_draft(tmp_path):
    store = make_store(tmp_path)
    controller = make_controller(store, [], make_registry())
    store.select_slot(2)
    store.apply({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Draft Two"})
    assert displayed_label(controller) == "Slot One"  # the saved fallback, never the draft
    assert controller.displayed_scene() is not store.scene

    controller.show_slot(2)
    assert displayed_label(controller) == "Slot Two"  # saved, never the draft
    assert controller.trace()["tier"] == "manual-override"
    assert store.dirty

    controller.resume_automation()
    assert store.dirty
    assert store.scene.regions[0].settings["label"] == "Draft Two"  # the draft is intact
    assert controller.trace()["tier"] == "active-slot"


# --- S01-preview: a draft never enters the ladder ---


def test_a_dirty_draft_never_reaches_the_ladder(tmp_path):
    import studio.display as display_module

    assert not hasattr(display_module, "TIER_DIRTY_HOLD")

    store = make_store(tmp_path)
    registry = make_registry()
    controller = make_controller(
        store, [{"if": {"source": "agent:test", "state": "active"}, "show": 2}], registry
    )
    store.apply({"type": "dropWidget", "widget": "weather", "target": "center"})
    assert store.dirty

    scene = controller.displayed_scene()
    assert scene is not store.scene
    assert scene == store.slots_scene(2)  # the saved rule slot, not the draft
    assert controller.trace()["tier"] == "rule-match"
    assert controller.trace()["slot"] == 2

    registry.ingest(Event(source_id="agent:test", kind="session_stop", at=1000.0))
    controller = make_controller(store, [], registry)
    scene = controller.displayed_scene()
    assert scene is not store.scene
    assert scene == store.fallback_scene()
    assert controller.trace()["tier"] == "active-slot"
    assert controller.trace()["slot"] == store.active_slot


# --- schedule rules (2026-12-07) ---


WEEKDAY = {"start": "09:00", "end": "17:00", "days": ["mon", "tue", "wed", "thu", "fri"]}


def make_schedule_controller(tmp_path, rule, moment, *, active: int = 1):
    store = make_store(tmp_path, active=active)
    registry = make_registry(clock=FakeClock())
    return DisplayController(
        store,
        [rule],
        registry.clock,
        snapshots=registry.snapshots,
        local_time=lambda now: moment,
    )


def test_time_rule_matches_inside_its_window_and_shows_its_slot(tmp_path):
    moment = datetime(2026, 12, 7, 10, 30)  # a Monday
    controller = make_schedule_controller(
        tmp_path, {"if": {"time": WEEKDAY}, "show": 2}, moment
    )
    assert displayed_label(controller) == "Slot Two"
    trace = controller.trace()
    assert trace["tier"] == "rule-match"
    assert trace["slot"] == 2
    assert "09:00-17:00" in trace["reason"]
    assert "10:30" in trace["reason"]


def test_time_rule_start_is_inclusive_and_end_is_exclusive(tmp_path):
    rule = {"if": {"time": WEEKDAY}, "show": 2}
    cases = [
        (datetime(2026, 12, 7, 8, 59), "Slot One"),
        (datetime(2026, 12, 7, 9, 0), "Slot Two"),
        (datetime(2026, 12, 7, 16, 59), "Slot Two"),
        (datetime(2026, 12, 7, 17, 0), "Slot One"),
    ]
    for moment, label in cases:
        controller = make_schedule_controller(tmp_path, rule, moment)
        assert displayed_label(controller) == label, moment


def test_time_rule_days_limit_the_window(tmp_path):
    rule = {"if": {"time": WEEKDAY}, "show": 2}
    saturday = datetime(2026, 12, 5, 10, 30)
    monday = datetime(2026, 12, 7, 10, 30)
    assert displayed_label(make_schedule_controller(tmp_path, rule, saturday)) == "Slot One"
    assert displayed_label(make_schedule_controller(tmp_path, rule, monday)) == "Slot Two"


def test_time_rule_without_days_matches_every_day(tmp_path):
    rule = {"if": {"time": {"start": "09:00", "end": "17:00"}}, "show": 2}
    saturday = datetime(2026, 12, 5, 10, 30)
    assert displayed_label(make_schedule_controller(tmp_path, rule, saturday)) == "Slot Two"


def test_overnight_window_covers_the_next_morning_and_uses_the_start_day(tmp_path):
    rule = {
        "if": {"time": {"start": "22:00", "end": "06:00", "days": ["fri"]}},
        "show": 2,
    }
    cases = [
        (datetime(2026, 12, 4, 21, 59), "Slot One"),   # Friday, before start
        (datetime(2026, 12, 4, 22, 0), "Slot Two"),    # Friday, start
        (datetime(2026, 12, 5, 5, 59), "Slot Two"),    # Saturday, before end
        (datetime(2026, 12, 5, 6, 0), "Slot One"),     # Saturday, end
        (datetime(2026, 12, 5, 22, 0), "Slot One"),    # Saturday is not a start day
    ]
    for moment, label in cases:
        controller = make_schedule_controller(tmp_path, rule, moment)
        assert displayed_label(controller) == label, moment


def test_time_rule_does_not_need_a_snapshots_lookup(tmp_path):
    store = make_store(tmp_path)
    controller = DisplayController(
        store,
        [{"if": {"time": WEEKDAY}, "show": 2}],
        FakeClock(),
        local_time=lambda now: datetime(2026, 12, 7, 10, 30),
    )
    assert displayed_label(controller) == "Slot Two"


def test_list_order_decides_between_a_time_rule_and_a_source_rule(tmp_path):
    moment = datetime(2026, 12, 7, 10, 30)
    registry = make_registry(clock=FakeClock())
    store = make_store(tmp_path)
    time_rule = {"if": {"time": WEEKDAY}, "show": 2}
    source_rule = {"if": {"source": "agent:test", "state": "active"}, "show": 3}

    time_first = DisplayController(
        store, [time_rule, source_rule], registry.clock,
        snapshots=registry.snapshots, local_time=lambda now: moment,
    )
    assert displayed_label(time_first) == "Slot Two"
    assert time_first.trace()["rule"] == 0

    source_first = DisplayController(
        store, [source_rule, time_rule], registry.clock,
        snapshots=registry.snapshots, local_time=lambda now: moment,
    )
    assert displayed_label(source_first) == "Slot Three"
    assert source_first.trace()["rule"] == 0


def test_time_rule_trace_evaluates_the_rules_before_it(tmp_path):
    moment = datetime(2026, 12, 7, 10, 30)
    registry = make_registry(clock=FakeClock())
    rules = [
        {"if": {"source": "agent:missing", "state": "active"}, "show": 3},
        {"if": {"time": WEEKDAY}, "show": 2},
    ]
    controller = DisplayController(
        make_store(tmp_path), rules, registry.clock,
        snapshots=registry.snapshots, local_time=lambda now: moment,
    )
    assert displayed_label(controller) == "Slot Two"
    assert controller.trace()["evaluated"] == [
        {"rule": 0, "matched": False},
        {"rule": 1, "matched": True},
    ]


# --- schedule rules: file parsing ---


def test_load_rules_parses_a_time_rule(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps({"rules": [{"if": {"time": WEEKDAY}, "show": 2}]}))
    rules, warnings = load_rules(path)
    assert warnings == []
    assert rules == [{"if": {"time": WEEKDAY}, "show": 2}]


def test_load_rules_time_rule_without_days_defaults_to_every_day(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text(
        json.dumps({"rules": [{"if": {"time": {"start": "09:00", "end": "17:00"}}, "show": 2}]})
    )
    rules, warnings = load_rules(path)
    assert warnings == []
    assert rules[0]["if"]["time"]["days"] == list(DAY_NAMES)


@pytest.mark.parametrize(
    "time, needle",
    [
        ("09:00-17:00", '"if.time" must be an object'),
        ({"start": "9:00", "end": "17:00"}, '"if.time.start" must be "HH:MM"'),
        ({"start": "09:00", "end": "24:00"}, '"if.time.end" must be "HH:MM"'),
        ({"start": "09:00", "end": "09:00"}, "must differ"),
        ({"start": "09:00", "end": "17:00", "days": []}, "non-empty list"),
        ({"start": "09:00", "end": "17:00", "days": ["monday"]}, "must use:"),
        ({"start": "09:00", "end": "17:00", "days": ["mon", "mon"]}, "repeats mon"),
        ({"start": "09:00", "end": "17:00", "until": "18:00"}, "unknown keys"),
    ],
)
def test_load_rules_rejects_bad_time_conditions(tmp_path, time, needle):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps({"rules": [{"if": {"time": time}, "show": 2}]}))
    rules, warnings = load_rules(path)
    assert rules == []
    assert len(warnings) == 1
    assert needle in warnings[0]


def test_a_rule_cannot_mix_source_and_time(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text(
        json.dumps(
            {
                "rules": [
                    {
                        "if": {"source": "weather", "state": "error", "time": WEEKDAY},
                        "show": 2,
                    }
                ]
            }
        )
    )
    rules, warnings = load_rules(path)
    assert rules == []
    assert "unknown keys" in warnings[0]

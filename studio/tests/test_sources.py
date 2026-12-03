import logging

import pytest

from studio.events import Event
from studio.ops import apply_op
from studio.scene import Scene
from studio.sources import (
    BUILTIN_SOURCES,
    SOURCE_STATES,
    RenderContext,
    SourceRegistry,
    SourceSnapshot,
    run_sources,
)
from studio.sources.model import snapshot_to_dict
from studio.templates import compose_canvas_html, compose_scene_html


class FakeClock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def evt(source_id, kind, at, **payload):
    return Event(source_id=source_id, kind=kind, at=at, payload=payload)


def test_builtin_source_ids_are_exact_unique_and_states_are_the_fixed_ladder():
    # U11 (usage), U12 (sessions), U15 (weather), U19 (system), U25 (news) and
    # U27 (service status) all
    # register builtins: the list is exact and unique.
    ids = [s.source_id for s in BUILTIN_SOURCES]
    assert ids == ["ai_usage", "sessions", "weather", "system", "news", "service_status",
                   "sports_scores"]
    assert len(ids) == len(set(ids))
    assert SOURCE_STATES == ("active", "idle", "unavailable", "error")


def test_render_context_empty():
    context = RenderContext.empty()
    assert context.now == 0.0
    assert context.sources == {}


def test_unknown_source_snapshot_is_unavailable():
    registry = SourceRegistry(clock=FakeClock())
    snap = registry.snapshot("never-heard")
    assert snap.state == "unavailable"
    assert snap.source_id == "never-heard"


def test_registered_but_never_ingested_source_is_unavailable():
    registry = SourceRegistry(clock=FakeClock(1000.0))
    registry.register("ghost")
    snap = registry.snapshot("ghost")
    assert snap.state == "unavailable"
    assert snap.data == {}
    assert snap.updated_at is None
    assert snap.last_kind is None
    assert snap.error is None


def test_recent_update_is_active():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    registry.ingest(evt("demo", "update", 1000.0))
    clock.now = 1300.0  # exactly stale_after -> still active
    assert registry.snapshot("demo").state == "active"


def test_source_older_than_stale_after_keeps_its_state_and_expires():
    # U21: "stale" is retired as a state; silence only sets `expired`.
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    registry.ingest(evt("demo", "update", 1000.0))
    clock.now = 1300.0
    assert registry.snapshot("demo").expired is False
    clock.now = 1300.5
    assert registry.snapshot("demo").state == "active"
    assert registry.snapshot("demo").expired is True


def test_unavailable_kind_overrides_staleness():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    registry.ingest(evt("demo", "update", 1000.0))
    registry.ingest(evt("demo", "unavailable", 1001.0))
    clock.now = 5000.0
    assert registry.snapshot("demo").state == "unavailable"


def test_an_expired_error_stays_an_error():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    registry.ingest(evt("demo", "update", 1000.0))
    registry.ingest(evt("demo", "error", 1001.0, message="boom"))
    clock.now = 1002.0
    assert registry.snapshot("demo").state == "error"
    clock.now = 1400.0  # 1400 - 1000 > 300: expired, but it still says what failed
    assert registry.snapshot("demo").state == "error"
    assert registry.snapshot("demo").expired is True


def test_session_stop_is_idle_then_expires():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    registry.ingest(evt("demo", "update", 1000.0))
    registry.ingest(evt("demo", "session_stop", 1005.0))
    clock.now = 1200.0
    assert registry.snapshot("demo").state == "idle"
    clock.now = 1400.0  # 1400 - 1005 > 300
    assert registry.snapshot("demo").state == "idle"
    assert registry.snapshot("demo").expired is True


def test_idle_after_derives_idle():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    registry.register("demo", stale_after=300.0, idle_after=10.0)
    registry.ingest(evt("demo", "update", 1000.0))
    clock.now = 1005.0
    assert registry.snapshot("demo").state == "active"
    clock.now = 1010.0  # exactly idle_after -> still active (strict >)
    assert registry.snapshot("demo").state == "active"
    clock.now = 1010.5
    assert registry.snapshot("demo").state == "idle"


def test_update_family_merges_payload_into_data_with_payload_winning():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    registry.ingest(evt("demo", "update", 1000.0, a=1, b=1))
    registry.ingest(evt("demo", "session_start", 1001.0, b=2))
    registry.ingest(evt("demo", "waiting", 1002.0, c=3))
    registry.ingest(evt("demo", "resumed", 1003.0))
    registry.ingest(evt("demo", "done", 1004.0, d=4))
    snap = registry.snapshot("demo")
    assert snap.data == {"a": 1, "b": 2, "c": 3, "d": 4}
    assert snap.updated_at == 1004.0
    assert snap.last_kind == "done"


def test_error_sets_message_keeps_data_and_update_clears_it():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    registry.ingest(evt("demo", "update", 1000.0, a=1))
    registry.ingest(evt("demo", "error", 1001.0, message="boom"))
    snap = registry.snapshot("demo")
    assert snap.error == "boom"
    assert snap.data == {"a": 1}
    assert snap.last_kind == "error"
    registry.ingest(evt("demo", "update", 1002.0, a=2))
    snap = registry.snapshot("demo")
    assert snap.error is None
    assert snap.data == {"a": 2}


def test_error_without_message_defaults_to_error():
    registry = SourceRegistry(clock=FakeClock())
    registry.ingest(evt("demo", "error", 1000.0))
    assert registry.snapshot("demo").error == "error"


def test_error_message_is_coerced_to_str():
    registry = SourceRegistry(clock=FakeClock())
    registry.ingest(evt("demo", "error", 1000.0, message=42))
    assert registry.snapshot("demo").error == "42"


def test_unavailable_clears_error_and_keeps_data():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    registry.ingest(evt("demo", "update", 1000.0, a=1))
    registry.ingest(evt("demo", "error", 1001.0, message="boom"))
    registry.ingest(evt("demo", "unavailable", 1002.0))
    snap = registry.snapshot("demo")
    assert snap.state == "unavailable"
    assert snap.error is None
    assert snap.data == {"a": 1}


def test_unregistered_source_auto_registers_with_default_stale_threshold():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    snap = registry.ingest(evt("auto", "update", 1000.0))
    assert snap.state == "active"
    clock.now = 1300.0
    assert registry.snapshot("auto").state == "active"
    clock.now = 1300.5
    assert registry.snapshot("auto").expired is True
    assert set(registry.snapshots()) == {"auto"}


def test_reregister_updates_thresholds_and_keeps_stored_data():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    registry.register("demo", stale_after=300.0)
    registry.ingest(evt("demo", "update", 1000.0, k="v"))
    registry.register("demo", stale_after=10.0, idle_after=5.0)
    clock.now = 1006.0
    snap = registry.snapshot("demo")
    assert snap.data == {"k": "v"}
    assert snap.state == "idle"  # idle_after=5, 6s elapsed


def test_subscriber_called_once_per_ingest_with_event_and_snapshot():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    seen = []
    registry.subscribe(lambda event, snapshot: seen.append((event, snapshot)))
    event = evt("demo", "update", 1000.0, n=1)
    registry.ingest(event)
    assert len(seen) == 1
    assert seen[0][0] is event
    assert seen[0][1].source_id == "demo"
    assert seen[0][1].state == "active"
    assert seen[0][1].data == {"n": 1}
    registry.ingest(evt("demo", "update", 1001.0))
    assert len(seen) == 2


def test_raising_subscriber_does_not_block_others_or_the_ingest(caplog):
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)

    def exploding(event, snapshot):
        raise RuntimeError("subscriber exploded")

    seen = []
    registry.subscribe(exploding)
    registry.subscribe(lambda event, snapshot: seen.append(snapshot))
    with caplog.at_level(logging.ERROR):
        snap = registry.ingest(evt("demo", "update", 1000.0))
    assert len(seen) == 1
    assert snap.state == "active"
    assert any(record.name == "studio.sources.registry" for record in caplog.records)


def test_unsubscribe_stops_subscriber_calls():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    seen = []
    unsubscribe = registry.subscribe(lambda event, snapshot: seen.append(snapshot))
    registry.ingest(evt("demo", "update", 1000.0))
    unsubscribe()
    registry.ingest(evt("demo", "update", 1001.0))
    assert len(seen) == 1


def test_snapshots_derives_every_source_at_one_clock_reading():
    calls = []

    def counting_clock():
        calls.append(1)
        return 1000.0

    registry = SourceRegistry(clock=counting_clock)
    registry.register("ghost")
    registry.ingest(evt("live", "update", 1000.0))
    calls.clear()  # only snapshots()'s own reading counts
    result = registry.snapshots()
    assert set(result) == {"ghost", "live"}
    assert len(calls) == 1
    assert result["ghost"].state == "unavailable"
    assert result["live"].state == "active"


def test_snapshot_to_dict_shape():
    snap = SourceSnapshot(
        source_id="demo",
        state="active",
        data={"a": 1},
        updated_at=5.0,
        last_kind="update",
        error=None,
    )
    assert snapshot_to_dict(snap) == {
        "source_id": "demo",
        "state": "active",
        "data": {"a": 1},
        "updated_at": 5.0,
        "last_kind": "update",
        "error": None,
        "expired": False,
    }


def test_canvas_and_scene_html_identical_with_and_without_context():
    scene = apply_op(Scene.default(), {"type": "dropWidget", "widget": "weather", "target": "center"})
    assert compose_canvas_html(scene) == compose_canvas_html(scene, RenderContext.empty())
    assert compose_scene_html(scene, "A") == compose_scene_html(scene, "A", RenderContext.empty())


def test_run_sources_is_reexported():
    assert callable(run_sources)

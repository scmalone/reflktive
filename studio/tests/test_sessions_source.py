import math

from studio.events import Event
from studio.sources import SourceRegistry
from studio.sources.model import SourceSnapshot
from studio.sources.sessions import (
    DEFAULT_ENDED_TTL_SECONDS,
    DEFAULT_MAX_ROWS,
    SessionsSource,
)


class FakeClock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def make_source(registry, clock, **kwargs) -> SessionsSource:
    return SessionsSource(registry.snapshots, clock=clock, **kwargs)


def ingest(registry, source_id, kind, at, payload=None) -> None:
    registry.ingest(
        Event(source_id=source_id, kind=kind, at=at, payload=payload or {})
    )


def statuses_by_session(rows) -> dict:
    return {row["session"]: row["status"] for row in rows}


def test_source_identity_and_defaults():
    source = SessionsSource()
    assert source.source_id == "sessions"
    assert source.interval_seconds == 2
    assert source.stale_after == 10
    assert source.ended_ttl_seconds == DEFAULT_ENDED_TTL_SECONDS == 600
    assert source.max_rows == DEFAULT_MAX_ROWS == 8


def test_all_five_session_event_kinds_map_to_their_statuses():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    ingest(registry, "agent:harness:start", "session_start", 990,
           {"harness": "claude-code", "model": "opus", "session_name": "alpha"})
    ingest(registry, "agent:harness:resume", "resumed", 991,
           {"harness": "codex", "model": "gpt", "session_name": "beta"})
    ingest(registry, "agent:harness:wait", "waiting", 992,
           {"harness": "claude-code", "model": "sonnet", "session_name": "gamma"})
    ingest(registry, "agent:harness:done", "done", 993,
           {"harness": "pi", "model": "glm", "session_name": "delta"})
    ingest(registry, "agent:harness:stop", "session_stop", 994,
           {"harness": "claude-code", "model": "opus", "session_name": "epsilon"})

    result = make_source(registry, clock).poll()

    assert result["kind"] == "update"
    rows = result["payload"]["rows"]
    assert statuses_by_session(rows) == {
        "agent:harness:start": "working",
        "agent:harness:resume": "working",
        "agent:harness:wait": "waiting on input",
        "agent:harness:done": "done",
        "agent:harness:stop": "ended",
    }
    alpha = next(row for row in rows if row["session"] == "agent:harness:start")
    assert alpha == {
        "session": "agent:harness:start",
        "harness": "claude-code",
        "model": "opus",
        "session_name": "alpha",
        "status": "working",
        "updated_at": 990.0,
    }


def test_non_agent_sources_are_excluded():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    ingest(registry, "weather", "update", 995, {"temperature": 55})
    ingest(registry, "agent-lookalike:1", "update", 996, {"harness": "nope"})
    ingest(registry, "agent:real:1", "update", 997, {"harness": "yes"})

    rows = make_source(registry, clock).poll()["payload"]["rows"]

    assert [row["session"] for row in rows] == ["agent:real:1"]


def test_rows_sort_by_updated_at_descending():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    ingest(registry, "agent:old:1", "session_start", 900)
    ingest(registry, "agent:mid:1", "session_start", 950)
    ingest(registry, "agent:new:1", "session_start", 975)

    rows = make_source(registry, clock).poll()["payload"]["rows"]

    assert [row["session"] for row in rows] == [
        "agent:new:1",
        "agent:mid:1",
        "agent:old:1",
    ]


def test_ended_rows_drop_after_the_ttl_via_the_injected_clock():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    ingest(registry, "agent:gone:1", "session_stop", 900)

    source = make_source(registry, clock)
    # 600s after the stop, exactly at the TTL boundary: still listed.
    clock.now = 1500.0
    rows = source.poll()["payload"]["rows"]
    assert [row["session"] for row in rows] == ["agent:gone:1"]
    # A stale-state session_stop still maps to ended (state is stale here).
    assert rows[0]["status"] == "ended"

    clock.now = 1500.5  # now - updated_at > 600: dropped
    assert source.poll()["payload"]["rows"] == []


def test_waiting_rows_survive_the_ended_ttl():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    ingest(registry, "agent:patient:1", "waiting", 100,
           {"harness": "claude-code", "model": "opus", "session_name": "stuck"})

    rows = make_source(registry, clock).poll()["payload"]["rows"]

    assert [row["session"] for row in rows] == ["agent:patient:1"]
    assert rows[0]["status"] == "waiting on input"


def test_max_rows_caps_after_sorting():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    for index in range(10):
        ingest(registry, f"agent:bench:{index}", "session_start", 900 + index)

    default_rows = make_source(registry, clock).poll()["payload"]["rows"]
    assert [row["session"] for row in default_rows] == [
        f"agent:bench:{index}" for index in range(9, 1, -1)
    ]

    tight = make_source(registry, clock, max_rows=3)
    tight_rows = tight.poll()["payload"]["rows"]
    assert [row["session"] for row in tight_rows] == [
        "agent:bench:9",
        "agent:bench:8",
        "agent:bench:7",
    ]


def test_missing_payload_fields_yield_none_fields_without_raising():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    ingest(registry, "agent:bare:1", "session_start", 990)

    rows = make_source(registry, clock).poll()["payload"]["rows"]

    assert rows == [
        {
            "session": "agent:bare:1",
            "harness": None,
            "model": None,
            "session_name": None,
            "status": "working",
            "updated_at": 990.0,
        }
    ]


def test_a_malformed_snapshot_yields_an_em_dash_row_rather_than_raising():
    clock = FakeClock(1000.0)
    junk = SessionsSource(
        lambda: {
            "agent:junk:1": None,
            "agent:junk:2": SourceSnapshot(
                source_id="agent:junk:2",
                state=None,
                data=None,
                updated_at="not-a-number",
                last_kind=42,
            ),
        },
        clock=clock,
    )

    rows = junk.poll()["payload"]["rows"]

    assert statuses_by_session(rows) == {
        "agent:junk:1": "working",
        "agent:junk:2": "working",
    }
    for row in rows:
        assert row["harness"] is None
        assert row["model"] is None
        assert row["session_name"] is None
        assert row["updated_at"] is None


def test_attach_defaults_to_the_registry_snapshots():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    source = SessionsSource(clock=clock)
    source.attach(registry)
    ingest(registry, "agent:live:1", "waiting", 995,
           {"harness": "claude-code", "session_name": "attached"})

    rows = source.poll()["payload"]["rows"]

    assert [row["session"] for row in rows] == ["agent:live:1"]
    assert rows[0]["status"] == "waiting on input"


def test_without_attach_or_snapshots_fn_poll_yields_no_rows():
    source = SessionsSource()
    assert source.poll() == {"kind": "update", "payload": {"rows": []}}


def test_explicit_snapshots_fn_wins_over_the_attached_registry():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    ingest(registry, "agent:registry:1", "session_start", 990)
    stub = SessionsSource(
        lambda: {"agent:stub:1": SourceSnapshot(source_id="agent:stub:1", state="active")},
        clock=clock,
    )
    stub.attach(registry)

    rows = stub.poll()["payload"]["rows"]

    assert [row["session"] for row in rows] == ["agent:stub:1"]


def test_a_non_finite_updated_at_is_treated_as_missing():
    clock = FakeClock(1000.0)
    source = SessionsSource(
        lambda: {
            "agent:huge:1": SourceSnapshot(
                source_id="agent:huge:1", state="active", updated_at=10**400
            ),
            "agent:nan:1": SourceSnapshot(
                source_id="agent:nan:1", state="active", updated_at=math.nan
            ),
        },
        clock=clock,
    )

    rows = source.poll()["payload"]["rows"]

    assert all(row["updated_at"] is None for row in rows)

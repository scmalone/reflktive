import asyncio
import importlib.util
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from studio.events import Event, event_to_dict
from studio.recorder import EventRecorder
from studio.replay import (
    ReplayError,
    ReplayFileError,
    load_events,
    rebase,
    replay_into_registry,
    replay_to_url,
)
from studio.sources import SourceRegistry

FIXTURES = Path(__file__).parent / "fixtures" / "events"
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "replay-events.py"


class FakeClock:
    def __init__(self, now: float):
        self.now = now

    def __call__(self) -> float:
        return self.now


def make_seq(count: int, *, base_at: float = 1000.0, step: float = 1.0) -> list[Event]:
    return [
        Event(source_id="demo", kind="update", at=base_at + i * step)
        for i in range(count)
    ]


def write_lines(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def valid_line(at: float = 1000.0, source_id: str = "demo") -> str:
    return json.dumps(
        event_to_dict(Event(source_id=source_id, kind="update", at=at)),
        separators=(",", ":"),
    )


# --- load_events ---------------------------------------------------------


def test_load_events_parses_lines_into_equal_events(tmp_path):
    events = make_seq(3, base_at=1000.0, step=10.0)
    path = write_lines(
        tmp_path / "events.jsonl",
        [json.dumps(event_to_dict(e), separators=(",", ":")) for e in events],
    )

    assert load_events(path) == events


def test_load_events_skips_blank_lines_and_reports_physical_line_numbers(tmp_path):
    path = write_lines(
        tmp_path / "events.jsonl",
        ["", valid_line(at=1000.0), "  ", "{not json"],
    )

    with pytest.raises(ReplayFileError, match="line 4"):
        load_events(path)


def test_load_events_missing_at_names_the_line(tmp_path):
    path = write_lines(
        tmp_path / "events.jsonl",
        ['{"source_id":"demo","kind":"update"}'],
    )

    with pytest.raises(ReplayFileError, match=r"line 1.*at"):
        load_events(path)


def test_load_events_invalid_event_names_the_line(tmp_path):
    path = write_lines(
        tmp_path / "events.jsonl",
        ['{"source_id":"demo","kind":"no-such-kind","at":1000.0}'],
    )

    with pytest.raises(ReplayFileError, match="line 1"):
        load_events(path)


def test_load_events_decreasing_at_names_the_line(tmp_path):
    path = write_lines(
        tmp_path / "events.jsonl",
        [valid_line(at=1000.0), valid_line(at=900.0)],
    )

    with pytest.raises(ReplayFileError, match="line 2"):
        load_events(path)


@pytest.mark.parametrize("content", ["", "\n\n", "   \n"])
def test_load_events_empty_file_raises_no_events(tmp_path, content):
    path = tmp_path / "events.jsonl"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(ReplayFileError, match="no events"):
        load_events(path)


def test_load_events_unreadable_file_raises_replay_file_error(tmp_path):
    with pytest.raises(ReplayFileError):
        load_events(tmp_path / "missing.jsonl")


def test_recorded_file_loads_back_as_equal_events(tmp_path):
    clock = FakeClock(1757900000.0)
    recorder = EventRecorder(tmp_path / "events", clock=clock)
    events = [
        Event(source_id="demo", kind="update", at=1000.0, payload={"n": 1}),
        Event(source_id="demo", kind="waiting", at=1010.0, payload={"n": 2}),
    ]
    for event in events:
        recorder(event, snapshot=None)

    filename = f"events-{date.fromtimestamp(clock.now).isoformat()}.jsonl"
    loaded = load_events(recorder.directory / filename)

    assert loaded == events


# --- rebase --------------------------------------------------------------


def test_rebase_timed_offsets_from_first_event_at_now():
    events = make_seq(3, base_at=1000.0, step=40.0)

    rebased = rebase(events, now=5000.0)

    assert [offset for offset, _ in rebased] == [0.0, 40.0, 80.0]
    assert [event.at for _, event in rebased] == [5000.0, 5040.0, 5080.0]


def test_rebase_speed_two_halves_offsets():
    events = make_seq(3, base_at=1000.0, step=40.0)

    rebased = rebase(events, now=5000.0, speed=2.0)

    assert [offset for offset, _ in rebased] == [0.0, 20.0, 40.0]
    assert [event.at for _, event in rebased] == [5000.0, 5020.0, 5040.0]


def test_rebase_instant_rebuilds_final_state_as_of_now():
    events = make_seq(3, base_at=1000.0, step=40.0)

    rebased = rebase(events, now=5000.0, instant=True)

    assert [offset for offset, _ in rebased] == [0.0, 0.0, 0.0]
    assert [event.at for _, event in rebased] == [4920.0, 4960.0, 5000.0]


@pytest.mark.parametrize("speed", [0.0, -1.0, float("inf"), float("nan")])
def test_rebase_rejects_non_positive_or_non_finite_speed(speed):
    events = make_seq(2)

    with pytest.raises(ValueError):
        rebase(events, now=5000.0, speed=speed)


# --- replay_into_registry -------------------------------------------------


def collect_states(registry, clock):
    """Timeline of activity states: after each ingest and after each sleep."""
    states = []
    registry.subscribe(lambda event, snapshot: states.append(snapshot.state))

    async def fake_sleep(seconds: float) -> None:
        clock.now += seconds
        states.extend(
            snapshot.state for snapshot in registry.snapshots().values()
        )

    return states, fake_sleep


def test_weather_fixture_timed_stays_active_through_the_gap_then_errors():
    events = load_events(FIXTURES / "weather-active-stale-error.jsonl")
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    states, fake_sleep = collect_states(registry, clock)

    asyncio.run(
        replay_into_registry(events, registry, speed=1.0, sleep=fake_sleep)
    )

    # Ingest of each of the three events, plus the two positive sleeps
    # between them (60 s then the 600 s gap). U21: the gap no longer reads
    # "stale"; the source stays active (only `expired`) until the error.
    assert states == ["active", "active", "active", "active", "error"]


@pytest.mark.parametrize(
    "filename, expected_state",
    [
        ("weather-active-stale-error.jsonl", "error"),
        ("usage-unavailable-recover.jsonl", "active"),
        ("sessions-lifecycle.jsonl", "idle"),
    ],
)
def test_each_fixture_instant_yields_its_final_state(filename, expected_state):
    events = load_events(FIXTURES / filename)
    registry = SourceRegistry(clock=FakeClock(1000.0))

    async def run():
        await replay_into_registry(events, registry, instant=True)

    asyncio.run(run())

    snapshots = registry.snapshots()
    assert [snapshot.state for snapshot in snapshots.values()] == [expected_state]


def test_replay_into_registry_sleeps_offset_deltas_at_speed():
    events = make_seq(3, base_at=1000.0, step=40.0)
    registry = SourceRegistry(clock=FakeClock(5000.0))
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    asyncio.run(
        replay_into_registry(events, registry, speed=2.0, sleep=fake_sleep)
    )

    assert sleeps == [20.0, 20.0]
    assert registry.snapshot("demo").data == {}


# --- replay_to_url --------------------------------------------------------


class FakePost:
    def __init__(self, status: int = 200, body: str = "OK"):
        self.status = status
        self.body = body
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url: str, payload: dict) -> tuple[int, str]:
        self.calls.append((url, payload))
        return self.status, self.body


def test_replay_to_url_instant_250_events_posts_batches_of_100_100_50():
    events = make_seq(250, base_at=1000.0, step=1.0)
    post = FakePost()
    sleeps: list[float] = []

    replay_to_url(
        events,
        "http://127.0.0.1:8927",
        instant=True,
        clock=FakeClock(5000.0),
        sleep=sleeps.append,
        post=post,
    )

    assert [len(payload["events"]) for _, payload in post.calls] == [100, 100, 50]
    assert all(url == "http://127.0.0.1:8927/events" for url, _ in post.calls)
    first_batch = post.calls[0][1]["events"]
    assert first_batch[0]["at"] == 5000.0 - 249.0
    assert post.calls[2][1]["events"][-1]["at"] == 5000.0
    assert sleeps == []


def test_replay_to_url_timed_150_events_sharing_one_offset_post_100_50():
    events = make_seq(150, base_at=1000.0, step=0.0)
    post = FakePost()
    sleeps: list[float] = []

    replay_to_url(
        events,
        "http://127.0.0.1:8927",
        clock=FakeClock(5000.0),
        sleep=sleeps.append,
        post=post,
    )

    assert [len(payload["events"]) for _, payload in post.calls] == [100, 50]
    assert all(
        event["at"] == 5000.0
        for _, payload in post.calls
        for event in payload["events"]
    )
    assert sleeps == []


def test_replay_to_url_timed_sleeps_between_offsets_and_posts_each_group():
    events = make_seq(3, base_at=1000.0, step=10.0)
    post = FakePost()
    sleeps: list[float] = []

    replay_to_url(
        events,
        "http://127.0.0.1:8927",
        clock=FakeClock(5000.0),
        sleep=sleeps.append,
        post=post,
    )

    assert sleeps == [10.0, 10.0]
    posted_ats = [
        event["at"] for _, payload in post.calls for event in payload["events"]
    ]
    assert posted_ats == [5000.0, 5010.0, 5020.0]


def test_replay_to_url_non_200_raises_replay_error_and_stops():
    events = make_seq(250, base_at=1000.0, step=1.0)
    post = FakePost(status=400, body="nope")

    with pytest.raises(ReplayError, match=r"400.*nope"):
        replay_to_url(
            events,
            "http://127.0.0.1:8927",
            instant=True,
            clock=FakeClock(5000.0),
            sleep=lambda seconds: None,
            post=post,
        )

    assert len(post.calls) == 1


# --- script ---------------------------------------------------------------


def load_script_module():
    spec = importlib.util.spec_from_file_location("replay_events_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def one_event_file(tmp_path: Path) -> Path:
    return write_lines(tmp_path / "events.jsonl", [valid_line(at=1000.0)])


def test_script_main_rejects_non_loopback_host_without_any_post(tmp_path):
    module = load_script_module()
    post = FakePost()

    rc = module.main(
        [str(one_event_file(tmp_path)), "--port", "8927", "--host", "example.com"],
        post=post,
    )

    assert rc == 2
    assert post.calls == []


def test_script_main_replays_and_prints_summary(tmp_path, capsys):
    module = load_script_module()
    post = FakePost()

    rc = module.main([str(one_event_file(tmp_path)), "--port", "8927"], post=post)

    assert rc == 0
    assert capsys.readouterr().out == (
        "replayed 1 events to http://127.0.0.1:8927\n"
    )
    assert len(post.calls) == 1
    posted = post.calls[0][1]["events"]
    assert len(posted) == 1
    # Timed replay rebases `at` onto the wall clock; the rest is verbatim.
    assert isinstance(posted[0]["at"], float)
    assert {
        key: value
        for key, value in posted[0].items()
        if key != "at"
    } == {"source_id": "demo", "kind": "update", "payload": {}}


def test_script_main_returns_1_on_replay_error(tmp_path, capsys):
    module = load_script_module()
    post = FakePost(status=500, body="boom")

    rc = module.main([str(one_event_file(tmp_path)), "--port", "8927"], post=post)

    assert rc == 1
    assert "boom" in capsys.readouterr().err


def test_script_main_returns_1_on_replay_file_error(tmp_path, capsys):
    module = load_script_module()

    rc = module.main([str(tmp_path / "missing.jsonl"), "--port", "8927"])

    assert rc == 1
    assert capsys.readouterr().err.strip()


def test_script_subprocess_rejects_non_loopback_host_with_stderr_reason(tmp_path):
    proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            str(one_event_file(tmp_path)),
            "--port",
            "8927",
            "--host",
            "example.com",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert proc.returncode == 2
    assert proc.stderr.strip()

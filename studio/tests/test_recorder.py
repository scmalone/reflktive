import json
import logging
from datetime import date, timedelta
from pathlib import Path

import pytest

from studio.events import Event, event_to_dict
from studio.recorder import EventRecorder
from studio.sources import SourceRegistry


class FakeClock:
    def __init__(self, now: float):
        self.now = now

    def __call__(self) -> float:
        return self.now


def make_event(source_id: str = "demo", kind: str = "update", at: float = 1000.0, payload: dict | None = None) -> Event:
    return Event(
        source_id=source_id,
        kind=kind,
        at=at,
        payload={} if payload is None else payload,
    )


def read_lines(directory: Path, clock_now: float) -> list[str]:
    path = directory / f"events-{date.fromtimestamp(clock_now).isoformat()}.jsonl"
    return path.read_text(encoding="utf-8").splitlines()


def test_recorder_writes_the_exact_compact_line(tmp_path):
    clock = FakeClock(1757900000.0)
    recorder = EventRecorder(tmp_path / "events", clock=clock)
    event = make_event(payload={"n": 1, "label": "hi"})

    recorder(event, snapshot=None)

    lines = read_lines(recorder.directory, clock.now)
    assert lines == [
        json.dumps(event_to_dict(event), separators=(",", ":"), allow_nan=False)
    ]


def test_system_events_are_not_recorded_but_a_weather_event_still_is(tmp_path):
    # U19, owner decision 1A: the 5 s system poll would eat ~7 MB of the
    # 10 MB daily cap, so its events never reach the recorder.
    from studio.recorder import UNRECORDED_SOURCES

    assert UNRECORDED_SOURCES == frozenset({"system"})

    clock = FakeClock(1757900000.0)
    recorder = EventRecorder(tmp_path / "events", clock=clock)
    weather = make_event(source_id="weather", payload={"n": 1})

    recorder(make_event(source_id="system", payload={"metrics": {}}), snapshot=None)
    recorder(weather, snapshot=None)

    assert read_lines(recorder.directory, clock.now) == [
        json.dumps(event_to_dict(weather), separators=(",", ":"), allow_nan=False)
    ]


def test_two_clock_dates_give_two_files(tmp_path):
    clock = FakeClock(1757900000.0)
    recorder = EventRecorder(tmp_path / "events", clock=clock)

    recorder(make_event(source_id="one"), snapshot=None)
    clock.now += 2 * 86400.0
    recorder(make_event(source_id="two"), snapshot=None)

    first = date.fromtimestamp(1757900000.0)
    files = sorted(p.name for p in (tmp_path / "events").glob("events-*.jsonl"))
    assert files == [
        f"events-{first.isoformat()}.jsonl",
        f"events-{(first + timedelta(days=2)).isoformat()}.jsonl",
    ]
    contents = {
        path.read_text(encoding="utf-8")
        for path in (tmp_path / "events").glob("events-*.jsonl")
    }
    assert sum(len(c.splitlines()) for c in contents) == 2


def test_retention_on_first_write_deletes_only_expired_matching_files(tmp_path):
    clock = FakeClock(1757900000.0)
    today = date.fromtimestamp(clock.now)
    directory = tmp_path / "events"
    directory.mkdir()
    expired = directory / f"events-{(today - timedelta(days=7)).isoformat()}.jsonl"
    boundary = directory / f"events-{(today - timedelta(days=6)).isoformat()}.jsonl"
    not_a_recording = directory / f"events-{(today - timedelta(days=30)).isoformat()}.jsonl.bak"
    unrelated = directory / "notes.txt"
    expired.write_text("old\n", encoding="utf-8")
    boundary.write_text("keep\n", encoding="utf-8")
    not_a_recording.write_text("keep\n", encoding="utf-8")
    unrelated.write_text("keep\n", encoding="utf-8")

    recorder = EventRecorder(directory, clock=clock)
    recorder(make_event(), snapshot=None)

    assert not expired.exists()
    assert boundary.exists()
    assert not_a_recording.exists()
    assert unrelated.exists()
    assert len(read_lines(directory, clock.now)) == 1


def test_retention_runs_again_on_the_first_write_of_a_new_date(tmp_path):
    clock = FakeClock(1757900000.0)
    directory = tmp_path / "events"
    recorder = EventRecorder(directory, clock=clock)
    recorder(make_event(), snapshot=None)

    stale_file = directory / "events-1999-12-31.jsonl"
    stale_file.write_text("old\n", encoding="utf-8")
    clock.now += 86400.0
    recorder(make_event(), snapshot=None)

    assert not stale_file.exists()


def test_cap_skips_line_and_warns_once_per_date(tmp_path, caplog):
    clock = FakeClock(1757900000.0)
    event = make_event(payload={"label": "x" * 100})
    line_bytes = (
        len(
            json.dumps(
                event_to_dict(event), separators=(",", ":"), allow_nan=False
            ).encode("utf-8")
        )
        + 1
    )
    # Room for exactly one line per day: a second can never fit.
    recorder = EventRecorder(
        tmp_path / "events", clock=clock, max_file_bytes=line_bytes + 10
    )

    with caplog.at_level(logging.WARNING, logger="studio.recorder"):
        recorder(event, snapshot=None)
        recorder(make_event(payload={"label": "y" * 100}), snapshot=None)
        recorder(make_event(payload={"label": "z" * 100}), snapshot=None)

        assert len(read_lines(recorder.directory, clock.now)) == 1
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1

        clock.now += 86400.0
        recorder(event, snapshot=None)
        recorder(make_event(payload={"label": "y" * 100}), snapshot=None)

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 2
    assert sum(
        len(c.splitlines())
        for c in (
            path.read_text(encoding="utf-8")
            for path in recorder.directory.glob("events-*.jsonl")
        )
    ) == 2


def test_directory_path_that_is_a_file_logs_and_never_raises(tmp_path, caplog):
    blocker = tmp_path / "events"
    blocker.write_text("i am a file\n", encoding="utf-8")
    clock = FakeClock(1757900000.0)
    recorder = EventRecorder(blocker, clock=clock)
    registry = SourceRegistry(clock=clock)
    registry.subscribe(recorder)

    with caplog.at_level(logging.WARNING, logger="studio.recorder"):
        snapshot = registry.ingest(make_event(at=clock.now))

    assert snapshot.state == "active"
    assert snapshot.source_id == "demo"
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_recorder_swallows_unserializable_payload(tmp_path, caplog):
    clock = FakeClock(1757900000.0)
    recorder = EventRecorder(tmp_path / "events", clock=clock)
    event = Event(source_id="demo", kind="update", at=1000.0, payload={"bad": object()})

    with caplog.at_level(logging.WARNING, logger="studio.recorder"):
        recorder(event, snapshot=None)

    assert not (tmp_path / "events").exists()
    assert any(r.levelno == logging.WARNING for r in caplog.records)


@pytest.mark.parametrize("retention_days", [1, 3])
def test_retention_window_follows_retention_days(tmp_path, retention_days):
    clock = FakeClock(1757900000.0)
    today = date.fromtimestamp(clock.now)
    directory = tmp_path / "events"
    directory.mkdir()
    kept = directory / f"events-{(today - timedelta(days=retention_days - 1)).isoformat()}.jsonl"
    dropped = directory / f"events-{(today - timedelta(days=retention_days)).isoformat()}.jsonl"
    kept.write_text("keep\n", encoding="utf-8")
    dropped.write_text("drop\n", encoding="utf-8")

    EventRecorder(directory, clock=clock, retention_days=retention_days)(
        make_event(), snapshot=None
    )

    assert kept.exists()
    assert not dropped.exists()

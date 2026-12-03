"""U4 acceptance: `--demo-sources` fixture pull sources (decision 4A).

U15 note: the weather fixture emits the real source's payload data keys
(temperature, condition, is_day, wind_mph, place), data, not settings —
the ai_usage percent stays a real setting and keeps the validate_setting
loop.
"""
import asyncio
import json

import pytest

from studio.events import event_from_dict
from studio.sources import SourceRegistry, run_sources
from studio.sources.fixtures import DemoAiUsageSource, DemoWeatherSource, demo_sources
from studio.widget_specs import validate_setting


class StepClock:
    def __init__(self, now: float = 0.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def test_demo_source_ids_are_exactly_weather_ai_usage_push_demo_and_system():
    sources = demo_sources()
    assert [s.source_id for s in sources] == ["weather", "ai_usage", "push:demo", "system", "news",
                                              "sports_scores"]
    assert [(s.interval_seconds, s.stale_after) for s in sources] == [
        (10, 300), (5, 300), (5, 300), (5, 30), (30, 300), (5, 300),
    ]


def test_demo_weather_polls_emit_the_real_payload_shape_over_1000_clocks():
    clock = StepClock()
    for source in demo_sources(clock=clock):
        seen = set()
        for tick in range(1000):
            clock.now = 1_758_000_000.0 + tick
            result = source.poll()
            merged = {**result, "source_id": source.source_id}
            event = event_from_dict(merged, now=clock.now)
            assert event.source_id == source.source_id
            for key, value in result["payload"].items():
                if key == "rings":
                    # U11: ai_usage rings flow through the render context,
                    # not the settings merge — validate the shape instead.
                    assert isinstance(value, list)
                    assert all(isinstance(ring, dict) for ring in value)
                    assert len(value) > 0
                    continue
                if source.source_id == "weather":
                    # U15: weather payload keys are data, not settings.
                    assert key in {"temperature", "condition", "is_day", "wind_mph", "place", "temp_hi", "temp_lo"}
                    continue
                if source.source_id == "push:demo":
                    # U17: a pushed dataset's envelope keys are data too.
                    assert key in {"title", "fields"}
                    continue
                if source.source_id == "system":
                    # U19: the system fixture emits the real source's payload
                    # shape (one object per metric under `metrics`).
                    assert key in {"metrics"}
                    continue
                if source.source_id == "news":
                    # U25: the news fixture emits the real source's payload
                    # shape (a `stories` list and per-feed `feeds` status).
                    assert key in {"stories", "feeds"}
                    continue
                if source.source_id == "sports_scores":
                    # U28: the sports fixture emits the real source's payload
                    # shape (failing_since, teams, events).
                    assert key in {"failing_since", "teams", "events"}
                    continue
                assert validate_setting(source.source_id, key, value) == value
            seen.add(json.dumps(result["payload"], sort_keys=True))
        assert len(seen) > 1


def test_demo_sources_reach_active_through_the_runner():
    asyncio.run(_scenario_demo_sources_reach_active())


async def _scenario_demo_sources_reach_active():
    clock = StepClock(1000.0)
    registry = SourceRegistry(clock=clock)

    async def fake_sleep(delay):
        await asyncio.sleep(0)

    runner = asyncio.create_task(run_sources(registry, demo_sources(clock=clock), sleep=fake_sleep))

    async def wait_active():
        while not all(
            registry.snapshot(source_id).state == "active"
            for source_id in ("weather", "ai_usage", "push:demo", "system", "news", "sports_scores")
        ):
            await asyncio.sleep(0)

    await asyncio.wait_for(wait_active(), timeout=5.0)
    runner.cancel()
    with pytest.raises(asyncio.CancelledError):
        await runner


def test_demo_push_source_emits_the_push_dataset_envelope():
    # Imported here so a base without the class fails this test alone.
    from studio.sources.fixtures import DemoPushSource

    clock = StepClock(1_758_000_000.0)
    source = DemoPushSource(clock)
    assert (source.source_id, source.interval_seconds, source.stale_after) == ("push:demo", 5, 300)

    first = source.poll()
    step = int(clock.now // 5)
    assert first["kind"] == "update"
    assert first["payload"]["title"] == "Demo"
    assert first["payload"]["fields"]["value"] == step
    assert isinstance(first["payload"]["fields"]["note"], str)
    assert set(first["payload"]["fields"]) == {"value", "note"}
    event = event_from_dict({**first, "source_id": source.source_id}, now=clock.now)
    assert event.source_id == "push:demo"

    clock.now += 5
    second = source.poll()
    assert second["payload"]["fields"]["value"] == step + 1
    assert second["payload"]["fields"]["note"] != first["payload"]["fields"]["note"]

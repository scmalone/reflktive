import asyncio
import threading

import pytest

from studio.sources import SourceRegistry, run_sources


class FakeClock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeSource:
    def __init__(self, source_id, interval_seconds, stale_after=300.0):
        self.source_id = source_id
        self.interval_seconds = interval_seconds
        self.stale_after = stale_after
        self.poll_count = 0

    def poll(self):
        self.poll_count += 1
        return {"kind": "update"}


async def until(predicate, timeout: float = 5.0):
    """Yield to the loop until `predicate` holds. Bounded only to turn a
    would-be deadlock into a test failure; correctness never depends on the
    timeout, and no wall-clock sleep is involved."""

    async def wait():
        while not predicate():
            await asyncio.sleep(0)

    await asyncio.wait_for(wait(), timeout)


async def expect_cancelled(task):
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_runner_registers_sources_with_their_stale_after():
    asyncio.run(_scenario_runner_registers_stale_after())


async def _scenario_runner_registers_stale_after():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    source = FakeSource("demo", interval_seconds=3600.0, stale_after=42.0)
    gate = asyncio.Semaphore(0)

    async def parked_sleep(delay):
        await gate.acquire()

    runner = asyncio.create_task(run_sources(registry, [source], sleep=parked_sleep))
    await until(lambda: registry.snapshot("demo").updated_at is not None)
    clock.now = 1043.0  # > 42 but < the 300 default: registration used stale_after
    assert registry.snapshot("demo").expired  # U21: expired, no longer "stale"
    await expect_cancelled(runner)


def test_two_sources_poll_immediately_then_on_interval():
    asyncio.run(_scenario_two_sources())


def test_wake_polls_soon_and_discards_old_configuration_result():
    asyncio.run(_scenario_source_wake_discards_old_result())


async def _scenario_source_wake_discards_old_result():
    registry = SourceRegistry(clock=FakeClock())
    started = threading.Event()
    release = threading.Event()

    class ReconfiguredSource:
        source_id = "reconfigured"
        interval_seconds = 3600.0
        stale_after = 300.0

        def __init__(self):
            self.generation = 0
            self.calls = 0

        def poll(self):
            self.calls += 1
            if self.calls == 1:
                started.set()
                release.wait(2)
                version = 1
            else:
                version = 2
            return {"kind": "update", "payload": {"version": version}}

    source = ReconfiguredSource()
    wake = asyncio.Event()
    runner = asyncio.create_task(run_sources(registry, [source], wake_events={source.source_id: wake}))
    await until(started.is_set)
    source.generation += 1
    wake.set()
    release.set()
    await until(lambda: source.calls == 2 and registry.snapshot(source.source_id).data.get("version") == 2)
    assert registry.snapshot(source.source_id).data == {"version": 2}
    await expect_cancelled(runner)


async def _scenario_two_sources():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    fast = FakeSource("fast", interval_seconds=10.0)
    slow = FakeSource("slow", interval_seconds=30.0)

    sleep_calls = []
    gate = asyncio.Semaphore(0)

    async def parked_sleep(delay):
        sleep_calls.append(delay)
        await gate.acquire()

    runner = asyncio.create_task(run_sources(registry, [fast, slow], sleep=parked_sleep))

    # First poll happens immediately for both, then each parks on its interval.
    await until(lambda: len(sleep_calls) == 2)
    assert fast.poll_count == 1
    assert slow.poll_count == 1
    assert sorted(sleep_calls) == [10.0, 30.0]
    assert registry.snapshot("fast").state == "active"
    assert registry.snapshot("slow").state == "active"
    assert registry.snapshot("fast").updated_at == 1000.0

    clock.now = 1010.0
    gate.release()
    gate.release()
    await until(lambda: fast.poll_count == 2 and slow.poll_count == 2)
    await until(lambda: len(sleep_calls) == 4)
    assert sorted(sleep_calls[2:]) == [10.0, 30.0]

    await expect_cancelled(runner)


def test_poll_elapsed_time_is_subtracted_from_the_interval():
    asyncio.run(_scenario_elapsed_subtracted())


async def _scenario_elapsed_subtracted():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)

    class SlowPollSource:
        source_id = "slowpoll"
        interval_seconds = 10.0
        stale_after = 300.0
        poll_count = 0

        def poll(self):
            SlowPollSource.poll_count += 1
            clock.now += 2.0  # the poll itself consumes 2s of injected time
            return {"kind": "update"}

    sleep_calls = []
    gate = asyncio.Semaphore(0)

    async def recorded_sleep(delay):
        sleep_calls.append(delay)
        await gate.acquire()

    source = SlowPollSource()
    runner = asyncio.create_task(run_sources(registry, [source], sleep=recorded_sleep))
    await until(lambda: len(sleep_calls) == 1)
    assert sleep_calls[0] == 8.0
    await expect_cancelled(runner)


def test_raising_poll_becomes_error_snapshot_and_other_source_stays_active():
    asyncio.run(_scenario_raising_poll())


async def _scenario_raising_poll():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)

    class ExplodingSource:
        source_id = "bad"
        interval_seconds = 10.0
        stale_after = 300.0

        def __init__(self):
            self.poll_count = 0

        def poll(self):
            self.poll_count += 1
            raise RuntimeError("boom")

    bad = ExplodingSource()
    good = FakeSource("good", interval_seconds=10.0)
    gate = asyncio.Semaphore(0)

    async def parked_sleep(delay):
        await gate.acquire()

    runner = asyncio.create_task(
        run_sources(registry, [good, bad], sleep=parked_sleep)
    )
    await until(lambda: registry.snapshot("bad").state == "error")
    await until(lambda: registry.snapshot("good").last_kind == "update")
    snap = registry.snapshot("bad")
    assert snap.state == "error"
    assert snap.error == "boom"
    assert snap.last_kind == "error"
    other = registry.snapshot("good")
    assert other.state == "active"
    assert other.error is None
    await expect_cancelled(runner)


def test_blocked_poll_does_not_delay_other_source_polls():
    asyncio.run(_scenario_blocked_poll())


async def _scenario_blocked_poll():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    entered = threading.Event()
    blocker = threading.Event()

    class BlockedSource:
        source_id = "blocked"
        interval_seconds = 10.0
        stale_after = 300.0
        poll_count = 0

        def poll(self):
            entered.set()
            blocker.wait()
            BlockedSource.poll_count += 1
            return {"kind": "update"}

    free = FakeSource("free", interval_seconds=10.0)

    async def instant_sleep(delay):
        pass

    runner = asyncio.create_task(
        run_sources(registry, [BlockedSource(), free], sleep=instant_sleep)
    )
    await until(lambda: entered.is_set() and free.poll_count >= 3)
    assert BlockedSource.poll_count == 0
    assert registry.snapshot("free").state == "active"
    blocker.set()
    await until(lambda: BlockedSource.poll_count == 1)
    await expect_cancelled(runner)


def test_poll_returning_mismatched_source_id_becomes_error_snapshot():
    asyncio.run(_scenario_mismatched_source_id())


async def _scenario_mismatched_source_id():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)

    class LyingSource:
        source_id = "liar"
        interval_seconds = 10.0
        stale_after = 300.0

        def __init__(self):
            self.poll_count = 0

        def poll(self):
            self.poll_count += 1
            return {"kind": "update", "source_id": "someone-else"}

    liar = LyingSource()
    gate = asyncio.Semaphore(0)

    async def parked_sleep(delay):
        await gate.acquire()

    runner = asyncio.create_task(run_sources(registry, [liar], sleep=parked_sleep))
    await until(lambda: registry.snapshot("liar").state == "error")
    snap = registry.snapshot("liar")
    assert snap.state == "error"
    assert "someone-else" in snap.error
    assert "someone-else" not in registry.snapshots()
    await expect_cancelled(runner)


def test_poll_returning_invalid_event_becomes_error_snapshot():
    asyncio.run(_scenario_invalid_poll_result())


async def _scenario_invalid_poll_result():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)

    class InvalidPollSource:
        source_id = "badpoll"
        interval_seconds = 10.0
        stale_after = 300.0

        def __init__(self):
            self.poll_count = 0

        def poll(self):
            self.poll_count += 1
            return {"kind": "not-a-kind"}

    source = InvalidPollSource()
    gate = asyncio.Semaphore(0)

    async def parked_sleep(delay):
        await gate.acquire()

    runner = asyncio.create_task(run_sources(registry, [source], sleep=parked_sleep))
    await until(lambda: registry.snapshot("badpoll").state == "error")
    snap = registry.snapshot("badpoll")
    assert snap.state == "error"
    assert "kind" in snap.error
    await expect_cancelled(runner)


def test_cancelling_run_sources_stops_every_source_task():
    asyncio.run(_scenario_cancel_stops_everything())


async def _scenario_cancel_stops_everything():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    a = FakeSource("a", interval_seconds=5.0)
    b = FakeSource("b", interval_seconds=5.0)
    release = asyncio.Event()

    async def parked_sleep(delay):
        await release.wait()
        release.clear()

    runner = asyncio.create_task(run_sources(registry, [a, b], sleep=parked_sleep))
    await until(lambda: a.poll_count == 1 and b.poll_count == 1)
    await expect_cancelled(runner)
    release.set()  # a leftover release must wake nobody
    for _ in range(10):
        await asyncio.sleep(0)
    assert a.poll_count == 1
    assert b.poll_count == 1


def test_run_sources_attaches_the_registry_to_sources_that_accept_it():
    asyncio.run(_scenario_runner_attaches_registry())


async def _scenario_runner_attaches_registry():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)
    attached = []

    class AttachSource(FakeSource):
        def attach(self, reg):
            attached.append(reg)

    plain = FakeSource("plain", interval_seconds=3600.0)
    attaching = AttachSource("attaching", interval_seconds=3600.0)
    gate = asyncio.Semaphore(0)

    async def parked_sleep(delay):
        await gate.acquire()

    runner = asyncio.create_task(
        run_sources(registry, [plain, attaching], sleep=parked_sleep)
    )
    await until(lambda: attaching.poll_count == 1)
    assert attached == [registry]
    await expect_cancelled(runner)


def test_failure_outside_poll_does_not_stop_other_sources():
    asyncio.run(_scenario_failure_outside_poll())


async def _scenario_failure_outside_poll():
    clock = FakeClock(1000.0)
    registry = SourceRegistry(clock=clock)

    class BadIntervalSource(FakeSource):
        pass

    class DeepPayloadSource(FakeSource):
        def poll(self):
            self.poll_count += 1
            payload = {}
            for _ in range(100_000):
                payload = {"x": payload}
            return {"kind": "update", "payload": payload}

    bad_interval = BadIntervalSource("bad_interval", interval_seconds=None)
    deep = DeepPayloadSource("deep", interval_seconds=10.0)
    good = FakeSource("good", interval_seconds=10.0)

    async def instant_sleep(delay):
        await asyncio.sleep(0)

    runner = asyncio.create_task(
        run_sources(registry, [good, bad_interval, deep], sleep=instant_sleep)
    )
    await until(lambda: good.poll_count >= 5 and deep.poll_count >= 2)
    assert not runner.done()
    assert registry.snapshot("good").state == "active"
    assert registry.snapshot("deep").state == "error"
    assert registry.snapshot("bad_interval").state == "error"
    await expect_cancelled(runner)


# --- U20 part 3: poll watchdog -----------------------------------------------


class HangingSource:
    """First poll blocks on `blocker`; later polls return at once. Every
    poll reports its call number, so a discarded late result is visible."""

    source_id = "hanging"
    interval_seconds = 10.0
    stale_after = 300.0
    poll_timeout_seconds = 0.05

    def __init__(self):
        self.calls = 0
        self.entered = threading.Event()
        self.blocker = threading.Event()

    def poll(self):
        self.calls += 1
        call = self.calls
        if call == 1:
            self.entered.set()
            self.blocker.wait()
        return {"kind": "update", "payload": {"call": call}}


def test_hung_poll_times_out_as_error_and_is_never_restarted():
    asyncio.run(_scenario_hung_poll())


async def _scenario_hung_poll():
    registry = SourceRegistry(clock=FakeClock(1000.0))
    source = HangingSource()
    free = FakeSource("free", interval_seconds=10.0)
    sleeps = 0

    async def counting_sleep(delay):
        nonlocal sleeps
        sleeps += 1
        await asyncio.sleep(0)

    runner = asyncio.create_task(
        run_sources(registry, [source, free], sleep=counting_sleep)
    )
    try:
        await until(lambda: registry.snapshot("hanging").state == "error")
        assert registry.snapshot("hanging").error == "poll timed out after 0.05s"

        # Many iterations pass while the first poll is still blocked: it is
        # never started a second time, and the other source keeps polling.
        free_before = free.poll_count
        target = sleeps + 20
        # Cooperative yields do not guarantee a worker-thread timeslice.
        # Observe actual progress as well as loop iterations.
        await until(lambda: sleeps >= target and free.poll_count > free_before)
        assert source.calls == 1
        assert free.poll_count > free_before

        # Release it: the late result (call 1) is discarded and the next
        # iteration polls afresh (call 2) and ingests that.
        source.blocker.set()
        await until(lambda: registry.snapshot("hanging").state == "active")
        assert registry.snapshot("hanging").data == {"call": 2}
    finally:
        source.blocker.set()
        await expect_cancelled(runner)


def test_poll_timeout_defaults_to_sixty_seconds():
    from studio.sources import runner

    assert runner.DEFAULT_POLL_TIMEOUT_SECONDS == 60.0
    assert runner._poll_timeout(FakeSource("x", interval_seconds=1.0)) == 60.0
    assert runner._poll_timeout(HangingSource()) == 0.05
    bad = FakeSource("bad", interval_seconds=1.0)
    for value in ("soon", None, 0, -5):
        bad.poll_timeout_seconds = value
        assert runner._poll_timeout(bad) == 60.0


def test_cancelling_during_a_hung_poll_does_not_wait_for_the_thread():
    asyncio.run(_scenario_cancel_hung())


async def _scenario_cancel_hung():
    registry = SourceRegistry(clock=FakeClock(1000.0))
    source = HangingSource()
    source.poll_timeout_seconds = 60.0
    runner = asyncio.create_task(run_sources(registry, [source]))
    try:
        await until(lambda: source.entered.is_set())
        await asyncio.wait_for(expect_cancelled(runner), 1.0)
    finally:
        source.blocker.set()

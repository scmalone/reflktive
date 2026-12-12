"""U19 `system` pull source: psutil metrics for this Mac, polled every 5 s.

Tests never import the real `psutil` module: every test injects a fake `ps`
object exposing the six functions the source calls. `SystemSource` (and
`DemoSystemSource`) are imported inside each test so that, on a base without
the module, each test fails on its own missing name instead of the whole
file failing to collect.
"""


class FakeVM:
    percent = 90.04
    used = 28_800_000_000
    total = 32_000_000_000


class FakeDisk:
    # `percent` deliberately disagrees with total/free: the payload must be
    # computed from total and free and never read this field (on APFS it
    # counts only the sealed system volume).
    percent = 1.7
    total = 1_000_000_000_000
    free = 739_000_000_000


class FakeBattery:
    percent = 65.5
    power_plugged = False
    secsleft = 9540  # 159 minutes


class FakeNet:
    def __init__(self, sent: int, recv: int):
        self.bytes_sent = sent
        self.bytes_recv = recv


class FakePS:
    def __init__(self):
        self.vm = FakeVM()
        self.disk = FakeDisk()
        self.battery = FakeBattery()
        self.net = FakeNet(sent=1_000_000, recv=2_000_000)
        self.cpu_percent_calls: list[object] = []
        self._cpu = 42.36

    def cpu_percent(self, interval):
        self.cpu_percent_calls.append(interval)
        return self._cpu

    def cpu_count(self):
        return 15

    def virtual_memory(self):
        return self.vm

    def disk_usage(self, path):
        assert path == "/"
        return self.disk

    def sensors_battery(self):
        return self.battery

    def net_io_counters(self):
        return self.net


class StepClock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def make_source(ps=None, clock=None):
    from studio.sources.system import SystemSource

    return SystemSource(ps=ps if ps is not None else FakePS(), clock=clock)


# --- class attributes and construction ---


def test_class_attributes_are_the_contracted_ones():
    from studio.sources.system import SystemSource

    assert SystemSource.source_id == "system"
    assert SystemSource.interval_seconds == 5
    assert SystemSource.stale_after == 30


def test_first_poll_primes_cpu_percent_once_and_the_constructor_does_not():
    # U21 lazy first contact: nothing at construction; the first poll makes
    # the one non-blocking (interval None) priming call.
    ps = FakePS()
    source = make_source(ps, clock=StepClock())
    assert ps.cpu_percent_calls == []
    source.poll()
    assert ps.cpu_percent_calls == [None]


def test_system_source_is_registered_as_a_builtin():
    from studio.sources.builtin import BUILTIN_SOURCES
    from studio.sources.system import SystemSource

    system = [s for s in BUILTIN_SOURCES if s.source_id == "system"]
    assert len(system) == 1
    assert isinstance(system[0], SystemSource)
    assert system[0].interval_seconds == 5


# --- payload shape, keys and rounding ---


def test_first_poll_reports_every_metric_except_network_with_rounding():
    source = make_source(clock=StepClock(1000.0))
    result = source.poll()
    assert result["kind"] == "update"
    assert result["payload"]["metrics"] == {
        "cpu": {"percent": None, "cores": 15},  # U21: the priming reading is withheld
        "memory": {"percent": 90.0, "used_gb": 28.8, "total_gb": 32.0},
        "disk": {"percent": 26.1, "free_gb": 739.0, "total_gb": 1000.0},
        "battery": {"percent": 65.5, "plugged": False, "minutes_left": 159},
    }


def test_disk_percent_comes_from_total_and_free_never_the_d_percent_field():
    ps = FakePS()
    source = make_source(ps, clock=StepClock())
    metrics = source.poll()["payload"]["metrics"]
    # FakeDisk.percent says 1.7; total/free say 26.1.
    assert metrics["disk"]["percent"] == 26.1


def test_battery_is_omitted_when_the_machine_has_none():
    ps = FakePS()
    ps.battery = None
    source = make_source(ps, clock=StepClock())
    metrics = source.poll()["payload"]["metrics"]
    assert "battery" not in metrics


def test_battery_minutes_left_is_none_for_a_negative_secsleft():
    ps = FakePS()

    class NoEstimate:
        percent = 65.5
        power_plugged = False
        secsleft = -1  # psutil's POWER_TIME_UNKNOWN

    ps.battery = NoEstimate()
    source = make_source(ps, clock=StepClock())
    metrics = source.poll()["payload"]["metrics"]
    assert metrics["battery"]["minutes_left"] is None
    assert metrics["battery"]["percent"] == 65.5


def test_battery_plugged_is_true_for_a_charging_laptop():
    ps = FakePS()
    ps.battery = FakeBattery()
    ps.battery.power_plugged = True
    source = make_source(ps, clock=StepClock())
    metrics = source.poll()["payload"]["metrics"]
    assert metrics["battery"]["plugged"] is True


def test_network_is_omitted_on_the_first_poll_and_computed_from_deltas_on_the_second():
    clock = StepClock(1000.0)
    ps = FakePS()
    source = make_source(ps, clock=clock)
    assert "network" not in source.poll()["payload"]["metrics"]

    clock.now = 1005.0
    ps.net = FakeNet(sent=1_011_500, recv=3_250_000)
    metrics = source.poll()["payload"]["metrics"]
    assert metrics["network"] == {"down_bps": 250000.0, "up_bps": 2300.0}


def test_network_is_omitted_when_the_clock_delta_is_not_positive():
    clock = StepClock(1000.0)
    ps = FakePS()
    source = make_source(ps, clock=clock)
    source.poll()

    clock.now = 1000.0  # no time passed
    ps.net = FakeNet(sent=9_999_999, recv=9_999_999)
    metrics = source.poll()["payload"]["metrics"]
    assert "network" not in metrics


# --- failure handling ---


def test_a_raising_ps_function_becomes_an_error_event_not_an_exception():
    ps = FakePS()

    def boom():
        raise RuntimeError("sensors exploded")

    ps.virtual_memory = boom
    source = make_source(ps, clock=StepClock())
    result = source.poll()
    assert result == {"kind": "error", "payload": {"message": "sensors exploded"}}


def test_a_later_poll_recovers_after_an_error():
    ps = FakePS()

    class Flaky:
        fail = True

        def cpu_percent(self, interval):
            return 42.36

        def cpu_count(self):
            return 15

        def virtual_memory(self):
            if self.fail:
                raise ValueError("vm gone")
            return ps.virtual_memory()

        def disk_usage(self, path):
            return ps.disk_usage(path)

        def sensors_battery(self):
            return ps.sensors_battery()

        def net_io_counters(self):
            return ps.net_io_counters()

    flaky = Flaky()
    source = make_source(flaky, clock=StepClock())
    assert source.poll()["kind"] == "error"
    flaky.fail = False
    assert source.poll()["kind"] == "update"


# --- demo fixture (recipe step 6) ---


def test_demo_system_source_emits_the_real_payload_shape_and_steps_memory():
    from studio.sources.fixtures import DemoSystemSource

    clock = StepClock(1_758_000_000.0)
    source = DemoSystemSource(clock)
    assert (source.source_id, source.interval_seconds, source.stale_after) == (
        "system", 5, 30,
    )

    def metrics_at(tick: int) -> dict:
        clock.now = 1_758_000_000.0 + tick * 5
        result = source.poll()
        assert result["kind"] == "update"
        assert set(result["payload"]) == {"metrics"}
        return result["payload"]["metrics"]

    metrics = metrics_at(0)
    assert set(metrics) == {"cpu", "memory", "battery", "disk", "network"}
    assert set(metrics["cpu"]) == {"percent", "cores"}
    assert set(metrics["memory"]) == {"percent", "used_gb", "total_gb"}
    assert set(metrics["battery"]) == {"percent", "plugged", "minutes_left"}
    assert set(metrics["disk"]) == {"percent", "free_gb", "total_gb"}
    assert set(metrics["network"]) == {"down_bps", "up_bps"}

    percents = {metrics_at(tick)["memory"]["percent"] for tick in range(10)}
    # The demo must cross the 85 warn line so a viewer sees a color change.
    assert any(p > 85 for p in percents)
    assert any(p <= 85 for p in percents)
    assert len(percents) > 1


def test_demo_system_source_is_in_the_demo_list():
    from studio.sources.fixtures import DemoSystemSource, demo_sources

    sources = demo_sources()
    system = [s for s in sources if isinstance(s, DemoSystemSource)]
    assert len(system) == 1
    assert system[0].source_id == "system"


# --- display history (Observatory sparklines, 2026-12-07) --------------------


def test_history_appears_once_a_series_has_two_points():
    clock = StepClock(1000.0)
    ps = FakePS()
    source = make_source(ps, clock=clock)
    first = source.poll()["payload"]
    assert "history" not in first  # one sample cannot draw a trend

    clock.now = 1005.0
    ps.net = FakeNet(sent=1_011_500, recv=3_250_000)
    second = source.poll()["payload"]
    # CPU's first reading is withheld (the priming poll), so its series has
    # one point here and is not sent yet.
    assert second["history"] == {
        "memory": [90.0, 90.0],
        "disk": [26.1, 26.1],
        "battery": [65.5, 65.5],
    }

    clock.now = 1010.0
    ps.net = FakeNet(sent=1_023_000, recv=4_500_000)
    third = source.poll()["payload"]
    assert third["history"]["cpu"] == [42.4, 42.4]
    assert third["history"]["network"] == [250000.0, 250000.0]


def test_history_uses_the_numbers_the_tiles_show():
    source = make_source(clock=StepClock(1000.0))
    source.poll()  # primes CPU and records the other three
    for _ in range(2):
        history = source.poll()["payload"]["history"]
    assert history["cpu"] == [42.4, 42.4]  # _round1 of 42.36, not 42.36
    assert history["memory"] == [90.0, 90.0, 90.0]  # 90.04 rounded
    assert history["disk"] == [26.1, 26.1, 26.1]


def test_history_keeps_the_last_32_samples():
    clock = StepClock(1000.0)
    source = make_source(clock=clock)
    for _ in range(41):
        source.poll()
        clock.now += 5
    history = source.poll()["payload"]["history"]
    assert history
    assert all(len(values) == 32 for values in history.values())


def test_history_is_its_own_payload_key_not_part_of_metrics():
    source = make_source(clock=StepClock(1000.0))
    source.poll()
    payload = source.poll()["payload"]
    assert set(payload) == {"metrics", "history"}
    assert all("history" not in entry for entry in payload["metrics"].values())


def test_an_error_event_carries_no_history():
    ps = FakePS()

    def boom():
        raise RuntimeError("sensors exploded")

    ps.virtual_memory = boom
    source = make_source(ps, clock=StepClock(1000.0))
    assert source.poll() == {"kind": "error", "payload": {"message": "sensors exploded"}}

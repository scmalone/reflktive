"""Built-in system health source (U19): this Mac's own metrics via psutil.

CPU, memory, disk, battery and network rates, polled every 5 s. Tests
inject a fake `ps` object with the six functions used here and a fake
clock; nothing in this module touches real hardware except through the
default `psutil` import.

Two contracted traps live here. Disk percent is computed from total and
free, never `d.percent`: on APFS that field counts only the sealed system
volume (measured on this Mac at 1.7% against a real 26.1%). And `poll()`
never raises: any failure becomes an `error` event, so a broken sensor
degrades the widget instead of killing the poll thread's cadence.

Network rates are byte deltas between consecutive polls divided by the
clock delta, so they are omitted on the first poll (no previous sample)
and whenever the clock does not move forward. The source keeps no history:
payloads are single samples (owner decision 2A).
"""
from __future__ import annotations

import time

import psutil


def _round1(value: float) -> float:
    return round(value, 1)


class SystemSource:
    source_id = "system"
    interval_seconds = 5
    stale_after = 30

    def __init__(self, ps=None, clock=None):
        self._ps = ps if ps is not None else psutil
        self._clock = clock if clock is not None else time.time
        self._last_net: tuple[int, int, float] | None = None
        # Lazy first contact (contract, 2026-09-22): no psutil call before
        # the first poll(), which primes cpu_percent instead.
        self._primed = False

    def poll(self) -> dict:
        try:
            return {"kind": "update", "payload": {"metrics": self._metrics()}}
        except Exception as exc:
            return {"kind": "error", "payload": {"message": str(exc)}}

    def _metrics(self) -> dict:
        ps = self._ps
        now = self._clock()
        # psutil's first cpu_percent reading is meaningless (it measures since
        # the previous call, or process start); the first poll primes it and
        # reports no value, which the widget shows as an em dash.
        cpu = ps.cpu_percent(None)
        metrics = {
            "cpu": {
                "percent": _round1(cpu) if self._primed else None,
                "cores": ps.cpu_count(),
            },
        }
        self._primed = True
        vm = ps.virtual_memory()
        metrics["memory"] = {
            "percent": _round1(vm.percent),
            "used_gb": _round1(vm.used / 1e9),
            "total_gb": _round1(vm.total / 1e9),
        }
        d = ps.disk_usage("/")
        metrics["disk"] = {
            "percent": _round1((d.total - d.free) / d.total * 100),
            "free_gb": _round1(d.free / 1e9),
            "total_gb": _round1(d.total / 1e9),
        }
        b = ps.sensors_battery()
        if b is not None:
            secsleft = b.secsleft
            timed = (
                isinstance(secsleft, int)
                and not isinstance(secsleft, bool)
                and secsleft >= 0
            )
            metrics["battery"] = {
                "percent": _round1(b.percent),
                "plugged": b.power_plugged,
                # psutil signals "unknown"/"unlimited" with negative values.
                "minutes_left": secsleft // 60 if timed else None,
            }
        n = ps.net_io_counters()
        if self._last_net is not None:
            prev_sent, prev_recv, prev_at = self._last_net
            delta = now - prev_at
            if delta > 0:
                metrics["network"] = {
                    "down_bps": _round1((n.bytes_recv - prev_recv) / delta),
                    "up_bps": _round1((n.bytes_sent - prev_sent) / delta),
                }
        self._last_net = (n.bytes_sent, n.bytes_recv, now)
        return metrics

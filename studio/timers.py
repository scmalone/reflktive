"""Timer runtime (U23): countdown state for `timer` widgets, keyed by layout half.

A timer is the widget in one half of one saved layout, keyed
`"<slot>:<index>"` (layout 1-4, half 0-1). Its config is the widget's
settings merged over the spec defaults; a state remembers the config it was
started with, and any difference resets it to idle (owner decision 1A).
Times are wall-clock epoch seconds, so a running phase keeps its end time
across a restart and catches up at startup (2A).

Actions and `advance` are pure `(state, config, now)` functions. `TimerStore`
holds the states plus the latest toast notice and is the only part that
touches disk (`timers.json`, written atomically). No asyncio here: the
server calls `sync` from its scene tick and before every read.
"""
from __future__ import annotations

import json
import logging
import math
import time
from pathlib import Path
from typing import Callable

from studio.widget_specs import default_settings

logger = logging.getLogger(__name__)

STATUSES = ("idle", "running", "paused", "done")
PHASES = ("focus", "break")
SEPARATOR = "·"


def timer_config(settings: object) -> dict:
    """The eight timer settings merged over the spec defaults."""
    extra = settings if isinstance(settings, dict) else {}
    return default_settings("timer") | extra


def phase_seconds(config: dict, phase: str) -> float:
    minutes = config["breakMinutes"] if phase == "break" else config["minutes"]
    return minutes * 60


def rounds_of(config: dict) -> int:
    return max(1, int(config["rounds"]))


def format_seconds(seconds: float) -> str:
    """`M:SS` under an hour, `H:MM:SS` from an hour; seconds rounded up."""
    whole = max(0, math.ceil(round(seconds, 6)))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_duration(seconds: float) -> str:
    """Whole minutes as `5 min`, anything else as `M:SS`."""
    if seconds > 0 and seconds % 60 == 0:
        return f"{int(seconds // 60)} min"
    return format_seconds(seconds)


def done_text(config: dict) -> str:
    label = str(config["label"]).strip()
    return f"Timer done {SEPARATOR} {label}" if label else "Timer done"


def phase_text(config: dict, phase: str, round_: int) -> str:
    if phase == "break":
        return f"Break {SEPARATOR} {format_duration(phase_seconds(config, 'break'))}"
    return f"Focus {SEPARATOR} round {round_} of {rounds_of(config)}"


# --- pure state ---------------------------------------------------------------


def idle_state(config: dict) -> dict:
    return {"status": "idle", "phase": "focus", "round": 1, "config": config}


def _running(phase: str, round_: int, ends_at: float, config: dict) -> dict:
    return {"status": "running", "phase": phase, "round": round_, "ends_at": ends_at, "config": config}


def start(state: dict, config: dict, now: float) -> dict:
    status = state["status"]
    if status == "running":
        return state
    if status == "paused":
        return _running(state["phase"], state["round"], now + state["remaining"], config)
    return _running("focus", 1, now + phase_seconds(config, "focus"), config)


def pause(state: dict, config: dict, now: float) -> dict:
    if state["status"] != "running":
        return state
    return {
        "status": "paused", "phase": state["phase"], "round": state["round"],
        "remaining": max(0.0, state["ends_at"] - now), "config": config,
    }


def reset(state: dict, config: dict, now: float) -> dict:
    return idle_state(config)


ACTIONS: dict[str, Callable[[dict, dict, float], dict]] = {
    "start": start, "pause": pause, "reset": reset,
}


def _step(state: dict, config: dict, now: float) -> tuple[dict, tuple[str, float] | None]:
    if state["config"] != config:
        return idle_state(config), None
    status = state["status"]
    if status == "running" and now >= state["ends_at"]:
        ended = state["ends_at"]
        last_focus = state["phase"] == "focus" and state["round"] >= rounds_of(config)
        if not config["cycle"] or last_focus:
            done = {"status": "done", "phase": "focus", "round": state["round"], "done_at": ended, "config": config}
            return done, (done_text(config), ended) if config["toast"] else None
        if state["phase"] == "focus":
            phase, round_ = "break", state["round"]
        else:
            phase, round_ = "focus", state["round"] + 1
        length = phase_seconds(config, phase)
        if config["autoStart"]:
            nxt = _running(phase, round_, ended + length, config)
        else:
            nxt = {"status": "paused", "phase": phase, "round": round_, "remaining": length, "config": config}
        return nxt, (phase_text(config, phase, round_), ended) if config["toast"] else None
    if status == "done" and now >= state["done_at"] + config["doneMinutes"] * 60:
        return idle_state(config), None
    return state, None


def advance(state: dict | None, config: dict, now: float) -> tuple[dict, list[tuple[str, float]]]:
    """Apply every transition due by `now`, in order. Loops until nothing
    changes, so one call catches up across several phases after downtime.
    Each notice carries its transition time, not `now`."""
    current = idle_state(config) if state is None else state
    notices: list[tuple[str, float]] = []
    while True:
        nxt, notice = _step(current, config, now)
        if notice is not None:
            notices.append(notice)
        if nxt == current:
            return current, notices
        current = nxt


def view_of(state: dict, config: dict, now: float) -> dict:
    """What the renderer and the payloads need, for an advanced state."""
    status, phase = state["status"], state["phase"]
    if status == "running":
        seconds_left = max(0.0, state["ends_at"] - now)
    elif status == "paused":
        seconds_left = state["remaining"]
    elif status == "done":
        seconds_left = 0
    else:
        seconds_left = phase_seconds(config, "focus")
    return {
        "status": status,
        "phase": phase,
        "round": state["round"],
        "seconds_left": seconds_left,
        "total": phase_seconds(config, phase),
        "ends_at": state.get("ends_at"),
        "done_at": state.get("done_at"),
    }


def idle_view(config: dict) -> dict:
    return view_of(idle_state(config), config, 0.0)


def summary(view: dict) -> dict:
    """The small form the websocket payload and `/why` carry."""
    return {
        "status": view["status"],
        "phase": view["phase"],
        "round": view["round"],
        "seconds_left": max(0, math.ceil(round(view["seconds_left"], 6))),
    }


def _valid(entry: object) -> bool:
    if not isinstance(entry, dict) or not isinstance(entry.get("config"), dict):
        return False
    if entry.get("status") not in STATUSES or entry.get("phase") not in PHASES:
        return False
    round_ = entry.get("round")
    if isinstance(round_, bool) or not isinstance(round_, int) or round_ < 1:
        return False
    required = {"running": "ends_at", "paused": "remaining", "done": "done_at"}.get(entry["status"])
    if required is None:
        return True
    value = entry.get(required)
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


# --- store --------------------------------------------------------------------


class TimerStore:
    """Every timer's state plus the latest notice. `path=None` keeps it in
    memory only (tests)."""

    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time):
        self.path = path
        self.clock = clock
        self._states: dict[str, dict] = {}
        self._notice: tuple[str, float] | None = None

    def keys(self) -> list[str]:
        return sorted(self._states)

    def load(self) -> None:
        """Read `timers.json`. A missing file is empty; an unreadable file or
        an invalid entry is dropped with one warning each, never raised."""
        self._states = {}
        if self.path is None or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text())
            timers = data["timers"] if isinstance(data, dict) and data.get("version") == 1 else None
            if not isinstance(timers, dict):
                raise ValueError("expected {\"version\": 1, \"timers\": {...}}")
        except (OSError, ValueError, KeyError) as exc:
            logger.warning("ignoring unreadable %s: %s", self.path.name, exc)
            return
        for key, entry in timers.items():
            if _valid(entry):
                self._states[key] = entry
            else:
                logger.warning("dropping timer %r from %s: invalid entry", key, self.path.name)

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps({"version": 1, "timers": self._states}, indent=2) + "\n")
            tmp.replace(self.path)
        except OSError:
            logger.exception("could not save %s; timer state holds until restart", self.path.name)

    def _record(self, notices: list[tuple[str, float]]) -> None:
        for notice in notices:
            if self._notice is None or notice[1] >= self._notice[1]:
                self._notice = notice

    def control(self, key: str, action: str, config: dict) -> None:
        if action not in ACTIONS:
            raise ValueError(f"unknown timer action {action!r}")
        now = self.clock()
        state, notices = advance(self._states.get(key), config, now)
        self._record(notices)
        self._states[key] = ACTIONS[action](state, config, now)
        self._save()

    def sync(self, configs: dict[str, dict]) -> None:
        """`configs` maps every key that holds a timer widget now to its
        config. Other keys are forgotten; present ones advance to now."""
        now = self.clock()
        changed = False
        for key in [k for k in self._states if k not in configs]:
            del self._states[key]
            changed = True
        for key, state in list(self._states.items()):
            nxt, notices = advance(state, configs[key], now)
            self._record(notices)
            if nxt != state:
                self._states[key] = nxt
                changed = True
        if changed:
            self._save()

    def view(self, key: str, config: dict) -> dict:
        now = self.clock()
        state, _ = advance(self._states.get(key), config, now)
        return view_of(state, config, now)

    def notice(self, now: float, seconds: float) -> str | None:
        if self._notice is None:
            return None
        text, at = self._notice
        return text if now - at < seconds else None

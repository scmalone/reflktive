"""Display automation: which scene renders, chosen fresh on every call.

The decision ladder is fixed in this order so later packets slot tiers in
without redesign: `agent-waiting` interrupt (U13's event log claims it) >
`manual-override` (the owner's slot pin, held until "Resume automation") >
`rule-match` (rules in list order, first match wins) > `active-slot` (the
saved fallback slot). Only saved scenes are ever chosen: the owner's unsaved
draft is shown by the editor preview channel and never enters this ladder
(S01-preview removed `dirty-draft-hold`). Automation only chooses what
renders; it never touches the scene the owner edits.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Callable

from studio.ops import InvalidOpError
from studio.scene import Scene
from studio.sources.model import SOURCE_STATES, SourceSnapshot
from studio.store import NUM_SLOTS, SceneStore

logger = logging.getLogger(__name__)

# Tier ids in ladder order, both top tiers live: `agent-waiting` is claimed
# by U13's event log, `manual-override` by U9's pin.
TIER_AGENT_WAITING = "agent-waiting"
TIER_MANUAL_OVERRIDE = "manual-override"
TIER_RULE_MATCH = "rule-match"
TIER_ACTIVE_SLOT = "active-slot"

# The Studio settings home (U13): interrupt/toast behavior keys, read at
# startup from `settings.json`. The two on/off switches are also set live
# from the Console (`set_setting` + `save_settings`, 2026-09-22). Per-widget
# behavior settings stay in the U2 widget-settings schema.
DEFAULT_SETTINGS = {
    "toast_seconds": 30.0,
    "interrupt_clear_on_resume": True,
    "interrupt_dismissible": True,
    "interrupt_enabled": True,
    "toast_enabled": True,
    # U27: the service status headline overlay and its outage toast.
    "status_alert_enabled": True,
    "status_toast_enabled": True,
    # U28: the sports toast strip. The goal switch only ever affects Austin
    # FC matches (the Suns' score toasts are off in the source constant).
    "scores_goal_toast_enabled": True,
    "scores_final_toast_enabled": True,
}

_SETTING_TYPES = {
    "toast_seconds": "number",
    "interrupt_clear_on_resume": "boolean",
    "interrupt_dismissible": "boolean",
    "interrupt_enabled": "boolean",
    "toast_enabled": "boolean",
    "status_alert_enabled": "boolean",
    "status_toast_enabled": "boolean",
    "scores_goal_toast_enabled": "boolean",
    "scores_final_toast_enabled": "boolean",
}


def validate_setting(key: str, value: object) -> object:
    """One settings value checked the way `load_settings` checks it, or
    InvalidOpError naming what is wrong."""
    kind = _SETTING_TYPES.get(key)
    if kind is None:
        raise InvalidOpError(f"unknown setting {key!r}")
    if kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise InvalidOpError(f"setting {key!r} must be a number of seconds >= 0")
        return float(value)
    if not isinstance(value, bool):
        raise InvalidOpError(f"setting {key!r} must be true or false")
    return value


def save_settings(path: Path, settings: dict) -> None:
    """Write every known key atomically (a temp file, then rename), so a
    crash mid-write never leaves a half file for the next startup."""
    data = {key: settings[key] for key in DEFAULT_SETTINGS if key in settings}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)


def load_rules(path: Path | None) -> tuple[list[dict], list[str]]:
    """Parse the rules file into `(rules, warnings)`.

    Read once at startup, never watched. A missing file is simply no rules;
    an unreadable or misshapen file is ignored with one warning; a malformed
    rule is skipped with its own warning and never blocks the others. The
    parsed list holds only valid rules, in file order.
    """
    if path is None or not path.exists():
        return [], []
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return [], ["rules file ignored: not valid JSON"]
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        return [], ['rules file ignored: expected {"rules": [...]}']

    warnings: list[str] = []
    rules: list[dict] = []
    for index, entry in enumerate(data["rules"]):
        parsed = _parse_rule(entry)
        if isinstance(parsed, str):
            warnings.append(f"rule {index}: {parsed}")
        else:
            rules.append(parsed)
    return rules, warnings


DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _clock_minutes(value: object) -> int | None:
    """Minutes after midnight for a strict HH:MM string, or None."""
    if not isinstance(value, str) or len(value) != 5 or value[2] != ":":
        return None
    hours, minutes = value[:2], value[3:]
    if not (hours.isdigit() and minutes.isdigit()):
        return None
    hour, minute = int(hours), int(minutes)
    if hour > 23 or minute > 59:
        return None
    return hour * 60 + minute


def _parse_time_condition(raw: object) -> dict | str:
    """The parsed `if.time` object, or the reason it was skipped."""
    if not isinstance(raw, dict):
        return '"if.time" must be an object with "start" and "end"'
    extra = sorted(set(raw) - {"start", "end", "days"})
    if extra:
        return f'"if.time" has unknown keys: {", ".join(extra)}'
    start, end = raw.get("start"), raw.get("end")
    for name, value in (("start", start), ("end", end)):
        if _clock_minutes(value) is None:
            return f'"if.time.{name}" must be "HH:MM"'
    if start == end:
        return '"if.time.start" and "end" must differ'
    days = raw.get("days", list(DAY_NAMES))
    if not isinstance(days, list) or not days:
        return '"if.time.days" must be a non-empty list of day names'
    parsed_days: list[str] = []
    for day in days:
        if not isinstance(day, str) or day not in DAY_NAMES:
            return f'"if.time.days" must use: {", ".join(DAY_NAMES)}'
        if day in parsed_days:
            return f'"if.time.days" repeats {day}'
        parsed_days.append(day)
    return {"time": {"start": start, "end": end, "days": parsed_days}}


def _time_matches(condition: dict, moment: datetime) -> bool:
    """Whether local `moment` falls in the condition's window.

    Start is inclusive, end exclusive. A start later than the end is an
    overnight window; its `days` name the day the window starts, so a Friday
    22:00-06:00 window also covers Saturday morning.
    """
    start = _clock_minutes(condition["start"])
    end = _clock_minutes(condition["end"])
    if start is None or end is None or start == end:
        return False
    days = {DAY_NAMES.index(day) for day in condition.get("days", DAY_NAMES)}
    day = moment.weekday()
    minutes = moment.hour * 60 + moment.minute
    if start < end:
        return day in days and start <= minutes < end
    if minutes >= start:
        return day in days
    if minutes < end:
        return ((day - 1) % 7) in days
    return False


def _parse_rule(entry: object) -> dict | str:
    """One parsed rule, or the reason it was skipped.

    A rule's `if` is either a source condition (`source` and `state`) or a
    schedule condition (`time` with `start`, `end` and optional `days`).
    """
    if not isinstance(entry, dict):
        return "entry must be an object"
    extra = sorted(set(entry) - {"if", "show"})
    if extra:
        return f"unknown keys: {', '.join(extra)}"
    condition = entry.get("if")
    if not isinstance(condition, dict):
        return '"if" must be an object with "source" and "state", or with "time"'
    show = entry.get("show")
    if isinstance(show, bool) or not isinstance(show, int) or not 1 <= show <= NUM_SLOTS:
        return f'"show" must be a slot 1-{NUM_SLOTS}'
    if "time" in condition:
        extra = sorted(set(condition) - {"time"})
        if extra:
            return f'"if" has unknown keys: {", ".join(extra)}'
        parsed = _parse_time_condition(condition["time"])
        if isinstance(parsed, str):
            return parsed
        return {"if": parsed, "show": show}
    extra = sorted(set(condition) - {"source", "state"})
    if extra:
        return f'"if" has unknown keys: {", ".join(extra)}'
    source = condition.get("source")
    if not isinstance(source, str) or not source:
        return '"if.source" must be a non-empty string'
    state = condition.get("state")
    if state not in SOURCE_STATES:
        return f'"if.state" must be one of: {", ".join(SOURCE_STATES)}'
    return {"if": {"source": source, "state": state}, "show": show}


def load_settings(path: Path | None) -> dict:
    """Parse the settings file into a complete settings dict.

    Read once at startup, never watched; the same discipline as `load_rules`.
    A missing file is simply the defaults; malformed JSON or a wrong top-level
    shape is ignored with one warning via the module logger (a dict return has
    no warnings channel); an unknown key is ignored with one warning; a
    wrongly typed value keeps that key's default with one warning of its own.
    """
    settings = dict(DEFAULT_SETTINGS)
    if path is None or not path.exists():
        return settings
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        logger.warning("settings file ignored: not valid JSON")
        return settings
    if not isinstance(data, dict):
        logger.warning('settings file ignored: expected a JSON object')
        return settings

    unknown = sorted(set(data) - set(DEFAULT_SETTINGS))
    if unknown:
        logger.warning(
            "settings file ignored unknown keys: %s", ", ".join(unknown)
        )
    for key in sorted(set(data) & set(DEFAULT_SETTINGS)):
        value = data[key]
        if _SETTING_TYPES[key] == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                logger.warning(
                    'settings key "%s" ignored: must be a number of seconds',
                    key,
                )
            elif value < 0:
                logger.warning(
                    'settings key "%s" ignored: must be >= 0', key
                )
            else:
                settings[key] = float(value)
        else:
            if not isinstance(value, bool):
                logger.warning(
                    'settings key "%s" ignored: must be true or false', key
                )
            else:
                settings[key] = value
    return settings


class DisplayController:
    """Picks the displayed scene from the decision ladder.

    `rules` is the parsed rule list (see `load_rules`), `clock` an injected
    zero-arg float callable, and `snapshots` an optional injected lookup
    returning the current `{source_id: SourceSnapshot}` map — without it, no
    source rule can match. `local_time` maps a clock reading to local wall
    time for schedule rules (the default is `datetime.fromtimestamp`).
    `settings` is a dict as produced by `load_settings`; with none, the
    defaults apply. Evaluation is lazy: every `displayed_scene()` call
    recomputes and records the decision; `trace()` returns the last one.

    The agent-waiting interrupt tier (U13) is fed by `on_event`, wired as a
    registry subscriber. The registry keeps only each source's latest
    snapshot, so the controller keeps its own bounded event log: per
    `agent:*` source, the latest `(kind, at)` pair — latest meaning the
    greatest `at`; an event older than the stored one is ignored — plus the
    greatest `at` of any `done` across agent sources for the toast window.
    """

    def __init__(
        self,
        store: SceneStore,
        rules: list[dict],
        clock: Callable[[], float],
        *,
        snapshots: Callable[[], dict[str, SourceSnapshot]] | None = None,
        settings: dict | None = None,
        local_time: Callable[[float], datetime] | None = None,
    ):
        self.store = store
        self.rules = rules
        self.clock = clock
        self.snapshots = snapshots
        self._local_time = local_time or datetime.fromtimestamp
        # The owner's pinned slot (1-based) while manual override is active,
        # else None. Runtime state only: never a scene or slots.json change,
        # and it resets on restart to whatever automation decides.
        self._override_slot: int | None = None
        self.settings = dict(DEFAULT_SETTINGS)
        if settings:
            self.settings.update(settings)
        self._trace: dict = {
            "tier": None,
            "rule": None,
            "slot": None,
            "reason": "no decision made yet",
            "evaluated": [],
        }
        # Bounded event log: {source_id: (kind, at)} — one entry per agent
        # source, no history beyond the latest.
        self._agent_events: dict[str, tuple[str, float]] = {}
        self._last_done_at: float | None = None
        # Dismissals: {source_id: dismissed event `at`}. A newer waiting from
        # the same source (a greater `at`) re-claims.
        self._dismissed: dict[str, float] = {}

    # --- U13 event log (registry subscriber) ---

    def on_event(self, event, snapshot) -> None:
        """Registry subscriber: track the latest event per agent source."""
        if not event.source_id.startswith("agent:"):
            return
        stored = self._agent_events.get(event.source_id)
        if stored is not None and event.at < stored[1]:
            return  # out of order: older than the stored event
        self._agent_events[event.source_id] = (event.kind, event.at)
        if event.kind == "done" and (
            self._last_done_at is None or event.at > self._last_done_at
        ):
            self._last_done_at = event.at

    # --- U13 interrupt claim and toast window ---

    def _waiting_claims(
        self, snapshots: dict[str, SourceSnapshot]
    ) -> list[tuple[str, float]]:
        """The agent sources currently holding an unmuted `waiting`, as
        `(source_id, at)` pairs. A claim ends when a later event from the
        source supersedes the waiting (the log only keeps the latest), and —
        with the default `interrupt_clear_on_resume` — also when the source's
        snapshot state leaves `active` or expires (U21) while it waits."""
        claims: list[tuple[str, float]] = []
        if not self.settings["interrupt_enabled"]:
            return claims
        clear_on_resume = self.settings["interrupt_clear_on_resume"]
        for source_id, (kind, at) in self._agent_events.items():
            if kind != "waiting":
                continue
            dismissed_at = self._dismissed.get(source_id)
            if dismissed_at is not None and at <= dismissed_at:
                continue
            if clear_on_resume and self.snapshots is not None:
                snapshot = snapshots.get(source_id)
                if snapshot is not None and (snapshot.state != "active" or snapshot.expired):
                    continue
            claims.append((source_id, at))
        return claims

    def _snapshot_data(self, source_id: str) -> dict:
        if self.snapshots is None:
            return {}
        snapshot = self.snapshots().get(source_id)
        return snapshot.data if snapshot is not None else {}

    @staticmethod
    def _text(data: dict, key: str) -> str | None:
        value = data.get(key)
        return value if isinstance(value, str) and value else None

    def _session_label(self, source_id: str, data: dict) -> str:
        name = self._text(data, "session_name")
        return name if name else source_id

    def interrupt_notice(self) -> dict | None:
        """The winning waiting claim with its snapshot-declared identity, or
        None while no interrupt is claimed. With several waiting sessions the
        most recent `at` wins."""
        snapshots = self.snapshots() if self.snapshots is not None else {}
        claims = self._waiting_claims(snapshots)
        if not claims:
            return None
        source_id, _ = max(claims, key=lambda claim: claim[1])
        data = self._snapshot_data(source_id)
        return {
            "source": source_id,
            "session_name": self._text(data, "session_name"),
            "harness": self._text(data, "harness"),
            "model": self._text(data, "model"),
        }

    def interrupt_state(self) -> dict:
        """The `display.interrupt` payload: active claim, its source, and
        whether Studio allows dismissal at all."""
        notice = self.interrupt_notice()
        return {
            "active": notice is not None,
            "source": notice["source"] if notice else None,
            "dismissible": self.settings["interrupt_dismissible"],
        }

    def set_setting(self, key: str, value: object) -> None:
        """Apply one validated setting live (the Console switches)."""
        self.settings[key] = validate_setting(key, value)

    def dismiss(self, source_id: str) -> None:
        """Mute the current `waiting` of one source until a newer one arrives."""
        if not self.settings["interrupt_dismissible"]:
            raise InvalidOpError("the interrupt notice is not dismissible")
        snapshots = self.snapshots() if self.snapshots is not None else {}
        claims = dict(self._waiting_claims(snapshots))
        if source_id not in claims:
            raise InvalidOpError(f"no active waiting to dismiss for {source_id}")
        self._dismissed[source_id] = claims[source_id]

    @property
    def toast_active(self) -> bool:
        seconds = self.settings["toast_seconds"]
        if not self.settings["toast_enabled"] or self._last_done_at is None or seconds <= 0:
            return False
        return self.clock() - self._last_done_at < seconds

    def toast_notice(self) -> dict:
        """The `work-toast` render inputs: whether the window is open, and the
        finished session's name when its source still logs the done."""
        if not self.toast_active:
            return {"active": False, "session_name": None}
        for source_id, (kind, at) in self._agent_events.items():
            if kind == "done" and at == self._last_done_at:
                name = self._text(self._snapshot_data(source_id), "session_name")
                return {"active": True, "session_name": name}
        return {"active": True, "session_name": None}

    def displayed_scene(self) -> Scene:
        scene, trace = self._decide()
        self._trace = trace
        return scene

    def trace(self) -> dict:
        return self._trace

    @property
    def override_active(self) -> bool:
        return self._override_slot is not None

    @property
    def override_slot(self) -> int | None:
        """The pinned slot, or None while automation decides. Read-only."""
        return self._override_slot

    def show_slot(self, slot: int) -> None:
        """Pin the display to `slot` until `resume_automation`.

        Validates 1..4 exactly like the store does (a bool, non-int, or
        out-of-range slot raises before anything is pinned). The decision is
        evaluated immediately so the trace — and everything derived from it,
        like the ws payload — carries the override even while video playback
        means no render will happen.
        """
        self.store.slots_scene(slot)  # validates before any mutation
        self._override_slot = slot
        self.displayed_scene()

    def resume_automation(self) -> None:
        """Clear the override and re-evaluate, so the trace and payload
        describe whatever automation decides now."""
        self._override_slot = None
        self.displayed_scene()

    def _decide(self) -> tuple[Scene, dict]:
        # The interrupt tier sits above manual override in the ladder: while
        # it claims, the notice is the visible output regardless of override,
        # dirty draft, or rules. Its trace names the saved slot that wins
        # underneath, and why, so /why and the payload agree. When released,
        # the tier below reclaims on the next render.
        snapshots = self.snapshots() if self.snapshots is not None else {}
        scene, trace = self._decide_below_interrupt(snapshots)
        claims = self._waiting_claims(snapshots)
        if claims:
            source_id, _ = max(claims, key=lambda claim: claim[1])
            label = self._session_label(
                source_id, self._snapshot_data(source_id)
            )
            reason = f"{label} is waiting for input"
            others = len(claims) - 1
            if others:
                reason += f" (+{others} more waiting)"
            return scene, {
                "tier": TIER_AGENT_WAITING,
                "rule": None,
                "slot": trace["slot"],
                "reason": reason,
                "evaluated": [],
                "underlying": {
                    "tier": trace["tier"],
                    "rule": trace["rule"],
                    "reason": trace["reason"],
                },
            }
        return scene, trace

    def _decide_below_interrupt(self, snapshots) -> tuple[Scene, dict]:
        # The owner's pin outranks everything automation can decide.
        if self._override_slot is not None:
            return self.store.slots_scene(self._override_slot), {
                "tier": TIER_MANUAL_OVERRIDE,
                "rule": None,
                "slot": self._override_slot,
                "reason": "manual override",
                "evaluated": [],
            }

        evaluated: list[dict] = []
        live = snapshots
        moment = self._local_time(self.clock())
        for index, rule in enumerate(self.rules):
            condition = rule["if"]
            if "time" in condition:
                window = condition["time"]
                matched = _time_matches(window, moment)
                detail = (
                    f"{window['start']}-{window['end']} on "
                    f"{', '.join(window.get('days', DAY_NAMES))}"
                )
            else:
                snapshot = live.get(condition["source"])
                # An expired source (silent past stale_after, U21) matches no
                # rule, as the retired "stale" state did.
                matched = (
                    snapshot is not None
                    and not snapshot.expired
                    and snapshot.state == condition["state"]
                )
                detail = f"{condition['source']} is {condition['state']}"
            evaluated.append({"rule": index, "matched": matched})
            if matched:
                slot = rule["show"]
                reason = (
                    f"{detail} matches at {moment:%H:%M}; showing slot {slot}"
                    if "time" in condition
                    else f"{detail}; showing slot {slot}"
                )
                return self.store.slots_scene(slot), {
                    "tier": TIER_RULE_MATCH,
                    "rule": index,
                    "slot": slot,
                    "reason": reason,
                    "evaluated": evaluated,
                }
        return self.store.fallback_scene(), {
            "tier": TIER_ACTIVE_SLOT,
            "rule": None,
            "slot": self.store.active_slot,
            "reason": "no rule matched; showing the active slot",
            "evaluated": evaluated,
        }

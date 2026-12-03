"""Service status source (U27): Claude and OpenAI status pages, every 60 s.

`TRACKED` is the one place to change which services count (owner,
2026-09-27: Claude Code, Claude API, Codex API, CLI). Services are pinned
by component id: names are display labels only, and OpenAI publishes two
components both named `Login`. Thresholds and timings are constants here
too (owner 2A); the only live controls are the two Console switches in
`studio/display.py`.

The two feeds differ (live fetch 2026-09-27). Claude's `summary.json` is
real Statuspage: components plus open incidents that name the components
they hit. OpenAI's `summary.json` carries components only; its incidents
come from `incidents.json`, which has no component links, so a title is
tied to a tracked OpenAI service only when it names one (see
`_openai_title`). OpenAI's incidents are read only while a tracked OpenAI
service is down, and a failed incidents read only drops the title: the
component states decide whether the provider is failing.

The fetch is injected (`fetch(url, headers) -> (status, headers, body)`) so
tests feed synthetic JSON; nothing here is live-validated by a builder. A
provider that fails is data, not a source error: every poll is an
`update`, and the provider's last good service states stay in the payload
next to its `failing_since`, so the overlay can age or grey them
(`studio/service_alert.py`).
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Callable

PROVIDERS: tuple[dict, ...] = (
    {
        "id": "claude",
        "name": "Claude",
        "host": "status.claude.com",
        "summary": "https://status.claude.com/api/v2/summary.json",
        "incidents": None,
    },
    {
        "id": "openai",
        "name": "OpenAI",
        "host": "status.openai.com",
        "summary": "https://status.openai.com/api/v2/summary.json",
        "incidents": "https://status.openai.com/api/v2/incidents.json",
    },
)

TRACKED: tuple[dict, ...] = (
    {"provider": "claude", "id": "k8w3r06qmzrp", "label": "Claude API"},
    {"provider": "claude", "id": "yyzkbfz2thpt", "label": "Claude Code"},
    {"provider": "openai", "id": "01KMP3KP5MGE23B80K1EK4S8PV", "label": "Codex API"},
    {"provider": "openai", "id": "01KMKFAMWKNQ84Z1766MV08ZDE", "label": "CLI"},
)

# Words an OpenAI incident title must contain (whole word, any case) to
# attach to a tracked OpenAI service.
OPENAI_TITLE_WORDS = ("codex", "cli", "api")

SHOW_AT = "degraded"
TOAST_AT = "major"
RESOLVED_HOLD = 300
BADGE_AFTER = 300
UNKNOWN_AFTER = 900
PAGE_SECONDS = 10

USER_AGENT = "reflktive/0.1 (desk display; local)"
FETCH_TIMEOUT_SECONDS = 10
MAX_BODY_BYTES = 1024 * 1024
_MESSAGE_MAX_CHARS = 60

# Statuspage component status -> the five words the overlay draws.
# Anything unrecognized maps to degraded: never silently healthy.
STATES = {
    "operational": "operational",
    "degraded_performance": "degraded",
    "partial_outage": "partial",
    "major_outage": "major",
    "under_maintenance": "maintenance",
}
_CLOSED_INCIDENT = ("resolved", "postmortem")
# Worst first, as the overlay ranks them (`studio/service_alert.py`).
_SEVERITY = ("major", "partial", "degraded", "maintenance")
_OPENAI_WORDS = re.compile(
    r"\b(" + "|".join(re.escape(word) for word in OPENAI_TITLE_WORDS) + r")\b", re.IGNORECASE
)


class _ProviderError(Exception):
    pass


def _fetch(url: str, headers: dict) -> tuple[int, dict, bytes]:
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
            return response.status, dict(response.headers), response.read(MAX_BODY_BYTES + 1)
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), b""


def _message(exc: BaseException) -> str:
    if isinstance(exc, _ProviderError):
        return str(exc)
    if isinstance(exc, TimeoutError) or (
        isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError)
    ):
        return "timed out"
    detail = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    first = (str(detail).splitlines() or [type(exc).__name__])[0]
    text = f"fetch failed: {first}"
    return text if len(text) <= _MESSAGE_MAX_CHARS else text[: _MESSAGE_MAX_CHARS - 1] + "…"


def normalize_state(raw: object) -> str:
    return STATES.get(raw, "degraded") if isinstance(raw, str) else "degraded"


def _title(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text or None


def _open(incident: object) -> bool:
    return isinstance(incident, dict) and incident.get("status") not in _CLOSED_INCIDENT


def _created(incident: dict) -> float:
    try:
        parsed = datetime.fromisoformat(str(incident.get("created_at")).replace("Z", "+00:00"))
    except ValueError:
        return float("-inf")  # a missing or unreadable date sorts last
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _newest_first(incidents: list[dict]) -> list[dict]:
    return sorted(incidents, key=_created, reverse=True)


def _claude_title(summary: dict, component_id: str) -> str | None:
    incidents = [i for i in summary.get("incidents") or [] if _open(i)]
    for incident in _newest_first(incidents):
        ids = {c.get("id") for c in incident.get("components") or [] if isinstance(c, dict)}
        if component_id in ids:
            return _title(incident.get("name"))
    return None


def _openai_title(incidents: list[dict]) -> str | None:
    for incident in _newest_first([i for i in incidents if _open(i)]):
        title = _title(incident.get("name"))
        if title and _OPENAI_WORDS.search(title):
            return title
    return None


class ServiceStatusSource:
    source_id = "service_status"
    interval_seconds = 60
    stale_after = 300
    poll_timeout_seconds = 45  # three requests at 10 s each, with room

    def __init__(
        self,
        fetch: Callable[[str, dict], tuple[int, dict, bytes]] | None = None,
        clock: Callable[[], float] | None = None,
        providers: tuple[dict, ...] = PROVIDERS,
        tracked: tuple[dict, ...] = TRACKED,
    ):
        # Lazy first contact: store dependencies only, fetch in poll().
        self._fetch = fetch if fetch is not None else _fetch
        self._clock = clock if clock is not None else time.time
        self._providers = providers
        self._tracked = tracked
        self._memory: dict[str, dict] = {
            p["id"]: {
                "services": None,
                "failing_since": None,
                "alert_since": None,
                "major_since": None,
                "resolved_at": None,
                "resolved_title": None,
                "last_title": None,
            }
            for p in providers
        }

    def poll(self) -> dict:
        now = self._clock()
        providers: dict[str, dict] = {}
        for provider in self._providers:
            memory = self._memory[provider["id"]]
            try:
                services = self._read(provider)
            except Exception as exc:
                memory["failing_since"] = memory["failing_since"] or now
                error = _message(exc)
                ok = False
            else:
                memory["failing_since"] = None
                self._advance(memory, services, now)
                error = None
                ok = True
            providers[provider["id"]] = {
                "name": provider["name"],
                "host": provider["host"],
                "ok": ok,
                "error": error,
                "failing_since": memory["failing_since"],
                "alert_since": memory["alert_since"],
                "major_since": memory["major_since"],
                "resolved_at": memory["resolved_at"],
                "resolved_title": memory["resolved_title"],
                "services": [dict(s) for s in memory["services"] or []],
            }
        return {"kind": "update", "payload": {"providers": providers}}

    def _get_json(self, url: str) -> dict:
        status, _headers, body = self._fetch(url, {"User-Agent": USER_AGENT, "Accept": "application/json"})
        if status != 200:
            raise _ProviderError(f"HTTP {status}")
        if len(body) > MAX_BODY_BYTES:
            raise _ProviderError("response over 1 MB")
        try:
            data = json.loads(body)
        except (ValueError, UnicodeDecodeError) as exc:
            raise _ProviderError("unreadable status JSON") from exc
        if not isinstance(data, dict):
            raise _ProviderError("unreadable status JSON")
        return data

    def _read(self, provider: dict) -> list[dict]:
        summary = self._get_json(provider["summary"])
        components = summary.get("components")
        if not isinstance(components, list):
            raise _ProviderError("no components in status JSON")
        by_id = {c.get("id"): c for c in components if isinstance(c, dict)}
        openai_title = None
        if provider["incidents"] and any(
            normalize_state(by_id.get(t["id"], {}).get("status")) != "operational"
            for t in self._tracked if t["provider"] == provider["id"]
        ):
            # Titles only matter while a tracked service is down, and a
            # failed incidents read costs only the title: the component
            # states above are still good, so the provider is not failing.
            try:
                incidents = self._get_json(provider["incidents"]).get("incidents")
            except Exception:
                incidents = None
            if isinstance(incidents, list):
                openai_title = _openai_title(incidents)
        services = []
        for tracked in self._tracked:
            if tracked["provider"] != provider["id"]:
                continue
            component = by_id.get(tracked["id"])
            state = normalize_state(component.get("status")) if component else "degraded"
            if state == "operational":
                title = None
            elif provider["incidents"]:
                title = openai_title
            else:
                title = _claude_title(summary, tracked["id"])
            services.append({"label": tracked["label"], "state": state, "title": title})
        return services

    @staticmethod
    def _advance(memory: dict, services: list[dict], now: float) -> None:
        alerting = [s for s in services if s["state"] != "operational"]
        if alerting:
            if memory["alert_since"] is None:
                memory["alert_since"] = now
                memory["last_title"] = None
            memory["resolved_at"] = None
            memory["resolved_title"] = None
            # The resolved line names the incident the headline showed: the
            # worst service's title (the overlay's kicker rule), else keep the
            # last real title seen during this alert, a label only if none.
            worst = min(alerting, key=lambda s: _SEVERITY.index(s["state"]))
            if worst["title"]:
                memory["last_title"] = worst["title"]
            elif memory["last_title"] is None:
                memory["last_title"] = worst["label"]
        elif memory["alert_since"] is not None:
            memory["alert_since"] = None
            memory["resolved_at"] = now
            memory["resolved_title"] = memory["last_title"]
        if any(s["state"] == TOAST_AT for s in services):
            memory["major_since"] = memory["major_since"] or now
        else:
            memory["major_since"] = None
        memory["services"] = services

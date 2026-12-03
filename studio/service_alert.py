"""Service status overlay (U27): what the right-half headline and the
outage toast show, from the `service_status` payload and a clock.

Pure functions, no I/O. Alert-only by design (owner, 2026-09-27): a
healthy payload draws nothing. `alert_view` returns one page per provider
that has something to say, most severe first; `overlay_html` renders the
page wall-clock paging picks; `toast_text` is the red strip's text while a
major outage is new. The overlay sits on the U13 toast/interrupt layer in
`studio/server.py`; the ladder and rules do not change (owner 1A).
"""
from __future__ import annotations

import html
import math

from studio.sources.service_status import (
    BADGE_AFTER,
    PAGE_SECONDS,
    RESOLVED_HOLD,
    UNKNOWN_AFTER,
)

WORDS = {
    "major": "Major outage",
    "partial": "Partial outage",
    "degraded": "Degraded",
    "maintenance": "Maintenance",
}
TONES = {"major": "major", "partial": "warn", "degraded": "warn", "maintenance": "maint"}
# Worst first: the kicker names the worst service; pages sort by it too.
SEVERITY = ("major", "partial", "degraded", "maintenance")


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def age_text(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds < 60:
        return "now"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest} min" if rest else f"{hours} h"


def _services(provider: dict) -> list[dict]:
    services = provider.get("services")
    if not isinstance(services, list):
        return []
    return [
        s for s in services
        if isinstance(s, dict) and isinstance(s.get("label"), str) and isinstance(s.get("state"), str)
    ]


def _host(provider: dict, provider_id: str) -> str:
    host = provider.get("host")
    return host if isinstance(host, str) and host else provider_id


def _name(provider: dict, provider_id: str) -> str:
    name = provider.get("name")
    return name if isinstance(name, str) and name else provider_id


def _rank(state: str) -> int:
    return SEVERITY.index(state) if state in SEVERITY else SEVERITY.index("degraded")


def _alert_page(provider_id: str, provider: dict, alerting: list[dict], now: float) -> dict:
    worst = min(alerting, key=lambda s: _rank(s["state"]))
    state = worst["state"] if worst["state"] in SEVERITY else "degraded"
    title = worst.get("title") if isinstance(worst.get("title"), str) and worst.get("title") else None
    parts = []
    since = _number(provider.get("alert_since"))
    if since is not None:
        parts.append(age_text(now - since))
    others = [s["label"] for s in alerting if s is not worst]
    if others:
        parts.append("also " + ", ".join(others))
    badge = None
    failing = _number(provider.get("failing_since"))
    if failing is not None and now - failing >= BADGE_AFTER:
        badge = f"{int((now - failing) // 60)} min old"
    return {
        "rank": _rank(state),
        "tone": TONES[state],
        "kicker": worst["label"],
        "word": WORDS[state],
        "title": title or f"See {_host(provider, provider_id)}",
        "meta": " · ".join(parts),
        "badge": badge,
    }


def alert_view(payload: object, now: float, updated_at: float | None = None) -> list[dict] | None:
    """The overlay's pages, most severe first, or None when there is
    nothing to show (every tracked service healthy and nothing held).

    `updated_at` is when the payload arrived. A source silent for
    `BADGE_AFTER` or longer (its poller stopped or hung, so no failed poll
    ever lands) counts as failing since then, so the same badge and unknown
    rules apply as for a provider that answers with errors."""
    if not isinstance(payload, dict) or not isinstance(payload.get("providers"), dict):
        return None
    silent_since = None
    if updated_at is not None and now - updated_at >= BADGE_AFTER:
        silent_since = updated_at
    alerts, unknown, resolved = [], [], []
    for provider_id, provider in payload["providers"].items():
        if not isinstance(provider, dict):
            continue
        services = _services(provider)
        alerting = [s for s in services if s["state"] != "operational"]
        failing = _number(provider.get("failing_since"))
        if silent_since is not None and (failing is None or silent_since < failing):
            failing = silent_since
            provider = {**provider, "failing_since": failing}
        failing_for = now - failing if failing is not None else None
        if alerting:
            alerts.append(_alert_page(provider_id, provider, alerting, now))
        elif failing_for is not None and failing_for >= UNKNOWN_AFTER:
            unknown.append({
                "tone": "unknown",
                "kicker": _name(provider, provider_id),
                "word": "Status unknown",
                "title": f"Can't reach {_host(provider, provider_id)}",
                "meta": age_text(failing_for),
                "badge": None,
            })
        else:
            at = _number(provider.get("resolved_at"))
            if at is not None and 0 <= now - at < RESOLVED_HOLD:
                title = provider.get("resolved_title")
                if not isinstance(title, str) or not title:
                    title = services[0]["label"] if services else _name(provider, provider_id)
                resolved.append({
                    "tone": "resolved",
                    "kicker": _name(provider, provider_id),
                    "word": "Resolved",
                    "title": title,
                    "meta": f"{age_text(now - at)} ago" if now - at >= 60 else "just now",
                    "badge": None,
                })
    alerts.sort(key=lambda page: page.pop("rank"))
    pages = alerts + unknown + resolved
    return pages or None


def page_for(pages: list[dict], now: float) -> dict:
    return pages[math.floor(now / PAGE_SECONDS) % len(pages)]


def overlay_html(payload: object, now: float, updated_at: float | None = None) -> str:
    pages = alert_view(payload, now, updated_at)
    if not pages:
        return ""
    page = page_for(pages, now)
    esc = html.escape
    badge = f'<div class="state-pill status-badge">{esc(page["badge"])}</div>' if page["badge"] else ""
    meta = f'<div class="status-meta">{esc(page["meta"])}</div>' if page["meta"] else ""
    return (
        f'<div class="status-alert tone-{page["tone"]}">{badge}'
        f'<div class="status-kicker">{esc(page["kicker"])}</div>'
        f'<div class="status-word">{esc(page["word"])}</div>'
        f'<div class="status-title">{esc(page["title"])}</div>'
        f"{meta}</div>"
    )


def toast_text(payload: object, now: float, seconds: float) -> str | None:
    """The outage toast while a major outage is newer than the toast
    window: `<label> · major outage · <title>`, title omitted when None."""
    if not isinstance(payload, dict) or not isinstance(payload.get("providers"), dict):
        return None
    for provider in payload["providers"].values():
        if not isinstance(provider, dict):
            continue
        since = _number(provider.get("major_since"))
        if since is None or not 0 <= now - since < seconds:
            continue
        for service in _services(provider):
            if service["state"] == "major":
                title = service.get("title")
                parts = [service["label"], "major outage"]
                if isinstance(title, str) and title:
                    parts.append(title)
                return " · ".join(parts)
    return None

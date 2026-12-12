"""AI usage widget (U11): one SVG ring per provider window.

Rings come from the render context (`context.sources["ai_usage"].data
["rings"]`, mapped by the usage source) — NOT through the settings merge:
`rings` is not a setting, so the dispatch passes the context and the widget
computes its own settings (the `label` kicker). With no context or no
snapshot the widget renders only its stable chrome; U4's state treatment
covers the missing-data states. An `error` snapshot (fail-closed: it never
carries rings) additionally renders an explicit "Usage unavailable" line
under the kicker. Source data is untrusted: only rings with
a numeric percent in 0..100 render, and every text value is escaped or
reduced to a CSS-safe identifier.
"""
from __future__ import annotations

import html
import math
import re

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.widget_specs import default_settings
from studio.widgets.frame import age_text, count_text, frame

_RING_RADIUS = 42
_CIRCUMFERENCE = 2 * math.pi * _RING_RADIUS
_FALLBACK_COLOR = "#8b96a5"
_RINGS_PER_PAGE = 2
_DEFAULT_LABEL = "Usage"


def render_ai_usage(region: Region, context: RenderContext | None = None) -> str:
    settings = default_settings("ai_usage") | region.settings
    rings = _rings_from_context(context)
    total = len(rings)
    kicker = html.escape(settings["label"])
    # U21: more than two rings page two at a time on the wall clock (the
    # system_health pattern), a clean cut with no transition.
    pages = math.ceil(len(rings) / _RINGS_PER_PAGE)
    page = 0
    if pages > 1:
        page = int(context.now // settings["pageSeconds"]) % pages
        rings = rings[page * _RINGS_PER_PAGE:(page + 1) * _RINGS_PER_PAGE]
    # 2026-10-20 sitting: the page names its provider(s) once, in place of
    # the "Usage · page n of m" line; a label the owner customized is kept.
    if rings and settings["label"] == _DEFAULT_LABEL:
        kicker = html.escape(" · ".join(_provider_names(rings)))
    cells = "".join(_ring_svg(ring) for ring in rings)
    # U14 fail-closed text: an error snapshot never carries rings, so the
    # card says so explicitly instead of leaving only the dimmed kicker.
    # Rings in any state own the card; with no snapshot U4 owns the state.
    unavailable = (
        '          <div class="usage-unavailable">Usage unavailable</div>\n'
        if _snapshot_state(context) == "error" and not rings
        else ""
    )
    body = (
        f'<div class="w-inner mode-{region.sizeMode} usage-fill">'
        f'<div class="usage-card">\n'
        f'          <div class="usage-kicker">{kicker}</div>\n'
        f"{unavailable}"
        f'          <div class="usage-rings">{cells}</div>\n'
        f"        </div></div>"
    )
    snapshot = _snapshot(context)
    # No page counter: the kicker names the providers instead (2026-10-20
    # sitting), and paging is a clean cut.
    meta = "Current allowance used"
    foot_left = (
        age_text(context.now, snapshot.updated_at)
        if snapshot is not None
        else "No readings yet"
    )
    return frame(
        body,
        title="AI usage",
        meta=meta,
        foot_left=foot_left,
        foot_right=count_text(total, "provider") if total else "",
    )


def _provider_names(rings: list[dict]) -> list[str]:
    names: list[str] = []
    for ring in rings:
        name = ring["provider"].strip().capitalize()
        if name not in names:
            names.append(name)
    return names


def _snapshot(context: RenderContext | None):
    return context.sources.get("ai_usage") if context is not None else None


def _snapshot_state(context: RenderContext | None) -> str | None:
    snapshot = _snapshot(context)
    return None if snapshot is None else snapshot.state


def _rings_from_context(context: RenderContext | None) -> list[dict]:
    if context is None:
        return []
    snapshot = context.sources.get("ai_usage")
    if snapshot is None:
        return []
    rings = snapshot.data.get("rings")
    if not isinstance(rings, list):
        return []
    return [ring for ring in rings if _usable(ring)]


def _usable(ring: object) -> bool:
    return (
        isinstance(ring, dict)
        and isinstance(ring.get("provider"), str)
        and isinstance(ring.get("label"), str)
        and _percent(ring) is not None
    )


def _percent(ring: dict) -> float | None:
    percent = ring.get("percent")
    if isinstance(percent, bool) or not isinstance(percent, (int, float)):
        return None
    if not math.isfinite(percent) or not 0 <= percent <= 100:
        return None
    return float(percent)


def _css_provider(raw: str) -> str:
    # The provider name reaches a CSS custom-property reference, so reduce
    # it to a safe identifier; unknown providers fall back to the gray.
    safe = re.sub(r"[^a-z0-9_-]", "", raw.lower())
    return safe or "unknown"


def _ring_svg(ring: dict) -> str:
    percent = _percent(ring)
    provider = _css_provider(ring["provider"])
    label = html.escape(ring["label"])
    value = format(percent, "g")
    dash = percent / 100 * _CIRCUMFERENCE
    return (
        f'<svg class="usage-ring" viewBox="0 0 100 100" role="img" '
        f'aria-label="{html.escape(ring["provider"])} {label}">'
        f'<circle class="usage-ring-track" cx="50" cy="50" r="{_RING_RADIUS}"/>'
        f'<circle class="usage-ring-arc" cx="50" cy="50" r="{_RING_RADIUS}" '
        f'stroke-dasharray="{dash:.2f} {_CIRCUMFERENCE:.2f}" '
        f'style="stroke:var(--ring-{provider}, {_FALLBACK_COLOR})" '
        f'transform="rotate(-90 50 50)"/>'
        f'<text class="usage-ring-label" x="50" y="36">{label}</text>'
        f'<text class="usage-ring-value" x="50" y="64">{value}</text>'
        f"</svg>"
    )

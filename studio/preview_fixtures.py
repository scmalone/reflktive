"""S10 synthetic widget-state preview fixtures.

Checked-in, explicitly synthetic payloads for the owner-approved initial
kind/state matrix (``docs/design/widget-preview-support.md``, 2026-10-19):
nine initial rows across ``system_health``, ``sessions``, ``ai_usage`` and ``news``,
plus nine Weather examples requested in the October 27 acceptance feedback.

Nothing here reads the live source registry, a poll, a file, a URL or the
request body. The fixtures are the only data a preview frame can contain,
and they are scoped to the selected widget: the caller composes one region,
never the rest of the scene. The selected draft's region settings are copied
in by the caller and never overridden; ``threshold_alert`` and the sessions
row limit are derived from those settings, not from constants here.

The payload shapes mirror the production widgets (``studio/widgets/*``) and
the existing ``studio/sources/fixtures.py`` demo sources, but the values are
frozen copies so a preview never depends on a source's clock or a network
poll. Where the S04 audit pinned a demo source at step 0, the values below
are that step's output; the hand-written rows are the invented values listed
in the support matrix's fixture definitions.
"""
from __future__ import annotations

from dataclasses import dataclass

from studio.scene import Canvas, Region, Split
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot
from studio.widget_specs import default_settings

# One pinned clock for every fixture. It is deliberately a multiple of the
# widget paging periods (10 s for ai_usage and system_health, 15 s for the
# news focus rotation) so the frame is deterministic: ai_usage page 1 of 2,
# system_health page 1 of 1, news story 1 of 8.
PREVIEW_NOW = 1_000_080.0

# The initial subset plus October 27 Weather states. Names are an allowlist; anything
# else is rejected rather than mapped onto an invented generic state.
KIND_STATES: dict[str, tuple[str, ...]] = {
    "system_health": ("normal", "threshold_alert", "unavailable"),
    "sessions": ("normal", "unavailable"),
    "ai_usage": ("normal", "error"),
    "news": ("normal", "error"),
    "weather": ("day", "night", "rain", "snow", "thunderstorm", "stale", "error", "unavailable", "incomplete_forecast"),
}

SUPPORTED_KINDS = tuple(KIND_STATES)


class UnsupportedPreview(ValueError):
    """The kind or kind/state pair is not in the owner-approved matrix."""


class PreviewUnavailable(ValueError):
    """The pair is supported, but this draft's own settings make it
    unreachable. The caller reports it; it never edits the settings."""


@dataclass(frozen=True)
class PreviewSpec:
    kind: str
    state: str
    fixture: str
    region: Region
    context: RenderContext
    width: int
    height: int
    width_percent: int


# --- system_health -----------------------------------------------------------

# Demo-SystemSource at a pinned step 0 (`studio/sources/fixtures.py`).
_SYSTEM_NORMAL = {
    "metrics": {
        "cpu": {"percent": 30, "cores": 15},
        "memory": {"percent": 70, "used_gb": 22.4, "total_gb": 32.0},
        "battery": {"percent": 65, "plugged": False, "minutes_left": 159},
        "disk": {"percent": 26.1, "free_gb": 690.2, "total_gb": 994.7},
        "network": {"down_bps": 1_250_000.0, "up_bps": 2_300.0},
    },
    # Synthetic trend lines for the preview only; the live source sends its
    # own 32-sample history.
    "history": {
        "cpu": [22, 27, 31, 28, 34, 30],
        "memory": [66, 67, 68, 68, 69, 70],
        "battery": [66, 66, 65, 65, 65, 65],
        "disk": [26.1, 26.1, 26.1, 26.1, 26.1, 26.1],
        "network": [900000, 1100000, 980000, 1400000, 1200000, 1250000],
    },
}

# The S04 hand fixture's network values; no threshold applies to it.
_NETWORK_ALERT = {"down_bps": 912_000_000.0, "up_bps": 48_000_000.0}
_SYSTEM_METRIC_NAMES = ("cpu", "memory", "battery", "disk", "network")


def _system_snapshot(data: dict, *, state: str = "active", error: str | None = None):
    return SourceSnapshot(
        source_id="system",
        state=state,
        data=data,
        updated_at=None if state == "unavailable" else PREVIEW_NOW - 5,
        error=error,
    )


def _enabled_metrics(settings: dict) -> list[str]:
    """The draft's `metrics` setting, split and filtered exactly like
    `studio.widgets.system_health._metric_names` (unknown names and repeats
    are dropped)."""
    names: list[str] = []
    for part in str(settings.get("metrics", "")).split(","):
        name = part.strip()
        if name in _SYSTEM_METRIC_NAMES and name not in names:
            names.append(name)
    return names


def _threshold_level(name: str, percent: float, settings: dict) -> str:
    """Mirror of `studio.widgets.system_health._level` for one value."""
    if name == "network":
        return "ok"
    if name == "battery":
        if percent <= settings["batteryCrit"]:
            return "crit"
        if percent <= settings["batteryWarn"]:
            return "warn"
        return "ok"
    if percent >= settings[f"{name}Crit"]:
        return "crit"
    if percent >= settings[f"{name}Warn"]:
        return "warn"
    return "ok"


def _threshold_value(name: str, target: str, settings: dict) -> float:
    """A synthetic percentage that targets `target` against this draft's
    thresholds, capped to 0..100. "crit" and "warn" sit exactly at the
    draft's own line; "ok" sits just inside it."""
    if target == "crit":
        value = settings[f"{name}Crit"]
    elif target == "warn":
        value = settings[f"{name}Warn"]
    elif name == "battery":
        value = min(100, settings["batteryWarn"] + 1)
    else:
        value = max(0, settings[f"{name}Warn"] - 1)
    return float(min(100, max(0, value)))


def _metric_payload(name: str, percent: float, level: str) -> dict:
    if name == "cpu":
        return {"percent": percent, "cores": 15}
    if name == "memory":
        return {
            "percent": percent,
            "used_gb": round(percent * 0.32, 1),
            "total_gb": 32.0,
        }
    if name == "battery":
        minutes = 12 if level == "crit" else 45 if level == "warn" else 159
        return {"percent": percent, "plugged": False, "minutes_left": minutes}
    if name == "disk":
        return {
            "percent": percent,
            "free_gb": round((100 - percent) / 100 * 994.7, 1),
            "total_gb": 994.7,
        }
    return dict(_NETWORK_ALERT)


def _threshold_alert_data(region: Region) -> dict:
    """Amber and red tiles derived from the draft's own warn/crit settings.

    The widget paints `warn` at `>= warn` (battery: `<= warn`) and `crit` at
    `>= crit` (battery: `<= crit`), so the values are the draft's own lines,
    never a fixed 97/88/8/96 set. If those lines cannot produce both a warn
    and a crit tile (only one thresholded metric enabled, no metrics, or a
    warn line that is not distinct from the crit line), the state is
    unavailable for these settings rather than silently editing them.
    """
    settings = default_settings("system_health") | region.settings
    names = _enabled_metrics(settings)
    thresholded = [name for name in names if name != "network"]

    warn_name = next(
        (
            name
            for name in thresholded
            if _threshold_level(name, _threshold_value(name, "warn", settings), settings)
            == "warn"
        ),
        None,
    )
    crit_name = next(
        (
            name
            for name in thresholded
            if name != warn_name
            and _threshold_level(name, _threshold_value(name, "crit", settings), settings)
            == "crit"
        ),
        None,
    )
    if warn_name is None or crit_name is None:
        raise PreviewUnavailable(
            "threshold_alert is unavailable for these settings: the draft's "
            "metrics and thresholds cannot show both a warning and a critical tile"
        )

    metrics = {}
    for name in names:
        if name == "network":
            metrics[name] = _metric_payload(name, 0.0, "ok")
            continue
        target = "warn" if name == warn_name else "crit" if name == crit_name else "ok"
        percent = _threshold_value(name, target, settings)
        metrics[name] = _metric_payload(name, percent, target)
    return {"metrics": metrics}


# --- sessions ----------------------------------------------------------------

# The S04 hand fixture: one row in each of the four statuses, invented names.
_SESSIONS_ROWS = (
    {
        "harness": "claude-code",
        "session_name": "Fix widget fixtures",
        "status": "waiting on input",
        "updated_at": PREVIEW_NOW - 60,
    },
    {
        "harness": "codex",
        "session_name": "Port renderer tests",
        "status": "working",
        "updated_at": PREVIEW_NOW - 120,
    },
    {
        "harness": "zcode",
        "session_name": "Docs pass",
        "status": "done",
        "updated_at": PREVIEW_NOW - 300,
    },
    {
        "harness": "pi",
        "session_name": "Scratch",
        "status": "ended",
        "updated_at": PREVIEW_NOW - 600,
    },
)


# --- ai_usage ----------------------------------------------------------------

# Demo-AiUsageSource at a pinned step 0.
_AI_USAGE_RINGS = (
    {"provider": "codex", "window": "five_hour", "label": "5h", "percent": 0},
    {"provider": "codex", "window": "seven_day", "label": "7d", "percent": 35},
    {"provider": "claude", "window": "five_hour", "label": "5h", "percent": 62},
    {"provider": "claude", "window": "balance", "label": "Balance", "percent": 80},
)


# --- news --------------------------------------------------------------------

# Demo-NewsSource's eight synthetic stories with the pinned clock in place of
# "now - age". No fetched feed, no real headline.
_NEWS_STORIES = tuple(
    {
        "feed": feed,
        "source": source,
        "title": title,
        "summary": summary,
        "published": PREVIEW_NOW - age,
    }
    for feed, source, title, summary, age in (
        ("ars", "Ars Technica", "Demo lab builds a quieter desk fan",
         "It runs at half the noise of last year's model.", 120),
        ("electrek", "Electrek", "Demo EV maker trims its long-range sedan price",
         "The cut applies to cars already on dealer lots.", 900),
        ("ars", "Ars Technica", "Demo study finds tabs stay open for weeks", None, 3 * 3600),
        ("electrek", "Electrek",
         "Demo charging network adds two hundred stalls along the northern corridor this autumn",
         "Most of the new stalls are rated for high power.", 5 * 3600),
        ("ars", "Ars Technica", "Demo probe sends its first clear photos",
         "Engineers say the camera survived the long cruise.", 9 * 3600),
        ("electrek", "Electrek", "Demo e-bike brand recalls a batch of chargers",
         "Owners can request a free replacement online.", 20 * 3600),
        ("ars", "Ars Technica", "Demo browser ships a smaller download",
         "The installer lost a third of its size.", 30 * 3600),
        ("electrek", "Electrek", "Demo utility pilots home battery sharing",
         "A few hundred homes signed up in the first week.", 2 * 86400),
    )
)
_NEWS_ERROR_TEXT = "all feeds failed: timed out"


# --- dispatch ----------------------------------------------------------------


def _context(source_id: str, snapshot: SourceSnapshot) -> RenderContext:
    return RenderContext(now=PREVIEW_NOW, sources={source_id: snapshot}, timers={})


def _size(
    width_percent: int,
    canvas: Canvas | None = None,
    split: Split | None = None,
) -> tuple[int, int]:
    canvas = canvas if canvas is not None else Canvas()
    split = split if split is not None else Split()
    if width_percent >= 100:
        return canvas.width, canvas.height
    return max(1, round(canvas.width * split.percent / 100)), canvas.height


def build_preview(
    region: Region,
    state: str,
    width_percent: int,
    *,
    canvas: Canvas | None = None,
    split: Split | None = None,
) -> PreviewSpec:
    """The synthetic frame for `region`'s widget in `state`, at the region's
    real content size. Raises `UnsupportedPreview` for a pair outside the
    allowlist and `PreviewUnavailable` when the draft's settings make the
    pair unreachable. The region is used exactly as the draft carries it:
    settings and fallback are read, never edited. `canvas` and `split` are
    the draft's own values (S10-005), so a non-default draft renders at its
    real panel size instead of a constructor default."""
    kind = region.widget
    if kind not in KIND_STATES:
        raise UnsupportedPreview(
            f"widget kind {kind!r} has no preview states; supported kinds: "
            f"{', '.join(SUPPORTED_KINDS)}"
        )
    if state not in KIND_STATES[kind]:
        raise UnsupportedPreview(
            f"state {state!r} is not supported for {kind}; supported states: "
            f"{', '.join(KIND_STATES[kind])}"
        )

    width, height = _size(width_percent, canvas, split)

    if kind == "weather":
        from datetime import datetime, timedelta, timezone
        now = PREVIEW_NOW
        day = datetime.fromtimestamp(now, timezone.utc).date()
        data = dict(temperature=72, condition=state if state in ("rain", "snow", "thunderstorm") else "clear",
                    is_day=state != "night", place="Demo Harbor", timezone="UTC",
                    feels_like=74, humidity_pct=58, wind_mph=8, uv_index=2,
                    observed_at=now - (3 * 3600 if state == "stale" else 60),
                    forecast=[dict(date=(day + timedelta(days=i)).isoformat(), condition="clear", high=79-i, low=63-i)
                              for i in range(2 if state == "incomplete_forecast" else 5)])
        snapshot = SourceSnapshot(
            source_id="weather", state=state if state in ("error", "unavailable") else "active",
            data={} if state == "unavailable" else data,
            updated_at=None if state == "unavailable" else data["observed_at"],
            expired=state == "stale", error="Demo weather fetch failed" if state == "error" else None,
        )
        return PreviewSpec(kind=kind, state=state, fixture=f"weather-{state}-v1", region=region,
                           context=_context("weather", snapshot), width=width, height=height,
                           width_percent=width_percent)

    if kind == "system_health":
        if state == "normal":
            data = _SYSTEM_NORMAL
            fixture = "s10-system-normal-v1"
        elif state == "threshold_alert":
            data = _threshold_alert_data(region)
            fixture = "s10-system-threshold-alert-v1"
        else:  # unavailable
            data = {}
            fixture = "s10-system-unavailable-v1"
        snapshot = _system_snapshot(data, state="unavailable" if state == "unavailable" else "active")
        return PreviewSpec(
            kind=kind, state=state, fixture=fixture, region=region,
            context=_context("system", snapshot), width=width, height=height,
            width_percent=width_percent,
        )

    if kind == "sessions":
        if state == "normal":
            snapshot = SourceSnapshot(
                source_id="sessions", state="active",
                data={"rows": list(_SESSIONS_ROWS)}, updated_at=PREVIEW_NOW - 10,
            )
            fixture = "s10-sessions-normal-v1"
        else:  # unavailable
            snapshot = SourceSnapshot(
                source_id="sessions", state="unavailable", data={}, updated_at=None,
            )
            fixture = "s10-sessions-unavailable-v1"
        return PreviewSpec(
            kind=kind, state=state, fixture=fixture, region=region,
            context=_context("sessions", snapshot), width=width, height=height,
            width_percent=width_percent,
        )

    if kind == "ai_usage":
        if state == "normal":
            snapshot = SourceSnapshot(
                source_id="ai_usage", state="active",
                data={"rings": [dict(ring) for ring in _AI_USAGE_RINGS]},
                updated_at=PREVIEW_NOW - 10,
            )
            fixture = "s10-ai-usage-normal-v1"
        else:  # error: fail-closed, no rings
            snapshot = SourceSnapshot(
                source_id="ai_usage", state="error", data={},
                updated_at=PREVIEW_NOW - 10, error="usage fetch failed",
            )
            fixture = "s10-ai-usage-error-v1"
        return PreviewSpec(
            kind=kind, state=state, fixture=fixture, region=region,
            context=_context("ai_usage", snapshot), width=width, height=height,
            width_percent=width_percent,
        )

    # news
    if state == "normal":
        snapshot = SourceSnapshot(
            source_id="news", state="active",
            data={"stories": [dict(story) for story in _NEWS_STORIES]},
            updated_at=PREVIEW_NOW - 10,
        )
        fixture = "s10-news-normal-v1"
    else:  # error: the last stories are retained under the failure pill
        snapshot = SourceSnapshot(
            source_id="news", state="error",
            data={"stories": [dict(story) for story in _NEWS_STORIES]},
            updated_at=PREVIEW_NOW - 10, error=_NEWS_ERROR_TEXT,
        )
        fixture = "s10-news-error-v1"
    return PreviewSpec(
        kind=kind, state=state, fixture=fixture, region=region,
        context=_context("news", snapshot), width=width, height=height,
        width_percent=width_percent,
    )

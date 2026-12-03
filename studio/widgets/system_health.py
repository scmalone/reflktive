"""System health widget (U19): paged metric tiles from the built-in
`system` source.

One tile per metric (uppercase label, big value, thin bar, context line)
with amber/red threshold colors (`data-level` on the tile; the context line
is replaced by the tripped threshold). Five metrics never fit a half-width
region, so the tiles page: `perPage` tiles per page, the page derived from
`context.now // pageSeconds`, a clean cut between pages (the design's
"never scrolls" resolution). Paging reads only the context's clock, so it
survives re-renders and works during the 1 s tick.

Stale, error and unavailable are not handled here: the state pill, the
Unavailable card and U5 fallback come from `studio.widgets.state`, which
follows the static `system` source. Source data is untrusted: a metric
whose payload entry is not an object is dropped, a subkey that should be a
number renders an em dash when only context needs it, and no text reaches
the HTML unescaped.

`width_percent` (the slot's share of the canvas) decides paging and grid
density: full width shows one page of five in a row, narrower regions show
four per page in a 2-column grid, and a lone tile fills the region large.
"""
from __future__ import annotations

import html
import math

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.widget_specs import default_settings

METRIC_NAMES = ("cpu", "memory", "battery", "disk", "network")
LABELS = {
    "cpu": "CPU",
    "memory": "MEMORY",
    "battery": "BATTERY",
    "disk": "DISK",
    "network": "NETWORK",
}
EM = "\u2014"  # an absent context number
_RATE_UNITS = ((1e9, "GB/s"), (1e6, "MB/s"), (1e3, "KB/s"))


def render_system_health(
    region: Region, context: RenderContext | None = None, width_percent: int = 100
) -> str:
    settings = default_settings("system_health") | region.settings
    snapshot = context.sources.get("system") if context is not None else None
    data = snapshot.data if snapshot is not None and isinstance(snapshot.data, dict) else {}
    payload = data.get("metrics")
    if not isinstance(payload, dict):
        return _empty_line("Waiting for system stats", region)

    names = _metric_names(settings["metrics"], payload)
    if not names:
        return _empty_line("No metrics to show", region)

    tiles = [_tile(name, payload[name], settings) for name in names]
    per_page = _per_page(settings["perPage"], width_percent)
    pages = max(1, math.ceil(len(tiles) / per_page))
    if settings["pageSeconds"] == 0 or pages == 1:
        page = 0
    else:
        page = int(context.now // settings["pageSeconds"]) % pages
    shown = tiles[page * per_page:(page + 1) * per_page]

    columns = len(shown) if width_percent >= 100 else (1 if len(shown) == 1 else 2)
    page_html = f'<div class="sys-page">{page + 1}/{pages}</div>' if pages > 1 else ""
    return (
        f'<div class="w-inner mode-{region.sizeMode} sys-fill">'
        f'<div class="sys-grid" data-cols="{columns}"'
        f' style="grid-template-columns:repeat({columns},1fr)">{"".join(shown)}</div>'
        f"{page_html}</div>"
    )


def _empty_line(text: str, region: Region) -> str:
    return (
        f'<div class="w-inner mode-{region.sizeMode} sys-fill">'
        f'<div class="sys-empty">{html.escape(text)}</div></div>'
    )


def _per_page(per_page: object, width_percent: int) -> int:
    if per_page == "auto":
        return 5 if width_percent >= 100 else 4
    return int(per_page)  # the spec's choices pin this to a 1..5 string


def _metric_names(raw: object, payload: dict) -> list[str]:
    # Split on commas, strip, drop empties and unknown names, keep the first
    # of any repeats, then drop names the payload cannot show.
    names: list[str] = []
    for part in str(raw).split(","):
        name = part.strip()
        if name in METRIC_NAMES and name not in names and isinstance(payload.get(name), dict):
            names.append(name)
    return names


def _tile(name: str, metrics: dict, settings: dict) -> str:
    level, reason = _level(name, metrics, settings)
    context_text = reason if reason is not None else _context(name, metrics)
    bar = ""
    if name != "network":
        bar = f'<div class="sys-bar">{_bar_fill(_number(metrics.get("percent")))}</div>'
    return (
        f'<div class="sys-tile" data-metric="{name}" data-level="{level}">'
        f'<div class="sys-label">{LABELS[name]}</div>'
        f'<div class="sys-value">{_value(name, metrics)}</div>{bar}'
        f'<div class="sys-context">{html.escape(context_text)}</div></div>'
    )


def _level(name: str, metrics: dict, settings: dict) -> tuple[str, str | None]:
    if name == "network":
        return "ok", None
    percent = _number(metrics.get("percent"))
    if percent is None:
        return "ok", None
    if name == "battery":
        crit = _number(settings["batteryCrit"])
        warn = _number(settings["batteryWarn"])
        if crit is not None and percent <= crit:
            return "crit", f"below {round(crit)}%"
        if warn is not None and percent <= warn:
            return "warn", f"below {round(warn)}%"
        return "ok", None
    crit = _number(settings[f"{name}Crit"])
    warn = _number(settings[f"{name}Warn"])
    if crit is not None and percent >= crit:
        return "crit", f"above {round(crit)}%"
    if warn is not None and percent >= warn:
        return "warn", f"above {round(warn)}%"
    return "ok", None


def _bar_fill(percent: float | None) -> str:
    clamped = max(0, min(100, percent)) if percent is not None else 0
    # :g drops a trailing .0 so a whole percent renders width:42%.
    return f'<div class="sys-bar-fill" style="width:{clamped:g}%"></div>'


def _value(name: str, metrics: dict) -> str:
    if name == "network":
        return _rate(_number(metrics.get("down_bps")))
    percent = _number(metrics.get("percent"))
    return f"{round(percent)}%" if percent is not None else EM


def _context(name: str, metrics: dict) -> str:
    if name == "cpu":
        cores = metrics.get("cores")
        if isinstance(cores, int) and not isinstance(cores, bool):
            return f"{cores} cores"
        return f"{EM} cores"
    if name == "memory":
        return f"{_gb(metrics.get('used_gb'))} of {_gb(metrics.get('total_gb'))} GB"
    if name == "battery":
        if metrics.get("plugged") is True:
            return "charging"
        minutes = metrics.get("minutes_left")
        if isinstance(minutes, int) and not isinstance(minutes, bool) and minutes >= 0:
            hours, mins = divmod(minutes, 60)
            return f"{hours} h {mins} min left" if hours else f"{mins} min left"
        return "on battery"
    if name == "disk":
        free = _number(metrics.get("free_gb"))
        return f"{round(free)} GB free" if free is not None else EM
    if name == "network":
        up = _number(metrics.get("up_bps"))
        return f"up {_rate(up)}" if up is not None else EM
    return EM


def _number(value: object) -> float | None:
    # bool is an int in Python; a boolean percent is junk data.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _gb(value: object) -> str:
    number = _number(value)
    return f"{round(number, 1):.1f}" if number is not None else EM


def _rate(bps: object) -> str:
    number = _number(bps)
    if number is None:
        return EM
    for factor, unit in _RATE_UNITS:
        if number >= factor:
            value = number / factor
            break
    else:
        value, unit = number, "B/s"
    if value < 10:
        # Half-up at one decimal: plain float formatting rounds 1.25 to 1.2.
        return f"{math.floor(value * 10 + 0.5) / 10:.1f} {unit}"
    return f"{math.floor(value + 0.5)} {unit}"

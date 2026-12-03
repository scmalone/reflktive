"""The U36 solid-flat condition glyphs, on one 64-unit SVG grid.

Only registry ids select artwork. No weather payload value is interpolated
into an SVG, so this renderer has no dynamic string to escape.
"""
from __future__ import annotations

import math

from studio.weather_symbols import LABELS


_CLOUD = "M18 46 Q8 46 8 37 Q8 29 17 28 Q19 18 30 18 Q40 18 43 27 Q56 27 56 37 Q56 46 46 46 Z"
_MOON = "M40 14 A18 18 0 1 0 50 44 A14 14 0 0 1 40 14 Z"
_BOLT = "M35 30 L24 46 L32 46 L28 60 L42 40 L34 40 L38 30 Z"
_COLOR = {
    "sun": "#FFC533", "moon": "#F1E7B5", "cloud": "#F2F6FB",
    "back": "#B9C6D8", "dark": "#9AA9BF", "rain": "#5DA9FF",
    "snow": "#FFFFFF", "bolt": "#FFD23F", "fog": "#C9D4E2",
    "haze": "#E6C99A", "hot": "#FF6B4A", "cold": "#9FD0FF",
    "off": "#6D7A8C",
}

# These and only these glyphs contain a sun. The night variant swaps that
# primitive for the accepted moon; all other primitives remain identical.
SUN_CONDITIONS = frozenset({
    "clear", "mostly-clear", "partly-cloudy", "mostly-cloudy",
    "haze", "showers",
})


def _line(x1: float, y1: float, x2: float, y2: float, color: str, width: float = 3.6) -> str:
    return (f'<line x1="{x1:g}" y1="{y1:g}" x2="{x2:g}" y2="{y2:g}" '
            f'stroke="{color}" stroke-width="{width:g}" stroke-linecap="round"/>')


def _lum(x: float, y: float, scale: float, night: bool) -> str:
    if night:
        return (f'<path d="{_MOON}" fill="{_COLOR["moon"]}" '
                f'transform="translate({x:g} {y:g}) scale({scale * .9:g}) translate(-32 -32)"/>')
    radius = 11 * scale
    rays = []
    for index in range(8):
        angle = index * math.pi / 4
        dx, dy = math.cos(angle), math.sin(angle)
        rays.append(
            f'<line data-ray="{index}" x1="{x + dx * radius:.2f}" '
            f'y1="{y + dy * radius:.2f}" x2="{x + dx * 21 * scale:.2f}" '
            f'y2="{y + dy * 21 * scale:.2f}" stroke="{_COLOR["sun"]}" '
            f'stroke-width="{3.6 * scale:g}" stroke-linecap="round"/>'
        )
    return (f'<circle cx="{x:g}" cy="{y:g}" r="{radius:g}" '
            f'fill="{_COLOR["sun"]}"/>' + "".join(rays))


def _cloud(dx: float, dy: float, scale: float, tone: str = "cloud") -> str:
    return (f'<path d="{_CLOUD}" fill="{_COLOR[tone]}" '
            f'transform="translate({dx + 32 - 32 * scale:g} '
            f'{dy + 32 - 32 * scale:g}) scale({scale:g})"/>')


def _drops(count: int, *, drizzle: bool = False) -> str:
    xs = {2: (26, 40), 3: (22, 32, 42), 5: (16, 24, 32, 40, 48)}[count]
    if drizzle:
        return "".join(_line(x, 46 + i % 2 * 4, x - 2, 51 + i % 2 * 4, "#8CC2FF", 3)
                       for i, x in enumerate(xs))
    return "".join(_line(x, 44 + i % 2 * 3, x - 4, 54 + i % 2 * 3, _COLOR["rain"])
                   for i, x in enumerate(xs))


def _flakes(count: int, radius: float = 2.8) -> str:
    xs = {2: (26, 40), 3: (22, 32, 42), 5: (16, 24, 32, 40, 48)}[count]
    return "".join(f'<circle cx="{x}" cy="{48 + i % 2 * 6}" r="{radius:g}" '
                   f'fill="{_COLOR["snow"]}"/>' for i, x in enumerate(xs))


def _part(spec: tuple, night: bool) -> str:
    kind, *args = spec
    if kind == "lum":
        return _lum(*args, night)
    if kind == "cloud":
        return _cloud(*args)
    if kind == "drops":
        return _drops(args[0])
    if kind == "drizzle":
        return _drops(3, drizzle=True)
    if kind == "flakes":
        return _flakes(*args)
    if kind == "mix":
        return _line(24, 44, 20, 54, _COLOR["rain"]) + _flakes(2) + _line(44, 44, 40, 54, _COLOR["rain"])
    if kind == "bolt":
        return f'<path d="{_BOLT}" fill="{_COLOR["bolt"]}" stroke="#E2A800" stroke-width="1"/>'
    if kind == "hail":
        return (f'<path d="{_BOLT}" fill="{_COLOR["bolt"]}" '
                'transform="translate(-6 -2) scale(.8)"/>'
                '<circle cx="42" cy="50" r="2.6" fill="#DCEBFF"/>'
                '<circle cx="48" cy="58" r="2.6" fill="#DCEBFF"/>'
                '<circle cx="36" cy="58" r="2.2" fill="#DCEBFF"/>')
    if kind == "fog":
        return "".join(_line(14 + i * 3, y, 50 - i * 3, y, _COLOR["fog"])
                       for i, y in enumerate((46, 52, 58)))
    if kind == "haze":
        return "".join(_line(14 + i * 4, y, 50 - i * 4, y, _COLOR["haze"])
                       for i, y in enumerate((48, 55)))
    if kind == "wind":
        return ('<g fill="none" stroke="#F2F6FB" stroke-width="3.6" stroke-linecap="round">'
                '<path d="M10 24 H38 a6 6 0 1 0 -6 -6"/>'
                '<path d="M10 34 H46 a7 7 0 1 1 -7 7"/>'
                '<path d="M10 44 H28 a5 5 0 1 1 -5 5"/></g>')
    if kind == "therm":
        color, top = args
        return ('<rect x="27" y="8" width="10" height="34" rx="5" fill="#F2F6FB"/>'
                '<circle cx="32" cy="46" r="9" fill="#F2F6FB"/>'
                f'<circle cx="32" cy="46" r="5.2" fill="{_COLOR[color]}"/>'
                f'<rect x="30" y="{top:g}" width="4" height="{42 - top:g}" rx="2" '
                f'fill="{_COLOR[color]}"/>')
    if kind == "heat":
        return "".join(f'<path d="M{x} {50 - i * 4} q-3 -5 0 -9 q3 -5 0 -9" '
                       'fill="none" stroke="#FF6B4A" stroke-width="3" stroke-linecap="round"/>'
                       for i, x in enumerate((46, 52)))
    if kind == "cold":
        return ('<g stroke="#9FD0FF" stroke-width="3" stroke-linecap="round">'
                '<line x1="46" y1="20" x2="46" y2="36"/>'
                '<line x1="38" y1="28" x2="54" y2="28"/>'
                '<line x1="40.3" y1="22.3" x2="51.7" y2="33.7"/>'
                '<line x1="51.7" y1="22.3" x2="40.3" y2="33.7"/></g>')
    if kind == "off":
        return ('<circle cx="32" cy="32" r="18" fill="none" stroke="#6D7A8C" '
                'stroke-width="3.6" stroke-dasharray="6 5"/>'
                '<text x="32" y="41" text-anchor="middle" font-size="26" font-weight="700" '
                'fill="#6D7A8C" font-family="-apple-system,Helvetica,sans-serif">?</text>')
    raise AssertionError(f"unknown static icon primitive: {kind}")


_ICONS: dict[str, tuple[tuple, ...]] = {
    "clear": (("lum", 32, 32, 1),),
    "mostly-clear": (("lum", 30, 28, .95), ("cloud", 14, 16, .5)),
    "partly-cloudy": (("lum", 23, 23, .78), ("cloud", 4, 4, .92)),
    "mostly-cloudy": (("lum", 22, 20, .55), ("cloud", 2, 4, 1)),
    "overcast": (("cloud", -6, -8, .74, "back"), ("cloud", 2, 2, .96)),
    "fog": (("cloud", 2, -10, .74), ("fog",)),
    "haze": (("lum", 32, 26, .8), ("haze",)),
    "windy": (("wind",),),
    "drizzle": (("cloud", 0, -7, .94), ("drizzle",)),
    "rain": (("cloud", 0, -7, .94), ("drops", 3)),
    "showers": (("lum", 22, 20, .55), ("cloud", 4, -4, .94), ("drops", 2)),
    "heavy-rain": (("cloud", 0, -7, .94, "dark"), ("drops", 5)),
    "wintry-mix": (("cloud", 0, -7, .94), ("mix",)),
    "flurries": (("cloud", 0, -7, .94), ("flakes", 2, 2.2)),
    "snow": (("cloud", 0, -7, .94), ("flakes", 3)),
    "heavy-snow": (("cloud", 0, -7, .94, "dark"), ("flakes", 5, 2.8)),
    "thunderstorm": (("cloud", 0, -9, .94, "dark"), ("bolt",)),
    "thunderstorm-hail": (("cloud", 0, -9, .94, "dark"), ("hail",)),
    "hot": (("therm", "hot", 16), ("heat",)),
    "frigid": (("therm", "cold", 34), ("cold",)),
    "unavailable": (("off",),),
}


def icon_svg(condition: str, is_day: bool) -> str:
    """Return an inline decorative glyph; unknown ids use unavailable."""
    condition_id = condition if condition in _ICONS else "unavailable"
    parts = "".join(_part(part, not is_day) for part in _ICONS[condition_id])
    return (f'<svg xmlns="http://www.w3.org/2000/svg" class="weather-condition-icon" '
            f'viewBox="0 0 64 64" data-condition="{condition_id}" '
            'aria-hidden="true">'
            f'{parts}</svg>')


assert set(_ICONS) == set(LABELS)

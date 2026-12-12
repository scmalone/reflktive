"""Weather templates with a shared condition-aware procedural sky for Default.

Every animated layer is seeded from one wall-clock reading when the render
page loads. Reloading the persistent U35 page therefore resumes its phase.
The condition registry owns labels; the selected templates own text styling.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from html import escape
import math

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.weather_symbols import SCENES as _REGISTRY
from studio.weather_symbols import cloud_count, sky_colors, sky_inputs
from studio.widget_specs import default_settings


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


_CLOUD_PATH = "M18 46 Q8 46 8 37 Q8 29 17 28 Q19 18 30 18 Q40 18 43 27 Q56 27 56 37 Q56 46 46 46 Z"

# One read per page, with negative delays tied to epoch time. Only transform
# and opacity keyframes move after this script has run.
_SKY_JS = """(function () {
  var root = document.currentScript.parentElement;
  var seconds = root.hasAttribute('data-motion-epoch')
    ? Number(root.getAttribute('data-motion-epoch'))
    : Date.now() / 1000 - Number(root.getAttribute('data-motion-offset') || 0);
  root.querySelectorAll('.weather-motion[data-period]').forEach(function (node) {
    var period = Number(node.getAttribute('data-period'));
    if (period > 0) node.style.animationDelay = '-' + (seconds % period) + 's';
  });
})();"""


def _rgb(color: tuple[int, int, int]) -> str:
    return "rgb(" + ",".join(str(component) for component in color) + ")"


def _clouds(count: int, cover: int, wind: float, is_day: bool) -> str:
    duration = max(18, 70 - max(0, min(40, wind)) * 1.5)
    shade = 255 - round(cover * .8) if is_day else 135 - round(cover * .65)
    shade = max(56, min(255, shade))
    color = f"rgb({shade},{shade + min(8, 255 - shade)},{shade + min(16, 255 - shade)})"
    parts = []
    for index in range(count):
        x = (index * 47 + 9) % 105 - 16
        y = 8 + (index * 23) % 59
        width = 15 + (index * 7) % 13
        period = round(duration * (0.72 + (index % 4) * .13), 2)
        opacity = round(.38 + min(cover, 100) / 100 * .4, 2)
        parts.append(
            f'<div class="weather-cloud weather-motion" data-period="{period:g}" '
            f'style="left:{x}%;top:{y}%;width:{width}%;opacity:{opacity:g};'
            f'animation-duration:{period:g}s">'
            f'<svg viewBox="0 0 64 64" aria-hidden="true"><path d="{_CLOUD_PATH}" '
            f'fill="{color}"/></svg></div>'
        )
    return "".join(parts)


def _rain_svg(intensity: float) -> str:
    count = round(55 + intensity * 75)
    lines = []
    for index in range(count):
        x = (index * 83 + 19) % 1320 - 20
        y = (index * 47 + 11) % 520 - 20
        length = 15 + (index * 7) % 22
        lines.append(f'<line x1="{x}" y1="{y}" x2="{x - 7}" y2="{y + length}"/>')
    return ('<svg viewBox="0 0 1280 480" preserveAspectRatio="xMidYMid slice" '
            'aria-hidden="true">' + "".join(lines) + '</svg>')


def _snow_svg(intensity: float) -> str:
    count = round(24 + intensity * 56)
    flakes = []
    for index in range(count):
        x = (index * 71 + 23) % 1280
        y = (index * 53 + 17) % 480
        radius = 1.5 + (index % 4) * .6
        flakes.append(f'<circle cx="{x}" cy="{y}" r="{radius:g}"/>')
    return ('<svg viewBox="0 0 1280 480" preserveAspectRatio="xMidYMid slice" '
            'aria-hidden="true">' + "".join(flakes) + '</svg>')


def _scene_html(
    condition: str, is_day: bool, data: dict, now: float,
    motion_epoch: float | None = None, motion_offset: float = 0,
) -> str:
    cover, precipitation, intensity = sky_inputs(
        condition, data.get("cloud_cover"), data.get("precipitation"),
    )
    local_time = datetime.fromtimestamp(now).astimezone()
    hour = local_time.hour + local_time.minute / 60
    top, bottom = sky_colors(hour, is_day, cover, intensity > 0)
    background = f"linear-gradient(180deg,{_rgb(top)},{_rgb(bottom)})"
    if condition == "unavailable":
        return (f'<div class="weather-scene" data-condition="{condition}" '
                f'data-night="{"false" if is_day else "true"}" '
                'data-cloud-cover="0" data-precipitation="none" '
                'style="background:linear-gradient(180deg,#1a1d22,#242830)"></div>')

    wind = _number(data.get("wind_mph")) or 0
    wet = precipitation in {"drizzle", "rain", "heavy", "mix", "snow", "storm"}
    phase_attr = f' data-motion-epoch="{motion_epoch}"' if motion_epoch is not None else ""
    if motion_offset:
        phase_attr += f' data-motion-offset="{motion_offset}"'
    pieces = [
        f'<div class="weather-scene" data-condition="{condition}" '
        f'data-night="{"false" if is_day else "true"}" '
        f'data-cloud-cover="{cover}" data-precipitation="{precipitation}"{phase_attr} '
        f'style="background:{background}">',
    ]
    if cover < 65 and not wet:
        orb = "moon" if not is_day else "sun"
        pieces.append(f'<div class="weather-orb weather-{orb}" aria-hidden="true"></div>')
        if not is_day:
            pieces.append('<div class="weather-stars weather-motion" data-period="8"></div>')
    pieces.append(_clouds(cloud_count(cover, wet), cover, wind, is_day))
    if precipitation in {"drizzle", "rain", "heavy", "mix", "storm"}:
        pieces.append('<div class="weather-rain weather-motion" data-period="36">'
                      + _rain_svg(intensity) + '</div>')
        pieces.append('<div class="weather-rain-shimmer weather-motion" '
                      'data-period="4"></div>')
    if precipitation in {"snow", "mix"}:
        pieces.append('<div class="weather-snow weather-motion" data-period="18">'
                      + _snow_svg(intensity) + '</div>')
    if precipitation in {"fog", "haze"}:
        pieces.append('<div class="weather-fog weather-motion" data-period="24"></div>')
    if precipitation == "storm":
        pieces.append('<div class="weather-lightning weather-motion" data-period="6"></div>')
    pieces.append(f'<script>{_SKY_JS}</script></div>')
    return "".join(pieces)


def render_weather(
    region: Region, context: RenderContext | None = None, width_percent: int = 100,
) -> str:
    settings = default_settings("weather") | region.settings
    snapshot = context.sources.get("weather") if context is not None else None
    fallback = ''
    if settings["template"] == "Automatic":
        settings["template"] = "Default"
        device = context.sources.get("device_weather") if context is not None else None
        if device is not None and device.state == "active" and not device.expired:
            snapshot = device
            context = replace(context, sources={**context.sources, "weather": device})
        else:
            reason = device.error if device and device.error else "Waiting for device location"
            display = "Using saved Weather location" if snapshot and snapshot.data.get("place") else "Set up device location in Sources"
            fallback = f'<div class="device-weather-fallback">{escape(display)} · {escape(reason)}</div>'
    data = snapshot.data if snapshot is not None else {}

    from studio.widgets.weather_templates import present, is_day_at

    condition = data.get("condition")
    condition = condition if isinstance(condition, str) and condition in _REGISTRY else "unavailable"
    is_day = is_day_at(data, context.now) if context else data.get("is_day") is not False
    motion_epoch = settings.get("_weather_motion_epoch", 0) if settings["animation"] == "Paused" else None
    motion_offset = settings.get("_weather_motion_offset", 0)
    sky = _scene_html(condition, is_day, data, context.now, motion_epoch, motion_offset) if snapshot is not None else ""
    if fallback:
        sky += fallback
    return present(region, context, width_percent, settings, sky)

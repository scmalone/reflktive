from __future__ import annotations

import html
from datetime import datetime

from studio.scene import Region
from studio.widget_specs import default_settings


_STYLES = {
    "Split-flap": "flip",
    "Seven-segment LED": "led",
    "CRT scanline": "crt",
    "Rotoscoped ink": "ink",
    "Green phosphor": "phosphor",
    "Steampunk brass": "brass",
}
_SEGMENTS = ("abcdef", "bc", "abdeg", "abcdg", "bcfg", "acdfg", "acdefg", "abc", "abcdefg", "abcdfg")


def _clock_digits(text: str, style: str) -> str:
    if style == "flip":
        return "".join(
            f'<span class="flip-digit">{char}</span>' if char.isdigit() else char
            for char in text
        )
    if style == "led":
        return "".join(
            f'<span class="led-digit" data-segments="{_SEGMENTS[int(char)]}" aria-hidden="true">'
            + "".join(f'<i class="led-{segment}"></i>' for segment in "abcdefg")
            + "</span>" if char.isdigit() else char
            for char in text
        )
    return text


def render_clock(region: Region, width_percent: int = 100) -> str:
    settings = default_settings("clock") | region.settings
    time_format = "%-I:%M" if settings["format"] == "12h" else "%H:%M"
    now = datetime.now()
    style = _STYLES.get(settings["style"], "")
    clock_time = now.strftime(time_format)
    face = f' clock-{style}' if style else ""
    accessible_time = f' role="img" aria-label="{clock_time}"' if style == "led" else ""
    seconds_html = (
        f'<span class="clock-seconds">:{now.strftime("%S")}</span>'
        if settings["showSeconds"]
        else ""
    )
    ampm_html = (
        f'<span class="clock-ampm">{now.strftime("%p")}</span>'
        if settings["format"] == "12h"
        else ""
    )
    label_html = (
        f'<div class="clock-label">{html.escape(settings["label"])}</div>'
        if settings["label"]
        else ""
    )
    # U34: the long date at full width, the short one at half.
    full = width_percent >= 100
    date_format = "%A, %B %-d" if full else "%a, %b %-d"
    date_html = (
        f'<div class="clock-date">{now.strftime(date_format)}</div>'
        if settings["showDate"]
        else ""
    )
    # U21: size is a spec-bounded number (40..200); 100 emits nothing so the
    # default clock stays byte-identical.
    size = settings["size"]
    scale = f' style="--clock-scale:{size / 100:g}"' if size != 100 else ""
    return (
        f'<div class="w-inner mode-{region.sizeMode}" data-layout="{"full" if full else "half"}">'
        f'<div class="clock{face}"{scale}>'
        f"{label_html}"
        f'<div class="clock-time"{accessible_time}>{_clock_digits(clock_time, style)}{seconds_html}{ampm_html}</div>'
        f"{date_html}"
        f"</div></div>"
    )

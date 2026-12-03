"""The weather condition registry (U23): the single list of symbols the
weather service resolves every return onto, and the scene configs the
widget draws from.

Pure data and pure functions: no I/O, no imports from the source or widget
modules. `resolve_condition` is the fallback ladder the owner asked for -
exact WMO code first, then derived states on a dry sky, then a best-guess
snap for unknown codes (or a keyword ladder for text returns), and
`unavailable` when nothing resolves. The contract lives in
`docs/design/weather-symbols.md`; the placeholder art bar is the review
artifact `.lavish/weather-symbols.html`.

Scene configs carry fractional geometry (fractions of the region box)
because the renderer runs before the render page measures the region; the
widget's inline script turns them into pixels from the card's real size.
Motion is wall-clock-driven by that script (a fresh render page per glass
tick would freeze CSS keyframes), so configs hold parameters only.
"""
from __future__ import annotations

import math

# id -> {"day": label, "night": label}. Night labels differ only for the
# two sunny-day conditions; every other condition uses one label.
LABELS: dict[str, dict[str, str]] = {
    "clear": {"day": "Sunny", "night": "Clear"},
    "mostly-clear": {"day": "Mostly sunny", "night": "Mostly clear"},
    "partly-cloudy": {"day": "Partly cloudy", "night": "Partly cloudy"},
    "mostly-cloudy": {"day": "Mostly cloudy", "night": "Mostly cloudy"},
    "overcast": {"day": "Overcast", "night": "Overcast"},
    "fog": {"day": "Fog", "night": "Fog"},
    "haze": {"day": "Haze", "night": "Haze"},
    "windy": {"day": "Windy", "night": "Windy"},
    "drizzle": {"day": "Drizzle", "night": "Drizzle"},
    "rain": {"day": "Rain", "night": "Rain"},
    "showers": {"day": "Rain showers", "night": "Rain showers"},
    "heavy-rain": {"day": "Heavy rain", "night": "Heavy rain"},
    "wintry-mix": {"day": "Wintry mix", "night": "Wintry mix"},
    "flurries": {"day": "Flurries", "night": "Flurries"},
    "snow": {"day": "Snow", "night": "Snow"},
    "heavy-snow": {"day": "Heavy snow", "night": "Heavy snow"},
    "thunderstorm": {"day": "Thunderstorms", "night": "Thunderstorms"},
    "thunderstorm-hail": {"day": "T-storms, hail", "night": "T-storms, hail"},
    "hot": {"day": "Hot", "night": "Hot"},
    "frigid": {"day": "Frigid", "night": "Frigid"},
    "unavailable": {"day": "Unavailable", "night": "Unavailable"},
}

# Open-Meteo's documented current-weather codes. Code 3 is resolved by the
# cloud-cover split in `resolve_condition`, not by this table alone.
WMO_CONDITIONS: dict[int, str] = {
    0: "clear",
    1: "mostly-clear",
    2: "partly-cloudy",
    3: "overcast",
    45: "fog",
    48: "fog",
    51: "drizzle",
    53: "drizzle",
    55: "drizzle",
    56: "wintry-mix",
    57: "wintry-mix",
    61: "rain",
    63: "rain",
    65: "heavy-rain",
    66: "wintry-mix",
    67: "wintry-mix",
    71: "snow",
    73: "snow",
    75: "heavy-snow",
    77: "flurries",
    80: "showers",
    81: "showers",
    82: "heavy-rain",
    85: "snow",
    86: "heavy-snow",
    95: "thunderstorm",
    96: "thunderstorm-hail",
    99: "thunderstorm-hail",
}

# Dry-sky codes: the only ones a temperature- or wind-derived state may
# replace (snow at 31F still reads Snow).
_DRY_SKY = frozenset({0, 1, 2, 3})

# Derived-state thresholds (dry-sky codes only); temperature outranks wind.
_HOT_F = 95.0
_FRIGID_F = 0.0
_WINDY_MPH = 25.0
_OVERCAST_CLOUD = 85.0

# Keyword ladder for text returns, most specific first; first `in` match
# on the lowercased text wins (hail before thunder, so "t-storms with
# hail" does not stop at Thunderstorms).
TEXT_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("hail", "thunderstorm-hail"),
    ("thunder", "thunderstorm"),
    ("storm", "thunderstorm"),
    ("blizzard", "heavy-snow"),
    ("snow", "snow"),
    ("flurr", "snow"),
    ("sleet", "wintry-mix"),
    ("freez", "wintry-mix"),
    ("drizzl", "drizzle"),
    ("shower", "showers"),
    ("rain", "rain"),
    ("fog", "fog"),
    ("mist", "fog"),
    ("haze", "haze"),
    ("smoke", "haze"),
    ("overcast", "overcast"),
    ("cloud", "partly-cloudy"),
    ("clear", "clear"),
    ("sun", "clear"),
    ("wind", "windy"),
    ("bluster", "windy"),
)


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _code_to_condition(code: int, cloud_cover: object) -> str:
    if code == 3:
        cover = _number(cloud_cover)
        # Missing or malformed cover leans overcast (WMO 3's own meaning);
        # Mostly cloudy needs the cloud-cover evidence behind it.
        if cover is None or cover >= _OVERCAST_CLOUD:
            return "overcast"
        return "mostly-cloudy"
    return WMO_CONDITIONS[code]


def _derived(code: int, temperature_f: object, wind_mph: object) -> str | None:
    if code not in _DRY_SKY:
        return None
    temperature = _number(temperature_f)
    if temperature is not None:
        if temperature >= _HOT_F:
            return "hot"
        if temperature <= _FRIGID_F:
            return "frigid"
    wind = _number(wind_mph)
    if wind is not None and wind >= _WINDY_MPH:
        return "windy"
    return None


def _resolve_text(value: str) -> str:
    text = value.lower()
    for needle, condition_id in TEXT_KEYWORDS:
        if needle in text:
            return condition_id
    return "unavailable"


def resolve_condition(
    weather_code: object,
    cloud_cover: object = None,
    temperature_f: object = None,
    wind_mph: object = None,
) -> str:
    """Resolve one return onto a registry id, ending in `unavailable`."""
    if isinstance(weather_code, str):
        return _resolve_text(weather_code)
    if isinstance(weather_code, bool) or not isinstance(weather_code, int):
        return "unavailable"
    if weather_code in WMO_CONDITIONS:
        code = weather_code
    else:
        # Best guess: nearest known code by distance, ties to the lower
        # code (69 -> wintry-mix at 67, 70 -> snow at 71).
        code = min(WMO_CONDITIONS, key=lambda c: (abs(c - weather_code), c))
    derived = _derived(code, temperature_f, wind_mph)
    if derived is not None:
        return derived
    return _code_to_condition(code, cloud_cover)


def condition_label(condition_id: object, is_day: bool = True) -> str:
    """The card's condition line, day or night variant."""
    if isinstance(condition_id, str) and condition_id in LABELS:
        labels = LABELS[condition_id]
        return labels["night"] if not is_day else labels["day"]
    return "Unavailable"


# ---------------------------------------------------------------------------
# Scene configs (placeholder art, per the owner's 2026-09-24 review).
#
# Per condition: "day" and optional "night". A night entry that only sets
# "overlay" inherits the day sky, elements and text mode and dims the whole
# scene (precipitation and cloud conditions at night); conditions without a
# night entry (the derived states) render their day scene at night. Element
# parameters are fractions of the region box unless named _px.
#
# Text modes: "light" is white text with a soft shadow, "dark" is navy
# #132b45 (pale skies and the clear day).
_SKY_DAY_CLEAR = "linear-gradient(180deg,#2f7ad6 0%,#63a8e8 55%,#a8d4f5 100%)"
_SKY_NIGHT_CLEAR = "linear-gradient(180deg,#0a1428 0%,#16305c 60%,#2c4f86 100%)"
_SKY_NIGHT_CLOUD = "linear-gradient(180deg,#131c2b 0%,#28374b 55%,#46586c 100%)"

_SUN_DEFAULT = {"kind": "sun", "fx": 0.68, "fy": 0.30, "fd": 0.40, "pale": 0, "rays": 3.0}
_MOON_DEFAULT = {"kind": "moon", "fx": 0.68, "fy": 0.24, "fd": 0.20}
_STARS_DEFAULT = {"kind": "stars", "n": 30}


def _clouds(*rows: tuple) -> tuple[dict, ...]:
    # rows: (fy, scale, speed_px_s, opacity, offset)
    return tuple(
        {"kind": "cloud", "fy": fy, "s": s, "speed": speed, "op": op, "off": off}
        for fy, s, speed, op, off in rows
    )


def _rain(spacing: float, speed: float, length: float, op: float, width: float) -> dict:
    return {"kind": "rain", "spacing": spacing, "speed": speed,
            "len": length, "op": op, "w": width}


def _snow(spacing: float, speed: float, size: float, sway: float = 0.035) -> dict:
    return {"kind": "snow", "spacing": spacing, "speed": speed,
            "size": size, "sway": sway}


def _bands(*rows: tuple) -> tuple[dict, ...]:
    # rows: (fy, fh, speed_px_s, opacity)
    return tuple(
        {"kind": "fogband", "fy": fy, "fh": fh, "speed": speed, "op": op}
        for fy, fh, speed, op in rows
    )


SCENES: dict[str, dict] = {
    "clear": {
        "day": {"sky": _SKY_DAY_CLEAR, "text": "dark",
                "elements": (dict(_SUN_DEFAULT),)},
        "night": {"sky": _SKY_NIGHT_CLEAR, "text": "light",
                  "elements": (dict(_MOON_DEFAULT), dict(_STARS_DEFAULT))},
    },
    "mostly-clear": {
        "day": {"sky": "linear-gradient(180deg,#4a86cf 0%,#7fb3e6 55%,#b8d9f2 100%)",
                "text": "light",
                "elements": (dict(_SUN_DEFAULT, fx=0.66, fy=0.28, fd=0.36),
                             {"kind": "cloud", "fy": 0.62, "s": 0.55, "speed": 4.0,
                              "op": 0.55, "off": 0.0})},
        "night": {"sky": "linear-gradient(180deg,#0c1730 0%,#1a3260 60%,#30528c 100%)",
                  "text": "light",
                  "elements": (dict(_MOON_DEFAULT, fx=0.66, fd=0.18),
                               {"kind": "stars", "n": 24},
                               {"kind": "cloud", "fy": 0.62, "s": 0.5, "speed": 4.0,
                                "op": 0.4, "off": 0.0})},
    },
    "partly-cloudy": {
        "day": {"sky": "linear-gradient(180deg,#5b8fd0 0%,#8db4e0 55%,#c6dcf0 100%)",
                "text": "light",
                "elements": (dict(_SUN_DEFAULT, fx=0.30, fy=0.26, fd=0.30),
                             *_clouds((0.30, 0.9, 6.0, 0.9, 0.0),
                                      (0.50, 0.65, 9.0, 0.9, 0.45),
                                      (0.68, 0.8, 4.0, 0.9, 0.75)))},
        "night": {"sky": "linear-gradient(180deg,#101d38 0%,#1e3765 60%,#33568f 100%)",
                  "text": "light",
                  "elements": (dict(_MOON_DEFAULT, fx=0.30, fy=0.22, fd=0.16),
                               {"kind": "stars", "n": 18},
                               *_clouds((0.34, 0.9, 6.0, 0.75, 0.0),
                                        (0.55, 0.65, 9.0, 0.7, 0.45)))},
    },
    "mostly-cloudy": {
        "day": {"sky": "linear-gradient(180deg,#6a7f96 0%,#93a5b8 55%,#bfcad6 100%)",
                "text": "light",
                "elements": _clouds((0.08, 1.1, 5.0, 0.95, 0.0),
                                    (0.28, 0.95, 7.0, 0.95, 0.4),
                                    (0.46, 1.2, 3.5, 0.85, 0.7),
                                    (0.62, 0.8, 8.0, 0.75, 0.2))},
        "night": {"overlay": 0.45},
    },
    "overcast": {
        "day": {"sky": "linear-gradient(180deg,#5f6b78 0%,#8b96a2 55%,#adb6c0 100%)",
                "text": "light",
                "elements": _clouds((0.04, 1.3, 4.0, 0.98, 0.0),
                                    (0.22, 1.15, 6.0, 0.95, 0.35),
                                    (0.40, 1.25, 3.0, 0.9, 0.65),
                                    (0.56, 1.0, 7.0, 0.85, 0.15))},
        "night": {"overlay": 0.5},
    },
    "fog": {
        "day": {"sky": "linear-gradient(180deg,#8795a3 0%,#aeb9c4 55%,#ccd4db 100%)",
                "text": "light",
                "elements": (dict(_SUN_DEFAULT, fx=0.5, fy=0.24, fd=0.26, pale=1,
                                  rays=0.0),
                             *_bands((0.42, 0.20, 7.0, 0.55),
                                     (0.58, 0.24, 10.0, 0.7),
                                     (0.74, 0.26, 5.0, 0.85)))},
        "night": {"overlay": 0.45},
    },
    "haze": {
        "day": {"sky": "linear-gradient(180deg,#b08a5e 0%,#d4b58a 60%,#e8d7b8 100%)",
                "text": "light",
                "elements": (dict(_SUN_DEFAULT, fx=0.5, fy=0.30, fd=0.30, pale=1,
                                  rays=0.0),
                             *_bands((0.50, 0.22, 4.0, 0.4),
                                     (0.68, 0.30, 6.0, 0.5)))},
        "night": {"overlay": 0.45},
    },
    "windy": {
        "day": {"sky": "linear-gradient(180deg,#6e93c4 0%,#9cb9da 55%,#d0e0ee 100%)",
                "text": "light",
                "elements": (dict(_SUN_DEFAULT, fx=0.72, fy=0.24, fd=0.28),
                             *_clouds((0.30, 0.8, 26.0, 0.9, 0.0),
                                      (0.48, 0.6, 34.0, 0.85, 0.5),
                                      (0.64, 0.9, 20.0, 0.85, 0.2)),
                             {"kind": "wind", "n": 5})},
        "night": {"overlay": 0.45},
    },
    "drizzle": {
        "day": {"sky": "linear-gradient(180deg,#64798c 0%,#8fa2b3 55%,#b9c6d2 100%)",
                "text": "light",
                "elements": (*_clouds((0.10, 1.1, 5.0, 0.9, 0.0),
                                      (0.30, 0.9, 7.0, 0.8, 0.5)),
                             _rain(12.0, 0.35, 0.03, 0.35, 1.6))},
        "night": {"overlay": 0.45},
    },
    "rain": {
        "day": {"sky": "linear-gradient(180deg,#4d6478 0%,#71889c 55%,#9db1c2 100%)",
                "text": "light",
                "elements": (*_clouds((0.06, 1.2, 5.0, 0.95, 0.0),
                                      (0.26, 1.0, 7.0, 0.9, 0.4)),
                             _rain(9.0, 0.55, 0.05, 0.5, 2.0))},
        "night": {"overlay": 0.45},
    },
    "showers": {
        "day": {"sky": "linear-gradient(180deg,#556d84 0%,#7e97ad 55%,#aec1d1 100%)",
                "text": "light",
                "elements": (*_clouds((0.08, 1.15, 6.0, 0.95, 0.0),
                                      (0.28, 0.9, 9.0, 0.85, 0.55)),
                             _rain(10.0, 0.6, 0.05, 0.55, 2.0))},
        "night": {"overlay": 0.45},
    },
    "heavy-rain": {
        "day": {"sky": "linear-gradient(180deg,#33475a 0%,#4d6377 55%,#71879b 100%)",
                "text": "light",
                "elements": (*_clouds((0.04, 1.35, 5.0, 1.0, 0.0),
                                      (0.22, 1.1, 8.0, 0.95, 0.4)),
                             _rain(7.0, 0.85, 0.07, 0.65, 2.4))},
        "night": {"overlay": 0.45},
    },
    "thunderstorm": {
        "day": {"sky": "linear-gradient(180deg,#232f3d 0%,#3a4c60 55%,#5d7288 100%)",
                "text": "light",
                "elements": (*_clouds((0.02, 1.4, 5.0, 1.0, 0.0),
                                      (0.18, 1.15, 8.0, 0.95, 0.4)),
                             _rain(8.0, 0.8, 0.065, 0.6, 2.4),
                             {"kind": "bolt", "fx": 0.44, "period": 6.0,
                              "on": 1.2, "dec": 1.4})},
        "night": {"overlay": 0.3},
    },
    "thunderstorm-hail": {
        "day": {"sky": "linear-gradient(180deg,#2b3a35 0%,#4a5f55 55%,#75887b 100%)",
                "text": "light",
                "elements": (*_clouds((0.02, 1.4, 5.0, 1.0, 0.0),
                                      (0.18, 1.1, 8.0, 0.95, 0.4)),
                             _rain(9.0, 0.75, 0.06, 0.55, 2.2),
                             {"kind": "pellets", "spacing": 14.0},
                             {"kind": "bolt", "fx": 0.6, "period": 7.0,
                              "on": 1.2, "dec": 1.3})},
        "night": {"overlay": 0.3},
    },
    "wintry-mix": {
        "day": {"sky": "linear-gradient(180deg,#5d7186 0%,#8ba0b3 55%,#bccbd8 100%)",
                "text": "light",
                "elements": (*_clouds((0.08, 1.15, 5.0, 0.95, 0.0),
                                      (0.28, 0.9, 7.0, 0.85, 0.5)),
                             _rain(11.0, 0.5, 0.045, 0.5, 2.0),
                             _snow(16.0, 0.2, 0.02))},
        "night": {"overlay": 0.45},
    },
    "flurries": {
        "day": {"sky": "linear-gradient(180deg,#7f93a8 0%,#a9bccb 55%,#d3dee6 100%)",
                "text": "dark",
                "elements": (*_clouds((0.12, 1.0, 5.0, 0.85, 0.0)),
                             _snow(22.0, 0.1, 0.018, 0.04))},
        "night": {"overlay": 0.45},
    },
    "snow": {
        "day": {"sky": "linear-gradient(180deg,#8fa2b5 0%,#b4c5d3 55%,#dbe5ec 100%)",
                "text": "dark",
                "elements": (*_clouds((0.06, 1.2, 4.0, 0.95, 0.0),
                                      (0.24, 0.95, 6.0, 0.9, 0.45)),
                             _snow(13.0, 0.15, 0.022))},
        "night": {"overlay": 0.45},
    },
    "heavy-snow": {
        "day": {"sky": "linear-gradient(180deg,#6b7d8e 0%,#93a5b4 55%,#c2cfd9 100%)",
                "text": "light",
                "elements": (*_clouds((0.04, 1.35, 5.0, 1.0, 0.0),
                                      (0.20, 1.05, 7.0, 0.95, 0.4)),
                             _snow(8.0, 0.3, 0.026, 0.05))},
        "night": {"overlay": 0.45},
    },
    "hot": {
        "day": {"sky": "linear-gradient(180deg,#d97a2b 0%,#f2a24b 55%,#ffc873 100%)",
                "text": "light",
                "elements": (dict(_SUN_DEFAULT, fx=0.5, fy=0.34, fd=0.46),
                             {"kind": "shimmer"})},
    },
    "frigid": {
        "day": {"sky": "linear-gradient(180deg,#7fa8cf 0%,#b3d2ea 55%,#e6f3fb 100%)",
                "text": "dark",
                "elements": (dict(_SUN_DEFAULT, fx=0.68, fy=0.24, fd=0.26, pale=1),
                             {"kind": "crystals", "spacing": 16.0})},
    },
    "unavailable": {
        "day": {"sky": "linear-gradient(180deg,#1a1d22 0%,#242830 100%)",
                "text": "light", "elements": ()},
    },
}


def scene(condition_id: object, is_day: bool = True) -> dict | None:
    """The scene config for a condition, night inheriting day where unset.

    Returns None for an unknown id; the widget renders the unavailable
    scene for that case itself.
    """
    if not isinstance(condition_id, str) or condition_id not in SCENES:
        return None
    entry = SCENES[condition_id]
    if is_day or "night" not in entry:
        return dict(entry["day"])
    night = dict(entry["night"])
    if "sky" not in night:
        night["sky"] = entry["day"]["sky"]
        night["text"] = entry["day"]["text"]
        night["elements"] = entry["day"]["elements"]
    return night


# U36: the new procedural sky keeps this registry's condition resolution and
# pinned text palette, but derives art from the hour and available weather
# amounts. The current Open-Meteo payload uses cloud cover to resolve the
# condition and then discards the number; these defaults keep live weather
# useful without changing that source contract. Pushed values take priority.
_SKY_FALLBACK: dict[str, tuple[int, str, float]] = {
    "clear": (5, "none", 0), "mostly-clear": (22, "none", 0),
    "partly-cloudy": (45, "none", 0), "mostly-cloudy": (72, "none", 0),
    "overcast": (90, "none", 0), "fog": (75, "fog", 0),
    "haze": (45, "haze", 0), "windy": (30, "none", 0),
    "drizzle": (70, "drizzle", .2), "rain": (85, "rain", .55),
    "showers": (65, "rain", .45), "heavy-rain": (95, "heavy", 1),
    "wintry-mix": (85, "mix", .65), "flurries": (65, "snow", .2),
    "snow": (85, "snow", .55), "heavy-snow": (95, "snow", 1),
    "thunderstorm": (95, "storm", .8),
    "thunderstorm-hail": (95, "storm", 1),
    "hot": (5, "none", 0), "frigid": (20, "none", 0),
    "unavailable": (0, "none", 0),
}

_SKY_HOURS: tuple[tuple[float, tuple[int, int, int], tuple[int, int, int]], ...] = (
    (0, (8, 14, 38), (24, 34, 72)),
    (5, (10, 18, 46), (38, 48, 92)),
    (6.2, (58, 72, 128), (242, 166, 90)),
    (8, (47, 128, 214), (150, 205, 245)),
    (17, (47, 128, 214), (150, 205, 245)),
    (19, (70, 90, 150), (248, 148, 84)),
    (20.3, (34, 44, 96), (196, 96, 96)),
    (21.5, (10, 18, 46), (38, 48, 92)),
    (24, (8, 14, 38), (24, 34, 72)),
)


def sky_inputs(
    condition: str, cloud_cover: object = None, precipitation: object = None,
) -> tuple[int, str, float]:
    """Return cover percent, precipitation kind, and intensity (0..1)."""
    cover, kind, intensity = _SKY_FALLBACK.get(condition, _SKY_FALLBACK["unavailable"])
    supplied_cover = _number(cloud_cover)
    if supplied_cover is not None and math.isfinite(supplied_cover):
        cover = round(max(0, min(100, supplied_cover)))
    supplied_precipitation = _number(precipitation)
    if supplied_precipitation is not None and math.isfinite(supplied_precipitation):
        intensity = round(max(0, min(1, supplied_precipitation / 5)), 3)
        if intensity == 0 and kind not in {"fog", "haze"}:
            kind = "none"
        elif intensity > 0 and kind not in {"snow", "mix", "storm"}:
            kind = "heavy" if intensity >= .8 else "rain"
    return cover, kind, intensity


def cloud_count(cover: int, wet: bool) -> int:
    """Deterministic count on a sixteen-cloud budget."""
    return min(16, round(max(0, min(100, cover)) * .16) + (3 if wet else 0))


def sky_colors(
    hour: float, is_day: bool, cover: int, wet: bool,
) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Interpolate the reviewed hour keys, then dim for cloud and rain."""
    if not math.isfinite(hour):
        hour = 12 if is_day else 0
    hour %= 24
    # The source's is_day flag is authoritative over the Mac's wall clock.
    if is_day and not 6.2 <= hour <= 20.3:
        hour = 12
    elif not is_day and 6.2 <= hour <= 20.3:
        hour = 0
    for left, right in zip(_SKY_HOURS, _SKY_HOURS[1:]):
        if left[0] <= hour <= right[0]:
            fraction = (hour - left[0]) / (right[0] - left[0])
            top = tuple(round(a + (b - a) * fraction) for a, b in zip(left[1], right[1]))
            bottom = tuple(round(a + (b - a) * fraction) for a, b in zip(left[2], right[2]))
            break
    dull = min(.85, max(0, min(100, cover)) / 100 * .6 + (.25 if wet else 0))
    grey = (118, 128, 142) if is_day else (40, 46, 58)
    top = tuple(round(a + (b - a) * dull) for a, b in zip(top, grey))
    bottom = tuple(round(a + (b - a) * dull * .9) for a, b in zip(bottom, grey))
    return top, bottom

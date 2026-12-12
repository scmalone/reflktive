"""Per-widget settings schemas.

Setting values are interpolated into rendered HTML and reach a Region both
from untrusted scene files and from Console ops, so every value passes
through `validate_setting` (ops: reject loudly) or `sanitize_settings`
(disk: fall back to the default) here. This module must stay importable from
`studio.scene` and the renderers without a cycle: it imports nothing from
`studio`.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class SettingField:
    key: str
    label: str
    type: str  # "text" | "number" | "choice" | "boolean"
    default: str | int | float | bool
    choices: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    max_length: int = 80
    pattern: str | None = None  # text only: the whole value must match (re.fullmatch)


@dataclass(frozen=True)
class WidgetSpec:
    kind: str
    label: str  # palette label, kept in step with studio/static/editor/shared.js
    settings: tuple[SettingField, ...] = ()
    source_id: str | None = None  # data source this kind reads; None = unbound
    # When set, `source_id` is only a prefix: each region completes it with
    # its own value for this setting (U17 push_data: "push:" + dataset).
    source_setting: str | None = None
    animated: bool = False  # opt in to the persistent live frame path


WIDGET_SPECS: dict[str, WidgetSpec] = {
    "clock": WidgetSpec(
        kind="clock",
        label="Clock",
        settings=(
            SettingField("format", "Format", "choice", "12h", choices=("12h", "24h")),
            SettingField("style", "Clock style", "choice", "Standard", choices=(
                "Standard", "Split-flap", "Seven-segment LED", "CRT scanline",
                "Rotoscoped ink", "Green phosphor", "Steampunk brass",
            )),
            SettingField("showSeconds", "Show seconds", "boolean", True),
            SettingField("showDate", "Show date", "boolean", True),
            SettingField("label", "Title", "text", ""),
            # Percent of the default size (U21); 100 renders as before.
            SettingField("size", "Size", "number", 100, minimum=40, maximum=200),
        ),
    ),
    "weather": WidgetSpec(
        kind="weather",
        label="Weather",
        settings=(
            SettingField("label", "Title", "text", ""),
            SettingField(
                "template", "Template", "choice", "Default",
                choices=("Default", "Alpine light", "Rainlight architecture",
                         "Contour atlas", "Nocturne coast", "Ink garden",
                         "Austin skyline", "Austin Capitol", "Automatic"),
            ),
            SettingField(
                "scenery", "Austin scenery", "choice", "Automatic",
                choices=("Automatic", "Sunny", "Partly cloudy", "Cloudy",
                         "Raining", "Thunderstorms", "Windy"),
            ),
            SettingField(
                "animation", "Default motion", "choice", "Animated",
                choices=("Animated", "Paused"),
            ),
            SettingField("animateCurrentIcon", "Animate today’s icon", "boolean", False),
            SettingField("showWind", "Show wind", "boolean", True),
        ),
        source_id="weather",
        animated=True,
    ),
    "ai_usage": WidgetSpec(
        kind="ai_usage",
        label="AI usage",
        settings=(
            SettingField("label", "Label", "text", "Usage"),
            # U21 ring paging: two rings per page, a clean cut every N seconds.
            SettingField("pageSeconds", "Page seconds", "number", 10, minimum=3, maximum=120),
        ),
        source_id="ai_usage",
    ),
    "sessions": WidgetSpec(
        kind="sessions",
        label="Sessions",
        settings=(
            SettingField("maxRows", "Max rows", "number", 8, minimum=1, maximum=20),
            SettingField("endedTtlSeconds", "Keep ended (s)", "number", 600, minimum=0),
        ),
        source_id="sessions",
    ),
    "push_data": WidgetSpec(
        kind="push_data",
        label="Push data",
        settings=(
            SettingField(
                "dataset", "Dataset", "text", "main",
                max_length=64, pattern=r"^[a-z0-9][a-z0-9_.:-]{0,63}$",
            ),
            SettingField("title", "Title", "text", "", max_length=80),
            SettingField("keys", "Keys", "text", "", max_length=200),
            SettingField("maxRows", "Max rows", "number", 6, minimum=1, maximum=12),
        ),
        source_id="push:",
        source_setting="dataset",
    ),
    "system_health": WidgetSpec(
        kind="system_health",
        label="System health",
        settings=(
            SettingField(
                "metrics", "Metrics", "text", "cpu,memory,battery,disk,network",
                max_length=80, pattern=r"^[a-z, ]*$",
            ),
            SettingField(
                "perPage", "Tiles per page", "choice", "auto",
                choices=("auto", "1", "2", "3", "4", "5"),
            ),
            SettingField("pageSeconds", "Page seconds", "number", 10, minimum=0, maximum=120),
            SettingField("cpuWarn", "CPU warn", "number", 85, minimum=1, maximum=100),
            SettingField("cpuCrit", "CPU crit", "number", 95, minimum=1, maximum=100),
            SettingField("memoryWarn", "Memory warn", "number", 85, minimum=1, maximum=100),
            SettingField("memoryCrit", "Memory crit", "number", 95, minimum=1, maximum=100),
            SettingField("diskWarn", "Disk warn", "number", 90, minimum=1, maximum=100),
            SettingField("diskCrit", "Disk crit", "number", 95, minimum=1, maximum=100),
            SettingField("batteryWarn", "Battery warn", "number", 20, minimum=0, maximum=100),
            SettingField("batteryCrit", "Battery crit", "number", 10, minimum=0, maximum=100),
        ),
        source_id="system",
    ),
    # No source (U23): the countdown state lives in `studio.timers`, driven
    # from the Console, and reaches the renderer through the context.
    "timer": WidgetSpec(
        kind="timer",
        label="Timer",
        settings=(
            SettingField("minutes", "Minutes", "number", 25, minimum=0.1, maximum=1440),
            SettingField("label", "Title", "text", "", max_length=40),
            SettingField("cycle", "Pomodoro cycle", "boolean", False),
            SettingField("breakMinutes", "Break minutes", "number", 5, minimum=0.1, maximum=120),
            SettingField("rounds", "Rounds", "number", 4, minimum=1, maximum=12),
            SettingField("autoStart", "Start next phase automatically", "boolean", True),
            SettingField("toast", "Notify when done", "boolean", True),
            SettingField("doneMinutes", "Keep done card (min)", "number", 5, minimum=0, maximum=60),
        ),
    ),
    # U25: headlines from the built-in `news` source. One source polls every
    # bundled feed; each region switches feeds on or off (owner 2A).
    "news": WidgetSpec(
        kind="news",
        label="News",
        settings=(
            SettingField("look", "Look", "choice", "focus", choices=("focus", "rows", "roll")),
            SettingField("rotateSeconds", "Rotate every (s)", "number", 15, minimum=5, maximum=300),
            SettingField("rollMinutes", "Roll every (min)", "number", 10, minimum=1, maximum=120),
            SettingField("showAges", "Show ages", "boolean", True),
            SettingField("longTitles", "Long titles", "choice", "clamp", choices=("clamp", "all")),
            SettingField("masthead", "Masthead", "text", "", max_length=40),
            SettingField("feedArs", "Ars Technica", "boolean", True),
            SettingField("feedElectrek", "Electrek", "boolean", True),
        ),
        source_id="news",
    ),
    # U28: the followed teams' games from the built-in `sports_scores`
    # source. One source polls ESPN for both teams; the widget has no
    # per-region settings (owner 1A: teams and cadence are source constants).
    "sports_scores": WidgetSpec(
        kind="sports_scores",
        label="Scores",
        settings=(),
        source_id="sports_scores",
    ),
    "photo": WidgetSpec(kind="photo", label="Photo"),
    "video": WidgetSpec(kind="video", label="Video"),
    "video_stream": WidgetSpec(kind="video_stream", label="Video stream"),
    "plugin": WidgetSpec(kind="plugin", label="Custom plugin"),
}

WIDGET_KINDS = frozenset(WIDGET_SPECS)


def _field(spec: WidgetSpec | None, key: object) -> SettingField | None:
    if spec is None or not isinstance(key, str):
        return None
    return next((f for f in spec.settings if f.key == key), None)


def default_settings(kind: str) -> dict:
    spec = WIDGET_SPECS.get(kind)
    if spec is None:
        return {}
    return {f.key: f.default for f in spec.settings}


def validate_setting(kind: str, key: str, value: object) -> str | int | float | bool:
    f = _field(WIDGET_SPECS.get(kind), key)
    if f is None:
        raise ValueError(f"{key!r} is not a setting of widget kind {kind!r}")
    return validate_field(f, value)


def validate_field(f: SettingField, value: object) -> str | int | float | bool:
    """One value against one field's rules (U18: template manifests check
    their defaults with it before their kind is registered)."""
    key = f.key
    if f.type == "text":
        if not isinstance(value, str):
            raise ValueError(f"{key!r} expects text, got {value!r}")
        if len(value) > f.max_length:
            raise ValueError(f"{key!r} exceeds the maximum length of {f.max_length}")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError(f"{key!r} must not contain control characters")
        if f.pattern is not None and re.fullmatch(f.pattern, value) is None:
            raise ValueError(f"{key!r} must match the pattern {f.pattern}")
        return value

    if f.type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key!r} expects a number, got {value!r}")
        try:
            finite = math.isfinite(value)
        except OverflowError:
            finite = False
        if not finite:
            raise ValueError(f"{key!r} must be a finite number")
        if f.minimum is not None and value < f.minimum:
            raise ValueError(f"{key!r} must be at least {f.minimum}")
        if f.maximum is not None and value > f.maximum:
            raise ValueError(f"{key!r} must be at most {f.maximum}")
        return value

    if f.type == "choice":
        if value not in f.choices:
            expected = ", ".join(repr(c) for c in f.choices)
            raise ValueError(f"{key!r} must be one of {expected}, got {value!r}")
        return value

    if not isinstance(value, bool):
        raise ValueError(f"{key!r} expects true or false, got {value!r}")
    return value


def sanitize_settings(kind: str, raw: object) -> dict:
    spec = WIDGET_SPECS.get(kind)
    if spec is None:
        return {}
    if not isinstance(raw, dict):
        return default_settings(kind)
    cleaned = {}
    for f in spec.settings:
        if f.key not in raw:
            cleaned[f.key] = f.default
            continue
        try:
            cleaned[f.key] = validate_setting(kind, f.key, raw[f.key])
        except ValueError:
            # Untrusted input, same policy as region_from_dict: an invalid
            # value from disk silently becomes the default.
            cleaned[f.key] = f.default
    if kind == "weather":
        private_keys = ["_weather_motion_offset"]
        if cleaned.get("animation") == "Paused":
            private_keys.append("_weather_motion_epoch")
        for key in private_keys:
            if key not in raw:
                continue
            try:
                cleaned[key] = validate_field(
                    SettingField(key, "", "number", 0, minimum=0), raw[key],
                )
            except ValueError:
                pass  # Invalid phase metadata falls back to the stable initial pose.
    return cleaned


def bound_source_id(kind: str, settings: object) -> str | None:
    """The one source a region of `kind` with these `settings` reads.

    None for an unknown kind or a kind with no source. A kind with no
    `source_setting` always reads `spec.source_id`. Otherwise the region's
    value for that setting (defaults filled in, `settings` ignored unless a
    dict) completes the prefix; an empty or invalid value binds nothing.
    """
    spec = WIDGET_SPECS.get(kind)
    if spec is None or spec.source_id is None:
        return None
    if spec.source_setting is None:
        return spec.source_id
    merged = default_settings(kind) | (settings if isinstance(settings, dict) else {})
    value = merged.get(spec.source_setting)
    if not isinstance(value, str) or not value:
        return None
    try:
        validate_setting(kind, spec.source_setting, value)
    except ValueError:
        return None
    return spec.source_id + value

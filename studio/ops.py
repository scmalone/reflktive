from __future__ import annotations
from dataclasses import replace
import time
from studio.scene import (
    Scene, Region, Split, SIZE_MODES, ALIGN_VALUES, FALLBACK_CAPABLE,
    clamp_split_percent,
)
from studio.widget_specs import WIDGET_SPECS, validate_setting


class InvalidOpError(ValueError):
    pass


def _region_index(op: dict) -> int:
    idx = op.get("region")
    if idx not in (0, 1):
        raise InvalidOpError(f"region must be 0 or 1, got {idx!r}")
    return idx


def _with_slots(scene: Scene, slots: list[Region | None], layout: str) -> Scene:
    # Layout changes keep the constrained split percentage the owner chose;
    # only the scene's region layout changes here.
    return replace(
        scene,
        regions=(slots[0], slots[1]),
        layout=layout,
    )


def _set_region(scene: Scene, idx: int, region: Region) -> Scene:
    regions = list(scene.regions)
    regions[idx] = region
    if scene.layout == "empty":
        layout = "full" if idx == 0 else "split"
    elif scene.layout == "full" and idx == 1:
        layout = "split"
    else:
        layout = scene.layout
    return _with_slots(scene, regions, layout)


def _replace_region(scene: Scene, idx: int, **changes) -> Scene:
    current = scene.regions[idx] or Region()
    return _set_region(scene, idx, replace(current, **changes))


def _widget(op: dict) -> str:
    widget = op.get("widget")
    # Registered template kinds (U18) are placeable too.
    if not isinstance(widget, str) or widget not in WIDGET_SPECS:
        raise InvalidOpError(f"unknown widget kind {widget!r}")
    return widget


def _target_index(target: object) -> int:
    if target in ("left", 0):
        return 0
    if target in ("right", 1):
        return 1
    raise InvalidOpError(f"target must be left, right, 0, or 1, got {target!r}")


def quick_widget_defaults(widget: str) -> dict:
    if widget == "weather":
        return {"settings": {"template": "Austin skyline"}}
    if widget == "clock":
        return {"settings": {"style": "Split-flap"}}
    if widget == "photo":
        return {"sizeMode": "stretch"}
    return {}


def apply_op(scene: Scene, op: dict) -> Scene:
    op_type = op.get("type")

    if op_type == "setWidget":
        idx = _region_index(op)
        widget = _widget(op)
        current = scene.regions[idx]
        changes = {"widget": widget}
        if current is None or current.widget != widget:
            # A kind change starts from the new kind's defaults: sanitizing
            # carried-over settings against the new schema would keep shared
            # keys (clock and ai_usage both have a label).
            changes["settings"] = {}
        if op.get("quick") is True:
            preset = quick_widget_defaults(widget)
            if current is not None and current.widget == widget and "settings" in preset:
                preset["settings"] = current.settings | preset["settings"]
            changes.update(preset)
        return _replace_region(scene, idx, **changes)

    if op_type == "setWidgetSetting":
        idx = _region_index(op)
        region = scene.regions[idx]
        if region is None:
            raise InvalidOpError(f"region {idx} is empty")
        key = op.get("key")
        try:
            value = validate_setting(region.widget, key, op.get("value"))
        except ValueError as exc:
            raise InvalidOpError(str(exc)) from exc
        settings = dict(region.settings)
        settings[key] = value
        if region.widget == "weather" and key == "animation":
            if value == "Paused" and region.settings.get("animation") != "Paused":
                # Persist the phase independently of changing weather/time data.
                # This is private metadata, not an editable setting field.
                settings["_weather_motion_epoch"] = max(0, time.time() - settings.get("_weather_motion_offset", 0))
            elif value == "Animated":
                if region.settings.get("animation") == "Paused":
                    settings["_weather_motion_offset"] = max(
                        0, time.time() - settings.get("_weather_motion_epoch", 0),
                    )
                settings.pop("_weather_motion_epoch", None)
        return _replace_region(scene, idx, settings=settings)

    if op_type in {"addWidget", "dropWidget"}:
        widget = _widget(op)
        target = op.get("target", "center")
        region = Region(widget=widget, **(quick_widget_defaults(widget) if op.get("quick") is True else {}))
        if target == "center":
            return _with_slots(scene, [region, None], "full")
        idx = _target_index(target)
        if scene.layout == "empty":
            slots = [None, None]
            slots[idx] = region
            return _with_slots(scene, slots, "split")
        if scene.layout == "full":
            existing = scene.regions[0]
            slots = [region, existing] if idx == 0 else [existing, region]
            return _with_slots(scene, slots, "split")
        slots = list(scene.regions)
        slots[idx] = region
        return _with_slots(scene, slots, "split")

    if op_type == "removeWidget":
        idx = _region_index(op)
        if scene.regions[idx] is None:
            raise InvalidOpError(f"region {idx} is empty")
        if scene.layout == "full":
            return _with_slots(scene, [None, None], "empty")
        slots = list(scene.regions)
        slots[idx] = None
        layout = "split" if any(slot is not None for slot in slots) else "empty"
        return _with_slots(scene, slots, layout)

    if op_type == "expandWidget":
        idx = _region_index(op)
        region = scene.regions[idx]
        if scene.layout != "split" or region is None:
            raise InvalidOpError("only a split widget can expand to full screen")
        return _with_slots(scene, [region, None], "full")

    if op_type == "moveWidget":
        source = _region_index({"region": op.get("source")})
        region = scene.regions[source]
        if region is None:
            raise InvalidOpError(f"region {source} is empty")
        target = op.get("target")
        if target == "center":
            return _with_slots(scene, [region, None], "full")
        target_idx = _target_index(target)
        if source == target_idx:
            return scene
        slots = list(scene.regions)
        slots[source], slots[target_idx] = slots[target_idx], slots[source]
        return _with_slots(scene, slots, "split")

    if op_type == "setSizeMode":
        idx = _region_index(op)
        mode = op.get("sizeMode")
        if mode not in SIZE_MODES:
            raise InvalidOpError(f"unknown sizeMode {mode!r}")
        return _replace_region(scene, idx, sizeMode=mode)

    if op_type == "setAlignH":
        idx = _region_index(op)
        val = op.get("alignH")
        if val not in ALIGN_VALUES:
            raise InvalidOpError(f"unknown alignH {val!r}")
        return _replace_region(scene, idx, alignH=val)

    if op_type == "setAlignV":
        idx = _region_index(op)
        val = op.get("alignV")
        if val not in ALIGN_VALUES:
            raise InvalidOpError(f"unknown alignV {val!r}")
        return _replace_region(scene, idx, alignV=val)

    if op_type == "setPhotoIndex":
        idx = _region_index(op)
        photo_index = op.get("photoIndex")
        if not isinstance(photo_index, int) or photo_index < 0:
            raise InvalidOpError(f"invalid photoIndex {photo_index!r}")
        return _replace_region(scene, idx, photoIndex=photo_index)

    if op_type == "setRegionFallback":
        idx = _region_index(op)
        region = scene.regions[idx]
        if region is None:
            raise InvalidOpError(f"region {idx} is empty")
        value = op.get("value")
        if value != "" and value not in FALLBACK_CAPABLE:
            raise InvalidOpError(f"{value!r} is not a fallback-capable widget kind")
        return _replace_region(scene, idx, fallback=value)

    if op_type == "setSplitOrientation":
        orientation = op.get("orientation")
        if orientation != "vertical":
            raise InvalidOpError(f"unknown orientation {orientation!r}")
        return replace(
            scene,
            split=Split(orientation="vertical", percent=scene.split.percent),
        )

    if op_type == "setSplitPercent":
        percent = op.get("percent")
        if isinstance(percent, bool) or not isinstance(percent, int):
            raise InvalidOpError(f"invalid percent {percent!r}")
        if not 20 <= percent <= 80:
            raise InvalidOpError(
                f"invalid percent {percent!r}; the constrained split is 20-80"
            )
        return replace(
            scene,
            split=Split(orientation="vertical", percent=clamp_split_percent(percent)),
        )

    if op_type == "setLayout":
        layout = op.get("layout")
        if layout not in {"empty", "full", "split"}:
            raise InvalidOpError(f"unknown layout {layout!r}")
        if layout == "empty":
            return _with_slots(scene, [None, None], "empty")
        if layout == "split":
            if scene.layout == "split":
                return scene
            if scene.layout == "empty":
                return _with_slots(scene, [None, None], "split")
            keep = op.get("keep", "left")
            if keep not in ("left", "right"):
                raise InvalidOpError(f"keep must be left or right, got {keep!r}")
            existing = scene.regions[0]
            slots = [existing, None] if keep == "left" else [None, existing]
            return _with_slots(scene, slots, "split")
        # full
        if scene.layout == "full":
            return scene
        occupied = [index for index in (0, 1) if scene.regions[index] is not None]
        if not occupied:
            return _with_slots(scene, [None, None], "empty")
        if len(occupied) == 1:
            keep_index = occupied[0]
        else:
            keep = op.get("keep")
            if keep not in ("left", "right"):
                raise InvalidOpError(
                    "a full layout from two occupied regions needs keep left or right"
                )
            keep_index = 0 if keep == "left" else 1
        return _with_slots(scene, [scene.regions[keep_index], None], "full")

    raise InvalidOpError(f"unknown op type {op_type!r}")

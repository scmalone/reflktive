from __future__ import annotations
from dataclasses import dataclass, asdict, field

from studio.widget_specs import WIDGET_SPECS, sanitize_settings

PANEL_WIDTH = 1280
PANEL_HEIGHT = 480
_V1_PROBE_CANVAS = (240, 320)

SIZE_MODES = ("contain", "cover", "stretch", "actual")
ALIGN_VALUES = ("start", "center", "end")

# Kinds a region may fall back to while its primary source degrades (U5):
# every source-bound kind plus the clock. Computed, not hardcoded, so a
# same-wave source-bound widget joins without an edit here. Media and plugin
# kinds are never fallback targets.
FALLBACK_CAPABLE = frozenset(
    {kind for kind, spec in WIDGET_SPECS.items() if spec.source_id} | {"clock"}
)


def region_from_dict(d: dict) -> "Region":
    # Scene files are untrusted input: the values are interpolated into class
    # names and attributes downstream, so an unknown one becomes the default
    # rather than reaching the rendered HTML. A widget kind not in WIDGET_SPECS
    # — including kinds retired from the specs, like the old agent turn card —
    # loads as a clock; the guard runs before Region sanitizes settings, so the
    # region gets clock defaults instead of an empty dict.
    return Region(
        **{
            **d,
            # WIDGET_SPECS, not the import-time WIDGET_KINDS: template kinds
            # (U18) register at startup, before the store loads.
            "widget": d["widget"] if d.get("widget") in WIDGET_SPECS else "clock",
            "sizeMode": d["sizeMode"] if d.get("sizeMode") in SIZE_MODES else "contain",
            "alignH": d["alignH"] if d.get("alignH") in ALIGN_VALUES else "center",
            "alignV": d["alignV"] if d.get("alignV") in ALIGN_VALUES else "center",
            "fallback": d["fallback"] if d.get("fallback") in FALLBACK_CAPABLE else "",
        }
    )

def clamp_split_percent(value: int) -> int:
    return max(20, min(80, value))


@dataclass(frozen=True)
class Canvas:
    width: int = PANEL_WIDTH
    height: int = PANEL_HEIGHT


@dataclass(frozen=True)
class Split:
    orientation: str = "vertical"  # left/right only; legacy horizontal is migrated
    percent: int = 50


@dataclass(frozen=True)
class Region:
    widget: str = "clock"
    sizeMode: str = "contain"       # "contain" | "cover" | "stretch" | "actual"
    alignH: str = "center"          # "start" | "center" | "end"
    alignV: str = "center"
    photoIndex: int = 0
    settings: dict = field(default_factory=dict, hash=False)
    fallback: str = ""              # fallback-capable kind shown while the primary source degrades

    def __post_init__(self):
        # Settings are interpolated into rendered HTML and arrive untrusted
        # from scene files, so they normalize against the widget's schema at
        # construction, like region_from_dict normalizes the other fields.
        object.__setattr__(self, "settings", sanitize_settings(self.widget, self.settings))


@dataclass(frozen=True)
class Scene:
    canvas: Canvas
    split: Split
    regions: tuple[Region | None, Region | None]
    layout: str = "empty"  # "empty" | "full" | "split"

    @staticmethod
    def default() -> "Scene":
        return Scene(
            canvas=Canvas(),
            split=Split(),
            regions=(None, None),
            layout="empty",
        )

    def to_dict(self) -> dict:
        return {
            "canvas": asdict(self.canvas),
            "split": asdict(self.split),
            "regions": [asdict(r) if r is not None else None for r in self.regions],
            "layout": self.layout,
        }

    @staticmethod
    def from_dict(d: dict) -> "Scene":
        regions = d.get("regions", [])
        if len(regions) > 2:
            raise ValueError("Scene supports at most two regions")
        canvas = Canvas(**d.get("canvas", {}))
        # Studio v1 initially persisted the generic TRCC probe dimensions. They
        # are not the Trofeo Vision display contract, so migrate that one known
        # temporary value while preserving any future device-negotiated size.
        if (canvas.width, canvas.height) == _V1_PROBE_CANVAS:
            canvas = Canvas()
        parsed_regions = [region_from_dict(region) if region is not None else None for region in regions]
        parsed_regions.extend([None] * (2 - len(parsed_regions)))
        layout = d.get("layout")
        if layout not in {"empty", "full", "split"}:
            occupied = sum(region is not None for region in parsed_regions)
            if occupied == 0:
                layout = "empty"
            elif len(regions) == 2:
                layout = "split"
            else:
                layout = "full"
        if layout == "empty":
            parsed_regions = [None, None]
        elif layout == "full":
            full_region = next((region for region in parsed_regions if region is not None), None)
            parsed_regions = [full_region, None]
        # The split is always vertical (legacy horizontal is migrated), but
        # the constrained percentage is owner-chosen and must survive a
        # reload. Missing or invalid values keep the 50% default.
        raw_percent = (d.get("split") or {}).get("percent", 50)
        if isinstance(raw_percent, bool) or not isinstance(raw_percent, int):
            percent = 50
        else:
            percent = clamp_split_percent(raw_percent)
        split = Split(orientation="vertical", percent=percent)
        return Scene(
            canvas=canvas,
            split=split,
            regions=(parsed_regions[0], parsed_regions[1]),
            layout=layout,
        )

    def to_json(self) -> str:
        import json
        return json.dumps(self.to_dict())

    @staticmethod
    def from_json(s: str) -> "Scene":
        import json
        return Scene.from_dict(json.loads(s))

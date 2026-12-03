from __future__ import annotations
import dataclasses
import html
import logging
import os
from studio.scene import Canvas, Scene, Region, Split, FALLBACK_CAPABLE
from studio.sources.context import RenderContext
from studio.widgets import widget_html
from studio.widgets.state import source_view

_VARIANT_CSS = {"A": "/static/console.css", "B": "/static/workbench.css"}
_VARIANT_CLASS = {"A": "A", "B": "B"}

# Primary states that swap in the fallback body (U5). Idle does not: the
# session ended, and U4's dimmed primary is the correct treatment there.
_FALLBACK_STATES = frozenset({"error", "unavailable"})

logger = logging.getLogger(__name__)

# U20 render boundary: region index -> (widget kind, exception type) of the
# widget that raised in the most recent compose of that region. Doubles as
# the log flood guard (one traceback per failure until the region renders
# cleanly again) and as the source of `/why`'s `render_error`.
_render_failures: dict[int, tuple[str, str]] = {}


def render_failed(index: int) -> bool:
    return index in _render_failures


def _placeholder(region: Region, kind: str) -> str:
    return (
        f'<div class="w-inner mode-{region.sizeMode}">'
        f'<div class="state-unavailable">'
        f'<div class="state-unavailable-title">Widget error</div>'
        f'<div class="state-unavailable-reason">{html.escape(kind)}</div>'
        f"</div></div>"
    )


class _Boundary:
    """Wraps every `widget_html` call for one region in one compose."""

    def __init__(self, index: int, record: bool):
        self.index = index
        self.record = record
        self.failed = False

    def widget(self, region: Region, *args, **kwargs) -> str:
        try:
            # Acceptance-gate fault injection only (U20); unset in real runs.
            if os.environ.get("THERMALRIGHT_TEST_RAISE_WIDGET") == region.widget:
                raise RuntimeError("test-injected widget failure")
            return widget_html(region, *args, **kwargs)
        except Exception as exc:
            self.failed = True
            key = (region.widget, type(exc).__name__)
            if self.record and _render_failures.get(self.index) == key:
                logger.debug("region %d: widget %s still raising", self.index, region.widget)
            else:
                logger.exception("region %d: widget %s raised; rendering placeholder", self.index, region.widget)
            if self.record:
                _render_failures[self.index] = key
            return _placeholder(region, region.widget)

    def close(self, opening: str) -> str:
        """Mark the region's opening tag and settle the failure record."""
        if not self.failed:
            if self.record:
                _render_failures.pop(self.index, None)
            return opening
        return f'{opening[:-1]} data-render-error="1">'


def _flex_style(percent: int) -> str:
    return f"flex:0 0 {percent}%"


def _slot_div(
    scene: Scene, index: int, percent: int, context: RenderContext | None = None, record: bool = False
) -> str:
    region = scene.regions[index]
    boundary = _Boundary(index, record)
    if region is None:
        if record:
            _render_failures.pop(index, None)
        return (
            f'<div class="region empty-slot" id="region-{index}" '
            f'data-slot="{index}" style="{_flex_style(percent)}">'
            '<div class="empty-slot-label">Drop widget here</div></div>'
        )
    view = source_view(region, context)
    if view is None:
        body = boundary.widget(region, context, width_percent=percent, slot_index=index)
        opening = boundary.close(
            f'<div class="region widget" id="region-{index}" '
            f'data-align-h="{region.alignH}" data-align-v="{region.alignV}" '
            f'data-slot="{index}" style="{_flex_style(percent)}">'
        )
        return f"{opening}{body}</div>"
    opening = (
        f'<div class="region widget" id="region-{index}" '
        f'data-align-h="{region.alignH}" data-align-v="{region.alignV}" '
        f'data-slot="{index}" data-source-state="{view.state}" '
        f'style="{_flex_style(percent)}">'
    )
    if region.fallback in FALLBACK_CAPABLE and view.state in _FALLBACK_STATES:
        # U5: a configured fallback replaces the primary body while the source
        # is degraded. The fallback widget renders with its own defaults and
        # reads its own source when it has one; the primary's state pill still
        # shows for the state that has one (error), and a one-line note under
        # the body names the primary kind, its state and the failure (U21:
        # "weather · error: weather fetch failed · showing fallback").
        reason = f": {view.reason}" if view.reason else ""
        body = (
            f"{boundary.widget(Region(widget=region.fallback), context, width_percent=percent)}"
            f'<div class="fallback-note" data-fallback-state="{html.escape(view.state)}">'
            f"{html.escape(f'{region.widget} · {view.state}{reason} · showing fallback')}</div>"
        )
        if view.pill is not None:
            body = f'{body}<div class="state-pill">{html.escape(view.pill)}</div>'
    elif view.state == "unavailable":
        body = (
            f'<div class="w-inner mode-{region.sizeMode}">'
            f'<div class="state-unavailable">'
            f'<div class="state-unavailable-title">Unavailable</div>'
            f'<div class="state-unavailable-reason">{html.escape(view.reason)}</div>'
            f"</div></div>"
        )
    else:
        body = boundary.widget(region, context, width_percent=percent)
        if view.pill is not None:
            body = f'{body}<div class="state-pill">{html.escape(view.pill)}</div>'
    return f"{boundary.close(opening)}{body}</div>"


def _build_canvas(
    scene: Scene, context: RenderContext | None = None, overlay_html: str = "", record: bool = False
) -> str:
    # Only the panel compose records failures (`record`): `/why` and the log
    # guard describe the glass, not a Console preview. Slots outside the
    # current layout drop their record so a regrown layout starts clean.
    if record:
        live = {"empty": set(), "full": {0}}.get(scene.layout, {0, 1})
        for index in list(_render_failures):
            if index not in live:
                del _render_failures[index]
    dimensions = f'width:{scene.canvas.width}px;height:{scene.canvas.height}px'
    if scene.layout == "empty":
        return f'''<div class="canvas empty" style="{dimensions}">
          <div class="empty-canvas-label">Drop a widget here</div>{overlay_html}
        </div>'''
    if scene.layout == "full":
        return f'''<div class="canvas full" style="{dimensions}">
          {_slot_div(scene, 0, 100, context, record)}{overlay_html}
        </div>'''
    region0 = _slot_div(scene, 0, 50, context, record)
    region1 = _slot_div(scene, 1, 50, context, record)
    return f'''<div class="canvas vertical split" style="{dimensions}">
      {region0}
      <div class="divider"></div>
      {region1}{overlay_html}
    </div>'''


def compose_scene_html(scene: Scene, variant: str, context: RenderContext | None = None) -> str:
    if variant not in _VARIANT_CSS:
        raise ValueError(f"unknown variant {variant!r}")

    canvas = _build_canvas(scene, context)

    return f'''<!doctype html>
<html><head><meta charset="utf-8">
<link rel="stylesheet" href="/static/widgets.css">
<link rel="stylesheet" href="{_VARIANT_CSS[variant]}">
</head><body>
<div class="{_VARIANT_CLASS[variant]}">
{canvas}
</div>
</body></html>'''


def compose_canvas_html(
    scene: Scene,
    context: RenderContext | None = None,
    overlay_html: str = "",
    record: bool = True,
) -> str:
    """Render just the canvas (used for panel output) — no studio shell CSS.

    `overlay_html` is scene-level markup (the U13 interrupt notice and work
    toast) injected inside `.canvas`, over the regions. The default keeps
    every existing caller byte-compatible.

    `record=False` is the editor preview's composition (S01-preview): a
    failing widget still draws its placeholder, but the panel's failure
    record (`/why`, the log flood guard) is neither written nor pruned.
    """
    canvas = _build_canvas(scene, context, overlay_html, record=record)

    return f'''<!doctype html>
<html><head><meta charset="utf-8">
<link rel="stylesheet" href="/static/widgets.css">
</head><body>
{canvas}
</body></html>'''


def compose_preview_region_html(
    region: Region,
    context: RenderContext | None,
    width_percent: int,
    *,
    canvas: Canvas | None = None,
    split: Split | None = None,
) -> str:
    """S10: one selected region of the draft, preview-safe (`record=False`).

    Full width composes the panel's full layout. Half width composes a split
    canvas with the region in the left slot and the caller screenshots only
    the left 640 px, exactly the S04 audit's half-frame method (a clip of the
    left half of a split canvas). The other slot is outside the captured
    area, so no other region's data can enter the frame. `overflow:hidden`
    keeps a scrollbar out of the clip.

    `canvas` and `split` carry the selected draft's own values (S10-005) so
    the frame is drawn at the draft's real panel content size rather than at
    constructor defaults. Split is normalized to vertical 50% on load and by
    every op, so in practice only the canvas size can differ.

    A failing widget still draws its placeholder (`data-render-error="1"`)
    but writes nothing to the panel's failure record: the caller decides how
    to report the failure, never a screenshot of the placeholder as if it
    were the requested state.
    """
    layout = "full" if width_percent >= 100 else "split"
    scene = Scene(
        canvas=canvas if canvas is not None else Canvas(),
        split=split if split is not None else Split(),
        regions=(region, None),
        layout=layout,
    )
    canvas_html = _build_canvas(scene, context, "", record=False)

    return f'''<!doctype html>
<html><head><meta charset="utf-8">
<link rel="stylesheet" href="/static/widgets.css">
<style>html,body{{margin:0;overflow:hidden}}</style>
</head><body>
{canvas_html}
</body></html>'''


def compose_scene_thumbnail_html(
    scene: Scene,
    context: RenderContext | None,
    render_width: int,
    render_height: int,
    thumb_width: int,
    thumb_height: int,
) -> str:
    """A saved-scene thumbnail (S01B): the same preview-safe, non-recording
    composition as the editor channel (`record=False`) — a failing widget
    still draws its placeholder, but the panel's failure record is neither
    written nor pruned — rendered at the panel's native resolution and
    scaled down by a CSS transform so the production widget/CSS layout
    (fonts, wrapping, breakpoints) matches what the panel would show,
    rather than a relayout at thumbnail size. The caller screenshots this
    document at exactly `thumb_width` x `thumb_height`; the transform keeps
    the aspect ratio identical to `render_width`:`render_height` as long as
    the caller passes a matching pair."""
    sized_scene = dataclasses.replace(
        scene, canvas=dataclasses.replace(scene.canvas, width=render_width, height=render_height)
    )
    canvas = _build_canvas(sized_scene, context, "", record=False)
    scale_x = thumb_width / render_width
    scale_y = thumb_height / render_height

    return f'''<!doctype html>
<html><head><meta charset="utf-8">
<link rel="stylesheet" href="/static/widgets.css">
</head><body style="margin:0;width:{thumb_width}px;height:{thumb_height}px;overflow:hidden">
<div style="width:{render_width}px;height:{render_height}px;transform:scale({scale_x},{scale_y});transform-origin:top left">
{canvas}
</div>
</body></html>'''

"""Widget renderers, one module per kind.

`widget_html` dispatches by `region.widget`; an unknown kind falls through to
the photo renderer, as before. `widget_html` and `PHOTOS` keep their names so
`studio.templates` and the tests import them unchanged. Renderers read values
from `region.settings` (already schema-sanitized) with `default_settings` as
the fallback, and pass every text value through `html.escape`.

ai_usage (U11), sessions (U12), weather (U15), and push_data (U17) read
their data from the context directly — their payload keys (rings, rows,
temperature/summary/wind_mph/place, fields/title) are data, not settings —
and compute their own settings from the region settings plus defaults.
timer (U23) has no source: its countdown view comes from `context.timers`,
keyed by the region index the templates pass as `slot_index`.
Source data is untrusted in all paths — unknown keys are ignored and every
text value is escaped.
"""

from __future__ import annotations

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.widget_specs import WIDGET_SPECS, default_settings, validate_setting
from studio.widgets.ai_usage import render_ai_usage
from studio.widgets.clock import render_clock
from studio.widgets.media import render_media
from studio.widgets.news import render_news
from studio.widgets.photo import PHOTOS, render_photo
from studio.widgets.push_data import render_push_data
from studio.widgets.sessions import render_sessions
from studio.widgets.sports_scores import render_sports_scores
from studio.widgets.system_health import render_system_health
from studio.widgets.template import render_template
from studio.widgets.timer import render_timer
from studio.widget_templates import TEMPLATES
from studio.widgets.weather import render_weather

__all__ = ["widget_html", "has_animated_widget", "PHOTOS"]


def has_animated_widget(scene) -> bool:
    """Whether a visible region opts in; hidden regions cannot drive the panel."""
    slots = {"empty": (), "full": (0,), "split": (0, 1)}[scene.layout]
    return any(
        scene.regions[index] is not None
        and WIDGET_SPECS[scene.regions[index].widget].animated
        for index in slots
    )


def _accepted_settings(region: Region, context: RenderContext | None) -> dict:
    if context is None:
        return {}
    spec = WIDGET_SPECS.get(region.widget)
    if spec is None or spec.source_id is None:
        return {}
    snapshot = context.sources.get(spec.source_id)
    if snapshot is None:
        return {}
    accepted = {}
    for key, value in snapshot.data.items():
        try:
            accepted[key] = validate_setting(region.widget, key, value)
        except ValueError:
            continue
    return accepted


def _merged_settings(region: Region, context: RenderContext | None) -> dict:
    settings = default_settings(region.widget) | region.settings
    settings.update(_accepted_settings(region, context))
    return settings


def widget_html(
    region: Region,
    context: RenderContext | None = None,
    width_percent: int = 100,
    slot_index: int = 0,
) -> str:
    if region.widget == "clock":
        # U34: the slot's width share picks the long or short date.
        return render_clock(region, width_percent=width_percent)
    if region.widget == "weather":
        # U34: the slot's width share picks the full or stacked layout.
        return render_weather(region, context=context, width_percent=width_percent)
    if region.widget == "ai_usage":
        return render_ai_usage(region, context=context)
    if region.widget == "sessions":
        # Snapshot data does not flow through the settings merge: the rows
        # come straight from the sessions source's snapshot data.
        return render_sessions(region, context=context, width_percent=width_percent)
    if region.widget == "push_data":
        # Same as sessions: the rows are the fields of the region's bound
        # push:<dataset> snapshot, read from the context.
        return render_push_data(region, context=context)
    if region.widget == "system_health":
        # Metric tiles from the static `system` snapshot. The slot's width
        # share decides tile density and paging (U19); no other kind reads it.
        return render_system_health(region, context=context, width_percent=width_percent)
    if region.widget == "news":
        # Headlines from the `news` snapshot; the slot's width share picks the
        # half layout (fewer rows, one next item) (U25).
        return render_news(region, context=context, width_percent=width_percent)
    if region.widget == "sports_scores":
        # Scorebug or last/next card from the `sports_scores` snapshot; the
        # slot's width share picks the half layout (U28).
        return render_sports_scores(region, context=context, width_percent=width_percent)
    if region.widget == "timer":
        # No source (U23): the countdown view for this region comes from
        # `context.timers[slot_index]`; only this kind reads the index.
        return render_timer(
            region, context=context, slot_index=slot_index, width_percent=width_percent
        )
    if region.widget in TEMPLATES:
        # U18: a folder-defined kind, drawn in a sandboxed iframe over its
        # region's pushed dataset.
        return render_template(region, TEMPLATES[region.widget], context=context)
    if region.widget in ("video", "video_stream", "plugin"):
        return render_media(region)
    return render_photo(region)

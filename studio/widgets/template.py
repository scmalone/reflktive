"""Template widget renderer (U18): one sandboxed iframe per template region.

The frame's `sandbox` is exactly `allow-scripts`, so the template's inline
script runs in an opaque origin: it cannot read the parent page, storage or
cookies, submit forms, open popups or navigate the top page. A CSP meta tag
blocks every network fetch (scripts, styles and images only inline or as
`data:`). The script reads one JSON block, `#studio-data`:
`{"kind", "dataset", "settings", "data"}`, where `data` is the region's
pushed snapshot data or null when nothing was pushed.

Known limit (packet, accepted): a sandboxed frame can still navigate itself
to an outside URL, which CSP cannot block. Templates are owner-local code.

The pill, the Unavailable card and the render boundary come from
`studio.templates` through the bound `push:<dataset>` source, as for
`push_data`; nothing here draws them.
"""
from __future__ import annotations

import html
import json

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.widget_specs import bound_source_id, default_settings

CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data:; font-src data:"
)
BASE_STYLE = (
    "html,body{margin:0;width:100%;height:100%;background:transparent;"
    "color:#f2f5fa;font-family:-apple-system,sans-serif;overflow:hidden}"
)


def _script_json(value: object) -> str:
    """JSON that no string value can break out of: `<`, `>` and `&` become
    `\\u003c`, `\\u003e` and `\\u0026`, so `</script>` never appears."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


def render_template(region: Region, template, context: RenderContext | None = None) -> str:
    settings = default_settings(region.widget) | region.settings
    source_id = bound_source_id(region.widget, region.settings)
    snapshot = context.sources.get(source_id) if context is not None and source_id else None
    data = snapshot.data if snapshot is not None and isinstance(snapshot.data, dict) else None
    payload = {
        "kind": region.widget,
        "dataset": settings.get("dataset"),
        "settings": settings,
        "data": data,
    }
    try:
        data_json = _script_json(payload)
    except ValueError:
        # NaN or infinity in pushed data is not JSON; the template's parse
        # would throw and leave a blank frame, so send no data instead.
        data_json = _script_json(payload | {"data": None})
    doc = (
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
        f"<style>{BASE_STYLE}</style>"
        f'<script type="application/json" id="studio-data">{data_json}</script>'
        f"</head><body>{template.html}</body></html>"
    )
    return (
        f'<div class="w-inner mode-{region.sizeMode} tpl-fill" data-template="{html.escape(region.widget)}">'
        f'<iframe class="tpl-frame" sandbox="allow-scripts" title="{html.escape(template.label)}" '
        f'srcdoc="{html.escape(doc, quote=True)}"></iframe></div>'
    )

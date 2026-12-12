"""Push data widget (U17): titled key/value rows from one pushed dataset.

Any local program POSTs `{"source_id": "push:<name>", "kind": "update",
"payload": {"fields": {...}, "title": "..."}}` to loopback /events (see
docs/push-data.md). A region binds one dataset through its
`dataset` setting: `bound_source_id("push_data", region.settings)` names
`push:<dataset>`, and the rows come from that snapshot's `data["fields"]`.
Like sessions, snapshot data does not flow through the settings merge, so
the dispatch passes the `RenderContext`.

Stale, error and unavailable are not handled here: the state pill, the
Unavailable card and U5 fallback come from `studio.widgets.state`, which
follows the same bound source. This widget only adds the error message line.
Pushed data is untrusted: every text value is escaped, and every empty state
says what is missing instead of rendering blank.

This file is the worked example in docs/widget-recipe.md: copy its shape
(one public render function, small private helpers, plain f-string HTML).
"""
from __future__ import annotations

import html
import json

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot
from studio.widget_specs import bound_source_id, default_settings

EMPTY_VALUE = "\u2014"  # em dash: a listed key that is absent, or a null value
# U29: a payload sanity ceiling only; the browser fits the wrapped rows.
MAX_LABEL = 500
MAX_VALUE = 500
MAX_ERROR = 80


# Fit after the full card (including any error line) is laid out.
_FIT_ROWS = """<script>
(() => {
    const widget = document.currentScript.parentElement;
    document.addEventListener("DOMContentLoaded", fitPushRows, {once: true});
    function fitPushRows() {
        const rows = [...widget.querySelectorAll(".push-row")];
        const fits = () => widget.scrollHeight <= widget.clientHeight &&
            rows.every(row => row.hidden || row.firstElementChild.scrollWidth <= row.firstElementChild.clientWidth);
        const setSize = size => widget.style.setProperty("--push-size", size + "px");

        if (fits()) return;
        setSize(16);
        if (fits()) {
            let low = 16;
            let high = 48;
            while (low + 1 < high) {
                const size = Math.floor((low + high) / 2);
                setSize(size);
                if (fits()) low = size;
                else high = size;
            }
            setSize(low);
            return;
        }

        let more = widget.querySelector(".push-more");
        if (!more) {
            more = document.createElement("div");
            more.className = "push-more";
            widget.querySelector(".push-rows").after(more);
        }
        let omitted = parseInt(more.textContent.slice(1), 10) || 0;
        // Keep the leading rows in their configured order. An unbreakable key
        // that exceeds its column even at the floor also ends the visible list.
        for (const row of rows.reverse()) {
            row.hidden = true;
            more.textContent = "+" + (++omitted) + " more";
            if (fits()) break;
        }
    }
})();
</script>"""


def render_push_data(region: Region, context: RenderContext | None = None) -> str:
    settings = default_settings("push_data") | region.settings
    dataset = str(settings["dataset"])
    snapshot = _snapshot(region, context)
    data = snapshot.data if snapshot is not None and isinstance(snapshot.data, dict) else {}
    title = _title(settings, data, dataset)

    if snapshot is None:
        body = (
            _empty_line(f"No data pushed to push:{dataset}")
            + _empty_line("POST /events (see the README)")
        )
    else:
        body = _body(data.get("fields"), settings, dataset) + _error_line(snapshot)

    return (
        f'<div class="w-inner mode-{region.sizeMode} push-fill">'
        f'<div class="push-title">{html.escape(title)}</div>{body}</div>'
    )


def _snapshot(region: Region, context: RenderContext | None) -> SourceSnapshot | None:
    if context is None:
        return None
    source_id = bound_source_id("push_data", region.settings)
    if source_id is None:
        return None
    return context.sources.get(source_id)


def _title(settings: dict, data: dict, dataset: str) -> str:
    # Precedence: the region's title setting, then the pushed title, then
    # the dataset name. A pushed `"title": null` clears the pushed title.
    if settings["title"]:
        return str(settings["title"])
    pushed = data.get("title")
    if isinstance(pushed, str) and pushed:
        return pushed
    return dataset


def _body(fields: object, settings: dict, dataset: str) -> str:
    if not isinstance(fields, dict):
        return _empty_line(f"push:{dataset} has no fields object")
    if not fields:
        return _empty_line(f"No fields in push:{dataset}")

    keys = _listed_keys(settings) or sorted(fields)
    limit = max(1, int(settings["maxRows"]))
    rows = "".join(_row_html(key, fields) for key in keys[:limit])
    more = len(keys) - limit
    more_html = f'<div class="push-more">+{more} more</div>' if more > 0 else ""
    return f'<div class="push-rows">{rows}</div>{more_html}{_FIT_ROWS}'


def _listed_keys(settings: dict) -> list[str]:
    # "b, a,, missing" -> ["b", "a", "missing"]; empty means "every key".
    return [key.strip() for key in str(settings["keys"]).split(",") if key.strip()]


def _row_html(key: str, fields: dict) -> str:
    value = _value_text(fields[key]) if key in fields else EMPTY_VALUE
    return (
        f'<div class="push-row">'
        f'<span class="push-key">{html.escape(_clip(key, MAX_LABEL))}</span>'
        f'<span class="push-value">{html.escape(_clip(value, MAX_VALUE))}</span>'
        f"</div>"
    )


def _value_text(value: object) -> str:
    # bool before numbers: True is also an int in Python.
    if value is None:
        return EMPTY_VALUE
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return value
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _clip(text: str, limit: int) -> str:
    # The result is at most `limit` characters, the last one an ellipsis.
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def _error_line(snapshot: SourceSnapshot) -> str:
    if not snapshot.error:
        return ""
    return f'<div class="push-error">{html.escape(_clip(str(snapshot.error), MAX_ERROR))}</div>'


def _empty_line(text: str) -> str:
    return f'<div class="push-empty">{html.escape(text)}</div>'

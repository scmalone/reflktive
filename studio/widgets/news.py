"""News widget (U25): headlines from the built-in `news` source.

Three looks in one widget so all of them can be judged on the glass
(`docs/design/news.md`): one-story focus (default), headline rows, and a
newspaper roll. Focus and roll pick their story from `context.now`, so
rotation needs no runtime state: every render is a pure function of the
snapshot, the settings and the time.

Text only. Stale, error and unavailable come from `studio.widgets.state`
like every sourced kind. Snapshot data is untrusted: every story is
type-checked and every text value is escaped once.
"""
from __future__ import annotations

import html
import math

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.widget_specs import default_settings
from studio.widgets.frame import age_text, count_text, frame

BUFFER_SIZE = 12
ROWS_FULL = 5
ROWS_HALF = 4
NEXT_FULL = 2
NEXT_HALF = 1
# Long titles "all" (U32): fewer, taller rows per page, paged on rotateSeconds.
ROWS_ALL_FULL = 3
ROWS_ALL_HALF = 2
# Feed id -> its on/off setting. A story from a feed with no switch (a feed
# added to FEEDS before its setting) shows rather than vanishing.
FEED_SWITCHES = {"ars": "feedArs", "electrek": "feedElectrek"}
# Feed id -> the footer's display name, matching `studio.sources.news.FEEDS`.
FEED_NAMES = {"ars": "Ars Technica", "electrek": "Electrek"}


def render_news(
    region: Region, context: RenderContext | None = None, width_percent: int = 100
) -> str:
    settings = default_settings("news") | region.settings
    look = settings["look"] if settings["look"] in ("focus", "rows", "roll") else "focus"
    long_titles = "all" if settings["longTitles"] == "all" else "clamp"
    full = width_percent >= 100
    now = context.now if context is not None else 0.0

    feeds_on = [feed for feed, key in FEED_SWITCHES.items() if settings[key]]
    stories = _buffer(_stories(context), settings) if feeds_on else []
    if not feeds_on:
        body = _empty("Turn on a feed in the tune rail")
    elif not stories:
        body = _empty("No stories from these feeds yet")
    elif look == "rows":
        body = _rows(stories, settings, now, full, long_titles == "all")
    elif look == "roll":
        body = _roll(stories, settings, now)
    else:
        body = _focus(stories, settings, now, full)

    layout = "full" if full else "half"
    framed = (
        f'<div class="w-inner mode-{region.sizeMode} news-fill news-{look}" '
        f'data-layout="{layout}" data-long="{long_titles}">{body}</div>'
    )
    snapshot = _snapshot(context)
    meta = "Feeds off" if not feeds_on else (
        age_text(now, snapshot.updated_at) if snapshot is not None else ""
    )
    return frame(
        framed,
        title="News",
        meta=meta,
        foot_left=" \u00b7 ".join(FEED_NAMES[feed] for feed in feeds_on),
        foot_right=count_text(len(stories), "story", "stories") if stories else "",
    )


def _snapshot(context: RenderContext | None):
    return context.sources.get("news") if context is not None else None


def _stories(context: RenderContext | None) -> list[dict]:
    if context is None:
        return []
    snapshot = context.sources.get("news")
    data = snapshot.data if snapshot is not None and isinstance(snapshot.data, dict) else {}
    raw = data.get("stories")
    if not isinstance(raw, list):
        return []
    stories = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        title, published = item.get("title"), item.get("published")
        if not isinstance(title, str) or not title.strip():
            continue
        if isinstance(published, bool) or not isinstance(published, (int, float)):
            continue
        if not math.isfinite(published):
            continue
        source, summary, feed = item.get("source"), item.get("summary"), item.get("feed")
        stories.append({
            "feed": feed if isinstance(feed, str) else "",
            "source": source if isinstance(source, str) else "",
            "title": title,
            "summary": summary if isinstance(summary, str) and summary.strip() else None,
            "published": float(published),
        })
    return stories


def _buffer(stories: list[dict], settings: dict) -> list[dict]:
    shown = [
        s for s in stories
        if s["feed"] not in FEED_SWITCHES or settings[FEED_SWITCHES[s["feed"]]]
    ]
    shown.sort(key=lambda s: s["published"], reverse=True)
    return shown[:BUFFER_SIZE]


def _age(published: float, now: float) -> str:
    seconds = max(0.0, now - published)
    if seconds < 60:
        return "now"
    if seconds < 3600:
        return f"{int(seconds // 60)}m"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h"
    return f"{int(seconds // 86400)}d"


def _position(now: float, seconds: float, count: int) -> int:
    return int(now // seconds) % count


def _meta(story: dict, settings: dict, now: float, count: str | None = None) -> str:
    parts = [f'<span class="news-src">{html.escape(story["source"])}</span>']
    if settings["showAges"]:
        parts.append(f'<span class="news-age">{_age(story["published"], now)}</span>')
    if count is not None:
        parts.append(f'<span class="news-count">{count}</span>')
    return f'<div class="news-meta">{" · ".join(parts)}</div>'


def _summary(story: dict) -> str:
    if story["summary"] is None:
        return ""
    return f'<div class="news-summary">{html.escape(story["summary"])}</div>'


def _focus(stories: list[dict], settings: dict, now: float, full: bool) -> str:
    count = len(stories)
    index = _position(now, float(settings["rotateSeconds"]), count)
    story = stories[index]
    upcoming = min(NEXT_FULL if full else NEXT_HALF, count - 1)
    next_html = ""
    if upcoming > 0:
        items = "".join(
            f'<div class="news-next-item">{html.escape(stories[(index + step) % count]["title"])}</div>'
            for step in range(1, upcoming + 1)
        )
        next_html = f'<div class="news-next">{items}</div>'
    return (
        f'<div class="news-headline">{html.escape(story["title"])}</div>'
        f"{_summary(story)}"
        f"{_meta(story, settings, now, f'{index + 1} of {count}')}"
        f"{next_html}"
    )


def _rows(stories: list[dict], settings: dict, now: float, full: bool, show_all: bool) -> str:
    if show_all:
        per_page = ROWS_ALL_FULL if full else ROWS_ALL_HALF
        pages = -(-len(stories) // per_page)
        start = _position(now, float(settings["rotateSeconds"]), pages) * per_page
        page = stories[start : start + per_page]
    else:
        page = stories[: ROWS_FULL if full else ROWS_HALF]
    rows = []
    for story in page:
        age = (
            f'<span class="news-age news-row-age">{_age(story["published"], now)}</span>'
            if settings["showAges"]
            else ""
        )
        rows.append(
            f'<div class="news-row">'
            f'<span class="news-row-source">{html.escape(story["source"])}</span>'
            f'<span class="news-row-title">{html.escape(story["title"])}</span>'
            f"{age}</div>"
        )
    return f'<div class="news-row-list">{"".join(rows)}</div>'


def _roll(stories: list[dict], settings: dict, now: float) -> str:
    count = len(stories)
    index = _position(now, float(settings["rollMinutes"]) * 60, count)
    story = stories[index]
    masthead = (
        f'<div class="news-masthead">{html.escape(settings["masthead"])}</div>'
        if settings["masthead"]
        else ""
    )
    ondeck = ""
    if count > 1:
        following = stories[(index + 1) % count]
        ondeck = (
            '<div class="news-ondeck"><span class="news-ondeck-label">Next:</span> '
            f'<span class="news-ondeck-title">{html.escape(following["title"])}</span></div>'
        )
    return (
        f"{masthead}"
        f'<div class="news-lead">{html.escape(story["title"])}</div>'
        f"{_summary(story)}"
        f"{_meta(story, settings, now)}"
        f"{ondeck}"
    )


def _empty(text: str) -> str:
    return f'<div class="news-empty">{html.escape(text)}</div>'

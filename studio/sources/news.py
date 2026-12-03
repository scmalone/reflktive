"""News source (U25): headlines from bundled RSS/Atom feeds, every 15 min.

`FEEDS` is the one place to change which feeds Studio polls (owner,
2026-09-25: Ars Technica and Electrek while the core widget is tested).
Every news widget reads this one source and switches feeds on or off per
region; poll interval and buffer are constants here, not settings.

The fetch is injected (`fetch(url, headers) -> (status, headers, body)`) so
tests feed synthetic XML; nothing here is live-validated by a builder. A
feed that fails keeps its last good stories; only every feed failing is an
error event, and the registry then keeps the last stories under the pill.
Parsing is the standard library's ElementTree (expat refuses entity
expansion attacks and ElementTree never fetches external entities).
"""
from __future__ import annotations

import html
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable

FEEDS: tuple[dict, ...] = (
    {"id": "ars", "name": "Ars Technica", "url": "https://feeds.arstechnica.com/arstechnica/index"},
    {"id": "electrek", "name": "Electrek", "url": "https://electrek.co/feed/"},
)

USER_AGENT = "reflktive/0.1 (desk display; local)"
FETCH_TIMEOUT_SECONDS = 15
MAX_BODY_BYTES = 5 * 1024 * 1024
STORIES_PER_FEED = 6
SUMMARY_MAX_CHARS = 200
_MESSAGE_MAX_CHARS = 60

_ATOM = "{http://www.w3.org/2005/Atom}"
_DC_DATE = "{http://purl.org/dc/elements/1.1/}date"
_TAG = re.compile(r"<[^>]*>")
_SPACE = re.compile(r"\s+")
# A sentence stop: . ! or ? followed by whitespace.
_STOP = re.compile(r"[.!?](?=\s)")
_FIRST_SENTENCE_MIN = 20


class _FeedError(Exception):
    pass


def _fetch(url: str, headers: dict) -> tuple[int, dict, bytes]:
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
            return response.status, dict(response.headers), response.read(MAX_BODY_BYTES + 1)
    except urllib.error.HTTPError as exc:
        # urllib raises for every non-2xx status, 304 included.
        return exc.code, dict(exc.headers or {}), b""


def clean_summary(raw: object, title: str) -> str | None:
    """One neutral sentence from a feed description, or None (decision 4A:
    no usable description means no summary line)."""
    if not isinstance(raw, str):
        return None
    text = raw
    # Unescape and strip twice: some feeds escape their HTML twice.
    for _ in range(2):
        text = _TAG.sub(" ", html.unescape(text))
    text = _SPACE.sub(" ", text).strip()
    for match in _STOP.finditer(text):
        if match.start() >= _FIRST_SENTENCE_MIN - 1:
            text = text[: match.end()]
            break
    if len(text) > SUMMARY_MAX_CHARS:
        cut = text[: SUMMARY_MAX_CHARS - 1]
        if text[SUMMARY_MAX_CHARS - 1] != " ":
            cut = cut.rsplit(" ", 1)[0]
        text = cut.rstrip() + "…"
    if not text or text.casefold() == title.strip().casefold():
        return None
    return text


def _epoch(text: str | None) -> float | None:
    if not text or not text.strip():
        return None
    text = text.strip()
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _text(element: ET.Element, tag: str) -> str | None:
    child = element.find(tag)
    return child.text if child is not None else None


def _parse(body: bytes, feed: dict) -> list[dict]:
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise _FeedError("unreadable feed") from exc
    stories = []
    for item in root.iter("item"):
        stories.append(_story(
            feed,
            _text(item, "title"),
            _text(item, "pubDate") or _text(item, _DC_DATE),
            _text(item, "description"),
        ))
    for entry in root.iter(f"{_ATOM}entry"):
        stories.append(_story(
            feed,
            _text(entry, f"{_ATOM}title"),
            _text(entry, f"{_ATOM}published") or _text(entry, f"{_ATOM}updated"),
            _text(entry, f"{_ATOM}summary") or _text(entry, f"{_ATOM}content"),
        ))
    kept = [s for s in stories if s is not None]
    kept.sort(key=lambda s: s["published"], reverse=True)
    return kept[:STORIES_PER_FEED]


def _story(feed: dict, title: str | None, date: str | None, description: str | None) -> dict | None:
    title = _SPACE.sub(" ", title or "").strip()
    published = _epoch(date)
    if not title or published is None:
        return None
    return {
        "feed": feed["id"],
        "source": feed["name"],
        "title": title,
        "summary": clean_summary(description, title),
        "published": published,
    }


def _message(exc: BaseException) -> str:
    if isinstance(exc, _FeedError):
        return str(exc)
    if isinstance(exc, TimeoutError) or (
        isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError)
    ):
        return "timed out"
    detail = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    first = (str(detail).splitlines() or [type(exc).__name__])[0]
    text = f"fetch failed: {first}"
    return text if len(text) <= _MESSAGE_MAX_CHARS else text[: _MESSAGE_MAX_CHARS - 1] + "…"


class NewsSource:
    source_id = "news"
    interval_seconds = 900  # polite to publishers
    stale_after = 2700
    poll_timeout_seconds = 60  # two feeds at 15 s each, with room

    def __init__(
        self,
        fetch: Callable[[str, dict], tuple[int, dict, bytes]] | None = None,
        clock: Callable[[], float] | None = None,
        feeds: tuple[dict, ...] = FEEDS,
    ):
        # Lazy first contact: store dependencies only, fetch in poll().
        self._fetch = fetch if fetch is not None else _fetch
        self._clock = clock if clock is not None else time.time
        self._feeds = feeds
        self._cache: dict[str, dict] = {}

    def poll(self) -> dict:
        status: dict[str, dict] = {}
        first_error: str | None = None
        for feed in self._feeds:
            try:
                self._refresh(feed)
            except Exception as exc:
                message = _message(exc)
                status[feed["id"]] = {"ok": False, "error": message}
                first_error = first_error or message
            else:
                status[feed["id"]] = {"ok": True, "error": None}
        if not any(entry["ok"] for entry in status.values()):
            return {"kind": "error", "payload": {"message": f"all feeds failed: {first_error}"}}
        stories = [
            story
            for feed in self._feeds
            for story in self._cache.get(feed["id"], {}).get("stories", [])
        ]
        stories.sort(key=lambda s: s["published"], reverse=True)
        return {
            "kind": "update",
            "payload": {"stories": [dict(s) for s in stories], "feeds": status},
        }

    def _refresh(self, feed: dict) -> None:
        cached = self._cache.get(feed["id"])
        headers = {"User-Agent": USER_AGENT}
        if cached is not None:
            if cached.get("etag"):
                headers["If-None-Match"] = cached["etag"]
            if cached.get("modified"):
                headers["If-Modified-Since"] = cached["modified"]
        status, response_headers, body = self._fetch(feed["url"], headers)
        if status == 304 and cached is not None:
            return
        if status != 200:
            raise _FeedError(f"HTTP {status}")
        if len(body) > MAX_BODY_BYTES:
            raise _FeedError("feed over 5 MB")
        stories = _parse(body, feed)
        lowered = {str(k).lower(): v for k, v in (response_headers or {}).items()}
        self._cache[feed["id"]] = {
            "stories": stories,
            "etag": lowered.get("etag"),
            "modified": lowered.get("last-modified"),
        }

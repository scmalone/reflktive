"""U25 news source: RSS/Atom headlines from the bundled feeds.

The fetch and the clock are injected, so nothing here touches the network.
Every feed body is a small synthetic document written in this file.
"""
import pytest

NOW = 1_790_000_000.0  # 2026-09-21T14:13:20Z

RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><title>Feed</title>
{items}
</channel></rss>"""

ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Feed</title>
{entries}
</feed>"""


def rss_item(title, date="Mon, 21 Sep 2026 12:00:00 +0000", description="A short summary of it."):
    date_xml = f"<pubDate>{date}</pubDate>" if date is not None else ""
    desc_xml = f"<description>{description}</description>" if description is not None else ""
    return f"<item><title>{title}</title>{date_xml}{desc_xml}</item>"


def rss(*items):
    return RSS.format(items="".join(items)).encode()


class FakeFetch:
    """Maps a URL to a list of responses, served in order (the last repeats).
    A response is `(status, headers, body)` or an exception to raise."""

    def __init__(self, responses):
        self.responses = {url: list(r) for url, r in responses.items()}
        self.calls = []

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        queue = self.responses[url]
        response = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(response, BaseException):
            raise response
        return response


FEEDS = (
    {"id": "one", "name": "Feed One", "url": "https://one.example/feed"},
    {"id": "two", "name": "Feed Two", "url": "https://two.example/feed"},
)


def source(fetch, feeds=FEEDS):
    from studio.sources.news import NewsSource

    return NewsSource(fetch=fetch, clock=lambda: NOW, feeds=feeds)


def ok(body, headers=None):
    return (200, headers or {}, body)


# --- constants and registration ---


def test_bundled_feeds_are_ars_technica_and_electrek():
    from studio.sources.news import FEEDS as BUNDLED

    assert [(f["id"], f["name"], f["url"]) for f in BUNDLED] == [
        ("ars", "Ars Technica", "https://feeds.arstechnica.com/arstechnica/index"),
        ("electrek", "Electrek", "https://electrek.co/feed/"),
    ]


def test_source_constants():
    from studio.sources.news import NewsSource

    assert NewsSource.source_id == "news"
    assert NewsSource.interval_seconds == 900
    assert NewsSource.stale_after == 2700
    assert NewsSource.poll_timeout_seconds == 60


def test_news_source_is_a_builtin():
    from studio.sources.builtin import BUILTIN_SOURCES
    from studio.sources.news import NewsSource

    assert any(isinstance(s, NewsSource) for s in BUILTIN_SOURCES)


def test_construction_fetches_nothing():
    fetch = FakeFetch({})
    source(fetch)
    assert fetch.calls == []


# --- parsing ---


def test_rss_items_become_stories_newest_first_across_feeds():
    fetch = FakeFetch({
        FEEDS[0]["url"]: [ok(rss(rss_item("Old one", "Mon, 21 Sep 2026 10:00:00 +0000")))],
        FEEDS[1]["url"]: [ok(rss(rss_item("New two", "Mon, 21 Sep 2026 11:00:00 GMT")))],
    })
    result = source(fetch).poll()
    assert result["kind"] == "update"
    stories = result["payload"]["stories"]
    assert [(s["feed"], s["source"], s["title"]) for s in stories] == [
        ("two", "Feed Two", "New two"),
        ("one", "Feed One", "Old one"),
    ]
    assert [s["published"] for s in stories] == [1_789_988_400.0, 1_789_984_800.0]


def test_rss_dates_parse_to_epoch_seconds():
    fetch = FakeFetch({
        FEEDS[0]["url"]: [ok(rss(rss_item("A", "Mon, 21 Sep 2026 12:00:00 +0000")))],
        FEEDS[1]["url"]: [ok(rss(rss_item("B", "Mon, 21 Sep 2026 08:00:00 -0400")))],
    })
    stories = source(fetch).poll()["payload"]["stories"]
    assert {s["title"]: s["published"] for s in stories} == {
        "A": 1_789_992_000.0,
        "B": 1_789_992_000.0,
    }


def test_dc_date_is_used_when_there_is_no_pubdate():
    item = "<item><title>Dated</title><dc:date>2026-09-21T12:00:00Z</dc:date></item>"
    fetch = FakeFetch({FEEDS[0]["url"]: [ok(rss(item))], FEEDS[1]["url"]: [ok(rss())]})
    stories = source(fetch).poll()["payload"]["stories"]
    assert [(s["title"], s["published"]) for s in stories] == [("Dated", 1_789_992_000.0)]


def test_atom_entries_parse_with_published_or_updated():
    entries = (
        "<entry><title>Pub</title><published>2026-09-21T12:00:00+00:00</published>"
        "<summary>Atom summary here, plain.</summary></entry>"
        "<entry><title>Upd</title><updated>2026-09-21T11:00:00Z</updated>"
        "<content type=\"html\">&lt;p&gt;From content body.&lt;/p&gt;</content></entry>"
    )
    body = ATOM.format(entries=entries).encode()
    fetch = FakeFetch({FEEDS[0]["url"]: [ok(body)], FEEDS[1]["url"]: [ok(rss())]})
    stories = source(fetch).poll()["payload"]["stories"]
    assert [(s["title"], s["published"], s["summary"]) for s in stories] == [
        ("Pub", 1_789_992_000.0, "Atom summary here, plain."),
        ("Upd", 1_789_988_400.0, "From content body."),
    ]


def test_stories_without_a_title_or_a_parseable_date_are_dropped():
    fetch = FakeFetch({
        FEEDS[0]["url"]: [ok(rss(
            rss_item("Kept"),
            rss_item("No date", date=None),
            rss_item("Bad date", date="sometime last week"),
            "<item><pubDate>Mon, 21 Sep 2026 12:00:00 +0000</pubDate></item>",
            rss_item("   "),
        ))],
        FEEDS[1]["url"]: [ok(rss())],
    })
    stories = source(fetch).poll()["payload"]["stories"]
    assert [s["title"] for s in stories] == ["Kept"]


def test_title_whitespace_collapses():
    fetch = FakeFetch({FEEDS[0]["url"]: [ok(rss(rss_item("  Two\n   words  ")))], FEEDS[1]["url"]: [ok(rss())]})
    assert source(fetch).poll()["payload"]["stories"][0]["title"] == "Two words"


def test_each_feed_keeps_its_newest_six():
    items = [rss_item(f"S{h}", f"Mon, 21 Sep 2026 {h:02d}:00:00 +0000") for h in range(1, 10)]
    fetch = FakeFetch({FEEDS[0]["url"]: [ok(rss(*items))], FEEDS[1]["url"]: [ok(rss())]})
    stories = source(fetch).poll()["payload"]["stories"]
    assert [s["title"] for s in stories] == ["S9", "S8", "S7", "S6", "S5", "S4"]


# --- summary cleaning ---


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Plain summary text here.", "Plain summary text here."),
        ("&lt;p&gt;Tagged &lt;b&gt;summary&lt;/b&gt; text.&lt;/p&gt;", "Tagged summary text."),
        # Double-escaped markup (some feeds escape their HTML twice).
        ("&amp;lt;p&amp;gt;Twice escaped markup.&amp;lt;/p&amp;gt;", "Twice escaped markup."),
        ("  Lots   of\n\n spaces   here.  ", "Lots of spaces here."),
        (
            "The first sentence is long enough. The second one is dropped.",
            "The first sentence is long enough.",
        ),
        ("Short. But this keeps going past the stop.", "Short. But this keeps going past the stop."),
        ("Is this a question worth asking? Yes it is.", "Is this a question worth asking?"),
        ("An entity &amp;amp; ampersand stays text.", "An entity & ampersand stays text."),
    ],
)
def test_summary_cleaning(raw, expected):
    from studio.sources.news import clean_summary

    assert clean_summary(raw, "Some title") == expected


def test_summary_caps_at_200_characters_on_a_word_boundary():
    from studio.sources.news import clean_summary

    raw = " ".join(["word"] * 80)  # 399 characters, no sentence stop
    cleaned = clean_summary(raw, "Title")
    assert cleaned.endswith("…")
    assert len(cleaned) <= 200
    assert cleaned[:-1] == " ".join(["word"] * 40)


@pytest.mark.parametrize("raw", [None, "", "   ", "<p></p>", "&lt;img src='x'&gt;", "Same Title", " same title "])
def test_missing_empty_or_title_only_summary_is_none(raw):
    from studio.sources.news import clean_summary

    assert clean_summary(raw, "Same Title") is None


def test_story_summary_is_none_when_absent():
    fetch = FakeFetch({FEEDS[0]["url"]: [ok(rss(rss_item("Bare", description=None)))], FEEDS[1]["url"]: [ok(rss())]})
    assert source(fetch).poll()["payload"]["stories"][0]["summary"] is None


# --- fetching ---


def test_requests_carry_the_user_agent():
    from studio.sources.news import USER_AGENT

    fetch = FakeFetch({FEEDS[0]["url"]: [ok(rss())], FEEDS[1]["url"]: [ok(rss())]})
    source(fetch).poll()
    assert USER_AGENT == "reflktive/0.1 (desk display; local)"
    assert all(headers["User-Agent"] == USER_AGENT for _, headers in fetch.calls)
    assert all("If-None-Match" not in headers for _, headers in fetch.calls)


def test_conditional_headers_are_sent_and_304_keeps_cached_stories():
    first = ok(rss(rss_item("Cached")), {"ETag": '"v1"', "Last-Modified": "Mon, 21 Sep 2026 12:00:00 GMT"})
    fetch = FakeFetch({FEEDS[0]["url"]: [first, (304, {}, b"")], FEEDS[1]["url"]: [ok(rss())]})
    news = source(fetch)
    news.poll()
    second = news.poll()
    headers = [h for url, h in fetch.calls if url == FEEDS[0]["url"]][1]
    assert headers["If-None-Match"] == '"v1"'
    assert headers["If-Modified-Since"] == "Mon, 21 Sep 2026 12:00:00 GMT"
    assert second["kind"] == "update"
    assert [s["title"] for s in second["payload"]["stories"]] == ["Cached"]
    assert second["payload"]["feeds"]["one"] == {"ok": True, "error": None}


@pytest.mark.parametrize(
    "response, message",
    [
        ((503, {}, b""), "HTTP 503"),
        ((200, {}, b"<rss><channel><item>"), "unreadable feed"),
        ((200, {}, b"x" * (5 * 1024 * 1024 + 1)), "feed over 5 MB"),
        (TimeoutError("timed out"), "timed out"),
        (OSError("connection refused"), "fetch failed: connection refused"),
    ],
)
def test_one_failing_feed_keeps_the_other_and_is_marked(response, message):
    fetch = FakeFetch({FEEDS[0]["url"]: [response], FEEDS[1]["url"]: [ok(rss(rss_item("Fine")))]})
    result = source(fetch).poll()
    assert result["kind"] == "update"
    assert [s["title"] for s in result["payload"]["stories"]] == ["Fine"]
    assert result["payload"]["feeds"] == {
        "one": {"ok": False, "error": message},
        "two": {"ok": True, "error": None},
    }


def test_a_failed_feed_keeps_its_last_good_stories():
    fetch = FakeFetch({
        FEEDS[0]["url"]: [ok(rss(rss_item("Earlier"))), (500, {}, b"")],
        FEEDS[1]["url"]: [ok(rss())],
    })
    news = source(fetch)
    news.poll()
    result = news.poll()
    assert [s["title"] for s in result["payload"]["stories"]] == ["Earlier"]
    assert result["payload"]["feeds"]["one"] == {"ok": False, "error": "HTTP 500"}


def test_every_feed_failing_is_an_error_event():
    fetch = FakeFetch({FEEDS[0]["url"]: [(502, {}, b"")], FEEDS[1]["url"]: [TimeoutError()]})
    result = source(fetch).poll()
    assert result == {"kind": "error", "payload": {"message": "all feeds failed: HTTP 502"}}


def test_poll_never_raises_on_an_unexpected_fetch_error():
    fetch = FakeFetch({FEEDS[0]["url"]: [ValueError("odd")], FEEDS[1]["url"]: [RuntimeError("weird")]})
    result = source(fetch).poll()
    assert result["kind"] == "error"
    assert result["payload"]["message"] == "all feeds failed: fetch failed: odd"


def test_atom_entry_without_a_date_is_dropped():
    entries = (
        "<entry><title>Dated</title><updated>2026-09-21T12:00:00Z</updated></entry>"
        "<entry><title>Undated</title></entry>"
    )
    fetch = FakeFetch({FEEDS[0]["url"]: [ok(ATOM.format(entries=entries).encode())], FEEDS[1]["url"]: [ok(rss())]})
    assert [s["title"] for s in source(fetch).poll()["payload"]["stories"]] == ["Dated"]


def test_last_modified_alone_is_sent_and_header_names_are_case_insensitive():
    first = ok(rss(rss_item("Cached")), {"last-modified": "Mon, 21 Sep 2026 12:00:00 GMT"})
    fetch = FakeFetch({FEEDS[0]["url"]: [first, (304, {}, b"")], FEEDS[1]["url"]: [ok(rss())]})
    news = source(fetch)
    news.poll()
    news.poll()
    headers = [h for url, h in fetch.calls if url == FEEDS[0]["url"]][1]
    assert headers["If-Modified-Since"] == "Mon, 21 Sep 2026 12:00:00 GMT"
    assert "If-None-Match" not in headers

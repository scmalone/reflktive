"""U25 news widget: three looks over the built-in `news` source.

Every test renders through `widget_html`, so the dispatch branch is
exercised too. Stories are synthetic; `now` is fixed, so rotation and ages
are exact.
"""
import pytest

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot
from studio.widgets import widget_html

NOW = 1_790_000_000.0


def story(title, age, feed="ars", summary="A summary sentence.", source=None):
    names = {"ars": "Ars Technica", "electrek": "Electrek"}
    return {
        "feed": feed,
        "source": source or names.get(feed, feed),
        "title": title,
        "summary": summary,
        "published": NOW - age,
    }


def eight():
    return [
        story("First story", 120),
        story("Second story", 600, feed="electrek"),
        story("Third story", 3 * 3600, summary=None),
        story("Fourth story", 5 * 3600, feed="electrek"),
        story("Fifth story", 26 * 3600),
        story("Sixth story", 30 * 3600, feed="electrek"),
        story("Seventh story", 2 * 86400),
        story("Eighth story", 3 * 86400, feed="electrek"),
    ]


def ctx(stories=None, *, now=NOW, data=None):
    snapshot = SourceSnapshot(
        source_id="news",
        state="active",
        data=data if data is not None else {"stories": stories if stories is not None else eight()},
        updated_at=now - 10,
        last_kind="update",
    )
    return RenderContext(now=now, sources={"news": snapshot})


def render(stories=None, *, now=NOW, width_percent=100, data=None, **settings):
    region = Region(widget="news", settings=settings)
    return widget_html(region, ctx(stories, now=now, data=data), width_percent=width_percent)


def meta(source, age, position=None):
    parts = [f'<span class="news-src">{source}</span>']
    if age is not None:
        parts.append(f'<span class="news-age">{age}</span>')
    if position is not None:
        parts.append(f'<span class="news-count">{position}</span>')
    return f'<div class="news-meta">{" · ".join(parts)}</div>'


# --- spec ---


def test_spec_settings():
    from studio.widget_specs import WIDGET_SPECS

    spec = WIDGET_SPECS["news"]
    assert spec.label == "News"
    assert spec.source_id == "news"
    assert [(f.key, f.type, f.default) for f in spec.settings] == [
        ("look", "choice", "focus"),
        ("rotateSeconds", "number", 15),
        ("rollMinutes", "number", 10),
        ("showAges", "boolean", True),
        ("longTitles", "choice", "clamp"),
        ("masthead", "text", ""),
        ("feedArs", "boolean", True),
        ("feedElectrek", "boolean", True),
    ]
    fields = {f.key: f for f in spec.settings}
    assert fields["look"].choices == ("focus", "rows", "roll")
    assert (fields["rotateSeconds"].minimum, fields["rotateSeconds"].maximum) == (5, 300)
    assert (fields["rollMinutes"].minimum, fields["rollMinutes"].maximum) == (1, 120)
    assert fields["masthead"].max_length == 40


# --- focus (default) ---


def test_focus_root_and_layout():
    html = render()
    assert html.startswith('<div class="obs-frame">')
    assert '<div class="w-inner mode-contain news-fill news-focus" data-layout="full" data-long="clamp">' in html
    assert 'data-layout="half"' in render(width_percent=50)


def test_focus_shows_headline_summary_meta_and_two_next():
    # now // 15 = 119333333 remainder 5 -> position 119333333 % 8 = 5? Use a
    # now that is a multiple of 8 * 15 so the first story is up.
    now = 120.0 * 14_916_666  # multiple of 120 = 8 stories * 15 s
    stories = [dict(s, published=s["published"] - NOW + now) for s in eight()]
    html = render(stories, now=now)
    assert '<div class="news-headline">First story</div>' in html
    assert '<div class="news-summary">A summary sentence.</div>' in html
    assert meta("Ars Technica", "2m", "1 of 8") in html
    assert (
        '<div class="news-next"><div class="news-next-item">Second story</div>'
        '<div class="news-next-item">Third story</div></div>'
    ) in html


def test_focus_rotates_on_the_cadence():
    base = 120.0 * 14_916_666
    stories = [dict(s, published=s["published"] - NOW + base) for s in eight()]
    second = render(stories, now=base + 15)
    assert '<div class="news-headline">Second story</div>' in second
    assert "2 of 8" in second
    fast = render(stories, now=base + 10, rotateSeconds=5)
    assert '<div class="news-headline">Third story</div>' in fast
    assert "3 of 8" in fast


def test_focus_wraps_next_items_around_the_buffer():
    base = 120.0 * 14_916_666
    stories = [dict(s, published=s["published"] - NOW + base) for s in eight()]
    html = render(stories, now=base + 7 * 15)
    assert '<div class="news-headline">Eighth story</div>' in html
    assert (
        '<div class="news-next"><div class="news-next-item">First story</div>'
        '<div class="news-next-item">Second story</div></div>'
    ) in html


def test_focus_half_shows_one_next_item():
    base = 120.0 * 14_916_666
    stories = [dict(s, published=s["published"] - NOW + base) for s in eight()]
    html = render(stories, now=base, width_percent=50)
    assert '<div class="news-next"><div class="news-next-item">Second story</div></div>' in html


def test_focus_story_without_summary_has_no_summary_line():
    base = 120.0 * 14_916_666
    stories = [dict(s, published=s["published"] - NOW + base) for s in eight()]
    html = render(stories, now=base + 2 * 15)
    assert '<div class="news-headline">Third story</div>' in html
    assert "news-summary" not in html


def test_single_story_has_no_next_block():
    html = render([story("Only one", 60)])
    assert '<div class="news-headline">Only one</div>' in html
    assert "1 of 1" in html
    assert "news-next" not in html


# --- buffer and feed switches ---


def test_buffer_is_newest_first_and_capped_at_twelve():
    stories = [story(f"Story {i}", 60 * (20 - i)) for i in range(20)]
    html = render(stories, now=NOW - NOW % (12 * 15))
    # Shifted now changes ages but not order: the newest is up first.
    assert "of 12" in html
    assert "of 20" not in html


def test_feed_switch_hides_that_feeds_stories():
    html = render(look="rows", feedElectrek=False)
    assert "Second story" not in html
    assert "First story" in html
    assert html.count('class="news-row"') == 4  # ars has 4 of the 8
    only_electrek = render(look="rows", feedArs=False)
    assert "First story" not in only_electrek
    assert "Second story" in only_electrek


def test_story_from_a_feed_without_a_switch_is_shown():
    html = render([story("Elsewhere", 60, feed="other", source="Other")])
    assert '<div class="news-headline">Elsewhere</div>' in html


def test_every_feed_off_says_so():
    html = render(feedArs=False, feedElectrek=False)
    assert '<div class="news-empty">Turn on a feed in the tune rail</div>' in html
    assert "news-headline" not in html


@pytest.mark.parametrize(
    "data",
    [
        {"stories": []},
        {},
        {"stories": "not a list"},
        {"stories": [None, 5, {"title": "No date"}, {"published": NOW}, {"title": 3, "published": NOW}]},
    ],
)
def test_no_usable_stories_says_so(data):
    html = render(data=data)
    assert '<div class="news-empty">No stories from these feeds yet</div>' in html


def test_no_context_says_no_stories():
    html = widget_html(Region(widget="news"))
    assert '<div class="w-inner mode-contain news-fill news-focus"' in html
    assert '<div class="news-empty">No stories from these feeds yet</div>' in html


def test_unknown_story_keys_are_ignored():
    stories = [dict(story("Extra keys", 60), image="x.png", link="https://x")]
    html = render(stories)
    assert "Extra keys" in html
    assert "x.png" not in html and "https://x" not in html


# --- ages ---


@pytest.mark.parametrize(
    "age, text",
    [(0, "now"), (59, "now"), (60, "1m"), (3599, "59m"), (3600, "1h"), (86399, "23h"), (86400, "1d"), (5 * 86400, "5d")],
)
def test_age_text(age, text):
    html = render([story("Aged", age)])
    assert f'<span class="news-age">{text}</span>' in html


def test_future_dated_story_reads_now():
    html = render([story("Future", -300)])
    assert '<span class="news-age">now</span>' in html


def test_show_ages_off_removes_every_age():
    for look in ("focus", "rows", "roll"):
        html = render(look=look, showAges=False)
        assert "news-age" not in html
        assert "news-src" in html or "news-row-source" in html


# --- rows ---


def test_rows_full_shows_five_and_half_four():
    full = render(look="rows")
    assert '<div class="w-inner mode-contain news-fill news-rows" data-layout="full" data-long="clamp">' in full
    assert full.count('class="news-row"') == 5
    assert render(look="rows", width_percent=50).count('class="news-row"') == 4


def test_row_markup():
    html = render([story("Row headline", 3 * 3600)], look="rows")
    assert (
        '<div class="news-row"><span class="news-row-source">Ars Technica</span>'
        '<span class="news-row-title">Row headline</span>'
        '<span class="news-age news-row-age">3h</span></div>'
    ) in html


def test_long_row_title_is_never_clipped_in_markup():
    title = "A" + " very long headline" * 6  # 115 characters
    html = render([story(title, 60)], look="rows")
    assert f'<span class="news-row-title">{title}</span>' in html


# --- roll ---


def test_roll_shows_masthead_lead_summary_meta_and_on_deck():
    base = 600.0 * 8 * 373_000  # multiple of 8 stories * 600 s
    stories = [dict(s, published=s["published"] - NOW + base) for s in eight()]
    html = render(stories, now=base, look="roll", masthead="Morning Wire")
    assert html.startswith('<div class="obs-frame">')
    assert '<div class="w-inner mode-contain news-fill news-roll" data-layout="full" data-long="clamp">' in html
    assert '<div class="news-masthead">Morning Wire</div>' in html
    assert '<div class="news-lead">First story</div>' in html
    assert '<div class="news-summary">A summary sentence.</div>' in html
    assert meta("Ars Technica", "2m") in html
    assert '<div class="news-ondeck"><span class="news-ondeck-label">Next:</span> <span class="news-ondeck-title">Second story</span></div>' in html


def test_roll_advances_on_its_cadence_and_hides_a_blank_masthead():
    base = 600.0 * 8 * 373_000
    stories = [dict(s, published=s["published"] - NOW + base) for s in eight()]
    html = render(stories, now=base + 600, look="roll")
    assert '<div class="news-lead">Second story</div>' in html
    assert "news-masthead" not in html
    quick = render(stories, now=base + 120, look="roll", rollMinutes=1)
    assert '<div class="news-lead">Third story</div>' in quick


def test_roll_single_story_has_no_on_deck():
    html = render([story("Alone", 60)], look="roll")
    assert "news-ondeck" not in html


# --- escaping ---


def test_every_text_value_is_escaped():
    evil = story("<b>bold</b>", 60, summary="<i>it</i>", source="<s>src</s>")
    for look in ("focus", "rows", "roll"):
        html = render([evil, story("Next <x>", 120)], look=look, masthead="<m>")
        assert "<b>" not in html and "<i>" not in html and "<s>" not in html and "<x>" not in html
        assert "&lt;b&gt;bold&lt;/b&gt;" in html
    roll = render([evil], look="roll", masthead="<m>")
    assert "&lt;m&gt;" in roll and "<m>" not in roll


def test_other_kinds_ignore_width_percent_as_before():
    region = Region(widget="push_data")
    assert widget_html(region, width_percent=50) == widget_html(region)


def test_roll_and_rows_mark_their_layout():
    assert 'news-roll" data-layout="full"' in render(look="roll")
    assert 'news-roll" data-layout="half"' in render(look="roll", width_percent=50)
    assert 'news-rows" data-layout="half"' in render(look="rows", width_percent=50)


def test_settings_below_their_minimum_never_reach_the_renderer():
    # Region sanitizes settings against the schema, so a zero cadence from
    # a scene file falls back to the default instead of dividing by zero.
    html = render(rotateSeconds=0, rollMinutes=0)
    assert "news-headline" in html
    assert "news-lead" in render(look="roll", rollMinutes=0)


# --- U29: meta and on-deck lines wrap and shrink instead of clipping ---------


def test_widgets_css_wraps_meta_and_ondeck_lines():
    import re
    from pathlib import Path

    css = (Path(__file__).resolve().parent.parent / "static" / "widgets.css").read_text()

    def rule(selector):
        match = re.search(re.escape(selector) + r"\{([^}]*)\}", css)
        assert match, selector
        return match.group(1)

    assert "container-type:size" in rule(".w-inner.news-fill")
    for selector, size in (
        (".news-meta", "max(16px,min(22px,4.6cqh))"),
        (".news-ondeck", "max(16px,min(23px,4.8cqh))"),
    ):
        text = rule(selector)
        assert f"font-size:{size}" in text, selector
        assert "overflow-wrap:anywhere" in text, selector
        assert "-webkit-line-clamp:2" in text, selector
        assert "nowrap" not in text and "text-overflow" not in text, selector

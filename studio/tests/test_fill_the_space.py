"""U34 fill-the-space: hero clock, weather layout and rounding, news sizing,
the scores card's opponent mark and records, the source's record and logo
prefetch changes.

Widget renders go through `widget_html` so the dispatch branch is covered.
Nothing here touches the network: the source tests inject `fetch`.
"""

from studio.tests.source_preferences import SPORTS_TEAMS
import re
import time
import types
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot
from studio.widgets import widget_html

CSS = (Path(__file__).resolve().parent.parent / "static" / "widgets.css").read_text()
FIXED_NOW = datetime(2026, 9, 28, 14, 5, 9)  # a Monday


# --- clock (F8) ---


def clock(region=None, width_percent=100):
    fake = types.SimpleNamespace(now=lambda: FIXED_NOW)
    with patch("studio.widgets.clock.datetime", fake):
        return widget_html(region or Region(widget="clock"), width_percent=width_percent)


def test_clock_full_width_shows_the_long_date_in_the_meta():
    html = clock()
    assert 'data-layout="full"' in html
    # Observatory: the date lives in the frame's meta line (2026-12-07).
    assert '<span class="obs-meta">Monday, September 28</span>' in html


def test_clock_half_width_shows_the_short_date_in_the_meta():
    html = clock(width_percent=50)
    assert 'data-layout="half"' in html
    assert '<span class="obs-meta">Mon, Sep 28</span>' in html
    assert "Monday" not in html


def test_clock_dispatch_forwards_width_percent_and_root_stays_first():
    # The frame is the widget's root; the clock's own box keeps the layout
    # attribute the width decided.
    assert clock(width_percent=99).startswith('<div class="obs-frame">')
    assert '<div class="w-inner mode-contain" data-layout="half">' in clock(width_percent=99)
    assert '<div class="w-inner mode-contain" data-layout="full">' in clock(width_percent=100)


def test_clock_css_hero_time_and_mixed_case_date():
    assert re.search(r":root\{--clock-font-size:min\(62cqh,\s*\d+cqw\)\}", CSS)
    rules = re.findall(r"\.clock-date\{([^}]*)\}", CSS)
    date = rules[-1]
    assert "uppercase" not in date and "letter-spacing" not in date
    assert "--clock-font-size" in date and "max(16px" in date
    label = re.findall(r"\.clock-label\{([^}]*)\}", CSS)
    assert label  # the label keeps its own rule above the time


# --- weather (F7 layout) ---


def weather_ctx(data):
    return RenderContext(
        now=1000.0,
        sources={"weather": SourceSnapshot(
            source_id="weather", state="active", data=dict(data), updated_at=990.0)},
    )


BASE_DATA = {"temperature": 95.3, "condition": "clear", "is_day": True,
             "wind_mph": 7.6, "place": "Phoenix", "temp_hi": 101.2, "temp_lo": 78.4}


def weather(data=None, width_percent=100, **settings):
    return widget_html(Region(widget="weather", settings=settings),
                       weather_ctx({**BASE_DATA, **(data or {})}), width_percent=width_percent)


@pytest.mark.parametrize("value,shown", [
    (95.3, "95.3"), (95.5, "95.5"), (70.5, "70.5"), (-0.4, "-0.4"), (55.2, "55.2"),
    (0, "0"), (100, "100"), (55, "55"),
])
def test_weather_temperature_keeps_its_decimal_as_on_base(value, shown):
    # Owner (U34 review): no rounding of the main temperature.
    assert f'<div class="temp">{shown}<span class="unit">°</span></div>' in weather({"temperature": value})


def test_weather_default_label_is_empty_and_emits_no_element():
    from studio.widget_specs import default_settings
    assert default_settings("weather")["label"] == ""
    html = weather()
    assert 'class="eyebrow"' not in html
    assert '<div class="temp">95.3<span class="unit">°</span></div>' in html  # present-check pair


def test_weather_saved_label_still_renders():
    html = weather(label="Outside")
    assert '<div class="eyebrow">Outside</div>' in html


def test_weather_accepted_layout_centers_hero_above_forecast():
    html = weather()
    assert html.index('weather-scene') < html.index('<main class="current">')
    assert html.index('class="reading"') < html.index('class="condition"') < html.index('class="metrics"') < html.index('class="forecast"')
    assert 'Wind 7.6 mph' in html
    assert 'Forecast unavailable' in html  # old current-only payload invents no daily cells


def test_weather_layout_switches_on_width_percent_through_dispatch():
    assert 'weather-fill" data-layout="full"' in weather()
    assert 'weather-fill" data-layout="half"' in weather(width_percent=50)


def test_weather_escapes_the_place_once():
    html = weather({"place": "<script>x</script>"})
    assert "<script>x" not in html and "&lt;script&gt;x&lt;/script&gt;" in html


def test_weather_css_uses_container_sizes_with_the_floor():
    assert "font-size:max(16px,min(70cqh,34cqw))" in CSS
    assert 'weather-fill[data-layout="half"] .weather-temp{font-size:max(16px,min(44cqh,30cqw))}' in CSS
    for selector in (".weather-place", ".weather-summary", ".weather-wind"):
        rule = _rule(selector, CSS[CSS.index("U15 weather card"):])
        assert "max(16px,min(" in rule and "cqh" in rule and "-webkit-line-clamp:2" in rule


# --- dispatch guard: other kinds ignore width_percent (unchanged) ---


def test_other_kinds_still_ignore_width_percent():
    for kind in ("photo", "ai_usage"):
        region = Region(widget=kind)
        assert widget_html(region, width_percent=50) == widget_html(region)


# --- news (F10): CSS sizing ---


def _rule(selector, css=CSS):
    matches = re.findall(re.escape(selector) + r"\{([^}]*)\}", css)
    assert matches, selector
    return matches[0]


def test_news_focus_sizes_come_from_the_container():
    headline = _rule(".news-focus .news-headline")
    assert "font-size:max(16px,15cqh)" in headline  # 72 px at 480
    summary = _rule(".news-focus .news-summary")
    assert "font-size:max(16px,6.25cqh)" in summary  # 30 px at 480


def test_news_next_items_drop_by_container_height_before_text_shrinks():
    assert re.search(r"@container \(max-height:\s*\d+px\)[^{]*\{[^}]*\.news-next\{display:none\}", CSS)


def test_news_next_items_also_drop_in_a_narrow_slot():
    # A half slot narrower than ~480 px would put the next lines at the 16 px floor.
    assert re.search(r"@container[^{]*\(max-width:\s*480px\)[^{]*\{[^}]*\.news-next\{display:none\}", CSS)


def test_news_roll_meta_keeps_its_19px_ceiling():
    assert "font-size:max(16px,min(19px,4cqh))" in _rule(".news-roll .news-meta")


def test_news_rows_and_roll_use_container_sizes():
    for selector in (".news-row-title", ".news-roll .news-lead", ".news-roll .news-summary"):
        assert "cqh" in _rule(selector), selector


def test_news_long_titles_all_rules_are_unchanged():
    assert "font-size:max(16px,min(56px,7.9cqh))" in _rule('.news-focus[data-long="all"] .news-headline')
    assert "font-size:max(16px,min(34px,6.2cqh))" in _rule(
        '.news-focus[data-long="all"][data-layout="half"] .news-headline')


# --- no font size under 16px in the touched blocks ---


PREFIXES = {"clock": ".clock", "weather": ".weather", "news": ".news", "sports": ".sports", "obs": ".obs"}


@pytest.mark.parametrize("name", sorted(PREFIXES))
def test_no_font_size_in_the_new_css_can_fall_below_16px(name):
    checked = 0
    for selector, body in re.findall(r"([^{}]+)\{([^}]*)\}", CSS):
        if PREFIXES[name] not in selector:
            continue
        for value in re.findall(r"font-size:([^;}]+)", body):
            value = value.strip()
            checked += 1
            if name == "weather" and ".eyebrow" in selector:
                continue  # owner-selected scenic label is decorative 13px typography
            if re.fullmatch(r"[\d.]+em", value) or value.startswith("calc(var(--clock-font-size)"):
                continue  # em ratios of a sized parent; the parent is checked
            if value.startswith("max(16px"):
                continue
            assert re.fullmatch(r"(\d+)px", value) and int(value[:-2]) >= 16, (selector, value)
    assert checked


def test_clock_seconds_and_ampm_scale_with_a_16px_floor():
    assert "font-size:max(16px,.38em)" in _rule(".clock-seconds")
    assert "font-size:max(16px,.25em)" in _rule(".clock-ampm")


# --- sports widget: card ---


NOW = 1_790_000_000.0
DAY = (NOW // 86400) * 86400


@pytest.fixture(autouse=True)
def utc_zone(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    time.tzset()


def scores(teams, width_percent=100):
    data = {"failing_since": None, "teams": teams, "events": []}
    ctx = RenderContext(now=0.0, sources={"sports_scores": SourceSnapshot(
        source_id="sports_scores", state="active", data=data, updated_at=1000.0)})
    return widget_html(Region(widget="sports_scores"), context=ctx, width_percent=width_percent)


def team(key, label, sport, last=None, next=None):
    return {"key": key, "label": label, "sport": sport, "game": None, "last": last, "next": next}


def card_teams(**over):
    nxt = {"start": DAY + 8 * 86400 + 19.5 * 3600, "opponent": "Nashville SC", "home": True,
           "venue": "Q2 Stadium", "network": None, "preseason": False,
           "opponent_abbr": "NSH", "opponent_color": "0c2340",
           "opponent_logo": "team-logos/usa.1-242.png", "opponent_record": "18-6-3",
           "record": "7-10-10"}
    last = {"result": "W", "us": "2", "them": "1", "opponent": "San Diego FC", "home": False,
            "start": DAY - 86400 + 19 * 3600, "opponent_abbr": "SD", "opponent_color": "697a7c",
            "opponent_logo": None, "opponent_record": None, "record": "7-10-10"}
    nxt.update(over.get("next", {}))
    last.update(over.get("last", {}))
    return [team("atx", "Austin FC", "soccer", last=last, next=nxt),
            team("phx", "Suns", "basketball",
                 next={"start": DAY + 13 * 86400, "opponent": "Detroit", "home": False,
                       "venue": None, "network": None, "preseason": True,
                       "opponent_abbr": "DET", "opponent_color": "1d42ba"})]


def test_card_next_block_shows_logo_name_and_records():
    html = scores(card_teams())
    nxt = html[html.index("sports-next"):]
    nxt = nxt[:nxt.index("sports-third")]
    assert '<img src="team-logos/usa.1-242.png" alt="NSH">' in nxt
    assert '<div class="sports-line">vs Nashville SC</div>' in nxt
    assert "18-6-3" in nxt and "7-10-10" in nxt
    assert '--team:#0c2340' in nxt


def test_card_last_block_without_a_logo_uses_the_colored_mark_with_the_abbreviation():
    html = scores(card_teams())
    last = html[html.index("sports-last"):html.index("sports-next")]
    assert "<img" not in last
    assert '<div class="sports-mark">SD</div>' in last
    assert "--team:#697a7c" in last
    assert '<div class="sports-line">at San Diego FC</div>' in last
    assert "7-10-10" in last


def test_card_omits_the_record_line_when_no_record_exists():
    html = scores(card_teams(next={"record": None, "opponent_record": None}))
    nxt = html[html.index("sports-next"):html.index("sports-third")]
    assert "sports-rec" not in nxt


def test_card_without_opponent_fields_keeps_the_old_line_and_no_mark():
    teams = card_teams()
    for key in ("opponent_abbr", "opponent_color", "opponent_logo", "opponent_record", "record"):
        teams[0]["next"].pop(key)
        teams[0]["last"].pop(key)
    html = scores(teams)
    assert '<div class="sports-line">vs Nashville SC</div>' in html
    assert "sports-mark" not in html and "sports-rec" not in html


def test_half_card_is_one_row_per_block_with_mark_and_text():
    html = scores(card_teams(), width_percent=50)
    assert html.count('<div class="sports-opp"') == 2
    assert '<img src="team-logos/usa.1-242.png" alt="NSH">' in html
    assert re.search(r'<div class="sports-meta">vs Nashville SC · \d+:\d\d [AP]M · Q2 Stadium</div>', html)
    assert "18-6-3" in html


def test_card_escapes_opponent_name_abbr_and_record():
    teams = card_teams(next={"opponent": "<script>a</script>", "opponent_abbr": "<b>",
                             "opponent_record": "<i>1</i>", "opponent_logo": None})
    html = scores(teams)
    assert "<script>a" not in html and "&lt;script&gt;a&lt;/script&gt;" in html
    assert "<b>" not in html and "&lt;b&gt;" in html
    assert "<i>1" not in html and "&lt;i&gt;1&lt;/i&gt;" in html


def test_card_opponent_record_without_an_abbreviation_is_skipped():
    teams = card_teams(next={"opponent_abbr": None, "opponent_logo": None})
    html = scores(teams)
    nxt = html[html.index("sports-next"):html.index("sports-third")]
    assert "18-6-3" not in nxt and "> 18" not in nxt
    assert "Austin FC 7-10-10" in nxt  # our own record still shows
    assert "sports-mark" not in nxt


def test_card_bad_color_renders_the_neutral_mark():
    html = scores(card_teams(next={"opponent_color": "red;x", "opponent_logo": None}))
    nxt = html[html.index("sports-next"):html.index("sports-third")]
    assert "data-neutral" in nxt and "red;x" not in nxt


def test_scorebug_score_and_marks_scale_from_the_container():
    assert "cqh" in _rule(".sports-score") and "150px;" not in _rule(".sports-score")
    assert "cqh" in _rule(".sports-mark") and "width:150px" not in _rule(".sports-mark")


# --- source: records, views, logos ---


from studio.sources import sports_scores as source_module  # noqa: E402
from studio.sources.sports_scores import (  # noqa: E402
    BASE, SportsScoresSource, _record,
)
from studio.tests.test_sports_scores_source import (  # noqa: E402
    ATX, POR, FakeClock, TINY_PNG, base_routes, board, board_event, espn_team, iso,
    json_body, respond, schedule_event, side as espn_side, walk_day,
)


def test_record_reads_both_shapes():
    assert _record({"records": [{"summary": "7-10-10"}]}) == "7-10-10"
    assert _record({"record": [{"displayValue": "7-10-10"}]}) == "7-10-10"
    assert _record({"records": [], "record": [{"displayValue": "3-1"}]}) == "3-1"
    assert _record({}) is None
    assert _record({"record": [{"displayValue": " "}]}) is None
    assert _record({"record": "7-10-10"}) is None


NSH = espn_team("242", "NSH", "Nashville SC", "0c2340", logo="https://a.espncdn.com/i/teamlogos/soccer/500/242.png")


def sched_side(home_away, score, team_entry, record):
    entry = {"homeAway": home_away, "score": {"displayValue": score}, "team": team_entry}
    if record is not None:
        entry["record"] = [{"displayValue": record}]
    return entry


def poll_payload(routes):
    source = SportsScoresSource(fetch=respond(routes), clock=FakeClock(), teams=SPORTS_TEAMS)
    return source, source.poll()["payload"]


def test_last_view_carries_our_schedule_record_and_drops_the_opponent_schedule_record():
    sd = espn_team("22529", "SD", "San Diego FC", "697a7c")
    event = schedule_event(
        "9", iso(NOW - 86400), "post",
        sched_side("home", "2", ATX, "7-10-10"), sched_side("away", "1", sd, "1-0-1"))
    routes = base_routes(**{"teams/20906/schedule": json_body({"events": [event]})})
    _, payload = poll_payload(routes)
    last = payload["teams"][0]["last"]
    assert last["record"] == "7-10-10"
    assert last["opponent_record"] is None  # the schedule's opponent value looked wrong
    assert last["opponent_abbr"] == "SD" and last["opponent_color"] == "697a7c"
    assert last["opponent"] == "San Diego FC"


def test_next_view_takes_the_opponent_record_from_a_scoreboard_entry():
    calendar = [walk_day(14)]
    game = board_event(
        "77", iso(NOW + 14 * 86400), "pre",
        espn_side("home", None, ATX, record="7-10-10"),
        espn_side("away", None, NSH, record="18-6-3"),
        venue={"fullName": "Q2 Stadium"})
    routes = base_routes(**{
        f"dates={walk_day(14).replace('-', '')}": json_body(board([game])),
        "soccer/usa.1/scoreboard": json_body(board([], calendar=calendar)),
    })
    _, payload = poll_payload(routes)
    nxt = payload["teams"][0]["next"]
    assert nxt["opponent_record"] == "18-6-3" and nxt["record"] == "7-10-10"
    assert nxt["opponent_abbr"] == "NSH" and nxt["opponent_color"] == "0c2340"


def test_preseason_records_are_hidden():
    det = espn_team("8", "DET", "Pistons", "1d42ba")
    event = schedule_event(
        "1", iso(NOW + 5 * 86400), "pre",
        sched_side("away", "0", espn_team("21", "PHX", "Suns", "29127a"), "0-0"),
        sched_side("home", "0", det, "0-0"))
    routes = base_routes(**{"seasontype=1": json_body({"events": [event]})})
    _, payload = poll_payload(routes)
    nxt = payload["teams"][1]["next"]
    assert nxt["preseason"] is True
    assert nxt["record"] is None and nxt["opponent_record"] is None


def test_nba_regular_season_next_drops_the_schedule_opponent_record_but_keeps_ours():
    event = schedule_event(
        "2", iso(NOW + 40 * 86400), "pre",
        sched_side("away", "0", espn_team("21", "PHX", "Suns", "29127a"), "3-1"),
        sched_side("home", "0", POR, "9-9"))
    routes = base_routes(**{"seasontype=2": json_body({"events": [event]})})
    _, payload = poll_payload(routes)
    nxt = payload["teams"][1]["next"]
    assert nxt["record"] == "3-1" and nxt["opponent_record"] is None


def test_views_resolve_the_opponent_logo_from_the_cache(tmp_path):
    logos = tmp_path / "team-logos"
    logos.mkdir()
    (logos / "usa.1-242.png").write_bytes(TINY_PNG)
    game = board_event(
        "77", iso(NOW + 14 * 86400), "pre",
        espn_side("home", None, ATX, record="7-10-10"), espn_side("away", None, NSH, record="18-6-3"))
    routes = base_routes(**{
        f"dates={walk_day(14).replace('-', '')}": json_body(board([game])),
        "soccer/usa.1/scoreboard": json_body(board([], calendar=[walk_day(14)])),
    })
    source = SportsScoresSource(fetch=respond(routes), clock=FakeClock(), logo_dir=logos, teams=SPORTS_TEAMS)
    nxt = source.poll()["payload"]["teams"][0]["next"]
    assert nxt["opponent_logo"] == "team-logos/usa.1-242.png"
    (logos / "usa.1-242.png").unlink()
    assert source.poll()["payload"]["teams"][0]["next"]["opponent_logo"] is None


# --- logo prefetch (owner: once, paced, off the poll path) ---

import threading  # noqa: E402

NBA_TEAMS_URL = f"{BASE}/basketball/nba/teams"
MLS_TEAMS_URL = f"{BASE}/soccer/usa.1/teams"
NBA_LOGO = "https://a.espncdn.com/i/teamlogos/nba/500/{}.png"
MLS_LOGO = "https://a.espncdn.com/i/teamlogos/soccer/500/242.png"


def team_list(entries):
    return {"sports": [{"leagues": [{"teams": [
        {"team": {"id": tid, "abbreviation": abbr, "logos": [{"href": href}]}}
        for tid, abbr, href in entries]}]}]}


NBA_LIST = team_list([("1", "ATL", NBA_LOGO.format("atl")), ("21", "PHX", NBA_LOGO.format("phx"))])
MLS_LIST = team_list([("242", "NSH", MLS_LOGO)])


class Harness:
    """A source with an injected sleep and spawn plus an event log. `events`
    interleaves ("sleep", seconds) and ("fetch", url); `spawned` holds the
    deferred prefetch callables until a test runs them."""

    def __init__(self, tmp_path, exact, clock=None, run_spawned=True):
        self.exact = exact
        self.events = []
        self.spawned = []
        self.inflight = 0
        self.max_inflight = 0
        inner = respond(base_routes())
        self.calls = inner.calls

        def fetch(url, headers):
            prefetch = url.endswith("/teams") or "teamlogos" in url
            if prefetch:
                self.events.append(("fetch", url))
                self.inflight += 1
                self.max_inflight = max(self.max_inflight, self.inflight)
            try:
                if url in self.exact:
                    item = self.exact[url]
                    if isinstance(item, Exception):
                        raise item
                    return item[0], {}, item[1]
                return inner(url, headers)
            finally:
                if prefetch:
                    self.inflight -= 1

        def spawn(target, *args):
            if run_spawned:
                target(*args)
            else:
                self.spawned.append((target, args))

        self.clock = clock or FakeClock()
        self.dir = tmp_path / "team-logos"
        self.source = SportsScoresSource(
            fetch=fetch, clock=self.clock, logo_dir=self.dir, spawn=spawn,
            sleep=lambda seconds: self.events.append(("sleep", seconds)), teams=SPORTS_TEAMS)

    def prefetch_urls(self):
        return [u for kind, u in self.events if kind == "fetch"]

    def pngs(self):
        return sorted(p.name for p in self.dir.glob("*.png")) if self.dir.exists() else []


def full_exact(**over):
    exact = {
        NBA_TEAMS_URL: json_body(NBA_LIST), MLS_TEAMS_URL: json_body(MLS_LIST),
        NBA_LOGO.format("atl"): (200, TINY_PNG), NBA_LOGO.format("phx"): (200, TINY_PNG),
        MLS_LOGO: (200, TINY_PNG),
    }
    exact.update(over)
    return exact


ALL_PNGS = ["nba-1.png", "nba-21.png", "usa.1-242.png"]


def test_prefetch_fills_the_cache_from_the_teams_lists(tmp_path):
    h = Harness(tmp_path, full_exact())
    result = h.source.poll()
    assert result["kind"] == "update" and result["payload"]["failing_since"] is None
    assert h.pngs() == ALL_PNGS
    assert (h.dir / "nba-1.png").read_bytes() == TINY_PNG
    assert (h.dir / source_module.PREFETCH_MARKER).exists()


def test_prefetch_is_two_team_lists_then_one_logo_at_a_time_spaced_apart(tmp_path):
    h = Harness(tmp_path, full_exact())
    h.source.poll()
    assert h.prefetch_urls()[:2] == [NBA_TEAMS_URL, MLS_TEAMS_URL]
    assert len(h.prefetch_urls()) == 5
    assert source_module.PREFETCH_SPACING_SECONDS >= 2
    # Every prefetch request after the first is immediately preceded by a sleep of
    # at least the spacing, so nothing bursts; a single owner never overlaps.
    pre = [e for e in h.events]
    for index, (kind, value) in enumerate(pre):
        if kind == "fetch" and index > 0:
            assert pre[index - 1][0] == "sleep"
            assert pre[index - 1][1] >= source_module.PREFETCH_SPACING_SECONDS
    assert h.max_inflight == 1


def test_prefetch_runs_off_the_poll_and_the_payload_is_never_delayed(tmp_path):
    h = Harness(tmp_path, full_exact(), run_spawned=False)
    result = h.source.poll()
    assert result["kind"] == "update" and len(result["payload"]["teams"]) == 2
    assert h.prefetch_urls() == [] and h.events == []  # nothing ran on the poll
    assert len(h.spawned) == 1
    h.source.poll()
    assert len(h.spawned) == 1  # one sequence at a time
    target, args = h.spawned[0]
    target(*args)
    assert h.pngs() == ALL_PNGS


def test_a_real_thread_never_blocks_poll_while_the_download_waits(tmp_path):
    started, release = threading.Event(), threading.Event()

    def blocking_sleep(seconds):
        started.set()
        assert release.wait(5)

    exact = full_exact()
    inner = respond(base_routes())

    def fetch(url, headers):
        if url in exact:
            return exact[url][0], {}, exact[url][1]
        return inner(url, headers)

    def spawn(target, *args):
        t = threading.Thread(target=target, args=args, daemon=True)
        spawn.thread = t
        t.start()

    source = SportsScoresSource(fetch=fetch, clock=FakeClock(), logo_dir=tmp_path / "team-logos",
                                spawn=spawn, sleep=blocking_sleep, teams=SPORTS_TEAMS)
    result = source.poll()  # returns while the thread sits in its first sleep
    assert result["kind"] == "update"
    assert started.wait(5)
    assert source.poll()["kind"] == "update"  # polls keep working meanwhile
    release.set()
    spawn.thread.join(5)
    assert sorted(p.name for p in (tmp_path / "team-logos").glob("*.png")) == ALL_PNGS


def test_a_failure_stops_the_sequence_backs_off_and_resumes_with_only_the_missing(tmp_path):
    exact = full_exact(**{NBA_LOGO.format("atl"): (500, b"")})
    h = Harness(tmp_path, exact)
    h.source.poll()
    # The team lists, then the first logo (fails): the sequence stops there.
    assert h.prefetch_urls() == [NBA_TEAMS_URL, MLS_TEAMS_URL, NBA_LOGO.format("atl")]
    assert h.pngs() == []
    assert not (h.dir / source_module.PREFETCH_MARKER).exists()

    exact[NBA_LOGO.format("atl")] = (200, TINY_PNG)
    before = len(h.events)
    h.clock.now += source_module.PREFETCH_BACKOFF_SECONDS - 1
    h.source.poll()
    assert len(h.events) == before  # still backing off: no request at all

    h.clock.now += 2  # past the 15 minutes
    h.source.poll()
    assert h.pngs() == ALL_PNGS
    assert (h.dir / source_module.PREFETCH_MARKER).exists()


def test_resume_downloads_only_the_files_that_are_still_missing(tmp_path):
    h = Harness(tmp_path, full_exact(**{NBA_LOGO.format("phx"): (503, b"")}))
    h.source.poll()
    assert h.pngs() == ["nba-1.png"]  # atl landed, phx failed, the MLS logo never tried
    h.exact[NBA_LOGO.format("phx")] = (200, TINY_PNG)
    h.events.clear()
    h.clock.now += source_module.PREFETCH_BACKOFF_SECONDS
    h.source.poll()
    urls = h.prefetch_urls()
    assert NBA_LOGO.format("atl") not in urls  # already on disk
    assert NBA_LOGO.format("phx") in urls and MLS_LOGO in urls
    assert h.pngs() == ALL_PNGS


def test_a_failed_team_list_backs_off_without_touching_the_poll(tmp_path):
    h = Harness(tmp_path, full_exact(**{NBA_TEAMS_URL: (503, b"")}))
    result = h.source.poll()
    assert result["kind"] == "update" and result["payload"]["failing_since"] is None
    assert h.prefetch_urls() == [NBA_TEAMS_URL]
    assert h.pngs() == [] and not (h.dir / source_module.PREFETCH_MARKER).exists()


def test_a_raising_fetch_and_a_bad_body_are_failures_that_back_off(tmp_path):
    for bad in (OSError("down"), (200, b"GIF89a-no")):
        exact = full_exact(**{NBA_LOGO.format("atl"): bad})
        h = Harness(tmp_path / str(id(bad)), exact)
        result = h.source.poll()
        assert result["kind"] == "update" and result["payload"]["failing_since"] is None
        assert h.pngs() == [] and not list(h.dir.glob("*.tmp"))
        assert h.prefetch_urls()[-1] == NBA_LOGO.format("atl")


def test_the_completion_marker_skips_all_prefetch_network_activity(tmp_path):
    h = Harness(tmp_path, full_exact())
    h.dir.mkdir(parents=True)
    (h.dir / source_module.PREFETCH_MARKER).write_text("complete\n")
    for _ in range(3):
        h.source.poll()
    assert h.events == []
    assert sorted(p.name for p in h.dir.iterdir()) == [source_module.PREFETCH_MARKER]


def test_a_completed_prefetch_never_runs_again_after_a_restart(tmp_path):
    first = Harness(tmp_path, full_exact())
    first.source.poll()
    assert (first.dir / source_module.PREFETCH_MARKER).exists()
    again = Harness(tmp_path, full_exact())
    again.source.poll()
    assert again.events == []


def test_an_existing_file_is_never_redownloaded_however_old(tmp_path):
    import os
    h = Harness(tmp_path, full_exact())
    h.dir.mkdir(parents=True)
    (h.dir / "nba-1.png").write_bytes(TINY_PNG)
    old = NOW - 400 * 86400
    os.utime(h.dir / "nba-1.png", (old, old))
    h.source.poll()
    assert NBA_LOGO.format("atl") not in h.prefetch_urls()
    assert (h.dir / "nba-1.png").stat().st_mtime == old


def test_the_weekly_logo_refresh_and_the_per_poll_budget_are_gone():
    assert not hasattr(source_module, "LOGO_MAX_AGE")
    assert not hasattr(source_module, "PREFETCH_BUDGET_SECONDS")
    assert source_module.PREFETCH_SPACING_SECONDS == 2
    assert source_module.PREFETCH_BACKOFF_SECONDS == 900


def test_a_poll_during_the_one_time_download_comes_back_soon_to_publish_logos(tmp_path):
    # Glass 2026-09-28: the download finished about 2 minutes after the first
    # poll, but the runner had already scheduled the next poll 15 minutes out,
    # so the card kept `opponent_logo: null` with every file on disk.
    h = Harness(tmp_path, full_exact(), run_spawned=False)
    h.source.poll()
    assert len(h.spawned) == 1  # the download is running
    assert h.source.interval_seconds <= source_module.PREFETCH_REPOLL_SECONDS
    target, args = h.spawned[0]
    target(*args)
    assert (h.dir / source_module.PREFETCH_MARKER).exists()
    h.source.poll()  # this poll resolves the landed logos into the views
    assert h.source.interval_seconds == source_module.IDLE_INTERVAL


def test_no_early_repoll_once_the_marker_exists(tmp_path):
    h = Harness(tmp_path, full_exact())
    h.dir.mkdir(parents=True)
    (h.dir / source_module.PREFETCH_MARKER).write_text("complete\n")
    h.source.poll()
    assert h.source.interval_seconds == source_module.IDLE_INTERVAL

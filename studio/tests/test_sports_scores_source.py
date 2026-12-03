"""U28 sports scores source tests: ESPN reads with fetch and clock injected.

Nothing here touches the network: every test feeds synthetic JSON shaped
like the 2026-09-27 pre-flight fetches through the injected `fetch`, and a
`FakeClock` stands in for time. Local-time expectations are computed
against TZ=UTC (module fixture), never against the machine's zone.
"""

from studio.tests.source_preferences import SPORTS_TEAMS
import json
import os
import time

import pytest

from studio.sources.sports_scores import (
    BASE,
    CALENDAR_MAX_DAYS,
    FAIL_IDLE,
    FAIL_LIVE,
    FINAL_HOLD,
    LIVE_LEAD,
    LOGO_MAX_BYTES,
    LOOKUP_EVERY,
    SportsScoresSource,
)

NOW = 1_790_000_000.0
DAY = (NOW // 86400) * 86400  # UTC midnight of NOW's day
ATX_LOGO = "https://a.espncdn.com/i/teamlogos/soccer/500/20906.png"
PHX_LOGO = "https://a.espncdn.com/i/teamlogos/nba/500/phx.png"
PNG_HEAD = b"\x89PNG\r\n\x1a\n"
TINY_PNG = PNG_HEAD + b"\r\n\x1a\n\x00\x00"


class FakeClock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture(autouse=True)
def utc_zone(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    time.tzset()


def local_hhmm(epoch):
    tm = time.localtime(epoch)
    hour12 = tm.tm_hour % 12 or 12
    return f"{hour12}:{tm.tm_min:02d} {'AM' if tm.tm_hour < 12 else 'PM'}"


def local_date(epoch):
    tm = time.localtime(epoch)
    return f"{('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')[tm.tm_wday]} {tm.tm_mon}/{tm.tm_mday}"


def iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def respond(routes, default=None):
    calls = []

    def reply(item):
        if isinstance(item, Exception):
            raise item
        status, body = item
        return status, {}, body

    def fetch(url, headers):
        calls.append(url)
        for needle, item in routes.items():
            if needle in url:
                return reply(item)
        if default is not None:
            return reply(default)
        raise AssertionError(f"unexpected fetch: {url}")

    fetch.calls = calls
    return fetch


def json_body(payload):
    return 200, json.dumps(payload).encode()


def base_routes(**over):
    """Routes every poll touches by default (both boards, both lookups, the
    MLS calendar-walk days), with tests overriding specific needles. Overrides
    are checked first (insertion order) and never clobbered by the defaults."""
    routes = dict(over)
    for needle, item in {
        "teams/21/schedule": json_body({"events": []}),
        "teams/20906/schedule": json_body({"events": []}),
        "scoreboard?dates=": json_body({"events": []}),
        "basketball/nba/scoreboard": json_body({"events": []}),
        "soccer/usa.1/scoreboard": json_body({"events": []}),
    }.items():
        routes.setdefault(needle, item)
    return routes


def espn_team(id, abbr, name, color, alt="8a8a8a", logo=None, schedule=False):
    entry = {
        "id": id, "abbreviation": abbr, "shortDisplayName": name,
        "color": color, "alternateColor": alt,
    }
    if logo and schedule:
        entry["logos"] = [{"href": logo}]
    elif logo:
        entry["logo"] = logo
    return entry


def side(home_away, score, team_entry, record=None):
    entry = {"homeAway": home_away, "score": score, "team": team_entry}
    if record is not None:
        entry["records"] = [{"summary": record}]
    return entry


def board_event(event_id, date, state, home, away, short="Final",
                display_clock=None, details=None, broadcasts=None, venue=None):
    status = {"type": {"state": state, "shortDetail": short}}
    if display_clock is not None:
        status["displayClock"] = display_clock
    competition = {"competitors": [home, away], "details": details or []}
    if broadcasts is not None:
        competition["broadcasts"] = broadcasts
    if venue is not None:
        competition["venue"] = venue
    return {"id": event_id, "date": date, "status": status, "competitions": [competition]}


def goal_detail(minute, scorer, team_id, own=False):
    detail = {
        "scoringPlay": True,
        "clock": {"displayValue": minute},
        "athletesInvolved": [{"displayName": scorer}],
        "team": {"id": team_id},
    }
    if own:
        detail["ownGoal"] = True
    return detail


def board(events, calendar=None):
    payload = {"events": events}
    if calendar is not None:
        payload["leagues"] = [{"calendar": calendar}]
    return payload


ATX = espn_team("20906", "ATX", "Austin FC", "00b140", logo=ATX_LOGO)
SD = espn_team("22529", "SD", "San Diego FC", "697a7c")
PHX = espn_team("21", "PHX", "Suns", "29127a", logo=PHX_LOGO)
POR = espn_team("22", "POR", "Trail Blazers", "e03a3e")


def soccer_event(event_id="1130906", state="in", display_clock="86'", start=None,
                 details=None, home_score="3", away_score="3"):
    start = NOW - 60 if start is None else start
    return board_event(
        event_id, iso(start), state,
        side("home", home_score, ATX, record="7-10-10"),
        side("away", away_score, SD, record="8-8-11"),
        short="FT", display_clock=display_clock, details=details,
        venue={"fullName": "Q2 Stadium"},
    )


def basketball_event(event_id="401", state="in", short="8:22 - 2nd", start=None, details=None):
    start = NOW - 60 if start is None else start
    return board_event(
        event_id, iso(start), state,
        side("away", "58", PHX, record="0-0"),
        side("home", "61", POR, record="0-0"),
        short=short, broadcasts=[{"names": ["ESPN"]}], details=details,
        venue={"fullName": "Moda Center"},
    )


def poll_source(routes, clock=None):
    clock = clock or FakeClock()
    source = SportsScoresSource(fetch=respond(routes), clock=clock, teams=SPORTS_TEAMS)
    return source, clock


def date_requests(calls):
    return [url for url in calls if "dates=" in url]


# --- schema check (1A: fail loudly) ---


def test_missing_events_payload_fails_naming_the_path():
    source, clock = poll_source(base_routes(**{"soccer/usa.1/scoreboard": json_body({})}))
    first = source.poll()
    assert first["kind"] == "update" and first["payload"]["failing_since"] == NOW
    clock.now = NOW + FAIL_IDLE
    assert source.poll() == {"kind": "error", "payload": {"message": "missing events"}}


def test_missing_status_state_fails_naming_the_path():
    event = {"id": "1130906", "date": iso(NOW), "competitions": [{"details": []}]}
    source, clock = poll_source(base_routes(**{"soccer/usa.1/scoreboard": json_body(board([event]))}))
    source.poll()
    clock.now = NOW + FAIL_IDLE
    assert source.poll()["payload"]["message"] == "missing events[0].status.type.state"


def test_missing_competitors_fails_naming_the_path():
    event = {"id": "1", "date": iso(NOW), "status": {"type": {"state": "in"}},
             "competitions": [{"details": []}]}
    source, clock = poll_source(base_routes(**{"soccer/usa.1/scoreboard": json_body(board([event]))}))
    source.poll()
    clock.now = NOW + FAIL_IDLE
    assert source.poll()["payload"]["message"] == "missing events[0].competitions[0].competitors"


def test_missing_team_abbreviation_fails_naming_the_path():
    broken = espn_team("20906", "ATX", "Austin FC", "00b140")
    del broken["abbreviation"]
    event = board_event("1", iso(NOW), "in", side("home", "3", broken), side("away", "3", SD))
    source, clock = poll_source(base_routes(**{"soccer/usa.1/scoreboard": json_body(board([event]))}))
    source.poll()
    clock.now = NOW + FAIL_IDLE
    assert source.poll()["payload"]["message"] == (
        "missing events[0].competitions[0].competitors[0].team.abbreviation"
    )


def test_missing_live_score_fails_naming_the_path():
    event = board_event("1", iso(NOW), "in", side("home", None, ATX), side("away", "3", SD))
    source, clock = poll_source(base_routes(**{"soccer/usa.1/scoreboard": json_body(board([event]))}))
    source.poll()
    clock.now = NOW + FAIL_IDLE
    assert source.poll()["payload"]["message"] == (
        "missing events[0].competitions[0].competitors[0].score"
    )


def test_pre_game_may_omit_the_score():
    event = board_event("1", iso(NOW + 60), "pre", side("home", None, ATX), side("away", None, SD))
    source, _ = poll_source(base_routes(**{"soccer/usa.1/scoreboard": json_body(board([event]))}))
    payload = source.poll()["payload"]
    assert payload["failing_since"] is None
    assert payload["teams"][0]["game"]["state"] == "pre"


# --- score shapes (scoreboard string, schedule displayValue dict) ---


def test_scoreboard_string_scores_reach_the_payload():
    source, _ = poll_source(base_routes(**{"soccer/usa.1/scoreboard": json_body(board([soccer_event()]))}))
    game = source.poll()["payload"]["teams"][0]["game"]
    assert game["home"]["score"] == "3" and game["away"]["score"] == "3"
    assert game["home"]["abbr"] == "ATX" and game["away"]["abbr"] == "SD"
    assert game["home"]["followed"] is True and game["away"]["followed"] is False
    assert game["home"]["record"] == "7-10-10"  # the widget renders "Austin FC · 7-10-10"


def test_schedule_displayvalue_scores_reach_last():
    event = schedule_event(
        "900", iso(NOW - 7 * 86400), "post",
        side("home", {"displayValue": "104"}, POR, record="0-0"),
        side("away", {"displayValue": "112"}, PHX, record="0-0"))
    routes = base_routes(**{"teams/21/schedule": json_body({"events": [event]})})
    source, _ = poll_source(routes)
    last = source.poll()["payload"]["teams"][1]["last"]
    assert last["result"] == "W" and last["us"] == "112" and last["them"] == "104"
    assert last["opponent"] == "Trail Blazers" and last["home"] is False
    assert last["start"] == NOW - 7 * 86400


# --- status -> clock mapping ---


def test_soccer_status_maps_to_clock():
    cases = [
        ("in", "67'", "67'"),
        ("in", "45'+2'", "45'+2'"),
        ("in", "HT", "HT"),
        ("post", None, "FT"),
    ]
    for state, display_clock, expected in cases:
        event = soccer_event(state=state, display_clock=display_clock)
        source, _ = poll_source(base_routes(**{"soccer/usa.1/scoreboard": json_body(board([event]))}))
        game = source.poll()["payload"]["teams"][0]["game"]
        assert game["clock"] == expected, (state, display_clock)


def test_basketball_status_maps_to_clock():
    cases = [
        ("in", "8:22 - 2nd", "8:22 · 2nd"),
        ("in", "Half", "Half"),
        ("post", "Final", "Final"),
        ("post", "Final/OT", "Final/OT"),
    ]
    for state, short, expected in cases:
        event = basketball_event(state=state, short=short)
        source, _ = poll_source(base_routes(**{"basketball/nba/scoreboard": json_body(board([event]))}))
        game = source.poll()["payload"]["teams"][1]["game"]
        assert game["clock"] == expected, (state, short)


def test_pre_start_shows_the_local_time():
    start = DAY + 19 * 3600 + 30 * 60  # 7:30 PM UTC
    event = soccer_event(state="pre", display_clock=None, start=start)
    source, clock = poll_source(base_routes(**{"soccer/usa.1/scoreboard": json_body(board([event]))}))
    clock.now = start - 60  # inside the live window, before the start
    game = source.poll()["payload"]["teams"][0]["game"]
    assert game["clock"] == "7:30 PM" == local_hhmm(start)


# --- second line ---


def test_soccer_second_line_is_goals_newest_first_capped_at_three():
    details = [
        goal_detail("12'", "Jader Vázquez", "22529"),
        goal_detail("58'", "Musovski", "22529"),
        goal_detail("73'", "Jader Vázquez", "22529"),
        goal_detail("82'", "Owen Ramírez", "20906"),
        goal_detail("86'", "Owen Ramírez", "20906"),
    ]
    source, _ = poll_source(base_routes(**{
        "soccer/usa.1/scoreboard": json_body(board([soccer_event(details=details)]))}))
    game = source.poll()["payload"]["teams"][0]["game"]
    assert game["second"] == "Ramírez 86' · Ramírez 82' · Vázquez 73'"


def test_basketball_second_line_is_the_first_broadcast_name():
    source, _ = poll_source(base_routes(**{
        "basketball/nba/scoreboard": json_body(board([basketball_event()]))}))
    game = source.poll()["payload"]["teams"][1]["game"]
    assert game["second"] == "ESPN"


# --- toast events ---


def test_first_poll_seeds_and_emits_nothing():
    routes = base_routes(**{
        "soccer/usa.1/scoreboard": json_body(board([soccer_event(details=[goal_detail("12'", "Vázquez", "22529")])])),
        "basketball/nba/scoreboard": json_body(board([basketball_event(state="post", short="Final")])),
    })
    source, _ = poll_source(routes)
    payload = source.poll()["payload"]
    assert payload["events"] == []
    assert payload["teams"][0]["game"]["state"] == "in"
    assert payload["teams"][1]["game"]["state"] == "post"


def test_new_goal_emits_one_event_and_a_repeat_poll_none():
    details = [goal_detail("58'", "Musovski", "22529")]
    routes = base_routes(**{
        "soccer/usa.1/scoreboard": json_body(
            board([soccer_event(details=list(details), home_score="1")]))})
    source, _ = poll_source(routes)
    source.poll()  # seeds

    routes["soccer/usa.1/scoreboard"] = json_body(board(
        [soccer_event(details=details + [goal_detail("73'", "Owen Ramírez", "20906")],
                      home_score="1")]))
    payload = source.poll()["payload"]
    assert [e["text"] for e in payload["events"]] == ["GOAL · Ramírez 73' · ATX 1, SD 3"]
    event = payload["events"][0]
    assert event["kind"] == "goal" and event["team"] == "atx"
    assert event["color"] == "00b140" and event["at"] == NOW

    payload = source.poll()["payload"]
    assert [e["text"] for e in payload["events"]] == ["GOAL · Ramírez 73' · ATX 1, SD 3"]


def test_own_goal_text_uses_the_credited_team_color():
    routes = base_routes(**{
        "soccer/usa.1/scoreboard": json_body(board([soccer_event(home_score="1")]))})
    source, _ = poll_source(routes)
    source.poll()  # seeds

    routes["soccer/usa.1/scoreboard"] = json_body(board([soccer_event(
        details=[goal_detail("57'", "Brendan Desler", "22529", own=True)], home_score="1")]))
    event = source.poll()["payload"]["events"][0]
    assert event["text"] == "Own goal · Desler 57' · ATX 1, SD 3"
    assert event["color"] == "697a7c"  # the credited team is SD


def test_suns_scoring_emits_nothing():
    routes = base_routes(**{
        "basketball/nba/scoreboard": json_body(board([basketball_event(details=[])]))})
    source, _ = poll_source(routes)
    source.poll()  # seeds one Suns "goal" key

    routes["basketball/nba/scoreboard"] = json_body(board(
        [basketball_event(details=[goal_detail("8:22", "Booker", "21")])]))
    assert source.poll()["payload"]["events"] == []


def test_in_to_post_emits_one_final_per_game():
    routes = base_routes(**{
        "soccer/usa.1/scoreboard": json_body(board([soccer_event()])),
        "basketball/nba/scoreboard": json_body(board([basketball_event()])),
    })
    source, _ = poll_source(routes)
    source.poll()  # seeds both live games

    routes["soccer/usa.1/scoreboard"] = json_body(board([soccer_event(state="post", display_clock=None)]))
    routes["basketball/nba/scoreboard"] = json_body(board([basketball_event(state="post", short="Final")]))
    events = source.poll()["payload"]["events"]
    assert [(e["kind"], e["team"], e["text"], e["color"]) for e in events] == [
        ("final", "atx", "Final · ATX 3, SD 3", "00b140"),
        ("final", "phx", "Final · PHX 58, POR 61", "29127a"),
    ]
    assert source.poll()["payload"]["events"] == events  # one final per game


def test_events_are_pruned_after_600_seconds():
    routes = base_routes(**{
        "soccer/usa.1/scoreboard": json_body(board([soccer_event(details=[])]))})
    source, clock = poll_source(routes)
    source.poll()  # seeds

    routes["soccer/usa.1/scoreboard"] = json_body(board(
        [soccer_event(details=[goal_detail("73'", "Owen Ramírez", "20906")])]))
    clock.now = NOW + 100
    first = source.poll()["payload"]["events"]
    assert len(first) == 1

    routes["soccer/usa.1/scoreboard"] = json_body(board(
        [soccer_event(details=[goal_detail("73'", "Owen Ramírez", "20906"),
                               goal_detail("86'", "Owen Ramírez", "20906")])]))
    clock.now = NOW + 100 + 601
    events = source.poll()["payload"]["events"]
    assert [e["text"] for e in events] == ["GOAL · Ramírez 86' · ATX 3, SD 3"]


# --- live window, interval, final hold ---


def test_interval_switches_at_live_lead_and_at_final():
    start = NOW + 3600
    event = soccer_event(state="pre", display_clock=None, start=start)
    routes = base_routes(**{"soccer/usa.1/scoreboard": json_body(board([event]))})
    source, clock = poll_source(routes)

    clock.now = start - LIVE_LEAD - 1
    source.poll()
    assert source.interval_seconds == 900

    clock.now = start - LIVE_LEAD
    payload = source.poll()["payload"]
    assert source.interval_seconds == 30
    assert payload["teams"][0]["game"]["state"] == "pre"

    routes["soccer/usa.1/scoreboard"] = json_body(board([soccer_event(state="post", display_clock=None, start=start)]))
    clock.now = start + 7200
    source.poll()
    assert source.interval_seconds == 900


def test_final_holds_for_exactly_43200_seconds():
    event = soccer_event(state="post", display_clock=None, start=NOW - 7200)
    routes = base_routes(**{"soccer/usa.1/scoreboard": json_body(board([event]))})
    source, clock = poll_source(routes)
    source.poll()  # first sight of the final: hold starts now
    clock.now = NOW + FINAL_HOLD - 1
    assert source.poll()["payload"]["teams"][0]["game"]["state"] == "post"
    clock.now = NOW + FINAL_HOLD
    assert source.poll()["payload"]["teams"][0]["game"] is None


# --- next/last lookups ---


def schedule_event(event_id, date, state, home_side, away_side, venue=None, broadcast=None):
    competition = {"competitors": [home_side, away_side],
                   "status": {"type": {"state": state, "shortDetail": "10/10 - 7:30 PM EDT"}}}
    if venue is not None:
        competition["venue"] = venue
    if broadcast is not None:
        competition["broadcasts"] = [{"names": [broadcast]}]
    return {"id": event_id, "date": date, "competitions": [competition]}


def test_nba_next_across_season_types_prefers_the_soonest_game():
    preseason = schedule_event(
        "1", iso(NOW + 5 * 86400), "pre",
        side("away", {"displayValue": "0"}, espn_team("21", "PHX", "Suns", "29127a", schedule=True)),
        side("home", {"displayValue": "0"}, espn_team("8", "DET", "Pistons", "1d42ba")),
        venue={"fullName": "Little Caesars Arena"}, broadcast="SNS")
    opener = schedule_event(
        "2", iso(NOW + 40 * 86400), "pre",
        side("away", {"displayValue": "0"}, espn_team("21", "PHX", "Suns", "29127a", schedule=True)),
        side("home", {"displayValue": "0"}, POR))
    finished = schedule_event(
        "3", iso(NOW - 86400), "post",
        side("away", {"displayValue": "99"}, espn_team("21", "PHX", "Suns", "29127a", schedule=True)),
        side("home", {"displayValue": "110"}, POR))
    routes = base_routes(**{
        "seasontype=1": json_body({"events": [preseason]}),
        "seasontype=2": json_body({"events": [opener, finished]}),
        "seasontype=3": json_body({"events": []}),
    })
    source, _ = poll_source(routes)
    team = source.poll()["payload"]["teams"][1]
    assert team["next"] == {"start": NOW + 5 * 86400, "opponent": "Pistons", "home": False,
                            "venue": "Little Caesars Arena", "network": "SNS", "preseason": True,
                            # U34: the opponent mark and the two records
                            "league": "nba", "opponent_id": "8", "opponent_abbr": "DET",
                            "opponent_color": "1d42ba", "opponent_logo": None,
                            "opponent_record": None, "record": None}
    assert team["last"]["result"] == "L" and team["last"]["us"] == "99"


def test_nba_next_marks_regular_season_games_not_preseason():
    opener = schedule_event(
        "2", iso(NOW + 40 * 86400), "pre",
        side("away", {"displayValue": "0"}, espn_team("21", "PHX", "Suns", "29127a", schedule=True)),
        side("home", {"displayValue": "0"}, POR))
    routes = base_routes(**{"seasontype=2": json_body({"events": [opener]})})
    source, _ = poll_source(routes)
    assert source.poll()["payload"]["teams"][1]["next"]["preseason"] is False


def walk_day(offset_days):
    return time.strftime("%Y-%m-%d", time.gmtime(DAY + offset_days * 86400))


def test_mls_walk_finds_the_fixture_on_the_fourth_day_and_stops():
    calendar = [walk_day(1), walk_day(2), walk_day(3), walk_day(14)]
    nsh_game = board_event(
        "77", iso(NOW + 14 * 86400), "pre",
        side("home", None, ATX), side("away", None, espn_team("242", "NSH", "Nashville SC", "0c2340")),
        short="10/10 - 7:30 PM EDT", venue={"fullName": "Q2 Stadium"})
    routes = base_routes(**{
        f"dates={walk_day(14).replace('-', '')}": json_body(board([nsh_game])),
        "soccer/usa.1/scoreboard": json_body(board([], calendar=calendar)),
    })
    source, _ = poll_source(routes)
    team = source.poll()["payload"]["teams"][0]
    assert team["next"] == {"start": NOW + 14 * 86400, "opponent": "Nashville SC", "home": True,
                            "venue": "Q2 Stadium", "network": None, "preseason": False,
                            # U34: the opponent mark and the two records
                            "league": "usa.1", "opponent_id": "242", "opponent_abbr": "NSH",
                            "opponent_color": "0c2340", "opponent_logo": None,
                            "opponent_record": None, "record": None}
    assert len(date_requests(source._fetch.calls)) == 4


def test_mls_walk_stops_at_calendar_max_days():
    calendar = [walk_day(k) for k in range(1, 25)]
    routes = base_routes(**{
        "soccer/usa.1/scoreboard": json_body(board([], calendar=calendar))})
    source, _ = poll_source(routes)
    payload = source.poll()["payload"]
    assert payload["teams"][0]["next"] is None
    assert len(date_requests(source._fetch.calls)) == CALENDAR_MAX_DAYS


def test_mls_walk_truncates_espn_datetime_calendar_entries():
    # Live shape (2026-09-27): calendar entries are ISO datetimes like
    # "2026-10-10T00:30Z", and the dates= param must be the bare YYYYMMDD.
    calendar = ["2026-09-28T07:00Z", "2026-10-10T00:30Z"]
    nsh_game = board_event(
        "77", iso(NOW + 13 * 86400), "pre",
        side("home", None, ATX), side("away", None, espn_team("242", "NSH", "Nashville SC", "0c2340")),
        venue={"fullName": "Q2 Stadium"})
    routes = base_routes(**{
        "dates=20261010": json_body(board([nsh_game])),
        "soccer/usa.1/scoreboard": json_body(board([], calendar=calendar)),
    })
    source, _ = poll_source(routes)
    team = source.poll()["payload"]["teams"][0]
    assert team["next"]["opponent"] == "Nashville SC"
    board_calls = [url for url in source._fetch.calls if "dates=" in url]
    assert f"{BASE}/soccer/usa.1/scoreboard?dates=20260928" in board_calls
    assert all(url.split("dates=")[1].isdigit() for url in board_calls)


def test_espn_reads_send_no_custom_user_agent():
    # Live finding (2026-09-27): ESPN's API host 403s unknown User-Agent
    # strings; urllib's default passes. This source sends no UA at all.
    seen = []

    def recording_fetch(url, headers):
        seen.append(headers)
        return 200, {}, json.dumps({"events": []}).encode()

    source = SportsScoresSource(fetch=recording_fetch, clock=FakeClock(), teams=SPORTS_TEAMS)
    source.poll()
    assert seen and all(h == {} for h in seen)


# --- failure policy ---


def test_failure_thresholds_in_a_live_window():
    routes = base_routes(**{"soccer/usa.1/scoreboard": json_body(board([soccer_event()]))})
    source, clock = poll_source(routes)
    source.poll()  # last good data (a live game)

    routes["soccer/usa.1/scoreboard"] = json_body({"error": 1})
    clock.now = NOW + 1000  # the first failing poll: failing_since starts here
    good = source.poll()
    assert good["kind"] == "update"
    assert good["payload"]["teams"][0]["game"]["state"] == "in"  # last good data kept
    clock.now = NOW + 1000 + FAIL_LIVE - 1
    assert source.poll()["kind"] == "update"
    clock.now = NOW + 1000 + FAIL_LIVE
    error = source.poll()
    assert error["kind"] == "error"
    assert error["payload"]["message"] == "missing events"


def test_failure_thresholds_idle():
    routes = base_routes()
    source, clock = poll_source(routes)
    source.poll()  # clean

    routes["soccer/usa.1/scoreboard"] = json_body({})
    routes["basketball/nba/scoreboard"] = json_body({})
    clock.now = NOW + 1  # the first failing poll
    assert source.poll()["kind"] == "update"
    clock.now = NOW + 1 + FAIL_IDLE - 1
    assert source.poll()["kind"] == "update"
    clock.now = NOW + 1 + FAIL_IDLE
    assert source.poll()["kind"] == "error"


def test_failed_lookup_keeps_previous_last_and_next():
    finished = schedule_event(
        "3", iso(NOW - 86400), "post",
        side("away", {"displayValue": "99"}, espn_team("21", "PHX", "Suns", "29127a", schedule=True)),
        side("home", {"displayValue": "110"}, POR))
    routes = base_routes(**{"teams/21/schedule": json_body({"events": [finished]})})
    source, clock = poll_source(routes)
    last = source.poll()["payload"]["teams"][1]["last"]
    assert last["us"] == "99"

    routes["teams/21/schedule"] = json_body({})
    clock.now = NOW + LOOKUP_EVERY  # the next lookup is due daily
    payload = source.poll()["payload"]
    assert payload["teams"][1]["last"] == last  # kept
    assert payload["failing_since"] == NOW + LOOKUP_EVERY


# --- colors ---


def test_colors_must_be_six_hex_digits():
    home = espn_team("20906", "ATX", "Austin FC", "notahex", alt="00B140")
    away = espn_team("22529", "SD", "San Diego FC", "nope", alt="alsobad")
    event = board_event("1", iso(NOW), "in", side("home", "3", home), side("away", "3", away))
    source, _ = poll_source(base_routes(**{"soccer/usa.1/scoreboard": json_body(board([event]))}))
    game = source.poll()["payload"]["teams"][0]["game"]
    assert game["home"]["color"] == "00b140"  # alternate survives, lowercased
    assert game["away"]["color"] is None  # both bad: None draws the neutral wash


# --- logos ---


def logo_source(tmp_path, routes):
    return SportsScoresSource(fetch=respond(routes), clock=FakeClock(),
                              logo_dir=tmp_path / "team-logos", teams=SPORTS_TEAMS)


def test_logo_downloads_once_for_drawn_teams(tmp_path):
    routes = base_routes(**{
        "soccer/usa.1/scoreboard": json_body(board([soccer_event()])),
        ATX_LOGO: (200, TINY_PNG),
    })
    source = logo_source(tmp_path, routes)
    payload = source.poll()["payload"]
    game = payload["teams"][0]["game"]
    assert game["home"]["logo"] == "team-logos/usa.1-20906.png"
    assert (tmp_path / "team-logos" / "usa.1-20906.png").read_bytes() == TINY_PNG
    assert game["away"]["logo"] is None  # SD has no logo URL in the payload

    source.poll()
    assert len([url for url in source._fetch.calls if ATX_LOGO in url]) == 1  # cached


def test_logo_is_never_refreshed_once_on_disk(tmp_path):
    # U34 (owner): no weekly refresh; a file on disk stays however old.
    routes = base_routes(**{
        "soccer/usa.1/scoreboard": json_body(board([soccer_event()])),
        ATX_LOGO: (200, TINY_PNG),
    })
    source = logo_source(tmp_path, routes)
    source.poll()
    path = tmp_path / "team-logos" / "usa.1-20906.png"
    old = NOW - 400 * 86400
    os.utime(path, (old, old))
    source.poll()
    assert len([url for url in source._fetch.calls if ATX_LOGO in url]) == 1


def test_logo_refuses_oversized_and_non_png_bodies(tmp_path):
    oversized = PNG_HEAD + b"\x00" * (LOGO_MAX_BYTES - len(PNG_HEAD) + 1)
    routes = base_routes(**{
        "soccer/usa.1/scoreboard": json_body(board([soccer_event()])),
        ATX_LOGO: (200, oversized),
    })
    source = logo_source(tmp_path, routes)
    payload = source.poll()["payload"]
    assert payload["teams"][0]["game"]["home"]["logo"] is None
    assert not (tmp_path / "team-logos" / "usa.1-20906.png").exists()
    assert payload["failing_since"] is None  # a refused logo is not a source failure

    routes[ATX_LOGO] = (200, b"GIF89a-not-a-png")
    source2 = SportsScoresSource(fetch=respond(routes), clock=FakeClock(),
                                 logo_dir=tmp_path / "team-logos2", teams=SPORTS_TEAMS)
    payload = source2.poll()["payload"]
    assert payload["teams"][0]["game"]["home"]["logo"] is None


def test_logo_is_none_when_the_file_is_absent(tmp_path):
    routes = base_routes(**{
        "soccer/usa.1/scoreboard": json_body(board([soccer_event()])),
        ATX_LOGO: (503, b""),
    })
    source = logo_source(tmp_path, routes)
    payload = source.poll()["payload"]
    assert payload["teams"][0]["game"]["home"]["logo"] is None
    assert payload["failing_since"] is None


# --- lazy construction ---


def test_constructor_never_touches_data_dir_or_the_network(monkeypatch):
    import studio.sources.sports_scores as module

    def boom(*args, **kwargs):
        raise AssertionError("data_dir() called at construction")

    calls = []
    monkeypatch.setattr(module, "data_dir", boom)
    monkeypatch.setattr(module.urllib.request, "urlopen",
                        lambda *a, **k: calls.append(a))
    source = SportsScoresSource(teams=SPORTS_TEAMS)
    assert calls == [] and source.interval_seconds == 900

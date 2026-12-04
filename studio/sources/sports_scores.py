"""Sports scores source (U28): ESPN's keyless site API for the followed teams.

Followed teams come from local source-settings.json. ESPN polling and logo
prefetch remain disabled until explicitly enabled with a valid team list.
Fetches are injected for synthetic tests.

The two feeds differ. The league scoreboard carries today's games (status
at event level, competitor `score` a string); the team schedule carries a
season (status at `competitions[0].status`, `score` a dict with
`displayValue`) but only one season type per call, so the NBA next game
queries preseason, regular and postseason and takes the soonest. The MLS
schedule lists completed games only, and the next fixture comes from
walking the scoreboard payload's `leagues[0].calendar` one match day at a
time (date-range queries return 400). One `score_text` helper normalizes
both score shapes.

Schema checks fail loudly (spec 1A): a payload without `events`, an event
without a status state, competitors, a team abbreviation, or a score the
widget would draw, is a failed read naming the missing path. A failed read
keeps the last good data; past `FAIL_LIVE` (live window) or `FAIL_IDLE`
seconds of failures the poll returns `error` with the first failure's
message. Logo failures are not read failures: the widget draws the
team-color disc with the abbreviation instead.

Logos (U34): once, ever, a paced background sequence (off the poll path, one
request at a time, `PREFETCH_SPACING_SECONDS` apart, backing off
`PREFETCH_BACKOFF_SECONDS` after any failure) reads each followed league's
team list and downloads every logo missing from the cache, so any opponent
has a mark without a per-game fetch. When both leagues are complete it writes
`team-logos/.prefetch-complete` and never runs again, on any later start. A
file on disk is never downloaded again (no refresh: logo and team changes are
extremely rare); a drawn team's missing logo is still fetched per game.

Lazy first contact: the constructor stores injected dependencies only; the
logo directory defaults to `data_dir() / "team-logos"` and is resolved
inside `poll()`.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Callable

from studio.runtime import data_dir

from studio.sources.public_settings import sports_settings

BASE = "https://site.api.espn.com/apis/site/v2/sports"
LIVE_INTERVAL = 30
IDLE_INTERVAL = 900
LIVE_LEAD = 600  # the live window opens this long before the scheduled start
FINAL_HOLD = 43200  # the final scorebug stays up 12 h
FAIL_LIVE = 120
FAIL_IDLE = 3600
LOOKUP_EVERY = 86400
CALENDAR_MAX_DAYS = 20
PAGE_SECONDS = 10
LOGO_MAX_BYTES = 262144
PREFETCH_MARKER = ".prefetch-complete"
PREFETCH_SPACING_SECONDS = 2  # between any two prefetch requests (rate limits)
PREFETCH_BACKOFF_SECONDS = 900  # after a failed prefetch request, before resuming
PREFETCH_REPOLL_SECONDS = 60  # next poll while the one-time download runs, so landed logos publish
EVENT_TTL_SECONDS = 600

FETCH_TIMEOUT_SECONDS = 10
MAX_BODY_BYTES = 2 * 1024 * 1024
_MESSAGE_MAX_CHARS = 60

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_HEX_COLOR = re.compile(r"\A[0-9a-fA-F]{6}\Z")


class _EspnError(Exception):
    pass


def _fetch(url: str, headers: dict) -> tuple[int, dict, bytes]:
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
            return response.status, dict(response.headers), response.read(MAX_BODY_BYTES + 1)
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), b""


def _message(exc: BaseException) -> str:
    if isinstance(exc, _EspnError):
        return str(exc)
    if isinstance(exc, TimeoutError) or (
        isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError)
    ):
        return "timed out"
    detail = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    first = (str(detail).splitlines() or [type(exc).__name__])[0]
    text = f"fetch failed: {first}"
    return text if len(text) <= _MESSAGE_MAX_CHARS else text[: _MESSAGE_MAX_CHARS - 1] + "…"


def _require(condition: object, path: str) -> None:
    if not condition:
        raise _EspnError(f"missing {path}")


def _text(value: object) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _epoch(value: object) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _hex_color(value: object) -> str | None:
    """Exactly six hex digits, or None: the color reaches inline CSS. Both
    consumers re-validate, but the payload itself stays honest."""
    if not isinstance(value, str) or _HEX_COLOR.fullmatch(value) is None:
        return None
    return value.lower()


def _score_text(raw: object) -> str | None:
    """One helper for both score shapes: scoreboard strings and schedule
    `{displayValue: ...}` dicts."""
    if isinstance(raw, str):
        return raw.strip() or None
    if isinstance(raw, dict):
        return _text(raw.get("displayValue"))
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, (int, float)):
        return str(int(raw))
    return None


def _local_time(epoch: float) -> str:
    local = time.localtime(epoch)
    hour12 = local.tm_hour % 12 or 12
    return f"{hour12}:{local.tm_min:02d} {'AM' if local.tm_hour < 12 else 'PM'}"


def _logo_url(team: dict) -> str | None:
    logo = _text(team.get("logo"))
    if logo:
        return logo
    logos = team.get("logos")
    if isinstance(logos, list) and logos and isinstance(logos[0], dict):
        return _text(logos[0].get("href"))
    return None


def _board_record(entry: dict) -> str | None:
    """A scoreboard entry's `records[0].summary`."""
    records = entry.get("records")
    if isinstance(records, list) and records and isinstance(records[0], dict):
        return _text(records[0].get("summary"))
    return None


def _record(entry: dict) -> str | None:
    """A competitor's record in either feed shape: the scoreboard's
    `records[0].summary`, else the schedule's `record[0].displayValue`."""
    board = _board_record(entry)
    if board is not None:
        return board
    record = entry.get("record")
    if isinstance(record, list) and record and isinstance(record[0], dict):
        return _text(record[0].get("displayValue"))
    return None


def _side(entry: dict, followed_id: str) -> dict:
    team = entry.get("team")
    return {
        "abbr": team["abbreviation"],
        "name": _text(team.get("shortDisplayName")) or _text(team.get("displayName")),
        "record": _record(entry),
        # The schedule's opponent value looked wrong on 2026-09-28 (DC
        # "1-0-1"), so an opponent record is trusted only from a scoreboard.
        "board_record": _board_record(entry),
        "score": _score_text(entry.get("score")),
        "color": _hex_color(team.get("color")) or _hex_color(team.get("alternateColor")),
        "followed": str(team.get("id")) == followed_id,
        "team_id": str(team.get("id")),
        "_logo_url": _logo_url(team),
    }


def _competition_of(event: dict, index: int) -> dict:
    competitions = event.get("competitions")
    _require(isinstance(competitions, list) and bool(competitions),
             f"events[{index}].competitions")
    competition = competitions[0]
    _require(isinstance(competition, dict), f"events[{index}].competitions[0]")
    return competition


def _check_event_skeleton(event: object, index: int, kind: str) -> dict:
    """Every event on a board must carry a status state, competitors and
    team abbreviations, whether or not a followed team plays in it (1A:
    schema drift fails loudly)."""
    _require(isinstance(event, dict), f"events[{index}]")
    competition = _competition_of(event, index)
    if kind == "scoreboard":
        status = event.get("status")
        state_path = f"events[{index}].status.type.state"
    else:
        status = competition.get("status")
        state_path = f"events[{index}].competitions[0].status.type.state"
    state = status.get("type", {}).get("state") if isinstance(status, dict) else None
    _require(state in ("pre", "in", "post"), state_path)
    competitors = competition.get("competitors")
    _require(isinstance(competitors, list) and len(competitors) >= 2,
             f"events[{index}].competitions[0].competitors")
    for position, entry in enumerate(competitors):
        team = entry.get("team") if isinstance(entry, dict) else None
        abbreviation = team.get("abbreviation") if isinstance(team, dict) else None
        _require(isinstance(abbreviation, str) and bool(abbreviation),
                 f"events[{index}].competitions[0].competitors[{position}].team.abbreviation")
    return competition


def _goals(event_id: str, competition: dict) -> list[dict]:
    details = competition.get("details")
    if not isinstance(details, list):
        return []
    goals = []
    for detail in details:
        if not isinstance(detail, dict) or detail.get("scoringPlay") is not True:
            continue
        clock = detail.get("clock")
        minute = clock.get("displayValue") if isinstance(clock, dict) else None
        athletes = detail.get("athletesInvolved")
        name = (athletes[0].get("displayName")
                if isinstance(athletes, list) and athletes and isinstance(athletes[0], dict)
                else None)
        team_ref = detail.get("team")
        team_id = str(team_ref.get("id")) if isinstance(team_ref, dict) and team_ref.get("id") is not None else None
        if not (_text(minute) and _text(name) and team_id):
            continue
        goals.append({
            "key": f"{event_id}:{_text(minute)}:{team_id}:{_text(name).split()[-1]}",
            "minute": _text(minute),
            "scorer": _text(name).split()[-1],
            "team_id": team_id,
            "own": detail.get("ownGoal") is True,
        })
    return goals


def _parse_game(event: dict, index: int, competition: dict, status: dict,
                team_obj: dict, preseason: bool) -> dict | None:
    """The followed team's game from one event, or None when it does not
    play in it. Score and date checks apply only to the matched event: the
    widget draws nothing from the others."""
    team_id = team_obj["team_id"]
    competitors = competition["competitors"]
    if not any(str(entry.get("team", {}).get("id")) == team_id for entry in competitors):
        return None
    event_id = event.get("id")
    _require(event_id is not None, f"events[{index}].id")
    state = status["type"]["state"]
    start = _epoch(event.get("date"))
    _require(start is not None, f"events[{index}].date")
    if state != "pre":
        for position, entry in enumerate(competitors):
            _require(_score_text(entry.get("score")) is not None,
                     f"events[{index}].competitions[0].competitors[{position}].score")
    sides = [_side(entry, team_id) for entry in competitors]
    if competitors[0].get("homeAway") == "home":
        home, away = sides[0], sides[1]
    else:
        away, home = sides[0], sides[1]
    goals = _goals(str(event_id), competition) if team_obj["sport"] == "soccer" else []
    second = None
    if team_obj["sport"] == "basketball":
        second = _first_broadcast(competition) or _first_broadcast(event)
    elif goals:
        # Document order is chronological; newest first, at most three.
        second = " · ".join(f"{g['scorer']} {g['minute']}" for g in list(reversed(goals))[:3])
    return {
        "id": str(event_id), "state": state, "start": start,
        "clock": _clock_text(team_obj["sport"], state, status, start),
        "second": second,
        "away": away, "home": home,
        "sport": team_obj["sport"], "league": team_obj["league"],
        "preseason": preseason,
        "goals": goals,
        "_venue": _venue(competition),
        "_network": _first_broadcast(competition) or _first_broadcast(event),
    }


def _first_broadcast(source: object) -> str | None:
    if isinstance(source, dict):
        broadcasts = source.get("broadcasts")
    else:
        broadcasts = None
    if isinstance(broadcasts, list) and broadcasts and isinstance(broadcasts[0], dict):
        names = broadcasts[0].get("names")
        if isinstance(names, list) and names:
            return _text(names[0])
    return None


def _venue(competition: dict) -> str | None:
    venue = competition.get("venue")
    if isinstance(venue, dict):
        return _text(venue.get("fullName"))
    return None


def _clock_text(sport: str, state: str, status: dict, start: float | None) -> str | None:
    if state == "pre" and start is not None:
        return _local_time(start)
    if sport == "basketball":
        detail = None
        if isinstance(status, dict) and isinstance(status.get("type"), dict):
            detail = _text(status["type"].get("shortDetail"))
        return detail.replace(" - ", " · ") if detail else None
    if state == "post":
        return "FT"
    return _text(status.get("displayClock")) if isinstance(status, dict) else None


class SportsScoresSource:
    source_id = "sports_scores"
    interval_seconds = IDLE_INTERVAL  # an instance attribute; poll() retunes it
    stale_after = 7200
    poll_timeout_seconds = 60  # two boards and a lookup at 10 s each, with room

    def __init__(
        self,
        fetch: Callable[[str, dict], tuple[int, dict, bytes]] | None = None,
        clock: Callable[[], float] | None = None,
        logo_dir=None,
        sleep: Callable[[float], None] | None = None,
        spawn: Callable[..., None] | None = None,
        teams: tuple[dict, ...] | None = None,
    ):
        # Lazy first contact: store dependencies only, read in poll().
        self._fetch = fetch if fetch is not None else _fetch
        self._clock = clock if clock is not None else time.time
        self._logo_dir = logo_dir
        self._sleep = sleep if sleep is not None else time.sleep
        self._spawn = spawn if spawn is not None else _spawn_thread
        self._prefetch_active = False
        self._prefetch_resume_at = 0.0
        self.interval_seconds = IDLE_INTERVAL
        self._teams = tuple(dict(team) for team in teams) if teams is not None else None
        self._requested_teams = self._teams
        self._settings_loaded = teams is not None
        self._generation = 0
        self._game_memory: dict[str, dict | None] = {t["key"]: None for t in (self._teams or ())}
        self._last: dict[str, dict | None] = {t["key"]: None for t in (self._teams or ())}
        self._next: dict[str, dict | None] = {t["key"]: None for t in (self._teams or ())}
        self._due: dict[str, float] = {t["key"]: 0.0 for t in (self._teams or ())}
        self._goal_keys: set[str] = set()
        self._final_ids: set[str] = set()
        self._final_seen: dict[str, float] = {}
        self._seeded: set[tuple[str, str]] = set()
        self._calendars: dict[tuple[str, str], list] = {}
        self._events: list[dict] = []
        self._failing_since: float | None = None
        self._failing_message: str | None = None

    @property
    def generation(self) -> int:
        return self._generation

    def reload_settings(self) -> int:
        self._requested_teams = sports_settings()
        self._settings_loaded = True
        self._generation += 1
        return self._generation

    def _reset_teams(self, teams: tuple[dict, ...]) -> None:
        self._teams = tuple(dict(team) for team in teams)
        self._game_memory = {t["key"]: None for t in self._teams}
        self._last = {t["key"]: None for t in self._teams}
        self._next = {t["key"]: None for t in self._teams}
        self._due = {t["key"]: 0.0 for t in self._teams}
        self._goal_keys.clear()
        self._final_ids.clear()
        self._final_seen.clear()
        self._seeded.clear()
        self._calendars.clear()
        self._events.clear()
        self._failing_since = None
        self._failing_message = None
        self._prefetch_resume_at = 0.0

    # --- poll ---

    def poll(self) -> dict:
        if not self._settings_loaded:
            self._requested_teams = sports_settings()
            self._settings_loaded = True
        if self._teams != self._requested_teams:
            self._reset_teams(self._requested_teams or ())
        if not self._teams:
            return {"kind": "error", "payload": {"message": "sports not configured"}}
        logo_dir = self._logo_dir if self._logo_dir is not None else data_dir() / "team-logos"
        live_leagues: set[tuple[str, str]] = set()
        result = self._poll_core(logo_dir, live_leagues)
        # The result is built and every event emitted before the prefetch is
        # even considered, and the prefetch itself runs on its own thread, so
        # a cold cache never delays scores or the failure clock (U34 review).
        self._start_prefetch(logo_dir)
        if self._prefetch_active:
            # The runner schedules the next poll from this value right after
            # poll() returns; without this an idle source waits 15 minutes to
            # resolve logos the download lands in about 2 (glass 2026-09-28).
            self.interval_seconds = min(self.interval_seconds, PREFETCH_REPOLL_SECONDS)
        return result

    def _start_prefetch(self, logo_dir) -> None:
        """The one-time logo download (owner, U34 review). With the completion
        marker on disk nothing runs and no request is made. Otherwise one
        paced sequence at a time runs off the poll path; after a failure it
        stays down for `PREFETCH_BACKOFF_SECONDS` and then resumes with only
        the still-missing logos."""
        if self._prefetch_active or (logo_dir / PREFETCH_MARKER).exists():
            return
        if self._clock() < self._prefetch_resume_at:
            return
        self._prefetch_active = True
        try:
            self._spawn(self._prefetch_run, logo_dir)
        except Exception:
            self._prefetch_active = False

    def _prefetch_run(self, logo_dir) -> None:
        """Both team lists, then one logo at a time, `PREFETCH_SPACING_SECONDS`
        apart (never concurrent, never a burst). Any failure stops the
        sequence and backs off; the marker is written only when every team of
        both followed leagues has a file. Never raises."""
        try:
            if self._prefetch_sequence(logo_dir):
                logo_dir.mkdir(parents=True, exist_ok=True)
                (logo_dir / PREFETCH_MARKER).write_text("complete\n")
            else:
                self._prefetch_resume_at = self._clock() + PREFETCH_BACKOFF_SECONDS
        except Exception:
            self._prefetch_resume_at = self._clock() + PREFETCH_BACKOFF_SECONDS
        finally:
            self._prefetch_active = False

    def _prefetch_sequence(self, logo_dir) -> bool:
        first = True

        def pause() -> None:
            nonlocal first
            if not first:
                self._sleep(PREFETCH_SPACING_SECONDS)
            first = False

        leagues = sorted({(t["sport"], t["league"]) for t in (self._teams or ())})
        todo: list[tuple[object, object]] = []
        for sport, league in leagues:
            pause()
            try:
                payload = self._get_json(f"{BASE}/{sport}/{league}/teams")
                sports = payload.get("sports")
                inner = sports[0].get("leagues") if isinstance(sports, list) and sports else None
                entries = inner[0].get("teams") if isinstance(inner, list) and inner else None
            except Exception:
                return False
            if not isinstance(entries, list):
                return False
            for entry in entries:
                team = entry.get("team") if isinstance(entry, dict) else None
                if not isinstance(team, dict) or team.get("id") is None:
                    continue
                path = logo_dir / f"{league}-{team['id']}.png"
                url = _logo_url(team)
                if not path.exists() and url:  # a team with no logo URL cannot be fetched
                    todo.append((url, path))
        for url, path in todo:
            pause()
            if not self._download_logo(url, path):
                return False
        return True

    def _poll_core(self, logo_dir, live_leagues: set) -> dict:
        now = self._clock()
        self._events = [e for e in self._events if now - e["at"] < EVENT_TTL_SECONDS]
        failures: list[str] = []
        parsed_now: dict[str, dict | None] = {}

        # 1. Today's board per league (one request per league, local date).
        for league_key in sorted({(t["sport"], t["league"]) for t in (self._teams or ())}):
            sport, league = league_key
            try:
                payload = self._get_json(f"{BASE}/{sport}/{league}/scoreboard")
                self._read_calendar(league_key, payload)
                live_leagues.add(league_key)
            except Exception as exc:
                failures.append(_message(exc))
                continue
            for team_obj in self._teams:
                if (team_obj["sport"], team_obj["league"]) != league_key:
                    continue
                try:
                    game = self._board_game(payload, team_obj)
                except _EspnError as exc:
                    failures.append(str(exc))
                    continue
                parsed_now[team_obj["key"]] = game
                if game is not None:
                    self._game_memory[team_obj["key"]] = game
                elif not self._holding(self._game_memory[team_obj["key"]], now):
                    # A pre/in game that left today's board is gone; a final
                    # stays in memory for its hold.
                    self._game_memory[team_obj["key"]] = None

        included = {t["key"]: self._included(t, now) for t in (self._teams or ())}

        # 2. Logos for every drawn team (failures are not read failures).
        logo_paths: dict[str, str | None] = {}
        for team_obj in self._teams:
            game = included[team_obj["key"]]
            if game is None:
                continue
            for side_entry in (game["home"], game["away"]):
                path = self._ensure_logo(game["league"], side_entry, logo_dir)
                logo_paths[f"{game['sport']}/{side_entry['team_id']}"] = path

        # 3. Seed on each league's first successful board, then emit.
        for team_obj in self._teams:
            self._emit(team_obj, parsed_now, logo_paths, now, live_leagues)

        # 4. Last and next lookups: first poll, then daily, retried on the
        # next poll after a failure, and forced after a final.
        for team_obj in self._teams:
            key = team_obj["key"]
            if now < self._due[key]:
                continue
            try:
                last, nxt = self._lookup(team_obj, now)
            except Exception as exc:
                failures.append(_message(exc))
                self._due[key] = now  # retry on the next poll
            else:
                self._last[key] = last
                self._next[key] = nxt
                self._due[key] = now + LOOKUP_EVERY

        # 5. Failure policy, cadence, and the event.
        if failures:
            if self._failing_since is None:
                self._failing_since = now
                self._failing_message = failures[0]
        else:
            self._failing_since = None
            self._failing_message = None
        live = self._any_live_window(included, now)
        self.interval_seconds = LIVE_INTERVAL if live else IDLE_INTERVAL
        if self._failing_since is not None and now - self._failing_since >= (FAIL_LIVE if live else FAIL_IDLE):
            return {"kind": "error", "payload": {"message": self._failing_message}}
        teams = []
        for team_obj in self._teams:
            key = team_obj["key"]
            game = included[key]
            teams.append({
                "key": key, "label": team_obj["label"], "sport": team_obj["sport"],
                "game": self._payload_game(game, logo_paths) if game is not None else None,
                "last": self._with_logo(self._last[key], logo_dir),
                "next": self._with_logo(self._next[key], logo_dir),
            })
        return {"kind": "update", "payload": {
            "failing_since": self._failing_since,
            "teams": teams,
            "events": [dict(e) for e in self._events],
        }}

    # --- reads ---

    def _get_json(self, url: str) -> dict:
        # No custom User-Agent: ESPN's API host 403s unknown UA strings
        # (live finding 2026-09-27); urllib's default passes. The logo CDN
        # is agnostic, so this source sends no UA at all.
        status, _headers, body = self._fetch(url, {})
        if status != 200:
            raise _EspnError(f"HTTP {status}")
        if len(body) > MAX_BODY_BYTES:
            raise _EspnError("response over 2 MB")
        try:
            data = json.loads(body)
        except (ValueError, UnicodeDecodeError) as exc:
            raise _EspnError("unreadable scoreboard JSON") from exc
        if not isinstance(data, dict):
            raise _EspnError("unreadable scoreboard JSON")
        return data

    def _read_calendar(self, league_key: tuple[str, str], payload: dict) -> None:
        leagues = payload.get("leagues")
        calendar = None
        if isinstance(leagues, list) and leagues and isinstance(leagues[0], dict):
            calendar = leagues[0].get("calendar")
        if isinstance(calendar, list):
            self._calendars[league_key] = calendar

    def _board_game(self, payload: dict, team_obj: dict) -> dict | None:
        events = payload.get("events") if isinstance(payload, dict) else None
        _require(isinstance(events, list), "events")
        for index, event in enumerate(events):
            competition = _check_event_skeleton(event, index, "scoreboard")
            game = _parse_game(event, index, competition, event.get("status"),
                               team_obj, preseason=False)
            if game is not None:
                return game
        return None

    def _lookup(self, team_obj: dict, now: float) -> tuple[dict | None, dict | None]:
        sport, league, team_id = team_obj["sport"], team_obj["league"], team_obj["team_id"]
        if sport == "basketball":
            games: list[dict] = []
            for seasontype in (1, 2, 3):
                url = f"{BASE}/{sport}/{league}/teams/{team_id}/schedule?seasontype={seasontype}"
                games.extend(self._schedule_games(self._get_json(url), team_obj,
                                                  preseason=seasontype == 1))
            return _latest_result(games), _soonest_next(games, now)
        url = f"{BASE}/{sport}/{league}/teams/{team_id}/schedule"
        last = _latest_result(self._schedule_games(self._get_json(url), team_obj,
                                                   preseason=False))
        return last, self._walk_next(team_obj, now)

    def _schedule_games(self, payload: dict, team_obj: dict,
                        preseason: bool) -> list[dict]:
        events = payload.get("events") if isinstance(payload, dict) else None
        _require(isinstance(events, list), "events")
        games = []
        for index, event in enumerate(events):
            competition = _check_event_skeleton(event, index, "schedule")
            game = _parse_game(event, index, competition, competition.get("status"),
                               team_obj, preseason=preseason)
            if game is not None:
                games.append(game)
        return games

    def _walk_next(self, team_obj: dict, now: float) -> dict | None:
        """MLS next fixture: the schedule lists completed games only, so walk
        the league calendar's match days (date-range queries return 400)."""
        calendar = self._calendars.get((team_obj["sport"], team_obj["league"]))
        if not isinstance(calendar, list):
            return None
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        requests = 0
        for day in calendar:
            if not isinstance(day, str) or day <= today:
                continue
            if requests >= CALENDAR_MAX_DAYS:
                break
            requests += 1
            # Live calendar entries carry a time suffix ("2026-10-10T00:30Z");
            # the dates= param is the bare YYYYMMDD date part.
            url = (f"{BASE}/{team_obj['sport']}/{team_obj['league']}/scoreboard"
                   f"?dates={day[:10].replace('-', '')}")
            game = self._board_game(self._get_json(url), team_obj)
            if game is not None:
                return self._next_view(game)
        return None

    # --- views ---

    @staticmethod
    def _next_view(game: dict) -> dict:
        us, other = ((game["home"], game["away"]) if game["home"]["followed"]
                     else (game["away"], game["home"]))
        return {
            "start": game["start"], "opponent": other["name"] or other["abbr"],
            "home": game["home"]["followed"], "venue": game["_venue"],
            "network": game["_network"], "preseason": game["preseason"],
            **_opponent_fields(game, us, other),
        }

    @staticmethod
    def _result_view(game: dict) -> dict:
        us, other = ((game["home"], game["away"]) if game["home"]["followed"]
                     else (game["away"], game["home"]))
        return {
            "result": _result(us["score"], other["score"]),
            "us": us["score"], "them": other["score"],
            "opponent": other["name"] or other["abbr"],
            "home": game["home"]["followed"], "start": game["start"],
            **_opponent_fields(game, us, other),
        }

    @staticmethod
    def _with_logo(view: dict | None, logo_dir) -> dict | None:
        """The view with `opponent_logo` resolved from the cache now, so a
        logo the prefetch lands after the daily lookup still shows."""
        if view is None:
            return None
        return {**view, "opponent_logo": _cached_logo(
            view.get("league"), view.get("opponent_id"), logo_dir)}

    def _payload_game(self, game: dict, logo_paths: dict) -> dict:
        def side(side_entry: dict) -> dict:
            return {
                "abbr": side_entry["abbr"], "name": side_entry["name"],
                "record": side_entry["record"], "score": side_entry["score"],
                "color": side_entry["color"],
                "logo": logo_paths.get(f"{game['sport']}/{side_entry['team_id']}"),
                "followed": side_entry["followed"],
            }
        return {
            "id": game["id"], "state": game["state"], "start": game["start"],
            "clock": game["clock"], "second": game["second"],
            "away": side(game["away"]), "home": side(game["home"]),
        }

    # --- per-poll state ---

    def _holding(self, game: dict | None, now: float) -> bool:
        return (game is not None and game["state"] == "post"
                and now - self._final_seen.setdefault(game["id"], now) < FINAL_HOLD)

    def _included(self, team_obj: dict, now: float) -> dict | None:
        """The game the widget draws: a live-window game (`LIVE_LEAD` before
        the start, not yet final) or a final inside its hold."""
        game = self._game_memory[team_obj["key"]]
        if game is None:
            return None
        if game["state"] in ("pre", "in"):
            if game["start"] is not None and game["start"] - LIVE_LEAD <= now:
                return game
            return None
        return game if self._holding(game, now) else None

    def _any_live_window(self, included: dict, now: float) -> bool:
        for team_obj in self._teams:
            game = included[team_obj["key"]]
            if game is not None and game["state"] in ("pre", "in"):
                return True
            nxt = self._next[team_obj["key"]]
            if (isinstance(nxt, dict) and isinstance(nxt.get("start"), (int, float))
                    and nxt["start"] - LIVE_LEAD <= now <= nxt["start"] + LIVE_LEAD):
                return True
        return False

    def _emit(self, team_obj: dict, parsed_now: dict, logo_paths: dict, now: float,
              live_leagues: set) -> None:
        key = team_obj["key"]
        league_key = (team_obj["sport"], team_obj["league"])
        game = parsed_now.get(key)
        if game is None or league_key not in live_leagues:
            return  # nothing fresh to compare against
        if league_key not in self._seeded:
            # The first successful board seeds both sets and emits nothing:
            # goals that happened before Studio started never toast.
            for goal in game["goals"]:
                self._goal_keys.add(goal["key"])
            if game["state"] == "post":
                self._final_ids.add(game["id"])
            self._seeded.add(league_key)
            return
        us, other = ((game["home"], game["away"]) if game["home"]["followed"]
                     else (game["away"], game["home"]))
        score_line = f"{team_obj['abbr']} {us['score']}, {other['abbr']} {other['score']}"
        if team_obj["goal_toasts"]:
            for goal in game["goals"]:
                if goal["key"] in self._goal_keys:
                    continue
                self._goal_keys.add(goal["key"])
                credited = us if goal["team_id"] == us["team_id"] else other
                lead = "Own goal" if goal["own"] else "GOAL"
                self._events.append({
                    "at": now, "kind": "goal", "team": key,
                    "text": f"{lead} · {goal['scorer']} {goal['minute']} · {score_line}",
                    "color": credited["color"],
                    "logo": logo_paths.get(f"{game['sport']}/{credited['team_id']}"),
                })
        if game["state"] == "post" and game["id"] not in self._final_ids:
            self._final_ids.add(game["id"])
            self._due[key] = now  # the schedule refresh happens on the next poll
            if team_obj["final_toasts"]:
                self._events.append({
                    "at": now, "kind": "final", "team": key,
                    "text": f"Final · {score_line}",
                    "color": us["color"],
                    "logo": logo_paths.get(f"{game['sport']}/{us['team_id']}"),
                })

    def _ensure_logo(self, league: str, side: dict, logo_dir) -> str | None:
        """Download a drawn team's logo PNG when it is not cached yet, and
        refuse bodies that are too big or not PNGs. Served path or None."""
        filename = f"{league}-{side['team_id']}.png"
        self._download_logo(side.get("_logo_url"), logo_dir / filename)
        return f"team-logos/{filename}" if (logo_dir / filename).exists() else None

    def _download_logo(self, url: object, path) -> bool:
        """One logo into `path`, only when the file is absent: a file on disk
        is never downloaded again, however old. Checks the PNG signature and
        `LOGO_MAX_BYTES`, writes atomically, never raises."""
        if path.exists():
            return True
        if not isinstance(url, str) or not url:
            return False
        try:
            status, _headers, body = self._fetch(url, {})
        except Exception:
            return False
        if (status == 200 and isinstance(body, bytes)
                and body.startswith(_PNG_SIGNATURE) and len(body) <= LOGO_MAX_BYTES):
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(path.name + ".tmp")
                tmp.write_bytes(body)
                tmp.replace(path)
            except OSError:
                pass
        return path.exists()


def _spawn_thread(target, *args) -> None:
    threading.Thread(target=target, args=args, daemon=True, name="sports-logo-prefetch").start()


def _cached_logo(league: object, team_id: object, logo_dir) -> str | None:
    if not isinstance(league, str) or not isinstance(team_id, str):
        return None
    filename = f"{league}-{team_id}.png"
    return f"team-logos/{filename}" if (logo_dir / filename).exists() else None


def _opponent_fields(game: dict, us: dict, other: dict) -> dict:
    """The opponent's mark and the two records for a last/next view. Records
    are hidden for a preseason game (its scoreboard records read 0-0), and
    the opponent's only when a scoreboard entry supplied it."""
    hidden = game["preseason"]
    return {
        "league": game["league"], "opponent_id": other["team_id"],
        "opponent_abbr": other["abbr"], "opponent_color": other["color"],
        "opponent_logo": None,
        "opponent_record": None if hidden else other["board_record"],
        "record": None if hidden else us["record"],
    }


def _result(us: str | None, them: str | None) -> str:
    try:
        if int(us) > int(them):
            return "W"
        if int(us) < int(them):
            return "L"
    except (TypeError, ValueError):
        pass
    return "D"


def _latest_result(games: list[dict]) -> dict | None:
    finals = [g for g in games if g["state"] == "post" and g["start"] is not None]
    if not finals:
        return None
    return SportsScoresSource._result_view(max(finals, key=lambda g: g["start"]))


def _soonest_next(games: list[dict], now: float) -> dict | None:
    upcoming = [g for g in games if g["state"] == "pre"
                and g["start"] is not None and g["start"] > now]
    if not upcoming:
        return None
    return SportsScoresSource._next_view(min(upcoming, key=lambda g: g["start"]))

"""Per-install preferences for external data sources.

The JSON file lives under the application data directory and is never part
of a release snapshot. No external source has a personal default.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from studio.runtime import data_dir

_LOCATION_RE = re.compile(r"\A-?\d+(?:\.\d+)?,-?\d+(?:\.\d+)?\Z")
_TEAM_KEYS = {"key", "label", "sport", "league", "team_id", "abbr", "goal_toasts", "final_toasts"}


def load_public_settings(path: Path | None = None) -> dict:
    path = path if path is not None else data_dir() / "source-settings.json"
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError, UnicodeError):
        return {}
    return value if isinstance(value, dict) else {}


def weather_settings(path: Path | None = None) -> tuple[str, str] | None:
    value = load_public_settings(path).get("weather")
    if not isinstance(value, dict):
        return None
    location, place = value.get("location"), value.get("place")
    if not isinstance(location, str) or not _LOCATION_RE.fullmatch(location):
        return None
    if not isinstance(place, str) or not place.strip() or len(place) > 80:
        return None
    latitude, longitude = (float(part) for part in location.split(","))
    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        return None
    return location, place.strip()


def sports_settings(path: Path | None = None) -> tuple[dict, ...]:
    value = load_public_settings(path).get("sports")
    if not isinstance(value, dict) or value.get("enabled") is not True:
        return ()
    teams = value.get("teams")
    if not isinstance(teams, list) or not teams or len(teams) > 32:
        return ()
    valid = []
    for team in teams:
        if not isinstance(team, dict) or set(team) != _TEAM_KEYS:
            return ()
        text_keys = ("key", "label", "sport", "league", "team_id", "abbr")
        if any(not isinstance(team.get(key), str) or not team[key].strip() for key in text_keys):
            return ()
        if not all(isinstance(team.get(key), bool) for key in ("goal_toasts", "final_toasts")):
            return ()
        if any(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", team[key]) is None for key in ("key", "sport", "league", "team_id", "abbr")):
            return ()
        if len(team["label"]) > 80:
            return ()
        valid.append(dict(team))
    if len({team["key"] for team in valid}) != len(valid):
        return ()
    return tuple(valid)


def usage_settings(path: Path | None = None) -> tuple[str, tuple[str, ...]] | None:
    value = load_public_settings(path).get("usage")
    if not isinstance(value, dict) or value.get("enabled") is not True:
        return None
    executable = value.get("executable", "quota-axi")
    providers = value.get("providers", ["codex", "claude"])
    if not isinstance(executable, str) or not executable.strip() or "\x00" in executable:
        return None
    if not isinstance(providers, list) or not providers or any(p not in ("codex", "claude") for p in providers):
        return None
    if len(set(providers)) != len(providers):
        return None
    return executable, tuple(providers)

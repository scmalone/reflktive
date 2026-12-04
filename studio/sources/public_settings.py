"""Per-install preferences for external data sources.

The JSON file lives under the application data directory and is never part
of a release snapshot. No external source has a personal default.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from studio.runtime import data_dir

_LOCATION_RE = re.compile(r"\A-?\d+(?:\.\d+)?,-?\d+(?:\.\d+)?\Z")
_TEAM_KEYS = {"key", "label", "sport", "league", "team_id", "abbr", "goal_toasts", "final_toasts"}


class InvalidPublicSettings(ValueError):
    """The saved settings file is malformed and must not be replaced."""


def validate_public_section(section: str, value: dict) -> bool:
    """Validate one UI-submitted section through the runtime readers."""
    if section not in {"weather", "sports", "usage"} or not isinstance(value, dict):
        return False
    allowed = {
        "weather": {"location", "place"},
        "sports": {"enabled", "teams"},
        "usage": {"enabled", "providers", "retain_executable"},
    }[section]
    if set(value) - allowed:
        return False
    if section == "usage" and "retain_executable" in value and not isinstance(value["retain_executable"], bool):
        return False
    try:
        with tempfile.TemporaryDirectory(prefix="reflktive-source-check-") as directory:
            path = Path(directory) / "source-settings.json"
            path.write_text(json.dumps({section: value}), encoding="utf-8")
            if section == "weather":
                return weather_settings(path) is not None
            if section == "sports":
                return value.get("enabled") is False or bool(sports_settings(path))
            return value.get("enabled") is False or usage_settings(path) is not None
    except (OSError, ValueError, TypeError):
        return False


def load_public_settings(path: Path | None = None) -> dict:
    path = path if path is not None else data_dir() / "source-settings.json"
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError, UnicodeError):
        return {}
    return value if isinstance(value, dict) else {}


def save_public_section(section: str, value: dict, path: Path | None = None) -> dict:
    """Atomically replace one validated section, preserving every sibling key."""
    target = path if path is not None else data_dir() / "source-settings.json"
    try:
        raw = target.read_bytes()
    except FileNotFoundError:
        current = {}
    except OSError as exc:
        raise InvalidPublicSettings("saved source settings could not be read") from exc
    else:
        try:
            current = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise InvalidPublicSettings("saved source settings are malformed") from exc
        if not isinstance(current, dict):
            raise InvalidPublicSettings("saved source settings are malformed")
    if not validate_public_section(section, value):
        raise ValueError("invalid source settings")
    updated = {**current, section: value}
    if section == "usage" and value.get("retain_executable") is True:
        updated[section] = {**current.get("usage", {}), **value}
        updated[section].pop("retain_executable", None)
    if section == "usage":
        updated[section].pop("retain_executable", None)
    target.parent.mkdir(parents=True, exist_ok=True)
    encoded = (json.dumps(updated, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, temporary = tempfile.mkstemp(prefix=".source-settings-", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return updated


def public_settings_summary(path: Path | None = None) -> dict:
    """Return source setup state without exposing local executable paths."""
    raw = load_public_settings(path)
    weather = weather_settings(path)
    sports = sports_settings(path)
    usage = usage_settings(path)
    weather_raw = raw.get("weather")
    sports_raw = raw.get("sports")
    usage_raw = raw.get("usage")
    return {
        "weather": {
            "configured": weather is not None,
            "place": weather[1] if weather else "",
            "location": weather[0] if weather else "",
        },
        "sports": {
            "enabled": bool(sports),
            "teams": list(sports),
            "configured": bool(sports),
            "incomplete": isinstance(sports_raw, dict) and sports_raw.get("enabled") is True and not sports,
        },
        "usage": {
            "enabled": usage is not None,
            "providers": list(usage[1]) if usage else [],
            "custom_executable": isinstance(usage_raw, dict) and usage_raw.get("executable", "quota-axi") != "quota-axi",
            "incomplete": isinstance(usage_raw, dict) and usage_raw.get("enabled") is True and usage is None,
        },
    }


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

"""Real weather source: Open-Meteo current conditions, at most hourly.

Non-commercial free tier, no API key; attribution lives in the project
README. The poll is injected (`fetch_json`) so tests feed it recorded JSON —
nothing here is live-validated by a builder; the owner does that against the
real API.

Location and display label come from local source-settings.json. Missing or
invalid settings leave weather unavailable without a network request.

Lean by contract: the widget prefers stale-but-real data over an empty card,
so a failed fetch reports an error event and keeps the last good payload
cached; the hourly guard (`last_good`, via the injected clock) returns the
cache without fetching inside the hour regardless of the runner's cadence.
"""
from __future__ import annotations

import json
import math
import time
import threading
import urllib.request
from datetime import date, datetime
from typing import Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Condition resolution lives in the U26 registry: the exact WMO map, the
# derived states, the best-guess ladder and `unavailable`.
from studio.weather_symbols import resolve_condition

from studio.sources.locale_photo import BUNDLED_CITIES, NEARBY_ART, LocalePhoto
from studio.sources.public_settings import weather_setup

_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_FETCH_TIMEOUT_SECONDS = 10
_HOURLY_SECONDS = 3600

# Open-Meteo returns wind_speed_10m in km/h by default; the contracted
# request shape fixes the query parameters, so the km/h → mph conversion
# happens here rather than via an extra `wind_speed_unit` parameter.
_KMH_TO_MPH = 0.621371


def _fetch_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=_FETCH_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def _forecast_url(location: str) -> str:
    latitude, longitude = (part.strip() for part in location.split(","))
    return (
        f"{_FORECAST_URL}?latitude={latitude}&longitude={longitude}"
        # U26 adds cloud_cover (the Overcast / Mostly cloudy split) and
        # is_day (the day/night scene variant) to the contracted fields.
        # S02 adds provider-backed current details used by the selected layout.
        "&current=temperature_2m,weather_code,wind_speed_10m,cloud_cover,is_day,apparent_temperature,relative_humidity_2m,uv_index"
        "&temperature_unit=fahrenheit"
        # U21 today's range. timezone=auto makes "today" the location's day;
        # without it Open-Meteo's daily block is the GMT day, which in the US
        # evening is already tomorrow.
        "&daily=weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset&forecast_days=5&timezone=auto"
    )


def _payload_from_report(report: dict, place: str = "Local weather") -> dict:
    current = report["current"]
    payload = {
        "provider": "open-meteo",
        "temperature": float(current["temperature_2m"]),
        # The resolved registry id (or "unavailable"); the card's condition
        # line and scene both key off it. The old `summary` string is gone.
        "condition": resolve_condition(
            current["weather_code"],
            cloud_cover=current.get("cloud_cover"),
            temperature_f=current["temperature_2m"],
            wind_mph=float(current["wind_speed_10m"]) * _KMH_TO_MPH,
        ),
        "is_day": bool(current.get("is_day", 1)),
        "wind_mph": round(float(current["wind_speed_10m"]) * _KMH_TO_MPH, 1),
        "place": place,
    }
    timezone = _iana_timezone(report.get("timezone"))
    forecast = _daily_forecast(report, current) if timezone is not None else []
    payload["forecast"] = forecast
    if timezone is not None:
        payload["timezone"] = timezone
        try:
            observed = datetime.fromisoformat(current.get("time", ""))
            payload["observed_at"] = observed.replace(tzinfo=ZoneInfo(timezone)).timestamp()
        except (TypeError, ValueError, OverflowError, OSError):
            pass
        daily = report.get("daily", {})
        sun_times = []
        if isinstance(daily, dict):
            times, rises, sets = (daily.get(key) for key in ("time", "sunrise", "sunset"))
            if all(isinstance(values, list) for values in (times, rises, sets)):
                for day, rise, setting in zip(times, rises, sets):
                    try:
                        rise_dt, set_dt = datetime.fromisoformat(rise), datetime.fromisoformat(setting)
                        if rise_dt.date().isoformat() != day or set_dt.date().isoformat() != day:
                            continue
                        sunrise = rise_dt.replace(tzinfo=ZoneInfo(timezone)).timestamp()
                        sunset = set_dt.replace(tzinfo=ZoneInfo(timezone)).timestamp()
                        if sunrise < sunset:
                            sun_times.append(dict(date=day, sunrise=sunrise, sunset=sunset))
                    except (TypeError, ValueError, OverflowError, OSError):
                        continue
        payload["sun_times"] = sun_times[:5]
        if forecast:
            # Legacy range keys must describe the same validated local day as
            # the first S02 forecast cell, never an unrelated provider index 0.
            payload["temp_hi"] = forecast[0]["high"]
            payload["temp_lo"] = forecast[0]["low"]
    else:
        # Older cached/provider shapes have no IANA timezone or forecast. Keep
        # their legacy range when finite, without claiming forecast validation.
        payload.update(_daily_range(report))
    for field, source_field in (
        ("feels_like", "apparent_temperature"),
        ("humidity_pct", "relative_humidity_2m"),
        ("uv_index", "uv_index"),
    ):
        value = _finite_number(current.get(source_field))
        if value is not None:
            payload[field] = value
    return payload


def _finite_number(value: object) -> float | None:
    """Return real finite provider numbers; absent and invalid readings vanish."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _iana_timezone(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError):
        return None
    return value


def _daily_forecast(report: dict, current: dict) -> list[dict]:
    """Build only complete, consecutive local-day forecast cells.

    Open-Meteo's timezone=auto response supplies dates in the location's
    timezone. Daily conditions use only WMO weather_code; S03 interprets their
    icons as daytime representations and no daily is_day value is invented.
    """
    daily = report.get("daily")
    if not isinstance(daily, dict):
        return []
    arrays = [daily.get(name) for name in (
        "time", "weather_code", "temperature_2m_max", "temperature_2m_min"
    )]
    if not all(isinstance(items, list) for items in arrays):
        return []
    times, codes, highs, lows = arrays
    current_time = current.get("time")
    try:
        current_date = date.fromisoformat(current_time[:10])
    except (TypeError, ValueError):
        return []
    forecast = []
    for index, (day, code, high_value, low_value) in enumerate(zip(times, codes, highs, lows)):
        try:
            parsed_day = date.fromisoformat(day)
        except (TypeError, ValueError):
            break
        expected_day = current_date.fromordinal(current_date.toordinal() + index)
        high = _finite_number(high_value)
        low = _finite_number(low_value)
        if (
            parsed_day != expected_day
            or high is None
            or low is None
            or not isinstance(code, int)
            or isinstance(code, bool)
        ):
            break
        forecast.append({
            "date": parsed_day.isoformat(),
            "condition": resolve_condition(
                code,
                cloud_cover=None,
                temperature_f=None,
                wind_mph=None,
            ),
            "high": high,
            "low": low,
        })
        if len(forecast) == 5:
            break
    return forecast


def _daily_range(report: dict) -> dict:
    """Finite legacy `temp_hi`/`temp_lo` for the no-timezone fallback only."""
    daily = report.get("daily")
    if not isinstance(daily, dict):
        return {}
    try:
        high = _finite_number(daily["temperature_2m_max"][0])
        low = _finite_number(daily["temperature_2m_min"][0])
    except (KeyError, IndexError, TypeError, ValueError):
        return {}
    if high is None or low is None:
        return {}
    return {"temp_hi": high, "temp_lo": low}


class OpenMeteoSource:
    source_id = "weather"
    wake_check_seconds = 30  # recheck wall-clock deadline promptly after Mac sleep
    interval_seconds = 3600  # at-most-hourly by design; the guard below holds
    stale_after = 7200       # it even when the runner polls more often

    def __init__(
        self,
        fetch_json: Callable[[str], dict] | None = None,
        clock: Callable[[], float] | None = None,
        location: str | None = None,
        place: str = "Local weather",
    ):
        self._fetch_json = fetch_json if fetch_json is not None else _fetch_json
        self._clock = clock if clock is not None else time.time
        self._configuration = (location, place) if location is not None else None
        self._configuration_loaded = location is not None
        self._photo_city = None
        self._photo = LocalePhoto()
        self._lock = threading.RLock()
        self._generation = 0
        self._last_good: float | None = None
        self._cached: dict | None = None

    @property
    def generation(self) -> int:
        return self._generation

    def reload_settings(self) -> int:
        with self._lock:
            self._configuration, self._photo_city = weather_setup()
            self._configuration_loaded = True
            self._last_good = None
            self._cached = None
            self._generation += 1
            return self._generation

    def poll(self) -> dict:
        with self._lock:
            if not self._configuration_loaded:
                self._configuration, self._photo_city = weather_setup()
                self._configuration_loaded = True
            configuration = self._configuration
            photo_city = self._photo_city
            generation = self._generation
        if configuration is None:
            return {"kind": "error", "payload": {"message": "weather not configured"}}
        location, place = configuration
        now = self._clock()
        with self._lock:
            if self._generation == generation and self._cached is not None and self._last_good is not None and now - self._last_good < _HOURLY_SECONDS:
                return {"kind": "update", "payload": dict(self._cached)}
        try:
            payload = _payload_from_report(self._fetch_json(_forecast_url(location)), place)
        except Exception:
            # Error event only: keep last_good and the cache so the next
            # attempt comes one cadence step later, and the widget keeps
            # showing the last real data under its error treatment.
            return {"kind": "error", "payload": {"message": "weather fetch failed"}}
        if photo_city:
            bundled = BUNDLED_CITIES.get(photo_city[1])
            if bundled:
                payload["bundled_locale"] = bundled
            elif (photo := self._photo.resolve(photo_city)):
                payload["locale_photo"] = photo
            elif (nearby := NEARBY_ART.get(photo_city[1])):
                payload["nearby_art"] = nearby
        with self._lock:
            if generation != self._generation:
                return {"kind": "error", "payload": {"message": "weather settings changed"}}
            self._last_good = now
            self._cached = payload
        return {"kind": "update", "payload": dict(payload)}

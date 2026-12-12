"""Fetch weather for the Mac's current municipality, independently of the editor."""
from __future__ import annotations

import math
import threading
import time

from studio.sources.device_location import probe_location
from studio.sources.locale_photo import BUNDLED_CITIES, NEARBY_ART, LocalePhoto
from studio.sources.public_settings import load_public_settings
from studio.sources.weather import _fetch_json, _forecast_url, _payload_from_report
from studio.sources.weather_places import search_places

_CATALOG = {
    ("austin", "TX"): ("Austin, Texas", 4671654),
    ("cedar park", "TX"): ("Cedar Park, Texas", 4679867),
    ("buda", "TX"): ("Buda, Texas", 4050880),
    ("chicago", "IL"): ("Chicago, Illinois", 4887398),
}
_REGIONS = {"Texas": "TX", "Illinois": "IL"}


def device_weather_preferences():
    value = load_public_settings().get("weather")
    if not isinstance(value, dict):
        return False, False
    return value.get("follow_device") is True, value.get("online_photo") is True


def _locale(value):
    """Discard invalid results and retain only a municipal identity and coarse point."""
    names = [value.get(key) for key in ("city", "region", "country")]
    if any(not isinstance(name, str) or len(name) > 80 for name in names):
        return None
    if not names[0].strip() or len(names[2]) != 2 or not names[2].isascii() or not names[2].isalpha():
        return None
    point = [value.get(key) for key in ("latitude", "longitude")]
    for coordinate, limit in zip(point, (90, 180), strict=True):
        if type(coordinate) not in (int, float) or not math.isfinite(coordinate) or abs(coordinate) > limit:
            return None
    return tuple(name.strip() for name in names), tuple(round(number, 1) for number in point)


def _photo_city(identity, point):
    city, region, country = identity
    queries = (f"{city}, {region}", city) if region else (city,)
    for query in queries:
        matches = []
        for result in search_places(query, include_identity=True):
            if result["city"].casefold() != city.casefold() or result["country_code"] != country:
                continue
            latitude, longitude = map(float, result["location"].split(","))
            if math.hypot(latitude - point[0], longitude - point[1]) < 0.25 and "photo_city" in result:
                matches.append(tuple(result["photo_city"]))
        if matches:
            return matches[0] if len(matches) == 1 else None
    return None


class DeviceWeatherSource:
    source_id = "device_weather"
    interval_seconds = 120
    wake_check_seconds = 15
    resample_on_wake = True
    poll_timeout_seconds = 240  # first-use helper build, consent, and provider requests
    stale_after = 900

    def __init__(self, locate=probe_location, fetch_weather=_fetch_json, find_city=_photo_city, clock=time.time):
        self._locate = locate
        self._fetch_weather = fetch_weather
        self._find_city = find_city
        self._clock = clock
        self._photo = LocalePhoto("weather-device-photo.json")
        self._lock = threading.Lock()
        self._enabled = False
        self._demand = False
        self._prompt = False
        self._generation = 0
        self._locale = None
        self._candidate = None
        self._cached = None
        self._fetched_at = 0
        self._photo_city = None
        self._online = False

    @property
    def generation(self):
        return self._generation

    def reload_settings(self, *, prompt=False):
        enabled, online = device_weather_preferences()
        with self._lock:
            self._enabled = enabled
            self._online = online
            self._prompt = enabled and (prompt or self._prompt)
            self._cached = None
            self._generation += 1

    def set_demand(self, demand):
        with self._lock:
            if self._demand == demand:
                return False
            self._demand = demand
            self._generation += 1
            return True

    def _error(self, reason):
        return {"kind": "error", "payload": {"message": reason}}

    def poll(self):
        with self._lock:
            active = self._enabled and self._demand
            if not active:
                self._locale = self._candidate = self._cached = self._photo_city = None
                return self._error("Device location is off" if not self._enabled else "No Automatic Weather widget is in use")
            generation = self._generation
            prompt = self._prompt
            self._prompt = False
            online = self._online

        fix = self._locate(prompt=prompt)
        sample = _locale(fix) if fix.get("status") == "located" else None
        if sample is None:
            self._locale = self._candidate = self._cached = self._photo_city = None
            return self._error({
                "permission_required": "Allow Reflktive Location in macOS to use device weather",
                "denied": "macOS location access is off",
                "helper_unavailable": "The macOS location helper could not be built",
            }.get(fix.get("status"), "Device location is temporarily unavailable"))
        if generation != self.generation:
            return self._error("Device location settings changed")

        identity, point = sample
        if self._locale and identity != self._locale[0] and identity != self._candidate:
            self._candidate = identity
            if self._cached is not None:
                return {"kind": "update", "payload": self._cached}
            return self._error("Confirming the new device locale")
        self._candidate = None
        if self._locale is None or identity != self._locale[0]:
            self._locale = sample
            self._cached = None
            self._photo_city = None

        now = self._clock()
        if self._cached is not None and now - self._fetched_at < 3600:
            return {"kind": "update", "payload": self._cached}
        try:
            coordinates = ",".join(str(number) for number in self._locale[1])
            place = ", ".join(part for part in identity[:2] if part)
            payload = _payload_from_report(self._fetch_weather(_forecast_url(coordinates)), place)
        except (OSError, ValueError, KeyError, TypeError):
            return self._error("Weather could not be fetched for the device locale")

        # Built-in art matches locally. An online image lookup may also
        # resolve the municipality's public ID, using its name only.
        if self._photo_city is None:
            city, region, country = identity
            if country == "US":
                self._photo_city = _CATALOG.get((city.casefold(), _REGIONS.get(region, region)))
            if online and self._photo_city is None:
                try:
                    self._photo_city = self._find_city(identity, self._locale[1])
                except (OSError, ValueError, KeyError, TypeError):
                    pass
        payload.update(locale_photo=None, bundled_locale=None, nearby_art=None, photo_city_id=None)
        if self._photo_city:
            city_id = self._photo_city[1]
            payload["bundled_locale"] = BUNDLED_CITIES.get(city_id)
            if online and not payload["bundled_locale"]:
                payload["locale_photo"] = self._photo.resolve(self._photo_city)
                if payload["locale_photo"]:
                    payload["photo_city_id"] = city_id
            if not payload["locale_photo"]:
                payload["nearby_art"] = NEARBY_ART.get(city_id)

        with self._lock:
            if generation != self._generation:
                return self._error("Device location settings changed")
            self._cached = payload
            self._fetched_at = now
        return {"kind": "update", "payload": payload}

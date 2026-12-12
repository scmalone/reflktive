"""Routes for data coming in: pushed events, source snapshots, source
settings (including the weather place search) and the automation rules.

All are loopback only. `/events` refuses any browser request, so a web page
cannot post to Studio; the settings routes accept only Studio's own page.
"""
from __future__ import annotations

import json

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response

from studio import web
from studio.events import InvalidEventError, event_from_dict
from studio.sources.device_weather import device_weather_preferences
from studio.sources.model import snapshot_to_dict
from studio.sources.weather_places import search_places
from studio.sources.locale_photo import cached_image
from studio.sources.public_settings import (
    InvalidPublicSettings,
    public_settings_summary,
    save_public_section,
    validate_public_section,
    weather_setup,
)

# POST /events body cap: the largest valid batch is 100 events of at most
# 16 KB payload each, so 4 MiB leaves room for envelopes and whitespace.
EVENTS_MAX_BODY_BYTES = 4 * 1024 * 1024
EVENTS_MAX_ITEMS = 100
SOURCE_SETTINGS_MAX_BYTES = 8192

# Settings section -> the source it configures.
SETTINGS_SOURCES = {"weather": "weather", "sports": "sports_scores", "usage": "ai_usage"}


def _event_items(body: object) -> list:
    if isinstance(body, dict) and set(body) == {"events"}:
        events = body["events"]
        if not isinstance(events, list):
            raise HTTPException(status_code=400, detail="events must be a list")
        if not events:
            raise HTTPException(status_code=400, detail="events must not be empty")
        if len(events) > EVENTS_MAX_ITEMS:
            raise HTTPException(status_code=400, detail=f"events must not exceed {EVENTS_MAX_ITEMS} items")
        return events
    if isinstance(body, dict):
        # Includes a dict that carries "events" plus other keys: it is
        # neither allowed form, and validation reports the unknown keys.
        return [body]
    raise HTTPException(status_code=400, detail='body must be one event object or {"events": [...]}')


def add_routes(app: FastAPI, *, registry, rules: list, rule_warnings: list) -> None:
    @app.post("/events")
    async def post_events(request: Request) -> dict:
        """Ingest events pushed by local agents and scripts. Loopback only."""
        web.require_loopback(request)
        # A web page in a local browser also arrives from 127.0.0.1, and its
        # POST carries an Origin header; local programs (curl, urllib, the
        # agent hooks) send none. Refuse before reading the body.
        if "origin" in request.headers:
            raise HTTPException(
                status_code=403,
                detail="browser-origin requests are refused; post from a local program",
            )
        too_large = HTTPException(
            status_code=413, detail=f"body must not exceed {EVENTS_MAX_BODY_BYTES} bytes"
        )
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > EVENTS_MAX_BODY_BYTES:
            raise too_large
        raw = await web.read_capped_body(request, EVENTS_MAX_BODY_BYTES, too_large)
        try:
            body = json.loads(raw)
        except Exception:
            raise HTTPException(status_code=400, detail="body is not valid JSON")
        items = _event_items(body)
        # Validate everything before ingesting anything: a batch with one bad
        # item must not leave partial state behind.
        now = registry.clock()
        parsed = []
        for index, item in enumerate(items):
            try:
                parsed.append(event_from_dict(item, now=now))
            except InvalidEventError as exc:
                raise HTTPException(status_code=400, detail=f"{index}: {exc}")
        for event in parsed:
            registry.ingest(event)
        return {"accepted": len(parsed)}

    @app.get("/sources")
    def get_sources(request: Request) -> dict:
        """Current snapshot of every known source. Loopback only."""
        web.require_loopback(request)
        return {
            "now": registry.clock(),
            "sources": {
                source_id: snapshot_to_dict(snapshot)
                for source_id, snapshot in registry.snapshots().items()
            },
        }

    @app.get("/source-settings")
    def get_source_settings(request: Request) -> dict:
        """Safe, local setup summary; never return a custom executable path."""
        web.require_loopback(request)
        return public_settings_summary()

    @app.get("/source-settings/weather/search")
    def search_weather_places(request: Request, q: str = "") -> dict:
        """Explicit, bounded Open-Meteo lookup for city names and postal codes."""
        web.require_loopback(request)
        web.require_browser_origin(request)
        query = q.strip()
        if not 2 <= len(query) <= 80:
            raise HTTPException(status_code=422, detail="enter a city or ZIP code")
        try:
            return {"matches": search_places(query)}
        except (OSError, TimeoutError, UnicodeError, ValueError, json.JSONDecodeError):
            raise HTTPException(status_code=502, detail="place lookup failed; enter coordinates instead")

    @app.get("/weather-photo/{key}")
    def weather_photo(key: str, request: Request) -> Response:
        web.require_loopback(request)
        _, city = weather_setup()
        image = cached_image(city[1], key) if city and len(key) == 64 else None
        if image is None:
            raise HTTPException(status_code=404)
        return Response(image, media_type="image/jpeg", headers={
            "Cache-Control": "private, no-store",
            "Cross-Origin-Resource-Policy": "same-origin",
            "X-Content-Type-Options": "nosniff",
        })

    @app.get("/device-weather-photo/{key}")
    def device_weather_photo(key: str, request: Request) -> Response:
        web.require_loopback(request)
        enabled, online = device_weather_preferences()
        snapshot = registry.snapshot("device_weather")
        city_id = snapshot.data.get("photo_city_id")
        image = (cached_image(city_id, key, "weather-device-photo.json")
                 if enabled and online and snapshot.state == "active" and not snapshot.expired
                 and type(city_id) is int and len(key) == 64 else None)
        if image is None:
            raise HTTPException(status_code=404)
        return Response(image, media_type="image/jpeg", headers={
            "Cache-Control": "private, no-store",
            "Cross-Origin-Resource-Policy": "same-origin",
            "X-Content-Type-Options": "nosniff",
        })

    @app.post("/source-settings/{section}")
    async def save_source_settings(section: str, request: Request) -> dict:
        """Save one bounded validated source section and wake only that poller."""
        web.require_loopback(request)
        web.require_browser_origin(request)
        if section not in SETTINGS_SOURCES:
            raise HTTPException(status_code=404, detail="source settings not found")
        declared = request.headers.get("content-length", "")
        try:
            if declared and int(declared) > SOURCE_SETTINGS_MAX_BYTES:
                raise HTTPException(status_code=413, detail="source settings are too large")
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid content length")
        too_large = HTTPException(status_code=413, detail="source settings are too large")
        raw = await web.read_capped_body(request, SOURCE_SETTINGS_MAX_BYTES, too_large)
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError):
            raise HTTPException(status_code=400, detail="invalid source settings")
        if not validate_public_section(section, value):
            raise HTTPException(status_code=422, detail="check the source settings and try again")
        source_id = SETTINGS_SOURCES[section]
        source = app.state.source_specs.get(source_id)
        wake_event = app.state.source_wake_events.get(source_id)
        if source is None or not callable(getattr(source, "reload_settings", None)):
            raise HTTPException(status_code=503, detail="this source is unavailable in the current run")
        prior_follow_device = device_weather_preferences()[0] if section == "weather" else False
        try:
            save_public_section(section, value)
        except InvalidPublicSettings:
            raise HTTPException(status_code=409, detail="saved source settings are malformed and were not changed")
        except OSError:
            raise HTTPException(status_code=500, detail="source settings could not be saved")
        generation = source.reload_settings()
        device = app.state.source_specs.get("device_weather") if section == "weather" else None
        if device is not None:
            device.reload_settings(prompt=value.get("follow_device") is True and not prior_follow_device)
            if value.get("follow_device") is not True:
                registry.ingest(event_from_dict({
                    "source_id": "device_weather", "kind": "error",
                    "payload": {"message": "Device location is off"},
                }, now=registry.clock()))
            device_wake = app.state.source_wake_events.get("device_weather")
            if device_wake is not None:
                device_wake.set()
        if wake_event is not None:
            wake_event.set()
        return {"saved": True, "source": source_id, "generation": generation}

    @app.get("/rules")
    def get_rules(request: Request) -> dict:
        """The automation rules Studio enforces on what renders. Loopback only."""
        web.require_loopback(request)
        return {"rules": rules, "warnings": list(rule_warnings)}

"""U15 acceptance: the real Open-Meteo weather source.

Recorded fixtures only — no test in this file reaches the network. The
recorded JSON below is the contract for the response shape; the owner
live-validates the parameter names against api.open-meteo.com.
"""

from studio.tests.source_preferences import WEATHER_LOCATION, WEATHER_PLACE
import pytest

from studio.sources import BUILTIN_SOURCES
from studio.sources.fixtures import demo_sources
from studio.sources.weather import OpenMeteoSource

KMH_TO_MPH = 0.621371

# Recorded Open-Meteo current-weather response (shape per its documented
# /v1/forecast response; wind_speed_10m defaults to km/h).
RECORDED = {
    "latitude": 30.2672,
    "longitude": -97.7431,
    "current": {
        "time": "2026-09-17T12:15",
        "temperature_2m": 66.2,
        "weather_code": 2,
        "wind_speed_10m": 9.7,
        "cloud_cover": 40,
        "is_day": 1,
    },
}

# Recorded synthetic-coordinate response shape for the S02 contract. Dates are
# the provider's local dates (not UTC), and daily weather_code intentionally
# stands alone: S03 displays these as daytime forecast icons.
FORECAST_REPORT = {
    # At 00:15 in Kiritimati it is still the previous UTC date. The forecast
    # must begin with this provider-local date.
    "timezone": "Pacific/Kiritimati",
    "current": {
        "time": "2026-10-02T00:15",
        "temperature_2m": 66.2,
        "weather_code": 2,
        "wind_speed_10m": 9.7,
        "cloud_cover": 40,
        "is_day": 0,
        "apparent_temperature": 64.8,
        "relative_humidity_2m": 71,
        "uv_index": 0.0,
    },
    "daily": {
        "time": ["2026-10-02", "2026-10-03", "2026-10-04", "2026-10-05", "2026-10-06"],
        "weather_code": [2, 61, 3, 0, 45],
        "temperature_2m_max": [72.0, 69.0, 66.0, 74.0, 70.0],
        "temperature_2m_min": [55.0, 51.0, 49.0, 54.0, 52.0],
    },
}


class Recorder:
    """fetch_json double: returns the scripted results, counts the calls."""

    def __init__(self, *results):
        self.results = list(results)
        self.urls: list[str] = []

    def __call__(self, url: str) -> dict:
        self.urls.append(url)
        result = self.results[len(self.urls) - 1]
        if isinstance(result, Exception):
            raise result
        return result


class StepClock:
    def __init__(self, now: float = 0.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def test_source_metadata_matches_the_packet():
    source = OpenMeteoSource(location=WEATHER_LOCATION, place=WEATHER_PLACE)
    assert source.source_id == "weather"
    assert source.interval_seconds == 3600
    assert source.stale_after == 7200


def test_recorded_fixture_poll_maps_to_the_weather_payload():
    fetch = Recorder(RECORDED)
    clock = StepClock(1000.0)
    result = OpenMeteoSource(fetch_json=fetch, clock=clock, location=WEATHER_LOCATION, place=WEATHER_PLACE).poll()

    assert result["kind"] == "update"
    payload = result["payload"]
    assert payload["temperature"] == 66.2
    # U26: the payload carries the resolved registry id and the day/night
    # flag; the old `summary` string is gone.
    assert payload["condition"] == "partly-cloudy"
    assert payload["is_day"] is True
    assert "summary" not in payload
    # Review fix: one decimal, so live data renders "6.0 mph" — the raw
    # conversion (6.0273…) would render unrounded on the card.
    assert payload["wind_mph"] == round(9.7 * KMH_TO_MPH, 1)
    assert payload["place"] == WEATHER_PLACE == "Sample City"

    (url,) = fetch.urls
    assert url.startswith("https://api.open-meteo.com/v1/forecast?")
    assert "latitude=0" in url
    assert "longitude=0" in url
    assert "current=temperature_2m,weather_code,wind_speed_10m,cloud_cover,is_day" in url
    assert "temperature_unit=fahrenheit" in url


def test_s02_forecast_payload_uses_five_provider_local_days_and_real_details(monkeypatch):
    """S02 adds local daily cells and optional current readings without
    claiming a daily night/day observation for S03's daytime icon rendering."""
    import studio.sources.weather as weather_module

    fetch = Recorder(FORECAST_REPORT)
    result = OpenMeteoSource(fetch_json=fetch, clock=StepClock(), location="1.8721,-157.4278", place=WEATHER_PLACE).poll()

    assert result["kind"] == "update"
    payload = result["payload"]
    assert len(payload.get("forecast", [])) == 5, (
        f"expected five forecast days, got {len(payload.get('forecast', []))}"
    )
    assert payload["timezone"] == "Pacific/Kiritimati"
    assert payload["forecast"] == [
        {"date": date, "condition": condition, "high": high, "low": low}
        for date, condition, high, low in [
            ("2026-10-02", "partly-cloudy", 72.0, 55.0),
            ("2026-10-03", "rain", 69.0, 51.0),
            ("2026-10-04", "overcast", 66.0, 49.0),
            ("2026-10-05", "clear", 74.0, 54.0),
            ("2026-10-06", "fog", 70.0, 52.0),
        ]
    ]
    assert payload["temp_hi"] == 72.0
    assert payload["temp_lo"] == 55.0
    assert payload["feels_like"] == 64.8
    assert payload["humidity_pct"] == 71
    assert payload["uv_index"] == 0.0
    assert all("is_day" not in day for day in payload["forecast"])

    (url,) = fetch.urls
    assert "latitude=1.8721" in url
    assert "longitude=-157.4278" in url
    assert "forecast_days=5" in url
    assert "timezone=auto" in url
    assert "daily=weather_code,temperature_2m_max,temperature_2m_min" in url
    assert "apparent_temperature" in url
    assert "relative_humidity_2m" in url
    assert "uv_index" in url


def test_optional_current_readings_are_omitted_when_absent_or_invalid():
    report = {
        **FORECAST_REPORT,
        "current": {
            **FORECAST_REPORT["current"],
            "apparent_temperature": float("nan"),
            "relative_humidity_2m": "unknown",
            "uv_index": None,
        },
    }
    payload = OpenMeteoSource(fetch_json=Recorder(report), clock=StepClock(), location=WEATHER_LOCATION, place=WEATHER_PLACE).poll()["payload"]
    assert not {"feels_like", "humidity_pct", "uv_index"} & payload.keys()


def test_short_or_malformed_daily_arrays_return_only_complete_local_days(monkeypatch):
    import studio.sources.weather as weather_module

    resolver_calls = []

    def record_resolver(code, **kwargs):
        resolver_calls.append((code, kwargs))
        return "resolved"

    monkeypatch.setattr(weather_module, "resolve_condition", record_resolver)
    report = {
        **FORECAST_REPORT,
        "daily": {
            "time": ["2026-10-02", "2026-10-03", "2026-10-04"],
            "weather_code": [2, 61, 3],
            "temperature_2m_max": [72, 69],
            "temperature_2m_min": [55, 51, 49],
        },
    }
    payload = OpenMeteoSource(fetch_json=Recorder(report), clock=StepClock(), location=WEATHER_LOCATION, place=WEATHER_PLACE).poll()["payload"]

    assert payload["forecast"] == [
        {"date": "2026-10-02", "condition": "resolved", "high": 72.0, "low": 55.0},
        {"date": "2026-10-03", "condition": "resolved", "high": 69.0, "low": 51.0},
    ]
    assert resolver_calls[1:] == [
        (2, {"cloud_cover": None, "temperature_f": None, "wind_mph": None}),
        (61, {"cloud_cover": None, "temperature_f": None, "wind_mph": None}),
    ]


def test_daily_gap_or_invalid_cell_does_not_fabricate_later_days():
    report = {
        **FORECAST_REPORT,
        "daily": {
            **FORECAST_REPORT["daily"],
            "time": ["2026-10-02", "2026-10-04", "2026-10-05"],
            "weather_code": [2, 3, 0],
            "temperature_2m_max": [72, 66, 74],
            "temperature_2m_min": [55, 49, 54],
        },
    }
    payload = OpenMeteoSource(fetch_json=Recorder(report), clock=StepClock(), location=WEATHER_LOCATION, place=WEATHER_PLACE).poll()["payload"]
    assert payload["forecast"] == [
        {"date": "2026-10-02", "condition": "partly-cloudy", "high": 72.0, "low": 55.0}
    ]


def test_s02_legacy_range_comes_only_from_validated_first_local_forecast_day():
    report = {
        **FORECAST_REPORT,
        "daily": {
            **FORECAST_REPORT["daily"],
            "time": ["2026-10-03", "2026-10-04"],
            "weather_code": [2, 3],
            "temperature_2m_max": [72, 66],
            "temperature_2m_min": [55, 49],
        },
    }
    payload = OpenMeteoSource(fetch_json=Recorder(report), clock=StepClock(), location=WEATHER_LOCATION, place=WEATHER_PLACE).poll()["payload"]

    assert payload["forecast"] == []
    assert "temp_hi" not in payload
    assert "temp_lo" not in payload


def test_s02_invalid_first_daily_temperature_does_not_leak_into_legacy_range():
    report = {
        **FORECAST_REPORT,
        "daily": {
            **FORECAST_REPORT["daily"],
            "temperature_2m_max": [float("nan"), 69, 66, 74, 70],
        },
    }
    payload = OpenMeteoSource(fetch_json=Recorder(report), clock=StepClock(), location=WEATHER_LOCATION, place=WEATHER_PLACE).poll()["payload"]

    assert payload["forecast"] == []
    assert "temp_hi" not in payload
    assert "temp_lo" not in payload


@pytest.mark.parametrize("weather_code", [None, True, 2.0, "2"])
def test_s02_invalid_daily_weather_code_cannot_create_a_forecast_cell(weather_code):
    report = {
        **FORECAST_REPORT,
        "daily": {
            **FORECAST_REPORT["daily"],
            "weather_code": [weather_code, 61, 3, 0, 45],
        },
    }
    payload = OpenMeteoSource(fetch_json=Recorder(report), clock=StepClock(), location=WEATHER_LOCATION, place=WEATHER_PLACE).poll()["payload"]

    assert payload["forecast"] == []
    assert "temp_hi" not in payload
    assert "temp_lo" not in payload


def test_legacy_no_timezone_shape_keeps_only_finite_today_range():
    report = {
        "current": {"temperature_2m": 66.2, "weather_code": 2, "wind_speed_10m": 9.7},
        "daily": {
            "temperature_2m_max": [70.4],
            "temperature_2m_min": [51.6],
        },
    }
    payload = OpenMeteoSource(fetch_json=Recorder(report), clock=StepClock(), location=WEATHER_LOCATION, place=WEATHER_PLACE).poll()["payload"]

    assert payload["forecast"] == []
    assert payload["temp_hi"] == 70.4
    assert payload["temp_lo"] == 51.6

    report["daily"]["temperature_2m_max"] = [float("nan")]
    payload = OpenMeteoSource(fetch_json=Recorder(report), clock=StepClock(), location=WEATHER_LOCATION, place=WEATHER_PLACE).poll()["payload"]
    assert "temp_hi" not in payload
    assert "temp_lo" not in payload


def test_wind_mph_is_rounded_to_one_decimal():
    """Review finding: the demo fixture's int winds hid that the payload
    carried the raw conversion — 9.7 km/h * 0.621371 = 6.0273… rendered
    as "6.0273 mph" on live data. The payload must carry one decimal."""
    result = OpenMeteoSource(fetch_json=Recorder(RECORDED), clock=StepClock(), location=WEATHER_LOCATION, place=WEATHER_PLACE).poll()
    assert result["payload"]["wind_mph"] == 6.0


def test_poll_within_the_hour_returns_cached_data_without_fetching():
    fetch = Recorder(RECORDED)
    clock = StepClock(1000.0)
    source = OpenMeteoSource(fetch_json=fetch, clock=clock, location=WEATHER_LOCATION, place=WEATHER_PLACE)

    first = source.poll()
    clock.now = 1000.0 + 3599.0
    second = source.poll()

    assert len(fetch.urls) == 1  # the second poll never fetched
    assert second == first
    assert second["kind"] == "update"
    assert second["payload"]["temperature"] == 66.2


def test_poll_at_or_after_the_hour_fetches_again():
    fetch = Recorder(RECORDED, RECORDED)
    clock = StepClock(1000.0)
    source = OpenMeteoSource(fetch_json=fetch, clock=clock, location=WEATHER_LOCATION, place=WEATHER_PLACE)

    source.poll()
    clock.now = 1000.0 + 3600.0
    second = source.poll()

    assert len(fetch.urls) == 2
    assert second["kind"] == "update"


def test_failed_fetch_ingests_the_error_event_without_updating_last_good():
    fetch = Recorder(RECORDED, ConnectionError("offline"), RECORDED)
    clock = StepClock(1000.0)
    source = OpenMeteoSource(fetch_json=fetch, clock=clock, location=WEATHER_LOCATION, place=WEATHER_PLACE)
    assert source.poll()["kind"] == "update"

    clock.now = 1000.0 + 3600.0
    failed = source.poll()
    assert failed == {
        "kind": "error",
        "payload": {"message": "weather fetch failed"},
    }

    # last_good stayed at the original success: one second later the source
    # fetches again instead of serving the cache until 2 * 3600 s.
    clock.now = 1000.0 + 3601.0
    source.poll()
    assert len(fetch.urls) == 3


def test_first_poll_failure_is_an_error_and_a_retry_fetches():
    fetch = Recorder(TimeoutError("timed out"), RECORDED)
    clock = StepClock(0.0)
    source = OpenMeteoSource(fetch_json=fetch, clock=clock, location=WEATHER_LOCATION, place=WEATHER_PLACE)

    assert source.poll() == {
        "kind": "error",
        "payload": {"message": "weather fetch failed"},
    }
    clock.now = 1.0
    assert source.poll()["kind"] == "update"
    assert len(fetch.urls) == 2


@pytest.mark.parametrize(
    "report",
    [
        {},  # no current block
        {"current": {}},  # missing every field
        {"current": {"temperature_2m": "hot", "weather_code": 0, "wind_speed_10m": 1}},
    ],
)
def test_malformed_report_ingests_the_error_event(report):
    fetch = Recorder(report, RECORDED)
    clock = StepClock(0.0)
    source = OpenMeteoSource(fetch_json=fetch, clock=clock, location=WEATHER_LOCATION, place=WEATHER_PLACE)

    assert source.poll() == {
        "kind": "error",
        "payload": {"message": "weather fetch failed"},
    }
    clock.now = 1.0
    assert source.poll()["kind"] == "update"


def test_unknown_weather_code_snaps_to_the_nearest_condition():
    """U26: no more "Unusual weather" — an undocumented code best-guesses to
    the nearest known code (4242 snaps to 99, T-storms with hail)."""
    report = {
        "current": {
            "time": "2026-09-17T12:15",
            "temperature_2m": 66.2,
            "weather_code": 4242,
            "wind_speed_10m": 9.7,
            "cloud_cover": 40,
            "is_day": 1,
        }
    }
    result = OpenMeteoSource(fetch_json=Recorder(report), clock=StepClock(), location=WEATHER_LOCATION, place=WEATHER_PLACE).poll()
    assert result["payload"]["condition"] == "thunderstorm-hail"


def test_malformed_weather_code_resolves_to_unavailable_not_an_error():
    """U26 lean rule: a garbage code is a condition that does not resolve,
    so the card shows Unavailable over the still-valid data lines, instead
    of the whole poll becoming an error event."""
    report = {
        "current": {"temperature_2m": 66.2, "weather_code": [0],
                    "wind_speed_10m": 9.7, "cloud_cover": 40, "is_day": 1}
    }
    result = OpenMeteoSource(fetch_json=Recorder(report), clock=StepClock(), location=WEATHER_LOCATION, place=WEATHER_PLACE).poll()
    assert result["kind"] == "update"
    assert result["payload"]["condition"] == "unavailable"
    assert result["payload"]["temperature"] == 66.2


def test_condition_resolution_comes_from_the_registry():
    """U26: the source module no longer carries its own WMO map; resolution
    is the registry's ladder."""
    import studio.sources.weather as weather_module
    from studio.weather_symbols import resolve_condition

    assert not hasattr(weather_module, "WEATHER_CODES")
    assert weather_module.resolve_condition is resolve_condition


def test_derived_states_resolve_in_the_source_payload():
    """A 97F clear report reads Hot; a -5F one reads Frigid (dry-sky codes
    only, resolved where the raw fields live)."""
    hot = {
        "current": {"temperature_2m": 97.5, "weather_code": 0,
                    "wind_speed_10m": 5.0, "cloud_cover": 5, "is_day": 1}
    }
    frigid = {
        "current": {"temperature_2m": -6.0, "weather_code": 1,
                    "wind_speed_10m": 5.0, "cloud_cover": 5, "is_day": 0}
    }
    hot_result = OpenMeteoSource(fetch_json=Recorder(hot), clock=StepClock(), location=WEATHER_LOCATION, place=WEATHER_PLACE).poll()
    frigid_result = OpenMeteoSource(fetch_json=Recorder(frigid), clock=StepClock(), location=WEATHER_LOCATION, place=WEATHER_PLACE).poll()
    assert hot_result["payload"]["condition"] == "hot"
    assert frigid_result["payload"]["condition"] == "frigid"
    assert frigid_result["payload"]["is_day"] is False


def test_open_meteo_source_is_the_registered_builtin_weather_source():
    """Red at base: BUILTIN_SOURCES was empty. The demo fixture and the real
    source share the "weather" id, so each list must carry it exactly once —
    main.py passes one list or the other, never both (`--demo-sources`)."""
    weather = [s for s in BUILTIN_SOURCES if s.source_id == "weather"]
    assert len(weather) == 1
    assert type(weather[0]).__name__ == "OpenMeteoSource"
    assert weather[0].interval_seconds == 3600


def test_demo_and_builtin_source_ids_are_unique_within_each_list():
    for group in (demo_sources(), BUILTIN_SOURCES):
        ids = [s.source_id for s in group]
        assert len(ids) == len(set(ids))

"""U26 acceptance: the weather condition registry and its resolution
ladder (`studio/weather_symbols.py`). Pure functions only — no network,
no source, no rendering."""
import pytest

from studio.weather_symbols import (
    LABELS,
    SCENES,
    TEXT_KEYWORDS,
    WMO_CONDITIONS,
    condition_label,
    resolve_condition,
    scene,
)

# Open-Meteo's documented current-weather codes (28), the contract's
# Tier-1 exact map.
DOCUMENTED_CODES = {
    0, 1, 2, 3, 45, 48, 51, 53, 55, 56, 57, 61, 63, 65, 66, 67,
    71, 73, 75, 77, 80, 81, 82, 85, 86, 95, 96, 99,
}


def test_registry_has_the_21_conditions_plus_unavailable():
    assert set(LABELS) == {
        "clear", "mostly-clear", "partly-cloudy", "mostly-cloudy", "overcast",
        "fog", "haze", "windy", "drizzle", "rain", "showers", "heavy-rain",
        "wintry-mix", "flurries", "snow", "heavy-snow", "thunderstorm",
        "thunderstorm-hail", "hot", "frigid", "unavailable",
    }
    assert len(LABELS) == 21


def test_wmo_map_covers_exactly_the_documented_codes():
    assert set(WMO_CONDITIONS) == DOCUMENTED_CODES
    assert len(WMO_CONDITIONS) == 28


@pytest.mark.parametrize(
    "code, expected",
    [
        (0, "clear"), (1, "mostly-clear"), (2, "partly-cloudy"),
        (45, "fog"), (48, "fog"),
        (51, "drizzle"), (53, "drizzle"), (55, "drizzle"),
        (56, "wintry-mix"), (57, "wintry-mix"),
        (61, "rain"), (63, "rain"), (65, "heavy-rain"),
        (66, "wintry-mix"), (67, "wintry-mix"),
        (71, "snow"), (73, "snow"), (75, "heavy-snow"), (77, "flurries"),
        (80, "showers"), (81, "showers"), (82, "heavy-rain"),
        (85, "snow"), (86, "heavy-snow"),
        (95, "thunderstorm"), (96, "thunderstorm-hail"), (99, "thunderstorm-hail"),
    ],
)
def test_exact_codes_resolve_to_their_condition(code, expected):
    assert resolve_condition(code) == expected


def test_code_3_splits_on_cloud_cover():
    assert resolve_condition(3, cloud_cover=85) == "overcast"
    assert resolve_condition(3, cloud_cover=100) == "overcast"
    assert resolve_condition(3, cloud_cover=84.9) == "mostly-cloudy"
    assert resolve_condition(3, cloud_cover=0) == "mostly-cloudy"


def test_code_3_with_missing_or_malformed_cover_leans_overcast():
    """WMO 3 means overcast; Mostly cloudy needs the cloud-cover evidence
    behind it, so a missing or malformed cover resolves Overcast."""
    assert resolve_condition(3, cloud_cover=None) == "overcast"
    assert resolve_condition(3, cloud_cover="cloudy") == "overcast"
    assert resolve_condition(3) == "overcast"


def test_derived_hot_and_frigid_on_dry_sky_codes():
    assert resolve_condition(0, temperature_f=95) == "hot"
    assert resolve_condition(0, temperature_f=94.9) == "clear"
    assert resolve_condition(1, temperature_f=120) == "hot"
    assert resolve_condition(0, temperature_f=0) == "frigid"
    assert resolve_condition(0, temperature_f=0.1) == "clear"
    assert resolve_condition(2, temperature_f=-40) == "frigid"


def test_derived_windy_on_dry_sky_codes():
    assert resolve_condition(0, wind_mph=25) == "windy"
    assert resolve_condition(0, wind_mph=24.9) == "clear"
    assert resolve_condition(3, cloud_cover=90, wind_mph=40) == "windy"


def test_temperature_states_outrank_windy():
    assert resolve_condition(0, temperature_f=97, wind_mph=40) == "hot"
    assert resolve_condition(0, temperature_f=-5, wind_mph=40) == "frigid"


def test_precip_codes_beat_derived_states():
    """Snow at 31F reads Snow; a 97F thunderstorm reads Thunderstorms."""
    assert resolve_condition(73, temperature_f=31) == "snow"
    assert resolve_condition(65, temperature_f=97) == "heavy-rain"
    assert resolve_condition(61, temperature_f=-10) == "rain"
    assert resolve_condition(95, wind_mph=60) == "thunderstorm"


def test_unknown_codes_snap_to_the_nearest_known_code():
    assert resolve_condition(62) == "rain"  # ties 61/63, lower code
    assert resolve_condition(64) == "rain"  # ties 63/65, lower code
    assert resolve_condition(84) == "snow"  # 85 is distance 1, 82 is 2
    assert resolve_condition(90) == "heavy-snow"  # 86 is 4, 95 is 5
    assert resolve_condition(4) == "overcast"  # snaps to 3, no cover -> overcast
    assert resolve_condition(50) == "drizzle"  # 51 is 1, 48 is 2


def test_snap_ties_take_the_lower_code():
    assert resolve_condition(69) == "wintry-mix"  # 67 and 71 both distance 2
    assert resolve_condition(74) == "snow"  # 73 and 75 both distance 1
    assert resolve_condition(59) == "wintry-mix"  # 57 and 61 both distance 2


def test_snap_examples_from_the_packet():
    assert resolve_condition(70) == "snow"  # 71 is 1, 67 is 3


def test_every_bolt_holds_long_enough_for_the_glass_tick():
    """A flash must hold bright >= 1.2 s so a 1 fps tick nearly always
    catches it (packet motion pin)."""
    for condition_id, entry in SCENES.items():
        for variant in ("day", "night"):
            if variant not in entry:
                continue
            for element in entry[variant].get("elements", ()):  # overlay-only nights
                if element.get("kind") == "bolt":
                    assert element["on"] >= 1.2, (condition_id, element)
                    assert element["dec"] >= 1.0, (condition_id, element)


def test_the_snapped_code_gets_the_full_code_rule():
    """A snap onto code 3 applies the cloud-cover split, and derived states
    apply on the snapped dry-sky code; a snapped precip code beats them."""
    assert resolve_condition(3) == "overcast"  # in-map path, no cover
    assert resolve_condition(7, temperature_f=97) == "hot"  # snaps to 3, dry sky
    assert resolve_condition(94, temperature_f=97) == "thunderstorm"  # snaps to 95


def test_text_returns_run_the_keyword_ladder():
    assert resolve_condition("t-storms with hail") == "thunderstorm-hail"
    assert resolve_condition("Thunderstorms") == "thunderstorm"
    assert resolve_condition("severe storm") == "thunderstorm"
    assert resolve_condition("Blizzard conditions") == "heavy-snow"
    assert resolve_condition("light snow") == "snow"
    assert resolve_condition("snow flurries") == "snow"
    assert resolve_condition("flurries about") == "snow"  # flurr without snow
    assert resolve_condition("sleet likely") == "wintry-mix"
    assert resolve_condition("freezing rain") == "wintry-mix"
    assert resolve_condition("light drizzle") == "drizzle"
    assert resolve_condition("rain showers") == "showers"
    assert resolve_condition("heavy rain") == "rain"
    assert resolve_condition("dense fog") == "fog"
    assert resolve_condition("patchy mist") == "fog"
    assert resolve_condition("wildfire haze") == "haze"
    assert resolve_condition("smoke") == "haze"
    assert resolve_condition("overcast") == "overcast"
    assert resolve_condition("partly cloudy") == "partly-cloudy"
    assert resolve_condition("clear") == "clear"
    assert resolve_condition("sunny") == "clear"
    assert resolve_condition("high winds") == "windy"
    assert resolve_condition("blustery winds") == "windy"


def test_text_ladder_first_match_wins_and_hail_beats_thunder():
    """Most specific first: 't-storms with hail' must not stop at the
    thunder keyword."""
    assert resolve_condition("thunderstorm with hail") == "thunderstorm-hail"
    order = [needle for needle, _ in TEXT_KEYWORDS]
    assert order.index("hail") < order.index("thunder")


def test_unmatched_text_and_malformed_codes_are_unavailable():
    assert resolve_condition("aurora borealis") == "unavailable"
    assert resolve_condition("") == "unavailable"
    assert resolve_condition(None) == "unavailable"
    assert resolve_condition(True) == "unavailable"
    assert resolve_condition([61]) == "unavailable"
    assert resolve_condition(61.0) == "unavailable"  # not an int: no keyword, no snap
    assert resolve_condition("42") == "unavailable"  # a numeric string is still text


def test_condition_label_day_and_night():
    assert condition_label("clear") == "Sunny"
    assert condition_label("clear", is_day=False) == "Clear"
    assert condition_label("mostly-clear") == "Mostly sunny"
    assert condition_label("mostly-clear", is_day=False) == "Mostly clear"
    assert condition_label("showers") == "Rain showers"
    assert condition_label("showers", is_day=False) == "Rain showers"
    assert condition_label("thunderstorm-hail") == "T-storms, hail"


def test_unknown_or_malformed_condition_ids_label_unavailable():
    assert condition_label("bogus") == "Unavailable"
    assert condition_label(None) == "Unavailable"
    assert condition_label(42) == "Unavailable"


def test_every_condition_has_a_scene_with_a_sky_text_mode_and_elements():
    for condition_id, entry in SCENES.items():
        assert set(LABELS) == set(SCENES), "registry and scenes must match"
        day = entry["day"]
        assert day["sky"].startswith("linear-gradient"), condition_id
        assert day["text"] in ("light", "dark"), condition_id
        for element in day["elements"]:
            assert "kind" in element, (condition_id, element)


def test_scene_night_variants():
    clear_day = scene("clear", is_day=True)
    clear_night = scene("clear", is_day=False)
    assert clear_day["sky"] != clear_night["sky"]
    kinds = {e["kind"] for e in clear_night["elements"]}
    assert kinds == {"moon", "stars"}

    # Precip conditions dim the day scene at night: same sky, elements and
    # text mode, plus the overlay fraction.
    rain_night = scene("rain", is_day=False)
    assert rain_night["sky"] == SCENES["rain"]["day"]["sky"]
    assert rain_night["elements"] == SCENES["rain"]["day"]["elements"]
    assert 0 < rain_night["overlay"] < 1

    # Derived states keep one styling: night renders the day scene.
    assert scene("hot", is_day=False) == scene("hot", is_day=True)
    assert scene("frigid", is_day=False) == scene("frigid", is_day=True)


def test_scene_unknown_or_malformed_id_is_none():
    assert scene("bogus") is None
    assert scene(None) is None
    assert scene(42) is None
    assert scene("unavailable", is_day=True)["sky"].startswith("linear-gradient")

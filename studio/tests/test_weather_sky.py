"""U36's procedural weather inputs and rendered scene contract."""

from pathlib import Path

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot
from studio.weather_symbols import cloud_count, sky_colors, sky_inputs
from studio.widget_specs import WIDGET_SPECS
from studio.widgets import widget_html


def _weather(data: dict) -> str:
    context = RenderContext(
        now=1790712000.0,
        sources={"weather": SourceSnapshot(
            source_id="weather", state="active", data=data, updated_at=1790711990.0,
        )},
    )
    return widget_html(Region(widget="weather"), context)


def test_sky_gradient_uses_hour_keys_and_cloud_dimming():
    assert sky_colors(0, False, 0, False) == ((8, 14, 38), (24, 34, 72))
    assert sky_colors(8, True, 0, False) == ((47, 128, 214), (150, 205, 245))
    assert sky_colors(19, True, 0, False) == ((70, 90, 150), (248, 148, 84))
    clear = sky_colors(12, True, 0, False)
    overcast = sky_colors(12, True, 100, False)
    assert clear != overcast
    assert overcast[0][2] < clear[0][2]
    assert sky_colors(14, False, 0, False) == sky_colors(0, False, 0, False)


def test_cloud_count_tracks_cover_and_rain():
    assert [cloud_count(cover, False) for cover in (0, 25, 50, 75, 100)] == [0, 4, 8, 12, 16]
    assert cloud_count(50, True) == 11
    assert cloud_count(100, True) == 16


def test_live_conditions_have_fallbacks_and_pushed_numeric_values_take_priority():
    assert sky_inputs("clear") == (5, "none", 0.0)
    assert sky_inputs("heavy-rain") == (95, "heavy", 1.0)
    assert sky_inputs("showers", cloud_cover=37, precipitation=0.0) == (37, "none", 0.0)
    assert sky_inputs("showers", cloud_cover=82, precipitation=2.5) == (82, "rain", 0.5)
    assert sky_inputs("fog", precipitation=0.0) == (75, "fog", 0.0)
    assert sky_inputs("haze", precipitation=0.0) == (45, "haze", 0.0)
    assert sky_inputs("unavailable") == (0, "none", 0.0)


def test_weather_opts_into_live_frames_and_renders_svg_procedural_sky():
    assert WIDGET_SPECS["weather"].animated is True
    html = _weather({"condition": "showers", "is_day": True, "temperature": 61,
                     "wind_mph": 12, "cloud_cover": 37, "precipitation": 2.5})
    assert 'class="weather-condition-icon"' in html
    assert 'class="weather-scene" data-condition="showers"' in html
    assert 'data-cloud-cover="37"' in html
    assert 'data-precipitation="rain"' in html
    assert html.count('class="weather-cloud weather-motion"') == 9
    assert 'class="weather-rain weather-motion"' in html
    assert "Date.now()" in html
    assert "<canvas" not in html


def test_unavailable_scene_is_static_and_keeps_the_data_lines():
    html = _weather({"condition": 42, "is_day": False, "temperature": 61,
                     "place": "Austin"})
    assert 'data-condition="unavailable"' in html
    assert 'class="weather-condition-icon"' in html
    assert 'class="temp">61<span class="unit">°' in html
    assert "weather-motion" not in html
    assert "Date.now()" not in html


def test_night_snow_conditions_keep_legible_text_and_fog_survives_dry_payload():
    for condition in ("snow", "flurries", "frigid"):
        html = _weather({"condition": condition, "is_day": False, "temperature": 19})
        assert 'data-night="true"' in html, condition
    for condition in ("fog", "haze"):
        html = _weather({"condition": condition, "is_day": True,
                         "precipitation": 0.0, "temperature": 61})
        assert 'class="weather-fog weather-motion"' in html, condition


def test_weather_keyframes_animate_only_transform_and_opacity():
    css = (Path(__file__).resolve().parents[2] / "studio/static/widgets.css").read_text()
    weather = css.split("/* U36 procedural sky */", 1)[1].split("/* U36 end */", 1)[0]
    import re
    blocks = re.findall(r"@keyframes\s+weather-[^{]+\{((?:[^{}]|\{[^{}]*\})*)\}", weather)
    assert blocks
    for block in blocks:
        properties = re.findall(r"(?:^|[;{}])\s*([a-z-]+)\s*:", block)
        assert properties and set(properties) <= {"transform", "translate", "opacity"}


def test_weather_motion_resets_without_visible_layer_jump():
    css = (Path(__file__).resolve().parents[2] / "studio/static/widgets.css").read_text()
    weather = css.split("/* U36 procedural sky */", 1)[1].split("/* U36 end */", 1)[0]
    assert "@keyframes weather-cloud-drift{from{transform:translateX(calc(-100cqw - 100%))}" in weather
    assert "to{transform:translateX(calc(100cqw + 100%))}" in weather
    for name in ("rain-drift", "snowfall", "fog-drift"):
        keyframe = weather.split(f"@keyframes weather-{name}", 1)[1].split("@keyframes", 1)[0]
        assert "0%,100%{transform:" in keyframe, name

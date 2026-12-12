"""Instrument 64-unit condition glyphs, independent of a browser."""

import math
import re
import xml.etree.ElementTree as ET

from studio.weather_icons import SUN_CONDITIONS, icon_svg
from studio.weather_symbols import LABELS


def _root(condition: str, is_day: bool) -> ET.Element:
    svg = ET.fromstring(icon_svg(condition, is_day))
    assert svg.tag == "{http://www.w3.org/2000/svg}svg"
    assert svg.attrib["viewBox"] == "0 0 64 64"
    assert svg.attrib["data-condition"] == condition
    return svg


def test_every_condition_has_a_distinct_valid_glyph_in_each_light_state():
    assert len(LABELS) == 21
    for is_day in (True, False):
        # Strip the per-condition attribute so only the artwork is compared.
        rendered = [re.sub(r' data-condition="[^"]*"', "", icon_svg(condition, is_day))
                    for condition in LABELS]
        assert len(set(rendered)) == len(LABELS)
        for condition in LABELS:
            _root(condition, is_day)


def test_night_swaps_only_glyphs_that_contain_a_sun():
    assert SUN_CONDITIONS == {
        "clear", "mostly-clear", "partly-cloudy", "mostly-cloudy",
        "haze", "showers",
    }
    for condition in LABELS:
        day = icon_svg(condition, True)
        night = icon_svg(condition, False)
        assert (day != night) == (condition in SUN_CONDITIONS)


def test_sun_rays_are_radial_with_a_gap_around_the_disc():
    root = _root("clear", True)
    ns = {"svg": "http://www.w3.org/2000/svg"}
    rays = root.findall(".//svg:line[@data-ray]", ns)
    assert len(rays) == 8
    for ray in rays:
        x1, y1 = float(ray.attrib["x1"]), float(ray.attrib["y1"])
        x2, y2 = float(ray.attrib["x2"]), float(ray.attrib["y2"])
        near = math.hypot(x1 - 32, y1 - 32)
        far = math.hypot(x2 - 32, y2 - 32)
        assert math.isclose(near, 15, abs_tol=0.02)
        assert math.isclose(far, 24, abs_tol=0.02)
        assert math.isclose((x1 - 32) * (y2 - 32), (y1 - 32) * (x2 - 32), abs_tol=0.02)


def test_unknown_condition_uses_static_unavailable_glyph():
    assert icon_svg("<script>", True) == icon_svg("unavailable", True)

import re
from pathlib import Path

import pytest

from studio.widget_specs import (
    WIDGET_KINDS,
    WIDGET_SPECS,
    default_settings,
    sanitize_settings,
    validate_setting,
)
from studio.tests.editor_source import editor_source

STUDIO_DIR = Path(__file__).resolve().parents[1]


def test_widget_kinds_match_the_console_palette_line():
    kinds = set(re.findall(r"'([a-z_]+)'", _app_js_list("WIDGET_KINDS")))
    assert kinds == set(WIDGET_KINDS)


def test_widget_specs_no_longer_define_the_retired_agent_kind():
    assert "agent" not in WIDGET_SPECS
    assert "agent" not in WIDGET_KINDS


def test_default_settings_fill_every_field_of_the_kind():
    assert default_settings("clock") == {
        "format": "12h",
        "style": "Standard",
        "showSeconds": True,
        "showDate": True,
        "label": "",
        "size": 100,
    }
    assert default_settings("weather") == {
        "label": "",
        "showWind": True, "animateCurrentIcon": False, "template": "Default", "animation": "Animated", "scenery": "Automatic",
    }
    assert default_settings("ai_usage") == {"label": "Usage", "pageSeconds": 10}
    assert default_settings("photo") == {}
    assert default_settings("not-a-widget") == {}


def test_validate_setting_accepts_boundary_and_exact_values():
    assert validate_setting("clock", "format", "24h") == "24h"
    assert validate_setting("clock", "showSeconds", False) is False
    assert validate_setting("clock", "showDate", True) is True
    assert validate_setting("weather", "label", "x" * 80) == "x" * 80
    assert validate_setting("weather", "showWind", False) is False


def test_ai_usage_percent_and_caption_are_dropped_by_u11():
    # Rings arrive through the render context now; the old settings keys
    # must not be settings of the kind anymore.
    with pytest.raises(ValueError, match="not a setting"):
        validate_setting("ai_usage", "percent", 42)
    with pytest.raises(ValueError, match="not a setting"):
        validate_setting("ai_usage", "caption", "Daily budget")




def test_validate_setting_rejects_unknown_keys_and_kinds():
    with pytest.raises(ValueError, match="not a setting"):
        validate_setting("clock", "nope", "x")
    with pytest.raises(ValueError, match="not a setting"):
        validate_setting("not-a-widget", "label", "x")


@pytest.mark.parametrize("value", [42, None, 3.5, True])
def test_validate_setting_rejects_non_text_values(value):
    with pytest.raises(ValueError):
        validate_setting("weather", "label", value)


def test_validate_setting_rejects_text_over_max_length():
    with pytest.raises(ValueError, match="80"):
        validate_setting("weather", "label", "x" * 81)


@pytest.mark.parametrize("value", ["bell\x07", "tab\t", "new\nline", "del\x7f"])
def test_validate_setting_rejects_control_characters(value):
    with pytest.raises(ValueError, match="control"):
        validate_setting("weather", "label", value)


@pytest.mark.parametrize("value", [1, 0, "true", None])
def test_validate_setting_rejects_non_booleans_for_weather(value):
    with pytest.raises(ValueError):
        validate_setting("weather", "showWind", value)


def test_sanitize_settings_replaces_an_untypable_value_with_the_default():
    settings = sanitize_settings("weather", {"label": 10**400})
    assert settings["label"] == default_settings("weather")["label"]


@pytest.mark.parametrize(
    "value", [True, False, "72", None, float("inf"), float("nan"), 10**400, -(10**400)]
)
def test_validate_setting_rejects_non_numbers_and_non_finite_values(value):
    with pytest.raises(ValueError):
        validate_setting("ai_usage", "percent", value)


@pytest.mark.parametrize(
    "kind, key, value",
    [
        ("weather", "showWind", "yes"),
        ("weather", "label", 12),
    ],
)
def test_validate_setting_rejects_out_of_range_numbers(kind, key, value):
    with pytest.raises(ValueError, match=key):
        validate_setting(kind, key, value)


def test_dropped_weather_setting_keys_sanitize_to_defaults():
    """The pre-U15 place/temperature/summary keys are gone: a scene file that
    still carries them migrates to the defaults (label, showWind)."""
    cleaned = sanitize_settings(
        "weather", {"place": "Paris", "temperature": 40, "summary": "Sunny", "label": "Home"}
    )
    assert cleaned == {"label": "Home", "showWind": True, "animateCurrentIcon": False, "template": "Default", "animation": "Animated", "scenery": "Automatic"}


@pytest.mark.parametrize("value", ["h24", "12", "", None, 12, True])
def test_validate_setting_rejects_values_outside_the_choices(value):
    with pytest.raises(ValueError):
        validate_setting("clock", "format", value)


@pytest.mark.parametrize("value", [1, 0, "true", None])
def test_validate_setting_rejects_non_booleans_for_clock(value):
    with pytest.raises(ValueError):
        validate_setting("clock", "showSeconds", value)


def test_sanitize_settings_drops_unknown_keys_and_fills_missing_ones():
    cleaned = sanitize_settings("clock", {"label": "Kitchen", "bogus": "x"})
    assert cleaned == {
        "format": "12h",
        "style": "Standard",
        "showSeconds": True,
        "showDate": True,
        "label": "Kitchen",
        "size": 100,
    }


def test_sanitize_settings_replaces_invalid_values_with_defaults():
    cleaned = sanitize_settings("clock", {"format": "h24", "showSeconds": 1, "label": 42})
    assert cleaned == default_settings("clock")


def test_sanitize_settings_with_a_non_dict_means_all_defaults():
    assert sanitize_settings("clock", None) == default_settings("clock")
    assert sanitize_settings("clock", "junk") == default_settings("clock")
    assert sanitize_settings("clock", 7) == default_settings("clock")


def test_sanitize_settings_of_an_unknown_kind_is_empty():
    assert sanitize_settings("mystery", {"anything": "goes"}) == {}


def test_sanitize_settings_migrates_dropped_ai_usage_keys_to_defaults():
    # A scene saved before U11 carries percent/caption; sanitize falls back
    # to the U11 defaults instead of keeping them.
    cleaned = sanitize_settings("ai_usage", {"percent": 42, "caption": "Daily budget"})
    assert cleaned == {"label": "Usage", "pageSeconds": 10}
    cleaned = sanitize_settings(
        "ai_usage", {"percent": 42, "caption": "x", "label": "Token burn"}
    )
    assert cleaned == {"label": "Token burn", "pageSeconds": 10}
def test_sessions_spec_binds_the_sessions_source():
    from studio.widget_specs import WIDGET_SPECS

    spec = WIDGET_SPECS["sessions"]
    assert spec.label == "Sessions"
    assert spec.source_id == "sessions"


def test_sessions_settings_fill_their_defaults():
    assert default_settings("sessions") == {"maxRows": 8, "endedTtlSeconds": 600}


@pytest.mark.parametrize("value", [1, 8, 20])
def test_sessions_max_rows_accepts_values_in_range(value):
    assert validate_setting("sessions", "maxRows", value) == value


@pytest.mark.parametrize("value", [0, 21, -1, "8", None])
def test_sessions_max_rows_rejects_values_out_of_range(value):
    with pytest.raises(ValueError):
        validate_setting("sessions", "maxRows", value)


@pytest.mark.parametrize("value", [0, 600, 3600.5])
def test_sessions_ended_ttl_accepts_values_in_range(value):
    assert validate_setting("sessions", "endedTtlSeconds", value) == value


@pytest.mark.parametrize("value", [-0.5, -1, "600", None])
def test_sessions_ended_ttl_rejects_values_out_of_range(value):
    with pytest.raises(ValueError):
        validate_setting("sessions", "endedTtlSeconds", value)


# --- U17: SettingField.pattern, the push_data spec, per-region binding ---
#
# New names are imported inside each test so that, on a base without them,
# each test fails on its own missing name instead of the whole file failing
# to collect.


def _add_patterned_kind(monkeypatch):
    from studio.widget_specs import SettingField, WidgetSpec

    field = SettingField("code", "Code", "text", "ab", max_length=4, pattern=r"[a-z]{2}")
    monkeypatch.setitem(
        WIDGET_SPECS, "patterned", WidgetSpec(kind="patterned", label="Patterned", settings=(field,))
    )


def test_text_setting_pattern_must_match_the_whole_value(monkeypatch):
    # The pattern has no anchors on purpose: validate_setting uses
    # re.fullmatch, so "abc" is rejected even though "ab" matches inside it.
    _add_patterned_kind(monkeypatch)
    assert validate_setting("patterned", "code", "zz") == "zz"
    for value in ["abc", "a", "a1", " ab", ""]:
        with pytest.raises(ValueError, match="pattern"):
            validate_setting("patterned", "code", value)


def test_text_setting_pattern_runs_after_the_length_and_control_checks(monkeypatch):
    _add_patterned_kind(monkeypatch)
    with pytest.raises(ValueError, match="maximum length of 4"):
        validate_setting("patterned", "code", "abcde")
    with pytest.raises(ValueError, match="control"):
        validate_setting("patterned", "code", "a\x07")


def test_setting_field_pattern_defaults_to_none():
    from studio.widget_specs import SettingField

    assert SettingField("label", "Label", "text", "x").pattern is None
    unpatterned = [
        f.pattern
        for kind, spec in WIDGET_SPECS.items()
        if kind not in ("push_data", "system_health")  # the two patterned kinds
        for f in spec.settings
    ]
    assert set(unpatterned) == {None}


def test_push_data_spec_binds_push_datasets_through_its_dataset_setting():
    spec = WIDGET_SPECS["push_data"]
    assert spec.label == "Push data"
    assert spec.source_id == "push:"
    assert spec.source_setting == "dataset"
    assert [f.key for f in spec.settings] == ["dataset", "title", "keys", "maxRows"]


def test_push_data_settings_fill_their_defaults():
    assert default_settings("push_data") == {"dataset": "main", "title": "", "keys": "", "maxRows": 6}


def test_push_data_setting_types_bounds_and_pattern():
    fields = {f.key: f for f in WIDGET_SPECS["push_data"].settings}
    dataset = fields["dataset"]
    assert (dataset.type, dataset.max_length, dataset.pattern) == (
        "text", 64, r"^[a-z0-9][a-z0-9_.:-]{0,63}$"
    )
    assert (fields["title"].type, fields["title"].max_length) == ("text", 80)
    assert (fields["keys"].type, fields["keys"].max_length) == ("text", 200)
    rows = fields["maxRows"]
    assert (rows.type, rows.minimum, rows.maximum) == ("number", 1, 12)


@pytest.mark.parametrize("value", ["main", "extra", "a", "0", "cpu.temp", "team:build-1", "a" * 64])
def test_push_data_dataset_accepts_valid_names(value):
    assert validate_setting("push_data", "dataset", value) == value


@pytest.mark.parametrize("value", ["", "Main", "-lead", ".x", "has space", "slash/no", "é", "a" * 65])
def test_push_data_dataset_rejects_invalid_names(value):
    # The match keeps this red on a base without the kind, where the error
    # would be "not a setting of widget kind" instead.
    with pytest.raises(ValueError, match="pattern|maximum length of 64"):
        validate_setting("push_data", "dataset", value)


def test_push_data_title_and_keys_have_their_own_length_limits():
    assert validate_setting("push_data", "title", "t" * 80) == "t" * 80
    assert validate_setting("push_data", "keys", "k" * 200) == "k" * 200
    with pytest.raises(ValueError, match="maximum length of 80"):
        validate_setting("push_data", "title", "t" * 81)
    with pytest.raises(ValueError, match="maximum length of 200"):
        validate_setting("push_data", "keys", "k" * 201)


@pytest.mark.parametrize("value", [1, 6, 12])
def test_push_data_max_rows_accepts_values_in_range(value):
    assert validate_setting("push_data", "maxRows", value) == value


@pytest.mark.parametrize("value", [0, 13, "6", None])
def test_push_data_max_rows_rejects_values_out_of_range(value):
    with pytest.raises(ValueError, match="at least|at most|expects a number"):
        validate_setting("push_data", "maxRows", value)


def test_bound_source_id_is_none_for_an_unknown_kind():
    from studio.widget_specs import bound_source_id

    assert bound_source_id("mystery", {}) is None


def test_bound_source_id_is_none_for_an_unbound_kind():
    from studio.widget_specs import bound_source_id

    assert bound_source_id("clock", {"label": "x"}) is None
    assert bound_source_id("photo", {}) is None


def test_bound_source_id_is_the_static_source_id_for_every_static_kind():
    from studio.widget_specs import bound_source_id

    static = {kind: spec for kind, spec in WIDGET_SPECS.items() if spec.source_setting is None}
    assert {"weather", "ai_usage", "sessions"} <= set(static)
    for kind, spec in static.items():
        assert bound_source_id(kind, {"dataset": "ignored"}) == spec.source_id


def test_bound_source_id_for_push_data_defaults_to_push_main():
    from studio.widget_specs import bound_source_id

    assert bound_source_id("push_data", {}) == "push:main"


def test_bound_source_id_for_push_data_follows_a_custom_dataset():
    from studio.widget_specs import bound_source_id

    assert bound_source_id("push_data", {"dataset": "extra"}) == "push:extra"
    assert bound_source_id("push_data", {"dataset": "cpu.temp", "title": "x"}) == "push:cpu.temp"


@pytest.mark.parametrize("settings", [None, "junk", 7, ["extra"]])
def test_bound_source_id_for_push_data_ignores_non_dict_settings(settings):
    from studio.widget_specs import bound_source_id

    assert bound_source_id("push_data", settings) == "push:main"


@pytest.mark.parametrize("value", ["", "Bad Name", 5, None])
def test_bound_source_id_for_push_data_is_none_for_an_empty_or_invalid_value(value):
    from studio.widget_specs import bound_source_id

    assert bound_source_id("push_data", {"dataset": value}) is None


# --- U17: Console parity (editor lists vs the server) ---


def _app_js_list(name: str) -> str:
    """The source text of `const <name> = ...;` in the editor."""
    source = editor_source()
    match = re.search(rf"^const {name} = (.*?);$", source, re.S | re.M)
    assert match is not None, f"const {name} not found in the editor source"
    return match.group(1)


def test_console_fallback_capable_matches_the_server_set():
    # Replaces U5's literal pin. The Console array is kept by hand because
    # /widget-specs does not carry source ids; this test is what keeps it in
    # step (on base it failed: 'sessions' was missing since U12).
    from studio.scene import FALLBACK_CAPABLE

    console = re.findall(r"'([a-z_]+)'", _app_js_list("FALLBACK_CAPABLE"))
    assert len(console) == len(set(console)), f"duplicate kinds: {console}"
    assert set(console) == set(FALLBACK_CAPABLE)


# U22 consumer names: the Console deliberately diverges from the server's
# spec labels for these kinds (owner-accepted F Showcase 2 language); every
# other kind keeps the spec label.
CONSUMER_LABEL_OVERRIDES = {"push_data": "My data", "video_stream": "Live stream", "plugin": "Plugin"}


def test_console_widget_kinds_each_have_a_consumer_label():
    # U22: the grouped palette is gone (one flat strip built from
    # WIDGET_KINDS), so the parity check is labels-only: every kind carries
    # its consumer label, overridden or spec-sourced.
    kinds = re.findall(r"'([a-z_]+)'", _app_js_list("WIDGET_KINDS"))
    labels = dict(re.findall(r"([a-z_]+): '([^']*)'", _app_js_list("WIDGET_LABELS")))
    assert set(kinds) == set(WIDGET_KINDS)
    assert "const PALETTE_GROUPS" not in editor_source()
    for kind in kinds:
        expected = CONSUMER_LABEL_OVERRIDES.get(kind, WIDGET_SPECS[kind].label)
        assert labels.get(kind) == expected, f"{kind} label"


# --- S06: Add Widget browser catalog parity ---


def _widget_info_entries() -> dict[str, dict[str, str]]:
    entries = {}
    for line in _app_js_list("WIDGET_INFO").splitlines():
        match = re.match(r"\s*([a-z_]+): \{(.*)\},?\s*$", line)
        if match:
            fields = dict(re.findall(r"(\w+): '((?:[^'\\]|\\.)*)'", match.group(2)))
            entries[match.group(1)] = fields
    return entries


def test_console_widget_info_covers_every_built_in_kind_once():
    # The Add Widget browser groups and describes kinds from this hand-kept
    # map (/widget-specs carries neither); a kind added on the server without
    # an entry would render as a template kind with the wrong purpose.
    entries = _widget_info_entries()
    assert set(entries) == set(WIDGET_KINDS)
    groups = set(re.findall(r"'([A-Za-z]+)'", _app_js_list("BROWSER_GROUPS")))
    for kind, fields in entries.items():
        assert fields.get("group") in groups, f"{kind} group"
        assert fields.get("purpose") and fields.get("needs"), f"{kind} purpose/needs"


def test_console_widget_info_source_ids_match_the_server():
    # The inspector's source row looks the region's source up by this id.
    entries = _widget_info_entries()
    for kind in WIDGET_KINDS:
        server = WIDGET_SPECS[kind].source_id
        assert entries[kind].get("sourceId") == server, f"{kind} source id"

import json

from studio.spec_payload import widget_specs_payload
from studio.widget_specs import WIDGET_SPECS

NO_SETTINGS_KINDS = ("photo", "video", "video_stream", "plugin")

# The exact attribute set the Console form is built from. Anything else on
# SettingField or WidgetSpec must not leak into the payload.
SETTING_ATTRIBUTES = {"key", "label", "type", "default", "choices",
                      "minimum", "maximum", "maxLength"}


def widgets_by_kind() -> dict:
    return {w["kind"]: w for w in widget_specs_payload()["widgets"]}


def test_payload_is_json_serializable_with_widgets_and_sample_photos():
    payload = widget_specs_payload()
    assert set(payload) == {"widgets", "photos"}
    assert len(payload["photos"]) == 9
    assert payload["photos"][0] == {"file": "sample-photos/nature-mountain-lake.jpg", "label": "Mountain lake"}
    assert json.dumps(payload)


def test_payload_lists_every_kind_in_palette_order_with_labels():
    payload = widget_specs_payload()
    assert [w["kind"] for w in payload["widgets"]] == list(WIDGET_SPECS)
    assert [w["label"] for w in payload["widgets"]] == [
        spec.label for spec in WIDGET_SPECS.values()
    ]


def test_every_setting_serializes_the_documented_attributes_exactly():
    by_kind = widgets_by_kind()
    for kind, spec in WIDGET_SPECS.items():
        fields = by_kind[kind]["settings"]
        assert [f["key"] for f in fields] == [f.key for f in spec.settings]
        for out, field in zip(fields, spec.settings):
            assert set(out) == SETTING_ATTRIBUTES
            assert out["label"] == field.label
            assert out["type"] == field.type
            assert out["default"] == field.default
            assert out["choices"] == list(field.choices)
            assert out["minimum"] == field.minimum
            assert out["maximum"] == field.maximum
            assert out["maxLength"] == field.max_length


def test_kinds_without_settings_serialize_an_empty_list():
    by_kind = widgets_by_kind()
    for kind in NO_SETTINGS_KINDS:
        assert by_kind[kind]["settings"] == []


def test_clock_fields_carry_the_bounds_the_form_renders():
    clock = {f["key"]: f for f in widgets_by_kind()["clock"]["settings"]}
    assert clock["format"]["choices"] == ["12h", "24h"]
    assert clock["format"]["default"] == "12h"
    assert clock["showSeconds"]["type"] == "boolean"
    assert clock["showDate"]["type"] == "boolean"
    assert clock["label"]["type"] == "text"
    assert clock["label"]["maxLength"] == 80


def test_ai_usage_payload_carries_the_label_and_u21_page_seconds():
    settings = widgets_by_kind()["ai_usage"]["settings"]
    assert [f["key"] for f in settings] == ["label", "pageSeconds"]
    assert settings[0]["type"] == "text"
    assert settings[0]["default"] == "Usage"

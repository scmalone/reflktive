import pytest
from studio.scene import Scene
from studio.ops import apply_op, InvalidOpError


def test_set_widget_updates_only_target_region():
    scene = Scene.default()
    new_scene = apply_op(scene, {"type": "setWidget", "region": 0, "widget": "clock"})
    assert new_scene.regions[0].widget == "clock"
    assert new_scene.regions[1] is None
    assert scene.regions[0] is None  # original untouched


def test_set_size_mode():
    scene = Scene.default()
    new_scene = apply_op(scene, {"type": "setSizeMode", "region": 1, "sizeMode": "stretch"})
    assert new_scene.regions[1].sizeMode == "stretch"


def test_set_align_h_and_v():
    scene = Scene.default()
    scene = apply_op(scene, {"type": "setAlignH", "region": 0, "alignH": "start"})
    scene = apply_op(scene, {"type": "setAlignV", "region": 0, "alignV": "end"})
    assert scene.regions[0].alignH == "start"
    assert scene.regions[0].alignV == "end"


def test_set_photo_index():
    scene = Scene.default()
    new_scene = apply_op(scene, {"type": "setPhotoIndex", "region": 1, "photoIndex": 2})
    assert new_scene.regions[1].photoIndex == 2


def test_set_split_orientation():
    scene = Scene.default()
    new_scene = apply_op(scene, {"type": "setSplitOrientation", "orientation": "vertical"})
    assert new_scene.split.orientation == "vertical"
    with pytest.raises(InvalidOpError):
        apply_op(scene, {"type": "setSplitOrientation", "orientation": "horizontal"})


def test_set_split_percent_is_clamped():
    scene = Scene.default()
    with pytest.raises(InvalidOpError):
        apply_op(scene, {"type": "setSplitPercent", "percent": 95})
    new_scene = apply_op(scene, {"type": "setSplitPercent", "percent": 40})
    assert new_scene.split.percent == 40
    assert apply_op(scene, {"type": "setSplitPercent", "percent": 50}).split.percent == 50


def test_set_layout_split_keeps_left_and_full_needs_a_keep_choice():
    scene = apply_op(Scene.default(), {"type": "dropWidget", "widget": "clock", "target": "center"})
    split = apply_op(scene, {"type": "setLayout", "layout": "split", "keep": "left"})
    assert split.layout == "split"
    assert split.regions[0].widget == "clock"
    assert split.regions[1] is None
    # One occupied side needs no keep choice.
    full = apply_op(split, {"type": "setLayout", "layout": "full"})
    assert full.layout == "full"
    assert full.regions[0].widget == "clock"
    both = apply_op(split, {"type": "dropWidget", "widget": "photo", "target": "right"})
    with pytest.raises(InvalidOpError):
        apply_op(both, {"type": "setLayout", "layout": "full"})
    kept = apply_op(both, {"type": "setLayout", "layout": "full", "keep": "right"})
    assert kept.regions[0].widget == "photo"


def test_unknown_op_type_raises():
    scene = Scene.default()
    with pytest.raises(InvalidOpError):
        apply_op(scene, {"type": "doSomethingElse"})


def test_invalid_widget_kind_raises():
    scene = Scene.default()
    with pytest.raises(InvalidOpError):
        apply_op(scene, {"type": "setWidget", "region": 0, "widget": "not-a-widget"})


def test_invalid_region_index_raises():
    scene = Scene.default()
    with pytest.raises(InvalidOpError):
        apply_op(scene, {"type": "setWidget", "region": 2, "widget": "clock"})


def test_drop_widget_creates_full_screen_then_split_layout():
    scene = Scene.default()
    scene = apply_op(scene, {"type": "dropWidget", "widget": "photo", "target": "center"})
    assert scene.layout == "full"
    assert scene.regions[0].widget == "photo"
    scene = apply_op(scene, {"type": "dropWidget", "widget": "weather", "target": "right"})
    assert scene.layout == "split"
    assert scene.split.percent == 50
    assert scene.regions[0].widget == "photo"
    assert scene.regions[1].widget == "weather"


def test_drop_on_occupied_zone_replaces_only_that_zone():
    scene = Scene.default()
    scene = apply_op(scene, {"type": "dropWidget", "widget": "photo", "target": "left"})
    scene = apply_op(scene, {"type": "dropWidget", "widget": "clock", "target": "right"})
    replaced = apply_op(scene, {"type": "dropWidget", "widget": "video", "target": "left"})
    assert replaced.regions[0].widget == "video"
    assert replaced.regions[1].widget == "clock"


def test_remove_keeps_remaining_half_in_place_until_explicit_expand():
    scene = Scene.default()
    scene = apply_op(scene, {"type": "dropWidget", "widget": "photo", "target": "left"})
    scene = apply_op(scene, {"type": "dropWidget", "widget": "clock", "target": "right"})
    remaining = scene.regions[1]
    scene = apply_op(scene, {"type": "removeWidget", "region": 0})
    assert scene.layout == "split"
    assert scene.regions == (None, remaining)
    scene = apply_op(scene, {"type": "expandWidget", "region": 1})
    assert scene.layout == "full"
    assert scene.regions[0].widget == "clock"
    assert scene.regions[1] is None


def test_move_widget_swaps_split_slots_or_expands_to_full_screen():
    scene = Scene.default()
    scene = apply_op(scene, {"type": "dropWidget", "widget": "photo", "target": "left"})
    scene = apply_op(scene, {"type": "dropWidget", "widget": "clock", "target": "right"})
    scene = apply_op(scene, {"type": "moveWidget", "source": 0, "target": "right"})
    assert scene.regions[0].widget == "clock"
    assert scene.regions[1].widget == "photo"
    scene = apply_op(scene, {"type": "moveWidget", "source": 1, "target": "center"})
    assert scene.layout == "full"
    assert scene.regions[0].widget == "photo"


def _clock_scene() -> Scene:
    return apply_op(Scene.default(), {"type": "setWidget", "region": 0, "widget": "clock"})


def test_set_widget_setting_changes_one_key_and_keeps_the_rest():
    scene = _clock_scene()
    new_scene = apply_op(scene, {"type": "setWidgetSetting", "region": 0, "key": "format", "value": "24h"})
    assert new_scene.regions[0].settings == {
        "format": "24h",
        "style": "Standard",
        "showSeconds": True,
        "showDate": True,
        "label": "",
        "size": 100,
    }


def test_set_widget_setting_rejects_an_empty_region():
    with pytest.raises(InvalidOpError, match="region 1 is empty"):
        apply_op(Scene.default(), {"type": "setWidgetSetting", "region": 1, "key": "format", "value": "24h"})


def test_set_widget_setting_rejects_an_unknown_key():
    scene = _clock_scene()
    with pytest.raises(InvalidOpError, match="not a setting"):
        apply_op(scene, {"type": "setWidgetSetting", "region": 0, "key": "nope", "value": "x"})


def test_set_widget_setting_rejects_an_invalid_value_with_the_validator_message():
    scene = apply_op(_clock_scene(), {"type": "setWidget", "region": 1, "widget": "weather"})
    with pytest.raises(InvalidOpError) as excinfo:
        apply_op(scene, {"type": "setWidgetSetting", "region": 1, "key": "temperature", "value": 999})
    assert "temperature" in str(excinfo.value)


def test_set_widget_setting_leaves_the_input_scene_untouched():
    scene = _clock_scene()
    snapshot = dict(scene.regions[0].settings)
    new_scene = apply_op(scene, {"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Kitchen"})
    assert scene.regions[0].settings == snapshot
    assert scene.regions[0].settings["label"] == ""
    assert new_scene.regions[0].settings["label"] == "Kitchen"


def test_set_widget_kind_change_resets_settings_to_the_new_defaults():
    scene = apply_op(_clock_scene(), {"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Kitchen"})
    switched = apply_op(scene, {"type": "setWidget", "region": 0, "widget": "ai_usage"})
    assert switched.regions[0].widget == "ai_usage"
    assert switched.regions[0].settings == {"label": "Usage", "pageSeconds": 10}


def test_set_widget_to_the_same_kind_keeps_settings():
    scene = apply_op(_clock_scene(), {"type": "setWidgetSetting", "region": 0, "key": "format", "value": "24h"})
    kept = apply_op(scene, {"type": "setWidget", "region": 0, "widget": "clock"})
    assert kept.regions[0].settings["format"] == "24h"


def test_move_and_expand_carry_settings_with_the_region():
    scene = apply_op(Scene.default(), {"type": "dropWidget", "widget": "clock", "target": "left"})
    scene = apply_op(scene, {"type": "setWidgetSetting", "region": 0, "key": "format", "value": "24h"})
    scene = apply_op(scene, {"type": "dropWidget", "widget": "photo", "target": "right"})
    moved = apply_op(scene, {"type": "moveWidget", "source": 0, "target": "right"})
    assert moved.regions[1].settings["format"] == "24h"
    expanded = apply_op(moved, {"type": "expandWidget", "region": 1})
    assert expanded.regions[0].settings["format"] == "24h"

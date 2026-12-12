import json
from studio.ops import apply_op
from studio.scene import Scene, Region, clamp_split_percent
from studio.store import SceneStore


def test_default_scene_is_empty_and_matches_panel_aspect_ratio():
    scene = Scene.default()
    assert (scene.canvas.width, scene.canvas.height) == (1280, 480)
    assert scene.regions == (None, None)
    assert scene.layout == "empty"
    assert scene.split.orientation == "vertical"
    assert scene.split.percent == 50


def test_clamp_split_percent_bounds():
    assert clamp_split_percent(10) == 20
    assert clamp_split_percent(90) == 80
    assert clamp_split_percent(50) == 50


def test_scene_to_dict_round_trips_through_from_dict():
    scene = Scene.default()
    d = scene.to_dict()
    restored = Scene.from_dict(d)
    assert restored == scene


def test_scene_to_json_round_trips_through_from_json():
    scene = Scene.default()
    j = scene.to_json()
    parsed = json.loads(j)
    assert parsed["split"]["percent"] == 50
    restored = Scene.from_json(j)
    assert restored == scene


def test_from_dict_migrates_the_v1_portrait_probe_canvas_to_the_panel_canvas():
    scene = Scene.from_dict({
        "canvas": {"width": 240, "height": 320},
        "split": {"orientation": "vertical", "percent": 58},
        "regions": [
            {"widget": "agent", "sizeMode": "contain", "alignH": "center", "alignV": "center", "photoIndex": 0},
            {"widget": "photo", "sizeMode": "cover", "alignH": "center", "alignV": "center", "photoIndex": 0},
        ],
    })
    assert (scene.canvas.width, scene.canvas.height) == (1280, 480)
    assert scene.layout == "split"
    # Open canvas: the owner-chosen constrained split percentage survives a
    # reload instead of silently resetting to 50.
    assert scene.split.percent == 58


def test_from_dict_replaces_unknown_fit_and_alignment_values():
    scene = Scene.from_dict({
        "canvas": {"width": 1280, "height": 480},
        "layout": "full",
        "regions": [
            {"widget": "photo", "sizeMode": "bogus", "alignH": '"><script>', "alignV": "middle", "photoIndex": 0},
        ],
    })
    region = scene.regions[0]
    assert (region.sizeMode, region.alignH, region.alignV) == ("contain", "center", "center")


def test_from_dict_missing_regions_becomes_empty_scene():
    scene = Scene.from_dict({"canvas": {"width": 240, "height": 320}, "split": {"orientation": "vertical", "percent": 50}})
    assert scene == Scene.default()


def test_from_dict_preserves_one_empty_split_slot():
    scene = Scene.from_dict({
        "canvas": {"width": 1280, "height": 480},
        "split": {"orientation": "vertical", "percent": 58},
        "layout": "split",
        "regions": [None, {"widget": "photo", "sizeMode": "contain", "alignH": "center", "alignV": "center", "photoIndex": 0}],
    })
    assert scene.layout == "split"
    assert scene.regions[0] is None
    assert scene.regions[1].widget == "photo"
    assert scene.split.percent == 58


def test_region_carries_full_defaults_for_its_kind():
    assert Region(widget="clock").settings == {
        "format": "12h",
        "showSeconds": True,
        "showDate": True,
        "label": "",
        "size": 100,
        "style": "Standard",
    }
    assert Region(widget="photo").settings == {}


def test_region_normalizes_invalid_settings_to_defaults():
    region = Region(widget="clock", settings={"format": "bogus", "label": "Kitchen"})
    assert region == Region(widget="clock", settings={"label": "Kitchen"})
    assert region.settings["format"] == "12h"


def test_legacy_region_without_settings_loads_with_full_defaults():
    scene = Scene.from_dict({
        "canvas": {"width": 1280, "height": 480},
        "layout": "full",
        "regions": [
            {"widget": "weather", "sizeMode": "contain", "alignH": "center", "alignV": "center", "photoIndex": 0},
        ],
    })
    assert scene.regions[0].settings == {
        "label": "",
        "showWind": True, "template": "Default", "animation": "Animated", "scenery": "Automatic",
        "animateCurrentIcon": False,
    }


def test_loaded_region_with_an_unknown_kind_loads_as_a_clock():
    scene = Scene.from_dict({
        "canvas": {"width": 1280, "height": 480},
        "layout": "full",
        "regions": [
            {"widget": "mystery", "sizeMode": "contain", "alignH": "center", "alignV": "center", "photoIndex": 0},
        ],
    })
    assert scene.regions[0] == Region(widget="clock")


def test_loaded_region_with_a_retired_agent_kind_loads_as_a_clock_with_clock_defaults():
    scene = Scene.from_dict({
        "canvas": {"width": 1280, "height": 480},
        "layout": "full",
        "regions": [
            {"widget": "agent", "sizeMode": "contain", "alignH": "center", "alignV": "center",
             "photoIndex": 0, "settings": {"text": "an old turn"}},
        ],
    })
    assert scene.regions[0] == Region(widget="clock")


def test_scene_round_trip_preserves_settings_built_through_ops():
    scene = Scene.default()
    scene = apply_op(scene, {"type": "setWidget", "region": 0, "widget": "clock"})
    scene = apply_op(scene, {"type": "setWidgetSetting", "region": 0, "key": "format", "value": "24h"})
    scene = apply_op(scene, {"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Kitchen"})
    assert Scene.from_dict(scene.to_dict()) == scene


def test_store_round_trips_settings_through_slots_json(tmp_path):
    store = SceneStore(path=tmp_path / "scene.json")
    store.apply({"type": "setWidget", "region": 0, "widget": "clock"})
    store.apply({"type": "setWidgetSetting", "region": 0, "key": "format", "value": "24h"})
    store.apply({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Kitchen"})
    store.save_now()
    written = json.loads(store.slots_path.read_text())
    assert written["slots"][0]["regions"][0]["settings"] == {
        "format": "24h",
        "showSeconds": True,
        "showDate": True,
        "label": "Kitchen",
        "size": 100,
        "style": "Standard",
    }
    reloaded = SceneStore(path=tmp_path / "scene.json")
    assert reloaded.scene.regions[0].settings == written["slots"][0]["regions"][0]["settings"]

import json
from pathlib import Path

import pytest

from studio.ops import InvalidOpError
from studio.scene import Canvas, Region, Scene, Split
from studio.store import SceneStore


def scene_with(widget: str) -> Scene:
    return Scene(
        canvas=Canvas(),
        split=Split(orientation="vertical", percent=50),
        regions=(Region(widget=widget), None),
        layout="full",
    )


def write_slots_file(path: Path, active: int, scenes: list[Scene | None]) -> None:
    payload = {
        "active": active,
        "slots": [scene.to_dict() if scene is not None else None for scene in scenes],
    }
    path.write_text(json.dumps(payload))


def store_on_saved_slots(tmp_path: Path, active: int, scenes: list[Scene | None]) -> SceneStore:
    scene_json = tmp_path / "scene.json"
    write_slots_file(scene_json.parent / "slots.json", active, scenes)
    return SceneStore(path=scene_json)


def test_fresh_install_starts_on_slot_one_with_all_slots_empty(tmp_path):
    store = SceneStore(path=tmp_path / "scene.json")
    assert store.active_slot == 1
    assert store.scene == Scene.default()
    assert not store.dirty
    assert not store.slots_path.exists()


def test_pre_slots_scene_json_migrates_into_slot_one_and_stays_on_disk(tmp_path):
    scene_json = tmp_path / "scene.json"
    scene_json.write_text(scene_with("weather").to_json())
    store = SceneStore(path=scene_json)
    assert store.active_slot == 1
    assert store.scene == scene_with("weather")
    assert not store.dirty
    assert scene_json.exists()


def test_save_now_persists_the_active_slot_into_slots_json(tmp_path):
    scene_json = tmp_path / "scene.json"
    store = SceneStore(path=scene_json)
    store.apply({"type": "setWidget", "region": 0, "widget": "clock"})
    store.save_now()
    written = json.loads(store.slots_path.read_text())
    assert written["active"] == 1
    assert written["slots"][0]["regions"][0]["widget"] == "clock"
    assert written["slots"][1] is None
    assert not store.dirty
    assert not scene_json.exists()


def test_save_into_slot_two_while_slot_one_active_leaves_slot_one_persisted_scene_alone(tmp_path):
    store = store_on_saved_slots(tmp_path, active=1, scenes=[scene_with("weather"), None, None, None])
    store.apply({"type": "setWidget", "region": 0, "widget": "photo"})
    store.save_to_slot(2)
    assert store.dirty
    reloaded = SceneStore(path=tmp_path / "scene.json")
    assert reloaded.active_slot == 1
    assert reloaded.slots_scene(1) == scene_with("weather")
    assert reloaded.slots_scene(2) == scene_with("photo")


def test_save_into_active_slot_marks_it_saved(tmp_path):
    store = store_on_saved_slots(tmp_path, active=1, scenes=[scene_with("weather"), None, None, None])
    store.apply({"type": "setWidget", "region": 0, "widget": "photo"})
    store.save_to_slot(1)
    assert not store.dirty
    reloaded = SceneStore(path=tmp_path / "scene.json")
    assert reloaded.slots_scene(1) == scene_with("photo")


def test_switch_is_refused_while_the_active_slot_has_an_unsaved_draft(tmp_path):
    store = store_on_saved_slots(tmp_path, active=1, scenes=[scene_with("weather"), None, None, None])
    store.apply({"type": "setWidget", "region": 0, "widget": "photo"})
    with pytest.raises(InvalidOpError):
        store.switch_slot(2)
    assert store.active_slot == 1
    assert store.scene == scene_with("photo")
    assert store.dirty


def test_switch_to_an_empty_slot_loads_the_default_scene_clean(tmp_path):
    store = store_on_saved_slots(tmp_path, active=1, scenes=[scene_with("weather"), None, None, None])
    store.switch_slot(3)
    assert store.active_slot == 3
    assert store.scene == Scene.default()
    assert not store.dirty


def test_switch_to_a_saved_slot_loads_its_scene(tmp_path):
    store = store_on_saved_slots(
        tmp_path, active=1, scenes=[scene_with("weather"), scene_with("photo"), None, None]
    )
    store.switch_slot(2)
    assert store.active_slot == 2
    assert store.scene == scene_with("photo")
    assert not store.dirty


def test_active_slot_persists_across_a_store_reload(tmp_path):
    store = store_on_saved_slots(tmp_path, active=1, scenes=[scene_with("weather"), None, None, None])
    store.switch_slot(4)
    reloaded = SceneStore(path=tmp_path / "scene.json")
    assert reloaded.active_slot == 4
    assert reloaded.scene == Scene.default()
    written = json.loads(store.slots_path.read_text())
    assert written["active"] == 4


def test_slot_number_validation(tmp_path):
    store = store_on_saved_slots(tmp_path, active=1, scenes=[scene_with("weather"), None, None, None])
    for bad in (0, 5, -1, "2", None, 2.0, True):
        with pytest.raises(InvalidOpError):
            store.save_to_slot(bad)
        with pytest.raises(InvalidOpError):
            store.switch_slot(bad)


def test_slots_json_supersedes_a_leftover_scene_json(tmp_path):
    scene_json = tmp_path / "scene.json"
    scene_json.write_text(scene_with("weather").to_json())
    write_slots_file(tmp_path / "slots.json", 1, [scene_with("clock"), None, None, None])
    store = SceneStore(path=scene_json)
    assert store.scene == scene_with("clock")
    assert store.active_slot == 1


def test_scene_slots_payload_exposes_only_saved_layout_shapes(tmp_path):
    split_left = Scene(canvas=Canvas(), split=Split(),
                       regions=(Region(widget="clock"), None), layout="split")
    split_right = Scene(canvas=Canvas(), split=Split(),
                        regions=(None, Region(widget="weather")), layout="split")
    split_both = Scene(canvas=Canvas(), split=Split(),
                       regions=(Region(widget="clock"), Region(widget="weather")), layout="split")
    store = store_on_saved_slots(
        tmp_path, active=1,
        scenes=[scene_with("photo"), split_left, split_right, split_both],
    )
    assert store.scene_slots_payload() == {
        "active": 1,
        "selected": 1,
        "saved": [True, True, True, True],
        "shapes": ["full", "left", "right", "split"],
    }
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    empty_store = store_on_saved_slots(
        empty_dir, active=1,
        scenes=[Scene.default(), None, None, None],
    )
    assert empty_store.scene_slots_payload()["shapes"] == ["empty", None, None, None]


# --- S01-state: selected editor slot apart from the persisted fallback slot ---


def three_slots(tmp_path, active=1):
    return store_on_saved_slots(
        tmp_path, active=active,
        scenes=[scene_with("clock"), scene_with("weather"), scene_with("photo"), None],
    )


def test_selected_slot_starts_on_the_fallback_slot(tmp_path):
    store = three_slots(tmp_path, active=3)
    assert store.selected_slot == 3
    assert store.active_slot == 3
    assert store.scene == scene_with("photo")


def test_select_slot_changes_only_the_editor_and_writes_nothing(tmp_path):
    store = three_slots(tmp_path)
    before = store.slots_path.read_text()
    store.select_slot(2)
    assert store.selected_slot == 2
    assert store.active_slot == 1  # the fallback is untouched
    assert store.scene == scene_with("weather")
    assert not store.dirty
    assert store.slots_path.read_text() == before


def test_select_slot_refuses_a_dirty_switch_and_keeps_the_draft(tmp_path):
    store = three_slots(tmp_path)
    store.apply({"type": "setWidget", "region": 0, "widget": "photo"})
    with pytest.raises(InvalidOpError, match="unsaved"):
        store.select_slot(2)
    assert store.selected_slot == 1
    assert store.dirty
    store.select_slot(1)  # staying on the same slot is not a switch
    assert store.dirty


def test_legacy_switch_to_the_dirty_selected_slot_sets_fallback_without_a_guard(tmp_path):
    # Not a switch of selection: the target is already selected, so the dirty
    # guard does not apply. The draft stays and only the fallback moves.
    store = three_slots(tmp_path)
    store.select_slot(2)
    store.apply({"type": "setWidget", "region": 0, "widget": "photo"})
    assert store.active_slot == 1 and store.dirty
    store.switch_slot(2)
    assert store.selected_slot == 2
    assert store.active_slot == 2
    assert store.dirty
    assert json.loads(store.slots_path.read_text())["active"] == 2


def test_select_slot_validates_the_slot_number(tmp_path):
    store = three_slots(tmp_path)
    for bad in (0, 5, -1, "2", None, 2.0, True):
        with pytest.raises(InvalidOpError):
            store.select_slot(bad)
    assert store.selected_slot == 1


def test_set_fallback_persists_active_and_keeps_selection_and_draft(tmp_path):
    store = three_slots(tmp_path)
    store.apply({"type": "setWidget", "region": 0, "widget": "photo"})
    store.set_fallback(3)
    assert store.active_slot == 3
    assert store.selected_slot == 1
    assert store.dirty  # the draft survives
    written = json.loads(store.slots_path.read_text())
    assert written["active"] == 3
    assert written["slots"][0]["regions"][0]["widget"] == "clock"  # draft not saved
    for bad in (0, 5, True, "1"):
        with pytest.raises(InvalidOpError):
            store.set_fallback(bad)


def test_save_now_writes_the_selected_slot_not_the_fallback(tmp_path):
    store = three_slots(tmp_path)
    store.select_slot(2)
    store.apply({"type": "setWidget", "region": 0, "widget": "photo"})
    store.save_now()
    written = json.loads(store.slots_path.read_text())
    assert written["active"] == 1
    assert written["slots"][0]["regions"][0]["widget"] == "clock"
    assert written["slots"][1]["regions"][0]["widget"] == "photo"
    assert not store.dirty


def test_save_to_slot_compares_against_the_selected_slot_not_the_fallback(tmp_path):
    store = three_slots(tmp_path)  # fallback 1
    store.select_slot(2)
    store.apply({"type": "setWidget", "region": 0, "widget": "photo"})
    # Copying into the fallback slot is a copy: the selected draft stays dirty.
    store.save_to_slot(1)
    assert store.dirty
    assert store.slots_scene(1).regions[0].widget == "photo"
    assert store.slots_scene(2).regions[0].widget == "weather"
    # Saving into the selected slot is what makes the draft Saved.
    store.save_to_slot(2)
    assert not store.dirty
    assert store.slots_scene(2).regions[0].widget == "photo"


def test_discard_restores_the_selected_slots_saved_scene(tmp_path):
    store = three_slots(tmp_path)
    store.select_slot(2)
    store.apply({"type": "setWidget", "region": 0, "widget": "photo"})
    store.discard()
    assert store.scene == scene_with("weather")
    assert not store.dirty
    assert store.selected_slot == 2


def test_legacy_switch_slot_moves_selected_and_fallback_together(tmp_path):
    store = three_slots(tmp_path)
    store.switch_slot(3)
    assert (store.selected_slot, store.active_slot) == (3, 3)
    assert json.loads(store.slots_path.read_text())["active"] == 3


def test_legacy_switch_slot_still_refuses_a_dirty_switch(tmp_path):
    store = three_slots(tmp_path)
    store.apply({"type": "setWidget", "region": 0, "widget": "photo"})
    with pytest.raises(InvalidOpError, match="unsaved"):
        store.switch_slot(2)
    assert (store.selected_slot, store.active_slot) == (1, 1)


def test_payload_carries_selected_beside_active(tmp_path):
    store = three_slots(tmp_path)
    store.select_slot(2)
    payload = store.scene_slots_payload()
    assert payload["selected"] == 2
    assert payload["active"] == 1
    assert payload["saved"] == [True, True, True, False]


# --- S01B: saved-slot content fingerprint for thumbnail revisions ---


def test_slot_revision_is_none_for_an_unsaved_slot(tmp_path):
    store = three_slots(tmp_path)  # slot 4 was never saved
    assert store.slot_revision(4) is None


def test_slot_revision_is_stable_for_identical_saved_content(tmp_path):
    store = three_slots(tmp_path)
    first = store.slot_revision(1)
    reloaded = SceneStore(path=tmp_path / "scene.json")
    assert reloaded.slot_revision(1) == first


def test_slot_revision_differs_for_different_saved_content(tmp_path):
    store = three_slots(tmp_path)
    assert store.slot_revision(1) != store.slot_revision(2)


def test_slot_revision_changes_only_after_a_save_to_that_slot(tmp_path):
    store = three_slots(tmp_path)
    before = store.slot_revision(1)
    store.apply({"type": "setWidget", "region": 0, "widget": "photo"})  # unsaved draft edit
    assert store.slot_revision(1) == before  # the draft never touches the saved fingerprint
    store.save_to_slot(1)
    assert store.slot_revision(1) != before


def test_slot_revision_unaffected_by_selecting_a_different_slot(tmp_path):
    store = three_slots(tmp_path)
    before = store.slot_revision(2)
    store.select_slot(2)
    assert store.slot_revision(2) == before


def test_slot_revision_validates_the_slot_number(tmp_path):
    store = three_slots(tmp_path)
    for bad in (0, 5, -1, "2", None, 2.0, True):
        with pytest.raises(InvalidOpError):
            store.slot_revision(bad)

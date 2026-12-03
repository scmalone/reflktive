import json

import pytest

from studio.display import DisplayController
from studio.normal_editor import NormalConflict, NormalEditor
from studio.scene import Canvas, Region, Scene, Split
from studio.store import SceneStore


def full(widget: str, **settings) -> Scene:
    return Scene(
        canvas=Canvas(),
        split=Split(orientation="vertical", percent=50),
        regions=(Region(widget=widget, settings=settings), None),
        layout="full",
    )


def seed(tmp_path, scenes, active=1):
    (tmp_path / "slots.json").write_text(json.dumps({
        "active": active,
        "revision": 0,
        "slots": [scene.to_dict() if scene else None for scene in scenes],
    }))
    store = SceneStore(path=tmp_path / "scene.json")
    display = DisplayController(store, [], lambda: 1_000.0)
    return store, display, NormalEditor(store)


def commit(editor, op_id="op-1", revision=None, op=None, slot=1, **extra):
    payload = {
        "opId": op_id,
        "revision": editor.store.revision if revision is None else revision,
        "slot": slot,
        "op": op if op is not None else {
            "type": "setWidget", "region": 0, "widget": "clock",
        },
    }
    payload.update(extra)
    return editor.commit(payload)


def test_commit_persists_without_holding_and_records_history(tmp_path):
    store, display, editor = seed(tmp_path, [None, None, None, None])
    reply = commit(editor)
    assert reply["revision"] == 1
    assert store.revision == 1
    assert store.scene.regions[0].widget == "clock"
    assert display.override_slot is None
    assert editor.can_undo
    written = json.loads(store.slots_path.read_text())
    assert written["revision"] == 1
    assert written["slots"][0]["regions"][0]["widget"] == "clock"


def test_stale_revision_is_rejected_without_mutation(tmp_path):
    store, _, editor = seed(tmp_path, [full("clock"), None, None, None])
    commit(editor, op_id="one", op={"type": "setWidget", "region": 0, "widget": "photo"})
    before = store.scene
    with pytest.raises(NormalConflict) as excinfo:
        commit(editor, op_id="two", revision=0,
               op={"type": "setWidget", "region": 0, "widget": "weather"})
    assert excinfo.value.code == "stale-revision"
    assert store.scene == before
    assert store.revision == 1


def test_duplicate_retry_returns_original_reply_and_applies_once(tmp_path):
    store, _, editor = seed(tmp_path, [None, None, None, None])
    first = commit(editor, op_id="same")
    second = commit(editor, op_id="same")
    assert second["duplicate"] is True
    assert second["revision"] == first["revision"] == 1
    assert store.revision == 1
    assert len(editor.history) == 1


def test_a_to_b_to_a_still_rejects_the_old_a_revision(tmp_path):
    store, _, editor = seed(tmp_path, [full("clock"), None, None, None])
    commit(editor, op_id="a1", op={"type": "setWidgetSetting", "region": 0, "key": "label", "value": "A"})
    old_revision = store.revision
    commit(editor, op_id="b1", op={"type": "setWidgetSetting", "region": 0, "key": "label", "value": "B"})
    commit(editor, op_id="a2", op={"type": "setWidgetSetting", "region": 0, "key": "label", "value": "A"})
    assert store.scene.regions[0].settings["label"] == "A"
    with pytest.raises(NormalConflict) as excinfo:
        commit(editor, op_id="old", revision=old_revision,
               op={"type": "setWidgetSetting", "region": 0, "key": "label", "value": "C"})
    assert excinfo.value.code == "stale-revision"


def test_edit_and_undo_preserve_an_existing_manual_hold(tmp_path):
    store, display, editor = seed(tmp_path, [full("clock"), full("weather"), None, None])
    display.show_slot(2)
    before = store.scene
    commit(editor, op_id="edit", slot=1,
           op={"type": "setWidget", "region": 0, "widget": "photo"})
    assert display.override_slot == 2
    reply = editor.undo({"opId": "undo", "revision": store.revision})
    assert reply["revision"] == 2
    assert store.scene == before
    assert store.selected_slot == 1
    assert display.override_slot == 2
    assert not editor.can_undo


def test_undo_after_resume_does_not_resurrect_the_old_hold(tmp_path):
    store, display, editor = seed(tmp_path, [full("clock"), full("weather"), None, None])
    display.show_slot(2)
    commit(editor, op_id="edit", slot=1,
           op={"type": "setWidget", "region": 0, "widget": "photo"})
    editor.bump_epoch()
    display.resume_automation()
    assert display.override_slot is None
    editor.undo({"opId": "undo", "revision": store.revision})
    assert display.override_slot is None
    assert store.scene.regions[0].widget == "clock"


def test_merge_key_coalesces_one_field_gesture_into_one_entry(tmp_path):
    store, _, editor = seed(tmp_path, [full("clock"), None, None, None])
    commit(editor, op_id="one", mergeKey="label:1:0",
           op={"type": "setWidgetSetting", "region": 0, "key": "label", "value": "A"})
    commit(editor, op_id="two", mergeKey="label:1:0",
           op={"type": "setWidgetSetting", "region": 0, "key": "label", "value": "AB"})
    assert len(editor.history) == 1
    editor.undo({"opId": "undo", "revision": store.revision})
    assert store.scene.regions[0].settings["label"] == ""


def test_legacy_composition_clears_normal_history(tmp_path):
    store, _, editor = seed(tmp_path, [full("clock"), None, None, None])
    commit(editor, op_id="edit")
    store.apply({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Debug"})
    editor.clear_history()
    assert not editor.can_undo


def test_unsaved_debug_draft_blocks_normal_commit(tmp_path):
    store, _, editor = seed(tmp_path, [full("clock"), None, None, None])
    store.apply({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Draft"})
    with pytest.raises(NormalConflict) as excinfo:
        commit(editor, op_id="blocked")
    assert excinfo.value.code == "unsaved-debug-draft"
    assert store.scene.regions[0].settings["label"] == "Draft"


def test_persistence_failure_leaves_memory_unchanged(tmp_path, monkeypatch):
    store, display, editor = seed(tmp_path, [full("clock"), None, None, None])
    before_scene = store.scene
    before_revision = store.revision
    before_file = store.slots_path.read_text()

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(store, "_persist_slots", fail)
    with pytest.raises(OSError):
        commit(editor, op_id="fail",
               op={"type": "setWidget", "region": 0, "widget": "photo"})
    assert store.scene == before_scene
    assert store.revision == before_revision
    assert store.slots_path.read_text() == before_file
    assert display.override_slot is None
    assert not editor.can_undo


def test_scene_selection_and_undo_preserve_the_display(tmp_path):
    store, display, editor = seed(tmp_path, [full("clock"), full("weather"), None, None])
    reply = editor.commit({
        "opId": "activate",
        "revision": store.revision,
        "slot": 1,
        "activateSlot": 2,
    })
    assert reply["revision"] == 1
    assert store.selected_slot == 2
    assert store.scene.regions[0].widget == "weather"
    assert display.override_slot is None
    editor.undo({"opId": "undo", "revision": store.revision})
    assert store.selected_slot == 1
    assert store.scene.regions[0].widget == "clock"
    assert display.override_slot is None


def test_noop_keeps_automation_without_history_or_revision(tmp_path):
    store, display, editor = seed(tmp_path, [full("clock"), None, None, None])
    reply = commit(editor, op_id="noop",
                   op={"type": "setWidget", "region": 0, "widget": "clock"})
    assert reply["noop"] is True
    assert store.revision == 0
    assert display.override_slot is None
    assert not editor.can_undo


def test_history_is_bounded_to_twenty_entries(tmp_path):
    store, _, editor = seed(tmp_path, [full("clock"), None, None, None])
    for index in range(25):
        commit(editor, op_id=f"op-{index}",
               op={"type": "setWidgetSetting", "region": 0,
                   "key": "label", "value": str(index)})
    assert len(editor.history) == 20


def test_merged_gesture_restores_the_hold_from_before_the_gesture(tmp_path):
    store, display, editor = seed(tmp_path, [full("clock"), full("weather"), None, None])
    display.show_slot(2)
    commit(editor, op_id="one", mergeKey="label:1:0",
           op={"type": "setWidgetSetting", "region": 0, "key": "label", "value": "A"})
    commit(editor, op_id="two", mergeKey="label:1:0",
           op={"type": "setWidgetSetting", "region": 0, "key": "label", "value": "AB"})
    editor.undo({"opId": "undo", "revision": store.revision})
    assert display.override_slot == 2
    assert store.scene.regions[0].settings["label"] == ""

import json
from pathlib import Path
from studio.scene import Scene
from studio.store import SceneStore


def test_store_starts_with_default_scene_when_no_file(tmp_path):
    store = SceneStore(path=tmp_path / "scene.json")
    assert store.scene == Scene.default()
    assert not store.dirty


def test_store_loads_existing_scene_file(tmp_path):
    path = tmp_path / "scene.json"
    saved = Scene.default()
    path.write_text(saved.to_json())
    store = SceneStore(path=path)
    assert store.scene == saved
    assert not store.dirty


def test_apply_updates_in_memory_scene():
    store = SceneStore(path=Path("/tmp/does-not-matter.json"), schedule=lambda delay, fn: None)
    new_scene = store.apply({"type": "setWidget", "region": 0, "widget": "clock"})
    assert new_scene.regions[0].widget == "clock"
    assert store.scene.regions[0].widget == "clock"
    assert store.dirty


def test_apply_does_not_persist_until_explicit_save(tmp_path):
    path = tmp_path / "scene.json"
    store = SceneStore(path=path)
    store.apply({"type": "setWidget", "region": 0, "widget": "clock"})
    assert not path.exists()
    assert store.dirty


def test_save_now_writes_immediately(tmp_path):
    path = tmp_path / "scene.json"
    store = SceneStore(path=path, schedule=lambda delay, fn: None)
    store.apply({"type": "dropWidget", "widget": "clock", "target": "center"})
    store.save_now()
    written = json.loads(store.slots_path.read_text())
    assert written["slots"][0]["regions"][0]["widget"] == "clock"
    assert not store.dirty


def test_discard_restores_last_saved_scene(tmp_path):
    path = tmp_path / "scene.json"
    store = SceneStore(path=path)
    store.apply({"type": "setWidget", "region": 0, "widget": "clock"})
    store.save_now()
    store.apply({"type": "setWidget", "region": 0, "widget": "weather"})
    store.discard()
    assert store.scene.regions[0].widget == "clock"
    assert not store.dirty

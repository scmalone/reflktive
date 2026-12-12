"""Studio markup feedback: the /feedback route and its fixed inbox."""
from __future__ import annotations

import base64
import json

import pytest
from fastapi.testclient import TestClient

from studio.server import create_app
from studio.store import SceneStore

# A 1x1 transparent PNG; the route checks the magic and size, not the pixels.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
DATA_URL = "data:image/png;base64," + base64.b64encode(PNG).decode()


@pytest.fixture
def feedback_app(tmp_path):
    app = create_app(
        SceneStore(path=tmp_path / "scene.json"),
        feedback_dir=tmp_path / "feedback",
        sources=[],
        scene_tick_seconds=3600,
    )
    return app, tmp_path / "feedback"


def test_saves_a_png_and_its_note(feedback_app):
    app, folder = feedback_app
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post(
            "/feedback", json={"image": DATA_URL, "note": "Move Add widget up"}
        )
    assert response.status_code == 200
    saved = response.json()["saved"]
    assert saved.startswith("markup-") and saved.endswith(".png")
    assert (folder / saved).read_bytes() == PNG
    sidecar = (folder / saved).with_suffix(".json")
    assert json.loads(sidecar.read_text())["note"] == "Move Add widget up"
    assert json.loads(sidecar.read_text())["image"] == saved


def test_creates_the_feedback_folder_on_first_save(feedback_app):
    app, folder = feedback_app
    assert not folder.exists()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.post("/feedback", json={"image": DATA_URL}).status_code == 200
    assert folder.is_dir()


@pytest.mark.parametrize(
    "payload, detail",
    [
        ({"image": "data:image/jpeg;base64,AAAA"}, "PNG data URL"),
        ({"image": "data:image/png;base64,!!!!"}, "valid base64"),
        ({"image": "data:image/png;base64," + base64.b64encode(b"not a png").decode()}, "PNG under 8 MB"),
        ({}, "PNG data URL"),
        ({"image": DATA_URL, "note": "x" * 501}, "500 characters"),
    ],
)
def test_rejects_bad_payloads(feedback_app, payload, detail):
    app, _ = feedback_app
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post("/feedback", json=payload)
    assert response.status_code == 400
    assert detail in response.json()["detail"]


def test_rejects_a_non_loopback_client(feedback_app):
    app, _ = feedback_app
    with TestClient(
        app, base_url="http://127.0.0.1", client=("203.0.113.5", 50000)
    ) as client:
        response = client.post("/feedback", json={"image": DATA_URL})
    assert response.status_code == 403

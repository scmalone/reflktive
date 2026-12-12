"""Studio markup feedback: save an annotated preview to a fixed inbox.

The owner draws on the editor preview and presses Save; the browser posts one
PNG data URL and an optional note. Files land in `feedback/` under the
application data directory, one `markup-<timestamp>.png` and a `.json` sidecar
with the note, so the agent reads the newest pair without a path from the
owner. Loopback only, PNG only, 8 MB cap.
"""
from __future__ import annotations

import base64
import binascii
import json
from datetime import datetime
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request

from studio import web

MAX_IMAGE_BYTES = 8_000_000
MAX_NOTE = 500
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def add_routes(app: FastAPI, *, feedback_dir: Path) -> None:
    @app.post("/feedback")
    def save_feedback(request: Request, payload: dict = Body(...)) -> dict:
        web.require_loopback(request, detail="feedback is loopback-only")
        web.require_browser_origin(request)
        image = payload.get("image")
        note = payload.get("note", "")
        if not isinstance(note, str) or len(note) > MAX_NOTE:
            raise HTTPException(
                status_code=400,
                detail=f"note must be a string of at most {MAX_NOTE} characters",
            )
        if not isinstance(image, str) or not image.startswith("data:image/png;base64,"):
            raise HTTPException(status_code=400, detail="image must be a PNG data URL")
        encoded = image.split(",", 1)[1]
        if len(encoded) > MAX_IMAGE_BYTES * 4 // 3 + 4:
            raise HTTPException(status_code=413, detail="image is too large")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=400, detail="image is not valid base64") from exc
        if len(data) > MAX_IMAGE_BYTES or not data.startswith(PNG_MAGIC):
            raise HTTPException(status_code=400, detail="image must be a PNG under 8 MB")

        feedback_dir.mkdir(parents=True, exist_ok=True)
        saved_at = datetime.now()
        stem = f"markup-{saved_at:%Y%m%d-%H%M%S-%f}"
        name = f"{stem}.png"
        (feedback_dir / name).write_bytes(data)
        (feedback_dir / f"{stem}.json").write_text(
            json.dumps(
                {
                    "saved_at": saved_at.isoformat(timespec="seconds"),
                    "note": note.strip(),
                    "image": name,
                },
                indent=2,
            )
            + "\n"
        )
        return {"saved": name}

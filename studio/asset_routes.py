"""Routes that serve files: the editor page, its static assets, the built-in
sample photos and the sports source's cached team logos."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response

from studio import web
from studio.runtime import data_dir

STUDIO_DIR = Path(__file__).parent
SAMPLE_PHOTOS_DIR = STUDIO_DIR / "sample-photos"


def _file_or_404(base: Path, path: str) -> Path:
    resolved = web.safe_path(base, path)
    if resolved is None or not resolved.is_file():
        raise HTTPException(status_code=404)
    return resolved


def add_routes(app: FastAPI) -> None:
    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return (STUDIO_DIR / "index.html").read_text()

    @app.get("/static/{path:path}")
    def static_file(path: str, request: Request):
        resolved = _file_or_404(STUDIO_DIR / "static", path)
        # no-cache: the browser revalidates every load, so an upgraded Studio
        # never runs a stale editor script. FileResponse sends the ETag but does not
        # answer If-None-Match, so an unchanged file gets its 304 here.
        response = FileResponse(
            resolved, stat_result=resolved.stat(), headers={"Cache-Control": "no-cache"}
        )
        offered = request.headers.get("if-none-match", "")
        offered_tags = [tag.strip().removeprefix("W/") for tag in offered.split(",")]
        if response.headers["etag"] in offered_tags or "*" in offered_tags:
            keep = ("etag", "last-modified", "cache-control")
            return Response(status_code=304, headers={k: response.headers[k] for k in keep})
        return response

    @app.get("/sample-photos/{path:path}")
    def sample_photo(path: str):
        # Read at request time so a test can point it at its own folder.
        return FileResponse(_file_or_404(SAMPLE_PHOTOS_DIR, path))

    @app.get("/team-logos/{path:path}")
    def team_logo(path: str):
        """U28: the sports source's cached team logos, read at request time
        so `--data-dir` (and the gates) pick their own folder."""
        return FileResponse(_file_or_404(data_dir() / "team-logos", path))

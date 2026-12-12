"""The browser editor's source, for tests that search it as text.

The editor is the plain scripts `studio/index.html` loads from
`/static/editor/`, in that order (see `studio/static/editor/README.md`).
"""
from __future__ import annotations

import re
from pathlib import Path

STUDIO_DIR = Path(__file__).resolve().parents[1]
EDITOR_DIR = STUDIO_DIR / "static" / "editor"


def editor_files() -> list[Path]:
    index = (STUDIO_DIR / "index.html").read_text()
    names = re.findall(r'<script src="/static/editor/([a-z-]+\.js)"></script>', index)
    return [EDITOR_DIR / name for name in names]


def editor_source() -> str:
    return "\n".join(path.read_text() for path in editor_files())

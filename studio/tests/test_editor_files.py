"""The editor's plain-script files stay small, listed and unambiguous.

They share one global scope (studio/static/editor/README.md), so a name
declared at top level in two files stops the page loading.
"""
from __future__ import annotations

import re

from studio.tests.editor_source import EDITOR_DIR, editor_files

MAX_LINES = 800
TOP_LEVEL = re.compile(r"^(?:async\s+)?(?:function\s+([A-Za-z_$][\w$]*)|(?:const|let|var|class)\s+([A-Za-z_$][\w$]*))", re.M)


def test_index_loads_every_editor_file_once_and_start_last():
    loaded = editor_files()
    on_disk = sorted(EDITOR_DIR.glob("*.js"))
    assert sorted(loaded) == on_disk
    assert len(set(loaded)) == len(loaded)
    assert loaded[0].name == "shared.js"
    assert loaded[-1].name == "start.js"


def test_no_editor_file_passes_the_size_limit():
    sizes = {path.name: len(path.read_text().splitlines()) for path in editor_files()}
    assert {name: n for name, n in sizes.items() if n > MAX_LINES} == {}


def test_no_top_level_name_is_declared_in_two_files():
    owners: dict[str, str] = {}
    clashes = []
    for path in editor_files():
        for match in TOP_LEVEL.finditer(path.read_text()):
            name = match.group(1) or match.group(2)
            if name in owners and owners[name] != path.name:
                clashes.append((name, owners[name], path.name))
            owners.setdefault(name, path.name)
    assert clashes == []


def test_the_readme_lists_every_editor_file():
    readme = (EDITOR_DIR / "README.md").read_text()
    assert [path.name for path in editor_files() if f"`{path.name}`" not in readme] == []

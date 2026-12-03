"""scripts/claude-code-hook.py: Claude Code hook input -> one Studio event.

The row name comes from the transcript (U31; see test_session_titles.py),
but prompts and titles carry quotes, backslashes and newlines, so the JSON
must be built properly (notify-studio.sh's naive quoting cannot).
"""
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "claude-code-hook.py"


def load():
    spec = importlib.util.spec_from_file_location("claude_code_hook", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_session_start_names_the_row_after_the_folder():
    event = load().build_event("session_start", {"session_id": "abc", "cwd": "/synthetic/user/Workspace"})
    assert event == {
        "source_id": "agent:claude-code:abc",
        "kind": "session_start",
        "payload": {"harness": "claude-code", "session_name": "Workspace"},
    }


def test_prompt_name_takes_the_first_line_and_survives_json():
    module = load()
    name = module._prompt_name('  take over "U21" Gate 2\nand more lines')
    assert name == 'take over "U21" Gate 2'
    json.dumps({"session_name": name})  # quotes survive as data


def test_long_prompt_is_cut_at_a_word_boundary_with_an_ellipsis():
    prompt = "refactor the authentication middleware and migrate every session token store today"
    name = load()._prompt_name(prompt)
    assert len(name) <= 60 and name.endswith("…")
    assert name == "refactor the authentication middleware and migrate every…"


@pytest.mark.parametrize("prompt", ["/model", "  ", "", None, "<task-notification>x"])
def test_slash_commands_harness_tags_and_empty_prompts_yield_no_name(prompt):
    assert load()._prompt_name(prompt) is None


def test_without_a_transcript_only_session_start_carries_a_name():
    for kind in ("resumed", "waiting", "done", "session_stop"):
        payload = load().build_event(kind, {"session_id": "a", "prompt": "x", "cwd": "/y"})["payload"]
        assert payload == {"harness": "claude-code"}


def test_missing_session_id_still_builds_a_stable_source():
    assert load().build_event("done", {})["source_id"] == "agent:claude-code:unknown"


def test_main_never_fails_when_studio_is_down(monkeypatch, capsys):
    module = load()
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO('{"session_id": "a"}'))
    monkeypatch.setenv("THERMALRIGHT_STUDIO_PORT", "1")
    assert module.main(["claude-code-hook.py", "done"]) == 0


def test_main_ignores_unreadable_input(monkeypatch):
    module = load()
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("not json"))
    monkeypatch.setenv("THERMALRIGHT_STUDIO_PORT", "1")
    assert module.main(["claude-code-hook.py", "done"]) == 0

"""U31 F5: stable session names read from the Claude Code transcript.

Every transcript here is synthetic, written to a temp directory. The hook
reads only a bounded head and tail window of the file, never the whole.
"""
import importlib.util
import io
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "claude-code-hook.py"
KINDS = ("session_start", "resumed", "waiting", "done", "session_stop")


def load():
    spec = importlib.util.spec_from_file_location("claude_code_hook", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def custom(title):
    return {"type": "custom-title", "customTitle": title, "sessionId": "s"}


def ai(title):
    return {"type": "ai-title", "aiTitle": title, "sessionId": "s"}


def write(tmp_path, entries, name="t.jsonl", raw_lines=()):
    path = tmp_path / name
    lines = [json.dumps(e) for e in entries] + list(raw_lines)
    path.write_text("\n".join(lines) + "\n")
    return path


def name_for(module, path, kind="waiting", **extra):
    event = module.build_event(kind, {"session_id": "s", "transcript_path": str(path), **extra})
    return event["payload"].get("session_name")


def test_custom_title_beats_ai_title_beats_first_prompt(tmp_path):
    module = load()
    entries = [user("first prompt words"), ai("Generated title"), custom("Owner rename")]
    assert name_for(module, write(tmp_path, entries)) == "Owner rename"
    assert name_for(module, write(tmp_path, entries[:2], "b.jsonl")) == "Generated title"
    assert name_for(module, write(tmp_path, entries[:1], "c.jsonl")) == "first prompt words"


def test_the_newest_of_several_titles_wins(tmp_path):
    module = load()
    path = write(tmp_path, [custom("old"), ai("a1"), custom("newer"), ai("a2"), custom("newest")])
    assert name_for(module, path) == "newest"
    path = write(tmp_path, [user("p"), ai("a1"), ai("a2")], "b.jsonl")
    assert name_for(module, path) == "a2"


def test_a_harness_tag_prompt_is_skipped_for_the_next_prompt(tmp_path):
    module = load()
    path = write(tmp_path, [user("<task-notification>done</task-notification>"), user("real prompt here")])
    assert name_for(module, path) == "real prompt here"


def test_a_slash_command_prompt_is_skipped(tmp_path):
    module = load()
    path = write(tmp_path, [user("/model"), user("  "), user("actual work")])
    assert name_for(module, path) == "actual work"


def test_content_blocks_are_read_as_text(tmp_path):
    module = load()
    block = {"type": "user", "message": {"role": "user", "content": [
        {"type": "text", "text": "block prompt line\nsecond line"}]}}
    assert name_for(module, write(tmp_path, [block])) == "block prompt line"


def test_a_title_in_the_head_window_still_counts_after_the_tail_moves_on(tmp_path):
    module = load()
    filler = {"type": "assistant", "message": {"content": "x" * 1000}}
    # A /rename at the start; 700 KiB of filler pushes it out of the tail.
    entries = [custom("early rename")] + [filler] * 700
    path = write(tmp_path, entries)
    assert path.stat().st_size > 2 * module.WINDOW_BYTES
    assert name_for(module, path) == "early rename"


def test_a_head_rename_beats_a_newer_ai_title_in_the_tail(tmp_path):
    module = load()
    filler = {"type": "assistant", "message": {"content": "x" * 1000}}
    path = write(tmp_path, [custom("early rename")] + [filler] * 700 + [ai("generated")])
    assert name_for(module, path) == "early rename"


def test_an_interrupt_marker_and_tool_results_are_not_the_first_prompt(tmp_path):
    module = load()
    interrupted = user("[Request interrupted by user]")
    tool = {
        "type": "user",
        "message": {"content": [
            {"type": "tool_result", "content": "out"},
            {"type": "text", "text": "text beside a tool result"},
        ]},
    }
    path = write(tmp_path, [interrupted, tool, user("the real prompt")])
    assert name_for(module, path) == "the real prompt"


def test_the_first_prompt_is_read_from_the_head_only(tmp_path):
    module = load()
    filler = {"type": "assistant", "message": {"content": "x" * 1000}}
    path = write(tmp_path, [user("head prompt")] + [filler] * 700)
    assert name_for(module, path) == "head prompt"


def test_a_four_mib_transcript_is_never_read_whole(tmp_path, monkeypatch):
    module = load()
    filler = {"type": "assistant", "message": {"content": "y" * 3900}}
    path = write(tmp_path, [user("start")] + [filler] * 1000 + [ai("Big session")])
    assert path.stat().st_size > 3.5 * 1024 * 1024
    sizes = []
    real_open = open

    def spy_open(file, mode="r", *args, **kwargs):
        handle = real_open(file, mode, *args, **kwargs)
        if str(file) != str(path):
            return handle

        class Spy:
            def __getattr__(self, attr):
                return getattr(handle, attr)

            def __enter__(self):
                handle.__enter__()
                return self

            def __exit__(self, *exc):
                return handle.__exit__(*exc)

            def read(self, size=-1):
                data = handle.read(size)
                sizes.append(len(data))
                return data

        return Spy()

    monkeypatch.setattr("builtins.open", spy_open)
    assert name_for(module, path) == "Big session"
    assert sizes, "the transcript was never read"
    assert max(sizes) <= module.WINDOW_BYTES
    assert sum(sizes) <= 2 * module.WINDOW_BYTES


@pytest.mark.parametrize("kind", KINDS)
def test_missing_unreadable_or_non_json_transcripts_yield_no_name(tmp_path, kind):
    module = load()
    junk = tmp_path / "junk.jsonl"
    junk.write_text("not json\n{broken\n\x00\x01\n")
    for path in (tmp_path / "none", junk, tmp_path):  # missing, non-JSON, a directory
        event = module.build_event(kind, {"session_id": "s", "cwd": "/synthetic/user/Proj", "transcript_path": str(path)})
        expected = "Proj" if kind == "session_start" else None
        assert event["payload"].get("session_name") == expected


def test_a_non_json_line_between_entries_is_skipped(tmp_path):
    module = load()
    path = write(tmp_path, [user("p")], raw_lines=["garbage{", json.dumps(ai("After junk"))])
    assert name_for(module, path) == "After junk"


@pytest.mark.parametrize("kind", KINDS)
def test_every_event_kind_carries_the_name(tmp_path, kind):
    module = load()
    path = write(tmp_path, [ai("Stable name")])
    assert name_for(module, path, kind) == "Stable name"


def test_the_folder_name_applies_only_at_session_start_with_no_transcript(tmp_path):
    module = load()
    base = {"session_id": "s", "cwd": "/synthetic/user/Workspace"}
    assert module.build_event("session_start", base)["payload"]["session_name"] == "Workspace"
    for kind in ("resumed", "waiting", "done", "session_stop"):
        assert "session_name" not in module.build_event(kind, base)["payload"]
    with_title = {**base, "transcript_path": str(write(tmp_path, [ai("Titled")]))}
    assert module.build_event("session_start", with_title)["payload"]["session_name"] == "Titled"


def test_the_prompt_field_no_longer_renames_the_row():
    module = load()
    payload = module.build_event("resumed", {"session_id": "s", "prompt": "brand new prompt"})["payload"]
    assert "session_name" not in payload


def test_main_exits_zero_with_a_bad_transcript_path(monkeypatch, tmp_path):
    module = load()
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"session_id": "s", "transcript_path": str(tmp_path)})))
    monkeypatch.setenv("THERMALRIGHT_STUDIO_PORT", "1")
    assert module.main(["claude-code-hook.py", "done"]) == 0

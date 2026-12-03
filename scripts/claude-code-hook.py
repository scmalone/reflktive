#!/usr/bin/env python3
"""claude-code-hook.py - one Claude Code hook event to Studio's loopback /events.

Usage (from a Claude Code hook; the hook's JSON arrives on stdin):
    claude-code-hook.py <session_start|waiting|resumed|done|session_stop>

The sessions row keeps one stable name (U31, owner decision 2026-09-28),
read from the session transcript on every event: the owner's /rename title
(`custom-title` entry, field `customTitle`), else Claude Code's own generated
title (`ai-title`, field `aiTitle`), else the cleaned first prompt (never a
slash command or a harness tag starting with "<"), else on session_start the
folder name. Only a bounded head and tail window of the transcript is read.
Every kind sends the name when one resolves and none otherwise, so Studio's
payload merge keeps the last good one.

Stdlib only, JSON built with json.dumps (prompts carry quotes and newlines
that notify-studio.sh's naive quoting cannot). It never fails the hook:
Studio being down or slow must not disturb Claude Code. The port comes from
THERMALRIGHT_STUDIO_PORT (default 8910).
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request

HARNESS = "claude-code"
NAME_MAX = 60
TIMEOUT_SECONDS = 2
WINDOW_BYTES = 256 * 1024


def _clip(first: str) -> str:
    if len(first) <= NAME_MAX:
        return first
    cut = first[: NAME_MAX - 1]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip() + "…"


def _prompt_name(prompt: object) -> str | None:
    if not isinstance(prompt, str):
        return None
    first = prompt.strip().split("\n", 1)[0].strip()
    if not first or first.startswith(("/", "<", "[Request interrupted")):
        return None
    return _clip(first)


def _title_name(title: object) -> str | None:
    if not isinstance(title, str):
        return None
    first = title.strip().split("\n", 1)[0].strip()
    return _clip(first) if first else None


def _entries(chunk: bytes):
    """Yield the JSON object on each line; a partial or non-JSON line is skipped."""
    for line in chunk.decode("utf-8", errors="replace").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            yield entry


def _read_windows(path: str) -> tuple[bytes, bytes]:
    """The first and last WINDOW_BYTES of the file, never more."""
    with open(path, "rb") as handle:
        head = handle.read(WINDOW_BYTES)
        size = os.fstat(handle.fileno()).st_size
        if size <= WINDOW_BYTES:
            return head, head
        handle.seek(max(WINDOW_BYTES, size - WINDOW_BYTES))
        return head, handle.read(WINDOW_BYTES)


def _user_text(entry: dict) -> str | None:
    if entry.get("type") != "user" or entry.get("isMeta") or entry.get("isSidechain"):
        return None
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return None
        content = next(
            (b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"), None
        )
    return content if isinstance(content, str) else None


def _transcript_name(path: object) -> str | None:
    if not isinstance(path, str) or not path:
        return None
    try:
        head, tail = _read_windows(path)
    except (OSError, ValueError):
        return None
    latest: dict[str, str | None] = {}
    # Head first, then tail: the newest title wins, and a title written once
    # early (a /rename) still counts after the transcript outgrows the tail.
    for entry in (*_entries(head), *_entries(tail)):
        kind = entry.get("type")
        if kind == "custom-title":
            latest["custom"] = _title_name(entry.get("customTitle")) or latest.get("custom")
        elif kind == "ai-title":
            latest["ai"] = _title_name(entry.get("aiTitle")) or latest.get("ai")
    if latest.get("custom"):
        return latest["custom"]
    if latest.get("ai"):
        return latest["ai"]
    for entry in _entries(head):
        name = _prompt_name(_user_text(entry))
        if name:
            return name
    return None


def session_name(hook_input: dict, kind: str) -> str | None:
    name = _transcript_name(hook_input.get("transcript_path"))
    if name is None and kind == "session_start":
        cwd = hook_input.get("cwd") or os.getcwd()
        name = os.path.basename(os.path.normpath(cwd)) or None
    return name


def build_event(kind: str, hook_input: dict) -> dict:
    session_id = hook_input.get("session_id") or "unknown"
    payload: dict = {"harness": HARNESS}
    name = session_name(hook_input, kind)
    if name:
        payload["session_name"] = name
    return {"source_id": f"agent:{HARNESS}:{session_id}", "kind": kind, "payload": payload}


def main(argv: list[str]) -> int:
    try:
        kind = argv[1]
        try:
            hook_input = json.load(sys.stdin)
        except ValueError:
            hook_input = {}
        if not isinstance(hook_input, dict):
            hook_input = {}
        port = os.environ.get("THERMALRIGHT_STUDIO_PORT", "8910")
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/events",
            data=json.dumps(build_event(kind, hook_input)).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS).close()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

#!/usr/bin/env python3
"""Leak check before a push: credentials, LAN addresses and stock keys.

The default mode scans the staged diff, which is what a commit is about to
add. `--range <git range>` scans a commit range and `--all` scans every
tracked text file. Findings exit 1. A line carrying `leak-check: allow` is
skipped and must be reviewed in the diff; it is not a general bypass.

This is the fast local gate, not a replacement for the release export, which
still runs Gitleaks, TruffleHog and ExifTool over the curated public tree
(`scripts/export-public.py`).
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# (category, label, pattern). Patterns are deliberately narrow: a finding is
# reviewed by a person, so a false positive costs a look, while a missed key
# costs a leak.
RULES = (
    ("credential", "AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("credential", "GitHub token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b")),
    ("credential", "GitHub fine-grained token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{60,}\b")),
    ("credential", "OpenAI-style key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b")),
    ("credential", "Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("credential", "Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("credential", "private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("stock key", "Alpaca key id", re.compile(r"\bPK[A-Z0-9]{18}\b")),
    ("stock key", "Alpaca key setting", re.compile(
        r"(?i)\b(?:alpaca|apca)[_-]?(?:api[_-]?)?(?:key|secret)\b\s*[:=]\s*['\"][^'\"]{8,}['\"]"
    )),
    ("stock key", "Alpaca environment key", re.compile(
        r"(?i)\bAPCA_API_(?:KEY_ID|SECRET_KEY)\b\s*[:=]\s*['\"]?[A-Za-z0-9/+=_-]{16,}"
    )),
    ("LAN address", "private IPv4", re.compile(
        r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
        r"|192\.168\.\d{1,3}\.\d{1,3}"
        r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"
    )),
    ("LAN address", "private IPv6", re.compile(r"\b(?:f[cd][0-9a-f]{2}|fe80):[0-9a-f:]{2,}")),
)
ALLOW_MARKER = "leak-check: allow"
MAX_FILE_BYTES = 1_000_000


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    category: str
    label: str
    match: str


def redact(value: str) -> str:
    """Keep enough to recognize a finding without printing the secret."""
    if len(value) <= 8:
        return "*" * len(value)
    return value[:4] + "*" * (len(value) - 8) + value[-4:]


def scan_line(path: str, line: int, text: str) -> list[Finding]:
    if ALLOW_MARKER in text:
        return []
    findings: list[Finding] = []
    for category, label, pattern in RULES:
        for match in pattern.finditer(text):
            findings.append(Finding(path, line, category, label, match.group(0)))
    return findings


def scan_diff(diff: str) -> list[Finding]:
    """Only added lines count; removed lines are leaving the tree."""
    findings: list[Finding] = []
    path = ""
    line = 0
    for raw in diff.splitlines():
        if raw.startswith("+++ b/"):
            path = raw[6:]
            continue
        if raw.startswith("@@"):
            match = re.search(r"\+(\d+)", raw)
            line = int(match.group(1)) if match else 0
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            findings.extend(scan_line(path or "?", line, raw[1:]))
            line += 1
        elif raw.startswith("-") and not raw.startswith("---"):
            continue
        else:
            line += 1
    return findings


def scan_text(path: str, text: str) -> list[Finding]:
    findings: list[Finding] = []
    for index, line in enumerate(text.splitlines(), 1):
        findings.extend(scan_line(path, index, line))
    return findings


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True, capture_output=True, text=True,
    ).stdout


def _repo_root() -> Path:
    try:
        return Path(_git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        raise SystemExit("leak check: not a git checkout") from exc


def _all_findings(repo: Path) -> list[Finding]:
    findings: list[Finding] = []
    names = _git(repo, "ls-files", "-z").split("\0")
    for name in names:
        if not name:
            continue
        path = repo / name
        try:
            if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
                continue
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        findings.extend(scan_text(name, text))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true", help="scan the staged diff (default)")
    mode.add_argument("--range", metavar="RANGE", help="scan added lines in a git range, e.g. origin/main..HEAD")
    mode.add_argument("--all", action="store_true", help="scan every tracked text file")
    args = parser.parse_args(argv)

    repo = _repo_root()
    if args.range:
        try:
            findings = scan_diff(_git(repo, "diff", "-U0", "--no-color", args.range, "--", "."))
        except subprocess.CalledProcessError:
            print(f"leak check: cannot diff range {args.range!r}", file=sys.stderr)
            return 2
    elif args.all:
        findings = _all_findings(repo)
    else:
        findings = scan_diff(_git(repo, "diff", "--cached", "-U0", "--no-color", "--", "."))

    for finding in findings:
        print(
            f"{finding.path}:{finding.line}: {finding.category} ({finding.label}): "
            f"{redact(finding.match)}"
        )
    if findings:
        print(f"leak check: {len(findings)} finding(s); review, then rerun", file=sys.stderr)
        return 1
    print("leak check: clean", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

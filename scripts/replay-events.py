#!/usr/bin/env python3
"""Replay a recorded or fixture event file into a running Studio.

Usage:
    replay-events.py FILE --port N [--host 127.0.0.1] [--speed X | --instant]

The host must be a loopback address; the script refuses anything else before
touching the network. Exits 0 after printing a summary, 2 on a bad
invocation, 1 when loading or replaying fails.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from studio.replay import (  # noqa: E402
    ReplayError,
    ReplayFileError,
    load_events,
    replay_to_url,
)

ALLOWED_HOSTS = ("127.0.0.1", "localhost", "::1")


def _url_for(host: str, port: int) -> str:
    host_part = f"[{host}]" if ":" in host else host
    return f"http://{host_part}:{port}"


def main(argv: list[str], *, post=None) -> int:
    parser = argparse.ArgumentParser(
        prog="replay-events.py",
        description="Replay an event JSONL file into a running Studio.",
    )
    parser.add_argument("file", type=Path, help="event JSONL file to replay")
    parser.add_argument(
        "--port", type=int, required=True, help="Studio port to replay into"
    )
    parser.add_argument("--host", default="127.0.0.1", help="loopback host")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--speed",
        type=float,
        default=1.0,
        help="replay time multiplier (default 1.0)",
    )
    mode.add_argument(
        "--instant",
        action="store_true",
        help="post every event at once, rebuilding the file's final state",
    )
    args = parser.parse_args(argv)

    if args.host not in ALLOWED_HOSTS:
        print(
            f"refusing non-loopback host {args.host!r}: "
            f"must be one of {', '.join(ALLOWED_HOSTS)}",
            file=sys.stderr,
        )
        return 2

    base_url = _url_for(args.host, args.port)
    try:
        events = load_events(args.file)
        replay_to_url(
            events,
            base_url,
            speed=args.speed,
            instant=args.instant,
            post=post,
        )
    except (ReplayFileError, ReplayError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(f"replayed {len(events)} events to {base_url}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

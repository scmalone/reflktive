"""Record every ingested event as one JSON line in a daily file.

Lives on the ingest path, so it never raises: any failure to record is
logged and dropped, never propagated into ingest.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

from studio.events import Event, event_to_dict

logger = logging.getLogger(__name__)

_RECORDING_NAME = re.compile(r"^events-(\d{4}-\d{2}-\d{2})\.jsonl$")

# Sources whose events never reach the recorder (U19, owner decision 1A).
# The `system` source polls every 5 s; at ~400 bytes a line that is about
# 7 MB of the 10 MB daily cap, after which every later event that day is
# dropped. Amends the 2026-09-15 "recording on by default" decision for
# these sources only.
UNRECORDED_SOURCES = frozenset({"system"})


class EventRecorder:
    """Append each ingested event to `directory / events-YYYY-MM-DD.jsonl`.

    Opens, appends and closes the file per event and holds no handle.
    Retention runs on the first write of each local date, deleting only
    `events-YYYY-MM-DD.jsonl` files older than the window; once a day's file
    reaches `max_file_bytes`, further lines that day are skipped with one
    warning.
    """

    def __init__(
        self,
        directory: Path,
        *,
        clock: Callable[[], float] = time.time,
        retention_days: int = 7,
        max_file_bytes: int = 10_000_000,
    ) -> None:
        self.directory = Path(directory)
        self.clock = clock
        self.retention_days = retention_days
        self.max_file_bytes = max_file_bytes
        self._retention_ran_for: date | None = None
        self._cap_warned_for: date | None = None

    def __call__(self, event: Event, snapshot: object) -> None:
        if event.source_id in UNRECORDED_SOURCES:
            return
        try:
            line = (
                json.dumps(
                    event_to_dict(event),
                    separators=(",", ":"),
                    allow_nan=False,
                )
                + "\n"
            )
            self._append(line)
        except OSError as exc:
            logger.warning(
                "event recording to %s failed, event dropped: %s",
                self.directory,
                exc,
            )
        except (TypeError, ValueError, RecursionError) as exc:
            logger.warning(
                "event recording skipped a non-serializable payload: %s", exc
            )

    def _append(self, line: str) -> None:
        today = date.fromtimestamp(self.clock())
        self.directory.mkdir(parents=True, exist_ok=True)
        if self._retention_ran_for != today:
            self._delete_expired(today)
            self._retention_ran_for = today

        path = self.directory / f"events-{today.isoformat()}.jsonl"
        try:
            existing_bytes = path.stat().st_size
        except FileNotFoundError:
            existing_bytes = 0
        if existing_bytes + len(line.encode("utf-8")) > self.max_file_bytes:
            if self._cap_warned_for != today:
                logger.warning(
                    "events-%s.jsonl reached max_file_bytes (%d); "
                    "dropping events until the next day",
                    today.isoformat(),
                    self.max_file_bytes,
                )
                self._cap_warned_for = today
            return

        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)

    def _delete_expired(self, today: date) -> None:
        cutoff = today - timedelta(days=self.retention_days - 1)
        for entry in self.directory.iterdir():
            match = _RECORDING_NAME.fullmatch(entry.name)
            if match is None:
                continue
            if date.fromisoformat(match.group(1)) < cutoff:
                try:
                    entry.unlink()
                except OSError as exc:
                    logger.warning(
                        "could not delete expired event file %s: %s", entry, exc
                    )

"""Real LLM usage source (U11): one ring per configured provider window.

When explicitly enabled in local source-settings.json, each poll runs the
configured quota-axi executable per selected provider (no credential refresh) and maps its recorded report shape —
the usage-dashboard normalizer output — into ring data. Every failure
(missing binary, non-zero exit, timeout, unparseable JSON, malformed
report) fails closed to a single error event; partial provider results from
the same poll are dropped (all providers or an error). The run is injected
as `run_report` so tests feed recorded JSON and never execute the real
tool; live validation is the owner's.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
from typing import Callable

from studio.sources.public_settings import load_public_settings, usage_settings

QUOTA_AXI = "quota-axi"
QUOTA_AXI_TIMEOUT_SECONDS = 20
PROVIDERS = ("codex", "claude")

# Canonical window order and labels. `seven_day` and `weekly` are the same
# subscription window under two ids (usage-dashboard normalizer), so both
# map to the same label; a report carrying both gets ONE 7-day ring,
# preferring `weekly`. A `balance` window renders only if a report
# carries one (quota-axi emitting one is not promised).
_WINDOW_LABELS: tuple[tuple[str, str], ...] = (
    ("five_hour", "5h"),
    ("seven_day", "7d"),
    ("weekly", "7d"),
    ("balance", "Balance"),
)

_ERROR_MESSAGE = "quota-axi unavailable"


class _QuotaAxiUnavailable(Exception):
    """Any reason the real tool could not deliver a usable report."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _run_quota_axi(provider: str, executable: str | None = None) -> dict:
    """Run a configured executable (or discover quota-axi on PATH), with a 20 s timeout.

    The child inherits this process's environment with the binary's own
    directory (when an explicit executable path is supplied) prefixed onto PATH:
    under studioctl/launchd the stripped PATH hides Homebrew, and the node
    script's `#!/usr/bin/env node` shebang then resolves to nothing.
    """
    try:
        child_env = dict(os.environ)
        executable = executable if executable is not None else QUOTA_AXI
        binary_dir = os.path.dirname(executable)
        if binary_dir:
            child_env["PATH"] = f"{binary_dir}{os.pathsep}{child_env.get('PATH', '')}"
        proc = subprocess.run(
            [executable, "--provider", provider, "--json", "--no-credential-refresh"],
            capture_output=True,
            timeout=QUOTA_AXI_TIMEOUT_SECONDS,
            env=child_env,
        )
    except (FileNotFoundError, PermissionError) as exc:
        raise _QuotaAxiUnavailable("helper_unavailable") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise _QuotaAxiUnavailable("poll_failed") from exc
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").lower()
        code = "provider_setup_incomplete" if any(word in detail for word in ("sign in", "sign-in", "login", "unauthorized", "credential")) else "poll_failed"
        raise _QuotaAxiUnavailable(code)
    try:
        return json.loads(proc.stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _QuotaAxiUnavailable("poll_failed") from exc


def _ring(provider: str, window_id: str, label: str, window: dict) -> dict | None:
    percent = window.get("percentRemaining")
    if isinstance(percent, bool) or not isinstance(percent, (int, float)):
        return None  # a missing or non-numeric percent drops the ring
    if not math.isfinite(percent) or not 0 <= percent <= 100:
        return None
    return {
        "provider": provider,
        "window": window_id,
        "label": label,
        "percent": float(percent),
    }


def _provider_rings(provider: str, report: object) -> list[dict]:
    if not isinstance(report, dict):
        raise _QuotaAxiUnavailable("report is not a JSON object")
    providers = report.get("providers")
    if not isinstance(providers, list):
        raise _QuotaAxiUnavailable("report has no providers list")
    rings = []
    for entry in providers:
        if not isinstance(entry, dict):
            continue  # lean: skip junk entries, show fewer correct rings
        name = entry.get("provider")
        if not isinstance(name, str) or not name:
            name = provider
        windows = entry.get("windows")
        by_id = {
            window["id"]: window
            for window in (windows or [])
            if isinstance(window, dict) and isinstance(window.get("id"), str)
        }
        for window_id, label in _WINDOW_LABELS:
            if window_id == "seven_day" and "weekly" in by_id:
                continue  # one window under two ids: prefer `weekly`, one 7d ring
            if window_id in by_id:
                ring = _ring(name, window_id, label, by_id[window_id])
                if ring is not None:
                    rings.append(ring)
    return rings


class QuotaUsageSource:
    """Polls quota-axi for every configured provider's windows."""

    source_id = "ai_usage"
    interval_seconds = 300
    stale_after = 900

    def __init__(self, run_report: Callable[[str], dict] | None = None):
        self._run_report = run_report
        self._generation = 0

    @property
    def generation(self) -> int:
        return self._generation

    def reload_settings(self) -> int:
        self._generation += 1
        return self._generation

    def poll(self) -> dict:
        try:
            providers = PROVIDERS
            run_report = self._run_report
            if run_report is None:
                configuration = usage_settings()
                if configuration is None:
                    saved = load_public_settings().get("usage")
                    if not isinstance(saved, dict) or saved.get("enabled") is not True:
                        return {"kind": "unavailable", "payload": {"message": "usage is off"}}
                    return {"kind": "unavailable", "payload": {"message": "usage setup incomplete"}}
                executable, providers = configuration
                run_report = lambda provider: _run_quota_axi(provider, executable)
            rings: list[dict] = []
            for provider in providers:
                rings.extend(_provider_rings(provider, run_report(provider)))
        except _QuotaAxiUnavailable as exc:
            message = {
                "helper_unavailable": "quota helper could not run",
                "provider_setup_incomplete": "provider setup incomplete",
                "poll_failed": "usage poll failed",
            }.get(exc.code, "usage poll failed")
            return {"kind": "error", "payload": {"message": message}}
        except Exception:
            # Fail closed: an injected or real run that raises for any
            # reason (missing binary, timeout, bad JSON, malformed report)
            # yields the error event and drops every partial ring.
            return {"kind": "error", "payload": {"message": _ERROR_MESSAGE}}
        return {"kind": "update", "payload": {"rings": rings}}

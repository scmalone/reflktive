"""U11 acceptance: the real quota-axi usage source, fed recorded reports.

The real `/opt/homebrew/bin/quota-axi` binary is NEVER executed here: every
test injects recorded JSON through the `run_report` callable, and the
subprocess-level tests patch `subprocess.run` to inspect the pinned command
without running it. Live validation of the real tool is the owner's, per
the work order.
"""
import json
import os
import subprocess
from unittest.mock import patch

import pytest

from studio.events import event_from_dict
from studio.sources import usage
from studio.sources.builtin import BUILTIN_SOURCES
from studio.sources.fixtures import demo_sources
from studio.sources.usage import (
    PROVIDERS,
    QUOTA_AXI,
    QUOTA_AXI_TIMEOUT_SECONDS,
    QuotaUsageSource,
    _run_quota_axi,
)


def recorded_report(provider, windows):
    """The usage-dashboard normalizer shape quota-axi prints."""
    return {
        "generatedAt": "2026-09-17T12:00:00Z",
        "providers": [
            {"provider": provider, "plan": "pro", "windows": windows, "state": {}}
        ],
    }


def window(window_id, percent=None, resets="2026-09-17T17:00:00Z"):
    entry = {"id": window_id, "resetsAt": resets}
    if percent is not None:
        entry["percentRemaining"] = percent
    return entry


def error_event(result) -> bool:
    return result.get("kind") == "error" and result.get("payload", {}).get("message") in {
        "quota-axi unavailable", "quota helper could not run", "provider setup incomplete", "usage poll failed",
    }


def test_source_identity_and_cadence_match_the_packet():
    source = QuotaUsageSource()
    assert source.source_id == "ai_usage"
    assert source.interval_seconds == 300
    assert source.stale_after == 900


def test_report_maps_to_rings_in_canonical_window_order():
    windows = [window("balance", 88.5), window("weekly", 40), window("five_hour", 62.0)]
    source = QuotaUsageSource(run_report=lambda p: recorded_report(p, windows))
    result = source.poll()
    assert result["kind"] == "update"
    assert result["payload"]["rings"] == [
        {"provider": "codex", "window": "five_hour", "label": "5h", "percent": 62.0},
        {"provider": "codex", "window": "weekly", "label": "7d", "percent": 40.0},
        {"provider": "codex", "window": "balance", "label": "Balance", "percent": 88.5},
        {"provider": "claude", "window": "five_hour", "label": "5h", "percent": 62.0},
        {"provider": "claude", "window": "weekly", "label": "7d", "percent": 40.0},
        {"provider": "claude", "window": "balance", "label": "Balance", "percent": 88.5},
    ]


def test_seven_day_is_the_weekly_window_under_its_alias_id():
    source = QuotaUsageSource(run_report=lambda p: recorded_report(p, [window("seven_day", 40)]))
    assert source.poll()["payload"]["rings"] == [
        {"provider": "codex", "window": "seven_day", "label": "7d", "percent": 40.0},
        {"provider": "claude", "window": "seven_day", "label": "7d", "percent": 40.0},
    ]


def test_both_seven_day_ids_in_one_report_yield_one_7d_ring_preferring_weekly():
    # The same subscription window under both ids (alias) must render one
    # "7d" ring per provider, not two; `weekly` wins when both are present.
    windows = [
        window("five_hour", 62.0),
        window("seven_day", 33.0),
        window("weekly", 40.0),
        window("balance", 88.5),
    ]
    source = QuotaUsageSource(run_report=lambda p: recorded_report(p, windows))
    assert source.poll()["payload"]["rings"] == [
        {"provider": "codex", "window": "five_hour", "label": "5h", "percent": 62.0},
        {"provider": "codex", "window": "weekly", "label": "7d", "percent": 40.0},
        {"provider": "codex", "window": "balance", "label": "Balance", "percent": 88.5},
        {"provider": "claude", "window": "five_hour", "label": "5h", "percent": 62.0},
        {"provider": "claude", "window": "weekly", "label": "7d", "percent": 40.0},
        {"provider": "claude", "window": "balance", "label": "Balance", "percent": 88.5},
    ]


def test_malformed_reports_fail_closed_to_the_error_event():
    for malformed in ({"providers": "nope"}, {"nope": 1}, [1, 2], "junk", None):
        source = QuotaUsageSource(run_report=lambda p, m=malformed: m)
        assert error_event(source.poll()), repr(malformed)


def test_a_raising_run_report_fails_closed_and_drops_partial_rings():
    def run_report(provider):
        if provider == "codex":
            return recorded_report("codex", [window("five_hour", 10)])
        raise RuntimeError("quota-axi exploded")

    assert error_event(QuotaUsageSource(run_report=run_report).poll())


def test_unknown_window_ids_are_ignored():
    windows = [window("mystery_window", 50), window("five_hour", 62)]
    source = QuotaUsageSource(run_report=lambda p: recorded_report(p, windows))
    rings = source.poll()["payload"]["rings"]
    assert [ring["window"] for ring in rings] == ["five_hour", "five_hour"]


def test_missing_or_invalid_percent_drops_the_ring():
    windows = [
        window("five_hour"),  # missing percentRemaining
        window("seven_day", "62"),  # non-numeric
        window("weekly", 101),  # above the range
        window("balance", -1),  # below the range
        window("weekly", 40),  # the one usable ring (last id wins)
    ]
    source = QuotaUsageSource(run_report=lambda p: recorded_report(p, windows))
    assert source.poll()["payload"]["rings"] == [
        {"provider": "codex", "window": "weekly", "label": "7d", "percent": 40.0},
        {"provider": "claude", "window": "weekly", "label": "7d", "percent": 40.0},
    ]


def test_poll_results_are_valid_events_for_the_runner():
    source = QuotaUsageSource(
        run_report=lambda p: recorded_report(p, [window("five_hour", 62.0)])
    )
    result = source.poll()
    event = event_from_dict({**result, "source_id": source.source_id}, now=1000.0)
    assert event.source_id == "ai_usage"
    assert event.kind == "update"
    assert event.payload["rings"][0]["percent"] == 62.0


def test_error_poll_results_are_valid_events_for_the_runner():
    def boom(provider):
        raise RuntimeError("x")

    result = QuotaUsageSource(run_report=boom).poll()
    event = event_from_dict({**result, "source_id": "ai_usage"}, now=1000.0)
    assert event.kind == "error"
    assert event.payload["message"] == "quota-axi unavailable"


# --- the real subprocess implementation, inspected without running it ---


def test_the_pinned_command_shape_without_running_the_binary():
    with patch("studio.sources.usage.subprocess.run") as run:
        run.return_value = subprocess.CompletedProcess([], 0, stdout=b"{}", stderr=b"")
        assert _run_quota_axi("codex") == {}
    assert run.call_args.args[0] == [
        QUOTA_AXI, "--provider", "codex", "--json", "--no-credential-refresh",
    ]
    assert run.call_args.kwargs["timeout"] == QUOTA_AXI_TIMEOUT_SECONDS == 20


def test_a_missing_binary_fails_closed():
    with patch(
        "studio.sources.usage.subprocess.run", side_effect=FileNotFoundError("nope")
    ):
        result = QuotaUsageSource(run_report=_run_quota_axi).poll()
        assert error_event(result)
        assert result["payload"]["message"] == "quota helper could not run"


def test_a_nonzero_exit_fails_closed():
    proc = subprocess.CompletedProcess([], 3, stdout=b"", stderr=b"boom")
    with patch("studio.sources.usage.subprocess.run", return_value=proc):
        result = QuotaUsageSource(run_report=_run_quota_axi).poll()
        assert error_event(result)
        assert result["payload"]["message"] == "usage poll failed"


def test_provider_setup_failures_are_safe_and_actionable():
    proc = subprocess.CompletedProcess([], 1, stdout=b"", stderr=b"login required token=do-not-expose")
    with patch("studio.sources.usage.subprocess.run", return_value=proc):
        result = QuotaUsageSource(run_report=_run_quota_axi).poll()
    assert result["payload"]["message"] == "provider setup incomplete"
    assert "do-not-expose" not in json.dumps(result)


def test_a_timeout_fails_closed():
    with patch(
        "studio.sources.usage.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd="quota-axi", timeout=20),
    ):
        assert error_event(QuotaUsageSource(run_report=_run_quota_axi).poll())


def test_unparseable_json_fails_closed():
    proc = subprocess.CompletedProcess([], 0, stdout=b"not json", stderr=b"")
    with patch("studio.sources.usage.subprocess.run", return_value=proc):
        assert error_event(QuotaUsageSource(run_report=_run_quota_axi).poll())


# --- the launchd PATH repair: the real subprocess's child environment ---
#
# Under studioctl/launchd the PATH is stripped, and quota-axi is a node
# script whose `#!/usr/bin/env node` shebang resolves against the CHILD's
# PATH: the poll fails closed with exit 127 (`env: node: No such file or
# directory`). These tests reproduce that shape with a fake "binary" whose
# shebang names a helper that also lives in the binary's directory. The
# real quota-axi is never executed here.


def _write_fake_quota_axi(directory):
    """A fake pinned binary plus its shebang helper, both in `directory`.

    The helper prints one report with a provider-less entry (valid for
    every polled provider) and, when `FAKE_QUOTA_AXI_ENV_DUMP` names a
    file, dumps the child environment it received.
    """
    helper = directory / "fake-quota-axi-helper"
    helper.write_text(
        "#!/bin/sh\n"
        'if [ -n "$FAKE_QUOTA_AXI_ENV_DUMP" ]; then\n'
        '  env > "$FAKE_QUOTA_AXI_ENV_DUMP"\n'
        "fi\n"
        "printf '%s\\n' '{\"providers\": [{\"windows\": [{\"id\": "
        '"five_hour", "percentRemaining": 62.0, "resetsAt": '
        '"2026-09-19T17:00:00Z"}]}]}'"'\n"
    )
    helper.chmod(0o755)
    binary = directory / "quota-axi"
    binary.write_text(f"#!/usr/bin/env {helper.name}\n")
    binary.chmod(0o755)
    return binary


TWO_FIVE_HOUR_RINGS = [
    {"provider": "codex", "window": "five_hour", "label": "5h", "percent": 62.0},
    {"provider": "claude", "window": "five_hour", "label": "5h", "percent": 62.0},
]


def test_the_real_poll_succeeds_when_the_path_is_launchd_stripped(
    tmp_path, monkeypatch
):
    # The fake binary sits in a temp directory that is NOT on the child's
    # PATH, so its `#!/usr/bin/env <helper>` shebang resolves only if the
    # runner augments the child environment with the binary's directory
    # (the launchd bug: env not augmented, `env <helper>` exits 127).
    binary = _write_fake_quota_axi(tmp_path)
    monkeypatch.setattr(usage, "QUOTA_AXI", str(binary))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    result = QuotaUsageSource(run_report=_run_quota_axi).poll()
    assert result == {"kind": "update", "payload": {"rings": TWO_FIVE_HOUR_RINGS}}


def test_the_child_environment_is_augmented_never_replaced(tmp_path, monkeypatch):
    binary = _write_fake_quota_axi(tmp_path)
    monkeypatch.setattr(usage, "QUOTA_AXI", str(binary))
    dump = tmp_path / "child-env.txt"
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("TD_PACKET_SENTINEL", "flows-through")
    monkeypatch.setenv("FAKE_QUOTA_AXI_ENV_DUMP", str(dump))
    assert QuotaUsageSource(run_report=_run_quota_axi).poll()["kind"] == "update"
    child = dict(
        line.split("=", 1) for line in dump.read_text().splitlines() if "=" in line
    )
    # HOME and arbitrary inherited variables reach the child untouched
    # (quota-axi reads credentials under HOME)...
    assert child["HOME"] == os.environ["HOME"]
    assert child["TD_PACKET_SENTINEL"] == "flows-through"
    # ...and the only change is the binary's directory prefixed onto PATH.
    assert child["PATH"] == f"{tmp_path}{os.pathsep}/usr/bin:/bin"


def test_an_injected_run_report_never_spawns_under_a_stripped_path(
    tmp_path, monkeypatch
):
    # The injection seam must bypass the subprocess path entirely: even
    # with a launchd-stripped PATH and a binary constant pointing at the
    # fake, an injected report never spawns and never builds a child env.
    binary = _write_fake_quota_axi(tmp_path)
    monkeypatch.setattr(usage, "QUOTA_AXI", str(binary))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    with patch(
        "studio.sources.usage.subprocess.run",
        side_effect=AssertionError("injected run_report must not spawn"),
    ):
        source = QuotaUsageSource(
            run_report=lambda p: recorded_report(p, [window("five_hour", 62.0)])
        )
        assert source.poll()["payload"]["rings"] == TWO_FIVE_HOUR_RINGS


# --- registration: builtins and demo fixtures never co-register ---


def test_quota_source_is_registered_and_source_id_lists_stay_unique():
    # Red at base: BUILTIN_SOURCES was empty and this source did not exist.
    assert any(isinstance(s, QuotaUsageSource) for s in BUILTIN_SOURCES)
    builtin_ids = [s.source_id for s in BUILTIN_SOURCES]
    assert len(builtin_ids) == len(set(builtin_ids))
    # --demo-sources stands IN for the builtins (main.py passes exactly one
    # list), so no source id can ever register twice in one Studio.
    demo_ids = [s.source_id for s in demo_sources()]
    assert len(demo_ids) == len(set(demo_ids))
    assert set(demo_ids) == {"weather", "ai_usage", "push:demo", "system", "news", "sports_scores"}
    assert PROVIDERS == ("codex", "claude")

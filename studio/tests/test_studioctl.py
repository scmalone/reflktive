from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
import subprocess
import time


PROJECT_ROOT = Path(__file__).resolve().parents[2]
STUDIOCTL = PROJECT_ROOT / "scripts" / "studioctl"


def run_studioctl(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    return subprocess.run(
        ["zsh", str(STUDIOCTL), *args],
        cwd=PROJECT_ROOT,
        env=merged_env,
        text=True,
        capture_output=True,
        check=False,
    )


def write_executable(path: Path, body: str) -> None:
    path.write_text(f"#!/bin/zsh\n{body}", encoding="utf-8")
    path.chmod(0o755)


def fake_process_tools(
    tmp_path: Path,
    *,
    listener_output: str,
    listener_cwd: Path,
    command: str = "python -u -m studio.main --port 48911",
    curl_exit: int = 0,
) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    write_executable(
        bin_dir / "lsof",
        f'''if [[ "$*" == *"-iTCP:48911"* ]]; then
  print -r -- "{listener_output}"
else
  print -r -- "p4242"
  print -r -- "n{listener_cwd}"
fi
''',
    )
    write_executable(bin_dir / "ps", f'print -r -- "{command}"\n')
    write_executable(bin_dir / "curl", f"exit {curl_exit}\n")
    return {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "THERMALRIGHT_STUDIO_ROOT": str(listener_cwd),
        "THERMALRIGHT_STUDIO_PORT": "48911",
    }


def fake_runtime_environment(tmp_path: Path) -> tuple[dict[str, str], Path]:
    root = tmp_path / "project"
    bin_dir = tmp_path / "bin"
    runtime = tmp_path / "fake-python"
    pid_file = tmp_path / "studio.pid"
    health_file = tmp_path / "studio.healthy"
    benchmark_log = tmp_path / "benchmark.log"
    preflight_log = tmp_path / "preflight.log"
    root.mkdir()
    bin_dir.mkdir()
    (root / "scripts").mkdir()
    write_executable(
        root / "scripts" / "preflight-studio.sh",
        'print -r -- "preflight-ran" >> "$FAKE_PREFLIGHT_LOG"\n',
    )
    write_executable(
        runtime,
        '''if [[ "${1:-}" == "-c" ]]; then
  [[ "${3:-}" == "studioctl-renderer-check" ]] && exit 0
  print -n -- "fake-jpeg" > "$4"
  exit 0
fi
if [[ "${1:-}" == "scripts/benchmark-panel-rate.py" ]]; then
  print -r -- "benchmark-ran" >> "$FAKE_BENCHMARK_LOG"
  exit 0
fi
print -r -- "$$" > "$FAKE_PID_FILE"
if [[ -n "${FAKE_BOOT_DELAY:-}" ]]; then sleep "$FAKE_BOOT_DELAY"; fi
print -r -- "healthy" > "$FAKE_HEALTH_FILE"
trap 'rm -f -- "$FAKE_PID_FILE"; exit 0' TERM INT
while true; do sleep 0.1; done
''',
    )
    write_executable(
        bin_dir / "lsof",
        '''if [[ "$*" == *"-iTCP:"* ]]; then
  [[ -f "$FAKE_PID_FILE" ]] && cat "$FAKE_PID_FILE"
else
  print -r -- "p${FAKE_PID:-$(cat "$FAKE_PID_FILE" 2>/dev/null)}"
  print -r -- "n$THERMALRIGHT_STUDIO_ROOT"
fi
''',
    )
    write_executable(
        bin_dir / "ps",
        'print -r -- "fake-python -u -m studio.main --port $THERMALRIGHT_STUDIO_PORT"\n',
    )
    write_executable(
        bin_dir / "curl",
        '[[ "${FAKE_CURL_NEVER:-0}" == 1 ]] && exit 1\nif [[ -n "${FAKE_HEALTH_FILE:-}" ]]; then [[ -f "$FAKE_HEALTH_FILE" ]]; else [[ -f "$FAKE_PID_FILE" ]]; fi\n',
    )
    write_executable(
        bin_dir / "launchctl",
        '''case "$1" in
  print)
    [[ -f "$FAKE_PID_FILE" ]] && kill -0 "$(cat "$FAKE_PID_FILE")" 2>/dev/null
    ;;
  submit)
    [[ "${FAKE_SUBMIT_FAIL:-0}" == 1 ]] && exit 7
    while [[ "$1" != "--" ]]; do shift; done
    shift
    [[ -n "${FAKE_SUBMIT_LOG:-}" ]] && print -r -- "$*" >> "$FAKE_SUBMIT_LOG"
    "$@" >/dev/null 2>&1 &
    for _ in {1..50}; do
      [[ -f "$FAKE_PID_FILE" ]] && exit 0
      sleep 0.01
    done
    exit 0
    ;;
  remove)
    if [[ -f "$FAKE_PID_FILE" ]]; then
      kill "$(cat "$FAKE_PID_FILE")" 2>/dev/null || true
    fi
    ;;
  *) exit 1 ;;
esac
''',
    )
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "THERMALRIGHT_STUDIO_ROOT": str(root),
        "THERMALRIGHT_STUDIO_PYTHON": str(runtime),
        "THERMALRIGHT_STUDIO_PORT": "48912",
        "THERMALRIGHT_STUDIO_LOG": str(tmp_path / "studio.log"),
        "THERMALRIGHT_STUDIO_LAUNCH_LABEL": "test.thermalright.studio",
        "FAKE_PID_FILE": str(pid_file),
        "FAKE_HEALTH_FILE": str(health_file),
        "FAKE_BENCHMARK_LOG": str(benchmark_log),
        "FAKE_PREFLIGHT_LOG": str(preflight_log),
    }
    return env, pid_file


def stop_fake_runtime(env: dict[str, str], pid_file: Path) -> None:
    if not pid_file.exists():
        return
    run_studioctl("stop", env=env)
    for _ in range(50):
        if not pid_file.exists():
            return
        time.sleep(0.02)


def test_script_has_valid_zsh_syntax() -> None:
    result = subprocess.run(
        ["zsh", "-n", str(STUDIOCTL)],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_usage_lists_every_supported_command() -> None:
    result = run_studioctl()
    assert result.returncode == 1
    assert "{status|stop|restart|templates|test-video|benchmark-video}" in result.stderr


def test_templates_lists_repo_and_local_template_folders(tmp_path: Path) -> None:
    local = tmp_path / "widgets" / "mine"
    local.mkdir(parents=True)
    (local / "manifest.json").write_text('{"version": 1, "label": "Mine"}')
    (local / "template.html").write_text("<p>x</p>")
    result = run_studioctl("templates", env={
        "THERMALRIGHT_DISPLAY_DATA_DIR": str(tmp_path),
        "THERMALRIGHT_STUDIO_PYTHON": sys.executable,
    })
    assert result.returncode == 0, result.stderr
    assert re.search(r"^big_number\s+repo\s+loaded\s+Big number$", result.stdout, re.M)
    assert re.search(r"^mine\s+local\s+loaded\s+Mine$", result.stdout, re.M)


def test_status_reports_stopped_when_test_port_has_no_listener(tmp_path: Path) -> None:
    result = run_studioctl(
        "status",
        env={
            "THERMALRIGHT_STUDIO_ROOT": str(tmp_path),
            "THERMALRIGHT_STUDIO_PORT": "48910",
        },
    )
    assert result.returncode == 1
    assert "RUNTIME_MISSING" in result.stderr
    assert "scripts/bootstrap-studio.sh" in result.stderr


def test_status_correlates_canonical_listener_and_http_health(tmp_path: Path) -> None:
    env = fake_process_tools(
        tmp_path,
        listener_output="4242",
        listener_cwd=tmp_path,
    )
    result = run_studioctl("status", env=env)
    assert result.returncode == 0, result.stderr
    assert "Studio: running (pid 4242" in result.stdout
    assert "HTTP: healthy" in result.stdout


def test_status_refuses_to_control_noncanonical_listener(tmp_path: Path) -> None:
    expected_root = tmp_path / "expected"
    expected_root.mkdir()
    foreign_root = tmp_path / "foreign"
    foreign_root.mkdir()
    env = fake_process_tools(
        tmp_path,
        listener_output="4242",
        listener_cwd=foreign_root,
    )
    env["THERMALRIGHT_STUDIO_ROOT"] = str(expected_root)
    result = run_studioctl("status", env=env)
    assert result.returncode == 1
    assert "UNRECOGNIZED_PROCESS" in result.stderr
    assert "pid 4242" in result.stderr
    assert str(foreign_root) not in result.stderr
    stopped = run_studioctl("stop", env=env)
    assert stopped.returncode == 1
    assert "UNRECOGNIZED_PROCESS" in stopped.stderr
    assert "Stopping Studio" not in stopped.stdout


def test_status_rejects_multiple_port_listeners(tmp_path: Path) -> None:
    env = fake_process_tools(
        tmp_path,
        listener_output="4242\n4243",
        listener_cwd=tmp_path,
    )
    result = run_studioctl("status", env=env)
    assert result.returncode == 1
    assert "PORT_IN_USE" in result.stderr
    assert "pids 4242 4243" in result.stderr


def test_status_fails_when_http_is_unhealthy(tmp_path: Path) -> None:
    env = fake_process_tools(
        tmp_path,
        listener_output="4242",
        listener_cwd=tmp_path,
        curl_exit=1,
    )
    result = run_studioctl("status", env=env)
    assert result.returncode == 1
    assert "HTTP: not responding" in result.stdout
    assert "HTTP_UNHEALTHY" in result.stderr
    assert "local log" in result.stderr


def test_benchmark_requires_explicit_panel_flag() -> None:
    result = run_studioctl("benchmark-video", "movie.mov")
    assert result.returncode == 1
    assert "sends frames to the physical panel" in result.stderr


def test_test_video_requires_exactly_one_path() -> None:
    result = run_studioctl("test-video")
    assert result.returncode == 1
    assert "usage: studioctl test-video <local-video-path>" in result.stderr


def test_restart_status_stop_lifecycle_with_isolated_runtime(tmp_path: Path) -> None:
    env, pid_file = fake_runtime_environment(tmp_path)
    try:
        restarted = run_studioctl("restart", env=env)
        assert restarted.returncode == 0, restarted.stderr
        assert "HTTP: healthy" in restarted.stdout
        assert pid_file.exists()

        status = run_studioctl("status", env=env)
        assert status.returncode == 0, status.stderr
        assert "Studio: running" in status.stdout
        assert "HTTP: healthy" in status.stdout

        stopped = run_studioctl("stop", env=env)
        assert stopped.returncode == 0, stopped.stderr
        assert "Studio: stopped" in stopped.stdout
        assert not pid_file.exists()

        stopped_again = run_studioctl("stop", env=env)
        assert stopped_again.returncode == 0, stopped_again.stderr
        assert "already stopped" in stopped_again.stdout
    finally:
        stop_fake_runtime(env, pid_file)


def test_benchmark_stops_and_restores_running_runtime(tmp_path: Path) -> None:
    env, pid_file = fake_runtime_environment(tmp_path)
    benchmark_log = Path(env["FAKE_BENCHMARK_LOG"])
    try:
        restarted = run_studioctl("restart", env=env)
        assert restarted.returncode == 0, restarted.stderr
        original_pid = pid_file.read_text(encoding="utf-8").strip()

        benchmarked = run_studioctl(
            "benchmark-video",
            "--panel",
            "movie.mov",
            env=env,
        )
        assert benchmarked.returncode == 0, benchmarked.stderr
        assert "Benchmark payload: video-frame JPEG (9 bytes)" in benchmarked.stdout
        assert "Restoring canonical Studio" in benchmarked.stdout
        assert benchmark_log.read_text(encoding="utf-8") == "benchmark-ran\n"
        assert pid_file.exists()
        assert pid_file.read_text(encoding="utf-8").strip() != original_pid
    finally:
        stop_fake_runtime(env, pid_file)


def test_benchmark_preflights_when_runtime_is_already_stopped(tmp_path: Path) -> None:
    env, pid_file = fake_runtime_environment(tmp_path)
    preflight_log = Path(env["FAKE_PREFLIGHT_LOG"])
    benchmarked = run_studioctl(
        "benchmark-video",
        "--panel",
        "movie.mov",
        env=env,
    )
    assert benchmarked.returncode == 0, benchmarked.stderr
    assert preflight_log.read_text(encoding="utf-8") == "preflight-ran\n"
    assert not pid_file.exists()


def test_restart_reports_early_runtime_exit(tmp_path: Path) -> None:
    env, pid_file = fake_runtime_environment(tmp_path)
    write_executable(
        Path(env["THERMALRIGHT_STUDIO_PYTHON"]),
        '''if [[ "${1:-}" == "-c" && "${3:-}" == "studioctl-renderer-check" ]]; then exit 0; fi
exit 9
''',
    )
    result = run_studioctl("restart", env=env)
    assert result.returncode == 1
    assert "STARTUP_EXITED" in result.stderr
    assert "local log" in result.stderr
    assert not pid_file.exists()


def test_restart_reports_missing_renderer_and_no_panel_requirement(tmp_path: Path) -> None:
    env, _pid_file = fake_runtime_environment(tmp_path)
    write_executable(Path(env["THERMALRIGHT_STUDIO_PYTHON"]), "exit 9\n")
    result = run_studioctl("restart", env=env)
    assert result.returncode == 1
    assert "RENDERER_MISSING" in result.stderr
    assert "no-panel preview also needs Chromium" in result.stderr
    assert "scripts/bootstrap-studio.sh" in result.stderr


def test_status_checks_the_pinned_chromium_headless_shell(tmp_path: Path) -> None:
    import playwright

    catalog = json.loads((Path(playwright.__file__).parent / "driver/package/browsers.json").read_text())
    revision = next(item["revision"] for item in catalog["browsers"] if item["name"] == "chromium")
    cache = tmp_path / "browser cache"
    chrome = cache / f"chromium-{revision}" / "chrome-mac-arm64" / "Google Chrome for Testing"
    chrome.parent.mkdir(parents=True)
    write_executable(chrome, "exit 0\n")
    env = fake_process_tools(tmp_path, listener_output="", listener_cwd=tmp_path)
    env.update(THERMALRIGHT_STUDIO_PYTHON=sys.executable, PLAYWRIGHT_BROWSERS_PATH=str(cache))

    missing_shell = run_studioctl("status", env=env)
    assert missing_shell.returncode == 1
    assert "RENDERER_MISSING" in missing_shell.stderr
    assert "headless renderer" in missing_shell.stderr

    shell = cache / f"chromium_headless_shell-{revision}" / "chrome-headless-shell-mac-arm64" / "chrome-headless-shell"
    shell.parent.mkdir(parents=True)
    write_executable(shell, "exit 0\n")
    ready = run_studioctl("status", env=env)
    assert ready.returncode == 0, ready.stderr
    assert ready.stdout == "Studio: stopped\n"


def test_restart_reports_missing_runtime_with_bootstrap_action(tmp_path: Path) -> None:
    env, _pid_file = fake_runtime_environment(tmp_path)
    env["THERMALRIGHT_STUDIO_PYTHON"] = str(tmp_path / "missing-python")
    result = run_studioctl("restart", env=env)
    assert result.returncode == 1
    assert "RUNTIME_MISSING" in result.stderr
    assert "scripts/bootstrap-studio.sh" in result.stderr


def test_restart_reports_launchd_submit_failure_and_preserves_log(tmp_path: Path) -> None:
    env, _pid_file = fake_runtime_environment(tmp_path)
    log = Path(env["THERMALRIGHT_STUDIO_LOG"])
    log.write_text("previous startup details\n", encoding="utf-8")
    env["FAKE_SUBMIT_FAIL"] = "1"
    result = run_studioctl("restart", env=env)
    assert result.returncode == 1
    assert "LAUNCHD_SUBMIT_FAILED" in result.stderr
    assert "check that your macOS session is available" in result.stderr
    assert log.read_text(encoding="utf-8") == "previous startup details\n"


def test_restart_times_out_cleans_its_job_and_preserves_existing_log(tmp_path: Path) -> None:
    env, pid_file = fake_runtime_environment(tmp_path)
    log = Path(env["THERMALRIGHT_STUDIO_LOG"])
    log.write_text("previous startup details\n", encoding="utf-8")
    write_executable(Path(env["PATH"].split(":", 1)[0]) / "sleep", "exit 0\n")
    env.update(FAKE_CURL_NEVER="1", THERMALRIGHT_STUDIO_STARTUP_CHECKS="5")
    result = run_studioctl("restart", env=env)
    assert result.returncode == 1
    assert "STARTUP_TIMEOUT" in result.stderr
    assert "local log" in result.stderr
    for _ in range(50):
        if not pid_file.exists():
            break
        time.sleep(0.02)
    assert not pid_file.exists()
    assert log.read_text(encoding="utf-8") == "previous startup details\n"


def test_restart_supports_preview_only_mode_without_changing_entry_point(tmp_path: Path) -> None:
    env, pid_file = fake_runtime_environment(tmp_path)
    env["THERMALRIGHT_STUDIO_NO_PANEL"] = "1"
    submit_log = tmp_path / "submit.log"
    env["FAKE_SUBMIT_LOG"] = str(submit_log)
    try:
        result = run_studioctl("restart", env=env)
        assert result.returncode == 0, result.stderr
        assert "preview only; panel disabled" in result.stdout
        assert "--no-panel" in submit_log.read_text(encoding="utf-8")
    finally:
        stop_fake_runtime(env, pid_file)


def test_restart_waits_for_slow_but_healthy_boot(tmp_path: Path) -> None:
    env, pid_file = fake_runtime_environment(tmp_path)
    env["FAKE_BOOT_DELAY"] = "0.35"
    try:
        started = time.monotonic()
        result = run_studioctl("restart", env=env)
        elapsed = time.monotonic() - started
        assert result.returncode == 0, result.stderr
        assert elapsed >= 0.3
        assert "HTTP: healthy" in result.stdout
    finally:
        stop_fake_runtime(env, pid_file)


def test_finder_launcher_cancel_does_not_start_runtime(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    write_executable(bin_dir / "osascript", 'print -r -- "cancel"\n')
    result = subprocess.run(
        ["zsh", str(PROJECT_ROOT / "scripts" / "Reflktive.command")],
        cwd=PROJECT_ROOT,
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_finder_preview_fallback_reports_success_and_open_requires_http(tmp_path: Path) -> None:
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    launcher = scripts / "Reflktive.command"
    launcher.write_text((PROJECT_ROOT / "scripts" / launcher.name).read_text())
    write_executable(
        scripts / "studioctl",
        """if [[ "$1" == status ]]; then
  print "Studio: stopped"
  exit 0
fi
if [[ "${THERMALRIGHT_STUDIO_NO_PANEL:-0}" == 1 ]]; then exit 0; fi
print -u2 "STARTUP_TIMEOUT"
exit 1
""",
    )
    write_executable(scripts / "osascript", 'print -r -- "Start Preview Only"\n')
    write_executable(scripts / "open", 'print -r -- "$*" >> "$OPENED_FILE"\n')
    opened = tmp_path / "opened"
    env = {**os.environ, "PATH": f"{scripts}:{os.environ['PATH']}", "OPENED_FILE": str(opened)}
    stopped = subprocess.run(["zsh", str(launcher), "open"], env=env, capture_output=True)
    assert stopped.returncode == 1
    assert not opened.exists()
    fallback = subprocess.run(["zsh", str(launcher), "start"], env=env, capture_output=True)
    assert fallback.returncode == 0
    assert "127.0.0.1" in opened.read_text()


def _submitted_command(tmp_path: Path, driver: str | None) -> str:
    env, pid_file = fake_runtime_environment(tmp_path)
    submit_log = tmp_path / "submit.log"
    env["FAKE_SUBMIT_LOG"] = str(submit_log)
    if driver is not None:
        env["THERMALRIGHT_PANEL_DRIVER"] = driver
    try:
        restarted = run_studioctl("restart", env=env)
        assert restarted.returncode == 0, restarted.stderr
        assert f"(panel driver: {driver or 'native'})" in restarted.stdout
    finally:
        stop_fake_runtime(env, pid_file)
    return submit_log.read_text()


def test_start_passes_the_default_native_driver_into_the_launchd_job(tmp_path: Path, monkeypatch) -> None:
    # The preflight runs this suite from a shell that may itself set the driver.
    monkeypatch.delenv("THERMALRIGHT_PANEL_DRIVER", raising=False)
    assert "THERMALRIGHT_PANEL_DRIVER=native" in _submitted_command(tmp_path, None)


def test_restart_rejects_retired_driver_before_preflight_or_stop(tmp_path: Path) -> None:
    env, pid_file = fake_runtime_environment(tmp_path)
    env["THERMALRIGHT_PANEL_DRIVER"] = "trcc"
    result = run_studioctl("restart", env=env)
    assert result.returncode != 0
    assert "retired" in result.stderr
    assert not Path(env["FAKE_PREFLIGHT_LOG"]).exists()
    assert not pid_file.exists()


def test_stop_rejects_retired_driver_without_stopping_existing_runtime(tmp_path: Path) -> None:
    env, pid_file = fake_runtime_environment(tmp_path)
    try:
        started = run_studioctl("restart", env=env)
        assert started.returncode == 0, started.stderr
        original_pid = pid_file.read_text()
        env["THERMALRIGHT_PANEL_DRIVER"] = "trcc"
        result = run_studioctl("stop", env=env)
        assert result.returncode != 0
        assert "retired" in result.stderr
        assert pid_file.read_text() == original_pid
    finally:
        env.pop("THERMALRIGHT_PANEL_DRIVER", None)
        stop_fake_runtime(env, pid_file)


def test_public_restart_does_not_require_maintainer_preflight(tmp_path: Path) -> None:
    env, pid_file = fake_runtime_environment(tmp_path)
    try:
        result = run_studioctl("restart", env=env)
        assert result.returncode == 0, result.stderr
        assert not Path(env["FAKE_PREFLIGHT_LOG"]).exists()
    finally:
        stop_fake_runtime(env, pid_file)


def test_maintainer_restart_keeps_preflight(tmp_path: Path) -> None:
    env, pid_file = fake_runtime_environment(tmp_path)
    env["THERMALRIGHT_STUDIO_MAINTAINER_PREFLIGHT"] = "1"
    try:
        result = run_studioctl("restart", env=env)
        assert result.returncode == 0, result.stderr
        assert Path(env["FAKE_PREFLIGHT_LOG"]).read_text() == "preflight-ran\n"
    finally:
        stop_fake_runtime(env, pid_file)


def test_launchd_command_receives_isolated_data_and_source_settings(tmp_path: Path) -> None:
    env, pid_file = fake_runtime_environment(tmp_path)
    log = tmp_path / "submit.log"
    env.update(FAKE_SUBMIT_LOG=str(log), THERMALRIGHT_DISPLAY_DATA_DIR=str(tmp_path / "data with spaces"), THERMALRIGHT_DISABLE_BUILTIN_SOURCES="1")
    try:
        result = run_studioctl("restart", env=env)
        assert result.returncode == 0, result.stderr
        command = log.read_text()
        assert f"THERMALRIGHT_DISPLAY_DATA_DIR={env['THERMALRIGHT_DISPLAY_DATA_DIR']}" in command
        assert "THERMALRIGHT_DISABLE_BUILTIN_SOURCES=1" in command
    finally:
        stop_fake_runtime(env, pid_file)

#!/usr/bin/env python3
"""Browser-level acceptance gate for the normal-Studio video path.

This is the regression gate Wayfinder #24 asks for: it drives a real Studio in
a real browser through the file picker, so a failure that only shows up in the
browser -- an unreported playback error, a frozen preview, a Stop that never
restores the scene -- fails the run instead of passing silently.  The previous
acceptance client waited only for a playing frame, which is exactly how the
launchd ffmpeg failure reached the user unreported.

It never touches the panel (`--no-panel`), uses its own port and data
directory so a canonical Studio can keep running, and stages only a generated
fixture unless `--fixture` names a local file.

Usage:
    python3 scripts/acceptance-video-browser.py [--fixture PATH] [--port N] [--headed]
"""
from __future__ import annotations

import argparse
import base64
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from studio.video import find_ffmpeg  # noqa: E402

DEFAULT_PORT = 8912
LAUNCHD_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
SERVER_START_TIMEOUT = 30.0
PLAY_OBSERVATION_SECONDS = 4.0
REQUIRED_DISTINCT_FRAMES = 3


class AcceptanceFailure(RuntimeError):
    pass


def log(message: str) -> None:
    print(f"[acceptance] {message}", flush=True)


def make_fixture(directory: Path) -> Path:
    """Render a short, non-sensitive local clip so no private media is needed."""
    fixture = directory / "acceptance-fixture.mp4"
    subprocess.run(
        [
            find_ffmpeg(), "-nostdin", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc=size=640x240:rate=15:duration=3",
            "-pix_fmt", "yuv420p", str(fixture),
        ],
        check=True,
    )
    return fixture


def wait_for_http(url: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, OSError) as exc:
            last = exc
        time.sleep(0.3)
    raise AcceptanceFailure(f"studio did not answer {url} within {timeout}s ({last})")


def start_studio(port: int, data_dir: Path, env_overrides: dict[str, str]) -> subprocess.Popen:
    env = dict(os.environ, **env_overrides)
    process = subprocess.Popen(
        [sys.executable, "-m", "studio.main", "--no-panel", "--port", str(port), "--data-dir", str(data_dir)],
        cwd=str(PROJECT_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        wait_for_http(f"http://127.0.0.1:{port}/", SERVER_START_TIMEOUT)
    except AcceptanceFailure:
        stop_studio(process)
        raise
    return process


def stop_studio(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def preview_payload(page) -> tuple[str, bytes] | None:
    """Return the Live frame's (mime, bytes), or None before the first frame.

    S05a: `#preview` shows the Edit draft unless the owner switches to Live, so
    this reads `liveSrc` - what the panel is actually being sent."""
    src = page.evaluate("() => liveSrc || ''")
    if not src.startswith("data:"):
        return None
    header, _, encoded = src.partition(",")
    mime = header[len("data:"):].split(";")[0]
    return mime, base64.b64decode(encoded)


def status_text(page) -> str:
    return page.evaluate("() => document.getElementById('videoStatus')?.textContent || ''")


def chosen_text(page) -> str:
    return page.evaluate("() => document.getElementById('videoChosen')?.textContent || ''")


def check_video_controls_survive_scene_tick(page) -> None:
    """A live-widget tick must not replace an in-progress file picker."""
    page.evaluate("() => { window.__videoFileBeforeTick = document.getElementById('videoFile'); }")
    page.wait_for_timeout(1500)
    if not page.evaluate(
        "() => window.__videoFileBeforeTick === document.getElementById('videoFile')"
    ):
        raise AcceptanceFailure("the scene tick replaced the video file input")


def check_playback(page, fixture: Path) -> None:
    log("selecting the fixture through the picker")
    page.set_input_files("#videoFile", str(fixture))
    page.wait_for_function(
        "() => document.getElementById('videoChosen')?.textContent?.includes('acceptance-fixture.mp4')",
        timeout=15000,
    )
    if str(fixture) in page.content():
        raise AcceptanceFailure("the page exposed the fixture's absolute path")

    log("starting playback")
    page.click("#startVideo")

    frames: list[bytes] = []
    mimes: set[str] = set()
    deadline = time.monotonic() + PLAY_OBSERVATION_SECONDS
    while time.monotonic() < deadline:
        payload = preview_payload(page)
        if payload is not None and payload[0] == "image/jpeg":
            mimes.add(payload[0])
            if not frames or payload[1] != frames[-1]:
                frames.append(payload[1])
        status = status_text(page)
        if "error" in status.lower() or "not found" in status.lower():
            raise AcceptanceFailure(f"playback reported an error in the UI: {status}")
        page.wait_for_timeout(100)

    if "image/jpeg" not in mimes:
        raise AcceptanceFailure(f"no JPEG playback preview appeared (status: {status_text(page)!r})")
    if len(frames) < REQUIRED_DISTINCT_FRAMES:
        raise AcceptanceFailure(
            f"expected at least {REQUIRED_DISTINCT_FRAMES} distinct playback frames, saw {len(frames)}"
        )
    log(f"observed {len(frames)} distinct JPEG frames "
        f"({min(len(f) for f in frames)}-{max(len(f) for f in frames)} bytes)")

    log("stopping playback")
    page.click("#stopVideo")
    page.wait_for_function(
        "() => (liveSrc || '').startsWith('data:image/png')",
        timeout=15000,
    )
    payload = preview_payload(page)
    if payload is None or payload[0] != "image/png":
        raise AcceptanceFailure("Stop did not restore a rendered PNG scene")
    if "stopped" not in status_text(page).lower():
        raise AcceptanceFailure(f"Stop left the UI status at {status_text(page)!r}")
    log("Stop restored the PNG scene")


def check_error_visibility(page, fixture: Path) -> None:
    """A missing ffmpeg must be visible in the Studio, not only in the log."""
    log("selecting the fixture against a Studio with no usable ffmpeg")
    page.set_input_files("#videoFile", str(fixture))
    page.wait_for_function(
        "() => document.getElementById('videoChosen')?.textContent?.includes('acceptance-fixture.mp4')",
        timeout=15000,
    )
    page.click("#startVideo")
    page.wait_for_function(
        "() => /not an executable file|was not found/.test(document.getElementById('videoStatus')?.textContent || '')",
        timeout=15000,
    )
    log(f"error surfaced in the UI: {status_text(page)!r}")


def run(fixture_arg: str | None, port: int, headed: bool) -> None:
    from playwright.sync_api import sync_playwright

    workspace = Path(tempfile.mkdtemp(prefix="studio-acceptance-"))
    fixture = Path(fixture_arg).expanduser().resolve() if fixture_arg else make_fixture(workspace)
    if not fixture.is_file():
        raise AcceptanceFailure(f"fixture not found: {fixture}")

    absent_ffmpeg = workspace / "no-such-ffmpeg"
    scenarios = [
        # Playback runs under launchd's own default PATH, which never contains
        # Homebrew's directory. That is the exact environment the reported
        # failure came from, so this scenario stays red against any Studio that
        # depends on the launch PATH to find ffmpeg.
        ("playback and Stop under launchd's PATH", {"PATH": LAUNCHD_PATH}, check_playback, port),
        ("error visibility", {"STUDIO_FFMPEG": str(absent_ffmpeg)}, check_error_visibility, port + 1),
    ]

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=not headed)
            try:
                for name, env_overrides, check, scenario_port in scenarios:
                    log(f"--- scenario: {name} (port {scenario_port}) ---")
                    data_dir = workspace / f"data-{scenario_port}"
                    data_dir.mkdir(parents=True, exist_ok=True)
                    server = start_studio(scenario_port, data_dir, env_overrides)
                    page = browser.new_page()
                    try:
                        page.goto(f"http://127.0.0.1:{scenario_port}/")
                        # Video controls are available in the Debug editor.
                        page.click("#debugSwitch", timeout=15000)
                        page.click("#addWidgetOpen", timeout=15000)
                        page.click('.palette-card[data-widget="video"]')
                        page.click('.placement-popover [data-place="center"]')
                        page.wait_for_selector("#videoFile", timeout=15000)
                        check_video_controls_survive_scene_tick(page)
                        check(page, fixture)
                    finally:
                        page.close()
                        stop_studio(server)
            finally:
                browser.close()
    finally:
        shutil.rmtree(workspace, ignore_errors=True)

    leftovers = sorted(Path(tempfile.gettempdir()).glob("studio-video-*/*"))
    if leftovers:
        raise AcceptanceFailure(f"staged media survived cleanup: {leftovers}")
    log("no staged media survived cleanup")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", help="local video file to use instead of a generated clip")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--headed", action="store_true", help="watch the run in a visible browser")
    args = parser.parse_args()

    try:
        run(args.fixture, args.port, args.headed)
    except AcceptanceFailure as exc:
        print(f"[acceptance] FAILED: {exc}", file=sys.stderr)
        return 1
    log("PASSED: picker, playback, error visibility, and Stop restoration")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

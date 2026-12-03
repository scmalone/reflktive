#!/usr/bin/env python3
"""Browser gate: a closed runtime connection is shown, never silent.

In-process Studio (own port, temporary data directory), real Chromium, a
counting fake panel sender. No real panel, no canonical Studio. Reuses the
S05a harness.

Cases: after the page's websocket closes (what a Studio restart does to an
open tab) the Console says so in words with a Reload button, an edit attempt
neither throws nor claims success, and once Studio answers again the page
reloads itself onto a live connection.

Usage:
    python3 scripts/acceptance-studio-ws-closed-browser.py [--port N] [--headed]
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("s05a_gate", HERE / "acceptance-studio-s05a-console-browser.py")
s05a = importlib.util.module_from_spec(_spec)
sys.modules["s05a_gate"] = s05a
_spec.loader.exec_module(s05a)

AcceptanceFailure = s05a.AcceptanceFailure
require = s05a.require
log = s05a.log

DEFAULT_PORT = 8990


def slots():
    return [s05a.scene_dict([s05a.region("clock")], layout="full"), None, None, None]


def group_closed(browser, base: str, errors: list[str]) -> None:
    client = s05a.open_client(browser, base, errors)
    try:
        require(client.js("() => !document.getElementById('connBanner')"), "banner shown while connected")
        client.js("() => { window.__marker = 1; ws.close(); }")
        client.wait("() => !!document.getElementById('connBanner')")
        text = client.js("() => document.getElementById('connBanner').textContent.replace(/\\s+/g, ' ').trim()")
        require("lost" in text.lower() and "Reload" in text, f"banner text is {text!r}")
        # An edit on the dead connection must be refused visibly, not thrown.
        client.js("() => sendOp({ type: 'setWidget', region: 0, widget: 'sessions' })")
        require(client.js("() => scene.regions[0].widget") == "clock", "scene changed on a closed connection")
        require(client.js("() => !!document.getElementById('connBanner')"), "banner went away after an edit attempt")
        # Studio is still up, so the page brings itself back.
        client.page.wait_for_function("() => window.__marker !== 1", timeout=15000)
        client.page.wait_for_function("() => ws.readyState === 1 && !document.getElementById('connBanner')", timeout=15000)
        log("closed connection shown, edit refused, page reloaded onto a live connection")
    finally:
        client.close()


def run(port: int, headed: bool) -> None:
    from playwright.sync_api import sync_playwright

    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="studio-wsclosed-gate-") as directory:
        root = Path(directory)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=not headed)
                try:
                    sink = s05a.Sink()
                    with s05a.studio_server(port, root, slots=slots(), tick=0.0, sender=sink) as (base, *_):
                        group_closed(browser, base, errors)
                finally:
                    browser.close()
        finally:
            s05a.render.shutdown()
    require(not errors, f"page errors: {errors}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()
    try:
        run(args.port, args.headed)
    except AcceptanceFailure as exc:
        print(f"[acceptance] FAILED: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        print(f"[acceptance] FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    log("PASSED: closed connection announced, edit refused without an error, page reconnects by reloading")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

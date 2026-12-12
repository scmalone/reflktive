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
        ack_checks = client.js("""() => {
          const revision = normalRevision;
          wsPendingMutations = [{kind: 'normal', opId: 'wanted'}];
          acknowledgeWsMutations({op: 'normalCommit', opId: 'other', compositionRevision: revision + 1});
          const mismatchedNormalRetained = wsPendingMutations.length === 1;
          acknowledgeWsMutations({op: 'normalCommit', opId: 'wanted', compositionRevision: revision + 1});
          const matchingNormalCleared = wsPendingMutations.length === 0;
          wsPendingMutations = [{kind: 'advanced', type: 'setWidget', baseRevision: revision,
            baseDirty: dirty, baseSelectedSlot: sceneSlots.selected}];
          acknowledgeWsMutations({scene, display: displayInfo, compositionRevision: revision});
          const unchangedAdvancedRetained = wsPendingMutations.length === 1;
          acknowledgeWsMutations({scene, display: displayInfo, compositionRevision: revision + 1});
          const changedAdvancedCleared = wsPendingMutations.length === 0;
          return {mismatchedNormalRetained, matchingNormalCleared,
            unchangedAdvancedRetained, changedAdvancedCleared};
        }""")
        require(ack_checks == {
            "mismatchedNormalRetained": True,
            "matchingNormalCleared": True,
            "unchangedAdvancedRetained": True,
            "changedAdvancedCleared": True,
        }, f"mutation acknowledgments were misclassified: {ack_checks!r}")
        client.js("() => { window.__marker = 1; window.__oldSocket = ws; dirty = true; ws.close(); }")
        client.wait("() => !!document.getElementById('connBanner')")
        text = client.js("() => document.getElementById('connBanner').textContent.replace(/\\s+/g, ' ').trim()")
        require("lost" in text.lower() and "Reload" in text, f"banner text is {text!r}")
        # An edit on the dead connection must be refused visibly, not thrown.
        client.js("() => sendOp({ type: 'setWidget', region: 0, widget: 'sessions' })")
        require(client.js("() => scene.regions[0].widget") == "clock", "scene changed on a closed connection")
        require(client.js("() => !!document.getElementById('connBanner')"), "banner went away after an edit attempt")
        # Studio is still up, so the same page reconciles from a fresh payload.
        client.page.wait_for_function("() => ws !== window.__oldSocket && ws.readyState === 1 && normalReconciled", timeout=15000)
        require(client.js("() => window.__marker === 1"), "page reloaded instead of reconnecting in place")
        recovered = client.text("#connBanner")
        require("Advanced changes that were not saved before the disconnect are unavailable" in recovered,
                f"lost Advanced draft was not explained after reconnect: {recovered!r}")
        log("closed connection shown, edit refused, saved scene restored with draft-loss copy")
    finally:
        client.close()


def group_accepted_in_flight(browser, base: str, errors: list[str]) -> None:
    client = s05a.open_client(browser, base, errors)
    try:
        op_id = client.js("""() => {
          const id = 'reconnect-accepted-op';
          const makeOpId = normalOpId;
          window.__oldSocket = ws;
          const prior = ws.onmessage;
          ws.onmessage = function (event) {
            const message = JSON.parse(event.data);
            if (message.opId === id) {
              window.__acceptedReply = message;
              setTimeout(() => ws.close(), 0);
              return;
            }
            prior.call(this, event);
          };
          normalOpId = () => id;
          normalCommit({type: 'setWidget', region: 0, widget: 'photo'});
          normalOpId = makeOpId;
          return id;
        }""")
        client.wait("() => window.__acceptedReply && !window.__acceptedReply.error")
        accepted = client.js("() => window.__acceptedReply.scene.regions[0].widget")
        require(accepted == "photo", f"server did not accept the in-flight edit: {accepted!r}")
        client.page.wait_for_function(
            "() => ws !== window.__oldSocket && ws.readyState === 1 && scene.regions[0].widget === 'photo'",
            timeout=15000,
        )
        client.page.wait_for_function(
            "() => (document.querySelector('#ocBanner, #connBanner')?.textContent || '').includes('Review it before retrying')",
            timeout=5000,
        )
        notice = client.js("() => document.querySelector('#ocBanner, #connBanner')?.textContent || ''")
        require("Review it before retrying" in notice, f"reconnect did not show the accepted server result: {notice!r}")
        repeated = [frame for frame in client.sent if frame.get("type") == "normalCommit" and frame.get("opId") == op_id]
        require(len(repeated) == 1, f"in-flight edit was replayed: {repeated!r}")
        log("accepted in-flight edit reconciled from the server and was not replayed")
    finally:
        client.close()


def group_half_open(browser, base: str, errors: list[str]) -> None:
    page = browser.new_page()
    page.add_init_script("""
      (() => {
        const original = WebSocket.prototype.send;
        const descriptor = Object.getOwnPropertyDescriptor(WebSocket.prototype, 'onmessage');
        Object.defineProperty(WebSocket.prototype, 'onmessage', {
          configurable: true,
          enumerable: true,
          get() { return descriptor.get.call(this); },
          set(handler) {
            descriptor.set.call(this, event => {
              let message = null;
              try { message = JSON.parse(event.data); } catch (_) {}
              window.__lastWrapped = {silence: this.__silenceAfterInitial, keys: Object.keys(message || {}), type: message?.type};
              if (this.__silenceAfterInitial && message?.type !== 'connectionPong') return;
              handler.call(this, event);
              if (message?.scene && message?.display && message?.compositionRevision !== undefined) {
                this.__silenceAfterInitial = true;
              }
            });
          },
        });
        WebSocket.prototype.send = function (data) {
          if (typeof data === 'string') {
            try {
              const message = JSON.parse(data);
              if (message.type === 'connectionPing') {
                if (!window.__silentSocket) {
                  window.__silentSocket = this;
                  window.__suppressedPing = true;
                }
                if (this === window.__silentSocket) return;
              }
            } catch (_) {}
          }
          return original.call(this, data);
        };
      })();
    """)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(base)
    try:
        page.wait_for_function("() => scene && ws.readyState === 1", timeout=15000)
        expected_widget = page.evaluate("""() => {
          window.__oldSocket = ws;
          window.__marker = 1;
          wsPendingMutations = [{kind: 'normal', opId: 'pending-through-timeout'}];
          return scene.regions[0].widget;
        }""")
        page.wait_for_function("() => window.__suppressedPing === true", timeout=20000)
        try:
            page.wait_for_function("() => window.__oldSocket.readyState === 3", timeout=8000)
        except Exception as exc:
            state = page.evaluate("() => ({readyState: ws.readyState, wsClosed, normalReconciled, ping: wsPingNonce, age: Date.now() - wsLastMessageAt, banner: !!document.getElementById('connBanner')})")
            raise AssertionError(f"liveness timeout did not close the unresponsive socket: {state}") from exc
        offline = page.evaluate("() => ({state: connectionState(), paused: editsPaused()})")
        require(offline["paused"] and offline["state"] in ("reconnecting", "catching-up"),
                f"a dropped socket did not read as reconnecting: {offline}")
        page.wait_for_function("() => ws !== window.__oldSocket && ws.readyState === 1 && normalReconciled", timeout=15000)
        require(page.evaluate("() => connectionState() === 'online' && !editsPaused()"),
                "the reconciled page did not read as online")
        require(page.evaluate("() => window.__marker === 1"), "half-open recovery reloaded the page")
        require(page.evaluate("() => scene.regions[0].widget") == expected_widget, "scene changed during half-open recovery")
        page.wait_for_function(
            "() => (document.querySelector('#ocBanner, #connBanner')?.textContent || '').includes('Review it before retrying')",
            timeout=5000,
        )
        log("silent open socket timed out, went offline, and reconciled in place")
    finally:
        page.close()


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
                        group_accepted_in_flight(browser, base, errors)
                        group_half_open(browser, base, errors)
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
    log("PASSED: close and silent-socket loss are announced, edits pause, and the editor reconciles in place")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

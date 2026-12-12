#!/usr/bin/env python3
"""S05a browser gate: Edit/Live truth, the scene rail and the runtime truth bar.

One in-process Studio per group, its own port and a temporary data directory,
real Chromium for the page and the real Python renderer for every frame. The
panel sender is a counting sink (present) or absent, never real hardware and
never canonical Studio.

The Console must show the accepted selected/live truth
(`docs/design/studio-interaction-contract.md`) without a visual restyle:

  1. Scene rail truth: neutral Scene A-D names, the saved-composition
     thumbnail by revision, and truthful Selected / Draft / On display /
     Underlying scene / Fallback badges; empty slots show no invented image.
  2. Selecting is editor-only: `selectSceneSlot`, never Show, never a send,
     never a Live or fallback change.
  3. A dirty Edit survives a Live rule change: the draft stays in Edit, Live
     follows the rule, and the draft never reaches /render or the sender.
  4. Save and Discard keep working and only Save changes a thumbnail revision.
  5. A dirty Show pins the saved version and says so; Resume keeps the draft.
  6. Edit/Live is a runtime no-op: it sends nothing and changes no state, with
     a clean draft, a dirty draft, an active override, or focus mid-edit.
  7. An unavailable thumbnail is an explicit state with Retry, never an image.
  8. Delivery truth: a connected panel reports the exact acknowledged frame;
     none, a stale one and an absent panel never read as current delivery, and
     a device-only change updates the bar with no tier change. A ladder that
     reports no slot reads Display unknown.
  9. Keyboard access: digits select a scene, the mode switch is operable.
 10. A second editor tab mirrors the shared selected draft.
 11. Existing placement, drag and media behavior still works in Edit mode, and
     a video takeover reports Video playing with the scene underneath.

Usage:
    python3 scripts/acceptance-studio-s05a-console-browser.py [--port N]
        [--screens DIR] [--headed]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import httpx  # noqa: E402
import uvicorn  # noqa: E402

from studio import render  # noqa: E402
from studio.media import MediaStaging  # noqa: E402
from studio.server import create_app  # noqa: E402
from studio.store import SceneStore  # noqa: E402
from studio.video import VideoError  # noqa: E402

DEFAULT_PORT = 8958
SETTLE_SECONDS = 15.0
SAVED_ONE = "Saved One"
SAVED_TWO = "Saved Two"


class AcceptanceFailure(RuntimeError):
    pass


def log(message: str) -> None:
    print(f"[acceptance] {message}", flush=True)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AcceptanceFailure(message)


class Sink:
    """The counting stand-in for the panel sender."""

    def __init__(self) -> None:
        self.frames: list[tuple[float, bytes]] = []
        self.lock = threading.Lock()

    def send(self, frame: bytes) -> None:
        with self.lock:
            self.frames.append((time.monotonic(), frame))

    def count(self) -> int:
        with self.lock:
            return len(self.frames)


class GatedSink(Sink):
    """A panel sink whose sends block until released, so the gate can observe
    the connected-with-no-acknowledgment and stale-acknowledgment states and
    release them on demand. Never real hardware."""

    def __init__(self) -> None:
        super().__init__()
        self.gate = threading.Event()

    def send(self, frame: bytes) -> None:
        self.gate.wait(90)
        super().send(frame)


class FakeVideo:
    frame: bytes = b"\xff\xd8synthetic-clip\xff\xd9"

    def __init__(self, *args, **kwargs) -> None:
        self.closed = False

    def next_frame(self) -> bytes:
        if self.closed:
            raise VideoError("stream closed")
        time.sleep(0.03)
        return self.frame

    def close(self) -> None:
        self.closed = True


class EditorHook:
    """The real editor/thumbnail render, breakable on request."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.fail = False
        self.calls = 0
        self.lock = threading.Lock()

    def __call__(self, markup: str, width: int, height: int) -> bytes:
        with self.lock:
            self.calls += 1
            fail = self.fail
        if fail:
            raise RuntimeError("synthetic renderer failure for the S05a gate")
        markup = markup.replace("<head>", f'<head><base href="http://127.0.0.1:{self.port}/">', 1)
        return render.render_html_to_png(markup, width, height)


def region(widget: str, **settings) -> dict:
    return {"widget": widget, "sizeMode": "contain", "alignH": "center",
            "alignV": "center", "photoIndex": 0, "settings": settings}


def scene_dict(regions: list, layout: str = "split") -> dict:
    return {
        "canvas": {"width": 1280, "height": 480},
        "split": {"orientation": "vertical", "percent": 50},
        "regions": regions,
        "layout": layout,
    }


def two_saved_slots() -> list:
    return [
        scene_dict([region("clock", label=SAVED_ONE), None], layout="full"),
        scene_dict([region("clock", label=SAVED_TWO), None], layout="full"),
        None,
        None,
    ]


def seed_slots(data_dir: Path, slots: list, active: int = 1) -> None:
    (data_dir / "slots.json").write_text(json.dumps({"active": active, "slots": slots}))


def seed_rules(data_dir: Path) -> Path:
    path = data_dir / "rules.json"
    path.write_text(json.dumps({"rules": [{"if": {"source": "weather", "state": "active"}, "show": 2}]}))
    return path


@contextmanager
def studio_server(port: int, root: Path, *, slots: list, panel: bool = True,
                  rules: bool = False, tick: float = 0.0, sender=None,
                  panel_send_timeout_seconds: float | None = None):
    data = root / f"data-{port}"
    data.mkdir(parents=True, exist_ok=True)
    seed_slots(data, slots)
    rules_path = seed_rules(data) if rules else None
    os.environ["THERMALRIGHT_DISPLAY_DATA_DIR"] = str(data)
    store = SceneStore(path=data / "scene.json", schedule=lambda delay, fn: None)
    sink = sender if sender is not None else (Sink() if panel else None)
    hook = EditorHook(port)
    base = f"http://127.0.0.1:{port}"
    extra = {} if panel_send_timeout_seconds is None else {
        "panel_send_timeout_seconds": panel_send_timeout_seconds}
    app = create_app(
        store,
        frame_sender=sink,
        render_hook=lambda: render.render_url_to_png(base + "/render", 1280, 480),
        editor_frame_hook=hook,
        video_stream_factory=FakeVideo,
        media_staging=MediaStaging(root=data / "staged"),
        sources=[],
        scene_tick_seconds=tick,
        rules_path=rules_path,
        # Production always has a provider manager; without one /providers
        # 404s and the Sources space exercises only its failure path.
        providers_state_path=data / "providers-state.json",
        **extra,
    )
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        require(server.started, "isolated Studio server did not start")
        yield base, app, store, sink, hook
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def post_event(base: str, source_id: str, kind: str, payload: dict | None = None) -> None:
    event = {"source_id": source_id, "kind": kind, "payload": payload or {}}
    response = httpx.post(base + "/events", json={"events": [event]})
    require(response.status_code == 200, f"POST /events returned {response.status_code}: {response.text}")


def publish_frames(console: "Client", attempts: int = 8) -> None:
    """Ask the server to publish a frame until the client has seen an
    acknowledged one. `deliver_frame` sends in a background task, so the
    acknowledged epoch only reaches a browser in a later payload; a harmless
    re-set of an alert switch renders and publishes without touching the
    scene, the draft or the tier."""
    for _ in range(attempts):
        console.op({"type": "setDisplaySetting", "key": "interrupt_enabled", "value": True})
        console.page.wait_for_timeout(250)
        if console.js("() => !!device.last_acknowledged_at_epoch"):
            return
    raise AcceptanceFailure("the connected panel never reported an acknowledged frame")


class Client:
    """One browser page, its websocket frame log, and the ops it sent."""

    def __init__(self, browser, base: str, errors: list[str], name: str = "console") -> None:
        self.name = name
        self.frames: list[dict] = []
        self.sent: list[dict] = []
        self.page = browser.new_page(viewport={"width": 1440, "height": 900})
        # This gate drives the legacy Console, which Open canvas moved behind Debug.
        self.page.add_init_script("localStorage.setItem('thermalright.studio.debug', '1')")
        self.page.on("pageerror", lambda exc: errors.append(f"{name} pageerror: {exc}"))
        self.page.on(
            "console",
            lambda msg: errors.append(f"{name} console error: {msg.text}") if msg.type == "error" else None,
        )
        self.page.on("websocket", self._watch)
        self.page.goto(f"{base}/", wait_until="load")
        self.page.wait_for_selector(".layout-control", timeout=SETTLE_SECONDS * 1000)
        self.page.wait_for_function("() => !!scene && !!liveSrc", timeout=SETTLE_SECONDS * 1000)

    def _watch(self, ws) -> None:
        def on_frame(payload) -> None:
            try:
                self.frames.append(json.loads(payload))
            except (TypeError, ValueError):
                pass

        def on_sent(payload) -> None:
            try:
                self.sent.append(json.loads(payload))
            except (TypeError, ValueError):
                pass

        ws.on("framereceived", on_frame)
        ws.on("framesent", on_sent)

    def js(self, expression: str):
        return self.page.evaluate(expression)

    def wait(self, expression: str, timeout: float = SETTLE_SECONDS) -> None:
        self.page.wait_for_function(expression, timeout=timeout * 1000)

    def op(self, payload: dict) -> None:
        self.page.evaluate("op => sendOp(op)", payload)

    def text(self, selector: str) -> str:
        return self.js(f"() => document.querySelector({json.dumps(selector)})?.textContent.trim() || ''")

    def texts(self, selector: str) -> list[str]:
        return self.js(f"() => Array.from(document.querySelectorAll({json.dumps(selector)})).map(el => el.textContent.trim())")

    def canvas_src(self) -> str:
        return self.js("() => document.getElementById('preview')?.src || ''")

    def shot(self, screens: Path, name: str) -> None:
        self.page.screenshot(path=str(screens / f"s05a-{name}-{self.name}.png"))

    def close(self) -> None:
        self.page.close()


def open_client(browser, base: str, errors: list[str], name: str = "console") -> Client:
    return Client(browser, base, errors, name)


def wait_truth(client: Client, expression: str, description: str) -> None:
    try:
        client.wait(expression)
    except Exception as exc:  # noqa: BLE001 - name what never settled
        raise AcceptanceFailure(f"truth bar never satisfied {description!r}: {exc}") from exc


# --- group A: rail truth, editor-only selection, modes, keyboard, second tab ---


def group_a(browser, base: str, sink: Sink, screens: Path) -> None:
    errors: list[str] = []
    console = open_client(browser, base, errors)
    try:
        # 1. Names, selection and truthful badges.
        names = console.texts("[data-scene-slot] .scene-slot-name")
        require(names == ["Scene A", "Scene B", "Scene C", "Scene D"], f"scene names are {names!r}")
        pressed = console.js(
            "() => Array.from(document.querySelectorAll('.scene-slot-switch'))"
            ".filter(el => el.getAttribute('aria-pressed') === 'true').map(el => el.dataset.sceneSlot)")
        require(pressed == ["1"], f"selected slot is {pressed!r}, expected ['1']")

        def badges(n: int) -> list[str]:
            return console.texts(f'[data-scene-slot="{n}"] .scene-badge')

        require("Selected" in badges(1), f"slot 1 badges are {badges(1)!r}")
        require("On display" in badges(1), f"slot 1 badges are {badges(1)!r}")
        require("Fallback" in badges(1), f"slot 1 badges are {badges(1)!r}")
        require(badges(2) == [], f"slot 2 must carry no badge yet, got {badges(2)!r}")
        for n in (3, 4):
            require(console.text(f'[data-scene-slot="{n}"] .scene-slot-state') == "Empty",
                    f"slot {n} state is not Empty")
            require(console.js(f"() => !!document.querySelector('[data-scene-slot=\"{n}\"] .scene-thumb-img')") is False,
                    f"empty slot {n} shows an invented image")

        # 2. Saved-composition thumbnails, fetched by revision.
        for n in (1, 2):
            try:
                console.wait(
                    f"() => {{ const img = document.querySelector('[data-scene-slot=\"{n}\"] .scene-thumb-img');"
                    " return !!img && img.complete && img.naturalWidth > 0; }"
                )
            except Exception as exc:  # noqa: BLE001
                raise AcceptanceFailure(f"slot {n} never showed a saved-composition thumbnail: {exc}") from exc
        alt = console.js("() => document.querySelector('[data-scene-slot=\"1\"] .scene-thumb-img').alt")
        require(alt == "Saved composition preview of Scene A", f"thumbnail alt is {alt!r}")
        console.wait(
            "() => (document.querySelector('[data-scene-slot=\"1\"] .scene-thumb-img')?.title || '')"
            ".includes('captured')"
        )
        title = console.js("() => document.querySelector('[data-scene-slot=\"1\"] .scene-thumb-img').title")
        require("Saved composition preview of Scene A" in title and "captured" in title,
                f"thumbnail title is {title!r}")

        # 3. The truth bar reports the ladder, never a browser frame.
        require(console.js("() => document.querySelector('.truth-bar').dataset.delivery") == "connected",
                "truth bar is not connected with a panel present")
        require(console.text(".truth-device-text") == "Panel connected", f"device reads {console.text('.truth-device-text')!r}")
        require("On display" in console.text(".truth-display"), f"truth display reads {console.text('.truth-display')!r}")
        require(console.text(".truth-scene") == "Scene A", f"truth scene reads {console.text('.truth-scene')!r}")
        require(console.text(".truth-cause") == "Automation", f"truth cause reads {console.text('.truth-cause')!r}")
        # S05A-004: the frame evidence must be the exact acknowledged line, not
        # any sentence containing "acknowledged" ("No frame acknowledged yet"
        # used to satisfy that check). Publishing again makes the epoch current.
        publish_frames(console)
        ack = console.js("() => device.last_acknowledged_at_epoch")
        require(isinstance(ack, (int, float)), "the connected panel reports no acknowledged frame epoch")
        ack_label = console.js(f"() => clockLabel({ack})")
        require(console.text(".truth-frame") == f"Last acknowledged frame {ack_label}",
                f"truth frame reads {console.text('.truth-frame')!r}, expected the exact "
                f"'Last acknowledged frame {ack_label}'")
        require(time.time() - ack <= 5, f"the acknowledged epoch is {time.time() - ack:.1f}s old")
        require(console.js("() => document.querySelector('.mode-note').dataset.mode") == "edit",
                "the Console does not open in Edit")
        require(console.text(".mode-label") == "Edit preview", f"mode label is {console.text('.mode-label')!r}")
        # The truth must not cost the current Console look: the toolbar stays
        # 54 px and the wider rail still fits inside it.
        layout = console.js("""() => {
          const toolbar = document.querySelector('.toolbar');
          const rail = document.querySelector('.rail-shell');
          const bar = document.querySelector('.truth-bar');
          return {
            toolbarH: toolbar.getBoundingClientRect().height,
            toolbarW: toolbar.getBoundingClientRect().width,
            toolbarScrollW: toolbar.scrollWidth, toolbarClientW: toolbar.clientWidth,
            railH: rail.getBoundingClientRect().height,
            thumbBoxH: document.querySelector('.layout-thumb').getBoundingClientRect().height,
            switchScroll: document.querySelector('.scene-slot-switch').scrollHeight,
            switchClient: document.querySelector('.scene-slot-switch').clientHeight,
            railW: rail.getBoundingClientRect().width,
            thumbW: document.querySelector('.scene-thumb').getBoundingClientRect().width,
            thumbH: document.querySelector('.scene-thumb').getBoundingClientRect().height,
            truthH: bar ? bar.getBoundingClientRect().height : 0,
          };
        }""")
        require(abs(layout["toolbarH"] - 54) <= 1, f"toolbar is {layout['toolbarH']}px, expected 54")
        # S05b: the rail is a vertical column beside the display, not a strip in the toolbar.
        require(layout["railH"] > 54 and layout["railW"] <= 320,
                f"the scene rail is {layout['railW']}x{layout['railH']}, expected a vertical column")
        require(layout["toolbarScrollW"] <= layout["toolbarClientW"] + 1,
                f"the toolbar overflows horizontally ({layout['toolbarScrollW']} > {layout['toolbarClientW']})")
        require(layout["thumbBoxH"] > 0, "a rail thumb has no height")
        require(layout["switchScroll"] <= layout["switchClient"] + 1,
                f"a rail thumb's content overflows it ({layout['switchScroll']} > {layout['switchClient']})")
        require(layout["thumbW"] > 46 and abs(layout["thumbW"] / layout["thumbH"] - 8 / 3) <= 0.1,
                f"the thumbnail is {layout['thumbW']}x{layout['thumbH']}, expected 8:3 wider than 46 px")
        require(layout["truthH"] > 0, "the truth bar has no height")
        console.shot(screens, "1-rail-truth")
        log("A1 passed: Scene A-D names, truthful badges, saved thumbnails, Edit preview, connected truth bar")

        # 4. Selecting is editor-only: no send, no Live change, no fallback move.
        before_render = httpx.get(base + "/render").text
        require(SAVED_ONE in before_render and SAVED_TWO not in before_render,
                "the glass does not start on Scene A")
        before = {
            "sends": sink.count(),
            "live": console.js("() => liveSrc"),
            "slots": console.js("() => JSON.stringify(sceneSlots)"),
        }
        console.page.click('.scene-slot-switch[data-scene-slot="2"]')
        console.wait("() => sceneSlots.selected === 2")
        after_render = httpx.get(base + "/render").text
        after = {
            "sends": sink.count(),
            "live": console.js("() => liveSrc"),
            "slots": json.loads(console.js("() => JSON.stringify(sceneSlots)")),
        }
        require(after["sends"] == before["sends"], f"selecting sent {after['sends'] - before['sends']} frames")
        require(after["live"] == before["live"], "selecting changed the Live frame")
        require(SAVED_ONE in after_render and SAVED_TWO not in after_render,
                "selecting changed what /render shows")
        before_slots = json.loads(before["slots"])
        require(after["slots"]["active"] == before_slots["active"] == 1, "selecting moved the fallback slot")
        require(after["slots"]["selected"] == 2, f"selected is {after['slots']['selected']}")
        op_types = [op.get("type") for op in console.sent]
        require("selectSceneSlot" in op_types, f"the Console never sent selectSceneSlot: {op_types}")
        require("showSlot" not in op_types, f"selecting sent showSlot: {op_types}")
        require("switchSceneSlot" not in op_types, f"selecting sent the legacy switchSceneSlot: {op_types}")
        require("Selected" in badges(2), f"slot 2 badges are {badges(2)!r}")
        require("Selected" not in badges(1), f"slot 1 badges are {badges(1)!r}")
        require("On display" in badges(1) and "On display" not in badges(2),
                "On display moved with the editor selection")
        log("A2 passed: selecting sent nothing, kept the Live frame and /render, and moved only the editor selection")

        # 5. Edit/Live is a runtime no-op.
        state_before = console.js(
            "() => JSON.stringify({scene, dirty, sceneSlots, display: displayInfo, video, timers})")
        sends_before = sink.count()
        ops_before = len(console.sent)
        console.page.click('.mode-switch [data-mode="live"]')
        console.wait("() => mode === 'live'")
        require(console.js("() => document.querySelector('.mode-note').dataset.mode") == "live",
                "Live mode did not relabel the mode note")
        require(console.text(".mode-label") == "Live panel output", f"mode label is {console.text('.mode-label')!r}")
        require(console.canvas_src() == console.js("() => liveSrc"), "Live does not show the runtime frame")
        require(console.js("() => document.getElementById('canvasInteraction').hidden") is True,
                "Live still carries the editor hit targets")
        console.page.click('.mode-switch [data-mode="edit"]')
        console.wait("() => mode === 'edit'")
        require(console.js("() => !!editorSrc"), "Edit mode has no editor preview")
        require(console.canvas_src() == console.js("() => editorSrc"), "Edit does not show the editor preview")
        require(console.js(
            "() => JSON.stringify({scene, dirty, sceneSlots, display: displayInfo, video, timers})") == state_before,
            "switching Edit/Live changed runtime state")
        require(sink.count() == sends_before, "switching Edit/Live sent a frame")
        require(len(console.sent) == ops_before,
                f"switching Edit/Live sent ops: {console.sent[ops_before:]!r}")
        console.shot(screens, "5-live-mode")
        log("A3 passed: Edit/Live changed only the canvas and its label; no state, no send, no op")

        # 5b. The same no-op with a dirty draft: the toggle sends nothing, keeps
        # the draft and returns to the draft in Edit.
        previous_editor_src = console.js("() => editorSrc")
        console.op({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Mode No-op"})
        console.wait("() => dirty && scene.regions[0].settings.label === 'Mode No-op'")
        # The dirty-state message arrives before the asynchronous new image.
        # An already populated editorSrc can still contain the previous draft.
        console.wait(f"() => !!editorSrc && editorSrc !== {json.dumps(previous_editor_src)}", timeout=20)
        draft_src = console.js("() => editorSrc")
        sends_before = sink.count()
        ops_before = len(console.sent)
        console.page.click('.mode-switch [data-mode="live"]')
        console.wait("() => mode === 'live'")
        console.page.click('.mode-switch [data-mode="edit"]')
        console.wait("() => mode === 'edit'")
        require(console.js("() => dirty") is True, "a mode switch cleared the draft")
        require(console.js("() => scene.regions[0].settings.label") == "Mode No-op",
                "a mode switch changed the draft")
        require(console.canvas_src() == draft_src, "Edit does not show the dirty draft after the toggle")
        require(len(console.sent) == ops_before,
                f"a mode switch with a dirty draft sent ops: {console.sent[ops_before:]!r}")
        require(sink.count() == sends_before, "a mode switch with a dirty draft sent a frame")

        # 5c. The same no-op with an active manual override.
        console.page.click('.scene-slot-show[data-show-slot="1"]')
        console.wait("() => displayInfo.tier === 'manual-override' && displayInfo.slot === 1")
        require(console.text(".truth-cause") == "Manual override", f"truth cause is {console.text('.truth-cause')!r}")
        sends_before = sink.count()
        ops_before = len(console.sent)
        console.page.click('.mode-switch [data-mode="live"]')
        console.wait("() => mode === 'live'")
        console.page.click('.mode-switch [data-mode="edit"]')
        console.wait("() => mode === 'edit'")
        require(console.js("() => displayInfo.override") is True, "a mode switch released the override")
        require(console.text(".truth-cause") == "Manual override", "a mode switch changed the reported cause")
        require(console.js("() => dirty") is True, "a mode switch cleared the draft under override")
        require(len(console.sent) == ops_before,
                f"a mode switch under override sent ops: {console.sent[ops_before:]!r}")
        require(sink.count() == sends_before, "a mode switch under override sent a frame")
        console.page.click("#resumeAutomation")
        console.wait("() => displayInfo.override === false")

        # 5d. The same no-op with focus in a settings field mid-edit: the
        # switch sends nothing, so a half-typed value is never committed and
        # the draft keeps the value the server already has.
        label_before = console.js("() => scene.regions[0].settings.label || ''")
        dirty_before = console.js("() => dirty")
        field = '.settings-form [data-setting-key="label"]'
        console.page.focus(field)
        console.page.keyboard.type(" half typed")
        sends_before = sink.count()
        ops_before = len(console.sent)
        console.js("() => document.querySelector('.mode-switch [data-mode=\"live\"]').click()")
        console.wait("() => mode === 'live'")
        console.js("() => document.querySelector('.mode-switch [data-mode=\"edit\"]').click()")
        console.wait("() => mode === 'edit'")
        require(len(console.sent) == ops_before,
                f"a mode switch committed the half-typed field: {console.sent[ops_before:]!r}")
        require(sink.count() == sends_before, "a mode switch while typing sent a frame")
        require(console.js("() => scene.regions[0].settings.label || ''") == label_before,
                "a mode switch while typing changed the draft")
        require(console.js("() => dirty") == dirty_before, "a mode switch while typing changed the draft state")
        require(console.js("() => document.activeElement?.dataset.settingKey") == "label",
                "a mode switch took focus out of the settings field being edited")
        require("half typed" in console.js("() => document.activeElement?.value || ''"),
                "a mode switch discarded the half-typed value")
        # Leave the group clean for the keyboard and second-tab checks.
        console.page.click("#discardScene")
        console.wait("() => !dirty")
        log("A3b passed: the toggle stayed a no-op with a dirty draft, an active override and focus mid-edit")

        # 6. Keyboard: digits select for editing, the mode switch is operable.
        console.page.click(".brand")
        console.page.keyboard.press("3")
        console.wait("() => sceneSlots.selected === 3")
        require(console.js("() => sceneSlots.active") == 1, "a digit key changed the fallback slot")
        console.page.focus('.mode-switch [data-mode="live"]')
        console.page.keyboard.press("Enter")
        console.wait("() => mode === 'live'")
        console.page.focus('.mode-switch [data-mode="edit"]')
        console.page.keyboard.press("Enter")
        console.wait("() => mode === 'edit'")
        console.page.keyboard.press("1")
        console.wait("() => sceneSlots.selected === 1")
        log("A4 passed: digit keys select editor-only; the mode switch works from the keyboard")

        # 7. A second editor tab mirrors the shared selected draft.
        other = open_client(browser, base, errors, "second tab")
        try:
            console.page.click('.scene-slot-switch[data-scene-slot="3"]')
            console.wait("() => sceneSlots.selected === 3")
            other.wait("() => sceneSlots.selected === 3")
            require(other.js("() => JSON.stringify(scene)") == console.js("() => JSON.stringify(scene)"),
                    "the second tab does not mirror the shared selected draft")
            other.wait("() => !!editorSrc")
            require(other.js("() => editorSrc") == console.js("() => editorSrc"),
                    "the two clients do not share one editor preview")
            log("A5 passed: a second tab mirrors the shared selected draft")
        finally:
            other.close()

        # 8. A ladder that reports no slot says so, and an agent notice outranks
        # a recorded manual-override tier in the heading and the cause alike
        # (the notice is the visible output, and the ladder puts it above the
        # override). Both states are driven client-side: the payload can carry
        # them, so the bar must render them without an unevidenced claim.
        saved_display = console.js("() => JSON.stringify(displayInfo)")
        console.js("() => { displayInfo = { ...displayInfo, slot: null }; render(); }")
        require(console.text(".truth-display") == "Display unknown",
                f"no reported slot reads {console.text('.truth-display')!r}")
        require(console.text(".truth-scene") == "", f"no reported slot names {console.text('.truth-scene')!r}")
        require(console.text(".truth-cause") == "Cause unknown", f"cause reads {console.text('.truth-cause')!r}")
        require("On display" not in console.texts(".scene-badge")
                and "Underlying scene" not in console.texts(".scene-badge"),
                f"no reported slot still badges {console.texts('.scene-badge')!r}")
        console.js(
            "() => { displayInfo = { tier: 'manual-override', slot: 1, override: true,"
            " interrupt: { active: true, source: 'agent:gate:s05a', dismissible: true } }; render(); }")
        require("Underlying scene" in console.text(".truth-display"),
                f"an interrupt with an override reads {console.text('.truth-display')!r}")
        require(console.text(".truth-cause") == "Agent waiting",
                f"an interrupt with a manual-override tier reads {console.text('.truth-cause')!r}")
        require(console.page.query_selector("#resumeAutomation") is not None,
                "the override strip vanished under an interrupt")
        console.js(f"() => {{ displayInfo = {saved_display}; render(); }}")
        require("On display" in console.text(".truth-display"),
                f"the restored truth reads {console.text('.truth-display')!r}")
        log("A6 passed: no reported slot reads Display unknown; an interrupt outranks an override in heading and cause")

        # 9. Retry is present only for an unavailable preview (healthy server).
        require(console.page.query_selector(".scene-thumb-retry") is None,
                "a healthy thumbnail offered Retry")
        require(not errors, f"page errors during group A: {errors}")
    finally:
        console.close()


# --- group B: dirty Edit under a live rule, Save/Discard, Show/Resume ---


def group_b(browser, base: str, sink: Sink, screens: Path) -> None:
    errors: list[str] = []
    console = open_client(browser, base, errors)
    try:
        post_event(base, "weather", "update", {"temperature": 61})
        console.wait("() => displayInfo.tier === 'rule-match' && displayInfo.slot === 2")
        require("On display" in console.texts('[data-scene-slot="2"] .scene-badge'),
                "the rule's slot is not badged On display")
        require("On display" not in console.texts('[data-scene-slot="1"] .scene-badge'),
                "the editor's slot is badged On display while a rule wins")

        # Dirty Edit while the Live rule changes.
        editor_before = console.js("() => editorSrc")
        console.op({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Draft One"})
        console.wait("() => dirty && scene.regions[0].settings.label === 'Draft One'")
        console.wait(f"() => editorSrc && editorSrc !== {json.dumps(editor_before)} && !editorError", timeout=20)
        editor_draft = console.js("() => editorSrc")
        require(console.canvas_src() == editor_draft, "the canvas is not the Edit preview while dirty")
        require("Draft" in console.texts('[data-scene-slot="1"] .scene-badge'), "no Draft badge on the selected slot")
        require("Show on display uses the saved version" in console.text(".mode-detail"),
                f"the Edit note does not warn about Show: {console.text('.mode-detail')!r}")

        # The rule stops matching: Live follows automation to the fallback.
        post_event(base, "weather", "unavailable")
        console.wait("() => displayInfo.tier === 'active-slot' && displayInfo.slot === 1", timeout=20)
        deadline = time.monotonic() + 20
        glass = ""
        while time.monotonic() < deadline:
            glass = httpx.get(base + "/render").text
            if "Saved One" in glass and "Saved Two" not in glass:
                break
            time.sleep(0.25)
        else:
            raise AcceptanceFailure("Live did not follow automation to the fallback scene")
        require(console.js("() => editorSrc") == editor_draft, "a Live rule change replaced the Edit preview")
        require(console.js("() => dirty") is True, "a Live rule change cleared the draft")
        require("Draft One" not in glass, "the unsaved draft reached /render while a rule changed")
        require(console.text(".truth-cause") == "Automation", f"truth cause is {console.text('.truth-cause')!r}")
        console.shot(screens, "2-dirty-edit-live-rule")
        log("B1 passed: the draft stayed in Edit, Live followed the rule, and no draft pixel reached /render")

        # Save changes the saved thumbnail revision; Discard does not.
        def thumb_src(slot: int) -> str:
            return console.js(
                f"() => document.querySelector('[data-scene-slot=\"{slot}\"] .scene-thumb-img')?.src || ''")

        saved_src = thumb_src(1)
        revision_before = console.js("() => sceneSlots.thumbnails[0].revision")
        console.page.click("#saveScene")
        console.wait("() => !dirty")
        console.wait(f"() => sceneSlots.thumbnails[0].revision !== {json.dumps(revision_before)}")
        console.wait(f"() => {{ const src = document.querySelector('[data-scene-slot=\"1\"] .scene-thumb-img')?.src || '';"
                     f" return src && src !== {json.dumps(saved_src)}; }}")
        saved_src = thumb_src(1)
        revision_after = console.js("() => sceneSlots.thumbnails[0].revision")
        require("Saved" == console.text('[data-scene-slot="1"] .scene-slot-state'),
                "slot 1 does not read Saved after Save")
        require("Draft" not in console.texts('[data-scene-slot="1"] .scene-badge'), "the Draft badge lingered after Save")

        console.op({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Draft Two"})
        console.wait("() => dirty")
        require(console.js("() => sceneSlots.thumbnails[0].revision") == revision_after,
                "an unsaved draft edit changed the thumbnail revision")
        require(thumb_src(1) == saved_src, "an unsaved draft edit replaced the saved thumbnail")
        console.page.click("#discardScene")
        console.wait("() => !dirty")
        require(console.js("() => sceneSlots.thumbnails[0].revision") == revision_after,
                "Discard changed the thumbnail revision")
        log("B2 passed: Save changed the saved thumbnail; a draft and Discard left it alone")

        # Dirty Show uses the saved version and says so; Resume keeps the draft.
        console.op({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Draft Three"})
        console.wait("() => dirty")
        show_label = console.js("() => document.querySelector('.scene-slot-show[data-show-slot=\"1\"]').ariaLabel")
        require("unsaved draft is not shown" in show_label, f"the Show label reads {show_label!r}")
        console.page.click('.scene-slot-show[data-show-slot="1"]')
        console.wait("() => displayInfo.tier === 'manual-override' && displayInfo.slot === 1")
        glass = httpx.get(base + "/render").text
        require("Draft Three" not in glass, "Show put the unsaved draft on the glass")
        # B2 saved "Draft One" into slot 1, so that is the saved version now.
        require("Draft One" in glass, "Show did not put the saved version on the glass")
        require("Manual override" in console.text(".truth-cause"), f"truth cause is {console.text('.truth-cause')!r}")
        require(console.page.query_selector("#resumeAutomation") is not None, "Resume is not reachable under override")
        require(console.js("() => dirty") is True, "Show discarded the draft")
        console.shot(screens, "3-dirty-show")
        console.page.click("#resumeAutomation")
        console.wait("() => displayInfo.override === false")
        require(console.js("() => dirty") is True, "Resume discarded the draft")
        require(console.js("() => scene.regions[0].settings.label") == "Draft Three", "Resume changed the draft")
        log("B3 passed: a dirty Show showed the saved version, and Resume kept the draft")

        # An agent interrupt reports the slot underneath as Underlying scene.
        post_event(base, "agent:gate:s05a", "waiting",
                   {"harness": "pi", "session_name": "S05a gate session"})
        console.wait("() => displayInfo.tier === 'agent-waiting' && displayInfo.slot === 1", timeout=20)
        console.wait("() => document.querySelector('.truth-display')?.textContent.includes('Underlying scene')",
                     timeout=20)
        badges = console.texts('[data-scene-slot="1"] .scene-badge')
        require("Underlying scene" in badges, f"slot 1 badges are {badges!r} during an interrupt")
        require("On display" not in badges, f"slot 1 claims On display during an interrupt: {badges!r}")
        require(console.text(".truth-cause") == "Agent waiting", f"truth cause is {console.text('.truth-cause')!r}")
        require(console.js("() => dirty") is True, "the interrupt cleared the draft")
        require(console.js("() => scene.regions[0].settings.label") == "Draft Three",
                "the interrupt changed the draft")
        console.shot(screens, "4-interrupt-underlying")
        post_event(base, "agent:gate:s05a", "resumed")
        console.wait("() => displayInfo.tier === 'active-slot'", timeout=20)
        require("On display" in console.texts('[data-scene-slot="1"] .scene-badge'),
                "the rail did not return to On display after the interrupt cleared")
        log("B4 passed: an interrupt reported Underlying scene, kept the draft, and cleared back to On display")
        require(not errors, f"page errors during group B: {errors}")
    finally:
        console.close()


# --- group C: absent panel truth and an unavailable thumbnail ---


def group_c(browser, base: str, hook: EditorHook, screens: Path) -> None:
    errors: list[str] = []
    hook.fail = True
    console = open_client(browser, base, errors)
    try:
        require(console.js("() => document.querySelector('.truth-bar').dataset.delivery") == "preview-only",
                "an absent panel does not read preview only")
        require(console.text(".truth-device-text") == "Preview only", f"device reads {console.text('.truth-device-text')!r}")
        require(console.text(".truth-frame") == "Not sent to a panel", f"frame reads {console.text('.truth-frame')!r}")
        require("acknowledged" not in console.text(".truth-frame"), "an absent panel claims an acknowledged frame")
        require("Scene A" == console.text(".truth-scene"), f"truth scene reads {console.text('.truth-scene')!r}")

        console.wait(
            "() => document.querySelector('[data-scene-slot=\"1\"] .scene-thumb')?.dataset.thumbState === 'unavailable'",
            timeout=20,
        )
        require("Preview unavailable" in console.text('[data-scene-slot="1"] .scene-thumb'),
                "the unavailable thumbnail is not explicit")
        require(console.page.query_selector('.scene-thumb-retry[data-retry-thumb="1"]') is not None,
                "an unavailable thumbnail offers no Retry")
        require(console.page.query_selector('[data-scene-slot="1"] .scene-thumb-img') is None,
                "an unavailable thumbnail invented an image")
        console.shot(screens, "4-unavailable-thumb")
        # Retry is keyboard reachable, and the rail patch that follows must not
        # drop focus from the action the owner is on (S05A-009).
        console.page.focus('.scene-thumb-retry[data-retry-thumb="1"]')
        console.page.keyboard.press("Enter")
        console.page.wait_for_timeout(1500)
        require(console.js("() => document.querySelector('[data-scene-slot=\"1\"] .scene-thumb').dataset.thumbState")
                == "unavailable", "Retry against a still-failing renderer lost the explicit state")
        require(console.page.query_selector('[data-scene-slot="1"] .scene-thumb-img') is None,
                "Retry against a still-failing renderer invented an image")
        require(console.js("() => document.activeElement?.dataset.retryThumb") == "1",
                "a rail patch dropped keyboard focus from the Retry action")
        log("C1 passed: absent panel reads preview only; a failed preview is explicit with Retry, never an image")

        # Recovery: a healthy renderer and a new revision.
        hook.fail = False
        revision_before = console.js("() => sceneSlots.thumbnails[0].revision")
        console.op({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Recovered"})
        console.wait("() => dirty")
        console.page.click("#saveScene")
        console.wait("() => !dirty")
        console.wait(f"() => sceneSlots.thumbnails[0].revision !== {json.dumps(revision_before)}")
        console.wait(
            "() => { const img = document.querySelector('[data-scene-slot=\"1\"] .scene-thumb-img');"
            " return !!img && img.complete && img.naturalWidth > 0; }", timeout=20,
        )
        log("C2 passed: the next saved revision recovered to a real thumbnail")
        # Chromium logs every non-2xx fetch as a console error; the 503s are the
        # failing thumbnail renders this group exists to prove. Anything else is
        # still a failure.
        unexpected = [error for error in errors if "503" not in error]
        require(not unexpected, f"page errors during group C: {unexpected}")
    finally:
        hook.fail = False
        console.close()


# --- group D: placement, drag and media still work in Edit mode ---


def mouse_drag(page, source_selector: str, x: float, y: float) -> None:
    page.locator(source_selector).scroll_into_view_if_needed()
    box = page.query_selector(source_selector).bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(x, y, steps=20)
    page.mouse.up()


def group_d(browser, base: str, sink: Sink, screens: Path) -> None:
    errors: list[str] = []
    console = open_client(browser, base, errors)
    try:
        # Tap to place.
        # S06: the Add widget browser offers working media.
        console.page.click("#addWidgetOpen")
        require(console.page.locator('.palette-card[data-widget="video"]').is_visible(),
                "local video is missing from the widget browser")
        require(console.page.locator('.palette-card[data-widget="video_stream"], .palette-card[data-widget="plugin"]').count() == 0,
                "an unavailable widget appears in Add widget")
        console.page.click('.palette-card[data-widget="photo"]')
        console.page.wait_for_selector('.placement-popover[data-place-widget="photo"]', timeout=8000)
        console.page.click('.placement-popover [data-place="left"]')
        console.wait("() => scene.regions[0] && scene.regions[0].widget === 'photo'")
        console.page.click("#saveScene")
        console.wait("() => !dirty")
        glass = httpx.get(base + "/render").text
        require("photo-frame" in glass, "tap-to-place did not reach the glass after Save")

        # Drag to place on the right half.
        rect = console.page.query_selector("#canvasInteraction").bounding_box()
        console.page.click("#addWidgetOpen")
        mouse_drag(console.page, '.palette-card[data-widget="clock"]',
                   rect["x"] + rect["width"] * 0.75, rect["y"] + rect["height"] * 0.5)
        console.wait("() => scene.regions[1] && scene.regions[1].widget === 'clock'")
        console.page.click("#saveScene")
        console.wait("() => !dirty")
        glass = httpx.get(base + "/render").text
        require("photo-frame" in glass and "clock" in glass, "drag-to-place did not reach the glass after Save")

        # Media: stage and play a clip, then Stop.
        staged = httpx.post(base + "/video-source",
                            files={"file": ("synthetic.mov", b"fixture", "video/quicktime")})
        require(staged.status_code == 200, f"staging failed: {staged.status_code} {staged.text}")
        console.op({"type": "startVideo", "media_id": staged.json()["media_id"]})
        console.wait("() => video.state === 'playing'")
        console.page.click('.mode-switch [data-mode="live"]')
        console.wait("() => mode === 'live'")
        console.wait("() => document.getElementById('preview').src.startsWith('data:image/jpeg')", timeout=20)
        # S05A-001: a video takeover is the actual output, so the truth bar and
        # the rail must say so instead of claiming the scene is on display.
        console.wait("() => document.querySelector('.truth-cause')?.textContent.trim() === 'Video playing'",
                     timeout=20)
        require(console.js("() => document.querySelector('.truth-cause').dataset.cause") == "video",
                "the truth bar's cause kind is not video")
        require(console.text(".truth-display") == "Underlying scene Scene A",
                f"the truth bar reads {console.text('.truth-display')!r} during a video takeover")
        require(console.js("() => document.querySelector('.truth-bar').dataset.delivery") == "connected",
                "a playing video with an acknowledging panel is not connected")
        require(console.text(".truth-frame").startswith("Last acknowledged frame"),
                f"the truth frame reads {console.text('.truth-frame')!r} during playback")
        playing_badges = console.texts('[data-scene-slot="1"] .scene-badge')
        require("Underlying scene" in playing_badges,
                f"slot 1 badges are {playing_badges!r} during a video takeover")
        require("On display" not in playing_badges,
                f"slot 1 claims On display during a video takeover: {playing_badges!r}")
        console.shot(screens, "5-live-video")
        console.page.click('.mode-switch [data-mode="edit"]')
        console.wait("() => mode === 'edit'")
        console.wait("() => !!editorSrc && document.getElementById('preview').src.startsWith('data:image/png')",
                     timeout=20)
        require(console.text(".truth-cause") == "Video playing",
                f"Edit during playback reads {console.text('.truth-cause')!r}; the output is still the video")
        console.op({"type": "stopVideo"})
        console.wait("() => video.state === 'stopped'")
        # Stop returns the scene to the glass, and the bar follows it back.
        console.wait("() => document.querySelector('.truth-cause')?.textContent.trim() === 'Automation'",
                     timeout=20)
        require("On display" in console.text(".truth-display"),
                f"the truth bar reads {console.text('.truth-display')!r} after Stop")
        require("On display" in console.texts('[data-scene-slot="1"] .scene-badge'),
                f"slot 1 badges are {console.texts('[data-scene-slot=\"1\"] .scene-badge')!r} after Stop")
        log("D1 passed: tap-to-place, real-mouse drag and media playback still work in Edit mode; "
            "a video takeover reported Video playing with the scene underneath, and Stop restored both")

        # A timer that exists only in the draft is preview-only until Save.
        console.op({"type": "dropWidget", "widget": "timer", "target": "right"})
        console.wait("() => scene.regions[1] && scene.regions[1].widget === 'timer'")
        console.page.click('.canvas-widget-hit[data-slot="1"]')
        console.wait("() => document.querySelector('.canvas-widget-hit[data-slot=\"1\"]')"
                     ".classList.contains('selected')")
        require(console.page.query_selector(".timer-unsaved") is not None,
                "an unsaved timer has no preview-only note")
        for button in ("timerStart", "timerPause", "timerReset"):
            require(console.js(f"() => document.getElementById('{button}')?.disabled") is True,
                    f"#{button} is enabled for a timer that exists only in the draft")
        console.page.click("#saveScene")
        console.wait("() => !dirty")
        console.wait("() => timers && timers['1']", timeout=20)
        console.wait("() => document.getElementById('timerStart')?.disabled === false", timeout=20)
        log("D2 passed: a draft-only timer's controls stayed disabled until Save, then used the saved timer")
        require(not errors, f"page errors during group D: {errors}")
    finally:
        console.close()


# --- group E: delivery evidence without a tier change (ack, no ack, stale) ---


def group_e(browser, base: str, sink: GatedSink, screens: Path) -> None:
    errors: list[str] = []
    console = open_client(browser, base, errors)
    try:
        # 1. Connected, with no frame acknowledged yet: exact text, never green
        # evidence of delivery the runtime has not reported.
        require(console.js("() => document.querySelector('.truth-bar').dataset.delivery") == "connected",
                "a connected panel with no acknowledgment does not read connected")
        require(console.text(".truth-device-text") == "Panel connected",
                f"device reads {console.text('.truth-device-text')!r}")
        require(console.text(".truth-frame") == "No frame acknowledged yet",
                f"no-acknowledgment frame reads {console.text('.truth-frame')!r}")
        require(console.js("() => device.last_acknowledged_at_epoch") is None,
                "the gated sink acknowledged a frame it never took")

        # 2. Release the panel: the exact acknowledged line, and no tier change.
        tier_before = console.js("() => displayInfo.tier")
        sink.gate.set()
        console.wait("() => !!device.last_acknowledged_at_epoch", timeout=20)
        # Read the bar and the device in one evaluation: the bar is patched from
        # the same message that set `device`, so these are consistent, while a
        # separate read could race the next acknowledgment.
        frame, expected = console.js("""() => [
          document.querySelector('.truth-frame').textContent.trim(),
          'Last acknowledged frame ' + clockLabel(device.last_acknowledged_at_epoch),
        ]""")
        require(frame == expected,
                f"acknowledged frame reads {frame!r}, expected {expected!r}")
        require(console.js("() => document.querySelector('.truth-bar').dataset.delivery") == "connected",
                "a fresh acknowledgment is not reported as connected")
        require(console.js("() => displayInfo.tier") == tier_before,
                "the acknowledgment changed the output tier")
        console.shot(screens, "6-acknowledged")

        # 3. The ack goes stale with no tier change at all: the bar must follow
        # the device alone (S05A-002) and stop claiming a current frame
        # (S05A-003).
        sink.gate.clear()
        try:
            console.wait("() => document.querySelector('.truth-bar').dataset.delivery === 'stale'",
                         timeout=25)
        except Exception as exc:  # noqa: BLE001 - name what never settled
            raise AcceptanceFailure(
                f"a stale acknowledgment never stopped reading connected "
                f"(frame: {console.text('.truth-frame')!r}): {exc}") from exc
        require(console.js("() => displayInfo.tier") == tier_before,
                "the stale acknowledgment changed the output tier")
        stale_frame, stale_age, stale_label = console.js("""() => [
          document.querySelector('.truth-frame').textContent.trim(),
          Date.now() / 1000 - device.last_acknowledged_at_epoch,
          clockLabel(device.last_acknowledged_at_epoch),
        ]""")
        match = re.fullmatch(r"Last acknowledged frame (.+) \((\d+)s ago\)", stale_frame)
        require(match is not None,
                f"stale frame reads {stale_frame!r}, expected an aged acknowledged line")
        require(match.group(1) == stale_label,
                f"stale frame names {match.group(1)!r}, not the reported epoch {stale_label!r}")
        require(int(match.group(2)) >= 5,
                f"stale frame reports only {match.group(2)}s, inside the fresh threshold")
        require(abs(int(match.group(2)) - stale_age) <= 2,
                f"stale frame says {match.group(2)}s but the epoch is {stale_age:.1f}s old")
        require(console.text(".truth-device-text") == "Panel connected",
                "the stale state stopped reporting the device's own status")
        require(console.text(".truth-cause") == "Automation",
                f"the stale state changed the cause to {console.text('.truth-cause')!r}")
        console.shot(screens, "6-stale-ack")
        log("E1 passed: no acknowledgment, the exact acknowledged line, and a stale acknowledgment "
            "with no tier change all read truthfully")
        require(not errors, f"page errors during group E: {errors}")
    finally:
        sink.gate.set()
        console.close()


def run(port: int, headed: bool, screens: Path, groups: str) -> None:
    from playwright.sync_api import sync_playwright

    selected = set(groups.lower())
    with tempfile.TemporaryDirectory(prefix="studio-s05a-gate-") as directory:
        root = Path(directory)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=not headed)
                try:
                    # A: panel present, two saved slots, no rules, no tick.
                    if "a" in selected:
                        with studio_server(port, root, slots=two_saved_slots(), tick=0.0) as (base, app, store, sink, hook):
                            group_a(browser, base, sink, screens)
                    # B: panel present, a rule that can change under a dirty draft.
                    if "b" in selected:
                        with studio_server(port + 1, root, slots=two_saved_slots(), rules=True, tick=1.0) as (base, app, store, sink, hook):
                            group_b(browser, base, sink, screens)
                    # C: absent panel, a renderer that fails on request.
                    if "c" in selected:
                        with studio_server(port + 2, root, slots=two_saved_slots(), panel=False) as (base, app, store, sink, hook):
                            group_c(browser, base, hook, screens)
                    # D: placement, drag and media regressions.
                    if "d" in selected:
                        with studio_server(port + 3, root, slots=[None, None, None, None]) as (base, app, store, sink, hook):
                            group_d(browser, base, sink, screens)
                    # E: delivery evidence (ack, none, stale) under a tick, with
                    # a panel sink the gate can hold and release.
                    if "e" in selected:
                        gated = GatedSink()
                        with studio_server(port + 4, root, slots=two_saved_slots(), tick=1.0,
                                           sender=gated, panel_send_timeout_seconds=120) as (base, app, store, sink, hook):
                            group_e(browser, base, gated, screens)
                finally:
                    browser.close()
        finally:
            render.shutdown()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--screens", help="directory for the screenshots")
    parser.add_argument("--headed", action="store_true", help="watch the run in a visible browser")
    parser.add_argument("--groups", default="abcde",
                        help="which scenario groups to run (default abcde); useful for base-red evidence")
    args = parser.parse_args()

    screens = Path(args.screens) if args.screens else Path(tempfile.mkdtemp(prefix="studio-s05a-screens-"))
    screens.mkdir(parents=True, exist_ok=True)
    try:
        run(args.port, args.headed, screens, args.groups)
    except AcceptanceFailure as exc:
        print(f"[acceptance] FAILED: {exc}", file=sys.stderr)
        log(f"evidence kept in {screens}")
        return 1
    except Exception as exc:  # a broken check must still name where it died
        print(f"[acceptance] FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        log(f"evidence kept in {screens}")
        return 1
    log(f"evidence kept in {screens}")
    log("PASSED: rail truth, editor-only selection, dirty Edit under a live rule, Save/Discard, "
        "dirty Show and Resume, Edit/Live no-op (clean, dirty, override, mid-edit), unavailable "
        "preview, delivery truth (acknowledged, none, stale), video-takeover truth, keyboard, "
        "second-tab mirror, placement/drag/media")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

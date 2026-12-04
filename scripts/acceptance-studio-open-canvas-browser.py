#!/usr/bin/env python3
"""Open canvas no-panel browser gate.

One in-process Studio per group, its own port and a temporary data directory,
real Chromium for the page and the real Python renderer for every frame. The
panel sender is a counting sink or absent, never real hardware and never
canonical Studio.

Exercises the normal workspace through real clicks, typing and websocket
handlers: shelf/chooser placement, automatic commit and LCD selection, Layout,
Undo, scene activation, text/number debounce, persistence failure, stale and
duplicate retries, two browsers, Debug transitions, reconnect/restart,
rules/alert/video takeovers, responsive screenshots and local timings.

Usage:
    python3 scripts/acceptance-studio-open-canvas-browser.py [--port N]
        [--screens DIR] [--headed]
"""
from __future__ import annotations

import argparse
import json
import logging
import os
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

DEFAULT_PORT = 8971
SETTLE_SECONDS = 20.0


class AcceptanceFailure(RuntimeError):
    pass


def log(message: str) -> None:
    print(f"[open-canvas] {message}", flush=True)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AcceptanceFailure(message)


class Sink:
    def __init__(self) -> None:
        self.frames: list[tuple[float, bytes]] = []
        self.lock = threading.Lock()

    def send(self, frame: bytes) -> None:
        with self.lock:
            self.frames.append((time.monotonic(), frame))

    def count(self) -> int:
        with self.lock:
            return len(self.frames)


class FakeVideo:
    frame = b"\xff\xd8synthetic-open-canvas\xff\xd9"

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
    def __init__(self, port: int) -> None:
        self.port = port
        self.calls = 0
        self.lock = threading.Lock()

    def __call__(self, markup: str, width: int, height: int) -> bytes:
        with self.lock:
            self.calls += 1
        markup = markup.replace(
            "<head>", f'<head><base href="http://127.0.0.1:{self.port}/">', 1
        )
        return render.render_html_to_png(markup, width, height)


def region(widget: str, **settings) -> dict:
    return {
        "widget": widget,
        "sizeMode": "contain",
        "alignH": "center",
        "alignV": "center",
        "photoIndex": 0,
        "settings": settings,
    }


def scene_dict(regions: list, layout: str = "split", percent: int = 50) -> dict:
    return {
        "canvas": {"width": 1280, "height": 480},
        "split": {"orientation": "vertical", "percent": percent},
        "regions": regions,
        "layout": layout,
    }


def weather_clock() -> dict:
    return scene_dict([region("weather"), region("clock")], "split")


def clock_only(label: str = "") -> dict:
    return scene_dict([region("clock", label=label), None], "full")


def seed_slots(data: Path, slots: list, active: int = 1, revision: int = 0) -> None:
    (data / "slots.json").write_text(json.dumps({
        "active": active,
        "revision": revision,
        "slots": slots,
    }))


def seed_rule(data: Path, show_slot: int = 2) -> Path:
    path = data / "rules.json"
    path.write_text(json.dumps({"rules": [
        {"if": {"source": "weather", "state": "active"}, "show": show_slot}
    ]}))
    return path


@contextmanager
def studio_server(port: int, root: Path, *, slots: list | None = None,
                  panel: bool = True, rules: bool = False, tick: float = 0.0,
                  data_dir: Path | None = None, sink: Sink | None = None):
    data = data_dir or (root / f"data-{port}")
    data.mkdir(parents=True, exist_ok=True)
    if slots is not None:
        seed_slots(data, slots)
    rules_path = seed_rule(data) if rules else None
    os.environ["THERMALRIGHT_DISPLAY_DATA_DIR"] = str(data)
    store = SceneStore(path=data / "scene.json", schedule=lambda delay, fn: None)
    sender = sink if sink is not None else (Sink() if panel else None)
    hook = EditorHook(port)
    base = f"http://127.0.0.1:{port}"
    app = create_app(
        store,
        frame_sender=sender,
        render_hook=lambda: render.render_url_to_png(base + "/render", 1280, 480),
        editor_frame_hook=hook,
        video_stream_factory=FakeVideo,
        media_staging=MediaStaging(root=data / "staged"),
        sources=[],
        scene_tick_seconds=tick,
        rules_path=rules_path,
    )
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 20
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        require(server.started, "isolated Studio server did not start")
        yield base, app, store, sender, data, hook
    finally:
        # Let an in-flight frame operation finish before closing the port.
        time.sleep(0.4)
        server.should_exit = True
        thread.join(timeout=10)


def post_event(base: str, source_id: str, kind: str, payload: dict | None = None) -> None:
    response = httpx.post(base + "/events", json={
        "events": [{"source_id": source_id, "kind": kind, "payload": payload or {}}]
    })
    require(response.status_code == 200, f"POST /events returned {response.status_code}: {response.text}")


class Client:
    def __init__(self, browser, base: str, errors: list[str], name: str = "a") -> None:
        self.name = name
        self.frames: list[dict] = []
        self.sent: list[dict] = []
        self.page = browser.new_page(viewport={"width": 1440, "height": 1000})
        self.page.on("pageerror", lambda exc: errors.append(f"{name} pageerror: {exc}"))
        def console_error(msg) -> None:
            if msg.type != "error":
                return
            # The Debug thumbnail rail deliberately answers 409 when a Save
            # lands mid-render and refetches on the next revision. The normal
            # workspace does not fetch thumbnails at all.
            if "status of 409" in msg.text:
                return
            # The gate injects this legacy save failure to prove Debug stays
            # open with the draft; the legacy Console reports it on the console.
            if "Could not save the scene" in msg.text:
                return
            errors.append(f"{name} console error: {msg.text}")

        self.page.on("console", console_error)
        self.page.on("websocket", self._watch)
        self.page.goto(base + "/", wait_until="load")
        self.wait("() => !!document.querySelector('.open-canvas')")
        self.wait("() => !!scene && !!editorSrc")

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

    def js(self, expression: str, arg=None):
        return self.page.evaluate(expression, arg) if arg is not None else self.page.evaluate(expression)

    def wait(self, expression: str, timeout: float = SETTLE_SECONDS) -> None:
        self.page.wait_for_function(expression, timeout=timeout * 1000)

    def text(self, selector: str) -> str:
        return self.js(f"() => document.querySelector({json.dumps(selector)})?.textContent.trim() || ''")

    def texts(self, selector: str) -> list[str]:
        return self.js(f"() => Array.from(document.querySelectorAll({json.dumps(selector)})).map(el => el.textContent.trim())")

    def op(self, payload: dict) -> None:
        self.page.evaluate("op => sendOp(op)", payload)

    def raw_normal(self, payload: dict) -> None:
        self.page.evaluate(
            """payload => {
                normalCommitInFlight = { opId: payload.opId, meta: {}, payload };
                normalStatus.pending = true;
                ws.send(JSON.stringify(payload));
            }""",
            payload,
        )

    def shot(self, screens: Path, name: str) -> None:
        self.page.screenshot(path=str(screens / f"open-canvas-{name}-{self.name}.png"), full_page=False)

    def close(self) -> None:
        self.page.close()


def wait_quiet(client: Client, seconds: float = 0.4) -> None:
    client.page.wait_for_timeout(int(seconds * 1000))


def wait_frames(sink, before: int, at_least: int = 1, timeout: float = 8.0) -> int:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if sink.count() >= before + at_least:
            return sink.count()
        time.sleep(0.05)
    raise AcceptanceFailure(f"fake sender received {sink.count() - before} frames, expected at least {at_least}")


def no_horizontal_overflow(client: Client) -> None:
    values = client.js("""() => ({
      doc: document.documentElement.scrollWidth,
      view: document.documentElement.clientWidth,
    })""")
    require(values["doc"] <= values["view"] + 1,
            f"document overflows horizontally: {values['doc']} > {values['view']}")


# --- group A: fresh install, shelf, automatic commit, Undo, timings --------


def group_a(browser, root: Path, port: int, screens: Path, errors: list[str]) -> None:
    with studio_server(port, root, slots=None, panel=True) as (base, app, store, sink, data, hook):
        client = Client(browser, base, errors, "fresh")
        try:
            require(not (data / "slots.json").exists(), "opening a fresh install wrote slots.json")
            require(client.js("() => document.querySelectorAll('.oc-shelf-card').length") == 4,
                    "the shelf does not have four choices")
            require(client.js("() => !!document.getElementById('ocAddWidget') && !!document.getElementById('ocLayout') && !!document.getElementById('ocUndo')"),
                    "Add widget, Layout and Undo are not all visible")
            require(not client.page.locator("#ocShow, #ocResume").count(), "obsolete output controls are visible")
            require(client.js("() => document.querySelector('#preview').hidden"), "empty canvas exposed the raster prompt")
            client.page.click("#ocLayout")
            client.page.click('[data-oc-layout-split]')
            client.page.click('[data-oc-pick="clock"]')
            client.wait("() => scene.layout === 'split' && scene.regions[0]?.widget === 'clock' && scene.regions[1] === null")
            client.page.click("#ocUndo")
            client.wait("() => scene.layout === 'empty'")
            for kind in ("weather", "system_health", "photo"):
                client.wait(f"""() => {{
                    const img = document.querySelector('[data-oc-shelf-thumb="{kind}"]');
                    return !!img && img.tagName === 'IMG' && img.complete && img.naturalWidth > 0;
                }}""")
            log("A1 passed: fresh install opened without writes; four real shelf thumbnails; actions visible")

            before_frames = sink.count() if sink else 0
            client.page.evaluate("() => { window.__ocT0 = performance.now(); }")
            revision = client.js("() => normalRevision")
            client.page.click("#ocLayout")
            client.page.click('[data-oc-layout-full]')
            client.page.click('[data-oc-pick="clock"]')
            client.wait("() => scene.layout === 'full' && scene.regions[0]?.widget === 'clock'")
            client.wait(f"() => normalRevision === {revision + 1}")
            client.wait("() => !!editorSrc && document.getElementById('preview')?.src === editorSrc")
            elapsed = client.js("() => performance.now() - window.__ocT0")
            require(elapsed < 1000, f"browser frame took {elapsed:.0f}ms to reflect the commit")
            require(client.text("#ocOutputMode") == "Follows selected scene", "normal edit changed the output mode")
            require(client.js("() => !document.getElementById('ocUndo').disabled"), "Undo stayed disabled after a commit")
            after_frames = wait_frames(sink, before_frames) if sink else 0
            written = json.loads((data / "slots.json").read_text())
            require(written["revision"] == revision + 1, f"slots.json revision is {written.get('revision')!r}")
            log(f"A2 passed: full-width clock committed automatically, revision {revision + 1}, local frame {elapsed:.0f}ms; sender frames {before_frames}->{after_frames}")

            client.page.click("#ocUndo")
            client.wait(f"() => scene.layout === 'empty' && normalRevision === {revision + 2}")
            require(client.js("() => !normalHistory.canUndo"), "Undo did not empty the history")
            require(client.text("#ocOutputMode") == "Follows selected scene", "Undo changed the output mode")
            client.shot(screens, "fresh-undo")
            log("A3 passed: Undo restored the empty composition with automatic output")
        finally:
            client.close()


# --- group B: existing install, shelf/chooser, typing, layout, scenes -----


def group_b(browser, root: Path, port: int, screens: Path, errors: list[str]) -> None:
    slots = [weather_clock(), clock_only("Scene B"), None, None]
    with studio_server(port, root, slots=slots, panel=True) as (base, app, store, sink, data, hook):
        client = Client(browser, base, errors, "existing")
        try:
            before_bytes = (data / "slots.json").read_bytes()
            wait_quiet(client, 0.8)
            require((data / "slots.json").read_bytes() == before_bytes,
                    "opening an existing install rewrote slots.json")
            require(client.js("() => sceneSlots.selected === 1 && sceneSlots.active === 1"),
                    "the existing install did not restore slot 1")
            require(client.js("() => scene.layout === 'split' && scene.regions[0]?.widget === 'weather' && scene.regions[1]?.widget === 'clock'"),
                    "the existing weather+clock scene did not load")
            client.wait("() => document.querySelectorAll('.oc-template img').length >= 8")
            require(client.js("() => !!document.querySelector('[data-oc-template=\"Austin skyline\"]') && !!document.querySelector('[data-oc-template=\"Austin Capitol\"]')"),
                    "the Austin Weather templates are missing from the normal panel")
            require(client.js("() => normalFieldByKey(0, 'scenery')?.choices?.length === 7"),
                    "the Austin scenery setting is missing from the normal panel")
            client.wait("() => { const img = document.querySelector('[data-oc-template-thumb=\"Austin skyline\"]'); return img && img.tagName === 'IMG' && img.complete && img.naturalWidth > 0; }")
            client.shot(screens, "1440-weather-clock")
            log("B1 passed: existing four-slot install loaded without writes; weather+clock scene and actual template thumbnails including Austin")

            # Each shelf choice adds or replaces the selected region; Undo
            # restores the clock every time.
            for kind in ("weather", "clock", "system_health"):
                client.page.click('[data-oc-region="1"]')
                client.page.click(f'[data-oc-shelf-kind="{kind}"]')
                client.wait(f"() => scene.regions[1]?.widget === '{kind}'")
                if kind == "weather":
                    client.wait("() => scene.regions[1]?.settings.template === 'Austin skyline'")
                if kind == "clock":
                    client.wait("() => scene.regions[1]?.settings.style === 'Split-flap'")
                    select_style = client.page.locator('[data-oc-setting][data-setting-key="style"]')
                    require(select_style.is_visible(), "Clock style is missing from Appearance")
                    require(select_style.locator("option").count() == 7, "the six approved clock styles must be selectable")
                client.wait("() => !document.getElementById('ocUndo').disabled", timeout=8)
                client.page.click("#ocUndo")
                client.wait("() => scene.regions[1]?.widget === 'clock'")
                log(f"B2 shelf {kind}: commit and Undo passed")
            client.page.click('[data-oc-shelf-kind="photo"]')
            client.wait("() => scene.layout === 'full' && scene.regions[0]?.widget === 'photo' && scene.regions[0]?.sizeMode === 'stretch'")
            require("mode-stretch" in httpx.get(base + "/render").text, "the LCD render did not use stretch")
            client.page.click("#ocUndo")
            client.wait("() => scene.layout === 'split' && scene.regions[1]?.widget === 'clock'")
            log("B2 passed: quick defaults applied atomically, Photo stretched across the LCD, and Undo restored the prior split")

            # Selecting is client-only.
            revision = client.js("() => normalRevision")
            client.page.click('[data-oc-region="1"]')
            wait_quiet(client, 0.3)
            require(client.js("() => selectedRegion === 1"), "clicking the right region did not select it")
            require(client.js("() => normalRevision") == revision, "selecting a region sent a composition change")
            require(client.text(".oc-selected-title h2") == "Time", "the selected panel did not follow the clock region")

            # Shelf replaces the selected region.
            revision_before = client.js("() => normalRevision")
            client.page.click("#ocAddWidget")
            client.page.click('[data-oc-pick="timer"]')
            client.page.locator('[data-oc-place="right"]').click()
            client.wait(f"() => scene.regions[1]?.widget === 'timer' && normalRevision === {revision_before + 1}")
            require(client.text(".oc-selected-title h2") == "Timer", "the selected panel did not follow the timer")
            require(client.js("() => !!document.querySelector('.oc-timer-actions')"), "Timer did not expose Start/Pause/Reset")
            client.shot(screens, "timer-selected")
            client.page.click("#ocUndo")
            client.wait(f"() => scene.regions[1]?.widget === 'clock' && normalRevision === {revision_before + 2}")

            # Layout Full with two occupied regions asks Keep left/right.
            client.page.click("#ocLayout")
            client.wait("() => !!document.querySelector('.oc-popover')")
            client.page.click('[data-oc-layout-full]')
            client.wait("() => document.querySelectorAll('[data-oc-keep]').length === 2")
            client.page.click('[data-oc-keep="right"]')
            client.wait("() => scene.layout === 'full' && scene.regions[0]?.widget === 'clock'")
            client.page.click("#ocUndo")
            client.wait("() => scene.layout === 'split' && scene.regions[0]?.widget === 'weather'")
            log("B3 passed: replace, Layout Full Keep right and Undo restored both regions")

            # The chooser can place a new widget across the display in one edit.
            client.page.click("#ocAddWidget")
            client.page.click('[data-oc-pick="photo"]')
            client.page.get_by_role("button", name="Full display", exact=True).click()
            client.wait("() => scene.layout === 'full' && scene.regions[0]?.widget === 'photo'")
            photos = client.page.get_by_role("group", name="Sample photos")
            require(photos.get_by_role("button").count() == 9, "sample photos are missing from the picker")
            photos.get_by_role("button", name="Forest path").click()
            client.wait("() => scene.regions[0].photoIndex === 1")
            photos.get_by_role("button", name="Forest path", pressed=True).wait_for()
            client.wait("() => editorPreviewRevision === normalRevision && !document.getElementById('preview').hidden")
            client.shot(screens, "sample-photos")
            client.page.click("#ocUndo")
            client.wait("() => scene.layout === 'full' && scene.regions[0].photoIndex === 0")
            client.page.click("#ocUndo")
            client.wait("() => scene.layout === 'split' && scene.regions[1]?.widget === 'clock'")

            # Native shelf and region drags use the same history as button edits.
            canvas = client.page.locator(".oc-region-layer")
            width = canvas.bounding_box()["width"]
            right = {"x": width * 0.85, "y": 80}
            center = {"x": width * 0.5, "y": 80}
            client.page.locator('[data-oc-shelf-kind="system_health"]').drag_to(canvas, target_position=right)
            client.wait("() => scene.regions[1]?.widget === 'system_health'")
            client.page.locator('[data-oc-region="0"]').drag_to(canvas, target_position=right)
            client.wait("() => scene.regions[0]?.widget === 'system_health' && scene.regions[1]?.widget === 'weather'")
            client.page.locator('[data-oc-region="1"]').drag_to(canvas, target_position=center)
            client.wait("() => scene.layout === 'full' && scene.regions[0]?.widget === 'weather'")
            revision = client.js("() => normalRevision")
            client.page.locator('[data-oc-region="0"]').drag_to(client.page.locator(".oc-titlebar"))
            require(client.js("() => normalRevision") == revision, "a cancelled drag changed the scene")
            for offset in range(1, 4):
                client.page.click("#ocUndo")
                client.wait(f"() => normalRevision === {revision + offset}")
            client.wait("() => scene.layout === 'split' && scene.regions[0]?.widget === 'weather' && scene.regions[1]?.widget === 'clock'")
            log("B3 placement passed: full display, shelf drag, moving and expanding regions, cancel and Undo")

            # Remove keeps the other region; Undo restores it.
            client.page.click('[data-oc-region="0"]')
            client.page.click('[data-oc-remove="0"]')
            client.wait("() => scene.regions[0] === null && scene.regions[1]?.widget === 'clock'")
            client.page.click("#ocUndo")
            client.wait("() => scene.regions[0]?.widget === 'weather'")

            # The chooser and Undo update the saved scene and the display together.
            frames_before = sink.count()
            client.page.select_option("#ocScene", "2")
            client.wait("() => sceneSlots.selected === 2 && sceneSlots.active === 2 && displayedSlot() === 2")
            wait_frames(sink, frames_before)
            require(SceneStore(path=data / "scene.json").selected_slot == 2,
                    "the new output selection did not survive reload")
            client.page.click("#ocUndo")
            client.wait("() => sceneSlots.selected === 1 && sceneSlots.active === 1 && displayedSlot() === 1 && scene.layout === 'split'")
            log("B4 passed: scene selection and Undo changed both the editor and the LCD target")

            # Optional labels can clear, and Undo restores the previous text.
            client.page.click('[data-oc-region="1"]')
            label = client.page.locator('[data-oc-setting][data-setting-key="label"]')
            label.fill("Kitchen")
            label.press("Tab")
            client.wait("() => scene.regions[1].settings.label === 'Kitchen'")
            label.fill("")
            label.press("Tab")
            client.wait("() => scene.regions[1].settings.label === ''")
            client.page.click("#ocUndo")
            client.wait("() => scene.regions[1].settings.label === 'Kitchen'")
            history_before = client.js("() => normalHistory.length")
            client.page.fill('[data-oc-setting][data-setting-key="label"]', "A")
            client.page.wait_for_timeout(120)
            client.page.fill('[data-oc-setting][data-setting-key="label"]', "AB")
            client.page.wait_for_timeout(120)
            client.page.fill('[data-oc-setting][data-setting-key="label"]', "ABC")
            client.wait("() => scene.regions[1].settings.label === 'ABC'")
            client.page.click(".oc-titlebar h1")
            wait_quiet(client, 0.3)
            require(client.js("() => normalHistory.length") == history_before + 1,
                    "one rapid text gesture produced more than one Undo entry")
            client.page.click("#ocUndo")
            client.wait("() => scene.regions[1].settings.label === 'Kitchen'")
            log("B5 passed: clearing optional text and rapid-change coalescing into one Undo entry")

            # Focus and cursor survive live messages while typing. The
            # 300ms inactivity rule may commit the valid value; it must not
            # rebuild the field or reset the text.
            client.page.focus('[data-oc-setting][data-setting-key="label"]')
            client.page.fill('[data-oc-setting][data-setting-key="label"]', "Focused")
            wait_quiet(client, 1.4)
            require(client.js("() => document.activeElement?.dataset?.settingKey === 'label'"),
                    "a live message stole focus from the setting field")
            require(client.js("() => document.activeElement.value") == "Focused",
                    "a live message reset the in-progress text")
            client.page.click(".oc-titlebar h1")
            client.wait("() => scene.regions[1].settings.label === 'Focused'")

            # Cancel a chooser without mutation.
            revision_before = client.js("() => normalRevision")
            client.page.click("#ocAddWidget")
            client.wait("() => !!document.querySelector('.oc-chooser')")
            client.page.keyboard.press("Escape")
            client.wait("() => !document.querySelector('.oc-chooser')")
            require(client.js("() => normalRevision") == revision_before,
                    "closing the chooser changed the composition")
            require(client.js("() => document.activeElement?.id") == "ocAddWidget",
                    "Escape did not restore focus to Add widget")

            # Named tools open their intended views directly.
            for space, heading in (("sources", "Sources"), ("behavior", "Automation")):
                client.page.locator(f'[data-oc-space="{space}"]').click()
                client.page.get_by_role("heading", name=heading, exact=True).wait_for()
                client.page.click("#debugSwitch")
                client.page.locator(".open-canvas").wait_for()
            client.page.click("#ocAddWidget")
            client.page.fill("#ocChooserSearch", "my data")
            client.wait("() => document.querySelectorAll('.oc-choice').length === 1")
            require(client.text(".oc-choice strong") == "My data", "search did not narrow to My data")
            client.page.keyboard.press("Escape")

            # Keyboard placement focuses the new options immediately.
            client.page.click("#ocAddWidget")
            client.page.locator('[data-oc-pick="clock"]').press("Enter")
            require(client.js("() => document.activeElement?.dataset.ocPlace") == "left", "placement choices did not receive focus")
            client.page.keyboard.press("Tab")
            client.wait("() => document.activeElement?.dataset.ocPlace === 'center'", timeout=3)
            client.page.keyboard.press("Escape")
            log("B6 passed: named settings views, widget search, keyboard placement and focus return")

            # Simulated preview isolation (weather region).
            client.page.click('[data-oc-region="0"]')
            wait_quiet(client, 0.3)
            revision_before = client.js("() => normalRevision")
            bytes_before = (data / "slots.json").read_bytes()
            response = httpx.post(base + "/editor-preview-state", json={"region": 0, "state": "day"})
            require(response.status_code == 200, f"simulated preview returned {response.status_code}: {response.text}")
            require(response.json().get("simulated") is True, "simulated preview is not labelled simulated")
            require(client.js("() => normalRevision") == revision_before, "simulated preview changed the revision")
            require((data / "slots.json").read_bytes() == bytes_before, "simulated preview changed saved scenes")
            log("B7 passed: a simulated preview did not change the saved scene or revision")

            # Split and widget placement save atomically. Escape leaves the full layout.
            client.page.click("#ocLayout")
            client.page.click('[data-oc-layout-full]')
            client.wait("() => document.querySelectorAll('[data-oc-keep]').length === 2")
            client.page.click('[data-oc-keep="right"]')
            client.wait("() => scene.layout === 'full'")
            revision_before = client.js("() => normalRevision")
            bytes_before = (data / "slots.json").read_bytes()
            client.page.click("#ocAddWidget")
            client.page.click('[data-oc-pick="weather"]')
            require(client.page.locator('[data-oc-place]').count() == 3, "full scene chooser skipped placement")
            require(client.js("() => normalRevision") == revision_before, "choosing a widget replaced the full scene early")
            client.page.keyboard.press("Escape")
            client.page.click("#ocLayout")
            client.page.click('[data-oc-layout-split]')
            client.page.locator(".oc-chooser").wait_for()
            client.page.keyboard.press("Escape")
            require(client.js("() => scene.layout") == "full", "Escape left a split layout")
            require(client.js("() => document.activeElement?.id") == "ocLayout", "Escape did not return focus to Layout")
            require((data / "slots.json").read_bytes() == bytes_before, "cancelled split reached persistence")
            client.page.click("#ocLayout")
            client.page.click('[data-oc-layout-split]')
            client.page.click('[data-oc-pick="weather"]')
            client.wait(f"() => scene.layout === 'split' && scene.regions[0]?.widget === 'clock' && scene.regions[1]?.widget === 'weather' && normalRevision === {revision_before + 1}")
            require(client.js("() => editorPreviewRevision === normalRevision || document.getElementById('preview').hidden"),
                    "the old full frame was visible against new split regions")
            client.wait("() => editorPreviewRevision === normalRevision && !document.getElementById('preview').hidden")
            log("B8 passed: cancelled split kept the original, then a single save placed the second widget")

            # The constrained divider previews locally and coalesces a drag
            # gesture into one Undo entry.
            client.page.click("#ocLayout")
            client.page.focus("#ocSplitPercent")
            for _ in range(5):
                client.page.keyboard.press("ArrowRight")
                client.page.wait_for_timeout(40)
            client.page.keyboard.press("Tab")
            client.wait("() => scene.split.percent > 50")
            client.page.click("#ocUndo")
            client.wait("() => scene.split.percent === 50")
            log("B9 passed: split percentage committed from the range control and one Undo restored 50%")
        finally:
            client.close()


# --- group C: transactions, two browsers, Debug, reconnect/restart --------


def group_c(browser, root: Path, port: int, screens: Path, errors: list[str]) -> None:
    slots = [clock_only("Stable"), clock_only("Scene B"), None, None]
    with studio_server(port, root, slots=slots, panel=True) as (base, app, store, sink, data, hook):
        client = Client(browser, base, errors, "tx")
        second = None
        try:
            wait_frames(sink, 0)
            wait_quiet(client, 0.3)
            before_frames = sink.count()
            client.page.click('[data-oc-region="0"]')
            client.page.focus('[data-oc-setting][data-setting-key="label"]')
            client.page.fill('[data-oc-setting][data-setting-key="label"]', "One")
            client.page.click(".oc-titlebar h1")
            client.wait("() => scene.regions[0].settings.label === 'One' && normalRevision === 1")
            wait_frames(sink, before_frames)
            wait_quiet(client, 0.4)
            require(sink.count() == before_frames + 1,
                    f"one accepted clock change sent {sink.count() - before_frames} frames, expected 1")

            # Duplicate retry applies once.
            revision = client.js("() => normalRevision")
            payload = {
                "type": "normalCommit", "opId": "duplicate-1", "revision": revision, "slot": 1,
                "op": {"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Dup"},
            }
            client.raw_normal(payload)
            client.wait("() => scene.regions[0].settings.label === 'Dup'")
            revision_after_first = client.js("() => normalRevision")
            client.raw_normal(payload)
            wait_quiet(client, 0.4)
            require(client.js("() => normalRevision") == revision_after_first,
                    "duplicate retry advanced the revision")
            require(client.js("() => scene.regions[0].settings.label === 'Dup'"),
                    "duplicate retry applied a second change")

            # Stale revision is rejected and keeps the current scene.
            current = client.js("() => normalRevision")
            client.page.evaluate("""() => {
                const payload = {
                  type: 'normalCommit', opId: 'stale-1', revision: 0, slot: 1,
                  op: {type: 'setWidgetSetting', region: 0, key: 'label', value: 'Stale'}
                };
                normalCommitInFlight = { opId: payload.opId, meta: {}, payload };
                normalStatus.pending = true;
                ws.send(JSON.stringify(payload));
            }""")
            client.wait("() => document.getElementById('ocBanner')?.textContent.includes('older composition')")
            require(client.js("() => normalRevision") == current, "stale retry advanced the revision")
            require(client.js("() => scene.regions[0].settings.label === 'Dup'"),
                    "stale retry changed the scene")

            # Invalid op is rejected without mutation.
            client.page.evaluate("""() => {
                const payload = {
                  type: 'normalCommit', opId: 'invalid-1', revision: normalRevision, slot: 1,
                  op: {type: 'setWidget', region: 0, widget: 'not-a-widget'}
                };
                normalCommitInFlight = { opId: payload.opId, meta: {}, payload };
                normalStatus.pending = true;
                ws.send(JSON.stringify(payload));
            }""")
            client.wait("() => document.getElementById('ocBanner')?.textContent.includes('unknown widget')")
            require(client.js("() => scene.regions[0].settings.label === 'Dup'"),
                    "invalid op changed the scene")

            # Persistence failure: old state and file stay intact, Retry works.
            bytes_before = (data / "slots.json").read_bytes()
            revision_before = client.js("() => normalRevision")
            original_persist = store._persist_slots
            server_logger = logging.getLogger("studio.server")
            old_level = server_logger.level
            server_logger.setLevel(logging.CRITICAL)
            store._persist_slots = lambda *args, **kwargs: (_ for _ in ()).throw(OSError("synthetic disk full"))
            client.page.focus('[data-oc-setting][data-setting-key="label"]')
            client.page.fill('[data-oc-setting][data-setting-key="label"]', "Persisted")
            client.page.click(".oc-titlebar h1")
            client.wait("() => document.getElementById('ocBanner')?.textContent.includes('Could not save')")
            require(client.js("() => normalRevision") == revision_before, "persistence failure advanced the revision")
            require((data / "slots.json").read_bytes() == bytes_before, "persistence failure changed slots.json")
            require(client.js("() => scene.regions[0].settings.label === 'Dup'"), "persistence failure changed the scene")
            store._persist_slots = original_persist
            server_logger.setLevel(old_level)
            client.page.click('[data-oc-banner-action="retry"]')
            client.wait("() => scene.regions[0].settings.label === 'Persisted'")
            require(client.js("() => normalRevision") == revision_before + 1,
                    "Retry did not commit exactly once")
            log("C1 passed: one frame per accepted change; duplicate applied once; stale/invalid/persistence failure left state intact; Retry committed once")

            # Two browsers mirror one authoritative store.
            second = Client(browser, base, errors, "tx2")
            second.wait("() => scene.regions[0].settings.label === 'Persisted'")
            client.page.focus('[data-oc-setting][data-setting-key="label"]')
            client.page.fill('[data-oc-setting][data-setting-key="label"]', "Two")
            client.page.click(".oc-titlebar h1")
            client.wait("() => scene.regions[0].settings.label === 'Two'")
            second.wait("() => scene.regions[0].settings.label === 'Two'")
            log("C2 passed: a second browser mirrored the same accepted scene")

            # External Debug draft blocks a normal commit and offers Debug.
            second.page.click("#debugSwitch")
            second.wait("() => !!document.querySelector('.console')")
            second.op({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Debug draft"})
            second.wait("() => dirty === true")
            client.page.focus('[data-oc-setting][data-setting-key="label"]')
            client.page.fill('[data-oc-setting][data-setting-key="label"]', "Blocked")
            client.page.click(".oc-titlebar h1")
            client.wait("() => document.getElementById('ocBanner')?.textContent.includes('unsaved Advanced draft')")
            require("Two" in httpx.get(base + "/render").text and "Debug draft" not in httpx.get(base + "/render").text,
                    "a normal commit replaced the shared Debug draft in persistence")
            require(client.js("() => document.querySelector('[data-oc-setting][data-setting-key=label]').value") == "Blocked",
                    "the rejected normal edit was not kept for Retry")
            second.op({"type": "discardScene"})
            second.wait("() => dirty === false")
            client.page.click('[data-oc-banner-action="retry"]')
            client.wait("() => scene.regions[0].settings.label === 'Blocked'")
            log("C3 passed: a shared unsaved Debug draft blocked normal commits; the edit stayed visible and Retry succeeded after discard")

            # Debug dirty exit offers Save/Discard/Stay.
            second.op({"type": "setWidgetSetting", "region": 0, "key": "label", "value": "Exit draft"})
            second.wait("() => dirty === true")
            wait_quiet(second, 0.4)
            require(second.js("() => debugMode === true"), "the second browser left Debug before the exit test")
            require(second.js("() => document.getElementById('debugSwitch')?.checked === true"),
                    "the Debug switch was not checked before the exit test")
            second.page.click("#debugSwitch")
            second.wait("() => !!document.getElementById('debugExitDialog')")
            second.page.click("#debugExitStay")
            second.wait("() => !document.getElementById('debugExitDialog')")
            require(second.js("() => !!document.querySelector('.console')"), "Stay left Debug")
            # A failed legacy save keeps the owner in Debug with the draft.
            failed_persist = store._persist_slots
            server_logger = logging.getLogger("studio.server")
            old_level = server_logger.level
            server_logger.setLevel(logging.CRITICAL)
            store._persist_slots = lambda *args, **kwargs: (_ for _ in ()).throw(OSError("synthetic save failure"))
            second.page.click("#debugSwitch")
            second.wait("() => !!document.getElementById('debugExitDialog')")
            second.page.click("#debugExitSave")
            wait_quiet(second, 0.5)
            require(second.js("() => !!document.querySelector('.console') && dirty === true && debugMode === true"),
                    "a failed Debug save left Debug or dropped the draft")
            second.page.locator("#debugExitError").get_by_text("Could not save the scene.", exact=False).wait_for()
            require(second.page.locator("#debugSwitch").is_checked(), "failed save left the Debug checkbox off")
            store._persist_slots = failed_persist
            server_logger.setLevel(old_level)
            second.page.click("#debugExitSave")
            second.wait("() => !!document.querySelector('.open-canvas') && dirty === false")
            require(second.js("() => scene.regions[0].settings.label === 'Exit draft'"),
                    "Save and return did not persist the Debug draft")
            second.page.click("#debugSwitch")
            second.wait("() => !!document.querySelector('.console')")
            second.shot(screens, "debug")
            second.page.click("#debugSwitch")
            second.wait("() => !!document.querySelector('.open-canvas')")
            require(second.js("() => document.querySelectorAll('.open-canvas').length === 1 && document.querySelectorAll('#debugSwitch').length === 1"),
                    "Debug transition left duplicate shells or switches")
            log("C4 passed: Debug dirty exit offered Stay, a failed save kept Debug, Save and return persisted; no duplicate shells")

            workbench = browser.new_page()
            try:
                workbench.goto(base + "/?variant=workbench")
                workbench.locator(".open-canvas").wait_for()
                workbench.locator("#debugSwitch").click()
                workbench.locator(".B").wait_for()
                workbench.locator("#debugSwitch").click()
                workbench.locator(".open-canvas").wait_for()
                workbench.locator('[data-oc-space="sources"]').click()
                workbench.get_by_role("heading", name="Sources", exact=True).wait_for()
                workbench.reload()
                workbench.locator(".open-canvas").wait_for()
                log("C4 Workbench passed: Debug opens and returns through the same switch")
            finally:
                workbench.close()

            # Websocket reconnect preserves input and disables mutations.
            client.page.focus('[data-oc-setting][data-setting-key="label"]')
            client.page.fill('[data-oc-setting][data-setting-key="label"]', "Offline text")
            client.page.evaluate("() => ws.close()")
            client.wait("() => document.getElementById('ocStatusText')?.textContent === 'Reconnecting'")
            require(client.js("() => document.querySelector('[data-oc-setting][data-setting-key=\\'label\\']').disabled === true"),
                    "mutating controls stayed enabled while reconnecting")
            require(client.js("() => document.querySelector('[data-oc-setting][data-setting-key=\\'label\\']').value") == "Offline text",
                    "reconnect lost unfinished input")
            client.wait("() => document.getElementById('ocStatusText')?.textContent !== 'Reconnecting'", timeout=15)
            client.wait("() => document.querySelector('[data-oc-setting][data-setting-key=\\'label\\']').disabled === false")
            require(client.js("() => scene.regions[0].settings.label === 'Exit draft'"),
                    "reconnect did not reconcile to the saved scene")
            log("C5 passed: reconnect disabled mutations, preserved input and reconciled state")
        finally:
            if second:
                second.close()
            client.close()

        # Process restart: revision and saved scene survive.
        revision = store.revision
        label = store.scene.regions[0].settings["label"]
    with studio_server(port + 40, root, slots=None, panel=True, data_dir=root / f"data-{port}") as (base2, app2, store2, sink2, data2, hook2):
        require(store2.revision == revision, f"restart revision {store2.revision} != {revision}")
        require(store2.scene.regions[0].settings["label"] == label,
                "restart did not restore the saved composition")
        page_client = Client(browser, base2, errors, "restart")
        try:
            page_client.wait(f"() => normalRevision === {revision}")
            page_client.wait(f"() => scene.regions[0].settings.label === {json.dumps(label)}")
            log(f"C6 passed: process restart restored revision {revision} and the saved composition")
        finally:
            page_client.close()


# --- group D: rules, alert/video takeover, disconnected, responsive --------


def group_d(browser, root: Path, port: int, screens: Path, errors: list[str]) -> None:
    slots = [weather_clock(), clock_only("Rule scene"), None, None]
    with studio_server(port, root, slots=slots, panel=True, rules=True) as (base, app, store, sink, data, hook):
        client = Client(browser, base, errors, "runtime")
        try:
            # A deliberately configured rule remains available in Advanced.
            post_event(base, "weather", "update", {"temperature": 70})
            client.op({"type": "resumeAutomation"})
            client.wait("() => displayInfo.tier === 'rule-match' && displayInfo.slot === 2")
            client.page.click('[data-oc-region="1"]')
            client.page.focus('[data-oc-setting][data-setting-key="label"]')
            client.page.fill('[data-oc-setting][data-setting-key="label"]', "Held")
            client.page.click(".oc-titlebar h1")
            client.wait("() => scene.regions[1].settings.label === 'Held'")
            require(client.js("() => !displayInfo.override && displayedSlot() === 2"), "editing took over the display")
            revision = client.js("() => normalRevision")
            label = client.page.locator('[data-oc-setting][data-setting-key="label"]')
            label.fill("Hel")
            label.fill("Held")
            label.press("Tab")
            wait_quiet(client, 0.5)
            require(client.js("() => !displayInfo.override && displayedSlot() === 2") and client.js("() => normalRevision") == revision,
                    "a no-op changed the display or created a revision")
            client.op({"type": "showSlot", "slot": 1})
            client.wait("() => displayInfo.override === true && displayInfo.slot === 1")
            render_html = httpx.get(base + "/render").text
            require("Held" in render_html, "the held normal edit did not reach /render")
            client.op({"type": "resumeAutomation"})
            client.wait("() => displayInfo.override === false && displayInfo.slot === 2")
            log("D1 passed: the configured rule and Advanced pin/resume remain available")

            # Alert takeover outranks the hold and says so.
            post_event(base, "agent:gate", "waiting", {"session_name": "Gate session"})
            client.page.click('[data-oc-region="0"]')
            client.page.click('[data-oc-setting][data-setting-key="showWind"]')
            client.wait("() => scene.regions[0].settings.showWind === false")
            client.wait("() => document.getElementById('ocStatusText')?.textContent === 'Displaying alert'")
            require(client.js("() => !!document.querySelector('.oc-canvas-notice')"),
                    "the alert takeover has no canvas notice")
            client.shot(screens, "blocked-alert")
            post_event(base, "agent:gate", "done")
            client.op({"type": "resumeAutomation"})
            client.wait("() => document.getElementById('ocStatusText')?.textContent !== 'Displaying alert'")
            log("D2 passed: an agent alert outranked the edit and cleared with truthful status")

            # Video takes over temporarily. Clear the configured rule's input
            # so Stop returns to the selected scene.
            post_event(base, "weather", "unavailable")
            client.op({"type": "resumeAutomation"})
            client.wait("() => !displayInfo.override && displayedSlot() === 1")
            upload = httpx.post(base + "/video-source", files={
                "file": ("clip.mp4", b"synthetic-video", "video/mp4")
            })
            require(upload.status_code == 200, f"video upload failed: {upload.status_code}")
            media_id = upload.json()["media_id"]
            client.op({"type": "startVideo", "media_id": media_id})
            client.wait("() => video.state === 'playing'")
            client.wait("() => document.getElementById('ocStatusText')?.textContent === 'Displaying video'")
            require(client.js("() => !!document.getElementById('ocStopVideo')"),
                    "Stop video is not visible during playback")
            client.page.click('[data-oc-region="1"]')
            client.page.focus('[data-oc-setting][data-setting-key="label"]')
            client.page.fill('[data-oc-setting][data-setting-key="label"]', "During video")
            client.page.click(".oc-titlebar h1")
            client.wait("() => scene.regions[1].settings.label === 'During video'")
            require(client.js("() => video.state === 'playing'"), "an edit stopped video")
            client.shot(screens, "blocked-video")
            client.page.click("#ocStopVideo")
            client.wait("() => video.state !== 'playing'")
            client.wait("() => document.getElementById('ocStatusText')?.textContent !== 'Displaying video'")
            require("During video" in httpx.get(base + "/render").text,
                    "Stop video did not recover the newest saved composition")
            log("D3 passed: video continued through edits, Stop recovered the newest saved composition")

            # Responsive screenshots and overflow checks.
            for width, height, name in ((1440, 1000, "1440"), (1024, 768, "1024"),
                                        (768, 1024, "768"), (390, 844, "390")):
                client.page.set_viewport_size({"width": width, "height": height})
                wait_quiet(client, 0.3)
                no_horizontal_overflow(client)
                box = client.js("""() => {
                  const el = document.querySelector('.oc-preview-wrap');
                  const r = el.getBoundingClientRect();
                  return {w: r.width, h: r.height};
                }""")
                require(abs(box["w"] / box["h"] - 8 / 3) < 0.02,
                        f"canvas lost 8:3 at {width}x{height}: {box}")
                require(client.js("() => document.getElementById('ocAddWidget').getBoundingClientRect().height >= 40"),
                        f"Add widget is under 40px at {width}x{height}")
                client.shot(screens, f"{name}-responsive")
            client.page.set_viewport_size({"width": 390, "height": 844})
            require(client.js("() => { const s = document.querySelector('.oc-shelf'); return s.scrollWidth > s.clientWidth; }"),
                    "the 390px shelf is not horizontally scrollable")
            client.page.set_viewport_size({"width": 1440, "height": 1000})

            # Reduced motion and long labels.
            client.page.emulate_media(reduced_motion="reduce")
            require(client.js("() => window.matchMedia('(prefers-reduced-motion: reduce)').matches"),
                    "reduced-motion emulation did not apply")
            duration = client.js("() => getComputedStyle(document.querySelector('#ocAddWidget')).transitionDuration")
            require(duration in ("0s", "0.00s", "0.0s"), f"reduced motion still transitions: {duration}")
            client.page.emulate_media(reduced_motion="no-preference")
            long_label = "L" * 80
            client.page.click('[data-oc-region="1"]')
            client.page.focus('[data-oc-setting][data-setting-key="label"]')
            client.page.fill('[data-oc-setting][data-setting-key="label"]', long_label)
            client.page.click(".oc-titlebar h1")
            client.wait(f"() => scene.regions[1].settings.label === {json.dumps(long_label)}")
            no_horizontal_overflow(client)
            log("D4 passed: responsive 1440/1024/768/390 screenshots, 8:3 canvas, 40px actions, reduced motion and long labels")
        finally:
            client.close()

    # Preview-only disconnected state, separate no-sender server.
    with studio_server(port + 1, root, slots=[clock_only("Offline")], panel=False) as (base2, app2, store2, sink2, data2, hook2):
        client = Client(browser, base2, errors, "preview-only")
        try:
            require(client.text("#ocStatusText") == "Preview only",
                    f"preview-only status is {client.text('#ocStatusText')!r}")
            client.page.focus('[data-oc-setting][data-setting-key="label"]')
            client.page.fill('[data-oc-setting][data-setting-key="label"]', "Still saved")
            client.page.click(".oc-titlebar h1")
            client.wait("() => scene.regions[0].settings.label === 'Still saved'")
            client.shot(screens, "disconnected")
            log("D5 passed: preview-only kept configuration editing and reported Display disconnected")
        finally:
            client.close()


def run(port: int, screens: Path, headed: bool) -> None:
    from playwright.sync_api import sync_playwright

    screens.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="open-canvas-gate-"))
    errors: list[str] = []
    started = time.monotonic()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=not headed)
        try:
            group_a(browser, root, port, screens, errors)
            group_b(browser, root, port + 2, screens, errors)
            group_c(browser, root, port + 4, screens, errors)
            group_d(browser, root, port + 6, screens, errors)
        finally:
            browser.close()
    require(not errors, "browser errors: " + "; ".join(errors[:5]))
    log(f"all groups passed in {time.monotonic() - started:.1f}s; screenshots in {screens}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--screens", type=Path, default=Path("/tmp/studio-open-canvas"))
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()
    try:
        run(args.port, args.screens, args.headed)
    except AcceptanceFailure as exc:
        print(f"[open-canvas] FAIL: {exc}", flush=True)
        raise SystemExit(1)


if __name__ == "__main__":
    main()

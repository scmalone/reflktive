"""Synthetic widget-state previews (S10), with their routes.

A preview is an explicit, stateless request for one allowlisted state of the
selected draft's widget (`store.scene`), never the saved slot, Live output or
the panel. It composes one region through the editor channel's
`record=False` path with a checked-in fixture, so a failure never writes
`display.last_render_error` or the panel's failure record.

Identical requests (same draft content, region and state) coalesce. Only one
preview render runs at a time process-wide, starts are spaced by
PREVIEW_MIN_INTERVAL_SECONDS, and at most PREVIEW_MAX_INFLIGHT distinct
previews may be in flight; beyond that a request is dropped rather than
queued behind Live. A request whose draft changed while it waited is dropped
rather than drawing stale settings.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import time
from typing import Callable

from fastapi import FastAPI, HTTPException, Request

from studio import web
from studio.editor_preview import EDITOR_ERROR_MAX_CHARS, LAYOUT_REGIONS, yield_to_live
from studio.preview_fixtures import KIND_STATES, PreviewUnavailable, UnsupportedPreview, build_preview
from studio.render import frame_mime
from studio.templates import compose_preview_region_html

logger = logging.getLogger(__name__)

PREVIEW_MAX_BODY_BYTES = 4096
PREVIEW_MAX_INFLIGHT = 2
PREVIEW_STATE_MAX_CHARS = 64
# Minimum spacing between preview render starts, process-wide. Without it a
# client can fire a new preview as soon as the previous one finishes and keep
# the single renderer busy alongside Live indefinitely. The first request is
# immediate; later ones wait their turn.
PREVIEW_MIN_INTERVAL_SECONDS = 0.5

# Safe, non-identifying reasons a loopback client may see. The real
# exception (a file path, a library message, a plugin's own text) is logged
# server-side only and never crosses this boundary.
PREVIEW_REASON_RENDERER_UNAVAILABLE = "preview renderer unavailable"
PREVIEW_REASON_WIDGET_FAILED = "a widget in this preview failed to render"
PREVIEW_REASON_RENDER_FAILED = "preview render failed"
PREVIEW_REASON_SETTINGS_INVALID = "preview unavailable for these settings"
PREVIEW_REASON_SUPERSEDED = "the draft changed while this preview was waiting; request it again"
PREVIEW_REASON_BUSY = "preview renderer is busy; try again"


def fingerprint(scene) -> str:
    return hashlib.sha256(
        json.dumps(scene.to_dict(), sort_keys=True).encode()
    ).hexdigest()[:16]


def _error(status: int, detail: str) -> dict:
    return {"status": status, "detail": detail}


class StatePreviews:
    def __init__(
        self,
        *,
        store,
        frame_hook: Callable[[str, int, int], bytes] | None,
        render_lock: asyncio.Lock,
    ):
        self.store = store
        self.frame_hook = frame_hook
        self.render_lock = render_lock
        self.lock = asyncio.Lock()
        self.inflight: dict[tuple[str, int, str], asyncio.Future] = {}
        self.next_render_at = 0.0

    async def _wait_for_interval(self) -> None:
        remaining = self.next_render_at - time.monotonic()
        if remaining > 0:
            await asyncio.sleep(remaining)

    def _superseded(self, draft_fingerprint: str) -> bool:
        return fingerprint(self.store.scene) != draft_fingerprint

    async def render(self, draft, region_index: int, state: str) -> dict:
        region = draft.regions[region_index]
        width_percent = 100 if draft.layout == "full" else 50
        draft_fingerprint = fingerprint(draft)
        try:
            spec = build_preview(region, state, width_percent, canvas=draft.canvas, split=draft.split)
        except UnsupportedPreview as exc:
            return _error(400, str(exc))
        except PreviewUnavailable as exc:
            return _error(422, str(exc))
        except Exception:
            # Settings are sanitized on load and on every op, so this is
            # defense against a malformed in-place edit, not a normal path.
            # Never let a bad setting surface as a bare 500.
            logger.exception("preview settings could not be read; Live is unaffected")
            return _error(422, PREVIEW_REASON_SETTINGS_INVALID)
        if self.frame_hook is None:
            return _error(503, PREVIEW_REASON_RENDERER_UNAVAILABLE)

        await yield_to_live(self.render_lock)
        async with self.lock:
            # The first wait can end while another preview held this lock and
            # Live started rendering, so wait for Live again after acquiring it.
            await yield_to_live(self.render_lock)
            if self._superseded(draft_fingerprint):
                return _error(409, PREVIEW_REASON_SUPERSEDED)
            await self._wait_for_interval()
            # A Live render may have started during the interval wait too.
            await yield_to_live(self.render_lock)
            if self._superseded(draft_fingerprint):
                return _error(409, PREVIEW_REASON_SUPERSEDED)
            self.next_render_at = time.monotonic() + PREVIEW_MIN_INTERVAL_SECONDS
            try:
                markup = compose_preview_region_html(
                    spec.region, spec.context, spec.width_percent,
                    canvas=draft.canvas, split=draft.split,
                )
                if 'data-render-error="1"' in markup:
                    # The preview's own boundary caught a raising widget and
                    # drew its placeholder. That is not the requested state.
                    logger.error(
                        "preview render failed (a widget raised while composing); Live is unaffected"
                    )
                    return _error(503, PREVIEW_REASON_WIDGET_FAILED)
                frame = await asyncio.to_thread(self.frame_hook, markup, spec.width, spec.height)
                if not frame:
                    raise RuntimeError("preview renderer returned no image")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error(
                    "preview render failed (%s); Live is unaffected",
                    (str(exc) or type(exc).__name__)[:EDITOR_ERROR_MAX_CHARS],
                )
                return _error(503, PREVIEW_REASON_RENDER_FAILED)

            # An edit can land while the renderer is drawing; then the bytes
            # describe settings the editor no longer has.
            if self._superseded(draft_fingerprint):
                return _error(409, PREVIEW_REASON_SUPERSEDED)

            payload = {
                "region": region_index,
                "kind": spec.kind,
                "state": spec.state,
                "fixture": spec.fixture,
                "width": spec.width,
                "height": spec.height,
                "mime": frame_mime(frame),
                "image_b64": base64.b64encode(frame).decode(),
                # A synthetic sample, never current source health or proof of
                # panel delivery; the UI labels it as a preview.
                "simulated": True,
            }
            if spec.kind == "sessions" and spec.state == "normal":
                # The count the widget actually drew, not a parallel estimate.
                payload["rows"] = markup.count('class="session-row"')
            return {"status": 200, "payload": payload}

    async def get_or_render(self, draft, region_index: int, state: str) -> dict:
        key = (fingerprint(draft), region_index, state)
        future = self.inflight.get(key)
        if future is not None and not future.done():
            # Shield the shared render from this waiter's cancellation: a
            # closed tab must not cancel the render other waiters await.
            return await asyncio.shield(future)
        # Drop finished entries before applying the cap: a caller that has
        # already returned should not make the next request look busy.
        for stale_key, stale_future in list(self.inflight.items()):
            if stale_future.done():
                del self.inflight[stale_key]
        if len(self.inflight) >= PREVIEW_MAX_INFLIGHT:
            return _error(429, PREVIEW_REASON_BUSY)
        future = asyncio.ensure_future(self.render(draft, region_index, state))
        self.inflight[key] = future

        def _forget(task: asyncio.Future) -> None:
            if self.inflight.get(key) is task:
                self.inflight.pop(key, None)

        future.add_done_callback(_forget)
        try:
            return await asyncio.shield(future)
        finally:
            # A cancelled creator leaves the shielded render running for the
            # other waiters; its done callback removes the entry when it ends.
            if future.done() and self.inflight.get(key) is future:
                self.inflight.pop(key, None)


def _parse_request(body: object) -> tuple[int, str]:
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="body must be one JSON object")
    unknown = set(body) - {"region", "state"}
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown key(s): {', '.join(sorted(unknown))}")
    if set(body) != {"region", "state"}:
        raise HTTPException(status_code=400, detail="body must carry exactly region and state")
    region_index = body["region"]
    state = body["state"]
    if isinstance(region_index, bool) or not isinstance(region_index, int):
        raise HTTPException(status_code=400, detail="region must be an integer")
    if not isinstance(state, str):
        raise HTTPException(status_code=400, detail="state must be a string")
    if len(state) > PREVIEW_STATE_MAX_CHARS:
        raise HTTPException(
            status_code=400, detail=f"state must not exceed {PREVIEW_STATE_MAX_CHARS} characters"
        )
    return region_index, state


def add_routes(app: FastAPI, previews: StatePreviews) -> None:
    @app.get("/editor-preview-states")
    def get_editor_preview_states(request: Request) -> dict:
        """S11: the supported kind/state matrix, so the browser never keeps
        its own copy. Read-only, loopback only."""
        web.require_loopback(request)
        return {"states": {kind: list(states) for kind, states in KIND_STATES.items()}}

    @app.post("/editor-preview-state")
    async def post_editor_preview_state(request: Request) -> dict:
        """S10: one supported synthetic state of the selected draft's widget,
        drawn by the real renderer at its panel content size. Loopback only,
        stateless, and never part of the 1-second tick. It reads the draft;
        it never saves it, polls a source, touches timers or media, sends a
        frame, or changes the panel's frame or render-error history."""
        web.require_loopback(request)
        # The editor's own page is the one browser caller (S11): its Origin
        # must be exactly the loopback host this request was sent to. A
        # foreign site, another port or a rebinding name is refused before
        # the body is read.
        web.require_browser_origin(
            request, detail="browser-origin requests are refused; post from a local program"
        )
        too_large = HTTPException(
            status_code=413, detail=f"body must not exceed {PREVIEW_MAX_BODY_BYTES} bytes"
        )
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > PREVIEW_MAX_BODY_BYTES:
            raise too_large
        raw = await web.read_capped_body(request, PREVIEW_MAX_BODY_BYTES, too_large)
        try:
            body = json.loads(raw)
        except Exception:
            raise HTTPException(status_code=400, detail="body is not valid JSON")
        region_index, state = _parse_request(body)

        draft = previews.store.scene
        if region_index not in LAYOUT_REGIONS[draft.layout]:
            raise HTTPException(
                status_code=400, detail=f"region {region_index} is not part of the current layout"
            )
        if draft.regions[region_index] is None:
            raise HTTPException(status_code=400, detail=f"region {region_index} is empty")

        result = await previews.get_or_render(draft, region_index, state)
        if result["status"] != 200:
            raise HTTPException(status_code=result["status"], detail=result["detail"])
        return result["payload"]

"""Thumbnails: saved-scene thumbnails (S01B) and Open canvas widget
thumbnails, with their routes.

Both render through the preview-safe (`record=False`) path the editor
channel uses: never the draft, Live output, the panel sender, or the
panel's failure record. Saved-scene thumbnails render at the panel's native
resolution and are downscaled by CSS transform inside that same render (see
`compose_scene_thumbnail_html`), so production widget and CSS fidelity
carries over. Only one thumbnail render runs at a time, process-wide, and
it waits (bounded) for a Live render holding `render_lock` to finish first.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Awaitable, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response

from studio import web
from studio.editor_preview import EDITOR_ERROR_MAX_CHARS, yield_to_live
from studio.ops import quick_widget_defaults
from studio.preview_fixtures import PreviewUnavailable, UnsupportedPreview, build_preview
from studio.render import frame_mime
from studio.scene import Canvas, Region, Scene, Split
from studio.sources import RenderContext
from studio.store import NUM_SLOTS
from studio.templates import compose_scene_thumbnail_html
from studio.widget_specs import WIDGET_SPECS

logger = logging.getLogger(__name__)

THUMBNAIL_RENDER_WIDTH = 1280
THUMBNAIL_RENDER_HEIGHT = 480
THUMBNAIL_WIDTH = 320
THUMBNAIL_HEIGHT = 120
THUMBNAIL_ERROR_MAX_CHARS = 200

# Safe, non-identifying reasons a loopback client may see for an unavailable
# thumbnail. The real exception (a file path, a library message, a plugin's
# own text) is logged server-side only and never crosses this boundary.
THUMBNAIL_REASON_UNAVAILABLE = "thumbnail renderer unavailable"
THUMBNAIL_REASON_WIDGET_FAILED = "a widget in this scene failed to render"
THUMBNAIL_REASON_RENDER_FAILED = "thumbnail render failed"

NO_STORE = {"Cache-Control": "no-store"}


def _unavailable(revision: str, error: str) -> dict:
    return {
        "revision": revision, "state": "unavailable", "frame": None,
        "mime": None, "captured_at_epoch": None, "error": error,
    }


class SceneThumbnails:
    """`cache[slot]` holds the most recent render result for that slot:
    `{"revision", "state" ("available"|"unavailable"), "frame", "mime",
    "captured_at_epoch", "error"}`. It is process-local and never written to
    `slots.json`. `generation` is a per-process nonce mixed into every
    revision, so a thumbnail cached by a previous run is never served as
    current after a restart, even if the saved content is byte-identical."""

    def __init__(
        self,
        *,
        store,
        registry,
        frame_hook: Callable[[str, int, int], bytes] | None,
        render_lock: asyncio.Lock,
        on_rendered: Callable[[], Awaitable[None]],
    ):
        self.store = store
        self.registry = registry
        self.frame_hook = frame_hook
        self.render_lock = render_lock
        # Called after a new thumbnail is cached, to broadcast sceneSlots.
        self.on_rendered = on_rendered
        self.generation = uuid.uuid4().hex[:12]
        self.cache: dict[int, dict] = {}
        self.inflight: dict[int, asyncio.Future] = {}
        self.lock = asyncio.Lock()

    def revision(self, slot: int) -> str | None:
        content = self.store.slot_revision(slot)
        if content is None:
            return None
        return f"{self.generation}:{content}"

    def metadata(self, slot: int) -> dict:
        """The `sceneSlots.thumbnails[slot - 1]` entry: metadata only, never
        image bytes, so it is safe on the 1-second tick and every broadcast."""
        revision = self.revision(slot)
        if revision is None:
            return {"slot": slot, "state": "empty", "revision": None, "captured_at_epoch": None}
        cached = self.cache.get(slot)
        if cached is not None and cached["revision"] == revision:
            return {
                "slot": slot,
                "state": cached["state"],
                "revision": revision,
                "captured_at_epoch": cached["captured_at_epoch"],
            }
        return {"slot": slot, "state": "pending", "revision": revision, "captured_at_epoch": None}

    def slots_payload(self) -> dict:
        """`store.scene_slots_payload()` plus the thumbnail metadata every ws
        payload and the thumbnail route broadcast carries."""
        payload = self.store.scene_slots_payload()
        payload["thumbnails"] = [self.metadata(slot) for slot in range(1, NUM_SLOTS + 1)]
        return payload

    async def render(self, scene, revision: str) -> dict:
        """Draw the saved scene of a slot for the thumbnail rail from a
        copied, read-only source snapshot: no polling happens during the
        render. The returned `error` is always one of the THUMBNAIL_REASON
        values, never the raw exception text."""
        if self.frame_hook is None:
            return _unavailable(revision, THUMBNAIL_REASON_UNAVAILABLE)
        await yield_to_live(self.render_lock)
        async with self.lock:
            try:
                context = RenderContext(now=self.registry.clock(), sources=self.registry.render_snapshots(), timers={})
                markup = compose_scene_thumbnail_html(
                    scene, context,
                    THUMBNAIL_RENDER_WIDTH, THUMBNAIL_RENDER_HEIGHT,
                    THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT,
                )
                if 'data-render-error="1"' in markup:
                    # A widget inside this saved scene raised while composing
                    # (U20's placeholder boundary caught it, as a panel render
                    # would). A screenshot of that placeholder is not the real
                    # composition, so this is `unavailable`, never an invented
                    # "available" image.
                    logger.error(
                        "thumbnail render failed (a widget raised while composing); Live is unaffected"
                    )
                    return _unavailable(revision, THUMBNAIL_REASON_WIDGET_FAILED)
                frame = await asyncio.to_thread(
                    self.frame_hook, markup, THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT
                )
                if not frame:
                    raise RuntimeError("thumbnail renderer returned no image")
                return {
                    "revision": revision, "state": "available", "frame": frame,
                    "mime": frame_mime(frame), "captured_at_epoch": time.time(), "error": None,
                }
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error(
                    "thumbnail render failed (%s); Live is unaffected",
                    (str(exc) or type(exc).__name__)[:THUMBNAIL_ERROR_MAX_CHARS],
                )
                return _unavailable(revision, THUMBNAIL_REASON_RENDER_FAILED)

    async def get_or_render(self, slot: int) -> dict:
        """The slot's cached thumbnail for its current revision, rendering it
        first if nothing is cached yet. Concurrent requests for the same slot
        coalesce onto one in-flight render."""
        revision = self.revision(slot)
        if revision is None:
            return {"state": "empty"}
        cached = self.cache.get(slot)
        if cached is not None and cached["revision"] == revision:
            return cached
        future = self.inflight.get(slot)
        if future is None or future.done():
            scene = self.store.slots_scene(slot)
            future = asyncio.ensure_future(self.render(scene, revision))
            self.inflight[slot] = future
        result = await future
        if self.inflight.get(slot) is future:
            del self.inflight[slot]
        if result["revision"] != revision:
            # A newer Save superseded this render while it was in flight;
            # start over for the current revision instead of serving or
            # caching the old result.
            return await self.get_or_render(slot)
        self.cache[slot] = result
        await self.on_rendered()
        return result


class WidgetThumbnails:
    """Open canvas shelf and Weather template thumbnails: real renders of a
    widget's default region, cached by kind, weather template and quick
    preset. Process-local and never written to disk or sent to the panel."""

    def __init__(self, *, registry, frame_hook: Callable[[str, int, int], bytes] | None):
        self.registry = registry
        self.frame_hook = frame_hook
        self.cache: dict[tuple[str, str | None, bool], bytes] = {}
        self.lock = asyncio.Lock()

    def _render_inputs(self, kind: str, template: str | None, quick: bool):
        if kind == "clock" and template:
            # A clock style card: the same endpoint, `template` carries the style.
            region = Region("clock", settings={"style": template})
            context = RenderContext(now=self.registry.clock(), sources={}, timers={})
        elif kind == "weather":
            region = Region("weather", settings={"template": template})
            context = build_preview(region, "day", 100, canvas=Canvas(), split=Split()).context
        elif kind == "system_health" and quick:
            region = Region(kind)
            context = build_preview(region, "normal", 100, canvas=Canvas(), split=Split()).context
        else:
            region = Region(kind, **(quick_widget_defaults(kind) if quick else {}))
            context = RenderContext(now=self.registry.clock(), sources={}, timers={})
        return region, context

    async def get(self, kind: str, template: str | None, quick: bool) -> bytes:
        """Raises HTTPException for an unknown kind or template, or a failed
        render."""
        if kind not in WIDGET_SPECS:
            raise HTTPException(status_code=404, detail="unknown widget kind")
        if self.frame_hook is None:
            raise HTTPException(status_code=503, detail="thumbnail renderer unavailable")
        if kind == "weather":
            template = template or (quick_widget_defaults(kind)["settings"]["template"] if quick else "Default")
            choices = next(
                field.choices for field in WIDGET_SPECS["weather"].settings
                if field.key == "template"
            )
            if template not in choices:
                raise HTTPException(status_code=400, detail="unknown weather template")
        elif kind == "clock" and template:
            choices = next(
                field.choices for field in WIDGET_SPECS["clock"].settings
                if field.key == "style"
            )
            if template not in choices:
                raise HTTPException(status_code=400, detail="unknown clock style")
        else:
            template = None
        key = (kind, template, quick)
        cached = self.cache.get(key)
        if cached is not None:
            return cached
        async with self.lock:
            cached = self.cache.get(key)
            if cached is not None:
                return cached
            try:
                region, context = self._render_inputs(kind, template, quick)
                scene = Scene(canvas=Canvas(), split=Split(), regions=(region, None), layout="full")
                markup = compose_scene_thumbnail_html(scene, context, 1280, 480, 320, 120)
                frame = await asyncio.to_thread(self.frame_hook, markup, 320, 120)
                if not frame:
                    raise RuntimeError("thumbnail renderer returned no image")
            except (UnsupportedPreview, PreviewUnavailable) as exc:
                raise HTTPException(status_code=422, detail=str(exc))
            except Exception as exc:
                logger.error(
                    "normal widget thumbnail failed (%s); Live is unaffected",
                    (str(exc) or type(exc).__name__)[:EDITOR_ERROR_MAX_CHARS],
                )
                raise HTTPException(status_code=503, detail="thumbnail render failed")
            self.cache[key] = frame
            return frame


def add_routes(app: FastAPI, scenes: SceneThumbnails, widgets: WidgetThumbnails) -> None:
    @app.get("/scene-thumbnails/{slot}")
    async def get_scene_thumbnail(slot: int, request: Request, revision: str | None = None):
        """A cached PNG of `slot`'s saved composition, at the panel aspect
        ratio, downscaled to 320x120. Never the draft, Live output, or proof
        of panel delivery. Loopback only; the browser fetches on first view
        or a revision/state change, never on every tick."""
        web.require_loopback(request)
        if not 1 <= slot <= NUM_SLOTS:
            raise HTTPException(
                status_code=400, detail=f"scene slot must be 1-{NUM_SLOTS}", headers=NO_STORE
            )
        if not revision:
            raise HTTPException(
                status_code=400, detail="revision query parameter is required", headers=NO_STORE
            )
        current = scenes.revision(slot)
        if current is None:
            return Response(status_code=204, headers=NO_STORE)
        if revision != current:
            raise HTTPException(
                status_code=409, detail="revision is stale; refetch sceneSlots", headers=NO_STORE
            )
        result = await scenes.get_or_render(slot)
        if result.get("revision") != revision:
            # A Save landed between the entry check and the render finishing.
            # Never ship bytes under a revision the caller did not request.
            raise HTTPException(
                status_code=409, detail="revision is stale; refetch sceneSlots", headers=NO_STORE
            )
        if result["state"] != "available":
            raise HTTPException(
                status_code=503,
                detail=result.get("error") or THUMBNAIL_REASON_RENDER_FAILED,
                headers=NO_STORE,
            )
        return Response(content=result["frame"], media_type=result["mime"], headers=NO_STORE)

    @app.get("/normal-widget-thumbnails/{kind}")
    async def normal_widget_thumbnail(kind: str, request: Request, template: str | None = None, quick: bool = False):
        """A real render of one widget's default region for the Open canvas
        shelf and Weather template buttons. Never the draft, Live or the
        panel; loopback only; no source poll and no scene mutation."""
        web.require_loopback(request)
        frame = await widgets.get(kind, template, quick)
        return Response(content=frame, media_type=frame_mime(frame), headers=NO_STORE)

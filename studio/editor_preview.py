"""The editor preview channel (S01-preview): the selected draft, drawn for
browsers only.

It never reaches the panel sender, the live loop, video, or the panel's
render-failure record (`record=False`). Live has priority: while a Live
render holds `render_lock`, a preview waits (bounded) so the single renderer
serves Live first.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import time
from typing import Callable

from studio import web
from studio.render import frame_mime
from studio.sources import RenderContext
from studio.templates import compose_canvas_html
from studio.timers import timer_config

logger = logging.getLogger(__name__)

# The renderer has one worker, so an editor draw yields to Live: it waits up
# to EDITOR_DEFER_SECONDS for a render holding the lock to finish, then goes
# anyway so a busy Live loop cannot starve the editor forever. A finished
# preview is reused for a new connection for EDITOR_CACHE_SECONDS, a failed
# one for only EDITOR_FAILURE_RETRY_SECONDS (so a broken renderer is not
# retried on every connect); a connection waits at most
# EDITOR_CONNECT_WAIT_SECONDS for the first preview, then gets its Live
# payload with a "still drawing" editor state and the editor broadcast fills
# it in.
EDITOR_DEFER_SECONDS = 0.5
EDITOR_POLL_SECONDS = 0.01
EDITOR_CACHE_SECONDS = 5.0
EDITOR_FAILURE_RETRY_SECONDS = 2.0
EDITOR_CONNECT_WAIT_SECONDS = 2.0
EDITOR_PENDING_MESSAGE = "editor preview is still drawing"
EDITOR_ERROR_MAX_CHARS = 200

# Region indexes each layout shows.
LAYOUT_REGIONS = {"empty": (), "full": (0,), "split": (0, 1)}


async def yield_to_live(render_lock: asyncio.Lock) -> None:
    """Wait (bounded) while a Live render holds `render_lock`, so the single
    renderer serves Live first. Shared by every browser-only render."""
    waited = 0.0
    while render_lock.locked() and waited < EDITOR_DEFER_SECONDS:
        await asyncio.sleep(EDITOR_POLL_SECONDS)
        waited += EDITOR_POLL_SECONDS


def editor_fields(result: dict) -> dict:
    """The websocket keys that carry one editor preview result."""
    return {
        "editor_preview_b64": result["b64"],
        "editor_preview_mime": result["mime"],
        "editor_preview_error": result["error"],
        "editor_preview_revision": result.get("revision"),
        "editor_preview_pending": result.get("pending", False),
    }


class EditorPreview:
    """At most one editor render is ever pending: `seq` counts requests, a
    draft superseded while drawing is dropped unpublished, and the worker
    draws the latest."""

    def __init__(
        self,
        *,
        store,
        registry,
        frame_hook: Callable[[str, int, int], bytes] | None,
        render_lock: asyncio.Lock,
        clients: list,
        timer_views: Callable[[int], dict],
    ):
        self.store = store
        self.registry = registry
        self.frame_hook = frame_hook
        self.render_lock = render_lock
        self.clients = clients
        self.timer_views = timer_views
        self.seq = 0
        self.result: dict | None = None
        self.task: asyncio.Task | None = None
        self.waiters: list[asyncio.Future] = []
        # Sockets still waiting for their initial payload: a broadcast must
        # never reach them before it.
        self.initializing: set = set()
        self._logged_error: str | None = None

    @property
    def enabled(self) -> bool:
        # None disables the editor channel: no editor keys are sent.
        return self.frame_hook is not None

    def ready_clients(self) -> list:
        return [client for client in self.clients if client not in self.initializing]

    async def render(self, scene, previous_markup: str | None) -> dict | None:
        """Draw the selected draft for browsers. A failure is returned, not
        raised, with no image: the client must not present the previous
        draft as current. A refresh with identical markup keeps the existing
        frame."""
        store = self.store
        try:
            # A selected draft may show a saved timer's state when its
            # config matches. New or changed timers keep their idle preview.
            slot = store.selected_slot
            saved = store.slots_scene(slot)
            views = {
                index: view
                for index, view in self.timer_views(slot).items()
                if index in LAYOUT_REGIONS[scene.layout]
                and (region := scene.regions[index]) is not None
                and region.widget == "timer"
                and timer_config(region.settings) == timer_config(saved.regions[index].settings)
            }
            context = RenderContext(now=self.registry.clock(), sources=self.registry.render_snapshots(), timers=views)
            markup = compose_canvas_html(scene, context, "", record=False)
            if markup == previous_markup:
                return None
            frame = await asyncio.to_thread(
                self.frame_hook, markup, scene.canvas.width, scene.canvas.height
            )
            if not frame:
                raise RuntimeError("editor preview renderer returned no image")
            self._logged_error = None
            return {
                "scene": scene,
                "markup": markup,
                "b64": base64.b64encode(frame).decode(),
                "mime": frame_mime(frame),
                "error": None,
            }
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            message = (str(exc) or type(exc).__name__)[:EDITOR_ERROR_MAX_CHARS]
            if message != self._logged_error:
                logger.error("editor preview failed (%s); Live is unaffected", message)
                self._logged_error = message
            return {"scene": scene, "b64": None, "mime": None, "error": message}

    async def _worker(self, *, refresh: bool) -> None:
        store = self.store
        result = None
        try:
            while True:
                waited = 0.0
                while self.render_lock.locked() and waited < EDITOR_DEFER_SECONDS:
                    await asyncio.sleep(EDITOR_POLL_SECONDS)
                    waited += EDITOR_POLL_SECONDS
                target = self.seq
                revision = store.revision
                previous_markup = (
                    self.result.get("markup")
                    if refresh and not self.waiters and self.is_current()
                    else None
                )
                result = await self.render(store.scene, previous_markup)
                if result is None:
                    return
                if target != self.seq:
                    continue
                result["seq"] = target
                result["revision"] = revision
                result["at"] = time.monotonic()
                self.result = result
                for waiter in self.waiters:
                    if not waiter.done():
                        waiter.set_result(result)
                self.waiters.clear()
                await web.broadcast_safe(editor_fields(result), self.ready_clients(), self.clients)
                if target == self.seq:
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("editor preview worker failed")
            failure = {
                "scene": None, "b64": None, "mime": None,
                "error": "editor preview failed", "revision": store.revision,
            }
            for waiter in self.waiters:
                if not waiter.done():
                    waiter.set_result(failure)
            self.waiters.clear()
            # No connected browser keeps a stale draft image as current.
            try:
                await web.broadcast_safe(editor_fields(failure), self.ready_clients(), self.clients)
            except Exception:
                logger.exception("editor failure broadcast failed")

    def request(self, *, refresh: bool = False) -> None:
        """Ask for a fresh preview of the selected draft. Cheap and
        non-blocking; any number of calls collapse into one pending render."""
        if not self.enabled:
            return
        if refresh:
            # A tick never supersedes a pending edit or queues behind a slow
            # render. Finished clients can receive editor-only frames.
            if not self.ready_clients():
                return
        else:
            self.seq += 1
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._worker(refresh=refresh))

    def is_current(self) -> bool:
        result = self.result
        return (
            result is not None
            and result["seq"] == self.seq
            and result["revision"] == self.store.revision
            and result["scene"] == self.store.scene
        )

    async def current(self) -> dict:
        """The preview of the draft as it is now: a recent result (a failure
        is remembered only briefly), else a render awaited for a small bound.
        Past the bound the caller gets a marked "still drawing" state and the
        editor broadcast fills it in."""
        if self.is_current():
            age = time.monotonic() - self.result["at"]
            limit = EDITOR_CACHE_SECONDS if self.result["error"] is None else EDITOR_FAILURE_RETRY_SECONDS
            if age < limit:
                return self.result
        waiter = asyncio.get_running_loop().create_future()
        self.waiters.append(waiter)
        # A render already in flight resolves this waiter; asking again would
        # only queue a redundant redraw behind a slow or hung one.
        if self.task is None or self.task.done():
            self.request()
        try:
            return await asyncio.wait_for(waiter, EDITOR_CONNECT_WAIT_SECONDS)
        except TimeoutError:
            return {
                "scene": None, "b64": None, "mime": None, "error": EDITOR_PENDING_MESSAGE,
                "pending": True, "revision": self.store.revision,
            }
        finally:
            if waiter in self.waiters:
                self.waiters.remove(waiter)

    async def shutdown(self, grace_seconds: float) -> None:
        if self.task is None:
            return
        self.task.cancel()
        try:
            await asyncio.wait_for(self.task, grace_seconds)
        except asyncio.CancelledError:
            pass
        except TimeoutError:
            logger.warning("editor preview did not stop within %.1fs", grace_seconds)

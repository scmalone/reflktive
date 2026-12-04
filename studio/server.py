from __future__ import annotations
import asyncio
import base64
import hashlib
import html
import json
import logging
import math
import re
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from contextlib import asynccontextmanager
from collections import deque
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlsplit
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Request, UploadFile, File
from fastapi.responses import HTMLResponse, FileResponse, Response
from studio.local_access import LocalHostMiddleware
from studio.store import NUM_SLOTS, SceneStore
from studio.ops import InvalidOpError, quick_widget_defaults
from studio.normal_editor import NormalConflict, NormalEditor
from studio.preview_fixtures import (
    KIND_STATES,
    PreviewUnavailable,
    UnsupportedPreview,
    build_preview,
)
from studio.display import DisplayController, TIER_ACTIVE_SLOT, TIER_AGENT_WAITING, load_rules, load_settings, save_settings
from studio.scene import Canvas, Region, Scene, Split
from studio.spec_payload import widget_specs_payload
from studio.events import InvalidEventError, event_from_dict
from studio.sources import BUILTIN_SOURCES, RenderContext, SourceRegistry, run_sources
from studio.sources.model import snapshot_to_dict
from studio.sources.public_settings import (
    InvalidPublicSettings,
    public_settings_summary,
    save_public_section,
    validate_public_section,
)
from studio.timers import ACTIONS as TIMER_ACTIONS, TimerStore, summary as timer_summary, timer_config
from studio.templates import (
    _FALLBACK_STATES,
    compose_scene_html,
    compose_canvas_html,
    compose_preview_region_html,
    compose_scene_thumbnail_html,
    render_failed,
)
from studio.render import LiveFrameTooLarge, RenderFailedError, render_live_frame
from studio.runtime import data_dir, panel_driver
from studio import service_alert
from studio.widget_specs import WIDGET_SPECS, bound_source_id
from studio.widgets.state import source_view
from studio.frame_sender import FrameSenderClosedError, FrameSenderResolutionMismatchError
from studio.media import MediaStaging, MediaStagingError
from studio.video import (
    MAX_VIDEO_FPS,
    VideoError,
    VideoFrameStream,
    decoder_readiness,
    pacing_delay,
    read_first_frame,
)
from studio.widgets import has_animated_widget

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}

logger = logging.getLogger(__name__)

STUDIO_DIR = Path(__file__).parent
SAMPLE_PHOTOS_DIR = STUDIO_DIR / "sample-photos"

# Live widgets redraw on this cadence. One second is the clock's own
# resolution; anything finer would re-encode and re-send identical frames.
SCENE_TICK_SECONDS = 1.0
LIVE_TARGET_FPS = 15
LIVE_FALLBACK_SECONDS = 10.0

# How long shutdown waits for the tick to stop. A render already handed to the
# single render worker cannot be interrupted, so this is a bound on how long a
# wedged renderer may hold the app open, not a promise the tick stops sooner.
SHUTDOWN_GRACE_SECONDS = 2.0

# A panel helper is expected to acknowledge a frame quickly. If it stops
# responding, terminate it so the next frame can recover through a fresh
# helper instead of dropping every later frame forever.
PANEL_SEND_TIMEOUT_SECONDS = 2.0
PANEL_SEND_ABORT_GRACE_SECONDS = 0.5
PANEL_RETRY_MAX_SECONDS = 30.0

# Editor preview scheduling (S01-preview). The renderer has one worker, so an
# editor draw yields to Live: it waits up to EDITOR_DEFER_SECONDS for a render
# holding the lock to finish, then goes anyway so a busy Live loop cannot
# starve the editor forever. A finished preview is reused for a new connection
# for EDITOR_CACHE_SECONDS, a failed one for only EDITOR_FAILURE_RETRY_SECONDS
# (so a broken renderer is not retried on every connect); a connection waits
# at most EDITOR_CONNECT_WAIT_SECONDS for the first preview, then gets its
# Live payload with a "still drawing" editor state and the editor broadcast
# fills it in.
EDITOR_DEFER_SECONDS = 0.5
EDITOR_POLL_SECONDS = 0.01
EDITOR_CACHE_SECONDS = 5.0
EDITOR_FAILURE_RETRY_SECONDS = 2.0
EDITOR_CONNECT_WAIT_SECONDS = 2.0
EDITOR_PENDING_MESSAGE = "editor preview is still drawing"
EDITOR_ERROR_MAX_CHARS = 200

# Saved-scene thumbnails (S01B). Rendered at the panel's native resolution
# through the same preview-safe (`record=False`) path as the editor channel,
# then downscaled by CSS transform inside that same render (see
# `compose_scene_thumbnail_html`) so production widget/CSS fidelity carries
# over, never a relayout at thumbnail size. Only one thumbnail render runs at
# a time, process-wide, and it waits (bounded, like the editor channel) for a
# Live render holding `render_lock` to finish first.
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

# Synthetic widget-state previews (S10). A preview is an explicit, stateless
# request for one allowlisted state of the selected draft's widget. It shares
# the editor channel's preview-safe composition (`record=False`) and the same
# bounded wait for a Live render, and only one preview render runs at a time
# process-wide. At most PREVIEW_MAX_INFLIGHT distinct previews may be in
# flight; beyond that a request is dropped rather than queued behind Live.
PREVIEW_MAX_BODY_BYTES = 4096
PREVIEW_MAX_INFLIGHT = 2
PREVIEW_STATE_MAX_CHARS = 64
# Minimum spacing between preview render starts, process-wide. This is a
# rate cap as well as the concurrency cap above: without it a client can
# fire a new preview as soon as the previous one finishes and keep the
# single renderer busy alongside Live indefinitely. The first request is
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

# POST /events body cap: the largest valid batch is 100 events of at most
# 16 KB payload each, so 4 MiB leaves room for envelopes and whitespace.
EVENTS_MAX_BODY_BYTES = 4 * 1024 * 1024


def frame_mime(frame: Optional[bytes]) -> str:
    """Scene frames are PNG on the TRCC driver and JPEG on the native one."""
    return "image/jpeg" if frame is not None and frame[:2] == b"\xff\xd8" else "image/png"


def _next_panel_retry_delay(current: float, initial: float) -> float:
    return min(PANEL_RETRY_MAX_SECONDS, max(initial, current * 2))


def _noop_render() -> bytes:
    return b""


class _NoopSender:
    def send(self, png_bytes: bytes) -> None:
        pass


def _safe_path(base: Path, path: str) -> Optional[Path]:
    """Resolve `path` against `base` and return it only if it stays inside `base`."""
    candidate = (base / path).resolve()
    base_resolved = base.resolve()
    if not candidate.is_relative_to(base_resolved):
        return None
    return candidate


def _toast_hex(value: object) -> Optional[str]:
    """A toast color reaches inline CSS, so exactly six hex digits or None."""
    if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{6}", value):
        return value.lower()
    return None


async def broadcast_safe(payload: dict, targets: list, all_clients: list, *, timeout: float | None = None) -> None:
    """Send `payload` to every client in `targets`. A client whose send fails
    is dropped from `all_clients` (if present) instead of letting the
    exception propagate and kill an unrelated connection's loop."""
    dead = []
    for client in targets:
        try:
            if timeout is None:
                await client.send_json(payload)
            else:
                await asyncio.wait_for(client.send_json(payload), timeout)
        except Exception:
            dead.append(client)
    for client in dead:
        if client in all_clients:
            all_clients.remove(client)


def _browser_origin_allowed(headers: Mapping[str, str]) -> bool:
    """Browser requests must originate from this exact loopback HTTP origin.

    Local non-browser clients may omit Origin. This supplements, rather than
    replaces, the endpoint's existing peer-address checks.
    """
    origin = headers.get("origin")
    if origin is None:
        return True
    try:
        parsed = urlsplit(origin)
        host = headers.get("host", "")
        target = urlsplit("//" + host)
        # Access ports explicitly so malformed/out-of-range values are rejected.
        parsed.port
        target.port
        return (
            origin == f"http://{host}"
            and parsed.scheme == "http"
            and parsed.netloc == host
            and target.hostname in {"127.0.0.1", "localhost", "::1"}
            and parsed.username is None
            and parsed.password is None
            and not parsed.path
            and not parsed.query
            and not parsed.fragment
        )
    except ValueError:
        return False


def create_app(
    store: SceneStore,
    *,
    render_hook: Optional[Callable[[], bytes]] = None,
    live_frame_hook: Optional[Callable[[str, int, int], bytes]] = None,
    editor_frame_hook: Optional[Callable[[str, int, int], bytes]] = None,
    live_target_fps: int = LIVE_TARGET_FPS,
    frame_sender: Optional[object] = None,
    video_stream_factory: Callable[..., object] = VideoFrameStream,
    media_staging: Optional[MediaStaging] = None,
    scene_tick_seconds: float = SCENE_TICK_SECONDS,
    shutdown_grace_seconds: float = SHUTDOWN_GRACE_SECONDS,
    panel_send_timeout_seconds: float = PANEL_SEND_TIMEOUT_SECONDS,
    panel_send_abort_grace_seconds: float = PANEL_SEND_ABORT_GRACE_SECONDS,
    panel_retry_initial_seconds: float = 1.0,
    panel_connected_at_start: bool = True,
    source_registry: SourceRegistry | None = None,
    sources: Sequence | None = None,
    source_sleep: Callable = asyncio.sleep,
    event_recorder: Callable | None = None,
    rules_path: Path | None = None,
    settings_path: Path | None = None,
    timers_path: Path | None = None,
) -> FastAPI:
    if not 1 <= live_target_fps <= MAX_VIDEO_FPS:
        raise ValueError(f"live_target_fps must be between 1 and {MAX_VIDEO_FPS}")
    render_hook = render_hook or _noop_render
    injected_live_hook = live_frame_hook is not None
    live_frame_hook = live_frame_hook or render_live_frame
    panel_enabled = frame_sender is not None
    # The supported native helper preserves JPEG bytes for live frames.
    live_transport_enabled = panel_enabled and panel_driver() == "native"
    frame_sender = frame_sender or _NoopSender()
    staging = media_staging or MediaStaging()
    registry = source_registry if source_registry is not None else SourceRegistry()
    if event_recorder is not None:
        registry.subscribe(event_recorder)
    source_specs = BUILTIN_SOURCES if sources is None else sources
    # The displayed scene: rules and settings are read once here at startup,
    # and with no rules the controller degrades to exactly `store.scene`.
    rules, rule_warnings = load_rules(rules_path)
    settings = load_settings(settings_path)
    display = DisplayController(
        store, rules, registry.clock, snapshots=registry.snapshots, settings=settings
    )
    # The controller keeps its own bounded agent-event log (U13): the
    # registry's snapshots hold only each source's latest state.
    registry.subscribe(display.on_event)
    # Timer widgets' countdown state (U23): runtime state beside the scene,
    # never part of it. None keeps it in memory only (tests).
    timers = TimerStore(timers_path, registry.clock)
    timers.load()
    # Open canvas normal transactions (sync, serialized by the event loop and
    # the narrow mutation lock below). History is process-local.
    normal_editor = NormalEditor(store)
    mutation_lock = asyncio.Lock()

    # `editor_frame_hook(markup, width, height) -> image bytes` draws the
    # selected draft for browsers only. It owns any asset base URL the markup
    # needs. None disables the editor channel: no editor keys are sent.
    editor_enabled = editor_frame_hook is not None

    clients: list[WebSocket] = []
    video_task: asyncio.Task | None = None
    video_stream: object | None = None
    video_probe_stream: object | None = None
    video_generation = 0
    tick_task: asyncio.Task | None = None
    live_task: asyncio.Task | None = None
    render_base_url: str | None = None
    live_active = False
    live_fallback = False
    live_started_at: float | None = None
    live_ack_times: deque[float] = deque()
    live_low_since: float | None = None
    live_measured_fps = 0.0
    # Serializes render-and-publish so a tick can never land a stale scene
    # between an edit's render and its broadcast, and so the single render
    # worker is never asked for two frames at once.
    render_lock = asyncio.Lock()
    # True while a panel send is in flight. See `deliver_frame`.
    sending = False
    connecting_sender = False
    latest_connect_frame: tuple[bytes, tuple[int, int, int]] | None = None
    retry_at = 0.0
    retry_delay = panel_retry_initial_seconds
    send_tasks: set[asyncio.Task] = set()
    locked_tasks: set[asyncio.Task] = set()
    device_status = {
        "state": ("connected" if panel_connected_at_start else "connecting") if panel_enabled else "preview-only",
        "message": (
            "Waiting for the first frame acknowledgment"
            if panel_enabled and not panel_connected_at_start else None
        ),
        "last_acknowledged_at_epoch": None,
        "code": "connecting" if panel_enabled and not panel_connected_at_start else None,
    }

    def _consume_detached_task(task: asyncio.Task) -> None:
        if task.cancelled():
            return
        try:
            task.result()
        except Exception as exc:
            logger.error("detached frame operation failed: %s", exc, exc_info=exc)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        nonlocal tick_task, live_task
        sources_task: asyncio.Task | None = None
        if scene_tick_seconds > 0:
            tick_task = asyncio.create_task(scene_tick())
        if live_transport_enabled:
            live_task = asyncio.create_task(live_loop())
        if source_specs:
            for source in source_specs:
                wake_event = asyncio.Event()
                app.state.source_wake_events[source.source_id] = wake_event
            sources_task = asyncio.create_task(
                run_sources(registry, source_specs, sleep=source_sleep, wake_events=app.state.source_wake_events)
            )
        try:
            yield
        finally:
            stop_sender = getattr(frame_sender, "shutdown", None)
            if callable(stop_sender):
                try:
                    await asyncio.to_thread(stop_sender)
                except Exception:
                    logger.exception("failed to stop panel sender during shutdown")
            if live_task is not None:
                live_task.cancel()
                try:
                    await asyncio.wait_for(live_task, shutdown_grace_seconds)
                except asyncio.CancelledError:
                    pass
                except TimeoutError:
                    logger.warning("live loop did not stop within %.1fs", shutdown_grace_seconds)
                live_task = None
            if sources_task is not None:
                sources_task.cancel()
                try:
                    # Same bound as the tick: a source blocked in a thread
                    # cannot be interrupted, so this caps how long it may
                    # hold shutdown open rather than promising an instant
                    # stop.
                    await asyncio.wait_for(sources_task, shutdown_grace_seconds)
                except asyncio.CancelledError:
                    pass
                except TimeoutError:
                    logger.warning(
                        "source runner did not stop within %.1fs; abandoning it",
                        shutdown_grace_seconds,
                    )
            if tick_task is not None:
                tick_task.cancel()
                try:
                    # Bounded: cancelling the tick cannot interrupt a render
                    # already running on the render worker, so an unbounded
                    # wait here turns a wedged renderer into a hung shutdown.
                    await asyncio.wait_for(tick_task, shutdown_grace_seconds)
                except asyncio.CancelledError:
                    pass
                except TimeoutError:
                    logger.warning(
                        "scene tick did not stop within %.1fs; abandoning it",
                        shutdown_grace_seconds,
                    )
                tick_task = None
            if editor_task is not None:
                editor_task.cancel()
                try:
                    await asyncio.wait_for(editor_task, shutdown_grace_seconds)
                except asyncio.CancelledError:
                    pass
                except TimeoutError:
                    logger.warning("editor preview did not stop within %.1fs", shutdown_grace_seconds)
            if locked_tasks:
                _, pending = await asyncio.wait(
                    list(locked_tasks), timeout=shutdown_grace_seconds
                )
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)

    app = FastAPI(lifespan=lifespan)
    app.add_middleware(LocalHostMiddleware)
    app.state.media_staging = staging
    app.state.sources = registry
    app.state.display = display
    app.state.timers = timers
    app.state.normal_editor = normal_editor
    app.state.ws_clients = clients
    app.state.source_specs = {source.source_id: source for source in source_specs}
    app.state.source_wake_events = {}

    last_render_error: dict | None = None

    # Editor preview channel (S01-preview): the selected draft, drawn apart
    # from the sender, the live loop and the render accounting above.
    editor_seq = 0
    editor_result: dict | None = None
    editor_task: asyncio.Task | None = None
    editor_waiters: list[asyncio.Future] = []
    editor_initializing: set[WebSocket] = set()
    app.state.editor_initializing = editor_initializing
    editor_logged_error: str | None = None

    async def render_frame() -> bytes | None:
        """Draw one frame off the event loop.

        The single render worker cannot be interrupted once it has started.
        Lock ownership is held by `run_locked`, not by the caller awaiting
        this function, so a cancelled WebSocket handler cannot release the
        lock while the worker is still busy.

        A render page that failed to load (U20) returns None: callers skip
        the panel, which keeps the last frame it received, and the failure
        is reported as `display.last_render_error` until a render succeeds.
        """
        nonlocal last_render_error
        try:
            frame = await asyncio.to_thread(render_hook)
        except RenderFailedError as exc:
            if last_render_error is None or last_render_error["message"] != str(exc):
                logger.error("render failed (%s); keeping the panel's last frame", exc)
            last_render_error = {"message": str(exc), "at_epoch": time.time()}
            return None
        last_render_error = None
        return frame

    def live_status() -> dict:
        return {
            "active": live_active,
            "target_fps": live_target_fps,
            "measured_fps": round(live_measured_fps, 1),
        }

    def live_eligible() -> bool:
        if not live_transport_enabled or live_fallback or video_is_active():
            return False
        scene = display.displayed_scene()
        return (
            display.trace()["tier"] != TIER_AGENT_WAITING
            and has_animated_widget(scene)
            and (injected_live_hook or render_base_url is not None)
        )

    async def render_live(scene=None) -> bytes:
        if scene is None:
            scene = display.displayed_scene()
        markup = compose_canvas_html(scene, render_context(scene), overlay_html(scene))
        if render_base_url is not None:
            markup = markup.replace("<head>", f'<head><base href="{render_base_url}">', 1)
        return await asyncio.to_thread(
            live_frame_hook, markup, scene.canvas.width, scene.canvas.height
        )

    async def render_display_frame() -> bytes | None:
        """Use the current scene's transport for an explicit scene change."""
        if live_eligible():
            return await render_live()
        return await render_frame()

    async def render_current_frame(renderer) -> bytes | None:
        """Discard pixels captured across an accepted composition or output change."""
        stamp = store.revision, normal_editor.output_epoch
        frame = await renderer()
        return frame if stamp == (store.revision, normal_editor.output_epoch) else None

    async def run_locked(operation):
        """Run one frame operation in a task that owns `render_lock`.

        If the caller disappears, the shielded task continues until the
        render-and-publish unit releases the lock. The task is tracked so app
        shutdown can drain it within the same grace bound used by the tick.
        """
        async def critical_section():
            async with render_lock:
                return await operation()

        task = asyncio.create_task(critical_section())
        locked_tasks.add(task)
        task.add_done_callback(locked_tasks.discard)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            task.add_done_callback(_consume_detached_task)
            raise

    def _schedule_panel_retry() -> None:
        nonlocal retry_at, retry_delay
        retry_at = asyncio.get_running_loop().time() + retry_delay
        retry_delay = _next_panel_retry_delay(retry_delay, panel_retry_initial_seconds)

    async def _send_frame(frame: bytes) -> None:
        nonlocal sending, retry_at, retry_delay
        nonlocal connecting_sender, latest_connect_frame

        connector = getattr(frame_sender, "connect", None)
        try:
            if callable(connector):
                connecting_sender = True
                ready_check = getattr(frame_sender, "connection_ready", None)
                ready = ready_check if isinstance(ready_check, bool) else False
                if panel_enabled and not ready:
                    device_status.update(
                        state="connecting", message="Connecting to panel", code="connecting"
                    )
                    await broadcast_safe({"device": dict(device_status)}, list(clients), clients)
                # Connection negotiation has its own bounded 15s budget in
                # FrameSender. Keep it outside the shorter frame-ACK watchdog.
                await asyncio.to_thread(connector)
                pending = latest_connect_frame
                if pending is not None:
                    pending_frame, pending_stamp = pending
                    current_stamp = (store.revision, normal_editor.output_epoch, video_generation)
                    if pending_stamp != current_stamp:
                        # The scene, output owner, or video session changed
                        # while the handshake waited. Let its next normal
                        # publish provide fresh bytes instead of sending a
                        # stale scene or post-Stop video frame.
                        latest_connect_frame = None
                        connecting_sender = False
                        sending = False
                        return
                    frame = pending_frame
            latest_connect_frame = None
            connecting_sender = False
        except FrameSenderClosedError as exc:
            connecting_sender = False
            latest_connect_frame = None
            _schedule_panel_retry()
            message = (
                str(exc) if isinstance(exc, FrameSenderResolutionMismatchError)
                else "Panel connection failed; retrying in the background"
            )
            device_status.update(
                state="retrying", message=message,
                code=getattr(exc, "code", "connection_failed"),
            )
            sending = False
            logger.warning("panel connection failed; continuing to serve websocket clients")
            await broadcast_safe({"device": dict(device_status)}, list(clients), clients)
            return
        except Exception:
            connecting_sender = False
            latest_connect_frame = None
            _schedule_panel_retry()
            device_status.update(
                state="retrying", message="Panel connection failed; retrying in the background",
                code="connection_failed",
            )
            sending = False
            logger.exception("panel connection failed; continuing to serve websocket clients")
            await broadcast_safe({"device": dict(device_status)}, list(clients), clients)
            return

        send_connected = getattr(frame_sender, "send_connected", None)
        if not callable(send_connected):
            send_connected = frame_sender.send
        send_task = asyncio.create_task(asyncio.to_thread(send_connected, frame))

        def _release_sending(_task: asyncio.Task) -> None:
            # Keep the one-send gate held until the worker really exits,
            # even if its frame acknowledgment outlives the watchdog.
            nonlocal sending
            sending = False

        try:
            await asyncio.wait_for(
                asyncio.shield(send_task), panel_send_timeout_seconds
            )
            retry_at = 0.0
            retry_delay = panel_retry_initial_seconds
            if panel_enabled:
                device_status.update(
                    state="connected",
                    message=None,
                    code=None,
                    last_acknowledged_at_epoch=time.time(),
                )
                if live_active and not video_is_active() and frame[:2] == b"\xff\xd8":
                    live_ack_times.append(asyncio.get_running_loop().time())
        except FrameSenderClosedError as exc:
            _schedule_panel_retry()
            message = (
                str(exc)
                if isinstance(exc, FrameSenderResolutionMismatchError)
                else "Panel connection failed; retrying in the background"
            )
            device_status.update(state="retrying", message=message, code=getattr(exc, "code", "connection_failed"))
            logger.warning("frame sender closed; continuing to serve websocket clients")
            await broadcast_safe({"device": dict(device_status)}, list(clients), clients)
        except asyncio.TimeoutError:
            _schedule_panel_retry()
            device_status.update(
                state="retrying", message="Panel send timed out; retrying in the background",
                code="send_timeout",
            )
            logger.error(
                "panel send exceeded %.1fs; terminating the helper",
                panel_send_timeout_seconds,
            )
            try:
                frame_sender.close()
            except Exception:
                logger.exception("failed to terminate a wedged frame sender")
            try:
                await asyncio.wait_for(
                    asyncio.shield(send_task), panel_send_abort_grace_seconds
                )
            except asyncio.TimeoutError:
                logger.error(
                    "frame sender did not stop within %.1fs after termination",
                    panel_send_abort_grace_seconds,
                )
                # A sender worker can remain in an uninterruptible native
                # operation after close(); keep the gate held until its done
                # callback releases it, and consume its eventual result.
                # Consume its eventual result here so that outcome doesn't
                # surface as an "exception was never retrieved" warning.
                send_task.add_done_callback(_consume_detached_task)
            except FrameSenderClosedError:
                pass
            await broadcast_safe({"device": dict(device_status)}, list(clients), clients)
        except Exception:
            _schedule_panel_retry()
            device_status.update(
                state="retrying", message="Panel send failed; retrying in the background",
                code="send_failed",
            )
            logger.exception("panel send failed; continuing to serve websocket clients")
            await broadcast_safe({"device": dict(device_status)}, list(clients), clients)
        finally:
            # Hold the gate through both the send and failure bookkeeping.
            # A timed-out connect may still own the device lock.
            if send_task.done():
                sending = False
            else:
                send_task.add_done_callback(_release_sending)

    def deliver_frame(frame: bytes) -> None:
        """Hand one frame to the panel without waiting on it.

        `frame_sender.send` writes to a subprocess and blocks on its `OK`
        acknowledgment, so it runs in a thread and nobody awaits it. Once the
        tick made this call on a fixed cadence for the process lifetime, a slow
        helper stopped being a per-edit annoyance: awaiting it stalled the tick,
        and calling it inline stalled the whole event loop.

        One send is admitted at a time; a frame arriving while the panel is
        still busy is dropped rather than queued, so a wedged helper cannot
        stack a thread per second behind it. Dropping is the right failure mode
        for a display — the next tick carries a fresher frame, so the panel
        converges without working through a backlog of stale ones.
        """
        nonlocal sending, latest_connect_frame
        if sending:
            if connecting_sender:
                latest_connect_frame = (
                    frame, (store.revision, normal_editor.output_epoch, video_generation)
                )
            return
        if asyncio.get_running_loop().time() < retry_at:
            # Rendering and browser state continue during retry backoff.
            return
        sending = True
        latest_connect_frame = (
            frame, (store.revision, normal_editor.output_epoch, video_generation)
        )
        task = asyncio.create_task(_send_frame(frame))
        send_tasks.add(task)
        task.add_done_callback(send_tasks.discard)

    _LIVE_REGIONS = {"empty": (), "full": (0,), "split": (0, 1)}

    def timer_configs() -> dict:
        """Every key that holds a timer widget in a saved scene, across all
        four slots. A draft never creates, resets, or removes a live timer."""
        configs = {}
        for slot in range(1, NUM_SLOTS + 1):
            scene = store.slots_scene(slot)
            for index in _LIVE_REGIONS.get(scene.layout, ()):
                region = scene.regions[index]
                if region is not None and region.widget == "timer":
                    configs[f"{slot}:{index}"] = timer_config(region.settings)
        return configs

    def timer_views(slot: int) -> dict:
        """Region index -> view for the saved scene of `slot`."""
        scene = store.slots_scene(slot)
        views = {}
        for index in _LIVE_REGIONS.get(scene.layout, ()):
            region = scene.regions[index]
            if region is not None and region.widget == "timer":
                views[index] = timers.view(f"{slot}:{index}", timer_config(region.settings))
        return views

    def render_context(scene) -> RenderContext:
        """The context for the displayed `scene`: call right after
        `display.displayed_scene()`, so the trace names the layout shown."""
        timers.sync(timer_configs())
        # The saved slot on display (the underlying one during an interrupt).
        # The ladder only ever chooses saved scenes, so a slot is always set.
        slot = display.trace()["slot"] or store.selected_slot
        return RenderContext(
            now=registry.clock(), sources=registry.snapshots(), timers=timer_views(slot)
        )

    def timers_payload() -> dict:
        """The ws `timers` key: the selected slot's saved timer regions, which
        are the ones the Console's rail controls."""
        timers.sync(timer_configs())
        views = timer_views(store.selected_slot)
        return {str(index): timer_summary(view) for index, view in views.items()}

    def display_payload() -> dict:
        """The `display` key of ws payloads: the ladder's last recorded
        decision plus whether the owner's manual override is active (U9)
        and the live interrupt/toast state (U13). No filesystem paths, no
        rule contents."""
        trace = display.trace()
        return {
            "tier": trace["tier"],
            "slot": trace["slot"],
            "override": display.override_active,
            "interrupt": display.interrupt_state(),
            "toast": {"active": display.toast_active},
            "alerts": {
                "interrupt_enabled": display.settings["interrupt_enabled"],
                "toast_enabled": display.settings["toast_enabled"],
                "status_alert_enabled": display.settings["status_alert_enabled"],
                "status_toast_enabled": display.settings["status_toast_enabled"],
                "scores_goal_toast_enabled": display.settings["scores_goal_toast_enabled"],
                "scores_final_toast_enabled": display.settings["scores_final_toast_enabled"],
            },
            "last_render_error": dict(last_render_error) if last_render_error else None,
        }

    def video_state_payload() -> dict:
        if video_is_active():
            playing = staging.current
            return {
                "state": "playing",
                "filename": playing.filename if playing is not None else "",
                "fps": MAX_VIDEO_FPS,
            }
        return {"state": "stopped"}

    def normal_state_payload() -> dict:
        """The complete state a normal-workspace browser reconciles from.

        It carries the accepted composition revision and history availability
        alongside the same scene/display/timer/device facts the legacy
        payloads use. Thumbnail metadata is included, never image bytes."""
        return {
            "scene": store.scene.to_dict(),
            "dirty": store.dirty,
            "sceneSlots": scene_slots_payload(),
            "compositionRevision": store.revision,
            "history": normal_editor.history_payload(),
            "timers": timers_payload(),
            "display": display_payload(),
            "device": dict(device_status),
            "live": live_status(),
            "video": video_state_payload(),
        }

    async def render_committed(revision: int) -> None:
        """Render the accepted composition through the normal display path.

        The mutation boundary was already released. A render that finishes
        after a newer commit, or after video takes the stream, is discarded
        instead of publishing stale pixels or claiming to be current.
        """
        async def operation():
            if store.revision != revision or video_is_active():
                return
            frame = await render_current_frame(render_display_frame)
            if frame is not None and not video_is_active():
                await publish_frame(frame, frame_mime(frame))

        await run_locked(operation)

    def interrupt_notice_html() -> str:
        notice = display.interrupt_notice()
        if notice is None:
            return ""
        label = notice["session_name"] or notice["source"]
        meta = " · ".join(
            part for part in (notice["harness"], notice["model"]) if part
        )
        meta_html = (
            f'<div class="interrupt-meta">{html.escape(meta)}</div>' if meta else ""
        )
        return (
            '<div class="interrupt-notice">'
            '<div class="interrupt-title">Agent needs input</div>'
            f'<div class="interrupt-name">{html.escape(label)}</div>'
            f"{meta_html}</div>"
        )

    def service_status_snapshot():
        return registry.snapshots().get("service_status")

    def service_status_payload() -> object:
        snapshot = service_status_snapshot()
        return snapshot.data if snapshot is not None else None

    def status_alert_html() -> str:
        """U27: the right-half service status headline while a tracked
        service has a problem (owner 1A: an overlay, not a rule)."""
        if not display.settings["status_alert_enabled"]:
            return ""
        snapshot = service_status_snapshot()
        if snapshot is None:
            return ""
        return service_alert.overlay_html(snapshot.data, registry.clock(), snapshot.updated_at)

    def sports_toast_html(scene) -> str:
        """U28: the newest goal/final event still inside the toast window,
        in the team's color, unless a sports_scores region is on screen."""
        goal_on = display.settings["scores_goal_toast_enabled"]
        final_on = display.settings["scores_final_toast_enabled"]
        if not goal_on and not final_on:
            return ""
        snapshot = registry.snapshots().get("sports_scores")
        if snapshot is None or not isinstance(snapshot.data, dict):
            return ""
        events = snapshot.data.get("events")
        if not isinstance(events, list):
            return ""
        now = registry.clock()
        window = display.settings["toast_seconds"]
        newest = None
        for event in events:
            if not isinstance(event, dict):
                continue
            kind = event.get("kind")
            if kind not in ("goal", "final"):
                continue
            if (kind == "goal" and not goal_on) or (kind == "final" and not final_on):
                continue
            at = event.get("at")
            if isinstance(at, bool) or not isinstance(at, (int, float)):
                continue
            if not 0 <= now - at < window:
                continue
            if newest is None or at > newest.get("at", 0):
                newest = event
        if newest is None:
            return ""
        if any(getattr(region, "widget", None) == "sports_scores" for region in scene.regions):
            return ""
        text = newest.get("text")
        if not isinstance(text, str):
            return ""
        color = _toast_hex(newest.get("color"))
        style = f' style="--team:#{color}"' if color else ""
        logo = newest.get("logo")
        img = (f'<img class="sports-toast-logo" src="{html.escape(logo)}">'
               if isinstance(logo, str) and logo else "")
        return f'<div class="work-toast sports-toast"{style}>{img}{html.escape(text)}</div>'

    def work_toast_html(scene) -> str:
        # A timer notice (U23, decision 3A) is governed by the timer's own
        # `toast` setting, not the Alerts switch, and shares the strip.
        timer_notice = timers.notice(registry.clock(), display.settings["toast_seconds"])
        if timer_notice is not None:
            return f'<div class="work-toast">{html.escape(timer_notice)}</div>'
        # U27: a new major outage takes the strip over agent work, with its
        # own switch.
        if display.settings["status_toast_enabled"]:
            outage = service_alert.toast_text(
                service_status_payload(), registry.clock(), display.settings["toast_seconds"]
            )
            if outage is not None:
                return f'<div class="work-toast status-toast">{html.escape(outage)}</div>'
        # U28: goal and final toasts, suppressed while the widget is on screen.
        sports = sports_toast_html(scene)
        if sports:
            return sports
        toast = display.toast_notice()
        if not toast["active"]:
            return ""
        name = toast["session_name"]
        text = name if name else "an agent session"
        return (
            '<div class="work-toast">'
            f"{html.escape(text)} finished work</div>"
        )

    def overlay_html(scene) -> str:
        """Scene-level overlay markup inside `.canvas`: the U27 service
        status headline over the right half while a tracked service has a
        problem, the full-canvas interrupt notice (drawn after it, so on
        top) while the agent-waiting tier claims, plus the toast strip while
        a timer, outage, sports, or work-returned window is open. The
        displayed `scene` is passed in by the caller: `work_toast_html`
        needs its regions and calling `display.displayed_scene()` here again
        would record the ladder trace a second time."""
        markup = status_alert_html()
        if display.trace()["tier"] == TIER_AGENT_WAITING:
            markup += interrupt_notice_html()
        markup += work_toast_html(scene)
        return markup

    def editor_fields(result: dict) -> dict:
        return {
            "editor_preview_b64": result["b64"],
            "editor_preview_mime": result["mime"],
            "editor_preview_error": result["error"],
            "editor_preview_revision": result.get("revision"),
            "editor_preview_pending": result.get("pending", False),
        }

    async def render_editor_preview(scene, previous_markup: str | None) -> dict | None:
        """Draw the selected draft for browsers. Never the sender, the live
        loop or video; never `last_render_error` or the panel's failure
        record (`record=False`). A failure is returned, not raised, with no
        image: the client must not present the previous draft as current.
        A refresh with identical markup keeps the existing frame."""
        nonlocal editor_logged_error
        try:
            # A selected draft may show a saved timer's state when its
            # config matches. New or changed timers keep their idle preview.
            slot = store.selected_slot
            saved = store.slots_scene(slot)
            views = {
                index: view
                for index, view in timer_views(slot).items()
                if index in _LIVE_REGIONS[scene.layout]
                and (region := scene.regions[index]) is not None
                and region.widget == "timer"
                and timer_config(region.settings) == timer_config(saved.regions[index].settings)
            }
            context = RenderContext(now=registry.clock(), sources=registry.snapshots(), timers=views)
            markup = compose_canvas_html(scene, context, "", record=False)
            if markup == previous_markup:
                return None
            frame = await asyncio.to_thread(
                editor_frame_hook, markup, scene.canvas.width, scene.canvas.height
            )
            if not frame:
                raise RuntimeError("editor preview renderer returned no image")
            editor_logged_error = None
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
            if message != editor_logged_error:
                logger.error("editor preview failed (%s); Live is unaffected", message)
                editor_logged_error = message
            return {"scene": scene, "b64": None, "mime": None, "error": message}

    async def editor_worker(*, refresh: bool) -> None:
        """At most one editor request is ever pending: `editor_seq` counts
        requests, a draft superseded while drawing is dropped unpublished, and
        the loop draws the latest. Live has priority: while a render holds
        `render_lock` this waits (bounded), so the single renderer serves Live
        first."""
        nonlocal editor_result
        result = None
        try:
            while True:
                waited = 0.0
                while render_lock.locked() and waited < EDITOR_DEFER_SECONDS:
                    await asyncio.sleep(EDITOR_POLL_SECONDS)
                    waited += EDITOR_POLL_SECONDS
                target = editor_seq
                revision = store.revision
                previous_markup = (
                    editor_result.get("markup")
                    if refresh and not editor_waiters and editor_is_current()
                    else None
                )
                result = await render_editor_preview(store.scene, previous_markup)
                if result is None:
                    return
                if target != editor_seq:
                    continue
                result["seq"] = target
                result["revision"] = revision
                result["at"] = time.monotonic()
                editor_result = result
                for waiter in editor_waiters:
                    if not waiter.done():
                        waiter.set_result(result)
                editor_waiters.clear()
                await broadcast_safe(
                    editor_fields(result),
                    [client for client in clients if client not in editor_initializing],
                    clients,
                )
                if target == editor_seq:
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("editor preview worker failed")
            failure = {
                "scene": None, "b64": None, "mime": None,
                "error": "editor preview failed", "revision": store.revision,
            }
            for waiter in editor_waiters:
                if not waiter.done():
                    waiter.set_result(failure)
            editor_waiters.clear()
            # No connected browser keeps a stale draft image as current.
            try:
                await broadcast_safe(
                    editor_fields(failure),
                    [client for client in clients if client not in editor_initializing],
                    clients,
                )
            except Exception:
                logger.exception("editor failure broadcast failed")

    def request_editor_preview(*, refresh: bool = False) -> None:
        """Ask for a fresh preview of the selected draft. Cheap and
        non-blocking; any number of calls collapse into one pending render."""
        nonlocal editor_seq, editor_task
        if not editor_enabled:
            return
        if refresh:
            # A tick never supersedes a pending edit or queues behind a slow
            # render. Finished clients can receive editor-only frames.
            if not any(client not in editor_initializing for client in clients):
                return
        else:
            editor_seq += 1
        if editor_task is None or editor_task.done():
            editor_task = asyncio.create_task(editor_worker(refresh=refresh))

    def editor_is_current() -> bool:
        return (
            editor_result is not None
            and editor_result["seq"] == editor_seq
            and editor_result["revision"] == store.revision
            and editor_result["scene"] == store.scene
        )

    async def current_editor_result() -> dict:
        """The preview of the draft as it is now: a recent result (a failure
        is remembered only briefly), else a render awaited for a small bound.
        Past the bound the caller gets a marked "still drawing" state and the
        editor broadcast fills it in."""
        if editor_is_current():
            age = time.monotonic() - editor_result["at"]
            limit = EDITOR_CACHE_SECONDS if editor_result["error"] is None else EDITOR_FAILURE_RETRY_SECONDS
            if age < limit:
                return editor_result
        waiter = asyncio.get_running_loop().create_future()
        editor_waiters.append(waiter)
        # A render already in flight resolves this waiter; asking again would
        # only queue a redundant redraw behind a slow or hung one.
        if editor_task is None or editor_task.done():
            request_editor_preview()
        try:
            return await asyncio.wait_for(waiter, EDITOR_CONNECT_WAIT_SECONDS)
        except TimeoutError:
            return {
                "scene": None, "b64": None, "mime": None, "error": EDITOR_PENDING_MESSAGE,
                "pending": True, "revision": store.revision,
            }
        finally:
            if waiter in editor_waiters:
                editor_waiters.remove(waiter)

    # --- S01B: saved-scene thumbnails ---
    #
    # `_thumb_cache[slot]` holds the most recent render result for that slot:
    # `{"revision", "state" ("available"|"unavailable"), "frame", "mime",
    # "captured_at_epoch", "error"}`. It is process-local and never written to
    # `slots.json`. `thumbnail_generation` is a per-process nonce mixed into
    # every revision so a thumbnail cached from a previous process run is
    # never served as current after a restart, even if the saved content is
    # byte-identical.
    thumbnail_generation = uuid.uuid4().hex[:12]
    thumb_cache: dict[int, dict] = {}
    thumbnail_inflight: dict[int, asyncio.Future] = {}
    thumbnail_render_lock = asyncio.Lock()
    # Open canvas shelf/template thumbnails: real renders of the widget's
    # default region, cached by kind and weather template. Process-local and
    # never written to disk or sent to the panel.
    normal_thumb_cache: dict[tuple[str, str | None, bool], bytes] = {}
    normal_thumb_lock = asyncio.Lock()

    def slot_revision(slot: int) -> str | None:
        content = store.slot_revision(slot)
        if content is None:
            return None
        return f"{thumbnail_generation}:{content}"

    def thumbnail_metadata(slot: int) -> dict:
        """The `sceneSlots.thumbnails[slot - 1]` entry: metadata only, never
        image bytes, so it is safe on the 1-second tick and every broadcast."""
        revision = slot_revision(slot)
        if revision is None:
            return {"slot": slot, "state": "empty", "revision": None, "captured_at_epoch": None}
        cached = thumb_cache.get(slot)
        if cached is not None and cached["revision"] == revision:
            return {
                "slot": slot,
                "state": cached["state"],
                "revision": revision,
                "captured_at_epoch": cached["captured_at_epoch"],
            }
        return {"slot": slot, "state": "pending", "revision": revision, "captured_at_epoch": None}

    def scene_slots_payload() -> dict:
        """`store.scene_slots_payload()` plus the thumbnail metadata every ws
        payload and the thumbnail route broadcast carries."""
        payload = store.scene_slots_payload()
        payload["thumbnails"] = [thumbnail_metadata(slot) for slot in range(1, NUM_SLOTS + 1)]
        return payload

    async def render_thumbnail(scene, revision: str) -> dict:
        """Draw the saved scene of a slot for the thumbnail rail. Never the
        draft, Live, the sender, or the panel's failure record
        (`record=False`, same as the editor channel). A copied, read-only
        source snapshot: no polling happens during the render. The returned
        `error` is always one of `THUMBNAIL_SAFE_REASONS`, never the raw
        exception text: the real exception is logged server-side only, so a
        loopback client never sees a stray file path or library message."""
        if editor_frame_hook is None:
            return {
                "revision": revision, "state": "unavailable", "frame": None,
                "mime": None, "captured_at_epoch": None,
                "error": THUMBNAIL_REASON_UNAVAILABLE,
            }
        waited = 0.0
        while render_lock.locked() and waited < EDITOR_DEFER_SECONDS:
            await asyncio.sleep(EDITOR_POLL_SECONDS)
            waited += EDITOR_POLL_SECONDS
        async with thumbnail_render_lock:
            try:
                context = RenderContext(now=registry.clock(), sources=registry.snapshots(), timers={})
                markup = compose_scene_thumbnail_html(
                    scene, context,
                    THUMBNAIL_RENDER_WIDTH, THUMBNAIL_RENDER_HEIGHT,
                    THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT,
                )
                if 'data-render-error="1"' in markup:
                    # A widget inside this saved scene raised while composing
                    # (U20's own placeholder-drawing boundary caught it, the
                    # same as a panel render would). A screenshot of that
                    # placeholder is not the real composition, so this is
                    # `unavailable`, never an invented "available" image —
                    # contract point 3. `record=False` already kept this off
                    # the panel's own failure record; nothing to undo here.
                    logger.error(
                        "thumbnail render failed (a widget raised while composing); Live is unaffected"
                    )
                    return {
                        "revision": revision, "state": "unavailable", "frame": None,
                        "mime": None, "captured_at_epoch": None,
                        "error": THUMBNAIL_REASON_WIDGET_FAILED,
                    }
                frame = await asyncio.to_thread(
                    editor_frame_hook, markup, THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT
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
                return {
                    "revision": revision, "state": "unavailable", "frame": None,
                    "mime": None, "captured_at_epoch": None,
                    "error": THUMBNAIL_REASON_RENDER_FAILED,
                }

    async def get_or_render_thumbnail(slot: int) -> dict:
        """The slot's cached thumbnail for its current revision, rendering
        it first if nothing is cached yet. Concurrent requests for the same
        slot coalesce onto one in-flight render (`thumbnail_inflight`); a
        process-wide lock (`thumbnail_render_lock`) keeps only one thumbnail
        render running at a time, across every slot, so the rail cannot
        queue up parallel renderer work behind Live."""
        revision = slot_revision(slot)
        if revision is None:
            return {"state": "empty"}
        cached = thumb_cache.get(slot)
        if cached is not None and cached["revision"] == revision:
            return cached
        future = thumbnail_inflight.get(slot)
        if future is None or future.done():
            scene = store.slots_scene(slot)
            future = asyncio.ensure_future(render_thumbnail(scene, revision))
            thumbnail_inflight[slot] = future
        result = await future
        if thumbnail_inflight.get(slot) is future:
            del thumbnail_inflight[slot]
        if result["revision"] != revision:
            # A newer Save superseded this render while it was in flight;
            # the caller's revision is already stale, so start over for the
            # current one instead of serving or caching the old result.
            return await get_or_render_thumbnail(slot)
        thumb_cache[slot] = result
        await broadcast_safe({"sceneSlots": scene_slots_payload()}, list(clients), clients)
        return result

    # --- S10: synthetic widget-state previews ---
    #
    # A preview is a read of the selected draft (`store.scene`), never the
    # saved slot, Live output or the panel. It composes one region through
    # the editor channel's `record=False` path with a checked-in fixture, so
    # a failure never writes `display.last_render_error` or the panel's
    # failure record. `preview_inflight` coalesces identical requests (same
    # draft content, region and state); `preview_render_lock` keeps one
    # preview render running at a time across every client, and the bounded
    # wait for `render_lock` lets Live go first. A request whose draft
    # changed while it waited is dropped rather than drawing stale settings.
    preview_render_lock = asyncio.Lock()
    preview_inflight: dict[tuple[str, int, str], asyncio.Future] = {}
    preview_next_render_at = 0.0

    def preview_fingerprint(scene) -> str:
        return hashlib.sha256(
            json.dumps(scene.to_dict(), sort_keys=True).encode()
        ).hexdigest()[:16]

    def preview_error(status: int, detail: str) -> dict:
        return {"status": status, "detail": detail}

    async def _yield_preview_to_live() -> None:
        """Wait (bounded, like the editor channel) while a Live render holds
        `render_lock`, so the single renderer serves Live first."""
        waited = 0.0
        while render_lock.locked() and waited < EDITOR_DEFER_SECONDS:
            await asyncio.sleep(EDITOR_POLL_SECONDS)
            waited += EDITOR_POLL_SECONDS

    async def _wait_for_preview_interval() -> None:
        """Space preview render starts process-wide. This is a rate cap, not
        only a concurrency cap: a client cannot keep the renderer busy by
        firing a new preview as soon as the previous one finishes."""
        remaining = preview_next_render_at - time.monotonic()
        if remaining > 0:
            await asyncio.sleep(remaining)

    async def render_preview(draft, region_index: int, state: str) -> dict:
        nonlocal preview_next_render_at
        region = draft.regions[region_index]
        width_percent = 100 if draft.layout == "full" else 50
        draft_fingerprint = preview_fingerprint(draft)
        try:
            spec = build_preview(
                region,
                state,
                width_percent,
                canvas=draft.canvas,
                split=draft.split,
            )
        except UnsupportedPreview as exc:
            return preview_error(400, str(exc))
        except PreviewUnavailable as exc:
            return preview_error(422, str(exc))
        except Exception:
            # Settings are sanitized on load and on every op, so this is
            # defense against a malformed in-place edit, not a normal path.
            # Never let a bad setting surface as a bare 500.
            logger.exception("preview settings could not be read; Live is unaffected")
            return preview_error(422, PREVIEW_REASON_SETTINGS_INVALID)
        if editor_frame_hook is None:
            return preview_error(503, PREVIEW_REASON_RENDERER_UNAVAILABLE)

        await _yield_preview_to_live()
        async with preview_render_lock:
            # The first wait can end while another preview held this lock and
            # Live started rendering. Re-check after acquiring it: a request
            # that queued behind a preview, not behind Live, would otherwise
            # ignore a Live render that began in between.
            await _yield_preview_to_live()
            if preview_fingerprint(store.scene) != draft_fingerprint:
                # The draft moved while this request waited for the renderer.
                # Drawing the captured copy would show settings the editor no
                # longer has, so drop it and let the client ask again.
                return preview_error(409, PREVIEW_REASON_SUPERSEDED)
            await _wait_for_preview_interval()
            # A Live render may have started during the interval wait too.
            await _yield_preview_to_live()
            if preview_fingerprint(store.scene) != draft_fingerprint:
                return preview_error(409, PREVIEW_REASON_SUPERSEDED)
            preview_next_render_at = time.monotonic() + PREVIEW_MIN_INTERVAL_SECONDS
            try:
                markup = compose_preview_region_html(
                    spec.region,
                    spec.context,
                    spec.width_percent,
                    canvas=draft.canvas,
                    split=draft.split,
                )
                if 'data-render-error="1"' in markup:
                    # The preview's own boundary caught a raising widget and
                    # drew its placeholder. That is not the requested state,
                    # so report the failure instead of shipping the image.
                    # `record=False` already kept it off the panel's record.
                    logger.error(
                        "preview render failed (a widget raised while composing); Live is unaffected"
                    )
                    return preview_error(503, PREVIEW_REASON_WIDGET_FAILED)
                frame = await asyncio.to_thread(
                    editor_frame_hook, markup, spec.width, spec.height
                )
                if not frame:
                    raise RuntimeError("preview renderer returned no image")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error(
                    "preview render failed (%s); Live is unaffected",
                    (str(exc) or type(exc).__name__)[:EDITOR_ERROR_MAX_CHARS],
                )
                return preview_error(503, PREVIEW_REASON_RENDER_FAILED)

            # An edit can land while the renderer is drawing. The bytes then
            # describe settings the editor no longer has; report it as
            # superseded rather than shipping a stale frame.
            if preview_fingerprint(store.scene) != draft_fingerprint:
                return preview_error(409, PREVIEW_REASON_SUPERSEDED)

            payload = {
                "region": region_index,
                "kind": spec.kind,
                "state": spec.state,
                "fixture": spec.fixture,
                "width": spec.width,
                "height": spec.height,
                "mime": frame_mime(frame),
                "image_b64": base64.b64encode(frame).decode(),
                # The frame is a synthetic sample, never current source health
                # or proof of panel delivery; the UI labels it as a preview.
                "simulated": True,
            }
            if spec.kind == "sessions" and spec.state == "normal":
                # The count the widget actually drew, not a parallel estimate.
                payload["rows"] = markup.count('class="session-row"')
            return {"status": 200, "payload": payload}

    async def get_or_render_preview(draft, region_index: int, state: str) -> dict:
        key = (preview_fingerprint(draft), region_index, state)
        future = preview_inflight.get(key)
        if future is not None and not future.done():
            # Shield the shared render from this waiter's cancellation. A
            # cancelled request (a closed browser tab) must not cancel the
            # render every other coalesced waiter is awaiting.
            return await asyncio.shield(future)
        # Drop finished entries before applying the cap: a caller that has
        # already returned should not make the next request look busy.
        for stale_key, stale_future in list(preview_inflight.items()):
            if stale_future.done():
                del preview_inflight[stale_key]
        if len(preview_inflight) >= PREVIEW_MAX_INFLIGHT:
            return preview_error(429, PREVIEW_REASON_BUSY)
        future = asyncio.ensure_future(render_preview(draft, region_index, state))
        preview_inflight[key] = future

        def _forget(task: asyncio.Future) -> None:
            if preview_inflight.get(key) is task:
                preview_inflight.pop(key, None)

        future.add_done_callback(_forget)
        try:
            return await asyncio.shield(future)
        finally:
            # A cancelled creator leaves the shielded render running for the
            # other waiters; its done callback removes the entry when it ends.
            if future.done() and preview_inflight.get(key) is future:
                preview_inflight.pop(key, None)

    async def broadcast_draft_state() -> None:
        """The selected draft's state, with no frame: edits, Save, Discard
        and selection never publish pixels, touch video, or pause rules."""
        await broadcast_safe(
            {
                "scene": store.scene.to_dict(),
                "dirty": store.dirty,
                "sceneSlots": scene_slots_payload(),
                "timers": timers_payload(),
                "compositionRevision": store.revision,
                "history": normal_editor.history_payload(),
            },
            list(clients),
            clients,
        )

    async def publish_frame(frame: bytes | None, mime: str, *, video: dict | None = None, live_preview: bool = False) -> None:
        """A None frame (failed render, U20) still broadcasts the scene state
        but leaves the panel and the Console preview on their last frame."""
        if frame is not None:
            deliver_frame(frame)
        payload = {
            "scene": store.scene.to_dict(),
            "dirty": store.dirty,
            "sceneSlots": scene_slots_payload(),
            "preview_b64": base64.b64encode(frame).decode() if frame is not None else None,
            "preview_mime": mime,
            "device": dict(device_status),
            "live": live_status(),
            "display": display_payload(),
            "timers": timers_payload(),
            "compositionRevision": store.revision,
            "history": normal_editor.history_payload(),
        }
        if video is not None:
            payload["video"] = video
        await broadcast_safe(payload, list(clients), clients, timeout=0.03 if live_preview else None)

    async def stop_video(*, discard_media: bool = True) -> None:
        """Cancel playback. `discard_media=False` keeps a just-staged clip."""
        nonlocal video_task, video_stream, video_generation
        video_generation += 1
        if video_stream is not None:
            video_stream.close()
            video_stream = None
        if video_task is not None:
            video_task.cancel()
            video_task = None
        if discard_media:
            staging.clear()

    async def disconnect_client(websocket: WebSocket) -> None:
        editor_initializing.discard(websocket)
        if websocket in clients:
            clients.remove(websocket)
        if not clients:
            await stop_video()

    async def play_video(stream: object, filename: str, generation: int, first_frame: bytes) -> None:
        nonlocal video_stream
        try:
            frame_to_send: bytes | None = first_frame
            while True:
                started_at = asyncio.get_running_loop().time()
                frame = frame_to_send
                if frame is None:
                    frame = await asyncio.to_thread(stream.next_frame)
                frame_to_send = None
                if generation != video_generation:
                    return
                await publish_frame(
                    frame,
                    "image/jpeg",
                    video={"state": "playing", "filename": filename, "fps": MAX_VIDEO_FPS},
                )
                await asyncio.sleep(pacing_delay(asyncio.get_running_loop().time() - started_at))
        except asyncio.CancelledError:
            raise
        except VideoError as exc:
            logger.warning("video playback stopped: %s", exc)
            staging.clear()
            if video_stream is stream:
                video_stream = None
            async def render_scene_after_video_error():
                frame = await render_current_frame(render_display_frame)
                await publish_frame(
                    frame,
                    frame_mime(frame) if frame is not None else "image/png",
                    video={
                        "state": "error",
                        "message": "Playback stopped after a decoder error. Choose the clip again or try another.",
                    },
                )
            await run_locked(render_scene_after_video_error)
        finally:
            stream.close()

    def video_is_active() -> bool:
        return video_task is not None and not video_task.done()

    async def live_loop() -> None:
        nonlocal live_active, live_fallback, live_started_at, live_low_since, live_measured_fps
        while True:
            scene = display.displayed_scene()
            if not has_animated_widget(scene) or video_is_active() or display.trace()["tier"] == TIER_AGENT_WAITING:
                live_active = False
                live_started_at = None
                live_ack_times.clear()
                live_low_since = None
                live_measured_fps = 0.0
                live_fallback = False
            if not live_eligible():
                await asyncio.sleep(0.05)
                continue
            loop = asyncio.get_running_loop()
            started_at = loop.time()
            if live_started_at is None:
                live_started_at = started_at
                live_ack_times.clear()
                live_low_since = None
            live_active = True
            try:
                async def render_live_if_allowed():
                    # The sender has one slot. Skip capture while it is busy
                    # instead of spending a frame on a guaranteed drop.
                    if not live_eligible() or sending:
                        return
                    scene_before = display.displayed_scene()
                    trace_before = display.trace().copy()
                    frame = await render_live(scene_before)
                    if (live_eligible() and display.displayed_scene() == scene_before
                            and display.trace() == trace_before):
                        await publish_frame(frame, "image/jpeg", live_preview=True)
                await run_locked(render_live_if_allowed)
            except asyncio.CancelledError:
                raise
            except LiveFrameTooLarge as exc:
                live_fallback = True
                live_active = False
                logger.error("%s; using scene tick", exc)
            except Exception:
                logger.exception("live frame render failed; continuing")
            now = loop.time()
            if panel_enabled and device_status["state"] in ("connecting", "retrying"):
                # A slow initial handshake or absent panel is not a low-FPS
                # measurement. Start the live fallback window after output
                # has recovered and a fresh frame can be acknowledged.
                live_started_at = now
                live_ack_times.clear()
                live_low_since = None
                live_measured_fps = 0.0
                await asyncio.sleep(pacing_delay(loop.time() - started_at, live_target_fps))
                continue
            while live_ack_times and live_ack_times[0] < now - 1:
                live_ack_times.popleft()
            elapsed_live = now - live_started_at
            live_measured_fps = len(live_ack_times) / max(min(1.0, elapsed_live), 0.001)
            if elapsed_live >= min(1.0, LIVE_FALLBACK_SECONDS / 2):
                if live_measured_fps < live_target_fps / 2:
                    if live_low_since is None:
                        live_low_since = now
                else:
                    live_low_since = None
            if live_low_since is not None and now - live_low_since >= LIVE_FALLBACK_SECONDS:
                live_fallback = True
                live_active = False
                logger.warning(
                    "live frame rate %.1f fps stayed below half of %d fps for %.0fs; using scene tick",
                    live_measured_fps, live_target_fps, LIVE_FALLBACK_SECONDS,
                )
            await asyncio.sleep(pacing_delay(loop.time() - started_at, live_target_fps))

    async def scene_tick() -> None:
        """Redraw live widgets on a fixed cadence.

        Without this the scene is drawn once on websocket connect and once per
        edit, so every time-dependent widget freezes at its first frame — the
        clock sat at one time on the panel for over ten minutes before this
        existed. Elapsed time is subtracted from the sleep so a render slower
        than the interval delays the next tick rather than queueing work behind
        it, and the video guard is re-checked immediately before publishing,
        because a render takes hundreds of milliseconds and playback can be
        requested inside that window.
        """
        while True:
            started_at = asyncio.get_running_loop().time()
            # Timers advance every tick, video or not, so completions and
            # their toasts land on time whichever layout is showing (U23).
            try:
                timers.sync(timer_configs())
            except Exception:
                logger.exception("timer sync failed; continuing")
            # The interrupt stops video (5A): the tick body runs every second
            # even while video owns the frame stream, and `trace()` alone
            # stays stale during playback because nothing renders — so the
            # decision is recomputed here. Ordinary rules already wait for
            # video (the branch below renders nothing while it plays).
            display.displayed_scene()
            if display.trace()["tier"] == TIER_AGENT_WAITING and video_is_active():
                await stop_video()
            if not video_is_active() and not live_eligible():
                try:
                    async def render_scene_if_allowed():
                        if not video_is_active() and not live_eligible():
                            frame = await render_current_frame(render_frame)
                            if frame is None:
                                return
                            # Guard the frame we are about to publish, not the
                            # one we set out to draw. Checking only before the
                            # render let a `startVideo` arriving mid-render
                            # push this stale PNG into the JPEG stream.
                            if not video_is_active() and not live_eligible():
                                await publish_frame(frame, frame_mime(frame))
                    await run_locked(render_scene_if_allowed)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("scene tick render failed; continuing")
            request_editor_preview(refresh=True)
            elapsed = asyncio.get_running_loop().time() - started_at
            if elapsed > scene_tick_seconds:
                logger.warning(
                    "scene render took %.3fs, longer than the %.3fs tick",
                    elapsed,
                    scene_tick_seconds,
                )
            await asyncio.sleep(max(0.0, scene_tick_seconds - elapsed))

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return (STUDIO_DIR / "index.html").read_text()

    @app.get("/static/{path:path}")
    def static_file(path: str, request: Request):
        resolved = _safe_path(STUDIO_DIR / "static", path)
        if resolved is None or not resolved.is_file():
            raise HTTPException(status_code=404)
        # no-cache: the browser revalidates every load, so an upgraded Studio
        # never runs a stale app.js. FileResponse sends the ETag but does not
        # answer If-None-Match, so an unchanged file gets its 304 here.
        response = FileResponse(
            resolved, stat_result=resolved.stat(), headers={"Cache-Control": "no-cache"}
        )
        offered = request.headers.get("if-none-match", "")
        offered_tags = [tag.strip().removeprefix("W/") for tag in offered.split(",")]
        if response.headers["etag"] in offered_tags or "*" in offered_tags:
            keep = ("etag", "last-modified", "cache-control")
            return Response(status_code=304, headers={k: response.headers[k] for k in keep})
        return response

    @app.get("/sample-photos/{path:path}")
    def sample_photo(path: str):
        resolved = _safe_path(SAMPLE_PHOTOS_DIR, path)
        if resolved is None or not resolved.is_file():
            raise HTTPException(status_code=404)
        return FileResponse(resolved)

    @app.get("/team-logos/{path:path}")
    def team_logo(path: str):
        """U28: the sports source's cached team logos, read at request time
        so `--data-dir` (and the gates) pick their own folder."""
        resolved = _safe_path(data_dir() / "team-logos", path)
        if resolved is None or not resolved.is_file():
            raise HTTPException(status_code=404)
        return FileResponse(resolved)

    @app.post("/video-source")
    async def video_source(request: Request, file: UploadFile = File(...)):
        """Stage and prime one local clip before exposing it to Play."""
        client_host = request.client.host if request.client else None
        if client_host not in LOOPBACK_HOSTS:
            raise HTTPException(status_code=403, detail="video staging is loopback-only")
        if not _browser_origin_allowed(request.headers):
            raise HTTPException(status_code=403, detail="foreign browser origin refused")
        readiness = decoder_readiness()
        if not readiness["ready"]:
            raise HTTPException(status_code=503, detail=readiness["message"])
        staged = None
        stream = None
        try:
            staged = await asyncio.to_thread(staging.stage, file.filename or "", file.file)
            stream = video_stream_factory(
                staged.path,
                store.scene.canvas.width,
                store.scene.canvas.height,
                fps=MAX_VIDEO_FPS,
            )
            nonlocal video_probe_stream
            video_probe_stream = stream
            first_frame = await read_first_frame(stream)
            staging.prepare(staged.media_id, stream, first_frame)
            return {"media_id": staged.media_id, "filename": staged.filename}
        except MediaStagingError as exc:
            status = 413 if "staging limit" in str(exc) else 400
            raise HTTPException(status_code=status, detail=str(exc))
        except VideoError as exc:
            logger.warning("video startup failed: %s", exc)
            if stream is not None:
                stream.close()
            if staged is not None:
                staging.clear_if(staged.media_id)
            if exc.kind == "startup_timeout":
                status, detail = 504, str(exc)
            elif exc.kind == "decoder_unavailable":
                status, detail = 503, str(exc)
            elif exc.kind == "decoder_start":
                status, detail = 503, "FFmpeg could not start. Check its installation or STUDIO_FFMPEG setting."
            elif exc.kind == "unreadable_clip":
                status, detail = 422, "No readable video stream was found in this clip. Choose another clip."
            else:
                status, detail = 503, "Could not start the video decoder. Check FFmpeg and recheck its readiness."
            raise HTTPException(status_code=status, detail=detail)
        except asyncio.CancelledError:
            if stream is not None:
                stream.close()
            if staged is not None:
                staging.clear_if(staged.media_id)
            raise
        finally:
            if video_probe_stream is stream:
                video_probe_stream = None

    @app.get("/video-readiness")
    def video_readiness(request: Request):
        """Check the exact decoder resolver used by playback before upload."""
        client_host = request.client.host if request.client else None
        if client_host not in LOOPBACK_HOSTS:
            raise HTTPException(status_code=403, detail="video readiness is loopback-only")
        if not _browser_origin_allowed(request.headers):
            raise HTTPException(status_code=403, detail="foreign browser origin refused")
        return decoder_readiness()

    @app.post("/video-cancel")
    def cancel_video_selection(request: Request):
        """Discard the pending or staged pick without changing the scene."""
        client_host = request.client.host if request.client else None
        if client_host not in LOOPBACK_HOSTS:
            raise HTTPException(status_code=403, detail="video selection is loopback-only")
        if not _browser_origin_allowed(request.headers):
            raise HTTPException(status_code=403, detail="foreign browser origin refused")
        nonlocal video_probe_stream
        if video_probe_stream is not None:
            video_probe_stream.close()
            video_probe_stream = None
        staging.clear()
        return {"cancelled": True}

    def _require_loopback(request: Request) -> None:
        client_host = request.client.host if request.client else None
        if client_host not in LOOPBACK_HOSTS:
            raise HTTPException(status_code=403, detail="loopback clients only")

    @app.post("/events")
    async def post_events(request: Request) -> dict:
        """Ingest events pushed by local agents and scripts. Loopback only."""
        _require_loopback(request)
        # A web page in a local browser also arrives from 127.0.0.1, and its
        # POST carries an Origin header; local programs (curl, urllib, the
        # agent hooks) send none. Refuse before reading the body.
        if "origin" in request.headers:
            raise HTTPException(
                status_code=403,
                detail="browser-origin requests are refused; post from a local program",
            )
        too_large = HTTPException(
            status_code=413, detail=f"body must not exceed {EVENTS_MAX_BODY_BYTES} bytes"
        )
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > EVENTS_MAX_BODY_BYTES:
            raise too_large
        chunks = []
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > EVENTS_MAX_BODY_BYTES:
                raise too_large
            chunks.append(chunk)
        try:
            body = json.loads(b"".join(chunks))
        except Exception:
            raise HTTPException(status_code=400, detail="body is not valid JSON")

        if isinstance(body, dict) and set(body) == {"events"}:
            events = body["events"]
            if not isinstance(events, list):
                raise HTTPException(status_code=400, detail="events must be a list")
            if not events:
                raise HTTPException(status_code=400, detail="events must not be empty")
            if len(events) > 100:
                raise HTTPException(
                    status_code=400, detail="events must not exceed 100 items"
                )
            items = events
        elif isinstance(body, dict):
            # Includes a dict that carries "events" plus other keys: it is
            # neither allowed form, and validation reports the unknown keys.
            items = [body]
        else:
            raise HTTPException(
                status_code=400,
                detail='body must be one event object or {"events": [...]}',
            )

        # Validate everything before ingesting anything: a batch with one bad
        # item must not leave partial state behind.
        now = registry.clock()
        parsed = []
        for index, item in enumerate(items):
            try:
                parsed.append(event_from_dict(item, now=now))
            except InvalidEventError as exc:
                raise HTTPException(status_code=400, detail=f"{index}: {exc}")
        for event in parsed:
            registry.ingest(event)
        return {"accepted": len(parsed)}

    @app.get("/sources")
    def get_sources(request: Request) -> dict:
        """Current snapshot of every known source. Loopback only."""
        _require_loopback(request)
        derived = registry.snapshots()
        return {
            "now": registry.clock(),
            "sources": {
                source_id: snapshot_to_dict(snapshot)
                for source_id, snapshot in derived.items()
            },
        }

    @app.get("/source-settings")
    def get_source_settings(request: Request) -> dict:
        """Safe, local setup summary; never return a custom executable path."""
        _require_loopback(request)
        return public_settings_summary()

    @app.get("/source-settings/weather/search")
    def search_weather_places(request: Request, q: str = "") -> dict:
        """Explicit, bounded Open-Meteo lookup for city names and postal codes."""
        _require_loopback(request)
        if not _browser_origin_allowed(request.headers):
            raise HTTPException(status_code=403, detail="foreign browser origin refused")
        query = q.strip()
        if not 2 <= len(query) <= 80:
            raise HTTPException(status_code=422, detail="enter a city or ZIP code")
        url = "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode({
            "name": query, "count": 5, "language": "en", "format": "json",
        })
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                final_url = response.geturl()
                parsed_final = urlsplit(final_url)
                if parsed_final.scheme != "https" or parsed_final.hostname != "geocoding-api.open-meteo.com":
                    raise ValueError("unexpected geocoding host")
                raw = response.read(65537)
            if len(raw) > 65536:
                raise ValueError("geocoding response too large")
            report = json.loads(raw.decode("utf-8"))
            results = report.get("results", []) if isinstance(report, dict) else []
            matches = []
            for item in results[:5] if isinstance(results, list) else []:
                if not isinstance(item, dict):
                    continue
                name, latitude, longitude, country = (
                    item.get("name"), item.get("latitude"), item.get("longitude"), item.get("country")
                )
                if not isinstance(name, str) or not isinstance(country, str):
                    continue
                if (isinstance(latitude, bool) or not isinstance(latitude, (int, float))
                        or isinstance(longitude, bool) or not isinstance(longitude, (int, float))
                        or not math.isfinite(latitude) or not math.isfinite(longitude)
                        or not -90 <= latitude <= 90 or not -180 <= longitude <= 180):
                    continue
                region = item.get("admin1") if isinstance(item.get("admin1"), str) else ""
                matches.append({
                    "place": ", ".join(part for part in (name, region, country) if part),
                    "location": f"{latitude},{longitude}",
                })
            return {"matches": matches}
        except (OSError, TimeoutError, UnicodeError, ValueError, json.JSONDecodeError):
            raise HTTPException(status_code=502, detail="place lookup failed; enter coordinates instead")

    @app.post("/source-settings/{section}")
    async def save_source_settings(section: str, request: Request) -> dict:
        """Save one bounded validated source section and wake only that poller."""
        _require_loopback(request)
        if not _browser_origin_allowed(request.headers):
            raise HTTPException(status_code=403, detail="foreign browser origin refused")
        if section not in {"weather", "sports", "usage"}:
            raise HTTPException(status_code=404, detail="source settings not found")
        declared = request.headers.get("content-length", "")
        try:
            if declared and int(declared) > 8192:
                raise HTTPException(status_code=413, detail="source settings are too large")
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid content length")
        too_large = HTTPException(status_code=413, detail="source settings are too large")
        chunks = []
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > 8192:
                raise too_large
            chunks.append(chunk)
        raw = b"".join(chunks)
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError):
            raise HTTPException(status_code=400, detail="invalid source settings")
        if not validate_public_section(section, value):
            raise HTTPException(status_code=422, detail="check the source settings and try again")
        source_id = {"weather": "weather", "sports": "sports_scores", "usage": "ai_usage"}[section]
        source = app.state.source_specs.get(source_id)
        wake_event = app.state.source_wake_events.get(source_id)
        if source is None or not callable(getattr(source, "reload_settings", None)):
            raise HTTPException(status_code=503, detail="this source is unavailable in the current run")
        try:
            save_public_section(section, value)
        except InvalidPublicSettings:
            raise HTTPException(status_code=409, detail="saved source settings are malformed and were not changed")
        except OSError:
            raise HTTPException(status_code=500, detail="source settings could not be saved")
        generation = source.reload_settings()
        if wake_event is not None:
            wake_event.set()
        return {"saved": True, "source": source_id, "generation": generation}

    @app.get("/rules")
    def get_rules(request: Request) -> dict:
        """The automation rules Studio enforces on what renders. Loopback only."""
        _require_loopback(request)
        return {"rules": rules, "warnings": list(rule_warnings)}

    @app.get("/why")
    def get_why(request: Request) -> dict:
        """The "why is this showing?" answer: the live decision trace, the
        ws display dict, and per-region source state for the displayed
        scene. Loopback only. Deciding is not rendering: no frame is drawn."""
        _require_loopback(request)
        scene = display.displayed_scene()
        context = render_context(scene)
        slots = {"empty": [], "full": [0], "split": [0, 1]}[scene.layout]
        regions = []
        for index in slots:
            region = scene.regions[index]
            if region is None:
                regions.append({
                    "index": index, "widget": None, "source": None,
                    "state": None, "pill": None, "reason": None,
                    "fallback": "", "fallback_active": False,
                    "render_error": False,
                })
                continue
            view = source_view(region, context)
            fallback_active = bool(
                region.fallback
                and view is not None
                and view.state in _FALLBACK_STATES
            )
            entry = {
                "index": index,
                "widget": region.widget,
                "source": bound_source_id(region.widget, region.settings),
                "state": view.state if view else None,
                "pill": view.pill if view else None,
                "reason": view.reason if view else None,
                "fallback": region.fallback,
                "fallback_active": fallback_active,
                "render_error": render_failed(index),
            }
            if index in context.timers:
                entry["timer"] = timer_summary(context.timers[index])
            regions.append(entry)
        return {
            "now": context.now,
            "decision": display.trace(),
            "display": display_payload(),
            "regions": regions,
        }

    @app.get("/render", response_class=HTMLResponse)
    def render_endpoint(request: Request) -> str:
        nonlocal render_base_url
        # Use the bound socket, never an untrusted Host header, for assets in
        # the persistent page's set_content document.
        bound = request.scope.get("server")
        if bound is not None:
            render_base_url = f"http://127.0.0.1:{bound[1]}/"
        scene = display.displayed_scene()
        return compose_canvas_html(scene, render_context(scene), overlay_html(scene))

    @app.get("/scene-thumbnails/{slot}")
    async def get_scene_thumbnail(slot: int, request: Request, revision: str | None = None):
        """A cached PNG of `slot`'s saved composition, at the panel aspect
        ratio, downscaled to 320x120. Never the draft, Live output, or proof
        of panel delivery. Loopback only; S05 fetches on first view or a
        revision/state change, never on every tick."""
        _require_loopback(request)
        no_store = {"Cache-Control": "no-store"}
        if not 1 <= slot <= NUM_SLOTS:
            raise HTTPException(
                status_code=400, detail=f"scene slot must be 1-{NUM_SLOTS}", headers=no_store
            )
        if not revision:
            raise HTTPException(
                status_code=400, detail="revision query parameter is required", headers=no_store
            )
        current = slot_revision(slot)
        if current is None:
            return Response(status_code=204, headers=no_store)
        if revision != current:
            raise HTTPException(
                status_code=409, detail="revision is stale; refetch sceneSlots", headers=no_store
            )
        result = await get_or_render_thumbnail(slot)
        if result.get("revision") != revision:
            # A Save (possibly several) landed between the entry check above
            # and the render finishing; `get_or_render_thumbnail` already
            # resolves to whatever is current, which is no longer what this
            # caller asked for. Never ship bytes under a revision the caller
            # did not request: make it refetch sceneSlots and ask again.
            raise HTTPException(
                status_code=409, detail="revision is stale; refetch sceneSlots", headers=no_store
            )
        if result["state"] != "available":
            raise HTTPException(
                status_code=503,
                detail=result.get("error") or THUMBNAIL_REASON_RENDER_FAILED,
                headers=no_store,
            )
        return Response(content=result["frame"], media_type=result["mime"], headers=no_store)

    @app.get("/normal-widget-thumbnails/{kind}")
    async def normal_widget_thumbnail(kind: str, request: Request, template: str | None = None, quick: bool = False):
        """A real render of one widget's default region for the Open canvas
        shelf and Weather template buttons. Never the draft, Live or the
        panel; loopback only; no source poll and no scene mutation."""
        _require_loopback(request)
        if kind not in WIDGET_SPECS:
            raise HTTPException(status_code=404, detail="unknown widget kind")
        if editor_frame_hook is None:
            raise HTTPException(status_code=503, detail="thumbnail renderer unavailable")
        if kind == "weather":
            template = template or (quick_widget_defaults(kind)["settings"]["template"] if quick else "Default")
            choices = next(
                field.choices for field in WIDGET_SPECS["weather"].settings
                if field.key == "template"
            )
            if template not in choices:
                raise HTTPException(status_code=400, detail="unknown weather template")
        else:
            template = None
        key = (kind, template, quick)
        cached = normal_thumb_cache.get(key)
        if cached is not None:
            return Response(content=cached, media_type=frame_mime(cached),
                            headers={"Cache-Control": "no-store"})
        async with normal_thumb_lock:
            cached = normal_thumb_cache.get(key)
            if cached is not None:
                return Response(content=cached, media_type=frame_mime(cached),
                                headers={"Cache-Control": "no-store"})
            try:
                if kind == "weather":
                    region = Region("weather", settings={"template": template})
                    spec = build_preview(
                        region, "day", 100, canvas=Canvas(), split=Split()
                    )
                    context = spec.context
                elif kind == "system_health" and quick:
                    region = Region(kind)
                    context = build_preview(
                        region, "normal", 100, canvas=Canvas(), split=Split()
                    ).context
                else:
                    region = Region(kind, **(quick_widget_defaults(kind) if quick else {}))
                    context = RenderContext(
                        now=registry.clock(), sources={}, timers={}
                    )
                scene = Scene(
                    canvas=Canvas(), split=Split(),
                    regions=(region, None), layout="full",
                )
                markup = compose_scene_thumbnail_html(
                    scene, context, 1280, 480, 320, 120
                )
                frame = await asyncio.to_thread(editor_frame_hook, markup, 320, 120)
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
            normal_thumb_cache[key] = frame
            return Response(content=frame, media_type=frame_mime(frame),
                            headers={"Cache-Control": "no-store"})

    @app.get("/editor-preview-states")
    def get_editor_preview_states(request: Request) -> dict:
        """S11: the supported kind/state matrix, so the Console never keeps
        its own copy. Read-only, loopback only."""
        _require_loopback(request)
        return {"states": {kind: list(states) for kind, states in KIND_STATES.items()}}

    @app.post("/editor-preview-state")
    async def post_editor_preview_state(request: Request) -> dict:
        """S10: one supported synthetic state of the selected draft's widget,
        drawn by the real renderer at its panel content size. Loopback only,
        stateless, and never part of the 1-second tick. It reads the draft;
        it never saves it, polls a source, touches timers or media, sends a
        frame, or changes the panel's frame or render-error history."""
        _require_loopback(request)
        # A web page in a local browser also arrives from 127.0.0.1 with an
        # Origin header; local programs send none. The Console's own page is
        # the one browser caller (S11): its Origin must be exactly the
        # loopback host this request was sent to. A foreign site, another
        # port or a rebinding name is refused before the body is read.
        if not _browser_origin_allowed(request.headers):
            raise HTTPException(
                status_code=403,
                detail="browser-origin requests are refused; post from a local program",
            )
        too_large = HTTPException(
            status_code=413,
            detail=f"body must not exceed {PREVIEW_MAX_BODY_BYTES} bytes",
        )
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > PREVIEW_MAX_BODY_BYTES:
            raise too_large
        chunks = []
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > PREVIEW_MAX_BODY_BYTES:
                raise too_large
            chunks.append(chunk)
        try:
            body = json.loads(b"".join(chunks))
        except Exception:
            raise HTTPException(status_code=400, detail="body is not valid JSON")

        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="body must be one JSON object")
        unknown = set(body) - {"region", "state"}
        if unknown:
            raise HTTPException(
                status_code=400,
                detail=f"unknown key(s): {', '.join(sorted(unknown))}",
            )
        if set(body) != {"region", "state"}:
            raise HTTPException(
                status_code=400, detail="body must carry exactly region and state"
            )
        region_index = body["region"]
        state = body["state"]
        if isinstance(region_index, bool) or not isinstance(region_index, int):
            raise HTTPException(status_code=400, detail="region must be an integer")
        if not isinstance(state, str):
            raise HTTPException(status_code=400, detail="state must be a string")
        if len(state) > PREVIEW_STATE_MAX_CHARS:
            raise HTTPException(
                status_code=400,
                detail=f"state must not exceed {PREVIEW_STATE_MAX_CHARS} characters",
            )

        draft = store.scene
        slots = {"empty": (), "full": (0,), "split": (0, 1)}[draft.layout]
        if region_index not in slots:
            raise HTTPException(
                status_code=400,
                detail=f"region {region_index} is not part of the current layout",
            )
        if draft.regions[region_index] is None:
            raise HTTPException(
                status_code=400, detail=f"region {region_index} is empty"
            )

        result = await get_or_render_preview(draft, region_index, state)
        if result["status"] != 200:
            raise HTTPException(status_code=result["status"], detail=result["detail"])
        return result["payload"]

    @app.get("/api/status")
    def status_endpoint() -> dict:
        return {"live": live_status()}

    @app.get("/widget-specs")
    def widget_specs_endpoint() -> dict:
        """Per-widget settings schemas for the Console's inspector form."""
        return widget_specs_payload()

    @app.websocket("/ws")
    async def ws_endpoint(websocket: WebSocket) -> None:
        if not _browser_origin_allowed(websocket.headers):
            await websocket.close(code=1008)
            return
        nonlocal video_task, video_stream, video_generation
        await websocket.accept()
        # Editor previews reach this socket inside its initial payload, never
        # as a broadcast that could arrive before it.
        editor_initializing.add(websocket)
        clients.append(websocket)

        async def render_initial_frame():
            # A client joining while video plays must not push a scene frame
            # over the video: the video frames it will receive are its Live
            # view.
            if video_is_active():
                return None
            initial_png = await render_current_frame(render_display_frame)
            if initial_png is not None:
                deliver_frame(initial_png)
            return initial_png

        # Whatever happens before the initial payload leaves, this socket must
        # not stay in `clients` or `editor_initializing`.
        ready = False
        try:
            initial_png = await run_locked(render_initial_frame)
            sent_editor = await current_editor_result() if editor_enabled else None
            # Decide once here so the display key describes the frame just
            # rendered, whatever the injected render hook itself evaluates.
            display.displayed_scene()
            if video_is_active():
                playing = staging.current
                initial_video = {
                    "state": "playing",
                    "filename": playing.filename if playing is not None else "",
                    "fps": MAX_VIDEO_FPS,
                }
            else:
                initial_video = {"state": "stopped"}
            initial_payload = {
                "scene": store.scene.to_dict(),
                "dirty": store.dirty,
                "sceneSlots": scene_slots_payload(),
                "preview_b64": base64.b64encode(initial_png).decode() if initial_png is not None else None,
                "preview_mime": frame_mime(initial_png),
                "video": initial_video,
                "device": dict(device_status),
                "live": live_status(),
                "display": display_payload(),
                "timers": timers_payload(),
                "compositionRevision": store.revision,
                "history": normal_editor.history_payload(),
            }
            if sent_editor is not None:
                initial_payload.update(editor_fields(sent_editor))
            await broadcast_safe(initial_payload, [websocket], clients)
            ready = True
        finally:
            editor_initializing.discard(websocket)
            if not ready:
                await disconnect_client(websocket)
        # A preview finished while this payload was in flight skipped this
        # socket: hand it the newer one.
        if (
            editor_enabled
            and websocket in clients
            and editor_is_current()
            and editor_result is not sent_editor
        ):
            await broadcast_safe(editor_fields(editor_result), [websocket], clients)

        try:
            while True:
                op = await websocket.receive_json()
                if not isinstance(op, dict):
                    # A non-object message would otherwise end this socket's loop.
                    continue
                if op.get("type") == "connectionPing":
                    nonce = op.get("nonce")
                    if isinstance(nonce, str) and len(nonce) <= 80:
                        await websocket.send_json({"type": "connectionPong", "nonce": nonce})
                    continue
                if op.get("type") in {"normalCommit", "normalUndo"}:
                    op_type = op.get("type")
                    op_id = op.get("opId")
                    try:
                        # The transaction is synchronous and short: the lock is
                        # released before any render or media work starts.
                        async with mutation_lock:
                            if op_type == "normalCommit":
                                result = normal_editor.commit(op)
                            else:
                                result = normal_editor.undo(op)
                    except NormalConflict as exc:
                        payload = normal_state_payload()
                        payload.update({
                            "error": str(exc), "code": exc.code,
                            "op": op_type, "opId": op_id,
                        })
                        await websocket.send_json(payload)
                        continue
                    except InvalidOpError as exc:
                        payload = normal_state_payload()
                        payload.update({
                            "error": str(exc), "code": "invalid-op",
                            "op": op_type, "opId": op_id,
                        })
                        await websocket.send_json(payload)
                        continue
                    except OSError:
                        logger.exception("normal composition persistence failed")
                        payload = normal_state_payload()
                        payload.update({
                            "error": "Could not save the change. The previous scene is still in place.",
                            "code": "persistence-failed",
                            "op": op_type, "opId": op_id,
                        })
                        await websocket.send_json(payload)
                        continue
                    if result.get("duplicate") or result.get("noop"):
                        # A repeat or no-op only needs a reply to its caller.
                        payload = normal_state_payload()
                        payload.update(result)
                        await websocket.send_json(payload)
                        continue
                    display.displayed_scene()
                    payload = normal_state_payload()
                    payload.update(result)
                    await broadcast_safe(payload, list(clients), clients)
                    request_editor_preview()
                    if not video_is_active():
                        await render_committed(result["revision"])
                    continue
                if op.get("type") == "saveScene":
                    # Writes the selected slot once. If that slot is on
                    # display, its saved content reaches Live through the
                    # normal render path; video keeps playing.
                    try:
                        store.save_now()
                    except OSError:
                        logger.exception("legacy scene save failed")
                        await websocket.send_json({
                            "error": "Could not save the scene. Your changes are still in the draft.",
                            "op": "saveScene",
                        })
                        continue
                    normal_editor.clear_history()
                    await broadcast_draft_state()
                    request_editor_preview()
                    continue
                if op.get("type") == "saveSceneToSlot":
                    try:
                        store.save_to_slot(op.get("slot"))
                    except InvalidOpError as exc:
                        await websocket.send_json({"error": str(exc), "op": op.get("type")})
                        continue
                    except OSError:
                        logger.exception("legacy slot save failed")
                        await websocket.send_json({
                            "error": "Could not save the scene. Your changes are still in the draft.",
                            "op": "saveSceneToSlot",
                        })
                        continue
                    normal_editor.clear_history()
                    await broadcast_safe(
                        {
                            "scene": store.scene.to_dict(),
                            "dirty": store.dirty,
                            "sceneSlots": scene_slots_payload(),
                            "compositionRevision": store.revision,
                            "history": normal_editor.history_payload(),
                        },
                        list(clients),
                        clients,
                    )
                    continue
                if op.get("type") == "selectSceneSlot":
                    # Editor-only: no Live render, no send, no video or override
                    # change, no fallback change, no slots.json write. The
                    # editor preview follows the new selection.
                    try:
                        store.select_slot(op.get("slot"))
                    except InvalidOpError as exc:
                        await websocket.send_json({"error": str(exc), "op": op.get("type")})
                        continue
                    normal_editor.clear_history()
                    await broadcast_draft_state()
                    request_editor_preview()
                    continue
                if op.get("type") == "setFallbackSlot":
                    active_before = store.active_slot
                    try:
                        store.set_fallback(op.get("slot"))
                    except InvalidOpError as exc:
                        await websocket.send_json({"error": str(exc), "op": op.get("type")})
                        continue
                    if store.active_slot != active_before:
                        normal_editor.mark_advanced_fallback_change()
                    display.displayed_scene()
                    fallback_wins = display.trace()["tier"] == TIER_ACTIVE_SLOT
                    if fallback_wins and not video_is_active():
                        async def render_new_fallback():
                            png_bytes = await render_current_frame(render_display_frame)
                            await publish_frame(png_bytes, frame_mime(png_bytes))

                        await run_locked(render_new_fallback)
                    else:
                        await broadcast_safe(
                            {
                                "sceneSlots": scene_slots_payload(),
                                "display": display_payload(),
                            },
                            list(clients),
                            clients,
                        )
                    continue
                if op.get("type") == "switchSceneSlot":
                    try:
                        store.switch_slot(op.get("slot"))
                    except InvalidOpError as exc:
                        await websocket.send_json({"error": str(exc), "op": op.get("type")})
                        continue
                    normal_editor.clear_history()
                    normal_editor.bump_epoch()
                    # Legacy select-and-fallback (until S05). Selection never
                    # stops video; Live re-renders only when the new fallback
                    # wins and no video owns the stream.
                    display.displayed_scene()
                    fallback_wins = display.trace()["tier"] == TIER_ACTIVE_SLOT
                    if fallback_wins and not video_is_active():
                        async def render_switched_scene():
                            png_bytes = await render_current_frame(render_display_frame)
                            await publish_frame(png_bytes, frame_mime(png_bytes))

                        await run_locked(render_switched_scene)
                    else:
                        await broadcast_safe(
                            {
                                "scene": store.scene.to_dict(),
                                "dirty": store.dirty,
                                "sceneSlots": scene_slots_payload(),
                                "display": display_payload(),
                                "timers": timers_payload(),
                                "compositionRevision": store.revision,
                                "history": normal_editor.history_payload(),
                            },
                            list(clients),
                            clients,
                        )
                    request_editor_preview()
                    continue
                if op.get("type") == "showSlot":
                    try:
                        display.show_slot(op.get("slot"))
                    except InvalidOpError as exc:
                        await websocket.send_json({"error": str(exc), "op": op.get("type")})
                        continue
                    normal_editor.bump_epoch()
                    # The override is not a scene edit: no save/discard side
                    # effects and no stop_video. While video is inactive the
                    # locked render+publish makes the pin immediate; while it
                    # plays, the tick is paused, so only the payload and strip
                    # update now and the pinned scene renders when video stops.
                    if video_is_active():
                        await broadcast_safe(
                            {"display": display_payload()}, list(clients), clients
                        )
                    else:
                        async def render_override_scene():
                            png_bytes = await render_current_frame(render_display_frame)
                            await publish_frame(png_bytes, frame_mime(png_bytes))

                        await run_locked(render_override_scene)
                    continue
                if op.get("type") == "resumeAutomation":
                    normal_editor.bump_epoch()
                    display.resume_automation()
                    if video_is_active():
                        await broadcast_safe(
                            {"display": display_payload()}, list(clients), clients
                        )
                    else:
                        async def render_resumed_scene():
                            png_bytes = await render_current_frame(render_display_frame)
                            await publish_frame(png_bytes, frame_mime(png_bytes))

                        await run_locked(render_resumed_scene)
                    continue
                if op.get("type") == "discardScene":
                    # The draft reverts to the selected slot's saved scene. Live
                    # never showed the draft, so nothing renders and video is
                    # untouched.
                    store.discard()
                    normal_editor.clear_history()
                    await broadcast_draft_state()
                    request_editor_preview()
                    continue
                if op.get("type") == "startVideo":
                    normal_editor.bump_epoch()
                    try:
                        staged = staging.resolve(op.get("media_id"))
                    except MediaStagingError as exc:
                        await websocket.send_json({"error": str(exc)})
                        continue
                    # Playback must not begin while a render is in flight, so
                    # it takes the same lock the render sites do. Without this
                    # the lock serialized the renders against each other only
                    # and gave no mutual exclusion against video at all.
                    async def start_video():
                        nonlocal video_task, video_stream, video_generation
                        await stop_video(discard_media=False)
                        try:
                            prepared = staging.take_prepared(staged.media_id)
                        except MediaStagingError as exc:
                            await websocket.send_json({"error": str(exc)})
                            return
                        if prepared is None:
                            await websocket.send_json(
                                {"error": "The clip's decoder session expired. Choose the file again."}
                            )
                            return
                        stream, first_frame = prepared
                        video_stream = stream
                        video_generation += 1
                        video_task = asyncio.create_task(
                            play_video(stream, staged.filename, video_generation, first_frame)
                        )
                        await broadcast_safe(
                            {"video": {"state": "starting", "filename": staged.filename, "fps": MAX_VIDEO_FPS}},
                            list(clients),
                            clients,
                        )
                    await run_locked(start_video)
                    continue
                if op.get("type") == "stopVideo":
                    normal_editor.bump_epoch()
                    await stop_video()
                    async def render_stopped_video():
                        png_bytes = await render_current_frame(render_display_frame)
                        await publish_frame(png_bytes, frame_mime(png_bytes), video={"state": "stopped"})
                    await run_locked(render_stopped_video)
                    continue
                if op.get("type") == "setDisplaySetting":
                    normal_editor.bump_epoch()
                    # The Console's alert switches: applied live, then
                    # persisted so a restart keeps them.
                    try:
                        display.set_setting(op.get("key"), op.get("value"))
                    except InvalidOpError as exc:
                        await websocket.send_json({"error": str(exc), "op": "setDisplaySetting"})
                        continue
                    if settings_path is not None:
                        try:
                            save_settings(settings_path, display.settings)
                        except OSError:
                            logger.exception("could not save settings.json; the change holds until restart")

                    async def render_after_setting():
                        png_bytes = await render_current_frame(render_display_frame)
                        await publish_frame(png_bytes, frame_mime(png_bytes))

                    await run_locked(render_after_setting)
                    continue
                if op.get("type") == "timerControl":
                    # Runtime state like dismissInterrupt (U23): never a scene
                    # edit, never dirties the draft, never stops video.
                    index = op.get("region")
                    action = op.get("action")
                    # Saved timer of the selected slot only: an unsaved new
                    # timer is not controllable, and a draft never mutates it.
                    saved = store.slots_scene(store.selected_slot)
                    live = _LIVE_REGIONS.get(saved.layout, ())
                    region = (
                        saved.regions[index]
                        if type(index) is int and index in live
                        else None
                    )
                    if region is None or region.widget != "timer":
                        await websocket.send_json(
                            {"error": f"region {index!r} is not a timer", "op": "timerControl"}
                        )
                        continue
                    if action not in TIMER_ACTIONS:
                        await websocket.send_json(
                            {"error": f"unknown timer action {action!r}", "op": "timerControl"}
                        )
                        continue
                    timers.sync(timer_configs())
                    timers.control(
                        f"{store.selected_slot}:{index}", action, timer_config(region.settings)
                    )
                    request_editor_preview()
                    if video_is_active():
                        await broadcast_safe(
                            {"timers": timers_payload(), "display": display_payload()},
                            list(clients),
                            clients,
                        )
                    else:
                        async def render_after_timer():
                            png_bytes = await render_current_frame(render_display_frame)
                            await publish_frame(png_bytes, frame_mime(png_bytes))

                        await run_locked(render_after_timer)
                    continue
                if op.get("type") == "dismissInterrupt":
                    normal_editor.bump_epoch()
                    try:
                        display.dismiss(op.get("source"))
                    except InvalidOpError as exc:
                        await websocket.send_json(
                            {"error": str(exc), "op": "dismissInterrupt"}
                        )
                        continue

                    async def render_after_dismiss():
                        png_bytes = await render_current_frame(render_display_frame)
                        await publish_frame(png_bytes, frame_mime(png_bytes))

                    await run_locked(render_after_dismiss)
                    continue
                try:
                    scene = store.apply(op)
                except InvalidOpError as exc:
                    await websocket.send_json({"error": str(exc), "op": op.get("type")})
                    continue
                normal_editor.clear_history()

                # An ordinary edit changes the selected draft only: no frame
                # reaches the sender, video keeps playing, automation runs on.
                await broadcast_draft_state()
                request_editor_preview()
        except WebSocketDisconnect:
            await disconnect_client(websocket)
        except RuntimeError as exc:
            # Starlette raises this instead of WebSocketDisconnect when the
            # peer vanishes without sending a close frame. Treat only that
            # known disconnect error as normal cleanup; other runtime errors
            # must remain visible to the server.
            if "websocket is not connected" not in str(exc).lower():
                raise
            logger.info("websocket disconnected without a close frame")
            await disconnect_client(websocket)

    return app

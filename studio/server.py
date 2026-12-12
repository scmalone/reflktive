"""The Studio app: one FastAPI service that owns the render pipeline, the
panel sender, video, the live loop, the scene tick and the editor websocket.

Feature areas live in their own modules and are wired in `create_app`:
`asset_routes` (files), `source_routes` (events, sources, settings, rules),
`editor_preview` (the draft preview channel), `thumbnails`, `state_previews`
(synthetic widget states) and `overlays` (status headline, interrupt notice
and toasts). `web` holds the shared request guards and broadcast.
"""
from __future__ import annotations
import asyncio
import base64
import logging
import time
from contextlib import asynccontextmanager
from collections import deque
from collections.abc import Sequence
from pathlib import Path
from typing import Callable, Optional
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Request, UploadFile, File
from fastapi.responses import HTMLResponse
from studio.providers.manager import ProviderManager
from studio import asset_routes, feedback, provider_routes, source_routes, state_previews, thumbnails, web
from studio.events import event_from_dict
from studio.local_access import LocalHostMiddleware
from studio.store import NUM_SLOTS, SceneStore
from studio.ops import InvalidOpError
from studio.normal_editor import NormalConflict, NormalEditor
from studio.display import DisplayController, TIER_ACTIVE_SLOT, TIER_AGENT_WAITING, load_rules, load_settings, save_settings
from studio.spec_payload import widget_specs_payload
from studio.editor_preview import LAYOUT_REGIONS, EditorPreview, editor_fields
from studio.overlays import Overlays
from studio.sources import BUILTIN_SOURCES, RenderContext, SourceRegistry, run_sources
from studio.timers import ACTIONS as TIMER_ACTIONS, TimerStore, summary as timer_summary, timer_config
from studio.templates import (
    _FALLBACK_STATES,
    compose_canvas_html,
    render_failed,
)
from studio.render import LiveFrameTooLarge, RenderFailedError, frame_mime, render_live_frame
from studio.runtime import data_dir, panel_driver
from studio.sources.device_weather import DeviceWeatherSource
from studio.widget_specs import bound_source_id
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

logger = logging.getLogger(__name__)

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


def _next_panel_retry_delay(current: float, initial: float) -> float:
    return min(PANEL_RETRY_MAX_SECONDS, max(initial, current * 2))


def _noop_render() -> bytes:
    return b""


class _NoopSender:
    def send(self, png_bytes: bytes) -> None:
        pass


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
    feedback_dir: Path | None = None,
    providers_state_path: Path | None = None,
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
    provider_manager = ProviderManager(registry, state_path=providers_state_path) if providers_state_path else None
    if event_recorder is not None:
        registry.subscribe(event_recorder)
    source_specs = sources if sources is not None else (
        [*BUILTIN_SOURCES, DeviceWeatherSource()] if BUILTIN_SOURCES else []
    )
    device_weather = next((source for source in source_specs if isinstance(source, DeviceWeatherSource)), None)

    def sync_device_weather() -> None:
        if device_weather is None:
            return
        # The active saved scene drives runtime demand. The selected draft
        # also drives demand while a user configures its Automatic widget.
        relevant = (display.displayed_scene(), store.scene) if clients else (display.displayed_scene(),)
        visible_regions = (scene.regions[index] for scene in relevant for index in LAYOUT_REGIONS[scene.layout])
        demand = any(region is not None and region.widget == "weather" and region.settings.get("template") == "Automatic"
                     for region in visible_regions)
        if device_weather.set_demand(demand):
            if not demand:
                registry.ingest(event_from_dict({
                    "source_id": device_weather.source_id, "kind": "unavailable", "payload": {},
                }, now=registry.clock()))
            event = app.state.source_wake_events.get(device_weather.source_id)
            if event is not None:
                event.set()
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
            if device_weather is not None:
                device_weather.reload_settings()
                sync_device_weather()
            sources_task = asyncio.create_task(
                run_sources(registry, source_specs, sleep=source_sleep, wake_events=app.state.source_wake_events)
            )
        if provider_manager is not None:
            await provider_manager.reload()
        try:
            yield
        finally:
            if provider_manager is not None:
                await provider_manager.stop()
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
            await editor.shutdown(shutdown_grace_seconds)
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
    app.state.providers = provider_manager

    last_render_error: dict | None = None

    # Browser-only renders, each apart from the sender, the live loop and the
    # render accounting above. `editor_frame_hook(markup, width, height)`
    # draws them; None disables all three.
    editor = EditorPreview(
        store=store, registry=registry, frame_hook=editor_frame_hook,
        render_lock=render_lock, clients=clients, timer_views=lambda slot: timer_views(slot),
    )
    app.state.editor_initializing = editor.initializing
    scene_thumbnails = thumbnails.SceneThumbnails(
        store=store, registry=registry, frame_hook=editor_frame_hook, render_lock=render_lock,
        on_rendered=lambda: web.broadcast_safe(
            {"sceneSlots": scene_slots_payload()}, list(clients), clients
        ),
    )
    widget_thumbnails = thumbnails.WidgetThumbnails(registry=registry, frame_hook=editor_frame_hook)
    previews = state_previews.StatePreviews(
        store=store, frame_hook=editor_frame_hook, render_lock=render_lock,
    )
    overlays = Overlays(display, registry, timers)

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
        markup = compose_canvas_html(scene, render_context(scene), overlays.html(scene))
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
                    await web.broadcast_safe({"device": dict(device_status)}, list(clients), clients)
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
            await web.broadcast_safe({"device": dict(device_status)}, list(clients), clients)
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
            await web.broadcast_safe({"device": dict(device_status)}, list(clients), clients)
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
            await web.broadcast_safe({"device": dict(device_status)}, list(clients), clients)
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
            await web.broadcast_safe({"device": dict(device_status)}, list(clients), clients)
        except Exception:
            _schedule_panel_retry()
            device_status.update(
                state="retrying", message="Panel send failed; retrying in the background",
                code="send_failed",
            )
            logger.exception("panel send failed; continuing to serve websocket clients")
            await web.broadcast_safe({"device": dict(device_status)}, list(clients), clients)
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

    def timer_configs() -> dict:
        """Every key that holds a timer widget in a saved scene, across all
        four slots. A draft never creates, resets, or removes a live timer."""
        configs = {}
        for slot in range(1, NUM_SLOTS + 1):
            scene = store.slots_scene(slot)
            for index in LAYOUT_REGIONS.get(scene.layout, ()):
                region = scene.regions[index]
                if region is not None and region.widget == "timer":
                    configs[f"{slot}:{index}"] = timer_config(region.settings)
        return configs

    def timer_views(slot: int) -> dict:
        """Region index -> view for the saved scene of `slot`."""
        scene = store.slots_scene(slot)
        views = {}
        for index in LAYOUT_REGIONS.get(scene.layout, ()):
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
            now=registry.clock(), sources=registry.render_snapshots(), timers=timer_views(slot)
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

    def scene_slots_payload() -> dict:
        return scene_thumbnails.slots_payload()

    async def broadcast_draft_state() -> None:
        """The selected draft's state, with no frame: edits, Save, Discard
        and selection never publish pixels, touch video, or pause rules."""
        await web.broadcast_safe(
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
        await web.broadcast_safe(payload, list(clients), clients, timeout=0.03 if live_preview else None)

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
        editor.initializing.discard(websocket)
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
            sync_device_weather()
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
            editor.request(refresh=True)
            elapsed = asyncio.get_running_loop().time() - started_at
            if elapsed > scene_tick_seconds:
                logger.warning(
                    "scene render took %.3fs, longer than the %.3fs tick",
                    elapsed,
                    scene_tick_seconds,
                )
            await asyncio.sleep(max(0.0, scene_tick_seconds - elapsed))

    asset_routes.add_routes(app)
    source_routes.add_routes(app, registry=registry, rules=rules, rule_warnings=rule_warnings)
    if provider_manager is not None:
        provider_routes.add_routes(app, provider_manager)
    thumbnails.add_routes(app, scene_thumbnails, widget_thumbnails)
    state_previews.add_routes(app, previews)
    feedback.add_routes(app, feedback_dir=feedback_dir or data_dir() / "feedback")

    @app.post("/video-source")
    async def video_source(request: Request, file: UploadFile = File(...)):
        """Stage and prime one local clip before exposing it to Play."""
        web.require_loopback(request, detail="video staging is loopback-only")
        web.require_browser_origin(request)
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
        web.require_loopback(request, detail="video readiness is loopback-only")
        web.require_browser_origin(request)
        return decoder_readiness()

    @app.post("/video-cancel")
    def cancel_video_selection(request: Request):
        """Discard the pending or staged pick without changing the scene."""
        web.require_loopback(request, detail="video selection is loopback-only")
        web.require_browser_origin(request)
        nonlocal video_probe_stream
        if video_probe_stream is not None:
            video_probe_stream.close()
            video_probe_stream = None
        staging.clear()
        return {"cancelled": True}

    @app.get("/why")
    def get_why(request: Request) -> dict:
        """The "why is this showing?" answer: the live decision trace, the
        ws display dict, and per-region source state for the displayed
        scene. Loopback only. Deciding is not rendering: no frame is drawn."""
        web.require_loopback(request)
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
        return compose_canvas_html(scene, render_context(scene), overlays.html(scene))

    @app.get("/api/status")
    def status_endpoint() -> dict:
        return {"live": live_status()}

    @app.get("/widget-specs")
    def widget_specs_endpoint() -> dict:
        """Per-widget settings schemas for the Console's inspector form."""
        return widget_specs_payload()

    # --- Websocket ops ---
    #
    # One handler per op type. A handler that rejects its op replies to that
    # socket only; an accepted op broadcasts state to every client and, when
    # the displayed output may have changed, renders and publishes a frame.

    async def reply_error(websocket: WebSocket, op_type, message: str) -> None:
        await websocket.send_json({"error": message, "op": op_type})

    async def republish(*, video: dict | None = None) -> None:
        """Render the displayed scene now and publish it, under the render
        lock so it can never interleave with another render or video start."""
        async def operation():
            frame = await render_current_frame(render_display_frame)
            if video is None:
                await publish_frame(frame, frame_mime(frame))
            else:
                await publish_frame(frame, frame_mime(frame), video=video)

        await run_locked(operation)

    async def op_connection_ping(websocket: WebSocket, op: dict) -> None:
        nonce = op.get("nonce")
        if isinstance(nonce, str) and len(nonce) <= 80:
            await websocket.send_json({"type": "connectionPong", "nonce": nonce})

    async def op_normal_transaction(websocket: WebSocket, op: dict) -> None:
        """normalCommit and normalUndo: the Open canvas transactions."""
        op_type = op.get("type")
        op_id = op.get("opId")

        async def reply_state(error: str, code: str) -> None:
            payload = normal_state_payload()
            payload.update({"error": error, "code": code, "op": op_type, "opId": op_id})
            await websocket.send_json(payload)

        try:
            # The transaction is synchronous and short: the lock is released
            # before any render or media work starts.
            async with mutation_lock:
                if op_type == "normalCommit":
                    result = normal_editor.commit(op)
                else:
                    result = normal_editor.undo(op)
        except NormalConflict as exc:
            await reply_state(str(exc), exc.code)
            return
        except InvalidOpError as exc:
            await reply_state(str(exc), "invalid-op")
            return
        except OSError:
            logger.exception("normal composition persistence failed")
            await reply_state(
                "Could not save the change. The previous scene is still in place.",
                "persistence-failed",
            )
            return
        if result.get("duplicate") or result.get("noop"):
            # A repeat or no-op only needs a reply to its caller.
            payload = normal_state_payload()
            payload.update(result)
            await websocket.send_json(payload)
            return
        display.displayed_scene()
        payload = normal_state_payload()
        payload.update(result)
        await web.broadcast_safe(payload, list(clients), clients)
        editor.request()
        if not video_is_active():
            await render_committed(result["revision"])

    async def op_save_scene(websocket: WebSocket, op: dict) -> None:
        # Writes the selected slot once. If that slot is on display, its
        # saved content reaches Live through the normal render path; video
        # keeps playing.
        try:
            store.save_now()
        except OSError:
            logger.exception("legacy scene save failed")
            await reply_error(websocket, "saveScene", "Could not save the scene. Your changes are still in the draft.")
            return
        normal_editor.clear_history()
        await broadcast_draft_state()
        editor.request()

    async def op_save_scene_to_slot(websocket: WebSocket, op: dict) -> None:
        try:
            store.save_to_slot(op.get("slot"))
        except InvalidOpError as exc:
            await reply_error(websocket, op.get("type"), str(exc))
            return
        except OSError:
            logger.exception("legacy slot save failed")
            await reply_error(websocket, "saveSceneToSlot", "Could not save the scene. Your changes are still in the draft.")
            return
        normal_editor.clear_history()
        await web.broadcast_safe(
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

    async def op_select_scene_slot(websocket: WebSocket, op: dict) -> None:
        # Editor-only: no Live render, no send, no video or override change,
        # no fallback change, no slots.json write. The editor preview follows
        # the new selection.
        try:
            store.select_slot(op.get("slot"))
        except InvalidOpError as exc:
            await reply_error(websocket, op.get("type"), str(exc))
            return
        normal_editor.clear_history()
        await broadcast_draft_state()
        editor.request()

    async def op_set_fallback_slot(websocket: WebSocket, op: dict) -> None:
        active_before = store.active_slot
        try:
            store.set_fallback(op.get("slot"))
        except InvalidOpError as exc:
            await reply_error(websocket, op.get("type"), str(exc))
            return
        if store.active_slot != active_before:
            normal_editor.mark_advanced_fallback_change()
        display.displayed_scene()
        fallback_wins = display.trace()["tier"] == TIER_ACTIVE_SLOT
        if fallback_wins and not video_is_active():
            await republish()
        else:
            await web.broadcast_safe(
                {"sceneSlots": scene_slots_payload(), "display": display_payload()},
                list(clients),
                clients,
            )

    async def op_switch_scene_slot(websocket: WebSocket, op: dict) -> None:
        try:
            store.switch_slot(op.get("slot"))
        except InvalidOpError as exc:
            await reply_error(websocket, op.get("type"), str(exc))
            return
        normal_editor.clear_history()
        normal_editor.bump_epoch()
        # Legacy select-and-fallback. Selection never stops video; Live
        # re-renders only when the new fallback wins and no video owns the
        # stream.
        display.displayed_scene()
        fallback_wins = display.trace()["tier"] == TIER_ACTIVE_SLOT
        if fallback_wins and not video_is_active():
            await republish()
        else:
            await web.broadcast_safe(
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
        editor.request()

    async def op_show_slot(websocket: WebSocket, op: dict) -> None:
        try:
            display.show_slot(op.get("slot"))
        except InvalidOpError as exc:
            await reply_error(websocket, op.get("type"), str(exc))
            return
        normal_editor.bump_epoch()
        # The override is not a scene edit: no save/discard side effects and
        # no stop_video. While video is inactive the locked render+publish
        # makes the pin immediate; while it plays, the tick is paused, so only
        # the payload updates now and the pinned scene renders when video
        # stops.
        if video_is_active():
            await web.broadcast_safe({"display": display_payload()}, list(clients), clients)
        else:
            await republish()

    async def op_resume_automation(websocket: WebSocket, op: dict) -> None:
        normal_editor.bump_epoch()
        display.resume_automation()
        if video_is_active():
            await web.broadcast_safe({"display": display_payload()}, list(clients), clients)
        else:
            await republish()

    async def op_discard_scene(websocket: WebSocket, op: dict) -> None:
        # The draft reverts to the selected slot's saved scene. Live never
        # showed the draft, so nothing renders and video is untouched.
        store.discard()
        normal_editor.clear_history()
        await broadcast_draft_state()
        editor.request()

    async def op_start_video(websocket: WebSocket, op: dict) -> None:
        normal_editor.bump_epoch()
        try:
            staged = staging.resolve(op.get("media_id"))
        except MediaStagingError as exc:
            await websocket.send_json({"error": str(exc)})
            return

        # Playback must not begin while a render is in flight, so it takes
        # the same lock the render sites do.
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
            await web.broadcast_safe(
                {"video": {"state": "starting", "filename": staged.filename, "fps": MAX_VIDEO_FPS}},
                list(clients),
                clients,
            )

        await run_locked(start_video)

    async def op_stop_video(websocket: WebSocket, op: dict) -> None:
        normal_editor.bump_epoch()
        await stop_video()
        await republish(video={"state": "stopped"})

    async def op_set_display_setting(websocket: WebSocket, op: dict) -> None:
        normal_editor.bump_epoch()
        # The alert switches: applied live, then persisted so a restart keeps
        # them.
        try:
            display.set_setting(op.get("key"), op.get("value"))
        except InvalidOpError as exc:
            await reply_error(websocket, "setDisplaySetting", str(exc))
            return
        if settings_path is not None:
            try:
                save_settings(settings_path, display.settings)
            except OSError:
                logger.exception("could not save settings.json; the change holds until restart")
        await republish()

    async def op_timer_control(websocket: WebSocket, op: dict) -> None:
        # Runtime state like dismissInterrupt (U23): never a scene edit, never
        # dirties the draft, never stops video.
        index = op.get("region")
        action = op.get("action")
        # Saved timer of the selected slot only: an unsaved new timer is not
        # controllable, and a draft never mutates it.
        saved = store.slots_scene(store.selected_slot)
        live = LAYOUT_REGIONS.get(saved.layout, ())
        region = saved.regions[index] if type(index) is int and index in live else None
        if region is None or region.widget != "timer":
            await reply_error(websocket, "timerControl", f"region {index!r} is not a timer")
            return
        if action not in TIMER_ACTIONS:
            await reply_error(websocket, "timerControl", f"unknown timer action {action!r}")
            return
        timers.sync(timer_configs())
        timers.control(f"{store.selected_slot}:{index}", action, timer_config(region.settings))
        editor.request()
        if video_is_active():
            await web.broadcast_safe(
                {"timers": timers_payload(), "display": display_payload()},
                list(clients),
                clients,
            )
        else:
            await republish()

    async def op_dismiss_interrupt(websocket: WebSocket, op: dict) -> None:
        normal_editor.bump_epoch()
        try:
            display.dismiss(op.get("source"))
        except InvalidOpError as exc:
            await reply_error(websocket, "dismissInterrupt", str(exc))
            return
        await republish()

    async def op_edit_draft(websocket: WebSocket, op: dict) -> None:
        """Every other op is a draft edit (`studio.ops.apply_op`)."""
        try:
            store.apply(op)
        except InvalidOpError as exc:
            await reply_error(websocket, op.get("type"), str(exc))
            return
        normal_editor.clear_history()
        # An ordinary edit changes the selected draft only: no frame reaches
        # the sender, video keeps playing, automation runs on.
        await broadcast_draft_state()
        editor.request()

    op_handlers = {
        "connectionPing": op_connection_ping,
        "normalCommit": op_normal_transaction,
        "normalUndo": op_normal_transaction,
        "saveScene": op_save_scene,
        "saveSceneToSlot": op_save_scene_to_slot,
        "selectSceneSlot": op_select_scene_slot,
        "setFallbackSlot": op_set_fallback_slot,
        "switchSceneSlot": op_switch_scene_slot,
        "showSlot": op_show_slot,
        "resumeAutomation": op_resume_automation,
        "discardScene": op_discard_scene,
        "startVideo": op_start_video,
        "stopVideo": op_stop_video,
        "setDisplaySetting": op_set_display_setting,
        "timerControl": op_timer_control,
        "dismissInterrupt": op_dismiss_interrupt,
    }

    @app.websocket("/ws")
    async def ws_endpoint(websocket: WebSocket) -> None:
        if not web.browser_origin_allowed(websocket.headers):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        # Editor previews reach this socket inside its initial payload, never
        # as a broadcast that could arrive before it.
        editor.initializing.add(websocket)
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
            sent_editor = await editor.current() if editor.enabled else None
            # Decide once here so the display key describes the frame just
            # rendered, whatever the injected render hook itself evaluates.
            display.displayed_scene()
            initial_payload = {
                "scene": store.scene.to_dict(),
                "dirty": store.dirty,
                "sceneSlots": scene_slots_payload(),
                "preview_b64": base64.b64encode(initial_png).decode() if initial_png is not None else None,
                "preview_mime": frame_mime(initial_png),
                "video": video_state_payload(),
                "device": dict(device_status),
                "live": live_status(),
                "display": display_payload(),
                "timers": timers_payload(),
                "compositionRevision": store.revision,
                "history": normal_editor.history_payload(),
            }
            if sent_editor is not None:
                initial_payload.update(editor_fields(sent_editor))
            await web.broadcast_safe(initial_payload, [websocket], clients)
            ready = True
        finally:
            editor.initializing.discard(websocket)
            if not ready:
                await disconnect_client(websocket)
        # A preview finished while this payload was in flight skipped this
        # socket: hand it the newer one.
        if (
            editor.enabled
            and websocket in clients
            and editor.is_current()
            and editor.result is not sent_editor
        ):
            await web.broadcast_safe(editor_fields(editor.result), [websocket], clients)

        try:
            while True:
                op = await websocket.receive_json()
                if not isinstance(op, dict):
                    # A non-object message would otherwise end this socket's loop.
                    continue
                handler = op_handlers.get(op.get("type"), op_edit_draft)
                await handler(websocket, op)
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

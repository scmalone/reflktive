"""Coverage for the periodic scene re-render.

Before this existed, `server.py` rendered only on websocket connect and on
scene edits, so every live widget froze at whatever moment it was first drawn.
The clock was recorded as "updates once per second" and observed on the panel
stuck at one time for over ten minutes.

The tick has to hold three properties at once, and each is a separate test
below: it must actually fire unprompted, it must stay out of the way while
video owns the frame stream, and it must never stack renders when a render
takes longer than the interval.
"""
import asyncio
import io
import threading
import time

import pytest

from fastapi.testclient import TestClient

from studio.media import MediaStaging
from studio.server import create_app
from studio.store import SceneStore
from studio.video import VideoError


class CountingRenderer:
    def __init__(self, delay: float = 0.0):
        self.calls = 0
        self.delay = delay
        self.concurrent = 0
        self.max_concurrent = 0

    def __call__(self) -> bytes:
        self.concurrent += 1
        self.max_concurrent = max(self.max_concurrent, self.concurrent)
        try:
            if self.delay:
                time.sleep(self.delay)
            self.calls += 1
            return b"fake-png-%d" % self.calls
        finally:
            self.concurrent -= 1


class FakeSender:
    def __init__(self):
        self.sent = []

    def send(self, png_bytes: bytes) -> None:
        self.sent.append(png_bytes)


def make_app(tmp_path, renderer, *, tick=0.02, stream_factory=None, sender=None, grace=None):
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    sender = sender or FakeSender()
    app = create_app(
        store,
        render_hook=renderer,
        frame_sender=sender,
        media_staging=MediaStaging(root=tmp_path / "staged"),
        scene_tick_seconds=tick,
        **({"video_stream_factory": stream_factory} if stream_factory else {}),
        **({"shutdown_grace_seconds": grace} if grace is not None else {}),
    )
    return app, sender


def test_tick_redraws_the_scene_without_any_client_op(tmp_path):
    """The frozen-clock defect: nothing was re-rendering on its own."""
    renderer = CountingRenderer()
    app, sender = make_app(tmp_path, renderer)

    with TestClient(app, base_url="http://127.0.0.1"):
        time.sleep(0.3)
        calls = renderer.calls

    assert calls > 3, f"expected repeated unprompted renders, got {calls}"
    assert len(sender.sent) > 3, "the panel must receive the redrawn frames too"


def test_tick_runs_without_any_browser_client(tmp_path):
    """The panel is an output in its own right.

    A closed browser tab must not freeze the glass, so the tick is tied to the
    app's lifespan rather than to the websocket client list.
    """
    renderer = CountingRenderer()
    app, sender = make_app(tmp_path, renderer)

    with TestClient(app, base_url="http://127.0.0.1"):
        time.sleep(0.2)

    assert renderer.calls > 2
    assert len(sender.sent) > 2


def test_tick_stops_when_the_app_shuts_down(tmp_path):
    renderer = CountingRenderer()
    app, _ = make_app(tmp_path, renderer)

    with TestClient(app, base_url="http://127.0.0.1"):
        time.sleep(0.1)
    settled = renderer.calls
    time.sleep(0.15)

    assert renderer.calls == settled, "the tick outlived the app's lifespan"


def test_tick_does_not_render_while_video_is_playing(tmp_path):
    """Video owns the frame stream; a competing scene render would interleave
    a PNG into the JPEG sequence and fight for the single render worker."""

    class ForeverStream:
        def __init__(self, *args, **kwargs):
            self.closed = False

        def next_frame(self) -> bytes:
            time.sleep(0.005)
            return b"\xff\xd8jpeg\xff\xd9"

        def close(self) -> None:
            self.closed = True

    renderer = CountingRenderer()
    app, _ = make_app(tmp_path, renderer, stream_factory=lambda *a, **k: ForeverStream())

    with TestClient(app, base_url="http://127.0.0.1") as client:
        import io

        upload = client.post(
            "/video-source",
            files={"file": ("clip.mov", io.BytesIO(b"video-bytes"), "video/quicktime")},
        )
        media_id = upload.json()["media_id"]
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            ws.receive_json()  # initial frame
            ws.send_json({"type": "startVideo", "media_id": media_id})
            time.sleep(0.05)
            during = renderer.calls
            time.sleep(0.2)
            assert renderer.calls == during, "the tick rendered while video was playing"
            assert during > 0, "guard is vacuous if nothing ever rendered"


def test_an_edit_render_never_overlaps_a_tick_render(tmp_path):
    """`render_lock` has to serialize renders across *different* call sites.

    Its predecessor asserted the same thing about the tick alone, which the
    tick's own `while` loop guarantees by control flow — that test passed with
    the lock deleted, so it tested nothing. Two sites competing is the case the
    lock exists for: the renderer is a single worker, and two frames in flight
    also means an edit's PNG can be overtaken by a tick's.

    A websocket closing mid-render must not release the lock until the render
    worker has finished. The lock must guard the work, not only the coroutine
    awaiting it.
    """
    renderer = CountingRenderer(delay=0.08)
    app, _ = make_app(tmp_path, renderer, tick=0.01)

    with TestClient(app, base_url="http://127.0.0.1") as client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            ws.receive_json()  # initial frame
            for percent in (40, 55, 60, 45):
                ws.send_json({"type": "setSplitPercent", "percent": percent})
                time.sleep(0.05)

    assert renderer.max_concurrent == 1, (
        f"renders overlapped (max concurrent {renderer.max_concurrent}); "
        "the tick and an edit must not both hold the render worker"
    )


class ForeverStream:
    """A video source that never runs out, so playback stays active for the
    whole window a test is measuring."""

    def __init__(self, *args, **kwargs):
        self.closed = False

    def next_frame(self) -> bytes:
        time.sleep(0.005)
        return b"\xff\xd8jpeg\xff\xd9"

    def close(self) -> None:
        self.closed = True


def _stage_clip(client) -> str:
    upload = client.post(
        "/video-source",
        files={"file": ("clip.mov", io.BytesIO(b"video-bytes"), "video/quicktime")},
    )
    return upload.json()["media_id"]


def test_no_scene_png_reaches_the_panel_once_video_starts_mid_render(tmp_path):
    """The race the blind review found in `a317272`.

    `scene_tick` checked `video_is_active()` before dispatching the render and
    again after taking the lock, but never after the render itself returned —
    and `startVideo` took no lock at all. So playback beginning *inside* a
    render window still let the finished scene PNG land in the middle of the
    JPEG stream, on the browser and on the glass. Steady-state guards miss
    this because they only sample once playback has already settled.
    """
    renderer = CountingRenderer(delay=0.1)
    streams = []

    def make_stream(*a, **k):
        stream = ForeverStream()
        streams.append(stream)
        return stream

    app, sender = make_app(tmp_path, renderer, tick=0.01, stream_factory=make_stream)

    with TestClient(app, base_url="http://127.0.0.1") as client:
        media_id = _stage_clip(client)
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            ws.receive_json()  # initial frame
            time.sleep(0.05)  # land the request inside a tick render
            ws.send_json({"type": "startVideo", "media_id": media_id})
            time.sleep(0.4)
            # Snapshot while playback is still owning the stream, so frames
            # sent after the websocket closes and `stop_video` runs (a
            # legitimate post-playback scene render, not the race this test
            # names) are excluded from the window this assertion inspects.
            snapshot = list(sender.sent)
            assert streams and not streams[-1].closed, (
                "video stream already closed at the snapshot; this window no "
                "longer covers the playback period the race requires"
            )

    jpeg_positions = [i for i, f in enumerate(snapshot) if f.startswith(b"\xff\xd8")]
    assert jpeg_positions, "video never reached the sender; this test proves nothing"
    stale = [f for f in snapshot[jpeg_positions[0]:] if f.startswith(b"fake-png")]
    assert not stale, f"{len(stale)} scene PNG(s) reached the panel after video began"


class SlowSender:
    """A panel sender that takes a realistic amount of time to round-trip an
    acknowledgment from the helper subprocess."""

    def __init__(self, delay: float):
        self.delay = delay
        self.sent = []

    def send(self, png_bytes: bytes) -> None:
        time.sleep(self.delay)
        self.sent.append(png_bytes)


class RecoveringSender:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.sent = []
        self.closed = 0

    def send(self, png_bytes: bytes) -> None:
        self.started.set()
        self.release.wait(timeout=2)
        if not self.release.is_set():
            raise RuntimeError("send remained blocked")
        self.sent.append(png_bytes)

    def close(self) -> None:
        self.closed += 1
        self.release.set()


def test_a_slow_panel_send_does_not_stall_the_event_loop(tmp_path):
    """`frame_sender.send()` blocks on an acknowledgment from a subprocess.

    Once the tick made that call on a fixed cadence for the process lifetime, a
    slow or wedged helper stopped being a per-edit annoyance and became a
    permanent stall of every websocket edit, `stopVideo`, and HTTP request.
    """
    renderer = CountingRenderer()
    app, _ = make_app(tmp_path, renderer, tick=0.01, sender=SlowSender(delay=0.5))

    with TestClient(app, base_url="http://127.0.0.1") as client:
        time.sleep(0.05)  # a send is in flight by now
        started = time.monotonic()
        response = client.get("/")
        elapsed = time.monotonic() - started

    assert response.status_code == 200
    assert elapsed < 0.25, (
        f"an HTTP request waited {elapsed:.3f}s behind a panel send; "
        "the send is blocking the event loop"
    )


def test_a_wedged_panel_send_drops_frames_instead_of_stalling_the_tick(tmp_path):
    """A send that never returns must not stop the scene from being redrawn,
    and must not stack one abandoned send thread per tick behind it."""
    sender = SlowSender(delay=1.0)
    renderer = CountingRenderer()
    app, _ = make_app(tmp_path, renderer, tick=0.01, sender=sender)

    with TestClient(app, base_url="http://127.0.0.1"):
        time.sleep(0.3)
        calls = renderer.calls

    assert calls > 3, f"the tick rendered {calls} time(s) behind a wedged send"
    assert len(sender.sent) <= 1, (
        f"{len(sender.sent)} sends completed; frames queued up behind the "
        "wedged one instead of being dropped"
    )


def test_a_timed_out_panel_send_is_aborted_and_the_next_frame_can_send(tmp_path):
    sender = RecoveringSender()
    renderer = CountingRenderer()
    app = create_app(
        SceneStore(path=tmp_path / "recovery-scene.json", schedule=lambda delay, fn: None),
        render_hook=renderer,
        frame_sender=sender,
        media_staging=MediaStaging(root=tmp_path / "recovery-staged"),
        scene_tick_seconds=0.01,
        panel_send_timeout_seconds=0.03,
        panel_send_abort_grace_seconds=0.1,
        panel_retry_initial_seconds=0.01,
    )

    async def exercise() -> None:
        async with app.router.lifespan_context(app):
            assert await asyncio.to_thread(sender.started.wait, 1)
            await asyncio.sleep(0.08)

    asyncio.run(exercise())

    assert sender.closed == 1
    assert sender.sent, "a later frame should be admitted after the timeout"


def test_failed_panel_send_backs_off_but_recovers_without_restart(tmp_path):
    class FailingSender:
        def __init__(self):
            self.calls = 0
            self.available = False
            self.sent = []

        def send(self, frame):
            self.calls += 1
            if not self.available:
                raise RuntimeError("synthetic unavailable panel")
            self.sent.append(frame)

    sender = FailingSender()
    renderer = CountingRenderer()
    app, _ = make_app(tmp_path, renderer, tick=0.01, sender=sender)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        deadline = time.monotonic() + 1
        while sender.calls == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert sender.calls == 1
        time.sleep(0.15)
        assert sender.calls == 1, "failed device was retried at frame cadence"
        assert client.get("/").status_code == 200
        assert renderer.calls > 3
        sender.available = True
        deadline = time.monotonic() + 2
        while len(sender.sent) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(sender.sent) >= 2, "retry should recover and resume cadence"


class UnabortableSender:
    """Models a 2026-09-14 reconnect-repair connect in flight: close() can no
    longer abort it (it only sets FrameSender._closed, per the Round 2 fix),
    so send() keeps running well past panel_send_timeout_seconds +
    panel_send_abort_grace_seconds. Records overlapping calls to catch a
    second send() starting while the first is still running."""

    def __init__(self, delay: float):
        self.delay = delay
        self.calls = 0
        self.concurrent = 0
        self.max_concurrent = 0

    def send(self, png_bytes: bytes) -> None:
        self.calls += 1
        self.concurrent += 1
        self.max_concurrent = max(self.max_concurrent, self.concurrent)
        try:
            time.sleep(self.delay)
        finally:
            self.concurrent -= 1

    def close(self) -> None:
        pass


def test_send_gate_stays_held_for_the_full_duration_of_an_unabortable_connect(tmp_path):
    """2026-09-14 reconnect-repair regression: server.py's `sending` gate
    used to release the moment _send_frame gave up waiting (after
    panel_send_timeout_seconds + panel_send_abort_grace_seconds), not when
    the underlying frame_sender.send() call itself finished. Once
    reconnect-repair decoupled a fresh helper's connect from close()'s lock,
    close() could no longer cut a slow connect short, so send() routinely
    outlives that short window -- and releasing the gate early let the very
    next tick admit a second, concurrent send(), which on real hardware
    meant two FrameSender reconnects racing for the same device lock
    (physically observed 2026-09-14: 'panel already owned by another
    sender', repeating forever, panel never recovered). The gate must stay
    held until send() truly returns, no matter how many ticks land in the
    meantime."""
    sender = UnabortableSender(delay=0.3)
    renderer = CountingRenderer()
    app = create_app(
        SceneStore(path=tmp_path / "unabortable-scene.json", schedule=lambda delay, fn: None),
        render_hook=renderer,
        frame_sender=sender,
        media_staging=MediaStaging(root=tmp_path / "unabortable-staged"),
        scene_tick_seconds=0.01,
        panel_send_timeout_seconds=0.02,
        panel_send_abort_grace_seconds=0.02,
    )

    async def exercise() -> None:
        async with app.router.lifespan_context(app):
            # Several ticks' worth of time, well past the old ~0.04s
            # release window but still inside the single 0.3s send().
            await asyncio.sleep(0.2)

    asyncio.run(exercise())

    assert sender.calls == 1, f"a second send() started while the first was still in flight: {sender.calls} calls"
    assert sender.max_concurrent == 1, "two sends overlapped -- the gate did not hold"


def test_app_shutdown_is_not_held_open_by_a_render_in_flight(tmp_path):
    """Cancelling the tick cannot interrupt a render already handed to the
    render worker, so an unbounded `await tick_task` turned a wedged renderer
    into a hung shutdown.

    This drives the lifespan directly rather than through `TestClient`, whose
    own teardown waits on the abandoned worker thread no matter what the app
    does — timing the client would measure the harness, not the bound.
    """
    renderer = CountingRenderer(delay=1.0)
    app, _ = make_app(tmp_path, renderer, tick=0.01, grace=0.1)

    async def exercise() -> float:
        loop = asyncio.get_running_loop()
        async with app.router.lifespan_context(app):
            await asyncio.sleep(0.05)  # a render is in flight by now
            started = loop.time()
        return loop.time() - started

    elapsed = asyncio.run(exercise())

    assert elapsed < 0.5, f"app shutdown waited {elapsed:.3f}s on an in-flight render"


def test_a_burst_of_draft_edits_does_not_slow_the_tick(tmp_path):
    """The editor preview must not delay Live: every tick lands on cadence
    while many edits arrive, and the editor renders only a bounded number of
    drafts (one in flight plus the latest), never one per edit."""
    renderer = CountingRenderer()
    stamps = []
    sender = FakeSender()
    base_call = renderer.__call__

    def stamped() -> bytes:
        stamps.append(time.monotonic())
        return base_call()

    editor_calls = []

    def slow_editor(markup, width, height):
        editor_calls.append(time.monotonic())
        time.sleep(0.15)
        return b"\x89PNG-editor"

    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    app = create_app(
        store,
        render_hook=stamped,
        frame_sender=sender,
        media_staging=MediaStaging(root=tmp_path / "staged"),
        scene_tick_seconds=0.05,
        editor_frame_hook=slow_editor,
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        with client.websocket_connect("ws://127.0.0.1/ws") as ws:
            ws.receive_json()
            ws.send_json({"type": "dropWidget", "widget": "clock", "target": "center"})
            time.sleep(0.2)
            mark = len(stamps)
            calls_before = len(editor_calls)
            for n in range(20):
                ws.send_json({"type": "setWidgetSetting", "region": 0, "key": "label", "value": f"E{n}"})
                time.sleep(0.01)
            time.sleep(0.6)
    during = stamps[mark:]
    assert len(during) >= 8, f"the tick stalled under editor load: {len(during)} renders"
    gaps = [b - a for a, b in zip(during, during[1:])]
    assert max(gaps) < 0.25, f"tick gap {max(gaps):.3f}s under editor load"
    assert len(editor_calls) - calls_before <= 6, "editor rendered more than a bounded set of drafts"

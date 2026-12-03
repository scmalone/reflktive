from __future__ import annotations
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from studio.runtime import panel_driver

logger = logging.getLogger(__name__)


class FrameSenderClosedError(RuntimeError):
    pass


@dataclass(frozen=True)
class FrameDelivery:
    submitted_frame_bytes: int
    acknowledged_at_epoch: float
    acknowledged_at_monotonic: float
    send_duration_seconds: float


_RESOLUTION_RE = re.compile(r"^RESOLUTION\s+(\d+)\s+(\d+)\s*$")

# Bounds for confirming a discarded helper's death in close() and
# _replace_process. close() runs on the asyncio event-loop thread
# (studio/server.py's _send_frame), so this wait must stay short; the total
# worst case (terminate wait + kill wait) is kept well under the 2 s
# PANEL_SEND_TIMEOUT_SECONDS send timeout so a stuck helper cannot stall the
# event loop for long.
_REAP_TERMINATE_TIMEOUT_SECONDS = 0.2
_REAP_KILL_TIMEOUT_SECONDS = 0.2

# Budget for a *fresh* helper's connect (spawn + first-line drain), separate
# from PANEL_SEND_TIMEOUT_SECONDS (studio/server.py, 2.0s), which bounds an
# already-connected helper's per-frame send. A physical sitting on
# 2026-09-14 measured a cold connect on real hardware at ~8.6s to its first
# `RESOLUTION` line (vendored TRCC boot-settle sleep plus a retried HID
# read) -- structurally impossible to fit inside 2.0s. This budget must
# comfortably clear that measurement with headroom for a slower real-world
# connect, while still being finite so a helper that never announces itself
# (not just a slow one) doesn't hang its caller's thread forever: 15.0s is
# ~1.75x the confirmed measurement.
_CONNECT_TIMEOUT_SECONDS = 15.0


def _open_fd_count() -> Optional[int]:
    """Count this process's own open file descriptors via /dev/fd.

    Diagnosis-only evidence for the suspected leaked parent-side pipe fd per
    discarded helper. Degrades to None on a platform without /dev/fd so the
    capture below can never crash a reap; this runtime is macOS-only today."""
    try:
        return len(os.listdir("/dev/fd"))
    except FileNotFoundError:
        return None


def _pipe_closed(pipe) -> Optional[bool]:
    """Read a pipe file object's .closed state, tolerating a None pipe."""
    return None if pipe is None else pipe.closed


def _log_reap_capture(proc, phase: str, path: Optional[str] = None) -> None:
    """Capture one discarded helper's process/fd state as one greppable line.

    Fixed prefix `frame-sender reap` with key=value fields, so a physical
    sitting log can isolate before/after pairs per discarded pid, e.g.:
    grep 'frame-sender reap' /private/tmp/thermalright-studio.log
    Diagnosis only: this records state, it changes nothing."""
    suffix = "" if path is None else f" path={path} returncode={proc.poll()}"
    logger.warning(
        "frame-sender reap pid=%s phase=%s stdin_closed=%s stdout_closed=%s open_fds=%s%s",
        proc.pid,
        phase,
        _pipe_closed(proc.stdin),
        _pipe_closed(proc.stdout),
        _open_fd_count(),
        suffix,
    )


class FrameSender:
    def __init__(
        self,
        device: str,
        *,
        popen_factory: Optional[Callable[..., "subprocess.Popen"]] = None,
        python_bin: str = sys.executable,
    ):
        self.device = device
        self._popen_factory = popen_factory or subprocess.Popen
        self._python_bin = python_bin
        self._state_lock = threading.Lock()
        self._generation = 0
        self._closed = False
        self._connecting = False
        self._proc = self._spawn()

    def _spawn(self):
        panel_driver()  # Reject stale/unsupported configuration before spawning.
        script = str(Path(__file__).parent / "native_panel_sender.py")
        return self._popen_factory(
            [self._python_bin, script, self.device],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )

    def read_resolution(self) -> Optional[tuple[int, int]]:
        """Read the initial helper announcement within the connection budget."""
        try:
            resolution = self._read_resolution(self._proc)
        except TimeoutError:
            logger.warning("initial panel helper did not announce its resolution in time")
            resolution = None
        if resolution is None:
            self.close()
        return resolution

    @staticmethod
    def _read_resolution(proc) -> Optional[tuple[int, int]]:
        """Read one bounded startup line. Reaping the helper unblocks an abandoned read."""
        if proc.stdout is None:
            return None
        done = threading.Event()
        line = ""

        def read() -> None:
            nonlocal line
            try:
                line = proc.stdout.readline()
            except (OSError, ValueError):
                pass
            finally:
                done.set()

        threading.Thread(target=read, daemon=True).start()
        if not done.wait(_CONNECT_TIMEOUT_SECONDS):
            raise TimeoutError("panel helper did not announce its resolution")
        match = _RESOLUTION_RE.fullmatch(line.strip())
        if match is None:
            return None
        return int(match[1]), int(match[2])

    def _connect_fresh_process(self):
        """Spawn a fresh helper and wait for its startup line, entirely off
        `self._state_lock` -- a cold connect on real hardware measures
        ~8.6s (see `_CONNECT_TIMEOUT_SECONDS`), and holding the lock across
        that used to freeze the whole asyncio event loop the moment
        `close()` (called directly on the event-loop thread by
        studio/server.py's watchdog) needed the same lock. Bounded by
        `_CONNECT_TIMEOUT_SECONDS` so a helper that never announces itself
        is reaped and reported rather than left running unbounded.

        Raises `_connecting` (under the lock) for the whole attempt and
        clears it in a `finally`, success or failure, so `close()` can
        recognize an in-flight connect and leave it alone -- only this
        method's own timeout may give up on it (see `close()`)."""
        with self._state_lock:
            self._connecting = True
        try:
            proc = self._spawn()
            try:
                resolution = self._read_resolution(proc)
            except TimeoutError:
                self._terminate_and_reap(proc)
                raise FrameSenderClosedError(
                    f"fresh helper did not connect within {_CONNECT_TIMEOUT_SECONDS:.1f}s"
                ) from None
            if resolution is None:
                self._terminate_and_reap(proc)
                raise FrameSenderClosedError("fresh helper exited or returned an invalid resolution")
            return proc
        finally:
            with self._state_lock:
                self._connecting = False

    def _terminate_and_reap(self, proc) -> None:
        """Terminate a discarded process and confirm it has actually died,
        escalating to kill() if terminate() alone doesn't produce death
        within a short, bounded wait. Without this, an abandoned helper can
        sit forever blocked reading stdin, still holding the device lock.

        Also explicitly closes the discarded process's `stdin`/`stdout`
        (tolerating them already being closed or broken) -- but only once
        its death is confirmed. Closing a pipe can block indefinitely while
        another thread is still inside a blocking readline() on it and the
        process is alive, and close() runs on the asyncio event-loop thread,
        so on the kill path an unconfirmed death leaves the pipes for GC
        rather than risked on a possibly-blocking close(). Without this
        explicit close on the confirmed paths, a parent-side pipe fd per
        discarded helper was left open until the next GC pass finalized the
        abandoned `Popen` object -- confirmed 2026-09-14 via `open_fds`
        climbing from 25 to 55 across repeated discards in a physical
        sitting. Closed only after both reap-capture log lines, so the
        "after-reap" capture still reflects the pipes' state at the moment
        death was confirmed."""
        if proc.poll() is not None:
            self._close_pipes(proc)
            return
        _log_reap_capture(proc, "before-terminate")
        proc.terminate()
        try:
            proc.wait(timeout=_REAP_TERMINATE_TIMEOUT_SECONDS)
            _log_reap_capture(proc, "after-reap", path="terminate")
            self._close_pipes(proc)
            return
        except subprocess.TimeoutExpired:
            pass
        proc.kill()
        try:
            proc.wait(timeout=_REAP_KILL_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        _log_reap_capture(proc, "after-reap", path="kill")
        if proc.poll() is None:
            # Death never confirmed, even after kill(): leave the pipes
            # alone rather than risk a blocking close() on the event-loop
            # thread. The known GC-bounded fd leak is the safer outcome
            # here (Round 2 review, Defect 2).
            return
        self._close_pipes(proc)

    @staticmethod
    def _close_pipes(proc) -> None:
        for pipe in (proc.stdin, proc.stdout):
            if pipe is None:
                continue
            try:
                pipe.close()
            except (OSError, ValueError):
                pass

    def send(self, png_bytes: bytes) -> FrameDelivery:
        started_at = time.perf_counter()
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        try:
            tmp.write(png_bytes)
            tmp.flush()
            tmp.close()
            proc, generation = self._current_process()
            for attempt in range(2):
                self._ensure_generation(generation)
                try:
                    proc.stdin.write(tmp.name + "\n")
                    proc.stdin.flush()
                    stdout = proc.stdout
                    acknowledgment = stdout.readline().strip() if stdout is not None else ""
                    if acknowledgment.startswith("OK "):
                        acknowledged_at_monotonic = time.perf_counter()
                        return FrameDelivery(
                            submitted_frame_bytes=len(png_bytes),
                            acknowledged_at_epoch=time.time(),
                            acknowledged_at_monotonic=acknowledged_at_monotonic,
                            send_duration_seconds=acknowledged_at_monotonic - started_at,
                        )
                    if attempt:
                        raise FrameSenderClosedError(
                            f"frame-sender did not acknowledge delivery: {acknowledgment or 'no response'}"
                        )
                    proc = self._replace_process(proc, generation)
                except (BrokenPipeError, ValueError) as exc:
                    # ValueError covers a racing _terminate_and_reap having
                    # closed the pipes under us ("I/O operation on closed
                    # file") -- same one-shot replace-and-retry as a broken
                    # pipe, not a generic send failure.
                    if attempt:
                        raise FrameSenderClosedError("frame-sender subprocess pipe closed after restart") from exc
                    proc = self._replace_process(proc, generation)
        finally:
            # The helper normally removes acknowledged files, but a watchdog
            # may terminate it while it is blocked on a send.
            Path(tmp.name).unlink(missing_ok=True)

    def _current_process(self):
        """Return the current (proc, generation) pair, reconnecting a fresh
        helper first if the sender is closed.

        The reconnect's spawn+drain (`_connect_fresh_process`, up to
        `_CONNECT_TIMEOUT_SECONDS`) runs entirely outside `self._state_lock`;
        only the pointer/flag swap that installs the result is locked, and
        that swap is a handful of attribute assignments -- never slow. A
        concurrent `close()` racing ahead of this (e.g. the 2.0s send
        watchdog aborting this very connect attempt) is detected by the
        generation bump `close()` performs: this discards the helper it just
        connected instead of installing it, rather than blocking on the lock
        the way the pre-fix code did.
        """
        with self._state_lock:
            if not self._closed:
                return self._proc, self._generation
            attempt_generation = self._generation
        new_proc = self._connect_fresh_process()
        with self._state_lock:
            if self._closed and self._generation == attempt_generation:
                self._proc = new_proc
                self._closed = False
                self._generation += 1
                return self._proc, self._generation
        self._terminate_and_reap(new_proc)
        raise FrameSenderClosedError("frame-sender was closed while connecting")

    def _ensure_generation(self, generation: int) -> None:
        with self._state_lock:
            if self._closed or generation != self._generation:
                raise FrameSenderClosedError("frame-sender was closed while sending")

    def _replace_process(self, proc, generation: int):
        """Replace `proc` (which just failed a write or acknowledgment) with
        a freshly connected helper, in place, without bumping `generation`
        (an in-place fixup is not an abort -- send()'s retry loop keeps
        using the same `generation` value across the replacement).

        As in `_current_process`, the slow part -- `_connect_fresh_process`
        -- runs outside `self._state_lock`; only the initial eligibility
        check and the final install are locked. If `close()` (or another
        replacement) races ahead while this connect is in progress, the
        final check catches it and the freshly connected helper is
        discarded rather than installed.
        """
        with self._state_lock:
            if self._closed or generation != self._generation:
                raise FrameSenderClosedError("frame-sender was closed while sending")
            if self._proc is not proc:
                return proc
        # The native helper holds a device lock until it exits.
        self._terminate_and_reap(proc)
        if proc.poll() is None:
            raise FrameSenderClosedError("previous helper did not release the device")
        self._ensure_generation(generation)
        new_proc = self._connect_fresh_process()
        with self._state_lock:
            if generation == self._generation and self._proc is proc:
                self._proc = new_proc
                self._closed = False
                return new_proc
        self._terminate_and_reap(new_proc)
        raise FrameSenderClosedError("frame-sender was closed while connecting")

    def close(self) -> None:
        with self._state_lock:
            if self._connecting:
                # A fresh helper's connect is in flight; only that connect's
                # own _CONNECT_TIMEOUT_SECONDS budget may give up on it.
                # studio/server.py's watchdog calls close() on every send
                # that outlives PANEL_SEND_TIMEOUT_SECONDS, so during one
                # real ~8.6s cold connect several closes land here -- and
                # bumping _generation (as below) would fail the connect's
                # install check the moment it finished, discarding every
                # attempt before it could ever complete: a non-converging
                # reconnect loop (Round 2 review, Defect 1). Setting _closed
                # is enough; the in-flight install still matches on the
                # untouched _generation and clears _closed when it lands.
                self._closed = True
                return
            self._closed = True
            self._generation += 1
            proc = self._proc
        self._terminate_and_reap(proc)

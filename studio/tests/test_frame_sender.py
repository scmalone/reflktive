import io
import itertools
import logging
import re
import subprocess
import threading
import time
import pytest
# _CONNECT_TIMEOUT_SECONDS is imported at module scope deliberately: it does
# not exist before the 2026-09-14 reconnect-repair fix, so this import alone
# makes this whole test module fail to collect (red) against that packet's
# starting commit (925380c), before any of the new tests below even run.
from studio.frame_sender import FrameSender, FrameSenderClosedError, _CONNECT_TIMEOUT_SECONDS


class FakeStdin:
    def __init__(self):
        self.written = []
        self.broken = False
        self.closed = False

    def write(self, data):
        if self.broken:
            raise BrokenPipeError("pipe closed")
        if self.closed:
            # A real closed TextIOWrapper raises ValueError ("I/O operation
            # on closed file"), not BrokenPipeError -- reachable since
            # _terminate_and_reap may close a helper's pipes while a send
            # is still mid-write on them.
            raise ValueError("I/O operation on closed file")
        self.written.append(data)

    def flush(self):
        pass

    def close(self):
        self.closed = True


class FakeStdout:
    def __init__(self, lines=None):
        self._lines = list(lines) if lines else []
        self.closed = False

    def readline(self):
        if not self._lines:
            return ""
        return self._lines.pop(0)

    def close(self):
        self.closed = True


_FAKE_PIDS = itertools.count(4000)


class FakeProcess:
    def __init__(self, stdout_lines=None):
        self.stdin = FakeStdin()
        self.stdout = FakeStdout(["OK sent\n"] if stdout_lines is None else stdout_lines)
        self.pid = next(_FAKE_PIDS)
        self.terminated = False
        self.killed = False
        self.args = None

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        # Dies immediately once terminate() (or kill()) has been called,
        # modeling a well-behaved helper.
        if self.terminated or self.killed:
            return 0
        raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout)

    def poll(self):
        if self.terminated or self.killed:
            return 0
        return None


class BlockingProcess(FakeProcess):
    def __init__(self):
        super().__init__(stdout_lines=[])
        self.started = threading.Event()
        self.released = threading.Event()

    def terminate(self):
        self.terminated = True
        self.released.set()


class ReapableProcess(FakeProcess):
    """A fake process that models a helper that ignores terminate() and only
    actually dies once kill() has also been called, so tests can assert that
    death is confirmed (waited for) rather than merely requested."""

    def __init__(self, stdout_lines=None, dies_on_terminate=False):
        super().__init__(stdout_lines=stdout_lines)
        self.killed = False
        self.dies_on_terminate = dies_on_terminate
        self.wait_calls = []

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        self.wait_calls.append(timeout)
        alive = not (self.dies_on_terminate and self.terminated) and not self.killed
        if alive:
            raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout)
        return 0

    def poll(self):
        alive = not (self.dies_on_terminate and self.terminated) and not self.killed
        return None if alive else 0


class UndyingProcess(FakeProcess):
    """A helper whose death can never be confirmed: wait() always raises
    TimeoutExpired and poll() never reports a returncode, modeling a process
    stuck in uninterruptible I/O. In this venv's CPython, closing such a
    process's pipes can block indefinitely while another thread is inside a
    blocking readline() on them, so _terminate_and_reap must leave the pipes
    alone when death was never confirmed."""

    def wait(self, timeout=None):
        raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout)

    def poll(self):
        return None


class BlockingStdout:
    def __init__(self, started, released):
        self.started = started
        self.released = released
        self.closed = False

    def readline(self):
        self.started.set()
        self.released.wait(timeout=2)
        return ""

    def close(self):
        self.closed = True


def test_send_writes_a_frame_path_line_to_subprocess_stdin(tmp_path, monkeypatch):
    fake_proc = FakeProcess()

    def fake_popen_factory(args, **kwargs):
        fake_proc.args = args
        return fake_proc

    monkeypatch.chdir(tmp_path)
    sender = FrameSender(device="0416:5302", popen_factory=fake_popen_factory)
    sender.send(b"fake-png-bytes")

    assert len(fake_proc.stdin.written) == 1
    written_line = fake_proc.stdin.written[0]
    assert written_line.endswith("\n")
    frame_path = written_line.strip()
    assert frame_path  # non-empty path was written


def test_send_returns_an_acknowledgment_receipt(tmp_path, monkeypatch):
    fake_proc = FakeProcess()

    monkeypatch.chdir(tmp_path)
    sender = FrameSender(device="0416:5302", popen_factory=lambda *args, **kwargs: fake_proc)
    receipt = sender.send(b"fake-png-bytes")

    assert receipt.submitted_frame_bytes == len(b"fake-png-bytes")
    assert receipt.acknowledged_at_epoch > 0
    assert receipt.acknowledged_at_monotonic > 0
    assert receipt.send_duration_seconds >= 0


def test_expected_resolution_is_checked_before_frame_acknowledgment(tmp_path, monkeypatch):
    fake_proc = FakeProcess(stdout_lines=["RESOLUTION 1280 480\n", "OK sent\n"])
    monkeypatch.chdir(tmp_path)
    sender = FrameSender(
        device="0416:5302",
        popen_factory=lambda *args, **kwargs: fake_proc,
        expected_resolution=(1280, 480),
        lazy_start=True,
    )

    receipt = sender.send(b"fake-png-bytes")

    assert receipt.acknowledged_at_epoch > 0
    assert len(fake_proc.stdin.written) == 1


def test_expected_resolution_mismatch_prevents_frame_send(tmp_path, monkeypatch):
    fake_proc = FakeProcess(stdout_lines=["RESOLUTION 240 320\n"])
    monkeypatch.chdir(tmp_path)
    sender = FrameSender(
        device="0416:5302",
        popen_factory=lambda *args, **kwargs: fake_proc,
        expected_resolution=(1280, 480),
        lazy_start=True,
    )

    with pytest.raises(FrameSenderClosedError, match="canvas size mismatch"):
        sender.send(b"fake-png-bytes")

    assert fake_proc.stdin.written == []
    assert fake_proc.terminated


def test_lazy_start_defers_spawn_and_keeps_slow_handshake_off_caller(tmp_path, monkeypatch):
    import time

    class SlowStdout(FakeStdout):
        def readline(self):
            time.sleep(0.05)
            return super().readline()

    fake_proc = FakeProcess(stdout_lines=["RESOLUTION 1280 480\n", "OK sent\n"])
    fake_proc.stdout = SlowStdout(["RESOLUTION 1280 480\n", "OK sent\n"])
    spawned = []

    def popen(*args, **kwargs):
        spawned.append(True)
        return fake_proc

    monkeypatch.chdir(tmp_path)
    sender = FrameSender(
        device="0416:5302", popen_factory=popen,
        expected_resolution=(1280, 480), lazy_start=True,
    )
    assert spawned == []

    receipt = sender.send(b"fake-png-bytes")

    assert receipt.acknowledged_at_epoch > 0
    assert spawned == [True]
    assert len(fake_proc.stdin.written) == 1


def test_lazy_resolution_is_cached_and_send_connected_never_reconnects(tmp_path, monkeypatch):
    fake_proc = FakeProcess(stdout_lines=["RESOLUTION 1280 480\n", "OK sent\n"])
    spawned = []

    def popen(*args, **kwargs):
        spawned.append(True)
        return fake_proc

    monkeypatch.chdir(tmp_path)
    sender = FrameSender(
        device="0416:5302", popen_factory=popen,
        expected_resolution=(1280, 480), lazy_start=True,
    )
    assert sender.connect() == (1280, 480)
    assert sender.read_resolution() == (1280, 480)
    assert sender.send_connected(b"fake-png-bytes").acknowledged_at_epoch > 0
    assert len(fake_proc.stdin.written) == 1

    sender.close()
    with pytest.raises(FrameSenderClosedError, match="not connected"):
        sender.send_connected(b"must-not-send")
    assert spawned == [True]


def test_popen_invoked_without_sudo_and_with_device(tmp_path, monkeypatch):
    fake_proc = FakeProcess()

    def fake_popen_factory(args, **kwargs):
        fake_proc.args = args
        return fake_proc

    monkeypatch.chdir(tmp_path)
    FrameSender(device="0416:5302", popen_factory=fake_popen_factory)

    assert fake_proc.args[0] != "sudo"
    assert "0416:5302" in fake_proc.args


def test_send_raises_closed_error_on_broken_pipe(tmp_path, monkeypatch):
    broken = FakeProcess(); broken.stdin.broken = True
    replacement = FakeProcess(stdout_lines=["RESOLUTION 1280 480\n", "OK sent\n"])

    processes = iter([broken, replacement])

    def fake_popen_factory(args, **kwargs):
        return next(processes)

    monkeypatch.chdir(tmp_path)
    sender = FrameSender(device="0416:5302", popen_factory=fake_popen_factory)
    sender.send(b"fake-png-bytes")
    assert replacement.stdin.written


def test_close_terminates_subprocess(tmp_path, monkeypatch):
    fake_proc = FakeProcess()

    def fake_popen_factory(args, **kwargs):
        return fake_proc

    monkeypatch.chdir(tmp_path)
    sender = FrameSender(device="0416:5302", popen_factory=fake_popen_factory)
    sender.close()
    assert fake_proc.terminated is True


def test_send_deletes_temp_file_on_broken_pipe(tmp_path, monkeypatch):
    import studio.frame_sender as frame_sender_module

    fake_proc = FakeProcess()
    fake_proc.stdin.broken = True

    def fake_popen_factory(args, **kwargs):
        return fake_proc

    # force NamedTemporaryFile to land under tmp_path so we can assert on it
    monkeypatch.setattr(frame_sender_module.tempfile, "tempdir", str(tmp_path))

    sender = FrameSender(device="0416:5302", popen_factory=fake_popen_factory)
    with pytest.raises(FrameSenderClosedError):
        sender.send(b"fake-png-bytes")

    leaked = list(tmp_path.glob("*.png"))
    assert leaked == []


def test_read_resolution_parses_resolution_line(tmp_path, monkeypatch):
    fake_proc = FakeProcess(stdout_lines=["RESOLUTION 1280 480\n"])

    def fake_popen_factory(args, **kwargs):
        return fake_proc

    monkeypatch.chdir(tmp_path)
    sender = FrameSender(device="0416:5302", popen_factory=fake_popen_factory)
    assert sender.read_resolution() == (1280, 480)


def test_read_resolution_returns_none_on_eof(tmp_path, monkeypatch):
    fake_proc = FakeProcess(stdout_lines=[])

    def fake_popen_factory(args, **kwargs):
        return fake_proc

    monkeypatch.chdir(tmp_path)
    sender = FrameSender(device="0416:5302", popen_factory=fake_popen_factory)
    assert sender.read_resolution() is None


def test_read_resolution_returns_none_on_malformed_line(tmp_path, monkeypatch):
    fake_proc = FakeProcess(stdout_lines=["not a resolution line\n"])

    def fake_popen_factory(args, **kwargs):
        return fake_proc

    monkeypatch.chdir(tmp_path)
    sender = FrameSender(device="0416:5302", popen_factory=fake_popen_factory)
    assert sender.read_resolution() is None


def test_send_restarts_and_retries_when_helper_reports_panel_failure(tmp_path):
    failed = FakeProcess(stdout_lines=["ERROR No device attached\n"])
    recovered = FakeProcess(stdout_lines=["RESOLUTION 1280 480\n", "OK sent\n"])
    processes = iter([failed, recovered])

    sender = FrameSender(device="0416:5302", popen_factory=lambda *args, **kwargs: next(processes))
    sender.send(b"fake-png-bytes")

    assert failed.stdin.written
    assert recovered.stdin.written


def test_close_aborts_a_blocked_send_without_allowing_a_late_restart(tmp_path):
    blocked = BlockingProcess()
    blocked.stdout = BlockingStdout(blocked.started, blocked.released)
    replacement = FakeProcess()
    processes = iter([blocked, replacement])

    sender = FrameSender(device="0416:5302", popen_factory=lambda *args, **kwargs: next(processes))
    error = []

    def send_frame():
        try:
            sender.send(b"fake-png-bytes")
        except Exception as exc:
            error.append(exc)

    thread = threading.Thread(target=send_frame)
    thread.start()
    assert blocked.started.wait(timeout=1)
    sender.close()
    thread.join(timeout=2)

    assert not thread.is_alive()
    assert error and isinstance(error[0], FrameSenderClosedError)
    assert not replacement.terminated


def test_send_skips_replacement_resolution_line_before_reading_ack(tmp_path):
    """Regression: a freshly-spawned replacement process's startup
    RESOLUTION line must not be misread as a failed acknowledgment."""
    failed = FakeProcess(stdout_lines=["ERROR No device attached\n"])
    replacement = FakeProcess(stdout_lines=["RESOLUTION 1280 480\n", "OK sent\n"])
    processes = iter([failed, replacement])

    sender = FrameSender(device="0416:5302", popen_factory=lambda *args, **kwargs: next(processes))
    receipt = sender.send(b"fake-png-bytes")

    assert receipt.submitted_frame_bytes == len(b"fake-png-bytes")
    assert failed.stdin.written
    # Exactly one write to the replacement: no spurious second replacement
    # was spawned because its RESOLUTION line was misread as a failed ack.
    assert len(replacement.stdin.written) == 1


def test_send_skips_resolution_line_on_reopen_after_close(tmp_path):
    """Regression: reopening via _current_process's `if self._closed` branch
    must also drain the reopened process's RESOLUTION line."""
    first = FakeProcess(stdout_lines=["OK sent\n"])
    reopened = FakeProcess(stdout_lines=["RESOLUTION 1280 480\n", "OK sent\n"])
    processes = iter([first, reopened])

    sender = FrameSender(device="0416:5302", popen_factory=lambda *args, **kwargs: next(processes))
    sender.send(b"fake-png-bytes")
    sender.close()

    receipt = sender.send(b"fake-png-bytes")

    assert receipt.submitted_frame_bytes == len(b"fake-png-bytes")
    assert len(reopened.stdin.written) == 1


def test_replace_process_terminates_and_confirms_death_of_old_process(tmp_path):
    """Regression: _replace_process must not merely drop the reference to
    the pre-replacement process; it must terminate it and confirm death,
    escalating to kill() when terminate() alone doesn't produce death."""
    stubborn = ReapableProcess(stdout_lines=["ERROR No device attached\n"], dies_on_terminate=False)
    replacement = ReapableProcess(stdout_lines=["RESOLUTION 1280 480\n", "OK sent\n"])
    processes = iter([stubborn, replacement])

    def spawn(*args, **kwargs):
        proc = next(processes)
        if proc is replacement:
            assert stubborn.poll() is not None, "old helper still holds the device lock"
        return proc

    sender = FrameSender(device="0416:5302", popen_factory=spawn)
    sender.send(b"fake-png-bytes")

    assert stubborn.terminated is True
    assert stubborn.killed is True
    assert stubborn.wait_calls  # death was actually confirmed, not just requested


def test_close_terminates_and_confirms_death_escalating_to_kill(tmp_path):
    """Regression: close() must wait for the process to die and escalate to
    kill() (plus a final wait) when terminate() alone doesn't work within a
    short bound, so an abandoned helper can't survive holding the device
    lock."""
    stubborn = ReapableProcess(dies_on_terminate=False)

    sender = FrameSender(device="0416:5302", popen_factory=lambda *args, **kwargs: stubborn)
    sender.close()

    assert stubborn.terminated is True
    assert stubborn.killed is True
    assert stubborn.wait_calls


def test_open_fd_count_returns_int_on_this_platform():
    """The capture's fd count must work as a real (non-mocked) call in the
    test environment, not just during the packet's pre-flight."""
    from studio.frame_sender import _open_fd_count

    count = _open_fd_count()
    assert isinstance(count, int)
    assert count > 0


def test_replace_process_discard_emits_before_and_after_capture(tmp_path, monkeypatch, caplog):
    """A process discarded by _replace_process is captured twice: once before
    terminate and once after the reap completes, both carrying the discarded
    pid, the pipe-closed states, and the Studio process's own fd count."""
    failed = FakeProcess(stdout_lines=["ERROR No device attached\n"])
    replacement = FakeProcess(stdout_lines=["RESOLUTION 1280 480\n", "OK sent\n"])
    processes = iter([failed, replacement])

    monkeypatch.chdir(tmp_path)
    sender = FrameSender(device="0416:5302", popen_factory=lambda *args, **kwargs: next(processes))
    with caplog.at_level(logging.INFO, logger="studio.frame_sender"):
        sender.send(b"fake-png-bytes")

    captures = [record for record in caplog.records if "frame-sender reap" in record.getMessage()]
    assert len(captures) == 2
    before_message = captures[0].getMessage()
    assert f"pid={failed.pid} phase=before-terminate" in before_message
    assert "stdin_closed=False" in before_message
    assert "stdout_closed=False" in before_message
    assert re.search(r"open_fds=\d+", before_message)
    after_message = captures[1].getMessage()
    assert f"pid={failed.pid} phase=after-reap" in after_message
    assert "stdin_closed=False" in after_message
    assert "stdout_closed=False" in after_message
    assert re.search(r"open_fds=\d+", after_message)
    assert "path=terminate" in after_message
    assert "returncode=0" in after_message


def test_close_emits_before_and_after_capture(tmp_path, monkeypatch, caplog):
    """close() captures self._proc the same way: before terminate and after
    the reap completes, under the discarded process's own pid."""
    fake_proc = FakeProcess()

    monkeypatch.chdir(tmp_path)
    sender = FrameSender(device="0416:5302", popen_factory=lambda *args, **kwargs: fake_proc)
    with caplog.at_level(logging.INFO, logger="studio.frame_sender"):
        sender.close()

    captures = [record for record in caplog.records if "frame-sender reap" in record.getMessage()]
    assert len(captures) == 2
    before_message = captures[0].getMessage()
    assert f"pid={fake_proc.pid} phase=before-terminate" in before_message
    assert "stdin_closed=False" in before_message
    assert "stdout_closed=False" in before_message
    assert re.search(r"open_fds=\d+", before_message)
    after_message = captures[1].getMessage()
    assert f"pid={fake_proc.pid} phase=after-reap" in after_message
    assert "stdin_closed=False" in after_message
    assert "stdout_closed=False" in after_message
    assert re.search(r"open_fds=\d+", after_message)
    assert "path=terminate" in after_message
    assert "returncode=0" in after_message


class SlowConnectStdout:
    """Models a fresh helper's stdout during a slow cold connect: the
    startup-line `readline()` blocks for `delay` seconds before returning,
    and sets `started` the moment it is entered so a test can synchronize on
    "the connect is now in progress" without a race."""

    def __init__(self, delay, started=None, line="RESOLUTION 1280 480\n"):
        self.delay = delay
        self.started = started or threading.Event()
        self.line = line
        self.closed = False

    def readline(self):
        self.started.set()
        time.sleep(self.delay)
        return self.line

    def close(self):
        self.closed = True


class SlowConnectThenAckStdout:
    """Models a fresh helper's stdout across one slow cold connect followed
    by a normal steady-state send: the first readline() (the startup-line
    drain) blocks for `delay` seconds before returning the RESOLUTION line,
    every later readline() (the acknowledgment) is immediate, and `started`
    is set the moment the slow read begins so a test can synchronize on
    "the connect is now in progress" without a race."""

    def __init__(self, delay, started):
        self.delay = delay
        self.started = started
        self.closed = False

    def readline(self):
        if not self.started.is_set():
            self.started.set()
            time.sleep(self.delay)
            return "RESOLUTION 1280 480\n"
        return "OK sent\n"

    def close(self):
        self.closed = True


class DelayedStartupStdout:
    """Stdout whose first (startup-announcement) line is delayed by `delay`
    seconds; every later line (the real acknowledgment) is immediate, so a
    single fake models a slow connect followed by a normal steady-state
    send."""

    def __init__(self, delay, lines):
        self.delay = delay
        self._lines = list(lines)
        self._first = True
        self.closed = False

    def readline(self):
        if self._first:
            self._first = False
            time.sleep(self.delay)
        if not self._lines:
            return ""
        return self._lines.pop(0)

    def close(self):
        self.closed = True


class RaisingCloseStdin(FakeStdin):
    """A stdin that raises when closed, modeling an already-broken pipe."""

    def close(self):
        super().close()
        raise OSError("already closed")


class RaisingCloseStdout(FakeStdout):
    """A stdout that raises when closed, modeling an already-broken pipe."""

    def close(self):
        super().close()
        raise OSError("already closed")


def _send_ignoring_closed(sender, png_bytes=b"fake-png-bytes"):
    """Call sender.send(), swallowing the expected abort error so a thread
    running this doesn't need its own try/except at every call site."""
    try:
        sender.send(png_bytes)
    except FrameSenderClosedError:
        pass


def test_close_does_not_block_on_a_slow_concurrent_connect(tmp_path):
    """The actual regression test for the event-loop-freeze bug (2026-09-14
    reconnect-repair): a fresh helper's cold connect (confirmed ~8.6s on
    real hardware) must never hold `self._state_lock`, because `close()` --
    called synchronously on the asyncio event-loop thread by
    studio/server.py's 2.0s watchdog -- needs that same lock. Before the
    fix, close() blocked for the full duration of a concurrent connect,
    freezing the entire event loop; this asserts a real wall-clock bound on
    close(), not just eventual correctness, so it cannot pass by accident."""
    initial = FakeProcess()
    slow = FakeProcess(stdout_lines=[])
    connect_started = threading.Event()
    slow.stdout = SlowConnectStdout(delay=1.0, started=connect_started)
    processes = iter([initial, slow])

    def spawn(*args, **kwargs):
        try:
            return next(processes)
        except StopIteration:
            # Closing during connect can exhaust the synthetic retry supply.
            # Model an unavailable helper rather than leaking StopIteration
            # from a worker thread unrelated to the lock-timing assertion.
            raise FrameSenderClosedError("synthetic helper unavailable") from None

    sender = FrameSender(device="0416:5302", popen_factory=spawn)
    sender.close()  # sender is now closed; the next send() must reconnect

    thread = threading.Thread(target=_send_ignoring_closed, args=(sender,))
    thread.start()
    assert connect_started.wait(timeout=1), "the slow connect never started"

    close_begun_at = time.monotonic()
    sender.close()
    close_elapsed = time.monotonic() - close_begun_at

    thread.join(timeout=3)

    assert not thread.is_alive(), "the send thread never finished"
    assert close_elapsed < 0.3, (
        f"close() took {close_elapsed:.3f}s while a 1.0s connect was in "
        "progress on another thread -- it must not block on self._state_lock"
    )


def test_a_connect_slower_than_the_send_timeout_still_succeeds(tmp_path):
    """A lazy first connection whose startup-line readline() sleeps
    significantly longer than studio/server.py's 2.0s
    PANEL_SEND_TIMEOUT_SECONDS (but under FrameSender's own connect budget)
    must still connect and deliver a frame. This proves first startup uses
    the same separately bounded handshake path as reconnects.

    Note: unlike the concurrency test above, this one is not expected to
    fail against the pre-fix code on its own terms (nothing in the old
    FrameSender ever cut a connect short at 2.0s -- that enforcement lived
    only in studio/server.py's watchdog, one layer up, and the bug was the
    lock blocking close() during a slow connect, not a timeout truncating
    it). Its collection depends on `_CONNECT_TIMEOUT_SECONDS`, which does
    not exist before this packet, so it is still red-first at the module
    level (see the import at the top of this file)."""
    slow = FakeProcess(stdout_lines=[])
    delay = 2.3
    assert delay > 2.0
    assert delay < _CONNECT_TIMEOUT_SECONDS
    slow.stdout = DelayedStartupStdout(delay=delay, lines=["RESOLUTION 1280 480\n", "OK sent\n"])
    sender = FrameSender(
        device="0416:5302", popen_factory=lambda *a, **k: slow, lazy_start=True
    )

    started_at = time.monotonic()
    receipt = sender.send(b"fake-png-bytes")
    elapsed = time.monotonic() - started_at

    assert elapsed >= delay, "test is meaningless if the connect wasn't actually slow"
    assert receipt.submitted_frame_bytes == len(b"fake-png-bytes")
    assert slow.stdin.written  # the fresh helper actually received the frame


def test_a_hung_connect_is_bounded_by_the_connect_timeout(tmp_path, monkeypatch):
    """A fresh helper that never sends its startup line at all must not hang
    its caller forever: it is bounded by `_CONNECT_TIMEOUT_SECONDS` and
    reported as closed, and the abandoned process is terminated."""
    import studio.frame_sender as frame_sender_module

    monkeypatch.setattr(frame_sender_module, "_CONNECT_TIMEOUT_SECONDS", 0.05)

    initial = FakeProcess()
    hung = FakeProcess(stdout_lines=[])
    hung.stdout = SlowConnectStdout(delay=10.0)  # far longer than the patched budget
    processes = iter([initial, hung])

    sender = FrameSender(device="0416:5302", popen_factory=lambda *a, **k: next(processes))
    sender.close()

    with pytest.raises(FrameSenderClosedError):
        sender.send(b"fake-png-bytes")

    assert hung.terminated is True


def test_terminate_and_reap_closes_stdin_and_stdout(tmp_path):
    """Regression: a discarded process's stdin/stdout were left open until
    the next GC pass, confirmed 2026-09-14 as `open_fds` climbing from 25 to
    55 across repeated discards in a physical sitting. _terminate_and_reap
    must explicitly close both."""
    fake_proc = FakeProcess()

    sender = FrameSender(device="0416:5302", popen_factory=lambda *a, **k: fake_proc)
    sender.close()

    assert fake_proc.stdin.closed is True
    assert fake_proc.stdout.closed is True


def test_terminate_and_reap_tolerates_already_broken_pipes(tmp_path):
    """Closing an already-closed/broken stdin or stdout must not raise out
    of _terminate_and_reap and prevent the process from being reaped."""
    fake_proc = FakeProcess()
    fake_proc.stdin = RaisingCloseStdin()
    fake_proc.stdout = RaisingCloseStdout(["OK sent\n"])

    sender = FrameSender(device="0416:5302", popen_factory=lambda *a, **k: fake_proc)
    sender.close()  # must not raise despite both pipes raising on close()

    assert fake_proc.terminated is True
    assert fake_proc.stdin.closed is True
    assert fake_proc.stdout.closed is True


def test_successful_send_emits_no_reap_capture(tmp_path, monkeypatch, caplog):
    """A helper that acknowledges normally never reaches the discard path, so
    it must not be captured."""
    fake_proc = FakeProcess()

    monkeypatch.chdir(tmp_path)
    sender = FrameSender(device="0416:5302", popen_factory=lambda *args, **kwargs: fake_proc)
    with caplog.at_level(logging.INFO, logger="studio.frame_sender"):
        sender.send(b"fake-png-bytes")

    assert [record for record in caplog.records if "frame-sender reap" in record.getMessage()] == []


def test_repeated_close_calls_during_one_long_connect_do_not_prevent_install(tmp_path):
    """Round 2 Defect 1 regression: studio/server.py's 2.0s watchdog calls
    close() on every send whose 2.0s elapses, so during one real ~8.6s cold
    connect several closes land while that connect is still in progress.
    Each of those closes used to bump _generation, so the connect failed its
    install check the moment it finished, every retry spawned another doomed
    helper, and no reconnect ever completed -- a non-converging loop. A
    close() landing during an in-flight connect must be a no-op for that
    connect: the helper still installs once it completes, clearing _closed
    and becoming the live process."""
    initial = FakeProcess()
    fresh = FakeProcess(stdout_lines=[])
    connect_started = threading.Event()
    fresh.stdout = SlowConnectThenAckStdout(delay=1.0, started=connect_started)
    processes = iter([initial, fresh])

    sender = FrameSender(device="0416:5302", popen_factory=lambda *a, **k: next(processes))
    sender.close()  # closed; the next send() must reconnect (the unplug cycle)

    thread = threading.Thread(target=_send_ignoring_closed, args=(sender,))
    thread.start()
    assert connect_started.wait(timeout=1), "the slow connect never started"

    sender.close()  # first watchdog tick lands mid-connect
    sender.close()  # second tick: the first's effects (if any) still in play

    thread.join(timeout=5)

    assert not thread.is_alive(), "the send thread never finished"
    assert not fresh.terminated, "the in-flight connect's helper was discarded"
    assert sender._closed is False, "the finished connect was never installed"
    assert sender._proc is fresh
    assert fresh.stdin.written, "the reconnected helper never received a frame"


def test_terminate_and_reap_does_not_close_pipes_when_death_is_unconfirmed(tmp_path):
    """Round 2 Defect 2 regression: when terminate() and kill() both fail to
    confirm death, _terminate_and_reap must NOT close the process's pipes.
    In this venv's CPython, TextIOWrapper/BufferedReader.close() can block
    indefinitely while another thread is still inside a blocking readline()
    on that pipe and the process is alive -- and close() runs on the asyncio
    event-loop thread, so an unguarded close would be a new event-loop
    freeze. The GC-bounded fd leak is the safer fallback. Companion to
    test_terminate_and_reap_closes_stdin_and_stdout, which covers the
    confirmed-death case and must keep passing unchanged."""
    undying = UndyingProcess()

    sender = FrameSender(device="0416:5302", popen_factory=lambda *a, **k: undying)
    sender.close()  # must not raise or block on the pipes

    assert undying.terminated is True
    assert undying.killed is True
    assert undying.stdin.closed is False, "pipes were closed despite unconfirmed death"
    assert undying.stdout.closed is False, "pipes were closed despite unconfirmed death"


def test_send_restarts_and_retries_when_stdin_write_raises_valueerror(tmp_path):
    """Round 2: now that _terminate_and_reap can close a discarded helper's
    pipes, a racing write() on a just-closed stdin raises ValueError ("I/O
    operation on closed file"), not BrokenPipeError. It must take the same
    one-shot replace-and-retry path as a BrokenPipeError instead of escaping
    into server.py's generic except-Exception as an ordinary send failure."""
    closed = FakeProcess()
    closed.stdin.closed = True
    replacement = FakeProcess(stdout_lines=["RESOLUTION 1280 480\n", "OK sent\n"])
    processes = iter([closed, replacement])

    sender = FrameSender(device="0416:5302", popen_factory=lambda *a, **k: next(processes))
    receipt = sender.send(b"fake-png-bytes")

    assert receipt.submitted_frame_bytes == len(b"fake-png-bytes")
    assert replacement.stdin.written


def test_rejects_retired_trcc_before_spawning(monkeypatch):
    monkeypatch.setenv("THERMALRIGHT_PANEL_DRIVER", "trcc")
    spawned = []
    with pytest.raises(ValueError, match="retired"):
        FrameSender(device="0416:5302", popen_factory=lambda *a, **k: spawned.append(a))
    assert not spawned


def test_spawns_the_native_helper_by_default(monkeypatch):
    monkeypatch.delenv("THERMALRIGHT_PANEL_DRIVER", raising=False)
    fake_proc = FakeProcess()

    def fake_popen_factory(args, **kwargs):
        fake_proc.args = args
        return fake_proc

    FrameSender(device="0416:5302", popen_factory=fake_popen_factory)

    assert fake_proc.args[1].endswith("studio/native_panel_sender.py")


def test_panel_driver_defaults_to_native_and_rejects_unknown_values(monkeypatch):
    from studio.runtime import panel_driver

    monkeypatch.delenv("THERMALRIGHT_PANEL_DRIVER", raising=False)
    assert panel_driver() == "native"
    monkeypatch.setenv("THERMALRIGHT_PANEL_DRIVER", "trcc")
    with pytest.raises(ValueError, match="retired"):
        panel_driver()
    monkeypatch.setenv("THERMALRIGHT_PANEL_DRIVER", "libusb")
    with pytest.raises(ValueError, match="libusb"):
        panel_driver()

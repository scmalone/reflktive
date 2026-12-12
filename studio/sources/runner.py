from __future__ import annotations

import asyncio
import logging

from studio.events import Event, InvalidEventError, event_from_dict

logger = logging.getLogger(__name__)

FALLBACK_INTERVAL_SECONDS = 60.0
# Covers every builtin's own bounded I/O (usage: two 20 s quota-axi calls).
# A source may declare `poll_timeout_seconds` to override it (U20).
DEFAULT_POLL_TIMEOUT_SECONDS = 60.0


class _PollRejected(Exception):
    pass


def _event_from_poll(source, result: object, *, now: float) -> Event:
    if not isinstance(result, dict):
        raise _PollRejected(
            f"poll returned {type(result).__name__}, expected a dict"
        )
    returned_id = result.get("source_id")
    if returned_id is not None and returned_id != source.source_id:
        raise _PollRejected(
            f"poll returned source_id {returned_id!r}, "
            f"expected {source.source_id!r}"
        )
    try:
        return event_from_dict(
            {**result, "source_id": source.source_id}, now=now
        )
    except InvalidEventError as exc:
        raise _PollRejected(str(exc)) from exc


def _ingest_error(registry, source_id: str, message: str) -> None:
    registry.ingest(
        Event(
            source_id=source_id,
            kind="error",
            at=registry.clock(),
            payload={"message": message},
        )
    )


async def run_sources(registry, sources, *, sleep=asyncio.sleep, wake_events=None) -> None:
    """Run every pull source on its own task so a slow, blocked, or failing
    source can never delay another source's polls. Cancelling `run_sources`
    cancels every source task."""
    for source in sources:
        registry.register(source.source_id, stale_after=source.stale_after)
        # A source that wants the live registry (e.g. the sessions
        # aggregator, which reads other sources' snapshots) gets it here.
        attach = getattr(source, "attach", None)
        if callable(attach):
            attach(registry)
    tasks = [
        asyncio.create_task(_run_one(registry, source, sleep, (wake_events or {}).get(source.source_id)))
        for source in sources
    ]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _poll_timeout(source) -> float:
    # A bad value must not end the source task: gather would then cancel
    # every other source.
    try:
        timeout = float(getattr(source, "poll_timeout_seconds", DEFAULT_POLL_TIMEOUT_SECONDS))
    except (TypeError, ValueError):
        return DEFAULT_POLL_TIMEOUT_SECONDS
    return timeout if timeout > 0 else DEFAULT_POLL_TIMEOUT_SECONDS


def _consume(task: asyncio.Future) -> None:
    # An orphaned poll may finish with an exception nobody awaits.
    if not task.cancelled():
        task.exception()


def _ingest_result(registry, source, task: asyncio.Future, generation: object) -> None:
    if generation != getattr(source, "generation", 0):
        logger.info("source %s: discarding a poll from an old configuration", source.source_id)
        return
    try:
        result = task.result()
    except Exception as exc:
        _ingest_error(registry, source.source_id, str(exc))
        return
    try:
        event = _event_from_poll(source, result, now=registry.clock())
    except _PollRejected as exc:
        _ingest_error(registry, source.source_id, str(exc))
    else:
        registry.ingest(event)


async def _run_one(registry, source, sleep, wake_event=None) -> None:
    # A poll that outlives its timeout keeps running in its thread (threads
    # cannot be cancelled). It stays `in_flight` and no new poll starts until
    # it finishes, so a permanently hung poll holds at most one thread.
    in_flight: asyncio.Future | None = None
    generation = getattr(source, "generation", 0)
    while True:
        started = registry.clock()
        if in_flight is not None and in_flight.done():
            logger.info("source %s: discarding a timed-out poll's late result", source.source_id)
            in_flight = None
        if in_flight is None:
            generation = getattr(source, "generation", 0)
            task = asyncio.ensure_future(asyncio.to_thread(source.poll))
            task.add_done_callback(_consume)
            timeout = _poll_timeout(source)
            done, _ = await asyncio.wait({task}, timeout=timeout)
            if task in done:
                _ingest_result(registry, source, task, generation)
            else:
                in_flight = task
                _ingest_error(registry, source.source_id, f"poll timed out after {timeout:g}s")
        try:
            delay = max(0.0, source.interval_seconds - (registry.clock() - started))
        except Exception as exc:
            # A failure outside poll must never end this task: gather would
            # then cancel every other source.
            logger.exception("source %s: bad interval_seconds", source.source_id)
            _ingest_error(registry, source.source_id, f"bad interval_seconds: {exc}")
            delay = FALLBACK_INTERVAL_SECONDS
        # Opt-in bounded sleeps keep an hourly source from waiting another
        # monotonic hour after laptop sleep. Poll and timeout ownership stay
        # in this task; no extra polling threads or network requests are added.
        wake_check = getattr(source, "wake_check_seconds", None)
        if isinstance(wake_check, (int, float)) and 0 < wake_check <= 60:
            deadline = registry.clock() + delay
            while delay > 0:
                wait_for = min(delay, wake_check)
                before_wait = registry.clock()
                if wake_event is None:
                    await sleep(wait_for)
                else:
                    if await _sleep_or_wake(sleep, wake_event, wait_for):
                        break
                if getattr(source, "resample_on_wake", False) and registry.clock() - before_wait > wait_for + 10:
                    break
                delay = max(0.0, deadline - registry.clock())
        else:
            if wake_event is None:
                await sleep(delay)
            else:
                await _sleep_or_wake(sleep, wake_event, delay)


async def _sleep_or_wake(sleep, wake_event: asyncio.Event, delay: float) -> bool:
    if wake_event.is_set():
        wake_event.clear()
        return True
    sleeper = asyncio.create_task(sleep(delay))
    wake = asyncio.create_task(wake_event.wait())
    done, pending = await asyncio.wait({sleeper, wake}, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    if wake in done and wake_event.is_set():
        wake_event.clear()
        return True
    return False

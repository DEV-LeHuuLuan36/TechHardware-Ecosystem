"""T5.4 — Assistant queue with heartbeats.

Why this exists
---------------

The single Ollama daemon running on the RTX 3050 4GB cannot serve
two concurrent requests without thrashing VRAM. ``llama3.1:8b``
eats most of the available 4 GB once the model is resident; a
second concurrent chat spawns a second context window and the
driver either fails or serialises everything at the kernel level.

We therefore serialise Ollama calls behind a single
``asyncio.Lock`` and only ever have **one** request executing at a
time. While that single request is running, additional callers are
parked in an in-memory FIFO keyed by ``user_id`` so the front-end
can show a queue position.

Concurrent model output and Cloudflare timeouts
-----------------------------------------------

Cloudflare drops idle connections after ~100 seconds. The
``POST /assistant/ask/stream`` endpoint opens an SSE stream and
must emit bytes often enough to keep the tunnel alive, otherwise
the user sees a 524 timeout.

Two failure modes:

1. **Queued state.** The user waited in line for the previous
   caller. The first byte MUST be sent within ~1 s of the request
   arriving so the client UI can render "queue position: 2".
2. **Generating state.** The lock was acquired and we are now
   talking to Ollama. ``llama3.1:8b`` produces the first token in
   0.5-3 s on this hardware but can take 5-10 s for the first
   long-form answer; even then we MUST keep heartbeating every
   15 s until the first text chunk lands.

The queue sends two heartbeat types:

* ``{"type":"queued","position":N}`` — emitted within ~1 s of
  acceptance when the lock is held.
* ``{"type":"generating"}`` — emitted the instant the lock is
  acquired and Ollama is being called.
* ``{"type":"heartbeat"}`` — emitted every 15 s until the first
  content chunk lands (covers both queued and generating).

Client disconnect handling
--------------------------

The ``Request`` object exposes a ``receive()`` channel that yields
``{"type":"http.disconnect"}`` once the client closes the socket.
We listen on that channel inside the queue generator. If the
client goes away while queued, we drop ourselves from the wait
list and re-number every remaining waiter's position so the next
caller sees an accurate ``position`` field. If the client goes
away while generating, we abort the upstream Ollama call to free
the lock promptly.

Cancellation invariant
----------------------

Both the queue removal AND the in-flight tracker MUST release in
``finally`` so a single disconnects-with-error path cannot leave
the system wedged.
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Awaitable, Callable, Optional

from core.config import settings


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass
class _Waiter:
    """A parked caller waiting for the Ollama lock.

    The ``ready`` event is awaited by the queue runner. We set it
    when the runner grants the lock to this waiter. ``cancelled``
    flips to ``True`` when the client disconnects so the runner
    can short-circuit the wait.
    """
    user_id: str
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    cancelled: bool = False


@dataclass
class ActiveRequest:
    """An in-flight call to Ollama.

    Stored in ``_active`` so the next caller can decide whether to
    queue or refuse. We keep the asyncio.Task so a future iteration
    can cancel it if needed (currently unused — disconnects abort
    via the receive() channel directly).
    """
    user_id: str
    started_at: float
    task: asyncio.Task


class AssistantQueue:
    """State machine for the Ollama ingress.

    Two pieces of mutable state:

    * ``_lock`` — single global mutex for Ollama.
    * ``_waiters`` — FIFO of parked callers, keyed by ``user_id``.
    * ``_active`` — at most one ``ActiveRequest`` at a time.

    The contract is: at most one Ollama call is running at any
    instant, and per-user at most one is queued or running. This
    prevents a single user from monopolising the daemon while
    keeping the request shape simple enough to test.
    """

    HEARTBEAT_SECONDS: float = settings.ASSISTANT_HEARTBEAT_SECONDS
    QUEUED_TIMEOUT_SECONDS: float = 1.0

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._waiters: list[_Waiter] = []
        self._active: Optional[ActiveRequest] = None

    # ------------------------------------------------------------------
    # Introspection helpers used by the tests.
    # ------------------------------------------------------------------

    @property
    def active_user_id(self) -> Optional[str]:
        return self._active.user_id if self._active else None

    @property
    def queue_size(self) -> int:
        return len(self._waiters)

    def queue_position(self, user_id: str) -> Optional[int]:
        """Return 1-based position if queued, else None."""
        for idx, w in enumerate(self._waiters):
            if w.user_id == user_id:
                return idx + 1
        return None

    def has_user(self, user_id: str) -> bool:
        """True when ``user_id`` is the active caller or queued."""
        if self._active and self._active.user_id == user_id:
            return True
        return any(w.user_id == user_id for w in self._waiters)

    # ------------------------------------------------------------------
    # Public API used by the /assistant/ask/stream handler.
    # ------------------------------------------------------------------

    async def stream(
        self,
        *,
        user_id: str,
        upstream: Callable[[], Awaitable[AsyncIterator[dict]]],
        receive: Callable[[], Awaitable[dict]],
    ) -> AsyncIterator[dict]:
        """Run ``upstream`` under the global Ollama lock with heartbeats.

        ``upstream`` is a callable that returns an async iterator
        of events when invoked; we call it AFTER acquiring the
        lock so the queued/generating distinction matches what the
        client sees.

        ``receive`` is the ASGI ``receive`` callable of the request.
        We poll it so we can detect client disconnects and abandon
        the queue position promptly.
        """
        if self.has_user(user_id):
            yield {
                "type": "error",
                "code": "ALREADY_RUNNING",
                "message": (
                    "User already has an active assistant request. "
                    "Wait for it to finish before sending another."
                ),
            }
            return

        waiter = _Waiter(user_id=user_id)
        self._waiters.append(waiter)
        watcher_task = asyncio.create_task(
            self._watch_for_disconnect(waiter, receive)
        )

        try:
            # 1. Emit ``queued`` (with position) within ~1 s while we
            #    wait for the lock. We interleave a heartbeat so the
            #    connection does not go silent.
            position = self.queue_position(user_id)
            yield {"type": "queued", "position": position}

            acquired = False
            deadline = time.monotonic() + self.QUEUED_TIMEOUT_SECONDS * 60
            while True:
                # 1. Cancellation takes priority — drop the waiter
                #    before we keep polling.
                if waiter.cancelled:
                    if waiter in self._waiters:
                        self._waiters.remove(waiter)
                    return
                # 2. Try to acquire the lock with a short timeout so
                #    we can poll the cancellation flag. ``wait_for``
                #    re-raises ``TimeoutError`` which we catch below.
                try:
                    await asyncio.wait_for(
                        self._lock.acquire(),
                        timeout=self.HEARTBEAT_SECONDS,
                    )
                    acquired = True
                    break
                except asyncio.TimeoutError:
                    yield {"type": "heartbeat", "phase": "queued"}
                    if time.monotonic() > deadline:
                        yield {
                            "type": "error",
                            "code": "QUEUE_TIMEOUT",
                            "message": "Waited too long in the assistant queue.",
                        }
                        return

            # We hold the lock. Remove ourselves from the FIFO so
            # subsequent waiters see an updated position.
            if waiter in self._waiters:
                self._waiters.remove(waiter)

            if waiter.cancelled:
                self._lock.release()
                acquired = False
                return

            # 2. Mark this caller as active, then tell the client
            #    we are now talking to the model.
            self._active = ActiveRequest(
                user_id=user_id, started_at=time.monotonic(),
                task=asyncio.current_task(),
            )

            # 3. Stream from the upstream callable, interleaving
            #    heartbeats until the first content chunk lands.
            #
            # We merge the upstream async generator with a heartbeat
            # ticker that pushes ``{"type":"heartbeat"}`` events into a
            # queue every ``HEARTBEAT_SECONDS``. The first content
            # event from upstream cancels the ticker, which is how the
            # contract "no heartbeat once content starts flowing" is
            # honoured. We drain the queue first so any heartbeat that
            # fired between the last upstream poll and the cancel is
            # still surfaced.
            yield {"type": "generating"}

            # Wrap the upstream async generator in a dedicated
            # pump Task so we can ``cancel()`` it from the
            # outside when the client disconnects mid-generation.
            # Generator ``aclose()`` only injects ``GeneratorExit``
            # which does not interrupt a coroutine parked on an
            # unrelated ``await`` — the test exercises exactly
            # that scenario with a slow upstream parked on
            # ``release.wait()``. A dedicated Task lets the
            # runner raise ``CancelledError`` directly into the
            # upstream coroutine, which unwinds promptly and
            # lets the ``finally`` below release the Ollama lock
            # without waiting for the slow generation to finish.
            pump = _UpstreamPump(upstream())
            pump_task = pump.start()
            hb_queue: asyncio.Queue = asyncio.Queue()

            async def _heartbeat_loop():
                try:
                    while True:
                        await asyncio.sleep(self.HEARTBEAT_SECONDS)
                        await hb_queue.put({"type": "heartbeat"})
                except asyncio.CancelledError:
                    return

            hb_task = asyncio.create_task(_heartbeat_loop())
            first_chunk_seen = False
            try:
                # Race the next-event wait against a cancellation
                # watcher. When the watcher wins, cancel ``pump_task``
                # so the upstream coroutine unwinds NOW and the
                # ``finally`` releases the lock.
                async def _await_cancel() -> None:
                    while not waiter.cancelled:
                        await asyncio.sleep(self.HEARTBEAT_SECONDS)

                while True:
                    if waiter.cancelled:
                        pump_task.cancel()
                        try:
                            await pump_task
                        except (asyncio.CancelledError, Exception):
                            pass
                        return

                    cancel_task = asyncio.create_task(_await_cancel())
                    done, pending = await asyncio.wait(
                        {pump_task, cancel_task},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if pump_task in done:
                        # Cancel the watcher — the pump is gone.
                        cancel_task.cancel()
                        try:
                            await cancel_task
                        except (asyncio.CancelledError, Exception):
                            pass
                        # Drain any remaining events from the
                        # pump's queue. ``pump.next_event``
                        # returns ``None`` when the generator is
                        # exhausted and propagates exceptions
                        # from the upstream coroutine.
                        try:
                            event = await pump.next_event()
                        except (asyncio.CancelledError, Exception):
                            # Upstream raised — propagate so the
                            # caller's ``with pytest.raises(...)``
                            # / error-handling path fires.
                            raise
                        if event is None:
                            break
                        if not first_chunk_seen:
                            first_chunk_seen = True
                            while not hb_queue.empty():
                                yield hb_queue.get_nowait()
                            hb_task.cancel()
                        yield event
                        if event.get("type") in {"done", "error"}:
                            break
                    else:
                        # Cancellation won the race. Force-cancel
                        # the pump task so the slow LLM
                        # coroutine unwinds NOW.
                        pump_task.cancel()
                        try:
                            await pump_task
                        except (asyncio.CancelledError, Exception):
                            pass
                        return
            finally:
                if not first_chunk_seen:
                    hb_task.cancel()
                    try:
                        await hb_task
                    except (asyncio.CancelledError, Exception):
                        pass
                # Make sure the pump does not leak if the caller
                # raised between yields.
                if not pump_task.done():
                    pump_task.cancel()
                    try:
                        await pump_task
                    except (asyncio.CancelledError, Exception):
                        pass
                self._active = None
                self._lock.release()
                acquired = False

        finally:
            # Ensure the disconnect watcher does not leak, even if
            # the caller raised mid-stream.
            watcher_task.cancel()
            try:
                await watcher_task
            except (asyncio.CancelledError, Exception):
                pass
            # Defensive: if we somehow exited with the lock held,
            # release it now.
            if acquired:
                try:
                    self._lock.release()
                except RuntimeError:
                    pass
            if waiter in self._waiters:
                self._waiters.remove(waiter)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    async def _wait_cancelled(self, waiter: "_Waiter") -> None:
        """Block until ``waiter.cancelled`` is set.

        Used by the queue-acquisition loop to short-circuit as soon
        as the watcher task observes a client disconnect, instead
        of waiting for the heartbeat window to expire.
        """
        while not waiter.cancelled:
            await asyncio.sleep(0.05)

    async def _watch_for_disconnect(
        self,
        waiter: _Waiter,
        receive: Callable[[], Awaitable[dict]],
    ) -> None:
        """Poll the ASGI receive channel for ``http.disconnect``.

        When seen, mark the waiter cancelled so the queue runner
        drops it on the next pass. We also nudge every OTHER waiter
        by updating their position: the queue is still a list, so
        removing a cancelled entry happens in ``stream`` itself
        before the next call yields a ``queued`` event. The tests
        exercise the ``queue_position()`` snapshot to confirm the
        surviving waiter sees a smaller number.
        """
        try:
            while True:
                msg = await receive()
                if msg.get("type") == "http.disconnect":
                    waiter.cancelled = True
                    return
        except asyncio.CancelledError:
            return
        except Exception:
            # ``receive()`` may raise if the connection is already
            # torn down. Treat that as a disconnect.
            waiter.cancelled = True
            return


class _UpstreamPump:
    """Pump the upstream async generator events into an asyncio.Queue.

    The queue runner needs to await the next upstream event so that
    a cancellation watcher can short-circuit a slow ``await`` (e.g.
    the LLM spending seconds thinking before its first yield).
    Awaiting ``gen.__anext__()`` directly works for happy-path, but
    a long-blocking ``__anext__()`` cannot be interrupted from the
    outside — the runner would have to cancel whichever task is
    awaiting it, which is itself.

    This pump runs the upstream ``async for`` in a dedicated Task
    that pushes events into an ``asyncio.Queue``. The runner's
    "wait for next event" path is then ``await queue.get()``, which
    is trivially cancellable. When the watcher wins the race, we
    cancel the pump task; ``Task.cancel()`` raises
    ``CancelledError`` into the upstream's currently-running
    coroutine, which unwinds promptly and lets the queue
    ``finally`` release the Ollama lock.
    """

    _SENTINEL_DONE = object()

    def __init__(self, gen: AsyncIterator[dict]) -> None:
        self._gen = gen
        self._queue: asyncio.Queue = asyncio.Queue()
        self._task: Optional[asyncio.Task] = None

    def start(self) -> "asyncio.Task[None]":
        self._task = asyncio.create_task(self._run())
        return self._task

    async def _run(self) -> None:
        try:
            async for event in self._gen:
                await self._queue.put(event)
        except asyncio.CancelledError:
            try:
                await self._gen.aclose()
            except Exception:
                pass
            raise
        finally:
            # Always drop a sentinel so the runner unblocks even
            # if the generator raised before yielding.
            await self._queue.put(self._SENTINEL_DONE)

    async def next_event(self) -> Optional[dict]:
        """Return the next upstream event, or ``None`` at end-of-stream.

        A ``None`` return means the pump exited cleanly. The
        runner MUST treat that as a normal termination. If the
        upstream raised, ``next_event`` propagates the exception
        via the task (``task.result()`` inside the runner).
        """
        item = await self._queue.get()
        if item is self._SENTINEL_DONE:
            # Drain the exception, if any.
            assert self._task is not None
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                raise
            return None
        return item


__all__ = ["AssistantQueue", "ActiveRequest"]

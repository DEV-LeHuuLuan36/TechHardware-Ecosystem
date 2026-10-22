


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


    user_id: str
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    cancelled: bool = False


@dataclass
class ActiveRequest:
    """An in-flight call to Ollama."""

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

    #: Grace period for a follow-up turn that arrives right after the
    #: previous one was aborted by the client. The aborted turn needs a
    #: moment to unwind (cancel the LLM call, release the lock) before
    #: its slot frees up, and the new request must not be rejected just
    #: because it arrived during that window.
    CANCEL_GRACE_SECONDS: float = 5.0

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
        """Run the upstream call under the global Ollama lock with heartbeats."""

        if self.has_user(user_id):
            # The slot may still be held by a turn the client just
            # aborted. Wait for it to unwind instead of rejecting the
            # follow-up straight away.
            if not await self._await_slot_free(user_id):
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
                    yield {"type": "cancelled", "reason": "client_disconnected"}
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
                yield {"type": "cancelled", "reason": "client_disconnected"}
                return

            # 2. Mark this caller as active, then tell the client
            #    we are now talking to the model.
            self._active = ActiveRequest(
                user_id=user_id, started_at=time.monotonic(),
                task=asyncio.current_task(),
            )

            # 3. Stream from the upstream callable, interleaving
            #    heartbeats WHILE WE WAIT FOR THE FIRST TOKEN. Once
            #    upstream starts producing real events we stop
            #    ticking the heartbeat; tokens themselves keep the
            #    connection busy. Heartbeats must reach the client
            #    immediately (not be buffered until the first
            #    token) so the FE idle watchdog does not give up
            #    during a cold-model load that can easily take
            #    60+ seconds on a fresh daemon.
            yield {"type": "generating"}

            # Wrap the upstream async generator in a dedicated
            # Task so we can raise ``CancelledError`` directly into
            # the upstream coroutine when the client disconnects
            # mid-generation. Generator ``aclose()`` only injects
            # ``GeneratorExit`` which does not interrupt a
            # coroutine parked on an unrelated ``await`` — the
            # test exercises exactly that scenario with a slow
            # upstream parked on ``release.wait()``. A dedicated
            # Task lets the runner raise ``CancelledError``
            # directly into the upstream coroutine, which
            # unwinds promptly and lets the ``finally`` below
            # release the Ollama lock without waiting for the
            # slow generation to finish.
            pump = _UpstreamPump(upstream())
            pump_task = pump.start()

            async def _pump_wait() -> dict | None:
                """Await one event from the pump; None on EOF."""
                return await pump.next_event()

            async def _heartbeat_sleep() -> None:
                """Sleep for one heartbeat window then return.

                A single sleep, not a loop: the outer ``while True``
                re-arms the heartbeat on every iteration. We tick
                the heartbeat for the WHOLE lifetime of the
                upstream call — not just until the first chunk —
                because intermediate proxies (Cloudflare, load
                balancers, mobile carriers) can still hold SSE
                bytes during a slow model generation, and a
                periodic 8-byte ``: ping\\n\\n`` is what makes
                them flush.
                """
                await asyncio.sleep(self.HEARTBEAT_SECONDS)

            async def _await_cancel() -> None:
                """Block until ``waiter.cancelled`` flips to True.

                Mirrors the previous behaviour exactly: a tight
                loop, no timeout, so ``asyncio.wait`` only wins
                this task when the disconnect watcher actually
                observed the client going away (or when the
                surrounding code cancels us).
                """
                while not waiter.cancelled:
                    await asyncio.sleep(0.05)

            try:
                while True:
                    if waiter.cancelled:
                        pump_task.cancel()
                        try:
                            await pump_task
                        except (asyncio.CancelledError, Exception):
                            pass
                        yield {"type": "cancelled", "reason": "client_disconnected"}
                        return

                    pump_wait_task = asyncio.create_task(_pump_wait())
                    cancel_task = asyncio.create_task(_await_cancel())
                    hb_task = asyncio.create_task(_heartbeat_sleep())
                    wait_set = {pump_wait_task, cancel_task, hb_task}

                    done, _pending = await asyncio.wait(
                        wait_set,
                        return_when=asyncio.FIRST_COMPLETED,
                    )

                    if cancel_task in done:
                        # Client disconnected. Force-cancel the
                        # pump so the slow LLM coroutine unwinds
                        # NOW.
                        for t in (pump_wait_task, cancel_task, hb_task):
                            if not t.done():
                                t.cancel()
                                try:
                                    await t
                                except (asyncio.CancelledError, Exception):
                                    pass
                        if not pump_task.done():
                            pump_task.cancel()
                            try:
                                await pump_task
                            except (asyncio.CancelledError, Exception):
                                pass
                        yield {"type": "cancelled", "reason": "client_disconnected"}
                        return

                    if hb_task in done and pump_wait_task not in done:
                        # Heartbeat won the race. Forward it to
                        # the client immediately, then loop back
                        # to wait for the next pump event /
                        # heartbeat / cancel. If the pump
                        # produced an event concurrently with the
                        # heartbeat tick we fall through to the
                        # pump path below so the buffered event
                        # is not lost.
                        for t in (pump_wait_task, cancel_task):
                            if not t.done():
                                t.cancel()
                                try:
                                    await t
                                except (asyncio.CancelledError, Exception):
                                    pass
                        yield {"type": "heartbeat"}
                        continue

                    # Pump produced an event (or hit EOF).
                    for t in (cancel_task, hb_task):
                        if t is not None and not t.done():
                            t.cancel()
                            try:
                                await t
                            except (asyncio.CancelledError, Exception):
                                pass
                    try:
                        event = await pump_wait_task
                    except (asyncio.CancelledError, Exception):
                        # Upstream raised — propagate so the
                        # caller's error-handling path fires.
                        raise
                    if event is None:
                        return
                    yield event
                    if event.get("type") in {"done", "error"}:
                        return
            finally:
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

    async def _await_slot_free(self, user_id: str) -> bool:
        """Wait until ``user_id`` no longer holds a queue slot.

        A client that aborts a turn leaves the slot occupied for a
        short while: the upstream coroutine has to be cancelled and the
        lock released. A follow-up sent in that window must be served,
        not rejected with ``ALREADY_RUNNING``. Returns True when the
        slot is free (or became free within the grace period).
        """
        deadline = time.monotonic() + self.CANCEL_GRACE_SECONDS
        while self.has_user(user_id):
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.05)
        return True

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

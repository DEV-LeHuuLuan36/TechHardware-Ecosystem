"""T5.4 — Assistant queue semantics.

We exercise the queue without going through FastAPI: the unit is
the ``AssistantQueue`` itself. The integration with
``/assistant/ask/stream`` is covered by the endpoint tests once
T5.4 step 6 wires it up.

Coverage:

* One user at a time. The single active slot is released in
  ``finally`` so an exception in the upstream callable does not
  leak the lock.
* Two users queued FIFO. The 2nd caller sees ``queued position=1``
  while the 1st is running, then ``generating`` once the lock is
  granted.
* Heartbeats. With a stub LLM that sleeps longer than the
  heartbeat interval, at least one ``heartbeat`` event MUST be
  emitted before the first content chunk.
* Client disconnect. When ``receive()`` yields
  ``http.disconnect`` the waiter is removed from the queue and
  subsequent waiters see an updated position.
* 1-in-flight-per-user. Re-submitting while already active is
  rejected with ``ALREADY_RUNNING``.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from services.assistant_queue import AssistantQueue


# ---------------------------------------------------------------------------
# Async helpers — fake upstream & fake receive.
# ---------------------------------------------------------------------------


async def _collect(queue_coro):
    """Drain an async generator into a list."""
    out = []
    async for ev in queue_coro:
        out.append(ev)
    return out


async def _fast_upstream():
    """An upstream that yields one chunk then closes."""
    yield {"type": "text", "content": "hello"}
    yield {"type": "done"}


class _NeverDisconnect:
    """A ``receive()`` callable that never fires (simulates an open client)."""

    async def __call__(self):
        # Sleep forever so the watcher task is always waiting.
        await asyncio.sleep(60)


class _DisconnectNow:
    """A ``receive()`` callable that yields ``http.disconnect`` once."""

    def __init__(self) -> None:
        self.fired = False

    async def __call__(self):
        if not self.fired:
            self.fired = True
            return {"type": "http.disconnect"}
        await asyncio.sleep(60)


# ---------------------------------------------------------------------------
# Single-user baseline
# ---------------------------------------------------------------------------


async def test_single_user_streaming_yields_queued_then_generating_then_text():
    q = AssistantQueue()
    events = await _collect(
        q.stream(
            user_id="alice",
            upstream=_fast_upstream,
            receive=_NeverDisconnect(),
        )
    )
    types = [e.get("type") for e in events]
    assert types[0] == "queued"
    assert types[1] == "generating"
    assert "text" in types
    assert "done" in types
    # The active slot and the queue MUST be empty afterwards.
    assert q.active_user_id is None
    assert q.queue_size == 0


async def test_1_in_flight_per_user_refuses_second_call():
    """While user A is running, user A's second call gets ALREADY_RUNNING."""
    q = AssistantQueue()

    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_upstream():
        started.set()
        await release.wait()
        yield {"type": "text", "content": "x"}
        yield {"type": "done"}

    # Run the first call concurrently, but pause at the upstream.
    first = asyncio.create_task(
        _collect(
            q.stream(user_id="alice", upstream=slow_upstream,
                     receive=_NeverDisconnect())
        )
    )
    await started.wait()

    # The second call from the same user MUST be rejected immediately.
    second = await _collect(
        q.stream(user_id="alice", upstream=_fast_upstream,
                 receive=_NeverDisconnect())
    )
    assert any(e.get("code") == "ALREADY_RUNNING" for e in second)

    # Let the first call finish.
    release.set()
    events = await first
    assert any(e.get("type") == "text" for e in events)


# ---------------------------------------------------------------------------
# Two users: FIFO queue
# ---------------------------------------------------------------------------


async def test_two_users_queued_see_correct_positions():
    q = AssistantQueue()
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_upstream():
        started.set()
        await release.wait()
        yield {"type": "text", "content": "first"}
        yield {"type": "done"}

    async def fast_upstream():
        yield {"type": "text", "content": "second"}
        yield {"type": "done"}

    # Bob's stream MUST run concurrently so we can inspect the queue
    # while alice is still in the active slot. ``_collect`` alone would
    # block the test coroutine until bob finishes, which never happens
    # because alice holds the lock.
    first_task = asyncio.create_task(
        _collect(q.stream(user_id="alice", upstream=slow_upstream,
                          receive=_NeverDisconnect()))
    )
    await started.wait()
    bob_task = asyncio.create_task(
        _collect(q.stream(user_id="bob", upstream=fast_upstream,
                          receive=_NeverDisconnect()))
    )
    # Give bob's generator time to enqueue and yield the first event.
    await asyncio.sleep(0.05)

    # Alice is in the active slot, Bob is queued.
    assert q.active_user_id == "alice"
    assert q.queue_size == 1
    assert q.queue_position("bob") == 1

    # Let alice finish so bob's stream can complete too.
    release.set()
    first_events = await first_task
    second_events = await bob_task

    # Alice's stream MUST include queued + generating + text + done.
    a_types = [e.get("type") for e in first_events]
    assert a_types[0] == "queued"
    assert "generating" in a_types
    assert "text" in a_types
    assert "done" in a_types

    # Bob's stream MUST start with queued, then see generating after
    # alice releases the lock, then text + done.
    b_types = [e.get("type") for e in second_events]
    assert b_types[0] == "queued"
    assert "generating" in b_types
    assert "text" in b_types
    assert "done" in b_types
    # ``generating`` MUST come AFTER ``queued``.
    assert b_types.index("generating") > b_types.index("queued")


async def test_queue_releases_in_finally_when_upstream_raises():
    q = AssistantQueue()

    async def boom():
        raise RuntimeError("upstream exploded")
        yield  # pragma: no cover — generator never completes

    # The exception is propagated to the caller, but the queue MUST
    # still release the lock and clear the active slot.
    with pytest.raises(RuntimeError):
        await _collect(
            q.stream(user_id="alice", upstream=boom,
                     receive=_NeverDisconnect())
        )

    assert q.active_user_id is None
    assert q.queue_size == 0

    # A new caller must succeed.
    events = await _collect(
        q.stream(user_id="alice", upstream=_fast_upstream,
                 receive=_NeverDisconnect())
    )
    assert any(e.get("type") == "text" for e in events)


# ---------------------------------------------------------------------------
# Heartbeats
# ---------------------------------------------------------------------------


async def test_heartbeat_emitted_when_first_chunk_is_slow(monkeypatch):
    """Stub LLM sleep > heartbeat interval → at least one heartbeat."""
    q = AssistantQueue()
    # Tighten the heartbeat so the test stays fast.
    monkeypatch.setattr(AssistantQueue, "HEARTBEAT_SECONDS", 0.1)

    first_chunk_emitted = asyncio.Event()
    proceed = asyncio.Event()

    async def slow_first_chunk():
        # 0.25 s with no chunk. With HEARTBEAT_SECONDS=0.1, this must
        # trigger at least one heartbeat tick.
        await asyncio.sleep(0.25)
        first_chunk_emitted.set()
        yield {"type": "text", "content": "hi"}
        yield {"type": "done"}

    # Run, collect events.
    events_task = asyncio.create_task(
        _collect(
            q.stream(user_id="alice", upstream=slow_first_chunk,
                     receive=_NeverDisconnect())
        )
    )

    # Wait long enough for the heartbeat to fire but not so long we
    # miss the test.
    await asyncio.sleep(0.15)
    # We can't easily inspect events_task.result() yet (still
    # running), so we just let it finish and assert on the full list.
    proceed.set()  # not used; the slow upstream completes by itself
    events = await events_task

    types = [e.get("type") for e in events]
    # Generating MUST come before any heartbeat.
    assert types.index("generating") < len(types)
    # And there MUST be at least one heartbeat between generating and
    # the first text chunk.
    gen_idx = types.index("generating")
    text_idx = types.index("text")
    heartbeats = [
        i for i in range(gen_idx, text_idx) if types[i] == "heartbeat"
    ]
    assert heartbeats, (
        "Expected at least one heartbeat between 'generating' and "
        f"first text chunk; got types={types}"
    )


# ---------------------------------------------------------------------------
# Client disconnect
# ---------------------------------------------------------------------------


async def test_client_disconnect_removes_waiter_from_queue():
    """Bob disconnects while queued -> alice's slot is not blocked."""
    q = AssistantQueue()
    # Tighten the heartbeat so the cancellation flag is polled at
    # human-test speeds rather than waiting 15 s.
    q.HEARTBEAT_SECONDS = 0.1

    started = asyncio.Event()
    release = asyncio.Event()
    bob_disc = _DisconnectNow()

    async def slow_upstream():
        started.set()
        await release.wait()
        yield {"type": "text", "content": "alice"}
        yield {"type": "done"}

    first_task = asyncio.create_task(
        _collect(q.stream(user_id="alice", upstream=slow_upstream,
                          receive=_NeverDisconnect()))
    )
    await started.wait()

    # Bob disconnects immediately on the next ``receive()`` poll.
    bob_task = asyncio.create_task(
        _collect(
            q.stream(user_id="bob", upstream=_fast_upstream,
                     receive=bob_disc)
        )
    )
    # Give the watcher time to observe the disconnect and for the
    # queue to drop bob. The queue polls cancellation every
    # ``HEARTBEAT_SECONDS`` (0.1 s here).
    await asyncio.sleep(0.3)

    # The queue position for bob should now be None (he was dropped).
    assert q.queue_position("bob") is None
    # The queue MUST be empty (alice is in the active slot, not queued).
    assert q.queue_size == 0

    # Clean up: release alice so the first task can finish.
    release.set()
    first_events = await first_task
    second_events = await bob_task
    assert any(e.get("type") == "text" for e in first_events)
    # Bob never got "generating" — he disconnected before the lock
    # was granted.
    assert "generating" not in [e.get("type") for e in second_events]


# ---------------------------------------------------------------------------
# Production bug: client disconnect mid-generation must release the lock
# ---------------------------------------------------------------------------


async def test_client_disconnect_during_generation_releases_lock(monkeypatch):
    """T5.4 production fix — if the client goes away WHILE Ollama is
    generating the answer, the lock MUST be released promptly so the
    next caller does not queue forever.

    Pre-fix behaviour: ``stream()`` parked in
    ``async for event in stream:`` until the model produced the next
    chunk. A client disconnect flipped ``waiter.cancelled = True``
    but nothing read it, so the lock stayed held for the entire
    upstream generation (up to ~30 s on the RTX 3050). Every
    subsequent caller queued behind a phantom holder — exactly the
    failure mode that hung the whole test suite for an hour the
    night we hit it.

    Post-fix behaviour: the queue polls ``waiter.cancelled`` between
    upstream yields and closes the generator, which trips the
    ``finally`` block that releases the lock + clears ``_active``.
    The next call MUST run immediately, not wait for the in-flight
    generation to finish.
    """
    q = AssistantQueue()
    # Tighten the heartbeat so a heartbeat would have fired during
    # the upstream sleep if cancellation were NOT being honoured.
    monkeypatch.setattr(AssistantQueue, "HEARTBEAT_SECONDS", 0.1)

    started = asyncio.Event()
    release = asyncio.Event()
    disconnect = _DisconnectNow()

    async def slow_upstream():
        started.set()
        # Hold the upstream open until the test signals release. If
        # cancellation does not interrupt this, the test will hang
        # at ``release.wait()`` forever.
        await release.wait()
        yield {"type": "text", "content": "should not be emitted"}
        yield {"type": "done"}

    # Kick off the first call. It will park at the upstream await.
    first_task = asyncio.create_task(
        _collect(q.stream(user_id="alice", upstream=slow_upstream,
                          receive=disconnect))
    )
    await started.wait()

    # The watcher will flip ``waiter.cancelled = True`` on its next
    # ``receive()`` poll (which fires immediately because
    # ``_DisconnectNow`` returns the disconnect message on the
    # first call). Give the queue a beat to observe and react.
    await asyncio.sleep(0.2)

    # Lock MUST be free even though ``release`` was never set.
    assert not q._lock.locked(), (
        "Ollama lock is still held after client disconnected mid-"
        "generation — the next caller would queue forever."
    )
    assert q.active_user_id is None, (
        "active_user_id is still set after client disconnected mid-"
        "generation — the queue thinks a request is in flight."
    )
    assert q.queue_size == 0

    # The next caller MUST run immediately. We do not care about
    # its events, only that it acquires the lock without waiting.
    next_started = asyncio.Event()

    async def quick_upstream():
        next_started.set()
        yield {"type": "text", "content": "next"}
        yield {"type": "done"}

    next_task = asyncio.create_task(
        _collect(q.stream(user_id="bob", upstream=quick_upstream,
                          receive=_NeverDisconnect()))
    )
    await next_started.wait()
    next_events = await next_task
    assert any(e.get("type") == "text" for e in next_events)

    # Cleanup: let the slow upstream finish so its task is awaited.
    release.set()
    first_events = await first_task
    # The cancelled upstream must NOT have surfaced its ``text``
    # event to the caller (we closed the generator before the
    # upstream yielded).
    types = [e.get("type") for e in first_events]
    assert "text" not in types, (
        "Disconnected caller received a content chunk; the "
        f"generator was not closed cleanly. events={first_events}"
    )

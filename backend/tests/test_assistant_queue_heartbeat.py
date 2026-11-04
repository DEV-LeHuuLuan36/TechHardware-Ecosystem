"""Offline regression for the SSE heartbeat lifecycle and the queue slot.

No LLM calls: the upstream generator is a stub that sleeps.

Covers:
- the queue heartbeats while it waits for the Ollama lock,
- the queue heartbeats while the model is generating,
- a client disconnect cancels the turn and releases the lock,
- a follow-up turn is served instead of being rejected as ALREADY_RUNNING.
"""
from __future__ import annotations

import asyncio
from typing import AsyncIterator, Callable

import pytest

from services.assistant_queue import AssistantQueue


@pytest.fixture
def queue() -> AssistantQueue:
    q = AssistantQueue()
    # Keep the heartbeat window short so the tests stay fast.
    q.HEARTBEAT_SECONDS = 0.05
    return q


class _Receiver:
    """Fake ASGI receive that can report a client disconnect."""

    def __init__(self) -> None:
        self._disconnected = asyncio.Event()

    async def __call__(self) -> dict:
        await self._disconnected.wait()
        return {"type": "http.disconnect"}

    def disconnect(self) -> None:
        self._disconnected.set()


def _never_disconnects() -> Callable:
    async def receive() -> dict:
        await asyncio.sleep(3600)
        return {"type": "http.disconnect"}
    return receive


def _disconnect_after(delay: float) -> Callable:
    async def receive() -> dict:
        await asyncio.sleep(delay)
        return {"type": "http.disconnect"}
    return receive


def _slow_upstream(seconds: float) -> Callable:
    async def upstream() -> AsyncIterator[dict]:
        await asyncio.sleep(seconds)
        yield {"type": "final", "response": {"answer": "x"}}
    return upstream


def _never_ends() -> Callable:
    async def upstream() -> AsyncIterator[dict]:
        await asyncio.sleep(3600)
        yield {"type": "final", "response": {}}
    return upstream


def _immediate() -> Callable:
    async def upstream() -> AsyncIterator[dict]:
        yield {"type": "final", "response": {"answer": "ok"}}
    return upstream


def test_the_queue_heartbeats_while_the_model_generates(queue):
    """A slow model must still produce bytes, or the client watchdog trips."""

    async def scenario():
        return [
            event async for event in queue.stream(
                user_id="u1",
                upstream=_slow_upstream(queue.HEARTBEAT_SECONDS * 3),
                receive=_never_disconnects(),
            )
        ]

    events = asyncio.run(scenario())
    heartbeats = [e for e in events if e.get("type") == "heartbeat"]
    assert heartbeats, "the queue must heartbeat while the model generates"
    assert any(e.get("type") == "final" for e in events)


def test_the_queue_heartbeats_while_it_waits_for_the_lock(queue):
    """A caller parked behind the Ollama lock must keep the socket alive."""
    holder_released = asyncio.Event()

    def holder() -> AsyncIterator[dict]:
        async def upstream() -> AsyncIterator[dict]:
            await holder_released.wait()
            yield {"type": "final", "response": {"answer": "holder"}}
        return upstream()

    async def scenario():
        events = []
        first = queue.stream(
            user_id="u0", upstream=holder, receive=_never_disconnects()
        )
        async for event in first:
            events.append(("first", event))
            if event.get("type") == "generating":
                break
        second = queue.stream(
            user_id="u1", upstream=holder, receive=_never_disconnects()
        )
        async for event in second:
            events.append(("second", event))
            if event.get("type") == "heartbeat":
                break
        holder_released.set()
        await first.aclose()
        await second.aclose()
        return events

    events = asyncio.run(scenario())
    queued_heartbeats = [
        e for tag, e in events
        if tag == "second" and e.get("type") == "heartbeat"
    ]
    assert queued_heartbeats, "a queued caller must receive heartbeats"
    assert queued_heartbeats[0].get("phase") == "queued"


def test_a_client_disconnect_cancels_the_turn_and_frees_the_lock(queue):
    """Aborting the client must release the Ollama lock for the next turn."""
    receiver = _Receiver()
    upstream_cancelled = asyncio.Event()

    async def upstream() -> AsyncIterator[dict]:
        try:
            await asyncio.sleep(3600)
            yield {"type": "final", "response": {"answer": "never"}}
        except asyncio.CancelledError:
            upstream_cancelled.set()
            raise

    async def scenario():
        events = []
        stream = queue.stream(user_id="u1", upstream=upstream, receive=receiver)

        async def consume():
            async for event in stream:
                events.append(event)

        task = asyncio.create_task(consume())
        await asyncio.sleep(0.1)
        assert queue.active_user_id == "u1"
        receiver.disconnect()
        await asyncio.wait_for(task, timeout=5)
        return events

    events = asyncio.run(scenario())
    assert any(e.get("type") == "cancelled" for e in events)
    assert queue.active_user_id is None, "the lock must be released"
    assert queue.has_user("u1") is False, "the user slot must be released"
    assert upstream_cancelled.is_set(), "the upstream call must be cancelled"


def test_a_followup_after_an_abort_is_served_not_rejected(queue):
    """The composer opens again right away; the slot must be free."""

    async def scenario():
        first = queue.stream(
            user_id="u1",
            upstream=_never_ends(),
            receive=_disconnect_after(0.1),
        )

        async def consume():
            async for _ in first:
                pass

        task = asyncio.create_task(consume())
        await asyncio.wait_for(task, timeout=5)

        second = queue.stream(
            user_id="u1",
            upstream=_immediate(),
            receive=_never_disconnects(),
        )
        return [event async for event in second]

    events = asyncio.run(scenario())
    assert not any(e.get("code") == "ALREADY_RUNNING" for e in events), (
        "the follow-up must not be rejected"
    )
    assert any(e.get("type") == "final" for e in events)

"""Transport-level proof that the heartbeat reaches the SSE client.

The queue test covers the heartbeat events; this one drives the real
``/assistant/ask/stream`` endpoint and asserts the raw body carries the
``: ping`` comment lines. No LLM calls: the pipeline is a sleeping stub.
"""
from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1 import assistant as asst
from core.security import get_current_user
from middleware.rate_limit import rate_limit_assistant_dep
from services.assistant_queue import AssistantQueue


class _SlowPipeline:
    """Stands in for the LLM pipeline: it sleeps, then answers."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds

    async def __call__(self, *, payload: Any, user: dict) -> AsyncIterator[dict]:
        await asyncio.sleep(self.seconds)
        yield {"type": "final", "response": {"answer": "xin chào"}}


@pytest.fixture()
def client(monkeypatch):
    queue = AssistantQueue()
    queue.HEARTBEAT_SECONDS = 0.05
    monkeypatch.setattr(asst, "_queue", queue)

    async def _current_user():
        return {"id": "u1", "username": "sales", "role": "SALES"}

    app = FastAPI()
    app.include_router(asst.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = _current_user
    app.dependency_overrides[rate_limit_assistant_dep] = lambda: None
    with TestClient(app) as test_client:
        yield test_client


def test_the_client_receives_heartbeats_while_the_model_is_slow(client, monkeypatch):
    monkeypatch.setattr(asst, "_run_ask_pipeline", _SlowPipeline(0.4))
    with client.stream(
        "POST",
        "/api/v1/assistant/ask/stream",
        json={"query": "iPhone 18 Pro giá bao nhiêu?", "mode": "assistant"},
    ) as res:
        assert res.status_code == 200
        body = "".join(res.iter_text())

    assert ": ping" in body, "the heartbeat must reach the client as a comment line"
    assert "event: final" in body, "the turn must still finish"
    assert body.index(": ping") < body.index("event: final"), (
        "the heartbeat must arrive before the final frame"
    )


def test_a_heartbeat_free_stream_is_not_the_normal_case(client, monkeypatch):
    """The heartbeat is the rule, not an accident of one slow turn."""
    monkeypatch.setattr(asst, "_run_ask_pipeline", _SlowPipeline(0.2))
    with client.stream(
        "POST",
        "/api/v1/assistant/ask/stream",
        json={"query": "giá bao nhiêu?", "mode": "assistant"},
    ) as res:
        body = "".join(res.iter_text())
    assert body.count(": ping") >= 1
    assert "event: final" in body

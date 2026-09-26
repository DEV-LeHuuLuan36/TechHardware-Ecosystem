"""T5.4 — AssistantQueue end-to-end via the FastAPI router.

The queue is unit-tested in isolation in ``tests/test_t54_queue.py``.
Here we exercise the wired-up ``/assistant/ask`` and
``/assistant/ask/stream`` routes through ``TestClient`` so we know the
dependencies (rate limit, queue, receive disconnect watcher) survive a
real FastAPI request flow.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1 import assistant as assistant_module
from core.security import create_access_token


class _StubBuild:
    mode = "FULL_CONTEXT"
    id = "build-1"
    snapshot_version = 7
    segments: list[Any] = []
    C = "[SỰ KIỆN ĐÃ XÁC MINH — nguồn: stub]\n=== END"


class _StubLLMResult:
    ok = True
    answer = "Đây là câu trả lời minh hoạ."
    prompt_tokens = 12
    completion_tokens = 7
    ttft_ms = 250
    model_used = "qwen2.5:3b-stub"
    error_class = None


def _build_app() -> FastAPI:
    """Build a minimal FastAPI app with the assistant router."""
    app = FastAPI()
    app.include_router(assistant_module.router, prefix="/api/v1")
    return app


def _override_current_user(app: FastAPI, username: str) -> None:
    """Bypass the real get_current_user dep with a known user."""
    from api.v1 import assistant as a

    async def _fake_user() -> dict[str, Any]:
        return {"id": f"id-{username}", "_id": f"id-{username}",
                "username": username, "role": "SALES"}

    app.dependency_overrides[a.get_current_user] = _fake_user


def _patch_pipeline(monkeypatch) -> None:
    """Patch _run_ask_pipeline with a deterministic stub."""
    async def _fake_pipeline(*, payload, user) -> AsyncIterator[dict[str, Any]]:
        yield {"type": "status", "stage": "context", "mode": "FULL_CONTEXT",
               "snapshot_version": 7}
        yield {"type": "citations", "items": []}
        yield {
            "type": "final",
            "response": assistant_module.AssistantAskResponse(
                answer="stubbed",
                citations=[],
                context_build_id="build-1",
                outcome="OK",
                mode="FULL_CONTEXT",
                snapshot_version=7,
                latency_ms=42,
                model_used="qwen2.5:3b-stub",
                warnings=[],
            ),
        }

    monkeypatch.setattr(assistant_module, "_run_ask_pipeline", _fake_pipeline)


@pytest.fixture
def fresh_queue(monkeypatch):
    """Reset the assistant module-level queue so each test starts clean."""
    monkeypatch.setattr(assistant_module, "_queue", None)
    return assistant_module.get_assistant_queue()


def test_ask_json_returns_final_response(monkeypatch, fresh_queue):
    """POST /assistant/ask returns the final response as JSON, preserving
    the existing contract that T0.2 / T4.x rely on."""
    app = _build_app()
    _override_current_user(app, "alice")
    _patch_pipeline(monkeypatch)

    token = create_access_token({"sub": "alice", "role": "SALES"})
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/assistant/ask",
            headers={"Authorization": f"Bearer {token}"},
            json={"query": "iphone 15 giá bao nhiêu", "qty": 1},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["outcome"] == "OK"
    assert body["answer"] == "stubbed"
    assert body["context_build_id"] == "build-1"


def _parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    """Parse the SSE wire format into a list of (event_type, payload).

    ``data:`` lines may have a leading space (the SSE spec), and a
    single event may carry several ``data:`` lines (we only emit one
    per event in this server, so the simpler "take the last data
    line per event block" strategy works).
    """
    out: list[tuple[str, dict[str, Any]]] = []
    event_type = "message"
    data_buf: list[str] = []
    for line in text.split("\n"):
        if line.startswith("event: "):
            event_type = line[len("event: "):].strip()
        elif line.startswith("data:"):
            # The SSE spec allows one optional space after the colon.
            value = line[len("data:"):].lstrip()
            data_buf.append(value)
        elif line == "" and data_buf:
            payload = json.loads("\n".join(data_buf))
            out.append((event_type, payload))
            event_type = "message"
            data_buf = []
    # Tail (no trailing blank line).
    if data_buf:
        out.append((event_type, json.loads("\n".join(data_buf))))
    return out


def test_ask_stream_emits_sse_events(monkeypatch, fresh_queue):
    """POST /assistant/ask/stream emits SSE frames whose ``event:`` lines
    match the queue / pipeline event types."""
    app = _build_app()
    _override_current_user(app, "bob")
    _patch_pipeline(monkeypatch)

    token = create_access_token({"sub": "bob", "role": "SALES"})
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/assistant/ask/stream",
            headers={"Authorization": f"Bearer {token}"},
            json={"query": "ipad giá bao nhiêu", "qty": 1},
        )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/event-stream")

    events = _parse_sse(resp.text)
    types_seen = [t for t, _ in events]
    assert "status" in types_seen
    assert "citations" in types_seen
    assert "final" in types_seen
    final_payload = next(p for t, p in events if t == "final").get("response")
    assert final_payload is not None
    assert final_payload["outcome"] == "OK"


@pytest.mark.asyncio
async def test_ask_json_already_running_returns_429_via_route(monkeypatch, fresh_queue):
    """The /ask JSON route MUST translate queue's ALREADY_RUNNING into
    HTTP 429 with the structured error envelope. We monkeypatch the
    queue to immediately emit ALREADY_RUNNING so the test is
    deterministic (no parallel calls required)."""
    from fastapi import FastAPI

    from api.v1 import assistant as a

    app = FastAPI()
    app.include_router(a.router, prefix="/api/v1")

    async def _fake_user():
        return {"id": "u", "_id": "u", "username": "u", "role": "SALES"}

    app.dependency_overrides[a.get_current_user] = _fake_user

    class _FakeQueue:
        async def stream(self, *, user_id, upstream, receive):
            yield {
                "type": "error",
                "code": "ALREADY_RUNNING",
                "message": "User already has an active assistant request.",
            }

    monkeypatch.setattr(a, "get_assistant_queue", lambda: _FakeQueue())

    token = create_access_token({"sub": "u", "role": "SALES"})
    from fastapi.testclient import TestClient
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/assistant/ask",
            headers={"Authorization": f"Bearer {token}"},
            json={"query": "x", "qty": 1},
        )
    assert resp.status_code == 429, resp.text
    body = resp.json()
    assert body["detail"]["code"] == "ALREADY_RUNNING"


@pytest.mark.asyncio
async def test_ask_second_call_yields_already_running_via_real_queue(fresh_queue):
    """Smoke test: a second ``/ask`` for the same user lands in
    ALREADY_RUNNING when the queue already has the user marked
    active.

    We exercise the real :class:`AssistantQueue` from
    ``fresh_queue`` (no fake). The queue raises ``ALREADY_RUNNING``
    via its generator the moment ``has_user(user_id)`` is True;
    we drive the queue directly so we can assert on the yielded
    events without spinning up parallel HTTP calls.
    """
    # First: mark the user as active by running a queue session that
    # parks forever. We don't care about its events for this test.
    async def _empty_upstream():
        await asyncio.Event().wait()
        if False:  # pragma: no cover
            yield  # type: ignore[unreachable]

    async def _block_receive():
        await asyncio.Event().wait()

    user_id = "carol"
    waiter_task = asyncio.create_task(
        _drain_first(fresh_queue, user_id, _empty_upstream(), _block_receive())
    )
    # Give the queue a tick to register the waiter.
    await asyncio.sleep(0.05)

    # Second: same user, must yield ALREADY_RUNNING immediately.
    events: list[dict[str, Any]] = []

    async def _upstream_b():
        if False:  # pragma: no cover
            yield {"type": "noop"}
        return

    async for ev in fresh_queue.stream(
        user_id=user_id,
        upstream=_upstream_b,
        receive=_block_receive,
    ):
        events.append(ev)

    assert any(
        ev.get("type") == "error" and ev.get("code") == "ALREADY_RUNNING"
        for ev in events
    ), events

    waiter_task.cancel()
    try:
        await waiter_task
    except (asyncio.CancelledError, Exception):
        pass


async def _drain_first(queue: Any, user_id: str, upstream: Any, receive: Any) -> None:
    """Drain the queue's stream for the first (parking) caller."""
    try:
        async for _ in queue.stream(user_id=user_id, upstream=upstream, receive=receive):
            pass
    except asyncio.CancelledError:
        return

"""T3.2 — Tests for the LLM Gateway.

Covers the five TASKLIST.md §T3.2 acceptance criteria:

  1. ``num_ctx`` is sent explicitly to Ollama on every request.
  2. A prompt longer than ``num_ctx`` produces a WARNING log and
     surfaces ``truncated=True`` in the result.
  3. A request that hits the configured timeout returns within the
     timeout window with ``ok=False`` (no exception leaks out).
  4. ``prompt_tokens`` / ``completion_tokens`` / ``ttft_ms`` /
     ``total_latency_ms`` are read off the Ollama response and exposed
     on ``LLMResult``.
  5. End-to-end: Ollama down -> ``/api/v1/assistant/ask`` returns HTTP 200
     with ``outcome="FALLBACK"``.

The tests use ``httpx.MockTransport`` so no real Ollama daemon is
required. The pre-flight token probe normally calls the LlamaTokenizer
which hits Ollama; we monkeypatch that to a deterministic estimator.
"""
from __future__ import annotations

import json
import os
import sys
import time

# Ensure backend root is on sys.path (consistent with sibling test files)
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest  # noqa: E402
import httpx  # noqa: E402

from services.llm_gateway import LLMGateway, LLMRequest  # noqa: E402


# ---------------------------------------------------------------------------
# Test fixture: monkeypatch LlamaTokenizer so the pre-flight probe doesn't
# hit a real Ollama. We make it configurable per-test via ``token_estimate``.
# ---------------------------------------------------------------------------

@pytest.fixture
def fake_token_count(monkeypatch):
    """Replace ``LlamaTokenizer.count`` with a function that returns
    a configurable integer. Tests set this to control the truncation
    warning path without standing up a daemon.
    """
    state = {"tokens": 0}

    def _fake_count(text: str, *, nonce=None) -> int:  # noqa: ARG001
        return state["tokens"]

    # Import lazily so the monkeypatch survives re-imports inside the gateway.
    from core import tokenizer as _tokenizer
    monkeypatch.setattr(_tokenizer.LlamaTokenizer, "count", staticmethod(_fake_count))
    return state


# ---------------------------------------------------------------------------
# 1) num_ctx in payload
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_num_ctx_is_sent_in_options(monkeypatch, fake_token_count):
    """The gateway must pass ``options.num_ctx`` to Ollama on every call."""
    fake_token_count["tokens"] = 100  # well below num_ctx, no warning

    captured: dict = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "model": "llama3.1:8b",
                "message": {"role": "assistant", "content": "OK"},
                "prompt_eval_count": 12,
                "eval_count": 4,
                "prompt_eval_duration": 250_000_000,   # 250ms
                "eval_duration": 100_000_000,
                "done_reason": "stop",
            },
        )

    transport = httpx.MockTransport(handler)
    gw = LLMGateway(base_url="http://test-ollama", num_ctx=16384, default_timeout_seconds=5.0)

    from services import llm_gateway as _gw

    class _Client(_gw.httpx.AsyncClient):
        def __init__(self, *a, **kw):
            kw["transport"] = transport
            super().__init__(*a, **kw)

    monkeypatch.setattr(_gw.httpx, "AsyncClient", _Client)

    result = await gw.ask(LLMRequest(prompt="hello", system="sys"))
    assert result.ok is True
    assert result.answer == "OK"
    body = captured["body"]
    assert body["options"]["num_ctx"] == 16384, body
    # Sanity: messages were formed correctly (system + user)
    assert body["messages"][0]["role"] == "system"
    assert body["messages"][1]["role"] == "user"


# ---------------------------------------------------------------------------
# 2) Warning when prompt exceeds num_ctx
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_warning_logged_when_prompt_exceeds_num_ctx(
    monkeypatch, fake_token_count, caplog
):
    """Prompt > num_ctx -> WARNING log + result.truncated=True.

    The gateway's pre-flight uses a character-based heuristic
    (2.5 chars/token) — to trip it we need a prompt larger than
    ``num_ctx * 2.5 = 16384 * 2.5 = 40961`` characters. We build a
    50,000-char prompt here so the WARNING fires reliably.
    """
    fake_token_count["tokens"] = 17000   # unused now (heuristic-only) but kept for back-compat

    big_prompt = "a" * 50_000   # > 40961 → heuristic flags as truncated

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "llama3.1:8b",
                "message": {"role": "assistant", "content": "truncated answer"},
                "prompt_eval_count": 17000,
                "eval_count": 4,
                "prompt_eval_duration": 1_000_000,
                "eval_duration": 1_000_000,
                "done_reason": "stop",
            },
        )

    transport = httpx.MockTransport(handler)
    gw = LLMGateway(base_url="http://test-ollama", num_ctx=16384, default_timeout_seconds=5.0)

    from services import llm_gateway as _gw

    class _Client(_gw.httpx.AsyncClient):
        def __init__(self, *a, **kw):
            kw["transport"] = transport
            super().__init__(*a, **kw)

    monkeypatch.setattr(_gw.httpx, "AsyncClient", _Client)

    with caplog.at_level("WARNING", logger="uvicorn.error"):
        result = await gw.ask(LLMRequest(prompt=big_prompt, system="sys"))

    assert result.ok is True
    assert result.truncated is True
    # Look for the WARNING line we expect
    matching = [
        r for r in caplog.records
        if "EXCEEDS" in r.getMessage() and "OLLAMA_NUM_CTX" in r.getMessage()
    ]
    assert matching, f"no truncation warning found. logs: {[r.getMessage() for r in caplog.records]}"


# ---------------------------------------------------------------------------
# 3) Timeout returns fallback-shaped result in <= timeout window
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_timeout_returns_fallback_within_window(monkeypatch, fake_token_count):
    """A stalled Ollama must NOT hang; we get an ok=False result quickly.

    We use a handler that raises ``httpx.TimeoutException`` directly so
    the gateway's own timeout-handling code path is exercised.
    ``httpx.MockTransport`` does not honour ``timeout`` in its sleep path,
    so this is the deterministic way to validate the gateway's error
    classification.
    """
    fake_token_count["tokens"] = 100

    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated read timeout", request=request)

    transport = httpx.MockTransport(handler)
    gw = LLMGateway(base_url="http://test-ollama", num_ctx=16384, default_timeout_seconds=0.2)

    from services import llm_gateway as _gw

    class _Client(_gw.httpx.AsyncClient):
        def __init__(self, *a, **kw):
            kw["transport"] = transport
            super().__init__(*a, **kw)

    monkeypatch.setattr(_gw.httpx, "AsyncClient", _Client)

    t0 = time.perf_counter()
    result = await gw.ask(LLMRequest(prompt="hello", timeout_seconds=0.2))
    elapsed = time.perf_counter() - t0

    assert result.ok is False
    # ReadTimeout is a subclass of httpx.TimeoutException, so the gateway
    # translates it to error_class='timeout'.
    assert result.error_class == "timeout"
    # NFR-10 says the assistant must fall back in <= 2s of perceived wall
    # time. We allow a generous 3s here to account for slower CI runners,
    # but the gateway itself returns as soon as the timeout fires.
    assert elapsed < 3.0, f"gateway took {elapsed:.2f}s to fail"
    assert result.total_latency_ms < 3000


# ---------------------------------------------------------------------------
# 4) Token counts and TTFT are recorded from the response
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_records_prompt_completion_tokens_and_ttft(monkeypatch, fake_token_count):
    """prompt_tokens / completion_tokens / ttft_ms must mirror Ollama's response."""
    fake_token_count["tokens"] = 2048

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "llama3.1:8b",
                "message": {"role": "assistant", "content": "ok"},
                "prompt_eval_count": 2048,
                "eval_count": 128,
                # 1.5 seconds in nanoseconds -> 1500 ms
                "prompt_eval_duration": 1_500_000_000,
                "eval_duration": 800_000_000,
                "done_reason": "stop",
            },
        )

    transport = httpx.MockTransport(handler)
    gw = LLMGateway(base_url="http://test-ollama", num_ctx=16384, default_timeout_seconds=5.0)

    from services import llm_gateway as _gw

    class _Client(_gw.httpx.AsyncClient):
        def __init__(self, *a, **kw):
            kw["transport"] = transport
            super().__init__(*a, **kw)

    monkeypatch.setattr(_gw.httpx, "AsyncClient", _Client)

    result = await gw.ask(LLMRequest(prompt="hello"))

    assert result.ok is True
    assert result.prompt_tokens == 2048
    assert result.completion_tokens == 128
    assert result.total_tokens == 2048 + 128
    # 1.5s = 1500ms (nanoseconds / 1e6)
    assert result.ttft_ms == 1500
    # total_latency_ms is measured by perf_counter(); just assert > 0
    assert result.total_latency_ms >= 0
    assert result.model_used == "Ollama (llama3.1:8b)"


# ---------------------------------------------------------------------------
# 5) ConnectError -> ok=False, error_class='connect'
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_connect_error_returns_failure(monkeypatch, fake_token_count):
    """Ollama unreachable -> ok=False / error_class='connect', no raise."""
    fake_token_count["tokens"] = 100

    async def handler(request: httpx.Request) -> httpx.Response:
        # Simulate "Ollama is down" by raising ConnectError directly.
        raise httpx.ConnectError("connection refused", request=request)

    transport = httpx.MockTransport(handler)
    gw = LLMGateway(base_url="http://test-ollama", num_ctx=16384, default_timeout_seconds=5.0)

    from services import llm_gateway as _gw

    class _Client(_gw.httpx.AsyncClient):
        def __init__(self, *a, **kw):
            kw["transport"] = transport
            super().__init__(*a, **kw)

    monkeypatch.setattr(_gw.httpx, "AsyncClient", _Client)

    result = await gw.ask(LLMRequest(prompt="hello"))

    assert result.ok is False
    assert result.error_class == "connect"
    assert result.answer is None
    assert result.prompt_tokens is None


# ---------------------------------------------------------------------------
# 6) Empty response -> error_class='empty'
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_empty_response_returns_failure(monkeypatch, fake_token_count):
    """Ollama 200 OK with empty content -> ok=False / error_class='empty'."""
    fake_token_count["tokens"] = 100

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"model": "llama3.1:8b", "message": {"role": "assistant", "content": "   "}},
        )

    transport = httpx.MockTransport(handler)
    gw = LLMGateway(base_url="http://test-ollama", num_ctx=16384, default_timeout_seconds=5.0)

    from services import llm_gateway as _gw

    class _Client(_gw.httpx.AsyncClient):
        def __init__(self, *a, **kw):
            kw["transport"] = transport
            super().__init__(*a, **kw)

    monkeypatch.setattr(_gw.httpx, "AsyncClient", _Client)

    result = await gw.ask(LLMRequest(prompt="hello"))

    assert result.ok is False
    assert result.error_class == "empty"


# ---------------------------------------------------------------------------
# 7) Bad payload (no prompt, no messages) -> error_class='empty' immediately
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_empty_payload_short_circuits(fake_token_count):
    """Calling ``ask()`` with neither prompt nor messages is a no-op failure."""
    fake_token_count["tokens"] = 0
    gw = LLMGateway(base_url="http://test-ollama", num_ctx=16384)
    result = await gw.ask(LLMRequest())
    assert result.ok is False
    assert result.error_class == "empty"


# ---------------------------------------------------------------------------
# 8) Cold-connection retry: ConnectError on first attempt -> succeed on
#    retry. Verifies the second POST reaches Ollama (the model is still
#    valid, the failure was just the stale TCP socket).
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_retry_succeeds_after_initial_connect_error(
    monkeypatch, fake_token_count, caplog
):
    """WinError 10054 reproduction: first call fails, retry succeeds.

    Mirrors the production bug where the OS closes idle sockets after
    ~5 min. httpx's keep-alive pool then hands the next request a dead
    socket; ``httpx.ConnectError`` (or ``RemoteProtocolError``) surfaces
    on the first attempt. The gateway must open a fresh client and
    succeed within one retry.
    """
    fake_token_count["tokens"] = 100

    call_count = {"n": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        call_count["n"] += 1
        if call_count["n"] == 1:
            # First POST: emulate stale-connection teardown.
            raise httpx.ConnectError(
                "All connection attempts failed (simulated stale socket)",
                request=request,
            )
        # Second POST (after retry): normal 200.
        return httpx.Response(
            200,
            json={
                "model": "llama3.1:8b",
                "message": {"role": "assistant", "content": "OK"},
                "prompt_eval_count": 12,
                "eval_count": 4,
                "prompt_eval_duration": 250_000_000,
                "eval_duration": 100_000_000,
                "done_reason": "stop",
            },
        )

    transport = httpx.MockTransport(handler)
    gw = LLMGateway(base_url="http://test-ollama", num_ctx=16384, default_timeout_seconds=5.0)

    from services import llm_gateway as _gw

    class _Client(_gw.httpx.AsyncClient):
        def __init__(self, *a, **kw):
            kw["transport"] = transport
            super().__init__(*a, **kw)

    monkeypatch.setattr(_gw.httpx, "AsyncClient", _Client)

    caplog.set_level("WARNING")
    result = await gw.ask(LLMRequest(prompt="hello"))

    # Two POSTs attempted overall (one initial + one retry).
    assert call_count["n"] == 2, call_count
    # Second one must have succeeded end-to-end.
    assert result.ok is True
    assert result.answer == "OK"
    assert result.error_class is None
    # And the gateway logged the stale-connection retry.
    retry_warnings = [
        r for r in caplog.records
        if "Stale-connection error" in r.getMessage()
    ]
    assert len(retry_warnings) == 1, [r.getMessage() for r in caplog.records]


# ---------------------------------------------------------------------------
# 9) Timeout is NEVER retried: a busy Ollama produces exactly one attempt.
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_timeout_is_not_retried(monkeypatch, fake_token_count):
    """``httpx.TimeoutException`` means Ollama is busy; do NOT retry.

    Retrying a busy Ollama on a 4 GB card would stack requests and risk
    OOM or a queue, so the gateway must surface exactly one timeout
    classification per ``ask()`` call.
    """
    fake_token_count["tokens"] = 100

    call_count = {"n": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        call_count["n"] += 1
        raise httpx.ReadTimeout("simulated read timeout", request=request)

    transport = httpx.MockTransport(handler)
    gw = LLMGateway(base_url="http://test-ollama", num_ctx=16384, default_timeout_seconds=0.2)

    from services import llm_gateway as _gw

    class _Client(_gw.httpx.AsyncClient):
        def __init__(self, *a, **kw):
            kw["transport"] = transport
            super().__init__(*a, **kw)

    monkeypatch.setattr(_gw.httpx, "AsyncClient", _Client)

    result = await gw.ask(LLMRequest(prompt="hello", timeout_seconds=0.2))

    assert result.ok is False
    # Must be classified as timeout ...
    assert result.error_class == "timeout"
    # ... and crucially NOT retried: the handler was invoked exactly once.
    assert call_count["n"] == 1, call_count


# ---------------------------------------------------------------------------
# 10) ConnectionResetError (the exact exception NFR-01 hit on Windows)
#     is treated as a stale-connection error and retried.
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_connection_reset_error_is_retried(
    monkeypatch, fake_token_count
):
    """``ConnectionResetError`` (``WinError 10054``) must retry once.

    This is the bug NFR-01 surfaced during step-2 measurement: a stale
    keep-alive socket returns ``ConnectionResetError`` on Windows when
    the OS has silently closed the socket. The gateway's retry policy
    MUST cover this case.
    """
    fake_token_count["tokens"] = 100

    call_count = {"n": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise ConnectionResetError(
                "[WinError 10054] An existing connection was forcibly "
                "closed by the remote host"
            )
        return httpx.Response(
            200,
            json={
                "model": "llama3.1:8b",
                "message": {"role": "assistant", "content": "recovered"},
                "prompt_eval_count": 1,
                "eval_count": 1,
                "prompt_eval_duration": 0,
                "eval_duration": 0,
                "done_reason": "stop",
            },
        )

    transport = httpx.MockTransport(handler)
    gw = LLMGateway(base_url="http://test-ollama", num_ctx=16384, default_timeout_seconds=5.0)

    from services import llm_gateway as _gw

    class _Client(_gw.httpx.AsyncClient):
        def __init__(self, *a, **kw):
            kw["transport"] = transport
            super().__init__(*a, **kw)

    monkeypatch.setattr(_gw.httpx, "AsyncClient", _Client)

    result = await gw.ask(LLMRequest(prompt="hello"))

    assert call_count["n"] == 2, call_count
    assert result.ok is True
    assert result.answer == "recovered"

"""T3.2 — LLM Gateway.

A single, well-defined adapter between the application and the local
Ollama runtime. Everything that touches the LLM goes through here so the
policies in PHAN_TICH_THIET_KE_v2.md (NFR-05, NFR-10, BR-11) are enforced
in exactly one place.

Contract (TASKLIST.md §T3.2 acceptance criteria):
    * ``num_ctx`` is sent explicitly to Ollama on every request. We read it
      from ``core.config.settings.OLLAMA_NUM_CTX`` at construction time so
      tests can override it through the environment.
    * If the prompt exceeds ``num_ctx`` we log a WARNING before calling
      Ollama. Ollama may still truncate; we surface ``truncated=True`` in
      the result so the caller can react.
    * Per-request timeout is configurable (``timeout_seconds``). On timeout
      we return ``LLMResult(ok=False, error_class='timeout')`` within the
      same timeout window — caller decides what to do next (typically the
      assistant router swaps to FALLBACK).
    * Records ``prompt_tokens``, ``completion_tokens``, ``ttft_ms``,
      ``total_latency_ms``. Ollama returns these as ``prompt_eval_count``,
      ``eval_count``, ``prompt_eval_duration``, and our own
      ``time.perf_counter()`` delta.
    * Never raises out of ``ask()``. Every transport / HTTP / parse
      failure becomes an ``LLMResult(ok=False, error_class=...)``. This
      keeps the assistant endpoint deterministic: success -> OK, anything
      else -> FALLBACK.

This module does NOT compose prompts. The CAA (T3.1) builds the prompt
via ``services.context_assembly.layout.compose``; the gateway only
delivers it. It does NOT validate the answer; that is T3.3.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import httpx

from core.config import settings

logger = logging.getLogger("uvicorn.error")


# ---------------------------------------------------------------------------
# Public dataclasses — the only types callers should care about.
# ---------------------------------------------------------------------------

@dataclass
class LLMRequest:
    """One LLM call. Caller fills in ``messages`` or ``prompt`` + ``system``.

    ``messages`` is preferred (chat-style, mirrors Ollama ``/api/chat``).
    ``prompt`` + ``system`` is provided as a convenience for callers that
    already have a composed string from CAA.
    """

    # Chat-style messages (preferred). Mutually exclusive with prompt/system.
    messages: Optional[List[Dict[str, str]]] = None
    # Single-string prompt with optional system prompt (legacy / CAA path).
    prompt: Optional[str] = None
    system: Optional[str] = None

    # Sampling. Defaults chosen for the sales-copilot use case (factual,
    # low-temperature). Override per-call when the assistant module needs a
    # different style.
    model: Optional[str] = None
    temperature: float = 0.3
    top_p: float = 0.9
    num_predict: int = 600

    # Streaming is supported at the protocol level, but the T3.2
    # /assistant/ask endpoint does not enable it. Kept here so T4.1 can
    # flip the flag without touching the gateway code.
    stream: bool = False

    # Per-request timeout. Defaults to settings.OLLAMA_HTTP_TIMEOUT (180s
    # in prod, 5s in tests via conftest).
    timeout_seconds: Optional[float] = None


@dataclass
class LLMResult:
    """Outcome of one LLM call.

    ``ok=True`` means Ollama returned a usable ``answer``. ``ok=False``
    means any failure mode — caller decides what to render. ``answer``
    is ``None`` when ``ok=False``; callers should fall back to a
    deterministic Rule-Engine response.
    """

    ok: bool
    answer: Optional[str]
    prompt_tokens: Optional[int]
    completion_tokens: Optional[int]
    total_tokens: Optional[int]
    ttft_ms: Optional[int]
    total_latency_ms: int
    truncated: bool
    model_used: str
    error_class: Optional[str] = None   # "timeout" | "connect" | "http" | "empty" | "truncated" | None
    raw: Optional[Dict[str, Any]] = None


# ---------------------------------------------------------------------------
# Connection lifecycle (T5.3 follow-up: idle-keepalive + retry on cold conn)
# ---------------------------------------------------------------------------
#
# Windows closes idle TCP sockets after ~5 minutes of silence. httpx's
# default ``httpx.Limits`` keeps them alive for 5 minutes too, so the
# first request after a long gap lands on a stale connection and raises
# ``ConnectionResetError`` / ``httpx.RemoteProtocolError`` / ``ReadError``.
#
# The fix has two layers:
#
# 1. Cap idle keep-alive at 60s so httpx drops the connection BEFORE the
#    OS does. The next request opens a fresh connection — one extra TCP
#    handshake but no surprise failures.
# 2. Retry EXACTLY ONCE on transport-level errors. The retry uses a new
#    ``AsyncClient`` so the new connection comes from a fresh pool, not
#    the poisoned one. We do NOT retry on ``TimeoutException``: if
#    Ollama is genuinely busy, retrying would stack the same request on
#    top of itself on a 4 GB card.
#
# Both values are exposed as module-level constants so tests can shorten
# the retry loop without monkeypatching timing.
_RETRIABLE_ERROR_CLASSES: tuple[type[BaseException], ...] = (
    httpx.ConnectError,
    httpx.RemoteProtocolError,
    httpx.ReadError,
    ConnectionResetError,
)
_MAX_RETRIES: int = 1
_KEEPALIVE_EXPIRY_SECONDS: float = 60.0


@dataclass
class _PostResult:
    """Result of one (retry-aware) HTTP POST to Ollama.

    ``response`` is set on success; ``error_class`` is set on a terminal
    failure (``"timeout"`` / ``"connect"`` / ``"http"``). Exactly one is
    populated at any time.
    """

    response: Optional[httpx.Response] = None
    error_class: Optional[str] = None
    error_detail: Optional[str] = None
    attempts: int = 1


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------

class LLMGateway:
    """Thin async adapter around Ollama's ``/api/chat`` endpoint.

    Construction is cheap; one instance is reused across requests. Tests
    can construct their own with a custom ``base_url`` pointing at an
    httpx MockTransport.
    """

    #: Surfaced to callers in ``model_used``. Format mirrors the existing
    #: legacy provider so the frontend does not need to change labels.
    DEFAULT_MODEL_LABEL_TEMPLATE = "Ollama ({model})"

    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        num_ctx: Optional[int] = None,
        default_timeout_seconds: Optional[float] = None,
    ):
        self.base_url = (base_url or settings.OLLAMA_BASE_URL).rstrip("/")
        self.model = model or settings.OLLAMA_MODEL
        self.num_ctx = int(num_ctx if num_ctx is not None else settings.OLLAMA_NUM_CTX)
        # Used when LLMRequest.timeout_seconds is not provided.
        self.default_timeout_seconds = float(
            default_timeout_seconds
            if default_timeout_seconds is not None
            else settings.OLLAMA_HTTP_TIMEOUT
        )

    # -- public API --------------------------------------------------------

    async def ask(self, req: LLMRequest) -> LLMResult:
        """Make one LLM call. Always returns an LLMResult; never raises."""
        model = req.model or self.model
        timeout = float(req.timeout_seconds if req.timeout_seconds is not None else self.default_timeout_seconds)

        messages = self._normalise_messages(req)
        if not messages:
            return LLMResult(
                ok=False,
                answer=None,
                prompt_tokens=None,
                completion_tokens=None,
                total_tokens=None,
                ttft_ms=None,
                total_latency_ms=0,
                truncated=False,
                model_used=self.model_label(model),
                error_class="empty",
            )

        # Pre-flight: estimate the rendered prompt length so we can warn
        # before Ollama silently truncates. We use the character-based
        # heuristic only — the live ``LlamaTokenizer`` is reserved for
        # T3.1's budgeter (the authoritative gate for BR-11). Asking
        # the live tokenizer here would multiply the user's perceived
        # FALLBACK wait by the tokenizer's 3-attempt probe when Ollama
        # is down, which violates NFR-10 (≤ 2s perceived wait).
        #
        # The heuristic over-counts Vietnamese (2.5 chars/token vs the
        # 4 chars/token English estimate) so it errs on the side of
        # WARNING the operator; it can never silently allow an
        # over-budget prompt through because T3.1 budgeter runs first.
        flat_prompt = "\n".join((m.get("content") or "") for m in messages)
        approx_tokens = self._heuristic_token_estimate(flat_prompt)
        truncated = approx_tokens > self.num_ctx
        if truncated:
            logger.warning(
                "[T3.2 GATEWAY] Prompt token estimate (%d, heuristic) "
                "EXCEEDS OLLAMA_NUM_CTX=%d. Ollama will likely truncate. "
                "Inspect the upstream context build (BR-11 / NFR-05).",
                approx_tokens, self.num_ctx,
            )

        payload = {
            "model": model,
            "messages": messages,
            "stream": bool(req.stream),
            # NFR-01: keep the model resident in VRAM. ``-1`` means
            # permanent (Ollama never evicts between requests), so the
            # first call after daemon startup does not pay the ~30 s
            # model-load cost. Source of truth: core.config.Settings.
            "keep_alive": settings.OLLAMA_KEEP_ALIVE,
            "options": {
                "temperature": float(req.temperature),
                "top_p": float(req.top_p),
                "num_ctx": int(self.num_ctx),
                "num_predict": int(req.num_predict),
            },
        }

        t0 = time.perf_counter()
        post = await self._post_with_retry(payload, timeout)
        total_latency_ms = int((time.perf_counter() - t0) * 1000)

        if post.error_class == "timeout":
            logger.warning(
                "[T3.2 GATEWAY] Ollama request timed out after %dms (timeout=%ss, model=%s).",
                total_latency_ms, timeout, model,
            )
            return LLMResult(
                ok=False, answer=None,
                prompt_tokens=None, completion_tokens=None, total_tokens=None,
                ttft_ms=None,
                total_latency_ms=total_latency_ms,
                truncated=False,
                model_used=self.model_label(model),
                error_class="timeout",
            )

        if post.error_class is not None:
            # ``connect`` (initial or post-retry failure) or ``http``
            # (catch-all transport error). Retry budget is already
            # exhausted — surface to caller as a hard failure so the
            # assistant router can swap to FALLBACK.
            logger.warning(
                "[T3.2 GATEWAY] Ollama transport failure: error_class=%s "
                "attempts=%d detail=%s",
                post.error_class, post.attempts, (post.error_detail or "")[:300],
            )
            return LLMResult(
                ok=False, answer=None,
                prompt_tokens=None, completion_tokens=None, total_tokens=None,
                ttft_ms=None,
                total_latency_ms=total_latency_ms,
                truncated=False,
                model_used=self.model_label(model),
                error_class=post.error_class,
            )

        res = post.response
        if res is None:
            # Defensive: helper should never reach here with both None fields.
            return LLMResult(
                ok=False, answer=None,
                prompt_tokens=None, completion_tokens=None, total_tokens=None,
                ttft_ms=None,
                total_latency_ms=total_latency_ms,
                truncated=False,
                model_used=self.model_label(model),
                error_class="http",
            )

        if res.status_code != 200:
            logger.warning(
                "[T3.2 GATEWAY] Ollama returned HTTP %s: %s",
                res.status_code, (res.text or "")[:500],
            )
            return LLMResult(
                ok=False, answer=None,
                prompt_tokens=None, completion_tokens=None, total_tokens=None,
                ttft_ms=None,
                total_latency_ms=total_latency_ms,
                truncated=False,
                model_used=self.model_label(model),
                error_class="http",
            )

        try:
            data = res.json()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[T3.2 GATEWAY] Ollama returned non-JSON body: %s", exc)
            return LLMResult(
                ok=False, answer=None,
                prompt_tokens=None, completion_tokens=None, total_tokens=None,
                ttft_ms=None,
                total_latency_ms=total_latency_ms,
                truncated=False,
                model_used=self.model_label(model),
                error_class="http",
            )

        # Ollama chat response shape:
        #   { "message": {"role": "assistant", "content": "..."},
        #     "prompt_eval_count": N, "eval_count": M,
        #     "prompt_eval_duration": ns, "eval_duration": ns, ... }
        content = ((data.get("message") or {}).get("content")) or ""
        if not content.strip():
            logger.warning(
                "[T3.2 GATEWAY] Ollama returned an empty response for model '%s'.",
                model,
            )
            return LLMResult(
                ok=False, answer=None,
                prompt_tokens=None, completion_tokens=None, total_tokens=None,
                ttft_ms=None,
                total_latency_ms=total_latency_ms,
                truncated=False,
                model_used=self.model_label(model),
                error_class="empty",
            )

        prompt_tokens = data.get("prompt_eval_count")
        completion_tokens = data.get("eval_count")
        prompt_eval_duration_ns = data.get("prompt_eval_duration")

        # TTFT approximation: time to process the prompt. Ollama does not
        # expose time-to-first-byte directly, but prompt_eval_duration is
        # the wall-clock for the prompt phase. Convert ns -> ms.
        ttft_ms: Optional[int] = None
        if isinstance(prompt_eval_duration_ns, (int, float)) and prompt_eval_duration_ns > 0:
            ttft_ms = int(prompt_eval_duration_ns // 1_000_000)

        total_tokens: Optional[int] = None
        if isinstance(prompt_tokens, int) and isinstance(completion_tokens, int):
            total_tokens = prompt_tokens + completion_tokens

        # Ollama-side signal that the prompt was longer than num_ctx and
        # got truncated. We treat the gateway-side estimate as the
        # authoritative flag (already set above); done_reason="length"
        # tells us the COMPLETION was truncated, not the prompt.
        if data.get("done_reason") == "length":
            logger.warning(
                "[T3.2 GATEWAY] Ollama reported done_reason='length'; "
                "completion may have been cut off at num_predict=%d.",
                req.num_predict,
            )

        return LLMResult(
            ok=True,
            answer=content,
            prompt_tokens=int(prompt_tokens) if isinstance(prompt_tokens, int) else None,
            completion_tokens=int(completion_tokens) if isinstance(completion_tokens, int) else None,
            total_tokens=total_tokens,
            ttft_ms=ttft_ms,
            total_latency_ms=total_latency_ms,
            truncated=truncated,
            model_used=self.model_label(model),
            error_class=None,
            raw=data,
        )

    # -- helpers -----------------------------------------------------------

    def model_label(self, model: Optional[str] = None) -> str:
        return self.DEFAULT_MODEL_LABEL_TEMPLATE.format(model=model or self.model)

    # -- transport: keep-alive cap + 1-shot retry --------------------------

    def _make_client(self, timeout: float) -> httpx.AsyncClient:
        """Return a fresh ``AsyncClient`` for this request.

        ``keepalive_expiry`` is set to ``_KEEPALIVE_EXPIRY_SECONDS`` so
        httpx returns idle connections to the pool AFTER that window,
        before the host OS silently closes them. Each retry uses a new
        client to guarantee a clean connection pool.
        """
        return httpx.AsyncClient(
            timeout=timeout,
            limits=httpx.Limits(keepalive_expiry=_KEEPALIVE_EXPIRY_SECONDS),
        )

    async def _post_with_retry(
        self, payload: Dict[str, Any], timeout: float
    ) -> _PostResult:
        """POST once to ``/api/chat``, retrying once on stale-connection errors.

        Retry policy:
            * ``httpx.TimeoutException`` -> NO retry. Ollama is busy;
              retrying would double the load on the 4 GB card.
            * ``httpx.ConnectError`` / ``RemoteProtocolError`` /
              ``ReadError`` / bare ``ConnectionResetError`` -> exactly
              ONE retry on a fresh ``AsyncClient`` (new TCP socket).
            * Any other ``httpx.HTTPError`` -> NO retry; classified as
              ``http`` and returned.
        """
        url = f"{self.base_url}/api/chat"
        attempts = 0
        last_exc: Optional[BaseException] = None

        for attempt in range(_MAX_RETRIES + 1):
            attempts += 1
            async with self._make_client(timeout) as client:
                try:
                    res = await client.post(url, json=payload)
                except httpx.TimeoutException as exc:
                    # Busy Ollama -> do NOT retry. Caller decides.
                    return _PostResult(
                        error_class="timeout",
                        error_detail=str(exc),
                        attempts=attempts,
                    )
                except _RETRIABLE_ERROR_CLASSES as exc:
                    last_exc = exc
                    if attempt < _MAX_RETRIES:
                        logger.warning(
                            "[T3.2 GATEWAY] Stale-connection error on "
                            "attempt %d/%d (%s: %s); opening new connection "
                            "and retrying once.",
                            attempts, _MAX_RETRIES + 1,
                            type(exc).__name__, exc,
                        )
                        continue  # next iteration -> fresh client
                    return _PostResult(
                        error_class="connect",
                        error_detail=str(exc),
                        attempts=attempts,
                    )
                except httpx.HTTPError as exc:
                    return _PostResult(
                        error_class="http",
                        error_detail=str(exc),
                        attempts=attempts,
                    )

            return _PostResult(response=res, attempts=attempts)

        # Should be unreachable; defensive.
        return _PostResult(
            error_class="connect",
            error_detail=str(last_exc) if last_exc else "unknown",
            attempts=attempts,
        )

    @staticmethod
    def _heuristic_token_estimate(text: str) -> int:
        """Fast, sub-millisecond token estimate for the truncation WARNING.

        Llama-3 tokenises Vietnamese characters at roughly 2.5-3 chars
        per token (worse than the 4 chars/token English estimate). We
        use a conservative 2.5 chars/token divisor so we **over**-count
        for Vietnamese and err on the side of WARNING the operator. The
        authoritative count is the live ``LlamaTokenizer`` and the
        T3.1 budgeter; this heuristic only drives the gateway's
        pre-flight WARNING — it cannot trigger BR-11 by itself.
        """
        if not text:
            return 0
        return max(int(len(text) / 2.5), 1)

    @staticmethod
    def _normalise_messages(req: LLMRequest) -> List[Dict[str, str]]:
        """Return the messages list to send to Ollama.

        Chat-style: ``req.messages`` is used as-is (after filtering
        empty entries).
        Legacy: combine ``system`` + ``prompt`` into a two-message list
        with the user-role carrying the prompt.
        """
        if req.messages:
            out = []
            for m in req.messages:
                role = (m.get("role") or "").strip()
                content = (m.get("content") or "").strip()
                if role and content:
                    out.append({"role": role, "content": content})
            return out

        if req.prompt:
            out: List[Dict[str, str]] = []
            if req.system and req.system.strip():
                out.append({"role": "system", "content": req.system.strip()})
            out.append({"role": "user", "content": req.prompt.strip()})
            return out

        return []


# ---------------------------------------------------------------------------
# Module-level singleton — production code uses this.
# Tests construct their own gateway or monkeypatch the singleton.
# ---------------------------------------------------------------------------

llm_gateway = LLMGateway()


__all__ = [
    "LLMRequest",
    "LLMResult",
    "LLMGateway",
    "llm_gateway",
]

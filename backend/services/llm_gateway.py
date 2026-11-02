


from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import httpx

from core.config import settings

logger = logging.getLogger("uvicorn.error")



@dataclass
class LLMRequest:
    """One LLM call. Caller fills in ``messages`` or ``prompt`` + ``system``.

    ``messages`` is preferred (chat-style, mirrors Ollama ``/api/chat``).
    ``prompt`` + ``system`` is provided as a convenience for callers that
    already have a composed string from CAA.
    """

    messages: Optional[List[Dict[str, str]]] = None
    prompt: Optional[str] = None
    system: Optional[str] = None

    model: Optional[str] = None
    temperature: float = 0.3
    top_p: float = 0.9
    num_predict: int = 600

    stop: Optional[List[str]] = None

    stream: bool = False

    timeout_seconds: Optional[float] = None


@dataclass
class LLMStreamEvent:
    """One chunk from a streaming Ollama call."""

    delta: str = ""
    done: bool = False
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    ttft_ms: Optional[int] = None
    model_used: str = ""
    error_class: Optional[str] = None
    truncated: bool = False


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
    error_class: Optional[str] = None
    raw: Optional[Dict[str, Any]] = None


                                                                            
                                                                     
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



_TEMPLATE_ARTIFACTS: tuple = (
    "<|start_header_id|>",
    "<|end_of_text|>",
    "<|eot_id|>",
    "<|begin_of_text|>",
    "<|end_header_id|>",
    "<|python_tag|>",
    "<|image|>",
    "<<SYS>>",
    "<</SYS>>",
    "[INST]",
    "[/INST]",
    "assistant:",
    "Assistant:",
    "assistant ：",
)


_TEMPLATE_ARTIFACT_RE = re.compile(
    r"(?m)^[ \t]*(?:"
    + "|".join(re.escape(t) for t in _TEMPLATE_ARTIFACTS)
    + r")"
)


def _strip_template_artifacts(text: str) -> str:
    """Cut everything from the first chat-template artifact onward.

    The model can sometimes emit ``assistant:`` (or the
    ``<|start_header_id|>`` token) as plain text when the chat
    template does not stop the model cleanly. We strip from the
    FIRST line-start occurrence onward so the answer text stays
    clean.
    """
    if not text:
        return text
    m = _TEMPLATE_ARTIFACT_RE.search(text)
    if not m:
        return text
    return text[: m.start()].rstrip()


class LLMGateway:
    """Thin async adapter around Ollama's ``/api/chat`` endpoint.

    Construction is cheap; one instance is reused across requests. Tests
    can construct their own with a custom ``base_url`` pointing at an
    httpx MockTransport.
    """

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
        self.default_timeout_seconds = float(
            default_timeout_seconds
            if default_timeout_seconds is not None
            else settings.OLLAMA_HTTP_TIMEOUT
        )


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

                                                                
                                                               
                                                                   
                                                              
                                                                      
        flat_prompt = "\n".join((m.get("content") or "") for m in messages)
        approx_tokens = self._heuristic_token_estimate(flat_prompt)
        truncated = approx_tokens > self.num_ctx
        if truncated:
            logger.warning(
                "[LLM GATEWAY] Prompt token estimate (%d, heuristic) "
                "EXCEEDS OLLAMA_NUM_CTX=%d. Ollama will likely truncate. "
                "Inspect the upstream context build (BR-11 / NFR-05).",
                approx_tokens, self.num_ctx,
            )

        payload = {
            "model": model,
            "messages": messages,
            "stream": bool(req.stream),
            "keep_alive": settings.OLLAMA_KEEP_ALIVE,
            "options": {
                "temperature": float(req.temperature),
                "top_p": float(req.top_p),
                "num_ctx": int(self.num_ctx),
                "num_predict": int(req.num_predict),
            },
        }
        if req.stop:
            payload["options"]["stop"] = list(req.stop)

        t0 = time.perf_counter()
        post = await self._post_with_retry(payload, timeout)
        total_latency_ms = int((time.perf_counter() - t0) * 1000)

        if post.error_class == "timeout":
            logger.warning(
                "[LLM GATEWAY] Ollama request timed out after %dms (timeout=%ss, model=%s).",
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
            logger.warning(
                "[LLM GATEWAY] Ollama transport failure: error_class=%s "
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
                "[LLM GATEWAY] Ollama returned HTTP %s: %s",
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
            logger.warning("[LLM GATEWAY] Ollama returned non-JSON body: %s", exc)
            return LLMResult(
                ok=False, answer=None,
                prompt_tokens=None, completion_tokens=None, total_tokens=None,
                ttft_ms=None,
                total_latency_ms=total_latency_ms,
                truncated=False,
                model_used=self.model_label(model),
                error_class="http",
            )

        content = ((data.get("message") or {}).get("content")) or ""

        content = _strip_template_artifacts(content)

        if not content.strip():
            logger.warning(
                "[LLM GATEWAY] Ollama returned an empty response for model '%s'.",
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

                                                                
        ttft_ms: Optional[int] = None
        if isinstance(prompt_eval_duration_ns, (int, float)) and prompt_eval_duration_ns > 0:
            ttft_ms = int(prompt_eval_duration_ns // 1_000_000)

        total_tokens: Optional[int] = None
        if isinstance(prompt_tokens, int) and isinstance(completion_tokens, int):
            total_tokens = prompt_tokens + completion_tokens

        if data.get("done_reason") == "length":
            logger.warning(
                "[LLM GATEWAY] Ollama reported done_reason='length'; "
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


    def model_label(self, model: Optional[str] = None) -> str:
        return self.DEFAULT_MODEL_LABEL_TEMPLATE.format(model=model or self.model)

    def _build_chat_payload(self, req: LLMRequest, model: str) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": model,
            "messages": self._normalise_messages(req),
            "stream": True,
            "keep_alive": settings.OLLAMA_KEEP_ALIVE,
            "options": {
                "temperature": float(req.temperature),
                "top_p": float(req.top_p),
                "num_ctx": int(self.num_ctx),
                "num_predict": int(req.num_predict),
            },
        }
        if req.stop:
            payload["options"]["stop"] = list(req.stop)
        return payload

    async def ask_stream(self, req: LLMRequest) -> AsyncIterator[LLMStreamEvent]:
        """Yield raw deltas from Ollama ``/api/chat`` as they arrive."""
        model = req.model or self.model
        timeout = float(
            req.timeout_seconds if req.timeout_seconds is not None
            else self.default_timeout_seconds
        )
        messages = self._normalise_messages(req)
        if not messages:
            yield LLMStreamEvent(
                done=True, model_used=self.model_label(model),
                error_class="empty",
            )
            return
        payload = self._build_chat_payload(req, model)
        url = f"{self.base_url}/api/chat"
        t0 = time.perf_counter()
        ttft_ms: Optional[int] = None
        first_token = True
        try:
            async with self._make_client(timeout) as client:
                async with client.stream("POST", url, json=payload) as res:
                    if res.status_code != 200:
                        yield LLMStreamEvent(
                            done=True, model_used=self.model_label(model),
                            error_class="http",
                        )
                        return
                    saw_done = False
                    async for data in _parse_ollama_chat_stream(res):
                        content = ((data.get("message") or {}).get("content")) or ""
                        if content:
                            if first_token:
                                ttft_ms = int((time.perf_counter() - t0) * 1000)
                                first_token = False
                            yield LLMStreamEvent(
                                delta=content, done=False, ttft_ms=None,
                                model_used=self.model_label(model),
                            )
                        if data.get("done"):
                            saw_done = True
                            yield LLMStreamEvent(
                                done=True,
                                prompt_tokens=data.get("prompt_eval_count")
                                if isinstance(data.get("prompt_eval_count"), int) else None,
                                completion_tokens=data.get("eval_count")
                                if isinstance(data.get("eval_count"), int) else None,
                                ttft_ms=ttft_ms,
                                model_used=self.model_label(model),
                            )
                            return
                    if not saw_done:
                        # Upstream EOF without done:true: partial output only.
                        yield LLMStreamEvent(
                            done=True, ttft_ms=ttft_ms,
                            model_used=self.model_label(model),
                            error_class="truncated",
                            truncated=True,
                        )
                        return
        except asyncio.CancelledError:
            raise
        except httpx.TimeoutException:
            yield LLMStreamEvent(
                done=True, model_used=self.model_label(model),
                error_class="timeout",
            )
            return
        except Exception:
            yield LLMStreamEvent(
                done=True, model_used=self.model_label(model),
                error_class="connect",
            )
            return


    def _make_client(self, timeout: float) -> httpx.AsyncClient:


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
                    return _PostResult(
                        error_class="timeout",
                        error_detail=str(exc),
                        attempts=attempts,
                    )
                except _RETRIABLE_ERROR_CLASSES as exc:
                    last_exc = exc
                    if attempt < _MAX_RETRIES:
                        logger.warning(
                            "[LLM GATEWAY] Stale-connection error on "
                            "attempt %d/%d (%s: %s); opening new connection "
                            "and retrying once.",
                            attempts, _MAX_RETRIES + 1,
                            type(exc).__name__, exc,
                        )
                        continue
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

        return _PostResult(
            error_class="connect",
            error_detail=str(last_exc) if last_exc else "unknown",
            attempts=attempts,
        )

    @staticmethod
    def _heuristic_token_estimate(text: str) -> int:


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



llm_gateway = LLMGateway()


async def _parse_ollama_chat_stream(
    response: httpx.Response,
) -> AsyncIterator[Dict[str, Any]]:
    """Yield one parsed dict per Ollama stream line, reassembling split UTF-8 bytes."""
    import codecs

    decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")
    text_buf = ""
    async for chunk in response.aiter_bytes():
        if not chunk:
            continue
        try:
            text_buf += decoder.decode(chunk)
        except UnicodeDecodeError:
            continue
        while "\n" in text_buf:
            line, text_buf = text_buf.split("\n", 1)
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except ValueError:
                continue
    try:
        tail = (text_buf + decoder.decode(b"", final=True)).strip()
    except UnicodeDecodeError:
        tail = ""
    if tail:
        try:
            yield json.loads(tail)
        except ValueError:
            pass


__all__ = [
    "LLMRequest",
    "LLMResult",
    "LLMStreamEvent",
    "LLMGateway",
    "llm_gateway",
]

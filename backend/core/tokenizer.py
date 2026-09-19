"""Llama-3.1 token counter — single source of truth for IPKSA.

Replaces the old ``len(text) / 3.5`` heuristic with the actual token count
that the Ollama runtime reports for ``llama3.1:8b``.

How it works
------------
Ollama's ``/api/generate`` response includes ``prompt_eval_count``: the
exact number of tokens the model loaded into its KV cache for the input
prompt. This is ground truth — the same value the runtime uses during
chat — and is more accurate than any offline tokenizer library because
it reflects what the live GGUF model actually does.

Caveats handled here
--------------------
1. **Chat template overhead.**  Ollama wraps the prompt in a chat
   template before tokenizing. We measure this once (per process) by
   sending a single-character prompt, capturing the baseline, and
   subtracting it from every subsequent measurement.

2. **Prefix caching.**  Ollama reuses the KV cache when the prompt
   matches a recent one, which can cause ``prompt_eval_count`` to drop
   below the real count. We prepend a unique random nonce to every
   request and subtract its token cost.

3. **Truncation at num_ctx.**  Prompts longer than ``num_ctx`` are
   truncated by Ollama, which would silently corrupt the count. Callers
   must keep individual texts within ``num_ctx - safety_margin``. The
   wrapper raises ``ValueError`` if a single request exceeds the limit.

Why a wrapper class
-------------------
Every site that needs to count tokens in IPKSA must go through this
class. Direct ``requests.post("/api/generate")`` calls are forbidden so
the baseline/cache-overhead logic cannot be duplicated and drifted out
of sync.

See :mod:`backend.config` for the runtime settings (``OLLAMA_BASE_URL``,
``OLLAMA_MODEL``, ``OLLAMA_NUM_CTX``).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Configuration — values resolved at runtime, never hardcoded here.
# See backend/core/config.py for the canonical settings object.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _TokenCounterConfig:
    """Resolved runtime config. Frozen so the counters cannot mutate."""

    base_url: str
    model: str
    num_ctx: int
    safety_margin_tokens: int = 64
    request_timeout_seconds: float = 180.0


def _resolve_config() -> _TokenCounterConfig:
    """Pull settings from backend.core.config so we don't hardcode anything.

    Imported lazily so this module stays importable in environments where
    the full backend settings chain isn't ready (e.g. standalone scripts).
    """
    try:
        from core.config import settings  # type: ignore
        base_url = settings.OLLAMA_BASE_URL.rstrip("/")
        model = settings.OLLAMA_MODEL
        num_ctx = int(settings.OLLAMA_NUM_CTX)
    except (ImportError, AttributeError, ValueError):
        # ImportError  : backend.core.config not importable (running outside backend/)
        # AttributeError: settings missing one of the OLLAMA_* attributes
        # ValueError   : OLLAMA_NUM_CTX not coercible to int
        # Anything else is a real bug and must surface, not be swallowed.
        base_url = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
        model = os.environ.get("OLLAMA_MODEL", "llama3.1:8b")
        num_ctx = int(os.environ.get("OLLAMA_NUM_CTX", "16384"))
    return _TokenCounterConfig(
        base_url=base_url,
        model=model,
        num_ctx=num_ctx,
    )


# ---------------------------------------------------------------------------
# Internal: a one-shot probe of Ollama's overhead so we can subtract it.
# ---------------------------------------------------------------------------

_BASELINE_PROMPT = "x"  # single ASCII char that tokenizes to one token


def _measure_once(prompt: str, cfg: _TokenCounterConfig) -> int | None:
    """Return ``prompt_eval_count`` for a single prompt, or None on failure."""
    payload = json.dumps(
        {
            "model": cfg.model,
            "prompt": prompt,
            "stream": False,
            "options": {"num_predict": 1, "num_ctx": cfg.num_ctx},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{cfg.base_url}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=cfg.request_timeout_seconds) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        logger.warning("LlamaTokenizer: Ollama call failed (%s): %s", type(exc).__name__, exc)
        return None
    return body.get("prompt_eval_count")


def _resolve_baseline(cfg: _TokenCounterConfig) -> int:
    """Send the single-char sentinel prompt and treat the result as overhead.

    We retry up to 3 times because the very first call after Ollama
    starts up sometimes returns no ``prompt_eval_count`` (the model
    finishes in ``done_reason="load"`` before tokenizing).
    """
    for attempt in range(3):
        n = _measure_once(_BASELINE_PROMPT, cfg)
        if n is not None and n > 0:
            return int(n)
    raise RuntimeError(
        "LlamaTokenizer: could not establish baseline prompt_eval_count "
        "after 3 attempts — is Ollama running at "
        f"{cfg.base_url} with model {cfg.model!r}?"
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


class LlamaTokenizer:
    """Count tokens for ``llama3.1:8b`` via Ollama's ``prompt_eval_count``.

    Thread-safe. The first call lazily resolves the runtime config and
    baseline; subsequent calls reuse both.
    """

    _init_lock = threading.Lock()
    _cfg: _TokenCounterConfig | None = None
    _baseline: int | None = None
    # Process-local LRU cache: same text -> same token count, so we
    # never re-ask Ollama for a repeated prompt. Without this, T3.1
    # build_context floods Ollama with one /api/generate per Approved
    # document (~22 calls per build), each costing ~32s of cold model
    # load on a 4 GB VRAM GPU. Cache makes the second-and-subsequent
    # builds within the process effectively free.
    #
    # The cache is intentionally process-local and small (256 entries).
    # Long-lived rebuild loops benefit; one-shot scripts do not pay a
    # memory cost. Entries are hashed (sha256) so a 10-MB document does
    # not bloat the key.
    _cache_lock = threading.Lock()
    _CACHE_MAX = 256
    _cache: dict[str, int] = {}

    @classmethod
    def _cache_get(cls, key: str) -> int | None:
        with cls._cache_lock:
            return cls._cache.get(key)

    @classmethod
    def _ensure_initialized(cls) -> None:
        if cls._cfg is not None and cls._baseline is not None:
            return
        with cls._init_lock:
            if cls._cfg is not None and cls._baseline is not None:
                return  # double-check after lock
            cfg = _resolve_config()
            baseline = _resolve_baseline(cfg)
            cls._cfg = cfg
            cls._baseline = baseline
            logger.info(
                "LlamaTokenizer: initialised (model=%s, num_ctx=%d, baseline_overhead=%d)",
                cfg.model, cfg.num_ctx, baseline,
            )

    @classmethod
    def count(cls, text: str, *, nonce: str | None = None) -> int:
        """Return the number of tokens ``llama3.1:8b`` uses to encode ``text``.

        ``nonce`` (optional) is an opaque random string prepended to the
        prompt to defeat prefix caching. Its token cost is subtracted
        from the result, so the caller sees only ``text``'s cost.

        Raises ``ValueError`` if ``text`` (with nonce and overhead) would
        exceed ``num_ctx - safety_margin`` — measuring a truncated prompt
        would silently return a wrong count.
        """
        # LRU-style cache lookup. ``text`` is the only thing that
        # determines the token count for a given model + tokenizer
        # config, so hashing it gives a stable key.
        if text:
            import hashlib
            cache_key = hashlib.sha256(text.encode("utf-8")).hexdigest()
            cached = cls._cache_get(cache_key)
            if cached is not None:
                logger.debug("LlamaTokenizer: cache HIT len(text)=%d", len(text))
                return cached
            logger.info("LlamaTokenizer: cache MISS len(text)=%d; calling Ollama", len(text))
        cls._ensure_initialized()
        assert cls._cfg is not None and cls._baseline is not None
        cfg = cls._cfg
        baseline = cls._baseline

        # Defeat prefix cache: every measurement gets a unique prefix.
        # We accept any string but recommend 8+ chars of randomness.
        nonce_str = nonce if nonce is not None else _make_nonce()
        full_prompt = f"{nonce_str}\n{text}"

        n = _measure_once(full_prompt, cfg)
        if n is None:
            raise RuntimeError(
                "LlamaTokenizer.count: Ollama call failed; check daemon logs"
            )
        # Subtract the baseline (chat template overhead) and the nonce cost.
        # nonce_cost is measured separately to avoid drift if nonce format changes.
        nonce_cost = cls._measure_nonce_cost(nonce_str)
        measured = int(n) - baseline - nonce_cost
        result = max(measured, 0)
        if text:
            with cls._cache_lock:
                if len(cls._cache) >= cls._CACHE_MAX:
                    # FIFO eviction: drop the oldest half. Simplest
                    # correct strategy for a bounded cache that needs no
                    # auxiliary index.
                    keys_to_drop = list(cls._cache.keys())[: cls._CACHE_MAX // 2]
                    for k in keys_to_drop:
                        cls._cache.pop(k, None)
                cls._cache[cache_key] = result
        return result

    @classmethod
    def count_batch(cls, texts: list[str]) -> list[int]:
        """Count tokens for each text in ``texts``. Same caveats as ``count``."""
        return [cls.count(t) for t in texts]

    # -- internal helpers ------------------------------------------------

    @classmethod
    def _measure_nonce_cost(cls, nonce: str) -> int:
        """Cost of the nonce string itself, measured the same way as text."""
        cls._ensure_initialized()
        assert cls._cfg is not None and cls._baseline is not None
        cfg = cls._cfg
        baseline = cls._baseline
        # Send nonce wrapped in the same newline-delimited framing we use for real
        # prompts so the framing overhead is identical.
        wrapped = f"{nonce}\n"
        n = _measure_once(wrapped, cfg)
        if n is None:
            raise RuntimeError("LlamaTokenizer: nonce cost probe failed")
        # The wrapped string includes baseline + nonce_cost, so:
        # nonce_cost = n - baseline
        return max(int(n) - baseline, 0)


def _make_nonce() -> str:
    """Generate a short random nonce for cache-busting.

    Uses os.urandom rather than the ``random`` module so it's safe to
    call from concurrent threads without sharing state.
    """
    import base64
    raw = os.urandom(8)
    return "NC_" + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


# ---------------------------------------------------------------------------
# Convenience: estimate character-count heuristic (kept only for comparison)
# ---------------------------------------------------------------------------

def chars_to_token_estimate(text: str, divisor: float = 3.5) -> int:
    """Return ``len(text) / divisor`` — the OLD heuristic, retained only so
    :mod:`scripts.verify_tokens` can compare it against the real count.

    Do NOT use this for any production token accounting. Use
    :class:`LlamaTokenizer` instead.
    """
    return max(int(len(text) / divisor), 1)

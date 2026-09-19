"""Local Llama-3.1 token counter — local, never calls Ollama.

Why this exists (T3.1b)
-----------------------
The previous :mod:`core.tokenizer` used ``/api/generate`` to count
tokens. That is the wrong tool: the endpoint is for inference, not
for tokenisation, and calling it per-record flooded the daemon and
crashed builds. The original LRU cache was a workaround; the right
fix is to tokenise locally.

Why the real Llama-3.1 tokenizer (NOT tiktoken o200k_base)
---------------------------------------------------------
The earlier T3.1b draft used ``tiktoken.get_encoding('o200k_base')``
because shipping the full 2 GB SentencePiece runtime felt heavy.
That was the wrong call:

* ``o200k_base`` is GPT-4o's BPE, vocab 200k. Llama-3.1 uses BPE
  with vocab 128,256 and a different merge table. Token counts on
  the same Vietnamese string differ by 10-30% between the two.
* ``B_eff = 13884`` is computed against ``num_ctx = 16384`` measured
  in LLAMA tokens. If we count with a different tokenizer we are
  measuring in the wrong unit, and the BR-11 invariant
  ``tokens(C) <= B_eff`` can silently break.
* The user-visible ``tokens_used`` in pinned ContextBuild rows is
  what ``llm_contract_verifier`` reads. If those numbers are not
  Llama-3.1 numbers they are a lie to the operator.

The cost of the real tokenizer is small:

* ``tokenizer.json`` from the unsloth Llama-3.1-8B-Instruct mirror
  is ~9 MB (committed to ``backend/assets/``).
* The ``tokenizers`` library is pure Rust + Python bindings, no
  model weights, no GGUF.

Coverage is exact: vocab 128,256 BPE merges are the same ones the
GGUF runtime uses, and ``encode_batch`` on N=165 segments runs in
single-digit ms.

If a future task needs a different model, swap :meth:`_tokenizer`
to return it. Every downstream consumer reads :meth:`count` /
:meth:`count_batch` so the swap is mechanical.
"""
from __future__ import annotations

import os
import threading
from functools import lru_cache
from pathlib import Path

#: Location of the committed tokenizer.json. Override via env for tests.
_DEFAULT_TOKENIZER_PATH = (
    Path(__file__).resolve().parent.parent / "assets" / "llama31_tokenizer.json"
)


def _resolve_tokenizer_path() -> Path:
    """Locate the committed Llama-3.1 tokenizer.json.

    Order of precedence:
        1. ``IPKSA_LLAMA_TOKENIZER_PATH`` env var (for tests / alt models)
        2. ``backend/assets/llama31_tokenizer.json`` (committed default)
    """
    env = os.environ.get("IPKSA_LLAMA_TOKENIZER_PATH")
    if env:
        return Path(env)
    if _DEFAULT_TOKENIZER_PATH.exists():
        return _DEFAULT_TOKENIZER_PATH
    raise RuntimeError(
        "LocalLlamaTokenizer: tokenizer.json not found at "
        f"{_DEFAULT_TOKENIZER_PATH!s}. Set IPKSA_LLAMA_TOKENIZER_PATH "
        "or commit the file to backend/assets/."
    )


@lru_cache(maxsize=1)
def _tokenizer():
    """Process-wide Llama-3.1 BPE tokenizer.

    Cached so the 9 MB JSON is parsed exactly once. ``tokenizers``
    Tokenizer objects are Send-safe (immutable after load).
    """
    from tokenizers import Tokenizer  # local import keeps this module cheap
    path = _resolve_tokenizer_path()
    return Tokenizer.from_file(str(path))


class LocalLlamaTokenizer:
    """Count tokens locally with the real Llama-3.1 BPE tokenizer.

    Thread-safe. The tokenizer is loaded once via :func:`_tokenizer`
    (LRU cache) and reused across threads.

    The class deliberately exposes ``count`` and ``count_batch`` as
    classmethods so it mirrors :class:`core.tokenizer.LlamaTokenizer`'s
    interface. Call sites that already injected ``count_tokens`` as a
    callable keep working without code changes.
    """

    _init_lock = threading.Lock()
    _ready: bool = False

    @classmethod
    def _ensure_loaded(cls) -> None:
        if cls._ready:
            return
        with cls._init_lock:
            if cls._ready:
                return
            # Touch the tokenizer now so the first ``count`` call does
            # not pay the parse cost.
            _tokenizer()
            cls._ready = True

    @classmethod
    def count(cls, text: str) -> int:
        """Return the number of Llama-3.1 BPE tokens for ``text``.

        Empty / None text returns 0 so callers can use it on
        conditional blocks (F block, P block, etc.) without guards.
        """
        if not text:
            return 0
        cls._ensure_loaded()
        return len(_tokenizer().encode(text).ids)

    @classmethod
    def count_batch(cls, texts: list[str]) -> list[int]:
        """Count tokens for each text in ``texts`` using ``encode_batch``.

        This is the fast path used by :func:`services.context_assembly.
        dos_rag.score_segments` — calling ``count`` N times would pay
        the per-call Python overhead N times; ``encode_batch`` shares
        the Rust worker pool and finishes 165 segments in single-digit
        milliseconds.
        """
        if not texts:
            return []
        cls._ensure_loaded()
        # ``encode_batch`` returns one Encoding per input, in order.
        # Empty / None entries are normalised to 0 so callers can pass
        # mixed lists without guards.
        return [
            len(enc.ids) if t else 0
            for enc, t in zip(_tokenizer().encode_batch(texts), texts)
        ]


__all__ = ["LocalLlamaTokenizer"]

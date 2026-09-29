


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
        f"{_DEFAULT_TOKENIZER_PATH!s}.\n"
        "The tokenizer is generated at install time and not committed.\n"
        "Run: python scripts/setup_tokenizer.py\n"
        "Or set IPKSA_LLAMA_TOKENIZER_PATH to a custom tokenizer.json path."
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

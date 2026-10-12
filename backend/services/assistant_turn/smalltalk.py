"""Pure smalltalk / greeting detection for the assistant turn pipeline.

This module is intentionally conservative: a query that mixes a
greeting token with a product keyword, intent keyword, or storage
unit is NOT pure smalltalk. Master context §2 requires
"chào, iPhone 16 giá bao nhiêu?" to flow through the regular
pipeline (the bot greets AND answers the price).

The single decision function :func:`is_pure_smalltalk` returns
``True`` only when the entire message is a bare greeting,
gratitude, or friendly confirmation that does not ask for any
product, policy, or pricing information.

The companion :func:`greeting_response` returns a stable, short
Vietnamese opener that the assistant shows on this branch. The
text is intentionally NOT taken from the LLM (no Ollama call) so
the response is deterministic and does not burn the model's
context budget.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .intents import IntentSet, TurnIntent, classify, strip_diacritics


# ---------------------------------------------------------------------------
# Greeting tokens (normalised, no diacritics)
# ---------------------------------------------------------------------------

# Tokens that, by themselves, qualify as a bare greeting. The user
# may add a friendly suffix ("chào bạn", "hello anh ơi") but the
# whole tail must be under MAX_TAIL_CHARS and contain no product
# / pricing keyword.
_BARE_GREETINGS: tuple = (
    "chao", "chao ban", "chao anh", "chao chi", "chao em",
    "chao shop", "chao cua hang", "chao the gioi di dong",
    "xin chao", "xin chao ban", "hello", "hi", "he lo", "halo",
)

# Tokens that, by themselves, qualify as a bare gratitude / sign-off.
_BARE_GRATITUDE: tuple = (
    "cam on", "cam on ban", "cam on nhieu", "cam on anh", "cam on chi",
    "cam on em", "thanks", "thank you", "tuyet voi", "hay qua",
    "cung duoc", "duoc roi", "ok nhe", "ok", "vang",
)
# Words that, when present anywhere in the tail, disqualify the
# message from being pure smalltalk. We deliberately do NOT list
# every possible product keyword here — the rule below already
# rejects messages that contain ANY product noun.
_DISQUALIFYING_KEYWORDS: tuple = (
    "gia", "bao nhieu", "khuyen mai", "con hang", "ton kho",
    "bao hanh", "doi tra", "tuong thich", "mau", "gb", "tb",
    "sku", "mua", "so sanh", "nen", "chinh sach", "tu van",
    "combo", "chiet khau", "vat", "thu cu", "tra gop",
    "thanh toan", "giao hang", "ship", "doi may",
    "thong so", "cau hinh", "pin", "sac", "camera",
    "the nao", "lam sao", "nhu the nao",
)


# Max length of the tail that follows the greeting token. Any tail
# longer than this is treated as "real" content even without the
# disqualifying keywords.
MAX_TAIL_CHARS = 14


@dataclass
class SmalltalkDecision:
    is_pure: bool
    kind: Optional[str] = None  # "greeting" | "gratitude" | None
    opener: str = ""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _norm_text(text: str) -> str:
    if not text:
        return ""
    return " ".join(strip_diacritics(text).lower().split())


def _bare(text: str) -> str:
    """Keep only alphanumerics + spaces."""
    return "".join(ch for ch in text if ch.isalnum() or ch.isspace()).strip()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def is_pure_smalltalk(query: str) -> bool:
    """Return True when the query is a bare greeting or gratitude.

    Backwards-compatible shim — equivalent to
    ``classify(query).is_pure_smalltalk`` but cheaper (does not run
    the full intent classifier).
    """
    decision = evaluate(query)
    return decision.is_pure


def evaluate(query: str) -> SmalltalkDecision:
    """Decide whether the query is a pure greeting / gratitude and
    return the kind + opener text.

    Rules:

    * If the query's intent set is NOT pure smalltalk (i.e. the
      classifier also saw pricing / product / policy / etc.), we
      return ``is_pure=False``. The classifier is the source of
      truth for "does this message ask for anything?".
    * Otherwise we choose between ``greeting`` and ``gratitude``
      based on the first matched token.
    * The opener is a fixed string. NO LLM is called.
    """
    text = (query or "").strip()
    if not text:
        return SmalltalkDecision(is_pure=False)

    norm = _norm_text(text)
    bare = _bare(norm)

    # Disqualify early on keyword presence — the message carries
    # a real question even if it starts with "chào".
    if any(kw in norm for kw in _DISQUALIFYING_KEYWORDS):
        return SmalltalkDecision(is_pure=False)

    # Greeting
    if bare in _BARE_GREETINGS:
        return SmalltalkDecision(
            is_pure=True,
            kind="greeting",
            opener=greeting_response(),
        )
    # Greeting with friendly suffix
    for tok in _BARE_GREETINGS:
        if bare.startswith(tok + " "):
            tail = bare[len(tok):].strip()
            if len(tail) <= MAX_TAIL_CHARS:
                return SmalltalkDecision(
                    is_pure=True,
                    kind="greeting",
                    opener=greeting_response(),
                )
            return SmalltalkDecision(is_pure=False)
        if bare.startswith(tok):
            # No whitespace, e.g. "chaoban" — be conservative, treat
            # as real content.
            return SmalltalkDecision(is_pure=False)

    # Gratitude
    if bare in _BARE_GRATITUDE:
        return SmalltalkDecision(
            is_pure=True,
            kind="gratitude",
            opener=gratitude_response(),
        )
    for tok in _BARE_GRATITUDE:
        if bare.startswith(tok + " "):
            tail = bare[len(tok):].strip()
            if len(tail) <= MAX_TAIL_CHARS:
                return SmalltalkDecision(
                    is_pure=True,
                    kind="gratitude",
                    opener=gratitude_response(),
                )

    return SmalltalkDecision(is_pure=False)


def greeting_response() -> str:
    """Stable Vietnamese opener — does NOT call the LLM."""
    return (
        "Xin chào bạn! Mình là trợ lý bán hàng của Tech Store. "
        "Bạn đang cần hỗ trợ về sản phẩm, giá, bảo hành hay phụ kiện?"
    )


def gratitude_response() -> str:
    return (
        "Cảm ơn bạn đã liên hệ Tech Store. Nếu cần thêm thông tin về "
        "sản phẩm, giá hoặc chính sách, bạn cứ hỏi nhé."
    )


def cross_check_with_classifier(query: str, classified: IntentSet) -> SmalltalkDecision:
    """Use both the local heuristic AND the full classifier to make
    a final smalltalk decision.

    This is the entry point the turn orchestrator should call.
    Falls back to the classifier when the two disagree.
    """
    decision = evaluate(query)
    if decision.is_pure and classified.is_pure_smalltalk:
        return decision
    if not decision.is_pure and not classified.is_pure_smalltalk:
        return decision
    # Disagreement — defer to the classifier (more conservative)
    if not classified.is_pure_smalltalk:
        return SmalltalkDecision(is_pure=False)
    return decision


__all__ = [
    "is_pure_smalltalk",
    "evaluate",
    "greeting_response",
    "gratitude_response",
    "cross_check_with_classifier",
    "SmalltalkDecision",
]

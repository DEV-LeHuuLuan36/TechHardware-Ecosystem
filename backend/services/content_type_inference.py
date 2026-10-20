"""Deterministic content-type inference for the "Trả lời khách hàng" flow.

The Sales Portal no longer shows three manual content-type buttons
(Trả lời khách hàng / Báo giá số lượng lớn / Kịch bản CSKH). The Sales
picks a single function ("Trả lời khách hàng") plus an optional tone,
then just types what the customer said. We decide — from the wording
alone, never from an LLM call — which concrete ``content_type`` the
draft should use:

* ``quote_email``    → the message talks about a bulk/wholesale quote
* ``cskh_script``    → the message asks for a follow-up-care script
* ``customer_reply`` → everything else (the safe default)

Marketing types (``marketing_post`` / ``marketing_description``) are NOT
inferred here: the caller owns that choice explicitly through the
Marketing content-type dropdown.

Design rules:

* Pure string work — no network, no DB, no LLM. The inference runs on
  every send, so it must stay cheap and deterministic.
* Reuses :func:`services.assistant_turn.intents.classify` so the
  assistant and the content flow agree on what counts as a bulk order
  (``quantity_discount``) or a business quote (``policy_business``).
* Vietnamese diacritics are stripped before matching so "BÁO GIÁ",
  "bao gia" and "Báo giá!" all resolve to the same bucket.
* The default is the *safest* type (``customer_reply``). We only
  escalate to a specialised template when the message clearly asks for
  it; a false positive would write the wrong document shape.
"""

from __future__ import annotations

from services.assistant_turn.intents import TurnIntent, classify, strip_diacritics

#: Default when nothing matches. Also the type that never needs extra
#: rule-engine figures.
DEFAULT_CONTENT_TYPE = "customer_reply"

#: All types this module is allowed to return.
INFERABLE_CONTENT_TYPES = frozenset(
    {"customer_reply", "quote_email", "cskh_script"}
)


def _norm(text: str) -> str:
    """Lower-case + strip diacritics + collapse whitespace."""
    if not text:
        return ""
    return " ".join(strip_diacritics(text).lower().split())


# ---------------------------------------------------------------------------
# Keyword tables. Matched as substrings of the normalised message.
# ---------------------------------------------------------------------------

#: Bulk quote / wholesale order. Deliberately narrow: the message must
#: mention quoting OR a volume/order context, not merely the word "giá"
#: (that alone is a normal customer question).
# NOTE: every entry is already diacritic-stripped, because
# :func:`_norm` strips them before matching. Writing "báo giá" here
# would never match.
_QUOTE_PHRASES: tuple[str, ...] = (
    "bao gia",
    "bang gia",
    "bang gia si",
    "mua si",
    "mua so luong lon",
    "so luong lon",
    "don hang lon",
    "hop dong",
    "hop dong bao gia",
    "gia doanh nghiep",
    "bao gia doanh nghiep",
    "chiet khau so luong",
    "gia theo so luong",
)

#: Quantity that signals a bulk context. Matches "50 may", "mua 30 cai",
#: "sl 100". Like every other table here, the entries are
#: diacritic-stripped.
_QUANTITY_RE_TOKENS = (
    "mua 10",
    "mua 20",
    "mua 30",
    "mua 50",
    "mua 100",
    "mua so luong lon",
    "sl 10",
    "sl 20",
    "sl 50",
    "sl 100",
    "so luong 10",
    "so luong 20",
    "so luong 50",
    "so luong 100",
)

#: Customer-care / after-sales script. These messages ask for a
#: *follow-up flow*, not an answer to a product question.
_CSKH_PHRASES: tuple[str, ...] = (
    "kich ban cskh",
    "script cskh",
    "script zalo",
    "kich ban cham soc",
    "kich ban chăm sóc",
    "nhac khach",
    "nhắc khách",
    "goi nho khach",
    "gọi nhở khách",
    "theo doi don hang",
    "cham soc sau ban",
    "theo doi khach",
    "goi xac nhan don",
    "gọi xác nhận đơn",
    "xac nhan don hang",
    "lien lac khach hang",
    "zalo khach",
    "tin nhan cho khach",
)


def infer_content_type(message: str) -> str:
    """Return the ``content_type`` implied by ``message``.

    The Sales Portal "Trả lời khách hàng" function no longer exposes
    the three sub-type buttons, so this function replaces the manual
    choice. It never returns a marketing type — that is picked
    explicitly in the Marketing content-type dropdown.

    >>> infer_content_type("khách doanh nghiệp mua 50 máy, báo giá giúp em")
    'quote_email'
    >>> infer_content_type("nhắc khách nhớ lấy máy sau 1 tuần")
    'cskh_script'
    >>> infer_content_type("khách hỏi iPhone 18 Pro còn hàng không")
    'customer_reply'
    """
    raw = (message or "").strip()
    if not raw:
        return DEFAULT_CONTENT_TYPE

    norm = _norm(raw)

    # ---- 1. Explicit bulk-quote wording wins. ------------------------
    if any(p in norm for p in _QUOTE_PHRASES):
        return "quote_email"

    # ---- 2. Intent signals that mean "this is a bulk order". -------
    # ``QUANTITY_DISCOUNT`` fires on "mua 50", "số lượng lớn",
    # "chiết khấu" etc. A bare price question ("iPhone 18 giá bao
    # nhiêu") does NOT produce it, so there is no false escalation.
    intents = classify(raw)
    if intents.has(TurnIntent.QUANTITY_DISCOUNT):
        return "quote_email"
    if intents.has(TurnIntent.POLICY_BUSINESS):
        return "quote_email"

    # ---- 3. Quantity tokens (covers "50 máy" without "mua"). -------
    if any(tok in norm for tok in _QUANTITY_RE_TOKENS):
        return "quote_email"

    # ---- 4. Follow-up-care script wording. -------------------------
    if any(p in norm for p in _CSKH_PHRASES):
        return "cskh_script"

    # ---- 5. Safe default. -------------------------------------------
    return DEFAULT_CONTENT_TYPE


__all__ = [
    "DEFAULT_CONTENT_TYPE",
    "INFERABLE_CONTENT_TYPES",
    "infer_content_type",
]
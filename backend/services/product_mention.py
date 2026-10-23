"""Resolve the marketing target product from free-text conversation.

The composer no longer forces the Sales to pick a product from a list.
Instead the backend reads the request, matches it against the CURRENT
catalogue snapshot, and decides between four outcomes:

* ``resolved``      — exactly one real product matched.
* ``ambiguous``     — several real products matched; the caller asks the
  Sales to confirm instead of guessing.
* ``not_found``     — nothing in the catalogue matched.
* ``data_unavailable`` — the lookup itself failed. This is deliberately
  distinct from ``not_found`` so a repo/network outage never reads as
  "we have no such product".

Every candidate returned here is a real document from ``repo``; nothing
is invented. Partial / misspelled names resolve to a candidate list for
confirmation rather than an automatic pick.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from services.assistant_turn.intents import strip_diacritics as _strip_diacritics

#: A hit this weak is treated as "no match" rather than a candidate.
_MIN_ACCEPTABLE_SCORE = 1

#: Above this score a single hit is trusted outright.
_CONFIDENT_SCORE = 12

#: Two different products scoring this close together are a tie: the
#: Sales picks, we do not. The margin is absolute because the raw score
#: grows with name length, so a ratio would be length-biased.
_DECISIVE_MARGIN = 40

#: How many candidates to surface when the match is ambiguous.
_MAX_CANDIDATES = 8


@dataclass
class ProductCandidate:
    """One real catalogue product offered to the Sales for confirmation."""

    id: str
    name: str
    brand: str = ""
    variant_label: str | None = None
    list_price: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "brand": self.brand,
            "variant_label": self.variant_label,
            "list_price": self.list_price,
        }


@dataclass
class ProductMentionResult:
    """Outcome of one product-mention resolution attempt."""

    status: str
    product_id: str | None = None
    candidates: list[ProductCandidate] = field(default_factory=list)
    detail: str = ""


#: Request/instruction words that may surround a product name in a
#: Marketing brief. A window (opening/closing, style/format, CTA) adds
#: no catalogue signal, so removing it cannot hide a real match. Stored
#: diacritics-stripped and lower-cased so matching stays O(1).
_INSTRUCTION_WORDS_RAW: tuple[str, ...] = (
    # verbs / campaign nouns
    "viet", "vung", "soan", "tao", "lam", "dung", "bieu", "dat",
    "bai", "post", "dang", "quang", "ba", "cao", "mo", "ta", "mota",
    "gioi", "thieu", "noi", "nhap", "khai", "cap", "nhat", "xuat",
    "chat", "khoang", "khuc",
    # request phrasing
    "cho", "ve", "san", "pham", "cua", "nhom", "hang", "mau", "ma",
    "vai", "can", "muon", "hay", "vui", "long", "giup", "toi", "anh",
    "chi", "em", "minh", "shop", "anh",
    # adjectives / adverbs that decorate the ask
    "hoan", "chinh", "day", "du", "ngan", "gon", "dep", "tuy",
    "tieng", "mot", "hai", "dai", "them", "co", "dau", "ket", "thuc",
    "xac", "minh", "tim", "hieu", "nhu", "theo", "tinh", "huong",
    "dien", "thoi", "trang", "sac", "dung", "luong", "mang", "tai",
    "pin", "nhanh", "ban", "giu", "nguyen", "moi", "con",
    "cau", "rut", "nhe", "dau", "cac", "diem", "loi",
    "vao", "roi", "va", "duoc", "cua", "them",
)

#: Multi-word phrases removed before the word filter runs.
_INSTRUCTION_PHRASES_RAW: tuple[str, ...] = (
    "viet mot bai", "viet bai", "bai viet", "mot bai marketing",
    "bai marketing", "bai dang", "mo ta san pham", "mo ta",
    "bai viet hoan chinh", "hoan chinh", "viet day du",
    "co mo dau", "mo dau", "co ket thuc", "ket thuc",
    "diem noi bat", "noi bat", "loi moi", "moi tim hieu them",
    "tim hieu them", "xac minh", "da xac minh", "duoc xac minh",
    "gioi thieu san pham", "gioi thieu", "viet bai quang ba",
    "bai quang ba", "bai quang cao", "cap nhat", "viet ngan gon",
    "ngan gon", "viet gon", "viet chi tiet", "chi tiet",
)


def _norm_words(raw: tuple[str, ...]) -> frozenset[str]:
    return frozenset(_strip_diacritics(w).lower() for w in raw)


_INSTRUCTION_WORDS: frozenset[str] = _norm_words(_INSTRUCTION_WORDS_RAW)
_INSTRUCTION_PHRASES: tuple[str, ...] = tuple(
    _strip_diacritics(p).lower() for p in _INSTRUCTION_PHRASES_RAW
)


def _instruction_free_queries(text: str) -> list[str]:
    """Return candidate product-name queries, longest run first.

    Marketing briefs name the product inside a sentence. The search
    pipeline AND-matches every token, so instruction words that are not
    in ``FILLER_WORDS`` (``hoàn``, ``chỉnh``, ``xác``, ``mở`` …) would
    reject a product the Sales named verbatim. Each contiguous run of
    non-instruction words is a plausible product name; the caller tries
    them in order and stops at the first that matches, so no run is
    silently discarded.
    """
    lowered = _strip_diacritics((text or "").lower())
    for phrase in _INSTRUCTION_PHRASES:
        lowered = lowered.replace(phrase, " ")

    words = [w for w in re.split(r"[^\w]+", lowered, flags=re.UNICODE) if w]
    runs: list[list[str]] = [[]]
    for w in words:
        if w in _INSTRUCTION_WORDS:
            if runs[-1]:
                runs.append([])
            continue
        runs[-1].append(w)
    if runs[-1]:
        runs.append([])

    # Longest first: a brand+model+storage run is the product name, a
    # stray "câu" is not. Ties keep the original reading order.
    ordered = sorted(
        (r for r in runs if r), key=lambda r: (-len(r), runs.index(r))
    )
    out: list[str] = []
    for run in ordered:
        joined = " ".join(run)
        if joined and joined not in out:
            out.append(joined)
    return out


def _candidate_from_hit(hit: Any) -> ProductCandidate | None:
    doc = getattr(hit, "doc", None) or {}
    if not isinstance(doc, dict):
        return None
    pid = str(doc.get("_id") or "")
    if not pid:
        return None
    return ProductCandidate(
        id=pid,
        name=str(doc.get("name") or "").strip(),
        brand=str(doc.get("brand") or "").strip(),
        variant_label=(str(doc.get("variant_label")).strip()
                       if doc.get("variant_label") else None),
        list_price=(float(doc["list_price"])
                    if isinstance(doc.get("list_price"), (int, float)) else None),
    )


async def resolve_product_mention(
    repo: Any,
    text: str,
    *,
    context_build_id: str | None = None,
) -> ProductMentionResult:
    """Match ``text`` against the live catalogue and classify the result.

    ``context_build_id`` is accepted so a conversation-scoped lookup can
    be added later without changing this signature; the current
    implementation always reads the live catalogue, which is what
    "current data version" means for a Marketing draft.
    """
    query = (text or "").strip()
    if not query:
        return ProductMentionResult(status="not_found", detail="empty_request")

    try:
        from services.product_search import search_products

        result = await search_products(repo, query, limit=_MAX_CANDIDATES)
        if not getattr(result, "items", None):
            # A Marketing request is a brief wrapped around a product
            # name ("viết bài cho <tên>, có mở đầu và lời mời").
            # The search AND-matches every token, so any brief word
            # missing from FILLER_WORDS zeroes the result even though
            # the product is named verbatim. Retry on each
            # instruction-free run, longest first, before declaring
            # not_found.
            for retry in _instruction_free_queries(query):
                if retry == query:
                    continue
                result = await search_products(
                    repo, retry, limit=_MAX_CANDIDATES
                )
                if getattr(result, "items", None):
                    break
    except Exception as exc:  # noqa: BLE001 - any repo fault is "unavailable"
        return ProductMentionResult(status="data_unavailable", detail=str(exc))

    hits = list(getattr(result, "items", None) or [])
    scored: list[tuple[int, ProductCandidate]] = []
    for hit in hits:
        cand = _candidate_from_hit(hit)
        if cand is None:
            continue
        score = int(getattr(hit, "score", 0) or 0)
        if score < _MIN_ACCEPTABLE_SCORE:
            continue
        scored.append((score, cand))

    if not scored:
        return ProductMentionResult(status="not_found", detail="no_catalogue_match")

    scored.sort(key=lambda pair: pair[0], reverse=True)
    best_score, best = scored[0]

    top = [cand for _score, cand in scored]
    names = {cand.name.strip().lower() for cand in top}
    # Variants of ONE product share a name; the caller picks the variant
    # later, so a single name is not an ambiguity.
    if len(names) == 1:
        return ProductMentionResult(status="resolved", product_id=top[0].id)

    # Two DIFFERENT products at the same strength are a tie the Sales
    # must break — picking one here silently invents an intent.
    if len(scored) > 1 and best_score - scored[1][0] < _DECISIVE_MARGIN:
        return ProductMentionResult(
            status="ambiguous",
            candidates=top,
            detail="multiple_catalogue_matches",
        )

    # A clear winner still gets confirmed when the typed name did not
    # actually match it: a typo or a shortened name must not decide the
    # product, and must never add a Pro/Ultra/5G/storage suffix the
    # Sales never wrote.
    if not _is_exact_name(query, top):
        return ProductMentionResult(
            status="ambiguous",
            candidates=top,
            detail="approximate_name_match",
        )

    # One confident hit, typed exactly → use it.
    if len(scored) == 1 or best_score >= _CONFIDENT_SCORE:
        return ProductMentionResult(status="resolved", product_id=best.id)

    return ProductMentionResult(
        status="ambiguous",
        candidates=top,
        detail="multiple_catalogue_matches",
    )


def _is_exact_name(query: str, candidates: list[ProductCandidate]) -> bool:
    """True when ``query`` already names one candidate verbatim.

    Case and surrounding punctuation are ignored because Sales typing
    matters more than exact casing; any real difference in the words
    themselves (a typo, a dropped word, an added suffix) is NOT exact.
    """
    def _key(value: str) -> str:
        cleaned = re.sub(r"[^\w]+", " ", str(value or "").lower())
        return " ".join(cleaned.split())

    wanted = _key(query)
    return any(_key(c.name) == wanted for c in candidates)


def _name_key(value: str) -> str:
    """Normalise a product name for verbatim comparison."""
    cleaned = re.sub(r"[^\w]+", " ", _strip_diacritics(str(value or "").lower()))
    return " ".join(cleaned.split())


async def resolve_named_product(
    repo: Any,
    text: str,
    *,
    max_name_len: int = 90,
) -> ProductMentionResult | None:
    """Find a catalogue product whose full name appears inside ``text``.

    A customer message names the product in the middle of a sentence
    ("Tôi vừa mua Xiaomi Redmi Note 15 Pro 5G 256GB, máy bị lỗi…"),
    so the token search cannot match it: it AND-matches every word of
    the whole sentence. This matcher instead looks for a catalogue name
    written VERBATIM as a substring of the message.

    Only a FULL, unambiguous name counts. A name that appears more than
    once with different products (two variants of one model) stays
    unresolved so the caller never pins the wrong variant.
    """
    haystack = _name_key(text)
    if not haystack:
        return None
    try:
        rows, _total = await repo.search_and_filter(
            search=None, limit=400, in_stock_only=False,
        )
    except Exception:  # noqa: BLE001 - a repo fault is not "no match"
        return None

    hits: dict[str, ProductCandidate] = {}
    for row in rows or []:
        name = str(row.get("name") or "").strip()
        key = _name_key(name)
        if not key or len(key) > max_name_len:
            continue
        if key not in haystack:
            continue
        pid = str(row.get("id") or row.get("_id") or "")
        if not pid:
            continue
        hits.setdefault(key, ProductCandidate(
            id=pid,
            name=name,
            brand=str(row.get("brand") or "").strip(),
            variant_label=(
                str(row.get("variant_label")).strip()
                if row.get("variant_label") else None
            ),
            list_price=(
                float(row["list_price"])
                if isinstance(row.get("list_price"), (int, float)) else None
            ),
        ))

    if not hits:
        return None
    # Longest name wins: "Xiaomi Redmi Note 15 Pro 5G 256GB" is more
    # specific than a shorter name that also occurs inside it.
    best_key = max(hits, key=len)
    best = hits[best_key]
    # Two DIFFERENT products matched at the same specificity: the
    # caller must not pick one.
    same_len = [c for k, c in hits.items() if len(k) == len(best_key)]
    if len({c.id for c in same_len}) > 1:
        return ProductMentionResult(
            status="ambiguous",
            candidates=list(hits.values()),
            detail="multiple_named_products",
        )
    return ProductMentionResult(status="resolved", product_id=best.id)


__all__ = [
    "ProductCandidate",
    "ProductMentionResult",
    "resolve_named_product",
    "resolve_product_mention",
]
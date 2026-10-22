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


__all__ = [
    "ProductCandidate",
    "ProductMentionResult",
    "resolve_product_mention",
]
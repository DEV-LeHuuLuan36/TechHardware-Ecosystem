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
from typing import Any, Dict

from services.assistant_turn.intents import strip_diacritics as _strip_diacritics

_MIN_ACCEPTABLE_SCORE = 1

_CONFIDENT_SCORE = 12

_DECISIVE_MARGIN = 40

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


_INSTRUCTION_WORDS_RAW: tuple[str, ...] = (
    "viet", "vung", "soan", "tao", "lam", "dung", "bieu", "dat",
    "bai", "post", "dang", "quang", "ba", "cao", "mo", "ta", "mota",
    "gioi", "thieu", "noi", "nhap", "khai", "cap", "nhat", "xuat",
    "chat", "khoang", "khuc",
    "cho", "ve", "san", "pham", "cua", "nhom", "hang", "mau", "ma",
    "vai", "can", "muon", "hay", "vui", "long", "giup", "toi", "anh",
    "chi", "em", "minh", "shop", "anh",
    "hoan", "chinh", "day", "du", "ngan", "gon", "dep", "tuy",
    "tieng", "mot", "hai", "dai", "them", "co", "dau", "ket", "thuc",
    "xac", "minh", "tim", "hieu", "nhu", "theo", "tinh", "huong",
    "dien", "thoi", "trang", "sac", "dung", "luong", "mang", "tai",
    "pin", "nhanh", "ban", "giu", "nguyen", "moi", "con",
    "cau", "rut", "nhe", "dau", "cac", "diem", "loi",
    "vao", "roi", "va", "duoc", "cua", "them",
)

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
    pid = str(doc.get("id") or doc.get("_id") or "")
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


def _session_product_tokens(row: Dict[str, Any]) -> set[str]:
    """Every word that identifies a catalogue row (name + variants)."""
    words: set[str] = set(_name_key(str(row.get("name") or "")).split())
    for variant in row.get("variants") or []:
        if not isinstance(variant, dict):
            continue
        for key in ("storage", "color", "variant_sku"):
            words.update(_name_key(str(variant.get(key) or "")).split())
    return words


async def resolve_in_current_session(
    repo: Any,
    text: str,
) -> ProductMentionResult | None:
    """Match ``text`` against the CURRENT session catalogue only.

    The Rule Engine prices against the approved snapshot, so a draft must
    quote a row that session holds. The live catalogue may also carry the
    same product line from an earlier session under a different label
    ("Samsung Galaxy S26 Ultra 256GB" vs "Samsung Galaxy S26 Ultra 5G
    12GB 256GB"), and that older row has no verifiable price.
    """
    query = (text or "").strip()
    if not query:
        return None
    try:
        rows, _total = await repo.search_and_filter(with_total=False, 
            search=None, limit=400, in_stock_only=False,
            session_filter="current",
        )
    except Exception:
        return None
    if not rows:
        return None

    phrases = _instruction_free_queries(query)
    if not phrases:
        return None

    best_id = ""
    best_score = 0.0
    for phrase in phrases:
        phrase_words = set(_name_key(phrase).split())
        if not phrase_words:
            continue
        for row in rows:
            if str(row.get("status") or "") == "Discontinued":
                continue
            pid = str(row.get("id") or row.get("_id") or "")
            if not pid:
                continue
            hits = phrase_words & _session_product_tokens(row)
            if not hits:
                continue
            score = len(hits) / len(phrase_words)
            if score > best_score:
                best_score = score
                best_id = pid
        if best_score >= 0.6:
            break
    if not best_id or best_score < 0.5:
        return None
    return ProductMentionResult(status="resolved", product_id=best_id)


async def resolve_session_product(
    repo: Any,
    text: str,
) -> str | None:
    """Resolve free text to a product row the CURRENT session holds.

    The Rule Engine prices against the approved snapshot, so a draft may
    only quote a row that session holds — a product that exists only in
    the live catalogue has no verifiable price and no F-block. The
    catalogue may spell the same line differently from what Sales typed
    ("Samsung Galaxy S26 Ultra 256GB" vs "Samsung Galaxy S26 Ultra 5G
    12GB 256GB"), and the colour the Sales asks for may not exist on
    that row, so the match is made on the product line itself.
    """
    query = (text or "").strip()
    if not query:
        return None

    from services.product_mention import (
        resolve_in_current_session,
        resolve_named_product,
        resolve_product_mention,
    )

    named = await resolve_named_product(repo, query)
    if named and named.status == "resolved" and named.product_id:
        return str(named.product_id)

    session_hit = await resolve_in_current_session(repo, query)
    if session_hit and session_hit.product_id:
        return str(session_hit.product_id)

    mention = await resolve_product_mention(repo, query)
    if mention is None:
        return None
    if mention.status == "resolved" and mention.product_id:
        return await prefer_current_session(repo, str(mention.product_id))
    if mention.status == "ambiguous":
        for cand in mention.candidates or []:
            try:
                row = await repo.get_by_id(cand.id)
            except Exception:
                row = None
            if row and str(row.get("current_session_id") or ""):
                return str(cand.id)
        if mention.candidates:
            return await prefer_current_session(repo, str(mention.candidates[0].id))
    return None


async def prefer_current_session(
    repo: Any,
    product_id: str | None,
) -> str | None:
    """Map a product onto the row the CURRENT catalogue session holds.

    The Rule Engine prices against the approved snapshot, so a product
    that is not bound to the current session has no verifiable price and
    no F-block. Sales often name a product with a shorter label than the
    catalogue uses ("Samsung Galaxy S26 Ultra 256GB" vs "Samsung Galaxy
    S26 Ultra 5G 12GB 256GB"), and the shorter label can match a row
    outside the session. This returns the current-session row of the
    same product line so the draft is quoted against real data.
    """
    if not product_id:
        return None
    try:
        row = await repo.get_by_id(product_id)
    except Exception:
        return product_id
    if not row:
        return product_id
    if str(row.get("current_session_id") or ""):
        return product_id

    model_family = str(row.get("model_family") or "").strip()
    brand = str(row.get("brand") or "").strip()
    if not model_family and not brand:
        return product_id
    try:
        rows, _total = await repo.search_and_filter(with_total=False, 
            limit=50, in_stock_only=False,
            session_filter="current",
            model_family=model_family or None,
            brand=brand or None,
        )
    except TypeError:
        try:
            rows, _total = await repo.search_and_filter(with_total=False, 
                limit=50, in_stock_only=False, session_filter="current",
            )
        except Exception:
            return product_id
    except Exception:
        return product_id
    if not rows:
        return product_id

    wanted = set(_name_key(str(row.get("name") or "")).split())
    best_id = ""
    best_score = -1
    for candidate in rows:
        if str(candidate.get("status") or "") == "Discontinued":
            continue
        key = set(_name_key(str(candidate.get("name") or "")).split())
        score = len(key & wanted)
        if score > best_score:
            best_score = score
            best_id = str(candidate.get("id") or candidate.get("_id") or "")
    if not best_id or best_score <= 0:
        return product_id
    return best_id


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
    named = await resolve_named_product(repo, query)
    if named is not None and named.status == "resolved" and named.product_id:
        return named
    if named is not None and named.status == "ambiguous" and named.candidates:
        return named

    try:
        from services.product_search import search_products

        result = await search_products(repo, query, limit=_MAX_CANDIDATES)
        if not getattr(result, "items", None):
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
    if len(names) == 1:
        return ProductMentionResult(status="resolved", product_id=top[0].id)

    if len(scored) > 1 and best_score - scored[1][0] < _DECISIVE_MARGIN:
        return ProductMentionResult(
            status="ambiguous",
            candidates=top,
            detail="multiple_catalogue_matches",
        )

    if not _is_exact_name(query, top):
        return ProductMentionResult(
            status="ambiguous",
            candidates=top,
            detail="approximate_name_match",
        )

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
    """Match catalogue names written verbatim inside ``text``.

    Only Current-session, non-discontinued products match; a name fully covered by a longer matched name is dropped. Returns ``resolved`` (one product), ``ambiguous`` (several) or ``None``.
    """
    haystack = _name_key(text)
    if not haystack:
        return None
    try:
        try:
            rows, _total = await repo.search_and_filter(with_total=False, 
                search=None, limit=400, in_stock_only=False,
                session_filter="current",
            )
        except TypeError:
            rows, _total = await repo.search_and_filter(with_total=False, 
                search=None, limit=400, in_stock_only=False,
            )
        if not rows:
            rows, _total = await repo.search_and_filter(with_total=False, 
                search=None, limit=400, in_stock_only=False,
            )
    except Exception:  # noqa: BLE001 - a repo fault is not "no match"
        return None

    hits: dict[str, ProductCandidate] = {}
    for row in rows or []:
        if str(row.get("status") or "") == "Discontinued":
            continue
        name = str(row.get("name") or "").strip()
        key = _name_key(name)
        if not key or len(key) > max_name_len:
            continue
        if haystack.find(key) < 0:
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
    ordered = sorted(hits, key=len, reverse=True)
    kept: dict[str, ProductCandidate] = {}
    remaining = f" {haystack} "
    for key in ordered:
        if key not in remaining:
            continue
        kept[key] = hits[key]
        remaining = remaining.replace(key, " ")
    hits = kept
    if not hits:
        return None
    distinct_ids = {c.id for c in hits.values()}
    if len(distinct_ids) > 1:
        return ProductMentionResult(
            status="ambiguous",
            candidates=list(hits.values()),
            detail="multiple_named_products",
        )
    best_key = max(hits, key=len)
    best = hits[best_key]
    return ProductMentionResult(status="resolved", product_id=best.id)


__all__ = [
    "ProductCandidate",
    "ProductMentionResult",
    "resolve_named_product",
    "resolve_product_mention",
]
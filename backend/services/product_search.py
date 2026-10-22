"""Abbreviation-aware text search for the Sales Portal.

Input: free-text typed by a salesperson (e.g. ``"ip18pm 128 con hang khong"``).
Output: a ranked list of Mongo product documents plus, when nothing
matched, a ``did_you_mean`` suggestion.

Pipeline:
    1. Normalise (lower + strip diacritics).
    2. Split concatenated letters/numbers (``ip18pm128`` -> ``ip 18 pm 128``).
    3. Strip filler words (``con``, ``hang``, ``khong``...).
    4. Expand abbreviations using ``config.abbreviation.ABBREVIATIONS``
       (case-insensitive, whole-token).
    5. Normalise storage tokens (``128`` -> ``128GB``) and colour tokens.
    6. Require every surviving token to match (prefix allowed) against
       the haystack fields. Numbers match the whole numeric word only
       (``18`` does NOT match ``128GB``).
    7. Rank: exact model-line match first; then generic brand hits.
    8. If 0 candidates AND every token has length >= 4, try a one-edit
       fuzzy match and return ``did_you_mean``.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from config.abbreviation import (
    ABBREVIATIONS,
    COLOR_TOKENS,
    FILLER_WORDS,
    STORAGE_TOKENS,
)

from services.assistant_turn.variant_resolution import storage_matches


# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------


@dataclass
class SearchTokens:
    """Result of normalising + expanding a user query."""

    raw: str
    normalized: str
    original_tokens: List[str] = field(default_factory=list)
    filler_tokens: List[str] = field(default_factory=list)
    expanded_tokens: List[str] = field(default_factory=list)
    storage_tokens: List[str] = field(default_factory=list)
    color_tokens: List[str] = field(default_factory=list)
    number_tokens: List[str] = field(default_factory=list)

    #: Glued model designators ("s25", "a56", "reno16", "x9d"). The
    #: catalogue writes them glued too, so they are matched as whole
    #: words instead of being split into a letter plus a number.
    model_tokens: List[str] = field(default_factory=list)

    #: The query as a diacritics-stripped phrase, one word per token
    #: the user typed. Used to score "the name starts with the query"
    #: above "the name merely contains the query".
    phrase: str = ""


@dataclass
class SearchHit:
    """A matched Mongo product document plus the variants that survived."""

    doc: Dict[str, Any]
    score: int
    matched_variant_sku: Optional[str]
    matched_capacity: Optional[str] = None
    matched_color: Optional[str] = None


@dataclass
class SearchResult:
    """Top-level return type from :func:`search_products`."""

    items: List[SearchHit]
    did_you_mean: Optional[str] = None
    elapsed_ms: int = 0


# ---------------------------------------------------------------------------
# Normalisation helpers
# ---------------------------------------------------------------------------


def _strip_diacritics(text: str) -> str:
    """Lowercase + drop Vietnamese diacritics (``đen`` -> ``den``)."""
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFKD", text.lower())
    out = []
    for ch in nfkd:
        if unicodedata.combining(ch):
            continue
        # Map the Vietnamese 'đ' specifically; NFKD doesn't decompose it.
        out.append("d" if ch == "đ" else ch)
    return "".join(out)


def _split_letters_and_numbers(token: str) -> List[str]:
    """Split ``ip18pm128`` into ``[ip, 18, pm, 128]``.

    Storage / colour tokens (e.g. ``128GB``, ``1TB``) and brand
    abbreviations are kept whole so the downstream matcher can
    recognise them.
    """
    low = token.lower()
    # 1. Storage alias — keep the unit suffix attached.
    for forms in STORAGE_TOKENS.values():
        for f in forms:
            if low == f.lower():
                return [token]
    # 2. Colour alias — single-word colours stay whole.
    for forms in COLOR_TOKENS.values():
        for f in forms:
            if low == f.lower():
                return [token]
    # 3. Network generation — keep "5G" whole. Splitting it into
    #    ["5", "G"] makes the matcher require the bare "G" word, which
    #    no product name carries, so "Xiaomi Redmi Note 15 Pro 5G
    #    256GB" never matches its catalogue row.
    if re.fullmatch(r"[345]g", low):
        return [token]
    # 3b. Glued model designator ("s25", "a56", "x9d"). The catalogue
    #     writes them glued, so splitting them into a letter plus a
    #     number made the matcher demand a bare "25" word that no
    #     product name carries. A short letter-run therefore stays
    #     whole, with one trailing letter dropped ("x9d" -> "x9")
    #     because the matcher compares by prefix.
    designator = _glued_designator(token)
    if designator is not None:
        return [designator]
    # 4. Insert space on every letter<->digit boundary, then split.
    spaced = re.sub(r"([A-Za-z]+)(\d+)", r"\1 \2", token)
    spaced = re.sub(r"(\d+)([A-Za-z]+)", r"\1 \2", spaced)
    return [t for t in spaced.split(" ") if t]


#: Letter-runs that are brand / model abbreviations. A glued token
#: starting with one of them ("ip18") must be SPLIT, not kept whole,
#: because the catalogue writes the expanded form ("iPhone 18").
_ABBREV_PREFIXES = {"ip", "iph", "ifone", "sam", "ss", "mba", "mbp", "pm",
                    "pl", "aw", "ipad", "ipd", "samsum"}

#: A glued model designator: letter-run + number (+ optional trailing
#: letter). "s25", "x9d", "reno16". Group 2 is the model number.
_DESIGNATOR_RE = re.compile(r"([A-Za-z]{1,4})(\d{1,3})([A-Za-z]?)")


def _glued_designator(token: str) -> Optional[str]:
    """Return the glued model designator of ``token``, or None.

    ``"S25"`` -> ``"S25"``, ``"x9d"`` -> ``"x9"``, ``"Reno16"`` ->
    ``"Reno16"``. A token whose letter-run is a known abbreviation
    (``"ip18"``) is left alone so the caller splits it into ``ip`` +
    ``18``, because the catalogue writes the expanded form.
    """
    m = re.fullmatch(r"([A-Za-z]{1,4})(\d{1,3})([A-Za-z]?)", token)
    if not m:
        return None
    if m.group(1).lower() in _ABBREV_PREFIXES:
        return None
    return f"{m.group(1)}{m.group(2)}"


def _expand_token(token: str) -> Tuple[List[str], Optional[str], Optional[str]]:
    """Expand a single token to its canonical forms.

    Returns ``(expanded_tokens, storage_or_none, color_or_none)``.

    Storage and colour tokens are returned separately so the matcher
    can apply stricter rules (whole-word match, no fuzzy).
    """
    raw = token.lower()
    diac = _strip_diacritics(raw)

    # 1. Storage detection.
    for canonical, forms in STORAGE_TOKENS.items():
        for f in forms:
            if raw == f or diac == _strip_diacritics(f):
                return ([canonical], canonical, None)

    # 2. Colour detection.
    for canonical, forms in COLOR_TOKENS.items():
        for f in forms:
            if raw == f or diac == _strip_diacritics(f):
                return ([canonical], None, canonical)

    # 3. Abbreviation expansion.
    expanded: List[str] = []
    for canonical, forms in ABBREVIATIONS.items():
        for f in forms:
            target = _strip_diacritics(f.lower())
            if diac == target or raw == f.lower():
                expanded.append(canonical)
    if expanded:
        return (expanded, None, None)

    return ([raw], None, None)


def _is_filler(token: str) -> bool:
    t = _strip_diacritics(token.lower())
    return t in {(_strip_diacritics(w)) for w in FILLER_WORDS}


def tokenize(query: str) -> SearchTokens:
    """Full tokenisation pipeline used by the matcher.

    Public so tests can inspect the intermediate state.
    """
    raw = (query or "").strip()
    normalized = _strip_diacritics(raw)
    # 1. Split on whitespace / common separators first. The pattern must
    #    cover Vietnamese letters too — an ASCII-only class splits
    #    "Viết" into "Vi" + "t" and "ngắn" into "ng" + "n", so the
    #    marketing brief words survive as bogus product tokens.
    coarse = re.findall(r"[^\W_]+", raw, flags=re.UNICODE)
    # 2. Detect storage pairs like ``256 GB`` / ``1 TB`` BEFORE we
    #    split letters<->numbers, so the canonical token survives.
    pre: List[str] = []
    i = 0
    while i < len(coarse):
        cur = coarse[i]
        nxt = coarse[i + 1] if i + 1 < len(coarse) else ""
        cur_low = cur.lower()
        if nxt and nxt.lower() in {"gb", "tb"} and cur.isdigit():
            combined = f"{cur.lower()}{nxt.lower()}"
            pre.append(combined)
            i += 2
            continue
        pre.append(cur)
        i += 1
    # 3. Expand each coarse token by splitting letters<->numbers.
    expanded_pre: List[str] = []
    for t in pre:
        expanded_pre.extend(_split_letters_and_numbers(t))
    pre = [p for p in expanded_pre if p]
    # 4. Drop pure filler.
    fillers: List[str] = []
    kept: List[str] = []
    for t in pre:
        if _is_filler(t):
            fillers.append(t)
        else:
            kept.append(t)
    # 5. Expand abbreviations.
    expanded: List[str] = []
    storages: List[str] = []
    colors: List[str] = []
    models: List[str] = []
    seen_exp: set = set()
    for t in kept:
        ex, st, co = _expand_token(t)
        for e in ex:
            if e.lower() not in seen_exp:
                seen_exp.add(e.lower())
                expanded.append(e)
        if st:
            storages.append(st)
        if co:
            colors.append(co)
        if _glued_designator(t) is not None:
            models.append(_strip_diacritics(t.lower()))
    # 6. Pull numeric tokens for the "whole number" matcher.
    numbers = [t for t in kept if t.isdigit()]
    # 7. The phrase the user actually typed, normalised. Scoring uses
    #    it to prefer "the name starts with the query" over "the name
    #    merely contains the query" (so "iPhone 18 Pro" does not tie
    #    with "iPhone 18 Pro Max").
    phrase = " ".join(_strip_diacritics(t.lower()) for t in kept)
    return SearchTokens(
        raw=raw,
        normalized=normalized,
        original_tokens=kept,
        filler_tokens=fillers,
        expanded_tokens=expanded,
        storage_tokens=storages,
        color_tokens=colors,
        number_tokens=numbers,
        model_tokens=models,
        phrase=phrase,
    )


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------


def _haystack_fields(doc: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Return the (field_name, normalised_value) pairs we match tokens against.

    The key is the document field name so callers can look a specific
    field up by name; the value is the diacritics-stripped lowercase
    text of that field.
    """
    fields = {
        "name": doc.get("name") or "",
        "model_family": doc.get("model_family") or "",
        "brand": doc.get("brand") or "",
        "category_id": doc.get("category_id") or "",
        "sku": doc.get("sku") or "",
        "slug": doc.get("slug") or "",
        "short_desc": doc.get("short_desc") or "",
        "description": doc.get("description") or "",
    }
    return [
        (key, _strip_diacritics(str(value).lower()))
        for key, value in fields.items()
    ]


def _variant_haystack(v: Dict[str, Any]) -> Tuple[str, Dict[str, str]]:
    """Build a normalised haystack for one variant row."""
    raw = " ".join(
        str(v.get(k) or "") for k in ("variant_sku", "storage", "color", "region", "sku")
    )
    return raw, {
        "storage": _strip_diacritics(str(v.get("storage") or "").lower()),
        "color": _strip_diacritics(str(v.get("color") or "").lower()),
        "region": _strip_diacritics(str(v.get("region") or "").lower()),
        "variant_sku": str(v.get("variant_sku") or ""),
        "raw": _strip_diacritics(raw.lower()),
    }


def _prefix_match(token: str, value: str) -> bool:
    """Whole-token prefix equality against a word inside ``value``."""
    if not value:
        return False
    parts = value.split()
    return any(p == token or p.startswith(token + " ") or p.startswith(token) for p in parts)


def _number_match(token: str, fields: List[Tuple[str, str]]) -> bool:
    """A numeric token must match the exact numeric word inside a field.

    A number glued to a model prefix counts too: the catalogue writes
    "Samsung Galaxy S25 Ultra", so the token "25" must be accepted by
    the word "s25" — but "25" must NOT be accepted by "s26".
    """
    if not token.isdigit():
        return False
    for _name, norm in fields:
        if not norm:
            continue
        for w in re.findall(r"\b\w+\b", norm):
            if w == token:
                return True
            m = _DESIGNATOR_RE.fullmatch(w)
            if m and m.group(2) == token:
                return True
    return False


def _token_in_doc(token: str, fields: List[Tuple[str, str]]) -> bool:
    """True if the token appears as a prefix word anywhere in the document fields.

    Multi-word tokens (``pro max``) must appear as a contiguous
    phrase — every word in sequence — in the field.
    """
    parts = token.split()
    for _name, norm in fields:
        if not norm:
            continue
        words = norm.split()
        if len(parts) == 1:
            if any(w == token or w.startswith(token) for w in words):
                return True
            # A glued designator ("s25") carries the number the user
            # typed; match it against the same glued form only, so
            # "25" never matches "s26".
            m = _DESIGNATOR_RE.fullmatch(token)
            if m:
                num = m.group(2)
                for w in words:
                    wm = _DESIGNATOR_RE.fullmatch(w)
                    if wm and wm.group(2) == num and wm.group(1).lower() == m.group(1).lower():
                        return True
            continue
        # Multi-word: slide a window of len(parts).
        for i in range(len(words) - len(parts) + 1):
            window = " ".join(words[i : i + len(parts)])
            if window == token or window.startswith(token + " ") or window.startswith(token):
                return True
    return False


def _token_in_variant(token: str, hay: Dict[str, str]) -> bool:
    parts = token.split()
    for key in ("raw", "storage", "color", "region", "variant_sku"):
        norm = hay[key]
        if not norm:
            continue
        words = norm.split()
        if len(parts) == 1:
            if any(w == token or w.startswith(token) for w in words):
                return True
            continue
        for i in range(len(words) - len(parts) + 1):
            window = " ".join(words[i : i + len(parts)])
            if window == token or window.startswith(token):
                return True
    return False


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(
                cur[-1] + 1,            # insertion
                prev[j] + 1,             # deletion
                prev[j - 1] + (ca != cb),  # substitution
            ))
        prev = cur
    return prev[-1]


def _suggest_correction(
    tokens: SearchTokens,
    docs: Sequence[Dict[str, Any]],
) -> Optional[str]:
    """Return a 1-edit-distance rephrasing if every token can be corrected."""
    # Build a vocabulary from the candidate doc pool.
    vocab: set = set()
    for d in docs:
        for _name, norm in _haystack_fields(d):
            for w in re.findall(r"[a-z]{4,}", norm):
                vocab.add(w)
    if not vocab:
        return None
    corrected: List[str] = []
    for tok in tokens.original_tokens:
        if tok.isdigit():
            corrected.append(tok)
            continue
        diac = _strip_diacritics(tok.lower())
        if len(diac) < 4:
            corrected.append(tok)
            continue
        best = None
        best_dist = 99
        for w in vocab:
            if abs(len(w) - len(diac)) > 2:
                continue
            d = _levenshtein(diac, w)
            if d < best_dist:
                best_dist = d
                best = w
        # Accept 1-edit corrections for >=4 chars; for >=6 chars also
        # accept the common transposition case (2 edits in Levenshtein).
        threshold = 1 if len(diac) <= 5 else 2
        if best is not None and best_dist <= threshold:
            corrected.append(best)
        else:
            corrected.append(tok)
    if corrected == tokens.original_tokens:
        return None
    return " ".join(corrected)


# ---------------------------------------------------------------------------
# Ranking
# ---------------------------------------------------------------------------


def _capacity_sort_key(variant: Dict[str, Any]) -> Tuple[int, str]:
    """Sort variants by capacity asc, then colour asc."""
    storage = _strip_diacritics(str(variant.get("storage") or "").lower())
    # Extract the numeric part of the storage token.
    m = re.match(r"(\d+)\s*(tb|gb)", storage)
    if not m:
        n = 0
    else:
        n = int(m.group(1))
        if m.group(2) == "tb":
            n *= 1024
    color = _strip_diacritics(str(variant.get("color") or "").lower())
    return (n, color)


def _score_doc(
    doc: Dict[str, Any],
    tokens: SearchTokens,
    expanded_haystack: str,
    fields: List[Tuple[str, str]],
) -> Tuple[int, Optional[str], Optional[str], Optional[str]]:
    """Return (score, best_variant_sku, matched_capacity, matched_color)."""
    score = 0
    best_sku: Optional[str] = None
    matched_cap: Optional[str] = None
    matched_col: Optional[str] = None

    name_n = next((n for k, n in fields if k == "name"), "")
    model_n = next((n for k, n in fields if k == "model_family"), "")
    brand_n = next((n for k, n in fields if k == "brand"), "")

    # Full query contained in name/model/brand is a strong signal.
    if expanded_haystack and name_n and expanded_haystack in name_n:
        score += 80
    if expanded_haystack and model_n and expanded_haystack in model_n:
        score += 60
    if expanded_haystack and brand_n and expanded_haystack in brand_n:
        score += 20

    # The name that STARTS with the typed phrase is the one the user
    # meant. "iPhone 18 Pro" must not tie with "iPhone 18 Pro Max",
    # and "Samsung Galaxy S25 Ultra" must outrank "Samsung Galaxy S26
    # Ultra" only when the digits actually agree — the AND-matcher
    # already enforced that, so the phrase prefix only breaks ties.
    phrase = tokens.phrase
    if phrase and name_n:
        if name_n == phrase:
            score += 60
        elif name_n.startswith(phrase + " "):
            score += 40

    # Each expanded token that matched a field gets a base score.
    for t in tokens.expanded_tokens:
        diac = _strip_diacritics(t.lower())
        if _prefix_match(diac, name_n):
            score += 8
        if _prefix_match(diac, model_n):
            score += 12
        if _prefix_match(diac, brand_n):
            score += 4

    # Variants: prefer the first variant that matches capacity AND colour.
    variants = doc.get("variants") or []
    chosen_capacity = None
    chosen_color = None
    if tokens.storage_tokens or tokens.color_tokens:
        # Only pin a variant when the user mentioned capacity or colour.
        for v in variants:
            if not isinstance(v, dict):
                continue
            _raw, hay = _variant_haystack(v)
            v_storage = hay["storage"]
            v_color = hay["color"]
            cap_match = (
                not tokens.storage_tokens
                or any(storage_matches(v_storage, s) for s in tokens.storage_tokens)
            )
            col_match = (
                not tokens.color_tokens
                or any(_strip_diacritics(c.lower()) == v_color for c in tokens.color_tokens)
            )
            if cap_match and col_match:
                chosen_capacity = v.get("storage")
                chosen_color = v.get("color")
                best_sku = v.get("variant_sku") or v.get("sku")
                score += 10
                break

    # Fallback: pick the first variant even if it doesn't match.
    if not best_sku and variants:
        v0 = variants[0]
        if isinstance(v0, dict):
            best_sku = v0.get("variant_sku") or v0.get("sku")

    return score, best_sku, chosen_capacity, chosen_color


def _doc_matches_all_tokens(
    doc: Dict[str, Any],
    tokens: SearchTokens,
) -> bool:
    """AND-match every token (expanded, numbers, storage, colour) somewhere."""
    fields = _haystack_fields(doc)
    # Storage / colour already normalised; they must match the variant haystack.
    # Walk every variant and check whether any variant satisfies storage+colour.
    variants = doc.get("variants") or []
    variant_hays = [_variant_haystack(v) for v in variants if isinstance(v, dict)]

    # 1. Storage match (if any specified): at least one variant must match.
    if tokens.storage_tokens:
        ok = False
        for _raw, hay in variant_hays:
            for s in tokens.storage_tokens:
                if storage_matches(hay["storage"], s):
                    ok = True
                    break
            if ok:
                break
        if not ok:
            # Fallback: storage appears anywhere in the document.
            ok = any(
                _token_in_doc(_strip_diacritics(s.lower()), fields)
                for s in tokens.storage_tokens
            )
        if not ok:
            return False

    # 2. Colour match (if any specified).
    if tokens.color_tokens:
        ok = False
        for _raw, hay in variant_hays:
            for c in tokens.color_tokens:
                if _strip_diacritics(c.lower()) == hay["color"]:
                    ok = True
                    break
            if ok:
                break
        if not ok:
            ok = any(
                _token_in_doc(_strip_diacritics(c.lower()), fields)
                for c in tokens.color_tokens
            )
        if not ok:
            return False

    # 3. Numbers: exact whole-word match against any field.
    # Numbers that are already covered by a storage token (e.g. the
    # "128" in "128GB") are consumed by the storage check above and
    # do not need to appear verbatim as a separate word.
    storage_numbers = set()
    for s in tokens.storage_tokens:
        m = re.match(r"(\d+)", s)
        if m:
            storage_numbers.add(m.group(1))
    for num in tokens.number_tokens:
        if num in storage_numbers:
            continue
        if not _number_match(num, fields):
            return False

    # 4. All expanded tokens must match somewhere in the doc OR its variants.
    for t in tokens.expanded_tokens:
        diac = _strip_diacritics(t.lower())
        if _token_in_doc(diac, fields):
            continue
        if any(_token_in_variant(diac, hay) for _raw, hay in variant_hays):
            continue
        # A storage token names the variant by its storage part, so
        # "256GB" matches a "12GB/256GB" variant label.
        if any(storage_matches(hay["storage"], diac) for _raw, hay in variant_hays):
            continue
        return False

    return True


# ---------------------------------------------------------------------------
# Public entry
# ---------------------------------------------------------------------------


async def search_products(
    repo,
    query: str,
    limit: int = 20,
) -> SearchResult:
    """Run the full abbreviation-aware search against ``repo``.

    ``repo`` is a ``ProductRepository`` (or any object exposing
    ``collection`` — a Mongo ``AsyncIOMotorCollection``). Tests can
    swap in a stub.
    """
    import time

    t0 = time.perf_counter()
    raw = (query or "").strip()
    if not raw:
        return SearchResult(items=[], elapsed_ms=0)

    tokens = tokenize(raw)
    # Build the "expanded haystack" used for the substring bonus in scoring.
    expanded_haystack = " ".join(_strip_diacritics(t.lower()) for t in tokens.expanded_tokens)

    # Pull a candidate pool by relaxed regex against the name field.
    # The first expanded token is the weakest filter — for a glued
    # designator ("s25") it is the WHOLE token, so the pool keeps
    # only the products whose name really carries that designator.
    pattern = re.escape(expanded_haystack.split(" ")[0] if expanded_haystack else raw[:3])
    if not pattern or len(pattern) < 2:
        # Pure fillers or non-Latin. Pull all up to a cap.
        cursor = repo.collection.find({}).limit(80)
    else:
        cursor = repo.collection.find(
            {"$or": [
                {"name": {"$regex": pattern, "$options": "i"}},
                {"model_family": {"$regex": pattern, "$options": "i"}},
                {"brand": {"$regex": pattern, "$options": "i"}},
            ]}
        ).limit(120)
    candidates: List[Dict[str, Any]] = [d async for d in cursor]

    # Always fall back to the full collection if the regex cut too deep.
    if not candidates:
        cursor = repo.collection.find({}).limit(120)
        candidates = [d async for d in cursor]

    # Filter to AND-match every token.
    matched: List[Tuple[Dict[str, Any], int, Optional[str], Optional[str], Optional[str]]] = []
    for d in candidates:
        if not _doc_matches_all_tokens(d, tokens):
            continue
        fields = _haystack_fields(d)
        score, sku, cap, col = _score_doc(d, tokens, expanded_haystack, fields)
        matched.append((d, score, sku, cap, col))

    matched.sort(key=lambda x: x[1], reverse=True)

    # Build final list with sorted variants.
    items: List[SearchHit] = []
    for d, score, sku, cap, col in matched[:limit]:
        variants = sorted(
            [v for v in (d.get("variants") or []) if isinstance(v, dict)],
            key=_capacity_sort_key,
        )
        # Patch in sorted variants on the document copy.
        d2 = dict(d)
        d2["variants"] = variants
        items.append(SearchHit(
            doc=d2,
            score=score,
            matched_variant_sku=sku,
            matched_capacity=cap,
            matched_color=col,
        ))

    did_you_mean: Optional[str] = None
    if not items and len(tokens.original_tokens) >= 1:
        # Pull a slightly larger pool for the suggestion lookup.
        cursor = repo.collection.find({}).limit(80)
        pool = [d async for d in cursor]
        did_you_mean = _suggest_correction(tokens, pool)

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return SearchResult(items=items, did_you_mean=did_you_mean, elapsed_ms=elapsed_ms)


__all__ = [
    "SearchTokens",
    "SearchHit",
    "SearchResult",
    "tokenize",
    "search_products",
]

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

    model_tokens: List[str] = field(default_factory=list)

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




def _strip_diacritics(text: str) -> str:
    """Lowercase + drop Vietnamese diacritics (``đen`` -> ``den``)."""
    if not text:
        return ""
    nfkd = unicodedata.normalize("NFKD", text.lower())
    out = []
    for ch in nfkd:
        if unicodedata.combining(ch):
            continue
        out.append("d" if ch == "đ" else ch)
    return "".join(out)


def _split_letters_and_numbers(token: str) -> List[str]:
    """Split ``ip18pm128`` into ``[ip, 18, pm, 128]``.

    Storage / colour tokens (e.g. ``128GB``, ``1TB``) and brand
    abbreviations are kept whole so the downstream matcher can
    recognise them.
    """
    low = token.lower()
    for forms in STORAGE_TOKENS.values():
        for f in forms:
            if low == f.lower():
                return [token]
    for forms in COLOR_TOKENS.values():
        for f in forms:
            if low == f.lower():
                return [token]
    if re.fullmatch(r"[345]g", low):
        return [token]
    designator = _glued_designator(token)
    if designator is not None:
        return [designator]
    spaced = re.sub(r"([A-Za-z]+)(\d+)", r"\1 \2", token)
    spaced = re.sub(r"(\d+)([A-Za-z]+)", r"\1 \2", spaced)
    return [t for t in spaced.split(" ") if t]


_ABBREV_PREFIXES = {"ip", "iph", "ifone", "sam", "ss", "mba", "mbp", "pm",
                    "pl", "aw", "ipad", "ipd", "samsum"}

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

    for canonical, forms in STORAGE_TOKENS.items():
        for f in forms:
            if raw == f or diac == _strip_diacritics(f):
                return ([canonical], canonical, None)

    for canonical, forms in COLOR_TOKENS.items():
        for f in forms:
            if raw == f or diac == _strip_diacritics(f):
                return ([canonical], None, canonical)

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


def _filler_phrases() -> List[Tuple[str, ...]]:
    """Multi-token filler phrases from ``FILLER_WORDS``, longest first.

    Phrases must be stripped before single words, otherwise a fragment
    such as ``"bao"`` of ``"bao nhieu"`` survives as a required token.
    """
    phrases = [
        tuple(_strip_diacritics(w).split())
        for w in FILLER_WORDS
        if len(w.split()) > 1
    ]
    return sorted(phrases, key=len, reverse=True)


_MULTI_WORD_FILLERS = _filler_phrases()

# Words that only appear inside a multi-token filler phrase. A fragment is
# dropped only when the remaining words of its phrase are present as well,
# so a mangled phrase such as ``"bao 256 nhieu"`` does not leave a
# mandatory ``"bao"`` token behind.
_FILLER_FRAGMENT_PHRASES: Dict[str, Tuple[str, ...]] = {
    word: phrase
    for phrase in _MULTI_WORD_FILLERS
    for word in phrase
}


def _strip_filler_phrases(tokens: List[str]) -> Tuple[List[str], List[str]]:
    """Remove multi-token filler phrases from a token list.

    Phrases must be stripped before single words, otherwise a fragment such
    as ``"bao"`` of ``"bao nhieu"`` survives as a required token.
    """
    kept: List[str] = []
    fillers: List[str] = []
    i = 0
    n = len(tokens)
    while i < n:
        matched = False
        for phrase in _MULTI_WORD_FILLERS:
            size = len(phrase)
            if i + size > n:
                continue
            window = tuple(
                _strip_diacritics(t.lower()) for t in tokens[i : i + size]
            )
            if window == phrase:
                fillers.extend(tokens[i : i + size])
                i += size
                matched = True
                break
        if matched:
            continue
        kept.append(tokens[i])
        i += 1
    return kept, fillers


def _strip_mangled_fragments(
    tokens: List[str], fillers: List[str]
) -> Tuple[List[str], List[str]]:
    """Drop leftover fragments of a filler phrase whose siblings are present.

    ``"bao 256 nhieu"`` keeps ``"bao"`` after phrase stripping because the
    phrase is broken by the storage token.
    """
    if not tokens:
        return tokens, fillers
    normalized = {_strip_diacritics(t.lower()) for t in tokens}
    kept: List[str] = []
    for token in tokens:
        key = _strip_diacritics(token.lower())
        phrase = _FILLER_FRAGMENT_PHRASES.get(key)
        if phrase is not None and key not in {
            _strip_diacritics(f) for f in FILLER_WORDS
        }:
            siblings = {w for w in phrase if w != key}
            if siblings & normalized:
                fillers.append(token)
                continue
        kept.append(token)
    return kept, fillers


def tokenize(query: str) -> SearchTokens:
    """Full tokenisation pipeline used by the matcher.

    Public so tests can inspect the intermediate state.
    """
    raw = (query or "").strip()
    normalized = _strip_diacritics(raw)
    coarse = re.findall(r"[^\W_]+", raw, flags=re.UNICODE)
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
    expanded_pre: List[str] = []
    for t in pre:
        expanded_pre.extend(_split_letters_and_numbers(t))
    pre = [p for p in expanded_pre if p]
    pre, phrase_fillers = _strip_filler_phrases(pre)
    fillers: List[str] = list(phrase_fillers)
    kept: List[str] = []
    for t in pre:
        if _is_filler(t):
            fillers.append(t)
        else:
            kept.append(t)
    kept, frag_fillers = _strip_mangled_fragments(kept, fillers)
    fillers.extend(frag_fillers)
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
    numbers = [t for t in kept if t.isdigit()]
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
            m = _DESIGNATOR_RE.fullmatch(token)
            if m:
                num = m.group(2)
                for w in words:
                    wm = _DESIGNATOR_RE.fullmatch(w)
                    if wm and wm.group(2) == num and wm.group(1).lower() == m.group(1).lower():
                        return True
            continue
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
                cur[-1] + 1,
                prev[j] + 1,
                prev[j - 1] + (ca != cb),
            ))
        prev = cur
    return prev[-1]


def _suggest_correction(
    tokens: SearchTokens,
    docs: Sequence[Dict[str, Any]],
) -> Optional[str]:
    """Return a 1-edit-distance rephrasing if every token can be corrected."""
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
        threshold = 1 if len(diac) <= 5 else 2
        if best is not None and best_dist <= threshold:
            corrected.append(best)
        else:
            corrected.append(tok)
    if corrected == tokens.original_tokens:
        return None
    return " ".join(corrected)




def _capacity_sort_key(variant: Dict[str, Any]) -> Tuple[int, str]:
    """Sort variants by capacity asc, then colour asc."""
    storage = _strip_diacritics(str(variant.get("storage") or "").lower())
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

    if expanded_haystack and name_n and expanded_haystack in name_n:
        score += 80
    if expanded_haystack and model_n and expanded_haystack in model_n:
        score += 60
    if expanded_haystack and brand_n and expanded_haystack in brand_n:
        score += 20

    phrase = tokens.phrase
    if phrase and name_n:
        if name_n == phrase:
            score += 60
        elif name_n.startswith(phrase + " "):
            score += 40

    for t in tokens.expanded_tokens:
        diac = _strip_diacritics(t.lower())
        if _prefix_match(diac, name_n):
            score += 8
        if _prefix_match(diac, model_n):
            score += 12
        if _prefix_match(diac, brand_n):
            score += 4

    variants = doc.get("variants") or []
    chosen_capacity = None
    chosen_color = None
    if tokens.storage_tokens or tokens.color_tokens:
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

    return score, best_sku, chosen_capacity, chosen_color


def _doc_matches_all_tokens(
    doc: Dict[str, Any],
    tokens: SearchTokens,
) -> bool:
    """AND-match every token (expanded, numbers, storage, colour) somewhere."""
    fields = _haystack_fields(doc)
    variants = doc.get("variants") or []
    variant_hays = [_variant_haystack(v) for v in variants if isinstance(v, dict)]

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
            ok = any(
                _token_in_doc(_strip_diacritics(s.lower()), fields)
                for s in tokens.storage_tokens
            )
        if not ok:
            return False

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

    for t in tokens.expanded_tokens:
        diac = _strip_diacritics(t.lower())
        if _token_in_doc(diac, fields):
            continue
        if any(_token_in_variant(diac, hay) for _raw, hay in variant_hays):
            continue
        if any(storage_matches(hay["storage"], diac) for _raw, hay in variant_hays):
            continue
        return False

    return True


def _doc_words(doc: Dict[str, Any]) -> List[List[str]]:
    """Return the normalised word lists a query phrase may match."""
    out: List[List[str]] = []
    for _name, norm in _haystack_fields(doc):
        words = norm.split()
        if words:
            out.append(words)
    return out


def _longest_phrase_hit(
    doc: Dict[str, Any],
    phrases: Sequence[Sequence[str]],
) -> int:
    """Return the length of the longest query phrase found in ``doc``."""
    best = 0
    words_list = _doc_words(doc)
    if not words_list:
        return 0
    for phrase in phrases:
        size = len(phrase)
        if size <= best:
            continue
        for words in words_list:
            for i in range(len(words) - size + 1):
                if words[i : i + size] == list(phrase):
                    best = size
                    break
            if best >= size:
                break
    return best


def _query_phrases(tokens: SearchTokens) -> List[List[str]]:
    """Return every contiguous phrase of two or more query tokens."""
    expanded = [_strip_diacritics(t.lower()) for t in tokens.expanded_tokens]
    phrases: List[List[str]] = []
    size = len(expanded)
    for length in range(size, 1, -1):
        for i in range(size - length + 1):
            phrases.append(expanded[i : i + length])
    return phrases


def filter_relevant_candidates(
    docs: Sequence[Dict[str, Any]],
    tokens: SearchTokens,
    *,
    keep: int = 15,
) -> List[Dict[str, Any]]:
    """Drop candidates that only match loose, non-distinctive tokens.

    A candidate survives when it carries the longest query phrase any
    candidate carries; when no candidate carries a two-token phrase, every
    candidate covering the distinctive tokens survives.
    """
    if not docs:
        return []

    phrases = _query_phrases(tokens)
    hits = [(_longest_phrase_hit(doc, phrases), doc) for doc in docs]
    best = max((h for h, _doc in hits), default=0)

    if best >= 2:
        kept = [doc for h, doc in hits if h >= best]
        return kept[:keep]

    expanded = [_strip_diacritics(t.lower()) for t in tokens.expanded_tokens]
    distinctive = [t for t in expanded if len(t) >= 4 and t not in _LOOSE_TOKENS]
    if not distinctive:
        return list(docs)[:keep]

    kept = [
        doc for doc in docs
        if all(_token_in_doc(t, _haystack_fields(doc)) for t in distinctive)
    ]
    return kept[:keep]


# Model qualifiers and colour words carry no product identity: they match
# dozens of catalogue rows and must not decide which rows are relevant.
_LOOSE_TOKENS = frozenset({
    "pro", "max", "plus", "ultra", "mini", "fe", "new", "se", "den",
    "trang", "xanh", "bac", "vang", "tim", "hong", "titan", "xam", "do",
})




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
    expanded_haystack = " ".join(_strip_diacritics(t.lower()) for t in tokens.expanded_tokens)

    pattern = re.escape(expanded_haystack.split(" ")[0] if expanded_haystack else raw[:3])
    if not pattern or len(pattern) < 2:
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

    if not candidates:
        cursor = repo.collection.find({}).limit(120)
        candidates = [d async for d in cursor]

    matched: List[Tuple[Dict[str, Any], int, Optional[str], Optional[str], Optional[str]]] = []
    for d in candidates:
        if not _doc_matches_all_tokens(d, tokens):
            continue
        fields = _haystack_fields(d)
        score, sku, cap, col = _score_doc(d, tokens, expanded_haystack, fields)
        matched.append((d, score, sku, cap, col))

    matched.sort(key=lambda x: x[1], reverse=True)

    items: List[SearchHit] = []
    for d, score, sku, cap, col in matched[:limit]:
        variants = sorted(
            [v for v in (d.get("variants") or []) if isinstance(v, dict)],
            key=_capacity_sort_key,
        )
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
        cursor = repo.collection.find({}).limit(80)
        pool = [d async for d in cursor]
        did_you_mean = _suggest_correction(tokens, pool)

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return SearchResult(items=items, did_you_mean=did_you_mean, elapsed_ms=elapsed_ms)


__all__ = [
    "SearchTokens",
    "SearchHit",
    "SearchResult",
    "filter_relevant_candidates",
    "tokenize",
    "search_products",
]

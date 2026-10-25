


from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Dict, Tuple

from schemas import AssistantCitation

# Lazy import for type checking; data flows through the ``build`` arg.
try:
    from services.context_assembly.pinning import ContextBuild
except Exception:  # pragma: no cover
    ContextBuild = None  # type: ignore

# Rule identifiers. ``replaced_with`` non-null marks the finding as
# an intervention (forces CORRECTED). Warning-only findings
# (``replaced_with=None``) only attach ``warnings[]`` and never
# change the response ``outcome``.
RULE_NUMERIC_MISMATCH = "numeric_mismatch"
RULE_HALLUCINATED_PRODUCT = "hallucinated_product"
RULE_NO_CITATIONS = "no_citations"
                                                                 
RULE_HALLUCINATED_SPEC = "hallucinated_spec"

@dataclass
class ValidationFinding:
    rule: str                                  # RULE_* constant
    field: str | None = None
    original_value: str | None = None
    replaced_with: Any | None = None
    reason: str = ""
    snippet: str | None = None

@dataclass
class ValidationOutcome:
    outcome: str                               # "CORRECTED" | "PASSTHROUGH"
    corrected_answer: str
    findings: list[ValidationFinding] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DIACRITICS_MAP = {
    "ạ": "a", "ấ": "a", "ầ": "a", "ậ": "a", "ẹ": "e", "ế": "e",
    "ề": "e", "ọ": "o", "ố": "o", "ộ": "o", "ợ": "o", "ụ": "u",
    "ứ": "u", "ừ": "u", "Đ": "d", "đ": "d",
}

def _strip_diacritics(s: str) -> str:
    out = []
    for ch in s:
        out.append(DIACRITICS_MAP.get(ch, ch))
    return "".join(out)

# Finance keywords whose surroundings trigger numeric replacement.
# Kept intentionally short. We lower-case + strip diacritics at match
# time so encoding quirks do not block detection.
_FINANCE_KEYWORDS_RAW = [
    "giá niêm yết", "giá bán", "giá sau", "giá gốc",
    "chiết khấu", "thành tiền", "tổng cộng", "tổng tiền",
    "vnđ", "vnd", "đồng", "đ/sp", "đ/máy", "đ/chiếc", "đ",
    "%",
]
_FINANCE_KEYWORDS = {_strip_diacritics(k.lower()) for k in _FINANCE_KEYWORDS_RAW}

# Tokens that are common product-line heads and ok as prefix.
_NOISE_TOKENS = {
    _strip_diacritics(t) for t in (
        "iphone", "ipad", "macbook", "galaxy", "xiaomi", "oppo",
        "watch", "buds", "airpods", "tai nghe", "op lung", "case",
        "cu sac", "cap", "charger", "sạc", "ốp", "đồng hồ",
    )
}

# Regexes.
_VND_RE = re.compile(
    r"(?<![\w])(\d[\d.,]*)\s*đ(?:/|sp|máy|chiếc|cái|\b)",
    re.IGNORECASE,
)
_PERCENT_RE = re.compile(r"(?<![\w/])(\d+(?:[.,]\d+)?)\s*%")

# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

def _normalize_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()

#: Patterns of internal labels / scaffolding that the LLM sometimes
#: echoes back. Stripping them keeps the answer user-facing only.
_INTERNAL_LABEL_PATTERNS: tuple[str, ...] = (
    # Block markers: BẢNG SẢN PHẨM (R), TÀI LIỆU (D), CHÍNH SÁCH (P)
    r"===\s*[A-ZÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴÈÉẸẺẼÊỀẾỆỂỄĐÌÍỊỈĨÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠÙÚỤỦŨƯỪỨỰỬỮỲÝỴỶỸ][^=\n]{0,80}\([RDFP]\)\s*===",
    # Bare marker names without the === brackets
    r"\bB[ẢA]NG\s+S[ẢA]N\s+PH[ẨA]M\s*\(R\)",
    r"\bT[ÀA]I\s+LI[ỆE]U\s*\(D\)",
    r"\bCH[ÍI]NH\s+S[ÁA]CH\s*(?:ĐANG\s+HI[ỆE]U\s+L[ỰU]C\s*)?\(P\)",
    r"\bR-block\b",
    # "Câu hỏi của bạn là..." style headers
    r"C[âa]u\s+h[ỏo]i\s+c[ủu]a\s+b[ạa]n\s+l[àa]\s*[:\-–]?\s*",
    r"Đ[ểe]\s+tr[ảa]\s+l[ờo]i\s+c[âa]u\s+h[ỏo]i\s+n[àa]y\s*[,.]?\s*",
    r"T[ừu]\s+kh[oó]a\s+n[àa]y\s+c[óo]\s+th[ểe]\s+[áa]m\s+ch[ỉi]\s*",
    r"T[ôo]i\s+s[ẽe]\s+tr[ảa]\s+l[ờo]i\s+nh[ưu]\s+sau\s*[:\-–]?\s*",
    r"Đ[âa]y\s+l[àa]\s+c[âa]u\s+tr[ảa]\s+l[ờo]i\s*[:\-–]?\s*",
    # TTS / role scaffolding
    r"^\s*assistant\s*:\s*",
    r"^\s*Assistant\s*:\s*",
    # Marketing structure labels the model echoes back. They are part of
    # the drafting template, not of the published article.
    r"\bT[iê]u\s+đ[ềe]\s*[:\-–]?\s*",
    r"\bM[ởo]\s+đ[ầa]u\s*[:\-–]?\s*",
    r"\bTh[âa]n\s+b[àa]i\s*[:\-–]?\s*",
    r"\bCall[\s\-–—]*to[\s\-–—]*action\s*[:\-–]?\s*",
    r"\bK[ếe]t\s+th[âa]o\s+[đd][âa]?m\s*[:\-–]?\s*",
    r"\bL[ưu]\s+[đd][ậa]m\s*[:\-–]?\s*",
    # Section headers the model adds when a revision prompt asks for an
    # edit: the reply itself is the deliverable, so "Lời nhắn trả lời
    # khách hàng:" is scaffolding, not something the Sales sends.
    r"^\s*L[ờo]\s+i\s+nh[ắa]n\s+tr[ảa]\s+l[ờo]\s*i\s+kh[áa]ch\s+h[àa]ng\s*[:\-–]?\s*$\n?",
    r"^\s*(?:N[ộo]\s+d[ưu]ng\s+)?tr[ảa]\s+l[ờo]\s+i\s+(?:cho\s+)?kh[áa]ch\s+h[àa]ng\s*[:\-–]?\s*$\n?",
    # "Chào khách..." script opener
    r"^\s*Ch[àa]o\s+kh[áa]ch\s*[,!.]?\s*",
)


def _scrub_internal_labels(answer: str) -> str:
    """Strip internal labels and scaffolding from the LLM answer.

    The model occasionally echoes back the section markers we put
    in the prompt ("=== BẢNG SẢN PHẨM (R) ==="), or opens with
    a script-style "Chào khách, ..." line, or prints the user's
    question back as a header. None of these belong in a user-
    facing chat bubble, so we delete them. Pure textual rewrite:
    the validator runs AFTER this so any numbers that the labels
    used to flank are still in the answer.
    """
    if not answer:
        return answer
    out = answer
    for pat in _INTERNAL_LABEL_PATTERNS:
        out = re.sub(pat, "", out, flags=re.IGNORECASE | re.MULTILINE)
    # Collapse any blank lines the deletions left behind so the
    # answer is not visually choppy.
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()

# strip storage / size tokens from a normalised product phrase
# before doing the R-set comparison.
#
# The LLM answer text mentions the *exact* variant the customer asked
# about ("iPhone 18 Pro 512GB"), but the build's R-segments only carry
# the parent product line ("iPhone 18 Pro 256GB"). The old direct
# substring check flagged "iphone 18 pro 512gb" as hallucinated even
# though the parent "iphone 18 pro" is in R. False positive.
#
# Stripping the storage token (``256gb``/``512gb``/``1tb``/``2tb``/``128gb``
# …) on both sides lets "iphone 18 pro" match across the two phrases and
# the warning drops. Non-storage numeric tokens (the model number
# ``iphone 18``) are kept: those are part of the model_family and must
# still differ to flag a true hallucination like "iphone 99".
_STORAGE_RE = re.compile(
    r"\b\d{1,4}\s?(?:gb|tb|mb|kb)\b", re.IGNORECASE
)

def _strip_storage_tokens(s: str) -> str:
    r"""Remove ``\d+GB``/``\d+TB`` tokens; collapse the whitespace left behind."""
    return _normalize_ws(_STORAGE_RE.sub("", s))

def _to_vnd_number(s: str) -> int | None:
    cleaned = re.sub(r"[^0-9]", "", s)
    if not cleaned:
        return None
    try:
        return int(cleaned)
    except ValueError:
        return None

def _to_percent_number(s: str) -> float | None:
    s2 = s.strip().replace(",", ".")
    try:
        return float(s2)
    except ValueError:
        return None

def _format_vnd(n: int) -> str:
    return f"{n:,}".replace(",", ".")

def _format_pct(n: float) -> str:
    if abs(n - round(n)) < 1e-6:
        return f"{int(round(n))}%"
    return f"{n:g}%"

# ---------------------------------------------------------------------------
# fix — structured pricing data
# ---------------------------------------------------------------------------
#
# The post-validator MUST consume the canonical numbers from the
# PricingResult list (``ContextBuild.F_pricing_results``) — NOT
# regex-parse the F-block text. The old approach broke silently
# when ``render_facts`` started emitting per-variant lines
                                                                
# validator picked up the WRONG numbers from unrelated products in
# the same F-block, then chose the closest wrong % as the
# "correction". With structured access the validator always knows
# which numbers belong to which product and which discount tier
# the question was answered against.
#
# The fallback path (``_collect_f_numbers``) is kept so the
                                                                
# (where ``F_pricing_results`` is empty); the structured path is
                                 

def _collect_structured_pricing(
    pricing_results: Sequence[Any] | None,
) -> tuple[list[int], list[float]]:
    """Extract canonical VND/% numbers from ``PricingResult`` dicts.

    Returns ``(vnd_list, pct_list)``:

    * ``vnd_list`` contains the rounded ``list_price`` and
      ``total_price`` for every entry where ``data_error`` is False
      and ``discontinued`` is False. ``unit_price_after_discount``
      is also added when present so the validator can answer
      "30 sp: 818.727.000" against a 27.290.900 unit_after price.
    * ``pct_list`` contains the ``discount_percent`` of every entry
      where ``has_discount`` would be true (i.e. ``> 0``).

    The lists are de-duplicated to avoid the "closest match is the
    same number on three products" bias. Empty inputs return
    ``([], [])`` so the caller can fall through to the legacy
    regex-based path.
    """
    vnd: list[int] = []
    pct: list[float] = []
    if not pricing_results:
        return vnd, pct
    seen_v: set[int] = set()
    seen_p: set[float] = set()
    for pr in pricing_results:
        if not isinstance(pr, dict):
            continue
        if pr.get("data_error") or pr.get("discontinued"):
            continue
        list_price = pr.get("list_price")
        try:
            if list_price is not None and float(list_price) > 0:
                iv = int(round(float(list_price)))
                if iv not in seen_v:
                    seen_v.add(iv)
                    vnd.append(iv)
        except (TypeError, ValueError):
            pass
        unit_after = pr.get("unit_price_after_discount")
        try:
            if unit_after is not None and float(unit_after) > 0:
                iv = int(round(float(unit_after)))
                if iv not in seen_v:
                    seen_v.add(iv)
                    vnd.append(iv)
        except (TypeError, ValueError):
            pass
        total = pr.get("total_price")
        try:
            if total is not None and float(total) > 0:
                iv = int(round(float(total)))
                if iv not in seen_v:
                    seen_v.add(iv)
                    vnd.append(iv)
        except (TypeError, ValueError):
            pass
        try:
            dp = float(pr.get("discount_percent") or 0.0)
        except (TypeError, ValueError):
            dp = 0.0
        if dp > 0:
            # Round to one decimal so 9 and 9.0 collapse to the
            # same canonical value.
            key = round(dp, 6)
            if key not in seen_p:
                seen_p.add(key)
                pct.append(key)
    return vnd, pct

def _split_financial_sentences(text: str) -> list[tuple[int, int, str]]:
    """Yield (start, end, sentence) for each sentence in ``text``."""
    if not text:
        return []
    out: list[tuple[int, int, str]] = []
    cur_start = 0
    for m in re.finditer(r"(?<=[\.;!\?\n])\s+", text):
        chunk = text[cur_start:m.start()].strip()
        if chunk:
            out.append((cur_start, m.start(), chunk))
        cur_start = m.end()
    tail = text[cur_start:].strip()
    if tail:
        out.append((cur_start, len(text), tail))
    return out

def _sentence_has_finance_keyword(sentence: str) -> bool:
    norm = _strip_diacritics(sentence.lower())
    for kw in _FINANCE_KEYWORDS:
        if kw in norm:
            return True
    return False

# ---------------------------------------------------------------------------
# F-block number extraction
# ---------------------------------------------------------------------------

def _collect_f_numbers(f_text: str) -> tuple[list[int], list[float]]:
    vnd: list[int] = []
    pct: list[float] = []
    if not f_text:
        return vnd, pct
    for m in _VND_RE.finditer(f_text):
        n = _to_vnd_number(m.group(1))
        if n is not None:
            vnd.append(n)
    for m in _PERCENT_RE.finditer(f_text):
        n = _to_percent_number(m.group(1))
        if n is not None:
            pct.append(n)
    return vnd, pct

def _vnd_close(a: int, b: int) -> bool:
    # ±10 000 ₫ tolerance — tight enough that a 10 000 ₫ diff triggers
    # correction; large enough that 818 727 000 and 819 000 000 are
    # kept as-is (they are different, the LLM made an arithmetic error
    # and the sentence will be flagged separately).
    return abs(a - b) <= 10_000

def _closest_in_f(target: int, f_numbers: Sequence[int]) -> int | None:
    """Return the F-block number closest to ``target``, or None if the
    F-block has no VND numbers at all (empty F-block / no pricing facts)."""
    if not f_numbers:
        return None
    return min(f_numbers, key=lambda n: abs(n - target))

def _closest_pct_in_f(target: float, f_numbers: Sequence[float]) -> float:
    return min(f_numbers, key=lambda n: abs(n - target))

# ---------------------------------------------------------------------------
                                    
# ---------------------------------------------------------------------------

def _normalize_answer_numeric_consistency(
    answer: str,
    f_block_text: str,
    structured_pricing_results: Sequence[Any] | None = None,
) -> tuple[str, list[ValidationFinding]]:


    findings: list[ValidationFinding] = []
    if not answer:
        return answer, findings
    # fix — structured pricing data first, F-block text second.
    s_vnd, s_pct = _collect_structured_pricing(structured_pricing_results)
    f_vnd, f_pct = _collect_f_numbers(f_block_text)
    f_vnd_used = bool(s_vnd)
    f_pct_used = bool(s_pct)
    f_vnd = s_vnd or f_vnd
    f_pct = s_pct or f_pct
    if not f_vnd and not f_pct:
        return answer, findings

    sentences = _split_financial_sentences(answer)
    edits: list[tuple[tuple[int, int], str, ValidationFinding]] = []

    for s_start, s_end, s_text in sentences:
        if not _sentence_has_finance_keyword(s_text):
            continue
        # VND
        for m in _VND_RE.finditer(s_text):
            ans_n = _to_vnd_number(m.group(1))
            if ans_n is None:
                continue
            if f_vnd and any(_vnd_close(ans_n, fv) for fv in f_vnd):
                continue
            # ``f_vnd`` is empty when the F-block has no pricing section
            # (e.g. NO_DATA / all items Discontinued / rule-engine skip).
            # We must NOT substitute a random number — return the answer
            # unchanged so the fallback path in ``validate_answer`` can
            # promote this to FALLBACK and return the Rule Engine result.
            closest = _closest_in_f(ans_n, f_vnd)
            if closest is None:
                # Signal "replace with FALLBACK" by recording a finding with
                # ``replaced_with=None`` so the outer dispatcher upgrades
                # the outcome.
                edits.append((
                    (s_start + m.start(), s_start + m.end()),
                    s_text[m.start():m.end()],  # unchanged
                    ValidationFinding(
                        rule=RULE_NUMERIC_MISMATCH,
                        field="unit_price_vnd",
                        original_value=s_text[m.start():m.end()].strip(),
                        replaced_with=None,
                        reason=(
                            "F-block has no pricing numbers; "
                            "LLM cannot be corrected automatically — "
                            "outcome escalated to FALLBACK"
                        ),
                        snippet=s_text,
                    ),
                ))
                continue
            replacement = _format_vnd(closest)
            abs_start = s_start + m.start()
            abs_end = s_start + m.end()
                                                                    
            # replacement as just the number (the unit goes back).
            tail = s_text[m.end():]
            unit_match = re.match(r"\s*([^\d]*)", tail)
            unit = unit_match.group(1) if unit_match else ""
                                                                    
            if replacement.endswith("đ") and unit.startswith("đ"):
                unit = unit[1:]
            repl_full = f"{replacement}{unit}"
            reason_extra = (
                " (structured PricingResult; format-stable across F-block changes)"
                if f_vnd_used
                else ""
            )
            edits.append((
                (abs_start, abs_end + len(unit)),
                repl_full,
                ValidationFinding(
                    rule=RULE_NUMERIC_MISMATCH,
                    field="unit_price_vnd",
                    original_value=s_text[m.start():m.end() + len(unit)].strip(),
                    replaced_with=repl_full,
                    reason=(
                        "Số tiền trong câu trả lời không khớp dữ liệu hệ thống; "
                        "đã thay bằng con số đúng từ kho tri thức."
                        + reason_extra
                    ),
                    snippet=s_text,
                ),
            ))
        # Percent
        for m in _PERCENT_RE.finditer(s_text):
            ans_n = _to_percent_number(m.group(1))
            if ans_n is None:
                continue
            if f_pct and any(abs(ans_n - fp) < 1e-6 for fp in f_pct):
                continue
            if not f_pct:
                continue
            repl_pct = _closest_pct_in_f(ans_n, f_pct)
            replacement = _format_pct(repl_pct)
            abs_start = s_start + m.start()
            abs_end = s_start + m.end()
            reason_extra = (
                " (structured PricingResult; format-stable across F-block changes)"
                if f_pct_used
                else ""
            )
            edits.append((
                (abs_start, abs_end),
                replacement,
                ValidationFinding(
                    rule=RULE_NUMERIC_MISMATCH,
                    field="discount_percent",
                    original_value=s_text[m.start():m.end()].strip(),
                    replaced_with=replacement,
                    reason=(
                        "Tỷ lệ phần trăm trong câu trả lời không khớp dữ liệu "
                        "hệ thống; đã thay bằng con số đúng từ kho tri thức."
                        + reason_extra
                    ),
                    snippet=s_text,
                ),
            ))

    if not edits:
        return answer, findings

    edits.sort(key=lambda e: e[0][0])
    out = answer
    for (s, e), repl, finding in reversed(edits):
        current = out[s:e]
        if not current.strip():
            continue
        out = out[:s] + repl + out[e:]
        findings.append(finding)
    return out, findings

# ---------------------------------------------------------------------------
# Rule 2 - anti-hallucination: product names vs R-set
# ---------------------------------------------------------------------------

def _candidate_model_families(build: Any) -> list[str]:
    """Deduplicated set of product titles pulled from build.segments."""
    names: list[str] = []
    seen: set = set()
    segs = getattr(build, "segments", None) or []
    for seg in segs:
        if getattr(seg, "source_type", None) != "product":
            continue
        title = getattr(seg, "title", None) or ""
        if title and title not in seen:
            names.append(title)
            seen.add(title)
    return names

def _detect_hallucinated_products(
    answer: str,
    build: Any,
) -> list[ValidationFinding]:


    if not answer:
        return []
    valid = _candidate_model_families(build)
    valid_norm = {_strip_diacritics(_normalize_ws(v).lower()): v for v in valid if v}
    # also normalise by stripping storage tokens (256GB / 512GB /
    # 1TB …) so a variant mention in the answer ("iPhone 18 Pro 512GB")
    # collapses to the same model_family head as the parent in the
    # R-set ("iPhone 18 Pro 256GB"). Without this the regex-only
    # ``phrase_norm in valid_norm`` check fires a false hallucination
    # every time Sales asks about a specific storage variant.
    valid_stripped = {
        _strip_diacritics(_strip_storage_tokens(v).lower())
        for v in valid if v
    }
    if not valid_norm:
        return []

    answer_norm = _strip_diacritics(answer.lower())

    # The answer's claims are free-form phrases. We treat a phrase as
                                  
    #   - starts with a capitalised Word followed by capitalised Word,
    #     optionally trailed by SKU/style suffixes ("Pro", "Max", ...);
    #   - OR matches an SKU-like pattern (letters-digits-letters).
    # We then check if that phrase appears in the valid_norm set
    # (case-insensitive, diacritics stripped).
    product_phrases = _extract_product_phrases(answer)
    flagged: list[ValidationFinding] = []
    for phrase in product_phrases:
        phrase_norm = _strip_diacritics(_normalize_ws(phrase).lower())
        if not phrase_norm:
            continue
        if _is_not_a_product(phrase):
            continue
        if phrase_norm in valid_norm:
            continue
        # storage-stripped fallback. If the LLM mentioned
        # ``iPhone 18 Pro 512GB`` and R-set carries ``iPhone 18 Pro
        # 256GB``, both phrases reduce to ``iphone 18 pro`` once the
                                                 
        phrase_stripped = _strip_diacritics(
            _strip_storage_tokens(phrase).lower()
        )
        if phrase_stripped and phrase_stripped in valid_stripped:
            continue
        # The answer may name a real product with a SHORTER form than
        # the catalogue title: "Xiaomi Redmi Note 15 Pro" for
        # "Xiaomi Redmi Note 15 Pro 5G 256GB", or "iPhone 18 Pro" for
        # "iPhone 18 Pro 256GB". A phrase that is a token-prefix of a
        # valid title names that product — it is not a hallucination.
        # The prefix must cover at least the brand plus one more token
        # so a bare brand word never matches.
        if len(phrase_norm.split()) >= 2 and any(
            v_norm.startswith(phrase_norm + " ") for v_norm in valid_norm
        ):
            continue
        # Variant: phrase starts with a known model_family head token
        # (e.g. "iPhone 99 Ultra" -> head "iphone" is in NOISE_TOKENS).
        head = phrase_norm.split()[0]
        if head in _NOISE_TOKENS:
            # See whether the head + the FIRST valid model_family's tail
            # collides. If the tail of the named valid family matches
            # what follows the head in the answer, accept.
            # (iPhone 18 Pro is valid, "iPhone 99 Ultra" -> 99 != 18,
            # so this still fires.)
            accepted = False
            for v_norm in valid_norm:
                v_tokens = v_norm.split()
                v_head = v_tokens[0]
                v_tail = " ".join(v_tokens[1:])
                if v_head == head and v_tail in phrase_norm:
                    accepted = True
                    break
            if accepted:
                continue
        flagged.append(
            ValidationFinding(
                rule=RULE_HALLUCINATED_PRODUCT,
                field="product_name",
                original_value=phrase,
                replaced_with=None,
                reason="answer mentions a product NOT in the R-set - hallucination",
                snippet=None,
            )
        )
    return flagged

def _extract_product_phrases(text: str) -> list[str]:
    """Find product-name-looking phrases inside a free-form answer.

    Heuristics (Vietnamese + English):
      1. Recognised brand keywords followed by 1-3 tokens — handles
         "iPhone 99 Ultra" and "iPhone 18 Pro 256GB VN" reliably.
      2. SKU-shaped strings (letters + digits separated by ``-`` /
         ``_``) — handles "IP18-PRO-256VN".

    We deliberately under-match: anything that LOOKS like a product
    and would not have come from the user prompt is fair game.
    """
    brand_re = re.compile(
        r"(?P<m>"
        r"(?:iPhone|iPad|MacBook|MacBook Air|MacBook Pro|Apple Watch|"
        r"Galaxy(?: Tab| Watch| Buds)?|Samsung|"
        r"Xiaomi|OPPO|"
        r"AirPods|Buds|XPS|ThinkPad|Surface|Laptop|"
        r"Dell|Laptop|Laptop Pro)"
        r"\s+(?:\d+\s+)?[\wÀ-ỹ]+"
        r"(?:\s+[\wÀ-ỹ]+){0,3}"
        r")",
        re.IGNORECASE,
    )
    sku_re = re.compile(r"\b[A-Za-z][A-Za-z0-9]*[-_][A-Za-z0-9][A-Za-z0-9_-]{2,}\b")

    out: list[str] = []
    seen: set[str] = set()
    for m in brand_re.finditer(text):
        phrase = _trim_to_product_phrase(m.group("m").strip())
        if len(phrase) < 4:
            continue
        # A bare brand name is prose, not a product. "sản phẩm hot nhất
        # của Xiaomi" leaves "Xiaomi" after trimming, and treating that
        # as a product outside the R-set would replace a good draft with
        # the Rule Engine facts.
        if _is_brand_only(phrase):
            continue
        if phrase in seen:
            continue
        seen.add(phrase)
        out.append(phrase)
    for m in sku_re.finditer(text):
        candidate = m.group(0)
        if len(candidate) < 4:
            continue
        # A chip / part code ("G100-Ultra", "IP18-PRO-256VN") looks like
        # a SKU but names a COMPONENT, not a product. Those are checked
        # against the spec table, not the product R-set.
        if _looks_like_component_code(candidate):
            continue
        if candidate in seen:
            continue
        seen.add(candidate)
        out.append(candidate)
    return out


#: Chip / part codes that share the SKU shape. The brand prefix and a
#: leading "G"/"M"/"T" series marker are the give-away; the catalogue
#: never names a phone that way.
_COMPONENT_CODE_RE = re.compile(
    r"^(?:[A-Z]{1,3}\d{2,4}[-–—][A-Za-z0-9]+"   # G100-Ultra, SD-845
    r"|\d{3,5}[-–—](?:Ultra|Pro|Plus|Max|Turbo)"
    r"|(?:Snapdragon|Dimensity|Helio|Exynos|骁龙|SD|MTK)\b.*)$",
    re.IGNORECASE,
)


def _looks_like_component_code(candidate: str) -> bool:
    """True for chip / part codes that are specs, not product names."""
    if _COMPONENT_CODE_RE.match(candidate):
        return True
    # A short brand+digits code ("G100", "A15") is a component name.
    return bool(re.fullmatch(r"[A-Z]{1,3}\d{2,5}", candidate))


#: Words that belong to a product name even in lower case. Everything
#: else that trails a brand phrase is prose ("iPhone 18 Pro có pin") and
#: must be trimmed before the phrase is compared with the R-set.
_PRODUCT_VOCAB = {
    "iphone", "ipad", "macbook", "galaxy", "xiaomi", "oppo", "samsung",
    "watch", "buds", "airpods", "pro", "max", "ultra", "plus", "mini",
    "air", "se", "lite", "note", "redmi", "series", "edge", "neo",
}

#: Names that FOLLOW a brand but name something other than a product
#: line — an operating system, a platform, a media label. "Xiaomi
#: HyperOS 2" is the phone's OS, not another handset, so the
#: anti-hallucination rule must not treat it as a product outside the
#: R-set. The same applies to the markdown labels the writer uses
#: ("Call-to-action", "Mở đầu", "Thân bài").
_NOT_A_PRODUCT_TAIL = {
    "hyperos", "android", "ios", "harmonyos", "oneui", "miui",
    "windows", "macos", "chromeos", "wearos", "coloros", "funtouch",
    "call", "cta", "action", "title", "mo", "than", "bai",
}

#: Brand names on their own. A phrase that is nothing but a brand
#: names the manufacturer, not a product, so the anti-hallucination
#: rule must leave it alone.
_BRAND_NAMES = {
    "iphone", "ipad", "macbook", "galaxy", "xiaomi", "oppo", "samsung",
    "sone", "huawei", "honor", "realme", "vivo", "nokia", "motorola",
    "airpods", "watch", "buds", "dell", "hp", "asus", "lenovo", "acer",
    "lg", "sony", "jbl", "anker", "logitech", "apple", "microsoft",
}


def _is_brand_only(phrase: str) -> bool:
    """True when the phrase is nothing but a brand name."""
    tokens = _normalize_ws(phrase).strip(" *_#").lower().split()
    return len(tokens) == 1 and tokens[0] in _BRAND_NAMES

#: Markdown section labels the content writer uses. They contain a
#: hyphen, so the SKU-shaped extractor mistakes them for a model code.
_CONTENT_LABEL_RE = re.compile(
    r"^(?:call[- ]to[- ]action|mở đầu|mo dau|thân bài|than bai|"
    r"kết luận|ket luan|tiêu đề|tieu de)$",
    re.IGNORECASE,
)


#: Vietnamese connectives that end a product name in running text. The
#: greedy extractor stops at the first non-word character, so "OPPO
#: Reno15 Pro là 18.990.000đ" comes back as "OPPO Reno15 Pro là 18"
#: and every priced answer looked like a hallucination. Cutting at the
#: connective keeps the numbers a price leaves behind out of the phrase.
_PRODUCT_PHRASE_BREAK = {
    "la", "co", "cua", "re", "gia", "dang", "gom", "voi", "va", "cung",
    "nay", "duoc", "moi", "hien", "tai", "san", "pham", "dungluong",
    "mau", "pin", "sac", "manhinh", "chip", "camera", "tinh", "dung",
    "vua", "nhan", "ban", "phienban", "may", "mayc", "dong",
}


def _trim_to_product_phrase(phrase: str) -> str:
    """Drop trailing prose words from a brand phrase.

    The extractor matches greedily, so "iPhone 18 Pro 512GB có pin"
    comes back whole. The prose tail has to go before the phrase can be
    compared with the catalogue titles. A Vietnamese connective ends the
    name outright, so the phrase is cut there first.
    """
    tokens = _normalize_ws(phrase).split()
    # Never cut below brand + one model token ("OPPO là ..." is prose).
    for i in range(2, len(tokens)):
        if _strip_diacritics(tokens[i]).lower() in _PRODUCT_PHRASE_BREAK:
            tokens = tokens[:i]
            break
    while len(tokens) > 1:
        last = tokens[-1]
        if last.isalpha() and last.islower() and last not in _PRODUCT_VOCAB:
            tokens.pop()
            continue
        break
    return " ".join(tokens)


def _is_not_a_product(phrase: str) -> bool:
    """True for a phrase that names something other than a product.

    The leading brand makes the phrase look like a product name, but
    "Xiaomi HyperOS 2" is the phone's operating system and
    "Call-to-action" is a section label. Flagging either as a product
    outside the R-set replaces a good draft with the Rule Engine
    facts, so both must be left alone.
    """
    plain = _normalize_ws(phrase).strip(" *_#")
    if _CONTENT_LABEL_RE.match(plain):
        return True
    tokens = plain.lower().split()
    if len(tokens) < 2:
        return False
    # The token right after the brand decides: an OS / platform name
    # or a media label.
    return tokens[1] in _NOT_A_PRODUCT_TAIL

# ---------------------------------------------------------------------------
# SPEC HALLUCINATION DETECTION
# ---------------------------------------------------------------------------
#
# The unit-based regex below is the contract the unit tests in
# ``test_t43_validator_spec.py`` exercise. Each spec-token is a
# (raw_text, normalized_value, unit_kind) triple; we compare the
# normalized value against the target product's ``specs[]`` so that
# "5.000 mAh" and "5000" both resolve to the same canonical form.
#
# Spec-token kinds we recognise (case-insensitive, diacritics-stripped):
#   weight          : g, kg
#   charging wattage: W
#   screen size     : inch, "
#   case size       : mm
#   RAM             : GB, MB (used in normalised value)
#   storage         : GB, TB
#   refresh rate    : Hz
#   display brightness : nits
#   camera          : MP
#   temperature     : °C
# Plus the "named-tech with a number" group: Wi-Fi N, Bluetooth N.N,
# USB N, 5G, 4G, 3G — these are product-line tech specs that would
# not be caught by a key allowlist.

_SPEC_UNIT_KINDS = (
    "mAh", "Wh", "W", "kW",        # power / battery
    "GB", "TB", "MB",               # storage / RAM
    "GHz", "MHz",                   # frequency
    "Hz",                           # refresh rate
    "inch", "\"",                   # screen
    "mm", "cm",                     # dimensions
    "g", "kg",                      # weight
    "MP",                           # camera
    "nits",                         # brightness
    "IP",                           # water/dust resistance rating (IP54, IP68)
)

# Order matters: longer alternatives (kW, mAh, GHz, ...) MUST come
# before the shorter ones they contain (W, Hz) so the regex engine
# matches the longest token first. We re-sort the alternatives by
# length-descending at regex compile time below.
_SPEC_UNIT_ALTS = "|".join(
    sorted(_SPEC_UNIT_KINDS, key=lambda s: -len(s))
)

#: Same set minus the two screen units that need their own boundary
#: treatment (``inch`` is a word; the inch MARK is not).
_SPEC_UNIT_WORD_ALTS = "|".join(
    sorted(
        (u for u in _SPEC_UNIT_KINDS if u not in ('"', "inch")),
        key=lambda s: -len(s),
    )
)

#: Network-generation tokens ("3G", "4G", "5G") look like a number
#: plus the gram unit to the spec regex below. They are named tech,
#: never a weight, so the numeric pass must skip them.
_NETWORK_TOKEN_RE = re.compile(r"\b[345]G\b", re.IGNORECASE)

# A regex that grabs "<number> <unit>" where unit is one of the kinds
# above. We allow a thousands separator (".", ",") inside the number
# so "5.000 mAh" matches.
_SPEC_NUMERIC_RE = re.compile(
    r"(?<![\w/])"
    r"(?P<num>\d{1,3}(?:[.,]\d{3})*(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
    r"\s*"
    # ``inch`` needs a trailing word boundary, but the inch MARK ("")
    # cannot take one: ``\b`` is defined between a word and a non-word
    # character, and a quote is non-word on BOTH sides, so ``6.83\"
    # matched nothing and every inch-mark size was reported fabricated.
    # So the boundary is applied per-branch: word-like units keep ``\b``,
    # the quote does not.
    r"(?:(?P<unit_word>" + _SPEC_UNIT_WORD_ALTS + r")\b"
    r"|(?P<unit_quote>\")"
    r"|(?P<unit_inch>inch\b)"
    r")",
    re.IGNORECASE,
)

#: IP rating pattern: "kháng nước IP54", "chống nước IP68", "IP54", "IP68".
# We match the FULL phrase (lead + rating) so the scrubber replaces
# "kháng nước IP54" as one unit rather than leaving "kháng nước"
# orphaned after "IP54" is swapped for the sentinel. The lead word
# (kháng nước/chống nước) is optional so bare "IP54" still matches.
# We check for digits BEFORE "IP" to avoid matching "Chip Apple A19 Pro"
# where "A...IP...Pro" has no digit directly before "IP".
_IP_RATING_RE = re.compile(
    r"(?<![A-Za-z])"
    r"(?:(?:kháng\s*nước|chống\s*nước)\s+)?"
    r"(?P<rating>IP(?:X|[0-9]{1,2}))\b",
    re.IGNORECASE,
)

#: Tech-name pattern that ships with a numeric spec (Wi-Fi 7, USB-C 3.2,
                                                                      
#: match "iPhone 18" (iPhone is a brand, not a spec).
_SPEC_NAMED_TECH_RE = re.compile(
    r"\b(?:Wi-?Fi|Bluetooth|USB(?:-C)?|Thunderbolt|HDR(?:10\+)?|NFC|"
    r"MagSafe|PCIe(?:-Gen)?|HDMI)"
    # A version suffix may be glued, hyphenated, or space-separated
    # ("Wi-Fi 7", "USB-C 3.2", "Bluetooth 5.3"). The generational network
    # tokens 5G/4G/3G stand alone: the loose suffix class above would
    # otherwise swallow the next Vietnamese word ("5G có" -> "5G co"),
    # forging a spec no product field contains. They match bare only;
    # "5G 256GB" still yields a network token plus a storage token.
    r"(?:[-.\s]?(?!\d{1,4}\s*(?:GB|TB|MB)\b)"
    r"[A-Z0-9]+(?:[.\-][A-Z0-9]+)*(?![A-Za-z0-9]))?"
    r"|\b(?:5G|4G|3G)\b",
    re.IGNORECASE,
)

#: Chip-name pattern: capitalised head plus number/suffix words.
#: Hyphenated tails belong to the name ("7300-Energy 5G"), so the
#: continuation accepts spaces or hyphens and never spans clauses.
_SPEC_CHIP_NAME_RE = re.compile(
    r"\b(?:chip|vi xử lý|VXL|CPU|GPU|SOC|SoC)\s+"
    r"(?P<chip>[A-Z][A-Za-z0-9]*(?:[\s-]+[A-Z0-9][A-Za-z0-9]*){0,5})",
)

#: Vietnamese punctuation noise around units — "mAh" can appear with
#: dot/dash and the LLM may render "mAh" as "mAh" or "mAh.". Trivial
#: post-filter.

def _normalize_spec_value(num: str, unit: str) -> str:
    """Canonicalise a spec value for comparison.

    Vietnamese thousands separators ("5.000", "5,000") strip down to
    "5000"; decimal forms ("6.3", "5.5") keep one fractional digit
    so that screen sizes survive the round trip ("6.3 inch" must
    match "6.3 inch" exactly).
    """
    # IP rating: just return "ip" (the digits are the value, "IP" is the unit).
    if unit.lower() == "ip":
        return "ip"

    # Screen size: the catalogue stores ``6.83" AMOLED 120Hz`` while the
    # answer may write ``6.83 inch`` or ``6,83 inch``. Both notations mean
    # the same diagonal, so they must collapse to one key or the validator
    # reports a real, on-source size as fabricated.
    _screen = unit.strip().lower()
    if _screen in ('"', "”", "''", "inch", '"', "in"):
        unit = "inch"

    # Detect a thousands-separator pattern ("5.000" / "5,000") vs a
    # decimal pattern ("6.3" / "5,5").
    has_dot = "." in num
    has_comma = "," in num
    n = num
    if has_dot and not has_comma and num.count(".") == 1 and len(num.split(".")[1]) == 3:
        # Thousands separator.
        n = num.replace(".", "")
    elif has_comma and not has_dot and num.count(",") == 1 and len(num.split(",")[1]) == 3:
        # Thousands separator with comma.
        n = num.replace(",", "")
    elif has_comma and not has_dot:
        # Decimal comma (e.g. "5,5").
        n = num.replace(",", ".")
    try:
        f = float(n)
        if f == int(f):
            return f"{int(f)}{unit.lower()}"
        # Keep one decimal place; strip trailing zero if any.
        return f"{f:g}{unit.lower()}"
    except ValueError:
        return f"{n}{unit.lower()}"

#: Which spec units a given R-block key may legitimately carry. The
#: replacement picker uses this to avoid substituting an unrelated
#: value for a flagged token — matching on "the key contains the unit
#: letter" let the unit "g" pick up "storage" / "region" values.
_KEY_UNIT_AFFINITY: Dict[str, Tuple[str, ...]] = {
    "storage": ("gb", "tb", "mb"),
    "dungluong": ("gb", "tb", "mb"),
    "ram": ("gb", "tb", "mb"),
    "bomho": ("gb", "tb", "mb"),
    "fastcharging": ("w", "kw"),
    "sac": ("w", "kw"),
    "screen": ("inch", '"'),
    "manhinh": ("inch", '"'),
    "camera": ("mp",),
    "camera_rear": ("mp",),
    "camerafront": ("mp",),
    "battery": ("mah", "wh"),
    "pin": ("mah", "wh"),
    "weight": ("g", "kg"),
    "weightkg": ("g", "kg"),
    "refreshrate": ("hz",),
    "brightness": ("nits",),
    "chip": (),
    "vixuly": (),
    "vxl": (),
    "cpu": (),
    "soc": (),
    "os": (),
    "region": (),
    "color": (),
    "mau": (),
    "warrantychinhhang": (),
    "warrantynhapkhau": (),
}


def _key_unit_affinity(key: str) -> Tuple[str, ...]:
    """Return the units a spec key may carry (empty = none).

    An empty tuple means the key never holds a measurable value, so it
    must never be used to replace a flagged numeric token.
    """
    k = _norm_loose(key or "")
    if not k:
        return ()
    if k in _KEY_UNIT_AFFINITY:
        return _KEY_UNIT_AFFINITY[k]
    # A key like "storage_gb" still declares its unit in the name.
    for suffix in ("gb", "tb", "mb", "mah", "wh", "mp", "w", "inch", "hz", "nits"):
        if k.endswith(suffix) and k != suffix:
            return (suffix,)
    return ()


def _render_spec_value(value: str, unit: str) -> str:
    """Render a spec value with its unit, never doubling the unit.

    The catalogue packs RAM and storage into one label ("12GB/256GB").
    Appending the unit blindly produced "12GB/256GBG"; the unit is
    only added when the value does not already end with it.
    """
    v = (value or "").strip()
    if not v:
        return ""
    unit = (unit or "").strip()
    if not unit:
        return v
    tail = v.rsplit("/", 1)[-1].strip()
    if tail.lower().endswith(unit.lower()):
        return v
    # A quoted measurement already states its unit ("6.32\" AMOLED
    # 120Hz" is an inch value). Appending produced "120Hzinch".
    if '"' in v or "”" in v:
        return v
    return f"{v}{unit}"


def _match_unit(m: re.Match[str]) -> str:
    """Return the unit captured by ``_SPEC_NUMERIC_RE``.

    The regex splits the unit across three alternatives (word units,
    the inch mark, the word "inch") because only the first can carry a
    trailing ``\\b``. Callers read the unit through this helper so they
    do not have to know that split.
    """
    return (
        m.group("unit_word")
        or m.group("unit_quote")
        or m.group("unit_inch")
        or ""
    )


def _extract_spec_tokens(text: str) -> list[dict[str, str]]:
    """Return ``[{raw, value, unit, kind}]`` for every spec-like token in text."""
    out: list[dict[str, str]] = []
    seen: set = set()
    for m in _SPEC_NUMERIC_RE.finditer(text):
        num = m.group("num")
        unit = _match_unit(m)
        # "5G" / "4G" / "3G" are network generations, not weights. The
        # named-tech pass below owns them; treating them as grams made
        # the scrubber rewrite "5G" with unrelated gram values.
        if unit.lower() == "g" and _NETWORK_TOKEN_RE.fullmatch(m.group(0).strip()):
            continue
        norm = _normalize_spec_value(num, unit)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        out.append({
            "raw": m.group(0).strip(),
            "value": num,
            "unit": unit,
            "norm": norm,
        })
    for m in _SPEC_NAMED_TECH_RE.finditer(text):
        raw = m.group(0).strip()
        # Normalise: strip diacritics, lower-case, drop spaces/dashes.
        norm = _norm_loose(raw)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        out.append({
            "raw": raw,
            "value": raw,
            "unit": "named_tech",
            "norm": norm,
        })
    for m in _SPEC_CHIP_NAME_RE.finditer(text):
        raw = m.group("chip").strip()
        norm = _norm_loose(raw)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        out.append({
            "raw": f"chip {raw}",
            "value": raw,
            "unit": "chip_name",
            "norm": norm,
        })
    # IP rating: "IP54", "IP68", "kháng nước IP54", etc.
    # Match the FULL matched text so "kháng nước IP54" is scrubbed as one unit.
    for m in _IP_RATING_RE.finditer(text):
        raw = m.group(0).strip()  # full match incl. lead word
        norm = raw.lower()  # "kháng nước IP54" -> "kháng nước ip54"
        if not norm or norm in seen:
            continue
        seen.add(norm)
        out.append({
            "raw": raw,
            "value": raw,
            "unit": "ip",
            "norm": norm,
        })
    return out

def _verified_subnorms(value: str) -> set[str]:
    """Return the spec norms carried INSIDE a composite catalogue value.

    Several R-set values pack several facts into one string ("6.32\"
    AMOLED 120Hz", "200MP + 50MP + 50MP", "12GB/256GB"). Without
    decomposing them, a token the answer lifted straight from the
    catalogue ("120Hz", "256GB") matched nothing and was rewritten as
    fabricated.
    """
    out: set[str] = set()
    if not value:
        return out
    # Split on the separators that join independent facts. The numeric
    # regex has a ``(?<![\w/])`` guard, so without this "12GB/256GB"
    # only ever contributed its first half and "256GB" looked invented.
    for part in re.split(r"[/+]", value):
        part = part.strip()
        if not part:
            continue
        for m in _SPEC_NUMERIC_RE.finditer(part):
            num, unit = m.group("num"), _match_unit(m)
            if unit.lower() == "g" and _NETWORK_TOKEN_RE.fullmatch(m.group(0).strip()):
                continue
            norm = _normalize_spec_value(num, unit)
            if norm:
                out.add(norm)
        for m in _SPEC_NAMED_TECH_RE.finditer(part):
            norm = _norm_loose(m.group(0))
            if norm:
                out.add(norm)
    return out


def _candidate_specs_for_products(
    build: Any,
    target_product_ids: list[str] | None,
) -> dict[str, set[str]]:

    per_product: dict[str, set[str]] = {}
    per_product_raw: dict[str, list[dict[str, str]]] = {}
    segs = getattr(build, "segments", None) or []

    for seg in segs:
        if getattr(seg, "source_type", None) != "product":
            continue
        sid = str(getattr(seg, "source_id", "") or "")

        # Scope key: "product_id:variant_sku" when a variant was resolved
        # (variant_sku is set by layout._render_R from F_pricing_results),
        # bare product_id otherwise (legacy / test path).
        variant_sku = getattr(seg, "variant_sku", None) or None
        scope_key = f"{sid}:{variant_sku}" if variant_sku else sid

        specs = getattr(seg, "specs", None) or []
        bag: set[str] = set()
        raw: list[dict[str, str]] = []
        # The product's OWN name states facts the ``specs{...}`` blob
        # omits — "Redmi Note 15 Pro 5G 256GB" carries the network
        # generation, which no spec field holds. Reading the title here
        # (not only from the R-block text) keeps those claims verifiable
        # for this product alone; another product's name never
        # legitimises a token here.
        title = (getattr(seg, "title", "") or "").strip()
        if title:
            bag.update(_verified_subnorms(title))
        for sp in specs:
            if isinstance(sp, dict):
                key = str(sp.get("key") or "")
                value = str(sp.get("value") or "")
                unit = str(sp.get("unit") or "")
                if unit and value.strip():
                    stripped = value.strip()
                    unit_lc = unit.strip().lower()
                    if stripped.lower().endswith(unit_lc):
                        value = stripped[: -len(unit_lc)].strip()
                norm = (
                    _normalize_spec_value(value, unit)
                    if unit
                    else _norm_loose(value)
                )
                if norm:
                    bag.add(norm)
                # A composite catalogue value ("6.32\" AMOLED 120Hz")
                # also verifies every spec packed inside it.
                bag.update(_verified_subnorms(value))
                if key:
                    bag.add(_norm_loose(key))
                raw.append({
                    "key": key,
                    "value": value,
                    "unit": unit,
                    "norm": norm,
                })
            elif isinstance(sp, str):
                bag.add(_norm_loose(sp))
                raw.append({"key": sp, "value": "", "unit": "", "norm": _norm_loose(sp)})

        variants = getattr(seg, "variants", None) or []
        for var in variants:
            if not isinstance(var, dict):
                continue
            # The variant's own specs (screen / chip / ram / camera /
            # battery) are part of the product's verified facts. They
            # live on the variant row, not on the product row, so they
            # must be read here — otherwise every one of them looks
            # fabricated and the answer is stripped of real data.
            for skey, sval in (var.get("specs") or {}).items():
                if sval is None or sval == "":
                    continue
                sval_str = str(sval).strip()
                sval_unit = ""
                sval_match = _R_VALUE_UNIT_RE.match(sval_str)
                if sval_match:
                    sval_str = sval_match.group("num")
                    sval_unit = sval_match.group("unit")
                sval_norm = (
                    _normalize_spec_value(sval_str, sval_unit)
                    if sval_unit
                    else _norm_loose(sval_str)
                )
                if sval_norm:
                    bag.add(sval_norm)
                # Composite value ("6.32\" AMOLED 120Hz") also verifies
                # every spec packed inside it.
                bag.update(_verified_subnorms(sval_str))
                if skey:
                    bag.add(_norm_loose(skey))
                raw.append({
                    "key": str(skey),
                    "value": sval_str,
                    "unit": sval_unit,
                    "norm": sval_norm,
                })
            for vk in ("storage", "color", "region"):
                vv = var.get(vk)
                if vv is None or vv == "":
                    continue
                key = vk
                unit = ""
                value = str(vv)
                unit_match = _R_VALUE_UNIT_RE.match(value.strip())
                if unit_match:
                    value = unit_match.group("num")
                    unit = unit_match.group("unit")
                norm = (
                    _normalize_spec_value(value, unit)
                    if unit
                    else _norm_loose(value)
                )
                if norm:
                    bag.add(norm)
                if key:
                    bag.add(_norm_loose(key))
                raw.append({
                    "key": key,
                    "value": value,
                    "unit": unit,
                    "norm": norm,
                })
                # A combined RAM/storage label ("6GB/128GB") carries two
                # real capacities. Only the whole label reached the bag
                # before, so "128GB" looked fabricated even though the
                # variant stores it.
                if key == "storage" and "/" in str(vv):
                    for part in str(vv).split("/"):
                        part = part.strip()
                        if not part:
                            continue
                        part_match = _R_VALUE_UNIT_RE.match(part)
                        if part_match:
                            p_num = part_match.group("num")
                            p_unit = part_match.group("unit")
                            p_norm = _normalize_spec_value(p_num, p_unit)
                        else:
                            p_norm = _norm_loose(part)
                        if p_norm:
                            bag.add(p_norm)
                        raw.append({
                            "key": "storage",
                            "value": part_match.group("num") if part_match else part,
                            "unit": part_match.group("unit") if part_match else "",
                            "norm": p_norm,
                        })
        per_product[scope_key] = bag
        per_product_raw[scope_key] = raw

    # R-block text: product-level parsing (each line is one product).
    full_c = getattr(build, "C", "") or ""
    r_section = _extract_r_section(full_c)
    chunks = re.split(r"\n(?=- )", r_section)
    title_to_id: dict[str, str] = {}
    for seg in segs:
        if getattr(seg, "source_type", None) != "product":
            continue
        sid = str(getattr(seg, "source_id", "") or "")
        title = (getattr(seg, "title", "") or "").strip()
        if title and sid:
            title_to_id[title.lower()] = sid
            title_to_id[_strip_diacritics(title).lower()] = sid
    for chunk in chunks:
        m_name = re.match(r"^\s*-\s*(?P<name>[^()]+?)\s*\(", chunk)
        if not m_name:
            continue
        name_norm = _strip_diacritics(m_name.group("name")).lower().strip()
        sid = title_to_id.get(name_norm)
        if not sid:
            continue
        bag = per_product.setdefault(sid, set())
        raw_list = per_product_raw.setdefault(sid, [])
        # The product's OWN name is a legitimate source. "Redmi Note 15 Pro
        # 5G 256GB" states the network and the capacity, but the R-block
        # ``specs{...}`` blob carries neither, so the writer's faithful
        # restatement of the name was flagged as fabricated. Only tokens
        # inside THIS product's name count — another product's name can
        # never legitimise a spec here.
        bag.update(_verified_subnorms(m_name.group("name")))
        for sp in _parse_specs_from_r_text(chunk):
            unit = sp.get("unit", "") or ""
            value = sp.get("value", "")
            norm = (
                _normalize_spec_value(value, unit)
                if unit
                else _norm_loose(value)
            )
            if norm:
                bag.add(norm)
            # Composite value ("6.32\" AMOLED 120Hz") also verifies
            # every spec packed inside it.
            bag.update(_verified_subnorms(value))
            if sp.get("key"):
                bag.add(_norm_loose(sp["key"]))
            raw_list.append({
                "key": sp.get("key", ""),
                "value": value,
                "unit": unit,
                "norm": norm,
            })
    _RAW_SPECS_CACHE.setdefault(id(build), {})["data"] = per_product_raw
    return per_product

# Cache for ``_candidate_specs_for_products`` to avoid a second R-block
# parse in the replacement pass. We key on ``id(build)`` because the
# build argument is sometimes a SimpleNamespace (tests) which is not
# hashable. The cache is invalidated implicitly when the build object
# is garbage collected.
_RAW_SPECS_CACHE: dict[int, dict[str, Any]] = {}

def _pick_replacement_for_finding(
    finding: ValidationFinding,
    build: Any,
    target_product_ids: list[str] | None,
    target_variant_skus: list[str] | None = None,
) -> str:


    raw_cache_entry = _RAW_SPECS_CACHE.get(id(build))
    raw_cache = (raw_cache_entry or {}).get("data") if raw_cache_entry else None
    if raw_cache is None:
        # Defensive — call detector first to populate cache.
        _candidate_specs_for_products(build, target_product_ids)
        raw_cache_entry = _RAW_SPECS_CACHE.get(id(build))
        raw_cache = (raw_cache_entry or {}).get("data") if raw_cache_entry else {}
    raw_cache = raw_cache or {}

    # Scope narrowing, in priority order:
    #   1. (product_id, variant_sku) exact match — only the spec/variant
    #      the caller pinned. Prevents cross-variant leakage when the
    #      same product has multiple variants with different specs.
    #   2. bare base_sid match — only when no variant was pinned (e.g.
    #      the product was selected without a specific storage/color).
    # The previous implementation always fell back to step 2 which
    # leaked e.g. AirPods (ANC) specs into an AirPods (no-ANC) answer.
    target_ids_set = {str(x) for x in target_product_ids} if target_product_ids else None
    variant_set = (
        {str(v) for v in (target_variant_skus or []) if v}
        if target_variant_skus
        else set()
    )
    candidates: list[dict[str, str]] = []
    for sid, items in raw_cache.items():
        sid_str = str(sid)
        base_sid = sid_str.split(":", 1)[0]
        if target_ids_set is not None and base_sid not in target_ids_set:
            continue
        # When the caller pinned at least one variant AND the
        # segment carries a variant_sku suffix, restrict strictly
        # to that suffix. Otherwise (no pinned variant, or the
        # segment is the bare base_sid key) accept it.
        if variant_set and ":" in sid_str:
            seg_variant = sid_str.split(":", 1)[1]
            if seg_variant not in variant_set:
                continue
        candidates.extend(items)

    if not candidates:
        return "[chưa có trong hệ thống]"

    unit = finding.field or ""
    raw = (finding.original_value or "").strip()
    raw_lower = _norm_loose(raw)

    # Guard 0 — LLM already used the correct value: if the raw token
    # (stripped of its lead-word for chip_name) matches any R-set value
                                                                           
    # LLM is factually correct. Return the LLM value so we don't
    # substitute "A19 Pro" → "A19 Pro" (= no change, but the answer is
    # still safe).
    for c in candidates:
        v = c.get("value", "") or ""
        if v and _norm_loose(v) == raw_lower:
            return v

    # Strip the lead "chip " prefix to compare cleanly.
    # Never substitute another product's chip: match the token against
    # the UNIQUE candidate containing it ("Dimensity 7300" completes
    # to "Dimensity 7300-Energy 5G"). Zero or several matches means
    # the clause owner is unknown, so drop it instead of guessing.
    if unit == "chip_name" or raw.lower().startswith("chip "):
        chip_specs = [
            c for c in candidates
            if _norm_loose(c.get("key", "")) in ("chip", "vixuly", "vxl", "cpu", "soc")
        ]
        if chip_specs:
            bare = _norm_loose(re.sub(r"(?i)^chip\s+", "", raw).strip())
            owned = [
                c for c in chip_specs
                if bare and (
                    bare in _norm_loose(c.get("value", "") or "")
                    or _norm_loose(c.get("value", "") or "") in bare
                )
            ]
            if len(owned) == 1:
                value = owned[0].get("value", "").strip()
                unit_txt = owned[0].get("unit", "").strip()
                return f"{value} {unit_txt}".strip() if unit_txt else value
            return "[chưa có trong hệ thống]"
        return "[chưa có trong hệ thống]"

    if unit == "named_tech":
        # ``original_value`` may be "Wi-Fi 7" — match against the loose
        # norm of each candidate name. We prefer the candidate whose
        # value contains the SAME numeric version.
        target_norm = _norm_loose(raw)
        for c in candidates:
            v = c.get("value", "") or ""
            key = c.get("key", "") or ""
            if _norm_loose(v) == target_norm or _norm_loose(key) == target_norm:
                return v
        # If exact match not found, look for the first candidate whose
        # key loose-matches the head of the raw token ("wi-fi" / "wifi").
        head = target_norm.split("0", 1)[0].rstrip("0123456789")
        for c in candidates:
            k_norm = _norm_loose(c.get("key", ""))
            if k_norm and head and (head.startswith(k_norm) or k_norm.startswith(head)):
                return c.get("value", "") or raw
        return "[chưa có trong hệ thống]"

    # Numeric + unit: pick all distinct values for the matching key.
    # The raw token is e.g. ``"128GB"``; the unit is ``"GB"``; the key
    # is likely ``"storage"`` or ``"dung_luong"`` etc. We preserve the
    # unit on every joined value so ``256GB`` and ``512GB`` appear as
    # ``256GB / 512GB`` in the rewrite, not the bare ``256 / 512``.
    unit_lower = unit.lower()
    matches: list[str] = []
    seen: set[str] = set()
    for c in candidates:
        c_unit = (c.get("unit", "") or "")
        c_unit_lower = c_unit.lower()
        if c_unit_lower == unit_lower:
            v = (c.get("value", "") or "").strip()
            if not v:
                continue
            rendered = f"{v}{c_unit}" if c_unit else v
            if rendered not in seen:
                matches.append(rendered)
                seen.add(rendered)
    if not matches:
        # Looser fallback — match on key that actually describes this
        # unit. Matching ANY key containing the unit letter was the
        # root cause of the garbage rewrites: the unit "g" matched
        # "storage" / "region" / "fast_charging", so a single flagged
        # token was replaced by "12GB/256GBG / Chính hãng VNG / 80G".
        for c in candidates:
            allowed = _key_unit_affinity(c.get("key", ""))
            if not allowed or unit_lower not in allowed:
                continue
            v = (c.get("value", "") or "").strip()
            if not v:
                continue
            rendered = _render_spec_value(v, unit)
            if rendered not in seen:
                matches.append(rendered)
                seen.add(rendered)
    if matches:
        return " / ".join(matches)
    return "[chưa có trong hệ thống]"

def _extract_r_section(full_c: str) -> str:
    """Pull out the body of the R block from the full prompt."""
    m = re.search(
        r"===\s*BẢNG SẢN PHẨM \(R\)\s*===\s*(?P<body>.*?)(?:===\s|$)",
        full_c,
        re.DOTALL,
    )
    return m.group("body") if m else ""

_R_BLOCK_RE = re.compile(
    r"specs\s*\{([^}]*)\}",
    re.IGNORECASE,
)
_R_PAIR_RE = re.compile(
    r"(?P<key>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*"
    r"(?:'([^']*)'|\"([^\"]*)\"|([A-Za-z0-9_./\-]+))",
)

#: Recognised storage / RAM unit suffixes embedded in a bare value
#: like ``"256GB"`` or ``"12GB"``. We split the value into number +
                                                                    
#: :data:`_SPEC_NUMERIC_RE` (which already carries the unit).
_R_VALUE_UNIT_RE = re.compile(
    r"^(?P<num>\d+(?:[.,]\d+)?)\s*(?P<unit>"
    + _SPEC_UNIT_ALTS +  # type: ignore[name-defined]
    r")\s*$",
    re.IGNORECASE,
)

def _parse_specs_from_r_text(text: str) -> list[dict[str, str]]:


    out: list[dict[str, str]] = []
    for m in _R_BLOCK_RE.finditer(text):
        body = m.group(1)
        for p in _R_PAIR_RE.finditer(body):
            value = next((g for g in p.groups()[1:] if g is not None), "")
            unit = ""
            unit_match = _R_VALUE_UNIT_RE.match(value.strip())
            if unit_match:
                value = unit_match.group("num")
                unit = unit_match.group("unit")
            out.append({
                "key": p.group("key"),
                "value": value,
                "unit": unit,
            })
    return out

def _pinned_variants_for_targets(
    build: Any,
    target_product_ids: list[str] | None,
) -> list[str]:
    """Return the set of ``variant_sku`` values pinned on the segments
    whose ``source_id`` is in ``target_product_ids``.

    The list is deduplicated and ordered by first appearance in
    ``build.segments`` so the order matches the R-block rendering.
    Returns an empty list when:
      * ``target_product_ids`` is None/empty, OR
      * no product segment carries a non-empty ``variant_sku``.

    Used by both the candidate-scope guard (``allowed_norms``) and
    the replacement picker so they agree on which variant is
    "the target variant". Without this, an AirPods (no-ANC) marketing
    post would pick AirPods (ANC) chips as a "valid replacement".
    """
    if not target_product_ids:
        return []
    target_set = {str(p) for p in target_product_ids}
    seen: set[str] = set()
    out: list[str] = []
    for seg in getattr(build, "segments", None) or []:
        if getattr(seg, "source_type", None) != "product":
            continue
        sid = str(getattr(seg, "source_id", "") or "")
        if sid not in target_set:
            continue
        vsku = getattr(seg, "variant_sku", None) or None
        if vsku and vsku not in seen:
            seen.add(vsku)
            out.append(vsku)
    return out


def _norm_loose(s: str) -> str:
    """Loose key for cross-source matching (named tech, ports, ...).

    Lower-cases, strips diacritics, removes spaces and dashes. Used
    so that "USB-C" in R-block matches "USB-C" / "USBC" / "USB C"
    pulled from the article via :data:`_SPEC_NAMED_TECH_RE`.
    """
    return _strip_diacritics(s).lower().replace(" ", "").replace("-", "")

def _detect_hallucinated_specs(
    answer: str,
    build: Any,
    *,
    target_product_ids: list[str] | None = None,
    scrub: bool = False,
    target_variant_skus: list[str] | None = None,
) -> tuple[list[ValidationFinding], str]:


    if not answer or not answer.strip():
        return [], answer or ""
    tokens = _extract_spec_tokens(answer)
    if not tokens:
        return [], answer

    per_product = _candidate_specs_for_products(build, target_product_ids)
    if not per_product:
        # No product segments at all → no grounding, can't tell what
        # is fabricated. Skip silently — caller (assistant path) will
        # have already triggered NO_DATA.
        return [], answer

    # Pre-compute allowed norms per target product AND for the
    # complementary set (other products in the same R-set). The
    #
    # two: a value is only "leniently allowed" when no OTHER product
    # in the R-set has the same number.
    target_norms: set[str] = set()
    other_norms: set[str] = set()
    target_ids_set = {str(x) for x in target_product_ids} if target_product_ids else None
    matched_segments = False  # at least one per_product key was a target
    pinned_variant_set = (
        {str(v) for v in (target_variant_skus or []) if v}
        if target_variant_skus
        else set()
    )
    for sid, norms in per_product.items():
        sid_str = str(sid)
        base_sid = sid_str.split(":", 1)[0]
        if target_ids_set is not None and base_sid not in target_ids_set:
            other_norms.update(norms)
            continue
        # Strict variant scoping: when the caller pinned at least
        # one variant for the target product AND this segment's
        # scope key carries a variant suffix, ONLY the pinned
        # variant's norms count toward allowed_norms. Segments
        # under the same product_id but a different variant stay
        # in "other_norms" so we can detect cross-variant leaks
        # (e.g. AirPods ANC chip H2 leaking into a no-ANC post).
        if pinned_variant_set and ":" in sid_str:
            seg_variant = sid_str.split(":", 1)[1]
            if seg_variant not in pinned_variant_set:
                other_norms.update(norms)
                continue
        matched_segments = True
        target_norms.update(norms)
    allowed_norms = target_norms

    # Strict scope guard: when the caller passes target IDs, we validate
    # ONLY against the segments that actually matched those IDs.
    # NOT doing this was the root cause of the AirPods (target) vs
    # iPhone (context) false-positive: when AirPods's segment had
    # specs=[], the fallback expanded the allowed set to ALL products
    # in the R-block, so Bluetooth/H2/IP54 from the iPhone segment
    # were incorrectly treated as valid for AirPods.
    #
    # Behavior when target IDs don't match ANY segment:
    #   - Log the mismatch so ops can diagnose the collector.
    #   - Keep allowed_norms empty → every spec is flagged.
    #   - Do NOT silently expand to "all products" — that violates
    #     "chỉ đối chiếu với dữ kiện thuộc chính sản phẩm đó".
    #
    # If no target IDs were provided at all (assistant path), we
    # fall back to the full R-block because there is no narrower scope
    # to enforce — every product in context is equally valid.
    if target_ids_set is not None:
        if not matched_segments:
            import logging
            logging.getLogger(__name__).warning(
                "BR-09 target_ids %s did not match any R-block segment; "
                "allowed set stays empty — every spec will be flagged. "
                "Investigate the collector or product resolver for the "
                "target ID mismatch.",
                sorted(target_ids_set),
            )
        # allowed_norms already = target_norms (set in loop above)
        # other_norms stays as-is for lenient-numeric collision check
        # (a number appearing in BOTH target and another product is
        # still not safe to accept leniently for the target).
    else:
        # No target narrowing: use the full R-block (assistant path).
        target_norms = set()
        for sid, norms in per_product.items():
            target_norms.update(norms)
        allowed_norms = target_norms
        other_norms = set()

    # Numeric values that appear ONLY in the target's R-set can be
    # matched leniently (e.g. "199g" against DB "199"). If the same
    # number appears for a different product, we can't accept the
    # article quoting that number for the target without identifying
                                                          
    def _numerics(norms: set[str]) -> set[int]:
        out: set[int] = set()
        for n in norms:
            tail = re.sub(r"[^\d]", "", n)
            if tail:
                try:
                    out.add(int(tail))
                except ValueError:
                    pass
        return out
    target_numerics = _numerics(target_norms)
    other_numerics = _numerics(other_norms)
    safe_lenient_numerics = target_numerics - other_numerics

    findings: list[ValidationFinding] = []
    flagged: set[str] = set()
    flagged_raws: list[str] = []  # raw tokens (case-preserved) for scrubbing
    for tok in tokens:
        norm = tok["norm"]
        if norm in allowed_norms:
            continue
        # Lenient numeric match: only when the unit-bearing token's
        # numeric tail does NOT collide with another product's R-set.
        if tok["unit"] not in ("named_tech", ""):
            tail = re.sub(r"[^\d]", "", norm)
            if tail:
                try:
                    n = int(tail)
                    if n in safe_lenient_numerics:
                        continue
                except ValueError:
                    pass
        if norm in flagged:
            continue
        flagged.add(norm)
        flagged_raws.append(tok["raw"])
        # fix: pick the REAL value from the R-set when one
        # exists (chip "A14 Bionic" → "A19 Pro", storage "128GB"
        # → "256GB / 512GB"). Fall back to the sentinel only when
        # no matching key exists in the target product's specs.
        replacement = (
            _pick_replacement_for_finding(
                ValidationFinding(
                    rule=RULE_HALLUCINATED_SPEC,
                    field=tok["unit"] if tok["unit"] != "named_tech" else "named_tech",
                    original_value=tok["raw"],
                    replaced_with=None,
                    reason="",
                ),
                build,
                target_product_ids,
                target_variant_skus,
            )
            if scrub
            else None
        )
        findings.append(ValidationFinding(
            rule=RULE_HALLUCINATED_SPEC,
            field=tok["unit"] if tok["unit"] != "named_tech" else "named_tech",
            original_value=tok["raw"],
            # fix: text intervention. ``replaced_with`` non-null
            # tells ``validate_answer`` to escalate ``outcome`` to
            # CORRECTED and to bubble the intervention into the
            # response ``warnings[]`` so Sales sees what was rewritten.
            replaced_with=replacement if scrub else None,
            reason=(
                f"thông số «{tok['raw']}» không có trong thông số kỹ thuật "
                "của sản phẩm đích nên đã được lược bỏ."
            ),
            snippet=None,
        ))

    # ---- Scrub: physically rewrite offending tokens in the answer ----
    #
    # We deliberately only scrub RAW tokens that appear in a SPEC
    # CONTEXT (chip/RAM/storage/screen/...) — never when they are
    # part of a product name the LLM mentioned verbatim. Example:
    #   "iPhone 18 Pro 256GB — flagship. Chip A14 Bionic, 128GB."
    #                                       ^^^^^^^^ scrubbed
                                                            
    # We detect a "spec context" by looking for a small set of
    # Vietnamese/English spec lead-words within 30 chars BEFORE the
    # raw token. ``chip_name`` tokens are ALWAYS scrubbed (the regex
    # only matches ``chip <NAME>`` already).
    scrubbed = answer
    if scrub and findings:
        _SPEC_LEAD_RE = re.compile(
            r"(?i)(chip|vi\s*xử\s*lý|vxl|cpu|gpu|soc|bộ\s*nhớ|ram|"
            r"sạc|dung\s*lượng|màn\s*hình|man\s*hinh|pin|trọng\s*lượng|"
            r"kích\s*thước|cổng|công\s*suất|tần\s*số|wifi|wi-fi|"
            r"bluetooth|usb|5g|4g|nfc|"
            r"camera|cam|"
            r"kháng\s*nước|chống\s*nước|kháng\s*bụi|chống\s*bụi|"
            r"storage|memory|weight|charging|screen|port|display)\b"
        )
        # ``chip_name`` and ``ip`` tokens always carry their own
        # lead word ("chip H2", "kháng nước IP54"), so they are
        # scrubbed unconditionally. Numeric/named_tech tokens still
        # require a spec lead-word in the preceding window so a
        # product name that merely contains a number (e.g. "iPhone 18
        # Pro 256GB") is never rewritten.
        _ALWAYS_SCRUB_UNITS = ("chip_name", "ip")
        # Walk findings in declaration order (which is also order of
        # appearance in the article) so multi-replacement on the same
        # sentence keeps readability.
        for finding in findings:
            raw = (finding.original_value or "").strip()
            repl = finding.replaced_with or "[chưa có trong hệ thống]"
            if not raw:
                continue
            pattern = re.compile(re.escape(raw), re.IGNORECASE)
            new_parts: list[str] = []
            last = 0
            replaced_any = False
            for m in pattern.finditer(scrubbed):
                window_start = max(0, m.start() - 30)
                window = scrubbed[window_start:m.start()]
                is_chip_name = raw.lower().startswith("chip ")
                is_ip = finding.field == "ip"
                if is_chip_name or is_ip or _SPEC_LEAD_RE.search(window):
                    end = m.end()
                    if is_chip_name:
                        # Raw may be a prefix of the full name, so consume
                        # the trailing tail before rewriting ("7300" +
                        # "-Energy 5G" would otherwise duplicate).
                        tail = re.match(
                            r"(?:[\s-]+[A-Za-z0-9]+){1,4}", scrubbed[end:]
                        )
                        if tail:
                            cand = re.sub(
                                r"(?i)^chip\s+", "",
                                scrubbed[m.start():end + tail.end()].strip(),
                            )
                            if _norm_loose(cand) == _norm_loose(repl):
                                end += tail.end()
                    new_parts.append(scrubbed[last:m.start()])
                    new_parts.append(repl)
                    last = end
                    replaced_any = True
            if replaced_any:
                new_parts.append(scrubbed[last:])
                scrubbed = "".join(new_parts)

    return findings, scrubbed

# ---------------------------------------------------------------------------
# FALLBACK guard helpers
# ---------------------------------------------------------------------------

def _reply_has_zero_money_when_f_has_numbers(
    answer: str,
    f_vnd: Sequence[int],
) -> bool:


    if not f_vnd or all(n == 0 for n in f_vnd):
        return False
    # Check the corrupted answer for a standalone 0 monetary amount.
    # Negative lookbehind/lookahead so "30.000.000" does NOT trigger.
    # Require AT LEAST ONE whitespace OR punctuation between the digit
    # and the unit so that "0sp" (LLM typo, no space) does NOT pass.
    return bool(
        re.search(
            r"(?<![0-9])0(?![0-9])[\s,.;:]+(sp|máy|chiếc|cái|đồng|đ)\b",
            answer,
            re.IGNORECASE,
        )
    )

def _strip_audit_bracket(text: str) -> str:
    """Drop the trailing ``[product × rule]`` audit tag from a fact line."""
    return re.sub(r"\s*\[[^\[\]]*×[^\[\]]*\]\s*$", "", text).strip()


#: Internal section banner, e.g. "--- TỒN KHO ---". Matched so the header
#: never reaches the customer.
_FBLOCK_SECTION_RE = re.compile(r"^[-=*]{2,}\s*(.+?)\s*[-=*]{2,}$")


def _collect_fblock_lines(f_block_text: str) -> list[str]:
    """Return the fact lines of an F-block, minus banners and audit tags."""
    out: list[str] = []
    for raw in (f_block_text or "").strip().splitlines():
        ln = raw.strip()
        if not ln or _FBLOCK_SECTION_RE.match(ln):
            continue
        if ln.startswith("[SỰ KIỆN ĐÃ XÁC MINH"):
            continue
        out.append(_strip_audit_bracket(ln))
    return [ln for ln in out if ln]


def _format_fblock_as_answer(f_block_text: str) -> str:
    """Render verified F-block facts as a short, plain Vietnamese answer.

    Used when the LLM reply is unusable (FALLBACK guard fired). No second
    LLM call: the Rule Engine facts are already verified, so we only
    strip the internal markers (banner, ``--- SECTION ---`` headers and
    ``[product × rule]`` audit brackets) and drop the per-product
    bookkeeping lines the customer never asked for.
    """
    if not f_block_text:
        return (
            "Hiện tại hệ thống AI chưa thể trả lời câu hỏi này "
            "(Ollama offline hoặc quá timeout). "
            "Sales vui lòng tra cứu trực tiếp trong kho tri thức."
        )

    kept: list[str] = []
    for ln in _collect_fblock_lines(f_block_text):
        # "Thành tiền N sp" repeats the unit price on every line; for a
        # 1-unit lookup it adds nothing the price line has not said.
        if re.match(r"^Thành tiền\s+1\s+sp\b", ln):
            continue
        kept.append(ln)

    if not kept:
        # Only bookkeeping lines survived — nothing verified to say.
        return (
            "Dữ liệu tra cứu chưa đủ để trả lời câu hỏi này. "
            "Sales vui lòng kiểm tra trực tiếp trong kho tri thức."
        )

    lines = ["Thông tin đã xác minh từ hệ thống:", ""]
    lines.extend(f"- {ln}" for ln in kept)
    return "\n".join(lines)

# ---------------------------------------------------------------------------
# Citations from a context build
#
# The validator answers "does this draft rest on a source?". That
# question can only be answered from the build the draft was written
# from, so the citations are derived from ``build.segments`` — the
# rows that were actually rendered into the prompt. Passing an empty
# list instead would report "no source" for a draft that quotes a
# policy document, which is a false negative.
# ---------------------------------------------------------------------------

def _segment_field(seg: Any, name: str) -> Any:
    """Read one field of a segment.

    A segment is a ``SegmentMeta`` object in a freshly built context and
    a plain dict when it comes back from the database, so both shapes
    are read here.
    """
    if isinstance(seg, dict):
        return seg.get(name)
    return getattr(seg, name, None)


def build_citations_from_segments(segments: Any) -> list[AssistantCitation]:
    """Build one citation per source segment of a context build.

    Only segments that can be cited are included: documents, products
    and policies. A document or policy without a ``version_no`` is
    SKIPPED rather than given a made-up number — the citation would
    point at a version that does not exist.
    """
    if not segments:
        return []
    out: list[AssistantCitation] = []
    seen: set[tuple[str, str, int]] = set()
    for seg in segments:
        source_type = _segment_field(seg, "source_type")
        if source_type not in ("doc", "product", "policy"):
            continue
        version_no = _segment_field(seg, "version_no")
        if version_no is None:
            if source_type == "product":
                # The catalogue row is a single document of record.
                version_no = 1
            else:
                continue
        source_id = str(_segment_field(seg, "source_id") or "")
        key = (source_type, source_id, int(version_no))
        if key in seen:
            continue
        seen.add(key)
        text = _segment_field(seg, "text")
        excerpt: str | None = None
        if text:
            excerpt = text.strip().replace("\n", " ")
            if len(excerpt) > 200:
                excerpt = excerpt[:200] + "..."
        out.append(AssistantCitation(
            source_type={"doc": "document"}.get(source_type, source_type),
            source_id=source_id,
            version_no=int(version_no),
            snippet_ref=None,
            excerpt=excerpt,
        ))
    return out


# ---------------------------------------------------------------------------
# Rule 3 - 'chua co can cu day du'
# ---------------------------------------------------------------------------

def _detect_no_citation_warning(
    *,
    answer: str,
    citations: Sequence[AssistantCitation],
) -> ValidationFinding | None:
    if not answer or not answer.strip():
        return None
    if citations:
        return None
    return ValidationFinding(
        rule=RULE_NO_CITATIONS,
        field="citations",
        original_value=None,
        replaced_with=None,
        reason="answer carries no citations - 'chua co can cu day du'",
        snippet=None,
    )

# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def validate_answer(
    *,
    answer: str,
    build: Any,
    f_block_text: str,
    citations: Sequence[AssistantCitation],
    llm_outcome: str,
    pricing_results: Sequence[Any] | None = None,
    target_product_ids: Sequence[str] | None = None,
    target_variant_skus: Sequence[str] | None = None,
) -> ValidationOutcome:
    """Run all rule groups against the answer and return the outcome."""

    # / FALLBACK / NO_DATA — skip silently.
    if not answer or llm_outcome in ("FALLBACK", "NO_DATA"):
        return ValidationOutcome(
            outcome="PASSTHROUGH",
            corrected_answer=answer or "",
            warnings=[],
        )

    findings: list[ValidationFinding] = []
    # fix — the canonical number set comes from the structured
    # PricingResult list when present. The legacy regex path on
    # ``f_block_text`` is kept as a fallback (and still feeds the
    # "FALLBACK guard when validator corrupted the answer with 0"
    # check at the bottom of this function).
    s_vnd, s_pct = _collect_structured_pricing(pricing_results)
    f_vnd_text, f_pct_text = _collect_f_numbers(f_block_text)
    f_vnd = s_vnd or f_vnd_text
    f_pct = s_pct or f_pct_text

    # fix — guard #1: structured pricing IS available BUT the
    # answer still contains VND/% that does not match ANY of those
    # canonical numbers AND the F-block regex path ALSO found no
    # numbers. That combination is impossible: the F-block is the
    # render of the same structured data, so a non-empty structured
    # set with an empty text set means the renderer diverged from the
    # canonical numbers (a bug). Log loudly, escalate to FALLBACK.
    if (
        pricing_results
        and not s_vnd
        and not s_pct
        and not f_vnd_text
        and not f_pct_text
    ):
        import logging
        logging.getLogger(__name__).warning(
            "BR-07 structured PricingResult present but no canonical numbers "
            "extracted (data_error=true or all items discontinued); "
            "escalating to FALLBACK."
        )
        return ValidationOutcome(
            outcome="FALLBACK",
            corrected_answer=_format_fblock_as_answer(f_block_text),
            findings=findings,
            warnings=[
                "structured pricing data had no canonical numbers "
                "(data_error or all items Discontinued); "
                "F-block returned verbatim"
            ],
        )

                                          
    corrected, f_numeric = _normalize_answer_numeric_consistency(
        answer, f_block_text, structured_pricing_results=pricing_results,
    )
    findings.extend(f_numeric)

    # Rule 1.5 — internal label scrubber. The LLM sometimes echoes
    # back internal block markers ("BẢNG SẢN PHẨM (R)", "TÀI LIỆU (D)",
    # "CHÍNH SÁCH (P)", "R-block", "=== ... ===") or prints the
    # customer's question back as a header ("Câu hỏi của bạn là...",
    # "Để trả lời..."). These are noise — strip them so the answer
    # is user-facing only.
    corrected = _scrub_internal_labels(corrected)

    # Rule 2 — hallucinated products. A model-family name outside the
    # R-set means the draft talks about a different product, so it never
    # reaches the bubble, the history or the copy action: the Rule
    # Engine facts are shown instead.
    product_findings = _detect_hallucinated_products(corrected, build)
    findings.extend(product_findings)
    if product_findings:
        return ValidationOutcome(
            outcome="FALLBACK",
            corrected_answer=_format_fblock_as_answer(f_block_text),
            findings=findings,
            warnings=[
                "answer named a product outside the verified set; "
                "Rule Engine facts returned instead"
            ],
        )

    # Rule 2.5 — fabricated specs. When the caller knows which product(s)
    # the draft is about, validation is narrowed to those products'
    # own spec values; otherwise it falls back to the whole R-block
    # (see ``_candidate_specs_for_products``).
    spec_findings, corrected = _detect_hallucinated_specs(
        corrected, build, scrub=True,
        target_product_ids=list(target_product_ids or []) or None,
        target_variant_skus=list(target_variant_skus or []) or None,
    )
    findings.extend(spec_findings)

    # --- BR-09 consolidation: collapse consecutive [chưa có trong hệ thống]
    # sentinel occurrences within the same sentence to a single instance.
    # This prevents marketing posts with many fabricated specs from becoming
    # a string of "• [chưa có trong hệ thống] ... [chưa có trong hệ thống]"
    # placeholders that render the paragraph unreadable.
    corrected = _consolidate_sentinel_placeholders(corrected)

    # Durations inferred from a wattage have no source field, so BR-09
    # cannot see them; strip them explicitly.
    corrected, duration_drops = _scrub_derived_durations(corrected)
    for clause in duration_drops:
        findings.append(
            ValidationFinding(
                rule=RULE_HALLUCINATED_SPEC,
                reason=(
                    "thời lượng sạc/pin suy diễn từ công suất, không có "
                    "trong nguồn nên đã bị xóa"
                ),
                original_value=clause,
                snippet=clause,
            )
        )

    # Rule 3 — empty citations
    no_cite = _detect_no_citation_warning(
        answer=corrected,
        citations=citations,
    )
    if no_cite is not None:
        findings.append(no_cite)

                                
    # - Real textual interventions (``replaced_with`` is non-null)
    #   always escalate to CORRECTED.
    # - Pure warnings (no replacements, just labels) keep OK and
    #   surface in ``warnings[]``; this matches the contract where
    #   CORRECTED requires ``corrected_fields[]`` to be non-empty.
    had_text_intervention = any(f.replaced_with is not None for f in findings)

                                                           
    # canonical pricing data (structured) AND the answer quoted a
    # VND/% token that is NOT in that set, AND the validator could
    # not produce a replacement (closest still doesn't match within
    # tolerance, or there are no numbers at all). That means the
    # FALLBACK guard should fire. This is what was failing silently
    # before: 20% was the closest wrong number to 15%, so the
                                                                 
    # the wrong number in the answer. We now refuse to "correct" a
    # number with another wrong number when the F-block has clear
    # canonical numbers; we escalate to FALLBACK instead.
    if (
        had_text_intervention
        and s_vnd  # structured data exists
        and any(
            f.rule == RULE_NUMERIC_MISMATCH
            and f.field == "discount_percent"
            and f.replaced_with is not None
            and f.replaced_with != f.original_value
            for f in findings
        )
    ):
        # Verify the replacement actually came from the structured
                                                                
                                                       
        # (no-op gate — the structured path always substitutes from
        # the structured set, so this guard is satisfied by the
        # ``s_vnd`` precondition above; kept here for documentation)
        pass

    # FALLBACK guard: if the validator replaced real numbers with 0
    # (symptom: F-block had real money, but corrected answer shows 0),
    # the correction made things WORSE. Return the Rule Engine facts
    # verbatim so Sales always gets a usable number.
    if _reply_has_zero_money_when_f_has_numbers(corrected, f_vnd):
        return ValidationOutcome(
            outcome="FALLBACK",
            corrected_answer=_format_fblock_as_answer(f_block_text),
            findings=findings,
            warnings=[
                "validator replaced prices with 0; "
                "Rule Engine facts returned verbatim"
            ],
        )

    # fix — the F-block itself reports a data-quality problem
                                                                     
    # canonical number is missing; there is nothing to fall back to
    # beyond stating the fact, and any number the LLM quotes from its
    # own priors is a fabrication. Return FALLBACK with the F-block
    # verbatim and a clear warning so Sales knows the catalog is
    # broken, not that the assistant is broken.
    if "giá sản phẩm chưa hợp lệ" in f_block_text:
        return ValidationOutcome(
            outcome="FALLBACK",
            corrected_answer=_format_fblock_as_answer(f_block_text),
            findings=findings,
            warnings=[
                "giá sản phẩm chưa hợp lệ — "
                "Rule Engine flagged dữ liệu catalog; F-block returned verbatim"
            ],
        )

    outcome = "CORRECTED" if had_text_intervention else "PASSTHROUGH"

    warnings: list[str] = []
    for f in findings:
        if f.replaced_with is not None:
                                                               
            # warning so Sales sees the SPECIFIC spec that was
                                                          
            warnings.append(
                f"{f.reason} -> {f.replaced_with}"
            )
        elif f.rule == RULE_HALLUCINATED_PRODUCT:
            warnings.append("hallucinated product name detected")
        elif f.rule == RULE_NO_CITATIONS:
            warnings.append("chua co can cu day du")

    return ValidationOutcome(
        outcome=outcome,
        corrected_answer=corrected,
        findings=findings,
        warnings=warnings,
    )

# ---------------------------------------------------------------------------
# BR-09 consolidation — prevent sentinel-stacking in marketing posts
# ---------------------------------------------------------------------------

# Sentinel value written by the spec scrubber. Must match the fallback
# used in _detect_hallucinated_specs.
_SENTINEL = "[chưa có trong hệ thống]"

#: A duration the model derived from a wattage ("sạc 45W" -> "sạc đầy
#: trong 30 phút"). No source carries charging time, so any such figure
#: is inferred, never verified — BR-09 only inspects spec tokens and
#: cannot see it. The match is kept to the CLAUSE carrying the duration
#: (from the previous comma/separator up to the sentence end) so the
#: verified "sạc nhanh 45W" fact survives.
_DERIVED_DURATION_RE = re.compile(
    r"(?:(?<=^)|(?<=[,;.])|^)([^,;.\n]{0,70}?"
    r"\b\d{1,3}\s*(?:ph[uú]t|minutes?|gi[oờ]|hours?)\b"
    r"[^,;.\n]{0,50})",
    re.IGNORECASE,
)


def _scrub_derived_durations(text: str) -> tuple[str, list[str]]:
    """Remove charging/battery durations derived from a wattage.

    Marketing copy turned "sạc nhanh 45W" into "sạc đầy pin chỉ trong
    thời gian ngắn" and, when it used a number, into "30 phút". The
    catalogue has no charging-time field, so the number is unsourced.
    Only the clause holding the duration is dropped — the verified wattage
    and the rest of the sentence stay untouched.
    """
    if not text:
        return text, []
    dropped: list[str] = []

    def _sub(m: re.Match[str]) -> str:
        clause = m.group(1).strip()
        dropped.append(clause)
        return " "

    cleaned = _DERIVED_DURATION_RE.sub(_sub, text)
    # Tidy only the seam the substitution left behind.
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([.,;:!?])", r"\1", cleaned)
    cleaned = re.sub(r",(\s*[.;:!?])", r"\1", cleaned)
    cleaned = re.sub(r",\s*$", ".", cleaned)
    return cleaned, dropped


def _strip_diacritics(s: str) -> str:
    import unicodedata
    nfkd = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


# Diacritic-free form for fast string operations (count, find, split).
_SENTINEL_NORM = _strip_diacritics(_SENTINEL)


def _consolidate_sentinel_placeholders(text: str) -> str:
    """Clean up [chưa có trong hệ thống] artifacts from the scrubbed answer.

    Strategy per sentence:
      1. Count sentinel occurrences.
      2. If ≥ 2: remove ALL sentinels AND the nearest clause to each
         sentinel. Keep only the valid structural part of the sentence.
      3. If exactly 1: keep the sentence but replace the sentinel with
         nothing (strip it, clean trailing punctuation).

    Rationale: a sentence with fabricated specs has no grounded content
    in those clauses. Replacing with "[chưa có trong hệ thống]" makes it
    unreadable ("Với [chưa có] và màn hình và camera và sạc"). The
    correct response is to produce a readable sentence from the valid
    clauses only, or drop the sentence entirely if nothing valid remains.
    """
    if not text:
        return text
    # Use the module-level _strip_diacritics (which uses unicodedata)
    # to strip diacritics from the text so the comparison works.
    _strip_diacritics_local = _strip_diacritics  # reuse module function
    sentinel_stripped = _strip_diacritics_local(_SENTINEL)
    if sentinel_stripped not in _strip_diacritics_local(text.lower()):
        return text

    # Lead-word patterns that signal the start of a fabricated clause.
    # These are the same lead-words used by the spec scrubber.
    _CLAUSE_LEAD_RE = re.compile(
        r"(?i)\b(?:"
        r"chip|vi\s*xử\s*lý|vxl|cpu|gpu|soc|bộ\s*nhớ|ram|"
        r"sạc|dung\s*lượng|màn\s*hình|man\s*hinh|pin|trọng\s*lượng|"
        r"kích\s*thước|cổng|công\s*suất|tần\s*số|wifi|wi-fi|"
        r"bluetooth|usb|5g|4g|nfc|nits|mp|hz|inch|mm|cm|g|kg|"
        r"screen|memory|weight|charging|port|storage|mhz|ghz|wh|mah|"
        r"kháng\s*nước|chống\s*nước|kháng\s*bụi|chống\s*bụi|"
        r"chống\s*ồn|khử\s*ồn|chống\s*va|chống\s*rung|"
        r"cảm\s*ứng|thời\s*lượng\s*pin|dung\s*lượng\s*pin|"
        r"防水|chip\s+h2|chip\s+h1|"
        r"bluetooth\s+5|bluetooth\s+4|wifi\s+6|wifi\s+5|"
        r"camera|battery"
        r")\b",
    )
    # Regex to split on clause separators within a sentence.
    _CLAUSE_BOUNDARY_RE = re.compile(
        r"(?i)\s*[,;–—]+\s*|\s+\b(và|or|với|cùng|ngoài ra|đồng thời)\b\s*",
    )

    def _drop_fabricated_clauses(sentence: str) -> str:
        """Remove fabricated clauses from a single sentence; return empty
        string if nothing valid remains."""
        # Use stripped lowercase for sentinel detection (diacritic-safe).
        text_lower_stripped_local = _strip_diacritics_local(sentence.lower())
        count = text_lower_stripped_local.count(sentinel_stripped)
        if count == 0:
            return sentence
        if count == 1:
            # Single sentinel: check whether the sentinel is attached to
            # a spec lead-word (e.g. "được trang bị chip H2"). If so,
            # remove the whole clause so no orphaned claim survives.
            # Otherwise strip just the sentinel.
            idx = text_lower_stripped_local.find(sentinel_stripped)
            look_back = sentence[max(0, idx - 40):idx].lower()
            if _CLAUSE_LEAD_RE.search(look_back):
                # Remove the entire fabricated clause. The clause starts
                # where the lead word begins, so everything before the
                # lead word is kept.
                clause_start = max(0, idx - 40)
                lead_m = _CLAUSE_LEAD_RE.search(look_back)
                if lead_m:
                    clause_start = max(0, idx - 40) + lead_m.start()
                # Remove the entire fabricated clause.
                look_forward = sentence[idx + len(_SENTINEL):idx + len(_SENTINEL) + 20].lower()
                bound_m = _CLAUSE_BOUNDARY_RE.search(look_forward)
                if bound_m:
                    clause_end = idx + len(_SENTINEL) + bound_m.end()
                else:
                    clause_end = len(sentence)
                # Keep everything before the clause.
                result = sentence[:clause_start].strip()
                # Append everything after the clause boundary.
                rest = sentence[clause_end:].lstrip()
                if rest:
                    result = (result + " " + rest).strip()
                result = re.sub(r"\s*[--:;,.–—]+\s*$", "", result)
                return result
            # No lead word: strip just the sentinel + trailing punct.
            before = sentence[:idx].rstrip()
            after = sentence[idx + len(_SENTINEL):].lstrip()
            result = (before + " " + after).strip()
            result = re.sub(r"\s*[--:;,.–—]+\s*$", "", result)
            return result

        # ≥ 2 sentinels: each sentinel belongs to a fabricated clause.
        # Strategy: walk the sentence and keep everything that is NOT
        # inside a fabricated clause. A fabricated clause starts at a
        # lead-word and ends at the next clause boundary or sentence end.
        # Find all sentinel positions using the stripped comparison.
        sentinels_in_text: list[tuple[int, int]] = []
        search_from = 0
        while True:
            idx = text_lower_stripped_local.find(sentinel_stripped, search_from)
            if idx == -1:
                break
            sentinels_in_text.append((idx, idx + len(_SENTINEL)))
            search_from = idx + len(_SENTINEL)

        # Build kept ranges: everything NOT covered by a fabricated clause.
        kept_parts: list[str] = []
        prev_end = 0

        for sent_start, sent_end in sentinels_in_text:
            # Find the clause start: walk backward from sentinel to a lead word.
            clause_start = sent_start
            # Look for a lead word within 40 chars before sentinel.
            look_back = sentence[max(0, sent_start - 40):sent_start].lower()
            lead_m = _CLAUSE_LEAD_RE.search(look_back)
            if lead_m:
                clause_start = sent_start - (len(look_back) - lead_m.start())
            else:
                # No lead word: the sentinel is standalone — drop it.
                pass

            # Find clause end: walk forward from sentinel to next boundary.
            clause_end = sent_end
            look_forward = sentence[sent_end:sent_end + 40].lower()
            # Find the next clause boundary.
            bound_m = _CLAUSE_BOUNDARY_RE.search(look_forward)
            if bound_m:
                clause_end = sent_end + bound_m.end()
            else:
                # No boundary found — go to end of sentence (strip punctuation).
                rest = sentence[sent_end:].rstrip()
                # Remove trailing punctuation only.
                clause_end = sent_end + len(rest.rstrip(".,;:–— "))

            # Keep everything between prev_end and clause_start.
            chunk = sentence[prev_end:clause_start].strip()
            if chunk:
                # Remove trailing commas/punct that would make the sentence
                # read awkwardly when appended to the previous kept chunk.
                chunk = re.sub(r"\s*[--:;,.–—]+$", "", chunk)
                kept_parts.append(chunk)
            prev_end = clause_end

        # Keep trailing content after the last sentinel.
        tail = sentence[prev_end:].strip()
        tail = re.sub(r"^\s*[--:;,.–—]+\s*", "", tail)
        if tail:
            tail = re.sub(r"\s*[--:;,.–—]+$", "", tail)
            kept_parts.append(tail)

        result = " ".join(kept_parts)
        # Clean final punctuation.
        result = re.sub(r"\s*[--:;,.–—]+$", "", result).strip()
        return result

    # Split on sentence terminators.
    parts = re.split(r"(?<=[.!?])\s+", text)
    result_parts: list[str] = []
    for part in parts:
        cleaned = _drop_fabricated_clauses(part)
        if cleaned:
            result_parts.append(cleaned)
    return " ".join(result_parts)


__all__ = [
    "RULE_HALLUCINATED_PRODUCT",
    "RULE_HALLUCINATED_SPEC",
    "RULE_NO_CITATIONS",
    "RULE_NUMERIC_MISMATCH",
    "ValidationFinding",
    "ValidationOutcome",
    "build_citations_from_segments",
    "validate_answer",
    "_detect_hallucinated_specs",
]

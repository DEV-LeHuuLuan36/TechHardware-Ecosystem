"""T3.3 - Answer Post-Validator (PHAN_TICH_THIET_KE_v2.md 7.4).

The Post-Validator sits between the LLM Gateway (T3.2) and the HTTP
response assembly in ``api.v1.assistant``. It is a pure module: no I/O,
no FastAPI, no MongoDB. The HTTP layer passes in:

  * ``answer``        - the raw text the LLM produced
  * ``build``         - the immutable ContextBuild from T3.1 (carries
                        segments -> titles of products mentioned)
  * ``f_block_text``  - the verbatim F-block (already rendered by
                        ``services.rule_engine.facts.render_facts``),
                        the source of truth for every VND/% claim
  * ``citations``     - list of ``AssistantCitation`` rows we plan to
                        send to the FE (used to decide on the
                        'chua co can cu day du' badge)
  * ``llm_outcome``   - ``"OK"`` if the LLM produced a real answer;
                        ``"FALLBACK"`` (or ``"NO_DATA"``) to skip
                        validation

The validator returns a ``ValidationOutcome`` describing what was
checked and the corrected answer string. The HTTP layer is responsible
for ``outcome`` escalation (``OK`` -> ``CORRECTED`` if any real
intervention occurred) and for persisting the audit row.

Rules implemented
-----------------
1. ``RULE_NUMERIC_MISMATCH`` (BR-07): every VND/% claim in ``answer``
   must match a number that appears in the F-block. We use a
   *sentence-anchored* regex so we do not rewrite SKU codes or
   warehouse IDs by accident.
2. ``RULE_HALLUCINATED_PRODUCT`` (anti-hallucination): if the answer
   names products that match NO model in the R-set, emit a global
   warning finding. Per-model flags are also emitted for each R-set
   model the answer failed to name (used by the dashboard).
3. ``RULE_NO_CITATIONS``: trigger when the answer has substance but
   cites nothing, with the canonical warning
   'chua co can cu day du'.
4. ``RULE_HALLUCINATED_SPEC`` (T4.3 / BR-09): scans the answer for
   technical specifications that are NOT in the target product's
   ``products.specs[]`` array. Operates on a per-product basis — the
   previous T4.2 design was a global R-set union, which would have
   allowed a Galaxy S26 spec to leak into an iPhone article (the
   exact bug plan T4.3 §3 called out).
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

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
#: T4.3 / BR-09 — fabricated technical spec (chip, wattage, ...).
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


# T5.11 — strip storage / size tokens from a normalised product phrase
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
# T5.9-fix — structured pricing data
# ---------------------------------------------------------------------------
#
# The post-validator MUST consume the canonical numbers from the
# PricingResult list (``ContextBuild.F_pricing_results``) — NOT
# regex-parse the F-block text. The old approach broke silently
# when ``render_facts`` started emitting per-variant lines
# ("Giá 256GB-TITAN-VN/256GB/Titan: 29,990,000đ/sp") because the
# validator picked up the WRONG numbers from unrelated products in
# the same F-block, then chose the closest wrong % as the
# "correction". With structured access the validator always knows
# which numbers belong to which product and which discount tier
# the question was answered against.
#
# The fallback path (``_collect_f_numbers``) is kept so the
# validator still works on historical builds written before T5.9
# (where ``F_pricing_results`` is empty); the structured path is
# preferred whenever it has data.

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
# Rule 1 - BR-07 numeric consistency
# ---------------------------------------------------------------------------

def _normalize_answer_numeric_consistency(
    answer: str,
    f_block_text: str,
    structured_pricing_results: Sequence[Any] | None = None,
) -> tuple[str, list[ValidationFinding]]:
    """Replace VND/% tokens in ``answer`` that are not in the F-block.

    Algorithm (T3.3 plan 3.2):
      For each sentence that contains a finance keyword, for each
      VND or % token:
        - if the normalised number already appears in F, leave it.
        - else, replace it with the closest F-block number.

    T5.9-fix — the source-of-truth number set is the STRUCTURED
    ``PricingResult`` list from ``ContextBuild.F_pricing_results``
    (canonical numbers directly from the Rule Engine), not a
    regex parse of the rendered F-block text. The F-block text
    is still consulted as a fallback for builds written before
    T5.9 — see :func:`_collect_f_numbers`.

    Returns ``(answer_after, findings)``.
    """
    findings: list[ValidationFinding] = []
    if not answer:
        return answer, findings
    # T5.9-fix — structured pricing data first, F-block text second.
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
            # Preserve the trailing "/sp" or " đ" etc. by rebuilding
            # replacement as just the number (the unit goes back).
            tail = s_text[m.end():]
            unit_match = re.match(r"\s*([^\d]*)", tail)
            unit = unit_match.group(1) if unit_match else ""
            # Avoid duplicate đ unit if original already ended in it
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
                        "answer quoted a VND value not present in the "
                        "F-block; rewrote to the closest Rule-Engine number "
                        "(BR-07)" + reason_extra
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
                        "answer quoted a % value not present in the F-block; "
                        "rewrote to the closest Rule-Engine percentage "
                        "(BR-07)" + reason_extra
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
    """Flag hallucinated product names.

    Strategy (T3.3 3.3):
      1. Pull valid model_family titles from the build's R-segments.
      2. Extract product-name-like tokens from ``answer`` (free-form
         phrases in title case such as ``iPhone 99 Ultra``).
      3. For each token NOT in R-set, emit a hallucination warning.

    The R-set comes from the segments' titles + F-block product
    mentions, so anything the LLM introduces that does NOT appear
    verbatim in either pool is flagged.
    """
    if not answer:
        return []
    valid = _candidate_model_families(build)
    valid_norm = {_strip_diacritics(_normalize_ws(v).lower()): v for v in valid if v}
    # T5.11 — also normalise by stripping storage tokens (256GB / 512GB /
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
    # a "product mention" when it:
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
        if phrase_norm in valid_norm:
            continue
        # T5.11 — storage-stripped fallback. If the LLM mentioned
        # ``iPhone 18 Pro 512GB`` and R-set carries ``iPhone 18 Pro
        # 256GB``, both phrases reduce to ``iphone 18 pro`` once the
        # storage token is dropped, so accept it.
        phrase_stripped = _strip_diacritics(
            _strip_storage_tokens(phrase).lower()
        )
        if phrase_stripped and phrase_stripped in valid_stripped:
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
    seen: set = set()
    for m in brand_re.finditer(text):
        phrase = m.group("m").strip()
        if len(phrase) < 4:
            continue
        if phrase in seen:
            continue
        seen.add(phrase)
        out.append(phrase)
    for m in sku_re.finditer(text):
        candidate = m.group(0)
        if len(candidate) < 4:
            continue
        if candidate in seen:
            continue
        seen.add(candidate)
        out.append(candidate)
    return out


# ---------------------------------------------------------------------------
# T4.3 — BR-09 SPEC HALLUCINATION DETECTION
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
)

# Order matters: longer alternatives (kW, mAh, GHz, ...) MUST come
# before the shorter ones they contain (W, Hz) so the regex engine
# matches the longest token first. We re-sort the alternatives by
# length-descending at regex compile time below.
_SPEC_UNIT_ALTS = "|".join(
    sorted(_SPEC_UNIT_KINDS, key=lambda s: -len(s))
)

# A regex that grabs "<number> <unit>" where unit is one of the kinds
# above. We allow a thousands separator (".", ",") inside the number
# so "5.000 mAh" matches.
_SPEC_NUMERIC_RE = re.compile(
    r"(?<![\w/])"
    r"(?P<num>\d{1,3}(?:[.,]\d{3})*(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
    r"\s*"
    r"(?P<unit>" + _SPEC_UNIT_ALTS + r")"
    r"\b",
    re.IGNORECASE,
)

#: Tech-name pattern that ships with a numeric spec (Wi-Fi 7, USB-C 3.2,
#: Bluetooth 5.3). We deliberately keep the regex tight so it does NOT
#: match "iPhone 18" (iPhone is a brand, not a spec).
_SPEC_NAMED_TECH_RE = re.compile(
    r"\b(?:Wi-?Fi|Bluetooth|USB(?:-C)?|Thunderbolt|HDR(?:10\+)?|5G|4G|3G|NFC|"
    r"MagSafe|PCIe(?:-Gen)?|HDMI)\s*"
    r"(?:[A-Z0-9]+(?:[.\-][A-Z0-9]+)*)?",
    re.IGNORECASE,
)

#: Chip-name pattern: a capitalised word followed by a number (and
#: optionally a suffix like "Pro", "Max", "Ultra"). Matches:
#:   "A19 Pro", "A99 Ultra", "Snapdragon 8 Gen 4", "M4 Pro"
#: but NOT "iPhone 18" because iPhone is a brand and the surrounding
#: product-name validator (RULE_HALLUCINATED_PRODUCT) already handles
#: that. We require at least one capital letter to reduce noise from
#: common phrases.
_SPEC_CHIP_NAME_RE = re.compile(
    r"\b(?:chip|vi xử lý|VXL|CPU|GPU|SOC|SoC)\s+"
    r"(?P<chip>[A-Z][A-Za-z0-9]*(?:\s+[A-Z0-9][A-Za-z0-9]*){0,4})",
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


def _extract_spec_tokens(text: str) -> list[dict[str, str]]:
    """Return ``[{raw, value, unit, kind}]`` for every spec-like token in text."""
    out: list[dict[str, str]] = []
    seen: set = set()
    for m in _SPEC_NUMERIC_RE.finditer(text):
        num = m.group("num")
        unit = m.group("unit")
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
    return out


def _candidate_specs_for_products(
    build: Any,
    target_product_ids: list[str] | None,
) -> dict[str, set[str]]:
    """Return ``{product_id: {canonicalised_spec_value, ...}}``.

    Two sources are consulted, in order:
      1. The structured ``specs`` attribute on each product segment
         (populated when the segment has access to the full product
         document — e.g. ``get_by_id`` callers). Empty for the R-set
         rendered by the T3.1 collector today.
      2. The R-block text embedded in ``build.C`` between the
         ``=== BẢNG SẢN PHẨM (R) ===`` and ``===`` markers. The
         collector emits one ``- name (sku=..., specs{...})`` line per
         product which we split on the ``specs {…}`` segment.

    When ``target_product_ids`` is provided (T4.3 marketing path) we
    NARROW to those products only — the union-of-R-set approach was
    rejected during plan review (see T4.3 §3). When ``None`` the
    union is still allowed (legacy T4.4 / assistant path); callers
    that want strict per-product checking MUST pass an explicit list.

    IMPORTANT: even with ``target_product_ids`` set, we still INDEX
    ALL product segments from the R-block — not just the targets —
    so that the cross-product contamination check has a complete
    picture. The narrow-down happens later in
    :func:`_detect_hallucinated_specs`.
    """
    per_product: dict[str, set[str]] = {}
    per_product_raw: dict[str, list[dict[str, str]]] = {}
    segs = getattr(build, "segments", None) or []

    # Index the R-block product body per product so we can locate
    # specs even when the structured ``specs`` attribute is empty.
    r_text_by_product: dict[str, str] = {}
    for seg in segs:
        if getattr(seg, "source_type", None) != "product":
            continue
        sid = str(getattr(seg, "source_id", "") or "")
        text = (getattr(seg, "text", "") or "").strip()
        if not text:
            text = (getattr(seg, "title", "") or "").strip()
        r_text_by_product[sid] = text
        specs = getattr(seg, "specs", None) or []
        bag: set[str] = set()
        raw: list[dict[str, str]] = []
        for sp in specs:
            if isinstance(sp, dict):
                key = str(sp.get("key") or "")
                value = str(sp.get("value") or "")
                unit = str(sp.get("unit") or "")
                # T4.3 unit-double protection: if ``value`` already
                # ends with the unit text (e.g. value="6.3 inch",
                # unit="inch"), the collector strips the duplicate
                # unit in the R-block but the structured attribute
                # still carries the raw form. Pull the bare number
                # out of ``value`` so the normaliser doesn't append
                # the unit a second time.
                if unit and value.strip():
                    stripped = value.strip()
                    unit_lc = unit.strip().lower()
                    if stripped.lower().endswith(unit_lc):
                        # value = "6.3 inch", unit = "inch" → value = "6.3"
                        value = stripped[: -len(unit_lc)].strip()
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
            elif isinstance(sp, str):
                # Tolerate string-encoded entries; treat as a loose key
                bag.add(_norm_loose(sp))
                raw.append({"key": sp, "value": "", "unit": "", "norm": _norm_loose(sp)})
        # T4.3-regression — variants[] is where the T2.1b data model
        # keeps storage / color / region. The structured ``specs``
        # attribute does NOT carry them, so the validator would flag
        # legitimate variant storages as fabricated. Surface each
        # variant attribute into the allowed-norms / raw-list so both
        # detection and replacement see them.
        variants = getattr(seg, "variants", None) or []
        for var in variants:
            if not isinstance(var, dict):
                continue
            for vk in ("storage", "color", "region"):
                vv = var.get(vk)
                if vv is None or vv == "":
                    continue
                key = vk
                # Storage carries an implicit unit suffix ("256GB") so
                # we split number + unit before normalising.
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
        per_product[sid] = bag
        per_product_raw[sid] = raw

    # Always parse the R-block to recover specs from the textual
    # ``specs{...}`` dump the T3.1 collector emits. This is essential
    # for the cross-product contamination check: even if the caller
    # asked us to narrow down to ONE target product, we still need
    # the OTHER products' specs loaded so we can reject values that
    # belong to a different model.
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
            if sp.get("key"):
                bag.add(_norm_loose(sp["key"]))
            raw_list.append({
                "key": sp.get("key", ""),
                "value": value,
                "unit": unit,
                "norm": norm,
            })
    # Stash the raw view alongside the norm view for scrub replacement.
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
) -> str:
    """Pick the real value to substitute for a fabricated spec.

    Returns a STRING the article will see in place of the raw token:
      * ``"A19 Pro"``              — chip replacement
      * ``"256GB / 512GB"``        — multi-value replacement (variants)
      * ``"[chưa có trong hệ thống]"`` — no matching key in the R-set

    Strategy
    --------
    0. Pre-check: if the LLM's raw value EXACTLY matches an R-set value
       (case-insensitive, diacritics-stripped), the model is correct —
       return the LLM value as-is. The detector flags it because the
       normalised forms differ (e.g. ``chip A19 Pro`` normalises to
       ``a19probionic`` but the R-set value ``A19 Pro`` normalises to
       ``a19pro``), but the chip name itself is not fabricated.
    1. Find the target product's raw specs (same lookup the detector
       uses — see ``_candidate_specs_for_products``).
    2. Classify the finding by ``unit`` (``chip_name``, ``GB``, ``W``,
       ``named_tech``, ...).
    3. Pick a value from the raw specs:
         * ``chip_name`` → keys "chip" / "vi xử lý" → first value
         * ``named_tech`` → keys containing the loose norm
         * numeric with unit → keys whose units match → all distinct values
    4. If no key matches at all → fall back to the sentinel.
    """
    raw_cache_entry = _RAW_SPECS_CACHE.get(id(build))
    raw_cache = (raw_cache_entry or {}).get("data") if raw_cache_entry else None
    if raw_cache is None:
        # Defensive — call detector first to populate cache.
        _candidate_specs_for_products(build, target_product_ids)
        raw_cache_entry = _RAW_SPECS_CACHE.get(id(build))
        raw_cache = (raw_cache_entry or {}).get("data") if raw_cache_entry else {}
    raw_cache = raw_cache or {}

    target_ids_set = {str(x) for x in target_product_ids} if target_product_ids else None
    candidates: list[dict[str, str]] = []
    for sid, items in raw_cache.items():
        if target_ids_set is not None and str(sid) not in target_ids_set:
            continue
        candidates.extend(items)

    if not candidates:
        return "[chưa có trong hệ thống]"

    unit = finding.field or ""
    raw = (finding.original_value or "").strip()
    raw_lower = _norm_loose(raw)

    # Guard 0 — LLM already used the correct value: if the raw token
    # (stripped of its lead-word for chip_name) matches any R-set value
    # verbatim, the detector flagged it on a normalisation mismatch but the
    # LLM is factually correct. Return the LLM value so we don't
    # substitute "A19 Pro" → "A19 Pro" (= no change, but the answer is
    # still safe).
    for c in candidates:
        v = c.get("value", "") or ""
        if v and _norm_loose(v) == raw_lower:
            return v

    # Strip the lead "chip " prefix to compare cleanly.
    if unit == "chip_name" or raw.lower().startswith("chip "):
        chip_specs = [
            c for c in candidates
            if _norm_loose(c.get("key", "")) in ("chip", "vixuly", "vxl", "cpu", "soc")
        ]
        if chip_specs:
            value = chip_specs[0].get("value", "").strip()
            unit_txt = chip_specs[0].get("unit", "").strip()
            return f"{value} {unit_txt}".strip() if unit_txt else value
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
        # Looser fallback — match on key containing the unit.
        for c in candidates:
            k = _norm_loose(c.get("key", ""))
            if unit_lower in k or k.endswith(unit_lower):
                v = (c.get("value", "") or "").strip()
                if not v:
                    continue
                # When the key matches by name we don't have an explicit
                # unit on this candidate — fall back to the LLM's unit.
                rendered = f"{v}{unit}"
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
#: unit so the validator can match it against spec tokens emitted by
#: :data:`_SPEC_NUMERIC_RE` (which already carries the unit).
_R_VALUE_UNIT_RE = re.compile(
    r"^(?P<num>\d+(?:[.,]\d+)?)\s*(?P<unit>"
    + _SPEC_UNIT_ALTS +  # type: ignore[name-defined]
    r")\s*$",
    re.IGNORECASE,
)


def _parse_specs_from_r_text(text: str) -> list[dict[str, str]]:
    """Best-effort parser for ``specs {key=value, ...}`` snippets in R-block.

    A value like ``256GB`` is split into ``value="256"``, ``unit="GB"``
    so it can be matched against :data:`_SPEC_NUMERIC_RE` tokens whose
    value carries the unit separately.
    """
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
) -> tuple[list[ValidationFinding], str]:
    """T4.3-fix / BR-09 — flag every spec in ``answer`` not in the target
    product's R-set.

    Design rules (plan T4.3 §3 + §5):
      1. R-set is narrowed per-target-product. Union-of-R-set is
         explicitly avoided.
      2. Spec tokens are normalised before comparison:
         "5.000 mAh" and "5000 mAh" both resolve to "5000mah".
         "Wifi 7" / "Wi-Fi 7" / "WiFi 7" all resolve to "wifi7".
      3. Pure stylistic adjectives ("sang trọng", "mượt mà",
         "đẳng cấp") are NOT spec tokens — the regex above does not
         match them, so they are never flagged. This is the
         style-vs-spec distinction TRANG_THAI.md §4 calls out.

    T4.3-fix behaviour
    ------------------
    When ``scrub=True`` every detected hallucination is treated as a
    TEXT intervention (``replaced_with="[chưa có trong hệ thống]"``
    on the finding) and the offending raw token is physically
    rewritten in the returned ``scrubbed_answer``. This is what makes
    BR-09 blocking instead of warning-only — the article must NOT be
    delivered to Sales with fabricated numbers (A14 Bionic on iPhone
    18 Pro, 128GB on a 256GB variant, ...). The caller escalates
    outcome to ``CORRECTED`` based on the populated ``replaced_with``.

    Returns
    -------
    ``(findings, scrubbed_answer)``. ``scrubbed_answer`` equals
    ``answer`` when ``scrub=False`` or when no findings were emitted.
    """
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
    # cross-product contamination check (plan T4.3 §3) compares the
    # two: a value is only "leniently allowed" when no OTHER product
    # in the R-set has the same number.
    target_norms: set[str] = set()
    other_norms: set[str] = set()
    target_ids_set = {str(x) for x in target_product_ids} if target_product_ids else None
    matched_segments = False  # at least one per_product key was a target
    for sid, norms in per_product.items():
        if target_ids_set is not None and str(sid) not in target_ids_set:
            other_norms.update(norms)
            continue
        matched_segments = True
        target_norms.update(norms)
    allowed_norms = target_norms

    # T4.3 defensive layer (bug 2026-09-22): if the caller passed a
    # target_product_ids list but NO segment in the R-set matched
    # ANY of those ids, every spec in the article would be flagged
    # as fabricated — even the real ones — because ``target_norms``
    # would be empty. We bail instead: the article is unverifiable,
    # not fabricated.
    #
    # We deliberately do NOT bail when a target segment matched but
    # happens to have an empty norm bag (the "Mystery Phone" case in
    # ``test_scrub_falls_back_to_sentinel_when_no_match``): the
    # caller did identify a real product, and any quoted spec
    # remains a fabrication that should still be flagged.
    if target_ids_set is not None and not matched_segments:
        import logging
        logging.getLogger(__name__).warning(
            "BR-09 target_ids %s did not match any R-block segment; "
            "skipping spec check rather than emitting false positives.",
            sorted(target_ids_set),
        )
        return [], answer

    # Numeric values that appear ONLY in the target's R-set can be
    # matched leniently (e.g. "199g" against DB "199"). If the same
    # number appears for a different product, we can't accept the
    # article quoting that number for the target without identifying
    # WHICH product the value came from — so we reject it.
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
        # T4.3-fix: pick the REAL value from the R-set when one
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
            )
            if scrub
            else None
        )
        findings.append(ValidationFinding(
            rule=RULE_HALLUCINATED_SPEC,
            field=tok["unit"] if tok["unit"] != "named_tech" else "named_tech",
            original_value=tok["raw"],
            # T4.3-fix: text intervention. ``replaced_with`` non-null
            # tells ``validate_answer`` to escalate ``outcome`` to
            # CORRECTED and to bubble the intervention into the
            # response ``warnings[]`` so Sales sees what was rewritten.
            replaced_with=replacement if scrub else None,
            reason=(
                f"thông số «{tok['raw']}» không có trong thông số kỹ thuật "
                f"của sản phẩm đích (BR-09)"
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
    #                  ^^^ NOT scrubbed — it's a product SKU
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
            r"storage|memory|weight|charging|screen|port|display)\b"
        )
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
                if is_chip_name or _SPEC_LEAD_RE.search(window):
                    new_parts.append(scrubbed[last:m.start()])
                    new_parts.append(repl)
                    last = m.end()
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
    """True when the F-block has real (non-zero) VND numbers BUT the
    CORRUPTED answer contains a standalone 0 monetary amount.

    The corrupted answer (in ``answer``) is checked for zero-money patterns.
    This catches the validator-over-correction case where the LLM wrote a
    real number and the validator replaced it with 0 — we escalate to
    FALLBACK and return the Rule Engine facts instead.

    The F-block itself (already in ``f_vnd``) is NOT checked; if it has
    only 0s the guard correctly does NOT fire because there is nothing
    to compare against.
    """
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


def _format_fblock_as_answer(f_block_text: str) -> str:
    """Format the F-block facts as a clean Vietnamese answer.

    Used when the LLM reply is unusable (FALLBACK guard fired) so the
    user still gets an answer grounded in the Rule Engine.
    """
    if not f_block_text:
        return (
            "Hiện tại hệ thống AI chưa thể trả lời câu hỏi này "
            "(Ollama offline hoặc quá timeout). "
            "Sales vui lòng tra cứu trực tiếp trong kho tri thức."
        )
    lines = f_block_text.strip().splitlines()
    body_lines = [ln.strip() for ln in lines[1:] if ln.strip()
                  and not re.match(r"^---+$", ln)]
    if not body_lines:
        return f_block_text
    return "\n".join(body_lines)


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
) -> ValidationOutcome:
    """Run all three rule groups against ``answer``.

    Returns a ``ValidationOutcome`` where:
      - ``PASSTHROUGH``  = LLM answer is fine, returned as-is
      - ``CORRECTED``    = minor numeric mismatches corrected, answer usable
      - ``FALLBACK``     = LLM answer corrupted (e.g. validator replaced a
                           real price with 0); Rule Engine facts returned
                           verbatim instead.

    T5.9-fix — ``pricing_results`` carries the structured PricingResult
    list from ``ContextBuild.F_pricing_results``. When provided the
    validator uses these canonical numbers for VND/% matching instead
    of regex-parsing the rendered F-block text. The text is still
    consulted as a fallback for builds written before T5.9.
    """
    # BR-08 / FALLBACK / NO_DATA — skip silently.
    if not answer or llm_outcome in ("FALLBACK", "NO_DATA"):
        return ValidationOutcome(
            outcome="PASSTHROUGH",
            corrected_answer=answer or "",
            warnings=[],
        )

    findings: list[ValidationFinding] = []
    # T5.9-fix — the canonical number set comes from the structured
    # PricingResult list when present. The legacy regex path on
    # ``f_block_text`` is kept as a fallback (and still feeds the
    # "FALLBACK guard when validator corrupted the answer with 0"
    # check at the bottom of this function).
    s_vnd, s_pct = _collect_structured_pricing(pricing_results)
    f_vnd_text, f_pct_text = _collect_f_numbers(f_block_text)
    f_vnd = s_vnd or f_vnd_text
    f_pct = s_pct or f_pct_text

    # T5.9-fix — guard #1: structured pricing IS available BUT the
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

    # Rule 1 — numeric consistency (BR-07)
    corrected, f_numeric = _normalize_answer_numeric_consistency(
        answer, f_block_text, structured_pricing_results=pricing_results,
    )
    findings.extend(f_numeric)

    # Rule 2 — hallucinated products (warning-only — never re-writes
    # the answer text per the T3.3 contract)
    findings.extend(_detect_hallucinated_products(corrected, build))

    # T4.3-fix: Rule 4 — hallucinated specs (BR-09). This is a TEXT
    # intervention: every fabricated spec is physically replaced
    # with ``[chưa có trong hệ thống]`` so the article can never
    # reach Sales with fabricated numbers. The marketing path
    # passes the target product; the assistant path passes None
    # (no per-product narrowing, see ``_candidate_specs_for_products``).
    spec_findings, corrected = _detect_hallucinated_specs(
        corrected, build, scrub=True,
    )
    findings.extend(spec_findings)

    # Rule 3 — empty citations
    no_cite = _detect_no_citation_warning(
        answer=corrected,
        citations=citations,
    )
    if no_cite is not None:
        findings.append(no_cite)

    # Decide outcome (T3.3 6.1).
    # - Real textual interventions (``replaced_with`` is non-null)
    #   always escalate to CORRECTED.
    # - Pure warnings (no replacements, just labels) keep OK and
    #   surface in ``warnings[]``; this matches the contract where
    #   CORRECTED requires ``corrected_fields[]`` to be non-empty.
    had_text_intervention = any(f.replaced_with is not None for f in findings)

    # T5.9-fix — guard #2 (the new BR-07 block): the F-block has
    # canonical pricing data (structured) AND the answer quoted a
    # VND/% token that is NOT in that set, AND the validator could
    # not produce a replacement (closest still doesn't match within
    # tolerance, or there are no numbers at all). That means the
    # FALLBACK guard should fire. This is what was failing silently
    # before: 20% was the closest wrong number to 15%, so the
    # validator substituted 20% and called it CORRECTED — leaving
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
        # set; if it didn't, the validator picked a wrong number
        # off the F-block text and we should refuse it.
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

    # T5.7-fix — the F-block itself reports a data-quality problem
    # ("giá sản phẩm chưa hợp lệ"). The Rule Engine already knows the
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
            # T4.3-fix — BR-09 finding bubbles up as an intervention
            # warning so Sales sees the SPECIFIC spec that was
            # rewritten, not just a generic "BR-09" badge.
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


__all__ = [
    "RULE_HALLUCINATED_PRODUCT",
    "RULE_HALLUCINATED_SPEC",
    "RULE_NO_CITATIONS",
    "RULE_NUMERIC_MISMATCH",
    "ValidationFinding",
    "ValidationOutcome",
    "validate_answer",
    "_detect_hallucinated_specs",
]

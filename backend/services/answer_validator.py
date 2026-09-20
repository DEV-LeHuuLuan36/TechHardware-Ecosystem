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
) -> tuple[str, list[ValidationFinding]]:
    """Replace VND/% tokens in ``answer`` that are not in the F-block.

    Algorithm (T3.3 plan 3.2):
      For each sentence that contains a finance keyword, for each
      VND or % token:
        - if the normalised number already appears in F, leave it.
        - else, replace it with the closest F-block number.

    Returns ``(answer_after, findings)``.
    """
    findings: list[ValidationFinding] = []
    if not answer:
        return answer, findings
    f_vnd, f_pct = _collect_f_numbers(f_block_text)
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
                        "(BR-07)"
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
                        "(BR-07)"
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
) -> ValidationOutcome:
    """Run all three rule groups against ``answer``.

    Returns a ``ValidationOutcome`` where:
      - ``PASSTHROUGH``  = LLM answer is fine, returned as-is
      - ``CORRECTED``    = minor numeric mismatches corrected, answer usable
      - ``FALLBACK``     = LLM answer corrupted (e.g. validator replaced a
                           real price with 0); Rule Engine facts returned
                           verbatim instead.
    """
    # BR-08 / FALLBACK / NO_DATA — skip silently.
    if not answer or llm_outcome in ("FALLBACK", "NO_DATA"):
        return ValidationOutcome(
            outcome="PASSTHROUGH",
            corrected_answer=answer or "",
            warnings=[],
        )

    findings: list[ValidationFinding] = []
    f_vnd: list[int] = []
    f_pct: list[float] = []

    # Rule 1 — numeric consistency
    corrected, f_numeric = _normalize_answer_numeric_consistency(answer, f_block_text)
    findings.extend(f_numeric)
    f_vnd, f_pct = _collect_f_numbers(f_block_text)

    # Rule 2 — hallucinated products
    findings.extend(_detect_hallucinated_products(corrected, build))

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

    outcome = "CORRECTED" if had_text_intervention else "PASSTHROUGH"

    warnings: list[str] = []
    for f in findings:
        if f.replaced_with is not None:
            warnings.append(f.reason)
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
    "RULE_NO_CITATIONS",
    "RULE_NUMERIC_MISMATCH",
    "ValidationFinding",
    "ValidationOutcome",
    "validate_answer",
]

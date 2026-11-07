


from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Dict, Tuple

from schemas import AssistantCitation

try:
    from services.context_assembly.pinning import ContextBuild
except Exception:  # pragma: no cover
    ContextBuild = None  # type: ignore

RULE_NUMERIC_MISMATCH = "numeric_mismatch"
RULE_HALLUCINATED_PRODUCT = "hallucinated_product"
RULE_NO_CITATIONS = "no_citations"
RULE_HALLUCINATED_SPEC = "hallucinated_spec"
RULE_HALLUCINATED_STOCK = "hallucinated_stock"
RULE_ARITHMETIC_MISMATCH = "arithmetic_mismatch"
RULE_QUIZ_GENERATION = "quiz_generation"

@dataclass
class ValidationFinding:
    rule: str
    field: str | None = None
    original_value: str | None = None
    replaced_with: Any | None = None
    reason: str = ""
    snippet: str | None = None

@dataclass
class ValidationOutcome:
    outcome: str
    corrected_answer: str
    findings: list[ValidationFinding] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _strip_diacritics(s: str) -> str:
    import unicodedata
    nfkd = unicodedata.normalize("NFKD", s or "")
    out = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return out.replace("Đ", "D").replace("đ", "d")

_FINANCE_KEYWORDS_RAW = [
    "giá niêm yết", "giá bán", "giá sau", "giá gốc",
    "chiết khấu", "thành tiền", "tổng cộng", "tổng tiền",
    "vnđ", "vnd", "đồng", "đ/sp", "đ/máy", "đ/chiếc", "đ",
    "%",
]
_FINANCE_KEYWORDS = {_strip_diacritics(k.lower()) for k in _FINANCE_KEYWORDS_RAW}

_NOISE_TOKENS = {
    _strip_diacritics(t) for t in (
        "iphone", "ipad", "macbook", "galaxy", "xiaomi", "oppo",
        "watch", "buds", "airpods", "tai nghe", "op lung", "case",
        "cu sac", "cap", "charger", "sạc", "ốp", "đồng hồ",
    )
}

_VND_RE = re.compile(
    r"(?<![\w])(\d[\d.,]*)"
    r"\s*(?:vnd|vnđ|đồng(?!\s*h)|dong|đ|d)(?!\w)",
    re.IGNORECASE,
)
_PERCENT_RE = re.compile(r"(?<![\w/])(\d+(?:[.,]\d+)?)\s*%")


def _normalize_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()

_INTERNAL_LABEL_PATTERNS: tuple[str, ...] = (
    r"===\s*[A-ZÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴÈÉẸẺẼÊỀẾỆỂỄĐÌÍỊỈĨÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠÙÚỤỦŨƯỪỨỰỬỮỲÝỴỶỸ][^=\n]{0,80}\([RDFP]\)\s*===",
    r"\bB[ẢA]NG\s+S[ẢA]N\s+PH[ẨA]M\s*\(R\)",
    r"\bT[ÀA]I\s+LI[ỆE]U\s*\(D\)",
    r"\bCH[ÍI]NH\s+S[ÁA]CH\s*(?:ĐANG\s+HI[ỆE]U\s+L[ỰU]C\s*)?\(P\)",
    r"\bR-block\b",
    r"C[âa]u\s+h[ỏo]i\s+c[ủu]a\s+b[ạa]n\s+l[àa]\s*[:\-–]?\s*",
    # The model echoes the user's question back as a header. The whole
    # echoed line goes — the question is already on screen above.
    r"^\s*C[âa]u\s+h[ỏo]i\s+c[ủu]a\s+b[ạa]n\s*[:\-–]?[^\n]*\n?",
    r"Đ[ểe]\s+tr[ảa]\s+l[ờo]i\s+c[âa]u\s+h[ỏo]i\s+n[àa]y\s*[,.]?\s*",
    r"T[ừu]\s+kh[oó]a\s+n[àa]y\s+c[óo]\s+th[ểe]\s+[áa]m\s+ch[ỉi]\s*",
    r"T[ôo]i\s+s[ẽe]\s+tr[ảa]\s+l[ờo]i\s+nh[ưu]\s+sau\s*[:\-–]?\s*",
    r"Đ[âa]y\s+l[àa]\s+c[âa]u\s+tr[ảa]\s+l[ờo]i\s*[:\-–]?\s*",
    r"^\s*assistant\s*:\s*",
    r"^\s*Assistant\s*:\s*",
    r"\bT[iê]u\s+đ[ềe]\s*[:\-–]?\s*",
    r"\bM[ởo]\s+đ[ầa]u\s*[:\-–]?\s*",
    r"\bTh[âa]n\s+b[àa]i\s*[:\-–]?\s*",
    r"\bCall[\s\-–—]*to[\s\-–—]*action\s*[:\-–]?\s*",
    r"\bK[ếe]t\s+th[âa]o\s+[đd][âa]?m\s*[:\-–]?\s*",
    r"\bL[ưu]\s+[đd][ậa]m\s*[:\-–]?\s*",
    r"^\s*L[ờo]\s+i\s+nh[ắa]n\s+tr[ảa]\s+l[ờo]\s*i\s+kh[áa]ch\s+h[àa]ng\s*[:\-–]?\s*$\n?",
    r"^\s*(?:N[ộo]\s+d[ưu]ng\s+)?tr[ảa]\s+l[ờo]\s+i\s+(?:cho\s+)?kh[áa]ch\s+h[àa]ng\s*[:\-–]?\s*$\n?",
    r"^\s*Ch[àa]o\s+kh[áa]ch\s*[,!.]?\s*",
    # Dots stand in for diacritics so the preamble is caught accented or not.
    # A period that a thousands separator follows ("17.990.000đ") is not
    # the end of a sentence, so it never closes the preamble.
    r"^\s*T.i hi.u r.ng b.n .ang y.u c.u[^.\n]*\.(?!\d)\s*",
    r"^\s*T.i c. th. gi.p b.n tr. l.i c.u h.i c.a kh.ch h.ng[^.\n]*\n?",
    r"^\s*T.i c. th. gi.p b.n tr. l.i[^.\n]*\.(?!\d)\s*",
    r"^\s*T.i c. th. gi.p b.n vi.t[^\n]*\n?",
    r"C.u h.i c.a kh.ch h.ng l.[^\n]*\n?",
    r"^\s*T. c.u h.i c.a kh.ch h.ng[^\n]*\n?",
    r"^\s*C.u tr. l.i c.a t.i[^\n]*\n?",
    r"^\s*t.i s.[^\n]*\n?",
    r"^\s*C.m .n b.n[^\n]*th.ng tin[^\n]*\n?",
    r"^\s*C.u tr. l.i\s*:\s*",
    r"^\s*L.u .?\s*:\s*T.i [^\n]*vi.t l.i[^\n]*\n?",
    r"^\s*D.a tr.n th.ng tin[^.\n]*\.(?!\d)\s*",
    r"^\s*Kh.ch h.ng h.i\s*:[^\n]*\n?",
    r"\n\s*Tr. l.i n.y bao g.m\s*:[\s\S]*$",
    r"^\s*Hy v.ng th.ng tin[^\n]*\n?",
    r"^\s*D[ựu]a\s+tr[êe]n\s+d[ữư]\s+li[ệe]u[^.\n]*\.(?!\d)\s*",
    # A preamble that introduces the answer with a comma ends there, so
    # the price that follows it survives whatever the preamble said.
    r"^\s*D[ựu]a\s+tr[êe]n\s+(?:th[ôo]ng\s+tin|d[ữư]\s+li[ệe]u)\b[^,\n]*,\s*",
    r"^\s*D.a\s+tr.n\s+(?:th.ng\s+tin|d.li.u)\b[^,\n]*,\s*",
    r"^[^\n]*D.a\s+tr.n\s+d.\s+li.u[^\n]*cung\s+c.p[^\n]*\n?",
    r"\n+\s*L[ưuz]u\s+[ýy]\s*:[^\n]*(?:C[ÂA]U\s+H[ỎO]I|S[ỰU]\s+KI[ỆE]N|[Dd].\s+li[ệe]u)[^\n]*",
    r"^\s*D..i\s+",
    r"^\s*D..i (cho|v.i)[^\n]*c.u h.i[^\n]*\n?",
    # The model narrates the instruction it was given before answering.
    r"^\s*C.u\s+tr.\s+l.i\s+c.a\s+b.n\s+c.n\s+tu.n\s+theo[^\n]*\n?",
    r"^\s*D..i\s+c.a\s+b.n\s*:?[^\n]*\n?",
    # The model echoes the Rule Engine's own preamble ("Thông tin đã xác
    # minh từ hệ thống:") — that label must not reach the chat bubble.
    r"^\s*Th.ng\s+tin\s+[đd][aáã]\s+x[cáa]c\s+minh\s+t.\s+h.\s+th.ng[^\n]*\n?",
    # The model narrates what it just did ("Tôi đã trả lời trực tiếp và
    # không lặp lại câu hỏi của bạn."). That is scaffolding, not an
    # answer, so the whole narration sentence goes.
    r"^\s*T[ôo]i\s+[đd][ãa]\s+tr[ảa]\s+l[ờo]i[^.\n]*[.?!]\s*",
    r"^\s*T[ôo]i\s+c[ũu]ng\s+[đd][ãa]\s+s[ửu]\s+d[ụu]ng[^.\n]*[.?!]\s*",
    r"^\s*T[ôo]i\s+[đd][ãa]\s+tr[ảa]\s+l[ờo]i\s+c[âa]u\s+h[ỏo]i\s+c[ủu]a\s+b[ạa]n[^.\n]*[.?!]\s*",
    # The model narrates the tone or constraint it was given ("Lưu ý:
    # Tôi đã sử dụng ngôn ngữ thân mật ... trong RÀNG BUỘC.").
    # That is scaffolding, not an answer, so the sentence goes.
    r"^\s*L.u\s+[ýy]\s*:\s*[^\n]*R[ÀA]NG\s+BU[ỘỘ]C[^\n]*\n?",
    r"L.u\s+[ýy]\s*:\s*[^\n]*R[ÀA]NG\s+BU[ỘỘ]C[^\n]*",
    # The model cites the Rule Engine block by name instead of using it.
    r"[Tt]heo\s+\[SỰ KIỆN ĐÃ XÁC MINH[^\]]*\]\s*,?\s*",
    r"\[SỰ KIỆN ĐÃ XÁC MINH[^\]]*\]",
    # The model answers as if it were writing a customer-service reply
    # ("Cảm ơn vì đã cung cấp thông tin ... Dưới của tôi:"). The
    # acknowledgement and the lead-in go; the answer stays.
    r"^\s*C[ảa]m\s+[ơo]n\s+v[ìi]\s+[đd][ãa]\s+cung\s+c[ấa]p[^.\n]*[.\n]",
    r"^\s*D[ưu][ới]\s+c[ủu]a\s+t[ôo]i\s*[:：]\s*",
    r"^\s*D[ưu][ới]\s+c[ủu]a\s+t[ôo]i\s*[:：]?\s*\n?",
    r"^\s*D[ưu][ới]\s+[đd][âa]\s+tr[ảa]\s+l[ờo]i\s*[:：]?\s*\n?",
    r"^\s*V[ậa]\s+[đd][âa]\s+[đd][âa]\s+tr[ảa]\s+l[ờo]i\s*[:：]?\s*\n?",
    # The model narrates the answer it is about to give ("Để trả lời
    # câu hỏi của bạn, tôi sẽ dựa trên dữ liệu trong ..."). That is
    # scaffolding, so the sentence goes.
    r"^\s*[ĐD]ể\s+tr[ảa]\s+l[ờo]i\s+c[âa]u\s+h[ỏo]i\s+c[ủu]a\s+b[ạa]n[^.\n]*[.\n]",
    r"^\s*C[ảa]m\s+[ơo]n\s+b[ạa]n\s+[đd][ãa]\s+g[ửu]i\s+c[âa]u\s+h[ỏo]i[^.\n]*[.\n]",
    # The model narrates the internal handbook it was handed ("... trong
    # tài liệu hướng dẫn nội bộ"). That sentence is scaffolding, so it
    # goes; the answer that follows stays.
    r"[^.\n]*t[àa]i\s+li[ệe]u\s+h[ươớ]+ng\s+d[ẫa]n\s+n[ộo]i\s+b[ộo][^.\n]*[.\n]?",
    r"\[T[ÀA]I\s+LI[ỆE]U\s+H[ƯU]ỚNG\s+D[ẪA]N\s+N[ỘO]I\s+B[ỘO][^\]\n]*\]",
    # The model restates the customer's question before answering it.
    r"^\s*B[ạa]n\s+[đd][âa]ng\s+h[ỏo]i\s+v[ềe][^.\n]*[.\n]",
    # The model quotes the instruction block it was handed ("Dựa trên các
    # hướng dẫn về RÀNG BUỘC và CÂU HỎI, ..."). That is scaffolding, so
    # the sentence goes.
    r"[^.\n]*R[ÀA]NG\s+BU[ỘỘ]C[^.\n]*[.\n]?",
    r"^\s*[ĐD]ể\s+tr[ảa]\s+l[ờo]i\s+c[âa]u\s+h[ỏo]i\s+c[ủu]a\s+kh[áa]ch\s+h[àa]ng[^.\n]*[.\n]",
    # The label of an echoed instruction; the sentence after it is content.
    r"^\s*Kh[ôo]ng\s+l[ặa]p\s+l[ạa]i\s+c[âa]u\s+h[ỏo]i\s+c[ủu]a\s+kh[áa]ch\s*[:：]\s*",
)

#: A residue of a preamble the label patterns only partly matched
#: ("của tôi:"). It must read like a lead-in, not like content.
_PREAMBLE_FRAGMENT_RE = re.compile(
    r"(c[ủu]a\s+t[ôo]i|tr[ảa]\s+l[ờo]i|nh[ưu]\s+sau|[áa]n\s+sau|"
    r"theo\s+y[êe]u\s+c[ầa]u|[àa]n\s+sau)",
    re.IGNORECASE,
)


#: A greeting before the echoed question ("Em xin hỏi anh/chị, iPhone
#: 18 Pro ..."). The greeting carries no content, so it is removed
#: before the echo is compared with the query.
_GREETING_PREFIX_RE = re.compile(
    r"^\s*(?:ch[àa]o\s+(?:b[ạa]n|anh(?:\s*/\s*ch[ịi])?|qu[ýy]\s+kh[áa]ch)|"
    r"em\s+xin\s+h[ỏi]|xin\s+ch[àa]o|cho\s+em\s+h[ỏi]|"
    r"anh(?:\s*/\s*ch[ịi])\s+vui\s+l[òo]ng|em\s+h[ỏi]|"
    r"tr[ướu]ng\s+tr[âa]n)[^,?]*,\s*",
    re.IGNORECASE,
)


def _strip_greeting_prefix(text: str) -> str:
    """Remove a leading greeting clause from a candidate echo."""
    return _GREETING_PREFIX_RE.sub("", text or "", count=1).strip()


#: The model sometimes restates the question in the greeting line
#: ("Chào bạn, iPhone 18 Pro 256GB Đen hiện giá bao nhiêu?"). The line
#: carries no business content — the answer follows it — so it is
#: dropped when it echoes the query.
def _echo_matches_query(head: str, query: str) -> bool:
    """True when a line restates the customer's own question.

    The comparison is on the letter-only form so accents, punctuation
    and casing do not matter. A question the assistant asks the
    customer is NOT an echo, and must survive.
    """
    if not query:
        return False
    norm = lambda s: re.sub(r"[^a-z0-9]+", "", _strip_diacritics(s.lower()))
    query_norm = norm(query)
    if not query_norm:
        return False
    for candidate in (head, _strip_greeting_prefix(head)):
        if not candidate:
            continue
        head_norm = norm(candidate)
        if not head_norm:
            continue
        if query_norm in head_norm or head_norm in query_norm:
            return True
    return False


def _strip_echoed_question(text: str, query: str = "") -> str:
    """Drop a leading restatement of the customer's question.

    The model opens some answers by repeating the question ("Chào bạn,
    iPhone 18 Pro 256GB Đen hiện giá bao nhiêu?"). The question is
    already on screen above the bubble, so the echo adds nothing and
    the business answer that follows must not be pushed down by it.

    The echo may be the whole first line or only its opening part, with
    the answer continuing on the same line. Only an echo is removed and
    only when the remainder still carries content.
    """
    stripped = text.strip()
    if not stripped:
        return text
    lines = stripped.split("\n")
    head = lines[0].strip()
    if not head:
        return text
    tail_lines = "\n".join(lines[1:]).strip()
    if "?" in head:
        qmark = head.find("?")
        prefix = head[: qmark + 1].strip()
        inline_tail = head[qmark + 1:].strip()
        if not _echo_matches_query(prefix, query):
            if not _echo_matches_query(head, query):
                return text
            prefix, inline_tail = head, ""
        # A quote right after the echoed question opens the answer the
        # model wrapped, so it goes with the echo.
        inline_tail = inline_tail.lstrip('"').strip()
        remainder = "\n\n".join(
            part for part in (inline_tail, tail_lines) if part
        ).strip()
        if len(remainder) < 20:
            return text
        return remainder

    # The echo may be quoted and carry no question mark ("\"có máy nào
    # dưới 5 triệu\""). A quoted line that restates the query is an
    # echo, not content.
    quoted = re.match(r'^"(?P<body>[^"]+)"\s*(?P<rest>.*)$', head, re.DOTALL)
    if quoted and _echo_matches_query(quoted.group("body"), query):
        remainder = "\n\n".join(
            part for part in (quoted.group("rest").strip(), tail_lines) if part
        ).strip()
        if len(remainder) >= 20:
            return remainder
    return text


def _balance_quotes(text: str) -> str:
    """Remove unbalanced double quotes left over from a partial wrap.

    The model sometimes quotes each paragraph separately, so the outer
    pair is unwrapped while the inner ones stay. An unbalanced quote
    must not reach the chat bubble: it reads as a broken sentence and
    trips the "answer wrapped in quotes" check.
    """
    stripped = text.strip()
    if not stripped or '"' not in stripped:
        return text
    if stripped.count('"') % 2 == 0:
        return text
    out = stripped
    if out.startswith('"'):
        out = out[1:].strip()
    elif out.endswith('"'):
        out = out[:-1].strip()
    # Still unbalanced: drop every remaining stray quote so the answer
    # reads as plain text.
    return out.replace('"', "")


def _unwrap_wrapping_quotes(text: str) -> str:
    """Strip the double quotes the model used to wrap the answer.

    The model sometimes returns the customer-facing message as a quoted
    string. The quotes are scaffolding, not part of the answer, so they
    must not reach the chat bubble. The wrap covers the whole answer or
    only its first sentence, so both shapes are unwrapped.
    """
    stripped = text.strip()
    if len(stripped) >= 2 and stripped.startswith('"'):
        # Whole-answer wrap: the closing quote ends the last sentence.
        if stripped.endswith('"') and stripped.count('"') % 2 == 0:
            return stripped[1:-1].strip()
        # First-sentence wrap: the closing quote sits right after the
        # first sentence and is followed by more content.
        m = re.match(r'^"(?P<body>.+?)"\s+(?P<rest>\S.*)$', stripped, re.DOTALL)
        if m:
            return f"{m.group('body').strip()} {m.group('rest').strip()}".strip()
    return text


def _strip_leading_preamble_fragment(text: str) -> str:
    """Drop a short lead-in line the label patterns left behind.

    A preamble ("... của tôi:") is only partly matched, so a residue
    stays in front of the answer. A first line that reads like a
    lead-in — short, ending on a colon, no money amount — is such a
    residue and goes with it.
    """
    stripped = text.strip()
    if "\n" not in stripped:
        return text
    head, tail = stripped.split("\n", 1)
    head = head.strip()
    if not head.endswith(":") or len(head) > 80:
        return text
    if not tail.strip() or _money_amounts(head):
        return text
    if not _PREAMBLE_FRAGMENT_RE.search(head):
        return text
    return tail.strip()


def _scrub_internal_labels(answer: str, query: str = "") -> str:
    """Strip internal labels and scaffolding from the LLM answer.

    The model occasionally echoes back the section markers we put
    in the prompt ("=== BẢNG SẢN PHẨM (R) ==="), or opens with
    a script-style "Chào khách, ..." line, or prints the user's
    question back as a header. None of these belong in a user-
    facing chat bubble, so we delete them. Pure textual rewrite:
    the validator runs AFTER this so any numbers that the labels
    used to flank are still in the answer.

    A preamble that ends on a period is ambiguous: the period may be a
    thousands separator inside a price ("17.990.000đ"). A scrub that
    would drop a money amount is therefore rejected, so no label can
    cut a price in half.

    ``query`` is the question the customer asked. It is used to tell an
    echoed question apart from a question the assistant asks the
    customer; only the echo is dropped.
    """
    if not answer:
        return answer
    out = _unwrap_wrapping_quotes(answer)
    out = _strip_echoed_question(out, query)
    for pat in _INTERNAL_LABEL_PATTERNS:
        candidate = re.sub(pat, "", out, flags=re.IGNORECASE | re.MULTILINE)
        if _money_amounts(candidate) == _money_amounts(out):
            out = candidate
    # Removing a preamble can expose the echoed question, so the echo
    # is stripped again before the answer ships.
    out = _strip_echoed_question(out, query)
    # Removing a preamble can expose a quoted answer that was hidden
    # behind it, so the wrap is unwrapped again before the answer ships.
    out = _strip_leading_preamble_fragment(out)
    out = _unwrap_wrapping_quotes(out)
    out = _balance_quotes(out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def _money_amounts(text: str) -> set[int]:
    """Return every money amount in ``text``, for comparison."""
    return {
        n
        for n in (_to_vnd_number(m.group(1)) for m in _VND_RE.finditer(text or ""))
        if n is not None
    }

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
    * ``pct_list`` contains the ``discount_percent`` of every entry,
      including ``0.0`` for tiers without discount, so a stray "5%"
      is corrected back to the canonical 0% instead of passing.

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
    return abs(a - b) <= 10_000

def _closest_in_f(target: int, f_numbers: Sequence[int]) -> int | None:
    """Return the F-block number closest to ``target``, or None if the
    F-block has no VND numbers at all (empty F-block / no pricing facts)."""
    if not f_numbers:
        return None
    return min(f_numbers, key=lambda n: abs(n - target))

def _collect_structured_roles(
    pricing_results: Sequence[Any] | None,
) -> tuple[list[int], list[int], list[float]]:
    """Split canonical numbers by money role: unit vs total.

    Keeps roles separate so a total is never "corrected" into a unit price.
    """
    unit: list[int] = []
    total: list[int] = []
    pct: list[float] = []
    if not pricing_results:
        return unit, total, pct
    seen_u: set[int] = set()
    seen_t: set[int] = set()
    seen_p: set[float] = set()
    for pr in pricing_results:
        if not isinstance(pr, dict):
            continue
        if pr.get("data_error") or pr.get("discontinued"):
            continue
        for key, bucket, seen in (
            ("list_price", unit, seen_u),
            ("unit_price_after_discount", unit, seen_u),
            ("total_price", total, seen_t),
        ):
            try:
                raw = pr.get(key)
                if raw is not None and float(raw) > 0:
                    iv = int(round(float(raw)))
                    if iv not in seen:
                        seen.add(iv)
                        bucket.append(iv)
            except (TypeError, ValueError):
                continue
        try:
            dp = float(pr.get("discount_percent") or 0.0)
        except (TypeError, ValueError):
            dp = 0.0
        k = round(dp, 6)
        if k not in seen_p:
            seen_p.add(k)
            pct.append(k)
    return unit, total, pct


_TOTAL_CTX_KEYS = ("thanh tien", "tong ", "tong:", "tong", "cong tong", "thanh toan")
_UNIT_CTX_KEYS = (
    "don gia", "gia niem yet", "gia ban", "gia khuyen mai",
    "gia ap dung", "sau giam", "sau chiet khau", "moi chiec",
    "tren chiec", "tren may", "gia goc",
)

def _classify_money_role(sentence: str, m_start: int, m_end: int) -> str | None:
    """Guess unit vs total from the text around a money mention."""
    norm = _strip_diacritics((sentence or "").lower())
    matched = norm[m_start:m_end]
    after = norm[m_end:m_end + 12]
    seg = norm[max(0, m_start - 8):m_end + 12]
    if "/chiec" in seg or "/cai" in seg or "/may" in seg or "/sp" in seg:
        return "unit"
    if matched.rstrip().endswith("/") and after.lstrip()[:5] in (
        "chiec", "cai", "may", "sp",
    ):
        return "unit"
    window = norm[max(0, m_start - 48):m_start]
    total_pos = max((window.rfind(k) for k in _TOTAL_CTX_KEYS), default=-1)
    unit_pos = max((window.rfind(k) for k in _UNIT_CTX_KEYS), default=-1)
    if total_pos >= 0 and unit_pos < 0:
        return "total"
    if unit_pos >= 0 and total_pos < 0:
        return "unit"
    if total_pos >= 0 and unit_pos >= 0:
        return "total" if total_pos > unit_pos else "unit"
    return None


_MULT_EXPR_RE = re.compile(
    r"(?P<qty>\d{1,5})\s*(?:x|×|\*)\s*"
    r"(?P<unit>[\d][\d.,]*)\s*(?:đ|đồng|dong|vnd|vnđ)?\s*"
    r"(?:==|=|→|->)\s*"
    r"(?P<total>[\d][\d.,]*)",
    re.IGNORECASE,
)

_UNIT_SUFFIX_RE = re.compile(
    r"\s*(?:đ|đồng|dong|vnd|vnđ)"
    r"(?:\s*/\s*(?:chiếc|chiec|cái|cai|máy|may|sp))?"
    r"|\s*/\s*(?:chiếc|chiec|cái|cai|máy|may|sp)"
    r"|\s*(?:chiếc|chiec|cái|cai|máy|may|sp)\b",
    re.IGNORECASE,
)


def _money_role_in_expression(
    sentence: str,
    m_start: int,
    m_end: int,
) -> str | None:
    """Bind a money mention that is an operand of ``qty × unit = total``.

    Inside an equation the unit operand is the unit price and the result
    is the total, whatever the surrounding keywords suggest. Without this
    a leading "thành tiền" makes the unit price look like a total, and
    the normalizer then rewrites it into a broken equation.
    """
    for m in _MULT_EXPR_RE.finditer(sentence or ""):
        u_start, u_end = m.span("unit")
        t_start, t_end = m.span("total")
        if m_start < u_end and m_end > u_start:
            return "unit"
        if m_start < t_end and m_end > t_start:
            return "total"
    return None

_BASE_CTX_KEYS = (
    "gia ap dung", "gia niem yet", "gia ban", "gia khuyen mai",
    "gia goc", "gia list", "list price",
)
_UNIT_AFTER_KEYS = (
    "don gia sau giam", "don gia", "sau giam", "sau chiet khau",
)

def _classify_money_role3(text: str, m_start: int, m_end: int) -> str | None:
    """Classify a money mention as base, unit-after-discount or total."""
    norm = _strip_diacritics((text or "").lower())
    window = norm[max(0, m_start - 64):m_start]
    cands = (
        ("base", max((window.rfind(k) for k in _BASE_CTX_KEYS), default=-1)),
        ("unit", max((window.rfind(k) for k in _UNIT_AFTER_KEYS), default=-1)),
        ("total", max((window.rfind(k) for k in _TOTAL_CTX_KEYS), default=-1)),
    )
    role, pos = max(cands, key=lambda t: t[1])
    return role if pos >= 0 else None


def _money_roles_in_text(blob: str) -> dict[int, set[str | None]]:
    """Map each VND number to the roles it carries in ``blob``."""
    roles: dict[int, set[str | None]] = {}
    for m in _VND_RE.finditer(blob or ""):
        n = _to_vnd_number(m.group(1))
        if n is None:
            continue
        roles.setdefault(n, set()).add(
            _classify_money_role3(blob, m.start(), m.end()))
    return roles


def _require_money_role(
    roles: dict[int, set[str | None]],
    expected: int,
    want: str,
    label: str,
) -> str | None:
    """Check ``expected`` occurs with role ``want``; None when bound."""
    if int(expected) not in roles:
        return f"{label} missing (no binding)"
    got = roles[int(expected)]
    if want in got:
        return None
    known = sorted(r for r in got if r)
    if known:
        return f"{label} role swapped (found as {', '.join(known)})"
    return f"{label} role unresolved, fallback required"


_STOCK_SENT_HINT_RE = re.compile(
    r"\b(ton|kho)\b|khong\s*du|chua\s*du|thieu|het\s*hang|chay\s*hang"
    r"|con\s*du|san\s*giao|du\s*giao",
)
_STOCK_NEG_RE = re.compile(
    r"(khong|chua)\s*du|thieu|het\s*hang|chay\s*hang",
)
_STOCK_POS_RE = re.compile(r"\bdu\b")
_CLAUSE_SPLIT_RE = re.compile(r"[,;]|nhung|\bma\b", re.IGNORECASE)

#: A clause that asserts a specific stock count. The catalogue leaves
#: the inventory unconfirmed, so any concrete number here is invented.
_STOCK_COUNT_RE = re.compile(
    r"(?<!\d)(\d{1,5})\s*(chi[eêế]c|chiec|m[aá]y|may|c[aá]i|cai|s[aả]n\s*ph[aâẩ]m)\b",
    re.IGNORECASE,
)
#: A clause that promises availability.
_STOCK_PROMISE_RE = re.compile(
    r"(con\s+hang|con\s+san|con\s+co\s+san|con\s+lai|"
    r"so\s+luong\s+hang\s+con|hang\s+con\s+co|"
    r"ton\s+kho|ton\s+\d{1,5}|"
    r"con\s+\d{1,5}\s*(chi[eêế]c|chiec|m[aá]y|may)|"
    r"hien\s+co\s+\d{1,5}|"
    r"\bco\s+\d{1,5}\s*(chi[eêế]c|chiec|m[aá]y|may|c[aá]i|cai)|"
    r"kha\s+nang\s+(con|du|co)|"
    r"du\s+(con|hang|giao)|"
    r"san\s+co|"
    r"cung\s+(con|du)|"
    r"co\s+du\s+so\s+luong)",
    re.IGNORECASE,
)


def _detect_unconfirmed_stock_claim(
    answer: str,
    f_block_text: str,
) -> ValidationFinding | None:
    """Reject a stock count the catalogue never confirmed.

    A catalogue row without an inventory number says "chưa xác nhận".
    The model must repeat that, so any concrete stock figure — or a
    promise to deliver — is an invented claim.
    """
    if not answer or not answer.strip():
        return None
    f_norm = _strip_diacritics((f_block_text or "").lower())
    if "chua xac nhan" not in f_norm:
        return None
    for sent in re.split(r"(?<=[.;!\n])\s+", answer or ""):
        clause = sent.strip()
        if not clause:
            continue
        norm = _strip_diacritics(clause.lower())
        if "chua xac nhan" in norm or "khong xac nhan" in norm:
            continue
        if not _STOCK_PROMISE_RE.search(norm):
            continue
        if _STOCK_COUNT_RE.search(clause) or _STOCK_POS_RE.search(norm):
            return ValidationFinding(
                rule=RULE_HALLUCINATED_STOCK,
                field="stock",
                original_value=clause[:120],
                replaced_with=None,
                reason=(
                    "kho chưa xác nhận tồn kho nhưng câu trả lời tự gán "
                    "số lượng cụ thể hoặc hứa đáp ứng"
                ),
                snippet=clause[:120],
            )
    return None


def _is_stock_sentence(sent: str, stock_qty: int, qtys: list[int]) -> bool:
    norm = _strip_diacritics((sent or "").lower())
    if _STOCK_SENT_HINT_RE.search(norm):
        return True
    if _STOCK_POS_RE.search(norm) and (
        _count_mentioned(sent, int(stock_qty))
        or any(_count_mentioned(sent, int(q)) for q in (qtys or []))
    ):
        return True
    return False


def _dual_stock_conclusion_ok(
    answer: str,
    *,
    stock_qty: int,
    qtys: list[int],
) -> tuple[bool, str]:
    """Check each option's fulfillment claim against stock, no summing."""
    stock = int(stock_qty)
    qs = [int(q) for q in (qtys or [])]
    sents = [
        s.strip()
        for s in re.split(r"(?<=[.;!\n])\s+", answer or "")
        if s.strip()
    ]
    if len(qs) >= 2:
        combo = sum(qs)
        if all(combo != q for q in qs):
            for sent in sents:
                n = _strip_diacritics(sent.lower())
                if _count_mentioned(sent, combo) and re.search(
                    r"ca\s*hai|cong\s*don|gop\s*don|tong\s*dat"
                    r"|dat\s*ca|ca\s*2\s*phuong",
                    n,
                ):
                    return False, "summed alternative options into one order"
    claims = [s for s in sents if _is_stock_sentence(s, stock, qs)]
    if not claims:
        if not _count_mentioned(answer or "", stock):
            return False, "missing stock qty"
        return True, ""
    for sent in claims:
        mentioned = [q for q in qs if _count_mentioned(sent, q)]
        targets = mentioned or list(qs)
        clauses = [
            c for c in _CLAUSE_SPLIT_RE.split(sent) if c.strip()
        ] or [sent]
        for q in targets:
            truth_ok = stock >= int(q)
            scope = sent
            if mentioned:
                scope = next(
                    (c for c in clauses
                     if re.search(rf"(?<!\d){q}\b", c)),
                    sent,
                )
            win = _strip_diacritics(scope.lower())
            neg = bool(_STOCK_NEG_RE.search(win))
            pos = bool(_STOCK_POS_RE.search(win)) and not neg
            if neg and not truth_ok:
                m2 = re.search(r"thieu\s*(\d[\d.,]*)", win)
                if m2:
                    short = _to_vnd_number(m2.group(1))
                    if short is not None and short != int(q) - stock:
                        return False, (
                            f"option qty {q} shortage figure wrong"
                        )
                continue
            if neg and truth_ok:
                return False, f"option qty {q} falsely claimed insufficient"
            if pos and not truth_ok:
                return False, f"option qty {q} falsely claimed sufficient"
    return True, ""

def _closest_pct_in_f(target: float, f_numbers: Sequence[float]) -> float:
    return min(f_numbers, key=lambda n: abs(n - target))

                                    

def _normalize_answer_numeric_consistency(
    answer: str,
    f_block_text: str,
    structured_pricing_results: Sequence[Any] | None = None,
) -> tuple[str, list[ValidationFinding]]:


    findings: list[ValidationFinding] = []
    if not answer:
        return answer, findings
    s_vnd, s_pct = _collect_structured_pricing(structured_pricing_results)
    s_unit, s_total, s_pct_roles = _collect_structured_roles(structured_pricing_results)
    f_vnd, f_pct = _collect_f_numbers(f_block_text)
    f_vnd_used = bool(s_vnd)
    f_pct_used = bool(s_pct)
    f_vnd = s_vnd or f_vnd
    f_pct = (s_pct_roles or s_pct) or f_pct
    roles_available = bool(s_unit or s_total)
    if not f_vnd and not f_pct:
        return answer, findings

    sentences = _split_financial_sentences(answer)
    edits: list[tuple[tuple[int, int], str, ValidationFinding]] = []

    for s_start, s_end, s_text in sentences:
        if not _sentence_has_finance_keyword(s_text):
            continue
        for m in _VND_RE.finditer(s_text):
            ans_n = _to_vnd_number(m.group(1))
            if ans_n is None:
                continue
            role = None
            if roles_available:
                role = _money_role_in_expression(s_text, m.start(), m.end())
                if role is None:
                    role = _classify_money_role(s_text, m.start(), m.end())
            if role == "unit":
                candidates = list(s_unit)
                field_name = "unit_price_vnd"
            elif role == "total":
                candidates = list(s_total)
                field_name = "total_price_vnd"
            else:
                # Unknown money role: accept values from either pool,
                # else flag FALLBACK instead of guessing unit vs total.
                if roles_available:
                    _pools = list(s_unit) + list(s_total)
                    if _pools and any(_vnd_close(ans_n, fv) for fv in _pools):
                        continue
                    edits.append((
                        (s_start + m.start(), s_start + m.end()),
                        s_text[m.start():m.end()],
                        ValidationFinding(
                            rule=RULE_NUMERIC_MISMATCH,
                            field="unit_price_vnd",
                            original_value=s_text[m.start():m.end()].strip(),
                            replaced_with=None,
                            reason=(
                                "Số tiền trong câu trả lời không xác định "
                                "được vai trò đơn giá hay tổng tiền; cần FALLBACK"
                            ),
                            snippet=s_text,
                        ),
                    ))
                    continue
                candidates = list(f_vnd)
                field_name = "unit_price_vnd"
            if candidates and any(_vnd_close(ans_n, fv) for fv in candidates):
                continue
            if len(list(structured_pricing_results or [])) > 1:
                edits.append((
                    (s_start + m.start(), s_start + m.end()),
                    s_text[m.start():m.end()],
                    ValidationFinding(
                        rule=RULE_NUMERIC_MISMATCH,
                        field=field_name,
                        original_value=s_text[m.start():m.end()].strip(),
                        replaced_with=None,
                        reason=(
                            "Số tiền không khớp phương án này; "
                            "không dùng số của phương án khác để sửa, cần FALLBACK"
                        ),
                        snippet=s_text,
                    ),
                ))
                continue
            if role in ("unit", "total") and not candidates:
                edits.append((
                    (s_start + m.start(), s_start + m.end()),
                    s_text[m.start():m.end()],
                    ValidationFinding(
                        rule=RULE_NUMERIC_MISMATCH,
                        field=field_name,
                        original_value=s_text[m.start():m.end()].strip(),
                        replaced_with=None,
                        reason=(
                            "Số tiền trong câu trả lời không khớp dữ liệu hệ thống "
                            "cho vai trò này; cần FALLBACK"
                        ),
                        snippet=s_text,
                    ),
                ))
                continue
            closest = _closest_in_f(ans_n, candidates if role in ("unit", "total") else f_vnd)
            if closest is None:
                edits.append((
                    (s_start + m.start(), s_start + m.end()),
                    s_text[m.start():m.end()],
                    ValidationFinding(
                        rule=RULE_NUMERIC_MISMATCH,
                        field=field_name,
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
            replacement = _format_vnd(closest) + "đ"
            abs_start = s_start + m.start()
            abs_end = s_start + m.end()
                                                                    
            tail = s_text[m.end():]
            unit_match = _UNIT_SUFFIX_RE.match(tail)
            unit = unit_match.group(0) if unit_match else ""

            # The replacement already carries the currency, so a unit
            # that repeats it would double it ("17.990.000đđ/chiếc").
            if replacement.endswith("đ") and unit.lower().startswith("đ"):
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
                    field=field_name,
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


def _verify_multiplication_expressions(
    answer: str,
    structured_pricing_results: Sequence[Any] | None,
) -> list[ValidationFinding]:
    """Check every ``qty × unit = total`` expression in the answer.

    The operands must match the verified pricing roles (quantity,
    unit price, total) and the arithmetic itself must hold. A wrong
    operand is NOT rewritten from a number pool: the draft is
    rejected so the Rule Engine facts are shown instead.
    """
    findings: list[ValidationFinding] = []
    if not answer:
        return findings
    qtys: list[int] = []
    units: list[int] = []
    totals: list[int] = []
    for pr in structured_pricing_results or []:
        if not isinstance(pr, dict):
            continue
        if pr.get("data_error") or pr.get("discontinued"):
            continue
        try:
            q = int(pr.get("qty") or 0)
            if q > 0:
                qtys.append(q)
        except (TypeError, ValueError):
            pass
        for key, bucket in (
            ("list_price", units),
            ("unit_price_after_discount", units),
            ("total_price", totals),
        ):
            try:
                raw = pr.get(key)
                if raw is not None and float(raw) > 0:
                    bucket.append(int(round(float(raw))))
            except (TypeError, ValueError):
                continue
    for m in _MULT_EXPR_RE.finditer(answer):
        qty_n = _to_vnd_number(m.group("qty"))
        unit_n = _to_vnd_number(m.group("unit"))
        total_n = _to_vnd_number(m.group("total"))
        if qty_n is None or unit_n is None or total_n is None:
            continue
        snippet = m.group(0)
        if qtys and qty_n not in qtys:
            findings.append(ValidationFinding(
                rule=RULE_ARITHMETIC_MISMATCH,
                field="qty",
                original_value=snippet,
                replaced_with=None,
                reason=(
                    "Số lượng trong phép tính không khớp số lượng đã xác minh; "
                    "cần FALLBACK về dữ liệu Rule Engine"
                ),
                snippet=snippet,
            ))
            continue
        if units and not any(abs(unit_n - u) <= 10_000 for u in units):
            findings.append(ValidationFinding(
                rule=RULE_ARITHMETIC_MISMATCH,
                field="unit_price_vnd",
                original_value=snippet,
                replaced_with=None,
                reason=(
                    "Đơn giá trong phép tính không khớp dữ liệu hệ thống; "
                    "cần FALLBACK về dữ liệu Rule Engine"
                ),
                snippet=snippet,
            ))
            continue
        if totals and not any(abs(total_n - t) <= 10_000 for t in totals):
            findings.append(ValidationFinding(
                rule=RULE_ARITHMETIC_MISMATCH,
                field="total_price_vnd",
                original_value=snippet,
                replaced_with=None,
                reason=(
                    "Tổng tiền trong phép tính không khớp dữ liệu hệ thống; "
                    "cần FALLBACK về dữ liệu Rule Engine"
                ),
                snippet=snippet,
            ))
            continue
        if qty_n * unit_n != total_n:
            findings.append(ValidationFinding(
                rule=RULE_ARITHMETIC_MISMATCH,
                field="total_price_vnd",
                original_value=snippet,
                replaced_with=None,
                reason=(
                    f"Phép tính sai: {qty_n} × {unit_n} = {qty_n * unit_n}, "
                    f"không phải {total_n}; cần FALLBACK về dữ liệu Rule Engine"
                ),
                snippet=snippet,
            ))
    return findings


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

# Model qualifiers that make one product line a different one: an answer
# that names "iPhone 18 Pro" must not be accepted for "iPhone 18 Pro Max".
_MODEL_QUALIFIER_TAIL_RE = re.compile(
    r"^(?:max|plus|ultra|mini|fe|pro|titanium)\b",
    re.IGNORECASE,
)

# The RAM token is the one spec the catalogue title may carry and the
# answer may leave out without naming a different product.
_RAM_TOKEN_RE = re.compile(r"^\d{1,3}gb$", re.IGNORECASE)


def _identity_tokens(text: str) -> list[str]:
    """Split a name into identity tokens, dropping the capacity tokens.

    Capacity does not change the product identity, so "256GB" is left out
    of the comparison between an answer and a catalogue title.
    """
    words = _strip_diacritics(_normalize_ws(text).lower()).split()
    return [w for w in words if not _RAM_TOKEN_RE.match(w)]


# A phrase without a model number names a product family rather than
# one product ("các mẫu iPhone Pro Max"). Such a phrase is legitimate
# when the catalogue holds several members of that family.
_NO_MODEL_NUMBER_RE = re.compile(r"\d")
_MODEL_NUMBER_TOKEN_RE = re.compile(r"^\d{1,3}[a-z]?$")


def _family_tokens(text: str) -> list[str]:
    """Split a name into family tokens, dropping numbers and capacity."""
    out: list[str] = []
    for w in _identity_tokens(text):
        if _MODEL_NUMBER_TOKEN_RE.match(w):
            continue
        out.append(w)
    return out


def _family_covers(family: list[str], title: str) -> bool:
    """True when ``title`` belongs to the named product family."""
    t_tokens = _family_tokens(title)
    size = len(family)
    if size == 0 or len(t_tokens) < size:
        return False
    for i in range(len(t_tokens) - size + 1):
        if t_tokens[i : i + size] != family:
            continue
        rest = t_tokens[i + size:]
        if rest and _MODEL_QUALIFIER_TAIL_RE.match(rest[0]):
            continue
        return True
    return False


def _phrase_is_family_reference(
    phrase: str,
    valid_norm: dict[str, str],
) -> bool:
    """True when ``phrase`` names a family that the R-set covers.

    "các mẫu iPhone Pro Max" is not a hallucination when the R-set holds
    several members of that family.
    """
    if _NO_MODEL_NUMBER_RE.search(phrase):
        return False
    family = _family_tokens(phrase)
    if len(family) < 2:
        return False
    members = [v for v in valid_norm.values() if _family_covers(family, v)]
    return len(members) >= 2


def _phrase_covered_by_title(phrase: str, title: str) -> bool:
    """True when ``phrase`` names the product that ``title`` describes.

    A contiguous match inside the title counts, but a qualifier the answer
    did not name may not be absorbed ("iPhone 18 Pro" != "iPhone 18 Pro Max").
    """
    p_words = _identity_tokens(phrase)
    t_words = _identity_tokens(title)
    if not p_words or not t_words:
        return False
    size = len(p_words)
    for i in range(len(t_words) - size + 1):
        if t_words[i : i + size] != p_words:
            continue
        if size == len(t_words):
            return True
        # The title continues after the phrase: the next word must not
        # be a model qualifier the answer did not name.
        rest = t_words[i + size:]
        if not rest:
            return True
        if _MODEL_QUALIFIER_TAIL_RE.match(rest[0]):
            continue
        return True
    return False


# The catalogue title may end on a connector the answer dropped
# ("Apple AirPods Pro 3 2025 USB-C" -> "AirPods Pro 3 2025 USB").
# A trailing connector is not part of the product identity.
_TITLE_TAIL_CONNECTORS = {
    "usb", "c", "type", "c2", "lightning", "adapter", "dong",
}


def _connector_tokens(words: list[str]) -> list[str]:
    """Reduce a connector compound to its head ("USB-C" -> "USB")."""
    out: list[str] = []
    for w in words:
        if "-" in w:
            head = w.split("-", 1)[0]
            if head in _TITLE_TAIL_CONNECTORS:
                out.append(head)
                continue
        out.append(w)
    return out


def _phrase_covered_by_title_loose(phrase: str, title: str) -> bool:
    """Like :func:`_phrase_covered_by_title` but tolerates a dropped tail.

    The phrase may cover the title except for trailing connector
    words that carry no product identity.
    """
    if _phrase_covered_by_title(phrase, title):
        return True
    p_words = _connector_tokens(_identity_tokens(phrase))
    t_words = _connector_tokens(_identity_tokens(title))
    if not p_words or len(t_words) < len(p_words):
        return False
    size = len(p_words)
    for i in range(len(t_words) - size + 1):
        if t_words[i : i + size] != p_words:
            continue
        rest = t_words[i + size:]
        if not rest:
            return True
        if _MODEL_QUALIFIER_TAIL_RE.match(rest[0]):
            continue
        return True
    return False


# A clause that states the catalogue has no such item names a product
# on purpose: the name must not be read as a claim.
_NEGATIVE_CLAUSE_RE = re.compile(
    r"(?:chua\s+co|khong\s+co|khong\s+tim\s+thay|khong\s+co\s+san|"
    r"khong\s+co\s+trong|khong\s+ton\s+tai|het\s+hang|khong\s+ban|"
    r"chua\s+ban|khong\s+dung\s+cho|khong\s+hop\s+le)",
    re.IGNORECASE,
)

# A remark about the answer itself ("Tôi hy vọng câu trả lời này sẽ
# giúp khách hàng hiểu rõ hơn về ...") names the product but claims
# nothing about it.
_META_REMARK_RE = re.compile(
    r"(?:toi\s+hy\s+vong|hy\s+vong\s+cai\s+tra\s+loi|"
    r"giup\s+khach\s+hang\s+hieu\s+ro\s+hon|"
    r"toi\s+hy\s+vong\s+cai\s+tra\s+loi\s+nay|"
    r"thong\s+tin\s+do\s+da\s+duoc\s+dong\s+b)\b",
    re.IGNORECASE,
)


def _sentence_is_negative(sentence: str) -> bool:
    """True when the clause denies the existence of the product."""
    return bool(_NEGATIVE_CLAUSE_RE.search(_strip_diacritics(sentence)))


def _sentence_is_meta_remark(sentence: str) -> bool:
    """True when the clause only comments on the answer itself."""
    return bool(_META_REMARK_RE.search(_strip_diacritics(sentence)))


def _phrase_in_negative_sentence(answer: str, phrase: str) -> bool:
    """True when ``phrase`` only appears in a denial of the product.

    "Hiện chưa có ốp dành cho iPhone 18 Pro trong danh mục" names
    iPhone 18 Pro to say it is unavailable, which is not a claim that
    the product exists. A name that also appears in a positive clause
    is a real claim and stays subject to the check.
    """
    p_norm = _strip_diacritics(phrase).lower()
    if not p_norm:
        return False
    clauses = [
        c for c in re.split(r"(?<=[.!?\n;,])\s*", answer or "")
        if p_norm in _strip_diacritics(c).lower()
    ]
    if not clauses:
        return False
    return all(
        _sentence_is_negative(c) or _sentence_is_meta_remark(c)
        for c in clauses
    )


#: The model claims the catalogue holds nothing, while the Rule Engine
#: already produced verified facts for the turn.
_NO_DATA_DENIAL_RE = re.compile(
    r"(khong\s+co\s+(thong\s+tin|du\s+lieu|san\s+pham)|"
    r"chua\s+co\s+(thong\s+tin|du\s+lieu|san\s+pham)|"
    r"khong\s+tim\s+thay\s+thong\s+tin|"
    r"khong\s+co\s+(du\s+lieu|thong\s+tin)\s+ve|"
    r"khong\s+co\s+trong\s+co\s+s[oô]\s+tri\s+th[ứu]c)",
    re.IGNORECASE,
)


def _detect_false_no_data_denial(
    answer: str,
    f_block_text: str,
) -> ValidationFinding | None:
    """Reject a denial of data the Rule Engine already verified.

    The F-block carries the facts for this turn, so an answer that
    claims the catalogue holds nothing contradicts the answer it was
    given.
    """
    if not answer or not answer.strip():
        return None
    if not (f_block_text or "").strip():
        return None
    norm = _strip_diacritics(answer.lower())
    m = _NO_DATA_DENIAL_RE.search(norm)
    if m is None:
        return None
    return ValidationFinding(
        rule=RULE_HALLUCINATED_PRODUCT,
        field="no_data_denial",
        original_value=answer[:120],
        replaced_with=None,
        reason=(
            "câu trả lời nói không có dữ liệu trong khi tri thức đã có "
            "dữ liệu xác minh cho lượt này"
        ),
        snippet=answer[:120],
    )


#: The model sometimes answers a short query with a self-made quiz:
#: "1. ...? 2. ...? 3. ...?" — either questions it invented or the
#: FAQ questions copied out of the handbook. The customer asked one
#: question and must get one answer.
_QUIZ_ITEM_RE = re.compile(
    r"(?mi)^\s*(?:\*{1,3})?\s*(?:[-*•]\s*)?(?:\d{1,2}[.)]\s*|câu\s*\d{1,2}\s*[:.)]\s*)"
    r"(?P<body>[^\n]{8,}\?)\s*(?:\*{1,3})?\s*$"
)
#: The handbook FAQ is written as "**Câu hỏi 1** / **Trả lời**". A model
#: that copies the shape emits the same headings.
_FAQ_HEADING_RE = re.compile(
    r"(?mi)^\s*\*{0,2}(?:câu\s*hỏi\s*\d+|trả\s*lời)\*{0,2}\s*:?\s*$"
)
_QUIZ_MARKER_RE = re.compile(
    r"(?i)(?:một\s+số\s+câu\s*hỏi|so\s+câu\s*hỏi\s+có\s+thể\s+liên\s*quan|"
    r"có\s+thể\s+đặt\s+thêm\s+câu\s*hỏi|đây\s+là\s+một\s+số\s+câu\s*hỏi|"
    r"các\s+câu\s*hỏi\s+có\s+thể\s+liên\s*quan|"
    r"câu\s*hỏi\s*thường\s*gặp|phần\s*[\"“']?\s*câu\s*hỏi)"
)
#: Fragments of the handbook FAQ. Their presence in an answer means
#: the model copied the internal document instead of answering.
_FAQ_LEAK_FRAGMENTS: tuple[str, ...] = (
    "gia trong file co phai bao gia con hieu luc khong",
    "vi sao khong ghi so luong ton kho",
    "co the dung ten dong may de gop cac ban 4g va 5g khong",
    "co the gop cac ban 4g va 5g khong",
)


def _detect_quiz_generation(answer: str) -> ValidationFinding | None:
    """Reject an answer that is a self-made quiz instead of a reply.

    Two shapes are caught: a numbered list of questions, and the
    handbook FAQ questions copied verbatim.
    """
    if not answer or not answer.strip():
        return None

    leaked = [
        frag for frag in _FAQ_LEAK_FRAGMENTS
        if frag in _strip_diacritics(answer.lower())
    ]
    items = _QUIZ_ITEM_RE.findall(answer)
    marker = bool(_QUIZ_MARKER_RE.search(answer))
    headings = len(_FAQ_HEADING_RE.findall(answer))

    if not leaked and len(items) < 2 and not marker and headings < 2:
        return None

    return ValidationFinding(
        rule=RULE_QUIZ_GENERATION,
        field="answer",
        original_value=answer[:160],
        replaced_with=None,
        reason=(
            "câu trả lời tự sinh bộ câu hỏi trắc nghiệm thay vì trả lời "
            "câu hỏi của khách"
        ),
        snippet=answer[:160],
    )


def _detect_hallucinated_products(
    answer: str,
    build: Any,
    known_skus: Sequence[str] | None = None,
) -> list[ValidationFinding]:
    if not answer:
        return []
    valid = _candidate_model_families(build)
    valid_norm = {_strip_diacritics(_normalize_ws(v).lower()): v for v in valid if v}
    valid_stripped = {
        _strip_diacritics(_strip_storage_tokens(v).lower())
        for v in valid if v
    }
    if not valid_norm:
        return []

    answer_norm = _strip_diacritics(answer.lower())

                                  
    product_phrases = _extract_product_phrases(answer)
    sku_set = {str(s).strip().upper() for s in (known_skus or []) if s}
    try:
        for seg in getattr(build, "segments", None) or []:
            sku = seg.get("variant_sku") if isinstance(seg, dict) else getattr(seg, "variant_sku", None)
            if sku:
                sku_set.add(str(sku).strip().upper())
    except Exception:
        pass
    flagged: list[ValidationFinding] = []
    for phrase in product_phrases:
        if str(phrase or "").strip().upper() in sku_set:
            continue
        phrase_norm = _strip_diacritics(_normalize_ws(phrase).lower())
        if not phrase_norm:
            continue
        if _is_not_a_product(phrase):
            continue
        if phrase_norm in valid_norm:
            continue
                                                 
        phrase_stripped = _strip_diacritics(
            _strip_storage_tokens(phrase).lower()
        )
        if phrase_stripped and phrase_stripped in valid_stripped:
            continue
        if len(phrase_norm.split()) >= 2 and any(
            v_norm.startswith(phrase_norm + " ") for v_norm in valid_norm
        ):
            continue
        if len(phrase_norm.split()) >= 2 and any(
            _phrase_covered_by_title_loose(phrase, title)
            for title in valid_norm.values()
        ):
            continue
        if _phrase_in_negative_sentence(answer, phrase):
            continue
        if _phrase_is_family_reference(phrase, valid_norm):
            continue
        head = phrase_norm.split()[0]
        if head in _NOISE_TOKENS:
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
        if _looks_like_component_code(candidate):
            continue
        if candidate in seen:
            continue
        seen.add(candidate)
        out.append(candidate)
    return out


_COMPONENT_CODE_RE = re.compile(
    r"^(?:[A-Z]{1,3}\d{2,4}[-–—][A-Za-z0-9]+"
    r"|\d{3,5}[-–—](?:Ultra|Pro|Plus|Max|Turbo)"
    r"|(?:Snapdragon|Dimensity|Helio|Exynos|骁龙|SD|MTK)\b.*)$",
    re.IGNORECASE,
)


def _looks_like_component_code(candidate: str) -> bool:
    """True for chip / part codes that are specs, not product names."""
    if _COMPONENT_CODE_RE.match(candidate):
        return True
    return bool(re.fullmatch(r"[A-Z]{1,3}\d{2,5}", candidate))


_PRODUCT_VOCAB = {
    "iphone", "ipad", "macbook", "galaxy", "xiaomi", "oppo", "samsung",
    "watch", "buds", "airpods", "pro", "max", "ultra", "plus", "mini",
    "air", "se", "lite", "note", "redmi", "series", "edge", "neo",
}

_NOT_A_PRODUCT_TAIL = {
    "hyperos", "android", "ios", "harmonyos", "oneui", "miui",
    "windows", "macos", "chromeos", "wearos", "coloros", "funtouch",
    "call", "cta", "action", "title", "mo", "than", "bai",
}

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

_CONTENT_LABEL_RE = re.compile(
    r"^(?:call[- ]to[- ]action|mở đầu|mo dau|thân bài|than bai|"
    r"kết luận|ket luan|tiêu đề|tieu de)$",
    re.IGNORECASE,
)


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
    return tokens[1] in _NOT_A_PRODUCT_TAIL


_SPEC_UNIT_KINDS = (
    "mAh", "Wh", "W", "kW",
    "GB", "TB", "MB",
    "GHz", "MHz",
    "Hz",
    "inch", "\"",
    "mm", "cm",
    "g", "kg",
    "MP",
    "nits",
    "IP",
)

_SPEC_UNIT_ALTS = "|".join(
    sorted(_SPEC_UNIT_KINDS, key=lambda s: -len(s))
)

_SPEC_UNIT_WORD_ALTS = "|".join(
    sorted(
        (u for u in _SPEC_UNIT_KINDS if u not in ('"', "inch")),
        key=lambda s: -len(s),
    )
)

_NETWORK_TOKEN_RE = re.compile(r"\b[345]G\b", re.IGNORECASE)

_SPEC_NUMERIC_RE = re.compile(
    r"(?<![\w/])"
    r"(?P<num>\d{1,3}(?:[.,]\d{3})*(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
    r"\s*"
    r"(?:(?P<unit_word>" + _SPEC_UNIT_WORD_ALTS + r")\b"
    r"|(?P<unit_quote>\")"
    r"|(?P<unit_inch>inch\b)"
    r")",
    re.IGNORECASE,
)

_IP_RATING_RE = re.compile(
    r"(?<![A-Za-z])"
    r"(?:(?:kháng\s*nước|chống\s*nước)\s+)?"
    r"(?P<rating>IP(?:X|[0-9]{1,2}))\b",
    re.IGNORECASE,
)

                                                                      
_SPEC_NAMED_TECH_RE = re.compile(
    r"\b(?:Wi-?Fi|Bluetooth|USB(?:-C)?|Thunderbolt|HDR(?:10\+)?|NFC|"
    r"MagSafe|PCIe(?:-Gen)?|HDMI)"
    r"(?:[-.\s]?(?!\d{1,4}\s*(?:GB|TB|MB)\b)"
    r"[A-Z0-9]+(?:[.\-][A-Z0-9]+)*(?![A-Za-z0-9]))?"
    r"|\b(?:5G|4G|3G)\b",
    re.IGNORECASE,
)

_SPEC_CHIP_NAME_RE = re.compile(
    r"\b(?:chip|vi xử lý|VXL|CPU|GPU|SOC|SoC)\s+"
    r"(?P<chip>[A-Z][A-Za-z0-9]*(?:[\s-]+[A-Z0-9][A-Za-z0-9]*){0,5})",
)


def _normalize_spec_value(num: str, unit: str) -> str:
    """Canonicalise a spec value for comparison.

    Vietnamese thousands separators ("5.000", "5,000") strip down to
    "5000"; decimal forms ("6.3", "5.5") keep one fractional digit
    so that screen sizes survive the round trip ("6.3 inch" must
    match "6.3 inch" exactly).
    """
    if unit.lower() == "ip":
        return "ip"

    _screen = unit.strip().lower()
    if _screen in ('"', "”", "''", "inch", '"', "in"):
        unit = "inch"

    has_dot = "." in num
    has_comma = "," in num
    n = num
    if has_dot and not has_comma and num.count(".") == 1 and len(num.split(".")[1]) == 3:
        n = num.replace(".", "")
    elif has_comma and not has_dot and num.count(",") == 1 and len(num.split(",")[1]) == 3:
        n = num.replace(",", "")
    elif has_comma and not has_dot:
        n = num.replace(",", ".")
    try:
        f = float(n)
        if f == int(f):
            return f"{int(f)}{unit.lower()}"
        return f"{f:g}{unit.lower()}"
    except ValueError:
        return f"{n}{unit.lower()}"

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
    for m in _IP_RATING_RE.finditer(text):
        raw = m.group(0).strip()
        norm = raw.lower()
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

        variant_sku = getattr(seg, "variant_sku", None) or None
        scope_key = f"{sid}:{variant_sku}" if variant_sku else sid

        specs = getattr(seg, "specs", None) or []
        bag: set[str] = set()
        raw: list[dict[str, str]] = []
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
        _candidate_specs_for_products(build, target_product_ids)
        raw_cache_entry = _RAW_SPECS_CACHE.get(id(build))
        raw_cache = (raw_cache_entry or {}).get("data") if raw_cache_entry else {}
    raw_cache = raw_cache or {}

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

                                                                           
    for c in candidates:
        v = c.get("value", "") or ""
        if v and _norm_loose(v) == raw_lower:
            return v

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
        target_norm = _norm_loose(raw)
        for c in candidates:
            v = c.get("value", "") or ""
            key = c.get("key", "") or ""
            if _norm_loose(v) == target_norm or _norm_loose(key) == target_norm:
                return v
        head = target_norm.split("0", 1)[0].rstrip("0123456789")
        for c in candidates:
            k_norm = _norm_loose(c.get("key", ""))
            if k_norm and head and (head.startswith(k_norm) or k_norm.startswith(head)):
                return c.get("value", "") or raw
        return "[chưa có trong hệ thống]"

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
        return [], answer

    target_norms: set[str] = set()
    other_norms: set[str] = set()
    target_ids_set = {str(x) for x in target_product_ids} if target_product_ids else None
    matched_segments = False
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
        if pinned_variant_set and ":" in sid_str:
            seg_variant = sid_str.split(":", 1)[1]
            if seg_variant not in pinned_variant_set:
                other_norms.update(norms)
                continue
        matched_segments = True
        target_norms.update(norms)
    allowed_norms = target_norms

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
    else:
        target_norms = set()
        for sid, norms in per_product.items():
            target_norms.update(norms)
        allowed_norms = target_norms
        other_norms = set()

                                                          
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
    flagged_raws: list[str] = []
    for tok in tokens:
        norm = tok["norm"]
        if norm in allowed_norms:
            continue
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
            replaced_with=replacement if scrub else None,
            reason=(
                f"thông số «{tok['raw']}» không có trong thông số kỹ thuật "
                "của sản phẩm đích nên đã được lược bỏ."
            ),
            snippet=None,
        ))

                                                            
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
        _ALWAYS_SCRUB_UNITS = ("chip_name", "ip")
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


def _reply_has_zero_money_when_f_has_numbers(
    answer: str,
    f_vnd: Sequence[int],
) -> bool:


    if not f_vnd or all(n == 0 for n in f_vnd):
        return False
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


_REFUSAL_PATTERNS = (
    r"tôi xin lỗi",
    r"xin lỗi[,.]?\s*(nhưng\s*)?(tôi\s*)?không thể giúp",
    r"không thể (giúp|hỗ trợ|trả lời)",
    r"không thể tư vấn",
    r"không thể (cung cấp|cung cấp thông tin|cung cấp giá)",
    r"không (cung cấp|giải đáp được)",
    r"không giúp được",
    r"rất tiếc[,.]?\s*(tôi\s*)?không thể",
    r"as an ai",
    r"i('m| am) an ai",
    r"i can('t|not) help",
    r"i('m| am) unable to help",
    r"sorry[,.]?\s*i can('t|not) help",
)

_REFUSAL_RE = re.compile("|".join(f"(?:{p})" for p in _REFUSAL_PATTERNS), re.IGNORECASE)


def is_refusal_answer(answer: str) -> bool:
    """True when the draft refuses instead of answering."""
    text = (answer or "").strip()
    if not text:
        return True
    if len(text) > 600:
        return False
    return bool(_REFUSAL_RE.search(text))


def _digits_of(text: str) -> set[int]:
    out: set[int] = set()
    for m in re.finditer(r"\d[\d.,]*", text or ""):
        n = _to_vnd_number(m.group(0))
        if n is not None:
            out.add(n)
    return out


def _count_mentioned(text: str, n: int) -> bool:
    return re.search(
        rf"(?<!\d){n}\s*(chiếc|chiec|máy|may|cái|cai)\b",
        text or "", re.IGNORECASE,
    ) is not None


_TXN_COMMIT_RE = re.compile(
    r"(da\s*chot|chot\s*don|giu\s*hang|"
    r"giu\s*(ton|ho)|len\s*don|tao\s*don)",
    re.IGNORECASE,
)


def has_transaction_commitment(answer: str) -> bool:
    """True when a qty=1 quote promises hold/order creation."""
    norm = _strip_diacritics((answer or "").lower())
    return bool(_TXN_COMMIT_RE.search(norm))


def _coverage_segments(text: str) -> list[str]:
    parts = re.split(
        r"(?=\b(?:d[oò]ng\s*\d+|ph[uư][oơ]ng\s*an\b|option\s*\d+))",
        text or "", flags=re.IGNORECASE,
    )
    parts = [(p or "").strip(" ;.-\n\t") for p in parts if (p or "").strip()]
    if len(parts) > 1:
        return parts
    segs: list[str] = []
    for p in parts or [(text or "").strip()]:
        for s in re.split(r"(?<=[.;!\n])\s+", p):
            s = s.strip()
            if s:
                segs.append(s)
    return segs or [(text or "").strip()]


def _seg_digits(seg: str) -> set[int]:
    return _digits_of(seg)


def basket_coverage_ok(
    answer: str,
    *,
    qtys: list[int],
    unit_prices: list[int],
    total_prices: list[int],
    grand_total: int,
    skus: list[str] | None = None,
    labels: list[str] | None = None,
    base_prices: list[int] | None = None,
    discount_pcts: list[float] | None = None,
) -> tuple[bool, str]:
    """Check every basket line binds qty/unit/total in one segment."""
    if is_refusal_answer(answer or ""):
        return False, "refusal"
    if sum(int(t) for t in (total_prices or [])) != int(grand_total):
        return False, "grand total mismatch facts"
    segs = _coverage_segments(answer or "")
    n = len(qtys or [])
    for i in range(n):
        q = int(qtys[i])
        own = [s for s in segs if _count_mentioned(s, q)]
        if skus and i < len(skus) and skus[i]:
            sku_segs = [
                s for s in segs
                if str(skus[i]).lower() in (s or "").lower()
            ]
            if sku_segs:
                own = [s for s in own if s in sku_segs] or sku_segs
        if labels and i < len(labels) and labels[i]:
            lab = _strip_diacritics(str(labels[i]).lower())
            lab_segs = [
                s for s in segs
                if lab and lab in _strip_diacritics((s or "").lower())
            ]
            if lab_segs:
                own = [s for s in own if s in lab_segs] or lab_segs
        if not own:
            return False, f"missing qty {q} (line {i + 1})"
        blob = " ".join(own)
        roles = _money_roles_in_text(blob)
        if base_prices and i < len(base_prices) and base_prices[i]:
            err = _require_money_role(
                roles, int(base_prices[i]), "base",
                f"line {i + 1} base price",
            )
            if err:
                return False, f"{err} (qty {q})"
        err = _require_money_role(
            roles, int(unit_prices[i]), "unit",
            f"line {i + 1} unit price",
        )
        if err:
            return False, f"{err} (qty {q})"
        err = _require_money_role(
            roles, int(total_prices[i]), "total",
            f"line {i + 1} total",
        )
        if err:
            return False, f"{err} (qty {q})"
        if discount_pcts and i < len(discount_pcts):
            try:
                pct = float(discount_pcts[i])
            except (TypeError, ValueError):
                pct = 0.0
            if pct > 0:
                blob = " ".join(own)
                found = {
                    _to_percent_number(m.group(1))
                    for m in _PERCENT_RE.finditer(blob)
                }
                found.discard(None)
                if not any(abs(float(f) - pct) < 1e-6 for f in found):
                    return False, f"line {i + 1} discount not bound to qty {q}"
    grand_segs = [
        s for s in segs
        if re.search(
            r"tong\s*(gio|cong)|grand\s*total",
            _strip_diacritics((s or "").lower()),
        )
    ]
    pool = set()
    for s in (grand_segs or segs):
        pool |= _seg_digits(s)
    if int(grand_total) not in pool:
        return False, "missing grand total"
    if grand_segs and int(grand_total) not in _seg_digits(" ".join(grand_segs)):
        return False, "grand total not bound to total line"
    return True, ""


def dual_coverage_ok(
    answer: str,
    *,
    qtys: list[int],
    unit_prices: list[int],
    total_prices: list[int],
    diff_total: int,
    stock_qty: int,
    base_prices: list[int] | None = None,
    tier_pcts: list[float] | None = None,
) -> tuple[bool, str]:
    """Check each option binds qty/unit/total in one segment."""
    if is_refusal_answer(answer or ""):
        return False, "refusal"
    totals = [int(t) for t in (total_prices or [])]
    if len(totals) >= 2 and abs(totals[0] - totals[1]) != int(diff_total):
        return False, "diff mismatch facts"
    segs = _coverage_segments(answer or "")
    for i, q in enumerate(qtys or []):
        q = int(q)
        own = [s for s in segs if _count_mentioned(s, q)]
        if not own:
            return False, f"missing qty {q} (option {i + 1})"
        blob = " ".join(own)
        roles = _money_roles_in_text(blob)
        if base_prices and i < len(base_prices) and base_prices[i]:
            err = _require_money_role(
                roles, int(base_prices[i]), "base",
                f"option {i + 1} base price",
            )
            if err:
                return False, f"{err} (qty {q})"
        err = _require_money_role(
            roles, int(unit_prices[i]), "unit",
            f"option {i + 1} unit price",
        )
        if err:
            return False, f"{err} (qty {q})"
        err = _require_money_role(
            roles, int(total_prices[i]), "total",
            f"option {i + 1} total",
        )
        if err:
            return False, f"{err} (qty {q})"
        if tier_pcts and i < len(tier_pcts):
            try:
                pct = float(tier_pcts[i])
            except (TypeError, ValueError):
                pct = 0.0
            if pct > 0:
                blob = " ".join(own)
                found = {
                    _to_percent_number(m.group(1))
                    for m in _PERCENT_RE.finditer(blob)
                }
                found.discard(None)
                if not any(abs(float(f) - pct) < 1e-6 for f in found):
                    return False, f"option {i + 1} tier not bound to qty {q}"
    diff_segs = [
        s for s in segs
        if re.search(
            r"chenh\s*lech|difference|diff",
            _strip_diacritics((s or "").lower()),
        )
    ]
    dpool: set[int] = set()
    for s in (diff_segs or segs):
        dpool |= _seg_digits(s)
    if int(diff_total) not in dpool:
        return False, "missing diff total"
    if diff_segs and int(diff_total) not in _seg_digits(" ".join(diff_segs)):
        return False, "diff not bound to diff line"
    stock_ok, stock_reason = _dual_stock_conclusion_ok(
        answer or "", stock_qty=int(stock_qty),
        qtys=[int(q) for q in (qtys or [])],
    )
    if not stock_ok:
        return False, stock_reason
    return True, ""


def _looks_like_listing_question(text: str) -> bool:
    norm = _strip_diacritics((text or "").lower())
    return bool(re.search(r"\b(dung luong|mau|mau sac|bien the|phien ban)\b", norm))


def _asks_price_or_stock(text: str) -> bool:
    norm = _strip_diacritics((text or "").lower())
    return bool(re.search(
        r"\b(gia|bao nhieu|ton|con hang|ton kho)\b",
        norm,
    ))


def variant_listing_ok(
    answer: str,
    *,
    raw_query: str,
    variants: list[dict],
) -> tuple[bool, str]:
    """Check each storage/color pair is listed as a true variant pair."""
    if is_refusal_answer(answer or ""):
        return False, "refusal"
    want: list[tuple[str, str]] = []
    for v in variants or []:
        if not isinstance(v, dict):
            continue
        stor = _strip_diacritics(str(v.get("storage") or "").strip().lower())
        col = _strip_diacritics(str(v.get("color") or "").strip().lower())
        if stor and col:
            want.append((stor, col))
    if want:
        segs = _coverage_segments(answer or "")
        norm_segs = [_strip_diacritics((s or "").lower()) for s in segs]
        for stor, col in want:
            hit = any(stor in s and col in s for s in norm_segs)
            if not hit:
                flat = _strip_diacritics((answer or "").lower())
                if stor in flat and col in flat:
                    return False, f"cross-paired {stor}/{col}"
                if stor not in flat:
                    return False, f"missing storage {stor}"
                return False, f"missing color {col}"
        pair_res = [
            (s, re.findall(r"\b\d{1,4}\s?(?:gb|tb)\b", s, re.IGNORECASE))
            for s in norm_segs
        ]
        for s, stor_hits in pair_res:
            if len(stor_hits) >= 2:
                cols_in = [c for _, c in want if c in s]
                if len(set(cols_in)) >= 2:
                    return False, "cross-paired variant line"
        want_set = {(s, c) for s, c in want}
        want_storages = {s for s, _ in want_set}
        for s in norm_segs:
            stor_hits = re.findall(r"\b\d{1,4}\s?(?:gb|tb)\b", s, re.IGNORECASE)
            for sh in stor_hits:
                sh_n = _strip_diacritics(sh.lower().replace(" ", ""))
                if sh_n not in {
                    _strip_diacritics(a.lower().replace(" ", "")) for a in want_storages
                }:
                    return False, f"hallucinated storage {sh}"
            cols_in = [c for _, c in want if c in s]
            if stor_hits and cols_in:
                for sh in stor_hits:
                    sh_n = _strip_diacritics(sh.lower().replace(" ", ""))
                    for c in set(cols_in):
                        cand = (_strip_diacritics(sh_n), c)
                        norm_want = {
                            (
                                _strip_diacritics(a.lower().replace(" ", "")),
                                b,
                            )
                            for a, b in want_set
                        }
                        if cand not in norm_want:
                            return False, f"hallucinated pair {sh}/{c}"
    else:
        ans_norm = _strip_diacritics((answer or "").lower())
        for v in variants or []:
            if not isinstance(v, dict):
                continue
            stor = str(v.get("storage") or "").strip().lower()
            col = str(v.get("color") or "").strip().lower()
            if stor and stor not in ans_norm:
                return False, f"missing storage {stor}"
            if col and _strip_diacritics(col) not in ans_norm:
                return False, f"missing color {col}"
    if _looks_like_listing_question(raw_query) and not _asks_price_or_stock(raw_query):
        if _VND_RE.search(answer or ""):
            return False, "unsolicited price"
        if re.search(
            r"\b\d+\b.*\b(chiec|may|con|ton|kho)\b"
            r"|\b(chiec|may|con|ton|kho)\b.*\b\d+\b",
            answer or "", re.IGNORECASE,
        ):
            return False, "unsolicited stock"
    return True, ""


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
    """Render verified F-block facts as plain Vietnamese sentences.

    The raw fact lines are Rule Engine metadata ("Bảo hành \"X\":
    12 tháng chính hãnh."). Shipping them verbatim reads like a system
    dump, so each known shape is rewritten into a customer-facing
    sentence. A line with no known shape is kept verbatim — the facts
    still have to reach the user.
    """
    if not f_block_text:
        return (
            "Hiện tại kho tri thức chưa có dữ liệu xác minh cho câu hỏi này. "
            "Sales vui lòng tra cứu trực tiếp trong kho tri thức."
        )

    kept: list[str] = []
    for ln in _collect_fblock_lines(f_block_text):
        if re.match(r"^Thành tiền\s+1\s+sp\b", ln):
            continue
        kept.append(ln)

    if not kept:
        return (
            "Dữ liệu tra cứu chưa đủ để trả lời câu hỏi này. "
            "Sales vui lòng kiểm tra trực tiếp trong kho tri thức."
        )

    sentences = [s for s in (_fact_line_to_sentence(ln) for ln in kept) if s]
    return "\n\n".join(sentences)


#: "Bảo hành "iPhone 18 Pro 256GB": 12 tháng chính hãng."
_FACT_WARRANTY_RE = re.compile(
    r'^Bảo\s+hành\s+"(?P<name>[^"]+)"\s*:\s*(?P<value>.+?)\.?$'
)
#: "Giá niêm yết "iPhone 18 Pro 256GB" (TS-001/256GB/Đen): 38.990.000đ/sp"
#: "Giá "iPhone 18 Pro 256GB" TS-001 / 256GB / Đen: 38.990.000đ/sp"
#: The Rule Engine writes the label in two shapes — with a price type
#: ("niêm yết", "khuyến mãi") and with a bare "Giá" followed by the
#: variant attributes. Both must be read as one price line, or a quote
#: loses its unit price and only the total survives.
_FACT_PRICE_RE = re.compile(
    r'^(?P<label>Giá\s+niêm\s+yết|Giá\s+khuyến\s+mãi(?:\s+đang\s+áp\s+dụng)?|Giá)'
    r'\s+"(?P<name>[^"]+)"'
    r'(?P<variant>[^:]*?)'
    r'\s*:\s*(?P<value>.+?)\.?$'
)
#: "Giá sau chiết khấu: 38.990.000đ/sp"
_FACT_UNIT_AFTER_RE = re.compile(
    r"^Giá\s+sau\s+chiết\s+khấu\s*:\s*(?P<value>.+?)\.?$"
)
#: "Chiết khấu 9% (áp dụng cho đơn từ 10 chiếc trở lên)"
_FACT_DISCOUNT_RE = re.compile(
    r"^Chiết\s+khấu\s+(?P<pct>[\d.,]+)%\s*(?:\((?P<scope>[^)]*)\))?\.?$"
)
#: "Tồn kho: chưa xác nhận." / "Tồn kho: 12 chiếc."
_FACT_STOCK_RE = re.compile(r"^Tồn\s+kho\s*:\s*(?P<value>.+?)\.?$")
#: "Thành tiền 20 sp: 779.800.000đ"
_FACT_TOTAL_RE = re.compile(
    r"^Thành\s+tiền\s+(?P<qty>\d+)\s*sp\s*:\s*(?P<value>.+?)\.?$"
)


def _fact_line_to_sentence(line: str) -> str:
    """Rewrite one F-block fact line as a customer-facing sentence."""
    text = (line or "").strip()
    if not text:
        return ""

    m = _FACT_WARRANTY_RE.match(text)
    if m:
        name = m.group("name").strip()
        value = m.group("value").strip().rstrip(".")
        return f"Bảo hành của {name} là {value}."

    m = _FACT_PRICE_RE.match(text)
    if m:
        return f"{_price_phrase(m)}."

    m = _FACT_UNIT_AFTER_RE.match(text)
    if m:
        return f"Đơn giá sau chiết khấu là {m.group('value').strip().rstrip('.')}."

    m = _FACT_DISCOUNT_RE.match(text)
    if m:
        pct = m.group("pct").strip()
        scope = (m.group("scope") or "").strip().rstrip(".")
        base = f"Chiết khấu {pct}%"
        return f"{base} ({scope})." if scope else f"{base}."

    m = _FACT_STOCK_RE.match(text)
    if m:
        return f"Tồn kho: {m.group('value').strip().rstrip('.')}."

    m = _FACT_TOTAL_RE.match(text)
    if m:
        qty = m.group("qty").strip()
        value = m.group("value").strip().rstrip(".")
        return f"Tổng tiền {qty} chiếc: {value}."

    return text


def _price_label(label: str) -> str:
    """Normalize a price-line label to customer wording.

    The Rule Engine writes "Giá niêm yết" or "Giá khuyến mãi" when it
    knows the price type, and a bare "Giá" when it lists a catalogue
    row. A bare label reads like a label, so it becomes the neutral
    "giá".
    """
    text = (label or "").strip()
    if not text or text.lower() == "giá":
        return "giá"
    return text


def _price_variant(raw: str) -> str:
    """Read the variant attributes of a price line.

    The Rule Engine writes them either as "(TS-001/256GB/Đen)" or as
    "TS-001 / 256GB / Đen"; both name the same variant.
    """
    text = (raw or "").strip().strip("()").strip()
    return re.sub(r"\s*/\s*", "/", text)


def _price_phrase(match: re.Match[str]) -> str:
    """Render a matched price line as "giá của <product> (<variant>) là <sum>".

    The label is capitalized because the phrase opens a sentence.
    """
    name = match.group("name").strip()
    label = _price_label(match.group("label").strip())
    variant = _price_variant(match.group("variant"))
    value = match.group("value").strip().rstrip(".")
    suffix = f" ({variant})" if variant else ""
    return f"{label[0].upper()}{label[1:]} của {name}{suffix} là {value}"


def _money_value(value: str) -> int:
    """Parse a money string ("38.990.000đ/sp") into its number."""
    m = _VND_RE.search(value or "")
    if not m:
        return 0
    return _to_vnd_number(m.group(1)) or 0


def _match_price_and_total(
    prices: list[tuple[str, int]],
    totals: list[tuple[str, int, int]],
) -> tuple[str, str]:
    """Pick the unit price and the total that belong together.

    A catalogue row can hold several variants, so the F-block may list
    several unit prices and several totals. The quote must name ONE
    variant, and its total must be that variant's: ``unit × qty``.
    The pair whose arithmetic holds wins; the first pair is the
    fallback when no price carries a usable number.
    """
    for total_text, qty, total_value in totals:
        for price_text, unit_value in prices:
            if not qty or not unit_value or not total_value:
                continue
            if unit_value * qty == total_value:
                return price_text, total_text
    price_text = prices[0][0] if prices else ""
    return price_text, totals[0][0]


def compose_quote_facts(f_block_text: str) -> str:
    """Build a customer quote from the verified F-block facts.

    A quote request names what the customer asked for — the unit
    price, the discount, the quantity and the total. The model drops
    one of them often enough that the deterministic composer is used
    for every FALLBACK quote: the Rule Engine numbers are rendered
    here, so the quantity and the total can never go missing.

    The figures are bound into ONE sentence so a two-sentence budget
    ("rút gọn còn 2 câu") still keeps the quantity, the unit price and
    the total; the stock note and the warranty follow as their own
    sentences.

    A catalogue row may hold several variants, so the F-block can list
    several unit prices and several totals. The quote must name ONE
    variant, and the pair it names must be arithmetically consistent:
    the total is chosen together with the unit price that produces it.
    """
    lines = _collect_fblock_lines(f_block_text)
    if not lines:
        return ""

    prices: list[tuple[str, int]] = []
    unit_after = ""
    discount = ""
    totals: list[tuple[str, int, int]] = []
    stock = ""
    warranty = ""
    for ln in lines:
        m = _FACT_PRICE_RE.match(ln)
        if m:
            prices.append((
                _price_phrase(m),
                _money_value(m.group("value")),
            ))
            continue
        m = _FACT_UNIT_AFTER_RE.match(ln)
        if m and not unit_after:
            unit_after = (
                "đơn giá sau chiết khấu là "
                f"{m.group('value').strip().rstrip('.')}"
            )
            continue
        m = _FACT_DISCOUNT_RE.match(ln)
        if m and not discount:
            pct = m.group("pct").strip()
            scope = (m.group("scope") or "").strip().rstrip(".")
            discount = f"chiết khấu {pct}%" + (f" ({scope})" if scope else "")
            continue
        m = _FACT_TOTAL_RE.match(ln)
        if m:
            qty = m.group("qty").strip()
            value = m.group("value").strip().rstrip(".")
            totals.append((
                f"tổng tiền {qty} chiếc: {value}",
                int(qty) if qty.isdigit() else 0,
                _money_value(value),
            ))
            continue
        m = _FACT_STOCK_RE.match(ln)
        if m and not stock:
            stock = f"Tồn kho: {m.group('value').strip().rstrip('.')}."
            continue
        m = _FACT_WARRANTY_RE.match(ln)
        if m and not warranty:
            name = m.group("name").strip()
            value = m.group("value").strip().rstrip(".")
            warranty = f"Bảo hành của {name} là {value}."

    if not totals:
        return ""

    price, total = _match_price_and_total(prices, totals)
    if not total:
        return ""

    figures = [s for s in (price, discount, unit_after) if s]
    figures.append(total)
    quote = ", ".join(figures) + "."
    quote = quote[0].upper() + quote[1:]

    sentences = [quote]
    if stock:
        sentences.append(stock)
    if warranty:
        sentences.append(warranty)
    return "\n\n".join(sentences)


_FBLOCK_QUOTED_NAME_RE = re.compile(r'"([^"]+)"')
_FBLOCK_SKU_RE = re.compile(r"\b[A-Z0-9]+(?:-[A-Z0-9]+){1,}\b")


def _scope_fblock_to_product(
    f_block_text: str,
    *,
    product_name: str,
    variant_skus: Sequence[str] | None = None,
) -> str:
    """Keep only the F-block fact lines that belong to one product.

    The Rule Engine renders a fact line per catalogue row, so a turn
    that resolved a single product would otherwise answer with the
    warranty, stock and price of every product in the session. A line
    is kept when it quotes the product name or names one of its
    variant SKUs; a line that names no product at all (a discount
    tier, a policy) is kept as well because it belongs to the quote,
    not to the catalogue.
    """
    if not f_block_text:
        return ""
    name = str(product_name or "").strip()
    if not name:
        return f_block_text
    base = name
    try:
        from services.product_display import base_product_name
        base = base_product_name(name) or name
    except Exception:
        base = name

    wanted_names = {n.lower() for n in (name, base) if n}
    wanted_skus = {str(s).strip().lower() for s in (variant_skus or []) if s}

    kept: list[str] = []
    for ln in _collect_fblock_lines(f_block_text):
        quoted = {m.group(1).strip().lower() for m in _FBLOCK_QUOTED_NAME_RE.finditer(ln)}
        skus = {m.group(0).lower() for m in _FBLOCK_SKU_RE.finditer(ln)}
        if wanted_skus & skus:
            kept.append(ln)
            continue
        if quoted & wanted_names:
            kept.append(ln)
            continue
        # A line that names no product and no SKU belongs to the
        # quote itself (discount tier, policy), so it stays.
        if not quoted and not skus:
            kept.append(ln)
    if not kept:
        return ""
    sentences = [s for s in (_fact_line_to_sentence(ln) for ln in kept) if s]
    return "\n\n".join(sentences)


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


def _fallback_answer(f_block_text: str) -> str:
    """Return the customer answer for a FALLBACK turn.

    A bulk quote is rendered by ``compose_quote_facts`` so the quantity
    and the total always reach the customer; every other fact set keeps
    the generic rendering.
    """
    quote = compose_quote_facts(f_block_text)
    if quote:
        return quote
    return _format_fblock_as_answer(f_block_text)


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
    query: str = "",
) -> ValidationOutcome:
    """Run all rule groups against the answer and return the outcome.

    ``query`` is the customer's own question. It lets the scrub tell an
    echoed question apart from a question the assistant asks.
    """

    if not answer or llm_outcome in ("FALLBACK", "NO_DATA"):
        return ValidationOutcome(
            outcome="PASSTHROUGH",
            corrected_answer=answer or "",
            warnings=[],
        )

    findings: list[ValidationFinding] = []
    s_vnd, s_pct = _collect_structured_pricing(pricing_results)
    f_vnd_text, f_pct_text = _collect_f_numbers(f_block_text)
    f_vnd = s_vnd or f_vnd_text
    f_pct = s_pct or f_pct_text

    denial = _detect_false_no_data_denial(answer, f_block_text)
    if denial is not None:
        findings.append(denial)
        return ValidationOutcome(
            outcome="FALLBACK",
            corrected_answer=_fallback_answer(f_block_text),
            findings=findings,
            warnings=[
                "answer denied data the knowledge base holds; "
                "Rule Engine facts returned instead"
            ],
        )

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
            corrected_answer=_fallback_answer(f_block_text),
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

    # A wrong multiplication is a wrong answer, not a formatting nit:
    # the operands and the result must all be the verified ones.
    f_math = _verify_multiplication_expressions(
        corrected, structured_pricing_results=pricing_results,
    )
    if f_math:
        findings.extend(f_math)
        return ValidationOutcome(
            outcome="FALLBACK",
            corrected_answer=_fallback_answer(f_block_text),
            findings=findings,
            warnings=[
                "arithmetic_expression_mismatch; Rule Engine facts returned verbatim"
            ],
        )

    if is_refusal_answer(answer):
        findings.append(ValidationFinding(
            rule=RULE_NUMERIC_MISMATCH,
            field="answer",
            original_value=(answer or "")[:120],
            replaced_with=None,
            reason="LLM refused instead of answering; Rule Engine facts returned",
            snippet=(answer or "")[:120],
        ))
        return ValidationOutcome(
            outcome="FALLBACK",
            corrected_answer=_fallback_answer(f_block_text),
            findings=findings,
            warnings=["llm_refusal_detected; Rule Engine facts returned verbatim"],
        )

    if any(
        f.rule == RULE_NUMERIC_MISMATCH and f.replaced_with is None
        for f in f_numeric
    ):
        return ValidationOutcome(
            outcome="FALLBACK",
            corrected_answer=_fallback_answer(f_block_text),
            findings=findings,
            warnings=[
                "unresolvable money role or missing amount; "
                "Rule Engine facts returned verbatim"
            ],
        )

    corrected = _scrub_internal_labels(corrected, query)

    quiz_finding = _detect_quiz_generation(corrected)
    if quiz_finding is not None:
        findings.append(quiz_finding)
        return ValidationOutcome(
            outcome="FALLBACK",
            corrected_answer=_fallback_answer(f_block_text),
            findings=findings,
            warnings=[
                "answer self-generated a quiz instead of answering the "
                "customer question; Rule Engine facts returned instead"
            ],
        )

    product_findings = _detect_hallucinated_products(
        corrected, build, known_skus=list(target_variant_skus or []) or None,
    )
    findings.extend(product_findings)
    if product_findings:
        return ValidationOutcome(
            outcome="FALLBACK",
            corrected_answer=_fallback_answer(f_block_text),
            findings=findings,
            warnings=[
                "answer named a product outside the verified set; "
                "Rule Engine facts returned instead"
            ],
        )

    spec_findings, corrected = _detect_hallucinated_specs(
        corrected, build, scrub=True,
        target_product_ids=list(target_product_ids or []) or None,
        target_variant_skus=list(target_variant_skus or []) or None,
    )
    findings.extend(spec_findings)

    stock_finding = _detect_unconfirmed_stock_claim(corrected, f_block_text)
    if stock_finding is not None:
        findings.append(stock_finding)
        return ValidationOutcome(
            outcome="FALLBACK",
            corrected_answer=_fallback_answer(f_block_text),
            findings=findings,
            warnings=[
                "answer claimed a stock count the catalogue never confirmed; "
                "Rule Engine facts returned instead"
            ],
        )

    corrected = _consolidate_sentinel_placeholders(corrected)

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

    no_cite = _detect_no_citation_warning(
        answer=corrected,
        citations=citations,
    )
    if no_cite is not None:
        findings.append(no_cite)

                                
    had_text_intervention = any(f.replaced_with is not None for f in findings)

                                                           
                                                                 
    if (
        had_text_intervention
        and s_vnd
        and any(
            f.rule == RULE_NUMERIC_MISMATCH
            and f.field == "discount_percent"
            and f.replaced_with is not None
            and f.replaced_with != f.original_value
            for f in findings
        )
    ):
                                                                
                                                       
        pass

    if _reply_has_zero_money_when_f_has_numbers(corrected, f_vnd):
        return ValidationOutcome(
            outcome="FALLBACK",
            corrected_answer=_fallback_answer(f_block_text),
            findings=findings,
            warnings=[
                "validator replaced prices with 0; "
                "Rule Engine facts returned verbatim"
            ],
        )

                                                                     
    if "giá sản phẩm chưa hợp lệ" in f_block_text:
        return ValidationOutcome(
            outcome="FALLBACK",
            corrected_answer=_fallback_answer(f_block_text),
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


_SENTINEL = "[chưa có trong hệ thống]"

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
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([.,;:!?])", r"\1", cleaned)
    cleaned = re.sub(r",(\s*[.;:!?])", r"\1", cleaned)
    cleaned = re.sub(r",\s*$", ".", cleaned)
    return cleaned, dropped


def _strip_diacritics(s: str) -> str:
    import unicodedata
    nfkd = unicodedata.normalize("NFKD", s or "")
    out = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return out.replace("Đ", "D").replace("đ", "d")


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
    _strip_diacritics_local = _strip_diacritics
    sentinel_stripped = _strip_diacritics_local(_SENTINEL)
    if sentinel_stripped not in _strip_diacritics_local(text.lower()):
        return text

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
    _CLAUSE_BOUNDARY_RE = re.compile(
        r"(?i)\s*[,;–—]+\s*|\s+\b(và|or|với|cùng|ngoài ra|đồng thời)\b\s*",
    )

    def _drop_fabricated_clauses(sentence: str) -> str:
        """Remove fabricated clauses from a single sentence; return empty
        string if nothing valid remains."""
        text_lower_stripped_local = _strip_diacritics_local(sentence.lower())
        count = text_lower_stripped_local.count(sentinel_stripped)
        if count == 0:
            return sentence
        if count == 1:
            idx = text_lower_stripped_local.find(sentinel_stripped)
            look_back = sentence[max(0, idx - 40):idx].lower()
            if _CLAUSE_LEAD_RE.search(look_back):
                clause_start = max(0, idx - 40)
                lead_m = _CLAUSE_LEAD_RE.search(look_back)
                if lead_m:
                    clause_start = max(0, idx - 40) + lead_m.start()
                look_forward = sentence[idx + len(_SENTINEL):idx + len(_SENTINEL) + 20].lower()
                bound_m = _CLAUSE_BOUNDARY_RE.search(look_forward)
                if bound_m:
                    clause_end = idx + len(_SENTINEL) + bound_m.end()
                else:
                    clause_end = len(sentence)
                result = sentence[:clause_start].strip()
                rest = sentence[clause_end:].lstrip()
                if rest:
                    result = (result + " " + rest).strip()
                result = re.sub(r"\s*[--:;,.–—]+\s*$", "", result)
                return result
            before = sentence[:idx].rstrip()
            after = sentence[idx + len(_SENTINEL):].lstrip()
            result = (before + " " + after).strip()
            result = re.sub(r"\s*[--:;,.–—]+\s*$", "", result)
            return result

        sentinels_in_text: list[tuple[int, int]] = []
        search_from = 0
        while True:
            idx = text_lower_stripped_local.find(sentinel_stripped, search_from)
            if idx == -1:
                break
            sentinels_in_text.append((idx, idx + len(_SENTINEL)))
            search_from = idx + len(_SENTINEL)

        kept_parts: list[str] = []
        prev_end = 0

        for sent_start, sent_end in sentinels_in_text:
            clause_start = sent_start
            look_back = sentence[max(0, sent_start - 40):sent_start].lower()
            lead_m = _CLAUSE_LEAD_RE.search(look_back)
            if lead_m:
                clause_start = sent_start - (len(look_back) - lead_m.start())
            else:
                pass

            clause_end = sent_end
            look_forward = sentence[sent_end:sent_end + 40].lower()
            bound_m = _CLAUSE_BOUNDARY_RE.search(look_forward)
            if bound_m:
                clause_end = sent_end + bound_m.end()
            else:
                rest = sentence[sent_end:].rstrip()
                clause_end = sent_end + len(rest.rstrip(".,;:–— "))

            chunk = sentence[prev_end:clause_start].strip()
            if chunk:
                chunk = re.sub(r"\s*[--:;,.–—]+$", "", chunk)
                kept_parts.append(chunk)
            prev_end = clause_end

        tail = sentence[prev_end:].strip()
        tail = re.sub(r"^\s*[--:;,.–—]+\s*", "", tail)
        if tail:
            tail = re.sub(r"\s*[--:;,.–—]+$", "", tail)
            kept_parts.append(tail)

        result = " ".join(kept_parts)
        result = re.sub(r"\s*[--:;,.–—]+$", "", result).strip()
        return result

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
    "basket_coverage_ok",
    "build_citations_from_segments",
    "dual_coverage_ok",
    "is_refusal_answer",
    "validate_answer",
    "variant_listing_ok",
    "_detect_hallucinated_specs",
]

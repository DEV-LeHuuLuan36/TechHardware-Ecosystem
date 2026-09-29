"""T3.1 — GIAI ĐOẠN 5: Layout(C).

Composes the final prompt string according to §7.3.2 of the design
doc:

    ┌─ ĐẦU — TĨNH, cache được ──────────────────┐
    │ System prompt + ràng buộc chống bịa       │
    │ D — Các đoạn tài liệu, THEO THỨ TỰ GỐC    │
    │ R — Bảng thông số sản phẩm liên quan      │
    ├─ CUỐI — ĐỘNG, mỗi truy vấn một khác ──────┤
    │ P — Chính sách đang hiệu lực              │
    │ F — Sự kiện đã tính (tương thích, giá,    │
    │     chiết khấu)                           │
    │ Nhắc lại ràng buộc + câu hỏi q            │
    └───────────────────────────────────────────┘

Static sections (D, R) come first so the LLM's KV cache can be reused
across queries. Dynamic sections (P, F, q) come last so they're
adjacent to the question — the strongest retrieval position.

The function returns the prompt string AND a parallel list of
``SegmentMeta`` records that downstream stages (pinning) need to
record traceability (BR-10).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, List

from services.context_assembly.collector import PolicyVersion, ProductRecord
from services.context_assembly.dos_rag import DocSegment

if TYPE_CHECKING:  # pragma: no cover - import-cycle guard
    # ``budgeter`` imports :data:`SYSTEM_PROMPT` from this module so it
    # can deduct the system half out of ``B_EFF`` *before* it picks a
    # single D segment. A module-level import here would be circular.
    # ``BuildPlan`` is only ever used as an annotation on
    # :func:`compose`, and ``from __future__ import annotations`` makes
    # the forward reference safe at runtime, so a TYPE_CHECKING-only
    # import is enough and costs nothing.
    from services.context_assembly.budgeter import BuildPlan


@dataclass
class SegmentMeta:
    """One entry in the segments list of a ContextBuild."""

    source_type: str      # "doc" | "product" | "policy" | "fact"
    source_id: str
    version_no: int | None
    original_order_index: int
    token_count: int
    title: str | None = None
    bm25_score: float | None = None
    #: Verbatim text rendered into the prompt for this segment. Used by
    #: the API layer (assistant.py) to populate the citation ``excerpt``
    #: field so the FE CitationPanel can show the source snippet when a
    #: user clicks a citation. Not stored on the ContextBuild document;
    #: the prompt string itself is the canonical record.
    text: str | None = None
    #: T4.3-fix — parsed specs for product segments so the BR-09
    #: post-validator (services.answer_validator) can substitute
    #: fabricated specs with the REAL values from the DB instead of
    #: the generic ``[chưa có trong hệ thống]`` sentinel. The text-
    #: only R-block fallback (``_parse_specs_from_r_text``) is kept
    #: as a safety net.
    specs: List[dict] | None = None
    #: T4.3-regression — variants[] lives here so the validator can
    #: ground storage / color / region attributes that the data model
    #: stores on ``variants[]`` rather than ``specs[]``. ``None`` for
    #: non-product segments.
    variants: List[dict] | None = None


#: Hard guard string repeated at the END of the prompt — closest to
#: the question, where retrieval is strongest. Required by the design
#: doc to combat hallucination.
#:
#: T5.6 (giọng niềm nở) — a ``[GIỌNG]`` voice block is prepended to the
#: guard. Ordering is deliberate and load-bearing: the anti-fabrication
#: rules MUST stay the LAST thing before ``=== CÂU HỎI ===`` so they sit
#: exactly where they were before the tone change.
#:
#: T5.10 — banned-openers list extended with the two natural-language
#: phrasings the Sales copilot has been reaching for in 512GB tests
#: ("Để tính giá...", "ta cần xem xét..."). They are not wrong, they are
#: just SO dry that the whole answer feels like an audit log instead of
#: a friendly consultation, and they showed up because the brief asked
#: for "warm, conversational" without naming the catch-phrases to avoid.
#: Naming the phrasing verbatim at this level (a wanted-example plus a
#: banned list) is the same pattern that already pinned the T5.6
#: regressions out of the prompt.
#:
#: LENGTH BUDGET (the brief's hard rule: the total must not grow). Both
#: blocks were rewritten to de-duplicate — the numeric-pinning rule moved
#: out of the guard, and every clause is now a fragment instead of a full
#: sentence. Measured with the real Llama BPE (:mod:`core.tokenizer`) this
#: tail is 160 tokens vs 253 before the tone change: the guidance is
#: free, it is paid for by deleting redundancy. Characters are the wrong
#: currency; tokens are what costs Sales wait time (NFR-10).
#:
#: The banned openers are named VERBATIM ("Câu hỏi của bạn...",
#: "Cảm ơn...", "Hy vọng...") because all three appeared in live runs
#: while only a soft "mở đầu vui vẻ" was in the prompt — the local model
#: ignored the soft rule every time. A wanted example is given alongside
#: so the model has something to imitate, not just something to avoid.
#: "không lặp cụm từ" was added after the first system-role run opened
#: with "Để tính giúp ngay ạ!" and then reused "Để tính" four more times
#: — correct tone, still padded, and padding is NFR-10 latency.
_ANTI_HALLUCINATION_TAIL = (
    "[GIỌNG]\n"
    "- Mở đầu 1 câu vui ngắn, ví dụ 'để tính giúp ngay ạ' (≤1 emoji); "
    "KHÔNG mở 'Câu hỏi của bạn…', 'Cảm ơn…', 'Hy vọng…', 'Để tính giá…', 'ta cần xem xét…', 'Để em kiểm tra…'.\n"
    "- Không lặp câu hỏi/kết luận/cụm từ; không khen quá mức.\n"
    "[RÀNG BUỘC BẮT BUỘC]\n"
    "- CHỈ dùng số/tên SP trong C; KHÔNG tự bịa giá, chiết khấu, thông số.\n"
    "- Giá/chiết khấu/bảo hành/tương thích giữ nguyên, khớp khối F.\n"
    "- Thiếu dữ liệu: 'Hiện chưa có dữ liệu trong cơ sở tri thức.'\n"
)

#: Section headers that delimit the instruction half of a composed
#: prompt. :func:`split_system_and_prompt` cuts on the first one and
#: verifies the second is present.
_GUARD_HEADER = "=== RÀNG BUỘC ==="
_QUESTION_MARKER = "=== CÂU HỎI ==="


def _render_D(segments: List[DocSegment]) -> tuple[str, List[SegmentMeta]]:
    """Render the D block (documents) plus its metadata.

    Segments are kept in their current order (FULL_CONTEXT: original
    order; DOS_RAG: BM25-selected then reordered by original_order_index).
    """
    if not segments:
        return "", []
    parts = ["=== TÀI LIỆU (D) ==="]
    metas: List[SegmentMeta] = []
    oi = 0
    for seg in segments:
        oi += 1
        title = seg.title or "(không tiêu đề)"
        parts.append(f"[#{oi}] {title} (v{seg.version_no})\n{seg.text}\n")
        metas.append(SegmentMeta(
            source_type="doc",
            source_id=seg.doc_id or seg.version_id,
            version_no=seg.version_no,
            original_order_index=oi,
            token_count=seg.token_count,
            title=title,
            bm25_score=seg.bm25_score or None,
            text=seg.text,
        ))
    return "\n".join(parts), metas


def _render_R(records: List[ProductRecord]) -> tuple[str, List[SegmentMeta]]:
    """Render the R block (products).

    T4.3-fix — also attach the parsed ``specs`` list onto each
    SegmentMeta so the BR-09 post-validator can substitute fabricated
    specs with the real values from the DB (A14 Bionic → A19 Pro,
    128GB → 256GB / 512GB, ...). The text blob in ``rec.body`` is the
    safety-net path for cases where the structured attribute is empty.
    """
    if not records:
        return "", []
    parts = ["=== BẢNG SẢN PHẨM (R) ==="]
    metas: List[SegmentMeta] = []
    oi = 0
    for rec in records:
        oi += 1
        parts.append(rec.body)
        metas.append(SegmentMeta(
            source_type="product",
            source_id=rec.product_id,
            version_no=None,  # products don't carry version_no
            original_order_index=oi,
            token_count=rec.token_count,
            title=rec.name,
            text=rec.body,
            specs=list(rec.specs or []),
            variants=list(rec.variants or []),
        ))
    return "\n".join(parts), metas


def _render_P(records: List[PolicyVersion]) -> tuple[str, List[SegmentMeta]]:
    """Render the P block (policies)."""
    if not records:
        return "", []
    parts = ["=== CHÍNH SÁCH ĐANG HIỆU LỰC (P) ==="]
    metas: List[SegmentMeta] = []
    oi = 0
    for rec in records:
        oi += 1
        parts.append(rec.body)
        metas.append(SegmentMeta(
            source_type="policy",
            source_id=rec.policy_id,
            version_no=rec.version_no,
            original_order_index=oi,
            token_count=rec.token_count,
            title=rec.title,
        ))
    return "\n".join(parts), metas


def _render_F(F: str) -> tuple[str, List[SegmentMeta]]:
    """Render the F block (Rule-Engine facts). One segment for the whole block."""
    if not F or not F.strip():
        return "", []
    # The F text from `render_facts()` already starts with the
    # ``[SỰ KIỆN ĐÃ XÁC MINH — nguồn: snapshot vN]`` header — we
    # don't double-prefix it here. Just emit it verbatim.
    return F, [SegmentMeta(
        source_type="fact",
        source_id="rule_engine_facts",
        version_no=None,
        original_order_index=1,
        token_count=0,  # filled by caller via pinning if needed
        title="F-block (Rule Engine output)",
    )]


def compose(
    plan: "BuildPlan",
    *,
    query: str,
    F_token_count: int = 0,
) -> tuple[str, List[SegmentMeta]]:
    """Compose the final prompt string and segment metadata list.

    Layout (per §7.3.2):
        [HEADER] snapshot=…  mode=…
        === TÀI LIỆU (D) ===
        === BẢNG SẢN PHẨM (R) ===
        === CHÍNH SÁCH (P) ===
        === SỰ KIỆN ĐÃ XÁC MINH (F) ===
        === RÀNG BUỘC ===
        === CÂU HỎI ===
        q

    Returns ``(C, segments)``. The caller (pinning) attaches the
    segment ``original_order_index`` values to the final ContextBuild.
    """
    header = (
        f"[CONTEXT BUILD — snapshot_version={plan.snapshot_version}  "
        f"mode={plan.mode}  B_eff={plan.B_eff}]"
    )

    D_text, D_metas = _render_D(plan.D_segments)
    R_text, R_metas = _render_R(plan.R)
    P_text, P_metas = _render_P(plan.P)
    F_text, F_metas = _render_F(plan.F)
    # Fill F's token_count using the budgeter's count.
    if F_metas:
        F_metas[0].token_count = plan.F_tokens if plan.F_tokens else F_token_count

    # Re-number across sections so original_order_index is monotonic
    # in the final prompt (this is what TN-03 records).
    metas: List[SegmentMeta] = []
    oi = 0
    sections: List[tuple[str, str]] = []  # (label, text)
    if D_text:
        sections.append(("D", D_text))
    if R_text:
        sections.append(("R", R_text))
    for m in D_metas + R_metas:
        oi += 1
        m.original_order_index = oi
        metas.append(m)

    # Dynamic tail.
    if P_text:
        sections.append(("P", P_text))
    for m in P_metas:
        oi += 1
        m.original_order_index = oi
        metas.append(m)
    if F_text:
        sections.append(("F", F_text))
    for m in F_metas:
        oi += 1
        m.original_order_index = oi
        metas.append(m)

    body = "\n\n".join(text for _, text in sections)
    prompt = "\n".join([
        header,
        body,
        _GUARD_HEADER,
        _ANTI_HALLUCINATION_TAIL.strip(),
        _QUESTION_MARKER,
        query.strip(),
    ]).strip()

    return prompt, metas


def split_system_and_prompt(prompt: str) -> tuple[str, str]:
    """Split a composed prompt into (system rules, user content).

    T5.6 regression fix. The voice block and the anti-fabrication guard
    were riding inside the *user* message, and the local 8B model treated
    them as quoted material to analyse rather than as instructions to
    follow: it opened with "Câu hỏi của bạn ...", echoed the question
    back, and closed with "Hy vọng thông tin này sẽ giúp bạn!" — every
    one of those patterns explicitly banned in the rules it had just been
    given. Rules delivered as a ``system`` message are obeyed; the same
    text inside the user turn is not.

    The split point is the ``=== RÀNG BUỘC ===`` header. The instruction
    half runs from there up to (but excluding) ``=== CÂU HỎI ===``; the
    question goes back into the user turn, right after the data, so the
    final message the model reads is still "facts, then the question".

    The retrieved data stays in the user turn on purpose: that ordering
    is what gives the Rule-Engine facts (block F) the strongest
    retrieval position, right next to the question. Moving D/R/P/F into
    the system turn would demote them and risk the fabrication guards
    that BR-09 depends on.

    If either header is missing — a prompt composed by something other
    than :func:`compose` — the whole string is returned as user content
    with an empty system half, so callers degrade instead of raising or
    silently answering a different question.
    """
    idx = prompt.find(_GUARD_HEADER)
    if idx == -1:
        return "", prompt

    q_idx = prompt.find(_QUESTION_MARKER, idx)
    if q_idx == -1:
        # Malformed tail — splitting here would strand the question in
        # the system turn, so keep everything as data instead.
        return "", prompt

    system_part = prompt[idx:q_idx].strip()
    question = prompt[q_idx + len(_QUESTION_MARKER):].strip()
    data_part = prompt[:idx].rstrip()

    # The question must not be empty: an empty user turn with a bare
    # system prompt would make the gateway send no messages at all.
    user_part = f"{data_part}\n\n{_QUESTION_MARKER}\n{question}"
    return system_part, user_part


#: T5.7 — the constant system half, in isolation from any prompt.
#:
#: ``split_system_and_prompt`` extracts this exact text from every
#: composed prompt (it is the ``=== RÀNG BUỘC ===`` … up-to-the-
#: question slice). The budgeter deducts its cost from ``B_EFF`` before
#: it selects a single D segment, so the two can never drift apart:
#: both read this one definition. If the tail is ever rewritten, the
#: budget moves with it automatically.
#:
#: Measured cost: 174 tokens (real Llama-3.1 BPE). It is a fixed cost
#: per request, not per segment, which is exactly why it has to be
#: subtracted up front — the old code folded it into a synthetic
#: placeholder estimate and so could not prove the subtraction
#: happened before selection.
SYSTEM_PROMPT = (
    _GUARD_HEADER
    + "\n"
    + _ANTI_HALLUCINATION_TAIL.strip()
)


def split_and_count(prompt: str) -> tuple[str, str, int, int, int]:
    """Split ``prompt`` and tokenise both halves with the real BPE.

    Returns ``(system, user, n_system, n_user, n_total)`` where
    ``n_total = n_system + n_user``.

    T5.7. The pinned ``tokens_used`` used to be ``count(C)`` — the
    token count of the *joined* blob. But the gateway never sends
    ``C``: it sends ``system`` and ``user`` as two chat messages, and
    Ollama's ``prompt_eval_count`` is the sum of the two. Measuring
    the joiner string instead of the wire format happens to land within
    ±1 token on every case measured, which is close enough to look
    right and too loose to be *provably* right: ``count(C)`` is an
    approximation of the wire cost, never a measurement of it.

    The BR-11 invariant is stated over the wire, so it has to be
    measured there. Both halves are counted separately and summed.

    Empty system text degrades to ``n_system = 0`` (the NO_DATA path
    never composes a guard block), and the sum is still well-defined.
    """
    from core.local_tokenizer import LocalLlamaTokenizer

    system, user = split_system_and_prompt(prompt)
    n_system = LocalLlamaTokenizer.count(system) if system else 0
    n_user = LocalLlamaTokenizer.count(user) if user else 0
    return system, user, n_system, n_user, n_system + n_user


__all__ = [
    "SYSTEM_PROMPT",
    "SegmentMeta",
    "compose",
    "split_and_count",
    "split_system_and_prompt",
]

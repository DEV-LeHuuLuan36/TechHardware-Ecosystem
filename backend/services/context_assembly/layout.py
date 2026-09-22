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
from typing import List

from services.context_assembly.budgeter import BuildPlan
from services.context_assembly.collector import PolicyVersion, ProductRecord
from services.context_assembly.dos_rag import DocSegment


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
_ANTI_HALLUCINATION_TAIL = (
    "[RÀNG BUỘC BẮT BUỘC]\n"
    "- CHỈ sử dụng số liệu và tên sản phẩm xuất hiện trong C.\n"
    "- KHÔNG tự bịa giá, chiết khấu, hoặc thông số.\n"
    "- Mọi con số tiền/chiết khấu phải khớp khối F ở trên.\n"
    "- Nếu thông tin không có, trả lời: 'Hiện chưa có dữ liệu trong cơ sở tri thức.'\n"
)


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
    plan: BuildPlan,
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
        "=== RÀNG BUỘC ===",
        _ANTI_HALLUCINATION_TAIL.strip(),
        "=== CÂU HỎI ===",
        query.strip(),
    ]).strip()

    return prompt, metas


__all__ = ["compose", "SegmentMeta"]

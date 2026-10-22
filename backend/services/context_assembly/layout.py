


from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, List

from services.context_assembly.collector import PolicyVersion, ProductRecord
from services.context_assembly.dos_rag import DocSegment

if TYPE_CHECKING:  # pragma: no cover - import-cycle guard
                                                                       
                                                                     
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
                                                                
    #: post-validator (services.answer_validator) can substitute
    #: fabricated specs with the REAL values from the DB instead of
                                                                   
    #: only R-block fallback (``_parse_specs_from_r_text``) is kept
    #: as a safety net.
    specs: List[dict] | None = None
                                                                   
    #: ground storage / color / region attributes that the data model
    #: stores on ``variants[]`` rather than ``specs[]``. ``None`` for
    #: non-product segments.
    variants: List[dict] | None = None

    #: The SKU of the specific variant that was priced in the F-block
    #: for this product. Used by the spec validator to scope spec
    #: facts strictly to the correct variant (e.g. AirPods 4 no-ANC vs
    #: AirPods 4 ANC — different specs, different SKU).
    #: Populated in ``layout._render_R`` from the build plan's
    #: F_pricing_results. ``None`` for non-product segments.
    variant_sku: str | None = None


#: Hard guard string repeated at the END of the prompt — closest to
#: the question, where retrieval is strongest. Required by the design
#: doc to combat hallucination.
#:
                                                       
#:
                                                          
                                                                       
#: runs kept drifting toward those openers (the model still opened with
                                                                 
                                                                    
#: its tokens. Drop the bans and give the model ONE concrete wanted
                                                                       
                                                                         
#:
#: Ordering stays load-bearing: voice block first, guard second,
#: question last. The anti-fabrication rules still MUST be the LAST
                                                                  
#: Anti-hallucination tail. The previous version banned many
#: opener phrases; the LLM still echoed them. The fix is to
#: rewrite the contract from the perspective of "you are the
#: assistant speaking directly to a customer" instead of
#: "follow these rules". This tail runs at the END of the
#: prompt (right next to the question) where retrieval is
#: strongest, so the model sees it last.
_ANTI_HALLUCINATION_TAIL = (
    "[GIỌNG]\n"
    "- Mở đầu ngắn và tự nhiên, không cần câu chào lịch sự kiểu 'Dạ, em tính nhanh cho anh/chị nhé!'. Với yêu cầu viết bài/báo giá, hãy mở đầu thẳng bằng tên sản phẩm (≤1 emoji ở câu mở đầu).\n"
    "- Trả lời trực tiếp, không lặp lại câu hỏi của khách.\n"
    "- KHÔNG lặp lại nguyên văn một giá trị thông số đã nêu: nếu bảng ghi '6.83\" AMOLED 120Hz' thì viết 'màn hình AMOLED 120Hz', không viết 'màn hình AMOLED 6.83\" AMOLED 120Hz'.\n"
    "- KHÔNG suy ra thời gian sạc, dung lượng thực tế hay số km từ công suất sạc (ví dụ không được viết 'sạc đầy trong 30 phút' khi dữ liệu chỉ có 'sạc nhanh 45W'); chỉ nêu đúng con số có sẵn.\n"
    "- Không lặp cụm từ; không khen quá mức.\n"
    "[RÀNG BUỘC BẮT BUỘC]\n"
    "- Bạn đang nói chuyện trực tiếp với khách hàng, KHÔNG phải hướng dẫn nhân viên tư vấn và KHÔNG trình diễn cách bạn suy luận.\n"
    "- CHỈ dùng số liệu và tên sản phẩm có trong phần dữ liệu phía trên; KHÔNG tự bịa giá, chiết khấu, thông số, thời gian bảo hành.\n"
    "- CHỈ nêu kết quả (giá niêm yết hoặc giá khuyến mãi đang áp dụng, chiết khấu, giá sau chiết khấu, thành tiền, thời gian bảo hành) với đúng tên loại giá đã có trong dữ liệu; KHỐNG trình bày công thức hay phép tính.\n"
    "- Giữ nguyên tên sản phẩm đúng như trong dữ liệu (HONOR 600, iPhone 18 Pro Max, OPPO Find X9 Ultra 512GB, Magic V5...). KHÔNG tự sửa đời máy, KHÔNG đổi tên sản phẩm để khớp câu hỏi.\n"
    "- Nếu dữ liệu không có sản phẩm khách hỏi, nói rõ: 'Hiện chưa có dữ liệu về sản phẩm này trong cơ sở tri thức'.\n"
    "- Khi nói giá, dùng định dạng '16.190.000đ' (có chữ 'đ' ở cuối, KHÔNG ghi kèm 'sp', 'đ/sp', 'đ/máy' trừ khi khách yêu cầu). Ốp, sạc, cáp gọi là 'chiếc' chứ không gọi là 'máy'.\n"
    "- KHÔNG để lộ nhãn nội bộ: KHÔNG viết 'BẢNG SẢN PHẨM (R)', 'TÀI LIỆU (D)', 'CHÍNH SÁCH (P)', 'R-block', '=== ... ===', 'Câu hỏi của bạn là', 'Để trả lời câu hỏi này', 'Tôi sẽ trả lời như sau', 'Từ khóa này có thể ám chỉ'.\n"
    "- KHÔNG mở đầu bằng 'Chào khách', không viết kịch bản trong ngoặc kép. Trả lời như đang nhắn tin trực tiếp cho khách.\n"
    "- KHÔNG mời hỏi tiếp dài dòng ở cuối mỗi câu. Nếu cần hỏi thêm, hỏi ngắn gọn một câu duy nhất."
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


def _render_R(
    records: List[ProductRecord],
    *,
    variant_sku_by_product_id: dict[str, str] | None = None,
) -> tuple[str, List[SegmentMeta]]:
    """Render the R block (products) plus segment metadata.

    ``variant_sku_by_product_id`` maps ``product_id`` → ``variant_sku``
    for the specific variant priced in the F-block. Used to populate
    ``SegmentMeta.variant_sku`` so the spec validator can scope facts
    to the correct variant only.
    """


    if not records:
        return "", []
    parts = ["=== BẢNG SẢN PHẨM (R) ==="]
    metas: List[SegmentMeta] = []
    oi = 0
    for rec in records:
        oi += 1
        parts.append(rec.body)
        variant_sku = (
            (variant_sku_by_product_id or {}).get(rec.product_id) or None
        )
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
            variant_sku=variant_sku,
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
    """Compose the final prompt string and segment metadata list."""

    header = (
        f"[CONTEXT BUILD — snapshot_version={plan.snapshot_version}  "
        f"mode={plan.mode}  B_eff={plan.B_eff}]"
    )

    D_text, D_metas = _render_D(plan.D_segments)
    # Build the variant-sku map for the R-block metadata.
    # F_pricing_results carries the variant_sku that was actually priced
    # in the F-block; this is the correct scoping key for spec validation.
    #
    # A single ``F_pricing_results`` block can carry multiple rows
    # for the same ``product_id`` (e.g. a multi-line bulk quote breaks
    # the same product down by storage / color). When two rows map
    # to different ``variant_sku`` values, the previous implementation
    # silently kept only the LAST one — losing the earlier variants
    # and letting the later variant's specs leak into the R-block for
    # the wrong pricing line. We now keep the FIRST pinning and log
    # the conflict so ops can spot any collector that emits multiple
    # variants of the same product on one path. This is the minimal
    # fix the validator needs to scope specs to the right variant.
    import logging
    sku_map: dict[str, str] = {}
    for pr in (plan.F_pricing_results or []):
        if isinstance(pr, dict):
            pid = str(pr.get("product_id") or "")
            sv = pr.get("selected_variant")
            if pid and isinstance(sv, dict):
                v_sku = str(sv.get("variant_sku") or "")
                if v_sku:
                    if pid in sku_map and sku_map[pid] != v_sku:
                        logging.getLogger(__name__).warning(
                            "layout._render_R: product_id=%s already pinned to "
                            "variant_sku=%s; ignoring later pinning to %s.",
                            pid, sku_map[pid], v_sku,
                        )
                        continue
                    sku_map[pid] = v_sku
    R_text, R_metas = _render_R(plan.R, variant_sku_by_product_id=sku_map)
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

    # Dynamic budget no-match note: if the budget filter removed every
    # keyword-matched product, tell the LLM explicitly so it doesn't
    # hallucinate a product from the wrong price range.
    budget_note = (
        "\n[LỌC THEO NGÂN SÁCH]\n"
        "• Không tìm thấy sản phẩm nào trong khoảng giá yêu cầu — "
        "nói rõ: 'Hiện tại không có sản phẩm nào phù hợp với ngân sách đó, "
        "anh/chị có thể xem thêm các model giá khác không?'.\n"
        "• KHÔNG đề xuất sản phẩm ngoài phạm vi ngân sách đã nêu."
        if plan.budget_no_match
        else ""
    )

    body = "\n\n".join(text for _, text in sections)
    prompt = "\n".join([
        header,
        body,
        _GUARD_HEADER,
        budget_note,
        _ANTI_HALLUCINATION_TAIL.strip(),
        _QUESTION_MARKER,
        query.strip(),
    ]).strip()

    return prompt, metas


def split_system_and_prompt(prompt: str) -> tuple[str, str]:
    """Split a composed prompt into system rules and user content."""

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


                                                                 
#:
#: ``split_system_and_prompt`` extracts this exact text from every
                                                                
#: question slice). The budgeter deducts its cost from ``B_EFF`` before
                                                                   
#: both read this one definition. If the tail is ever rewritten, the
                                      
#:
                                                                     
                                                                  
                                                                
#: placeholder estimate and so could not prove the subtraction
#: happened before selection.
SYSTEM_PROMPT = (
    _GUARD_HEADER
    + "\n"
    + _ANTI_HALLUCINATION_TAIL.strip()
)


def split_and_count(prompt: str) -> tuple[str, str, int, int, int]:
    """Split a prompt and tokenise both halves with the real BPE."""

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

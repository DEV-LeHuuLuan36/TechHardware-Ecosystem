


from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, List

from services.context_assembly.collector import PolicyVersion, ProductRecord
from services.context_assembly.dos_rag import DocSegment

if TYPE_CHECKING:  # pragma: no cover - import-cycle guard
                                                                       
                                                                     
    from services.context_assembly.budgeter import BuildPlan


@dataclass
class SegmentMeta:
    """One entry in the segments list of a ContextBuild."""

    source_type: str
    source_id: str
    version_no: int | None
    original_order_index: int
    token_count: int
    title: str | None = None
    bm25_score: float | None = None
    text: str | None = None
                                                                
                                                                   
    specs: List[dict] | None = None
                                                                   
    variants: List[dict] | None = None

    variant_sku: str | None = None


                                                       
                                                          
                                                                       
                                                                 
                                                                    
                                                                       
                                                                         
                                                                  
_ANTI_HALLUCINATION_TAIL = (
    "[GIỌNG]\n"
    "- Mở đầu ngắn và tự nhiên, không cần câu chào lịch sự kiểu 'Dạ, em tính nhanh cho anh/chị nhé!'. Với yêu cầu viết bài/báo giá, hãy mở đầu thẳng bằng tên sản phẩm (≤1 emoji ở câu mở đầu).\n"
    "- Trả lời trực tiếp, không lặp lại câu hỏi của khách.\n"
    "- KHÔNG lặp lại nguyên văn một giá trị thông số đã nêu: nếu bảng ghi '6.83\" AMOLED 120Hz' thì viết 'màn hình AMOLED 120Hz', không viết 'màn hình AMOLED 6.83\" AMOLED 120Hz'.\n"
    "- KHÔNG suy ra thời gian sạc, dung lượng thực tế hay số km từ công suất sạc (ví dụ không được viết 'sạc đầy trong 30 phút' khi dữ liệu chỉ có 'sạc nhanh 45W'); chỉ nêu đúng con số có sẵn.\n"
    "- KHÔNG suy MP/OIS/khẩu độ cao hơn thành ảnh đẹp/chụp đêm tốt hơn; KHÔNG hứa FPS/nhiệt/max setting/'không lag' khi nguồn không có; KHÔNG suy mAh thành giờ/ngày dùng; KHÔNG suy W thành phút sạc đầy; KHÔNG suy RAM/chip thành đa nhiệm vượt trội hay tuổi thọ; KHÔNG suy chữ AMOLED thành trải nghiệm xem phim/ra nắng; KHÔNG suy tuổi/bệnh/khả năng từ 'mua cho ba mẹ'.\n"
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
    "- KHÔNG mời hỏi tiếp dài dòng ở cuối mỗi câu. Nếu cần hỏi thêm, hỏi ngắn gọn một câu duy nhất.\n"
    "[CHỈ TRẢ LỜI CÂU HỎI ĐÃ HỎI]\n"
    "- Khách hỏi MỘT câu, bạn chỉ trả lời đúng câu hỏi đó.\n"
    "- TUYỆT ĐỐI KHÔNG tự đặt thêm câu hỏi trắc nghiệm, không tự biên soạn danh sách 'Câu 1, Câu 2, Câu 3', không sinh bộ đề thi.\n"
    "- KHÔNG chép lại các câu hỏi FAQ hay mục 'Câu hỏi thường gặp' trong tài liệu; mục đó là tài liệu hướng dẫn nội bộ, KHÔNG phải câu hỏi của khách.\n"
    "- KHÔNG viết theo mẫu văn bản (Hỏi:/Đáp:), không mở đầu bằng 'Tôi không thấy có câu hỏi nào', không liệt kê các câu hỏi có thể liên quan."
)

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
            version_no=None,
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
                                                                
                                                         
    return F, [SegmentMeta(
        source_type="fact",
        source_id="rule_engine_facts",
        version_no=None,
        original_order_index=1,
        token_count=0,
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
    if F_metas:
        F_metas[0].token_count = plan.F_tokens if plan.F_tokens else F_token_count

    metas: List[SegmentMeta] = []
    oi = 0
    sections: List[tuple[str, str]] = []
    if D_text:
        sections.append(("D", D_text))
    if R_text:
        sections.append(("R", R_text))
    for m in D_metas + R_metas:
        oi += 1
        m.original_order_index = oi
        metas.append(m)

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

    budget_note = (
        "\n[LỌC THEO NGÂN SÁCH]\n"
        "• Không tìm thấy sản phẩm nào trong khoảng giá yêu cầu — "
        "nói rõ: 'Hiện tại không có sản phẩm nào phù hợp với ngân sách đó, "
        "anh/chị có thể xem thêm các model giá khác không?'.\n"
        "• KHÔNG đề xuất sản phẩm ngoài phạm vi ngân sách đã nêu."
        if plan.budget_no_match
        else ""
    )
    _NEED_LABELS = {
        "camera": "chụp ảnh/quay video", "game": "chơi game",
        "pin": "pin/sạc", "man_hinh": "màn hình",
        "nhe": "gọn nhẹ", "ben": "dùng bền/lâu dài",
        "bo_nho": "bộ nhớ", "da_nhiem": "đa nhiệm",
        "de_dung": "dễ dùng",
    }
    _constraint_lines: list[str] = []
    if getattr(plan, "budget_approx", False):
        _constraint_lines.append(
            "• Ngân sách là mốc mềm ('tầm/khoảng'): ưu tiên máy không "
            "vượt mốc, nói rõ cách hiểu, hỏi trước khi vượt."
        )
    if getattr(plan, "budget_scope", None) == "total":
        _constraint_lines.append(
            "• Ngân sách là TỔNG cả giỏ (đã chia đều mỗi máy để lọc): "
            "nêu rõ tổng và đơn giá mỗi máy, không nhầm tổng với giá mỗi máy."
        )
    _need_tags = list(getattr(plan, "need_tags", []) or [])
    if _need_tags:
        _named = ", ".join(_NEED_LABELS.get(t, t) for t in _need_tags)
        _constraint_lines.append(
            f"• Nhu cầu khách nêu ({_named}): tư vấn theo nhu cầu, "
            "không xếp hạng theo MP/mAh, không hứa trải nghiệm thiếu căn cứ."
        )
    constraint_note = (
        "\n[RÀNG BUỘC BỔ SUNG]\n" + "\n".join(_constraint_lines)
        if _constraint_lines
        else ""
    )

    body = "\n\n".join(text for _, text in sections)
    prompt = "\n".join([
        header,
        body,
        _GUARD_HEADER,
        budget_note,
        constraint_note,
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
        return "", prompt

    system_part = prompt[idx:q_idx].strip()
    question = prompt[q_idx + len(_QUESTION_MARKER):].strip()
    data_part = prompt[:idx].rstrip()

    user_part = f"{data_part}\n\n{_QUESTION_MARKER}\n{question}"
    return system_part, user_part


                                                                 
                                                                
                                                                   
                                      
                                                                     
                                                                  
                                                                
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

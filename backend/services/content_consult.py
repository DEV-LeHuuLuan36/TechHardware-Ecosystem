"""T4.2 — Service layer for content consultation (UC-I03 + UC-I04).

Generates three types of AI content using the full CAA context (F + R + P + D)
and stores both the raw LLM output and the Sales-edited version.

BR-07: Every numeric fact (price, discount, warranty) in the output is
sourced from the F-block produced by ``build_context``; the LLM only
generates language.

BR-09: The Post-Validator (T3.3) scans the LLM answer for unsupported
specs before returning.
"""
from __future__ import annotations

import time
from typing import Any

from services.llm_gateway import LLMRequest, llm_gateway
from services.answer_validator import validate_answer
from repositories.generated_contents import generated_contents_repo

# ---------------------------------------------------------------------------
# Prompt templates — one per content_type
# ---------------------------------------------------------------------------

_TONE_LABEL = {
    "friendly": "thân thiện, gần gũi",
    "formal": "trang trọng, lịch sự",
    "concise": "ngắn gọn, đi thẳng vào vấn đề",
}


def _build_system_prompt(tone: str) -> str:
    return (
        "Bạn là trợ lý viết nội dung bán hàng nội bộ của cửa hàng bán "
        "thiết bị công nghệ nguyên bộ.\n"
        "NGUYÊN TẮC TUYỆT ĐỐI:\n"
        "1. Chỉ dùng thông tin có trong phần [NGỮ CẢNH ĐÃ DUYỆT] bên dưới. "
        "KHÔNG bịa thêm thông số kỹ thuật, giá, hay chính sách không có trong ngữ cảnh.\n"
        "2. Mọi số tiền, phần trăm chiết khấu, thời hạn bảo hành phải trích "
        "từ phần [SỰ KIỆN ĐÃ XÁC MINH] trong ngữ cảnh. "
        "Không tự tính toán lại.\n"
        "3. Nếu ngữ cảnh không chứa thông tin cần thiết, ghi rõ 'Không có "
        "thông tin trong hệ thống' thay vì bịa.\n"
        "4. Viết bằng tiếng Việt, giọng {tone}.\n"
        "5. Không dùng emoji trong nội dung chính thức gửi khách.\n"
    ).format(tone=_TONE_LABEL.get(tone, "thân thiện, gần gũi"))


CUSTOMER_REPLY_INSTRUCTION = """\
Viết một EMAIL TRẢ LỜI KHÁCH HÀNG hoàn chỉnh bằng tiếng Việt.

Dựa trên yêu cầu: "{query}"

Hướng dẫn:
- Mở đầu lịch sự: "Kính gửi Quý khách hàng,"
- Trả lời đúng và đủ các ý trong yêu cầu của khách
- Nếu có sản phẩm phù hợp: ghi rõ tên, giá, bảo hành từ ngữ cảnh
- Nếu không tìm thấy: xin lỗi lịch sự và gợi ý liên hệ lại
- Kết thúc: "Trân trọng cảm ơn!" kèm chữ ký giữ chỗ "[Tên nhân viên]"
- Độ dài: 150–400 từ

CHỈ dùng thông tin từ [NGỮ CẢNH ĐÃ DUYỆT]. Không bịa thêm.
"""


QUOTE_EMAIL_INSTRUCTION = """\
Viết một EMAIL BÁO GIÁ SỐ LƯỢNG LỚN hoàn chỉnh bằng tiếng Việt.

Dựa trên yêu cầu: "{query}"

Hướng dẫn:
- Tiêu đề email đề xuất: "BÁO GIÁ SỈ — [Tên sản phẩm] — [Ngày]"
- Bảng báo giá: ghi rõ tên sản phẩm, đơn giá (từ F-block), số lượng khách hỏi, thành tiền
- Áp dụng chiết khấu theo bậc số lượng từ phần [RÀNG BUỘC] trong ngữ cảnh
- Ghi rõ điều kiện: thời hạn báo giá, phương thức thanh toán, thời gian giao hàng dự kiến
- Ghi rõ chính sách bảo hành từ ngữ cảnh
- Kết thúc: "Trân trọng kính chào!" kèm "[Tên nhân viên] — [SĐT] — [Email]"
- Độ dài: 200–500 từ

CHỈ dùng số tiền, % chiết khấu, thời hạn bảo hành từ [NGỮ CẢNH ĐÃ DUYỆT].
"""


CSKH_SCRIPT_INSTRUCTION = """\
Viết một KỊCH BẢN CHĂM SÓC KHÁCH HÀNG bằng tiếng Việt dùng làm script Zalo / SMS.

Dựa trên yêu cầu: "{query}"

Hướng dẫn:
- Viết theo format:
  1. Mở đầu: chào hỏi, xác nhận thông tin khách
  2. Nghe và phản hồi: các bước xử lý theo mẫu CSKH đã duyệt trong ngữ cảnh
  3. Kết thúc: cảm ơn, hẹn gọi lại / hẹn nhận hàng
- Nếu có nhiều bước: đánh số rõ ràng
- Đánh dấu chỗ [KHÁCH NÓI / TRẢ LỜI] để Sales điền
- Nếu khách muốn mua: hướng dẫn đặt hàng qua Sales
- Nếu khách hỏi bảo hành / đổi trả: trích chính sách từ ngữ cảnh
- Độ dài: 300–800 từ hoặc khoảng 15–25 dòng

CHỉ dùng thông tin từ [NGỮ CẢNH ĐÃ DUYỆT]. Không bịa thêm thông số.
"""


_INSTRUCTIONS = {
    "customer_reply": CUSTOMER_REPLY_INSTRUCTION,
    "quote_email": QUOTE_EMAIL_INSTRUCTION,
    "cskh_script": CSKH_SCRIPT_INSTRUCTION,
}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def generate_content(
    user: dict[str, Any],
    content_type: str,
    source_query: str,
    *,
    tone: str = "friendly",
    selected_product_ids: list[str] | None = None,
    context_build_id: str | None = None,
) -> dict[str, Any]:
    """Generate one content draft (UC-I03).

    Steps
    -----
    1. If ``context_build_id`` is provided, load that ContextBuild from
       MongoDB.  Otherwise build a fresh context from ``source_query``.
    2. If build mode is ``NO_DATA`` (BR-08), return early without calling LLM.
    3. Compose the prompt: system prompt + full C (F+R+P+D) + instruction.
    4. Call ``llm_gateway.ask``.
    5. Run T3.3 Post-Validator (BR-07 + BR-09 anti-hallucination).
    6. Persist to ``generated_contents`` with both
       ``content_generated`` (LLM output) and ``content_final=None``.
    7. Return the stored document.

    Returns
    -------
    dict matching ``ContentConsultResponse`` fields.
    """
    t_start = time.perf_counter()

    # ---- 1. Build or load context ------------------------------------
    build = await _load_or_build_context(
        source_query=source_query,
        context_build_id=context_build_id,
        selected_product_ids=selected_product_ids,
    )

    # ---- 2. NO_DATA path (BR-08) --------------------------------------
    if build is None or build.mode == "NO_DATA":
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        doc = {
            "user_id": str(user.get("id") or user.get("_id") or ""),
            "user_role": user.get("role", ""),
            "content_type": content_type,
            "title": None,
            "source_query": source_query,
            "source_product_ids": selected_product_ids or [],
            "content_generated": "",
            "content_final": None,
            "context_build_id": context_build_id or str(getattr(build, "id", None) or ""),
            "model_used": None,
            "prompt_tokens": None,
            "completion_tokens": None,
            "snapshot_version": int(getattr(build, "snapshot_version", 0) or 0) or 1,
            "latency_ms": latency_ms,
            "warnings": ["no_entities_extracted"],
            "outcome": "NO_DATA",
        }
        created = await generated_contents_repo.create(doc)
        return _to_response(created, content_type)

    # ---- 3. Compose prompt --------------------------------------------
    system_prompt = _build_system_prompt(tone)
    full_context = build.C or ""
    instruction = _INSTRUCTIONS.get(content_type, "").format(query=source_query)
    prompt = f"{system_prompt}\n\n[NGỮ CẢNH ĐÃ DUYỆT]\n{full_context}\n\n{instruction}"

    # ---- 4. Call LLM --------------------------------------------------
    llm_result = await llm_gateway.ask(LLMRequest(
        prompt=prompt,
        model=None,
        num_predict=1200,
        stream=False,
    ))

    latency_ms = int((time.perf_counter() - t_start) * 1000)

    # ---- 5. Post-Validator (BR-07 + BR-09) ----------------------------
    from services.answer_validator import ValidationFinding
    validation_warnings: list[str] = []
    corrected_answer = llm_result.answer or ""
    outcome = "OK"

    if llm_result.ok:
        from services.context_assembly.orchestrator import ContextBuild
        # T3.3 — extract F-block for validator
        import re
        f_match = re.search(
            r"\[SỰ KIỆN ĐÃ XÁC MINH\s*[-–—]\s*nguồn:([^\]]+)\]",
            full_context,
        )
        f_block_text = ""
        if f_match:
            start = f_match.start()
            end_match = re.search(r"=== |\[RÀNG BUỘC", full_context[f_match.end():])
            end = (f_match.end() + end_match.start()) if end_match else len(full_context)
            f_block_text = full_context[start:end].strip()

        val = validate_answer(
            answer=llm_result.answer or "",
            build=build,
            f_block_text=f_block_text,
            citations=[],
            llm_outcome="OK",
        )
        if val.corrected_answer:
            corrected_answer = val.corrected_answer
        validation_warnings = list(val.warnings)
        if val.outcome == "FALLBACK":
            outcome = "FALLBACK"

    # ---- 6. Persist ---------------------------------------------------
    doc = {
        "user_id": str(user.get("id") or user.get("_id") or ""),
        "user_role": user.get("role", ""),
        "content_type": content_type,
        "title": None,
        "source_query": source_query,
        "source_product_ids": selected_product_ids or [],
        "content_generated": llm_result.answer or "",
        "content_final": corrected_answer if llm_result.ok else "",
        "context_build_id": str(build.id or ""),
        "model_used": llm_result.model_used,
        "prompt_tokens": llm_result.prompt_tokens,
        "completion_tokens": llm_result.completion_tokens,
        "snapshot_version": int(build.snapshot_version or 0) or 1,
        "latency_ms": latency_ms,
        "warnings": validation_warnings,
        "outcome": outcome,
    }
    created = await generated_contents_repo.create(doc)
    return _to_response(created, content_type)


async def _load_or_build_context(
    source_query: str,
    context_build_id: str | None,
    selected_product_ids: list[str] | None,
):
    """Load a stored ContextBuild or build a fresh one."""
    if context_build_id:
        # Try to load from messages collection (stored there by assistant.py)
        from repositories.messages import messages_repo
        row = await messages_repo.get_by_id(context_build_id)
        if row:
            # Reconstruct minimal ContextBuild-like object
            from services.context_assembly.orchestrator import ContextBuild
            # The full C prompt is not stored; rebuild it
            pass  # fall through to build_fresh
        # Fall through to build fresh if not found
    return await _build_fresh_context(source_query, selected_product_ids)


async def _build_fresh_context(
    source_query: str,
    selected_product_ids: list[str] | None,
):
    """Build a fresh CAA context from the source query."""
    from services.context_assembly import ContextBuildOptions, build_context
    from services.context_assembly.orchestrator import SnapshotNotBuilt

    try:
        build = await build_context(
            ContextBuildOptions(
                query=source_query,
                qty=1,
                product_keywords=None,
            )
        )
        return build
    except SnapshotNotBuilt:
        return None


def _to_response(doc: dict[str, Any], content_type: str) -> dict[str, Any]:
    """Map a stored document to the API response shape."""
    generated = doc.get("content_generated") or ""
    final = doc.get("content_final")
    # ``content`` in the response is whatever the client should render
    # right now: the Sales-edited version if present, else the AI draft.
    content = final if final is not None else generated
    return {
        "id": doc.get("id") or "",
        "content_type": doc.get("content_type") or content_type,
        "content": content,
        "content_generated": generated,
        "source_query": doc.get("source_query") or "",
        "context_build_id": doc.get("context_build_id"),
        "model_used": doc.get("model_used"),
        "prompt_tokens": doc.get("prompt_tokens"),
        "completion_tokens": doc.get("completion_tokens"),
        "latency_ms": doc.get("latency_ms") or 0,
        "warnings": doc.get("warnings") or [],
        "snapshot_version": doc.get("snapshot_version") or 0,
        "outcome": doc.get("outcome") or "OK",
    }

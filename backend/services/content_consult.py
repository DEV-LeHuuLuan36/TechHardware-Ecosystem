


from __future__ import annotations

import logging
import time
from typing import Any

from services.llm_gateway import LLMRequest, llm_gateway
from services.answer_validator import validate_answer
from services.quote_content import (
    DEFAULT_INTRO_VI,
    DEFAULT_OUTRO_VI,
    QuoteFigures,
    assemble_full_text,
    compose_quote_body,
    detect_numbers_in_text,
    validate_full_text,
)
from repositories.generated_contents import generated_contents_repo

logger = logging.getLogger("uvicorn.error")

# ---------------------------------------------------------------------------
# Prompt templates — one per content_type
# ---------------------------------------------------------------------------

_TONE_LABEL = {
    "friendly": "thân thiện, gần gũi",
    "formal": "trang trọng, lịch sự",
    "concise": "ngắn gọn, đi thẳng vào vấn đề",
                                                               
    # typo still produces something sensible.
    "persuasive": "thuyết phục",
    "informative": "thông tin, rõ ràng",
    "playful": "vui nhộn, gần gũi",
}

                                                          
_CHANNEL_LABEL = {
    "facebook": "Facebook / Fanpage",
    "website": "Website bán hàng",
    "zalo": "Zalo OA",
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

# ---------------------------------------------------------------------------
# Marketing instructions.
#
# Critical: both templates EXPLICITLY bind the LLM to the
                                                                       
                                                                       
# marker instead of inventing a value. This is the prompt half of the
# contract — the validator half lives in
# ``services.answer_validator`` (``RULE_HALLUCINATED_SPEC``).
# ---------------------------------------------------------------------------

MARKETING_POST_INSTRUCTION = """\
Viết một BÀI ĐĂNG SẢN PHẨM bằng tiếng Việt dùng cho Fanpage, Website hoặc Zalo OA.

Sản phẩm đích: "{query}"

Hướng dẫn cấu trúc:
- Tiêu đề 1 dòng (không emoji), tối đa 80 ký tự
- Mở đầu 1–2 câu gợi vấn đề hoặc nhu cầu khách hàng
- Thân bài 2–4 đoạn, mỗi đoạn 2–3 câu
- Call-to-action 1 câu cuối

YÊU CẦU BẮT BUỘC VỀ THÔNG SỐ (BR-09):
1. MỌI thông số kỹ thuật xuất hiện trong bài (chip, dung lượng RAM, sạc W,
   kích thước màn hình, cổng kết nối, ...) PHẢI có trong khối
   [BẢNG SẢN PHẨM (R)] hoặc khối [SỰ KIỆN ĐÃ XÁC MINH (F)].
2. Nếu muốn nói một thông số mà KHÔNG có trong ngữ cảnh, hãy viết
   "[chưa có trong hệ thống]" tại vị trí đó. TUYỆT ĐỐI KHÔNG bịa.
3. KHÔNG dùng tính từ kỹ thuật không có trong DB (ví dụ "Wi-Fi 7" khi DB
   chỉ có Wi-Fi 6, "sạc 120W" khi DB chỉ có 45W, "RAM 32GB" khi DB chỉ có 16GB).
4. Được phép dùng văn phong mô tả ("sang trọng", "mượt mà", "đẳng cấp")
   — đó không phải thông số, không bị validator bắt.

Giọng văn: {tone}.
Độ dài: 150–300 từ (khoảng 1–2 đoạn Facebook).

CHỈ dùng thông tin từ [NGỮ CẢNH ĐÃ DUYỆT]. Không bịa thêm.
"""

MARKETING_DESCRIPTION_INSTRUCTION = """\
Viết một MÔ TẢ SẢN PHẨM bằng tiếng Việt dùng cho website / fanpage.

Sản phẩm đích: "{query}"

Hướng dẫn cấu trúc:
- Mở đầu 1 câu giới thiệu sản phẩm (tên + 1 điểm nổi bật)
- Đoạn thân 3–5 câu mô tả công năng, lợi ích
- Đoạn cuối 1–2 câu về bảo hành / phù hợp với ai

YÊU CẦU BẮT BUỘC VỀ THÔNG SỐ (BR-09):
1. MỌI thông số kỹ thuật xuất hiện trong bài PHẢI có trong khối
   [BẢNG SẢN PHẨM (R)] hoặc khối [SỰ KIỆN ĐÃ XÁC MINH (F)].
2. Nếu thiếu thông số, viết "[chưa có trong hệ thống]" tại vị trí đó.
3. KHÔNG bịa thông số kỹ thuật dù chỉ một con số.

Giọng văn: {tone}.
Độ dài: 250–500 từ.

CHỈ dùng thông tin từ [NGỮ CẢNH ĐÃ DUYỆT]. Không bịa thêm.
"""

_INSTRUCTIONS = {
    "customer_reply": CUSTOMER_REPLY_INSTRUCTION,
    "quote_email": QUOTE_EMAIL_INSTRUCTION,
    "cskh_script": CSKH_SCRIPT_INSTRUCTION,
    "marketing_post": MARKETING_POST_INSTRUCTION,
    "marketing_description": MARKETING_DESCRIPTION_INSTRUCTION,
}

                                                             
_MARKETING_TYPES = {"marketing_post", "marketing_description"}

                                                                 
#: generous — a 150–300 word Facebook post only needs 400–600 tokens,
#: doubling the cap doubles the wait on a 4GB card. 700 covers both
#: ``marketing_post`` and ``marketing_description`` comfortably.
_NUM_PREDICT_BY_TYPE = {
    "customer_reply": 1200,
    "quote_email": 1200,
    "cskh_script": 1200,
    "marketing_post": 700,
    "marketing_description": 700,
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
    target_product_id: str | None = None,
    channel: str | None = None,
    context_build_id: str | None = None,
    quote_figures: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate one content draft.

    T43-S0 §3: when ``content_type == "quote_email"`` and the caller
    passes ``quote_figures`` (the Rule Engine output from
    /sales-tools/quote/compute), the body is composed deterministically
    from those figures and the LLM is only asked to write the
    intro/outro prose. Numbers are NEVER written by the LLM.
    """
    # ---- quote_email with figures: deterministic body + AI prose -----
    if content_type == "quote_email" and _quote_figures_complete(quote_figures):
        return await _generate_quote_email(
            user=user,
            source_query=source_query,
            tone=tone,
            selected_product_ids=selected_product_ids,
            target_product_id=target_product_id,
            context_build_id=context_build_id,
            figures=quote_figures or {},
        )

    t_start = time.perf_counter()

    # ---- 1. Build or load context ------------------------------------
    build = await _load_or_build_context(
        source_query=source_query,
        context_build_id=context_build_id,
        selected_product_ids=selected_product_ids,
    )

                                                                         
    if build is None or build.mode == "NO_DATA":
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        doc = {
            "user_id": str(user.get("id") or user.get("_id") or ""),
            "user_role": user.get("role", ""),
            "content_type": content_type,
            "title": None,
            "source_query": source_query,
            "source_product_ids": selected_product_ids or [],
            "target_product_id": target_product_id,
            "channel": channel,
            "content_generated": "",
            "content_final": None,
            "context_build_id": context_build_id or str(getattr(build, "id", None) or ""),
            "model_used": None,
            "prompt_tokens": None,
            "completion_tokens": None,
            "snapshot_version": int(getattr(build, "snapshot_version", 0) or 0) or 1,
            "latency_ms": latency_ms,
            "warnings": ["no_entities_extracted"],
            "spec_warnings": [],
            "outcome": "NO_DATA",
        }
        created = await generated_contents_repo.create(doc)
        return _to_response(created, content_type)

    # ---- 3. Compose prompt --------------------------------------------
    system_prompt = _build_system_prompt(tone)
    full_context = build.C or ""

    # instruction template can take channel/tone placeholders
    # for marketing types. The other three content types are kept
    # without modifications.
    if content_type in _MARKETING_TYPES:
        # T4.3-S1 — channel is no longer referenced in the prompt.
        # Older clients still send ``channel`` in the request; we just
        # ignore it here so the AI focuses on product + topic + approved
        # R-block specs.
        instruction = _INSTRUCTIONS[content_type].format(
            query=source_query,
            tone=_TONE_LABEL.get(tone, "thuyết phục"),
        )
    else:
        instruction = _INSTRUCTIONS.get(content_type, "").format(query=source_query)
    prompt = f"{system_prompt}\n\n[NGỮ CẢNH ĐÃ DUYỆT]\n{full_context}\n\n{instruction}"

    # ---- 4. Call LLM --------------------------------------------------
    num_predict = _NUM_PREDICT_BY_TYPE.get(content_type, 1200)
    # Bug-fix: outcome must reflect LLM availability, not just validator
    # outcome. Previously a failed LLM call (ok=False) fell through with
    # outcome="OK" and content="" — exactly the silent-OK-with-empty-content
                                                                       
    # successful path can promote to OK/CORRECTED.
    outcome = "FALLBACK"
    validation_warnings: list[str] = []
    llm_result = await llm_gateway.ask(LLMRequest(
        prompt=prompt,
        model=None,
        num_predict=num_predict,
        stream=False,
    ))

    latency_ms = int((time.perf_counter() - t_start) * 1000)

    # Trace breadcrumb: what came back from the LLM gateway?
    logger.warning(
        "[T4.3 TRACE] llm_result.ok=%s answer_len=%s "
        "prompt_tokens=%s completion_tokens=%s "
        "error_class=%s model=%s latency_ms=%d",
        llm_result.ok,
        len(llm_result.answer or ""),
        llm_result.prompt_tokens,
        llm_result.completion_tokens,
        llm_result.error_class,
        llm_result.model_used,
        latency_ms,
    )

                                                                         
    spec_warnings: list[str] = []
    corrected_answer = llm_result.answer or ""

    if llm_result.ok:
        from services.context_assembly.orchestrator import ContextBuild
        # extract F-block for validator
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
        # Bug-fix: outcome must reflect validator state, not silently
        # default to OK. Validator's three states:
        #   PASSTHROUGH -> OK    (no intervention needed)
        #   CORRECTED   -> CORRECTED  (numeric/spec scrub applied)
        #   FALLBACK    -> FALLBACK   (rule engine replaces LLM output)
        # The default ("FALLBACK") set above is the safe ratchet: only
        # an explicit PASSTHROUGH can promote to OK.
        if val.outcome == "FALLBACK":
            outcome = "FALLBACK"
        elif val.outcome == "CORRECTED":
            outcome = "CORRECTED"
        elif val.outcome == "PASSTHROUGH":
            outcome = "OK"
        else:
            # Unknown validator outcome — stay at FALLBACK.
            logger.warning(
                "[T4.3 TRACE] Unknown validator outcome=%r; staying FALLBACK.",
                val.outcome,
            )

        # spec hallucination check. The validator's
        # scrub=True pass already rewrote the offending tokens in
        # ``corrected_answer``; this function only builds the human-
        # readable warning strings for the FE list.
        if content_type in _MARKETING_TYPES:
            spec_warnings = _run_br09_spec_check(
                answer=corrected_answer,
                build=build,
                target_product_id=target_product_id,
                selected_product_ids=selected_product_ids,
                original_answer=llm_result.answer or "",
            )
    else:
        # LLM call did NOT succeed (timeout/connect/http/empty). Surface
        # the gateway's error_class in ``warnings`` so the FE and the
        # operator can see WHY the content is empty.
        validation_warnings = [f"llm_unavailable:{llm_result.error_class or 'unknown'}"]
        logger.warning(
            "[T4.3 TRACE] LLM unavailable — forcing outcome=FALLBACK. "
            "error_class=%s",
            llm_result.error_class,
        )

                                                                     
                                                                    
                                                                    
                                                                 
    final_generated = llm_result.answer or ""
    if not final_generated.strip() and outcome == "OK":
        outcome = "FALLBACK"
        validation_warnings = list(validation_warnings) + [
            "invariant_violation:outcome_ok_with_empty_content",
        ]
        logger.warning(
            "[T4.3 INVARIANT] outcome was OK with empty content_generated; "
            "forced FALLBACK.",
        )

    # ---- 6. Persist ---------------------------------------------------
    doc = {
        "user_id": str(user.get("id") or user.get("_id") or ""),
        "user_role": user.get("role", ""),
        "content_type": content_type,
        "title": None,
        "source_query": source_query,
        "source_product_ids": selected_product_ids or [],
        "target_product_id": target_product_id,
        "channel": channel,
        "content_generated": final_generated,
        "content_final": corrected_answer if (llm_result.ok and final_generated) else "",
        "context_build_id": str(build.id or ""),
        "model_used": llm_result.model_used,
        "prompt_tokens": llm_result.prompt_tokens,
        "completion_tokens": llm_result.completion_tokens,
        "snapshot_version": int(build.snapshot_version or 0) or 1,
        "latency_ms": latency_ms,
        "warnings": validation_warnings,
        "spec_warnings": spec_warnings,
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
                                                        
        # MarketingStudio can highlight individual hallucinations.
        "spec_warnings": doc.get("spec_warnings") or [],
        "snapshot_version": doc.get("snapshot_version") or 0,
        "outcome": doc.get("outcome") or "OK",
        # T43-S0 §3 — echo the Rule Engine figures so the FE can show
        # them alongside the prose and re-use them on PATCH.
        "quote_figures": doc.get("quote_figures") or None,
    }

# ---------------------------------------------------------------------------
# spec-hallucination dispatcher.
# ---------------------------------------------------------------------------

def _run_br09_spec_check(
    *,
    answer: str,
    build: Any,
    target_product_id: str | None,
    selected_product_ids: list[str] | None,
    original_answer: str | None = None,
) -> list[str]:


    # Lazy import to keep this module importable without the full
                                                                   
    from services.answer_validator import _detect_hallucinated_specs

    target_ids: list[str] = []
    if target_product_id:
        target_ids.append(str(target_product_id))
    if selected_product_ids:
        for pid in selected_product_ids:
            sp = str(pid)
            if sp not in target_ids:
                target_ids.append(sp)

    # Re-detect against the ORIGINAL answer (not the scrubbed one) so
    # the warning list survives the validator's rewrite.
    findings, _ = _detect_hallucinated_specs(
        answer=original_answer if original_answer is not None else answer,
        build=build,
        target_product_ids=target_ids or None,
        scrub=False,
    )
    out: list[str] = []
    for f in findings:
        snippet = ""
        if getattr(f, "snippet", None):
            snippet = f" (trong: «{f.snippet[:80]}…»)" if len(f.snippet) > 80 else f" (trong: «{f.snippet}»)"
        out.append(f"[BR-09] {f.reason}{snippet}")
    return out


# ---------------------------------------------------------------------------
# quote_email — Rule Engine numbers + AI prose only (T43-S0 §3)
# ---------------------------------------------------------------------------

_QUOTE_FIGURES_REQUIRED = (
    "unit_price_before_discount",
    "discount_percent",
    "unit_price_after_discount",
    "qty",
    "total_price",
)


def _quote_figures_complete(figures: dict[str, Any] | None) -> bool:
    """True only when every required Rule Engine number is present."""
    if not figures:
        return False
    for key in _QUOTE_FIGURES_REQUIRED:
        if figures.get(key) is None:
            return False
        try:
            float(figures[key])
        except (TypeError, ValueError):
            return False
    try:
        if int(figures["qty"]) < 1:
            return False
    except (TypeError, ValueError):
        return False
    return True


async def _generate_quote_email(
    *,
    user: dict[str, Any],
    source_query: str,
    tone: str,
    selected_product_ids: list[str] | None,
    target_product_id: str | None,
    context_build_id: str | None,
    figures: dict[str, Any],
) -> dict[str, Any]:
    """Compose a quote_email draft where numbers come from the Rule
    Engine and AI only writes the intro/outro prose.

    The body is deterministic (``compose_quote_body``); the LLM is
    given the body as a hard fact it MUST NOT reproduce and asked for
    at most two opening + two closing sentences that contain no
    figures. A post-validator scans the assembled text to confirm
    every Rule Engine figure is still present.
    """
    t_start = time.perf_counter()

    unit_price_before_discount = float(figures["unit_price_before_discount"])
    discount_percent = float(figures["discount_percent"])
    unit_price_after_discount = float(figures["unit_price_after_discount"])
    qty = int(figures["qty"])
    total_price = float(figures["total_price"])
    selected_tier = figures.get("selected_tier") or None
    discount_policy_title = figures.get("discount_policy_title")
    warranty_months = figures.get("warranty_months")
    policy_version = int((selected_tier or {}).get("version_no") or 0)

    body_text = compose_quote_body(
        unit_price_before_discount=unit_price_before_discount,
        discount_percent=discount_percent,
        unit_price_after_discount=unit_price_after_discount,
        qty=qty,
        total_price=total_price,
        selected_tier=selected_tier,
        discount_policy_title=discount_policy_title,
        warranty_months=int(warranty_months) if warranty_months is not None else None,
        policy_version=policy_version,
    )

    system_prompt = (
        "Bạn là trợ lý nội bộ của cửa hàng TechHardware, hỗ trợ nhân viên Sales "
        "soạn đoạn tin nhắn gửi cho khách hàng doanh nghiệp.\n"
        "Bạn sẽ nhận được phần số liệu đã được hệ thống tính sẵn từ Rule Engine "
        "và CHỈ viết phần mở đầu (tối đa 2 câu) và phần kết thúc (tối đa 2 câu) "
        "bằng tiếng Việt. Tuyệt đối KHÔNG chèn bất kỳ con số nào (giá, phần "
        "trăm, số lượng, ngày tháng, phiên bản, mã sản phẩm) trong phần bạn viết; "
        "các con số sẽ do hệ thống tự chèn vào giữa. Trả lời đúng 2 phần, "
        "phân cách bằng dòng '<<<OUTRO>>>'."
    )
    user_prompt = (
        f"Yêu cầu sales: \"{source_query}\"\n\n"
        "Số liệu đã có (do hệ thống chèn tự động; bạn không cần lặp lại):\n"
        f"- Số lượng: {qty}\n"
        f"- % chiết khấu: {discount_percent:g}%\n"
        f"- Bảo hành: {warranty_months or '—'} tháng\n"
        f"- Chính sách: {discount_policy_title or '—'}\n\n"
        "Hãy trả lời gồm:\n"
        "1) Phần mở đầu (tối đa 2 câu tiếng Việt, lịch sự).\n"
        "2) Một dòng duy nhất chứa '<<<OUTRO>>>'.\n"
        "3) Phần kết thúc (tối đa 2 câu tiếng Việt).\n"
        "Không viết thêm bất kỳ con số nào."
    )

    full_prompt = f"{system_prompt}\n\n{user_prompt}"

    llm_result = await llm_gateway.ask(LLMRequest(
        prompt=full_prompt,
        model=None,
        num_predict=180,
        stream=False,
    ))

    raw_answer = (llm_result.answer or "").strip() if llm_result.ok else ""
    warnings: list[str] = []
    if not llm_result.ok:
        warnings.append(f"llm_unavailable:{llm_result.error_class or 'unknown'}")

    intro: str
    outro: str
    ai_fallback = False
    if raw_answer and "<<<OUTRO>>>" in raw_answer:
        parts = raw_answer.split("<<<OUTRO>>>", 1)
        candidate_intro = parts[0].strip()
        candidate_outro = parts[1].strip()
        bad_intro = bool(detect_numbers_in_text(candidate_intro))
        bad_outro = bool(detect_numbers_in_text(candidate_outro))
        if bad_intro or bad_outro or not candidate_intro or not candidate_outro:
            intro = DEFAULT_INTRO_VI
            outro = DEFAULT_OUTRO_VI
            ai_fallback = True
            warnings.append("ai_fallback:numbered_or_malformed")
        else:
            intro = candidate_intro
            outro = candidate_outro
    else:
        intro = DEFAULT_INTRO_VI
        outro = DEFAULT_OUTRO_VI
        ai_fallback = True
        if not raw_answer:
            warnings.append("ai_fallback:empty_answer")
        else:
            warnings.append("ai_fallback:missing_sentinel")

    final_text = assemble_full_text(intro, body_text, outro)

    validator_figs = QuoteFigures(
        unit_price_before_discount=unit_price_before_discount,
        discount_percent=discount_percent,
        unit_price_after_discount=unit_price_after_discount,
        total_price=total_price,
    )
    warnings.extend(validate_full_text(final_text, figures=validator_figs))

    if not warnings:
        outcome = "OK"
    elif any(w.startswith("ai_fallback") for w in warnings):
        outcome = "FALLBACK"
    else:
        outcome = "CORRECTED"

    latency_ms = int((time.perf_counter() - t_start) * 1000)

    doc = {
        "user_id": str(user.get("id") or user.get("_id") or ""),
        "user_role": user.get("role", ""),
        "content_type": "quote_email",
        "title": None,
        "source_query": source_query,
        "source_product_ids": selected_product_ids or [],
        "target_product_id": target_product_id,
        "channel": None,
        "content_generated": final_text,
        "content_final": None,
        "context_build_id": context_build_id or "",
        "model_used": llm_result.model_used,
        "prompt_tokens": llm_result.prompt_tokens,
        "completion_tokens": llm_result.completion_tokens,
        "snapshot_version": policy_version or 1,
        "latency_ms": latency_ms,
        "warnings": warnings,
        "spec_warnings": [],
        "outcome": outcome,
        "quote_figures": {
            "unit_price_before_discount": unit_price_before_discount,
            "discount_percent": discount_percent,
            "unit_price_after_discount": unit_price_after_discount,
            "total_price": total_price,
            "qty": qty,
            "selected_tier": selected_tier,
            "discount_policy_title": discount_policy_title,
            "warranty_months": warranty_months,
        },
    }
    created = await generated_contents_repo.create(doc)
    return _to_response(created, "quote_email")

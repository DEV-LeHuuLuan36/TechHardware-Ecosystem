from fastapi import APIRouter, Depends
from core.security import get_current_user
from typing import Any, Dict
from schemas import (
    AIChatRequest,
    AIChatResponse,
    AIChatMessage,
    CustomerReplyRequest,
    SalesScriptRequest,
    MarketingContentRequest
)
from services.ai import ai_service
from core.config import settings

router = APIRouter(prefix="/ai", tags=["ai"])

@router.post("/chat", response_model=AIChatResponse)
async def chat_with_ai(
    request: AIChatRequest,
    _user: Dict[str, Any] = Depends(get_current_user),
):
    messages = request.messages or []
    if not messages and request.message:
        messages = [AIChatMessage(role="user", content=request.message)]

    return await ai_service.chat(
        messages=messages,
        mode=request.mode or "qa",
        context_type=request.context_type,
        selected_product_ids=request.selected_product_ids
    )

@router.post("/generate-customer-reply", response_model=AIChatResponse)
async def generate_customer_reply(
    request: CustomerReplyRequest,
    _user: Dict[str, Any] = Depends(get_current_user),
):
    content = (
        f"Hãy soạn một câu trả lời hoàn chỉnh gửi khách hàng với phong cách {request.tone}.\n"
        f"Yêu cầu của khách hàng: \"{request.customer_query}\""
    )
    messages = [AIChatMessage(role="user", content=content)]
    return await ai_service.chat(
        messages=messages,
        mode="customer_reply",
        selected_product_ids=request.selected_product_ids
    )

@router.post("/generate-sales-script", response_model=AIChatResponse)
async def generate_sales_script(
    request: SalesScriptRequest,
    _user: Dict[str, Any] = Depends(get_current_user),
):
    content = (
        f"Hãy tạo kịch bản tư vấn và chốt sale cho nhân viên bán hàng với tình huống sau:\n"
        f"- Tình huống: \"{request.scenario}\"\n"
        f"- Đối tượng khách hàng mục tiêu: {request.target_customer}"
    )
    messages = [AIChatMessage(role="user", content=content)]
    return await ai_service.chat(
        messages=messages,
        mode="sales_script",
        selected_product_ids=request.selected_product_ids
    )

@router.post("/generate-marketing-content", response_model=AIChatResponse)
async def generate_marketing_content(
    request: MarketingContentRequest,
    _user: Dict[str, Any] = Depends(get_current_user),
):
    content = (
        f"Hãy tạo nội dung bài đăng truyền thông / marketing hấp dẫn:\n"
        f"- Sản phẩm / Chủ đề: \"{request.product_or_topic}\"\n"
        f"- Kênh đăng tải: {request.channel}\n"
        f"- Giọng văn: {request.tone}"
    )
    messages = [AIChatMessage(role="user", content=content)]
    return await ai_service.chat(
        messages=messages,
        mode="marketing_content",
        selected_product_ids=request.selected_product_ids
    )

@router.post("/refresh-context")
async def refresh_ai_context(
    _user: Dict[str, Any] = Depends(get_current_user),
):
    ai_service.refresh_context()
    return {"message": "Knowledge context cache invalidated and refreshed successfully"}

@router.get("/config")
async def get_ai_config(
    _user: Dict[str, Any] = Depends(get_current_user),
):
    return {
        "ollama_base_url": settings.OLLAMA_BASE_URL,
        "ollama_model": settings.OLLAMA_MODEL,
        "ollama_num_ctx": settings.OLLAMA_NUM_CTX,
        "active_provider": f"Ollama ({settings.OLLAMA_MODEL})",
        "features": [
            "Technical Hardware Q&A",
            "Customer Reply Generator",
            "Sales Script Generator",
            "Marketing Content Generator",
            "Grounded Hardware Advisory Engine Fallback"
        ]
    }


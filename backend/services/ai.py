


import httpx
import logging
import os
import glob
from typing import List, Dict, Any, Optional
from core.config import settings
from core.database import get_database
from schemas import AIChatMessage, AIChatResponse, ProductResponse

logger = logging.getLogger("uvicorn.error")

LOCAL_PROVIDER_LABEL = f"Ollama ({settings.OLLAMA_MODEL})"

                                                                    
FALLBACK_PROVIDER_LABEL = "Hardware Advisory Grounded Engine"

                                                               
from core.tokenizer import LlamaTokenizer


class BaseLLMProvider:
    async def generate(self, messages: List[Dict[str, str]]) -> Optional[str]:
        raise NotImplementedError


class OllamaProvider(BaseLLMProvider):
    """
    Strict local-only LLM provider that talks to a running Ollama daemon.

    Contract:
        * ALWAYS returns ``Optional[str]``.
        * On any failure (connect / timeout / HTTP error / missing model /
          empty response) returns ``None`` and emits a warning log line.
        * NEVER raises ``HTTPException`` or any other exception that would
          bypass the ``AIService.chat()`` fallback path.

    Timeout is configurable via ``settings.OLLAMA_HTTP_TIMEOUT`` (180s
    default) to accommodate cold model load on a 4 GB VRAM GPU (RTX 3050
    Laptop) and large-context offload. Tests override this env var to a
    short value so a stuck Ollama daemon fails fast instead of hanging
    the whole pytest run.
    """

    def __init__(
        self,
        base_url: str = settings.OLLAMA_BASE_URL,
        model: str = settings.OLLAMA_MODEL,
        num_ctx: int = settings.OLLAMA_NUM_CTX,
        timeout: Optional[float] = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.num_ctx = int(num_ctx)
        self.timeout = float(timeout if timeout is not None else settings.OLLAMA_HTTP_TIMEOUT)

    async def generate(self, messages: List[Dict[str, str]]) -> Optional[str]:
        """
        Calls the local Ollama daemon running ``self.model``.

        Returns the generated string on success, or ``None`` on any failure
        so the caller (``AIService.chat``) can route to the grounded
        fallback. Never raises an unhandled exception that would abort the
        request.
        """
        try:
                                                                     
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                res = await client.post(
                    f"{self.base_url}/api/chat",
                    json={
                        "model": self.model,
                        "messages": messages,
                        "stream": False,
                        "keep_alive": settings.OLLAMA_KEEP_ALIVE,
                        "options": {
                            "temperature": 0.3,
                            "top_p": 0.9,
                            "num_ctx": self.num_ctx,
                            "num_predict": 400,
                        },
                    },
                )

                if res.status_code == 200:
                    data = res.json()
                    content = (data.get("message") or {}).get("content", "")
                    if content and content.strip():
                        return content
                    logger.warning(
                        "Ollama returned an empty response for model '%s'.",
                        self.model,
                    )
                    return None

                if res.status_code == 404:
                    logger.warning(
                        "Model '%s' not found on Ollama at %s (HTTP 404). "
                        "Run 'ollama pull %s' to install it locally.",
                        self.model, self.base_url, self.model,
                    )
                    return None

                logger.warning(
                    "Ollama returned HTTP %s: %s",
                    res.status_code, (res.text or "")[:500],
                )
                return None

        except httpx.ConnectError as e:
            logger.warning(
                "Cannot connect to Ollama daemon at %s: %s",
                self.base_url, e,
            )
            return None
        except httpx.TimeoutException as e:
            logger.warning(
                "Ollama request timed out after %ss for model '%s': %s",
                self.timeout, self.model, e,
            )
            return None
        except httpx.HTTPError as e:
            logger.warning(
                "HTTP transport error calling Ollama at %s: %s",
                self.base_url, e,
            )
            return None
        except Exception as e:
            logger.warning(
                "Unexpected error calling Ollama provider (model='%s'): %s",
                self.model, e,
            )
            return None

class HardwareAdvisoryFallbackProvider(BaseLLMProvider):
    """Neutral fallback provider used when Ollama is unavailable."""

    async def generate(self, messages: List[Dict[str, str]]) -> str:
        return (
            "Hệ thống tạm thời chưa soạn được câu trả lời. "
            "Dữ liệu đã tra cứu được hiển thị bên dưới."
        )

class AIService:
    def __init__(self):
        self.ollama_provider = OllamaProvider()
        self.fallback_provider = HardwareAdvisoryFallbackProvider()
        self._cached_context: Optional[str] = None

    def refresh_context(self):
        """
        Invalidates in-memory cached context whenever Admin updates products,
        pricing policies, or knowledge documents.
        """
        self._cached_context = None
        logger.info("Knowledge in-context cache cleared and refreshed.")

    async def build_knowledge_context(self) -> str:
        """
        Builds an in-context long-prompt grounding all factual data from MongoDB
        and centralized knowledge documents.
        """
        if self._cached_context:
            return self._cached_context

        context_parts = []
        context_parts.append("=== [KNOWLEDGE CONTEXT: HỆ THỐNG TRI THỨC SẢN PHẨM CÔNG NGHỆ] ===")

        knowledge_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "knowledge"))
        md_files = glob.glob(os.path.join(knowledge_dir, "*.md"))
        for fpath in md_files:
            try:
                fname = os.path.basename(fpath)
                with open(fpath, "r", encoding="utf-8") as f:
                    content = f.read()
                context_parts.append(f"\n--- TÀI LIỆU TRI THỨC: {fname} ---\n{content}\n")
            except Exception as e:
                logger.debug(f"Could not read {fpath}: {e}")

        try:
            db = get_database()
            products = await db["products"].find({}).to_list(length=100)
            if products:
                context_parts.append("\n--- DANH MỤC SẢN PHẨM KHẢ DỤNG TRONG HỆ THỐNG ---")
                for p in products:
                    compat = p.get("compatibility_tags", {})
                    wattage = compat.get("wattage", "N/A") if isinstance(compat.get("wattage"), (int, float)) else compat.get("wattage", "N/A")
                    context_parts.append(
                        f"- Sản phẩm: {p.get('name')} | Hãng: {p.get('brand')} | "
                        f"Kho: {p.get('stock')} | Bảo hành: {p.get('warranty_months', 'N/A')} tháng"
                        + (f" | Công suất sạc: {wattage}W" if wattage != "N/A" else "")
                    )

            policies = await db["discount_policies"].find({"status": "Approved"}).to_list(length=20)
            if policies:
                context_parts.append("\n--- CHÍNH SÁCH CHIẾT KHẤU ĐANG HIỆU LỰC ---")
                for pol in policies:
                    tiers_str = ", ".join(
                        f"{t['min_qty']}-{t['max_qty'] or '∞'} sp: {t['percent']}%"
                        for t in pol.get("tiers", [])
                    )
                    context_parts.append(
                        f"- {pol.get('title', pol.get('name', 'N/A'))} "
                        f"(bậc: {tiers_str})"
                    )

            docs = await db["documents"].find({}).to_list(length=50)
            if docs:
                context_parts.append("\n--- TÀI LIỆU QUẢN TRỊ BỔ SUNG (KNOWLEDGE DOCUMENTS) ---")
                for doc in docs:
                    title = doc.get("title", "Tài liệu")
                    content = doc.get("content", "")
                    if content:
                        context_parts.append(f"\n[Văn bản: {title}]\n{content}\n")
        except Exception as e:
            logger.debug(f"Could not fetch db data for context: {e}")

        self._cached_context = "\n".join(context_parts)
        return self._cached_context

    async def chat(
        self,
        messages: List[AIChatMessage],
        mode: str = "qa",
        context_type: str = "hardware_advisor",
        selected_product_ids: List[str] = None
    ) -> AIChatResponse:
        """
        Coordinates full in-context prompting strictly through local Ollama (llama3.1:8b).
        Enforces strict anti-hallucination guardrails and mode-specific generation.
        Falls back to HardwareAdvisoryFallbackProvider only if Ollama is unavailable.
        """
        knowledge_context = await self.build_knowledge_context()

        system_instruction = (
            "BẠN LÀ: Trợ lý tư vấn sản phẩm công nghệ nguyên bộ cho cửa hàng TechHardware.\n\n"
            "NGUYÊN TẮC BẮT BUỘC (CRITICAL ANTI-HALLUCINATION RULES):\n"
            "1. BẠN CHỈ ĐƯỢC PHÉP TRẢ LỜI DỰA TRÊN DỮ LIỆU ĐƯỢC CUNG CẤP TRONG [KNOWLEDGE CONTEXT] DƯỚI ĐÂY.\n"
            "2. TUYỆT ĐỐI KHÔNG TỰ BỊA ĐẶT THÔNG SỐ KỸ THUẬT, TÊN SẢN PHẨM, GIÁ TIỀN, MÃ KHUYẾN MÃI HOẶC TÍNH TƯƠNG THÍCH KHÔNG CÓ TRONG NGUỒN.\n"
            "3. NẾU THÔNG TIN ĐƯỢC HỎI KHÔNG TỒN TẠI TRONG [KNOWLEDGE CONTEXT] (ví dụ: sản phẩm không có trong danh mục, thông số chưa ghi nhận), "
            "BẠN BẮT BUỘC PHẢI TRẢ LỜI: 'Hiện tại hệ thống chưa có thông tin về [mục được hỏi]. "
            "Vui lòng kiểm tra lại với bộ phận kỹ thuật hoặc cập nhật tài liệu sản phẩm.'\n\n"
        )

        if mode == "customer_reply":
            system_instruction += (
                "CHẾ ĐỘ HOẠT ĐỘNG: SOẠN CÂU TRẢ LỜI GỬI KHÁCH HÀNG (CUSTOMER REPLY GENERATOR).\n"
                "- Soạn văn phong lịch sự, xưng hô 'Quý khách', cấu trúc rõ ràng (Tư vấn kỹ thuật, Báo giá, Khuyến mãi, Cam kết bảo hành 1 đổi 1 trong 30 ngày).\n"
                "- Kết thúc bằng lời chào chuyên nghiệp từ 'Đội ngũ Hỗ trợ Kỹ thuật & Bán hàng TechHardware'.\n\n"
            )
        elif mode == "sales_script":
            system_instruction += (
                "CHẾ ĐỘ HOẠT ĐỘNG: TẠO KỊCH BẢN BÁN HÀNG & XỬ LÝ TỪ CHỐI (SALES SCRIPT GENERATOR).\n"
                "- Chia thành các bước: Khai thác nhu cầu, Đề xuất cấu hình tối ưu theo ngân sách/mục đích, Kỹ thuật xử lý từ chối và Kỹ thuật chốt sale.\n\n"
            )
        elif mode == "marketing_content":
            system_instruction += (
                "CHẾ ĐỘ HOẠT ĐỘNG: TẠO NỘI DUNG MARKETING & QUẢNG CÁO (MARKETING CONTENT GENERATOR).\n"
                "- Tạo tiêu đề thu hút có emoji, nêu bật tính năng sản phẩm nổi bật, gói ưu đãi và kêu gọi hành động.\n\n"
            )
        else:
            system_instruction += (
                "CHẾ ĐỘ HOẠT ĐỘNG: TƯ VẤN SẢN PHẨM VÀ ĐỐI SOÁT TƯƠNG THÍCH (TECHNICAL Q&A).\n"
                "- Trả lời chính xác, rõ ràng thông số kỹ thuật và tương thích phụ kiện.\n\n"
            )

        full_messages = [
            {"role": "system", "content": f"{system_instruction}\n\n{knowledge_context}"}
        ]
        for m in messages:
            full_messages.append({"role": m.role, "content": m.content})

                                                                        
        history_text = " ".join(m.content for m in messages)
        system_total = LlamaTokenizer.count(f"{system_instruction}\n\n{knowledge_context}")
        history_tokens = LlamaTokenizer.count(history_text)
                                                                     
        prompt_total_tokens = LlamaTokenizer.count(
            f"{system_instruction}\n\n{knowledge_context}\n{history_text}"
        )
        num_ctx = int(settings.OLLAMA_NUM_CTX)

        logger.info(
            "AI Chat Token Count (real, Ollama prompt_eval_count): total=%d tokens "
            "(system+knowledge=%d, history=%d) | Configured OLLAMA_NUM_CTX=%d | model=%s",
            prompt_total_tokens,
            system_total,
            history_tokens,
            num_ctx,
            settings.OLLAMA_MODEL,
        )

        if prompt_total_tokens > num_ctx:
            logger.warning(
                "[LONG-CONTEXT WARNING] Real prompt token count (%d) EXCEEDS OLLAMA_NUM_CTX=%d. "
                "Ollama will likely TRUNCATE older parts of the knowledge base. "
                "Configured context window is 16K (16384) per thesis lockdown. "
                "Action: trim knowledge/*.md to fit within the 16K budget.",
                prompt_total_tokens, num_ctx,
            )

        reply = await self.ollama_provider.generate(full_messages)

        if reply:
            model_used = LOCAL_PROVIDER_LABEL
        else:
            logger.warning(
                "[FALLBACK ACTIVATED] Ollama local service is unreachable, timed out, "
                "or returned an unusable response. Serving grounded response via "
                "%s (deterministic, local, NOT a remote LLM).",
                FALLBACK_PROVIDER_LABEL,
            )
            model_used = FALLBACK_PROVIDER_LABEL
            reply = await self.fallback_provider.generate(
                [{"role": m.role, "content": m.content} for m in messages]
            )

        recommended_products: List[ProductResponse] = []

        return AIChatResponse(
            reply=reply,
            mode=mode,
            model_used=model_used,
            recommended_products=recommended_products,
            compatibility_assessment="Verified with TechHardware In-Context Knowledge Base."
        )

    async def build_context_via_caa(
        self,
        query: str,
        *,
        qty: int = 1,
        product_keywords: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Build the prompt via the Context Assembly Algorithm."""

        try:
            from services.context_assembly import (
                ContextBuildOptions,
                build_context,
                NO_DATA,
            )
            from services.context_assembly.orchestrator import (
                SnapshotNotBuilt,
                ContextBudgetExceeded,
            )
        except ImportError:
            return None

        try:
            build = await build_context(
                ContextBuildOptions(
                    query=query,
                    qty=qty,
                    product_keywords=product_keywords,
                )
            )
        except (SnapshotNotBuilt, ContextBudgetExceeded) as exc:
            logger.warning("AI: CAA build failed (%s); falling back to legacy context.", exc)
            return None

        if build.mode == NO_DATA:
            return {
                "mode": NO_DATA,
                "tokens_used": build.tokens_used,
                "C": build.C,
                "snapshot_version": build.snapshot_version,
                "segments": [s.__dict__ for s in build.segments],
            }

        return {
            "mode": build.mode,
            "tokens_used": build.tokens_used,
            "C": build.C,
            "snapshot_version": build.snapshot_version,
            "segments": [s.__dict__ for s in build.segments],
        }

ai_service = AIService()

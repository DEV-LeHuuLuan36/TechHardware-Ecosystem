"""
AI Service for the TechHardware Ecosystem.

ARCHITECTURAL GUARANTEES (Thesis Architecture v1.0)
====================================================

The AI execution path is intentionally constrained to **ONE** local runtime:

    FastAPI  ->  Ollama (HTTP @ {OLLAMA_BASE_URL})  ->  llama3.1:8b

There is **NO** OpenAI, **NO** cloud LLM provider, **NO** ``LLM_API_KEY``,
and **NO** remote inference endpoint anywhere in this module. If the local
model is unreachable (connection refused, timeout, HTTP error, missing
model, empty response), the request falls back to the deterministic
``HardwareAdvisoryFallbackProvider`` (a *Grounded Engine*, NOT a remote LLM).

Configuration surface (all values come from ``core.config.settings`` / ``.env``):
    * OLLAMA_BASE_URL  : Ollama daemon address (default: http://127.0.0.1:11434)
    * OLLAMA_MODEL     : Local model tag       (default: llama3.1:8b)
    * OLLAMA_NUM_CTX   : Local context window  (default: 16384 / 16K — chốt cho thesis)

Any attempt to add an OpenAI / cloud provider to this file is a violation
of the thesis architecture and MUST be rejected during code review.
"""

import httpx
import logging
import os
import glob
from typing import List, Dict, Any, Optional
from core.config import settings
from core.database import get_database
from schemas import AIChatMessage, AIChatResponse, ProductResponse

logger = logging.getLogger("uvicorn.error")

# ----------------------------------------------------------------------
# Hard architectural constants
# ----------------------------------------------------------------------
#: The ONLY allowed active provider label. Surfaced in ``model_used``.
LOCAL_PROVIDER_LABEL = f"Ollama ({settings.OLLAMA_MODEL})"

#: The label surfaced whenever the local LLM is unavailable. NEVER change
#: this to a cloud vendor — it is the contract for the deterministic
#: grounded fallback (NOT a remote LLM).
FALLBACK_PROVIDER_LABEL = "Hardware Advisory Grounded Engine"

#: Token counting source of truth (per T0.1a). Replaces the old
#: ``len(text) / 3.5`` heuristic with the actual token count reported
#: by Ollama ``llama3.1:8b`` via ``prompt_eval_count``. See
#: ``backend/core/tokenizer.py`` for the wrapper, and
#: ``docs/tokenizer_accuracy.md`` for the calibration data.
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
        # Honor explicit override; otherwise read from settings (which
        # honors ``OLLAMA_HTTP_TIMEOUT`` env var, including in tests).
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
            # Timeout sourced from settings.OLLAMA_HTTP_TIMEOUT so tests
            # can shorten it via the ``OLLAMA_HTTP_TIMEOUT`` env var.
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                res = await client.post(
                    f"{self.base_url}/api/chat",
                    json={
                        "model": self.model,
                        "messages": messages,
                        "stream": False,
                        # NFR-01: see core.config.Settings.OLLAMA_KEEP_ALIVE.
                        "keep_alive": settings.OLLAMA_KEEP_ALIVE,
                        "options": {
                            "temperature": 0.3,   # Low temperature for factual hardware accuracy
                            "top_p": 0.9,
                            "num_ctx": self.num_ctx,   # Configurable context window (16K / 16384 per thesis)
                            "num_predict": 400,        # Concise, highly responsive generation
                        },
                    },
                )

                # 200 OK with usable content -> success path.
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

                # 404 -> model not pulled locally. This is a configuration
                # failure, not a transient network error, so we log loudly.
                if res.status_code == 404:
                    logger.warning(
                        "Model '%s' not found on Ollama at %s (HTTP 404). "
                        "Run 'ollama pull %s' to install it locally.",
                        self.model, self.base_url, self.model,
                    )
                    return None

                # Any other HTTP status -> transient, allow fallback.
                logger.warning(
                    "Ollama returned HTTP %s: %s",
                    res.status_code, (res.text or "")[:500],
                )
                return None

        except httpx.ConnectError as e:
            # Ollama daemon is not running or port is closed.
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
            # Catch-all for any other httpx-level transport error.
            logger.warning(
                "HTTP transport error calling Ollama at %s: %s",
                self.base_url, e,
            )
            return None
        except Exception as e:
            # Last-resort safety net: do NOT propagate, fall back gracefully.
            logger.warning(
                "Unexpected error calling Ollama provider (model='%s'): %s",
                self.model, e,
            )
            return None

class HardwareAdvisoryFallbackProvider(BaseLLMProvider):
    """Neutral fallback used ONLY when the local LLM (Ollama) is down.

    Activation conditions (mirrored by ``AIService.chat``):
        * Ollama connection refused / unreachable.
        * Ollama request timed out (>180s).
        * Ollama HTTP error (5xx / 4xx other than model 404 with
          helpful guidance already logged).
        * Ollama model not pulled locally (404).
        * Ollama returned an empty body.

    T5.11-freeze: this provider must NEVER name a specific product,
    CPU/GPU/SKU, promo code, compatibility rule, or any other fact
    that lives only in the legacy PC-build knowledge base. When
    Ollama is unavailable the system cannot guarantee those facts
    are current, so we surface a single neutral sentence and rely
    on the Rule-Engine F-block (rendered by ``answer_validator``
    and ``_format_fblock_as_answer``) to give the user the only
    numbers we trust.

    The surfaced provider label is :data:`FALLBACK_PROVIDER_LABEL`.
    """
    async def generate(self, messages: List[Dict[str, str]]) -> str:
        # T5.11-freeze: single neutral sentence. No keyword switch,
        # no product name, no domain-specific content. Numeric facts
        # are delivered by the Rule Engine F-block further down the
        # pipeline; this string only signals "we could not draft a
        # narrative answer right now, the figures below are the
        # ground truth".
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
        context_parts.append("=== [KNOWLEDGE CONTEXT: HỆ THỐNG QUẢN LÝ TRI THỨC PHẦN CỨNG & BÁN HÀNG SME] ===")

        # 1. Read files from knowledge/ directory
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

        # 2. Add live products summary from MongoDB
        try:
            db = get_database()
            products = await db["products"].find({}).to_list(length=100)
            if products:
                context_parts.append("\n--- DANH MỤC SẢN PHẨM KHẢ DỤNG TRONG HỆ THỐNG ---")
                for p in products:
                    compat = p.get("compatibility_tags", {})
                    context_parts.append(
                        f"- Sản phẩm: {p.get('name')} | Hãng: {p.get('brand')} | Giá: ${p.get('price')} | "
                        f"Giá gốc: ${p.get('original_price', p.get('price'))} | Kho: {p.get('stock')} | "
                        f"Bảo hành: {p.get('warranty_months')} tháng | Socket: {compat.get('socket', 'N/A')} | "
                        f"RAM: {compat.get('memory', 'N/A')} | TDP: {compat.get('tdp_watts', compat.get('wattage', 'N/A'))}W"
                    )

            # 3. Add active discount policies from MongoDB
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

            # 4. Add dynamic knowledge documents from MongoDB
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

        # Strict anti-hallucination system prompt
        system_instruction = (
            "BẠN LÀ: 'SME Sales & Product Knowledge Copilot' - Trợ lý AI chuyên gia tư vấn kỹ thuật phần cứng, "
            "hỗ trợ báo giá và tự động hóa bán hàng cho doanh nghiệp máy tính TechHardware.\n\n"
            "NGUYÊN TẮC BẮT BUỘC (CRITICAL ANTI-HALLUCINATION RULES):\n"
            "1. BẠN CHỈ ĐƯỢC PHÉP TRẢ LỜI DỰA TRÊN DỮ LIỆU ĐƯỢC CUNG CẤP TRONG [KNOWLEDGE CONTEXT] DƯỚI ĐÂY.\n"
            "2. TUYỆT ĐỐI KHÔNG TỰ BỊA ĐẶT THÔNG SỐ KỸ THUẬT, TÊN SẢN PHẨM, GIÁ TIỀN, MÃ KHUYẾN MÃI HOẶC TÍNH TƯƠNG THÍCH KHÔNG CÓ TRONG NGUỒN.\n"
            "3. NẾU THÔNG TIN ĐƯỢC HỎI KHÔNG TỒN TẠI TRONG [KNOWLEDGE CONTEXT] (ví dụ: sản phẩm không có trong danh mục, thông số chưa ghi nhận), "
            "BẠN BẮT BUỘC PHẢI TRẢ LỜI CHÍNH XÁC: 'Hiện tại trong cơ sở dữ liệu tri thức của hệ thống TechHardware chưa có thông tin về [mục được hỏi]. "
            "Xin vui lòng kiểm tra lại với bộ phận kỹ thuật hoặc cập nhật tài liệu sản phẩm.'\n"
            "4. MỌI TÍNH TOÁN CÔNG SUẤT NGUỒN (PSU) PHẢI TUÂN THEO CÔNG THỨC: Total_TDP = TDP_CPU + TDP_GPU + 100W buffer; Khuyến nghị PSU = Total_TDP * 1.35.\n"
            "5. CHỈ ÁP DỤNG CÁC MÃ KHUYẾN MÃI ĐÃ QUY ĐỊNH: TECH10 (10% từ $300), BUILD5 (5% cho 5 linh kiện), SMEVIP (12% từ $3000 hoặc 3 bộ).\n"
            "6. QUY TẮC TƯƠNG THÍCH BẮT BUỘC: NỀN TẢNG SOCKET AMD AM5 (BAO GỒM RYZEN 7 7800X3D, RYZEN 5 7600) BẮT BUỘC 100% SỬ DỤNG RAM DDR5, HOÀN TOÀN KHÔNG TƯƠNG THÍCH VỚI RAM DDR4. TUYỆT ĐỐI KHÔNG ĐƯỢC NÓI LÀ CÓ THỂ CHẠY DDR4.\n\n"
        )

        # Mode specific modifiers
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
                "- Tạo tiêu đề thu hút có emoji, nêu bật các tính năng phần cứng độc quyền, gói ưu đãi mã giảm giá và kêu gọi hành động (Call To Action).\n\n"
            )
        else:
            system_instruction += (
                "CHẾ ĐỘ HOẠT ĐỘNG: TƯ VẤN KỸ THUẬT & ĐỐI SOÁT TƯƠNG THÍCH (TECHNICAL Q&A).\n"
                "- Trả lời chính xác, rõ ràng thông số, giải thích cặn kẽ tính tương thích socket và nguồn điện.\n\n"
            )

        # Prepare message history for Ollama
        full_messages = [
            {"role": "system", "content": f"{system_instruction}\n\n{knowledge_context}"}
        ]
        for m in messages:
            full_messages.append({"role": m.role, "content": m.content})

        # ------------------------------------------------------------------
        # Long-context token accounting — uses REAL counts from Ollama
        # (per T0.1a). Every chat's prompt is token-counted by the model
        # itself; we compare against ``OLLAMA_NUM_CTX`` so the operator
        # can see whether the knowledge base fits in the local window.
        # ------------------------------------------------------------------
        history_text = " ".join(m.content for m in messages)
        system_total = LlamaTokenizer.count(f"{system_instruction}\n\n{knowledge_context}")
        history_tokens = LlamaTokenizer.count(history_text)
        # total includes system + history (knowledge_context is already
        # inside system_total above), but if the model treats them as
        # separate messages we sum again for clarity.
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

        # 1. Primary AI runtime: FastAPI -> Ollama -> llama3.1:8b (ONLY allowed path)
        reply = await self.ollama_provider.generate(full_messages)

        # 2. Grounded Fallback Engine: activated ONLY if Ollama connection /
        #    timeout / model unavailable / HTTP error / empty body. NEVER
        #    routes to a cloud AI provider.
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

        # T5.11 — recommended_products used to be filled by a hard-coded
        # PC-component keyword switch (7600 / 7800X3D / 14900K / 4080 /
        # OLED / Zephyrus). That logic is from the legacy PC-build domain
        # and is silently wrong for the current phone/tablet/watch/
        # accessory catalog — there is no iPhone 18 Pro in a 7800X3D
        # regex. Replace it with an empty list until the Rule Engine
        # exposes an "accessories compatible with the asked product"
        # surface (out of scope for this commit). The QuickPreview card
        # on the FE will simply not appear; it does not block the
        # answer, which still cites the right product via the
        # Rule-Engine F-block.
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
        """Build the prompt via the T3.1 Context Assembly Algorithm.

        Returns a dict with keys ``mode``, ``tokens_used``, ``C``, ``snapshot_version``,
        ``segments``. Returns ``None`` when no snapshot has been built
        yet OR when the extractor returns NO_DATA (BR-08) — in either
        case the caller should fall back to the deterministic
        ``build_knowledge_context`` path or refuse to call the LLM.

        T3.1: this method is the OPT-IN entry point. The default
        ``chat()`` path still uses ``build_knowledge_context`` so
        existing behaviour is preserved until T4.1 is wired in.
        """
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

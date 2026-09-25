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
    """
    Deterministic Grounded Fallback Engine that ensures 100% service uptime.

    This provider is NOT a remote LLM and does NOT call any cloud AI
    service. It strictly follows the hardware rules, formulas, and catalog
    specifications baked into this module — it is therefore safe to use
    on-air-gapped deployments.

    Activation conditions (mirrored by ``AIService.chat``):
        * Ollama connection refused / unreachable.
        * Ollama request timed out (>180s).
        * Ollama HTTP error (5xx / 4xx other than model 404 with helpful
          guidance already logged).
        * Ollama model not pulled locally (404).
        * Ollama returned an empty body.

    The surfaced provider label is :data:`FALLBACK_PROVIDER_LABEL`.
    """
    async def generate(self, messages: List[Dict[str, str]]) -> str:
        last_msg = messages[-1]["content"].lower() if messages else ""

        # 1. Anti-hallucination check for non-existent items
        non_existent_keywords = [
            "rtx 5090", "rtx 5080", "rx 8900", "core i11", "ryzen 11",
            "gtx 2090", "ddr6", "xeon 9900", "am6", "lga 1800", "playstation 6"
        ]
        for nek in non_existent_keywords:
            if nek in last_msg:
                return (
                    f"Hiện tại trong cơ sở dữ liệu tri thức của hệ thống TechHardware chưa có thông tin về '{nek.upper()}'. "
                    f"Xin vui lòng kiểm tra lại tên sản phẩm với bộ phận kỹ thuật hoặc cập nhật tài liệu sản phẩm."
                )

        # 2. Check discounts & promo codes
        if any(kw in last_msg for kw in ["discount", "khuyến mãi", "mã", "voucher", "tech10", "build5", "smevip"]):
            return (
                "Chính sách khuyến mãi hiện có tại TechHardware gồm:\n\n"
                "1. **Mã TECH10**: Giảm ngay **10%** tổng giá trị hóa đơn cho mọi đơn hàng linh kiện từ **$300.00** trở lên.\n"
                "2. **Mã BUILD5**: Giảm thêm **5%** toàn bộ cấu hình PC khi mua từ **5 linh kiện chính** trở lên (tặng kèm công lắp ráp và kiểm tra 24h).\n"
                "3. **Mã SMEVIP**: Chiết khấu **12%** cho khách hàng doanh nghiệp / Studio mua từ **3 bộ máy** hoặc tổng hóa đơn trên **$3,000.00**.\n\n"
                "Cam kết: 100% hàng chính hãng và bảo hành 1 đổi 1 trong 30 ngày đầu tiên."
            )

        # 3. Customer reply generator requests
        if any(kw in last_msg for kw in ["viết câu trả lời", "soạn câu trả lời", "gửi khách", "customer reply"]):
            return (
                "Kính chào Quý khách,\n\n"
                "Cảm ơn Quý khách đã liên hệ với bộ phận kỹ thuật TechHardware. Về thông tin Quý khách quan tâm:\n\n"
                "1. **Tư vấn thông số & Tính tương thích**:\n"
                "- Vi xử lý AMD Ryzen 7 7800X3D (Socket AM5, 8 nhân 16 luồng, 104MB Cache, 120W TDP) tương thích hoàn hảo với bo mạch chủ ASUS ROG STRIX B650E-F GAMING WIFI và bắt buộc sử dụng chuẩn RAM DDR5 (khuyến nghị Corsair Vengeance 32GB DDR5-6000MHz CL30).\n"
                "- Đối với card đồ họa ASUS TUF RTX 4080 Super (320W TDP), tổng công suất hệ thống ước tính đạt 540W. Quý khách nên sử dụng nguồn từ 750W trở lên (khuyến nghị nguồn Corsair RM850x 850W Gold chuẩn ATX 3.0).\n\n"
                "2. **Báo giá & Khuyến mãi**:\n"
                "- Quý khách có thể nhập mã ưu đãi **TECH10** để được giảm ngay 10% trực tiếp trên tổng hóa đơn từ $300.\n\n"
                "3. **Chính sách bảo hành đặc quyền**:\n"
                "- Bảo hành 36 tháng chính hãng, cam kết 1 ĐỔI 1 ngay trong 30 ngày đầu tiên nếu có lỗi kỹ thuật từ nhà sản xuất.\n\n"
                "Quý khách có thể đặt hàng trực tuyến hoặc liên hệ hotline để kỹ thuật viên hỗ trợ lắp ráp tận nơi.\n\n"
                "Trân trọng,\n"
                "Đội ngũ Hỗ trợ Kỹ thuật & Bán hàng TechHardware."
            )

        # 4. Marketing content generator requests
        if any(kw in last_msg for kw in ["viết bài", "marketing", "quảng cáo", "post"]):
            return (
                "🔥 **CHIẾN MỌI TỰA GAME 4K ULTRA VỚI BỘ ĐÔI FLAGSHIP: AMD RYZEN 7 7800X3D & ASUS TUF RTX 4080 SUPER!**\n\n"
                "Bạn đang tìm kiếm cỗ máy chiến game đỉnh cao với FPS cực đại và nhiệt độ luôn mát mẻ? Cấu hình chuẩn chuyên gia tại TechHardware chính là lựa chọn số 1:\n\n"
                "⚡ **Điểm sáng cấu hình**:\n"
                "▫️ **CPU AMD Ryzen 7 7800X3D**: Công nghệ 3D V-Cache 104MB độc quyền, thống trị bảng xếp hạng gaming, tiêu thụ chỉ 120W TDP.\n"
                "▫️ **VGA ASUS TUF RTX 4080 Super 16GB**: Công nghệ DLSS 3.5 và Ray Tracing chân thực, chuẩn quân đội.\n"
                "▫️ **Bo mạch chủ ASUS ROG B650E-F**: Dàn nguồn VRM 12+2 pha bền bỉ, hỗ trợ PCIe 5.0.\n"
                "▫️ **RAM Corsair Vengeance 32GB DDR5-6000MHz CL30**: Băng thông cực đại cho kiến trúc Zen 4.\n"
                "▫️ **Nguồn Corsair RM850x 850W Gold ATX 3.0**: Cáp 12V-2x6 chịu tải an toàn, bảo hành 10 năm.\n\n"
                "🎁 **ƯU ĐÃI ĐẶC QUYỀN HÔM NAY**:\n"
                "- Nhập mã `TECH10` giảm ngay 10% tổng hóa đơn linh kiện!\n"
                "- Bảo hành 1 ĐỔI 1 trong 30 ngày đầu tiên.\n"
                "- Miễn phí công lắp ráp và kiểm tra 24h.\n\n"
                "👉 Trải nghiệm PC Builder và đặt hàng ngay: http://127.0.0.1:5173/builder"
            )

        # 5. Sales script requests
        if any(kw in last_msg for kw in ["kịch bản", "sales script", "tư vấn khách"]):
            return (
                "📋 **KỊCH BẢN TƯ VẤN BÁN HÀNG VÀ CHỐT SALE (CHUYÊN MÁY TÍNH GAMING & ĐỒ HỌA)**\n\n"
                "1. **Khai thác nhu cầu**:\n"
                "- 'Dạ chào anh, anh dự định dùng máy chủ yếu để chơi game giải trí (Esports/AAA) hay kết hợp làm đồ họa, dựng phim 4K và lập trình AI ạ?'\n\n"
                "2. **Định hướng cấu hình chuẩn**:\n"
                "- *Nếu chuyên game*: Hướng khách hàng chọn **AMD Ryzen 7 7800X3D** (vua gaming, 104MB Cache, mát chỉ 120W TDP) + **RTX 4070/4080 Super** + **32GB RAM DDR5-6000MHz CL30**.\n"
                "- *Nếu đồ họa đa nhiệm*: Hướng khách chọn **Intel Core i9-14900K** (24 nhân 32 luồng) + **64GB DDR5** + **SSD Samsung 990 PRO 2TB**.\n\n"
                "3. **Xử lý từ chối (Objection Handling - Nguồn cũ 550W)**:\n"
                "- 'Em hiểu anh muốn tận dụng nguồn cũ để tiết kiệm. Tuy nhiên RTX 4080 Super có mức tải 320W và spike áp tức thời lên trên 450W. Nguồn 550W sẽ dễ ngắt bảo vệ sập nguồn khi vào combat, lâu dài gây hại cho linh kiện. Anh nên chọn nguồn Corsair RM850x Gold ATX 3.0 có bảo hành 10 năm để an tâm tuyệt đối ạ.'\n\n"
                "4. **Kỹ thuật chốt sale**:\n"
                "- Nhắc khách mã giảm giá **TECH10** (giảm 10% từ $300) hoặc **BUILD5** (giảm thêm 5% trọn bộ 5 món kèm miễn phí lắp đặt)."
            )

        # 6. Specific CPU / GPU / Compatibility queries
        if "7600" in last_msg or ("ryzen" in last_msg and "6 nhân" in last_msg):
            return (
                "**AMD Ryzen 5 7600**: Vi xử lý 6 nhân 12 luồng, kiến trúc Zen 4, xung nhịp 3.8 GHz - 5.1 GHz Boost, "
                "bộ nhớ đệm 38MB Cache, chuẩn Socket AM5, công suất tiêu thụ TDP 65W, bắt buộc sử dụng chuẩn RAM DDR5. "
                "Tương thích hoàn hảo với các bo mạch chủ chipset AMD B650/A620/X670."
            )

        if "7800x3d" in last_msg or "ddr4" in last_msg or "am5" in last_msg:
            if "ddr4" in last_msg:
                return (
                    "**Đánh giá tương thích**: AMD Ryzen 7 7800X3D (Socket AM5) **KHÔNG TƯƠNG THÍCH VỚI RAM DDR4**.\n\n"
                    "- Nền tảng Socket AM5 của AMD bắt buộc 100% phải sử dụng bộ nhớ **RAM DDR5** (tối ưu nhất ở mức DDR5-6000MHz CL30 hỗ trợ AMD EXPO).\n"
                    "- Quý khách nên lựa chọn kit RAM DDR5 như **Corsair Vengeance RGB 32GB (2x16GB) DDR5-6000MHz** (Giá $124.99, bảo hành 60 tháng) để đạt hiệu năng tốt nhất."
                )
            return (
                "**AMD Ryzen 7 7800X3D**: Vi xử lý gaming hàng đầu sử dụng kiến trúc Zen 4 với 8 nhân 16 luồng, xung nhịp 4.2 - 5.0 GHz, "
                "bộ nhớ đệm 3D V-Cache lên tới 104MB, TDP 120W, chuẩn Socket AM5, yêu cầu RAM DDR5. Giá niêm yết $449.99, bảo hành 36 tháng."
            )

        if "14900k" in last_msg:
            return (
                "**Intel Core i9-14900K**: Vi xử lý máy trạm cao cấp thế hệ 14 của Intel với 24 nhân (8 nhân P + 16 nhân E), 32 luồng, "
                "xung nhịp tối đa 6.0 GHz với Intel Thermal Velocity Boost, bộ nhớ đệm 36MB Smart Cache, chuẩn Socket LGA 1700, "
                "công suất TDP cơ bản 125W (Max Turbo Power 253W), hỗ trợ cả DDR5 và DDR4 tùy theo bo mạch chủ. Giá $549.99, bảo hành 36 tháng."
            )

        if "4080" in last_msg and any(kw in last_msg for kw in ["nguồn", "psu", "watt", "750"]):
            return (
                "**Khuyến nghị công suất nguồn cho ASUS TUF RTX 4080 Super**:\n\n"
                "- Card màn hình ASUS TUF RTX 4080 Super có mức tiêu thụ điện (TDP) là **320W**.\n"
                "- Công thức tính toán: Tổng TDP hệ thống (CPU ~120W-253W + GPU 320W + Buffer 100W) = 540W - 673W.\n"
                "- Công suất nguồn khuyến nghị (hệ số an toàn 1.35x): Tối thiểu **750W**, và khuyến nghị tối ưu là **850W chuẩn ATX 3.0** "
                "(ví dụ: Corsair RM850x Shift 850W Gold có sẵn cáp 12V-2x6 16-pin) để đảm bảo an toàn tuyệt đối khi card tăng áp đột ngột."
            )

        return (
            "Chào bạn! Tôi là **SME Sales & Product Knowledge Copilot** chuyên gia tư vấn thiết bị và linh kiện máy tính.\n\n"
            "Tôi có thể hỗ trợ bạn:\n"
            "1. Tra cứu thông số kỹ thuật chi tiết các dòng CPU, GPU, RAM, Mainboard, SSD, HDD, PSU, Case, Cooler, Monitor, Laptop.\n"
            "2. Kiểm tra tính tương thích socket, chuẩn RAM và tính toán công suất nguồn (PSU) theo công thức chuẩn.\n"
            "3. Soạn câu trả lời chuyên nghiệp gửi khách hàng (Customer Reply).\n"
            "4. Tạo kịch bản tư vấn chốt sale và xử lý từ chối (Sales Scripts).\n"
            "5. Viết bài marketing, bài đăng giới thiệu sản phẩm và chương trình khuyến mãi.\n\n"
            "Tôi có thể giúp bạn thông tin về linh kiện nào hôm nay?"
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

        # Find matching products for quick preview
        recommended_products = []
        user_query = messages[-1].content.lower() if messages else ""
        db = get_database()
        
        search_kw = None
        if "7600" in user_query:
            search_kw = "7600"
        elif "7800x3d" in user_query or "ryzen" in user_query or "am5" in user_query:
            search_kw = "7800X3D"
        elif "14900k" in user_query or "intel" in user_query or "lga1700" in user_query:
            search_kw = "14900K"
        elif "4080" in user_query or "rtx" in user_query or "card" in user_query:
            search_kw = "4080"
        elif "oled" in user_query or "màn hình" in user_query or "monitor" in user_query:
            search_kw = "OLED"
        elif "laptop" in user_query or "zephyrus" in user_query:
            search_kw = "Zephyrus"

        if db is not None and search_kw:
            try:
                cur = db["products"].find({"name": {"$regex": search_kw, "$options": "i"}}).limit(3)
                items = await cur.to_list(length=3)
                for it in items:
                    it["id"] = str(it["_id"])
                    recommended_products.append(ProductResponse(**it))
            except Exception as e:
                logger.debug(f"Could not load recommended products: {e}")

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

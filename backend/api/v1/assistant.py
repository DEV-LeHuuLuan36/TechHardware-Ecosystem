

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from core.rbac_team import can_access_message
from core.security import get_current_user
from middleware.rate_limit import rate_limit_assistant_dep
from repositories.context_builds import context_build_repo
from repositories.documents import audit_log_repo
from repositories.messages import messages_repo
from repositories.products import product_repo
from schemas import (
    AssistantAskRequest,
    AssistantAskResponse,
    AssistantCitation,
    AssistantCitationDetail,
    AssistantCitationsResponse,
    FeedbackRequest,
    FeedbackResponse,
)
from services.answer_validator import (
    ValidationFinding,
    validate_answer,
)
from services.assistant_queue import AssistantQueue
from services.conversation_state import update_state_from_turn
from services.llm_gateway import LLMRequest, LLMStreamEvent, llm_gateway

logger = logging.getLogger("ipksa.assistant")

_queue: AssistantQueue | None = None


def get_assistant_queue() -> AssistantQueue:
    """Return the singleton :class:`AssistantQueue`.

    Module-level singletons in Python are easy to make a mistake
    with (multiple ``AssistantQueue()`` per test file if a fixture
    reloads the module). Centralising the construction here keeps
    the contract obvious to readers.
    """
    global _queue
    if _queue is None:
        _queue = AssistantQueue()
    return _queue


router = APIRouter(prefix="/assistant", tags=["assistant"])


@router.get(
    "/suggestions",
    summary="Ranked, mode-specific in-context question prompts.",
)
async def get_assistant_suggestions(
    mode: str = Query("qa", description="qa | customer_reply | sales_script | marketing"),
    limit: int = Query(3, ge=1, le=5),
    user_id: Optional[str] = Query(None, description="Caller id; used to vary the returned set"),
    _user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    from services.assistant_suggestions import build_suggestions
    from repositories.knowledge_snapshots import knowledge_snapshot_repo

    snap = await knowledge_snapshot_repo.get_latest()
    snapshot_version = int((snap or {}).get("snapshot_version") or 0)
    return await build_suggestions(
        snapshot_version=snapshot_version,
        mode=mode,
        limit=limit,
        user_id=user_id or str(_user.get("id") or _user.get("_id") or ""),
    )



                                                                   
_RULE_ENGINE_FALLBACK_BODY = (
    "Hệ thống tạm thời chưa soạn được câu trả lời. "
    "Dữ liệu đã tra cứu được hiển thị bên dưới."
)

_TONE_GUIDES: dict[str, str] = {
    "friendly": (
        "[GIỌNG VĂN: THÂN THIỆN]\n"
        "- Xưng 'em', gọi khách là 'anh/chị'; giọng gần gũi, ấm áp như đang nhắn tin.\n"
        "- Được mở bằng một câu ngắn thân mật, diễn đạt tự nhiên, không máy móc."
    ),
    "formal": (
        "[GIỌNG VĂN: TRANG TRỌNG]\n"
        "- Xưng 'chúng tôi', gọi khách là 'Quý khách'; câu đủ chủ ngữ, lịch sự, chuẩn mực.\n"
        "- Không dùng từ lóng, không emoji, không lối nói suồng sã."
    ),
    "concise": (
        "[GIỌNG VĂN: NGẮN GỌN]\n"
        "- Tối đa 4 dòng ngắn, đi thẳng vào số liệu, không câu xã giao, không giải thích dài.\n"
        "- Vẫn phải nêu đủ các dữ kiện bắt buộc và mọi cảnh báo."
    ),
}


def _tone_instruction(tone: str | None) -> str:
    """Return the system-prompt block for the selected answer tone."""
    guide = _TONE_GUIDES.get(tone or "friendly", _TONE_GUIDES["friendly"])
    return (
        f"{guide}\n"
        "- Giọng văn chỉ đổi cách diễn đạt; số liệu, điều kiện và cảnh báo giữ nguyên."
    )


_QUOTE_RULES = (
    "[QUY TẮC BÁO GIÁ THEO SỐ LƯỢNG]\n"
    "- Khối BÁO GIÁ ĐÃ XÁC MINH do hệ thống tính: chép đúng từng con số, KHÔNG tự tính lại, "
    "KHÔNG làm tròn, KHÔNG thêm số khác.\n"
    "- Nêu đủ: tên sản phẩm/phiên bản, số lượng, giá đang áp dụng, mức chiết khấu và bậc áp dụng, "
    "đơn giá sau chiết khấu, thành tiền, tình trạng tồn kho.\n"
    "- Nếu tồn kho không đủ, nêu đúng số tồn và số lượng khách hỏi, "
    "nói rõ kho chưa đủ giao ngay nhưng vẫn báo giá theo số lượng khách hỏi.\n"
    "- Nếu khách nói số lượng ước chừng (khoảng, tầm), nói rõ đang tính đúng theo mốc đó và mức giá "
    "chỉ áp dụng khi số lượng chốt nằm trong bậc chiết khấu nêu trong dữ liệu; KHÔNG cam kết giá "
    "cho các số lượng khác.\n"
    "- KHÔNG liệt kê bậc chiết khấu khác hay giá của phiên bản khác."
)

_APPROX_QTY_RE = re.compile(
    r"\b(khoảng|khoang|tầm|cỡ|chừng|xấp\s*xỉ|ước\s*chừng|around|about)\b",
    re.IGNORECASE,
)
_ANSWER_VND_RE = re.compile(r"(\d[\d.,]*)\s*(?:đ|đồng|vnd|vnđ)", re.IGNORECASE)


def _vnd_text(amount: float | int | None) -> str:
    return f"{int(round(float(amount or 0))):,}".replace(",", ".") + "đ"


def _build_quote_facts(
    *,
    display: str,
    sku: str,
    qty: int,
    priced: Any,
    stock: Any,
    approx: bool,
) -> str:
    """Render the Rule Engine quote as the verified-facts block for the LLM."""
    pct = float(priced.discount_percent or 0.0)
    label = _dual_base_price_label(priced)
    lines = [
        "[SỰ KIỆN ĐÃ XÁC MINH – nguồn: Rule Engine]",
        f"Sản phẩm: {display} (mã {sku})",
        f"Số lượng tính giá: {qty} chiếc",
        f"{label}: {_vnd_text(priced.list_price)}/chiếc",
    ]
    tier_min, tier_max = priced.tier_min_qty, priced.tier_max_qty
    if tier_min is None:
        tier_text = ""
    elif tier_max is None:
        tier_text = f"từ {tier_min} chiếc trở lên"
    else:
        tier_text = f"từ {tier_min} đến {tier_max} chiếc"
    if tier_text:
        lines.append(f"Chiết khấu {pct:g}% (áp dụng cho đơn {tier_text})")
    else:
        lines.append("Số lượng này chưa đạt bậc chiết khấu nào")
    lines.append(f"Đơn giá sau chiết khấu: {_vnd_text(priced.unit_price_after_discount)}/chiếc")
    lines.append(f"Thành tiền {qty} chiếc: {_vnd_text(priced.total_price)}")
    # State the multiplication explicitly so the model copies the
    # verified operands instead of recomputing them.
    lines.append(
        f"Phép tính thành tiền: {qty} × "
        f"{_vnd_text(priced.unit_price_after_discount)} = {_vnd_text(priced.total_price)}"
    )
    if isinstance(stock, (int, float)):
        stock_n = int(stock)
        if stock_n < qty:
            lines.append(f"Tồn kho hiện tại: {stock_n} chiếc (chưa đủ giao ngay {qty} chiếc)")
        else:
            lines.append(f"Tồn kho hiện tại: {stock_n} chiếc (đủ giao {qty} chiếc)")
    else:
        # The catalogue carries no inventory number for this variant, so
        # the fact block must say so — otherwise the model fills the
        # gap with an invented stock count.
        lines.append("Tồn kho: chưa xác nhận.")
    if approx:
        scope = f" {tier_text}" if tier_text else ""
        lines.append(
            f"Lưu ý số lượng: khách nói ước chừng; hệ thống chỉ tính đúng mốc {qty} chiếc. "
            f"Mức giá này chỉ áp dụng khi số lượng chốt nằm trong bậc{scope}; "
            "số lượng khác phải tính lại."
        )
    return "\n".join(lines)


def _dual_base_price_label(priced: Any) -> str:
    """Name the base price from its source metadata, never by amount."""
    from services.rule_engine.effective_price import price_source_label

    return price_source_label("promo" if getattr(priced, "price_list_promo", False) else "list")


def _dual_stock_note(stock: Any, qty: int) -> str:
    """State per-option fulfillment from ``stock >= qty``.

    ``stock`` is ``None`` when the catalogue carries no confirmed
    inventory number, which is reported as "chưa xác nhận" rather than
    as zero units in stock.
    """
    if stock is None:
        return "tồn kho chưa xác nhận"
    try:
        stock_n = int(stock)
    except (TypeError, ValueError):
        return "tồn kho chưa xác nhận"
    if stock_n >= int(qty):
        return f"tồn {stock_n} chiếc (đủ giao {int(qty)} chiếc)"
    return f"tồn {stock_n} chiếc (chưa đủ giao {int(qty)} chiếc)"


def _dual_diff_sentence(total_a: Any, total_b: Any) -> str:
    """Describe the total gap in its true direction, no signed formula."""
    diff = int(round(float(total_b or 0))) - int(round(float(total_a or 0)))
    if diff > 0:
        return f"Chênh lệch tổng: Phương án B cao hơn A {_vnd_text(diff)}."
    if diff < 0:
        return f"Chênh lệch tổng: Phương án B thấp hơn A {_vnd_text(-diff)}."
    return "Chênh lệch tổng: Hai phương án có tổng tiền bằng nhau."


def _quote_answer_complete(answer: str, priced: Any) -> bool:
    """True when the answer states both the discounted unit price and the total."""
    quoted: set[int] = set()
    for m in _ANSWER_VND_RE.finditer(answer or ""):
        digits = re.sub(r"\D", "", m.group(1))
        if digits:
            quoted.add(int(digits))
    wanted = {
        int(round(float(priced.unit_price_after_discount))),
        int(round(float(priced.total_price))),
    }
    return wanted <= quoted


_SHORTAGE_NEGATION_RE = re.compile(r"\b(chưa|chua|không|khong)\b", re.IGNORECASE)
_SHORTAGE_DELIVERABLE_RE = re.compile(r"(đủ|du)\s*giao|giao\s*(đủ|du)", re.IGNORECASE)
_SENT_SPLIT_RE = re.compile(r"[.!?\n]+")


def _count_mentioned(text: str, n: int) -> bool:
    """True when count ``n`` appears as a quantity, not a price fragment."""
    return re.search(
        rf"(?<!\d){n}\s*(chiếc|chiec|máy|may|cái|cai)\b",
        text or "", re.IGNORECASE,
    ) is not None


def _quote_shortage_conveyed(answer: str, stock: int, qty: int) -> bool:
    """True when the draft states the shortage with the right numbers."""
    if not answer:
        return False
    if not (_count_mentioned(answer, stock) and _count_mentioned(answer, qty)):
        return False
    for sent in _SENT_SPLIT_RE.split(answer):
        if not sent.strip():
            continue
        has_count = _count_mentioned(sent, stock) or _count_mentioned(sent, qty)
        if has_count and _SHORTAGE_NEGATION_RE.search(sent):
            return True
    return False


def _quote_shortage_contradicted(answer: str) -> bool:
    """True when a sentence promises deliverability without any negation."""
    for sent in _SENT_SPLIT_RE.split(answer or ""):
        if _SHORTAGE_DELIVERABLE_RE.search(sent) and not _SHORTAGE_NEGATION_RE.search(sent):
            return True
    return False


async def _price_for_quote(
    product: Dict[str, Any], variant: Dict[str, Any], qty: int
) -> Any:
    """Run the Rule Engine for one pinned variant; None when it cannot quote."""
    from services.rule_engine.pricing import compute_pricing

    try:
        priced = await compute_pricing(
            product=product, qty=qty, selected_variant=variant,
        )
    except Exception:
        return None
    if (
        priced.data_error
        or priced.discontinued
        or priced.unit_price_after_discount is None
        or priced.total_price is None
    ):
        return None
    return priced


def _quote_source_lines(citations: list[dict[str, Any]]) -> str:
    """Name the exact records behind a quote for the prompt's source block."""
    labels = {"product": "Sản phẩm", "document": "Bảng giá", "policy": "Chính sách chiết khấu"}
    lines: list[str] = []
    for c in citations:
        title = str(c.get("title") or c.get("source_label") or "").strip()
        if not title:
            continue
        label = labels.get(str(c.get("source_type")), "Nguồn")
        lines.append(f"- {label}: {title} (v{c.get('version_no') or 1})")
    return "\n".join(lines)


_VND_AMOUNT_RE = re.compile(
    r"(\d[\d.,]*)\s*(tỷ|ty|triệu|trieu|tr|đồng|dong|đ|vnd|vnđ|nghìn|nghin|k)\b",
    re.IGNORECASE,
)

_QTY_SEG_RE = re.compile(
    r"(\d{1,5})\s*(chiếc|chiec|cái|cai|bộ|bo|máy|may|sp|sản phẩm|san pham)\b",
    re.IGNORECASE,
)

_MULTI_CUT_RE = re.compile(
    r"(tách đơn giá|tach don gia|tách |tach |sau đó|sau do|cộng tổng|cong tong|nếu không|neu khong|nếu |neu |hãy |hay |nêu |neu |cho biết|cho biet|"
    r"loại giá|loai gia|khả năng giao|kha nang giao|;|\.|$)",
    re.IGNORECASE,
)

# Also catch "xem/show ... bien the" listing turns without a count word.
# Diacritic-insensitive: live queries often arrive without accents
# ("phien ban", "bien the", "dong may").
_SCOPE_COUNT_RE = re.compile(
    r"(có\s+bao\s*nhiêu|co\s+bao\s*nhieu|bao\s*nhiêu|bao\s*nhieu|có\s+mấy|co\s+may|\bmấy\b|\bmay\b|kể\s+|ke\s+|liệt\s*kê|liet\s*ke)"
    r".*(phiên\s*bản|phien\s*ban|biến\s*thể|bien\s*the|dòng(\s*máy)?|dong(\s*may)?|mẫu|mau|màu|mau|loại|loai|\bbản\b|\bban\b)"
    r"|(phiên\s*bản|phien\s*ban|biến\s*thể|bien\s*the|\bbản\b|\bban\b).*(nào|nao|bao\s*nhiêu|bao\s*nhieu|mấy\b|may\b)"
    r"|(xem|hiển\s*thị|hien\s*thi|show).*(biến\s*thể|bien\s*the|phiên\s*bản|phien\s*ban|\bbản\b|\bban\b)",
    re.IGNORECASE,
)


def _parse_vnd_amounts(text: str) -> list[int]:
    """Collect VND amounts (>=200k) so model numbers never match prices."""
    out: list[int] = []
    for m in _VND_AMOUNT_RE.finditer(text or ""):
        try:
            n = float(m.group(1).replace(".", "").replace(",", "."))
        except ValueError:
            continue
        unit = m.group(2).lower()
        if unit in ("tỷ", "ty"):
            mult = 1_000_000_000
        elif unit in ("nghìn", "nghin", "k"):
            mult = 1_000
        elif unit in ("đồng", "dong", "đ", "vnd", "vnđ"):
            mult = 1
        else:
            mult = 1_000_000
        v = int(round(n * mult))
        if v >= 200_000:
            out.append(v)
    return out


async def _match_pending_product_by_text(
    *,
    state: Any,
    raw_query: str,
    product_repo: Any,
) -> Optional[Dict[str, Any]]:
    """Match a pending product clarification answered in plain text.

    The Sales Web client no longer sends ``option_id``, so the customer
    types the product line ("iPhone 18 Pro, bản 256GB màu Xám"). The
    candidate rows the assistant listed last turn are the only ones that
    may match.

    The catalogue name carries the storage of its representative variant
    ("iPhone 18 Pro 256GB"), so the match is done on the base name
    ("iPhone 18 Pro"). The base name must appear as a whole phrase in
    the query, otherwise "iPhone 18 Pro" would also match the "iPhone 18
    Pro Max" candidate.
    """
    listed = list(getattr(state, "last_listed_products", None) or [])
    if not listed or product_repo is None:
        return None
    query = _norm_lower(raw_query or "")
    if not query:
        return None
    try:
        from services.product_display import base_product_name as _base_name
    except Exception:
        def _base_name(name: str) -> str:
            return str(name or "")
    hits: list[tuple[int, Dict[str, Any]]] = []
    for row in listed:
        pid = str(row.get("id") or row.get("product_id") or "").strip()
        if not pid:
            continue
        try:
            doc = await product_repo.get_by_id(pid)
        except Exception:
            doc = None
        if not isinstance(doc, dict) or not doc.get("name"):
            continue
        name = str(doc.get("name") or "")
        name_key = _norm_lower(name)
        base_key = _norm_lower(_base_name(name))
        if not base_key:
            base_key = name_key
        if not base_key or base_key not in query:
            continue
        hits.append((len(base_key), doc))
    if not hits:
        return None
    # The most specific catalogue name wins.
    hits.sort(key=lambda t: t[0], reverse=True)
    top_len = hits[0][0]
    best = [d for ln, d in hits if ln == top_len]
    if len(best) != 1:
        return None
    doc = best[0]
    try:
        from core.database import get_database as _gdb_txt
        db = _gdb_txt()
        cur = (
            await db["docx_sessions"].find_one({"status": "Current"})
            if db is not None else None
        )
        csid = str(cur["_id"]) if cur and cur.get("_id") else None
    except Exception:
        csid = None
    doc_sid = doc.get("current_session_id")
    doc_sid = str(doc_sid) if doc_sid is not None else None
    if csid and doc_sid is not None and doc_sid != csid:
        return None
    return doc


async def _resolve_pending_selection(
    *,
    state: Any,
    entities: Any,
    raw_query: str,
    selected_variant_sku: str | None = None,
    selected_storage: str | None = None,
    selected_color: str | None = None,
    selected_product_id: str | None = None,
    product_repo: Any = None,
    clarification_id: str | None = None,
    option_id: str | None = None,
    is_skip: bool = False,
    custom_input: str | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """Match this turn against waiting candidates; stale when ids mismatch."""
    stored_clar_id = str(getattr(state, "pending_clarification_id", None) or "")
    _has_custom = bool(custom_input and str(custom_input).strip())
    pending_now = str(getattr(state, "pending_clarification", None) or "")
    if is_skip:
        # Single-use skip: must reference the live box; a stale,
        # missing, or already-consumed id never clears state.
        if not stored_clar_id or not pending_now:
            return "stale", {"pool": list(getattr(state, "candidate_variants", None) or [])}
        if (clarification_id or "") != stored_clar_id:
            return "stale", {"pool": list(getattr(state, "candidate_variants", None) or [])}
        return "skipped", None
    if pending_now == "product" and not any(
        (selected_variant_sku, selected_storage, selected_color,
         selected_product_id, clarification_id, option_id)
    ):
        import re as _re_qty_prod
        if _re_qty_prod.fullmatch(
            r"\s*\d{1,4}\s*(chi[eế]c|c[aá]i|b[oộ]|m[aá]y|sp|con)?\s*[.?]*\s*",
            raw_query or "", _re_qty_prod.IGNORECASE,
        ):
            return "none", None
    if pending_now == "product":
        _prod_pick = str(selected_product_id or option_id or "").strip()
        if selected_product_id and option_id and selected_product_id != option_id:
            return "stale", {"pool": list(getattr(state, "candidate_variants", None) or [])}
        if not _prod_pick and not _has_custom:
            # No option_id came with the turn: the answer may still name
            # the product line in plain text.
            _text_pick = await _match_pending_product_by_text(
                state=state, raw_query=raw_query, product_repo=product_repo,
            )
            if _text_pick is not None:
                return "product_resolved", {
                    "product": _text_pick, "product_id": str(_text_pick.get("_id") or ""),
                }
            return "none", None
        _listed = list(getattr(state, "last_listed_products", None) or [])
        _cands_prod = list(getattr(state, "candidate_variants", None) or [])
        _known_ids = {
            str(x.get("id") or x.get("product_id") or x.get("option_id") or "")
            for x in (_listed + _cands_prod) if isinstance(x, dict)
        }
        _known_ids.discard("")
        if (clarification_id or "") != (stored_clar_id or "") and not _has_custom:
            return "stale", {"pool": list(getattr(state, "candidate_variants", None) or [])}
        if _prod_pick and _known_ids and _prod_pick not in _known_ids:
            return "stale", {"pool": list(getattr(state, "candidate_variants", None) or [])}
        if _prod_pick and _known_ids and product_repo is not None and _prod_pick in _known_ids:
            try:
                _pdoc = await product_repo.get_by_id(_prod_pick)
            except Exception:
                _pdoc = None
            if isinstance(_pdoc, dict) and _pdoc.get("name"):
                try:
                    from core.database import get_database as _gdb_prod
                    _db_prod = _gdb_prod()
                    _cur_prod = (
                        await _db_prod["docx_sessions"].find_one({"status": "Current"})
                        if _db_prod is not None else None
                    )
                    _csid_prod = str(_cur_prod["_id"]) if _cur_prod and _cur_prod.get("_id") else None
                except Exception:
                    _csid_prod = None
                _doc_sid_prod = _pdoc.get("current_session_id")
                _doc_sid_prod = str(_doc_sid_prod) if _doc_sid_prod is not None else None
                if not _csid_prod or (_doc_sid_prod is not None and _doc_sid_prod == _csid_prod):
                    return "product_resolved", {"product": _pdoc, "product_id": _prod_pick}
                return "stale", {"pool": list(getattr(state, "candidate_variants", None) or [])}
            _listed = list(getattr(state, "last_listed_products", None) or [])
            _cands_prod = list(getattr(state, "candidate_variants", None) or [])
            _known_ids = {
                str(x.get("id") or x.get("product_id") or x.get("option_id") or "")
                for x in (_listed + _cands_prod) if isinstance(x, dict)
            }
            if _prod_pick and _prod_pick not in _known_ids:
                return "stale", {"pool": list(getattr(state, "candidate_variants", None) or [])}
            if _prod_pick:
                return "no_match", {"pool": list(getattr(state, "candidate_variants", None) or [])}
        if _has_custom:
            pass
        elif not _prod_pick:
            return "none", None
    if option_id and not selected_variant_sku and pending_now != "product":
        selected_variant_sku = option_id
    _has_pick = bool(
        selected_variant_sku or selected_storage or selected_color
        or selected_product_id or option_id or clarification_id
    )
    if _has_pick and (clarification_id or "") != (stored_clar_id or "") and not _has_custom:
        return "stale", {"pool": list(getattr(state, "candidate_variants", None) or [])}
    if pending_now == "qty" and not any(
        (selected_variant_sku, selected_storage, selected_color,
         selected_product_id, clarification_id, option_id)
    ):
        import re as _re_qty
        if _re_qty.fullmatch(
            r"\s*\d{1,4}\s*(chi[eế]c|c[aá]i|b[oộ]|m[aá]y|sp|con)?\s*[.?]*\s*",
            raw_query or "", _re_qty.IGNORECASE,
        ):
            return "none", None
    if custom_input and str(custom_input).strip():
        _custom_text = str(custom_input).strip()
        if _custom_text.lower() not in (raw_query or "").lower():
            raw_query = f"{raw_query} {_custom_text}"
        try:
            from services.context_assembly.extractor import extract as _extract_custom
            entities = _extract_custom(raw_query)
        except Exception:
            pass
    cands = list(getattr(state, "candidate_variants", None) or [])
    _pending_pool_skus = {
        str(v.get("option_id") or v.get("variant_sku") or "").upper()
        for v in cands if isinstance(v, dict)
    }
    _pending_pool_skus.discard("")
    if pending_now != "product":
        if selected_product_id:
            return "stale", {"pool": list(cands)}
        _explicit_sku = str(selected_variant_sku or option_id or "").strip().upper()
        if _explicit_sku and _pending_pool_skus and _explicit_sku not in _pending_pool_skus:
            return "stale", {"pool": list(cands)}
    # Reload the pinned product's variants when a prior turn cleared candidates.
    if not cands and product_repo is not None:
        _active_pid = str(getattr(state, "active_product_id", None) or "")
        if _active_pid:
            try:
                _active_doc = await product_repo.get_by_id(_active_pid)
            except Exception:
                _active_doc = None
            if isinstance(_active_doc, dict) and (_active_doc.get("variants") or []):
                try:
                    from core.database import get_database as _gdb_act
                    _db_act = _gdb_act()
                    _cur_act = (
                        await _db_act["docx_sessions"].find_one({"status": "Current"})
                        if _db_act is not None else None
                    )
                    _csid_act = str(_cur_act["_id"]) if _cur_act and _cur_act.get("_id") else None
                except Exception:
                    _csid_act = None
                _doc_sid = _active_doc.get("current_session_id")
                _doc_sid = str(_doc_sid) if _doc_sid is not None else None
                if not _csid_act or (_doc_sid is not None and _doc_sid == _csid_act):
                    try:
                        from services.assistant_turn.variant_resolution import (
                            variants_of as _cands_of_act,
                        )
                        _act_cands = _cands_of_act(_active_doc)
                    except Exception:
                        _act_cands = []
                    if _act_cands:
                        cands = list(_act_cands)
    if selected_product_id and product_repo is not None:
        try:
            _sel_doc = await product_repo.get_by_id(str(selected_product_id))
        except Exception:
            _sel_doc = None
        if isinstance(_sel_doc, dict) and (_sel_doc.get("variants") or []):
            from services.assistant_turn.variant_resolution import (
                variants_of as _cands_of_sel,
            )
            try:
                _sel_cands = _cands_of_sel(_sel_doc)
            except Exception:
                _sel_cands = []
            if _sel_cands:
                cands = list(_sel_cands)
        elif isinstance(_sel_doc, dict) and _sel_doc.get("name"):
            pass
    if selected_variant_sku and product_repo is not None:
        _want_sku = str(selected_variant_sku).upper()
        if not any(
            str(v.get("variant_sku") or "").upper() == _want_sku for v in cands
        ):
            try:
                from core.database import get_database as _gdb_sku
                _db_sku = _gdb_sku()
                if _db_sku is not None:
                    _cur = await _db_sku["docx_sessions"].find_one(
                        {"status": "Current"}
                    )
                    _csid = str(_cur["_id"]) if _cur else None
                    _q: dict = {"variants.variant_sku": {
                        "$regex": f"^{re.escape(str(selected_variant_sku))}$",
                        "$options": "i",
                    }}
                    if _csid:
                        _q["current_session_id"] = _csid
                    _hit = await _db_sku["products"].find_one(_q)
                    if isinstance(_hit, dict) and (_hit.get("variants") or []):
                        from services.assistant_turn.variant_resolution import (
                            variants_of as _cands_of_hit,
                        )
                        try:
                            _hit_cands = _cands_of_hit(_hit)
                        except Exception:
                            _hit_cands = []
                        _sku_only = [
                            v for v in _hit_cands
                            if str(v.get("variant_sku") or "").upper() == _want_sku
                        ]
                        if _sku_only:
                            cands = list(_sku_only)
            except Exception:
                pass
    if not cands:
        return "none", None
    if selected_variant_sku:
        _want_sku = str(selected_variant_sku).upper()
        _sku_hit = [
            v for v in cands
            if str(v.get("variant_sku") or "").upper() == _want_sku
        ]
        if len(_sku_hit) == 1:
            return "resolved", {"variant": _sku_hit[0], "pool": _sku_hit}
    storages = list(getattr(entities, "storage", None) or [])
    colors = list(getattr(entities, "colors", None) or [])
    skus = list(getattr(entities, "sku_mentions", None) or [])
    if selected_storage and selected_storage not in storages:
        storages = [selected_storage, *storages]
    if selected_color and selected_color not in colors:
        colors = [selected_color, *colors]
    if selected_variant_sku:
        _want = str(selected_variant_sku).upper()
        if _want not in {str(s).upper() for s in skus}:
            skus = [str(selected_variant_sku), *skus]
    rams = list(getattr(entities, "ram", None) or [])
    amounts = _parse_vnd_amounts(raw_query)
    pending = str(getattr(state, "pending_clarification", None) or "")
    has_select_signal = bool(
        storages or colors or rams or skus or pending
        or selected_variant_sku or selected_storage
        or selected_color or selected_product_id
        or re.search(r"\bbản\b|\bban\b", raw_query or "", re.IGNORECASE)
    )
    if amounts and not has_select_signal:
        return "none", None
    if not (storages or colors or rams or skus or amounts
            or selected_variant_sku or selected_storage
            or selected_color or selected_product_id):
        return "none", None
    from services.assistant_turn.variant_resolution import (
        color_matches,
        storage_matches,
    )
    pool = list(cands)
    if storages:
        pool = [
            v for v in pool
            if storage_matches(str(v.get("storage") or ""), storages[0])
        ]
    if rams:
        from services.assistant_turn.variant_resolution import ram_matches
        pool = [v for v in pool if ram_matches(v, rams[0])]
    if colors:
        pool = [
            v for v in pool
            if color_matches(str(v.get("color") or ""), colors[0])
        ]
    if skus:
        want = {str(s).upper() for s in skus}
        pool = [
            v for v in pool
            if str(v.get("variant_sku") or "").upper() in want
        ]
    if amounts and pool:
        try:
            from services.context_assembly.deterministic import (
                _effective_price_for_variant as _eff,
                _price_index_for_current_session as _pidx,
            )
            idx = await _pidx()
        except Exception:
            idx, _eff = {}, None
        priced_pool = []
        for v in pool:
            eff = None
            if _eff is not None:
                try:
                    eff, _src = _eff(v, idx)
                except Exception:
                    eff = None
            if eff is None:
                try:
                    eff = float(v.get("price") or 0) or None
                except (TypeError, ValueError):
                    eff = None
            if eff is not None and any(int(round(float(eff))) == a for a in amounts):
                priced_pool.append(v)
        pool = priced_pool
    if len(pool) == 1:
        return "resolved", {"variant": pool[0], "pool": pool}
    if len(pool) > 1:
        return "ambiguous", {"pool": pool}
    # The pool is empty: the turn named an attribute the confirmed
    # variant does not have. Fall back to the confirmed SKU so a
    # follow-up about stock / warranty / price is still answered on
    # the product the customer already chose.
    _confirmed_sku = str(
        getattr(state, "confirmed_variant_sku", None) or ""
    ).upper()
    if _confirmed_sku:
        _kept = [
            v for v in cands
            if str(v.get("variant_sku") or "").upper() == _confirmed_sku
        ]
        if len(_kept) == 1:
            return "resolved", {"variant": _kept[0], "pool": _kept}
    return "no_match", {"pool": list(cands)}


async def _basket_spans(raw_query: str) -> list[dict[str, Any]] | None:
    """Split a multi-quantity order into per-line spans.

    Shared by the basket resolver and its gate. ``None`` unless
    every quantity segment carries its own product mention.
    """
    matches = list(_QTY_SEG_RE.finditer(raw_query or ""))
    if len(matches) < 2:
        return None
    spans: list[dict[str, Any]] = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(raw_query)
        span = (raw_query[m.end():end] or "").strip(" ,;:—-–")
        cut = _MULTI_CUT_RE.search(span)
        span = span[:cut.start()].strip(" ,;:—-–") if cut else span.strip()
        span = re.sub(r"^(và|va|\+|,)\s+", "", span, flags=re.IGNORECASE).strip()
        span = re.sub(r"\s+(và|va)$", "", span, flags=re.IGNORECASE).strip()
        if int(m.group(1)) < 1 or len(span) < 3:
            return None
        spans.append({"qty": int(m.group(1)), "text": span})
    return spans


async def _resolve_basket_lines(
    *,
    raw_query: str,
    product_repo: Any,
) -> dict[str, Any] | None:
    """Split a multi-product order into independently resolved lines."""
    matches = list(_QTY_SEG_RE.finditer(raw_query or ""))
    if len(matches) < 2:
        return None
    from services.assistant_turn.variant_resolution import resolve_variant
    from services.context_assembly.extractor import extract as _extract
    from services.context_assembly.product_resolver import resolve_query as _rquery
    from services.rule_engine.pricing import compute_pricing
    lines: list[dict[str, Any]] = []
    unclear: list[dict[str, Any]] = []
    for _span in (await _basket_spans(raw_query or "") or []):
        qty, span = int(_span["qty"]), str(_span["text"])
        lent = _extract(span)
        # The catalogue product name carries no storage or color
        # suffix, so fall back to the resolver's product phrase and
        # then to the stripped name when the full span is unresolved.
        cands = [span]
        try:
            _rq = _rquery(span)
            if _rq and _rq.product:
                cands.append(_rq.product)
        except Exception:
            pass
        for _tok in list(lent.storage or []) + list(lent.colors or []):
            _stripped = re.sub(rf"(?i)\b{re.escape(_tok)}\b", " ", span)
            _stripped = re.sub(r"\s+", " ", _stripped).strip(" ,;:—-–")
            if len(_stripped) >= 3 and _stripped not in cands:
                cands.append(_stripped)
        doc = None
        for _cand in cands:
            doc = await _lookup_product_by_name(product_repo, None, _cand)
            if doc is not None:
                break
        if doc is None:
            unclear.append({"qty": qty, "text": span, "reason": "product"})
            continue
        res = resolve_variant(
            product=doc,
            storage_tokens=list(lent.storage or []),
            color_tokens=list(lent.colors or []),
            needs_variant_facts=True,
        )
        if not res.resolved:
            unclear.append({"qty": qty, "text": span, "reason": res.field_name or "variant"})
            continue
        try:
            priced = await compute_pricing(
                product=doc, qty=qty, selected_variant=res.variant,
            )
        except Exception:
            unclear.append({"qty": qty, "text": span, "reason": "pricing"})
            continue
        if priced.data_error or priced.discontinued:
            unclear.append({"qty": qty, "text": span, "reason": "pricing"})
            continue
        lines.append({
            "qty": qty, "text": span, "product": doc,
            "variant": res.variant or {}, "priced": priced,
        })
    if not lines:
        return None
    return {"lines": lines, "unclear": unclear}


async def _resolve_dual_qty(
    *,
    raw_query: str,
    entities: Any,
    product_repo: Any,
) -> dict[str, Any] | None:
    """Keep two quantity options for one SKU as separate alternatives."""
    matches = list(_QTY_SEG_RE.finditer(raw_query or ""))
    if len(matches) != 2:
        return None
    qtys = [int(m.group(1)) for m in matches]
    if any(q < 1 for q in qtys) or qtys[0] == qtys[1]:
        return None
    from services.context_assembly.product_resolver import (
        resolve_query as _dual_rquery,
    )
    cands: list[str] = []
    try:
        _rq = _dual_rquery(raw_query or "")
        if _rq is not None and _rq.product:
            cands.append(str(_rq.product))
    except Exception:
        pass
    # Product text lives around the qty segments; the comparison tail
    # carries the request, not the name, so cut it before lookup.
    _mid = (raw_query[matches[0].end():matches[1].start()] or "").strip(" ,;:—-–")
    _tail = (raw_query[matches[-1].end():] or "").strip(" ,;:—-–")
    _cut = _MULTI_CUT_RE.search(_tail)
    _tail = _tail[:_cut.start()].strip(" ,;:—-–") if _cut else _tail.strip()
    _head = (raw_query[:matches[0].start()] or "").strip(" ,;:—-–")
    for _txt in (_mid, _tail, _head):
        if len(_txt) >= 3 and _txt not in cands:
            cands.append(_txt)
        try:
            _seg_rq = _dual_rquery(_txt)
            if _seg_rq is not None and _seg_rq.product and str(_seg_rq.product) not in cands:
                cands.append(str(_seg_rq.product))
        except Exception:
            pass
    doc = None
    for _cand in cands:
        doc = await _lookup_product_by_name(product_repo, None, _cand)
        if doc is not None:
            break
    if doc is None:
        return None
    from services.assistant_turn.variant_resolution import resolve_variant
    res = resolve_variant(
        product=doc,
        storage_tokens=list(getattr(entities, "storage", None) or []),
        color_tokens=list(getattr(entities, "colors", None) or []),
        needs_variant_facts=True,
    )
    if not res.resolved:
        return {"ambiguous": True, "product": doc, "field": res.field_name, "qtys": qtys}
    from services.rule_engine.pricing import compute_pricing
    outs = []
    for q in qtys:
        try:
            priced = await compute_pricing(
                product=doc, qty=q, selected_variant=res.variant,
            )
        except Exception:
            return None
        if priced.data_error or priced.discontinued:
            return None
        outs.append({"qty": q, "priced": priced})
    return {"product": doc, "variant": res.variant or {}, "options": outs}


async def _brand_scope_facts(*, brand: str, line: str | None = None) -> str | None:
    """Count lines, models and variants of one brand in Current."""
    try:
        from core.database import get_database
        db = get_database()
        if db is None:
            return None
        cur = await db["docx_sessions"].find_one({"status": "Current"})
        sid = str(cur["_id"]) if cur else None
        esc_brand = re.escape(brand)
        q: dict = {"brand": {"$regex": f"^{esc_brand}$", "$options": "i"}}
        if sid:
            q["current_session_id"] = sid
        # Phone scope only; same-brand accessories must never leak in.
        # Products store category_id as a string ObjectId.
        _phone_cats: list = []
        try:
            from services.context_assembly.deterministic import (
                _resolve_category_values as _scope_cat_values,
            )
            _phone_cats = await _scope_cat_values("phone") or []
        except Exception:
            _phone_cats = []
        if _phone_cats:
            q["category_id"] = {"$in": [str(_c) for _c in _phone_cats]}
        if line:
            line_pat = re.escape(line)
            line_pat = line_pat.replace(r"\ ", r"\s+")
            _line_and: list[dict] = [
                {"brand": {"$regex": f"^{esc_brand}$", "$options": "i"}},
                {"$or": [
                    {"name": {"$regex": line_pat, "$options": "i"}},
                    {"model_family": {"$regex": line_pat, "$options": "i"}},
                ]},
            ]
            if _phone_cats:
                _line_and.append(
                    {"category_id": {"$in": [str(_c) for _c in _phone_cats]}}
                )
            q["$and"] = _line_and
            q.pop("brand", None)
            q.pop("category_id", None)
        families: dict[str, list[str]] = {}
        variant_total = 0
        async for p in db["products"].find(q).sort("name", 1):
            fam = str(p.get("model_family") or p.get("name") or "").strip()
            name = str(p.get("name") or "").strip()
            if name and name not in families.setdefault(fam or name, []):
                families[fam or name].append(name)
            for v in (p.get("variants") or []):
                if isinstance(v, dict):
                    variant_total += 1
        if not families:
            return None
        model_total = sum(len(v) for v in families.values())
        listed = sorted({n for names in families.values() for n in names})
        more = f" và {model_total - len(listed)} mẫu khác" if model_total > len(listed) else ""
        scope_label = f"dòng {line}" if line else f"Hãng {brand}"
        return (
            f"{scope_label} trong dữ liệu hiện tại có {len(families)} dòng máy, "
            f"{model_total} mẫu, {variant_total} biến thể: "
            f"{', '.join(listed)}{more}."
        )
    except Exception:
        return None


def _scope_line_token(raw_query: str, brand: str | None) -> str | None:
    """Return the model-line token when the user names a line, not the brand."""
    import unicodedata as _ud2
    _n = _ud2.normalize("NFD", (raw_query or "").lower())
    _n = "".join(c for c in _n if _ud2.category(c) != "Mn").replace("đ", "d")
    for tok in ("iphone", "ipad", "macbook", "galaxy s", "galaxy z", "galaxy a"):
        if tok in _n:
            return tok
    return None


async def _synthesize_bulk_quote(
    *,
    payload: Any,
    build: Any,
    product: Dict[str, Any],
    variant: Dict[str, Any],
    qty: int,
    citations: list[dict[str, Any]],
    verified_answer: str,
) -> Dict[str, Any]:
    """Let the LLM word a Rule Engine quote; fall back to the verified text.

    Numbers always come from ``compute_pricing``; the validator and a
    completeness check run on the draft before it is used.
    """
    from services.context_assembly.layout import SYSTEM_PROMPT, split_system_and_prompt
    from services.context_assembly.orchestrator import _pricing_result_to_dict
    from services.product_display import variant_display_name

    fallback: Dict[str, Any] = {
        "answer": verified_answer,
        "outcome": "FALLBACK",
        "mode": "FALLBACK",
        "model_used": None,
        "warnings": [],
        "corrected_fields": None,
        "usage": {},
    }
    priced = await _price_for_quote(product, variant, qty)
    if priced is None:
        fallback["warnings"] = ["quote_synthesis_skipped:no_pricing"]
        return fallback

    tone = payload.tone or "friendly"
    facts = _build_quote_facts(
        display=variant_display_name(product, variant) or str(product.get("name") or ""),
        sku=str(variant.get("variant_sku") or ""),
        qty=qty,
        priced=priced,
        stock=variant.get("stock_qty"),
        approx=bool(_APPROX_QTY_RE.search(payload.query or "")),
    )
    sources = _quote_source_lines(citations)
    base_rules, _ = split_system_and_prompt(build.C or "")
    system_text = "\n\n".join([
        (base_rules or SYSTEM_PROMPT).strip(),
        _tone_instruction(tone),
        _QUOTE_RULES,
    ])
    _bq_raw = str(getattr(payload, 'query', '') or '').strip()
    _bq_bare = bool(__import__('re').fullmatch(
        r"\s*\d{1,4}\s*(chiec|cai|bo|may|sp)?\s*[.?]*\s*",
        _bq_raw, __import__('re').IGNORECASE))
    _bq_q = _bq_raw if not _bq_bare else (
        f"Khach chot mua {qty} chiec {variant_display_name(product, variant)} (ma {str(variant.get('variant_sku') or '')})."
    )
    user_text = (
        f"{facts}\n\n[NGUỒN ĐÃ DÙNG]\n{sources or '- (không có)'}\n\n"
        f"=== CÂU HỎI ===\n{_bq_q}"
    )
    logger.info(
        "[assistant] bulk quote -> LLM synthesis qty=%s sku=%s tone=%s",
        qty, variant.get("variant_sku"), tone,
    )
    llm_result = await llm_gateway.ask(LLMRequest(
        messages=[
            {"role": "system", "content": system_text},
            {"role": "user", "content": user_text},
        ],
        model=None,
        num_predict=600,
        stream=False,
        stop=["<|start_header_id|>", "<|eot_id|>", "<|end_of_text|>", "assistant:"],
    ))
    usage = {
        "prompt_tokens": llm_result.prompt_tokens,
        "completion_tokens": llm_result.completion_tokens,
        "ttft_ms": llm_result.ttft_ms,
    }
    fallback["usage"] = usage
    if not llm_result.ok or not (llm_result.answer or "").strip():
        logger.warning("[assistant] bulk quote LLM failed: %s", llm_result.error_class)
        fallback["warnings"] = [f"llm_unavailable:{llm_result.error_class or 'unknown'}"]
        return fallback
    if _is_template_leak(llm_result.answer or ""):
        fallback["warnings"] = ["llm_unavailable:template_leak"]
        return fallback

    validation = validate_answer(
        answer=llm_result.answer or "",
        build=build,
        f_block_text=facts,
        citations=citations,
        llm_outcome="OK",
        pricing_results=[_pricing_result_to_dict(priced)],
        target_variant_skus=[str(variant.get("variant_sku") or "")],
        query=_bq_q,
    )
    if validation.outcome == "FALLBACK":
        fallback["warnings"] = ["llm_rejected_by_validator", *validation.warnings]
        fallback["model_used"] = llm_result.model_used
        # The rejected draft stays in the audit log; the bubble shows
        # the Rule Engine quote instead.
        try:
            from repositories.documents import audit_log_repo as _quote_audit_repo
            await _quote_audit_repo.create({
                "actor_username": "",
                "actor_role": "",
                "action": "post_validator_can_thiep",
                "target_type": "assistant_message",
                "target_id": str(build.id or "unknown"),
                "details": {
                    "changes": [
                        {
                            "rule": f.rule,
                            "field": f.field,
                            "original_value": f.original_value,
                            "replaced_with": f.replaced_with,
                            "reason": f.reason,
                        }
                        for f in validation.findings
                    ],
                    "rejected_draft": (llm_result.answer or "")[:2000],
                },
                "created_at": datetime.utcnow(),
            })
        except Exception:
            pass
        return fallback
    final_text = validation.corrected_answer or ""
    if not _quote_answer_complete(final_text, priced):
        fallback["warnings"] = ["llm_quote_incomplete"]
        fallback["model_used"] = llm_result.model_used
        return fallback
    try:
        _stock_n = int(variant.get("stock_qty")) if variant.get("stock_qty") is not None else None
    except (TypeError, ValueError):
        _stock_n = None
    if _stock_n is not None and _stock_n < qty:
        _quoted_left = _quote_shortage_conveyed(final_text, _stock_n, qty)
        _contradicts = _quote_shortage_contradicted(final_text)
        _verified_has_it = _quote_shortage_conveyed(verified_answer, _stock_n, qty)
        if _contradicts or not _quoted_left:
            if _verified_has_it:
                fallback["warnings"] = [f"llm_quote_shortage_dropped:stock={_stock_n},qty={qty}"]
            else:
                fallback["warnings"] = [f"llm_quote_shortage_unverifiable:stock={_stock_n},qty={qty}"]
            fallback["model_used"] = llm_result.model_used
            return fallback

    corrected_fields = _corrections_to_contract_fields(validation.findings)
    return {
        "answer": final_text,
        "outcome": "CORRECTED" if validation.outcome == "CORRECTED" else "OK",
        "mode": _response_mode(build.mode),
        "model_used": llm_result.model_used,
        "warnings": ["llm_quote_synthesis", f"tone:{tone}", *validation.warnings],
        "corrected_fields": corrected_fields or None,
        "usage": usage,
    }


                                                                  
                                                                     
_POLICY_SNAPSHOT_MISSING_EXCERPT = (
    "Ảnh chụp chính sách chưa được lưu cho câu trả lời này "
    "(bản ghi được tạo trước khi tính năng này được bật)."
)


_BUDGET_NOUN_STOPWORDS = frozenset({
    "các", "cho", "có", "dưới", "giá", "mua", "máy", "nào", "này",
    "tầm", "tối", "đa", "đến", "điện", "thoại", "trong", "từ", "tìm",
    "tất", "cả", "với", "không", "trên", "vậy", "rồi", "để", "là",
    "một", "những", "cần", "giúp", "tôi", "bạn", "nếu", "sản", "phẩm",
    "loại", "dòng", "pin", "ưu", "tiên", "chọn", "con", "thế", "sao",
    "bao", "nhiêu", "đây", "kia", "gì", "máy", "trong", "đồ", "anh",
    # Money units are part of the budget, never a product category.
    "triệu", "trieu", "tr", "nghìn", "nghin", "củ", "k", "đ", "đồng",
})


def _format_policy_tiers_excerpt(tiers: list[dict[str, Any]]) -> str:


    parts: list[str] = []
    for t in tiers or []:
        mn = t.get("min_qty")
        mx = t.get("max_qty")
        pct = t.get("percent")
        if mn is None or pct is None:
            continue
        try:
            mn_int = int(mn)
            pct_f = float(pct)
        except (TypeError, ValueError):
            continue
        if mx is None:
            bounds = f"{mn_int}+"
        else:
            try:
                mx_int = int(mx)
            except (TypeError, ValueError):
                continue
            bounds = f"{mn_int}–{mx_int}"
        parts.append(f"bậc {bounds}: {pct_f:.1f}%")
    return "; ".join(parts) or "Chiết khấu sỉ theo số lượng"


                                                                    
                                                                      
_F_HEADER_RE = re.compile(
    r"\[SỰ KIỆN ĐÃ XÁC MINH\s*[-–—]\s*nguồn:([^\]]+)\]",
)
_F_SECTION_END_RE = re.compile(r"=== |\[RÀNG BUỘC")


def _extract_f_block(prompt_text: str) -> str:


    if not prompt_text:
        return ""
    m = re.search(r"\[SỰ KIỆN ĐÃ XÁC MINH\s*[-–—]\s*nguồn:([^\]]+)\]",
                  prompt_text)
    if not m:
        return ""
    start = m.start()
    end_match = re.search(r"=== |\[RÀNG BUỘC", prompt_text[m.end():])
    end = (m.end() + end_match.start()) if end_match else len(prompt_text)
    return prompt_text[start:end].strip()


async def _scoped_fallback_facts(
    *,
    f_block_text: str,
    primary_product: Optional[Dict[str, Any]],
    state: Any,
    variant_skus: Optional[List[str]] = None,
    grounded_lines: Optional[List[str]] = None,
) -> str:
    """Build the fallback answer from one product's verified facts.

    The Rule Engine renders a fact line per catalogue row, so a turn
    that resolved a single product must not answer with the warranty
    and price of the whole session. The grounded facts the pipeline
    already computed come first; the F-block is only used to fill the
    gaps and only for the product the turn resolved.
    """
    product_name = ""
    variants: List[Dict[str, Any]] = []
    if primary_product is not None:
        product_name = str(primary_product.get("name") or "")
        variants = [
            v for v in (primary_product.get("variants") or [])
            if isinstance(v, dict)
        ]
    if not product_name:
        product_name = str(getattr(state, "active_product_name", None) or "")
    if not product_name:
        return "\n".join(grounded_lines or [])

    skus = {str(v.get("variant_sku") or "").strip() for v in variants}
    skus.discard("")
    skus.update(str(s).strip() for s in (variant_skus or []) if s)

    from services.answer_validator import _scope_fblock_to_product
    scoped = _scope_fblock_to_product(
        f_block_text,
        product_name=product_name,
        variant_skus=sorted(skus),
    )
    # The grounded facts are the more precise answer (they name the
    # variant the turn resolved), so they win; the scoped F-block only
    # fills in when the pipeline computed no fact of its own.
    grounded = "\n".join(grounded_lines or [])
    if grounded.strip():
        return grounded
    return scoped


def _corrections_to_contract_fields(
    findings: list[ValidationFinding],
) -> list[dict[str, Any]]:
    """Translate internal ValidationFinding rows to ``corrected_fields[]``.

    The contract requires ``{field, original_value, replaced_with}``
    per item; ``reason`` is included if present. We emit one row per
    finding that actually replaced a value (textual intervention).
    Pure warnings (no replaced_with) are NOT included - they ride in
    ``warnings[]`` instead.
    """
    out: list[dict[str, Any]] = []
    for f in findings:
        if f.replaced_with is None:
            continue
        item: dict[str, Any] = {
            "field": f.field or "unknown",
            "original_value": f.original_value,
            "replaced_with": f.replaced_with,
        }
        if f.reason:
            item["reason"] = f.reason
        out.append(item)
    return out


async def _audit_validation(
    *,
    context_build_id: str,
    user: dict[str, Any],
    findings: list[ValidationFinding],
) -> None:
    """Persist the validator's decisions into ``audit_logs``.

    We re-use the existing ``audit_logs`` collection (read by
    ``/api/v1/audit-logs``) with ``target_type='assistant_message'``.
    """
    if not findings:
        return
    details: dict[str, Any] = {
        "changes": [
            {
                "rule": f.rule,
                "field": f.field,
                "original_value": f.original_value,
                "replaced_with": f.replaced_with,
                "reason": f.reason,
            }
            for f in findings
        ]
    }
    entry = {
        "actor_username": user.get("username", ""),
        "actor_role": user.get("role", ""),
        "action": "post_validator_can_thiep",
        "target_type": "assistant_message",
        "target_id": str(context_build_id),
        "details": details,
        "created_at": datetime.utcnow(),
    }
    try:
        await audit_log_repo.create(entry)
    except Exception:
        pass


def _build_citations(segments: list[Any]) -> list[tuple[AssistantCitation, float]]:
    """Build citations from build.segments.

    Products do NOT carry a ``version_no`` (the catalog row is a single
    document of record; versioning applies to documents / policies).
    The contract however requires ``version_no >= 1`` on every
    citation row. We emit ``version_no=1`` for product citations
    so the FE panel can render a stable label ("<name> · v1") and
    the validator can match prices against the live R-block.
    """
    out: list[tuple[AssistantCitation, float]] = []
    for seg in segments:
        st = getattr(seg, "source_type", None)
        if st not in ("doc", "product", "policy"):
            continue
        version_no = getattr(seg, "version_no", None)
        if version_no is None:
            if st == "product":
                version_no = 1
            else:
                continue
        title = getattr(seg, "title", None)
        text = getattr(seg, "text", None)
        excerpt: str | None = None
        if text:
            excerpt = text.strip().replace("\n", " ")
            if len(excerpt) > 200:
                truncated = excerpt[:200]
                last_space = truncated.rfind(" ")
                excerpt = (truncated[:last_space] if last_space > 80 else truncated) + "..."
        bm25 = float(getattr(seg, "bm25_score", 0.0) or 0.0)
        out.append((
            AssistantCitation(
                source_type={"doc": "document"}.get(st, st),
                source_id=getattr(seg, "source_id", ""),
                version_no=int(version_no),
                snippet_ref=None,
                excerpt=excerpt,
            ),
            bm25,
        ))
    return out


def _dedupe_citations_by_source(
    items: list[tuple[AssistantCitation, float]],
) -> list[AssistantCitation]:


    if not items:
        return []

    out: list[AssistantCitation] = []
    seen: dict[tuple[str, str, int], int] = {}
    for c, bm25 in items:
        key = (c.source_type, c.source_id, int(c.version_no))
        idx = seen.get(key)
        if idx is None:
            merged = c.model_copy()
            merged.segment_count = 1
            out.append(merged)
            seen[key] = len(out) - 1
            out[-1].__dict__["_best_bm25"] = bm25
            continue
        existing = out[idx]
        existing.segment_count = (existing.segment_count or 1) + 1
        prev_best = existing.__dict__.pop("_best_bm25", -1.0)
        if bm25 > prev_best:
            existing.excerpt = c.excerpt
            existing.__dict__["_best_bm25"] = bm25
        else:
            existing.__dict__["_best_bm25"] = prev_best

    for c in out:
        c.__dict__.pop("_best_bm25", None)
    return out


_EXCERPT_NOISE_RE = re.compile(r"(?:^|\s)(?:_title|title|body)\s*:\s*", re.IGNORECASE)


def _clean_excerpt(text: str | None, limit: int = 200) -> str | None:
    """Drop ``_title:`` / ``body:`` index markers and collapse whitespace."""
    if not text:
        return None
    cleaned = re.sub(r"\s+", " ", _EXCERPT_NOISE_RE.sub(" ", text)).strip()
    return cleaned[:limit] or None


def _format_price_list_excerpt(row: Dict[str, Any]) -> str:
    """Readable summary of a price-list row built from its stored fields."""
    parts: list[str] = []
    if row.get("variant_sku"):
        parts.append(f"SKU {row['variant_sku']}")
    for key, label in (("list_price", "Giá niêm yết"), ("promo_price", "Giá khuyến mãi")):
        if row.get(key) is not None:
            amount = f"{int(round(float(row[key]))):,}".replace(",", ".")
            parts.append(f"{label} {amount}đ")
    start, end = row.get("effective_from"), row.get("effective_to")
    if start and end:
        parts.append(f"hiệu lực {start:%d/%m/%Y} - {end:%d/%m/%Y}")
    return "; ".join(parts)


async def _enrich_citations(
    citations: list[AssistantCitation],
    *,
    context_build_id: str | None = None,
) -> list[AssistantCitationDetail]:


    if not citations:
        return []

    from bson import ObjectId

    from core.database import get_database

    db = get_database()

    policy_snapshot_by_key: dict[tuple[str, int], Dict[str, Any]] = {}
    snapshot_missing = context_build_id is None
    if context_build_id and db is not None:
        try:
            build_row = await context_build_repo.get_by_build_id(context_build_id)
        except Exception:
            build_row = None
        if build_row:
            for ps in build_row.get("policy_snapshots") or []:
                pid = str(ps.get("policy_id") or "")
                try:
                    vno = int(ps.get("version_no") or 0)
                except (TypeError, ValueError):
                    continue
                if not pid:
                    continue
                policy_snapshot_by_key[(pid, vno)] = ps

    if db is None:
        out: list[AssistantCitationDetail] = []
        for c in citations:
            detail = AssistantCitationDetail(**c.model_dump())  # type: ignore[arg-type]
            if c.source_type == "policy":
                detail.excerpt = _POLICY_SNAPSHOT_MISSING_EXCERPT
            out.append(detail)
        return out

    doc_ids: list[ObjectId] = []
    product_ids: list[ObjectId] = []
    policy_ids_str: list[str] = []
    for c in citations:
        if c.source_type == "policy":
            policy_ids_str.append(c.source_id)
        else:
            try:
                oid = ObjectId(c.source_id)
            except Exception:
                continue
            if c.source_type == "document":
                doc_ids.append(oid)
            elif c.source_type == "product":
                product_ids.append(oid)

    title_by_doc: dict[str, str] = {}
    price_list_ids: set[str] = set()
    approved_at_by_doc_ver: dict[tuple[str, int], Any] = {}
    excerpt_by_doc_ver: dict[tuple[str, int], str] = {}
    if doc_ids:
        try:
            cursor = db["documents"].find(
                {"_id": {"$in": doc_ids}},
                {"title": 1},
            )
            async for row in cursor:
                title_by_doc[str(row["_id"])] = row.get("title") or "Tài liệu"
        except Exception:
            pass
        unresolved_ids = [oid for oid in doc_ids if str(oid) not in title_by_doc]
        if unresolved_ids:
            try:
                cursor = db["price_lists"].find(
                    {"_id": {"$in": unresolved_ids}},
                    {"title": 1, "approved_at": 1, "version_no": 1,
                     "list_price": 1, "promo_price": 1, "variant_sku": 1,
                     "effective_from": 1, "effective_to": 1},
                )
                async for row in cursor:
                    pl_id = str(row["_id"])
                    price_list_ids.add(pl_id)
                    title_by_doc[pl_id] = row.get("title") or "Bảng giá"
                    pl_vno = int(row.get("version_no") or 1)
                    approved_at_by_doc_ver[(pl_id, pl_vno)] = row.get("approved_at")
                    excerpt_by_doc_ver[(pl_id, pl_vno)] = _format_price_list_excerpt(row)
            except Exception:
                pass
        try:
            string_doc_ids = [str(oid) for oid in doc_ids]
            cursor = db["document_versions"].find(
                {
                    "document_id": {"$in": string_doc_ids},
                    "status": {"$in": ["Approved", "Superseded"]},
                },
                {"document_id": 1, "version_no": 1, "approved_at": 1,
                 "content_text": 1},
            )
            async for row in cursor:
                key = (str(row.get("document_id")), int(row.get("version_no") or 0))
                approved_at_by_doc_ver[key] = row.get("approved_at")
                body = (row.get("content_text") or "").strip()
                if body:
                    snippet = re.sub(r"\s+", " ", body)[:200]
                    excerpt_by_doc_ver[key] = snippet
        except Exception:
            pass

    title_by_product: dict[str, str] = {}
    excerpt_by_product: dict[str, str] = {}
    if product_ids:
        try:
            cursor = db["products"].find(
                {"_id": {"$in": product_ids}},
                {"name": 1, "model_family": 1, "sku": 1,
                 "short_desc": 1, "description": 1},
            )
            async for row in cursor:
                pid = str(row["_id"])
                title_by_product[pid] = (
                    row.get("name") or row.get("model_family") or row.get("sku") or "Sản phẩm"
                )
                desc = row.get("description") or row.get("short_desc") or ""
                if desc:
                    excerpt_by_product[pid] = re.sub(r"\s+", " ", desc)[:200]
        except Exception:
            pass

                                                                          
    out: list[AssistantCitationDetail] = []
    for c in citations:
        enriched = AssistantCitationDetail(**c.model_dump())  # type: ignore[arg-type]
        title = None
        approved_at = None
        if c.source_type == "document":
            title = title_by_doc.get(c.source_id)
            approved_at = approved_at_by_doc_ver.get((c.source_id, int(c.version_no)))
        elif c.source_type == "product":
            title = title_by_product.get(c.source_id)
        elif c.source_type == "policy":
            snap = policy_snapshot_by_key.get((c.source_id, int(c.version_no or 0)))
            if snap:
                title = snap.get("title") or None
                approved_at = snap.get("approved_at")
                tiers = snap.get("tiers") or []
                enriched.excerpt = _format_policy_tiers_excerpt(tiers)
            else:
                if snapshot_missing:
                    enriched.excerpt = _POLICY_SNAPSHOT_MISSING_EXCERPT
                else:
                    enriched.excerpt = _POLICY_SNAPSHOT_MISSING_EXCERPT

        enriched.title = title
        if c.source_type == "policy":
            enriched.approved_at = (
                approved_at.isoformat(timespec="seconds") if approved_at else None
            )
        elif c.source_type == "document":
            enriched.approved_at = (
                approved_at.isoformat(timespec="seconds") if approved_at else None
            )
            enriched.excerpt = _clean_excerpt(
                excerpt_by_doc_ver.get((c.source_id, int(c.version_no)))
            )
        elif c.source_type == "product":
            enriched.approved_at = None
            enriched.excerpt = _clean_excerpt(excerpt_by_product.get(c.source_id))
        display = title or c.source_id
        enriched.source_label = f"{display} · v{c.version_no}"
        out.append(enriched)
    return out


async def _persist_message(
    *,
    user: dict[str, Any],
    payload: AssistantAskRequest,
    response: AssistantAskResponse,
    conversation_id: str | None,
) -> str | None:
    """Persist one assistant response to ``messages``. Returns new id.

    Failures here MUST NOT bubble up to the user — the LLM has already
    produced a usable answer, so logging the message is a best-effort
    operation that we silently swallow.
    """
    try:
        citations_for_storage: list[dict[str, Any]] = []
        for c in (response.citations or []):
            if isinstance(c, dict):
                citations_for_storage.append(c)
            elif hasattr(c, "model_dump"):
                citations_for_storage.append(c.model_dump(exclude_none=True))
            else:
                citations_for_storage.append(dict(c))
        doc = {
            "conversation_id": conversation_id,
            "user_id": str(user.get("id") or user.get("_id") or ""),
            "username": user.get("username", ""),
            "user_role": user.get("role", ""),
            "role": "assistant",
            "query": payload.query,
            "qty": int(payload.qty),
            "content": response.answer,
            "citations": citations_for_storage,
            "context_build_id": response.context_build_id,
            "outcome": response.outcome,
            "mode": response.mode,
            "snapshot_version": int(response.snapshot_version or 0),
            "latency_ms": int(response.latency_ms or 0),
            "prompt_tokens": response.prompt_tokens,
            "completion_tokens": response.completion_tokens,
            "ttft_ms": response.ttft_ms,
            "model_used": response.model_used,
            "warnings": list(response.warnings or []),
            "corrected_fields": response.corrected_fields or [],
            "stream_conflict": getattr(response, "stream_conflict", None),
            "verified_alternative": getattr(response, "verified_alternative", None),
            "feedback": None,
            "request_id": (getattr(payload, "request_id", None) or None),
        }
        created = await messages_repo.create(doc)
        return created.get("id") or (str(created["_id"]) if created.get("_id") else None)
    except Exception:
        return None


def _recommended_products_from_query(query: str, limit: int = 3) -> list[dict[str, Any]]:
    """Best-effort product chip suggestions keyed off the user query.

    Kept as a stub so the module surface is stable. The real async
    implementation is :func:`_async_recommended_products`.
    """
    return []


async def _async_recommended_products(query: str, limit: int = 3) -> list[dict[str, Any]]:
    """Async sibling of ``_recommended_products_from_query``.

    Mirrors the keyword-routing the legacy ``AIService.chat`` does so
    the assistant answer always has a product chip strip to render.
    """
    try:
        from core.database import get_database
    except Exception:  # noqa: BLE001
        return []

    db = get_database()
    if db is None:
        return []

    q = (query or "").lower()
    keywords: list[str] = []
    if "iphone" in q:
        keywords.append("iphone")
    if "ipad" in q:
        keywords.append("ipad")
    if "macbook" in q:
        keywords.append("macbook")
    if "galaxy" in q:
        keywords.append("galaxy")
    if "xiaomi" in q:
        keywords.append("xiaomi")
    if "oppo" in q:
        keywords.append("oppo")
    if "watch" in q or "đồng hồ" in q:
        keywords.append("watch")
    if "tai nghe" in q or "airpods" in q or "buds" in q:
        keywords.append("buds")
    if "ốp" in q or "case" in q:
        keywords.append("case")
    if "cáp" in q or "cable" in q:
        keywords.append("cable")
    if "sạc" in q or "charger" in q:
        keywords.append("charger")
    if "dán" in q:
        keywords.append("dán")

    if not keywords:
        return []

    try:
        import re
        pattern = re.compile("|".join(re.escape(k) for k in keywords), re.IGNORECASE)
                                                                
        cur = db["products"].find(
            {
                "name": {"$regex": pattern},
                "$or": [
                    {"status": {"$exists": False}},
                    {"status": "Active"},
                ],
            },
            {"name": 1, "brand": 1, "slug": 1, "thumbnail": 1,
             "variants.price": 1, "model_family": 1},
        ).limit(limit)
        items = await cur.to_list(length=limit)
    except Exception:  # noqa: BLE001
        return []

    out: list[dict[str, Any]] = []
    for it in items:
        if "_id" in it:
            it["id"] = str(it.pop("_id"))
        out.append(it)
    return out



_SSE_COMMENT_LINE = b": ping\n\n"


def _sse_frame(event_type: str, payload: dict[str, Any]) -> bytes:
    """Serialise one event into a UTF-8 SSE frame."""
    data = json.dumps(payload, ensure_ascii=False, default=_sse_default)
    return f"event: {event_type}\ndata: {data}\n\n".encode("utf-8")


def _sse_default(o: Any) -> Any:
    """Best-effort JSON serialiser for pydantic / ObjectId values."""
    if hasattr(o, "model_dump"):
        return o.model_dump(exclude_none=True)
    if hasattr(o, "dict"):
        return o.dict(exclude_none=True)
    raise TypeError(
        f"Object of type {type(o).__name__} is not JSON serializable"
    )


def _response_to_envelope_dict(response: Any) -> dict[str, Any]:
    """Dump an AssistantAskResponse to the FE-facing envelope.

    Kept separate from ``_sse_default`` so the FE contract stays
    in one place even when the response model is enriched later.
    We strip server-only fields (``context_build_id``) from the
    top-level — the FE already fetches citations via
    ``/messages/{id}/citations`` and does not need the build id.
    Also maps the internal ``outcome`` field to the FE-facing
    ``status`` field (OK / NEEDS_CLARIFICATION / NO_DATA).
    """
    if hasattr(response, "model_dump"):
        dumped = response.model_dump(exclude_none=True)
    elif isinstance(response, dict):
        dumped = dict(response)
    else:
        dumped = dict(response)
    dumped.pop("context_build_id", None)
    outcome = dumped.pop("outcome", None)
    dumped["status"] = _status_from_outcome(outcome or "OK")
    # Deterministic / early-return finals carry no stream_meta frames,
    # so default them to branch B (post-validation progressive display).
    dumped.setdefault("stream_mode", "gated_full")
    dumped.setdefault("stream_branch", "B")
    return dumped


async def _find_idempotent_message(
    *, user_id: str, conversation_id: str | None, request_id: str,
) -> dict[str, Any] | None:
    """Return a previously persisted assistant message for this
    (user_id, conversation_id, request_id) triple, or ``None``.

    Reads the ``messages`` collection directly (the dedicated
    messages_repo is the public surface; this idempotency lookup
    only needs a one-column read, so we avoid touching the
    repository contract here). Tries the conversation-scoped
    query first and falls back to the user-scoped query so a
    client that retries without sending the conversation_id
    still hits the cache.
    """
    from bson import ObjectId

    from core.database import get_database

    db = get_database()
    if db is None:
        return None
    query_base: dict[str, Any] = {
        "user_id": str(user_id),
        "request_id": str(request_id),
        "role": "assistant",
    }
    if conversation_id:
        doc = await db["messages"].find_one(
            {**query_base, "conversation_id": str(conversation_id)},
            sort=[("created_at", -1)],
        )
        if doc is not None:
            return doc
    return await db["messages"].find_one(
        query_base, sort=[("created_at", -1)],
    )


async def _ensure_request_id(payload: Any) -> str:
    """Return the request_id to use for this turn, generating one when missing.

    The id is ALSO stamped onto the payload so every downstream
    call (idempotency re-read, persistence, audit) sees the same
    value. We support three payload shapes the handlers can hand
    us:

    * ``BaseModel``  — Pydantic v2 model (AssistantAskRequest).
      Default-construct models are NOT frozen, so we set the
      attribute in place.
    * ``dict`` — used by tests + the legacy ``_run_ask_pipeline``
      callers that wrap payloads in a plain dict. We mutate the
      dict in place.
    * Anything else — bare object; we cannot mutate, but the SSE
      envelope still carries the rid on every event so the FE
      can match the conversation.

    A previous revision called ``payload.model_copy`` and silently
    discarded the result, which meant the caller's payload never
    saw the generated id — the persisted message ended up with
    ``request_id=None`` and the idempotency replay never fired.
    The fix is plain attribute assignment for mutable models.
    """
    raw_rid = getattr(payload, "request_id", None)
    rid = (str(raw_rid) if raw_rid is not None else "").strip()
    if not rid:
        rid = uuid.uuid4().hex
    if raw_rid == rid:
        return rid
    try:
        setattr(payload, "request_id", rid)
    except Exception:
        try:
            payload["request_id"] = rid  # type: ignore[index]
        except Exception:
            pass
    return rid


async def _send_meta(
    *,
    request_id: str,
    conversation_id: str | None,
) -> bytes:
    """Build the ``meta`` event for the start of a turn."""
    return _sse_frame("meta", {
        "request_id": request_id,
        "conversation_id": conversation_id,
    })



_GREETING_TOKENS = (
    "chào", "chao", "xin chào", "xin chao", "hello", "hi", "hé lô", "he lo",
    "chào bạn", "chào anh", "chào chị", "chào em",
)
_GREETING_GRATITUDE = (
    "cảm ơn", "cam on", "thanks", "thank you", "cám ơn", "tuyệt vời",
)
_OVERVIEW_TOKENS = (
    "có bao nhiêu sản phẩm", "bao nhiêu sp", "bao nhiêu mặt hàng",
    "tổng cộng bao nhiêu", "tổng số sản phẩm", "catalogue có bao nhiêu",
    "catalog có bao nhiêu", "có mấy sản phẩm", "có bao nhiêu sku",
)

_POLICY_SIGNAL_RE = re.compile(
    r"(trả góp|tra gop|thanh toán|thanh toan|đổi trả|doi tra|"
    r"bảo hành|bao hanh|chính sách|chinh sach|khuyến mãi|khuyen mai)",
    re.IGNORECASE,
)
_LISTING_NAV_RE = re.compile(
    r"(xem tiếp|xem them|con gi nua|mẫu thứ|mau thu|mẫu số|mau so|#\d)",
    re.IGNORECASE,
)

_ATTRIBUTE_TOKEN_RE = re.compile(
    r"\d{1,4}\s*(?:gb|tb|mb|ram)\b", re.IGNORECASE
)

_IDENTITY_NAME_RE = re.compile(
    r"(bạn\s*tên\s*(gì|là\s*gì)|tên\s*(bạn|của\s*bạn)|bạn\s*là\s*ai)",
    re.IGNORECASE,
)
_IDENTITY_CREATOR_RE = re.compile(
    r"(ai\s*tạo|người\s*tạo|do\s*ai\s*(tạo|phát\s*triển|làm)|nhà\s*phát\s*triển)",
    re.IGNORECASE,
)


def _is_identity_query(query: str) -> str | None:
    """Return 'name' | 'creator' | None for bare identity questions."""
    q = _norm_lower(query or "")
    if not q:
        return None
    if re.search(r"\d", q):
        return None
    if any(
        kw in q
        for kw in (
            "giá", "bao nhiêu", "còn hàng", "bảo hành", "dung lượng",
            "gb", "tb", "màu", "sku", "mua", "so sánh", "chính sách",
        )
    ):
        return None
    if _IDENTITY_CREATOR_RE.search(query or ""):
        return "creator"
    if _IDENTITY_NAME_RE.search(query or ""):
        return "name"
    return None


def _format_vnd(amount: Optional[int]) -> str:
    """Render a VND amount in the short user-facing form.

    The assistant bubbles use ``12.500.000 đ`` / ``8 triệu`` style
    numbers; this helper picks the most readable one based on
    magnitude. Pass ``None`` to get the literal "—" placeholder.
    """
    if amount is None:
        return "—"
    try:
        v = int(amount)
    except (TypeError, ValueError):
        return str(amount)
    if v >= 1_000_000_000:
        return f"{v / 1_000_000_000:.1f} tỷ"
    if v >= 1_000_000:
        return f"{v / 1_000_000:.1f} triệu"
    if v >= 1_000:
        return f"{v / 1_000:.0f} nghìn"
    return f"{v} đ"


def _norm_lower(text: str) -> str:
    """Lowercase + collapse whitespace + strip leading punctuation."""
    if not text:
        return ""
    return " ".join(text.lower().split())


def _product_line_key(name: Optional[str]) -> str:
    """Normalise a product name for "is this the same product?" checks.

    The brand is dropped, so "Galaxy S26 Ultra" and "Samsung Galaxy
    S26 Ultra" are the same line and a turn that omits the brand is
    not read as a topic switch.
    """
    if not name:
        return ""
    from services.context_assembly.product_resolver import product_line_key

    return product_line_key(name)


def _is_topic_switch(
    *,
    new_brand: Optional[str],
    new_product: Optional[str],
    saved_brand: Optional[str],
    saved_product: Optional[str],
) -> bool:
    """True when the turn names a product other than the saved one.

    A different brand is conclusive. Within one brand the model line
    decides — "Samsung Galaxy S26 Ultra" after "Samsung Galaxy S25
    Ultra" is a new product, while "Xiaomi 17" after "Xiaomi 17
    256GB" is the same product asked again (the confirmed storage and
    colour must survive that).
    """
    saved_key = _product_line_key(saved_product)
    new_key = _product_line_key(new_product)
    if not new_key:
        return False
    if not saved_key:
        return True
    if new_key != saved_key:
        return True
    new_brand_key = _norm_lower(str(new_brand or ""))
    saved_brand_key = _norm_lower(str(saved_brand or ""))
    return bool(new_brand_key and saved_brand_key and new_brand_key != saved_brand_key)


_QUERY_SWITCH_WORDS = frozenset({
    "sang", "chuyen", "chuyển", "doi", "đổi", "thay", "lay", "lấy",
    "chose", "chon", "chọn", "mua", "dat", "đặt", "go", "gửi",
})


def _distinctive_query_tokens(keywords: Optional[List[str]]) -> List[str]:
    """Typed names that are neither generic nouns nor storage/number tokens.

    A verb like "sang" in "chuyển sang Samsung ..." must not veto the
    product match, so switch words are dropped here.
    """
    from services.context_assembly.extractor import _GENERIC_NOUNS

    out: List[str] = []
    for kw in keywords or []:
        k = str(kw or "").strip()
        if len(k) < 4 or _GENERIC_NOUNS.fullmatch(k.lower()):
            continue
        if re.fullmatch(r"\d+\s*(?:gb|tb|mb|kb)?", k, re.IGNORECASE):
            continue
        if _norm_lower(k) in _QUERY_SWITCH_WORDS:
            continue
        out.append(k)
    return out


def _title_has_tokens(title: Optional[str], tokens: List[str]) -> bool:
    """True when every token appears as a whole word in the title."""
    words = set(re.findall(r"\w+", _norm_lower(str(title or ""))))
    return all(t.lower() in words for t in tokens)


def _pin_conflict_tokens(keywords: Optional[List[str]]) -> List[str]:
    """Words that identify the product the turn names.

    Unlike :func:`_distinctive_query_tokens` the generic nouns are
    kept ("airpods", "tai nghe"), because they are what tells a
    headphone request apart from the phone the conversation is pinned
    to. Numbers and storage tokens are dropped: "3 chiếc" must not
    look like a product name.
    """
    out: List[str] = []
    seen: set[str] = set()
    for kw in keywords or []:
        k = str(kw or "").strip()
        if not k:
            continue
        if re.fullmatch(r"\d+[\s.,]*(?:gb|tb|mb|kb|w)?", k, re.IGNORECASE):
            continue
        if _norm_lower(k) in _QUERY_SWITCH_WORDS:
            continue
        parts = [p for p in re.split(r"\s+", k) if p]
        for part in [*parts, k]:
            if part.lower() not in seen:
                seen.add(part.lower())
                out.append(part)
    return out


def _pin_conflicts_with_keywords(
    *,
    pinned_title: str,
    query_tokens: List[str],
    candidate_titles: List[str],
) -> bool:
    """True when the pinned product must yield to the products this turn names.

    A turn that types a product name ("tai nghe AirPods Pro") opens a
    new topic even though the resolver could not resolve it to a model
    line. The decision compares how many of the typed words each
    candidate carries: a candidate that matches MORE words than the
    pinned product is the product the turn is about, so the pin is a
    leftover from the previous topic and must not answer.
    """
    if not query_tokens:
        return False
    pinned_words = set(re.findall(r"\w+", _norm_lower(str(pinned_title or ""))))
    pinned_hits = len({t.lower() for t in query_tokens} & pinned_words)
    for title in candidate_titles:
        words = set(re.findall(r"\w+", _norm_lower(str(title or ""))))
        hits = len({t.lower() for t in query_tokens} & words)
        if hits > pinned_hits:
            return True
    return False


_PINNED_UNAVAILABLE = object()


async def _load_pinned_product(
    *,
    product_repo: Any,
    state: Any,
    resolution: Any,
    query_tokens: Optional[List[str]] = None,
    candidate_titles: Optional[List[str]] = None,
) -> Any:
    """Return the catalogue product the conversation is pinned to.

    A turn that names no product of its own ("Con này bao nhiêu GB?",
    "Bảo hành bao lâu?") refers to the product the assistant already
    quoted, so that row is the one the answer must come from. The
    product is re-read from the catalogue and checked against the
    current session; a row that left the session makes the turn
    unanswerable (``_PINNED_UNAVAILABLE``) rather than letting an
    unrelated product answer for it.

    Returns ``None`` when the turn names a product of its own or asks
    for a list, so a topic switch still wins.
    """
    active_pid = getattr(state, "active_product_id", None)
    if not active_pid:
        return None
    if getattr(resolution, "product", None):
        return None
    if getattr(resolution, "is_listing", False):
        return None
    if getattr(resolution, "is_brand_question", False):
        return None

    try:
        doc = await product_repo.get_by_id(active_pid)
    except Exception:
        doc = None
    if not doc:
        return _PINNED_UNAVAILABLE

    if _pin_conflicts_with_keywords(
        pinned_title=str(doc.get("name") or ""),
        query_tokens=list(query_tokens or []),
        candidate_titles=list(candidate_titles or []),
    ):
        # The turn names another product, so the pin is stale.
        return None

    session_id = await _current_docx_session_id()
    doc_session = doc.get("current_session_id")
    if session_id and doc_session != session_id:
        return _PINNED_UNAVAILABLE

    return {
        "id": str(active_pid),
        "_id": str(active_pid),
        "name": doc.get("name") or "",
        "brand": doc.get("brand"),
        "model_family": doc.get("model_family"),
        "variants": doc.get("variants") or [],
    }


async def _current_docx_session_id() -> Optional[str]:
    """Return the id of the DOCX session whose status is Current."""
    try:
        from core.database import get_database
        db = get_database()
        if db is None:
            return None
        row = await db["docx_sessions"].find_one({"status": "Current"})
        if row and row.get("_id"):
            return str(row["_id"])
    except Exception:
        return None
    return None


def _decide_is_followup_budget(
    *,
    raw_query: str,
    state: Any,
    followup_resolution: dict[str, Any],
    active_product: Optional[dict[str, Any]],
) -> bool:
    """Decide whether a query carrying a budget pattern is a
    follow-up PRICE CONFIRMATION of the active product rather than a
    NEW SEARCH by budget.

    The decision is intentionally strict: returning True means "skip
    the budget filter in the collector, keep the active product in
    R-block". A false positive would resurrect an out-of-session
    product (e.g. OPPO Find X8 Pro in Phiên #7) and let the LLM
    answer with stale data. So we only return True when ALL of the
    following hold:

      1. The query carries a price pattern (bare "X triệu/tr").
      2. The user has an active product in conversation state
         (state.active_product_id set).
      3. The primary_product is still in the CURRENT session
         (i.e. its current_session_id matches the snapshot
         session) — out-of-session products must never bypass the
         filter.
      4. The query is a SHORT confirmative question: ends with
         "à", "à?", "hả", "hả?", "thế?", "thôi", or just
         "?"; AND the text is short (≤ 8 words) AND contains
         "giá" (or "bao nhiêu"). Phrases that start with
         "tìm", "có", "có ... nào", "dưới", "còn", "vậy",
         "máy khác" are EXCLUDED — they are new searches.
      5. The follow-up resolver did NOT return ``resolved=True``
         with a new active product. (When the resolver swaps the
         active product — e.g. user typed a new product name —
         this is a new product conversation, not a price
         confirmation.)

    Examples:
      * "Giá 8tr à?" + state has Find X8 Pro (in-session) → True
      * "giá 8tr đúng không" + state has Find X8 Pro (in-session) → True
      * "Giá 8tr à?" + state has Find X8 Pro (out-of-session) → False
      * "Có iPhone nào dưới 8tr?" (any state) → False (new search)
      * "iPhone giá 8tr" (Turn 1, no state) → False
      * "Vậy tìm máy khác dưới 8tr" (any state) → False
    """
    q = _norm_lower(raw_query)
    if not q:
        return False
    has_qmark = "?" in q
    has_confirm_tail = bool(
        re.search(
            r"(\?|kh[oô]ng|[àa]\s*\?|h[ảa]\s*\?|th[ếe]\s*\?|"
            r"th[ôo]i\s*\?|nh[ỉi]\s*\?|v[ậa]y\s*\?|\.\.\.|\u2026)$",
            q.strip(),
        )
    )
    if not (has_qmark or has_confirm_tail):
        return False
    has_price_pat = bool(
        re.search(r"\b\d+(?:[.,]\d+)?\s*(?:triệu|tr|củ)\b", q)
    )
    if not has_price_pat:
        return False
    if re.search(
        r"^(c[óo]\s+n[àa]o|c[óo]\s+\w+\s+n[àa]o|"
        r"t[ìi]m\s|m[áa]y\s+kh[áa]c|"
        r"v[ậa]y\s+t[ìi]m|v[ậa]y\s+c[óo]n|"
        r"v[ậa]y\s+th[ôo]r?i|"
        r"d[ưu][ớo]i|kh[oô]ng\s+qu[áa]|"
        r"t[ốo]i\s+đ[aa])",
        q,
    ):
        return False
    active_pid = (state.active_product_id if state else None) or ""
    if not active_pid:
        return False
    if active_product is None:
        return False
    prod_pid = str(active_product.get("id") or active_product.get("_id") or "")
    if prod_pid != active_pid:
        return False
    prod_session = active_product.get("current_session_id")
    if prod_session is None:
        return False
    new_pid = (followup_resolution or {}).get("active_product_id") or ""
    if new_pid and new_pid != active_pid:
        return False
    if not re.search(r"\b(gi[áa]|bao\s*nhi[êe]u)\b", q):
        return False
    word_count = len(q.split())
    if word_count > 8:
        return False
    return True


def _label_warranty_variant(
    answer: str,
    *,
    product_name: str,
    confirmed_variant_sku: str,
    variants: List[Dict[str, Any]],
) -> str:
    """Name the confirmed variant in a warranty answer.

    A catalogue product row carries one base name even when it holds
    several storage and colour variants, so a customer who already
    confirmed 512GB would otherwise be told about the 256GB row.
    """
    base = str(product_name or "").strip()
    sku = str(confirmed_variant_sku or "").strip()
    if not answer or not base or not sku:
        return answer
    try:
        from services.product_display import base_product_name
        stem = base_product_name(base) or base
    except Exception:
        stem = base
    for variant in variants or []:
        if not isinstance(variant, dict):
            continue
        if str(variant.get("variant_sku") or "") != sku:
            continue
        parts = [
            str(variant.get("storage") or "").strip(),
            str(variant.get("color") or "").strip(),
        ]
        suffix = " · ".join(p for p in parts if p)
        if not suffix:
            break
        # The catalogue name already ends in the base capacity, so the
        # variant label replaces it instead of being appended to it.
        label = f"{stem} — {suffix}"
        return answer.replace(base, label, 1)
    return answer


def _is_capability_query(query: str) -> bool:
    """Return True when the user asks what the assistant can do.

    "Chào bạn, bạn hỗ trợ được gì?" is a greeting plus a capability
    question; it must be answered from the assistant identity config
    instead of falling through to the product pipeline.
    """
    norm = _norm_lower(query or "")
    if not norm:
        return False
    if re.search(r"\d", norm):
        return False
    for kw in (
        "giá", "bao nhiêu", "còn hàng", "bảo hành", "dung lượng",
        "mua", "so sánh", "chính sách", "tương thích", "tồn kho",
    ):
        if kw in norm:
            return False
    return bool(re.search(
        r"(hỗ\s*trợ\s*được\s*gì|ho\s*tro\s*duoc\s*gi|"
        r"làm\s*được\s*gì|lam\s*duoc\s*gi|"
        r"giúp\s*được\s*gì|giup\s*duoc\s*gi|"
        r"biết\s*làm\s*gì|biet\s*lam\s*gi|"
        r"chức\s*năng\s*gì|chuc\s*nang\s*gi|"
        r"làm\s*được\s*những\s*gì|lam\s*duoc\s*nhung\s*gi|"
        r"có\s*thể\s*làm\s*gì|co\s*the\s*lam\s*gi)",
        norm,
    ))


def _is_pure_greeting(query: str) -> bool:
    """Return True when ``query`` is a bare greeting or gratitude, with
    no product / pricing / stock / accessory / compatibility signal.

    The check is intentionally conservative: if the message also
    contains a numeric storage token, a product name, or any of the
    regular intent keywords, we treat it as a regular turn instead.
    This way ``chào, cho mình hỏi Xiaomi 17 giá bao nhiêu`` still
    goes through the regular pipeline.
    """
    norm = _norm_lower(query)
    if not norm:
        return False
    bare = "".join(ch for ch in norm if ch.isalnum() or ch.isspace()).strip()
    if not bare:
        return False
    if bare in _GREETING_TOKENS or bare in _GREETING_GRATITUDE:
        return True
    if re.search(r"\d", bare):
        return False
    for tok in _GREETING_TOKENS:
        if bare == tok or bare.startswith(tok + " "):
            tail = bare[len(tok):].strip()
            if tail and any(kw in tail for kw in (
                "giá", "bao nhiêu", "còn hàng", "bảo hành", "tương thích",
                "mua", "có", "?", "sku", "sp", "dung lượng", "gb",
                "tb", "ram", "màu", "color", "size", "tiền", "tính",
                "chiếc", "lấy",
            )):
                return False
            if len(tail) <= 12:
                return True
    return False


def _is_overview_query(query: str) -> bool:
    """Return True when the user is asking for a catalog overview."""
    norm = _norm_lower(query)
    if not norm:
        return False
    return any(tok in norm for tok in _OVERVIEW_TOKENS)


async def _catalog_overview_payload() -> dict[str, Any]:
    """Compute the product + SKU + category counts straight from the DB.

    We deliberately query the live ``products`` and ``categories``
    collections instead of trying to derive numbers from the
    orchestrator's R-block. The R-block only carries products that
    match the current query — counting those would give a
    per-query subset, not the catalogue size.
    """
    from core.database import get_database
    db = get_database()
    if db is None:
        return {
            "product_count": 0,
            "sku_count": 0,
            "categories": [],
        }
    product_pipeline = [
        {"$group": {"_id": "$sku"}},
        {"$count": "n"},
    ]
    product_groups: list[dict[str, Any]] = []
    async for row in db["products"].aggregate(product_pipeline):
        product_groups.append(row)
    product_count = int(product_groups[0]["n"]) if product_groups else 0
    sku_pipeline = [
        {"$project": {
            "n": {
                "$size": {"$ifNull": ["$variants", []]},
            },
        }},
        {"$group": {"_id": None, "total": {"$sum": "$n"}}},
    ]
    sku_total = 0
    async for row in db["products"].aggregate(sku_pipeline):
        sku_total = int(row.get("total") or 0)
        break
    category_names: list[str] = []
    cursor = db["categories"].find({}, {"name": 1, "slug": 1}).sort("name", 1)
    seen_norm: set[str] = set()
    async for cat in cursor:
        label = (cat.get("name") or cat.get("slug") or "").strip()
        if not label:
            continue
        norm = " ".join(label.lower().split())
        if norm in seen_norm:
            continue
        seen_norm.add(norm)
        category_names.append(label)
    return {
        "product_count": product_count,
        "sku_count": sku_total,
        "categories": category_names,
    }


async def _maybe_handle_smalltalk_or_overview(
    *,
    payload: AssistantAskRequest,
    state: Any,
    user: dict,
    t_start: float,
) -> Optional[AsyncIterator[dict[str, Any]]]:
    """Return an async iterator that yields the short-circuit response
    for bare greetings and catalog-overview queries, or ``None`` when
    the regular pipeline should run.

    A bare greeting never clears the active product state — the
    user may be in the middle of a multi-turn quote and just
    said thanks. The state is preserved across the short-circuit.
    """
    query = (payload.query or "").strip()
    if not query:
        return None
    if _POLICY_SIGNAL_RE.search(query) or _LISTING_NAV_RE.search(query):
        return None
    if _SCOPE_COUNT_RE.search(query):
        return None
    _identity_kind = _is_identity_query(query)
    if _identity_kind is not None:
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        try:
            from config.assistant_identity import (
                ASSISTANT_CREATOR,
                ASSISTANT_NAME,
                ASSISTANT_ROLE,
            )
            _id_name, _id_role, _id_creator = ASSISTANT_NAME, ASSISTANT_ROLE, ASSISTANT_CREATOR
        except Exception:
            _id_name, _id_role = "Trợ lý bán hàng Tech Store", "trợ lý bán hàng của Tech Store"
            _id_creator = "đội ngũ Tech Store"
        if _identity_kind == "creator":
            answer = (
                f"Mình là {_id_name} — {_id_role}, "
                f"do {_id_creator} phát triển để hỗ trợ bán hàng. "
                "Bạn cần hỏi về sản phẩm, giá hay báo giá không?"
            )
            _warn = "identity_creator"
        else:
            answer = (
                f"Mình là {_id_name} — {_id_role}. "
                "Bạn cần hỗ trợ về sản phẩm, giá, bảo hành hay phụ kiện?"
            )
            _warn = "identity_name"
        identity_resp = AssistantAskResponse(
            answer=answer,
            citations=[],
            context_build_id="identity",
            outcome="OK",
            mode="FALLBACK",
            snapshot_version=1,
            latency_ms=latency_ms,
            model_used=None,
            warnings=[_warn],
            conversation_id=state.conversation_id,
        )
        message_id = await _persist_message(
            user=user, payload=payload, response=identity_resp,
            conversation_id=state.conversation_id,
        )
        if message_id:
            identity_resp.message_id = message_id
        try:
            await update_state_from_turn(
                state=state,
                raw_query=payload.query,
                active_product=None,
                confirmed_storage=state.confirmed_storage,
                confirmed_color=state.confirmed_color,
                pending_clarification=state.pending_clarification,
                last_turn_kind="smalltalk",
                snapshot_version=1,
            )
        except Exception:
            logger.exception(
                "assistant.state_save_failed for conversation %s",
                conversation_id,
            )

        async def _gen_identity():
            yield {"type": "citations", "items": []}
            yield {"type": "final", "response": identity_resp}
        return _gen_identity()
    if _is_pure_greeting(query):
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        try:
            from config.assistant_identity import ASSISTANT_NAME, ASSISTANT_ROLE
            _id_name, _id_role = ASSISTANT_NAME, ASSISTANT_ROLE
        except Exception:
            _id_name, _id_role = "Trợ lý bán hàng Tech Store", "trợ lý bán hàng của Tech Store"
        answer = (
            f"Xin chào bạn! Mình là {_id_name} — {_id_role}. "
            "Bạn đang cần hỗ trợ về sản phẩm, giá, bảo hành hay phụ kiện?"
        )
        greeting_resp = AssistantAskResponse(
            answer=answer,
            citations=[],
            context_build_id="greeting",
            outcome="OK",
            mode="FALLBACK",
            snapshot_version=1,
            latency_ms=latency_ms,
            model_used=None,
            warnings=["smalltalk_greeting"],
            conversation_id=state.conversation_id,
        )
        message_id = await _persist_message(
            user=user, payload=payload, response=greeting_resp,
            conversation_id=state.conversation_id,
        )
        if message_id:
            greeting_resp.message_id = message_id
        try:
            await update_state_from_turn(
                state=state,
                raw_query=payload.query,
                active_product=None,
                confirmed_storage=state.confirmed_storage,
                confirmed_color=state.confirmed_color,
                pending_clarification=state.pending_clarification,
                last_turn_kind="smalltalk",
                snapshot_version=1,
            )
        except Exception:
            logger.exception(
                "assistant.state_save_failed for conversation %s",
                conversation_id,
            )

        async def _gen():
            yield {"type": "citations", "items": []}
            yield {"type": "final", "response": greeting_resp}
        return _gen()
    if _is_capability_query(query):
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        try:
            from config.assistant_identity import capability_answer
            answer = capability_answer()
        except Exception:
            answer = (
                "Mình hỗ trợ tra cứu sản phẩm, báo giá theo dung lượng, "
                "màu và số lượng, cùng tồn kho và bảo hành. "
                "Anh/chị cần hỏi sản phẩm nào ạ?"
            )
        capability_resp = AssistantAskResponse(
            answer=answer,
            citations=[],
            context_build_id="capability",
            outcome="OK",
            mode="FALLBACK",
            snapshot_version=1,
            latency_ms=latency_ms,
            model_used=None,
            warnings=["smalltalk_capability"],
            conversation_id=state.conversation_id,
        )
        message_id = await _persist_message(
            user=user, payload=payload, response=capability_resp,
            conversation_id=state.conversation_id,
        )
        if message_id:
            capability_resp.message_id = message_id
        try:
            await update_state_from_turn(
                state=state,
                raw_query=payload.query,
                active_product=None,
                confirmed_storage=state.confirmed_storage,
                confirmed_color=state.confirmed_color,
                pending_clarification=state.pending_clarification,
                last_turn_kind="smalltalk",
                snapshot_version=1,
            )
        except Exception:
            logger.exception(
                "assistant.state_save_failed for conversation %s",
                conversation_id,
            )

        async def _gen_capability():
            yield {"type": "citations", "items": []}
            yield {"type": "final", "response": capability_resp}
        return _gen_capability()
    if _is_overview_query(query):
        overview = await _catalog_overview_payload()
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        cats = overview["categories"]
        if cats:
            cats_text = ", ".join(cats)
        else:
            cats_text = "(chưa có dữ liệu danh mục)"
        answer = (
            f"Hiện có {overview['product_count']} mã sản phẩm, "
            f"{overview['sku_count']} SKU/Cấu hình, "
            f"thuộc {len(cats)} danh mục: {cats_text}. "
            "Bạn muốn xem nhóm nào?"
        )
        overview_resp = AssistantAskResponse(
            answer=answer,
            citations=[],
            context_build_id="catalog_overview",
            outcome="OK",
            mode="FALLBACK",
            snapshot_version=1,
            latency_ms=latency_ms,
            model_used=None,
            warnings=["catalog_overview"],
            conversation_id=state.conversation_id,
        )
        message_id = await _persist_message(
            user=user, payload=payload, response=overview_resp,
            conversation_id=state.conversation_id,
        )
        if message_id:
            overview_resp.message_id = message_id
        try:
            await update_state_from_turn(
                state=state,
                raw_query=payload.query,
                active_product=None,
                confirmed_storage=state.confirmed_storage,
                confirmed_color=state.confirmed_color,
                pending_clarification=state.pending_clarification,
                last_turn_kind="overview",
                snapshot_version=1,
            )
        except Exception:
            logger.exception(
                "assistant.state_save_failed for conversation %s",
                conversation_id,
            )

        async def _gen():
            yield {"type": "citations", "items": []}
            yield {"type": "final", "response": overview_resp}
        return _gen()
    return None


async def _lookup_product_by_name(
    product_repo,
    keywords: list[str] | None,
    raw_query: str,
) -> dict[str, Any] | None:
    """Find the catalogue product a question names, for the spec branches.

    The R-block can be empty for a bare spec question ("Samsung Galaxy
    S25 Ultra dung lượng bao nhiêu?"), and without a product the spec
    branch has nothing to answer from. The abbreviation-aware search finds
    the real row the Sales named; nothing is invented here.
    """
    from services.product_search import search_products
    from services.product_display import base_product_name
    import unicodedata as _ud
    import re as _re

    def _norm(s: object) -> str:
        n = _ud.normalize("NFD", str(s or "").lower())
        n = "".join(c for c in n if _ud.category(c) != "Mn").replace("đ", "d")
        return " ".join(n.split())

    candidates = [k for k in (keywords or []) if k]
    queries: list[str] = []
    if candidates:
        queries.append(" ".join(candidates))
    if raw_query:
        queries.append(raw_query)
    session_id: str | None = None
    try:
        session_id = await _current_docx_session_id()
    except Exception:
        session_id = None
    pool: list[tuple[dict[str, Any], int, int, int, int, str]] = []
    for query in queries:
        try:
            result = await search_products(product_repo, query, limit=10)
        except Exception:
            continue
        qn = _norm(query)
        qb = _norm(base_product_name(query))
        for hit in getattr(result, "items", None) or []:
            doc = getattr(hit, "doc", None)
            if not (isinstance(doc, dict) and doc.get("variants")):
                continue
            if session_id and doc.get("current_session_id") not in (None, session_id):
                continue
            name_n = _norm(doc.get("name"))
            base_n = _norm(base_product_name(doc.get("name")))
            model_n = _norm(doc.get("model_family"))
            if qn and (name_n == qn or base_n == qn or model_n == qn):
                tier = 0
            elif qb and (base_n == qb or model_n == qb):
                tier = 0
            elif qn and (
                name_n.startswith(qn + " ")
                or base_n.startswith(qn + " ")
                or model_n.startswith(qn + " ")
            ):
                tier = 1
            elif qb and (
                base_n.startswith(qb + " ")
                or model_n.startswith(qb + " ")
                or name_n.startswith(qb + " ")
            ):
                tier = 1
            elif qn and (
                _re.search(r"(^|\s)" + _re.escape(qn) + r"(\s|$)", name_n)
                or _re.search(r"(^|\s)" + _re.escape(qn) + r"(\s|$)", base_n)
                or _re.search(r"(^|\s)" + _re.escape(qn) + r"(\s|$)", model_n)
            ):
                tier = 2
            else:
                tier = 3
            pos = name_n.find(qn) if tier == 2 and qn in name_n else 0
            score = int(getattr(hit, "score", 0) or 0)
            did = str(doc.get("_id") or doc.get("id") or "")
            pool.append((doc, tier, pos, score, len(name_n), did))
    if not pool:
        return None
    pool.sort(key=lambda e: (e[1], e[2], -e[3], e[4]))
    top, second = pool[0], pool[1] if len(pool) > 1 else None
    if second is not None and second[5] != top[5] and second[1] == top[1]:
        return None
    return top[0]


#: Phrases that mean "write me content", not "answer my question".
#: The catalogue shortcuts below answer a question; on a writing task
#: they would replace the requested article with a price listing.
_CONTENT_GENERATION_MARKERS: tuple[str, ...] = (
    "viết bài", "viết caption", "viết đoạn", "viết lại",
    "viết mô tả", "viết nội dung", "viết quảng cáo", "viết lời",
    "viết tin", "viết cho",
    "soạn lời nhắn", "soạn tin nhắn", "soạn tin", "soạn nội dung",
    "soạn bài", "soạn thông điệp",
    "đăng bài", "bài đăng", "caption", "kịch bản",
    "thêm lời mời", "thêm ưu đãi", "thêm vào bài", "thêm thông tin",
    "thêm câu",
)


def _is_content_generation_request(query: str) -> bool:
    """True when the turn asks for written content, not for information.

    A marketing turn ("viết bài giới thiệu iPhone ... giá khuyến
    mãi") must reach the model: the deterministic catalogue answers
    would silently replace the requested article with a price list.
    """
    low = (query or "").lower()
    return any(marker in low for marker in _CONTENT_GENERATION_MARKERS)


def _is_budget_only_request(*, normalized: Any, entities: Any) -> bool:
    """True when the turn asks only "what fits in this budget?".

    Such a turn names a price band and nothing else: no brand, no
    model, no usage need and no exclusion. The catalogue can answer
    it exactly, so the LLM is not asked to — otherwise it drifts into
    the handbook FAQ or proposes a product outside the budget.
    """
    if normalized is None:
        return False
    if normalized.budget_min is None and normalized.budget_max is None:
        return False
    if normalized.brand or normalized.sku or normalized.rank_by:
        return False
    if normalized.category_name is None:
        return False
    if getattr(entities, "need_tags", None):
        return False
    if getattr(entities, "exclude_brand", None) \
            or getattr(entities, "exclude_storage", None) \
            or getattr(entities, "exclude_color", None):
        return False
    if getattr(entities, "storage", None) or getattr(entities, "colors", None):
        return False
    if getattr(entities, "product_keywords", None):
        return False
    return True


def _names_a_product(*, normalized: Any, resolution: Any) -> bool:
    """True when the turn names a brand, a model or a SKU.

    The catalogue-wide shortcuts (promo policy, category listing) only
    fit a turn that names no product. As soon as a product is named
    the answer must come from that product's own rows.
    """
    if getattr(normalized, "brand", None) or getattr(normalized, "sku", None):
        return True
    if getattr(resolution, "brand", None) or getattr(resolution, "model", None):
        return True
    if getattr(resolution, "product", None):
        return True
    return False


async def _maybe_handle_deterministic_intent(
    *,
    normalized: Any,
    resolution: Any,
    state: Any,
) -> Optional[tuple[Any, str]]:
    """Compute grounded facts for intents the LLM must verbalize.

    Ranking, brand enumeration and consult triage stay grounded in
    the session catalogue, but the result is returned as fact text
    for the LLM prompt instead of a template reply.
    Returns ``(answer, turn_kind)`` or ``None`` when the intent is not
    one of these.
    """
    from services.context_assembly.deterministic import (
        browse_category,
        consult_clarifying_question,
        phone_brand_listing,
        promo_policy_status,
        rank_price_extremes,
    )

    intents = list(getattr(normalized, "intents", None) or [])
    if not intents:
        return None
    primary = intents[0]

    if primary in ("ranking_max", "ranking_min"):
        direction = "desc" if primary == "ranking_max" else "asc"
        limit = int(getattr(normalized, "rank_limit", None) or 1)
        category = getattr(normalized, "category_name", None)
        if category == "phone":
            category = "điện thoại"
        det = await rank_price_extremes(
            direction=direction,
            brand=getattr(normalized, "brand", None),
            category_name=category,
            limit=limit,
        )
        return det, "deterministic_rank"

    if primary == "brand_listing":
        det = await phone_brand_listing()
        return det, "deterministic_brand_listing"

    if primary == "promo":
        # The generic policy status only answers a general "có khuyến
        # mãi gì không". When the turn names a product, the customer
        # wants that SKU's two prices, so the model handles it.
        if not _names_a_product(normalized=normalized, resolution=resolution):
            det = await promo_policy_status()
            return det, "deterministic_promo"

    if primary == "browse_category":
        category = getattr(normalized, "category_name", None)
        if category and not _names_a_product(
            normalized=normalized, resolution=resolution,
        ):
            det = await browse_category(category_name=category)
            return det, "deterministic_browse_category"

    if primary == "best_model":
        brand = (
            getattr(resolution, "brand", None)
            or getattr(normalized, "brand", None)
            or getattr(state, "pending_brand", None)
        )
        det = await consult_clarifying_question(brand=brand)
        return det, "deterministic_clarify_need"

    return None


async def _run_ask_pipeline(
    *,
    payload: AssistantAskRequest,
    user: dict,
) -> AsyncIterator[dict[str, Any]]:


    t_start = time.perf_counter()

                                                                             
    from services.context_assembly import ContextBuildOptions, build_context
    from services.context_assembly.layout import split_system_and_prompt
    from services.context_assembly.orchestrator import (
        ContextBudgetExceeded,
        SnapshotNotBuilt,
    )
    from services.conversation_state import (
        ConversationState,
        ensure_owned,
        new_conversation_id,
        resolve_followup,
        update_state_from_turn,
    )
    from services.assistant_turn.variant_resolution import resolve_variant
    from services.context_assembly.extractor import (
        IntentKind,
        extract as extract_entities,
    )

    conversation_id = payload.conversation_id or new_conversation_id()
    state: Optional[ConversationState] = await ensure_owned(conversation_id, user)
    if state is None and payload.conversation_id:
        state = ConversationState()
        state.conversation_id = conversation_id
        state.user_id = str(user.get("id") or user.get("_id") or "")
        state.username = user.get("username", "")
    elif state is None:
        state = ConversationState()
        state.conversation_id = conversation_id
        state.user_id = str(user.get("id") or user.get("_id") or "")
        state.username = user.get("username", "")

    short_circuit = await _maybe_handle_smalltalk_or_overview(
        payload=payload, state=state, user=user, t_start=t_start,
    )
    if short_circuit is not None:
        async for ev in short_circuit:
            yield ev
        return

    if state.active_product_id:
        try:
            stale_check = await product_repo.get_by_id(state.active_product_id)
        except Exception:
            stale_check = None
        if (
            stale_check is not None
            and stale_check.get("current_session_id") is None
        ):
            state.active_product_id = None
            state.active_product_name = None
            state.active_brand = None
            state.active_model_family = None
            state.confirmed_storage = None
            state.confirmed_color = None
            state.confirmed_ram = None
            state.pending_clarification = None
            try:
                from services.conversation_state import upsert_state
                await upsert_state(state)
            except Exception:
                logger.exception(
                    "assistant.stale_product_reset: state save failed "
                    "for conversation %s", conversation_id,
                )

    from services.context_assembly.product_resolver import resolve_query
    _topic_resolution = resolve_query(payload.query)
    _pending_is_product = str(getattr(state, "pending_clarification", None) or "") == "product"
    _has_pick_ids = bool(
        getattr(payload, "selected_product_id", None)
        or getattr(payload, "option_id", None)
        or getattr(payload, "clarification_id", None)
    )
    _new_brand_l = str(_topic_resolution.brand or "").strip().lower()
    if _new_brand_l and not _has_pick_ids and (
        _pending_is_product
        or getattr(state, "pending_clarification", None)
        or getattr(state, "candidate_variants", None)
        or getattr(state, "active_product_id", None)
    ):
        _ctx_names: list[str] = []
        try:
            for _pc in list(getattr(state, "candidate_variants", None) or []):
                if isinstance(_pc, dict):
                    _nm = str(_pc.get("product_name") or "").lower()
                    if _nm:
                        _ctx_names.append(_nm)
        except Exception:
            pass
        for _sn in (
            str(getattr(state, "active_product_name", None) or ""),
            str(getattr(state, "active_brand", None) or ""),
        ):
            if _sn.strip():
                _ctx_names.append(_sn.lower())
        # The product name rarely spells the brand out ("iPhone 18 Pro
        # 256GB" is an Apple device), so the brand of the candidate
        # products is read from the catalogue. Without it every
        # clarification answer would look like a brand switch.
        _ctx_brands: list[str] = []
        _ctx_pids: list[str] = []
        for _row in (
            list(getattr(state, "last_listed_products", None) or [])
            + list(getattr(state, "candidate_variants", None) or [])
        ):
            if not isinstance(_row, dict):
                continue
            _pid = str(
                _row.get("product_id") or _row.get("id") or _row.get("option_id") or ""
            ).strip()
            if _pid and _pid not in _ctx_pids:
                _ctx_pids.append(_pid)
        for _pid in _ctx_pids[:20]:
            try:
                _pdoc = await product_repo.get_by_id(_pid)
            except Exception:
                _pdoc = None
            if not isinstance(_pdoc, dict):
                continue
            _b = str(_pdoc.get("brand") or "").strip().lower()
            if _b:
                _ctx_brands.append(_b)
            _nm = str(_pdoc.get("name") or "").strip().lower()
            if _nm:
                _ctx_names.append(_nm)
        if _ctx_names and not any(
            _new_brand_l in str(_n or "").lower() for _n in _ctx_names
        ) and not any(
            _new_brand_l == _b or _new_brand_l in _b for _b in _ctx_brands
        ):
            state.pending_clarification = None
            state.pending_clarification_id = None
            state.pending_reason = None
            state.candidate_variants = []
            state.last_listed_products = []
            state.confirmed_storage = None
            state.confirmed_color = None
            state.confirmed_ram = None
            state.confirmed_variant_sku = None
            state.active_product_id = None
            state.active_product_name = None
            state.active_brand = None
            state.active_model_family = None
            try:
                from services.conversation_state import upsert_state
                await upsert_state(state)
            except Exception:
                logger.exception(
                    "assistant.brand_switch_guard: state reset failed "
                    "for conversation %s", conversation_id,
                )
            _pending_is_product = False
    if (
        _topic_resolution.brand
        and _topic_resolution.product
        and not _has_pick_ids
        and _pending_is_product
    ):
        _pend_names = []
        try:
            for _pc in list(getattr(state, "candidate_variants", None) or []):
                if isinstance(_pc, dict) and str(_pc.get("product_name") or "").strip():
                    _pend_names.append(str(_pc.get("product_name")))
        except Exception:
            _pend_names = []
        _new_line = f"{_topic_resolution.brand or ''} {_topic_resolution.product or ''}".strip().lower()
        _new_brand = str(_topic_resolution.brand or "").strip().lower()
        _pend_brands = []
        try:
            for _pc in list(getattr(state, "candidate_variants", None) or []):
                if isinstance(_pc, dict):
                    _nm = str(_pc.get("product_name") or "").lower()
                    if _nm:
                        _pend_brands.append(_nm)
        except Exception:
            _pend_brands = []
        _brand_switched = bool(
            _new_brand
            and _pend_brands
            and not any(_new_brand in str(_n or "").lower() for _n in _pend_brands)
        )
        # The candidate names do not spell the brand out, so the brand
        # of the pending products is read from the catalogue before a
        # switch is declared.
        if _brand_switched:
            _pend_brand_docs: list[str] = []
            for _pc in list(getattr(state, "candidate_variants", None) or []):
                if not isinstance(_pc, dict):
                    continue
                _pid = str(
                    _pc.get("product_id") or _pc.get("id") or _pc.get("option_id") or ""
                ).strip()
                if not _pid:
                    continue
                try:
                    _pdoc = await product_repo.get_by_id(_pid)
                except Exception:
                    _pdoc = None
                if isinstance(_pdoc, dict):
                    _b = str(_pdoc.get("brand") or "").strip().lower()
                    if _b:
                        _pend_brand_docs.append(_b)
            if _pend_brand_docs and any(
                _new_brand == _b or _new_brand in _b for _b in _pend_brand_docs
            ):
                _brand_switched = False
        if _brand_switched or (_pend_names and not any(
            _new_line and _new_line in str(_n or "").lower()
            or str(_n or "").lower() in _new_line
            for _n in _pend_names
        )):
            state.pending_clarification = None
            state.pending_clarification_id = None
            state.pending_reason = None
            state.candidate_variants = []
            state.last_listed_products = []
            state.confirmed_storage = None
            state.confirmed_color = None
            state.confirmed_ram = None
            state.confirmed_variant_sku = None
            state.active_product_id = None
            state.active_product_name = None
            state.active_brand = None
            state.active_model_family = None
            try:
                from services.conversation_state import upsert_state
                await upsert_state(state)
            except Exception:
                logger.exception(
                    "assistant.pending_product_switch_guard: state reset failed "
                    "for conversation %s", conversation_id,
                )
    if (
        _topic_resolution.product
        and state.active_product_id
        and _is_topic_switch(
            new_brand=_topic_resolution.brand,
            new_product=_topic_resolution.product,
            saved_brand=state.active_brand,
            saved_product=state.active_product_name,
        )
    ):
        state.active_product_id = None
        state.active_product_name = None
        state.active_brand = None
        state.active_model_family = None
        state.confirmed_storage = None
        state.confirmed_color = None
        state.confirmed_ram = None
        state.pending_clarification = None
        state.pending_clarification_id = None
        state.pending_reason = None
        state.candidate_variants = []
        state.confirmed_variant_sku = None
        state.exclude_brand = None
        state.exclude_storage = None
        state.exclude_color = None
        state.budget_min = None
        state.budget_max = None
        try:
            from services.conversation_state import upsert_state
            await upsert_state(state)
        except Exception:
            logger.exception(
                "assistant.topic_switch_reset: state save failed "
                "for conversation %s", conversation_id,
            )
    del _topic_resolution

    followup_resolution = await resolve_followup(
        state=state, raw_query=payload.query,
    )
    effective_query = payload.query
    if followup_resolution.get("qty_override") is not None:
        try:
            _qov = int(followup_resolution["qty_override"])
        except (TypeError, ValueError):
            _qov = 1
        if _qov >= 1:
            try:
                payload.qty = _qov
            except Exception:
                pass
            effective_query = f"{effective_query} {_qov} chiếc"
        else:
            effective_query = f"{effective_query} {int(_qov)} chiếc"
    if followup_resolution.get("resolved"):
        # The confirmed storage / colour / RAM are carried as structured
        # overrides, never appended to the query text: a state string
        # spliced into the query would be re-extracted as a fresh
        # attribute and could switch the variant.
        active_name = (
            followup_resolution.get("active_product_name")
            or state.active_product_name
        )
        if active_name:
            for tok in active_name.split():
                t = tok.strip(" ,.;:")
                if (
                    t
                    and len(t) >= 3
                    and t.lower() not in effective_query.lower()
                    and not _ATTRIBUTE_TOKEN_RE.fullmatch(t)
                ):
                    effective_query = f"{effective_query} {t}"

    product_keywords_override = list(payload.product_keywords or [])
    if followup_resolution.get("resolved") and followup_resolution.get("active_product_id"):
        pid = followup_resolution["active_product_id"]
        if pid not in product_keywords_override:
            product_keywords_override.append(pid)

    pending_brand = getattr(state, "pending_brand", None)
    if (
        pending_brand
        and state.pending_clarification == "need"
        and not resolve_query(payload.query).brand
    ):
        effective_query = f"{effective_query} {pending_brand}"
        if pending_brand.lower() not in (
            kw.lower() for kw in product_keywords_override
        ):
            product_keywords_override.append(pending_brand)
    from services.context_assembly.product_resolver import resolve_query
    resolution = resolve_query(payload.query)
    if resolution and resolution.product:
        for tok in re.split(r"\s+", resolution.product):
            tok = tok.strip(" ,.;:")
            if tok and tok.lower() not in (
                kw.lower() for kw in product_keywords_override
            ):
                product_keywords_override.append(tok)
    if resolution and resolution.brand:
        b = resolution.brand
        if b.lower() not in (kw.lower() for kw in product_keywords_override):
            product_keywords_override.append(b)

    if state.active_brand and not resolution.brand and not resolution.product:
        resolution.brand = state.active_brand
        if state.active_brand.lower() not in (
            kw.lower() for kw in product_keywords_override
        ):
            product_keywords_override.append(state.active_brand)
    for _attr in ("exclude_brand", "exclude_storage", "exclude_color"):
        _kept = str(getattr(state, _attr, None) or "").strip()
        if _kept and _kept.lower() not in effective_query.lower():
            effective_query = f"{effective_query} không {_kept}"

    active_product_doc: Optional[Dict[str, Any]] = None
    if state.active_product_id:
        try:
            active_product_doc = await product_repo.get_by_id(
                state.active_product_id
            )
        except Exception:
            active_product_doc = None
    is_followup_budget = _decide_is_followup_budget(
        raw_query=payload.query,
        state=state,
        followup_resolution=followup_resolution,
        active_product=active_product_doc,
    )

    try:
        build = await build_context(
            ContextBuildOptions(
                query=effective_query,
                qty=payload.qty,
                product_keywords=(
                    product_keywords_override
                    if product_keywords_override
                    else payload.product_keywords
                ),
                is_followup_budget=is_followup_budget,
                budget_min_override=state.budget_min,
                budget_max_override=state.budget_max,
            )
        )
    except SnapshotNotBuilt as exc:
        yield {
            "type": "error",
            "code": "SNAPSHOT_NOT_BUILT",
            "message": str(exc),
        }
        return
    except ContextBudgetExceeded as exc:
        yield {
            "type": "error",
            "code": "CONTEXT_BUDGET_EXCEEDED",
            "message": f"context budget exceeded: {exc}",
        }
        return

    yield {
        "type": "status",
        "stage": "context",
        "mode": build.mode,
        "snapshot_version": int(build.snapshot_version or 0) or 1,
    }

    entities = extract_entities(effective_query)

    # A clarification turn ("Tôi muốn iPhone 18 Pro, bản 256GB màu Xám")
    # carries no intent keyword of its own, so the question that
    # triggered the clarification would be forgotten. The pending
    # intent recorded on the state keeps it alive — unless this turn
    # states a different intent explicitly (warranty / stock), which
    # replaces the old one.
    _pending_intent = str(getattr(state, "pending_intent", None) or "")
    _explicit_intent = next(
        (
            i for i in (
                IntentKind.WARRANTY,
                IntentKind.STOCK,
                IntentKind.COMPATIBILITY,
                IntentKind.POLICY,
                IntentKind.CAPACITY,
                IntentKind.COLOR,
            )
            if i in entities.intents
        ),
        None,
    )
    if _pending_intent == "pricing" and _explicit_intent is None:
        if IntentKind.PRICING not in entities.intents:
            entities.intents = [IntentKind.PRICING, *list(entities.intents)]
    elif _explicit_intent is not None:
        state.pending_intent = None

    import unicodedata as _ud
    _cq = _norm_lower(payload.query)
    _cs = "".join(
        c for c in _ud.normalize("NFD", _cq) if _ud.category(c) != "Mn"
    ).replace("đ", "d")
    _qty_now = int(getattr(entities, "qty", 1) or 0)

    async def _short_answer(
        text: str, *, outcome: str = "OK", warnings: list | None = None,
        needs_clar: dict | None = None, kind: str = "qa",
    ):
        latency = int((time.perf_counter() - t_start) * 1000)
        resp = AssistantAskResponse(
            answer=text, citations=[],
            context_build_id=str(build.id or "deterministic"),
            outcome=outcome, mode="FALLBACK",
            snapshot_version=int(build.snapshot_version or 0) or 1,
            latency_ms=latency, model_used=None,
            warnings=warnings or ["deterministic_answer"],
            needs_clarification=needs_clar,
            conversation_id=conversation_id,
            stream_mode="gated_full",
            stream_branch="B",
        )
        mid = await _persist_message(
            user=user, payload=payload, response=resp,
            conversation_id=conversation_id,
        )
        if mid:
            resp.message_id = mid
        return resp

    _grounded_supplement: list[str] = []
    _grounded_state_updates: list[dict[str, Any]] = []

    # A question that points back to "the product that was just quoted"
    # only has an answer when the conversation really holds that
    # product. Without a reference the assistant asks which product is
    # meant instead of picking an unrelated one from the catalogue.
    _BACK_REF_RE = re.compile(
        r"(vua\s+bao\s+gia|san\s*pham\s+vua|sp\s+vua|just\s+quoted|"
        r"vua\s+hoi\s+gia|mau\s+vua\s+bao\s+gia)"
    )
    if (
        _BACK_REF_RE.search(_cs)
        and not resolution.product
        and not list(getattr(entities, "product_keywords", None) or [])
        and not getattr(state, "active_product_id", None)
    ):
        _br_resp = await _short_answer(
            "Anh/chị muốn hỏi về sản phẩm nào ạ? "
            "Em chưa có mã sản phẩm nào trong cuộc hội thoại này, "
            "anh/chị nói tên hoặc dòng máy giúp em nhé.",
            outcome="NEEDS_CLARIFICATION",
            warnings=["referenced_product_missing"],
            needs_clar={
                "field": "product",
                "reason": (
                    "Câu hỏi tham chiếu tới sản phẩm vừa báo giá nhưng "
                    "hội thoại chưa có sản phẩm nào được chốt."
                ),
            },
            kind="referenced_product",
        )
        try:
            await update_state_from_turn(
                state=state, raw_query=payload.query,
                active_product=None,
                confirmed_storage=None,
                confirmed_color=None,
                pending_clarification="product",
                last_turn_kind="reference_missing",
                snapshot_version=int(build.snapshot_version or 0),
            )
        except Exception:
            logger.exception(
                "assistant.back_reference_guard: state save failed "
                "for conversation %s", conversation_id,
            )
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": _br_resp}
        return

    _sel_status, _sel_info = await _resolve_pending_selection(
        state=state, entities=entities, raw_query=payload.query,
        selected_variant_sku=getattr(payload, "selected_variant_sku", None),
        selected_storage=getattr(payload, "selected_storage", None),
        selected_color=getattr(payload, "selected_color", None),
        selected_product_id=getattr(payload, "selected_product_id", None),
        product_repo=product_repo,
        clarification_id=getattr(payload, "clarification_id", None),
        option_id=getattr(payload, "option_id", None),
        is_skip=bool(getattr(payload, "is_skip", False)),
        custom_input=getattr(payload, "custom_input", None),
    )
    if _sel_status == "stale":
        _pool = list((_sel_info or {}).get("pool") or [])
        _stale_cands = [
            {
                "option_id": str(v.get("option_id") or v.get("variant_sku") or ""),
                "variant_sku": str(v.get("variant_sku") or ""),
                "storage": str(v.get("storage") or ""),
                "color": str(v.get("color") or ""),
                "price": v.get("price"),
                "stock_qty": v.get("stock_qty"),
            }
            for v in _pool if isinstance(v, dict)
        ]
        resp = await _short_answer(
            "Lựa chọn trước đó đã hết hiệu lực do bạn đổi sang yêu cầu mới. "
            "Anh/chị chọn lại trong danh sách hiện tại giúp em nhé.",
            outcome="NEEDS_CLARIFICATION",
            warnings=["variant_selection_stale"],
            needs_clar={
                "field": state.pending_clarification or "variant",
                "reason": "Lựa chọn cũ đã hết hiệu lực.",
                "clarification_id": state.pending_clarification_id or "",
                "product_id": str(getattr(state, "active_product_id", None) or ""),
                "product_name": str(getattr(state, "active_product_name", None) or ""),
                "candidates": _stale_cands,
            },
            kind="variant_selection",
        )
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": resp}
        return
    if _sel_status == "skipped":
        _skip_note = (
            "Sale đã bấm Bỏ qua bước chọn biến thể: không tự chọn mặc định. "
            "Nếu thiếu trường bắt buộc để báo giá chính xác thì giải thích ngắn "
            "và đưa hướng trả lời phù hợp (giá theo từng lựa chọn hoặc yêu cầu bổ sung)."
        )
        _grounded_supplement.append(_skip_note)
        try:
            await update_state_from_turn(
                state=state, raw_query=payload.query,
                active_product=None,
                confirmed_storage=state.confirmed_storage,
                confirmed_color=state.confirmed_color,
                pending_clarification=None,
                pending_clarification_id=None,
                pending_reason=None,
                last_turn_kind="variant_selection_skipped",
                snapshot_version=int(build.snapshot_version or 0),
            )
        except Exception:
            logger.exception(
                "assistant.state_save_failed for conversation %s",
                conversation_id,
            )
    if _sel_status == "product_resolved":
        _prod_doc = dict((_sel_info or {}).get("product") or {})
        _prod_id = str(
            (_sel_info or {}).get("product_id")
            or _prod_doc.get("_id") or _prod_doc.get("id") or ""
        )
        if _prod_doc and _prod_id:
            from services.assistant_turn.variant_resolution import (
                resolve_variant as _rv_prod,
            )
            _prod_for_rv = {
                "id": _prod_id,
                "_id": _prod_id,
                "name": _prod_doc.get("name") or "",
                "brand": _prod_doc.get("brand"),
                "model_family": _prod_doc.get("model_family"),
                "variants": _prod_doc.get("variants") or [],
            }
            _rv = _rv_prod(
                product=_prod_for_rv,
                storage_tokens=list(entities.storage or []),
                color_tokens=list(entities.colors or []),
                ram_tokens=list(getattr(entities, "ram", None) or []),
                confirmed_storage=None,
                confirmed_color=None,
                confirmed_ram=None,
                needs_variant_facts=True,
            )
            state.confirmed_storage = None
            state.confirmed_color = None
            state.confirmed_variant_sku = None
            try:
                from services.conversation_state import upsert_state as _upsert_prod
                await _upsert_prod(state)
            except Exception:
                logger.exception(
                    "assistant.state_save_failed for conversation %s",
                    conversation_id,
                )
            if _rv.resolved and isinstance(_rv.variant, dict):
                _rv_var = dict(_rv.variant)
                _rv_sku = str(_rv_var.get("variant_sku") or "")
                _rv_label = (
                    f"{_prod_for_rv.get('name') or ''}"
                    f"{(' ' + str(_rv_var.get('storage'))) if _rv_var.get('storage') else ''}"
                    f"{(' · ' + str(_rv_var.get('color'))) if _rv_var.get('color') else ''} "
                    f"(mã {_rv_sku})"
                )
                _rv_answer = ""
                if IntentKind.PRICING in entities.intents:
                    try:
                        from services.context_assembly.deterministic import (
                            variant_price as _det_variant_price,
                        )
                        _det_rv = await _det_variant_price(
                            _prod_for_rv, _rv_var, qty=1, qty_confirmed=False,
                        )
                    except Exception:
                        _det_rv = None
                    if _det_rv is not None and (_det_rv.answer or "").strip():
                        _rv_answer = _det_rv.answer
                if not _rv_answer:
                    from services.assistant_turn.dialogue import (
                        qty_request_text as _dlg_qty_request,
                    )
                    _rv_answer = (
                        f"Em đã chốt {_rv_label}. "
                        + _dlg_qty_request(variant_label="bản này")
                    )
                resp = await _short_answer(
                    _rv_answer,
                    warnings=["product_selection_resolved"],
                    kind="variant_selection",
                )
                try:
                    await update_state_from_turn(
                        state=state, raw_query=payload.query,
                        active_product={
                            "id": _prod_id,
                            "_id": _prod_id,
                            "name": _prod_for_rv.get("name"),
                            "brand": _prod_for_rv.get("brand"),
                            "model_family": _prod_for_rv.get("model_family"),
                            "variant_sku": _rv_sku,
                            "variants": _prod_for_rv.get("variants") or [],
                        },
                        confirmed_storage=str(_rv_var.get("storage") or "") or None,
                        confirmed_color=str(_rv_var.get("color") or "") or None,
                        confirmed_variant_sku=_rv_sku or None,
                        pending_clarification="qty",
                        pending_clarification_id=None,
                        last_turn_kind="variant_selection",
                        snapshot_version=int(build.snapshot_version or 0),
                    )
                except Exception:
                    logger.exception(
                        "assistant.state_save_failed for conversation %s",
                        conversation_id,
                    )
                yield {"type": "citations", "items": []}
                yield {"type": "final", "response": resp}
                return
            if _rv.needs_clarification:
                _pr_clar_id = uuid.uuid4().hex
                from services.assistant_turn.dialogue import (
                    variant_question as _dlg_variant_question,
                )
                resp = await _short_answer(
                    _dlg_variant_question(
                        field_name=_rv.field_name,
                        product_name=str(_prod_for_rv.get("name") or ""),
                        candidates=list(_rv.candidates or []),
                    ),
                    outcome="NEEDS_CLARIFICATION",
                    warnings=["variant_selection_after_product"],
                    needs_clar=_rv.to_payload(_pr_clar_id),
                    kind="variant_selection",
                )
                try:
                    await update_state_from_turn(
                        state=state, raw_query=payload.query,
                        active_product=_prod_for_rv,
                        confirmed_storage=(
                            entities.storage[0] if entities.storage
                            else state.confirmed_storage
                        ),
                        confirmed_color=(
                            entities.colors[0] if entities.colors
                            else state.confirmed_color
                        ),
                        pending_clarification=_rv.field_name,
                        pending_clarification_id=_pr_clar_id,
                        pending_reason=_rv.reason,
                        last_turn_kind="pricing",
                        snapshot_version=int(build.snapshot_version or 0),
                    )
                except Exception:
                    logger.exception(
                        "assistant.state_save_failed for conversation %s",
                        conversation_id,
                    )
                yield {"type": "citations", "items": []}
                yield {"type": "final", "response": resp}
                return
            resp = await _short_answer(
                f"Em đã chọn {_prod_for_rv.get('name') or ''}. "
                "Anh/chị cho em biết dung lượng và màu cần hỏi "
                "để em tra đúng biến thể nhé.",
                outcome="NEEDS_CLARIFICATION",
                warnings=["product_selection_no_variants"],
                needs_clar={
                    "field": "variant",
                    "reason": f"Đã chọn {_prod_for_rv.get('name') or ''}, cần thêm dung lượng/màu.",
                    "clarification_id": "",
                    "product_id": _prod_id,
                    "product_name": str(_prod_for_rv.get("name") or ""),
                    "candidates": [],
                },
                kind="variant_selection",
            )
            try:
                await update_state_from_turn(
                    state=state, raw_query=payload.query,
                    active_product=_prod_for_rv,
                    confirmed_storage=state.confirmed_storage,
                    confirmed_color=state.confirmed_color,
                    pending_clarification=None,
                    pending_clarification_id=None,
                    pending_reason=None,
                    last_turn_kind="variant_selection",
                    snapshot_version=int(build.snapshot_version or 0),
                )
            except Exception:
                logger.exception(
                    "assistant.state_save_failed for conversation %s",
                    conversation_id,
                )
            yield {"type": "citations", "items": []}
            yield {"type": "final", "response": resp}
            return
    if _sel_status == "ambiguous":
        _pool = list((_sel_info or {}).get("pool") or [])
        _missing: list[str] = []
        try:
            from services.assistant_turn.variant_resolution import variants_of as _cands_of_amb
            _any_doc = None
            _active_pid_amb = str(getattr(state, "active_product_id", None) or "")
            if _active_pid_amb:
                try:
                    _any_doc = await product_repo.get_by_id(_active_pid_amb)
                except Exception:
                    _any_doc = None
            _ = _cands_of_amb(_any_doc) if _any_doc is not None else []
        except Exception:
            pass
        _storages_left = sorted({str(v.get("storage") or "") for v in _pool if v.get("storage")})
        _colors_left = sorted({str(v.get("color") or "") for v in _pool if v.get("color")})
        if len(_storages_left) > 1:
            _missing.append(f"dung lượng ({', '.join(_storages_left)})")
        if len(_colors_left) > 1:
            _missing.append(f"màu ({', '.join(_colors_left)})")
        _ask_attr = " và ".join(_missing) or "thông tin còn thiếu"
        _amb_clar_id = uuid.uuid4().hex
        try:
            _amb_active = None
            _amb_pid = str(getattr(state, "active_product_id", None) or "")
            if _amb_pid:
                try:
                    _amb_active = await product_repo.get_by_id(_amb_pid)
                except Exception:
                    _amb_active = None
            await update_state_from_turn(
                state=state, raw_query=payload.query,
                active_product=(
                    {
                        "id": str(_amb_active.get("_id") or _amb_pid),
                        "_id": str(_amb_active.get("_id") or _amb_pid),
                        "name": _amb_active.get("name"),
                        "brand": _amb_active.get("brand"),
                        "model_family": _amb_active.get("model_family"),
                        "variants": _pool,
                    } if isinstance(_amb_active, dict) else None
                ),
                confirmed_storage=state.confirmed_storage,
                confirmed_color=state.confirmed_color,
                pending_clarification="variant",
                pending_clarification_id=_amb_clar_id,
                pending_reason=f"Còn {len(_pool)} ứng viên, thiếu {_ask_attr}.",
                last_turn_kind="variant_selection",
                snapshot_version=int(build.snapshot_version or 0),
            )
            try:
                state.candidate_variants = list(_pool)
                from services.conversation_state import upsert_state as _upsert_amb
                await _upsert_amb(state)
            except Exception:
                logger.exception(
                    "assistant.state_save_failed for conversation %s",
                    conversation_id,
                )
        except Exception:
            logger.exception(
                "assistant.state_save_failed for conversation %s",
                conversation_id,
            )
        from services.assistant_turn.dialogue import (
            variant_question as _dlg_variant_question,
        )
        resp = await _short_answer(
            _dlg_variant_question(
                field_name="variant",
                product_name=str(
                    (getattr(state, "active_product_name", None) or "")
                ),
                candidates=list(_pool),
            ),
            outcome="NEEDS_CLARIFICATION",
            warnings=["variant_selection_ambiguous"],
            needs_clar={
                "field": "variant",
                "reason": f"Còn {len(_pool)} ứng viên, thiếu {_ask_attr}.",
                "clarification_id": _amb_clar_id,
                "candidates": [
                    {
                        "option_id": str(v.get("variant_sku") or ""),
                        "variant_sku": str(v.get("variant_sku") or ""),
                        "storage": str(v.get("storage") or ""),
                        "color": str(v.get("color") or ""),
                        "price": v.get("price"),
                        "stock_qty": v.get("stock_qty"),
                    }
                    for v in _pool
                ],
            },
            kind="variant_selection",
        )
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": resp}
        return
    if _sel_status == "resolved" and (_sel_info or {}).get("variant") is not None:
        _res_var = dict((_sel_info or {}).get("variant") or {})
        _res_sku = str(_res_var.get("variant_sku") or "")
        # A qty followup on the confirmed variant falls through to quote.
        try:
            _follow_q = (
                int(followup_resolution.get("qty_override"))
                if followup_resolution.get("qty_override") is not None
                else None
            )
        except (TypeError, ValueError):
            _follow_q = None
        _turn_qty = int(getattr(entities, "qty", 1) or 1)
        _qty_stated = bool(
            getattr(entities, "qty_explicit", False)
            or _follow_q is not None
            or _turn_qty > 1
        )
        if (
            _res_sku
            and (
                (
                    _res_sku == str(getattr(state, "confirmed_variant_sku", None) or "")
                    and (
                        _turn_qty > 1
                        or _follow_q is not None
                    )
                )
                # A variant switch that also names a quantity updates
                # both in the same turn; the quote path keeps the qty.
                or _qty_stated
            )
        ):
            _sel_status = "none"
            _sel_info = None
    if _sel_status == "resolved" and (_sel_info or {}).get("variant") is not None:
        from services.assistant_turn.variant_resolution import (
            variants_of as _cands_of,
        )
        _sel_variant = dict((_sel_info or {}).get("variant") or {})
        _sel_sku = str(_sel_variant.get("variant_sku") or "")
        _active_pid = str(getattr(state, "active_product_id", None) or "")
        _chip_pid = str(getattr(payload, "selected_product_id", None) or "")
        _active_doc = None
        if _active_pid:
            try:
                _active_doc = await product_repo.get_by_id(_active_pid)
            except Exception:
                _active_doc = None
        _chip_doc = None
        if _chip_pid and _chip_pid != _active_pid:
            try:
                _chip_doc = await product_repo.get_by_id(_chip_pid)
            except Exception:
                _chip_doc = None
        _owner_doc = _active_doc
        if _chip_doc is not None and _sel_sku and any(
            str(v.get("variant_sku") or "") == _sel_sku
            for v in _cands_of(_chip_doc)
        ):
            _owner_doc = _chip_doc
            _active_pid = _chip_pid
        if _owner_doc is not None and _sel_sku and any(
            str(v.get("variant_sku") or "") == _sel_sku
            for v in _cands_of(_owner_doc)
        ):
            _sel_label = (
                f"{_sel_variant.get('storage') or ''}"
                f"{(' · ' + str(_sel_variant.get('color'))) if _sel_variant.get('color') else ''} "
                f"(mã {_sel_sku})"
            )
            # A price question is answered with the price; the quantity
            # stays open so a later "3 chiếc" updates the same variant.
            _sel_answer = ""
            if IntentKind.PRICING in entities.intents:
                try:
                    from services.context_assembly.deterministic import (
                        variant_price as _det_variant_price,
                    )
                    _det_sel = await _det_variant_price(
                        _owner_doc, _sel_variant, qty=1, qty_confirmed=False,
                    )
                except Exception:
                    _det_sel = None
                if _det_sel is not None and (_det_sel.answer or "").strip():
                    _sel_answer = _det_sel.answer
            if not _sel_answer:
                from services.assistant_turn.dialogue import (
                    qty_request_text as _dlg_qty_request,
                )
                _sel_answer = (
                    f"Em đã chốt {_sel_label}. "
                    + _dlg_qty_request(variant_label="bản này")
                )
            resp = await _short_answer(
                _sel_answer,
                warnings=["variant_selection_resolved"],
                kind="variant_selection",
            )
            try:
                await update_state_from_turn(
                    state=state, raw_query=payload.query,
                    active_product={
                    "id": str(_owner_doc.get("_id") or _active_pid),
                    "_id": str(_owner_doc.get("_id") or _active_pid),
                    "name": _owner_doc.get("name"),
                    "brand": _owner_doc.get("brand"),
                    "model_family": _owner_doc.get("model_family"),
                        "variant_sku": _sel_sku,
                        "variants": _owner_doc.get("variants") or [],
                    },
                    confirmed_storage=str(_sel_variant.get("storage") or "") or None,
                    confirmed_color=str(_sel_variant.get("color") or "") or None,
                    confirmed_variant_sku=_sel_sku or None,
                    pending_clarification="qty",
                    pending_clarification_id=None,
                    last_turn_kind="variant_selection",
                    snapshot_version=int(build.snapshot_version or 0),
                )
            except Exception:
                logger.exception(
                    "assistant.state_save_failed for conversation %s",
                    conversation_id,
                )
            yield {"type": "citations", "items": []}
            yield {"type": "final", "response": resp}
            return
    if _sel_status == "no_match" and (
        entities.storage or entities.colors
        or (entities.budget_min is not None or entities.budget_max is not None)
        or list(getattr(entities, "sku_mentions", None) or [])
        or _parse_vnd_amounts(payload.query)
        or getattr(payload, "selected_variant_sku", None)
        or getattr(payload, "selected_storage", None)
        or getattr(payload, "selected_color", None)
        or getattr(payload, "selected_product_id", None)
    ):
        from services.assistant_turn.dialogue import (
            no_match_question as _dlg_no_match,
        )
        _pool_rows = [
            v for v in (list((_sel_info or {}).get("pool") or []))
            if isinstance(v, dict)
        ]
        _available = [
            f"{str(v.get('storage') or '—')} · {str(v.get('color') or '—')}"
            for v in _pool_rows
        ]
        resp = await _short_answer(
            _dlg_no_match(
                product_name=str(getattr(state, "active_product_name", None) or ""),
                given=str(payload.query or ""),
                available=_available,
            ),
            outcome="NEEDS_CLARIFICATION",
            warnings=["variant_selection_no_match"],
            needs_clar={
                "field": state.pending_clarification or "variant",
                "reason": "Thông tin chưa khớp lựa chọn đang chờ.",
                "clarification_id": state.pending_clarification_id or "",
                "product_id": str(getattr(state, "active_product_id", None) or ""),
                "product_name": str(getattr(state, "active_product_name", None) or ""),
                "candidates": [
                    {
                        "option_id": str(v.get("option_id") or v.get("variant_sku") or ""),
                        "variant_sku": str(v.get("variant_sku") or ""),
                        "storage": str(v.get("storage") or ""),
                        "color": str(v.get("color") or ""),
                        "price": v.get("price"),
                        "stock_qty": v.get("stock_qty"),
                    }
                    for v in (list((_sel_info or {}).get("pool") or []))
                    if isinstance(v, dict)
                ],
            },
            kind="variant_selection",
        )
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": resp}
        return

    if _SCOPE_COUNT_RE.search(payload.query or ""):
        _scope_done = False
        _scope_variant_total = 0
        _scope_fact = ""
        _scope_directive = ""
        _valid_vars: list = []
        _line_tok = _scope_line_token(payload.query, resolution.brand)
        _model_name = str(resolution.product or "").strip()
        _brand_name = str(resolution.brand or "").strip()
        _asks_model_variants = bool(
            _model_name and _brand_name and _model_name.lower() != _brand_name.lower()
        )
        if _asks_model_variants:
            try:
                _m_doc = await _lookup_product_by_name(
                    product_repo, None, _model_name
                )
            except Exception:
                _m_doc = None
            if isinstance(_m_doc, dict) and (_m_doc.get("variants") or []):
                _m_vars = [v for v in (_m_doc.get("variants") or []) if isinstance(v, dict)]
                _valid_vars = [v for v in _m_vars if str(v.get("variant_sku") or "").strip()]
                _m_stor = sorted({str(v.get("storage") or "") for v in _valid_vars if v.get("storage")})
                _m_rows = [
                    f"{str(v.get('storage') or '—')} · {str(v.get('color') or '—')}"
                    for v in _valid_vars
                ]
                _scope_variant_total = len(_valid_vars)
                try:
                    from services.product_display import base_product_name as _scope_base
                    _scope_group = _scope_base(str(_m_doc.get("name") or "")) or str(_m_doc.get("name") or "")
                except Exception:
                    _scope_group = str(_m_doc.get("name") or "")
                _scope_fact = (
                    f"{_scope_group} trong dữ liệu hiện tại có "
                    f"{len(_valid_vars)} biến thể"
                    + (f" thuộc {len(_m_stor)} mức dung lượng" if _m_stor else "")
                    + (f": {'; '.join(_m_rows)}" if _m_rows else "")
                    + "."
                )
                _scope_directive = "Chỉ dùng đúng các biến thể này, không tự đặt số lượng."
                _grounded_supplement.append(_scope_fact)
                _grounded_state_updates.append({
                    "last_turn_kind": "model_scope",
                    "active_brand": resolution.brand,
                    "active_product": {
                        "id": str(_m_doc.get("_id") or _m_doc.get("id") or ""),
                        "_id": str(_m_doc.get("_id") or _m_doc.get("id") or ""),
                        "name": _m_doc.get("name"),
                        "brand": _m_doc.get("brand"),
                        "model_family": _m_doc.get("model_family"),
                        "variants": _valid_vars,
                    },
                })
                _scope_done = True
            else:
                _amb_resp = await _short_answer(
                    f"Anh/chị cho em biết đúng mẫu {_model_name} cần xem "
                    "(kèm dung lượng hoặc màu nếu có) để em liệt kê đúng biến thể nhé.",
                    outcome="NEEDS_CLARIFICATION",
                    warnings=["model_scope_unresolved"],
                    needs_clar={
                        "field": "product",
                        "reason": f"Chưa xác định được mẫu {_model_name}.",
                    },
                    kind="model_scope",
                )
                yield {"type": "citations", "items": []}
                yield {"type": "final", "response": _amb_resp}
                return
        if not _scope_done and resolution.is_brand_question and resolution.brand:
            _scope_text = await _brand_scope_facts(brand=resolution.brand, line=_line_tok)
            if _scope_text:
                _grounded_supplement.append(_scope_text)
                _grounded_state_updates.append({
                    "last_turn_kind": "brand_scope",
                    "active_brand": resolution.brand,
                })
                _scope_done = True
        if not _scope_done and resolution.brand and not resolution.product:
            _scope_text = await _brand_scope_facts(brand=resolution.brand, line=_line_tok)
            if _scope_text:
                _grounded_supplement.append(_scope_text)
                _grounded_state_updates.append({
                    "last_turn_kind": "brand_listing",
                    "active_brand": resolution.brand,
                })
                _scope_done = True
        if not _scope_done and resolution.is_listing and resolution.brand:
            try:
                from services.context_assembly.deterministic import (
                    list_models_of_brand as _det_list_scope,
                )
                _det_scope = await _det_list_scope(
                    brand=resolution.brand, category_hint="phone",
                )
                if _det_scope.answer:
                    _grounded_supplement.append(_det_scope.answer)
                _grounded_state_updates.append({
                    "last_turn_kind": "brand_listing",
                    "active_brand": resolution.brand,
                    "last_listed_products": [
                        {"id": str(p.get("_id") or ""), "name": p.get("name") or ""}
                        for p in (_det_scope.matched_products or [])
                    ],
                })
                _scope_done = True
            except Exception:
                pass
        if _scope_done:
            _scope_active = None
            _scope_kind = "brand_listing"
            for _u in _grounded_state_updates:
                if isinstance(_u, dict):
                    if _u.get("active_product") is not None:
                        _scope_active = _u.get("active_product")
                    if _u.get("last_turn_kind"):
                        _scope_kind = str(_u.get("last_turn_kind"))
            try:
                await update_state_from_turn(
                    state=state, raw_query=payload.query,
                    active_product=_scope_active,
                    confirmed_storage=state.confirmed_storage,
                    confirmed_color=state.confirmed_color,
                    pending_clarification=state.pending_clarification,
                    last_turn_kind=_scope_kind,
                    snapshot_version=int(build.snapshot_version or 0),
                    active_brand=resolution.brand,
                )
            except Exception:
                logger.exception(
                    "assistant.state_save_failed for conversation %s",
                    conversation_id,
                )
            from services.context_assembly.layout import split_system_and_prompt
            _sys, _usr = split_system_and_prompt(build.C)
            if _grounded_supplement:
                _usr = (
                    f"{_usr}\n\n" + "\n".join(
                        f"[SỰ KIỆN BỔ SUNG — nguồn: session catalogue]\n{t.strip()}"
                        for t in _grounded_supplement if t and t.strip()
                    )
                ).strip()
            if _asks_model_variants and _scope_variant_total and _scope_directive:
                _usr = f"{_usr}\n\n[CHỈ DẪN NỘI BỘ — không hiển thị]\n{_scope_directive}".strip()
            _msgs: list = []
            _scope_style = ""
            if _asks_model_variants and _scope_variant_total:
                _scope_style = (
                    "\n\n[TRẢ LỜI TRỰC TIẾP]\n"
                    "- Trả lời thẳng câu hỏi cho khách; không đóng vai người hướng dẫn viết bài.\n"
                    "- Không mở bằng 'Tôi có thể giúp bạn viết', không dùng khung 'Dưới đây là ví dụ', "
                    "không bình luận về giọng văn hay đại từ."
                )
            if _sys and _sys.strip():
                _msgs.append({"role": "system", "content": f"{_sys.strip()}\n\n{_tone_instruction(payload.tone)}{_scope_style}"})
            if _usr and _usr.strip():
                _msgs.append({"role": "user", "content": _usr.strip()})
            _llm = await llm_gateway.ask(LLMRequest(
                messages=_msgs, model=None, num_predict=600, stream=False,
                stop=["<|start_header_id|>", "<|eot_id|>", "<|end_of_text|>", "assistant:"],
            ))
            _lat = int((time.perf_counter() - t_start) * 1000)
            _raw = _build_citations(build.segments)
            _ded = _dedupe_citations_by_source(_raw)
            _enr = await _enrich_citations(_ded, context_build_id=build.id)
            _cits: list[dict[str, Any]] = [c.model_dump(exclude_none=True) for c in _enr]
            _recs = await _async_recommended_products(payload.query)
            yield {"type": "citations", "items": _cits}
            if _llm.ok and (_llm.answer or "").strip():
                if _asks_model_variants and _scope_fact and _valid_vars:
                    from services.answer_validator import (
                        variant_listing_ok as _var_list_ok,
                    )
                    try:
                        _list_ok, _list_reason = _var_list_ok(
                            str(_llm.answer or ""),
                            raw_query=str(payload.query or ""),
                            variants=list(_valid_vars or []),
                        )
                    except Exception:
                        _list_ok, _list_reason = True, ""
                    if not _list_ok:
                        _fb_list = await _short_answer(
                            _scope_fact,
                            outcome="FALLBACK",
                            warnings=["model_scope_listing_incomplete", f"variant_listing:{_list_reason}"],
                            kind="model_scope",
                        )
                        yield {"type": "citations", "items": _cits}
                        yield {"type": "final", "response": _fb_list}
                        return
                if _scope_variant_total and _scope_fact:
                    _ans_txt = str(_llm.answer or "")
                    _bad_count = False
                    for _m in re.finditer(
                        r"(\d+)\s*(biến\s*thể|bien\s*the|phiên\s*bản|phien\s*ban)",
                        _ans_txt,
                        re.IGNORECASE,
                    ):
                        try:
                            if int(_m.group(1)) != int(_scope_variant_total):
                                _bad_count = True
                                break
                        except ValueError:
                            continue
                    if _bad_count:
                        _fb = await _short_answer(
                            _scope_fact,
                            outcome="FALLBACK",
                            warnings=["variant_count_mismatch"],
                            kind="model_scope",
                        )
                        yield {"type": "citations", "items": _cits}
                        yield {"type": "final", "response": _fb}
                        return
                _ftext = _extract_f_block(build.C)
                if _grounded_supplement:
                    _ftext = f"{_ftext}\n" + "\n".join(_grounded_supplement)
                # Whitelist catalogue scope names so listing answers pass validation.
                if _scope_done and not _asks_model_variants:
                    try:
                        from services.context_assembly.layout import SegmentMeta as _ScopeSeg
                        _sup_names: list[str] = []
                        for _ln in _grounded_supplement:
                            _tail = str(_ln).split(":", 1)
                            _tail_txt = _tail[1] if len(_tail) > 1 else str(_ln)
                            for _nm in re.split(r"[;,]", _tail_txt):
                                _nm = _nm.strip().rstrip(".")
                                if _nm:
                                    _sup_names.append(_nm)
                        _seen_titles = {
                            str(getattr(_s, "title", "") or "")
                            for _s in (getattr(build, "segments", None) or [])
                        }
                        for _nm in _sup_names:
                            if _nm and _nm not in _seen_titles:
                                (build.segments or []).append(_ScopeSeg(
                                    source_type="product",
                                    source_id=f"scope:{_nm}",
                                    version_no=None,
                                    original_order_index=0,
                                    token_count=0,
                                    title=_nm,
                                ))
                                _seen_titles.add(_nm)
                    except Exception:
                        pass
                _val = validate_answer(
                    answer=_llm.answer or "", build=build,
                    f_block_text=_ftext, citations=_cits,
                    llm_outcome="OK",
                    pricing_results=list(getattr(build, "F_pricing_results", []) or []),
                    query=payload.query,
                )
                _corr = _corrections_to_contract_fields(_val.findings)
                if _corr or _val.outcome == "FALLBACK":
                    await _audit_validation(
                        context_build_id=str(build.id or "unknown"),
                        user=user, findings=_val.findings,
                    )
                if _val.outcome == "FALLBACK" and _asks_model_variants and _scope_fact:
                    _fb_scoped = await _short_answer(
                        _scope_fact,
                        outcome="FALLBACK",
                        warnings=[*_val.warnings, "model_scope_fallback_scoped"],
                        kind="model_scope",
                    )
                    yield {"type": "citations", "items": _cits}
                    yield {"type": "final", "response": _fb_scoped}
                    return
                if _val.outcome == "FALLBACK" and _scope_done and _grounded_supplement:
                    _scope_lines = [
                        str(t).strip() for t in _grounded_supplement
                        if t and str(t).strip()
                    ]
                    if _scope_lines:
                        _fb_brand = await _short_answer(
                            "\n".join(_scope_lines),
                            outcome="FALLBACK",
                            warnings=[*_val.warnings, "brand_scope_fallback_scoped"],
                            kind="brand_scope",
                        )
                        yield {"type": "citations", "items": _cits}
                        yield {"type": "final", "response": _fb_brand}
                        return
                # Brand listing must name the scoped models; a one-liner
                # means the LLM ignored the facts, so answer the facts.
                if _scope_done and not _asks_model_variants and _grounded_supplement:
                    _scope_names: list[str] = []
                    for _ln in _grounded_supplement:
                        _parts = str(_ln).split(":", 1)
                        _tail_txt = _parts[1] if len(_parts) > 1 else str(_ln)
                        for _nm in re.split(r"[,;]", _tail_txt):
                            _nm = _nm.strip().rstrip(".")
                            if _nm:
                                _scope_names.append(_nm)
                    _ans_txt2 = str(_llm.answer or "")
                    _mentions = (
                        sum(1 for _nm in _scope_names if _nm and _nm in _ans_txt2)
                        if _scope_names else 1
                    )
                    if len(_ans_txt2.strip()) < 150 or _mentions == 0:
                        _fb_short = await _short_answer(
                            "\n".join(
                                str(t).strip() for t in _grounded_supplement
                                if t and str(t).strip()
                            ),
                            outcome="FALLBACK",
                            warnings=["brand_scope_answer_incomplete"],
                            kind="brand_scope",
                        )
                        yield {"type": "citations", "items": _cits}
                        yield {"type": "final", "response": _fb_short}
                        return
                _ok_resp = AssistantAskResponse(
                    answer=_val.corrected_answer or "",
                    citations=_cits,
                    context_build_id=str(build.id or "unknown"),
                    outcome={"PASSTHROUGH": "OK", "CORRECTED": "CORRECTED", "FALLBACK": "FALLBACK"}.get(_val.outcome, _val.outcome),
                    mode=_response_mode(build.mode),
                    snapshot_version=int(build.snapshot_version or 0) or 1,
                    latency_ms=_lat,
                    prompt_tokens=_llm.prompt_tokens,
                    completion_tokens=_llm.completion_tokens,
                    ttft_ms=_llm.ttft_ms,
                    model_used=_llm.model_used,
                    warnings=list(_val.warnings),
                    recommended_products=_recs,
                    corrected_fields=_corr,
                    conversation_id=conversation_id,
                )
                _mid = await _persist_message(
                    user=user, payload=payload, response=_ok_resp,
                    conversation_id=conversation_id,
                )
                if _mid:
                    _ok_resp.message_id = _mid
                yield {"type": "final", "response": _ok_resp}
                return
            if _asks_model_variants and _scope_fact:
                _fb_llm_fail = await _short_answer(
                    _scope_fact,
                    outcome="FALLBACK",
                    warnings=["model_scope_llm_unavailable"],
                    kind="model_scope",
                )
                yield {"type": "citations", "items": _cits}
                yield {"type": "final", "response": _fb_llm_fail}
                return

    _basket = await _resolve_basket_lines(raw_query=payload.query, product_repo=product_repo)
    if _basket is not None and _basket.get("lines"):
        from services.product_display import variant_display_name
        _blines = _basket.get("lines") or []
        _unclear = _basket.get("unclear") or []
        _grand = 0
        _fact_rows: list[str] = []
        _cite_items: list[AssistantCitation] = []
        for _i, _ln in enumerate(_blines, start=1):
            _p = _ln["product"]
            _v = _ln["variant"]
            _pr = _ln["priced"]
            _grand += int(round(float(_pr.total_price or 0)))
            _disp = variant_display_name(_p, _v) or str(_p.get("name") or "")
            _sku = str(_v.get("variant_sku") or "")
            _tier_min, _tier_max = _pr.tier_min_qty, _pr.tier_max_qty
            _tier = (
                "" if _tier_min is None
                else (f"từ {_tier_min} chiếc trở lên" if _tier_max is None else f"từ {_tier_min} đến {_tier_max} chiếc")
            )
            _fact_rows.append(
                f"Dòng {_i}: {_disp} (mã {_sku}) × {_ln['qty']} chiếc; "
                f"giá áp dụng {_vnd_text(_pr.list_price)}/chiếc; "
                + (f"chiết khấu {_pr.discount_percent:g}% {_tier}; " if _tier else "chưa đạt bậc chiết khấu nào; ")
                + f"đơn giá sau giảm {_vnd_text(_pr.unit_price_after_discount)}/chiếc; "
                f"thành tiền {_vnd_text(_pr.total_price)}; "
                + _dual_stock_note(_v.get("stock_qty"), int(_ln["qty"]))
            )
            _pid = str(_p.get("_id") or _p.get("id") or "")
            if _pid:
                _cite_items.append(AssistantCitation(source_type="product", source_id=_pid, version_no=1))
            if _pr.price_list_id:
                _cite_items.append(AssistantCitation(source_type="document", source_id=str(_pr.price_list_id), version_no=int(_pr.price_list_version_no or 1)))
            if _pr.discount_policy_id and float(_pr.discount_percent or 0) > 0:
                _cite_items.append(AssistantCitation(source_type="policy", source_id=str(_pr.discount_policy_id), version_no=int(_pr.discount_policy_version_no or 1)))
        _basket_facts = (
            "[SỰ KIỆN ĐÃ XÁC MINH — nguồn: Rule Engine]\n"
            + "\n".join(_fact_rows)
            + f"\nTổng giỏ: {_vnd_text(_grand)}."
            + "\nHiện chưa đủ căn cứ gộp số lượng các dòng để tính chung một bậc giá, "
            "nên mỗi dòng do engine tính độc lập theo số lượng của dòng đó."
        )
        if _unclear:
            _basket_facts += "\nDòng chưa rõ: " + "; ".join(
                f"{_u.get('qty')} chiếc «{_u.get('text')}»" for _u in _unclear
            ) + " — cần tên máy kèm dung lượng và màu để tra tiếp."
        if _unclear:
            from services.answer_validator import (
                _format_fblock_as_answer as _fmt_fblock_unclear,
            )
            _b_fb_unclear = await _short_answer(
                _fmt_fblock_unclear(_basket_facts),
                outcome="FALLBACK",
                warnings=["basket_incomplete_lines", "basket_needs_clarification"],
                kind="basket",
            )
            yield {"type": "citations", "items": [c.model_dump(exclude_none=True) for c in _cite_items]}
            yield {"type": "final", "response": _b_fb_unclear}
            return
        from services.context_assembly.layout import SYSTEM_PROMPT, split_system_and_prompt
        from services.context_assembly.orchestrator import _pricing_result_to_dict
        _b_base, _ = split_system_and_prompt(build.C or "")
        _b_sys = "\n\n".join([(_b_base or SYSTEM_PROMPT).strip(), _tone_instruction(payload.tone), _QUOTE_RULES])
        _b_user = (
            f"{_basket_facts}\n\n[NGUỒN ĐÃ DÙNG]\n{_quote_source_lines([c.model_dump(exclude_none=True) for c in _cite_items]) or '- (không có)'}\n\n"
            f"=== CÂU HỎI ===\n{payload.query.strip()}"
        )
        _b_llm = await llm_gateway.ask(LLMRequest(
            messages=[{"role": "system", "content": _b_sys}, {"role": "user", "content": _b_user}],
            model=None, num_predict=600, stream=False,
            stop=["<|start_header_id|>", "<|eot_id|>", "<|end_of_text|>", "assistant:"],
        ))
        _b_lat = int((time.perf_counter() - t_start) * 1000)
        _b_ded = _dedupe_citations_by_source([(c, 0.0) for c in _cite_items])
        try:
            _b_enr = await _enrich_citations(_b_ded, context_build_id=build.id)
            _b_cits = [c.model_dump(exclude_none=True) for c in _b_enr]
        except Exception:
            _b_cits = []
        if not (_b_llm.ok and (_b_llm.answer or "").strip() and not _is_template_leak(_b_llm.answer or "")):
            from services.answer_validator import (
                _format_fblock_as_answer as _fmt_fblock0,
            )
            _b_fb0 = await _short_answer(
                _fmt_fblock0(_basket_facts),
                outcome="FALLBACK",
                warnings=["llm_basket_synthesis", "basket_llm_unavailable"],
                kind="basket",
            )
            yield {"type": "citations", "items": _b_cits}
            yield {"type": "final", "response": _b_fb0}
            return
        if _b_llm.ok and (_b_llm.answer or "").strip() and not _is_template_leak(_b_llm.answer or ""):
            _b_val = validate_answer(
                answer=_b_llm.answer or "", build=build,
                f_block_text=_basket_facts, citations=_b_cits,
                llm_outcome="OK",
                pricing_results=[_pricing_result_to_dict(_ln["priced"]) for _ln in _blines],
                target_variant_skus=[str(_ln["variant"].get("variant_sku") or "") for _ln in _blines],
                query=payload.query,
            )
            from services.answer_validator import (
                _format_fblock_as_answer as _fmt_fblock,
                basket_coverage_ok as _basket_ok,
            )
            _b_cov_ok, _b_cov_reason = _basket_ok(
                _b_val.corrected_answer or "",
                qtys=[int(_ln["qty"]) for _ln in _blines],
                unit_prices=[int(round(float(_ln["priced"].unit_price_after_discount or 0))) for _ln in _blines],
                total_prices=[int(round(float(_ln["priced"].total_price or 0))) for _ln in _blines],
                grand_total=int(_grand),
                skus=[str(_ln["variant"].get("variant_sku") or "") for _ln in _blines],
                base_prices=[int(round(float(_ln["priced"].list_price or 0))) for _ln in _blines],
                discount_pcts=[float(_ln["priced"].discount_percent or 0.0) for _ln in _blines],
            )
            if not _b_cov_ok:
                _b_fb = await _short_answer(
                    _fmt_fblock(_basket_facts),
                    outcome="FALLBACK",
                    warnings=["llm_basket_synthesis", *_b_val.warnings, f"basket_coverage:{_b_cov_reason}"],
                    kind="basket",
                )
                yield {"type": "citations", "items": _b_cits}
                yield {"type": "final", "response": _b_fb}
                return
            if _b_val.outcome == "FALLBACK":
                _b_fb2 = await _short_answer(
                    _fmt_fblock(_basket_facts),
                    outcome="FALLBACK",
                    warnings=["llm_basket_synthesis", *_b_val.warnings, "basket_validator_fallback"],
                    kind="basket",
                )
                yield {"type": "citations", "items": _b_cits}
                yield {"type": "final", "response": _b_fb2}
                return
            if _b_val.outcome != "FALLBACK":
                _b_corr = _corrections_to_contract_fields(_b_val.findings)
                if _b_corr:
                    await _audit_validation(context_build_id=str(build.id or "unknown"), user=user, findings=_b_val.findings)
                _b_resp = AssistantAskResponse(
                    answer=_b_val.corrected_answer or "",
                    citations=_b_cits,
                    context_build_id=str(build.id or "unknown"),
                    outcome="CORRECTED" if _b_val.outcome == "CORRECTED" else "OK",
                    mode=_response_mode(build.mode),
                    snapshot_version=int(build.snapshot_version or 0) or 1,
                    latency_ms=_b_lat,
                    prompt_tokens=_b_llm.prompt_tokens,
                    completion_tokens=_b_llm.completion_tokens,
                    ttft_ms=_b_llm.ttft_ms,
                    model_used=_b_llm.model_used,
                    warnings=["llm_basket_synthesis", *_b_val.warnings],
                    recommended_products=await _async_recommended_products(payload.query),
                    corrected_fields=_b_corr or None,
                    conversation_id=conversation_id,
                )
                _b_mid = await _persist_message(user=user, payload=payload, response=_b_resp, conversation_id=conversation_id)
                if _b_mid:
                    _b_resp.message_id = _b_mid
                try:
                    await update_state_from_turn(
                        state=state, raw_query=payload.query,
                        active_product={
                            "id": str(_blines[0]["product"].get("_id") or _blines[0]["product"].get("id") or ""),
                            "_id": str(_blines[0]["product"].get("_id") or _blines[0]["product"].get("id") or ""),
                            "name": _blines[0]["product"].get("name"),
                            "brand": _blines[0]["product"].get("brand"),
                            "model_family": _blines[0]["product"].get("model_family"),
                        },
                        confirmed_storage=str(_blines[0]["variant"].get("storage") or "") or None,
                        confirmed_color=str(_blines[0]["variant"].get("color") or "") or None,
                        confirmed_variant_sku=str(_blines[0]["variant"].get("variant_sku") or "") or None,
                        pending_clarification="variant" if _unclear else None,
                        last_turn_kind="basket",
                        snapshot_version=int(build.snapshot_version or 0),
                    )
                except Exception:
                    logger.exception(
                        "assistant.state_save_failed for conversation %s",
                        conversation_id,
                    )
                yield {"type": "citations", "items": _b_cits}
                yield {"type": "final", "response": _b_resp}
                return

    _dual = await _resolve_dual_qty(raw_query=payload.query, entities=entities, product_repo=product_repo)
    if _dual is not None and _dual.get("options"):
        from services.product_display import variant_display_name as _vdisp
        _dp, _dv, _opts = _dual["product"], _dual["variant"], _dual["options"]
        _dname = _vdisp(_dp, _dv) or str(_dp.get("name") or "")
        _dsku = str(_dv.get("variant_sku") or "")
        _o0, _o1 = _opts[0], _opts[1]
        _diff = int(round(float(_o1["priced"].total_price or 0))) - int(round(float(_o0["priced"].total_price or 0)))
        _d_facts = (
            "[SỰ KIỆN ĐÃ XÁC MINH — nguồn: Rule Engine]\n"
            f"Sản phẩm: {_dname} (mã {_dsku}). Hai phương án thay thế, không cộng dồn.\n"
            f"Phương án A: {_o0['qty']} chiếc — {_dual_base_price_label(_o0['priced'])} {_vnd_text(_o0['priced'].list_price)}/chiếc; "
            f"chiết khấu {float(_o0['priced'].discount_percent or 0):g}%; "
            f"đơn giá sau giảm {_vnd_text(_o0['priced'].unit_price_after_discount)}/chiếc; "
            f"tổng {_vnd_text(_o0['priced'].total_price)}; {_dual_stock_note(_dv.get('stock_qty'), _o0['qty'])}.\n"
            f"Phương án B: {_o1['qty']} chiếc — {_dual_base_price_label(_o1['priced'])} {_vnd_text(_o1['priced'].list_price)}/chiếc; "
            f"chiết khấu {float(_o1['priced'].discount_percent or 0):g}%; "
            f"đơn giá sau giảm {_vnd_text(_o1['priced'].unit_price_after_discount)}/chiếc; "
            f"tổng {_vnd_text(_o1['priced'].total_price)}; {_dual_stock_note(_dv.get('stock_qty'), _o1['qty'])}.\n"
            f"{_dual_diff_sentence(_o0['priced'].total_price, _o1['priced'].total_price)}"
        )
        from services.context_assembly.layout import SYSTEM_PROMPT as _SYS2, split_system_and_prompt as _split2
        from services.context_assembly.orchestrator import _pricing_result_to_dict as _prd2
        _d_base, _ = _split2(build.C or "")
        _d_sys = "\n\n".join([(_d_base or _SYS2).strip(), _tone_instruction(payload.tone), _QUOTE_RULES])
        _d_cits = [AssistantCitation(source_type="product", source_id=str(_dp.get("_id") or _dp.get("id") or ""), version_no=1)]
        if _o0["priced"].price_list_id:
            _d_cits.append(AssistantCitation(source_type="document", source_id=str(_o0["priced"].price_list_id), version_no=int(_o0["priced"].price_list_version_no or 1)))
        for _o in (_o0, _o1):
            if _o["priced"].discount_policy_id and float(_o["priced"].discount_percent or 0) > 0:
                _d_cits.append(AssistantCitation(source_type="policy", source_id=str(_o["priced"].discount_policy_id), version_no=int(_o["priced"].discount_policy_version_no or 1)))
        _d_user = (
            f"{_d_facts}\n\n[NGUỒN ĐÃ DÙNG]\n{_quote_source_lines([c.model_dump(exclude_none=True) for c in _d_cits]) or '- (không có)'}\n\n"
            f"=== CÂU HỎI ===\n{payload.query.strip()}"
        )
        _d_llm = await llm_gateway.ask(LLMRequest(
            messages=[{"role": "system", "content": _d_sys}, {"role": "user", "content": _d_user}],
            model=None, num_predict=600, stream=False,
            stop=["<|start_header_id|>", "<|eot_id|>", "<|end_of_text|>", "assistant:"],
        ))
        _d_lat = int((time.perf_counter() - t_start) * 1000)
        _d_ded = _dedupe_citations_by_source([(c, 0.0) for c in _d_cits])
        try:
            _d_enr = await _enrich_citations(_d_ded, context_build_id=build.id)
            _d_cit = [c.model_dump(exclude_none=True) for c in _d_enr]
        except Exception:
            _d_cit = []
        if not (_d_llm.ok and (_d_llm.answer or "").strip() and not _is_template_leak(_d_llm.answer or "")):
            from services.answer_validator import (
                _format_fblock_as_answer as _fmt_dblock0,
            )
            _d_fb0 = await _short_answer(
                _fmt_dblock0(_d_facts),
                outcome="FALLBACK",
                warnings=["llm_dual_qty_synthesis", "dual_llm_unavailable"],
                kind="dual_qty",
            )
            yield {"type": "citations", "items": _d_cit}
            yield {"type": "final", "response": _d_fb0}
            return
        if _d_llm.ok and (_d_llm.answer or "").strip() and not _is_template_leak(_d_llm.answer or ""):
            _d_val = validate_answer(
                answer=_d_llm.answer or "", build=build,
                f_block_text=_d_facts, citations=_d_cit,
                llm_outcome="OK",
                pricing_results=[_prd2(_o0["priced"]), _prd2(_o1["priced"])],
                target_variant_skus=[_dsku],
                query=payload.query,
            )
            from services.answer_validator import (
                _format_fblock_as_answer as _fmt_dblock,
                dual_coverage_ok as _dual_ok,
            )
            _d_cov_ok, _d_cov_reason = _dual_ok(
                _d_val.corrected_answer or "",
                qtys=[int(_o0["qty"]), int(_o1["qty"])],
                unit_prices=[
                    int(round(float(_o0["priced"].unit_price_after_discount or 0))),
                    int(round(float(_o1["priced"].unit_price_after_discount or 0))),
                ],
                total_prices=[
                    int(round(float(_o0["priced"].total_price or 0))),
                    int(round(float(_o1["priced"].total_price or 0))),
                ],
                diff_total=int(abs(_diff)),
                stock_qty=int(_dv.get("stock_qty") or 0),
                base_prices=[
                    int(round(float(_o0["priced"].list_price or 0))),
                    int(round(float(_o1["priced"].list_price or 0))),
                ],
                tier_pcts=[
                    float(_o0["priced"].discount_percent or 0.0),
                    float(_o1["priced"].discount_percent or 0.0),
                ],
            )
            if not _d_cov_ok:
                _d_fb = await _short_answer(
                    _fmt_dblock(_d_facts),
                    outcome="FALLBACK",
                    warnings=["llm_dual_qty_synthesis", *_d_val.warnings, f"dual_coverage:{_d_cov_reason}"],
                    kind="dual_qty",
                )
                yield {"type": "citations", "items": _d_cit}
                yield {"type": "final", "response": _d_fb}
                return
            if _d_val.outcome == "FALLBACK":
                _d_fb2 = await _short_answer(
                    _fmt_dblock(_d_facts),
                    outcome="FALLBACK",
                    warnings=["llm_dual_qty_synthesis", *_d_val.warnings, "dual_validator_fallback"],
                    kind="dual_qty",
                )
                yield {"type": "citations", "items": _d_cit}
                yield {"type": "final", "response": _d_fb2}
                return
            if _d_val.outcome != "FALLBACK":
                _d_corr = _corrections_to_contract_fields(_d_val.findings)
                if _d_corr:
                    await _audit_validation(context_build_id=str(build.id or "unknown"), user=user, findings=_d_val.findings)
                _d_resp = AssistantAskResponse(
                    answer=_d_val.corrected_answer or "",
                    citations=_d_cit,
                    context_build_id=str(build.id or "unknown"),
                    outcome="CORRECTED" if _d_val.outcome == "CORRECTED" else "OK",
                    mode=_response_mode(build.mode),
                    snapshot_version=int(build.snapshot_version or 0) or 1,
                    latency_ms=_d_lat,
                    prompt_tokens=_d_llm.prompt_tokens,
                    completion_tokens=_d_llm.completion_tokens,
                    ttft_ms=_d_llm.ttft_ms,
                    model_used=_d_llm.model_used,
                    warnings=["llm_dual_qty_synthesis", *_d_val.warnings],
                    recommended_products=await _async_recommended_products(payload.query),
                    corrected_fields=_d_corr or None,
                    conversation_id=conversation_id,
                )
                _d_mid = await _persist_message(user=user, payload=payload, response=_d_resp, conversation_id=conversation_id)
                if _d_mid:
                    _d_resp.message_id = _d_mid
                try:
                    await update_state_from_turn(
                        state=state, raw_query=payload.query,
                        active_product={
                            "id": str(_dp.get("_id") or _dp.get("id") or ""),
                            "_id": str(_dp.get("_id") or _dp.get("id") or ""),
                            "name": _dp.get("name"),
                            "brand": _dp.get("brand"),
                            "model_family": _dp.get("model_family"),
                            "variant_sku": _dsku,
                        },
                        confirmed_storage=str(_dv.get("storage") or "") or None,
                        confirmed_color=str(_dv.get("color") or "") or None,
                        confirmed_variant_sku=_dsku or None,
                        pending_clarification=None,
                        last_turn_kind="dual_qty",
                        snapshot_version=int(build.snapshot_version or 0),
                    )
                except Exception:
                    logger.exception(
                        "assistant.state_save_failed for conversation %s",
                        conversation_id,
                    )
                yield {"type": "citations", "items": _d_cit}
                yield {"type": "final", "response": _d_resp}
                return
    if _dual is not None and _dual.get("ambiguous"):
        _amb = _dual.get("product") or {}
        _d_qtys = list(_dual.get("qtys") or [])
        _d_qtxt = (
            f"hai mốc {_d_qtys[0]} và {_d_qtys[1]} chiếc"
            if len(_d_qtys) == 2 else "hai mốc số lượng"
        )
        resp = await _short_answer(
            f"{str(_amb.get('name') or 'Mẫu này')} còn nhiều biến thể. "
            f"Anh/chị cho em biết dung lượng và màu để em báo giá {_d_qtxt} nhé.",
            outcome="NEEDS_CLARIFICATION",
            warnings=["dual_qty_ambiguous"],
            kind="dual_qty",
        )
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": resp}
        return

    if (
        state.active_brand
        and resolution.brand == state.active_brand
        and not resolution.product
    ):
        if not resolution.is_listing and (
            entities.budget_min is not None or entities.budget_max is not None
            or getattr(entities, "budget_delta", None) is not None
        ):
            resolution.is_listing = True
    if entities.budget_min is None:
        entities.budget_min = state.budget_min
    if entities.budget_max is None:
        entities.budget_max = state.budget_max
    _delta_here = getattr(entities, "budget_delta", None)
    if _delta_here:
        if entities.budget_min is not None:
            entities.budget_min = max(entities.budget_min + _delta_here, 0)
        if entities.budget_max is not None:
            entities.budget_max = max(entities.budget_max + _delta_here, 0)

    try:
        from services.query_normalizer import normalize as normalize_query
        normalized = normalize_query(
            payload.query,
            active_state=state.to_doc() if state else None,
        )
    except Exception:
        normalized = None
    # A writing turn ("viết bài giới thiệu iPhone ... giá khuyến mãi")
    # must reach the model. The catalogue shortcuts answer a question,
    # and short-circuiting here would replace the requested article
    # with a price listing.
    _is_writing_turn = _is_content_generation_request(payload.query)
    if normalized is not None and not _is_writing_turn:
        if _is_budget_only_request(normalized=normalized, entities=entities):
            from services.context_assembly.deterministic import browse_budget
            det = await browse_budget(
                budget_min=normalized.budget_min,
                budget_max=normalized.budget_max,
                category_name=normalized.category_name,
                brand=normalized.brand,
            )
            det_result = (det, "deterministic_budget_browse")
        else:
            det_result = await _maybe_handle_deterministic_intent(
                normalized=normalized,
                resolution=resolution,
                state=state,
            )
        if det_result is not None:
            det, turn_kind = det_result
            if det.answer:
                _grounded_supplement.append(det.answer)
            _upd: dict[str, Any] = {"last_turn_kind": turn_kind}
            rank_product: Optional[Dict[str, Any]] = None
            rank_storage: Optional[str] = None
            rank_color: Optional[str] = None
            if det.product_id:
                picked = det.picked_variant or {}
                rank_product = {
                    "id": det.product_id,
                    "_id": det.product_id,
                    "name": det.product_name,
                    "brand": det.brand
                    or (det.matched_products[0].get("brand")
                        if det.matched_products else None),
                }
                rank_storage = str(picked.get("storage") or "") or None
                rank_color = str(picked.get("color") or "") or None
            rank_sku = (
                str((det.picked_variant or {}).get("variant_sku") or "")
                or None
            ) if det.product_id else None
            _upd.update({
                "active_product": rank_product,
                "confirmed_storage": rank_storage or state.confirmed_storage,
                "confirmed_color": rank_color or state.confirmed_color,
                "pending_clarification": (
                    "need" if turn_kind == "deterministic_clarify_need"
                    else state.pending_clarification
                ),
                "pending_brand": (
                    det.brand if turn_kind == "deterministic_clarify_need"
                    else state.pending_brand
                ),
                "confirmed_variant_sku": rank_sku,
            })
            _grounded_state_updates.append(_upd)

            # A pure listing has one correct answer: the catalogue
            # rows. Free generation can only paraphrase them or drift
            # into the handbook, so the facts are shipped directly.
            if turn_kind in (
                "deterministic_brand_listing",
                "deterministic_browse_category",
                "deterministic_promo",
                "deterministic_budget_browse",
            ) and det.answer:
                resp = await _short_answer(
                    det.answer,
                    outcome="OK",
                    warnings=[turn_kind],
                    kind="deterministic_listing",
                )
                try:
                    await update_state_from_turn(
                        state=state, raw_query=payload.query,
                        active_product=rank_product,
                        confirmed_storage=rank_storage or state.confirmed_storage,
                        confirmed_color=rank_color or state.confirmed_color,
                        pending_clarification=state.pending_clarification,
                        pending_brand=state.pending_brand,
                        confirmed_variant_sku=rank_sku,
                        last_turn_kind=turn_kind,
                        snapshot_version=int(build.snapshot_version or 0),
                        budget_min=entities.budget_min,
                        budget_max=entities.budget_max,
                    )
                except Exception:
                    logger.exception(
                        "assistant.state_save_failed for conversation %s",
                        conversation_id,
                    )
                yield {"type": "citations", "items": []}
                yield {"type": "final", "response": resp}
                return

    _qty_now = int(getattr(entities, "qty", 1) or 0)

    if _qty_now < 1:
        resp = await _short_answer(
            "Số lượng chưa hợp lệ — đơn tối thiểu là 1 chiếc. "
            "Anh/chị cho em biết số lượng cần để em báo giá chi tiết nhé.",
            kind="qty_invalid",
        )
        try:
            await update_state_from_turn(
                state=state, raw_query=payload.query,
                active_product=None,
                confirmed_storage=state.confirmed_storage,
                confirmed_color=state.confirmed_color,
                pending_clarification=None, last_turn_kind="qty_invalid",
                snapshot_version=int(build.snapshot_version or 0),
            )
        except Exception:
            logger.exception(
                "assistant.state_save_failed for conversation %s",
                conversation_id,
            )
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": resp}
        return

    if getattr(entities, "sku_mentions", None):
        _missing: list[str] = []
        try:
            from core.database import get_database as _gdb
            _db = _gdb()
            if _db is not None:
                _cur = await _db["docx_sessions"].find_one({"status": "Current"})
                _csid = str(_cur["_id"]) if _cur else None
                for _sku in entities.sku_mentions:
                    _q: dict = {"variants.variant_sku": {
                        "$regex": f"^{re.escape(_sku)}$", "$options": "i"}}
                    if _csid:
                        _q["current_session_id"] = _csid
                    if await _db["products"].find_one(_q, {"_id": 1}) is None:
                        _missing.append(_sku)
        except Exception:
            _missing = []
        if _missing:
            resp = await _short_answer(
                f"Mã SKU {', '.join(_missing)} không tồn tại trong dữ liệu "
                "hiện tại. Anh/chị kiểm tra lại mã SKU hoặc cho em biết tên "
                "sản phẩm để em tra đúng nhé.",
                kind="sku_missing",
            )
            yield {"type": "citations", "items": []}
            yield {"type": "final", "response": resp}
            return

    if IntentKind.SALES in entities.intents:
        resp = await _short_answer(
            "Hiện chưa có dữ liệu doanh số theo tháng trong hệ thống nên em "
            "chưa xác định được mẫu bán chạy nhất. Anh/chị muốn xem mẫu giá "
            "cao nhất, rẻ nhất hay còn hàng nhiều nhất để em tra nhé?",
            kind="sales_rank",
        )
        try:
            await update_state_from_turn(
                state=state, raw_query=payload.query,
                active_product=None,
                confirmed_storage=state.confirmed_storage,
                confirmed_color=state.confirmed_color,
                pending_clarification=None, last_turn_kind="sales_rank",
                snapshot_version=int(build.snapshot_version or 0),
            )
        except Exception:
            logger.exception(
                "assistant.state_save_failed for conversation %s",
                conversation_id,
            )
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": resp}
        return

    _listed = list(getattr(state, "last_listed_products", None) or [])
    _is_more = bool(re.search(
        r"\bcon\b.*\b(mau|may)\b.*(khac|nua|tiep)\b|\bxem\s*tiep\b|\bcon\s*gi\s*nua\b",
        _cs,
    ))
    _ord_words = {"mot": 1, "nhat": 1, "hai": 2, "ba": 3, "bon": 4,
                  "tu": 4, "nam": 5, "sau": 6, "bay": 7, "tam": 8,
                  "chin": 9, "muoi": 10, "first": 1, "second": 2, "third": 3}
    _ord_idx: int | None = None
    _om = re.search(r"thu\s*(\d{1,2}|[a-z]+)|mau\s*so\s*(\d{1,2})|#(\d{1,2})", _cs)
    if _om:
        _tok = next((g for g in _om.groups() if g), "")
        if _tok.isdigit():
            _ord_idx = int(_tok)
        elif _tok in _ord_words:
            _ord_idx = _ord_words[_tok]
    if _ord_idx is not None and not _listed:
        resp = await _short_answer(
            "Trong cuộc trò chuyện này em chưa liệt kê danh sách nào nên "
            "chưa chọn được theo số thứ tự. Anh/chị muốn xem hãng nào ạ?",
            kind="listing_ordinal",
        )
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": resp}
        return
    if _ord_idx is not None and _listed:
        if 1 <= _ord_idx <= len(_listed):
            _pick = _listed[_ord_idx - 1]
            _pdoc = None
            try:
                _pdoc = await product_repo.get_by_id(str(_pick.get("id") or ""))
            except Exception:
                _pdoc = None
            if _pdoc is not None:
                from services.context_assembly.deterministic import (
                    product_price as _det_pp,
                )
                _det = await _det_pp(_pdoc)
                _constituted = (
                    f"Mẫu thứ {_ord_idx} trong danh sách vừa rồi: "
                    f"{_pick.get('name')}. {_det.answer if _det else ''}"
                )
                resp = await _short_answer(_constituted.strip(), kind="listing_ordinal")
                try:
                    await update_state_from_turn(
                        state=state, raw_query=payload.query,
                        active_product={"id": str(_pdoc.get("_id") or ""),
                                        "_id": str(_pdoc.get("_id") or ""),
                                        "name": _pdoc.get("name"),
                                        "brand": _pdoc.get("brand"),
                                        "model_family": _pdoc.get("model_family")},
                        confirmed_storage=state.confirmed_storage,
                        confirmed_color=state.confirmed_color,
                        pending_clarification=None,
                        last_turn_kind="listing_ordinal",
                        snapshot_version=int(build.snapshot_version or 0),
                    )
                except Exception:
                    logger.exception(
                        "assistant.state_save_failed for conversation %s",
                        conversation_id,
                    )
                yield {"type": "citations", "items": []}
                yield {"type": "final", "response": resp}
                return
        resp = await _short_answer(
            f"Danh sách vừa rồi chỉ có {len(_listed)} mẫu nên em chưa lấy "
            "được mẫu theo số thứ tự đó. Anh/chị chọn số khác nhé?",
            kind="listing_ordinal",
        )
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": resp}
        return
    if _is_more and not _listed:
        resp = await _short_answer(
            "Trong cuộc trò chuyện này em chưa liệt kê danh sách nào. "
            "Anh/chị cho em biết hãng cần xem để em liệt kê nhé?",
            kind="listing_more",
        )
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": resp}
        return
    if _is_more and _listed:
        _rest = _listed[3:6] if len(_listed) > 3 else []
        if not _rest:
            resp = await _short_answer(
                "Em đã liệt kê hết các mẫu trong danh sách vừa rồi. "
                "Anh/chị muốn hỏi giá mẫu nào trong số đó ạ?",
                kind="listing_more",
            )
        else:
            _lines = "\n".join(
                f"{i + 4}. {p.get('name')}" for i, p in enumerate(_rest))
            resp = await _short_answer(
                f"Các mẫu còn lại:\n{_lines}\n"
                "Anh/chị muốn hỏi giá mẫu nào ạ?",
                kind="listing_more",
            )
        try:
            await update_state_from_turn(
                state=state, raw_query=payload.query,
                active_product=None,
                confirmed_storage=state.confirmed_storage,
                confirmed_color=state.confirmed_color,
                pending_clarification=None, last_turn_kind="listing_more",
                snapshot_version=int(build.snapshot_version or 0),
            )
        except Exception:
            logger.exception(
                "assistant.state_save_failed for conversation %s",
                conversation_id,
            )
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": resp}
        return

    if (not entities.has_signal and not resolution.product
            and not resolution.brand and not _is_more and _ord_idx is None):
        resp = await _short_answer(
            "Câu này nằm ngoài phạm vi tra cứu sản phẩm của em. "
            "Em hỗ trợ giá, tồn kho, màu sắc, thông số, bảo hành, đổi trả "
            "và trả góp. Anh/chị cần hỏi về sản phẩm nào ạ?",
            kind="out_of_scope",
        )
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": resp}
        return

    # A consult turn that names a need but no budget cannot be answered
    # from the catalogue yet: the model would either invent a price or
    # deny having data. Asking for the budget and the specific need is
    # the only customer-facing answer that holds.
    if (
        IntentKind.CONSULT in entities.intents
        and not resolution.product
        and not resolution.brand
        and entities.budget_min is None
        and entities.budget_max is None
        and not list(getattr(entities, "product_keywords", None) or [])
        # A listing intent already has a grounded answer; asking for a
        # budget on top of it would ignore the question. A writing turn
        # ("thêm lời mời...") is the opposite: it edits an article the
        # customer is building, so the budget question is the only
        # honest reply when no product is in scope.
        and not (
            not _is_writing_turn
            and normalized is not None
            and set(normalized.intents or []) & {
                "brand_listing", "browse_category", "promo",
            }
        )
    ):
        from services.context_assembly.deterministic import (
            consult_clarifying_question as _det_clarify,
        )
        _det_ans = await _det_clarify(
            brand=None,
            need_tags=list(getattr(entities, "need_tags", None) or []),
        )
        if _det_ans.answer:
            resp = await _short_answer(
                _det_ans.answer,
                outcome="NEEDS_CLARIFICATION",
                warnings=["consult_clarifying_question"],
                needs_clar={"field": "budget", "reason": _det_ans.answer},
                kind="consult_clarify",
            )
            try:
                await update_state_from_turn(
                    state=state, raw_query=payload.query,
                    active_product=None,
                    confirmed_storage=state.confirmed_storage,
                    confirmed_color=state.confirmed_color,
                    pending_clarification="budget",
                    last_turn_kind="consult_clarify",
                    snapshot_version=int(build.snapshot_version or 0),
                )
            except Exception:
                logger.exception(
                    "assistant.state_save_failed for conversation %s",
                    conversation_id,
                )
            yield {"type": "citations", "items": []}
            yield {"type": "final", "response": resp}
            return

    if IntentKind.POLICY in entities.intents and not resolution.product:
        _ptitle = "Thanh toán và trả góp"
        _plead = "Cửa hàng có hỗ trợ trả góp. "
        if "doi tra" in _cs:
            _ptitle = "Đổi trả sản phẩm"
            _plead = "Chính sách đổi trả tại cửa hàng: "
        _ptext = ""
        try:
            from core.database import get_database as _gdb2
            _db2 = _gdb2()
            if _db2 is not None:
                _cur2 = await _db2["docx_sessions"].find_one({"status": "Current"})
                _sid2 = str(_cur2["_id"]) if _cur2 else None
                _doc = await _db2["documents"].find_one(
                    {"title": _ptitle})
                if _doc is not None:
                    _vq: dict = {"document_id": str(_doc["_id"])}
                    if _sid2:
                        _vq["docx_session_id"] = _sid2
                    _ver = await _db2["document_versions"].find_one(
                        _vq, sort=[("version_no", -1)])
                    if _ver is None:
                        _ver = await _db2["document_versions"].find_one(
                            {"document_id": str(_doc["_id"])})
                    if _ver is not None:
                        _ptext = re.sub(
                            r"\s+", " ",
                            str(_ver.get("content_text") or "")).strip()[:600]
        except Exception:
            _ptext = ""
        if _ptext:
            resp = await _short_answer(
                f"{_plead}{_ptext}",
                kind="policy",
            )
        else:
            resp = await _short_answer(
                "Cửa hàng có hỗ trợ trả góp qua thẻ tín dụng và công ty tài "
                "chính. Anh/chị hỏi giúp em giá trị đơn hàng để em đối chiếu "
                "điều kiện cụ thể nhé?",
                kind="policy",
            )
        try:
            await update_state_from_turn(
                state=state, raw_query=payload.query,
                active_product=None,
                confirmed_storage=state.confirmed_storage,
                confirmed_color=state.confirmed_color,
                pending_clarification=None, last_turn_kind="policy",
                snapshot_version=int(build.snapshot_version or 0),
            )
        except Exception:
            logger.exception(
                "assistant.state_save_failed for conversation %s",
                conversation_id,
            )
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": resp}
        return

    if (_qty_now > 1 and not resolution.product and not resolution.brand
            and not entities.sku_mentions
            and IntentKind.PRICING in entities.intents
            and not state.active_product_id and not state.confirmed_storage):
        _ask = (
            f"Anh/chị muốn báo giá {int(_qty_now)} chiếc cho mẫu nào ạ? "
            "Cho em biết tên máy (kèm dung lượng và màu nếu có) để em tính "
            "chiết khấu và thành tiền nhé."
        )
        resp = await _short_answer(
            _ask, outcome="NEEDS_CLARIFICATION",
            warnings=["pending_product_for_qty"],
            needs_clar={"field": "product", "reason": _ask},
            kind="pending_qty",
        )
        try:
            await update_state_from_turn(
                state=state, raw_query=payload.query,
                active_product=None,
                confirmed_storage=state.confirmed_storage,
                confirmed_color=state.confirmed_color,
                pending_clarification="product",
                last_turn_kind="pending_qty",
                snapshot_version=int(build.snapshot_version or 0),
                pending_qty=int(_qty_now),
            )
        except Exception:
            logger.exception(
                "assistant.state_save_failed for conversation %s",
                conversation_id,
            )
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": resp}
        return

    if (getattr(state, "pending_qty", None)
            and (resolution.product or resolution.brand)
            and _qty_now <= 1):
        entities.qty = int(state.pending_qty)
        if IntentKind.PRICING not in entities.intents:
            entities.intents = [
                IntentKind.PRICING,
                *(i for i in entities.intents if i != IntentKind.UNKNOWN),
            ]
        try:
            from services.conversation_state import upsert_state as _upsert
            state.pending_qty = None
            await _upsert(state)
        except Exception:
            logger.exception(
                "assistant.state_save_failed for conversation %s",
                conversation_id,
            )

    if (IntentKind.STOCK in entities.intents and resolution.product
            and resolution.brand
            and IntentKind.WARRANTY not in entities.intents
            and (
                IntentKind.COLOR in entities.intents
                or "mau" in _cs or "màu" in _cq)):
        _sprod = None
        try:
            from core.database import get_database as _gdb3
            _db3 = _gdb3()
            if _db3 is not None:
                _cur3 = await _db3["docx_sessions"].find_one({"status": "Current"})
                _sid3 = str(_cur3["_id"]) if _cur3 else None
                _tq: dict = {"name": {"$regex": re.escape(
                    str(resolution.product)), "$options": "i"}}
                if _sid3:
                    _tq["current_session_id"] = _sid3
                _cands = []
                async for _p in _db3["products"].find(_tq).limit(10):
                    _cands.append(_p)
                if _cands:
                    _want_stor = list(entities.storage or [])
                    def _matches(_p) -> bool:
                        if not _want_stor:
                            return True
                        return any(
                            str(_v.get("storage") or "").upper() in
                            {s.upper() for s in _want_stor}
                            for _v in (_p.get("variants") or []))
                    _hit = next(
                        (_p for _p in _cands if _matches(_p)), _cands[0])
                    _sprod = _hit
        except Exception:
            _sprod = None
        if _sprod is not None:
            _want = {s.upper() for s in (entities.storage or [])}
            _rows = [v for v in (_sprod.get("variants") or [])
                     if not _want or str(v.get("storage") or "").upper() in _want]
            if _rows:
                def _vnd(_a) -> str:
                    try:
                        return f"{int(round(float(_a or 0))):,}".replace(
                            ",", ".") + "đ"
                    except (TypeError, ValueError):
                        return "—"
                _stor_lbl = (entities.storage[0]
                             if entities.storage else "")
                _head = (f"{_sprod.get('name')} bản {_stor_lbl} hiện có "
                         f"{len(_rows)} màu:" if _stor_lbl
                         else f"{_sprod.get('name')} hiện có {len(_rows)} màu:")
                _blines = [
                    f"- {v.get('color') or 'Không rõ màu'} "
                    f"({v.get('variant_sku') or '—'}): "
                    + _dual_stock_note(v.get("stock_qty"), 1).replace(
                        " (đủ giao 1 chiếc)", ""
                    )
                    + f", giá {_vnd(v.get('price'))}."
                    for v in _rows]
                _grounded_supplement.append(_head + "\n" + "\n".join(_blines))
                _grounded_state_updates.append({
                    "last_turn_kind": "stock",
                    "active_product": {
                        "id": str(_sprod.get("_id") or ""),
                        "_id": str(_sprod.get("_id") or ""),
                        "name": _sprod.get("name"),
                        "brand": _sprod.get("brand"),
                        "model_family": _sprod.get("model_family")},
                    "confirmed_storage": (
                        entities.storage[0] if entities.storage
                        else state.confirmed_storage),
                })

    _is_compare = (
        (normalized is not None and "comparison" in (normalized.intents or []))
        or bool(re.search(r"\bso\s*sanh\b|\bcompare\b|\bcomparison\b", _cs)))
    if _is_compare and not state.compare_pair:
        _parts = re.split(
            r"\bvoi\b|\bvs\b|\bva\b|\bwith\b|\band\b", _cs)
        _sides: list[str] = []
        for _p in re.split(r"với|voi|vs|và|\bwith\b|\band\b",
                           payload.query, flags=re.IGNORECASE):
            _s = _p.strip(" ,.;:?!")
            _s = re.sub(r"^(so\s*sánh|so\s*sanh|compare|comparison)\b[\s:]*",
                        "", _s, flags=re.IGNORECASE).strip(" ,.;:?!")
            _s = re.split(r"\s+về\s+|\s+ve\s+", _s,
                          flags=re.IGNORECASE)[0].strip(" ,.;:?!")
            if len(_s) >= 4:
                _sides.append(_s)
        _sides = _sides[:2]
        if len(_sides) == 2:
            _docs = []
            for _side in _sides:
                try:
                    _docs.append(await _lookup_product_by_name(
                        product_repo, None, _side))
                except Exception:
                    _docs.append(None)
            if all(_d is not None for _d in _docs):
                try:
                    from services.context_assembly.deterministic import (
                        _effective_price_for_variant as _eff,
                        _price_index_for_current_session as _pidx,
                    )
                    _idx = await _pidx()
                except Exception:
                    _idx, _eff = {}, None
                _infos = []
                for _di, _d in enumerate(_docs):
                    _vars = list(_d.get("variants") or [])
                    _side_txt = _sides[_di] if _di < len(_sides) else ""
                    _side_up = _side_txt.upper()
                    _side_cands: list[dict] = []
                    for _v in _vars:
                        _st = str(_v.get("storage") or "").upper()
                        _cl = str(_v.get("color") or "").upper()
                        _st_ok = (not _st) or (_st in _side_up)
                        _cl_ok = (not _cl) or (_cl in _side_up) or (
                            _cl.replace("ĐEN", "DEN") in
                            "".join(c for c in _side_up))
                        if (_st or _cl) and _st_ok and _cl_ok:
                            _side_cands.append(_v)
                    if not _side_cands:
                        for _v in _vars:
                            _st = str(_v.get("storage") or "").upper()
                            if any(_st and tok.upper() in _st
                                   for tok in (entities.storage or [])):
                                _side_cands.append(_v)
                                break
                    if len(_side_cands) > 1:
                        _amb_lbl = ", ".join(
                            f"{str(_v.get('storage') or '—')} · {str(_v.get('color') or '—')} ({str(_v.get('variant_sku') or '—')})"
                            for _v in _side_cands[:6])
                        _grounded_supplement.append(
                            f"Vế «{_side_txt}» còn nhiều biến thể ({_amb_lbl}). "
                            "Cần chốt dung lượng và màu của vế này trước khi so sánh."
                        )
                        _side_cands = _side_cands[:1]
                    _pick = _side_cands[0] if _side_cands else (_vars[0] if _vars else {})
                    _price = None
                    if _eff is not None:
                        try:
                            _price, _src = _eff(_pick, _idx)
                        except Exception:
                            _price = None
                    if _price is None:
                        _price = _pick.get("price")
                    _specs = _pick.get("specs") or {}
                    _dname = _d.get("name") or ""
                    _pst = str(_pick.get("storage") or "")
                    if _pst and not _pst.upper() in (_dname or "").upper():
                        _base = re.sub(r"\s*\d+\s*(GB|TB)\b", "",
                                       _dname, flags=re.IGNORECASE).strip()
                        _dname = f"{_base} {_pst}".strip()
                    _infos.append({
                        "id": str(_d.get("_id") or ""),
                        "name": _dname,
                        "variant_sku": str(_pick.get("variant_sku") or ""),
                        "storage": str(_pick.get("storage") or ""),
                        "color": str(_pick.get("color") or ""),
                        "price": float(_price or 0),
                        "stock": _pick.get("stock_qty"),
                        "ram": str(_specs.get("ram") or "Không công bố"),
                        "battery": str(_specs.get("battery") or "Không công bố"),
                    })
                    if len(_infos) == 2 and all(_i["price"] for _i in _infos):
                        def _vnd2(_a) -> str:
                            return f"{int(round(float(_a))):,}".replace(",", ".") + "đ"
                        _diff = abs(_infos[0]["price"] - _infos[1]["price"])
                        _cheap = _infos[0] if _infos[0]["price"] < _infos[1]["price"] else _infos[1]
                        _rows_txt = "\n".join(
                            f"{n + 1}. {_i['name']} "
                            f"({_i['storage']}{(' · ' + _i['color']) if _i['color'] else ''}, "
                            f"{_i['variant_sku']}): giá {_vnd2(_i['price'])}; "
                            f"RAM {_i['ram']}; bộ nhớ {_i['storage'] or '—'}; "
                            f"pin {_i['battery']}."
                            for n, _i in enumerate(_infos))
                        _grounded_supplement.append(
                            "So sánh theo dữ liệu hiện tại:\n" + _rows_txt + "\n"
                            f"Rẻ hơn là {_cheap['name']} ({_vnd2(_cheap['price'])}), "
                            f"chênh {_vnd2(_diff)}."
                        )
                        _grounded_state_updates.append({
                            "last_turn_kind": "comparison",
                            "compare_pair": _infos,
                        }                    )
            if len(_sides) == 2 and not _grounded_supplement:
                _grounded_supplement.append(
                    f"Chưa xác định được đúng cả hai mẫu ({_sides[0]} / {_sides[1]}). "
                    "Cần tên máy kèm dung lượng và màu từng mẫu để so sánh chi tiết."
                )
    if (getattr(state, "compare_pair", None) and not resolution.product
            and bool(re.search(
                r"\bre\s*hon\b|\bdat\s*hon\b|\bchenh\b|\bwhich\s*one\b|"
                r"\bcheaper\b|\bdifference\b", _cs))):
        try:
            _pair = list(state.compare_pair)
            _a, _b = _pair[0], _pair[1]
            _pa, _pb = float(_a.get("price") or 0), float(_b.get("price") or 0)
            def _vnd3(_x) -> str:
                return f"{int(round(float(_x))):,}".replace(",", ".") + "đ"
            if _pa and _pb and _pa != _pb:
                _cheap2 = _a if _pa < _pb else _b
                _exp = _b if _pa < _pb else _a
                _txt = (f"Rẻ hơn là {_cheap2.get('name')} "
                        f"({_vnd3(_cheap2.get('price'))}), chênh "
                        f"{_vnd3(abs(_pa - _pb))} so với "
                        f"{_exp.get('name')} ({_vnd3(_exp.get('price'))}). "
                        "Cả hai giá đều lấy cùng loại giá trong dữ liệu.")
            else:
                _txt = ("Hai mẫu trong cặp so sánh chưa có đủ giá để kết "
                        "luận mẫu nào rẻ hơn.")
            _grounded_supplement.append(_txt)
            _grounded_state_updates.append({"last_turn_kind": "comparison"})
        except Exception:
            pass

    if (getattr(state, "pending_accessory", None)
            and (resolution.model or resolution.product)
            and IntentKind.ACCESSORY not in entities.intents):
        try:
            from services.context_assembly.deterministic import (
                list_models_for_accessory_query as _det_acc,
            )
            _det2 = await _det_acc(
                brand=resolution.brand or state.active_brand,
                raw_query=payload.query,
                model_filter=(resolution.model or resolution.product or ""),
            )
            _names = [p.get("name") for p in (_det2.matched_products or [])
                      if p.get("name")]
            if not _names:
                if _det2.answer:
                    _grounded_supplement.append(_det2.answer)
                _grounded_state_updates.append({
                    "last_turn_kind": "accessory",
                    "pending_accessory": False,
                })
            elif _names:
                _shown = ", ".join(_names[:6])
                _mlabel = (resolution.model or resolution.product or "")
                if _mlabel and "iphone" not in _mlabel.lower() and resolution.brand == "Apple":
                    _mlabel = f"iPhone {_mlabel}".strip()
                _grounded_supplement.append(
                    f"Các phụ kiện vừa {_mlabel} "
                    f"hiện có: {_shown}.")
                _grounded_state_updates.append({
                    "last_turn_kind": "accessory",
                    "pending_accessory": False,
                })
        except Exception:
            pass

    _is_list = (
        (resolution.is_listing and resolution.brand)
        or (resolution.brand and bool(re.search(
            r"\bliet\s*ke\b|\blist\b|\bdanh\s*sach\b", _cs)))
    ) and IntentKind.ACCESSORY not in entities.intents
    if _is_list:
        try:
            from services.context_assembly.deterministic import (
                list_models_of_brand as _det_list,
            )
            _det3 = await _det_list(
                brand=resolution.brand, category_hint="phone",
                budget_min=entities.budget_min,
                budget_max=entities.budget_max,
            )
            _matches = list(_det3.matched_products or [])
            if _matches:
                _lm = re.search(
                    r"(\d{1,2})\s*(mau|may|chiec|san\s*pham|con|cai)", _cs)
                _lim = int(_lm.group(1)) if _lm else 0
                if _lim <= 0:
                    _lim = int(getattr(normalized, "rank_limit", 0) or 0)
                _full = [{"id": str(p.get("_id") or ""),
                          "name": p.get("name") or ""} for p in _matches]
                if _lim > 0 and len(_full) > _lim:
                    _shown_names = [p["name"] for p in _full[:_lim]]
                    _txt = (
                        f"Các mẫu điện thoại {resolution.brand} hiện có:\n"
                        + "\n".join(f"{i + 1}. {n}"
                                    for i, n in enumerate(_shown_names))
                        + f"\nCòn {len(_full) - _lim} mẫu khác.")
                else:
                    _txt = _det3.answer
                if _txt:
                    _grounded_supplement.append(_txt)
                _grounded_state_updates.append({
                    "last_turn_kind": "brand_listing",
                    "active_brand": resolution.brand,
                    "budget_min": entities.budget_min,
                    "budget_max": entities.budget_max,
                    "exclude_brand": entities.exclude_brand,
                    "exclude_storage": entities.exclude_storage,
                    "exclude_color": entities.exclude_color,
                    "last_listed_products": _full,
                })
        except Exception:
            pass

    if build.mode == "NO_DATA" and not (
        resolution.is_brand_question
        or resolution.is_listing
        or (resolution.brand and resolution.product)
        or IntentKind.SALES in entities.intents
        or getattr(entities, "sku_mentions", None)
        or getattr(state, "last_listed_products", None)
    ):
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        named_keywords = (
            list(payload.product_keywords or [])
            if payload.product_keywords
            else []
        )
        if not named_keywords and effective_query:
            import re as _re
            tokens = _re.findall(r"[A-Za-zÀ-ỹ][\wÀ-ỹ-]+", effective_query)
            named_keywords = [
                t for t in tokens
                if len(t) >= 3
                and t.lower() not in {
                    "co", "khong", "mua", "gia", "may", "cái", "chiếc",
                    "bo", "san", "pham", "bao", "nhieu", "thu",
                }
            ][:3]
        if named_keywords:
            named_text = ", ".join(named_keywords)
            answer = (
                f"Hiện chưa có dữ liệu cho sản phẩm '{named_text}' "
                "trong cơ sở tri thức. Anh/chị vui lòng kiểm tra lại "
                "tên sản phẩm, mã SKU, hoặc liên hệ nhân viên để được "
                "hỗ trợ thêm."
            )
        else:
            answer = ""
        no_data_resp = AssistantAskResponse(
            answer=answer,
            citations=[],
            context_build_id=str(build.id or "no_data"),
            outcome="NO_DATA",
            mode="FALLBACK",
            snapshot_version=int(build.snapshot_version or 0) or 1,
            latency_ms=latency_ms,
            model_used=None,
            warnings=["no_entities_extracted"],
            conversation_id=conversation_id,
        )
        try:
            await update_state_from_turn(
                state=state,
                raw_query=payload.query,
                active_product=None,
                confirmed_storage=(
                    followup_resolution.get("storage_override")
                    if followup_resolution.get("resolved")
                    else state.confirmed_storage
                ),
                confirmed_color=state.confirmed_color,
                pending_clarification=None,
                last_turn_kind="followup_no_data",
                snapshot_version=int(build.snapshot_version or 0),
                active_brand=resolution.brand,
                budget_min=entities.budget_min,
                budget_max=entities.budget_max,
            )
        except Exception:
            logger.exception(
                "assistant.state_save_failed for conversation %s",
                conversation_id,
            )
        message_id = await _persist_message(
            user=user, payload=payload, response=no_data_resp,
            conversation_id=conversation_id,
        )
        if message_id:
            no_data_resp.message_id = message_id
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": no_data_resp}
        return

                                                                             
    _skip_budget_lockdown = bool(
        resolution.is_brand_question
        or (resolution.is_listing and resolution.brand)
    )
    if not _skip_budget_lockdown:
        if bool(getattr(build, "budget_no_match", False)):
            logger.info(
                "[assistant] budget_no_match short-circuit fired "
                "(query=%r, budget_min=%s, budget_max=%s).",
                effective_query,
                getattr(entities, "budget_min", None),
                getattr(entities, "budget_max", None),
            )
            latency_ms = int((time.perf_counter() - t_start) * 1000)
            budget_parts: List[str] = []
            if entities.budget_min is not None:
                budget_parts.append(f"từ {_format_vnd(entities.budget_min)}")
            if entities.budget_max is not None:
                budget_parts.append(f"đến {_format_vnd(entities.budget_max)}")
            budget_text = (
                " ".join(budget_parts).strip()
                or "trong khoảng giá yêu cầu"
            )
            brand_hint = ""
            for cand in (resolution.product, resolution.brand):
                if cand and str(cand).strip():
                    brand_hint = str(cand).strip()
                    break
            if not brand_hint:
                for kw in (entities.product_keywords or []):
                    if not kw or len(kw) < 4:
                        continue
                    if kw.lower() in {
                        "iphone", "ipad", "galaxy", "xiaomi", "oppo",
                        "vivo", "honor", "huawei", "pixel", "apple",
                        "samsung", "redmi", "poco", "realme", "find",
                        "reno", "surface", "macbook",
                        "pro", "max", "plus", "ultra", "mini", "lite",
                        "edge", "note", "fe", "neo", "active", "titan",
                    }:
                        continue
                    brand_hint = kw
                    break
            if not brand_hint:
                for m in re.finditer(
                    r"\b[A-Za-zÀ-ỹ][\wÀ-ỹ-]*"
                    r"(?:\s+(?:Pro|Max|Plus|Ultra|Mini|Lite))?\b",
                    payload.query,
                ):
                    cand = m.group(0).strip()
                    if len(cand) < 4 or cand.lower() in _BUDGET_NOUN_STOPWORDS:
                        continue
                    brand_hint = cand
                    break
            hint_text = f" cho {brand_hint}" if brand_hint else ""
            answer = (
                f"Hiện chưa có sản phẩm{hint_text} nào trong khoảng giá "
                f"{budget_text}. Anh/chị có thể nới rộng ngân sách hoặc "
                f"chọn hãng / danh mục khác để em hỗ trợ thêm."
            )
            budget_resp = AssistantAskResponse(
                answer=answer,
                citations=[],
                context_build_id=str(build.id or "budget_no_match"),
                outcome="NO_DATA",
                mode="FALLBACK",
                snapshot_version=int(build.snapshot_version or 0) or 1,
                latency_ms=latency_ms,
                model_used=None,
                warnings=["budget_no_match"],
                conversation_id=conversation_id,
            )
            try:
                await update_state_from_turn(
                    state=state,
                    raw_query=payload.query,
                    active_product=None,
                    confirmed_storage=state.confirmed_storage,
                    confirmed_color=state.confirmed_color,
                    pending_clarification=None,
                    last_turn_kind="budget_no_match",
                    snapshot_version=int(build.snapshot_version or 0),
                    active_brand=resolution.brand,
                    budget_min=entities.budget_min,
                    budget_max=entities.budget_max,
                )
            except Exception:
                logger.exception(
                    "assistant.state_save_failed for conversation %s",
                    conversation_id,
                )
            message_id = await _persist_message(
                user=user, payload=payload, response=budget_resp,
                conversation_id=conversation_id,
            )
            if message_id:
                budget_resp.message_id = message_id
            yield {"type": "citations", "items": []}
            yield {"type": "final", "response": budget_resp}
            return

    from services.context_assembly.product_resolver import resolve_query
    from services.context_assembly.deterministic import (
        brand_question as det_brand_question,
        list_models_of_brand as det_list_models_of_brand,
        list_models_for_accessory_query as det_list_accessory,
        product_price as det_product_price,
        product_warranty as det_product_warranty,
        specific_accessory_for_model as det_specific_accessory,
    )
    if resolution.is_brand_question and resolution.brand:
        det = await det_brand_question(resolution.brand)
        if det.answer:
            _grounded_supplement.append(det.answer)
        _grounded_state_updates.append({
            "last_turn_kind": "brand_question",
            "active_brand": resolution.brand,
        })

    from services.context_assembly.product_resolver import strip_dropped_topics

    live_query = strip_dropped_topics(payload.query)
    is_accessory_intent = bool(re.search(
        r"\b(ốp|op|d[áa]n|c[áa]p|s[ạa]c|tai\s*nghe|"
        r"airpods|buds|bao\s*da|ph[ụu]\s*ki[ệe]n|"
        r"adapter|c[ủu]\s*s[ạa]c|đ[ồo]ng\s*h[ồo])\b",
        live_query.lower(),
    ))
    accessory_specific_brand = (
        is_accessory_intent and resolution.brand
    )
    if (resolution.is_listing and resolution.brand) or (
        is_accessory_intent and resolution.brand and (
            resolution.model or any(
                tok in live_query.lower()
                for tok in ("iphone 17", "iphone 18", "iphone 16",
                           "iphone 15", "iphone air", "galaxy s",
                           "xiaomi", "honor", "oppo", "vivo", "huawei")
            )
        )
    ):
        is_accessory_intent = bool(re.search(
            r"\b(ốp|op|d[áa]n|c[áa]p|s[ạa]c|tai\s*nghe|"
            r"airpods|buds|bao\s*da|ph[ụu]\s*ki[ệe]n|"
            r"adapter|c[ủu]\s*s[ạa]c|đ[ồo]ng\s*h[ồo])\b",
            live_query.lower(),
        ))
        if is_accessory_intent and resolution.model:
            type_m = re.search(
                r"\b(ốp|d[áa]n|c[áa]p|s[ạa]c|"
                r"tai\s*nghe|airpods|buds|bao\s*da|"
                r"adapter|c[ủu]\s*s[ạa]c|đ[ồo]ng\s*h[ồo])\b",
                live_query.lower(),
            )
            det = await det_specific_accessory(
                accessory_type=type_m.group(0) if type_m else "",
                model=resolution.model,
                brand=resolution.brand,
                budget_min=entities.budget_min,
                budget_max=entities.budget_max,
            )
        elif is_accessory_intent:
            det = await det_list_accessory(
                brand=resolution.brand, raw_query=payload.query,
                budget_min=entities.budget_min,
                budget_max=entities.budget_max,
            )
        else:
            det = await det_list_models_of_brand(
                brand=resolution.brand, category_hint="phone",
                budget_min=entities.budget_min,
                budget_max=entities.budget_max,
            )
        if det.answer:
            _grounded_supplement.append(det.answer)
        _grounded_state_updates.append({
            "last_turn_kind": "brand_listing",
            "active_brand": resolution.brand,
            "budget_min": entities.budget_min,
            "budget_max": entities.budget_max,
            "pending_accessory": (
                True if is_accessory_intent else state.pending_accessory
            ),
        })

    intent_pricing = IntentKind.PRICING in entities.intents
    # A bare quantity after a unit-price answer stays on quote;
    # pending=="qty" alone drops a bare "3" with a confirmed variant.
    try:
        _follow_qty = int(followup_resolution.get("qty_override") or 0)
    except (TypeError, ValueError):
        _follow_qty = 0
    _no_new_scope = not (
        getattr(resolution, "product", None)
        or getattr(resolution, "is_listing", False)
        or getattr(resolution, "is_brand_question", False)
        or list(getattr(entities, "sku_mentions", None) or [])
    )
    _qty_followup = (
        str(getattr(state, "pending_clarification", None) or "") == "qty"
        and int(getattr(entities, "qty", 1) or 0) >= 1
        and getattr(state, "active_product_id", None) is not None
    ) or (
        _follow_qty >= 1
        and getattr(state, "active_product_id", None) is not None
        and _no_new_scope
    )
    if _qty_followup and IntentKind.PRICING not in entities.intents:
        entities.intents = [IntentKind.PRICING, *list(entities.intents)]
        intent_pricing = True
    # Explicit bulk purchase names product + qty but no price keyword
    # ("mua 150 chiec ..."); route it to the quote path too.
    try:
        _buy_qty = int(getattr(entities, "qty", 1) or 1)
    except (TypeError, ValueError):
        _buy_qty = 1
    if (
        _buy_qty > 1
        and IntentKind.PRICING not in entities.intents
        and (
            getattr(resolution, "product", None)
            or list(getattr(entities, "product_keywords", None) or [])
        )
    ):
        entities.intents = [IntentKind.PRICING, *list(entities.intents)]
        intent_pricing = True
    in_pending_pricing_session = (
        state.active_product_id is not None
        and state.last_turn_kind == "pricing"
        and state.pending_clarification is not None
    ) or _qty_followup
    needs_variant_facts = intent_pricing or in_pending_pricing_session

    primary_product: Optional[Dict[str, Any]] = None
    named_tokens = _distinctive_query_tokens(entities.product_keywords)
    product_segment_titles: List[str] = []
    for seg in build.segments:
        if getattr(seg, "source_type", None) != "product":
            continue
        pid = getattr(seg, "source_id", None)
        if not pid:
            continue
        seg_title = str(getattr(seg, "title", None) or "")
        product_segment_titles.append(seg_title)
        if named_tokens and not _title_has_tokens(seg_title, named_tokens):
            continue
        seg_variants = getattr(seg, "variants", None) or []
        primary_product = {
            "id": pid,
            "_id": pid,
            "name": seg_title,
            "variants": seg_variants,
        }
        break

    pinned_product = await _load_pinned_product(
        product_repo=product_repo,
        state=state,
        resolution=resolution,
        query_tokens=_pin_conflict_tokens(entities.product_keywords),
        candidate_titles=product_segment_titles,
    )
    if pinned_product is _PINNED_UNAVAILABLE:
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        stale_resp = AssistantAskResponse(
            answer=(
                "Sản phẩm em đang tra không còn trong dữ liệu hiện tại. "
                "Anh/chị cho em biết sản phẩm cần hỏi để em tra đúng nhé."
            ),
            citations=[],
            context_build_id=str(build.id or "deterministic"),
            outcome="NEEDS_CLARIFICATION",
            mode="FALLBACK",
            snapshot_version=int(build.snapshot_version or 0) or 1,
            latency_ms=latency_ms,
            model_used=None,
            warnings=["pinned_product_unavailable"],
            conversation_id=conversation_id,
        )
        message_id = await _persist_message(
            user=user, payload=payload, response=stale_resp,
            conversation_id=conversation_id,
        )
        if message_id:
            stale_resp.message_id = message_id
        yield {"type": "final", "response": stale_resp}
        return
    if pinned_product is not None:
        primary_product = pinned_product

    if (
        is_followup_budget
        and state.active_product_id
        and primary_product is not None
        and str(primary_product.get("id") or "") != str(state.active_product_id)
    ):
        try:
            active_doc = await product_repo.get_by_id(state.active_product_id)
        except Exception:
            active_doc = None
        if active_doc is not None:
            primary_product = {
                "id": str(state.active_product_id),
                "_id": str(state.active_product_id),
                "name": active_doc.get("name") or "",
                "variants": active_doc.get("variants") or [],
            }

    if primary_product is None and state.active_product_id is not None:
        _new_scope = bool(
            getattr(resolution, "product", None)
            or getattr(resolution, "is_listing", False)
            or getattr(resolution, "is_brand_question", False)
            or getattr(entities, "sku_mentions", None)
        )
        _saved_name = str(getattr(state, "active_product_name", None) or "")
        _new_text = str(getattr(resolution, "product", None) or "")
        _scope_changed = bool(_new_scope) or (
            bool(_new_text)
            and bool(_saved_name)
            and _is_topic_switch(
                new_brand=getattr(resolution, "brand", None),
                new_product=_new_text,
                saved_brand=getattr(state, "active_brand", None),
                saved_product=_saved_name,
            )
        )
        if not _scope_changed:
            try:
                prod_doc = await product_repo.get_by_id(state.active_product_id)
            except Exception:
                prod_doc = None
            if prod_doc:
                pid = str(prod_doc.get("_id") or "")
                cs = prod_doc.get("current_session_id")
                if cs is not None:
                    variants = prod_doc.get("variants") or []
                    primary_product = {
                        "id": pid,
                        "_id": pid,
                        "name": prod_doc.get("name") or "",
                        "variants": variants,
                    }

    variant_resolution = resolve_variant(
        product=primary_product,
        storage_tokens=list(entities.storage or []),
        color_tokens=list(entities.colors or []),
        ram_tokens=list(getattr(entities, "ram", None) or []),
        confirmed_storage=state.confirmed_storage,
        confirmed_color=state.confirmed_color,
        confirmed_ram=state.confirmed_ram,
        needs_variant_facts=needs_variant_facts,
    )
    _is_product_pick_click = bool(
        getattr(payload, "selected_product_id", None)
        or (
            getattr(payload, "option_id", None)
            and str(getattr(state, "pending_clarification", None) or "") == "product"
        )
    )
    if (
        not _is_product_pick_click
        and _sel_status in ("none", None, "")
        and str(getattr(state, "pending_clarification", None) or "") != "product"
        and not list(getattr(entities, "storage", None) or [])
        and not list(getattr(entities, "colors", None) or [])
        and not list(getattr(entities, "ram", None) or [])
        and not list(getattr(entities, "sku_mentions", None) or [])
        and getattr(payload, "selected_product_id", None) is None
        and getattr(payload, "selected_variant_sku", None) is None
        and getattr(payload, "selected_storage", None) is None
        and getattr(payload, "selected_color", None) is None
        and getattr(resolution, "product", None)
        and getattr(resolution, "brand", None)
        and not getattr(resolution, "is_listing", False)
        and not getattr(resolution, "is_brand_question", False)
        and (intent_pricing or in_pending_pricing_session)
        and not re.search(
            r"\b(pro\s*max|pro|ultra|plus|max|mini|fe)\b",
            str(payload.query or ""), re.IGNORECASE,
        )
    ):
        _line_docs: list[dict[str, Any]] = []
        try:
            from services.product_search import search_products as _sp_line
            _sres = await _sp_line(
                product_repo, str(resolution.product or ""), limit=20,
            )
            _sid = await _current_docx_session_id()
            try:
                from services.context_assembly.deterministic import (
                    _resolve_category_values as _line_cat_values,
                )
                _line_phone = await _line_cat_values("phone") or []
            except Exception:
                _line_phone = []
            _line_phone_set = {_c for _c in (str(_c) for _c in _line_phone)}
            for _hit in list(getattr(_sres, "items", None) or []):
                _d = getattr(_hit, "doc", None)
                if not (isinstance(_d, dict) and _d.get("name")):
                    continue
                if _sid and _d.get("current_session_id") != _sid:
                    continue
                # Phone lines only; accessories mentioning the line
                # (Dan cuong luc / Op lung iPhone 18) stay out.
                if _line_phone_set and str(_d.get("category_id") or "") not in _line_phone_set:
                    continue
                _line_docs.append(_d)
        except Exception:
            _line_docs = []
        _seen_pids: set[str] = set()
        _uniq_docs: list[dict[str, Any]] = []
        for _d in _line_docs:
            _pid = str(_d.get("_id") or _d.get("id") or "")
            if not _pid or _pid in _seen_pids:
                continue
            _seen_pids.add(_pid)
            _uniq_docs.append(_d)
        if len(_uniq_docs) >= 2:
            _pline_clar_id = uuid.uuid4().hex
            _pline_names = [_d.get("name") or "" for _d in _uniq_docs]
            _pline_reason = (
                f"Tìm thấy {len(_uniq_docs)} dòng máy khớp "
                f"“{resolution.product}”: {', '.join(_pline_names[:6])}"
                + ("…" if len(_pline_names) > 6 else "")
                + ". Anh/chị chọn đúng dòng giúp em nhé."
            )
            _pline_cands: list[dict[str, Any]] = []
            _pline_listed: list[dict[str, Any]] = []
            for _d in _uniq_docs:
                _pid = str(_d.get("_id") or _d.get("id") or "")
                _prices = [
                    float(_v.get("price") or 0)
                    for _v in (_d.get("variants") or [])
                    if isinstance(_v, dict)
                    and isinstance(_v.get("price"), (int, float))
                    and float(_v.get("price") or 0) > 0
                ]
                _pline_cands.append({
                    "option_id": _pid,
                    "product_id": _pid,
                    "product_name": str(_d.get("name") or ""),
                    "variant_sku": "",
                    "storage": "",
                    "color": "",
                    "price": int(min(_prices)) if _prices else None,
                    "stock_qty": None,
                })
                _pline_listed.append({
                    "id": _pid, "name": str(_d.get("name") or ""),
                })
            from services.assistant_turn.dialogue import (
                product_line_question as _dlg_line_question,
            )
            resp = await _short_answer(
                _dlg_line_question(
                    _pline_names,
                    subject=f"dòng {resolution.product}",
                ),
                outcome="NEEDS_CLARIFICATION",
                warnings=["product_line_clarification_needed"],
                needs_clar={
                    "field": "product",
                    "reason": _pline_reason,
                    "clarification_id": _pline_clar_id,
                    "candidates": _pline_cands,
                },
                kind="product_selection",
            )
            try:
                await update_state_from_turn(
                    state=state, raw_query=payload.query,
                    active_product=None,
                    confirmed_storage=None,
                    confirmed_color=None,
                    pending_clarification="product",
                    pending_clarification_id=_pline_clar_id,
                    pending_reason=_pline_reason,
                    last_turn_kind="product_selection",
                    snapshot_version=int(build.snapshot_version or 0),
                    last_listed_products=_pline_listed,
                    pending_intent="pricing",
                )
                state.active_product_id = None
                state.active_product_name = None
                state.active_brand = None
                state.active_model_family = None
                state.confirmed_variant_sku = None
                state.candidate_variants = list(_pline_cands)
                from services.conversation_state import upsert_state as _upsert_line
                await _upsert_line(state)
            except Exception:
                logger.exception(
                    "assistant.product_line_clarification: state save failed "
                    "for conversation %s", conversation_id,
                )
            yield {"type": "citations", "items": []}
            yield {"type": "final", "response": resp}
            return
    _is_bulk_pricing = (
        IntentKind.PRICING in entities.intents and int(entities.qty or 1) > 1
    )
    if (
        IntentKind.CAPACITY in entities.intents
        and IntentKind.WARRANTY not in entities.intents
        and not _is_bulk_pricing
    ):
        from services.assistant_turn.variant_resolution import (
            color_matches,
            storage_matches,
        )
        from services.context_assembly.deterministic import (
            DeterministicAnswer,
            variant_capacity as det_variant_capacity,
            variant_capacity_and_price as det_variant_capacity_and_price,
        )

        det = None
        cap_product: Optional[Dict[str, Any]] = None
        cap_variant: Optional[Dict[str, Any]] = None
        if primary_product is not None:
            cap_product = primary_product
        elif state.active_product_id:
            try:
                prod_doc = await product_repo.get_by_id(state.active_product_id)
            except Exception:
                prod_doc = None
            if prod_doc:
                cap_product = prod_doc
        if cap_product is None:
            cap_product = await _lookup_product_by_name(
                product_repo,
                entities.product_keywords,
                payload.query,
            )
        if cap_product is not None:
            want_storage = (
                (entities.storage[0] if entities.storage else None)
                or state.confirmed_storage
            )
            want_color = (
                (entities.colors[0] if entities.colors else None)
                or state.confirmed_color
            )
            confirmed_sku = getattr(state, "confirmed_variant_sku", None)
            _new_pick = bool(entities.storage or entities.colors)
            if confirmed_sku and not _new_pick:
                for v in (cap_product.get("variants") or []):
                    if str(v.get("variant_sku") or "") == confirmed_sku:
                        cap_variant = v
                        break
            if cap_variant is None and want_storage:
                exact: Optional[Dict[str, Any]] = None
                loose: Optional[Dict[str, Any]] = None
                for v in (cap_product.get("variants") or []):
                    if not storage_matches(str(v.get("storage") or ""), want_storage):
                        continue
                    if want_color and color_matches(
                        str(v.get("color") or ""), want_color
                    ):
                        exact = v
                        break
                    if loose is None:
                        loose = v
                cap_variant = exact or loose
            asks_color = IntentKind.COLOR in entities.intents
            if IntentKind.PRICING in entities.intents:
                det = await det_variant_capacity_and_price(
                    cap_product,
                    variant=cap_variant,
                    asks_memory=entities.asks_memory,
                    asks_color=asks_color,
                )
            else:
                det = await det_variant_capacity(
                    cap_product,
                    variant=cap_variant,
                    asks_memory=entities.asks_memory,
                    asks_color=asks_color,
                )
        elif cap_product is None and not state.active_product_id:
            det = DeterministicAnswer(
                answer=(
                    "Anh/chị cho em biết sản phẩm cần hỏi dung lượng "
                    "và RAM để em tra đúng thông số trong hệ thống nhé."
                ),
                product_name="",
            )
        if det is not None:
            if det.answer:
                _grounded_supplement.append(det.answer)
            _grounded_state_updates.append({
                "last_turn_kind": "capacity",
                "active_product": (
                    {
                        "id": str(cap_product.get("id") or cap_product.get("_id") or ""),
                        "_id": str(cap_product.get("_id") or ""),
                        "name": cap_product.get("name"),
                        "brand": cap_product.get("brand"),
                        "model_family": cap_product.get("model_family"),
                    }
                    if cap_product is not None else None
                ),
                "confirmed_storage": (
                    entities.storage[0] if entities.storage
                    else state.confirmed_storage
                ),
                "confirmed_color": (
                    entities.colors[0] if entities.colors else state.confirmed_color
                ),
                "confirmed_ram": (
                    (entities.ram[0] if getattr(entities, "ram", None) else None)
                    or state.confirmed_ram
                ),
                "pending_clarification": (
                    det.needs_clarification.get("field")
                    if det.needs_clarification else None
                ),
                "confirmed_variant_sku": (
                    str(cap_variant.get("variant_sku") or "")
                    if cap_variant is not None else None
                ),
            })

    if (
        IntentKind.COLOR in entities.intents
        and IntentKind.CAPACITY not in entities.intents
        and IntentKind.WARRANTY not in entities.intents
        and IntentKind.PRICING not in entities.intents
        and IntentKind.STOCK not in entities.intents
    ):
        from services.context_assembly.deterministic import (
            variant_color as det_variant_color,
        )

        col_product = primary_product
        col_variant = None
        confirmed_sku = getattr(state, "confirmed_variant_sku", None)
        _col_new_pick = bool(entities.storage or entities.colors)
        if col_product is not None and confirmed_sku and not _col_new_pick:
            for v in (col_product.get("variants") or []):
                if str(v.get("variant_sku") or "") == confirmed_sku:
                    col_variant = v
                    break
        if col_product is not None:
            det = await det_variant_color(col_product, variant=col_variant)
            if det is not None:
                if det.answer:
                    _grounded_supplement.append(det.answer)
                _grounded_state_updates.append({
                    "last_turn_kind": "color",
                    "active_product": (
                        {
                            "id": str(col_product.get("id") or ""),
                            "_id": str(col_product.get("_id") or ""),
                            "name": col_product.get("name"),
                            "brand": col_product.get("brand"),
                            "model_family": col_product.get("model_family"),
                        }
                        if col_product is not None else None
                    ),
                    "confirmed_variant_sku": (
                        str(col_variant.get("variant_sku") or "")
                        if col_variant is not None else None
                    ),
                })

    # The variant is already fully confirmed for the pinned product, so
    # a clarification question would only ask the customer to repeat it.
    skip_clarification = (
        variant_resolution.needs_clarification
        and state.active_product_id is not None
        and primary_product is not None
        and str(primary_product.get("id") or primary_product.get("_id") or "")
        == state.active_product_id
        and state.confirmed_storage is not None
        and state.confirmed_color is not None
    )
    if variant_resolution.needs_clarification and (intent_pricing or in_pending_pricing_session) and not skip_clarification and _sel_status != "skipped":
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        _clar_id = uuid.uuid4().hex
        from services.assistant_turn.dialogue import (
            variant_question as _dlg_variant_question,
        )
        clr_resp = AssistantAskResponse(
            answer=_dlg_variant_question(
                field_name=variant_resolution.field_name,
                product_name=variant_resolution.product_name or "",
                candidates=list(variant_resolution.candidates or []),
            ),
            citations=[],
            context_build_id=str(build.id or "clarification"),
            outcome="NEEDS_CLARIFICATION",
            mode=_response_mode(build.mode),
            snapshot_version=int(build.snapshot_version or 0) or 1,
            latency_ms=latency_ms,
            model_used=None,
            warnings=["variant_clarification_needed"],
            needs_clarification=variant_resolution.to_payload(_clar_id),
            conversation_id=conversation_id,
        )
        await update_state_from_turn(
            state=state,
            raw_query=payload.query,
            active_product=primary_product,
            confirmed_storage=(
                entities.storage[0] if entities.storage else state.confirmed_storage
            ),
            confirmed_color=(
                entities.colors[0] if entities.colors else state.confirmed_color
            ),
            confirmed_ram=(
                (entities.ram[0] if getattr(entities, "ram", None) else None)
                or state.confirmed_ram
            ),
            pending_clarification=variant_resolution.field_name,
            pending_clarification_id=_clar_id,
            pending_reason=variant_resolution.reason,
            last_turn_kind="pricing",
            snapshot_version=int(build.snapshot_version or 0),
            pending_intent="pricing",
        )
        message_id = await _persist_message(
            user=user, payload=payload, response=clr_resp,
            conversation_id=conversation_id,
        )
        if message_id:
            clr_resp.message_id = message_id
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": clr_resp}
        return

    if variant_resolution.resolved and (intent_pricing or in_pending_pricing_session):
        from services.context_assembly.deterministic import variant_price
        active_doc = None
        if variant_resolution.product_id:
            try:
                active_doc = await product_repo.get_by_id(
                    variant_resolution.product_id
                )
            except Exception:
                active_doc = None
        quote_qty = int(getattr(entities, "qty", 1) or 1)
        if quote_qty < 1:
            quote_qty = 1
        if quote_qty <= 1 and int(payload.qty or 1) > 1:
            quote_qty = int(payload.qty or 1)
        _qty_confirmed = bool(getattr(entities, "qty_explicit", False)) or (
            followup_resolution.get("qty_override") is not None
        )
        # A quantity the customer already confirmed stays in force until
        # a new turn states a different one.
        if not _qty_confirmed and quote_qty <= 1:
            try:
                _prev_qty = int(getattr(state, "confirmed_qty", None) or 0)
            except (TypeError, ValueError):
                _prev_qty = 0
            if _prev_qty > 1:
                quote_qty = _prev_qty
                _qty_confirmed = True
        det_v = await variant_price(
            active_doc or {"name": variant_resolution.product_name},
            variant_resolution.variant or {},
            qty=quote_qty,
            qty_confirmed=_qty_confirmed,
        )
        if det_v is not None and quote_qty <= 1:
            if det_v.answer:
                _grounded_supplement.append(det_v.answer)
            _grounded_state_updates.append({
                "last_turn_kind": "pricing",
                "active_product": {
                    "id": variant_resolution.product_id,
                    "_id": variant_resolution.product_id,
                    "name": variant_resolution.product_name,
                    "brand": (active_doc or {}).get("brand"),
                    "model_family": (active_doc or {}).get("model_family"),
                    "variant_sku": (variant_resolution.variant or {}).get("variant_sku"),
                },
                "confirmed_storage": (
                    str((variant_resolution.variant or {}).get("storage") or "")
                    or state.confirmed_storage
                ),
                "confirmed_color": (
                    str((variant_resolution.variant or {}).get("color") or "")
                    or state.confirmed_color
                ),
                "confirmed_ram": (
                    str((variant_resolution.variant or {}).get("ram") or "")
                    or state.confirmed_ram
                ),
                "confirmed_variant_sku": str(
                    (variant_resolution.variant or {}).get("variant_sku") or ""
                ) or None,
                "confirmed_qty": int(quote_qty) if _qty_confirmed else None,
            })
            if primary_product is None and variant_resolution.product_id:
                primary_product = {
                    "id": variant_resolution.product_id,
                    "_id": variant_resolution.product_id,
                    "name": variant_resolution.product_name or "",
                    "variants": ((active_doc or {}).get("variants")
                                 or [variant_resolution.variant or {}]),
                }
        if det_v is not None and quote_qty <= 1 and _qty_confirmed:
            await update_state_from_turn(
                state=state,
                raw_query=payload.query,
                active_product={
                    "id": variant_resolution.product_id,
                    "_id": variant_resolution.product_id,
                    "name": variant_resolution.product_name,
                    "brand": (active_doc or {}).get("brand"),
                    "model_family": (active_doc or {}).get("model_family"),
                    "variant_sku": (variant_resolution.variant or {}).get("variant_sku"),
                },
                confirmed_storage=(
                    str((variant_resolution.variant or {}).get("storage") or "")
                    or state.confirmed_storage
                ),
                confirmed_color=(
                    str((variant_resolution.variant or {}).get("color") or "")
                    or state.confirmed_color
                ),
                pending_clarification=None,
                last_turn_kind="pricing",
                snapshot_version=int(build.snapshot_version or 0),
            )
            latency_ms = int((time.perf_counter() - t_start) * 1000)
            single_items: list[AssistantCitation] = []
            _spid = str(det_v.product_id or variant_resolution.product_id or "")
            if _spid:
                single_items.append(AssistantCitation(
                    source_type="product",
                    source_id=_spid,
                    version_no=1,
                ))
            if getattr(det_v, "price_list_id", None):
                try:
                    single_items.append(AssistantCitation(
                        source_type="document",
                        source_id=str(det_v.price_list_id or ""),
                        version_no=int(det_v.price_list_version_no or 1),
                    ))
                except (TypeError, ValueError):
                    pass
            try:
                single_deduped = _dedupe_citations_by_source(
                    [(c, 0.0) for c in single_items]
                )
                single_enriched = await _enrich_citations(
                    single_deduped, context_build_id=build.id,
                )
                single_citations = [
                    c.model_dump(exclude_none=True) for c in single_enriched
                ]
            except Exception:
                single_citations = []
            single_resp = AssistantAskResponse(
                answer=det_v.answer,
                citations=single_citations,
                context_build_id=str(build.id or "deterministic"),
                outcome="OK",
                mode="FALLBACK",
                snapshot_version=int(build.snapshot_version or 0) or 1,
                latency_ms=latency_ms,
                model_used=None,
                warnings=["deterministic_variant_quote"],
                conversation_id=conversation_id,
            )
            message_id = await _persist_message(
                user=user, payload=payload, response=single_resp,
                conversation_id=conversation_id,
            )
            if message_id:
                single_resp.message_id = message_id
            yield {"type": "citations", "items": single_citations}
            yield {"type": "final", "response": single_resp}
            return
        if det_v is not None and quote_qty <= 1:
            pass
        if det_v is not None and quote_qty > 1:
            await update_state_from_turn(
                state=state,
                raw_query=payload.query,
                active_product={
                    "id": variant_resolution.product_id,
                    "_id": variant_resolution.product_id,
                    "name": variant_resolution.product_name,
                    "brand": (active_doc or {}).get("brand"),
                    "model_family": (active_doc or {}).get("model_family"),
                    "variant_sku": (variant_resolution.variant or {}).get("variant_sku"),
                },
                confirmed_storage=(
                    str((variant_resolution.variant or {}).get("storage") or "")
                    or state.confirmed_storage
                ),
                confirmed_color=(
                    str((variant_resolution.variant or {}).get("color") or "")
                    or state.confirmed_color
                ),
                pending_clarification=None,
                last_turn_kind="pricing",
                snapshot_version=int(build.snapshot_version or 0),
                confirmed_qty=int(quote_qty) if _qty_confirmed else None,
            )
            latency_ms = int((time.perf_counter() - t_start) * 1000)
            quote_items: list[AssistantCitation] = []
            pid = str(det_v.product_id or variant_resolution.product_id or "")
            if pid:
                quote_items.append(AssistantCitation(
                    source_type="product",
                    source_id=pid,
                    version_no=1,
                ))
            if getattr(det_v, "price_list_id", None):
                try:
                    quote_items.append(AssistantCitation(
                        source_type="document",
                        source_id=str(det_v.price_list_id or ""),
                        version_no=int(det_v.price_list_version_no or 1),
                    ))
                except (TypeError, ValueError):
                    pass
            try:
                pol_id = getattr(det_v, "discount_policy_id", None)
                quoted_pct = float(getattr(det_v, "discount_percent", 0.0) or 0.0)
                if pol_id and int(quote_qty or 1) > 1 and quoted_pct > 0:
                    pol_vno = getattr(det_v, "discount_policy_version_no", None)
                    if pol_vno is None:
                        for ps in (getattr(build, "policy_snapshots", None) or []):
                            ps_id = ps.get("policy_id") if isinstance(ps, dict) else getattr(ps, "policy_id", None)
                            if str(ps_id or "") == str(pol_id):
                                try:
                                    v = ps.get("version_no") if isinstance(ps, dict) else getattr(ps, "version_no", None)
                                    pol_vno = int(v or 1)
                                except (TypeError, ValueError):
                                    pol_vno = 1
                                break
                    quote_items.append(AssistantCitation(
                        source_type="policy",
                        source_id=str(pol_id),
                        version_no=int(pol_vno or 1),
                    ))
            except Exception:
                pass
            quote_deduped = _dedupe_citations_by_source(
                [(c, 0.0) for c in quote_items]
            )
            quote_citations: list[dict[str, Any]] = []
            try:
                quote_enriched = await _enrich_citations(
                    quote_deduped, context_build_id=build.id,
                )
                quote_citations = [
                    c.model_dump(exclude_none=True) for c in quote_enriched
                ]
            except Exception:
                quote_citations = []
            quote_fields: Dict[str, Any] = {
                "answer": det_v.answer,
                "outcome": "OK",
                "mode": "FALLBACK",
                "model_used": None,
                "warnings": ["deterministic_variant_quote"],
                "corrected_fields": None,
                "usage": {},
            }
            if quote_qty > 1 and active_doc:
                quote_fields = await _synthesize_bulk_quote(
                    payload=payload,
                    build=build,
                    product=active_doc,
                    variant=variant_resolution.variant or {},
                    qty=quote_qty,
                    citations=quote_citations,
                    verified_answer=det_v.answer,
                )
                latency_ms = int((time.perf_counter() - t_start) * 1000)
            quote_usage = quote_fields.get("usage") or {}
            quote_resp = AssistantAskResponse(
                answer=quote_fields["answer"],
                citations=quote_citations,
                context_build_id=str(build.id or "deterministic"),
                outcome=quote_fields["outcome"],
                mode=quote_fields["mode"],
                snapshot_version=int(build.snapshot_version or 0) or 1,
                latency_ms=latency_ms,
                prompt_tokens=quote_usage.get("prompt_tokens"),
                completion_tokens=quote_usage.get("completion_tokens"),
                ttft_ms=quote_usage.get("ttft_ms"),
                model_used=quote_fields["model_used"],
                warnings=quote_fields["warnings"],
                corrected_fields=quote_fields["corrected_fields"],
                conversation_id=conversation_id,
            )
            message_id = await _persist_message(
                user=user, payload=payload, response=quote_resp,
                conversation_id=conversation_id,
            )
            if message_id:
                quote_resp.message_id = message_id
            yield {"type": "citations", "items": quote_citations}
            yield {"type": "final", "response": quote_resp}
            return

    if resolution.product and resolution.brand and not resolution.is_listing:
        from core.database import get_database
        from bson import ObjectId
        from bson.errors import InvalidId
        from services.context_assembly.product_resolver import (
            canonical_brand,
        )
        db = get_database()
        cs = await db["docx_sessions"].find_one({"status": "Current"})
        cs_id = str(cs.get("_id")) if cs else None
        target = resolution.product
        prod = None
        _line_hits: list[dict] = []
        try:
            from services.product_display import base_product_name as _scope_base
            _tbase = _scope_base(target)
        except Exception:
            _tbase = target
        async for p in db["products"].find(
            {"name": {"$regex": re.escape(target), "$options": "i"},
             "current_session_id": cs_id} if cs_id else
            {"name": {"$regex": re.escape(target), "$options": "i"}}
        ):
            if not isinstance(p, dict) or not p.get("name"):
                continue
            # Phone line only: accessories mentioning the line
            # (Dan cuong luc / Op lung iPhone 18) must never enter
            # the ambiguity candidates.
            try:
                from services.context_assembly.deterministic import (
                    _resolve_category_values as _amb_cat_values,
                )
                _amb_phone = await _amb_cat_values("phone") or []
            except Exception:
                _amb_phone = []
            if _amb_phone:
                _amb_cat = str(p.get("category_id") or "")
                if _amb_cat not in [str(_c) for _c in _amb_phone]:
                    continue
            _line_hits.append(p)
            if len(_line_hits) > 6:
                break
        if len(_line_hits) >= 2:
            _amb_ids: set[str] = set()
            _amb_names: list[str] = []
            _amb_by_base: dict[str, dict] = {}
            for _h in _line_hits:
                _hn = str(_h.get("name") or "")
                try:
                    _hb = _scope_base(_hn)
                except Exception:
                    _hb = _hn
                if _hb not in _amb_names:
                    _amb_names.append(_hb)
                try:
                    _hb_key = str(_hb or "").strip().lower()
                except Exception:
                    _hb_key = ""
                if _hb_key and _hb_key not in _amb_by_base:
                    _amb_by_base[_hb_key] = _h
                _amb_ids.add(str(_h.get("_id") or ""))
            try:
                _tbase_n = str(_tbase or "").strip().lower()
            except Exception:
                _tbase_n = ""
            _exact_hit = _amb_by_base.get(_tbase_n) if _tbase_n else None
            if _exact_hit is not None:
                prod = _exact_hit
            elif len(_amb_names) >= 2 or len(_amb_ids) >= 2:
                _amb_id = uuid.uuid4().hex
                _amb_cands: list[dict] = []
                _amb_listed: list[dict] = []
                for _h in _line_hits[:6]:
                    _hpid = str(_h.get("_id") or _h.get("id") or "")
                    _hprices = [
                        float(_v.get("price") or 0)
                        for _v in (_h.get("variants") or [])
                        if isinstance(_v, dict)
                        and isinstance(_v.get("price"), (int, float))
                        and float(_v.get("price") or 0) > 0
                    ]
                    _amb_cands.append({
                        "option_id": _hpid,
                        "product_id": _hpid,
                        "product_name": str(_h.get("name") or ""),
                        "variant_sku": "",
                        "storage": "",
                        "color": "",
                        "price": int(min(_hprices)) if _hprices else None,
                        "stock_qty": None,
                    })
                    _amb_listed.append({"id": _hpid, "name": str(_h.get("name") or "")})
                from services.assistant_turn.dialogue import (
                    product_line_question as _dlg_line_question,
                )
                _amb_resp2 = await _short_answer(
                    _dlg_line_question(_amb_names, subject=f"dòng {target}"),
                    outcome="NEEDS_CLARIFICATION",
                    warnings=["product_line_clarification_needed"],
                    needs_clar={
                        "field": "product",
                        "reason": (
                            f"Tìm thấy {len(_amb_names)} dòng máy khớp "
                            f"“{target}”: {', '.join(_amb_names[:6])}"
                            + ("…" if len(_amb_names) > 6 else "")
                            + ". Anh/chị chọn đúng dòng giúp em nhé."
                        ),
                        "clarification_id": _amb_id,
                        "candidates": _amb_cands,
                    },
                    kind="product_selection",
                )
                try:
                    await update_state_from_turn(
                        state=state, raw_query=payload.query,
                        active_product=None,
                        confirmed_storage=None,
                        confirmed_color=None,
                        pending_clarification="product",
                        pending_clarification_id=_amb_id,
                        pending_reason=(
                            f"Tìm thấy {len(_amb_names)} dòng máy khớp “{target}”."
                        ),
                        last_turn_kind="product_selection",
                        snapshot_version=int(build.snapshot_version or 0),
                        last_listed_products=_amb_listed,
                        pending_intent="pricing",
                    )
                    state.active_product_id = None
                    state.active_product_name = None
                    state.active_brand = None
                    state.active_model_family = None
                    state.confirmed_variant_sku = None
                    state.candidate_variants = list(_amb_cands)
                    from services.conversation_state import upsert_state as _upsert_amb
                    await _upsert_amb(state)
                except Exception:
                    logger.exception(
                        "assistant.product_line_ambiguity: state save failed "
                        "for conversation %s", conversation_id,
                    )
                yield {"type": "citations", "items": []}
                yield {"type": "final", "response": _amb_resp2}
                return
        prod = _line_hits[0] if _line_hits else None
        if prod is not None:
            pid = str(prod.get("_id") or "")
            intent_stock = IntentKind.STOCK in entities.intents
            intent_warranty = IntentKind.WARRANTY in entities.intents
            if intent_stock and intent_warranty:
                det = None
            elif intent_warranty:
                det = await det_product_warranty(pid)
            elif intent_pricing:
                det = await det_product_price(prod)
            else:
                det = None
            if det is not None:
                if det.answer:
                    _grounded_supplement.append(det.answer)
                _grounded_state_updates.append({
                    "last_turn_kind": (
                        "warranty" if intent_warranty else "pricing"
                    ),
                    "active_product": {
                        "id": pid, "_id": pid,
                        "name": prod.get("name"),
                        "brand": prod.get("brand"),
                        "model_family": prod.get("model_family"),
                    },
                    "confirmed_storage": (
                        entities.storage[0] if entities.storage
                        else state.confirmed_storage
                    ),
                    "confirmed_color": (
                        entities.colors[0] if entities.colors
                        else state.confirmed_color
                    ),
                })
                if primary_product is None:
                    primary_product = {
                        "id": pid, "_id": pid,
                        "name": prod.get("name") or "",
                        "variants": prod.get("variants") or [],
                    }

    # A turn that only names a product ("iPhone 18 Pro 256GB") asks
    # nothing specific, so the model would read the whole catalogue
    # F-block and enumerate every product. Ask the customer what they
    # want to know about that product instead.
    _bare_product_turn = (
        not intent_pricing
        and IntentKind.UNKNOWN in entities.intents
        and not list(getattr(entities, "sku_mentions", None) or [])
        and resolution.product is not None
        and not resolution.is_listing
        and not resolution.is_brand_question
        and _sel_status not in ("resolved", "product_resolved", "skipped")
    )
    if _bare_product_turn:
        _bare_name = str(
            (primary_product or {}).get("name") or resolution.product or ""
        )
        _bare_resp = await _short_answer(
            f"Anh/chị muốn hỏi gì về {_bare_name} ạ? "
            "Em có thể tra giá, tồn kho, bảo hành hay thông số cho anh/chị.",
            outcome="NEEDS_CLARIFICATION",
            warnings=["product_turn_needs_intent"],
            needs_clar={
                "field": "intent",
                "reason": (
                    f"Khách chỉ nêu tên sản phẩm {_bare_name} mà chưa nêu "
                    "cần tra thông tin gì."
                ),
            },
            kind="bare_product",
        )
        try:
            # The turn may still have named attributes ("bản 256GB màu
            # Xám"). They are kept only when the product really has
            # them, so the next turn does not have to repeat them.
            from services.assistant_turn.variant_resolution import (
                resolve_turn_attributes as _resolve_attrs,
            )
            _attrs = _resolve_attrs(
                product=primary_product,
                storage_tokens=list(getattr(entities, "storage", None) or []),
                color_tokens=list(getattr(entities, "colors", None) or []),
                confirmed_storage=state.confirmed_storage,
                confirmed_color=state.confirmed_color,
            )
        except Exception:
            logger.exception(
                "assistant.bare_product_turn: attribute validation failed "
                "for conversation %s", conversation_id,
            )
            _attrs = None
        try:
            await update_state_from_turn(
                state=state, raw_query=payload.query,
                active_product=primary_product,
                confirmed_storage=(
                    _attrs.storage if _attrs and _attrs.storage
                    else state.confirmed_storage
                ),
                confirmed_color=(
                    _attrs.color if _attrs and _attrs.color
                    else state.confirmed_color
                ),
                confirmed_variant_sku=(
                    _attrs.variant_sku if _attrs and _attrs.variant_sku
                    else state.confirmed_variant_sku
                ),
                pending_clarification=None,
                last_turn_kind="product_intent",
                snapshot_version=int(build.snapshot_version or 0),
            )
        except Exception:
            logger.exception(
                "assistant.bare_product_turn: state save failed "
                "for conversation %s", conversation_id,
            )
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": _bare_resp}
        return

    if IntentKind.WARRANTY in entities.intents and state.active_product_id and not resolution.product:
        det = await det_product_warranty(state.active_product_id)
        if det is not None and det.product_id:
            if det.answer:
                _grounded_supplement.append(det.answer)
            _grounded_state_updates.append({
                "last_turn_kind": "warranty",
                "active_product": {
                    "id": det.product_id,
                    "_id": det.product_id,
                    "name": det.product_name,
                    "brand": det.brand,
                },
            })

    # A pure warranty question about the product already in the
    # conversation is answered from the Rule Engine facts alone: the
    # model must not read the whole catalogue F-block and enumerate
    # every product's warranty.
    _warranty_only = (
        IntentKind.WARRANTY in entities.intents
        and IntentKind.PRICING not in entities.intents
        and IntentKind.STOCK not in entities.intents
        and IntentKind.CAPACITY not in entities.intents
        and IntentKind.COLOR not in entities.intents
    )
    if _warranty_only:
        _warranty_pid = ""
        _warranty_name = ""
        if primary_product is not None:
            _warranty_pid = str(
                primary_product.get("id") or primary_product.get("_id") or ""
            )
            _warranty_name = str(primary_product.get("name") or "")
        if not _warranty_pid and state.active_product_id:
            _warranty_pid = str(state.active_product_id)
            _warranty_name = str(getattr(state, "active_product_name", None) or "")
        if _warranty_pid:
            _warranty_det = await det_product_warranty(_warranty_pid)
            if (
                _warranty_det is not None
                and _warranty_det.product_id
                and (_warranty_det.answer or "").strip()
            ):
                _warranty_answer = str(_warranty_det.answer).strip()
                _warranty_answer = _label_warranty_variant(
                    _warranty_answer,
                    product_name=str(_warranty_det.product_name or ""),
                    confirmed_variant_sku=str(
                        getattr(state, "confirmed_variant_sku", None) or ""
                    ),
                    variants=list(
                        (primary_product or {}).get("variants") or []
                    ),
                )
                try:
                    await update_state_from_turn(
                        state=state,
                        raw_query=payload.query,
                        active_product={
                            "id": _warranty_det.product_id,
                            "_id": _warranty_det.product_id,
                            "name": _warranty_det.product_name,
                            "brand": _warranty_det.brand,
                        },
                        confirmed_storage=state.confirmed_storage,
                        confirmed_color=state.confirmed_color,
                        pending_clarification=None,
                        last_turn_kind="warranty",
                        snapshot_version=int(build.snapshot_version or 0),
                    )
                except Exception:
                    logger.exception(
                        "assistant.state_save_failed for conversation %s",
                        conversation_id,
                    )
                resp = await _short_answer(
                    _warranty_answer,
                    warnings=["deterministic_warranty"],
                    kind="warranty",
                )
                yield {"type": "citations", "items": []}
                yield {"type": "final", "response": resp}
                return

    # A pure stock question about the product already in the
    # conversation is answered from the catalogue row itself: the
    # confirmed SKU stays the target, so no other product's stock can
    # answer for it.
    _stock_only = (
        IntentKind.STOCK in entities.intents
        and IntentKind.PRICING not in entities.intents
        and IntentKind.WARRANTY not in entities.intents
        and IntentKind.CAPACITY not in entities.intents
        and IntentKind.COLOR not in entities.intents
    )
    if _stock_only:
        from services.context_assembly.deterministic import (
            variant_stock as det_variant_stock,
        )
        _stock_product = primary_product
        if _stock_product is None and state.active_product_id:
            try:
                _stock_doc = await product_repo.get_by_id(state.active_product_id)
            except Exception:
                _stock_doc = None
            if _stock_doc is not None:
                _stock_product = {
                    "id": str(state.active_product_id),
                    "_id": str(state.active_product_id),
                    "name": _stock_doc.get("name") or "",
                    "variants": _stock_doc.get("variants") or [],
                }
        if _stock_product is not None:
            _stock_variant = None
            _stock_sku = str(getattr(state, "confirmed_variant_sku", None) or "")
            if _stock_sku:
                for v in (_stock_product.get("variants") or []):
                    if str(v.get("variant_sku") or "") == _stock_sku:
                        _stock_variant = v
                        break
            if _stock_variant is None and len(_stock_product.get("variants") or []) == 1:
                _stock_variant = (_stock_product.get("variants") or [])[0]
            _stock_det = await det_variant_stock(
                _stock_product, variant=_stock_variant,
            )
            if _stock_det is not None and (_stock_det.answer or "").strip():
                resp = await _short_answer(
                    str(_stock_det.answer).strip(),
                    warnings=["deterministic_stock"],
                    kind="stock",
                )
                try:
                    await update_state_from_turn(
                        state=state,
                        raw_query=payload.query,
                        active_product={
                            "id": _stock_det.product_id,
                            "_id": _stock_det.product_id,
                            "name": _stock_det.product_name,
                        },
                        confirmed_storage=state.confirmed_storage,
                        confirmed_color=state.confirmed_color,
                        pending_clarification=None,
                        last_turn_kind="stock",
                        snapshot_version=int(build.snapshot_version or 0),
                    )
                except Exception:
                    logger.exception(
                        "assistant.state_save_failed for conversation %s",
                        conversation_id,
                    )
                yield {"type": "citations", "items": []}
                yield {"type": "final", "response": resp}
                return

    system_rules, user_content = split_system_and_prompt(build.C)
    if _grounded_state_updates:
        try:
            _merged: dict[str, Any] = {}
            for _u in _grounded_state_updates:
                if isinstance(_u, dict):
                    _merged.update({k: v for k, v in _u.items() if v is not None})
            if _merged:
                await update_state_from_turn(
                    state=state,
                    raw_query=payload.query,
                    active_product=_merged.get("active_product"),
                    confirmed_storage=_merged.get(
                        "confirmed_storage", state.confirmed_storage),
                    confirmed_color=_merged.get(
                        "confirmed_color", state.confirmed_color),
                    pending_clarification=_merged.get(
                        "pending_clarification", state.pending_clarification),
                    last_turn_kind=_merged.get("last_turn_kind", "qa"),
                    snapshot_version=int(build.snapshot_version or 0),
                    pending_brand=_merged.get("pending_brand"),
                    active_brand=_merged.get("active_brand"),
                    budget_min=_merged.get("budget_min"),
                    budget_max=_merged.get("budget_max"),
                    exclude_brand=_merged.get("exclude_brand"),
                    exclude_storage=_merged.get("exclude_storage"),
                    exclude_color=_merged.get("exclude_color"),
                    confirmed_variant_sku=_merged.get("confirmed_variant_sku"),
                    confirmed_ram=_merged.get("confirmed_ram", state.confirmed_ram),
                    pending_qty=_merged.get("pending_qty"),
                    confirmed_qty=_merged.get("confirmed_qty"),
                    last_listed_products=_merged.get("last_listed_products"),
                    pending_accessory=_merged.get("pending_accessory"),
                    compare_pair=_merged.get("compare_pair"),
                )
        except Exception:
            logger.exception(
                "assistant.state_save_failed for conversation %s",
                conversation_id,
            )
    if _grounded_supplement:
        _supplement_text = "\n".join(
            f"[SỰ KIỆN BỔ SUNG — nguồn: session catalogue]\n{t.strip()}"
            for t in _grounded_supplement if t and t.strip()
        ).strip()
        if _supplement_text and user_content:
            user_content = f"{user_content}\n\n{_supplement_text}"
    messages_list: list = []
    if system_rules and system_rules.strip():
        system_rules = f"{system_rules.strip()}\n\n{_tone_instruction(payload.tone)}"
        messages_list.append({"role": "system", "content": system_rules.strip()})
    if user_content and user_content.strip():
        messages_list.append({"role": "user", "content": user_content.strip()})
    _stream_req = LLMRequest(
        messages=messages_list,
        model=None,
        num_predict=600,
        stream=True,
        stop=[
            "<|start_header_id|>",
            "<|eot_id|>",
            "<|end_of_text|>",
            "assistant:",
        ],
    )
    # Dot-2 branch split: A emits verified units early, B gates all
    # deltas until the full validator passes. No silent overwrite.
    # Multi-qty quotes always gate: numbers must validate before display.
    _needs_full_validation = (
        intent_pricing or in_pending_pricing_session
        or int(getattr(entities, "qty", 1) or 1) > 1
        or IntentKind.POLICY in entities.intents
        or IntentKind.WARRANTY in entities.intents
        or IntentKind.STOCK in entities.intents
    )
    from services.streaming_validator import (
        StreamCheckContext as _StreamCheckContext,
        check_unit as _check_unit,
        extract_complete_units as _split_units,
        remainder_negates_prefix as _suffix_negates,
        resolve_stream_final as _resolve_stream_final,
        verified_replacement_for as _verified_replacement_for,
    )
    _stream_f_block = _extract_f_block(build.C or "")
    if _grounded_supplement:
        _sup_text = "\n".join(
            t.strip() for t in _grounded_supplement if t and t.strip()
        ).strip()
        if _sup_text:
            _stream_f_block = f"{_stream_f_block}\n{_sup_text}".strip()
    _stream_pricing = list(getattr(build, "F_pricing_results", []) or [])
    _target_ids: list[str] = []
    try:
        _pid = str((primary_product or {}).get("id") or (primary_product or {}).get("_id") or "")
        if _pid:
            _target_ids = [_pid]
    except Exception:
        _target_ids = []
    _target_skus: list[str] = []
    try:
        if variant_resolution.resolved and (variant_resolution.variant or {}).get("variant_sku"):
            _target_skus = [str((variant_resolution.variant or {}).get("variant_sku") or "")]
    except Exception:
        _target_skus = []
    _stream_ctx = _StreamCheckContext(
        build=build,
        f_block_text=_stream_f_block,
        pricing_results=_stream_pricing,
        target_product_ids=_target_ids,
        target_variant_skus=_target_skus,
    )
    _allow_live_delta = not _needs_full_validation
    _stream_mode = "gated_full" if _needs_full_validation else "verified_delta"
    _streamed_parts: list[str] = []
    _verify_buffer = ""
    _emitted_parts: list[str] = []
    _live_blocked = False
    _stream_start = time.perf_counter()
    _first_delta_ms: int | None = None
    _stream_prompt_tokens: Any = None
    _stream_completion_tokens: Any = None
    _stream_ttft_ms: Any = None
    _stream_model_used: Any = None
    _stream_error: str | None = None
    _stream_truncated: bool = False
    yield {"type": "citations", "items": []}
    yield {
        "type": "stream_meta",
        "mode": _stream_mode,
        "branch": "A" if _allow_live_delta else "B",
    }
    _ollama_done_ms: int | None = None
    async for _ev in llm_gateway.ask_stream(_stream_req):
        assert isinstance(_ev, LLMStreamEvent)
        if _ev.delta:
            _streamed_parts.append(_ev.delta)
            if _allow_live_delta:
                _verify_buffer += _ev.delta
                _units, _verify_buffer = _split_units(_verify_buffer)
                for _i, _u in enumerate(_units):
                    if _live_blocked:
                        _verify_buffer = "".join(_units[_i:]) + _verify_buffer
                        break
                    try:
                        _status, _text, _reason = _check_unit(_u, _stream_ctx)
                    except Exception:
                        _live_blocked = True
                        _verify_buffer = "".join(_units[_i:]) + _verify_buffer
                        break
                    if _status in ("PASS", "CORRECTED") and (_text or "").strip():
                        if _first_delta_ms is None:
                            _first_delta_ms = int(
                                (time.perf_counter() - _stream_start) * 1000
                            )
                        _emitted_parts.append(_text)
                        yield {"type": "delta", "delta": _text}
                    else:
                        _live_blocked = True
                        _verify_buffer = "".join(_units[_i:]) + _verify_buffer
                        break
        if _ev.done:
            _stream_prompt_tokens = _ev.prompt_tokens
            _stream_completion_tokens = _ev.completion_tokens
            _stream_ttft_ms = _ev.ttft_ms
            _stream_model_used = _ev.model_used or llm_gateway.model_label(None)
            _stream_error = _ev.error_class
            _stream_truncated = bool(getattr(_ev, "truncated", False))
            _ollama_done_ms = int((time.perf_counter() - _stream_start) * 1000)
            break
    if _allow_live_delta and (_verify_buffer or "").strip() and _stream_error is None:
        if not _live_blocked:
            try:
                _status, _text, _reason = _check_unit(_verify_buffer, _stream_ctx)
            except Exception:
                _status, _text = "HOLD", ""
            if _status in ("PASS", "CORRECTED") and (_text or "").strip():
                if _first_delta_ms is None:
                    _first_delta_ms = int((time.perf_counter() - _stream_start) * 1000)
                _emitted_parts.append(_text)
                yield {"type": "delta", "delta": _text}
        _verify_buffer = ""
    _emitted_prefix = "".join(_emitted_parts)
    yield {
        "type": "stream_meta",
        "mode": _stream_mode,
        "first_delta_ms": _first_delta_ms,
        "ollama_done_ms": _ollama_done_ms,
        "emitted_chars": len(_emitted_prefix),
    }
    _streamed_answer = "".join(_streamed_parts)
    if _stream_error is not None or _stream_truncated or not _streamed_answer.strip():
        from services.llm_gateway import LLMResult as _LLMResult
        llm_result = _LLMResult(
            ok=False, answer=None,
            prompt_tokens=None, completion_tokens=None, total_tokens=None,
            ttft_ms=_stream_ttft_ms,
            total_latency_ms=int((time.perf_counter() - t_start) * 1000),
            truncated=bool(_stream_truncated),
            model_used=_stream_model_used or llm_gateway.model_label(None),
            error_class=_stream_error or ("truncated" if _stream_truncated else "empty"),
        )
    else:
        from services.llm_gateway import LLMResult as _LLMResult
        _total = None
        if isinstance(_stream_prompt_tokens, int) and isinstance(_stream_completion_tokens, int):
            _total = _stream_prompt_tokens + _stream_completion_tokens
        llm_result = _LLMResult(
            ok=True, answer=_streamed_answer,
            prompt_tokens=_stream_prompt_tokens,
            completion_tokens=_stream_completion_tokens,
            total_tokens=_total,
            ttft_ms=_stream_ttft_ms,
            total_latency_ms=int((time.perf_counter() - t_start) * 1000),
            truncated=False,
            model_used=_stream_model_used or llm_gateway.model_label(None),
            error_class=None,
            raw=None,
        )

    latency_ms = int((time.perf_counter() - t_start) * 1000)
    raw_citations = _build_citations(build.segments)
    deduped = _dedupe_citations_by_source(raw_citations)
    enriched = await _enrich_citations(deduped, context_build_id=build.id)
    citations: list[dict[str, Any]] = [c.model_dump(exclude_none=True) for c in enriched]
    recommended_products = await _async_recommended_products(payload.query)
    yield {"type": "citations", "items": citations}

    if llm_result.ok:
        if _is_template_leak(llm_result.answer or ""):
            logger.warning(
                "[assistant] LLM answer contains chat-template "
                "artifacts (leaked <|...|> or repeated 'assistant' "
                "label). Downgrading to FALLBACK."
            )
            llm_result = type(llm_result)(
                ok=False,
                answer=None,
                prompt_tokens=llm_result.prompt_tokens,
                completion_tokens=llm_result.completion_tokens,
                total_tokens=llm_result.total_tokens,
                ttft_ms=llm_result.ttft_ms,
                total_latency_ms=llm_result.total_latency_ms,
                truncated=llm_result.truncated,
                model_used=llm_result.model_used,
                error_class="template_leak",
            )

        f_block_text = _extract_f_block(build.C)
        if _grounded_supplement:
            _supplement_facts = "\n".join(
                t.strip() for t in _grounded_supplement if t and t.strip()
            ).strip()
            if _supplement_facts:
                f_block_text = f"{f_block_text}\n{_supplement_facts}".strip()
        pricing_results = list(
            getattr(build, "F_pricing_results", []) or []
        )
        validation = validate_answer(
            answer=llm_result.answer or "",
            build=build,
            f_block_text=f_block_text,
            citations=citations,
            llm_outcome="OK",
            pricing_results=pricing_results,
            query=payload.query,
        )
        corrected_fields = _corrections_to_contract_fields(validation.findings)
        if corrected_fields or validation.outcome == "FALLBACK":
            await _audit_validation(
                context_build_id=str(build.id or "unknown"),
                user=user,
                findings=validation.findings,
            )
        _validator_to_contract = {
            "PASSTHROUGH": "OK",
            "CORRECTED": "CORRECTED",
            "FALLBACK": "FALLBACK",
        }
        response_outcome: str = _validator_to_contract.get(
            validation.outcome, validation.outcome
        )
        _final_answer = validation.corrected_answer or ""
        # The validator falls back to the whole F-block, which would
        # dump the entire catalogue. When the turn already resolved a
        # product, only that object's facts are shown.
        _scoped_lines = [
            t.strip() for t in (_grounded_supplement or [])
            if t and str(t).strip()
        ]
        if validation.outcome == "FALLBACK":
            _scoped_facts = await _scoped_fallback_facts(
                f_block_text=f_block_text,
                primary_product=primary_product,
                state=state,
                variant_skus=_target_skus,
                grounded_lines=_scoped_lines,
            )
            if _scoped_facts:
                _final_answer = _scoped_facts
        if not (_final_answer or "").strip():
            _final_answer = (
                "\n".join(_scoped_lines)
                if _scoped_lines else
                "Em chưa có đáp án đã xác minh cho câu hỏi này. "
                "Anh/chị cho em biết cụ thể hơn giúp em tra nhé."
            )
            if response_outcome == "OK":
                response_outcome = "FALLBACK"
        _final_warnings = list(validation.warnings)
        _stream_conflict: str | None = None
        _verified_alternative: str | None = None
        if _emitted_prefix:
            _final_answer, _stream_conflict, _extra = _resolve_stream_final(
                _emitted_prefix,
                validation.outcome,
                validation.corrected_answer or "",
                list(validation.warnings),
            )
            if _stream_conflict != "none":
                response_outcome = "FALLBACK"
                _final_warnings = list(_extra)
                _verified_alternative = _verified_replacement_for(
                    _stream_conflict,
                    validation.outcome,
                    validation.corrected_answer or "",
                )
                # The rejected text stays in the audit log; the bubble
                # only shows the verified answer.
                _final_answer = (
                    _verified_alternative
                    or ("\n".join(_scoped_lines) if _scoped_lines else "")
                    or (
                        "Em chưa có đáp án đã xác minh cho câu hỏi này. "
                        "Anh/chị cho em biết cụ thể hơn giúp em tra nhé."
                    )
                )
                logger.warning(
                    "[assistant] stream conflict %s: kept %d shown chars, "
                    "held validator remainder (outcome=%s).",
                    _stream_conflict, len(_emitted_prefix), validation.outcome,
                )
                try:
                    from repositories.documents import audit_log_repo as _stream_audit_repo
                    await _stream_audit_repo.create({
                        "actor_username": user.get("username", ""),
                        "actor_role": user.get("role", ""),
                        "action": "stream_prefix_conflict",
                        "target_type": "assistant_message",
                        "target_id": str(build.id or "unknown"),
                        "details": {
                            "conflict": _stream_conflict,
                            "shown_prefix": _emitted_prefix,
                            "validator_outcome": validation.outcome,
                            "validator_answer": validation.corrected_answer or "",
                        },
                        "created_at": datetime.utcnow(),
                    })
                except Exception:
                    pass
        ok_resp = AssistantAskResponse(
            answer=_final_answer,
            citations=citations,
            context_build_id=str(build.id or "unknown"),
            outcome=response_outcome,
            mode=_response_mode(build.mode),
            snapshot_version=int(build.snapshot_version or 0) or 1,
            latency_ms=latency_ms,
            prompt_tokens=llm_result.prompt_tokens,
            completion_tokens=llm_result.completion_tokens,
            ttft_ms=llm_result.ttft_ms,
            model_used=llm_result.model_used,
            warnings=_final_warnings,
            recommended_products=recommended_products,
            corrected_fields=corrected_fields,
            conversation_id=conversation_id,
            stream_mode=_stream_mode,
            stream_branch=("A" if _allow_live_delta else "B"),
            first_delta_ms=_first_delta_ms,
            ollama_done_ms=_ollama_done_ms,
            stream_conflict=(_stream_conflict if _stream_conflict not in (None, "none") else None),
            verified_alternative=_verified_alternative,
        )
        message_id = await _persist_message(
            user=user, payload=payload, response=ok_resp,
            conversation_id=conversation_id,
        )
        if message_id:
            ok_resp.message_id = message_id
        await update_state_from_turn(
            state=state,
            raw_query=payload.query,
            active_product=primary_product,
            confirmed_storage=(
                entities.storage[0] if entities.storage else state.confirmed_storage
            ),
            confirmed_color=(
                entities.colors[0] if entities.colors else state.confirmed_color
            ),
            confirmed_ram=(
                (entities.ram[0] if getattr(entities, "ram", None) else None)
                or state.confirmed_ram
            ),
            pending_clarification=None,
            last_turn_kind=(
                "pricing" if intent_pricing
                else "stock" if IntentKind.STOCK in entities.intents
                else "warranty" if IntentKind.WARRANTY in entities.intents
                else "compatibility" if IntentKind.COMPATIBILITY in entities.intents
                else "qa"
            ),
            snapshot_version=int(build.snapshot_version or 0),
            active_brand=resolution.brand,
            budget_min=entities.budget_min,
            budget_max=entities.budget_max,
            exclude_brand=entities.exclude_brand or state.exclude_brand,
            exclude_storage=entities.exclude_storage or state.exclude_storage,
            exclude_color=entities.exclude_color or state.exclude_color,
        )
        yield {"type": "final", "response": ok_resp}
        return

    _scoped_fallback_lines = [
        t.strip() for t in (_grounded_supplement or [])
        if t and str(t).strip()
    ]
    _fallback_answer = _RULE_ENGINE_FALLBACK_BODY
    if _scoped_fallback_lines:
        _fallback_answer = (
            f"{_RULE_ENGINE_FALLBACK_BODY}\n"
            + "\n".join(_scoped_fallback_lines)
        )
    fallback_resp = AssistantAskResponse(
        answer=_fallback_answer,
        citations=citations,
        context_build_id=str(build.id or "unknown"),
        outcome="FALLBACK",
        mode="FALLBACK",
        snapshot_version=int(build.snapshot_version or 0) or 1,
        latency_ms=latency_ms,
        prompt_tokens=llm_result.prompt_tokens,
        completion_tokens=llm_result.completion_tokens,
        ttft_ms=None,
        model_used=llm_result.model_used,
        warnings=[f"llm_unavailable:{llm_result.error_class or 'unknown'}"],
        recommended_products=recommended_products,
        conversation_id=conversation_id,
    )
    fallback_message_id = await _persist_message(
        user=user, payload=payload, response=fallback_resp,
        conversation_id=conversation_id,
    )
    if fallback_message_id:
        fallback_resp.message_id = fallback_message_id
    await update_state_from_turn(
        state=state,
        raw_query=payload.query,
        active_product=primary_product,
        confirmed_storage=(
            entities.storage[0] if entities.storage else state.confirmed_storage
        ),
        confirmed_color=(
            entities.colors[0] if entities.colors else state.confirmed_color
        ),
        confirmed_ram=(
            (entities.ram[0] if getattr(entities, "ram", None) else None)
            or state.confirmed_ram
        ),
        pending_clarification=None,
        last_turn_kind=(
            "pricing" if intent_pricing
            else "stock" if IntentKind.STOCK in entities.intents
            else "qa"
        ),
        snapshot_version=int(build.snapshot_version or 0),
        active_brand=resolution.brand,
        budget_min=entities.budget_min,
        budget_max=entities.budget_max,
    )
    yield {"type": "final", "response": fallback_resp}


@router.post(
    "/ask",
    response_model=AssistantAskResponse,
    dependencies=[Depends(rate_limit_assistant_dep)],
)
async def assistant_ask(
    payload: AssistantAskRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> AssistantAskResponse:
    """Handle POST /assistant/ask and return the assistant answer.

    The JSON endpoint shares the same queue + pipeline as the SSE
    endpoint but collects the events into a single response object.
    Idempotency is honoured here too: if a previous
    ``(user_id, conversation_id, request_id)`` already has an
    assistant message, that row is returned verbatim and a new
    Ollama call is NOT issued.
    """

    queue = get_assistant_queue()
    user_id = str(user.get("id") or user.get("_id") or user.get("username") or "")
    request_id = await _ensure_request_id(payload)
    conversation_id = payload.conversation_id

    existing = await _find_idempotent_message(
        user_id=user_id,
        conversation_id=conversation_id,
        request_id=request_id,
    )
    if existing is not None:
        raw_msg_id = existing.get("id")
        if raw_msg_id is None:
            raw_oid = existing.get("_id")
            raw_msg_id = str(raw_oid) if raw_oid is not None else None
        replayed = AssistantAskResponse(
            answer=existing.get("content") or "",
            citations=existing.get("citations") or [],
            context_build_id=str(existing.get("context_build_id") or "replayed"),
            message_id=raw_msg_id,
            outcome=(existing.get("outcome") or "OK"),
            mode=(existing.get("mode") or "FALLBACK"),
            snapshot_version=int(existing.get("snapshot_version") or 0) or 1,
            latency_ms=int(existing.get("latency_ms") or 0),
            prompt_tokens=existing.get("prompt_tokens"),
            completion_tokens=existing.get("completion_tokens"),
            ttft_ms=existing.get("ttft_ms"),
            model_used=existing.get("model_used"),
            warnings=list(existing.get("warnings") or []),
            corrected_fields=existing.get("corrected_fields") or None,
            conversation_id=(
                existing.get("conversation_id") or conversation_id or ""
            ) or None,
            stream_conflict=existing.get("stream_conflict"),
            verified_alternative=existing.get("verified_alternative"),
        )
        return replayed

    final_response: AssistantAskResponse | None = None
    error_code: str | None = None
    error_message: str | None = None
    client_cancelled = False
    t_start = time.perf_counter()

    async def _upstream():
        nonlocal final_response, error_code, error_message
        async for ev in _run_ask_pipeline(payload=payload, user=user):
            if ev.get("type") == "final":
                final_response = ev["response"]
            elif ev.get("type") == "error":
                error_code = ev.get("code") or "INTERNAL_ERROR"
                error_message = ev.get("message") or "Assistant pipeline failed."
            yield ev

    async for ev in queue.stream(
        user_id=user_id,
        upstream=_upstream,
        receive=request.receive,
    ):
        ev_type = ev.get("type")
        if ev_type == "cancelled":
            client_cancelled = True
            break
        if ev_type == "error":
            code = ev.get("code") or ""
            if code == "ALREADY_RUNNING":
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=ev,
                    headers={"Retry-After": "2"},
                )
            error_code = code or "INTERNAL_ERROR"
            error_message = ev.get("message") or "Assistant pipeline failed."
            continue
        if ev_type in {"queued", "generating", "heartbeat", "done", "meta"}:
            continue
        if ev_type == "final":
            pass

    if error_code == "SNAPSHOT_NOT_BUILT":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=error_message,
        )
    if error_code == "CONTEXT_BUDGET_EXCEEDED":
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=error_message,
        )

    if final_response is None:
        if client_cancelled:
            return AssistantAskResponse(
                answer="",
                citations=[],
                context_build_id="cancelled",
                outcome="FALLBACK",
                mode="FALLBACK",
                snapshot_version=1,
                latency_ms=int((time.perf_counter() - t_start) * 1000),
                warnings=["client_cancelled"],
                conversation_id=conversation_id,
            )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="assistant pipeline returned no final response",
        )
    return final_response


@router.post("/ask/stream")
async def assistant_ask_stream(
    payload: AssistantAskRequest,
    request: Request,
    user: dict = Depends(get_current_user),
    _rl: None = Depends(rate_limit_assistant_dep),
):
    """Stream the /assistant/ask response as Server-Sent Events.

    Contract:

    * Frame 1 is always ``event: meta`` with ``request_id`` +
      ``conversation_id``.
    * Heartbeats ride as SSE comment lines (``: ping\\n\\n``) — they
      keep the connection open without polluting the chat bubble.
    * Exactly one ``final`` on the success path, with the full
      response envelope (``answer``/``status``/``conversation_id``/
      ``message_id``/``request_id``).
    * Infrastructure failures emit ``event: error`` with
      ``request_id``/``code``/``message``/``retryable``; no
      ``final`` follows.
    * Reusing the same ``request_id`` is a no-op: the previously
      persisted assistant message is replayed as ``meta`` + ``final``.
    """
    queue = get_assistant_queue()
    user_id = str(user.get("id") or user.get("_id") or user.get("username") or "")

    request_id = await _ensure_request_id(payload)
    conversation_id = payload.conversation_id

    async def _event_source() -> AsyncIterator[bytes]:
        existing = await _find_idempotent_message(
            user_id=user_id,
            conversation_id=conversation_id,
            request_id=request_id,
        )
        if existing is not None:
            yield await _send_meta(
                request_id=request_id,
                conversation_id=existing.get("conversation_id") or conversation_id,
            )
            raw_msg_id = existing.get("id")
            if raw_msg_id is None:
                raw_oid = existing.get("_id")
                raw_msg_id = str(raw_oid) if raw_oid is not None else None
            replayed: dict[str, Any] = {
                "answer": existing.get("content") or "",
                "status": _status_from_outcome(existing.get("outcome") or "OK"),
                "conversation_id": existing.get("conversation_id"),
                "message_id": raw_msg_id,
                "request_id": request_id,
            }
            for opt in ("outcome", "mode", "warnings", "snapshot_version", "stream_conflict", "verified_alternative"):
                if opt in existing and existing[opt] is not None:
                    replayed[opt] = existing[opt]
            replayed.setdefault("stream_mode", "gated_full")
            replayed.setdefault("stream_branch", "B")
            yield _sse_frame("final", {
                "request_id": request_id,
                "response": replayed,
            })
            return

        meta_sent = False

        async def _upstream():
            nonlocal meta_sent
            async for ev in _run_ask_pipeline(payload=payload, user=user):
                if isinstance(ev, dict) and "request_id" not in ev:
                    ev["request_id"] = request_id
                if not meta_sent:
                    yield {
                        "type": "meta",
                        "request_id": request_id,
                        "conversation_id": conversation_id,
                    }
                    meta_sent = True
                yield ev

        try:
            async for ev in queue.stream(
                user_id=user_id,
                upstream=_upstream,
                receive=request.receive,
            ):
                ev_type = ev.get("type") or "message"

                if ev_type == "cancelled":
                    return

                if ev_type == "heartbeat":
                    yield _SSE_COMMENT_LINE
                    continue

                if ev_type in {"queued", "generating", "done"}:
                    if ev_type == "generating":
                        yield _sse_frame("status", {
                            "request_id": request_id,
                            "phase": "generating",
                        })
                    continue

                if ev_type == "meta":
                    if not meta_sent:
                        yield _sse_frame("meta", {
                            "request_id": request_id,
                            "conversation_id": conversation_id,
                        })
                        meta_sent = True
                    continue

                if ev_type == "citations":
                    yield _sse_frame("citations", {
                        "request_id": request_id,
                        "items": ev.get("items") or [],
                    })
                    continue

                if ev_type == "delta":
                    yield _sse_frame("delta", {
                        "request_id": request_id,
                        "delta": ev.get("delta") or "",
                    })
                    continue

                if ev_type == "final":
                    response = ev.get("response")
                    if response is None:
                        yield _SSE_COMMENT_LINE
                        continue
                    envelope = _response_to_envelope_dict(response)
                    envelope.setdefault("request_id", request_id)
                    envelope.setdefault("status", "OK")
                    envelope.setdefault("done", True)
                    if hasattr(response, "message_id"):
                        envelope.setdefault("message_id", response.message_id)
                    if hasattr(response, "conversation_id"):
                        envelope.setdefault(
                            "conversation_id", response.conversation_id,
                        )
                    yield _sse_frame("final", {
                        "request_id": request_id,
                        "response": envelope,
                    })
                    return

                if ev_type == "error":
                    code = ev.get("code") or "INTERNAL_ERROR"
                    yield _sse_frame("error", {
                        "request_id": request_id,
                        "code": code,
                        "message": _safe_error_message(
                            code, ev.get("message") or "",
                        ),
                        "retryable": _is_retryable(code),
                    })
                    return

                yield _sse_frame(ev_type, {**ev, "request_id": request_id})
        except asyncio.CancelledError:
            return
        except Exception as exc:  # noqa: BLE001
            if not await _client_disconnected(request):
                yield _sse_frame("error", {
                    "request_id": request_id,
                    "code": "INTERNAL_ERROR",
                    "message": "Assistant stream failed unexpectedly.",
                    "retryable": True,
                })

    return StreamingResponse(
        _event_source(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Pragma": "no-cache",
            "Content-Encoding": "identity",
        },
    )


_TEMPLATE_LEAK_TOKENS: tuple = (
    "<|start_header_id|>",
    "<|eot_id|>",
    "<|end_of_text|>",
    "<|begin_of_text|>",
    "<<SYS>>",
    "<</SYS>>",
    "[INST]",
    "[/INST]",
)

# Script layout the model copies out of the source documents instead of
# answering as the assistant. Each marker must start a line (bold and
# heading marks are allowed before it) so a normal sentence mentioning
# "trả lời:" is not caught.
_SCRIPT_LEAK_RE = re.compile(
    r"(?:^|\n)[ \t]*(?:\*{1,3}|#{1,6}[ \t]*)?(?:"
    r"Câu\s*hỏi|"
    r"Đáp|"
    r"Trả\s*lời|"
    r"Khách\s*hàng|"
    r"Chuyên\s*viên|"
    r"Tôi"
    r")[ \t]*[:：]",
    re.IGNORECASE,
)


def _is_template_leak(answer: str) -> bool:
    """True when the LLM answer contains chat-template artifacts.

    Triggers on:
    * any of the template marker tokens above, anywhere in the text
    * a self-made quiz: a numbered list of questions or the handbook
      FAQ questions copied into the reply
    * the literal "assistant" / "user" role label followed by ":"
      appearing on TWO OR MORE distinct lines (the symptom of the
      model continuing to alternate role turns instead of stopping)
    * the response STARTS with the role label (the model re-emitted
      its own role header at the top of the answer instead of
      just answering the question). This is a real failure mode
      of Llama 3.1 when the prompt template is auto-applied to
      a single-string ``prompt`` field; we now use the
      ``messages`` form so this is mostly defensive.
    * the response STARTS with "assistant" — even on a single line
      — because that means the model re-emitted its role label
      as the first word of its reply.
    * the response carries a Vietnamese script marker ("Câu hỏi:",
      "Đáp:", "Trả lời:", "Khách hàng:") — the model copied the
      FAQ/sales-script layout of the source documents instead of
      answering as the assistant.
    """
    if not answer:
        return False
    for tok in _TEMPLATE_LEAK_TOKENS:
        if tok.startswith("<"):
            if re.search(r"(?:^|[\s\n])" + re.escape(tok), answer):
                return True
        else:
            if re.search(r"(?:^|[\s\n])" + re.escape(tok) + r"(?:[\s\n]|$)", answer):
                return True
    if _SCRIPT_LEAK_RE.search(answer):
        return True
    from services.answer_validator import _detect_quiz_generation
    if _detect_quiz_generation(answer) is not None:
        return True
    label_lines = sum(
        1
        for line in answer.splitlines()
        if re.match(r"^\s*(assistant|user)\s*:\s*", line, re.IGNORECASE)
    )
    if label_lines >= 2:
        return True
    if label_lines >= 1 and "\n" in answer:
        first_line = answer.splitlines()[0]
        first_is_role = bool(
            re.match(r"^\s*(assistant|user)\s*:\s*", first_line, re.IGNORECASE)
        )
        if not first_is_role:
            return True
    stripped_lead = answer.lstrip()
    if re.match(
        r"(?i)^(assistant|user)\s*([:：]|\n|$)",
        stripped_lead,
    ):
        return True
    lines = answer.splitlines()
    for idx, line in enumerate(lines[1:], start=1):
        if re.match(r"^\s*(assistant|user)\s*[:：]\s*", line, re.IGNORECASE):
            return True
    return False


def _response_mode(build_mode: str) -> str:
    """Map ``ContextBuild.mode`` onto the assistant-ask contract enum.

    ``ContextBuild`` can be ``NO_DATA`` (nothing could be assembled),
    but that value is not part of the response contract — it would
    fail validation and surface as a 500. No context to serve means
    the answer came from the Rule Engine path, which the contract
    names ``FALLBACK``.
    """
    if build_mode == "NO_DATA":
        return "FALLBACK"
    return build_mode if build_mode in ("FULL_CONTEXT", "DOS_RAG", "FALLBACK") else "FALLBACK"


def _status_from_outcome(outcome: str) -> str:
    """Map a stored ``outcome`` to the FE-facing ``status`` field.

    The FE contract uses ``OK`` for both successful and
    FALLBACK/CORRECTED answers (the FE shows them in green/orange
    but does not block the bubble on a non-OK outcome). Only
    ``NO_DATA`` and ``NEEDS_CLARIFICATION`` deserve a non-OK
    status, so the FE can render them as a separate banner.
    """
    if outcome in ("OK", "CORRECTED", "FALLBACK"):
        return "OK"
    if outcome in ("NEEDS_CLARIFICATION", "NO_DATA"):
        return outcome
    return "OK"


_RETRYABLE_CODES = frozenset({
    "INTERNAL_ERROR",
    "QUEUE_TIMEOUT",
    "CONTEXT_BUDGET_EXCEEDED",
    "LLM_UNAVAILABLE",
})


def _is_retryable(code: str) -> bool:
    return code in _RETRYABLE_CODES


_SAFE_ERROR_MESSAGES = {
    "SNAPSHOT_NOT_BUILT": (
        "Knowledge snapshot chưa sẵn sàng. Vui lòng thử lại sau ít phút."
    ),
    "CONTEXT_BUDGET_EXCEEDED": (
        "Câu hỏi vượt quá ngân sách ngữ cảnh cho phép. "
        "Vui lòng rút gọn hoặc đặt câu hỏi cụ thể hơn."
    ),
    "QUEUE_TIMEOUT": "Hàng đợi trợ lý quá tải, vui lòng thử lại.",
    "LLM_UNAVAILABLE": (
        "Mô hình AI tạm thời không khả dụng. Vui lòng thử lại."
    ),
    "INTERNAL_ERROR": "Đã xảy ra lỗi khi xử lý câu hỏi.",
}


def _safe_error_message(code: str, fallback: str) -> str:
    """Return a user-safe message for the given error code."""
    return _SAFE_ERROR_MESSAGES.get(code, fallback or "Đã xảy ra lỗi.")


async def _client_disconnected(request: Request) -> bool:
    """Best-effort check whether the client has closed the stream."""
    try:
        msg = await asyncio.wait_for(request.receive(), timeout=0.0)
    except asyncio.TimeoutError:
        return False
    except Exception:
        return True
    return bool(msg and msg.get("type") == "http.disconnect")


                              

@router.get(
    "/messages/{message_id}/citations",
    response_model=AssistantCitationsResponse,
)
async def get_message_citations(
    message_id: str,
    user: dict = Depends(get_current_user),
) -> AssistantCitationsResponse:
    """Return the citations attached to a single assistant message.

    Used by the FE CitationPanel so Sales can verify what document /
    product / policy the assistant anchored its answer to. The endpoint
    is read-only and resolves titles + approved_at via lookup so the
    UI does not have to.
    """
    row = await messages_repo.get_by_id(message_id)
    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="message_not_found",
        )
    if not await can_access_message(row, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="not_owner",
        )

    raw_citations = row.get("citations") or []
    citations: list[AssistantCitation] = []
    for c in raw_citations:
        try:
            citations.append(AssistantCitation(
                source_type=c.get("source_type"),  # type: ignore[arg-type]
                source_id=str(c.get("source_id") or ""),
                version_no=int(c.get("version_no") or 0),
                snippet_ref=c.get("snippet_ref"),
                excerpt=c.get("excerpt"),
            ))
        except Exception:
            continue

    enriched = await _enrich_citations(
        citations,
        context_build_id=row.get("context_build_id"),
    )
    return AssistantCitationsResponse(
        message_id=str(row.get("id") or message_id),
        citations=enriched,
    )


                   

@router.post(
    "/messages/{message_id}/feedback",
    response_model=FeedbackResponse,
)
async def submit_message_feedback(
    message_id: str,
    payload: FeedbackRequest,
    user: dict = Depends(get_current_user),
) -> FeedbackResponse:
    """Persist Sales' thumbs-up/down on a single assistant answer.

    A second submission supersedes the first but keeps the prior vote
    in the stored history. Pass ``rating: null`` (or omit it) to clear
    the existing feedback — used by the FE when the user un-clicks a
    thumbs button. The message must be inside the caller's scope:
    Sales rates its own answers, a Sales Manager may also rate their
    team's, System Admin may rate any.
    """
    existing = await messages_repo.get_by_id(message_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="message_not_found",
        )
    if not await can_access_message(existing, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="not_owner",
        )
    try:
        await messages_repo.set_feedback(
            message_id,
            rating=payload.rating,
            comment=payload.comment,
            suggested_answer=payload.suggested_answer,
            reviewer=str(user.get("username") or user.get("id") or ""),
            expected_version=payload.expected_version,
        )
    except ValueError as exc:
        if str(exc).startswith("version_conflict"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="feedback_version_conflict",
            )
        raise
    return FeedbackResponse(ok=True, message_id=str(message_id))


@router.get(
    "/messages/{message_id}/feedback/history",
    response_model=dict,
)
async def message_feedback_history(
    message_id: str,
    user: dict = Depends(get_current_user),
) -> dict:
    """Return the current vote plus version history for one answer."""
    existing = await messages_repo.get_by_id(message_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="message_not_found",
        )
    if not await can_access_message(existing, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="not_owner",
        )
    fb = existing.get("feedback") or {}
    at_value = fb.get("at")
    return {
        "message_id": str(message_id),
        "rating": fb.get("rating"),
        "comment": fb.get("comment"),
        "suggested_answer": fb.get("suggested_answer"),
        "reviewer": fb.get("reviewer"),
        "at": at_value.isoformat() if hasattr(at_value, "isoformat") else at_value,
        "version": int(fb.get("version") or 0),
        "history": fb.get("history") or [],
    }

"""Conversation state service for the assistant.

Tracks per-conversation state across turns so a follow-up like
"bao nhiêu GB?" or "256" can be interpreted in context:

* The product the user is currently asking about
  (active_product_id / active_product_name)
* Candidate variants the bot recently surfaced and the
  user is implicitly choosing from
* The SKUs / variant attributes the user has already confirmed
* The clarifying question the bot is currently waiting on
  (so "512" after "Bạn muốn chọn 256GB hay 512GB?" → 512)
* The active product's brand / family so we can re-route when the
  user switches to a new product line

Stored in the ``assistant_conversations`` collection. One row per
``conversation_id`` (FE-provided UUID). Owner-checked: a row only
returns the state when the caller is the same user that created it
(verified against ``messages.conversation_id`` when the conversation
was opened from a prior ask).

State is intentionally conservative:

* We never store the user's PII beyond ``user_id`` and username.
* We do NOT store assistant answers (those already live in
  ``messages``). The state file is only the per-conversation
  pointer used to interpret the NEXT query.
* Missing or corrupt state is treated as "no state" and the next
  turn falls back to plain extraction — the worst case is the user
  has to re-name the product, never that the system confuses two
  conversations.
"""
from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional

from bson import ObjectId

from repositories.products import product_repo

logger = logging.getLogger(__name__)


COLLECTION = "assistant_conversations"


# ---------------------------------------------------------------------------
# DTOs
# ---------------------------------------------------------------------------


class ConversationState:
    """In-memory mirror of one row in ``assistant_conversations``.

    Kept tiny on purpose — only the fields the resolver needs.
    """

    __slots__ = (
        "conversation_id",
        "user_id",
        "username",
        "active_product_id",
        "active_product_name",
        "active_brand",
        "active_model_family",
        "candidate_variants",
        "confirmed_storage",
        "confirmed_color",
        "confirmed_variant_sku",
        "pending_clarification",
        "pending_brand",
        "budget_min",
        "budget_max",
        "snapshot_version",
        "last_turn_kind",
        "created_at",
        "updated_at",
    )

    def __init__(self) -> None:
        self.conversation_id: str = ""
        self.user_id: str = ""
        self.username: str = ""
        self.active_product_id: Optional[str] = None
        self.active_product_name: Optional[str] = None
        self.active_brand: Optional[str] = None
        self.active_model_family: Optional[str] = None
        # List of dicts: [{"variant_sku": "...", "storage": "256GB",
        #                   "color": "...", "price": ...}, ...]
        # Always carried alongside the active product so a follow-up
        # "512" can be resolved even when the user has not named a
        # new attribute.
        self.candidate_variants: List[Dict[str, Any]] = []
        self.confirmed_storage: Optional[str] = None
        self.confirmed_color: Optional[str] = None
        # The exact SKU the assistant already quoted (e.g.
        # "RN15-6-128-VN"). A follow-up that names no product must
        # answer about this row, not about whatever the retriever
        # ranks first.
        self.confirmed_variant_sku: Optional[str] = None
        # One of: None, "storage", "color", "ram", "variant".
        # When set, the next user reply is interpreted as a choice
        # against the candidate_variants (or against the
        # active product's variant list if candidate_variants is
        # empty).
        self.pending_clarification: Optional[str] = None
        # Brand the assistant asked about but could not resolve yet
        # ("OPPO dòng nào ok nhất?" → ask for the criteria). The next
        # turn keeps this brand so the follow-up stays on topic.
        self.pending_brand: Optional[str] = None
        # Budget the user last stated, in VND. "Có OPPO nào tầm 5 triệu"
        # then "tăng lên tối đa 8 triệu" then "trong mức đó, ưu tiên pin"
        # must all keep the ceiling — the follow-ups name no money of their
        # own, so it would otherwise be lost and turn 3 would list phones
        # far above the agreed limit.
        self.budget_min: Optional[int] = None
        self.budget_max: Optional[int] = None
        self.snapshot_version: int = 0
        # "ask" | "stock" | "warranty" | "compatibility" | "accessory"
        # — what the user was asking about in the previous turn. Used
        # so a follow-up like "còn hàng không?" after a price quote
        # means stock-of-that-variant, not stock-of-the-whole-catalog.
        self.last_turn_kind: Optional[str] = None
        self.created_at: Optional[datetime] = None
        self.updated_at: Optional[datetime] = None

    def to_doc(self) -> Dict[str, Any]:
        return {
            "_id": self.conversation_id,
            "user_id": self.user_id,
            "username": self.username,
            "active_product_id": self.active_product_id,
            "active_product_name": self.active_product_name,
            "active_brand": self.active_brand,
            "active_model_family": self.active_model_family,
            "candidate_variants": list(self.candidate_variants),
            "confirmed_storage": self.confirmed_storage,
            "confirmed_color": self.confirmed_color,
            "confirmed_variant_sku": self.confirmed_variant_sku,
            "pending_clarification": self.pending_clarification,
            "pending_brand": self.pending_brand,
            "budget_min": self.budget_min,
            "budget_max": self.budget_max,
            "snapshot_version": int(self.snapshot_version or 0),
            "last_turn_kind": self.last_turn_kind,
            "created_at": self.created_at or datetime.utcnow(),
            "updated_at": datetime.utcnow(),
        }

    @classmethod
    def from_doc(cls, doc: Dict[str, Any]) -> "ConversationState":
        st = cls()
        st.conversation_id = str(doc.get("_id") or doc.get("conversation_id") or "")
        st.user_id = str(doc.get("user_id") or "")
        st.username = str(doc.get("username") or "")
        st.active_product_id = doc.get("active_product_id")
        st.active_product_name = doc.get("active_product_name")
        st.active_brand = doc.get("active_brand")
        st.active_model_family = doc.get("active_model_family")
        st.candidate_variants = list(doc.get("candidate_variants") or [])
        st.confirmed_storage = doc.get("confirmed_storage")
        st.confirmed_color = doc.get("confirmed_color")
        st.confirmed_variant_sku = doc.get("confirmed_variant_sku")
        st.pending_clarification = doc.get("pending_clarification")
        st.pending_brand = doc.get("pending_brand")
        st.budget_min = doc.get("budget_min")
        st.budget_max = doc.get("budget_max")
        st.snapshot_version = int(doc.get("snapshot_version") or 0)
        st.last_turn_kind = doc.get("last_turn_kind")
        st.created_at = doc.get("created_at")
        st.updated_at = doc.get("updated_at")
        return st


# ---------------------------------------------------------------------------
# Repository helpers
# ---------------------------------------------------------------------------


def _collection():
    from core.database import get_database
    return get_database()[COLLECTION]


async def get_state(conversation_id: str) -> Optional[ConversationState]:
    if not conversation_id:
        return None
    try:
        doc = await _collection().find_one({"_id": conversation_id})
    except Exception as exc:
        logger.warning(
            "conversation_state.get_state: lookup failed for %s (%s)",
            conversation_id, exc,
        )
        return None
    if not doc:
        return None
    return ConversationState.from_doc(doc)


async def ensure_owned(conversation_id: str, user: Dict[str, Any]) -> Optional[ConversationState]:
    """Load state ONLY when the caller is the same user that opened it.

    SALES_MANAGER and SYSTEM_ADMIN may read any conversation so
    trace/audit flows keep working. Everyone else is locked to
    their own row.
    """
    if not conversation_id:
        return None
    st = await get_state(conversation_id)
    if not st:
        return None
    caller_id = str(user.get("id") or user.get("_id") or user.get("username") or "")
    caller_role = str(user.get("role") or "")
    if caller_role in ("SALES_MANAGER", "SYSTEM_ADMIN"):
        return st
    if st.user_id and st.user_id != caller_id:
        logger.warning(
            "conversation_state.ensure_owned: id=%s owned by %s, denied for %s",
            conversation_id, st.user_id, caller_id,
        )
        return None
    return st


async def upsert_state(state: ConversationState) -> None:
    if not state.conversation_id:
        return
    doc = state.to_doc()
    try:
        await _collection().replace_one(
            {"_id": state.conversation_id}, doc, upsert=True
        )
    except Exception as exc:
        logger.warning(
            "conversation_state.upsert_state: write failed for %s (%s)",
            state.conversation_id, exc,
        )


def new_conversation_id() -> str:
    return uuid.uuid4().hex


# ---------------------------------------------------------------------------
# Resolver: turn a follow-up into a fully-resolved (product, variant)
# when conversation state has enough information.
# ---------------------------------------------------------------------------


def _norm_storage(s: Optional[str]) -> str:
    if not s:
        return ""
    s = str(s).strip().upper()
    if s.endswith(("GB", "TB", "MB", "KB")):
        return s
    # bare digit, e.g. "256" -> "256GB" (storage default; RAM is rare
    # without "RAM" / "bộ nhớ" keyword which we filter out below)
    if s.isdigit():
        return f"{s}GB"
    return s


def _storage_variants_match(variant_storage: Optional[str], target: Optional[str]) -> bool:
    """Return True when the user's ``target`` token matches the variant's
    storage label.

    Variant labels in the DB come in two shapes:
      * pure storage: ``"256GB"``, ``"1TB"``
      * RAM/storage combined: ``"12GB/256GB"`` (the bigger number is
        what the user is usually asking about)

    The user, on the other hand, may say:
      * ``"256"`` (bare) → norm → ``"256GB"``
      * ``"256GB"`` (with unit)
      * ``"512"`` (bare) → norm → ``"512GB"`` — must match the
        ``12GB/512GB`` variant even though the string isn't equal
    """
    if not variant_storage or not target:
        return False
    vs = str(variant_storage).strip().upper()
    ts = str(target).strip().upper()
    if not vs or not ts:
        return False
    if vs == ts:
        return True
    # Combined "RAM/STORAGE" — the larger suffix after the slash is
    # what the user is naming.
    if "/" in vs:
        tail = vs.split("/")[-1]
        if tail == ts:
            return True
    # Partial match: variant is a prefix of target or vice versa.
    if ts.endswith(vs) or vs.endswith(ts):
        return True
    return False


def _variants_of_product(product: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for v in product.get("variants") or []:
        if isinstance(v, dict):
            out.append({
                "variant_sku": str(v.get("variant_sku") or ""),
                "storage": str(v.get("storage") or "").strip() or None,
                "color": str(v.get("color") or "").strip() or None,
                "region": str(v.get("region") or "").strip() or None,
                "price": v.get("price"),
                "stock_qty": v.get("stock_qty"),
            })
    return out


#: Heuristic to recognise a RAM mention. Vietnamese "RAM" / "bộ nhớ"
#: / "bộ nhớ trong" is the strong signal; bare digit with a "RAM"
#: lead-word. Without the lead-word a bare digit is treated as
#: storage (the much more common phone attribute).
_RAM_RE = re.compile(
    r"(?i)\b(ram|b[ôo]\s*nh[ớo]|b[ôo]\s*nh[ớo]\s*trong|b[ôo]\s*nh[ớo]\s*ram)\b"
)


def _extract_ram_digits(text: str) -> Optional[str]:
    if not text or not _RAM_RE.search(text):
        return None
    m = re.search(r"\b(\d{1,3})\s*(?:GB|MB)\b", text, re.IGNORECASE)
    if m:
        return f"{m.group(1)}GB"
    m2 = re.search(r"\b(\d{1,3})\b", text)
    if m2:
        return f"{m2.group(1)}GB"
    return None


async def resolve_followup(
    *,
    state: ConversationState,
    raw_query: str,
) -> Dict[str, Any]:
    """Apply conversation state to a follow-up.

    Returns a dict of overrides that the rest of the pipeline can
    merge into the request:

    * ``storage_override`` (str | None) — confirmed storage to use
    * ``color_override`` (str | None) — confirmed color to use
    * ``active_product_id`` (str | None) — to pin the collector
    * ``pending_clarification`` — None if we resolved it, else the
      original field name
    * ``resolved`` (bool) — True when we successfully mapped the
      follow-up to a (product, variant) pair

    The function is a pure best-effort: it never raises, so a
    missing product or an unrecognised bare digit simply returns
    ``resolved=False`` and the caller falls back to plain extraction.
    """
    out: Dict[str, Any] = {
        "storage_override": None,
        "color_override": None,
        "ram_override": None,
        "active_product_id": None,
        "pending_clarification": state.pending_clarification,
        "resolved": False,
    }
    if not state.active_product_id:
        return out
    product = await product_repo.get_by_id(state.active_product_id)
    if not product:
        return out
    variants = _variants_of_product(product)
    if not variants:
        return out
    out["active_product_id"] = state.active_product_id
    if state.active_product_name and not out.get("active_product_name"):
        out["active_product_name"] = state.active_product_name

    # Load last assistant message to use the bot-mentioned variant as
    # the default for follow-ups like "còn hàng không?".
    # (messages are read by the caller; the resolver here only
    # inspects the user's raw_query and the state.)

    text = (raw_query or "").strip()
    if not text:
        return out

    # 1) RAM follow-up — separate from storage.
    ram = _extract_ram_digits(text)
    if ram:
        out["ram_override"] = ram
        out["resolved"] = True
        return out

    # 2) Pending clarification path: the bot asked for storage, color,
    # or variant and the user replies with a single token.
    if state.pending_clarification in ("storage", "variant"):
        # Bare digit  →  storage
        m = re.search(r"\b(\d{1,4})\b", text)
        if m:
            chosen_storage = _norm_storage(m.group(1))
            match = next(
                (
                    v for v in variants
                    if _storage_variants_match(v.get("storage"), chosen_storage)
                ),
                None,
            )
            if match:
                # Use the variant's actual storage label (e.g.
                # "12GB/512GB") so downstream code can match the
                # F-block + R-block rows.
                actual = str(match.get("storage") or "").strip().upper()
                out["storage_override"] = actual
                out["color_override"] = state.confirmed_color
                out["resolved"] = True
                return out
        # "bản đó" / "bản 256" / "đổi sang 256" — only meaningful if
        # a storage token is present.
        m2 = re.search(r"(\d{1,4})\s*(GB|TB|MB)?", text, re.IGNORECASE)
        if m2 and m2.group(2):
            chosen_storage = _norm_storage(m2.group(1) + (m2.group(2) or ""))
            match = next(
                (
                    v for v in variants
                    if _storage_variants_match(v.get("storage"), chosen_storage)
                ),
                None,
            )
            if match:
                actual = str(match.get("storage") or "").strip().upper()
                out["storage_override"] = actual
                out["color_override"] = state.confirmed_color
                out["resolved"] = True
                return out
        # "bản đầu" / "bản đầu tiên" / "bản rẻ nhất" — pick the
        # cheapest variant in the candidate set.
        if re.search(r"(b[ảa]n\s*đầu|đầu\s*tiên|rẻ\s*nhất|thấp\s*nhất)", text, re.IGNORECASE):
            cheapest = min(
                (v for v in variants if isinstance(v.get("price"), (int, float))),
                key=lambda v: float(v.get("price") or 0),
                default=None,
            )
            if cheapest and cheapest.get("storage"):
                out["storage_override"] = _norm_storage(cheapest["storage"])
                out["color_override"] = state.confirmed_color
                out["resolved"] = True
                return out

    # 3) Color follow-up.
    if state.pending_clarification == "color":
        # find any token in the variant list whose color matches the
        # user's reply.
        from services.context_assembly.extractor import _strip_diacritics_local
        target = _strip_diacritics_local(text).lower()
        for v in variants:
            c = (v.get("color") or "").strip().lower()
            if c and _strip_diacritics_local(c) in target:
                out["color_override"] = v.get("color")
                if state.confirmed_storage:
                    out["storage_override"] = state.confirmed_storage
                out["resolved"] = True
                return out

    # 4) No pending clarification: a bare "256" / "512" can still mean
    # storage of the active product (most common conversational move).
    if not state.pending_clarification:
        m = re.fullmatch(r"\s*(\d{1,4})\s*", text)
        if m:
            chosen_storage = _norm_storage(m.group(1))
            match = next(
                (
                    v for v in variants
                    if _storage_variants_match(v.get("storage"), chosen_storage)
                ),
                None,
            )
            if match:
                actual = str(match.get("storage") or "").strip().upper()
                out["storage_override"] = actual
                out["color_override"] = state.confirmed_color
                out["resolved"] = True
                return out

        # fix — "bao nhiêu GB?" / "có mấy dung lượng?" / "có những
        # dung lượng nào?" all ask about the storage variants of the
        # active product. Resolve the follow-up so the pipeline
        # doesn't short-circuit to NO_DATA, and mark the question
        # kind as ``capacity_list`` so the FE / LLM can render an
        # enumeration rather than picking the first variant.
        if re.search(
            r"(bao\s*nhi[êe]u\s*(gb|tb|mb|kb)?|"
            r"dung\s*l[ưu][ợo]ng|"
            r"m[ấa]y\s*(gb|tb|mb)|"
            r"c[óo]\s*(nh[ưu][ững]ng)?\s*dung\s*l[ưu][ợo]ng|"
            r"c[óo]\s*m[ấa]y\s*lo[ạa]i|"
            r"gb\s*n[àa]o|"
            r"storage\s*(g[ìi]|n[àa]o))",
            text,
            re.IGNORECASE,
        ):
            # List mode — do NOT pin a single storage, but signal
            # that the question is about the active product's
            # variant storage. The orchestrator + R-block renderer
            # can then enumerate all distinct storages.
            out["resolved"] = True
            out["storage_override"] = None
            out["capacity_list"] = True
            return out

        # "đổi sang 256" / "chuyển sang 512" / "lấy bản 1TB" / "bản
        # 256GB" / "bản 12GB/256GB" — explicit storage switch when the
        # bot hasn't yet asked for clarification but the user picks a
        # specific variant.
        m_sw = re.search(
            r"(?:đổi\s*sang|chuy[ểe]n\s*sang|l[ấa]y|"
            r"chuy[ểe]n|đ[ổo]i|sang)\s*"
            r"(\d{1,4})\s*(GB|TB|MB)?",
            text,
            re.IGNORECASE,
        )
        if m_sw:
            chosen_storage = _norm_storage(
                m_sw.group(1) + (m_sw.group(2) or "")
            )
            match = next(
                (
                    v for v in variants
                    if _storage_variants_match(v.get("storage"), chosen_storage)
                ),
                None,
            )
            if match:
                actual = str(match.get("storage") or "").strip().upper()
                out["storage_override"] = actual
                out["color_override"] = state.confirmed_color
                out["resolved"] = True
                return out

    return out


# ---------------------------------------------------------------------------
# State update after each turn
# ---------------------------------------------------------------------------


async def update_state_from_turn(
    *,
    state: ConversationState,
    raw_query: str,
    active_product: Optional[Dict[str, Any]],
    confirmed_storage: Optional[str],
    confirmed_color: Optional[str],
    pending_clarification: Optional[str],
    last_turn_kind: Optional[str],
    snapshot_version: int,
    pending_brand: Optional[str] = None,
    active_brand: Optional[str] = None,
    budget_min: Optional[int] = None,
    budget_max: Optional[int] = None,
    confirmed_variant_sku: Optional[str] = None,
) -> ConversationState:
    """Persist the per-turn state into the conversation row."""
    if active_product:
        state.active_product_id = str(
            active_product.get("id") or active_product.get("_id") or ""
        ) or None
        state.active_product_name = active_product.get("name")
        state.active_brand = active_product.get("brand")
        state.active_model_family = active_product.get("model_family")
        variants = _variants_of_product(active_product)
        state.candidate_variants = variants
        # A quoted SKU stays pinned until the user names another
        # product, so a follow-up without a product name resolves to
        # the row that was actually quoted.
        if active_product.get("variant_sku"):
            state.confirmed_variant_sku = str(active_product["variant_sku"])
    elif active_brand is not None:
        # Listing turns ("Có OPPO nào tầm 5 triệu?") never pick a single
        # product, so active_product stays None — but the brand the user
        # asked about must survive so a budget-only follow-up ("tăng lên
        # tối đa 8 triệu") keeps the same brand instead of widening to
        # the whole catalogue.
        state.active_brand = active_brand
    if confirmed_storage is not None:
        state.confirmed_storage = confirmed_storage
    if confirmed_color is not None:
        state.confirmed_color = confirmed_color
    if confirmed_variant_sku is not None:
        state.confirmed_variant_sku = confirmed_variant_sku
    state.pending_clarification = pending_clarification
    if pending_brand is not None:
        state.pending_brand = pending_brand
    if budget_min is not None:
        state.budget_min = budget_min
    if budget_max is not None:
        state.budget_max = budget_max
    state.last_turn_kind = last_turn_kind
    state.snapshot_version = int(snapshot_version or 0)
    state.updated_at = datetime.utcnow()
    await upsert_state(state)
    return state


# ---------------------------------------------------------------------------
# Pre-pricing variant clarification (mục 5)
# ---------------------------------------------------------------------------


@dataclass
class VariantClarification:
    product_id: str
    product_name: str
    variants: List[Dict[str, Any]]


# Local dataclass import shim (kept here so callers don't need to
# import dataclasses — already imported at module top).


@dataclass
class ClarificationNeed:
    """Result of a clarification check. ``needs_clarification=True``
    means the pipeline must NOT call the LLM with a price intent;
    it must short-circuit and return the candidate list to the FE.
    """
    needs_clarification: bool
    product_id: str = ""
    product_name: str = ""
    field: str = ""             # "storage" | "color" | "ram" | "variant"
    reason: str = ""            # human-readable explanation
    candidates: List[Dict[str, Any]] = None  # [{storage, color, price, variant_sku}, ...]

    def __post_init__(self) -> None:
        if self.candidates is None:
            self.candidates = []


def needs_pricing_clarification(
    *,
    product: Optional[Dict[str, Any]],
    storage: List[str],
    color: List[str],
    intent_pricing: bool,
    active_product_id: Optional[str] = None,
) -> ClarificationNeed:
    """Decide whether the current turn is asking for a price WITHOUT
    enough information to pin a single variant.

    * If the user asked about a price AND the product has 0 or 1
      distinct storage values → no clarification (just answer).
    * If the product has multiple distinct storage values AND the
      user did not name one → ask for storage. Surface the
      available values so the FE can render a chooser.
    * If multiple storages are present but the user named one AND
      that storage still has more than one variant (different color
      or different price) → ask for the remaining attribute.
    * If the user named a storage that does NOT exist on this
      product → return a CLARIFICATION with a no-match flag
      (``field='variant'``, ``reason='Không có biến thể này'``)
      instead of silently falling back to the first variant.
    * If the user did NOT ask for a price (stock / warranty / ...)
      → no clarification.
    * When the product is already active from the previous turn
      (active_product_id matches), the user is doing a follow-up
      price confirmation (e.g. "giá 8tr à") — skip storage
      clarification even when storage is unnamed, and return
      the price directly.
    """
    if not intent_pricing or not product:
        return ClarificationNeed(needs_clarification=False)

    # If the product is already the active product from the previous turn,
    # the user is following up on a known product. Don't re-ask for storage
    # if they just want the price. (E.g. "giá 8tr à?" after a previous
    # OPPO quote — don't ask "Anh/chị muốn hỏi giá bản nào?")
    product_id = str(product.get("id") or product.get("_id") or "")
    if active_product_id and active_product_id == product_id:
        # Product is already confirmed; user is asking a follow-up price question.
        # Let the LLM answer directly.
        return ClarificationNeed(needs_clarification=False)

    variants = _variants_of_product(product)
    if not variants:
        return ClarificationNeed(needs_clarification=False)

    storages = sorted({
        (v.get("storage") or "").upper()
        for v in variants
        if v.get("storage") and v.get("storage") != "—"
    })
    colors = sorted({
        (v.get("color") or "").strip()
        for v in variants
        if v.get("color")
    })
    prices = sorted({
        float(v.get("price"))
        for v in variants
        if isinstance(v.get("price"), (int, float)) and float(v.get("price")) > 0
    })

    product_name = str(product.get("name") or "")

    # No storage variation → just answer.
    if len(storages) <= 1:
        return ClarificationNeed(needs_clarification=False)

    # User named a storage that is NOT in the variant set.
    if storage:
        wanted = {s.upper() for s in storage}
        if not (wanted & set(storages)):
            return ClarificationNeed(
                needs_clarification=True,
                product_id=product_id,
                product_name=product_name,
                field="variant",
                reason=(
                    f"Sản phẩm {product_name} không có biến thể "
                    f"{', '.join(sorted(wanted))}. Các dung lượng "
                    f"hiện có: {', '.join(storages)}."
                ),
                candidates=variants,
            )

    # User named a storage that exists.
    if storage:
        chosen = (storage[0] or "").upper()
        same_storage = [
            v for v in variants
            if (v.get("storage") or "").upper() == chosen
        ]
        # Same price across the storage → no need to ask about color.
        same_prices = {
            float(v.get("price"))
            for v in same_storage
            if isinstance(v.get("price"), (int, float)) and float(v.get("price")) > 0
        }
        if len(same_storage) == 1 or len(same_prices) == 1:
            return ClarificationNeed(needs_clarification=False)
        # Multiple colors / prices remain → ask.
        if len({(v.get("color") or "").strip() for v in same_storage}) > 1:
            return ClarificationNeed(
                needs_clarification=True,
                product_id=product_id,
                product_name=product_name,
                field="color",
                reason=(
                    f"Có {len(same_storage)} biến thể {chosen} với màu sắc "
                    f"khác nhau. Anh/chị chọn màu nào?"
                ),
                candidates=same_storage,
            )
        if len(same_prices) > 1:
            return ClarificationNeed(
                needs_clarification=True,
                product_id=product_id,
                product_name=product_name,
                field="variant",
                reason=(
                    f"Có {len(same_storage)} biến thể {chosen} với giá khác "
                    "nhau. Anh/chị cho em biết thêm đặc điểm để chọn đúng "
                    "phiên bản."
                ),
                candidates=same_storage,
            )
        return ClarificationNeed(needs_clarification=False)

    # No storage named and >1 storage exists → ask.
    return ClarificationNeed(
        needs_clarification=True,
        product_id=product_id,
        product_name=product_name,
        field="storage",
        reason=(
            f"{product_name} có {len(storages)} dung lượng: "
            f"{', '.join(storages)}. Anh/chị muốn hỏi giá bản nào?"
        ),
        candidates=variants,
    )


# ---------------------------------------------------------------------------
# Misc helpers
# ---------------------------------------------------------------------------

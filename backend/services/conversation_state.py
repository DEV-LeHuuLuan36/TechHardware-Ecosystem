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
from services.variant_attributes import normalize_attributes, normalize_token

logger = logging.getLogger(__name__)


COLLECTION = "assistant_conversations"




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
        "confirmed_ram",
        "confirmed_variant_sku",
        "pending_clarification",
        "pending_clarification_id",
        "pending_reason",
        "pending_brand",
        "budget_min",
        "budget_max",
        "exclude_brand",
        "exclude_storage",
        "exclude_color",
        "snapshot_version",
        "last_turn_kind",
        "pending_qty",
        "confirmed_qty",
        "pending_intent",
        "last_listed_products",
        "pending_accessory",
        "compare_pair",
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
        self.candidate_variants: List[Dict[str, Any]] = []
        self.confirmed_storage: Optional[str] = None
        self.confirmed_color: Optional[str] = None
        self.confirmed_ram: Optional[str] = None
        self.confirmed_variant_sku: Optional[str] = None
        self.pending_clarification: Optional[str] = None
        self.pending_clarification_id: Optional[str] = None
        self.pending_reason: Optional[str] = None
        self.pending_brand: Optional[str] = None
        self.budget_min: Optional[int] = None
        self.budget_max: Optional[int] = None
        self.exclude_brand: Optional[str] = None
        self.exclude_storage: Optional[str] = None
        self.exclude_color: Optional[str] = None
        self.snapshot_version: int = 0
        self.last_turn_kind: Optional[str] = None
        self.pending_qty: Optional[int] = None
        self.confirmed_qty: Optional[int] = None
        # The business intent the user is still chasing ("pricing",
        # "stock"). It survives a clarification turn so the pending
        # question is answered instead of asked again.
        self.pending_intent: Optional[str] = None
        self.last_listed_products: List[Dict[str, Any]] = []
        self.pending_accessory: Optional[bool] = None
        self.compare_pair: Optional[List[Dict[str, Any]]] = None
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
            "confirmed_ram": self.confirmed_ram,
            "confirmed_variant_sku": self.confirmed_variant_sku,
            "pending_clarification": self.pending_clarification,
            "pending_clarification_id": self.pending_clarification_id,
            "pending_reason": self.pending_reason,
            "pending_brand": self.pending_brand,
            "budget_min": self.budget_min,
            "budget_max": self.budget_max,
            "exclude_brand": self.exclude_brand,
            "exclude_storage": self.exclude_storage,
            "exclude_color": self.exclude_color,
            "snapshot_version": int(self.snapshot_version or 0),
            "last_turn_kind": self.last_turn_kind,
            "pending_qty": self.pending_qty,
            "confirmed_qty": self.confirmed_qty,
            "pending_intent": self.pending_intent,
            "last_listed_products": list(self.last_listed_products or []),
            "pending_accessory": self.pending_accessory,
            "compare_pair": list(self.compare_pair or []) if self.compare_pair else None,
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
        st.confirmed_ram = doc.get("confirmed_ram")
        st.confirmed_variant_sku = doc.get("confirmed_variant_sku")
        st.pending_clarification = doc.get("pending_clarification")
        st.pending_clarification_id = doc.get("pending_clarification_id")
        st.pending_reason = doc.get("pending_reason")
        st.pending_brand = doc.get("pending_brand")
        st.budget_min = doc.get("budget_min")
        st.budget_max = doc.get("budget_max")
        st.exclude_brand = doc.get("exclude_brand")
        st.exclude_storage = doc.get("exclude_storage")
        st.exclude_color = doc.get("exclude_color")
        st.snapshot_version = int(doc.get("snapshot_version") or 0)
        st.last_turn_kind = doc.get("last_turn_kind")
        st.pending_qty = doc.get("pending_qty")
        st.confirmed_qty = doc.get("confirmed_qty")
        st.pending_intent = doc.get("pending_intent")
        st.last_listed_products = list(doc.get("last_listed_products") or [])
        st.pending_accessory = doc.get("pending_accessory")
        st.compare_pair = doc.get("compare_pair")
        st.created_at = doc.get("created_at")
        st.updated_at = doc.get("updated_at")
        return st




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
    """Load state ONLY when the caller may read that conversation.

    SYSTEM_ADMIN may read any conversation so operations/audit flows
    keep working. A SALES_MANAGER may read their own conversations and
    the ones of the accounts that report to them. Everyone else is
    locked to their own row.
    """
    if not conversation_id:
        return None
    st = await get_state(conversation_id)
    if not st:
        return None
    caller_id = str(user.get("id") or user.get("_id") or user.get("username") or "")
    caller_role = str(user.get("role") or "")
    if caller_role == "SYSTEM_ADMIN":
        return st
    if caller_role == "SALES_MANAGER":
        from core.rbac_team import visible_user_ids

        allowed = await visible_user_ids(user)
        if allowed is None or st.user_id in allowed:
            return st
        logger.warning(
            "conversation_state.ensure_owned: id=%s owned by %s, denied for %s",
            conversation_id, st.user_id, caller_id,
        )
        return None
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




def _norm_storage(s: Optional[str]) -> str:
    if not s:
        return ""
    s = str(s).strip().upper()
    if s.endswith(("GB", "TB", "MB", "KB")):
        return s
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
    if "/" in vs:
        tail = vs.split("/")[-1]
        if tail == ts:
            return True
    if ts.endswith(vs) or vs.endswith(ts):
        return True
    return False


def _variants_of_product(product: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for v in product.get("variants") or []:
        if isinstance(v, dict):
            specs = v.get("specs") if isinstance(v.get("specs"), dict) else {}
            attrs = normalize_attributes(
                storage=v.get("storage"),
                color=v.get("color"),
                specs=specs,
            )
            out.append({
                "variant_sku": str(v.get("variant_sku") or ""),
                "storage": str(v.get("storage") or "").strip() or None,
                "color": str(v.get("color") or "").strip() or None,
                "region": str(v.get("region") or "").strip() or None,
                "price": v.get("price"),
                "stock_qty": v.get("stock_qty"),
                "ram": attrs.ram,
                "specs": dict(specs),
            })
    return out


_RAM_RE = re.compile(
    r"(?i)\b(ram|b[ôo]\s*nh[ớo]|b[ôo]\s*nh[ớo]\s*trong|b[ôo]\s*nh[ớo]\s*ram)\b"
)


_QTY_QUOTE_FOLLOWUP_RE = re.compile(
    r"(?:\b\d{1,5}\s*(?:chiếc|cái|bộ|máy|sp)\b|"
    r"\b(?:tính\s*tiền|tính\s*giá|tổng\s*tiền|thành\s*tiền|báo\s*giá)\b)",
    re.IGNORECASE,
)
_EXPLICIT_STORAGE_RE = re.compile(r"\d\s*(?:GB|TB)\b", re.IGNORECASE)


def _extract_ram_digits(text: str) -> Optional[str]:
    """Return the RAM size named in ``text`` (``"12GB"``)."""
    if not text or not _RAM_RE.search(text):
        return None
    m = re.search(r"\b(\d{1,3})\s*(?:GB|MB)\b", text, re.IGNORECASE)
    if m:
        return f"{m.group(1)}GB"
    m2 = re.search(r"\b(\d{1,3})\b", text)
    if m2:
        return f"{m2.group(1)}GB"
    return None


def _ram_variant(
    ram: Optional[str], variants: List[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    """The variant whose RAM matches ``ram``, if the catalogue has one."""
    if not ram:
        return None
    return next(
        (v for v in variants if v.get("ram") == ram),
        None,
    )


_QTY_UNIT_RE = re.compile(
    r"(-?\d{1,4})\s*(chi[eế]c|c[aá]i|b[oộ]|m[aá]y|sp|con)\b",
    re.IGNORECASE,
)
_STORAGE_UNIT_RE = re.compile(r"\b(\d{1,4})\s*(GB|TB|MB)\b", re.IGNORECASE)
_BARE_NUMBER_RE = re.compile(r"(?<![\w.,])(\d{1,4})(?![\w])")
#: A number followed by one of these words counts something other than
#: products ("tối đa 3 câu", "2 dòng"), so it is never a quantity.
_NON_QTY_COUNTER_RE = re.compile(
    r"^\s*(câu|dòng|dong|từ|chữ|ý|phần|mục|bước|lần|đoạn|trang)\b",
    re.IGNORECASE,
)


def _strip_accents(text: str) -> str:
    import unicodedata
    nfkd = unicodedata.normalize("NFKD", str(text or "").lower())
    out = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return out.replace("đ", "d")


def _qty_in_text(text: str) -> Optional[int]:
    """Quantity stated with a unit word ("3 chiếc")."""
    m = _QTY_UNIT_RE.search(text)
    if m is None:
        return None
    try:
        n = int(m.group(1))
    except ValueError:
        return None
    if re.search(r"(?i)\bâm\b", text) and n > 0:
        n = -abs(n)
    return n


def _storage_in_text(text: str) -> Optional[str]:
    """Storage stated with an explicit unit ("512GB")."""
    m = _STORAGE_UNIT_RE.search(text)
    if m is None:
        return None
    return _norm_storage(f"{m.group(1)}{m.group(2)}")


def _bare_number_in_text(text: str) -> Optional[int]:
    """A standalone number that is neither a quantity nor a storage unit."""
    for m in _BARE_NUMBER_RE.finditer(text or ""):
        # "tối đa 3 câu" counts sentences, not products, so the number
        # must not be read as an order quantity.
        if _NON_QTY_COUNTER_RE.match(text[m.end():]):
            continue
        # "mua 20 chiếc" already carries an explicit unit, so the
        # quantity resolver handles it — a bare read would double-count.
        if _QTY_UNIT_RE.match(text[m.start():]):
            continue
        try:
            return int(m.group(1))
        except ValueError:
            return None
    return None


def _color_in_text(text: str, variants: List[Dict[str, Any]]) -> Optional[str]:
    """The variant colour the user named in this turn."""
    target = _strip_accents(text)
    for v in variants:
        c = str(v.get("color") or "").strip()
        if not c:
            continue
        norm = _strip_accents(c)
        if len(norm) < 2:
            continue
        if re.search(rf"(?<![a-z0-9]){re.escape(norm)}(?![a-z0-9])", target):
            return c
    return None


def _storage_variant(
    storage: Optional[str], variants: List[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    if not storage:
        return None
    return next(
        (v for v in variants if _storage_variants_match(v.get("storage"), storage)),
        None,
    )


def _turn_names_another_product(text: str, state: ConversationState) -> bool:
    """True when the turn names a product other than the saved one.

    The saved storage, colour and RAM belong to the active product, so
    a turn that opens a different product must not inherit them. The
    comparison is on the product line: "Samsung Galaxy S26 Ultra
    256GB" after "Samsung Galaxy S26 Ultra" is the same product, while
    "AirPods Pro" after "Samsung Galaxy S26 Ultra" is not.
    """
    saved = state.active_product_name
    if not saved:
        return False
    try:
        from services.context_assembly.product_resolver import (
            canonical_brand,
            resolve_query,
        )
    except Exception:
        return False

    resolution = resolve_query(text)
    named = str(resolution.product or "").strip()
    if not named:
        # No model line was recognised, so the turn cannot be shown to
        # open another product on its own.
        return False

    saved_key = _product_line_key(saved)
    new_key = _product_line_key(named)
    if not saved_key or not new_key:
        return False
    if new_key == saved_key:
        return False
    # A brand the user names explicitly is conclusive even when the
    # model line cannot be compared.
    named_brand = canonical_brand(resolution.brand) or resolution.brand
    saved_brand = canonical_brand(state.active_brand) or state.active_brand
    if named_brand and saved_brand and named_brand != saved_brand:
        return True
    return new_key != saved_key


def _product_line_key(name: Optional[str]) -> str:
    """Normalise a product name for "is this the same product?" checks.

    The brand is dropped: "Galaxy S26 Ultra" and "Samsung Galaxy S26
    Ultra" are the same line, and a turn that omits the brand must
    not look like a topic switch.
    """
    if not name:
        return ""
    from services.context_assembly.product_resolver import product_line_key

    return product_line_key(name)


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

    A turn that names a different product is NOT a follow-up: the
    saved storage, colour and RAM belong to the previous product, so
    carrying them over would price the wrong variant.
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


    text = (raw_query or "").strip()
    if not text:
        return out

    if _turn_names_another_product(text, state):
        # The turn opens a new topic: nothing of the saved variant may
        # follow it, or the new product inherits the old attributes.
        out["active_product_id"] = None
        out["active_product_name"] = None
        out["pending_clarification"] = None
        return out

    ram = _extract_ram_digits(text)
    if ram:
        # A RAM the catalogue does not have must not be stored, but the
        # turn still names a dimension the resolver can report on.
        if _ram_variant(ram, variants) is None:
            ram = None
        else:
            out["ram_override"] = ram
            out["storage_override"] = state.confirmed_storage
            out["color_override"] = state.confirmed_color
            out["resolved"] = True
            return out

    # Facts the user states in THIS turn always win over the saved ones.
    turn_qty = _qty_in_text(text)
    turn_storage = _storage_in_text(text)
    turn_color = _color_in_text(text, variants)
    bare = _bare_number_in_text(text)

    if turn_qty is None and turn_storage is None and bare is not None:
        if state.pending_clarification == "qty":
            turn_qty = bare
        elif state.pending_clarification in ("storage", "variant"):
            turn_storage = _norm_storage(str(bare))
        elif state.confirmed_storage or state.confirmed_variant_sku:
            turn_qty = bare
        else:
            turn_storage = _norm_storage(str(bare))

    if turn_storage is None and turn_qty is None and turn_color is None:
        m_sw = re.search(
            r"(?:đổi\s*sang|chuy[ểe]n\s*sang|l[ấa]y|"
            r"chuy[ểe]n|đ[ổo]i|sang)\s*"
            r"(\d{1,4})\s*(GB|TB|MB)?",
            text,
            re.IGNORECASE,
        )
        if m_sw:
            candidate = _norm_storage(m_sw.group(1) + (m_sw.group(2) or ""))
            if _storage_variant(candidate, variants) is not None:
                turn_storage = candidate

    if turn_storage is not None:
        match = _storage_variant(turn_storage, variants)
        # A storage that is not in the catalogue stays in the raw query so
        # the resolver can report the mismatch instead of guessing.
        turn_storage = turn_storage if match is not None else None

    if turn_qty is not None or turn_storage is not None or turn_color is not None:
        storage = turn_storage
        color = turn_color
        if storage is None:
            storage = state.confirmed_storage
            if color is None:
                color = state.confirmed_color
        else:
            pool = [
                v for v in variants
                if _storage_variants_match(v.get("storage"), storage)
            ]
            if color is None and state.confirmed_color:
                if any(
                    str(v.get("color") or "") == state.confirmed_color
                    for v in pool
                ):
                    color = state.confirmed_color
        out["qty_override"] = turn_qty
        out["storage_override"] = storage
        out["color_override"] = color
        out["ram_override"] = state.confirmed_ram
        out["resolved"] = True
        return out

    if (
        state.confirmed_storage
        and _QTY_QUOTE_FOLLOWUP_RE.search(text)
        and not _EXPLICIT_STORAGE_RE.search(text)
    ):
        out["storage_override"] = state.confirmed_storage
        out["color_override"] = state.confirmed_color
        out["ram_override"] = state.confirmed_ram
        out["resolved"] = True
        return out

    if state.pending_clarification in ("storage", "variant"):
        if re.search(r"(b[ảa]n\s*đầu|đầu\s*tiên|rẻ\s*nhất|thấp\s*nhất)", text, re.IGNORECASE):
            cheapest = min(
                (v for v in variants if isinstance(v.get("price"), (int, float))),
                key=lambda v: float(v.get("price") or 0),
                default=None,
            )
            if cheapest and cheapest.get("storage"):
                out["storage_override"] = _norm_storage(cheapest["storage"])
                out["color_override"] = state.confirmed_color
                out["ram_override"] = state.confirmed_ram
                out["resolved"] = True
                return out

    if not state.pending_clarification:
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
            out["resolved"] = True
            out["storage_override"] = None
            out["capacity_list"] = True
            return out

    return out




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
    exclude_brand: Optional[str] = None,
    exclude_storage: Optional[str] = None,
    exclude_color: Optional[str] = None,
    confirmed_variant_sku: Optional[str] = None,
    confirmed_ram: Optional[str] = None,
    pending_qty: Optional[int] = None,
    confirmed_qty: Optional[int] = None,
    last_listed_products: Optional[List[Dict[str, Any]]] = None,
    pending_accessory: Optional[bool] = None,
    compare_pair: Optional[List[Dict[str, Any]]] = None,
    pending_clarification_id: Optional[str] = None,
    pending_reason: Optional[str] = None,
    pending_intent: Optional[str] = None,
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
        if active_product.get("variant_sku"):
            state.confirmed_variant_sku = str(active_product["variant_sku"])
    elif active_brand is not None:
        state.active_brand = active_brand
    if confirmed_storage is not None:
        state.confirmed_storage = confirmed_storage
    if confirmed_color is not None:
        state.confirmed_color = confirmed_color
    if confirmed_ram is not None:
        state.confirmed_ram = confirmed_ram
    if confirmed_variant_sku is not None:
        state.confirmed_variant_sku = confirmed_variant_sku
    _prev_pending = state.pending_clarification
    state.pending_clarification = pending_clarification
    if pending_reason is not None:
        state.pending_reason = pending_reason
    elif pending_clarification is None:
        state.pending_reason = None
    if pending_clarification_id is not None:
        state.pending_clarification_id = pending_clarification_id
    elif pending_clarification is None:
        state.pending_clarification_id = None
    elif pending_clarification != _prev_pending:
        # Pending field moved on without a fresh id: drop the old one
        # so a later option_id can never match a stale box.
        state.pending_clarification_id = None
        state.pending_reason = None
    if pending_brand is not None:
        state.pending_brand = pending_brand
    if budget_min is not None:
        state.budget_min = budget_min
    if budget_max is not None:
        state.budget_max = budget_max
    for _attr, _val in (
        ("exclude_brand", exclude_brand),
        ("exclude_storage", exclude_storage),
        ("exclude_color", exclude_color),
    ):
        if _val is not None:
            setattr(state, _attr, _val if str(_val).strip() else None)
    if pending_qty is not None:
        state.pending_qty = pending_qty
    if confirmed_qty is not None:
        state.confirmed_qty = confirmed_qty
    # The pending intent only lives while a question is outstanding: a
    # finished turn clears it, so an answered price request never
    # resurrects later.
    if pending_intent is not None:
        state.pending_intent = pending_intent
    elif pending_clarification is None:
        state.pending_intent = None
    if last_listed_products is not None:
        state.last_listed_products = list(last_listed_products)
    if pending_accessory is not None:
        state.pending_accessory = pending_accessory
    if compare_pair is not None:
        state.compare_pair = list(compare_pair)
    state.last_turn_kind = last_turn_kind
    state.snapshot_version = int(snapshot_version or 0)
    state.updated_at = datetime.utcnow()
    await upsert_state(state)
    return state




@dataclass
class VariantClarification:
    product_id: str
    product_name: str
    variants: List[Dict[str, Any]]




@dataclass
class ClarificationNeed:
    """Result of a clarification check. ``needs_clarification=True``
    means the pipeline must NOT call the LLM with a price intent;
    it must short-circuit and return the candidate list to the FE.
    """
    needs_clarification: bool
    product_id: str = ""
    product_name: str = ""
    field: str = ""
    reason: str = ""
    candidates: List[Dict[str, Any]] = None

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

    product_id = str(product.get("id") or product.get("_id") or "")
    if active_product_id and active_product_id == product_id:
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

    if len(storages) <= 1:
        return ClarificationNeed(needs_clarification=False)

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

    if storage:
        chosen = (storage[0] or "").upper()
        same_storage = [
            v for v in variants
            if (v.get("storage") or "").upper() == chosen
        ]
        same_prices = {
            float(v.get("price"))
            for v in same_storage
            if isinstance(v.get("price"), (int, float)) and float(v.get("price")) > 0
        }
        if len(same_storage) == 1 or len(same_prices) == 1:
            return ClarificationNeed(needs_clarification=False)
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



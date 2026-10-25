


from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Set

from repositories.documents import document_version_repo
from repositories.knowledge_snapshots import knowledge_snapshot_repo
from repositories.policies import discount_policy_repo
from repositories.products import product_repo

from services.context_assembly.extractor import Entities
from services.rule_engine import facts as rule_engine_facts
from services.rule_engine.effective_price import (
    effective_price_for_variant,
    load_effective_price_rows,
)

@dataclass
class DocCandidate:
    """One approved DocumentVersion, in raw form."""

    doc_id: str
    version_id: str
    version_no: int
    title: str
    text: str
    #: Position in the snapshot (1-based). Stable across rebuilds so
    #: the LAYOUT stage can restore original order.
    original_order_index: int
    token_count: int

@dataclass
class PolicyVersion:
    """One approved DiscountPolicy version pinned by the snapshot."""

    policy_id: str
    version_no: int
    title: str
    body: str
    original_order_index: int
    token_count: int
    tiers: List[Dict[str, Any]] = field(default_factory=list)
    approved_at: Optional[datetime] = None

@dataclass
class ProductRecord:
    """A product rendered into a single-line R-block entry."""

    product_id: str
    name: str
    sku: str
    brand: str
    category: str
    first_variant_price: Optional[float]
    warranty_official_months: Optional[int]
    warranty_import_months: Optional[int]
    model_family: Optional[str]
                                                                  
    # substitute fabricated specs with the real values from this row.
    # The R-block body also embeds the same ``specs{key=value, ...}``
    # blob (see ``_render_product_record``) so the validator's
                                                                       
    specs: List[Dict[str, Any]] = field(default_factory=list)
    # regression — variants[] holds storage / color / region
                                                                  
                                                             
    # ``specs{...}`` blob AND on this attribute so the validator's
    # both the textual fallback and the structured-attribute path
                      
    variants: List[Dict[str, Any]] = field(default_factory=list)
    body: str = ""
    token_count: int = 0

@dataclass
class CollectionPlan:
    entities: Entities
    snapshot_version: int
    D: List[DocCandidate] = field(default_factory=list)
    P: List[PolicyVersion] = field(default_factory=list)
    R: List[ProductRecord] = field(default_factory=list)
    F: str = ""
    F_token_count: int = 0
    R_token_count: int = 0
    P_token_count: int = 0
    D_token_count: int = 0
                                                                     
    #: the F-block text in :attr:`F`. Carried through ``BuildPlan``
    #: and ``ContextBuild`` so the post-validator can do VND/% matching
    #: against the canonical numbers instead of regex-parsing the text.
    F_pricing_results: List[Any] = field(default_factory=list)

    #: True when ``has_budget`` was set in the query but the budget filter
    #: removed every keyword-matched product (so the R-block is empty even
    #: though the user asked a product question). The validator / prompt
    #: uses this to inject a "no products in that range" message so the LLM
    #: does not hallucinate a product or ask another clarification.
    budget_no_match: bool = False

    @property
    def has_signal(self) -> bool:
        return bool(self.D) or bool(self.P) or bool(self.R)

# ---------------------------------------------------------------------------
# Rendering helpers
# ---------------------------------------------------------------------------

def _warranty_months(warranty: Dict[str, Any], key: str) -> Optional[int]:
    val = warranty.get(key) if isinstance(warranty, dict) else None
    try:
        return int(val) if val is not None else None
    except (TypeError, ValueError):
        return None

def _first_variant_price(product: Dict[str, Any]) -> Optional[float]:
    variants = product.get("variants") or []
    for v in variants:
        if isinstance(v, dict):
            p = v.get("price")
            if p is not None:
                try:
                    return float(p)
                except (TypeError, ValueError):
                    continue
    return None


def _first_effective_price(
    product: Dict[str, Any],
    price_rows: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Optional[float]:
    """Return the price the product's FIRST variant is sold at today.

    Uses the approved, in-window price rows of the current session, so
    the number matches the one the budget filter judged and the F-block
    quotes. Falls back to the variant's stored price when no row covers
    the SKU.
    """
    product_id = str(product.get("id") or product.get("_id") or "") or None
    for v in product.get("variants") or []:
        if not isinstance(v, dict):
            continue
        priced = effective_price_for_variant(
            v, price_rows or {}, product_id=product_id
        )
        if priced.amount is not None and priced.amount > 0:
            return priced.amount
    return _first_variant_price(product)

def _product_in_budget(
    product: Dict[str, Any],
    budget_min: Optional[int],
    budget_max: Optional[int],
    *,
    target_category_id: Optional[str] = None,
    accepted_category_ids: Optional[Set[str]] = None,
    price_rows: Optional[Dict[str, Dict[str, Any]]] = None,
) -> bool:
    """Return True when at least one variant of ``product`` falls within
    the given VND price range.

    ``budget_min`` = floor lower bound (None = no lower bound).
    ``budget_max`` = ceiling upper bound (None = no upper bound).
    ``target_category_id`` = when set, the product MUST also match this
    ``category_id`` (e.g. ``"phone"``) before being considered
    in-budget. Without this gate, a query like "iPhone 18 Pro Max
    giá 2 triệu" would match ``Dán cường lực iPhone 18 Pro``
    (variant 350.000 VND, category ``accessory``) just because
    the name contains "iPhone 18 Pro" and the variant price is
    under 2 triệu. The query is asking for a PHONE under 2 triệu;
    the accessory is not the answer.

    ``accepted_category_ids`` carries the category-collection spellings
    of that slug. Products store the ``categories`` row ``_id``
    (e.g. ``6abf9f8d3d7ad2eadca96727``), so comparing against the bare
    slug rejected every real phone and let the request fall through to a
    hallucinating answer.

    ``price_rows`` holds the approved, in-window price rows of the
    current session. The comparison uses the EFFECTIVE price (promo
    when in window, else list) — the same number the F-block quotes —
    so a product on an active promo is not rejected by the pre-promo
    list price stored on the variant.
    """
    if target_category_id:
        product_cat = str(
            product.get("category_id") or product.get("category") or ""
        ).strip().lower()
        if product_cat and product_cat not in accepted_category_ids:
            return False
    if budget_min is None and budget_max is None:
        return True
    product_id = str(product.get("id") or product.get("_id") or "") or None
    for v in product.get("variants") or []:
        if not isinstance(v, dict):
            continue
        priced = effective_price_for_variant(
            v, price_rows or {}, product_id=product_id
        )
        price = priced.amount
        if price is None or price <= 0:
            continue
        if budget_min is not None and price < budget_min:
            continue
        if budget_max is not None and price > budget_max:
            continue
        return True
    return False


# Phones-only brand / model keyword list used to infer the
# ``target_category_id="phone"`` for the budget filter. When the
# user names one of these explicitly AND gives a price range,
# the budget filter must restrict to ``category_id="phone"`` —
# otherwise accessories (ốp lưng, dán cường lực) that share the
# brand keyword would pass the filter on a phone-shaped query.
_PHONE_BUDGET_KEYWORDS: tuple[str, ...] = (
    # brand:full model line — must contain a digit sequence so
    # generic words like "Pro" / "Max" don't trigger on their own.
    "iphone", "ipad",
    "galaxy s", "galaxy z", "galaxy a",
    "xiaomi ", "redmi", "poco",
    "oppo ", "find x", "reno", "find n", "find",
    "vivo ", "honor ", "huawei ",
    "pixel ",
    # Vietnamese
    "điện thoại", "dien thoai", "smartphone",
)


_ACCESSORY_BUDGET_KEYWORDS: tuple[str, ...] = (
    "ốp", "dán", "sạc", "cáp", "adapter", "tai nghe",
    "airpods", "buds", "bao da", "dây đeo", "ốp lưng",
    "dán cường lực", "dán iphone", "đồ bảo vệ",
    "bao da", "ốp lưng iphone",
)


def _infer_target_category_id(query: str) -> Optional[str]:
    """Return ``"phone"`` when the user query is asking for a phone.

    Used by the budget filter so a query like "iPhone 18 Pro Max
    giá 2 triệu" does not return accessories whose variant price
    happens to be under 2 triệu. Generic brand-only queries
    ("Apple giá 2 triệu") return ``None`` because the user did
    not specify a category and we cannot rule out an accessory.

    When the query explicitly names an accessory category (e.g. "ốp iPhone
    18 Pro dưới 2 triệu"), return ``"accessory"`` so the budget
    filter does NOT exclude the accessory.
    """
    if not query:
        return None
    norm = query.lower()

    # Accessory-first: if the query explicitly names an accessory type,
    # the user is asking about an accessory. Do not filter to "phone".
    for kw in _ACCESSORY_BUDGET_KEYWORDS:
        if kw in norm:
            return None  # let accessory products pass

    for kw in _PHONE_BUDGET_KEYWORDS:
        if kw in norm:
            return "phone"
    return None


def _resolve_variant_sku(
    product: Dict[str, Any],
    *,
    storage: List[str],
    colors: List[str],
) -> Optional[str]:


    if not storage and not colors:
        return None
    storage_norm = [s.strip().upper() for s in storage if s.strip()]
                                                                   
                                                          
    color_norm = [_strip_diacritics(c.strip().lower()) for c in colors if c.strip()]
    color_norm = [c for c in color_norm if c]
    if not storage_norm and not color_norm:
        return None

    candidates: List[Dict[str, Any]] = []
    for v in product.get("variants") or []:
        if not isinstance(v, dict):
            continue
        v_storage = str(v.get("storage") or "").strip().upper()
        v_color = str(v.get("color") or "").strip().lower()
        v_color_norm = _strip_diacritics(v_color)
        storage_ok = not storage_norm or v_storage in storage_norm
        # Colour: if the user gave a colour token, only match when
        # the variant's colour normalises to that token. A colour
        # mismatch does NOT block storage match (see preference
                                                               
        color_ok = (
            not color_norm
            or v_color_norm in color_norm
        )
        if storage_ok and color_ok:
            candidates.append(v)

    # storage-first preference. If exactly one variant
                                                                    
    # alignment. This makes "30 chiec iphone 18 pro 512GB bac" pin
    # to the 512GB variant even if the colour token is unknown.
    storage_only: List[Dict[str, Any]] = []
    for v in product.get("variants") or []:
        if not isinstance(v, dict):
            continue
        v_storage = str(v.get("storage") or "").strip().upper()
        if v_storage in storage_norm:
            storage_only.append(v)
    if len(storage_only) == 1 and storage_norm:
        sku = storage_only[0].get("variant_sku")
        return str(sku) if sku else None

    if not candidates:
        return None
    if len(candidates) == 1:
        sku = candidates[0].get("variant_sku")
        return str(sku) if sku else None

    # Multiple matches. Collapse to one when all candidates share the
    # same positive price; otherwise let the F-block enumerate.
    prices: List[float] = []
    for v in candidates:
        try:
            p = float(v.get("price"))
            if p > 0:
                prices.append(p)
        except (TypeError, ValueError):
            continue
    if len(prices) >= 1 and all(abs(p - prices[0]) < 1e-6 for p in prices):
        # All same positive price → collapse to first matching variant.
        sku = candidates[0].get("variant_sku")
        return str(sku) if sku else None
    return None

def _strip_diacritics(s: str) -> str:


    import unicodedata
    nfkd = unicodedata.normalize("NFKD", s)
    # "đ" (U+0111) has no canonical decomposition, so NFKD leaves it
    # intact and "den" would never match the catalogue colour "Đen".
    out = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return out.replace("đ", "d").replace("Đ", "D")

def _render_product_record(
    product: Dict[str, Any],
    price_rows: Optional[Dict[str, Dict[str, Any]]] = None,
) -> ProductRecord:


    warranty = product.get("warranty") or {}
    specs_list: List[Dict[str, Any]] = product.get("specs") or []
    variants_list: List[Dict[str, Any]] = product.get("variants") or []

    # Render the specs blob: base specs + variant storages.
    # Variant storages are emitted as ``storage='256GB'`` entries so
                                                                 
    blob_parts: list[str] = []
    for sp in specs_list:
        if not isinstance(sp, dict):
            continue
        key = sp.get("key")
        value = sp.get("value")
        if key is None or value is None or value == "":
            continue
        unit = sp.get("unit")
        if unit:
            # bug fix. If ``value`` already ends with the unit
            # (e.g. value="6.3 inch", unit="inch"), naïve concatenation
            # would render ``screen='6.3 inch inch'`` and the
            # validator's normaliser would emit the malformed
            # ``6.3inchinch`` token. Detect that case and skip the
            # duplicate unit. Comparison is case-insensitive and
            # whitespace-tolerant.
            value_str = str(value)
            unit_lower = str(unit).strip().lower()
            value_lower = value_str.strip().lower()
            if value_lower.endswith(unit_lower):
                blob_parts.append(f"{key}='{value_str}'")
            else:
                blob_parts.append(f"{key}='{value_str} {unit}'")
        else:
            blob_parts.append(f"{key}='{value}'")
    # Surface each distinct variant storage into the blob.
    seen_storage: set[str] = set()
    # Variant-level specs (screen / chip / ram / camera / battery) are
    # the product's real specifications — they live on the variant row,
    # so they must reach the prompt or the writer has no facts to use.
    seen_variant_spec: set[str] = set()
    for var in variants_list:
        if not isinstance(var, dict):
            continue
        stor = str(var.get("storage") or "").strip()
        if stor and stor not in seen_storage:
            seen_storage.add(stor)
            blob_parts.append(f"storage='{stor}'")
        for skey, sval in (var.get("specs") or {}).items():
            if sval is None or sval == "":
                continue
            tag = f"{skey}@{stor}" if stor else str(skey)
            if tag in seen_variant_spec:
                continue
            seen_variant_spec.add(tag)
            blob_parts.append(f"{skey}='{sval}'")
    specs_blob = "specs{" + ", ".join(blob_parts) + "}" if blob_parts else ""

    # The R-block quotes the EFFECTIVE price — the same number the
    # budget filter judged and the F-block prices. The variant's stored
    # ``price`` is the pre-promo list price, so quoting it here would
    # show 16.990.000đ for a phone the customer buys at 14.990.000đ.
    effective_price = _first_effective_price(product, price_rows)

    body = (
        f"- {product.get('name','?')} (sku={product.get('sku','?')}, "
        f"brand={product.get('brand','?')}, "
        f"category={product.get('category','?')}, "
        f"family={product.get('model_family','?')}, "
        f"price={effective_price}, "
        f"warranty_chinh_hang={_warranty_months(warranty,'chinh_hang_months')}m, "
        f"warranty_nhap_khau={_warranty_months(warranty,'nhap_khau_months')}m"
        f"{', ' + specs_blob if specs_blob else ''})"
    )
    return ProductRecord(
        product_id=str(product.get("id") or product.get("_id") or ""),
        name=str(product.get("name") or ""),
        sku=str(product.get("sku") or ""),
        brand=str(product.get("brand") or ""),
        category=str(product.get("category") or product.get("category_id") or ""),
        first_variant_price=effective_price,
        warranty_official_months=_warranty_months(warranty, "chinh_hang_months"),
        warranty_import_months=_warranty_months(warranty, "nhap_khau_months"),
        model_family=product.get("model_family"),
        specs=list(specs_list),
        variants=list(variants_list),
        body=body,
        token_count=0,  # filled later by budgeter
    )

def _render_specs_blob(specs: list) -> str:
    """Render a list of ``{key, value, unit}`` specs into a ``specs{...}`` string.

    Empty list → empty string. Values are stringified; ``None``/empty
    values are skipped so the rendered blob is always parseable by
    ``services.answer_validator._parse_specs_from_r_text``.
    """
    if not specs:
        return ""
    parts: list[str] = []
    for sp in specs:
        if not isinstance(sp, dict):
            continue
        key = sp.get("key")
        value = sp.get("value")
        if key is None or value is None or value == "":
            continue
        unit = sp.get("unit")
        if unit:
            parts.append(f"{key}='{value} {unit}'")
        else:
            parts.append(f"{key}='{value}'")
    if not parts:
        return ""
    return "specs{" + ", ".join(parts) + "}"

def _render_policy_record(policy: Dict[str, Any], idx: int) -> PolicyVersion:


    display_title = (
        policy.get("display_title")
        or policy.get("title")
        or "Chính sách chiết khấu"
    )
    body_lines = [f"- {display_title}:"]
    for t in policy.get("tiers", []) or []:
        mn = t.get("min_qty")
        mx = t.get("max_qty")
        pct = t.get("percent")
        if mn is None or pct is None:
            continue
                                                                             
        if mx is None:
            range_label = f"từ {mn} chiếc trở lên"
        else:
            range_label = f"{mn}–{mx} chiếc"
        body_lines.append(
            f"  • {range_label}: {pct:g}%"
        )
    body = "\n".join(body_lines)
    # fix — keep the live tiers + approved_at on the
                                                       
    # ``context_builds.policy_snapshots``. Downstream code MUST NOT
    # re-read ``discount_policies``; this field is the audit-of-record.
    raw_tiers = policy.get("tiers") or []
    tiers_snapshot: List[Dict[str, Any]] = []
    for t in raw_tiers:
        try:
            tiers_snapshot.append({
                "min_qty": t.get("min_qty"),
                "max_qty": t.get("max_qty"),
                "percent": float(t.get("percent") or 0.0),
            })
        except (TypeError, ValueError):
            continue
    approved_at = policy.get("approved_at")
    return PolicyVersion(
        policy_id=str(policy.get("id") or policy.get("_id") or ""),
        version_no=int(policy.get("version_no") or 1),
        title=str(policy.get("title") or ""),
        body=body,
        original_order_index=idx,
        token_count=0,
        tiers=tiers_snapshot,
        approved_at=approved_at if isinstance(approved_at, datetime) else None,
    )

# ---------------------------------------------------------------------------
# Counter shim — budgeter will replace with real counts but collector
                                                                      
# ---------------------------------------------------------------------------

class _CountTokensFn:
    """Tiny callable interface so collectors/tests can inject a counter."""

    def __call__(self, text: str) -> int:  # pragma: no cover - interface
        raise NotImplementedError

# ---------------------------------------------------------------------------
# Public entry: collect(snapshot, entities, count_tokens)
# ---------------------------------------------------------------------------

async def collect(
    *,
    snapshot: Dict[str, Any],
    entities: Entities,
    count_tokens,
    product_keywords_hint: Optional[List[str]] = None,
    current_session_id: Optional[str] = None,
) -> CollectionPlan:
    """Pull D, P, R, and F data from the database for the given entities."""

    plan = CollectionPlan(
        entities=entities,
        snapshot_version=int(snapshot.get("snapshot_version") or 0),
    )

    # ------------------------------------------------------------------
    # D — load each included DocumentVersion by its version_id
    # ------------------------------------------------------------------
    # fix — restrict D to docs whose title is a token-level match
    # against the entity keywords. The previous code pulled ALL 40
    # approved docs into the context regardless of the query, which
    # forced a hard 8000-token D-block on every request and pushed
    # the wire prompt well past OLLAMA_NUM_CTX=16384 (Ollama
    # silently truncated the system rules and the F-block, which is
    # exactly the forbidden failure mode).
    #
    # The rule:
    #   * Always include "Chung" (the global handbook) — it carries
    #     the cross-cutting warranty / compatibility / return rules
    #     that every Sales question may need.
    #   * Include any doc whose title tokens overlap with the
    #     extracted product keywords. Token overlap is
    #     case-insensitive and diacritics-stripped.
    #   * When no keyword matches, fall back to the legacy
    #     "all approved" path so the assistant still surfaces the
    #     full context for completely under-specified questions.
    included_docs = snapshot.get("included_doc_versions") or []
    version_ids: List[str] = [
        str(d.get("version_id") or d.get("id") or "")
        for d in included_docs
    ]
    loaded_versions = []
    for vid in version_ids:
        if not vid:
            continue
        try:
            row = await document_version_repo.get_by_id(vid)
        except Exception:
            row = None
        if row and row.get("status") == "Approved":
            loaded_versions.append(row)

    # Build the title-keyword set from the entities.
    from services.context_assembly.extractor import (
        _strip_diacritics_local as _strip_diacritics_d,
    )
    kw_tokens: set = set()
    for k in entities.product_keywords:
        if k:
            kw_tokens.add(_strip_diacritics_d(k.lower()))
    # Intent-driven title priors: stock / pricing / warranty queries
    # always pull the "Chung" handbook so the LLM can cite the
    # canonical cross-cutting policy.
    include_chung = bool(
        kw_tokens
        or entities.storage
        or any(
            i in entities.intents
            for i in (
                "pricing",
                "warranty",
                "stock",
                "compatibility",
                "accessory",
            )
        )
    )
    # RAM mentions also benefit from the handbook (RAM / bộ nhớ
    # clarification rules live there for some products).
    if any(t in (entities.raw_query or "").lower() for t in ("ram", "bộ nhớ")):
        include_chung = True

    def _title_matches(title: str) -> bool:
        if not title:
            return False
        norm = _strip_diacritics_d(title.lower())
        if not kw_tokens:
            return False
        for kw in kw_tokens:
            if not kw:
                continue
            # Token-level match: keyword must appear as a whole
            # word inside the title. Avoids "i" matching every doc.
            if re.search(rf"(^|\s){re.escape(kw)}(\s|$|[0-9])", norm):
                return True
        return False

    def _is_chung(title: str) -> bool:
        return _strip_diacritics_d((title or "").lower()).strip() == "chung"

    # A policy question ("máy bị lỗi, đổi trả thế nào?") names a
    # product but the answer lives in a POLICY document whose title
    # shares no token with that product ("Đổi trả sản phẩm" vs
    # "Xiaomi Redmi Note 15 Pro"). Title-token matching therefore
    # dropped the very clause the Sales had to cite, and the model
    # answered from a sales script instead. For a warranty/return
    # intent the policy docs are selected by scanning their OWN
    # text for the policy topic — no title is hardcoded.
    policy_intent = any(
        str(getattr(i, "value", i)) == "warranty" for i in entities.intents
    )

    def _fold(text: str) -> str:
        """Lower-case and strip Vietnamese diacritics."""
        folded = "".join(
            c for c in unicodedata.normalize("NFD", text or "")
            if not unicodedata.combining(c)
        )
        return folded.replace("đ", "d").replace("Đ", "D").lower()

    def _policy_topics(raw_query: str) -> list[str]:
        """Policy topics the query actually raises, as plain words."""
        low = _fold(raw_query)
        topics: list[str] = []
        for words in (
            ("doi tra", "tra doi"),          # đổi trả / trả đổi
            ("bao hanh",),                   # bảo hành
            ("may moi", "thu cu"),           # đổi mới / thu cũ
            ("loi",),                       # lỗi
        ):
            for w in words:
                if w in low and w not in topics:
                    topics.append(w)
        return topics

    def _doc_covers_topic(row: dict[str, Any], topics: list[str]) -> bool:
        """True when a SYSTEM-WIDE doc's own text speaks to the topic.

        Only scope-wide policies qualify. A brand-scoped warranty
        ("Bảo hành chính hãng Apple") must not be pulled in for a
        Xiaomi question — brand documents are already selected by
        title match against the named product.
        """
        if not topics:
            return False
        if _fold(str(row.get("scope") or "")) != "toan he thong":
            return False
        blob = _fold(
            f"{row.get('title') or ''}\n{row.get('content_text') or ''}"
        )
        return any(t in blob for t in topics)

    # Compute the topics once: the query does not change per document.
    query_topics = _policy_topics(entities.raw_query or "") if policy_intent else []

    # Build a map version_id -> DocCandidate using the snapshot order.
    filtered_docs: list = []
    for idx, d in enumerate(included_docs, start=1):
        vid = str(d.get("version_id") or d.get("id") or "")
        version_no = int(d.get("version_no") or 0)
        title = str(d.get("title") or "")
        row = next((r for r in loaded_versions if str(r.get("id") or r.get("_id") or "") == vid), None)
        if row is None:
            continue
        if row.get("status") != "Approved":
            continue
        # Decide inclusion. When keywords are present, prefer
        # title-matching docs PLUS the Chung handbook. Otherwise
        # include everything (legacy fallback).
        if kw_tokens:
            keep = _is_chung(title) and include_chung or _title_matches(title)
            if not keep and policy_intent:
                keep = _doc_covers_topic(row, query_topics)
        else:
            keep = True
        if not keep:
            continue
        filtered_docs.append((idx, d, vid, version_no, title, row))

    for idx, d, vid, version_no, title, row in filtered_docs:
        text = str((row or {}).get("content_text") or "")
        token_count = int(d.get("token_count") or count_tokens(text) or 0)
        plan.D.append(DocCandidate(
            doc_id=str(d.get("doc_id") or ""),
            version_id=vid,
            version_no=version_no,
            title=title,
            text=text,
            original_order_index=idx,
            token_count=token_count,
        ))
        plan.D_token_count += token_count

    # fix — if the keyword filter excluded EVERY doc, fall back to
    # the Chung handbook so the F-block has at least the global
    # warranty / return rules to cite. The pre-pricing
    # clarification branch can still ask for storage before pricing
    # when the product has multiple variants.
    if not plan.D and include_chung:
        for idx, d in enumerate(included_docs, start=1):
            vid = str(d.get("version_id") or d.get("id") or "")
            version_no = int(d.get("version_no") or 0)
            title = str(d.get("title") or "")
            if not _is_chung(title):
                continue
            row = next(
                (r for r in loaded_versions if str(r.get("id") or r.get("_id") or "") == vid),
                None,
            )
            if not row or row.get("status") != "Approved":
                continue
            text = str((row or {}).get("content_text") or "")
            token_count = int(d.get("token_count") or count_tokens(text) or 0)
            plan.D.append(DocCandidate(
                doc_id=str(d.get("doc_id") or ""),
                version_id=vid,
                version_no=version_no,
                title=title,
                text=text,
                original_order_index=idx,
                token_count=token_count,
            ))
            plan.D_token_count += token_count
            break

    # ------------------------------------------------------------------
    # P — load each included DiscountPolicy by policy_id (latest version_no
    # in the snapshot). When a snapshot row is missing we fall back to
    # the live Approved set, so the plan stays useful even if a snapshot
    # is slightly stale.
    # ------------------------------------------------------------------
    included_policies = snapshot.get("included_policy_versions") or []
    for idx, p in enumerate(included_policies, start=1):
        pid = str(p.get("policy_id") or "")
        version_no = int(p.get("version_no") or 1)
        if not pid:
            continue
        try:
            row = await discount_policy_repo.get_by_id(pid)
        except Exception:
            row = None
        if not row or row.get("status") != "Approved":
                                               
            actives = await discount_policy_repo.get_active(as_of=_now())
            for cand in actives or []:
                if str(cand.get("id") or cand.get("_id") or "") == pid:
                    row = cand
                    break
        if not row:
            continue
        rec = _render_policy_record(row, idx)
        # Override version_no with the snapshot pin if present.
        if version_no:
            rec.version_no = version_no
        rec.token_count = count_tokens(rec.body)
        plan.P.append(rec)
        plan.P_token_count += rec.token_count

    # If no policy was loaded, leave P empty — F-block still has its own
                                                                       

    # ------------------------------------------------------------------
    # R — load products matching keywords (or all products if none).
    # ------------------------------------------------------------------
    keywords = product_keywords_hint or entities.product_keywords or []
    products: List[Dict[str, Any]] = []
    # Approved, in-window price rows of the current session, loaded once
    # and shared by the budget filter and the R-block renderer so both
    # quote the same number.
    price_rows: Dict[str, Dict[str, Any]] = {}
    if keywords:
        for kw in keywords[:10]:  # hard cap to keep R small
            # Bump per-keyword limit so the active product the user
            # actually named is in the result set. The default 5
            # ordered by ``created_at`` DESC could push Xiaomi 17
            # out of the top 5 when the catalogue has many newer
            # Xiaomi 17 accessories / cases. We need at least one
            # match for the user's literal product name.
            rows, _ = await product_repo.search_and_filter(
                search=kw, limit=20, in_stock_only=False,
                session_filter=("current" if current_session_id else None),
                session_id=current_session_id,
            )
            products.extend(rows)
        # Deduplicate by id.
        seen = set()
        unique = []
        for prod in products:
            pid = str(prod.get("id") or prod.get("_id") or "")
            if pid in seen:
                continue
            seen.add(pid)
            unique.append(prod)
        # fix — when the user mentions a specific product name (e.g.
        # "Xiaomi 17 256GB") via the ``entities.product_keywords``,
        # the named product MUST end up in the R-block. Search ranks
        # the result by ``created_at`` DESC, so the older Xiaomi 17
        # can be pushed out of the top-N by newer Redmi Note / Poco
        # rows. Re-rank so products whose name contains ALL of the
        # extracted keywords come first; only then cap at 15.
        # Local helper — strip "GB"/"TB" suffix so "256GB" and "256"
        # both match the same product record.
        def _strip_storage(k: str) -> str:
            k = (k or "").lower().strip()
            for suf in ("gb", "tb", "mb", "kb"):
                if k.endswith(suf):
                    k = k[: -len(suf)].strip()
                    break
            return k

        norm_kw = [_strip_storage(k) for k in keywords if k]
        norm_kw = [k for k in norm_kw if k]
        norm_kw = [
            k for k in norm_kw
            if k and k not in ("gb", "tb", "mb", "kb", "vnd", "đ", "đồng")
        ]

        def _match_score(p: Dict[str, Any]) -> int:
            name = str(p.get("name") or "").lower()
            # Token-boundary match, not plain substring: "17" must not
            # match "Note 17" as a prefix of a longer word, and the
            # storage token must be a whole word too.
            words = set(re.findall(r"\w+", name))
            hits = 0
            for k in norm_kw:
                if k in words:
                    hits += 2
                elif any(w.startswith(k) for w in words):
                    hits += 1
            return hits

        # Rank with the shared search scorer so the product the user
        # literally named wins. Plain keyword counting ties "Xiaomi 17
        # 256GB" with "Xiaomi Redmi Note 17 Pro 5G 256GB" because both
        # contain the same tokens.
        from services.product_search import (
            _haystack_fields,
            _score_doc,
            tokenize,
        )

        search_tokens = tokenize(entities.raw_query or " ".join(keywords))
        expanded_haystack = " ".join(
            _strip_diacritics(t.lower()) for t in search_tokens.expanded_tokens
        )

        def _rank_key(p: Dict[str, Any]) -> tuple:
            fields = _haystack_fields(p)
            score, _sku, _cap, _col = _score_doc(
                p, search_tokens, expanded_haystack, fields
            )
            return (score, _match_score(p))

        unique.sort(key=_rank_key, reverse=True)
        # The budget filter and the R-block must judge a product by the
        # price the customer actually pays today — the approved,
        # in-window promo of the current session — otherwise a product on
        # an active promo is rejected by its pre-promo list price and the
        # assistant reports "nothing in budget" for products that ARE in
        # budget. The same rows price the F-block, so the filter and the
        # quoted price cannot disagree.
        price_rows = await load_effective_price_rows(
            session_id=current_session_id,
            products=unique,
        )
        # Budget filter: when the query carries a price range, exclude any
        # product whose ALL variant prices fall outside that range.
        # This prevents the LLM from picking a product that contradicts the
        # user's stated budget. Applied AFTER the score sort so a brand-match
        # still outranks a no-match.
        # NOTE: we do NOT apply the budget filter when ``is_followup_budget``
        # is True — "Giá 8tr à?" is a price confirmation, not a budget
        # filter. Skipping the filter here preserves the confirmed active
        # product in R-block for follow-up turns.
        if entities.has_budget and not entities.is_followup_budget:
            target_cat = _infer_target_category_id(
                entities.raw_query if hasattr(entities, "raw_query") else ""
            )
            accepted_cats: Optional[Set[str]] = None
            if target_cat:
                from services.context_assembly.deterministic import (
                    _resolve_category_values,
                )
                accepted_cats = {
                    str(v).strip().lower()
                    for v in await _resolve_category_values(target_cat)
                }
                accepted_cats.add(target_cat.strip().lower())
            budgeted = [
                p for p in unique
                if _product_in_budget(
                    p, entities.budget_min, entities.budget_max,
                    target_category_id=target_cat,
                    accepted_category_ids=accepted_cats,
                    price_rows=price_rows,
                )
            ]
            # If budget filter removes everything, set the
            # ``budget_no_match`` flag AND drop every product from the
            # R-block. Without the drop the LLM would still see the
            # out-of-budget product in the prompt and hallucinate a
            # price for it; the prompt-only "no match" note has proven
            # insufficient (code-based lockdown).
            if budgeted:
                unique = budgeted
            elif not entities.is_followup_budget:
                # Only flag a genuine mismatch when the budget filter is
                # active. For follow-up budget ("Giá 8tr à?") the filter
                # was intentionally skipped; R-block still has the confirmed
                # active product so there is no mismatch.
                plan.budget_no_match = True
                unique = []  # do not pass the out-of-budget products to the LLM
        products = unique[:15]  # final cap
        # No keywords → take first 10 products as a generic catalogue.
        # When a current session id is known, restrict to that session
        # so out-of-session legacy products do not appear in a fresh
        # conversation. When None (legacy/test path), fall back to
        # unfiltered so the catalogue stays useful.
        rows, _ = await product_repo.search_and_filter(
            limit=10,
            session_filter=("current" if current_session_id else None),
            session_id=current_session_id,
        )

    for prod in products:
        rec = _render_product_record(prod, price_rows)
        rec.token_count = count_tokens(rec.body)
        plan.R.append(rec)
        plan.R_token_count += rec.token_count

    # ------------------------------------------------------------------
    # F — facts block. We call render_facts with the products we just
    # loaded; the F-block renderer is pure (no DB), so no risk of
    # double-fetching.
    # ------------------------------------------------------------------
    if plan.R:
        # fix — narrow each build_item to the variant_sku that the
        # query actually asked for. The facts renderer will then price
        # the EXACT variant instead of the first positive price in
        # ``variants[]``. When the query did not mention storage or color,
        # we leave ``variant_sku`` unset and the renderer enumerates
        # all variants in the F-block.
        build_items: List[Dict[str, Any]] = []
        product_map = {
            str(p.get("id") or p.get("_id") or ""): p for p in products
        }
        for r in plan.R:
            item: Dict[str, Any] = {
                "product_id": r.product_id,
                "category": r.category,
            }
            prod = product_map.get(r.product_id)
            if prod:
                sku = _resolve_variant_sku(
                    prod,
                    storage=entities.storage,
                    colors=entities.colors,
                )
                if sku:
                    item["variant_sku"] = sku
            build_items.append(item)
        try:
            rendered = await rule_engine_facts.render_facts_structured(
                products=[_product_to_facts_input(p) for p in products],
                build_items=build_items,
                qty=entities.qty,
                snapshot_version=plan.snapshot_version,
            )
            plan.F = rendered.text
            # fix — also carry the structured PricingResult list
            # so the post-validator can do VND/% matching against the
            # canonical numbers (not regex-parsed text). See
            # ``answer_validator.validate_answer``.
            plan.F_pricing_results = rendered.pricing_results
        except Exception:
            plan.F = ""
            plan.F_pricing_results = []
    plan.F_token_count = count_tokens(plan.F) if plan.F else 0

    return plan

def _product_to_facts_input(product: Dict[str, Any]) -> Dict[str, Any]:


    return {
        "id": str(product.get("id") or product.get("_id") or ""),
        "name": product.get("name"),
        "status": product.get("status"),
        "model_family": product.get("model_family"),
        "accessory_fits": product.get("accessory_fits"),
        "warranty": product.get("warranty"),
        "variants": product.get("variants"),
        "sku": product.get("sku"),
    }

def _now():
    from datetime import datetime
    return datetime.utcnow()

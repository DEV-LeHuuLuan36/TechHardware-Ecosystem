


from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Set

from core.vietnamese import strip_diacritics
from repositories.documents import document_version_repo
from repositories.policies import discount_policy_repo
from repositories.products import product_repo

from services.context_assembly.extractor import Entities
from services.rule_engine import facts as rule_engine_facts
from services.rule_engine.effective_price import (
    effective_price_for_variant,
    load_effective_price_rows,
)

#: ``(category_id, folded_name)`` pairs, cached for the process lifetime.
_CATEGORY_LOOKUP: Optional[List[tuple[str, str]]] = None


@dataclass
class DocCandidate:
    """One approved DocumentVersion, in raw form."""

    doc_id: str
    version_id: str
    version_no: int
    title: str
    text: str
    original_order_index: int
    token_count: int


#: The handbook documents carry a "Câu hỏi thường gặp" section written
#: as "Hỏi: ... / Đáp: ...". A small LLM reads that as a template to
#: complete and answers the customer with a self-made quiz. The section
#: is therefore labelled as internal material before it reaches the
#: prompt, and the "Hỏi:/Đáp:" markers are dropped so the shape of a
#: question list no longer survives.
_HANDBOOK_MARKER = (
    "[TÀI LIỆU HƯỚNG DẪN NỘI BỘ - KHÔNG PHẢI CÂU HỎI CỦA KHÁCH HÀNG]"
)
_FAQ_SECTION_RE = re.compile(
    r"(?P<header>Câu\s*hỏi\s*thường\s*gặp)\s*\n(?P<body>.*?)"
    r"(?=\n\s*(?:Kịch\s*bản|Xử\s*lý\s*phản\s*đối|Hướng\s*dẫn\s*sử\s*dụng\s*và\s*bảo\s*quản)\b)",
    re.IGNORECASE | re.DOTALL,
)
_QA_LINE_RE = re.compile(r"^\s*(?:Hỏi|Đáp)\s*:\s*", re.IGNORECASE | re.MULTILINE)


def _label_handbook_faq(text: str) -> str:
    """Mark the FAQ section of a handbook doc as internal material."""
    if not text:
        return text

    def _rewrite(m: "re.Match") -> str:
        body = _QA_LINE_RE.sub("- ", m.group("body")).strip()
        return f"{_HANDBOOK_MARKER}\n{m.group('header')}\n{body}\n"

    out = _FAQ_SECTION_RE.sub(_rewrite, text)
    if out == text:
        # The doc has a FAQ section without a following anchor heading.
        out = re.sub(
            r"^(\s*Câu\s*hỏi\s*thường\s*gặp\s*)$",
            lambda m: f"{_HANDBOOK_MARKER}\n{m.group(1)}",
            text,
            count=1,
            flags=re.IGNORECASE | re.MULTILINE,
        )
    return out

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
                                                                  
                                                                       
    specs: List[Dict[str, Any]] = field(default_factory=list)
                                                                  
                                                             
                      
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
                                                                     
    F_pricing_results: List[Any] = field(default_factory=list)

    budget_no_match: bool = False

    @property
    def has_signal(self) -> bool:
        return bool(self.D) or bool(self.P) or bool(self.R)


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


_PHONE_BUDGET_KEYWORDS: tuple[str, ...] = (
    "iphone", "ipad",
    "galaxy s", "galaxy z", "galaxy a",
    "xiaomi ", "redmi", "poco",
    "oppo ", "find x", "reno", "find n", "find",
    "vivo ", "honor ", "huawei ",
    "pixel ",
    "điện thoại", "dien thoai", "smartphone",
    # A bare "máy" in a budget query means the phone category: the
    # customer asks "có máy nào dưới 5 triệu" about handsets, not
    # about the cheapest charger in the catalogue.
    "máy nào", "may nao", "máy gì", "may gi",
    "máy nào chơi", "con nào", "con gi",
)


_ACCESSORY_BUDGET_KEYWORDS: tuple[str, ...] = (
    "ốp", "dán", "sạc", "cáp", "adapter", "tai nghe",
    "airpods", "buds", "bao da", "dây đeo", "ốp lưng",
    "dán cường lực", "dán iphone", "đồ bảo vệ",
    "bao da", "ốp lưng iphone",
)

#: Categories that are NOT the phone and NOT an accessory. A budget
#: query naming one of them must be gated on that category, otherwise
#: the cheapest item in the whole catalogue answers it.
_OTHER_CATEGORY_BUDGET_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("laptop", "laptop"),
    ("máy tính", "laptop"),
    ("tablet", "tablet"),
    ("máy tính bảng", "tablet"),
    ("đồng hồ", "watch"),
    ("dong ho", "watch"),
)


def _product_not_excluded(
    product: Dict[str, Any],
    *,
    exclude_brand: Optional[str] = None,
    exclude_storage: Optional[str] = None,
    exclude_color: Optional[str] = None,
) -> bool:
    """False when the product matches an explicit user exclusion."""
    if exclude_brand and str(product.get("brand") or "").lower() == exclude_brand.lower():
        return False
    if exclude_storage or exclude_color:
        variants = [v for v in product.get("variants") or [] if isinstance(v, dict)]
        if not variants:
            return True
        for v in variants:
            storage_hit = bool(exclude_storage) and str(v.get("storage") or "").upper() == exclude_storage.upper()
            color_hit = bool(exclude_color) and exclude_color.lower() in str(v.get("color") or "").lower()
            if not (storage_hit or color_hit):
                return True
        return False
    return True


def _infer_target_category_id(query: str) -> Optional[str]:
    """Return the category slug the user query is asking about.

    Used by the budget filter so a query like "iPhone 18 Pro Max
    giá 2 triệu" does not return accessories whose variant price
    happens to be under 2 triệu. Generic brand-only queries
    ("Apple giá 2 triệu") return ``None`` because the user did
    not specify a category and we cannot rule out an accessory.

    When the query explicitly names an accessory category (e.g. "ốp iPhone
    18 Pro dưới 2 triệu"), return ``None`` so the budget
    filter does NOT exclude the accessory.
    """
    if not query:
        return None
    norm = query.lower()

    for kw in _ACCESSORY_BUDGET_KEYWORDS:
        if kw in norm:
            return None

    for kw, slug in _OTHER_CATEGORY_BUDGET_KEYWORDS:
        if kw in norm:
            return slug

    for kw in _PHONE_BUDGET_KEYWORDS:
        if kw in norm:
            return "phone"
    return None


async def _category_names_for_lookup() -> List[tuple[str, str]]:
    """Return ``(category_id, folded_name)`` for every category.

    The list is cached for the process lifetime: the category table
    changes only when a session is republished, and the collector would
    otherwise re-read it once per keyword of every turn.
    """
    global _CATEGORY_LOOKUP
    if _CATEGORY_LOOKUP is not None:
        return _CATEGORY_LOOKUP
    try:
        from core.database import get_database

        db = get_database()
        out: List[tuple[str, str]] = []
        async for cat in db["categories"].find({}).limit(200):
            name = _strip_diacritics(str(cat.get("name") or "").strip().lower())
            cid = str(cat.get("_id") or "")
            if name and cid:
                out.append((cid, name))
        _CATEGORY_LOOKUP = out
        return out
    except Exception:
        return []


def invalidate_category_lookup() -> None:
    """Drop the cached category list after a catalogue republish."""
    global _CATEGORY_LOOKUP
    _CATEGORY_LOOKUP = None


async def _category_ids_for_keyword(keyword: str) -> List[str]:
    """Return the category ids whose name matches ``keyword``.

    A query like "điện thoại dưới 10 triệu" names a CATEGORY, not a
    product, so searching the product names finds nothing. Resolving
    the word to its category lets the collector list that category.
    """
    kw = _strip_diacritics(str(keyword or "").strip().lower())
    if not kw or kw.isdigit():
        return []
    out: List[str] = []
    for cid, name in await _category_names_for_lookup():
        if name == kw or kw in name or name in kw:
            out.append(cid)
    return out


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
                                                               
        color_ok = (
            not color_norm
            or v_color_norm in color_norm
        )
        if storage_ok and color_ok:
            candidates.append(v)

                                                                    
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
    # Multiple candidates with different prices stay unresolved;
    # the caller must ask for color instead of taking candidates[0].
    return None

def _strip_diacritics(s: str) -> str:
    return strip_diacritics(s)

def _render_product_record(
    product: Dict[str, Any],
    price_rows: Optional[Dict[str, Dict[str, Any]]] = None,
) -> ProductRecord:


    warranty = product.get("warranty") or {}
    specs_list: List[Dict[str, Any]] = product.get("specs") or []
    variants_list: List[Dict[str, Any]] = product.get("variants") or []

                                                                 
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
            value_str = str(value)
            unit_lower = str(unit).strip().lower()
            value_lower = value_str.strip().lower()
            if value_lower.endswith(unit_lower):
                blob_parts.append(f"{key}='{value_str}'")
            else:
                blob_parts.append(f"{key}='{value_str} {unit}'")
        else:
            blob_parts.append(f"{key}='{value}'")
    seen_storage: set[str] = set()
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
        token_count=0,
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

                                                                      

class _CountTokensFn:
    """Tiny callable interface so collectors/tests can inject a counter."""

    def __call__(self, text: str) -> int:  # pragma: no cover - interface
        raise NotImplementedError


async def _load_pinned_products(
    product_ids: List[str],
    current_session_id: Optional[str],
) -> List[Dict[str, Any]]:
    """Load the catalogue rows the caller pinned by id.

    A pinned row is taken as it is: it was resolved from the user's own
    wording, so the keyword search must not second-guess it.
    """
    wanted = [p for p in (product_ids or []) if p]
    if not wanted:
        return []
    try:
        rows = await product_repo.get_by_ids(wanted)
    except Exception:
        return []
    out: List[Dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        out.append(row)
    return out


async def collect(
    *,
    snapshot: Dict[str, Any],
    entities: Entities,
    count_tokens,
    product_keywords_hint: Optional[List[str]] = None,
    current_session_id: Optional[str] = None,
    pinned_product_ids: Optional[List[str]] = None,
) -> CollectionPlan:
    """Pull D, P, R, and F data from the database for the given entities.

    ``pinned_product_ids`` names products the caller already resolved.
    They are added to the R-block as they are: the collector's keyword
    search would otherwise rank several catalogue rows above the one the
    user actually asked about.
    """

    plan = CollectionPlan(
        entities=entities,
        snapshot_version=int(snapshot.get("snapshot_version") or 0),
    )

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

    kw_tokens: set = set()
    for k in entities.product_keywords:
        if k:
            kw_tokens.add(strip_diacritics(k.lower()))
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
    if any(t in (entities.raw_query or "").lower() for t in ("ram", "bộ nhớ")):
        include_chung = True

    def _title_matches(title: str) -> bool:
        if not title:
            return False
        norm = strip_diacritics(title.lower())
        if not kw_tokens:
            return False
        for kw in kw_tokens:
            if not kw:
                continue
            if re.search(rf"(^|\s){re.escape(kw)}(\s|$|[0-9])", norm):
                return True
        return False

    def _is_chung(title: str) -> bool:
        return strip_diacritics((title or "").lower()).strip() == "chung"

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
            ("doi tra", "tra doi"),
            ("bao hanh",),
            ("may moi", "thu cu"),
            ("loi",),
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

    query_topics = _policy_topics(entities.raw_query or "") if policy_intent else []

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
        text = _label_handbook_faq(str((row or {}).get("content_text") or ""))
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
            text = _label_handbook_faq(str((row or {}).get("content_text") or ""))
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
        if version_no:
            rec.version_no = version_no
        rec.token_count = count_tokens(rec.body)
        plan.P.append(rec)
        plan.P_token_count += rec.token_count

                                                                       

    keywords = product_keywords_hint or entities.product_keywords or []
    products: List[Dict[str, Any]] = []
    price_rows: Dict[str, Dict[str, Any]] = {}
    # Product ids reached through a CATEGORY word ("điện thoại"). They
    # must survive the token filter: no product name contains the word.
    category_matched_ids: Set[str] = set()

    async def _apply_budget_filter(candidates: List[Dict[str, Any]]):
        """Return the candidates that satisfy the budget and exclusions.

        Also sets ``plan.budget_no_match`` when nothing fits, so the
        pipeline can say so instead of inventing a product.
        """
        if not candidates:
            if entities.has_budget and not entities.is_followup_budget:
                # The named category is empty in this session, so no
                # candidate can match. Without the flag the pipeline
                # would let the model fill the gap with invented specs.
                plan.budget_no_match = True
            return []
        rows_ = await load_effective_price_rows(
            session_id=current_session_id,
            products=candidates,
        )
        if entities.has_budget and not entities.is_followup_budget:
            target_cat = _infer_target_category_id(
                entities.raw_query if hasattr(entities, "raw_query") else ""
            )
            excl = (
                getattr(entities, "exclude_brand", None),
                getattr(entities, "exclude_storage", None),
                getattr(entities, "exclude_color", None),
            )
            eff_min, eff_max = entities.budget_min, entities.budget_max
            if getattr(entities, "budget_scope", None) == "total":
                n = max(int(getattr(entities, "qty", 1) or 1), 1)
                if eff_min is not None:
                    eff_min = int(round(eff_min / n))
                if eff_max is not None:
                    eff_max = int(round(eff_max / n))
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
                p for p in candidates
                if _product_in_budget(
                    p, eff_min, eff_max,
                    target_category_id=target_cat,
                    accepted_category_ids=accepted_cats,
                    price_rows=rows_,
                )
                and _product_not_excluded(
                    p,
                    exclude_brand=excl[0],
                    exclude_storage=excl[1],
                    exclude_color=excl[2],
                )
            ]
            if budgeted:
                return budgeted
            plan.budget_no_match = True
            return []
        if any(excl for excl in (
            getattr(entities, "exclude_brand", None),
            getattr(entities, "exclude_storage", None),
            getattr(entities, "exclude_color", None),
        )):
            return [
                p for p in candidates
                if _product_not_excluded(
                    p,
                    exclude_brand=getattr(entities, "exclude_brand", None),
                    exclude_storage=getattr(entities, "exclude_storage", None),
                    exclude_color=getattr(entities, "exclude_color", None),
                )
            ]
        return candidates

    def _dedupe(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        seen: set = set()
        out: List[Dict[str, Any]] = []
        for prod in rows:
            pid = str(prod.get("id") or prod.get("_id") or "")
            if pid in seen:
                continue
            seen.add(pid)
            out.append(prod)
        return out

    if not keywords and entities.has_budget:
        # A budget-only query ("máy nào dưới 5 triệu") names no product,
        # so the whole session catalogue is the candidate set and the
        # budget filter does the selecting. The cheapest products come
        # first, so the affordable ones survive the later truncation.
        rows, _ = await product_repo.search_and_filter(with_total=False, 
            limit=200,
            session_filter=("current" if current_session_id else None),
            session_id=current_session_id,
            sort_by="variants.price",
            descending=False,
        )
        products.extend(rows)
        unique = _dedupe(products)
        price_rows = await load_effective_price_rows(
            session_id=current_session_id,
            products=unique,
        )
        unique = await _apply_budget_filter(unique)
        products = unique[:15]
    if keywords:
        for kw in keywords[:10]:
            rows, _ = await product_repo.search_and_filter(with_total=False, 
                search=kw, limit=20, in_stock_only=False,
                session_filter=("current" if current_session_id else None),
                session_id=current_session_id,
            )
            products.extend(rows)
            # The word may name a category, which no product name
            # contains, so the category is searched as well.
            for cat_id in await _category_ids_for_keyword(kw):
                rows, _ = await product_repo.search_and_filter(with_total=False, 
                    category_id=cat_id, limit=40, in_stock_only=False,
                    session_filter=("current" if current_session_id else None),
                    session_id=current_session_id,
                )
                for row in rows:
                    category_matched_ids.add(
                        str(row.get("id") or row.get("_id") or "")
                    )
                products.extend(rows)
        seen = set()
        unique = []
        for prod in products:
            pid = str(prod.get("id") or prod.get("_id") or "")
            if pid in seen:
                continue
            seen.add(pid)
            unique.append(prod)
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
            words = set(re.findall(r"\w+", name))
            hits = 0
            for k in norm_kw:
                if k in words:
                    hits += 2
                elif any(w.startswith(k) for w in words):
                    hits += 1
            return hits

        from services.product_search import (
            _haystack_fields,
            _score_doc,
            filter_relevant_candidates,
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
        pre_filter = list(unique)
        unique = filter_relevant_candidates(unique, search_tokens, keep=15)
        if category_matched_ids:
            # A product found through its category has no name token to
            # match, so the relevance filter would drop it.
            kept_ids = {str(p.get("id") or p.get("_id") or "") for p in unique}
            for p in pre_filter:
                pid = str(p.get("id") or p.get("_id") or "")
                if pid in category_matched_ids and pid not in kept_ids:
                    unique.append(p)
                    kept_ids.add(pid)
        price_rows = await load_effective_price_rows(
            session_id=current_session_id,
            products=unique,
        )
        unique = await _apply_budget_filter(unique)
        products = unique[:15]
        rows, _ = await product_repo.search_and_filter(with_total=False, 
            limit=10,
            session_filter=("current" if current_session_id else None),
            session_id=current_session_id,
        )

    if pinned_product_ids:
        pinned = await _load_pinned_products(
            pinned_product_ids, current_session_id,
        )
        known = {str(p.get("id") or p.get("_id") or "") for p in products}
        added = False
        for prod in pinned:
            pid = str(prod.get("id") or prod.get("_id") or "")
            if pid and pid not in known:
                known.add(pid)
                products.insert(0, prod)
                added = True
        if added:
            # The pinned rows carry their own prices, so the price index
            # must cover them too.
            price_rows = await load_effective_price_rows(
                session_id=current_session_id,
                products=products,
            )

    for prod in products:
        rec = _render_product_record(prod, price_rows)
        rec.token_count = count_tokens(rec.body)
        plan.R.append(rec)
        plan.R_token_count += rec.token_count

    if plan.R:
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

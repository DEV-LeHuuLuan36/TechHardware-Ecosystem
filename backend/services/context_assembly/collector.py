"""T3.1 — GIAI ĐOẠN 3: SelectApprovedDocs + SelectActivePolicies + StructuredRecords.

Pulls the raw ``D``, ``P``, ``R`` candidate sets from the Knowledge
Snapshot (T2.2) and the products collection, then renders ``R`` as a
flat text table the LLM can read.

The collector is a thin facade: every read goes through an existing
repository so we don't duplicate query logic. It is also responsible
for calling :func:`render_facts` to produce the ``F`` block (GIAI
ĐOẠN 2 in the design doc, but logically it makes sense to compute F
last so it can use the products we already loaded for R).

The collector returns a :class:`CollectionPlan` dataclass — every
later stage treats it as immutable input.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

from repositories.documents import document_version_repo
from repositories.knowledge_snapshots import knowledge_snapshot_repo
from repositories.policies import discount_policy_repo
from repositories.products import product_repo

from services.context_assembly.extractor import Entities
from services.rule_engine import facts as rule_engine_facts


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
    """One approved DiscountPolicy version pinned by the snapshot.

    ``tiers`` and ``approved_at`` were added by the T4.1 BR-10 fix so the
    orchestrator can persist them into ``context_builds.policy_snapshots``
    (BR-10/BR-12). They mirror what was actually rendered into the P-block
    at build time and are NEVER re-read from ``discount_policies`` later.
    """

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
    # T4.3-fix — carry the parsed specs so the BR-09 post-validator can
    # substitute fabricated specs with the real values from this row.
    # The R-block body also embeds the same ``specs{key=value, ...}``
    # blob (see ``_render_product_record``) so the validator's
    # textual-R fallback (``_parse_specs_from_r_text``) finds them too.
    specs: List[Dict[str, Any]] = field(default_factory=list)
    # T4.3-regression — variants[] holds storage / color / region
    # because the T2.1b data model keeps them there rather than on
    # ``specs[]``. The collector surfaces them in the R-block
    # ``specs{...}`` blob AND on this attribute so the validator's
    # both the textual fallback and the structured-attribute path
    # can ground them.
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
    #: T5.9-fix — the structured :class:`PricingResult` list that fed
    #: the F-block text in :attr:`F`. Carried through ``BuildPlan``
    #: and ``ContextBuild`` so the post-validator can do VND/% matching
    #: against the canonical numbers instead of regex-parsing the text.
    F_pricing_results: List[Any] = field(default_factory=list)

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


def _resolve_variant_sku(
    product: Dict[str, Any],
    *,
    storage: List[str],
    colors: List[str],
) -> Optional[str]:
    """T5.8-fix — resolve which variant_sku (if any) the user's query asked for.

    Returns ``None`` when the query did not mention storage or color, so
    the caller (and ultimately the F-block renderer) can fall back to
    the generic "enumerate all variants" path.

    Returns the matching ``variant_sku`` when exactly one variant matches
    the storage + color constraints, OR when multiple variants match but
    all carry the SAME positive price (e.g. 256GB in two colours, both
    at 30M). The user spec: "Nhiều biến thể khớp (vd 256GB có 2 màu
    cùng giá) → dùng giá đó." So we collapse to one variant and let the
    discount policy apply.

    Returns ``None`` when multiple variants match with DIFFERENT prices
    (the user spec: "Nhiều biến thể khớp khác giá → khối F liệt kê TẤT
    CẢ biến thể kèm giá"). The F-block enumerator then shows each price
    plus the chiết khấu and per-variant thành tiền.

    Normalisation:
      - storage tokens are matched case-insensitively against
        ``variant["storage"]``; "256GB" matches "256GB" or "256gb".
      - colour tokens are matched DIACRITIC-INSENSITIVELY against
        ``variant["color"]``; "bac" matches "Bạc", "xam" matches
        "Xám". The strip happens once here so callers don't have
        to.

    Preference rules (T5.11):
      - When the user names a STORAGE value (e.g. "512GB") and the
        product has exactly one variant carrying that storage, pick
        that variant regardless of whether the user's colour token
        matches the variant's colour. Storage match is the strong
        signal; colour is only used to disambiguate when storage
        alone picks more than one variant at different prices.
      - A colour that does NOT match any known variant is ignored
        entirely (sales staff often mistype colours on mobile,
        and a non-existent colour must not invalidate a real
        storage match).
    """
    if not storage and not colors:
        return None
    storage_norm = [s.strip().upper() for s in storage if s.strip()]
    # Diacritic-insensitive colour tokens: "bac" -> "bac" so it can
    # match the variant's "Bạc" which we also strip below.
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
        # rules above) — it only narrows among storage matches.
        color_ok = (
            not color_norm
            or v_color_norm in color_norm
        )
        if storage_ok and color_ok:
            candidates.append(v)

    # T5.11 — storage-first preference. If exactly one variant
    # matches the user's storage token, take it regardless of colour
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
    """T5.11 — drop Vietnamese diacritics for fuzzy colour matching.

    ``Bạc`` -> ``bac``, ``Xám`` -> ``xam``. Uses ``unicodedata`` only
    (no third-party dep) so it stays light and stable.
    """
    import unicodedata
    nfkd = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _render_product_record(product: Dict[str, Any]) -> ProductRecord:
    """Render one product into a ProductRecord (R-block entry).

    T4.3-fix — the body now embeds ``specs{key=value, ...}`` so the
    BR-09 post-validator (which parses the R-block textually when the
    structured ``specs`` attribute is empty) sees the real chip, screen
    size, charging wattage, port, weight, etc. Without this, the
    LLM can invent specs without the validator being able to spot
    the fabrication.

    T4.3-regression — ``variants[].storage`` lives on ``variants[]``,
    not ``specs[]``. We surface every distinct storage value into the
    ``specs{...}`` blob so the validator can ground them. The full
    ``variants`` list is also attached to the record so the structured
    path in the validator can reach it.
    """
    warranty = product.get("warranty") or {}
    specs_list: List[Dict[str, Any]] = product.get("specs") or []
    variants_list: List[Dict[str, Any]] = product.get("variants") or []

    # Render the specs blob: base specs + variant storages.
    # Variant storages are emitted as ``storage='256GB'`` entries so
    # the R-text parser can resolve them to (value=256, unit=GB).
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
            # T4.3 — bug fix. If ``value`` already ends with the unit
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
    for var in variants_list:
        if not isinstance(var, dict):
            continue
        stor = str(var.get("storage") or "").strip()
        if stor and stor not in seen_storage:
            seen_storage.add(stor)
            blob_parts.append(f"storage='{stor}'")
    specs_blob = "specs{" + ", ".join(blob_parts) + "}" if blob_parts else ""

    body = (
        f"- {product.get('name','?')} (sku={product.get('sku','?')}, "
        f"brand={product.get('brand','?')}, "
        f"category={product.get('category','?')}, "
        f"family={product.get('model_family','?')}, "
        f"price={_first_variant_price(product)}, "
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
        first_variant_price=_first_variant_price(product),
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
    """Render the policy block (P) of the composed prompt.

    T5.10 — the rendered body now reads as a clean, Sales-facing
    Vietnamese description instead of leaking internal codes:

      before:
        - Chính sách: Chiết khấu sỉ theo số lượng (T2.1b) (v1)
          • tier [1..9] → -0.0%
          • tier [10..19] → -5.0%
          ...
      after:
        - Áp dụng bậc chiết khấu theo số lượng:
          • 1–9 chiếc: 0%
          • 10–19 chiếc: 5%
          • 20–49 chiếc: 9%
          • từ 50 chiếc trở lên: 13%

    The display title is read from the policy row's ``display_title``
    if present (set by the operator-facing policy edit screen) and
    falls back to ``title``. The Rule Engine still keys the policy
    by its ``_id`` and ``version_no``; the P-block never prints those
    codes because they have no Sales-facing meaning.
    """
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
        # Vietnamese range label — ``None`` max becomes "từ N chiếc trở lên".
        if mx is None:
            range_label = f"từ {mn} chiếc trở lên"
        else:
            range_label = f"{mn}–{mx} chiếc"
        body_lines.append(
            f"  • {range_label}: {pct:g}%"
        )
    body = "\n".join(body_lines)
    # T4.1 BR-10 fix — keep the live tiers + approved_at on the
    # record so the orchestrator can snapshot them into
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
# pre-fills the obvious text sizes so test code can reason about them.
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
) -> CollectionPlan:
    """Pull D/P/R/F from the database for the given entities.

    ``count_tokens`` is the LlamaTokenizer wrapper (or a stub in tests).
    ``product_keywords_hint`` overrides ``entities.product_keywords`` when
    provided — used by the UI's product-chip selector.

    NFR-06 / BR-03: every DocumentVersion included in ``D`` is
    ``status == "Approved"`` and within its effective window. The
    snapshot was already filtered by :func:`knowledge_builder.rebuild`
    so we trust the ``included_doc_versions`` list verbatim.
    """
    plan = CollectionPlan(
        entities=entities,
        snapshot_version=int(snapshot.get("snapshot_version") or 0),
    )

    # ------------------------------------------------------------------
    # D — load each included DocumentVersion by its version_id
    # ------------------------------------------------------------------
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

    # Build a map version_id -> DocCandidate using the snapshot order.
    for idx, d in enumerate(included_docs, start=1):
        vid = str(d.get("version_id") or d.get("id") or "")
        version_no = int(d.get("version_no") or 0)
        title = str(d.get("title") or "")
        row = next((r for r in loaded_versions if str(r.get("id") or r.get("_id") or "") == vid), None)
        # NFR-06 / BR-03 — skip any DocumentVersion whose live status is
        # not Approved. The snapshot row is only a hint; the live DB
        # row is the source of truth.
        if row is None:
            continue
        if row.get("status") != "Approved":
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
            # Try the live Active list (BR-06).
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
    # pricing facts (BR-09/BR-10 traceability is preserved either way).

    # ------------------------------------------------------------------
    # R — load products matching keywords (or all products if none).
    # ------------------------------------------------------------------
    keywords = product_keywords_hint or entities.product_keywords or []
    products: List[Dict[str, Any]] = []
    if keywords:
        for kw in keywords[:10]:  # hard cap to keep R small
            rows, _ = await product_repo.search_and_filter(
                search=kw, limit=5, in_stock_only=False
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
        products = unique[:15]  # final cap
    else:
        # No keywords → take first 10 products as a generic catalogue.
        rows, _ = await product_repo.search_and_filter(limit=10)
        products = rows

    for prod in products:
        rec = _render_product_record(prod)
        rec.token_count = count_tokens(rec.body)
        plan.R.append(rec)
        plan.R_token_count += rec.token_count

    # ------------------------------------------------------------------
    # F — facts block. We call render_facts with the products we just
    # loaded; the F-block renderer is pure (no DB), so no risk of
    # double-fetching.
    # ------------------------------------------------------------------
    if plan.R:
        # T5.8-fix — narrow each build_item to the variant_sku that the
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
            # T5.9-fix — also carry the structured PricingResult list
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
    """Adapter: keep the field set small so the facts renderer only sees
    what it needs (defensive against future schema drift)."""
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

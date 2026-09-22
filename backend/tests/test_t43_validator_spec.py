"""T4.3 — Unit tests for the BR-09 spec hallucination rule.

Coverage targets (from plan T4.3 §5):
  1. Fabricated spec ("Wi-Fi 7" against a Wi-Fi 6 product) → FLAG.
  2. Real spec on the wrong product (iPhone article quoting Galaxy's
     Wi-Fi 7) → FLAG (the cross-product contamination bug from plan §3).
  3. Vietnamese thousands separator ("5.000 mAh" vs DB "5000") → no flag.
  4. Style/case variants ("Wifi 7" / "WiFi 7" / "wi-fi 7") → single flag.
  5. Article only with stylistic adjectives → 0 flags.
  6. Article that quotes only known specs → 0 flags.

All tests use FIXED articles (no LLM call) per TRANG_THAI.md §3.
"""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace

BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)

from services.answer_validator import (  # noqa: E402
    RULE_HALLUCINATED_SPEC,
    _detect_hallucinated_specs,
)


def _seg(source_id: str, title: str, body: str = "") -> SimpleNamespace:
    """Build a minimal product segment for the validator."""
    return SimpleNamespace(
        source_type="product",
        source_id=source_id,
        title=title,
        text=body,
        specs=None,
    )


def _seg_with_variants(
    source_id: str,
    title: str,
    *,
    body: str = "",
    variants: list[dict] | None = None,
) -> SimpleNamespace:
    """Build a product segment that also carries the product's ``variants[]``.

    The T2.1b collector stores storage / color / region on
    ``variants[]`` rather than on ``specs[]``. After the T4.3 fix
    these values are surfaced into the R-block; tests must reflect
    that real shape or the regression cannot be locked in.
    """
    return SimpleNamespace(
        source_type="product",
        source_id=source_id,
        title=title,
        text=body,
        specs=None,
        variants=variants or [],
    )


def _build_with_r(r_text: str, products: list[tuple[str, str]] | None = None) -> SimpleNamespace:
    """Wrap a pre-rendered R-block into a fake ContextBuild."""
    if products is None:
        products = []
    segs = [_seg(sid, title) for sid, title in products]
    full_c = (
        "[CONTEXT BUILD]\n"
        "=== BẢNG SẢN PHẨM (R) ===\n"
        f"{r_text}\n"
        "=== CÂU HỎI ===\n"
        "test"
    )
    return SimpleNamespace(segments=segs, C=full_c)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

IPHONE_R = (
    "- iPhone 18 Pro 256GB (sku=IP18P-256, brand=Apple, "
    "category=phone, family=iPhone 18 Pro, "
    "specs{storage='256GB', storage='512GB', "
    "screen='6.3 inch', chip='A19 Pro', "
    "max_charging_wattage=45, port='USB-C', weight=199}, "
    "warranty_chinh_hang=12m, warranty_nhap_khau=12m)"
)

GALAXY_R = (
    "- Samsung Galaxy S26 Ultra (sku=GS26U-256, brand=Samsung, "
    "category=phone, family=Galaxy S26 Ultra, "
    "specs{screen='6.8 inch', chip='Snapdragon 8 Gen 4', "
    "max_charging_wattage=45, port='USB-C'}, "
    "warranty_chinh_hang=12m, warranty_nhap_khau=12m)"
)

# A second Galaxy model with a different charging wattage — this is
# the cross-product contamination bug case from plan §3.
GALAXY_S26_R = (
    "- Samsung Galaxy S26 (sku=GS26-128, brand=Samsung, "
    "category=phone, family=Galaxy S26, "
    "specs{max_charging_wattage=25, port='USB-C'}, "
    "warranty_chinh_hang=12m)"
)


# ---------------------------------------------------------------------------
# Test 1 — fabricated spec
# ---------------------------------------------------------------------------

def test_wifi_7_against_wifi_6_product_is_flagged():
    """iPhone 18 Pro DB says nothing about Wi-Fi. Article invents Wi-Fi 7."""
    build = _build_with_r(IPHONE_R, products=[("ip18p", "iPhone 18 Pro 256GB")])
    article = (
        "iPhone 18 Pro — sức mạnh đẳng cấp.\n"
        "Hỗ trợ Wi-Fi 7 tốc độ cao.\n"
        "Chip A19 Pro, pin 199g.\n"
    )
    findings, _ = _detect_hallucinated_specs(
        article, build, target_product_ids=["ip18p"],
    )
    flagged = {f.original_value for f in findings}
    # The dedupe normalises "Wi-Fi 7" → "wi-fi 7"; original_value is
    # preserved as the raw text "Wi-Fi 7" we passed in.
    assert any("Wi-Fi 7" in v for v in flagged), (
        f"Wi-Fi 7 must be flagged; got {flagged}"
    )
    assert all(f.rule == RULE_HALLUCINATED_SPEC for f in findings)


# ---------------------------------------------------------------------------
# Test 2 — cross-product contamination
# ---------------------------------------------------------------------------

def test_real_spec_on_wrong_product_is_flagged():
    """Galaxy S26 Ultra supports 45W. Article about Galaxy S26 (25W) says 45W → FLAG.

    Galaxy S26 and Galaxy S26 Ultra both live in the same R-set; the
    spec validator must respect the target_product_id filter or this
    test would (incorrectly) pass.
    """
    build = _build_with_r(
        GALAXY_S26_R + "\n" + GALAXY_R,
        products=[("gs26", "Samsung Galaxy S26"), ("gs26u", "Samsung Galaxy S26 Ultra")],
    )
    article = (
        "Samsung Galaxy S26 — sạc nhanh đỉnh cao.\n"
        "Hỗ trợ sạc nhanh 45W, chip mạnh mẽ.\n"
    )
    # Target ONLY Galaxy S26 → its max_charging_wattage is 25, NOT 45.
    findings, _ = _detect_hallucinated_specs(
        article, build, target_product_ids=["gs26"],
    )
    flagged = {f.original_value for f in findings}
    assert "45W" in flagged, (
        f"Galaxy S26 article claiming 45W must be flagged; got: {flagged}"
    )


def test_same_spec_on_correct_product_is_not_flagged():
    """Galaxy S26 Ultra supports 45W. Article about the same product saying 45W → OK."""
    build = _build_with_r(
        GALAXY_S26_R + "\n" + GALAXY_R,
        products=[("gs26", "Samsung Galaxy S26"), ("gs26u", "Samsung Galaxy S26 Ultra")],
    )
    article = (
        "Samsung Galaxy S26 Ultra — flagship mới.\n"
        "Sạc nhanh 45W, chip Snapdragon 8 Gen 4, màn hình 6.8 inch.\n"
    )
    findings, _ = _detect_hallucinated_specs(
        article, build, target_product_ids=["gs26u"],
    )
    # Nothing fabricated: every spec quoted is in Galaxy S26 Ultra's
    # R-block. The validator must not flag anything.
    assert findings == [], f"Unexpected flags: {[f.original_value for f in findings]}"


# ---------------------------------------------------------------------------
# Test 3 — Vietnamese thousands separator
# ---------------------------------------------------------------------------

def test_thousands_separator_does_not_flag():
    """Article uses "5.000 mAh" — DB says 5000mAh (no separator). Same number."""
    build = _build_with_r(
        "- Anker PowerCore (sku=AP-20K, brand=Anker, "
        "specs{capacity_mah=5000, port='USB-C'})",
        products=[("ap20k", "Anker PowerCore")],
    )
    article = "Anker PowerCore 5.000 mAh — đủ năng lượng cho cả ngày."
    findings, _ = _detect_hallucinated_specs(
        article, build, target_product_ids=["ap20k"],
    )
    # 5000 mAh IS in the DB. "5.000" normalises to "5000mah".
    flagged = {f.original_value for f in findings}
    assert "5.000 mAh" not in flagged and "5.000" not in flagged, (
        f"Thousands separator mis-flagged: {flagged}"
    )


# ---------------------------------------------------------------------------
# Test 4 — case / whitespace variants
# ---------------------------------------------------------------------------

def test_wifi_spelling_variants_yield_single_flag():
    """All spellings of "Wi-Fi 7" / "Wifi 7" / "WiFi 7" → 1 unique flag."""
    build = _build_with_r(IPHONE_R, products=[("ip18p", "iPhone 18 Pro 256GB")])
    article = (
        "Trang bị Wi-Fi 7 và Wifi 7 và WiFi 7 — "
        "đều là thông số không có trong DB."
    )
    findings, _ = _detect_hallucinated_specs(
        article, build, target_product_ids=["ip18p"],
    )
    # The dedupe happens on normalised form → expect ONE finding.
    assert len(findings) == 1, (
        f"Expected 1 dedup'd finding, got {len(findings)}: "
        f"{[f.original_value for f in findings]}"
    )
    assert findings[0].rule == RULE_HALLUCINATED_SPEC


# ---------------------------------------------------------------------------
# Test 5 — purely stylistic article
# ---------------------------------------------------------------------------

def test_only_stylistic_adjectives_yields_zero_flags():
    """Article with no technical specs → 0 flags, regardless of adjectives."""
    build = _build_with_r(IPHONE_R, products=[("ip18p", "iPhone 18 Pro 256GB")])
    article = (
        "iPhone 18 Pro — thiết kế sang trọng, đẳng cấp.\n"
        "Trải nghiệm mượt mà, tinh tế đến từng đường nét.\n"
        "Một tuyệt tác của thời đại mới.\n"
    )
    findings, _ = _detect_hallucinated_specs(
        article, build, target_product_ids=["ip18p"],
    )
    assert findings == [], (
        f"Stylistic article wrongly flagged: "
        f"{[f.original_value for f in findings]}"
    )


# ---------------------------------------------------------------------------
# Test 6 — article fully grounded in DB specs
# ---------------------------------------------------------------------------

def test_only_real_specs_yields_zero_flags():
    """Article only mentions specs that ARE in the product's R-block."""
    build = _build_with_r(IPHONE_R, products=[("ip18p", "iPhone 18 Pro 256GB")])
    article = (
        "iPhone 18 Pro — chip A19 Pro, màn hình 6.3 inch.\n"
        "Sạc nhanh 45W qua cổng USB-C.\n"
        "Trọng lượng 199g, thiết kế đẳng cấp.\n"
    )
    findings, _ = _detect_hallucinated_specs(
        article, build, target_product_ids=["ip18p"],
    )
    assert findings == [], (
        f"Real-spec article wrongly flagged: "
        f"{[f.original_value for f in findings]}"
    )


# ---------------------------------------------------------------------------
# Test 7 — union mode (target_product_ids=None) rejects cross-product
#            contamination. Documenting the legacy behaviour.
# ---------------------------------------------------------------------------

def test_no_target_ids_returns_no_findings_silently():
    """When no target_product_ids is provided AND the build has no product
    segments, the validator bails (defensive)."""
    build = SimpleNamespace(segments=[], C="(empty)")
    article = "Wi-Fi 7 trên iPhone 99 Ultra."
    findings, _ = _detect_hallucinated_specs(article, build, target_product_ids=None)
    assert findings == []


# ---------------------------------------------------------------------------
# Test 8 — chip name with version number is detected
# ---------------------------------------------------------------------------

def test_chip_name_fabrication_is_flagged():
    """Article invents a chip name that doesn't appear in R."""
    build = _build_with_r(IPHONE_R, products=[("ip18p", "iPhone 18 Pro 256GB")])
    article = "Trang bị chip A99 Ultra mới nhất."
    findings, _ = _detect_hallucinated_specs(
        article, build, target_product_ids=["ip18p"],
    )
    flagged = {f.original_value for f in findings}
    # The chip-name regex matches "chip A99 Ultra"; the iPhone's chip
    # in the R-block is "A19 Pro" so A99 must be flagged.
    assert any("A99" in v for v in flagged), (
        f"Fabricated chip name not flagged: {flagged}"
    )


# ---------------------------------------------------------------------------
# Test 9 — T4.3-fix / BR-09 BLOCKING behaviour
# ---------------------------------------------------------------------------
#
# Bug caught on 2026-09-22: an iPhone 18 Pro article that contained
# ``chip A14 Bionic`` (the iPhone 12's chip — fabricated by the LLM)
# was being returned to Sales with ``outcome="OK"``. The validator
# detected the fabrication and listed it under ``spec_warnings`` but
# did NOT scrub the answer and did NOT escalate ``outcome``.
#
# These two tests lock the new contract in:
#   - ``scrub=True`` rewrites the offending raw token.
#   - ``validate_answer`` returns outcome=CORRECTED and the rewritten
#     answer does NOT contain the fabricated spec.

def test_scrub_rewrites_fabricated_chip_token():
    """Direct ``scrub=True`` test: A14 Bionic must be replaced by A19 Pro."""
    from services.answer_validator import _candidate_specs_for_products
    build = _build_with_r(IPHONE_R, products=[("ip18p", "iPhone 18 Pro 256GB")])
    # Populate structured specs on the product segment so the pick-
    # replacement helper can substitute both the fabricated chip
    # (A14 → A19 Pro) and the fabricated storage (128GB → 256GB / 512GB).
    for seg in build.segments:
        if seg.source_id == "ip18p":
            seg.specs = [
                {"key": "chip", "value": "A19 Pro", "unit": ""},
                {"key": "storage", "value": "256GB", "unit": "GB"},
                {"key": "storage", "value": "512GB", "unit": "GB"},
                {"key": "screen", "value": "6.3 inch", "unit": "inch"},
            ]
    _candidate_specs_for_products(build, ["ip18p"])

    article = (
        "iPhone 18 Pro 256GB — sức mạnh đẳng cấp.\n"
        "Trang bị chip A14 Bionic tiến trình 5nm.\n"
        "Bộ nhớ 128GB thoải mái lưu trữ.\n"
    )
    findings, scrubbed = _detect_hallucinated_specs(
        article, build, target_product_ids=["ip18p"], scrub=True,
    )
    # iPhone 18 Pro's chip in DB is A19 Pro (not A14) and its smallest
    # variant is 256GB (not 128GB). Both must be flagged.
    raw_values = {f.original_value for f in findings}
    assert any("A14" in v for v in raw_values), (
        f"A14 Bionic must be flagged; got {raw_values}"
    )
    # The answer must no longer contain "A14" or "128GB" verbatim —
    # both should have been replaced with the real values from DB.
    assert "A14" not in scrubbed, (
        f"Scrub failed — A14 still present: {scrubbed!r}"
    )
    assert "128GB" not in scrubbed, (
        f"Scrub failed — 128GB still present: {scrubbed!r}"
    )
    # The replacement MUST be the real DB value (A19 Pro, not the
    # generic sentinel). iPhone 18 Pro storage has two variants —
    # both must appear joined by "/".
    assert "A19 Pro" in scrubbed, (
        f"Real chip value missing — validator fell back to sentinel: {scrubbed!r}"
    )
    assert "[chưa có trong hệ thống]" not in scrubbed, (
        f"Generic sentinel should not appear when DB has the value: {scrubbed!r}"
    )
    assert "256GB" in scrubbed and "512GB" in scrubbed, (
        f"Storage variants missing from replacement: {scrubbed!r}"
    )
    # All findings are marked as text interventions so the dispatcher
    # in ``validate_answer`` escalates ``outcome`` to CORRECTED.
    assert all(
        f.replaced_with not in (None, "[chưa có trong hệ thống]")
        for f in findings
    ), (
        "Every BR-09 finding must carry the REAL DB value so the "
        "validator never silently substitutes the generic sentinel"
    )


def test_scrub_falls_back_to_sentinel_when_no_match():
    """When the target product has no chip spec at all, scrub MUST use
    the generic sentinel — we cannot fabricate a value."""
    from services.answer_validator import _candidate_specs_for_products
    # Use a build whose R-text contains ZERO specs for the target
    # product — no chip, no storage, nothing. This forces the
    # pick-replacement helper into its fallback branch.
    NO_SPEC_R = (
        "- Mystery Phone X (sku=MPX-001, brand=Acme, "
        "category=phone, family=Mystery Phone X, "
        "price=10000000.0, warranty_chinh_hang=12m)"
    )
    build = _build_with_r(NO_SPEC_R, products=[("mpx", "Mystery Phone X")])
    _candidate_specs_for_products(build, ["mpx"])

    article = "Trang bị chip A14 Bionic tiến trình 5nm."
    findings, scrubbed = _detect_hallucinated_specs(
        article, build, target_product_ids=["mpx"], scrub=True,
    )
    assert findings, "A14 must still be flagged when no chip spec exists"
    found = next(f for f in findings if "A14" in (f.original_value or ""))
    assert found.replaced_with == "[chưa có trong hệ thống]", (
        f"Fallback sentinel missing when no chip value in DB: "
        f"{found.replaced_with!r}"
    )
    assert "A14" not in scrubbed
    assert "[chưa có trong hệ thống]" in scrubbed


def test_validate_answer_escalates_to_corrected_when_spec_is_fabricated():
    """End-to-end: validate_answer returns CORRECTED + scrubbed answer.

    The fixture IPHONE_R parses from R-text but the chip replacement
    works because R-text has ``chip='A19 Pro'``. Storage replacement
    also works because we populate structured specs on the segment
    directly (bypassing the R-text duplicate-key issue).
    """
    from services.answer_validator import (
        _candidate_specs_for_products,
        validate_answer,
    )

    build = _build_with_r(IPHONE_R, products=[("ip18p", "iPhone 18 Pro 256GB")])
    # Populate structured specs on the product segment so the replacement
    # picker can find both storage values (256GB + 512GB) without
    # depending on the R-text duplicate-key parser.
    for seg in build.segments:
        if seg.source_id == "ip18p":
            seg.specs = [
                {"key": "storage", "value": "256GB", "unit": "GB"},
                {"key": "storage", "value": "512GB", "unit": "GB"},
                {"key": "chip", "value": "A19 Pro", "unit": ""},
                {"key": "screen", "value": "6.3 inch", "unit": "inch"},
                {"key": "max_charging_wattage", "value": "45", "unit": "W"},
            ]
    _candidate_specs_for_products(build, ["ip18p"])

    article = (
        "iPhone 18 Pro 256GB — flagship 2026.\n"
        "Trang bị chip A14 Bionic, bộ nhớ 128GB.\n"
        "Màn hình 6.3 inch, sạc 45W.\n"
    )
    out = validate_answer(
        answer=article,
        build=build,
        f_block_text="",   # No finance content → numeric rule stays silent
        citations=[],
        llm_outcome="OK",
    )
    # Outcome must escalate — this is the bug we are fixing.
    assert out.outcome == "CORRECTED", (
        f"Fabricated spec must escalate outcome to CORRECTED; got {out.outcome!r}"
    )
    # The fabricated spec must be gone from the returned answer.
    assert "A14" not in out.corrected_answer, (
        f"Fabricated chip leaked to Sales: {out.corrected_answer!r}"
    )
    assert "128GB" not in out.corrected_answer, (
        f"Fabricated storage leaked to Sales: {out.corrected_answer!r}"
    )
    # The replacement MUST be the real DB value (A19 Pro, 256GB/512GB).
    assert "A19 Pro" in out.corrected_answer, (
        f"Real chip value missing: {out.corrected_answer!r}"
    )
    assert "256GB" in out.corrected_answer and "512GB" in out.corrected_answer, (
        f"Real storage values missing: {out.corrected_answer!r}"
    )
    assert "[chưa có trong hệ thống]" not in out.corrected_answer, (
        f"Sentinel should not appear when DB has the values: "
        f"{out.corrected_answer!r}"
    )
    # The genuine specs quoted in the article (45W, 6.3 inch) must
    # survive — they ARE in the R-block.
    assert "45W" in out.corrected_answer
    assert "6.3 inch" in out.corrected_answer
    # Sales must be told WHICH spec was rewritten.
    assert any("A14" in w for w in out.warnings), (
        f"Warnings missing A14 explanation: {out.warnings}"
    )
    assert any("128GB" in w for w in out.warnings), (
        f"Warnings missing 128GB explanation: {out.warnings}"
    )


# ---------------------------------------------------------------------------
# T4.3-regression — storage on variants[] (the real DB shape)
# ---------------------------------------------------------------------------
#
# Bug caught on 2026-09-22: iPhone 18 Pro's storage (256GB / 512GB)
# lives on ``variants[].storage``, not on ``specs[]``. The T3.1
# collector emitted ``specs{...}`` from ``specs[]`` only, so the
# validator flagged "256GB" as fabricated even though the LLM was
# right. These tests lock the fix:
#
#   * Collector must surface ``variants[].storage`` into R-block
#     ``specs{...}`` blob AND carry them as a structured attribute.
#   * Validator's allowed norms include ``variants[].storage`` /
#     ``color`` / ``region`` for the target product.
#   * When ``256GB`` / ``512GB`` appears in the article it must NOT
#     be flagged.
#   * When ``128GB`` appears it IS flagged and rewritten as
#     ``256GB / 512GB``.

IPHONE_PRO_REAL_R = (
    "- iPhone 18 Pro 256GB (sku=IP18P-256, brand=Apple, "
    "category=phone, family=iPhone 18 Pro, "
    "specs{screen='6.3 inch', chip='A19 Pro', "
    "max_charging_wattage=45, port='USB-C', weight=199, "
    "storage='256GB', storage='512GB'}, "
    "warranty_chinh_hang=12m, warranty_nhap_khau=12m)"
)


def _real_iphone_build() -> SimpleNamespace:
    """Build a segment list that mirrors the real DB document shape.

    ``specs[]`` holds screen / chip / wattage / port / weight (the
    fixed attributes). ``variants[]`` holds storage / color / region
    (the variable attributes). The R-text mirrors what the T4.3-fix
    collector will emit once ``_render_product_record`` learns to
    pull variants into the ``specs{...}`` blob.
    """
    seg = _seg_with_variants(
        "ip18p",
        "iPhone 18 Pro 256GB",
        body=IPHONE_PRO_REAL_R,
        variants=[
            {"storage": "256GB", "color": "Xám",   "region": "VN",
             "price": 30000000, "stock_qty": 45},
            {"storage": "256GB", "color": "Đen",   "region": "VN",
             "price": 30000000, "stock_qty": 32},
            {"storage": "512GB", "color": "Bạc",   "region": "VN",
             "price": 35000000, "stock_qty": 18},
        ],
    )
    return SimpleNamespace(
        segments=[seg],
        C=(
            "[CONTEXT BUILD]\n"
            "=== BẢNG SẢN PHẨM (R) ===\n"
            f"{IPHONE_PRO_REAL_R}\n"
            "=== CÂU HỎI ===\n"
            "test"
        ),
    )


def test_real_iphone_storage_256gb_is_not_flagged():
    """Article that mentions a real variant storage must NOT be flagged.

    The product's ``variants[].storage`` includes 256GB; the article
    quotes 256GB. Validator must allow it.
    """
    build = _real_iphone_build()
    article = "iPhone 18 Pro 256GB — flagship 2026, bộ nhớ 256GB."
    findings, _ = _detect_hallucinated_specs(
        article, build, target_product_ids=["ip18p"],
    )
    flagged = {f.original_value for f in findings}
    assert "256GB" not in flagged, (
        f"Real variant storage flagged as fabricated: {flagged}"
    )


def test_real_iphone_storage_512gb_is_not_flagged():
    """Symmetric case: 512GB is the second real variant."""
    build = _real_iphone_build()
    article = "iPhone 18 Pro 512GB — bản cao cấp nhất, bộ nhớ 512GB."
    findings, _ = _detect_hallucinated_specs(
        article, build, target_product_ids=["ip18p"],
    )
    flagged = {f.original_value for f in findings}
    assert "512GB" not in flagged, (
        f"Real variant storage flagged as fabricated: {flagged}"
    )


def test_real_iphone_chip_is_not_flagged():
    """Article that quotes the real chip must NOT be flagged.

    Sanity check that ``specs[]``-stored attributes still resolve —
    this is the regression that motivated the lead-word strip
    discussion (which ended up unnecessary once the chip was
    actually present in the R-block).
    """
    build = _real_iphone_build()
    article = "iPhone 18 Pro 256GB — chip A19 Pro, sạc 45W."
    findings, _ = _detect_hallucinated_specs(
        article, build, target_product_ids=["ip18p"],
    )
    flagged = {f.original_value for f in findings}
    assert not any("A19" in v for v in flagged), (
        f"Real chip flagged as fabricated: {flagged}"
    )


def test_fabricated_iphone_storage_128gb_is_flagged_and_rewritten():
    """Article that invents a non-existent storage IS flagged and scrubbed.

    Validator must substitute the real values from
    ``variants[].storage`` — not the generic sentinel.
    """
    build = _real_iphone_build()
    article = (
        "iPhone 18 Pro 256GB — flagship 2026.\n"
        "Bộ nhớ 128GB thoải mái lưu trữ.\n"
    )
    findings, scrubbed = _detect_hallucinated_specs(
        article, build, target_product_ids=["ip18p"], scrub=True,
    )
    flagged = {f.original_value for f in findings}
    assert "128GB" in flagged, (
        f"Fabricated storage not flagged: {flagged}"
    )
    # Both real variant storages must appear in the rewrite.
    assert "256GB" in scrubbed and "512GB" in scrubbed, (
        f"Real variant storages missing from rewrite: {scrubbed!r}"
    )
    assert "128GB" not in scrubbed, (
        f"Fabricated value leaked to Sales: {scrubbed!r}"
    )


def test_fabricated_iphone_chip_is_flagged_and_rewritten():
    """Article that invents a chip name IS flagged and rewritten."""
    build = _real_iphone_build()
    article = "iPhone 18 Pro 256GB — chip A14 Bionic."
    findings, scrubbed = _detect_hallucinated_specs(
        article, build, target_product_ids=["ip18p"], scrub=True,
    )
    flagged = {f.original_value for f in findings}
    assert any("A14" in v for v in flagged), (
        f"Fabricated chip not flagged: {flagged}"
    )
    assert "A14" not in scrubbed
    assert "A19 Pro" in scrubbed

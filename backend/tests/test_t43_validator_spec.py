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
    "specs{screen='6.3 inch', chip='A19 Pro', "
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
    findings = _detect_hallucinated_specs(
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
    findings = _detect_hallucinated_specs(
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
    findings = _detect_hallucinated_specs(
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
    findings = _detect_hallucinated_specs(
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
    findings = _detect_hallucinated_specs(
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
    findings = _detect_hallucinated_specs(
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
    findings = _detect_hallucinated_specs(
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
    findings = _detect_hallucinated_specs(article, build, target_product_ids=None)
    assert findings == []


# ---------------------------------------------------------------------------
# Test 8 — chip name with version number is detected
# ---------------------------------------------------------------------------

def test_chip_name_fabrication_is_flagged():
    """Article invents a chip name that doesn't appear in R."""
    build = _build_with_r(IPHONE_R, products=[("ip18p", "iPhone 18 Pro 256GB")])
    article = "Trang bị chip A99 Ultra mới nhất."
    findings = _detect_hallucinated_specs(
        article, build, target_product_ids=["ip18p"],
    )
    flagged = {f.original_value for f in findings}
    # The chip-name regex matches "chip A99 Ultra"; the iPhone's chip
    # in the R-block is "A19 Pro" so A99 must be flagged.
    assert any("A99" in v for v in flagged), (
        f"Fabricated chip name not flagged: {flagged}"
    )

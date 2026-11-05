"""Offline dialogue tests over the 100-SKU TechStore catalogue.

The suite never calls the LLM and never touches MongoDB: the catalogue
rows are loaded once from the DOCX via the reader, so the assertions run
against exactly the data the session imported.

Coverage:

* every one of the 100 SKUs resolves to its own variant;
* the six multi-variant groups ask for the dimension that actually
  separates their rows (storage, RAM or colour);
* a follow-up on a confirmed SKU keeps that SKU;
* an empty stock cell stays unknown instead of becoming zero.
"""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

import pytest

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from services.assistant_turn.variant_resolution import (  # noqa: E402
    STATUS_NEEDS_COLOR,
    STATUS_NEEDS_RAM,
    STATUS_NEEDS_STORAGE,
    STATUS_RESOLVED,
    resolve_variant,
    resolve_turn_attributes,
    variants_of,
)
from services.answer_validator import (  # noqa: E402
    _money_amounts,
    _phrase_covered_by_title,
    _scrub_internal_labels,
)
from api.v1.assistant import (  # noqa: E402
    _is_topic_switch,
    _pin_conflict_tokens,
    _pin_conflicts_with_keywords,
)
from services.content_consult import _unwrap_quoted_script  # noqa: E402
from services.context_assembly.deterministic import variant_stock  # noqa: E402
from services.context_assembly.extractor import (  # noqa: E402
    IntentKind,
    extract,
)
from services.context_assembly.product_resolver import resolve_query  # noqa: E402
from services.rule_engine.effective_price import row_is_in_window  # noqa: E402
from services.variant_attributes import (  # noqa: E402
    normalize_attributes,
    split_compound_storage,
)

DOCX_PATH = Path(
    r"D:\DoAn\test_data\TechStore_100_SKU_noi_dung_doan_van.docx"
)


# --- catalogue fixture ------------------------------------------------------

def _load_products() -> List[Dict[str, Any]]:
    from services.docx_versions.reader import ReaderDocCatalogue

    result = ReaderDocCatalogue().read(str(DOCX_PATH))
    assert not result.errors, [e.to_dict() for e in result.errors]
    out: List[Dict[str, Any]] = []
    for product in result.data.products:
        first = product.variants[0] if product.variants else None
        out.append({
            "sku": product.product_code,
            "name": (first.product_name if first else "") or product.product_code,
            "brand": product.brand,
            "category": product.category,
            "variants": [
                {
                    "variant_sku": v.sku,
                    "storage": v.storage,
                    "color": v.color,
                    "price": float(v.list_price or 0.0),
                    "stock": v.stock,
                    "specs": {"ram": v.ram} if v.ram else {},
                }
                for v in product.variants
            ],
        })
    return out


PRODUCTS = _load_products()
ALL_VARIANTS: List[Dict[str, Any]] = [
    {"product": p, **v} for p in PRODUCTS for v in p["variants"]
]
PRODUCT_BY_SKU = {p["sku"]: p for p in PRODUCTS}
MULTI_GROUPS = [p for p in PRODUCTS if len(p["variants"]) > 1]


def _variant_ids(product: Dict[str, Any]) -> List[str]:
    return [v["variant_sku"] for v in product["variants"]]


# --- A: every SKU resolves on its own ---------------------------------------

@pytest.mark.parametrize("row", ALL_VARIANTS, ids=lambda r: r["variant_sku"])
def test_every_sku_resolves_to_its_own_row(row):
    """One SKU carries its own storage and colour, so it is unique."""
    product = row["product"]
    res = resolve_variant(
        product=product,
        storage_tokens=[row["storage"]] if row["storage"] else [],
        color_tokens=[row["color"]] if row["color"] else [],
        ram_tokens=[],
        needs_variant_facts=True,
    )
    assert res.status == STATUS_RESOLVED, (row["variant_sku"], res.reason)
    assert res.variant["variant_sku"] == row["variant_sku"]


@pytest.mark.parametrize("row", ALL_VARIANTS, ids=lambda r: r["variant_sku"])
def test_every_sku_is_reachable_by_its_own_attributes(row):
    """The stored attributes validate against the catalogue."""
    attrs = resolve_turn_attributes(
        product=row["product"],
        storage_tokens=[row["storage"]] if row["storage"] else [],
        color_tokens=[row["color"]] if row["color"] else [],
    )
    assert attrs.rejected == []
    assert attrs.variant_sku == row["variant_sku"]


# --- B: the six multi-variant groups ---------------------------------------

def _group(sku: str) -> Dict[str, Any]:
    return PRODUCT_BY_SKU[sku]


@pytest.mark.parametrize("group_sku", ["M001", "M002", "M003"])
def test_storage_only_group_asks_for_storage(group_sku):
    """iPhone 18 Pro / 18 Pro Max / 17 Pro differ only in storage."""
    product = _group(group_sku)
    res = resolve_variant(
        product=product, storage_tokens=[], color_tokens=[], ram_tokens=[],
        needs_variant_facts=True,
    )
    assert res.status == STATUS_NEEDS_STORAGE
    assert res.field_name == "storage"
    assert len(res.candidates) == len(product["variants"])


def test_honor_x9d_asks_for_ram_when_storage_is_shared():
    """M058 shares 256GB across two rows that differ in RAM and colour."""
    product = _group("M058")
    res = resolve_variant(
        product=product, storage_tokens=["256GB"], color_tokens=[],
        ram_tokens=[], needs_variant_facts=True,
    )
    # Both 256GB rows stay in the pool, so the question must name a
    # dimension that really separates them.
    assert res.status in (STATUS_NEEDS_RAM, STATUS_NEEDS_COLOR)
    assert len(res.candidates) == 2


def test_honor_x9d_ram_narrows_to_one_row():
    product = _group("M058")
    res = resolve_variant(
        product=product, storage_tokens=["256GB"], color_tokens=[],
        ram_tokens=["12GB"], needs_variant_facts=True,
    )
    assert res.status == STATUS_RESOLVED
    assert res.variant["variant_sku"] == "TS-070"


def test_honor_x9d_ram_and_colour_pick_the_8gb_row():
    product = _group("M058")
    res = resolve_variant(
        product=product, storage_tokens=["256GB"], color_tokens=["Vàng"],
        ram_tokens=["8GB"], needs_variant_facts=True,
    )
    assert res.status == STATUS_RESOLVED
    assert res.variant["variant_sku"] == "TS-061"


def test_honor_x9d_512gb_row_is_reachable():
    product = _group("M058")
    res = resolve_variant(
        product=product, storage_tokens=["512GB"], color_tokens=[],
        ram_tokens=[], needs_variant_facts=True,
    )
    assert res.status == STATUS_RESOLVED
    assert res.variant["variant_sku"] == "TS-071"


@pytest.mark.parametrize("group_sku,expected", [("M067", "TS-077"), ("M070", "TS-078")])
def test_tecn_o_group_resolves_on_storage(group_sku, expected):
    """M067 / M070 differ only in storage, so the storage picks the row."""
    product = _group(group_sku)
    res = resolve_variant(
        product=product, storage_tokens=["256GB"], color_tokens=[],
        ram_tokens=[], needs_variant_facts=True,
    )
    assert res.status == STATUS_RESOLVED
    assert res.variant["variant_sku"] == expected


def test_multi_groups_are_exactly_the_six_expected():
    assert sorted(p["sku"] for p in MULTI_GROUPS) == [
        "M001", "M002", "M003", "M058", "M067", "M070",
    ]


# --- C: attribute normalisation ---------------------------------------------

@pytest.mark.parametrize("label,expected_ram,expected_storage", [
    ("256GB", None, "256GB"),
    ("12GB/256GB", "12GB", "256GB"),
    ("256GB/12GB", "12GB", "256GB"),
    ("8GB/128GB", "8GB", "128GB"),
    ("1TB", None, "1TB"),
])
def test_compound_storage_splits_into_ram_and_storage(
    label, expected_ram, expected_storage,
):
    ram, storage = split_compound_storage(label)
    assert ram == expected_ram
    assert storage == expected_storage


def test_specs_ram_wins_over_the_compound_label():
    attrs = normalize_attributes(
        storage="256GB", color="Đen", specs={"ram": "12 GB"},
    )
    assert attrs.ram == "12GB"
    assert attrs.storage == "256GB"
    assert attrs.color == "Đen"


def test_ram_token_is_not_a_storage_token():
    """'RAM 12GB' names the memory, so it must not filter on storage."""
    entities = extract("iPhone 18 Pro RAM 12GB")
    assert entities.ram == ["12GB"]
    assert entities.storage == []


def test_bare_capacity_is_a_storage_token():
    entities = extract("iPhone 18 Pro 256GB")
    assert entities.storage == ["256GB"]
    assert entities.ram == []


# --- D: follow-up keeps the confirmed SKU ----------------------------------

@pytest.mark.parametrize("row", ALL_VARIANTS, ids=lambda r: r["variant_sku"])
def test_a_follow_up_without_attributes_keeps_the_sku(row):
    """The attributes of the confirmed SKU still resolve the product."""
    attrs = resolve_turn_attributes(
        product=row["product"],
        storage_tokens=[],
        color_tokens=[],
        confirmed_storage=row["storage"],
        confirmed_color=row["color"],
    )
    assert attrs.variant_sku == row["variant_sku"]
    assert attrs.rejected == []


def test_an_unknown_storage_is_reported_not_stored():
    attrs = resolve_turn_attributes(
        product=_group("M001"),
        storage_tokens=["1TB"],
        color_tokens=["Đen"],
    )
    assert attrs.storage is None
    assert "1TB" in attrs.rejected


# --- E: cross-category switches --------------------------------------------

def test_a_phone_and_an_accessory_do_not_share_variants():
    phone = next(p for p in PRODUCTS if p["sku"] == "M012")
    case = next(p for p in PRODUCTS if p["sku"] == "M091")
    assert phone["variants"] != case["variants"]
    res = resolve_variant(
        product=case, storage_tokens=[], color_tokens=[], ram_tokens=[],
        needs_variant_facts=True,
    )
    assert res.status == STATUS_RESOLVED
    assert res.variant["variant_sku"] == case["variants"][0]["variant_sku"]


def test_an_accessory_has_no_storage_dimension():
    case = next(p for p in PRODUCTS if p["sku"] == "M091")
    assert all(not v["storage"] for v in case["variants"])


# --- F: an empty stock cell stays unknown ----------------------------------

@pytest.mark.parametrize("row", ALL_VARIANTS, ids=lambda r: r["variant_sku"])
def test_an_empty_stock_cell_is_not_zero(row):
    """The DOCX leaves the stock column blank; that is unknown, not zero."""
    if row["stock"] is not None:
        pytest.skip("this SKU carries a confirmed stock number")
    variant = row["product"]["variants"][0]
    assert variant["stock"] is None


def test_the_whole_catalogue_has_no_confirmed_stock():
    confirmed = [r for r in ALL_VARIANTS if r["stock"] is not None]
    assert confirmed == []


# --- G: the variant list keeps the RAM for every row -----------------------

def test_every_variant_row_carries_a_normalised_ram():
    for product in PRODUCTS:
        for variant in variants_of(product):
            if variant["ram"]:
                assert variant["ram"].endswith("GB")


# --- H: a count question is not a price question ---------------------------

def test_a_unit_count_question_is_a_stock_question():
    """"còn bao nhiêu chiếc" asks for a COUNT, not for money."""
    entities = extract("còn bao nhiêu chiếc trong kho?")
    assert IntentKind.STOCK in entities.intents
    assert IntentKind.PRICING not in entities.intents


def test_a_price_question_stays_a_price_question():
    entities = extract("Samsung Galaxy S26 Ultra 256GB giá bao nhiêu?")
    assert IntentKind.PRICING in entities.intents


def test_a_money_count_question_is_still_a_price_question():
    entities = extract("còn bao nhiêu tiền nữa?")
    assert IntentKind.PRICING in entities.intents


# --- I: an empty stock cell is reported as unknown, not as zero ------------

def test_variant_stock_reports_an_unconfirmed_stock():
    product = _group("M012")
    answer = asyncio.run(
        variant_stock(product, variant=product["variants"][0])
    )
    assert "chưa được TechStore xác nhận" in answer.answer
    assert "0 chiếc" not in answer.answer


def test_variant_stock_lists_every_row_of_a_multi_variant_product():
    product = _group("M001")
    answer = asyncio.run(variant_stock(product))
    for variant in product["variants"]:
        assert variant["storage"] in answer.answer


# --- J: the reply is not wrapped in quotation marks ------------------------

def test_a_quoted_answer_loses_its_wrapping_quotes():
    quoted = '"Samsung Galaxy S26 Ultra giá 40.990.000đ/chiếc."'
    assert _scrub_internal_labels(quoted) == (
        "Samsung Galaxy S26 Ultra giá 40.990.000đ/chiếc."
    )


def test_a_plain_answer_keeps_its_inner_quotes():
    plain = 'Giá "niêm yết" là 40.990.000đ/chiếc.'
    assert _scrub_internal_labels(plain) == plain


def test_a_quoted_script_is_unwrapped_paragraph_by_paragraph():
    assert _unwrap_quoted_script(['"Chào anh,', 'giá 40.990.000đ."']) == [
        "Chào anh,", "giá 40.990.000đ.",
    ]


# --- K: a preamble must never cut a price in half --------------------------

@pytest.mark.parametrize(
    "answer, expected",
    [
        (
            "Dựa trên thông tin hệ thống, giá của HONOR 600 là 17.990.000đ/chiếc.",
            "giá của HONOR 600 là 17.990.000đ/chiếc.",
        ),
        (
            "Dựa trên dữ liệu, giá của HONOR 600 là 17.990.000đ/chiếc.",
            "giá của HONOR 600 là 17.990.000đ/chiếc.",
        ),
        (
            "Tôi hiểu rằng bạn đang yêu cầu giá iPhone 18 Pro 256GB. "
            "Giá là 17.990.000đ.",
            "Giá là 17.990.000đ.",
        ),
    ],
)
def test_a_preamble_keeps_the_thousands_separator(answer, expected):
    """A period inside a price is not the end of the preamble.

    The scrubber used to stop at the first "." it saw, which cut
    "17.990.000đ" down to "990.000đ" and quoted a wrong price.
    """
    assert _scrub_internal_labels(answer) == expected


def test_the_scrubber_never_drops_a_money_amount():
    """No label may remove a price, whatever its shape."""
    answers = [
        "Giá niêm yết của HONOR 600 là 17.990.000đ/chiếc.",
        "Tổng tiền là 40.990.000đ.",
        "Đơn giá 890.000đ/chiếc, tổng 2.670.000đ.",
        "Dựa trên thông tin hệ thống, giá là 6.790.000đ/sp.",
    ]
    for answer in answers:
        assert _money_amounts(_scrub_internal_labels(answer)) == (
            _money_amounts(answer)
        )


# --- L: every currency spelling is read as money ---------------------------

@pytest.mark.parametrize(
    "text, expected",
    [
        ("520.000đ", 520000),
        ("520.000 đ", 520000),
        ("520.000 VND", 520000),
        ("520.000 vnd", 520000),
        ("520.000đồng", 520000),
    ],
)
def test_every_currency_spelling_is_read_as_money(text, expected):
    amounts = _money_amounts(text)
    assert expected in amounts


@pytest.mark.parametrize(
    "text",
    [
        "iPhone 18 Pro 256GB",
        "3 dòng sản phẩm",
        "1 đồng hồ Apple",
    ],
)
def test_a_number_that_is_not_money_is_not_read_as_money(text):
    assert _money_amounts(text) == set()


# --- M: a promo without a date window is not active -----------------------

def test_a_row_without_a_start_date_declares_no_window():
    """A DOCX row with an empty promo date must not assert a promotion.

    The repository query skips such a row, so the in-memory check has
    to agree — otherwise the filter and the quoted price drift apart.
    """
    now = datetime(2026, 11, 5, tzinfo=timezone.utc)
    assert row_is_in_window({"effective_from": None, "effective_to": None}, as_of=now) is False
    assert row_is_in_window(
        {"effective_from": now - timedelta(days=1), "effective_to": None}, as_of=now
    ) is True
    assert row_is_in_window(
        {"effective_from": now - timedelta(days=1), "effective_to": now}, as_of=now
    ) is False


# --- N: a new topic must not inherit the previous product -------------------

def test_a_model_line_without_its_brand_is_still_a_product():
    """"AirPods Pro" names a product even though no brand appears."""
    res = resolve_query("tai nghe AirPods Pro giá bao nhiêu?")
    assert res.product == "AirPods Pro"


def test_a_model_line_without_its_brand_switches_the_topic():
    """A brand-less line must be compared on the line, not on the brand.

    The reset used to require a brand token, so "AirPods Pro" after
    "Samsung Galaxy S26 Ultra" kept the phone pinned and quoted its
    price for the headphones.
    """
    res = resolve_query("tai nghe AirPods Pro giá bao nhiêu?")
    assert _is_topic_switch(
        new_brand=res.brand,
        new_product=res.product,
        saved_brand=None,
        saved_product="Samsung Galaxy S26 Ultra 5G 12GB 256GB",
    ) is True


def test_the_same_line_without_its_brand_is_not_a_topic_switch():
    """Omitting the brand does not open a new topic."""
    res = resolve_query("Galaxy S26 Ultra còn bao nhiêu?")
    assert _is_topic_switch(
        new_brand=res.brand,
        new_product=res.product,
        saved_brand="Samsung",
        saved_product="Samsung Galaxy S26 Ultra 5G 12GB 256GB",
    ) is False


def test_a_multi_word_generic_noun_is_not_split_into_fragments():
    """The tail of "tai nghe" is not a product name of its own."""
    keywords = [k.lower() for k in extract("tai nghe AirPods Pro giá bao nhiêu?").product_keywords]
    assert "tai nghe" in keywords
    assert "nghe" not in keywords


def test_a_stale_pin_yields_to_the_product_the_turn_names():
    """The pin must not answer for a product the turn names itself.

    Without this the assistant quoted the phone's price for a
    headphone request in the same conversation.
    """
    assert _pin_conflicts_with_keywords(
        pinned_title="Samsung Galaxy S26 Ultra 5G 12GB 256GB",
        query_tokens=_pin_conflict_tokens(
            extract("tai nghe AirPods Pro giá bao nhiêu?").product_keywords
        ),
        candidate_titles=[
            "Apple AirPods Pro 3 2025 USB-C",
            "Apple AirPods 4",
            "Samsung Galaxy S26 Ultra 5G 12GB 256GB",
        ],
    ) is True


def test_a_pin_that_matches_the_turn_keeps_its_place():
    """A follow-up on the pinned product must keep the pin."""
    assert _pin_conflicts_with_keywords(
        pinned_title="Samsung Galaxy S26 Ultra 5G 12GB 256GB",
        query_tokens=_pin_conflict_tokens(
            extract("Galaxy S26 Ultra còn bao nhiêu?").product_keywords
        ),
        candidate_titles=["Samsung Galaxy S26 Ultra 5G 12GB 256GB"],
    ) is False


# --- O: a phrase that matches the tail of the title ------------------------

def test_a_phrase_matching_the_tail_of_the_title_is_covered():
    """The tail match must not crash the title comparison.

    The phrase covered the tail of the title, so nothing followed it
    and reading the next word raised IndexError — which turned the
    whole turn into a 500.
    """
    assert _phrase_covered_by_title(
        "Galaxy S26 Ultra", "Samsung Galaxy S26 Ultra"
    ) is True


def test_a_qualifier_the_answer_omits_is_still_not_absorbed():
    """The tail fix must not weaken the qualifier boundary."""
    assert _phrase_covered_by_title(
        "iPhone 18 Pro", "iPhone 18 Pro Max"
    ) is False

"""T5.7-fix — price resolution must read variants[] as the canonical source.

The old ``compute_pricing`` only knew about ``product["price"]`` and
silently returned 0 for every product whose schema follows the T1.x
canonical form (price lives inside ``variants[]``). The LLM then
echoed ``0`` verbatim to Sales — exactly the live failure a T5.6
run on the same dev DB reproduced with 30,000,000.

These tests pin the resolution order WITHOUT touching MongoDB:
``compute_pricing`` is exercised with a fake repository, so the
seed-data side-effects of an integration test are not a risk.
"""
from __future__ import annotations

import asyncio
import os
import sys
from unittest.mock import patch

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest

from services.rule_engine import pricing as re_pricing


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro) if False else asyncio.run(coro)


# ---------------------------------------------------------------------------
# 1) variants[] is the canonical source when product["price"] is missing
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_active_product_reads_price_from_first_variant():
    from repositories import policies

    async def _empty(*args, **kwargs): return None
    async def _none_list(*args, **kwargs): return []

    product = {
        "id": "P1",
        "name": "iPhone 18 Pro 256GB",
        "status": "Active",
        # NOTE: no root-level "price" — canonical T1.x shape.
        "variants": [
            {"variant_sku": "V256-XAM", "storage": "256GB", "color": "Xam",
             "price": 30_000_000.0, "stock_qty": 45},
            {"variant_sku": "V512-BAC", "storage": "512GB", "color": "Bac",
             "price": 35_000_000.0, "stock_qty": 18},
        ],
    }
    with patch.object(policies, "price_list_repo") as plr, \
         patch.object(policies, "discount_policy_repo") as dpr:
        plr.get_active.side_effect = _empty
        dpr.get_active.side_effect = _none_list
        result = await re_pricing.compute_pricing(product=product, qty=1)
    assert result.data_error is False
    assert result.list_price == 30_000_000.0
    assert result.total_price == 30_000_000.0


@pytest.mark.asyncio
async def test_legacy_root_price_still_works():
    """Backwards-compat: legacy seed_data sets product['price'] directly.

    The fix must NOT regress the old shape. Both sources can coexist
    in a single corpus, so the resolution is "root first, then
    variants", not "variants only".
    """
    from repositories import policies

    async def _empty(*args, **kwargs): return None
    async def _none_list(*args, **kwargs): return []

    product = {
        "id": "P1", "status": "Active",
        "price": 100.0,  # legacy shape
        "variants": [{"price": 999.0}],
    }
    with patch.object(policies, "price_list_repo") as plr, \
         patch.object(policies, "discount_policy_repo") as dpr:
        plr.get_active.side_effect = _empty
        dpr.get_active.side_effect = _none_list
        result = await re_pricing.compute_pricing(product=product, qty=3)
    assert result.data_error is False
    assert result.list_price == 100.0
    assert result.total_price == 300.0


# ---------------------------------------------------------------------------
# 2) Active product with NO price anywhere -> data_error
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_active_product_with_no_price_is_data_error():
    """Both shapes missing, no override from the policy repo.

    The product IS Active (i.e. the rule engine MUST report on it) but
    neither ``product['price']`` nor any variant carries a positive
    number. Flag ``data_error=True`` and do NOT touch the discount
    policy — there is nothing to discount and "0 đồng" is not a price
    we want Sales to see.
    """
    from repositories import policies

    async def _explode(*args, **kwargs):
        raise AssertionError("policy repo should not be queried on data_error")

    product = {"id": "P1", "status": "Active"}  # no price anywhere
    with patch.object(policies, "price_list_repo") as plr, \
         patch.object(policies, "discount_policy_repo") as dpr:
        plr.get_active.side_effect = _explode
        dpr.get_active.side_effect = _explode
        result = await re_pricing.compute_pricing(product=product, qty=1)
    assert result.data_error is True
    assert result.list_price == 0.0
    assert result.discount_percent == 0.0
    assert result.total_price is None
    assert result.unit_price_after_discount is None


@pytest.mark.asyncio
async def test_zero_price_in_root_and_zero_in_variants_is_data_error():
    """A root price of 0 is treated as "missing" — same outcome."""
    from repositories import policies

    async def _explode(*args, **kwargs):
        raise AssertionError("policy repo should not be queried on data_error")

    product = {
        "id": "P1", "status": "Active",
        "price": 0,
        "variants": [{"price": 0}],
    }
    with patch.object(policies, "price_list_repo") as plr, \
         patch.object(policies, "discount_policy_repo") as dpr:
        plr.get_active.side_effect = _explode
        dpr.get_active.side_effect = _explode
        result = await re_pricing.compute_pricing(product=product, qty=1)
    assert result.data_error is True


@pytest.mark.asyncio
async def test_first_positive_variant_wins_even_if_later_are_cheaper():
    """Variants can be in any order; the first non-zero price wins.

    A canonical product is typically sorted cheapest-first by storage
    size, but the code must not assume that. If the canonical 256GB
    variant is listed at the top with its real price and a $0 dummy
    follows, we want the real one.
    """
    from repositories import policies

    async def _empty(*args, **kwargs): return None
    async def _none_list(*args, **kwargs): return []

    product = {
        "id": "P1", "status": "Active",
        "variants": [
            {"price": 30_000_000.0},
            {"price": 0.0},
            {"price": 99.0},
        ],
    }
    with patch.object(policies, "price_list_repo") as plr, \
         patch.object(policies, "discount_policy_repo") as dpr:
        plr.get_active.side_effect = _empty
        dpr.get_active.side_effect = _none_list
        result = await re_pricing.compute_pricing(product=product, qty=2)
    assert result.data_error is False
    assert result.list_price == 30_000_000.0


# ---------------------------------------------------------------------------
# 3) F-block emits the Vietnamese error line, never "Giá niêm yết: 0đ/sp"
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_fblock_renders_data_error_line_not_zero_dong():
    from services.rule_engine.facts import _pricing_result_to_facts
    from services.rule_engine.pricing import PricingResult

    result = PricingResult(
        product_id="P1", qty=1, list_price=0.0, data_error=True,
    )
    facts = _pricing_result_to_facts(result)
    # Exactly one Vietnamese error line; no "0 đồng" line at all.
    assert len(facts) == 1
    assert "giá sản phẩm chưa hợp lệ" in facts[0].text
    assert "0 đồng" not in facts[0].text
    assert "0đ" not in facts[0].text
    # And critically: NOT the pre-fix zero-price line.
    assert "Giá niêm yết: 0" not in facts[0].text


@pytest.mark.asyncio
async def test_fblock_renders_normal_price_when_no_data_error():
    from services.rule_engine.facts import _pricing_result_to_facts
    from services.rule_engine.pricing import PricingResult

    result = PricingResult(
        product_id="P1", qty=1, list_price=30_000_000.0, data_error=False,
    )
    facts = _pricing_result_to_facts(result)
    assert any("Giá niêm yết: 30,000,000đ" in f.text for f in facts)
    assert not any("giá sản phẩm chưa hợp lệ" in f.text for f in facts)


# ---------------------------------------------------------------------------
# 4) Validator FALLBACKs on the data-error marker in the F-block
# ---------------------------------------------------------------------------

def test_validator_falls_back_when_fblock_reports_data_error():
    from services.answer_validator import validate_answer

    # The marker the F-block renderer emits is the exact Vietnamese
    # phrase in ``facts.py`` (with diacritics). The validator greps
    # the SAME phrase, so the test must too — an ASCII "chua hop le"
    # will silently miss the mark and the assertion will fail for
    # the wrong reason. Keeping the literal text here doubles as a
    # tripwire if a future refactor rewrites either side.
    f_block = (
        "[SỰ KIỆN ĐÃ XÁC MINH — nguồn: snapshot v1]\n"
        "--- GIÁ & CHIẾT KHẤU ---\n"
        "LỖI DỮ LIỆU: giá sản phẩm chưa hợp lệ "
        "(không có giá niêm yết trong cơ sở tri thức).\n"
    )
    # The LLM happily echoes a wrong number — that is exactly the
    # situation the data_error marker is supposed to catch.
    answer = "Sản phẩm có giá 0 đồng, không có chiết khấu."

    out = validate_answer(
        answer=answer, build=None, f_block_text=f_block,
        citations=[], llm_outcome="OK",
    )
    assert out.outcome == "FALLBACK"
    assert any("giá sản phẩm chưa hợp lệ" in w for w in out.warnings)
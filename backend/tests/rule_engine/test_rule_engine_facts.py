"""T2.1 — Unit tests for ``services.rule_engine.facts``."""
from __future__ import annotations

import os
import sys

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest

from schemas import BuildItem
from services.rule_engine.facts import (
    Fact,
    collect_compatibility_facts,
    collect_power_facts,
    render_facts,
)


def _product(pid: str, name: str, status: str = "Active", **kwargs) -> dict:
    return {
        "id": pid,
        "name": name,
        "price": kwargs.get("price", 100.0),
        "status": status,
        "compatibility_tags": kwargs.get("tags", {"socket": "AM5", "memory": "DDR5"}),
        "specifications": kwargs.get("specs", {}),
    }


async def _noop_pricing_lookup(
    *, product, qty: int, category_id=None, as_of=None
):
    """No-DB pricing for the pure unit tests under tests/rule_engine/.

    Mirrors compute_pricing's BR-05 behaviour so the F-block renders
    without a Mongo connection. The DB-backed pricing path is covered
    by ``test_br05_discontinued_excluded.py``.
    """
    from services.rule_engine.pricing import PricingResult
    is_disc = product.get("status") == "Discontinued"
    price = float(product.get("price") or 0.0)
    return PricingResult(
        product_id=str(product.get("id") or product.get("_id") or ""),
        qty=qty,
        list_price=price,
        discontinued=is_disc,
        unit_price_after_discount=None if is_disc else price,
        total_price=None if is_disc else round(price * qty, 2),
    )


# ---------------------------------------------------------------------------
# Fact dataclass
# ---------------------------------------------------------------------------

class TestFactDataclass:
    def test_make_creates_with_required_source_kind(self):
        f = Fact.make("hello", source_kind="product")
        assert f.text == "hello"
        assert f.source_kind == "product"
        assert f.source_version_no is None

    def test_make_carries_version_no(self):
        f = Fact.make(
            "price", source_kind="price_list",
            source_id="pl-1", source_version_no=2,
        )
        assert f.source_version_no == 2
        assert f.source_id == "pl-1"


# ---------------------------------------------------------------------------
# render_facts — pure-sync part (compatibility + power)
# ---------------------------------------------------------------------------

class TestRenderFactsCompatibility:
    @pytest.mark.asyncio
    async def test_no_discontinued_no_message(self):
        prods = [
            _product("c", "Ryzen", tags={"socket": "AM5", "memory": "DDR5"}),
            _product("m", "B650", tags={"socket": "AM5", "memory": "DDR5"}),
        ]
        text = await render_facts(
            products=prods,
            build_items=[
                BuildItem(category="cpu", product_id="c"),
                BuildItem(category="motherboard", product_id="m"),
            ],
            snapshot_version=1,
            pricing_lookup=_noop_pricing_lookup,
        )
        assert "[SỰ KIỆN ĐÃ XÁC MINH" in text
        assert "snapshot v1" in text
        # No BR-05 message.
        assert "BR-05" not in text

    @pytest.mark.asyncio
    async def test_discontinued_emits_blocker_line_no_price(self):
        prods = [
            _product(
                "old", "Old HDD", status="Discontinued",
                price=89.99,
            ),
        ]
        text = await render_facts(
            products=prods,
            build_items=[BuildItem(category="hdd", product_id="old")],
            qty=1,
            snapshot_version=1,
            pricing_lookup=_noop_pricing_lookup,
        )
        assert "BR-05" in text
        # The Discontinued product still surfaces its list_price (rounded to 0dp).
        assert "90đ/sp" in text
        # But no discount line and no total line.
        assert "Bậc chiết khấu" not in text
        assert "Thành tiền" not in text

    @pytest.mark.asyncio
    async def test_socket_mismatch_emits_error(self):
        prods = [
            _product("c", "Ryzen", tags={"socket": "AM5"}),
            _product("m", "Z790", tags={"socket": "LGA1700"}),
        ]
        text = await render_facts(
            products=prods,
            build_items=[
                BuildItem(category="cpu", product_id="c"),
                BuildItem(category="motherboard", product_id="m"),
            ],
            snapshot_version=3,
            pricing_lookup=_noop_pricing_lookup,
        )
        assert "Incompatible Sockets" in text
        assert "AM5" in text
        assert "LGA1700" in text
        assert "snapshot v3" in text


class TestRenderFactsPower:
    @pytest.mark.asyncio
    async def test_cpu_emits_power_section(self):
        prods = [
            _product("c", "Ryzen 7800X3D", tags={"socket": "AM5", "tdp_watts": 120}),
        ]
        text = await render_facts(
            products=prods,
            build_items=[BuildItem(category="cpu", product_id="c")],
            snapshot_version=1,
            pricing_lookup=_noop_pricing_lookup,
        )
        assert "TỔNG TDP" in text.upper() or "Tổng TDP" in text
        assert "PSU" in text
        # 80W base + 120W TDP = 200W total
        assert "200W" in text
        # Recommended PSU = 200 * 1.30 = 260W
        assert "260W" in text


class TestRenderFactsHeader:
    @pytest.mark.asyncio
    async def test_header_always_present(self):
        text = await render_facts(
            products=[],
            build_items=[],
            snapshot_version=42,
            pricing_lookup=_noop_pricing_lookup,
        )
        assert "snapshot v42" in text

    @pytest.mark.asyncio
    async def test_header_uses_question_mark_when_no_version(self):
        text = await render_facts(
            products=[],
            build_items=[],
            snapshot_version=None,
            pricing_lookup=_noop_pricing_lookup,
        )
        assert "snapshot v?" in text


# ---------------------------------------------------------------------------
# Sync helpers
# ---------------------------------------------------------------------------

class TestCollectCompatibilityFacts:
    def test_discontinued_returns_blocker_fact(self):
        prods = [_product("p", "X", status="Discontinued")]
        facts_out = collect_compatibility_facts(
            [BuildItem(category="cpu", product_id="p")],
            products=prods,
        )
        assert facts_out
        assert any("BR-05" in f.text for f in facts_out)

    def test_empty_items_returns_empty_list(self):
        assert collect_compatibility_facts([]) == []


class TestCollectPowerFacts:
    def test_cpu_returns_power_facts(self):
        prods = [_product("c", "Ryzen", tags={"socket": "AM5", "tdp_watts": 100})]
        facts_out = collect_power_facts(
            products=prods,
            build_items=[BuildItem(category="cpu", product_id="c")],
        )
        assert facts_out
        assert any("Tổng TDP" in f.text for f in facts_out)
        assert any("PSU khuyến nghị" in f.text for f in facts_out)

"""T2.1b — Warranty + stock checks."""
from __future__ import annotations

import os
import sys

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest

from services.rule_engine.stock import check_stock_sufficient
from services.rule_engine.warranty import resolve_warranty


# resolve_warranty ------------------------------------------------------------

class TestResolveWarranty:
    def test_chinh_hang_12_months(self):
        product = {
            "id": "P1",
            "name": "iPhone 18 Pro",
            "warranty": {"months": 12, "type": "ChinhHang"},
        }
        wr = resolve_warranty(product)
        assert wr.months == 12
        assert wr.type == "ChinhHang"
        assert "12 tháng chính hãng" in wr.to_fact_text("iPhone 18 Pro")

    def test_nhap_khau_different_months(self):
        product_ch = {
            "id": "P1",
            "name": "iPhone 18 Pro",
            "warranty": {"months": 12, "type": "ChinhHang"},
        }
        product_nk = {
            "id": "P2",
            "name": "iPhone 18 Pro",
            "warranty": {"months": 6, "type": "NhapKhau"},
        }
        assert resolve_warranty(product_ch).months != resolve_warranty(product_nk).months
        assert resolve_warranty(product_nk).type == "NhapKhau"

    def test_missing_warranty_defaults_to_12_chinh_hang(self):
        product = {"id": "P1", "name": "X"}
        wr = resolve_warranty(product)
        assert wr.months == 12
        assert wr.type == "ChinhHang"

    def test_unknown_type_falls_back_to_chinh_hang(self):
        product = {"id": "P1", "name": "X", "warranty": {"months": 12, "type": "ParallelImport"}}
        assert resolve_warranty(product).type == "ChinhHang"

    def test_conditions_doc_id_carried(self):
        product = {
            "id": "P1",
            "name": "X",
            "warranty": {"months": 12, "type": "ChinhHang", "conditions_doc_id": "DOC-1"},
        }
        wr = resolve_warranty(product)
        assert wr.conditions_doc_id == "DOC-1"
        assert "v" in wr.to_fact_text("X")


# check_stock_sufficient ------------------------------------------------------

class TestStock:
    def _product(self, stock, sku="VAR1"):
        return {
            "id": "P1",
            "name": "Phone",
            "variants": [{"variant_sku": sku, "storage": "256GB", "price": 100, "stock_qty": stock}],
        }

    def test_qty_exceeds_stock_returns_error(self):
        issue = check_stock_sufficient(self._product(12), qty=30)
        assert issue is not None and issue.level == "error"
        assert "12" in issue.message and "30" in issue.message

    def test_near_threshold_returns_warning(self):
        # stock=10, qty=9 → 1 left = 10% (<20%) → warning
        issue = check_stock_sufficient(self._product(10), qty=9)
        assert issue is not None and issue.level == "warning"

    def test_safe_returns_info(self):
        # stock=100, qty=30 → 70 left = 70% (>20%) → info
        issue = check_stock_sufficient(self._product(100), qty=30)
        assert issue is not None and issue.level == "info"

    def test_variant_sku_filters_to_specific_variant(self):
        product = {
            "id": "P1",
            "name": "Phone",
            "variants": [
                {"variant_sku": "A", "price": 100, "stock_qty": 5},
                {"variant_sku": "B", "price": 100, "stock_qty": 50},
            ],
        }
        issue = check_stock_sufficient(product, qty=10, variant_sku="A")
        assert issue is not None and issue.level == "error"
        issue_b = check_stock_sufficient(product, qty=10, variant_sku="B")
        assert issue_b is not None and issue_b.level == "info"

    def test_no_stock_field_returns_none(self):
        assert check_stock_sufficient({"name": "X"}, qty=1) is None

    def test_zero_qty_returns_none(self):
        assert check_stock_sufficient(self._product(10), qty=0) is None

    def test_none_product_returns_none(self):
        assert check_stock_sufficient(None, qty=1) is None

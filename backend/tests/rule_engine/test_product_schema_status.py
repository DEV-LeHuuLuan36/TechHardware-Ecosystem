"""T2.1 — Schema tests for the new ``status`` field on Product."""
from __future__ import annotations

import os
import sys

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest
from pydantic import ValidationError

from schemas import ProductBase, ProductResponse, ProductUpdate


class TestProductStatus:
    def test_default_is_active(self):
        p = ProductBase(
            name="X", slug="x", category_id="c", brand="B", price=1.0
        )
        assert p.status == "Active"

    def test_accepts_discontinued(self):
        p = ProductBase(
            name="X", slug="x", category_id="c", brand="B", price=1.0,
            status="Discontinued",
        )
        assert p.status == "Discontinued"

    def test_rejects_unknown_status(self):
        with pytest.raises(ValidationError):
            ProductBase(
                name="X", slug="x", category_id="c", brand="B", price=1.0,
                status="OutOfStock",
            )

    def test_product_update_accepts_status(self):
        u = ProductUpdate(status="Discontinued")
        assert u.status == "Discontinued"

    def test_product_update_optional_status(self):
        u = ProductUpdate()
        assert u.status is None

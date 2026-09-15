"""T2.1b — Schema tests for the new product schema (model_family, variants[], etc.)."""
from __future__ import annotations

import os
import sys

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest
from pydantic import ValidationError

from schemas import (
    ProductBase,
    ProductResponse,
    ProductUpdate,
    VariantSpec,
    WarrantySpec,
)


class TestProductStatus:
    def test_default_is_active(self):
        p = ProductBase(
            name="iPhone 18 Pro",
            slug="iphone-18-pro",
            category_id="phone",
            brand="Apple",
            sku="APPLE-IP18P",
            model_family="iPhone 18 Pro",
        )
        assert p.status == "Active"

    def test_accepts_discontinued(self):
        p = ProductBase(
            name="X",
            slug="x",
            category_id="c",
            brand="B",
            sku="S-X",
            model_family="X",
            status="Discontinued",
        )
        assert p.status == "Discontinued"

    def test_rejects_unknown_status(self):
        with pytest.raises(ValidationError):
            ProductBase(
                name="X",
                slug="x",
                category_id="c",
                brand="B",
                sku="S-X",
                model_family="X",
                status="OutOfStock",
            )


class TestVariants:
    def test_variant_spec_requires_sku_and_price(self):
        with pytest.raises(ValidationError):
            VariantSpec(variant_sku="V1")  # missing price

    def test_variant_rejects_negative_stock(self):
        with pytest.raises(ValidationError):
            VariantSpec(variant_sku="V1", price=1.0, stock_qty=-1)

    def test_product_carries_multiple_variants(self):
        p = ProductBase(
            name="iPhone 18 Pro",
            slug="iphone-18-pro",
            category_id="phone",
            brand="Apple",
            sku="APPLE-IP18P",
            model_family="iPhone 18 Pro",
            variants=[
                VariantSpec(
                    variant_sku="IP18P-256-XAM-VN",
                    storage="256GB",
                    color="Xám",
                    region="VN",
                    price=30000000,
                    stock_qty=45,
                ),
                VariantSpec(
                    variant_sku="IP18P-256-DEN-VN",
                    storage="256GB",
                    color="Đen",
                    region="VN",
                    price=30000000,
                    stock_qty=32,
                ),
            ],
        )
        assert len(p.variants) == 2
        assert p.variants[0].variant_sku == "IP18P-256-XAM-VN"


class TestWarranty:
    def test_default_is_none(self):
        p = ProductBase(
            name="X", slug="x", category_id="c", brand="B",
            sku="S-X", model_family="X",
        )
        assert p.warranty is None

    def test_chinh_hang_accepted(self):
        p = ProductBase(
            name="X", slug="x", category_id="c", brand="B",
            sku="S-X", model_family="X",
            warranty=WarrantySpec(months=12, type="ChinhHang"),
        )
        assert p.warranty.months == 12
        assert p.warranty.type == "ChinhHang"

    def test_unknown_warranty_type_rejected(self):
        with pytest.raises(ValidationError):
            WarrantySpec(months=12, type="ParallelImport")


class TestAccessoryFits:
    def test_accessory_fits_defaults_to_empty_list(self):
        p = ProductBase(
            name="Ốp iPhone 18 Pro",
            slug="op-iphone-18-pro",
            category_id="accessory",
            brand="Apple",
            sku="ACC-OP-IP18P",
            model_family="Ốp iPhone 18 Pro",
        )
        assert p.accessory_fits == []

    def test_accessory_carries_fit_list(self):
        p = ProductBase(
            name="Ốp iPhone 18 Series",
            slug="op-iphone-18-series",
            category_id="accessory",
            brand="Apple",
            sku="ACC-OP-IP18S",
            model_family="Ốp iPhone 18 Series",
            accessory_fits=["iPhone 18 Pro", "iPhone 18 Pro Max"],
        )
        assert "iPhone 18 Pro" in p.accessory_fits

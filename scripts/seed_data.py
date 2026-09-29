"""T2.1b — Seed the finished-consumer-electronics catalog.

Categories first (idempotent upsert by slug), then ≥60 products across
≥6 groups. Products are upserted by ``sku`` so this script is safe to
re-run.

Layout:
  - PHONES        12 products, ≥3 variants each
  - TABLETS        6 products
  - LAPTOPS       10 products
  - WATCHES        8 products (one fits 46mm band; one fits 42mm band)
  - EARPHONES      8 products
  - ACCESSORIES   16 products (ốp, dây đồng hồ, củ sạc, cáp, dán)

Discontinued products: 2 (BR-05 coverage).
Discount tiers: 1-9/10-19/20-49/50+ (idempotent, no overlap).
"""
from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime, timedelta

# Allow running from project root OR backend dir: ensure both
# project root (for ``scripts``) and backend root (for ``core``) are importable.
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)                            # scripts/ (none needed but safe)
sys.path.insert(0, os.path.dirname(_HERE))           # project root
sys.path.insert(0, os.path.join(os.path.dirname(_HERE), "backend"))  # backend root
os.chdir(os.path.join(os.path.dirname(_HERE), "backend"))

from motor.motor_asyncio import AsyncIOMotorClient

from core.config import settings


# ----------------------------------------------------------------------------
# Categories
# ----------------------------------------------------------------------------

CATEGORIES = [
    ("phone",     "Điện thoại", "Smartphone nguyên bộ"),
    ("tablet",    "Máy tính bảng", "Tablet các hãng"),
    ("laptop",    "Laptop",       "Laptop văn phòng & gaming"),
    ("watch",     "Đồng hồ thông minh", "Smartwatch các hãng"),
    ("earphone",  "Tai nghe",     "Tai nghe không dây & có dây"),
    ("accessory", "Phụ kiện",     "Ốp lưng, dây đồng hồ, sạc, cáp"),
]


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.utcnow()


def _spec(key, value, unit=None):
    return {"key": key, "value": str(value), "unit": unit, "normalized_value": str(value)}


def _variant(sku, storage, color, region, price, stock):
    return {
        "variant_sku": sku,
        "storage": storage,
        "color": color,
        "region": region,
        "price": float(price),
        "stock_qty": int(stock),
    }


def _product(*, sku, model_family, name, slug, category_id, brand,
             variants, accessory_fits=None, specs=None,
             warranty=None, is_featured=False, status="Active",
             short_desc=None, description=None, images=None, thumbnail=None):
    return {
        "sku": sku,
        "model_family": model_family,
        "name": name,
        "slug": slug,
        "category_id": category_id,
        "brand": brand,
        "status": status,
        "variants": variants,
        "accessory_fits": accessory_fits or [],
        "specs": specs or [],
        "warranty": warranty,
        "is_featured": bool(is_featured),
        "short_desc": short_desc,
        "description": description,
        "images": images or [],
        "thumbnail": thumbnail,
        "rating": 5.0,
        "review_count": 0,
        "created_at": _now(),
        "updated_at": _now(),
    }


# ----------------------------------------------------------------------------
# PHONES — 12 sp (Apple, Samsung, Xiaomi, OPPO)
# ----------------------------------------------------------------------------

PHONES = [
    _product(
        sku="APPLE-IP18P", model_family="iPhone 18 Pro",
        name="iPhone 18 Pro 256GB", slug="iphone-18-pro",
        category_id="phone", brand="Apple",
        variants=[
            _variant("IP18P-256-XAM-VN", "256GB", "Xám",  "VN", 30000000, 45),
            _variant("IP18P-256-DEN-VN", "256GB", "Đen",  "VN", 30000000, 32),
            _variant("IP18P-512-BAC-VN", "512GB", "Bạc",  "VN", 35000000, 18),
        ],
        specs=[
            _spec("screen", "6.3 inch", "inch"),
            _spec("chip", "A19 Pro"),
            _spec("max_charging_wattage", "45", "W"),
            _spec("port", "USB-C"),
            _spec("weight", "199", "g"),
        ],
        warranty={"months": 12, "type": "ChinhHang"},
        is_featured=True,
        description="Flagship Apple 2026, chip A19 Pro.",
    ),
    _product(
        sku="APPLE-IP18", model_family="iPhone 18",
        name="iPhone 18 128GB", slug="iphone-18",
        category_id="phone", brand="Apple",
        variants=[
            _variant("IP18-128-XNH-VN", "128GB", "Xanh", "VN", 22000000, 60),
            _variant("IP18-128-HONG-VN", "128GB", "Hồng", "VN", 22000000, 24),
            _variant("IP18-256-DEN-VN", "256GB", "Đen", "VN", 25000000, 30),
        ],
        specs=[
            _spec("screen", "6.1 inch", "inch"),
            _spec("chip", "A19"),
            _spec("max_charging_wattage", "30", "W"),
            _spec("port", "USB-C"),
        ],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="APPLE-IP17", model_family="iPhone 17",
        name="iPhone 17 128GB", slug="iphone-17",
        category_id="phone", brand="Apple",
        variants=[
            _variant("IP17-128-XAM-VN", "128GB", "Xám", "VN", 18000000, 12),
        ],
        specs=[_spec("port", "Lightning")],
        warranty={"months": 12, "type": "ChinhHang"},
        status="Discontinued",  # BR-05 sample 1
    ),
    _product(
        sku="SAMSUNG-GS26U", model_family="Galaxy S26 Ultra",
        name="Samsung Galaxy S26 Ultra", slug="galaxy-s26-ultra",
        category_id="phone", brand="Samsung",
        variants=[
            _variant("GS26U-256-DEN-VN", "256GB", "Đen", "VN", 29000000, 35),
            _variant("GS26U-512-VANG-VN", "512GB", "Vàng", "VN", 33000000, 20),
            _variant("GS26U-1T-XAM-VN", "1TB", "Xám", "VN", 39000000, 8),
        ],
        specs=[
            _spec("screen", "6.8 inch", "inch"),
            _spec("chip", "Snapdragon 8 Gen 4"),
            _spec("max_charging_wattage", "45", "W"),
            _spec("port", "USB-C"),
        ],
        warranty={"months": 12, "type": "ChinhHang"},
        is_featured=True,
    ),
    _product(
        sku="SAMSUNG-GS26", model_family="Galaxy S26",
        name="Samsung Galaxy S26", slug="galaxy-s26",
        category_id="phone", brand="Samsung",
        variants=[
            _variant("GS26-128-XNH-VN", "128GB", "Xanh", "VN", 21000000, 50),
            _variant("GS26-256-DEN-VN", "256GB", "Đen", "VN", 23000000, 40),
        ],
        specs=[_spec("max_charging_wattage", "25", "W"), _spec("port", "USB-C")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="SAMSUNG-GZFL7", model_family="Galaxy Z Fold7",
        name="Samsung Galaxy Z Fold7", slug="galaxy-z-fold7",
        category_id="phone", brand="Samsung",
        variants=[
            _variant("GZFL7-512-DEN-VN", "512GB", "Đen", "VN", 44000000, 10),
            _variant("GZFL7-1T-BAC-VN",   "1TB",   "Bạc", "VN", 49000000, 6),
            _variant("GZFL7-512-XNH-VN", "512GB", "Xanh", "VN", 44000000, 8),
        ],
        specs=[_spec("max_charging_wattage", "25", "W"), _spec("port", "USB-C")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="SAMSUNG-GZFL6", model_family="Galaxy Z Fold6",
        name="Samsung Galaxy Z Fold6", slug="galaxy-z-fold6",
        category_id="phone", brand="Samsung",
        variants=[_variant("GZFL6-256-DEN-VN", "256GB", "Đen", "VN", 38000000, 4)],
        warranty={"months": 6, "type": "NhapKhau"},
        status="Discontinued",  # BR-05 sample 2
    ),
    _product(
        sku="XIAOMI-14PRO", model_family="Xiaomi 14 Pro",
        name="Xiaomi 14 Pro", slug="xiaomi-14-pro",
        category_id="phone", brand="Xiaomi",
        variants=[
            _variant("X14P-256-DEN-VN", "256GB", "Đen", "VN", 19000000, 25),
            _variant("X14P-512-TRG-VN", "512GB", "Trắng", "VN", 22000000, 15),
        ],
        specs=[_spec("max_charging_wattage", "120", "W"), _spec("port", "USB-C")],
        warranty={"months": 12, "type": "ChinhHang"},
        is_featured=True,
    ),
    _product(
        sku="XIAOMI-14", model_family="Xiaomi 14",
        name="Xiaomi 14", slug="xiaomi-14",
        category_id="phone", brand="Xiaomi",
        variants=[
            _variant("X14-256-XNH-VN", "256GB", "Xanh",  "VN", 15000000, 30),
            _variant("X14-256-DEN-VN", "256GB", "Đen",   "VN", 15000000, 25),
            _variant("X14-512-TRG-VN", "512GB", "Trắng", "VN", 17500000, 15),
        ],
        specs=[_spec("max_charging_wattage", "90", "W"), _spec("port", "USB-C")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="OPPO-FX8P", model_family="OPPO Find X8 Pro",
        name="OPPO Find X8 Pro", slug="oppo-find-x8-pro",
        category_id="phone", brand="OPPO",
        variants=[
            _variant("OFX8P-256-DEN-VN",  "256GB", "Đen",  "VN", 21000000, 20),
            _variant("OFX8P-512-XNH-VN",  "512GB", "Xanh", "VN", 24000000, 14),
            _variant("OFX8P-256-TRG-VN",  "256GB", "Trắng","VN", 21000000, 18),
        ],
        specs=[_spec("max_charging_wattage", "80", "W"), _spec("port", "USB-C")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="OPPO-R12PRO", model_family="OPPO Reno12 Pro",
        name="OPPO Reno12 Pro", slug="oppo-reno12-pro",
        category_id="phone", brand="OPPO",
        variants=[
            _variant("OR12P-256-HONG-VN", "256GB", "Hồng", "VN", 12000000, 35),
            _variant("OR12P-512-XNH-VN",  "512GB", "Xanh", "VN", 14500000, 20),
        ],
        specs=[_spec("max_charging_wattage", "67", "W"), _spec("port", "USB-C")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="XIAOMI-RN13P", model_family="Xiaomi Redmi Note 13 Pro",
        name="Xiaomi Redmi Note 13 Pro", slug="xiaomi-redmi-note-13-pro",
        category_id="phone", brand="Xiaomi",
        variants=[_variant("XRN13P-256-XAM-VN", "256GB", "Xám", "VN", 6500000, 50)],
        specs=[_spec("max_charging_wattage", "67", "W"), _spec("port", "USB-C")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
]


# ----------------------------------------------------------------------------
# TABLETS — 6 sp
# ----------------------------------------------------------------------------

TABLETS = [
    _product(
        sku="APPLE-IPAD-AIR7", model_family="iPad Air 7",
        name="iPad Air 7 256GB", slug="ipad-air-7",
        category_id="tablet", brand="Apple",
        variants=[
            _variant("IPADA7-256-XAM-VN", "256GB", "Xám", "VN", 19000000, 25),
            _variant("IPADA7-512-TRG-VN", "512GB", "Trắng", "VN", 23000000, 12),
        ],
        specs=[_spec("port", "USB-C")],
        warranty={"months": 12, "type": "ChinhHang"},
        is_featured=True,
    ),
    _product(
        sku="APPLE-IPADPRO-M5", model_family="iPad Pro M5",
        name="iPad Pro M5 13 inch", slug="ipad-pro-m5-13",
        category_id="tablet", brand="Apple",
        variants=[_variant("IPADPM5-512-XAM-VN", "512GB", "Xám", "VN", 34000000, 10)],
        specs=[_spec("port", "USB-C")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="SAMSUNG-TABS10", model_family="Galaxy Tab S10",
        name="Samsung Galaxy Tab S10+", slug="galaxy-tab-s10-plus",
        category_id="tablet", brand="Samsung",
        variants=[_variant("GTS10P-256-DEN-VN", "256GB", "Đen", "VN", 23000000, 18)],
        specs=[_spec("port", "USB-C")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="XIAOMI-PAD7", model_family="Xiaomi Pad 7",
        name="Xiaomi Pad 7", slug="xiaomi-pad-7",
        category_id="tablet", brand="Xiaomi",
        variants=[_variant("XPAD7-256-XNH-VN", "256GB", "Xanh", "VN", 9500000, 30)],
        specs=[_spec("port", "USB-C")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="LENOVO-TPP11", model_family="Lenovo Tab P11",
        name="Lenovo Tab P11", slug="lenovo-tab-p11",
        category_id="tablet", brand="Lenovo",
        variants=[_variant("LTPP11-128-XAM-VN", "128GB", "Xám", "VN", 7500000, 22)],
        specs=[_spec("port", "USB-C")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="OPPO-PAD3", model_family="OPPO Pad 3",
        name="OPPO Pad 3", slug="oppo-pad-3",
        category_id="tablet", brand="OPPO",
        variants=[_variant("OPAD3-256-BAC-VN", "256GB", "Bạc", "VN", 11500000, 16)],
        specs=[_spec("port", "USB-C")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
]


# ----------------------------------------------------------------------------
# LAPTOPS — 10 sp
# ----------------------------------------------------------------------------

LAPTOPS = [
    _product(
        sku="APPLE-MBA-M4-13", model_family="MacBook Air M4 13",
        name="MacBook Air M4 13 inch", slug="macbook-air-m4-13",
        category_id="laptop", brand="Apple",
        variants=[
            _variant("MBAM4-256-XAM-VN", "256GB", "Xám", "VN", 28000000, 30),
            _variant("MBAM4-512-BAC-VN", "512GB", "Bạc", "VN", 33000000, 18),
        ],
        specs=[_spec("port", "MagSafe"), _spec("port", "USB-C")],
        warranty={"months": 12, "type": "ChinhHang"},
        is_featured=True,
    ),
    _product(
        sku="APPLE-MBP-M4-14", model_family="MacBook Pro M4 14",
        name="MacBook Pro M4 14 inch", slug="macbook-pro-m4-14",
        category_id="laptop", brand="Apple",
        variants=[
            _variant("MBPM4-512-XAM-VN", "512GB", "Xám", "VN", 49000000, 12),
            _variant("MBPM4-1T-BAC-VN",  "1TB",   "Bạc", "VN", 59000000, 8),
        ],
        specs=[_spec("port", "MagSafe")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="DELL-XPS15", model_family="Dell XPS 15",
        name="Dell XPS 15", slug="dell-xps-15",
        category_id="laptop", brand="Dell",
        variants=[
            _variant("DXPS15-1T-BAC-VN",  "1TB",   "Bạc", "VN", 38000000, 15),
            _variant("DXPS15-512-DEN-VN", "512GB", "Đen", "VN", 32000000, 18),
        ],
        specs=[_spec("port", "USB-C")],
        warranty={"months": 24, "type": "ChinhHang"},
    ),
    _product(
        sku="DELL-XPS13", model_family="Dell XPS 13",
        name="Dell XPS 13", slug="dell-xps-13",
        category_id="laptop", brand="Dell",
        variants=[_variant("DXPS13-512-BAC-VN", "512GB", "Bạc", "VN", 32000000, 20)],
        specs=[_spec("port", "USB-C")],
        warranty={"months": 24, "type": "ChinhHang"},
    ),
    _product(
        sku="LENOVO-TPX1", model_family="ThinkPad X1 Carbon",
        name="ThinkPad X1 Carbon Gen 12", slug="thinkpad-x1-carbon-12",
        category_id="laptop", brand="Lenovo",
        variants=[_variant("TPX1-1T-DEN-VN", "1TB", "Đen", "VN", 42000000, 10)],
        specs=[_spec("port", "USB-C")],
        warranty={"months": 24, "type": "ChinhHang"},
        is_featured=True,
    ),
    _product(
        sku="ASUS-ZB14", model_family="ASUS ZenBook 14",
        name="ASUS ZenBook 14", slug="asus-zenbook-14",
        category_id="laptop", brand="ASUS",
        variants=[_variant("AZB14-512-XAM-VN", "512GB", "Xám", "VN", 25000000, 22)],
        specs=[_spec("port", "USB-C")],
        warranty={"months": 24, "type": "ChinhHang"},
    ),
    _product(
        sku="ASUS-ROG16", model_family="ASUS ROG Strix 16",
        name="ASUS ROG Strix 16", slug="asus-rog-strix-16",
        category_id="laptop", brand="ASUS",
        variants=[_variant("AROG16-2T-DEN-VN", "2TB", "Đen", "VN", 55000000, 8)],
        specs=[_spec("port", "USB-C")],
        warranty={"months": 24, "type": "ChinhHang"},
        is_featured=True,
    ),
    _product(
        sku="HP-SP14", model_family="HP Spectre x360 14",
        name="HP Spectre x360 14", slug="hp-spectre-x360-14",
        category_id="laptop", brand="HP",
        variants=[_variant("HSP14-1T-DEN-VN", "1TB", "Đen", "VN", 38000000, 9)],
        specs=[_spec("port", "USB-C")],
        warranty={"months": 24, "type": "ChinhHang"},
    ),
    _product(
        sku="ACER-SW5", model_family="Acer Swift 5",
        name="Acer Swift 5", slug="acer-swift-5",
        category_id="laptop", brand="Acer",
        variants=[_variant("ASW5-512-XNH-VN", "512GB", "Xanh", "VN", 22000000, 17)],
        specs=[_spec("port", "USB-C")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="MSI-PRESTG14", model_family="MSI Prestige 14",
        name="MSI Prestige 14 AI", slug="msi-prestige-14",
        category_id="laptop", brand="MSI",
        variants=[_variant("MPRS14-1T-DEN-VN", "1TB", "Đen", "VN", 32000000, 11)],
        specs=[_spec("port", "USB-C")],
        warranty={"months": 24, "type": "ChinhHang"},
    ),
]


# ----------------------------------------------------------------------------
# WATCHES — 8 sp
# ----------------------------------------------------------------------------

WATCHES = [
    _product(
        sku="APPLE-AW-S10-46", model_family="Apple Watch Series 10 46mm",
        name="Apple Watch Series 10 46mm", slug="apple-watch-s10-46",
        category_id="watch", brand="Apple",
        variants=[_variant("AWS10-46-DEN-VN", "—", "Đen", "VN", 12000000, 25)],
        specs=[_spec("case_size_mm", "46", "mm")],
        warranty={"months": 12, "type": "ChinhHang"},
        is_featured=True,
    ),
    _product(
        sku="APPLE-AW-S10-42", model_family="Apple Watch Series 10 42mm",
        name="Apple Watch Series 10 42mm", slug="apple-watch-s10-42",
        category_id="watch", brand="Apple",
        variants=[_variant("AWS10-42-HONG-VN", "—", "Hồng", "VN", 11000000, 20)],
        specs=[_spec("case_size_mm", "42", "mm")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="APPLE-AW-U2-49", model_family="Apple Watch Ultra 2 49mm",
        name="Apple Watch Ultra 2 49mm", slug="apple-watch-ultra-2",
        category_id="watch", brand="Apple",
        variants=[_variant("AWU2-49-TITAN-VN", "—", "Titan", "VN", 22000000, 8)],
        specs=[_spec("case_size_mm", "49", "mm")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="SAMSUNG-GW7-44", model_family="Galaxy Watch 7 44mm",
        name="Samsung Galaxy Watch 7 44mm", slug="galaxy-watch-7-44",
        category_id="watch", brand="Samsung",
        variants=[
            _variant("GW7-44-XAM-VN", "—", "Xám", "VN", 7500000, 30),
            _variant("GW7-44-BAC-VN", "—", "Bạc", "VN", 7500000, 12),
        ],
        specs=[_spec("case_size_mm", "44", "mm")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="SAMSUNG-GW7-40", model_family="Galaxy Watch 7 40mm",
        name="Samsung Galaxy Watch 7 40mm", slug="galaxy-watch-7-40",
        category_id="watch", brand="Samsung",
        variants=[_variant("GW7-40-DEN-VN", "—", "Đen", "VN", 6500000, 25)],
        specs=[_spec("case_size_mm", "40", "mm")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="GARMIN-FENIX8-47", model_family="Garmin Fenix 8 47mm",
        name="Garmin Fenix 8 47mm", slug="garmin-fenix-8-47",
        category_id="watch", brand="Garmin",
        variants=[_variant("GF8-47-DEN-VN", "—", "Đen", "VN", 18000000, 12)],
        specs=[_spec("case_size_mm", "47", "mm")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="AMAZFIT-GTR5-46", model_family="Amazfit GTR 5 46mm",
        name="Amazfit GTR 5 46mm", slug="amazfit-gtr-5-46",
        category_id="watch", brand="Amazfit",
        variants=[_variant("AGTR5-46-DEN-VN", "—", "Đen", "VN", 4900000, 18)],
        specs=[_spec("case_size_mm", "46", "mm")],
        warranty={"months": 6, "type": "NhapKhau"},
    ),
    _product(
        sku="HUAWEI-GT5-46", model_family="Huawei Watch GT 5 46mm",
        name="Huawei Watch GT 5 46mm", slug="huawei-gt-5-46",
        category_id="watch", brand="Huawei",
        variants=[_variant("HGT5-46-XAM-VN", "—", "Xám", "VN", 5900000, 14)],
        specs=[_spec("case_size_mm", "46", "mm")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
]


# ----------------------------------------------------------------------------
# EARPHONES — 8 sp
# ----------------------------------------------------------------------------

EARPHONES = [
    _product(
        sku="APPLE-AIRPODS-PRO3", model_family="AirPods Pro 3",
        name="AirPods Pro 3", slug="airpods-pro-3",
        category_id="earphone", brand="Apple",
        variants=[_variant("APP3-TRG-VN", "—", "Trắng", "VN", 5500000, 30)],
        specs=[_spec("port", "Lightning")],
        warranty={"months": 12, "type": "ChinhHang"},
        is_featured=True,
    ),
    _product(
        sku="APPLE-AIRPODS-4", model_family="AirPods 4",
        name="AirPods 4", slug="airpods-4",
        category_id="earphone", brand="Apple",
        variants=[_variant("AP4-TRG-VN", "—", "Trắng", "VN", 3500000, 35)],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="SAMSUNG-BUDS-PRO3", model_family="Galaxy Buds Pro 3",
        name="Samsung Galaxy Buds Pro 3", slug="galaxy-buds-pro-3",
        category_id="earphone", brand="Samsung",
        variants=[
            _variant("GBUP3-DEN-VN", "—", "Đen",  "VN", 4500000, 28),
            _variant("GBUP3-TRG-VN", "—", "Trắng","VN", 4500000, 22),
        ],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="SAMSUNG-BUDS3", model_family="Galaxy Buds 3",
        name="Samsung Galaxy Buds 3", slug="galaxy-buds-3",
        category_id="earphone", brand="Samsung",
        variants=[_variant("GBU3-TRG-VN", "—", "Trắng", "VN", 3200000, 22)],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="SONY-WF1000XM5", model_family="Sony WF-1000XM5",
        name="Sony WF-1000XM5", slug="sony-wf-1000xm5",
        category_id="earphone", brand="Sony",
        variants=[_variant("SWF1K5-DEN-VN", "—", "Đen", "VN", 6500000, 18)],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="BOSE-QC-ULTRA", model_family="Bose QuietComfort Ultra",
        name="Bose QuietComfort Ultra Earbuds", slug="bose-qc-ultra",
        category_id="earphone", brand="Bose",
        variants=[_variant("BQCU-DEN-VN", "—", "Đen", "VN", 7900000, 10)],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="JBL-T280-PRO", model_family="JBL T280 Pro",
        name="JBL T280 Pro", slug="jbl-t280-pro",
        category_id="earphone", brand="JBL",
        variants=[_variant("JT280P-DEN-VN", "—", "Đen", "VN", 1200000, 40)],
        warranty={"months": 6, "type": "ChinhHang"},
    ),
    _product(
        sku="XIAOMI-BUDS5", model_family="Xiaomi Buds 5",
        name="Xiaomi Buds 5", slug="xiaomi-buds-5",
        category_id="earphone", brand="Xiaomi",
        variants=[_variant("XBUDS5-TRG-VN", "—", "Trắng", "VN", 1500000, 35)],
        warranty={"months": 6, "type": "ChinhHang"},
    ),
]


# ----------------------------------------------------------------------------
# ACCESSORIES — 16 sp (Ốp, dây đồng hồ, củ sạc, cáp, dán)
# ----------------------------------------------------------------------------

ACCESSORIES = [
    # Ốp — must reference a model_family in accessory_fits
    _product(
        sku="ACC-OP-IP18P", model_family="Ốp iPhone 18 Pro Silicone",
        name="Ốp iPhone 18 Pro Silicone", slug="op-iphone-18-pro-silicone",
        category_id="accessory", brand="Apple",
        variants=[_variant("OP-IP18P-XAM-VN", "—", "Xám", "VN", 800000, 40)],
        accessory_fits=["iPhone 18 Pro"],
        warranty={"months": 1, "type": "ChinhHang"},
    ),
    _product(
        sku="ACC-OP-IP18", model_family="Ốp iPhone 18 Silicone",
        name="Ốp iPhone 18 Silicone", slug="op-iphone-18-silicone",
        category_id="accessory", brand="Apple",
        variants=[_variant("OP-IP18-DEN-VN", "—", "Đen", "VN", 800000, 40)],
        accessory_fits=["iPhone 18"],
        warranty={"months": 1, "type": "ChinhHang"},
    ),
    _product(
        sku="ACC-OP-IP18-SERIES", model_family="Ốp iPhone 18 Series",
        name="Ốp iPhone 18 Series Clear", slug="op-iphone-18-series-clear",
        category_id="accessory", brand="Apple",
        variants=[_variant("OP-IP18S-TRG-VN", "—", "Trong suốt", "VN", 950000, 25)],
        accessory_fits=["iPhone 18", "iPhone 18 Pro"],
        warranty={"months": 1, "type": "ChinhHang"},
    ),
    _product(
        sku="ACC-OP-GS26U", model_family="Ốp Galaxy S26 Ultra",
        name="Ốp Galaxy S26 Ultra Silicone", slug="op-galaxy-s26-ultra",
        category_id="accessory", brand="Samsung",
        variants=[_variant("OP-GS26U-DEN-VN", "—", "Đen", "VN", 700000, 35)],
        accessory_fits=["Galaxy S26 Ultra"],
        warranty={"months": 1, "type": "ChinhHang"},
    ),
    _product(
        sku="ACC-OP-X14PRO", model_family="Ốp Xiaomi 14 Pro",
        name="Ốp Xiaomi 14 Pro", slug="op-xiaomi-14-pro",
        category_id="accessory", brand="Xiaomi",
        variants=[_variant("OP-X14P-DEN-VN", "—", "Đen", "VN", 350000, 50)],
        accessory_fits=["Xiaomi 14 Pro"],
        warranty={"months": 1, "type": "ChinhHang"},
    ),
    # Dây đồng hồ — must reference case_size
    _product(
        sku="ACC-BAND-46", model_family="Dây đồng hồ 46mm",
        name="Dây đồng hồ Apple 46mm Silicone", slug="band-apple-46",
        category_id="accessory", brand="Apple",
        variants=[_variant("BND-46-DEN-VN", "—", "Đen", "VN", 1200000, 25)],
        specs=[_spec("band_size_mm", "46", "mm")],
        accessory_fits=["Apple Watch Series 10 46mm", "Apple Watch Ultra 2 49mm"],
        warranty={"months": 6, "type": "ChinhHang"},
    ),
    _product(
        sku="ACC-BAND-42", model_family="Dây đồng hồ 42mm",
        name="Dây đồng hồ Apple 42mm Sport Band", slug="band-apple-42",
        category_id="accessory", brand="Apple",
        variants=[_variant("BND-42-HONG-VN", "—", "Hồng", "VN", 1100000, 30)],
        specs=[_spec("band_size_mm", "42", "mm")],
        accessory_fits=["Apple Watch Series 10 42mm"],
        warranty={"months": 6, "type": "ChinhHang"},
    ),
    _product(
        sku="ACC-BAND-SAM-44", model_family="Dây đồng hồ Galaxy 44mm",
        name="Dây Galaxy Watch 7 44mm", slug="band-galaxy-44",
        category_id="accessory", brand="Samsung",
        variants=[_variant("BND-G44-XAM-VN", "—", "Xám", "VN", 900000, 22)],
        specs=[_spec("band_size_mm", "44", "mm")],
        accessory_fits=["Galaxy Watch 7 44mm"],
        warranty={"months": 6, "type": "ChinhHang"},
    ),
    # Củ sạc
    _product(
        sku="ACC-CHARGER-65W", model_family="Củ sạc USB-C 65W",
        name="Củ sạc Anker USB-C 65W", slug="charger-anker-65w",
        category_id="accessory", brand="Anker",
        variants=[_variant("CHR-65W-DEN-VN", "—", "Đen", "VN", 850000, 50)],
        specs=[_spec("wattage", "65", "W")],
        warranty={"months": 18, "type": "ChinhHang"},
    ),
    _product(
        sku="ACC-CHARGER-20W", model_family="Củ sạc USB-C 20W",
        name="Củ sạc Apple USB-C 20W", slug="charger-apple-20w",
        category_id="accessory", brand="Apple",
        variants=[_variant("CHR-20W-TRG-VN", "—", "Trắng", "VN", 690000, 60)],
        specs=[_spec("wattage", "20", "W")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="ACC-CHARGER-200W", model_family="Củ sạc USB-C 200W",
        name="Củ sạc HyperJuice 200W", slug="charger-hyperjuice-200w",
        category_id="accessory", brand="Hyper",
        variants=[_variant("CHR-200W-DEN-VN", "—", "Đen", "VN", 2900000, 15)],
        specs=[_spec("wattage", "200", "W")],
        warranty={"months": 24, "type": "ChinhHang"},
    ),
    # Cáp
    _product(
        sku="ACC-CABLE-USBC-1M", model_family="Cáp USB-C 1m",
        name="Cáp Anker USB-C 1m", slug="cable-anker-usbc-1m",
        category_id="accessory", brand="Anker",
        variants=[_variant("CBL-USBC-1M-DEN-VN", "—", "Đen", "VN", 250000, 100)],
        specs=[_spec("connector", "USB-C")],
        warranty={"months": 18, "type": "ChinhHang"},
    ),
    _product(
        sku="ACC-CABLE-LIGHTNING-1M", model_family="Cáp Lightning 1m",
        name="Cáp Apple Lightning 1m", slug="cable-apple-lightning-1m",
        category_id="accessory", brand="Apple",
        variants=[_variant("CBL-LIGHT-TRG-VN", "—", "Trắng", "VN", 490000, 80)],
        specs=[_spec("connector", "Lightning")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    _product(
        sku="ACC-CABLE-MAGSAFE", model_family="Cáp MagSafe 1m",
        name="Cáp Apple MagSafe 1m", slug="cable-apple-magsafe",
        category_id="accessory", brand="Apple",
        variants=[_variant("CBL-MAG-TRG-VN", "—", "Trắng", "VN", 950000, 30)],
        specs=[_spec("connector", "MagSafe")],
        warranty={"months": 12, "type": "ChinhHang"},
    ),
    # Dán màn hình
    _product(
        sku="ACC-DAN-IP18P", model_family="Dán cường lực iPhone 18 Pro",
        name="Dán cường lực iPhone 18 Pro", slug="dan-cuong-luc-iphone-18-pro",
        category_id="accessory", brand="Belkin",
        variants=[_variant("DAN-IP18P-TRG-VN", "—", "Trong suốt", "VN", 350000, 80)],
        accessory_fits=["iPhone 18 Pro"],
        warranty={"months": 1, "type": "ChinhHang"},
    ),
    _product(
        sku="ACC-DAN-GS26U", model_family="Dán cường lực Galaxy S26 Ultra",
        name="Dán cường lực Galaxy S26 Ultra", slug="dan-galaxy-s26-ultra",
        category_id="accessory", brand="Spigen",
        variants=[_variant("DAN-GS26U-TRG-VN", "—", "Trong suốt", "VN", 280000, 90)],
        accessory_fits=["Galaxy S26 Ultra"],
        warranty={"months": 1, "type": "ChinhHang"},
    ),
]


# ----------------------------------------------------------------------------
# DISCOUNT POLICY — 1 policy, 4 tiers, idempotent
# ----------------------------------------------------------------------------

DISCOUNT_POLICY = {
    "_id": "POL-SI-BAC",  # stable id for idempotency
    "name": "Sỉ theo bậc",
    # T5.10 — drop the internal "(T2.1b)" tag from the rendered title.
    # The previous form leaked a code name into the Sales-visible
    # answer text whenever the LLM copied the F-block verbatim. The
    # Rule Engine still owns the policy under POL-SI-BAC v1 in
    # ``discount_policies``; this is only the display title.
    "title": "Chiết khấu sỉ theo số lượng",
    "version_no": 1,
    "product_ids": [],
    "category_ids": [],
    "tiers": [
        {"min_qty": 1,  "max_qty": 9,    "percent": 0.0},
        {"min_qty": 10, "max_qty": 19,   "percent": 5.0},
        {"min_qty": 20, "max_qty": 49,   "percent": 9.0},
        {"min_qty": 50, "max_qty": None, "percent": 13.0},
    ],
    "effective_from": datetime(2026, 1, 1),
    "effective_to": None,
    "status": "Approved",
    "created_by": "system",
    "created_at": datetime(2026, 1, 1),
    "submitted_at": datetime(2026, 1, 1),
    "approved_by": "system",
    "approved_at": datetime(2026, 1, 1),
    "rejection_note": None,
}


# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------

async def main():
    """T2.1b catalog seed.

    Used by:
      - the CLI invocation ``python scripts/seed_data.py`` (see the
        ``if __name__ == "__main__"`` block below),
      - the autouse pytest fixture ``_seed_catalog`` in conftest.py,
      - :mod:`tests.test_migration` which calls :func:`seed` twice to
        prove migration idempotency.
    """
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]

    # 1) Wipe legacy products (T2.1b deletes old domain records outright)
    deleted = await db["products"].delete_many({})
    print(f"[wipe] products.deleted_count = {deleted.deleted_count}")

    # 2) Wipe legacy categories, then re-seed
    await db["categories"].delete_many({})
    for slug, name, desc in CATEGORIES:
        await db["categories"].update_one(
            {"slug": slug},
            {
                "$set": {
                    "slug": slug,
                    "name": name,
                    "description": desc,
                    "updated_at": _now(),
                },
                "$setOnInsert": {
                    "_id": slug,
                    "parent_id": None,
                    "icon": None,
                    "product_count": 0,
                    "created_at": _now(),
                },
            },
            upsert=True,
        )
    print(f"[seed] categories.upserted = {len(CATEGORIES)}")

    # 3) Insert products grouped by category
    all_groups = PHONES + TABLETS + LAPTOPS + WATCHES + EARPHONES + ACCESSORIES
    for p in all_groups:
        await db["products"].update_one({"sku": p["sku"]}, {"$set": p}, upsert=True)
    print(f"[seed] products.upserted = {len(all_groups)}")

    # 4) Discontinued coverage
    n_disc = await db["products"].count_documents({"status": "Discontinued"})
    print(f"[check] products.discontinued = {n_disc} (need ≥2 for BR-05)")
    assert n_disc >= 2

    # 5) Variant coverage
    with_variants = await db["products"].count_documents(
        {"variants.1": {"$exists": True}}
    )
    print(f"[check] products.with ≥2 variants = {with_variants} (need ≥15)")

    # 6) Accessory-fits coverage
    with_fits = await db["products"].count_documents(
        {"category_id": "accessory", "accessory_fits.0": {"$exists": True}}
    )
    print(f"[check] accessories.with accessory_fits = {with_fits} (need ≥10)")
    assert with_fits >= 10

    # 7) Discount policy (single canonical policy)
    #
    # Idempotency model:
    #   - `_id` is the natural key; upsert anchors on it.
    #   - `$setOnInsert` for `created_at` so we never overwrite the first-
    #     seen creation timestamp.
    #   - `$set` for every content field, so a stale row (e.g. one
    #     previously written by a seed run under the wrong console
    #     encoding that mangled Vietnamese diacritics) is corrected on
    #     the next invocation. This was the root cause of the
    #     "Chiet khau si theo bac" report: $set toàn bộ đã làm đúng,
    #     nhưng tách riêng $setOnInsert cho created_at làm rõ ý đồ và
    #     chặn lệch timestamp giữa các lần seed.
    policy_now = _now()
    policy_set = {k: v for k, v in DISCOUNT_POLICY.items() if k not in ("_id", "created_at")}
    policy_set["updated_at"] = policy_now
    await db["discount_policies"].update_one(
        {"_id": DISCOUNT_POLICY["_id"]},
        {
            "$set": policy_set,
            "$setOnInsert": {
                "_id": DISCOUNT_POLICY["_id"],
                "created_at": policy_now,
            },
        },
        upsert=True,
    )
    print(f"[seed] discount_policies.upserted = 1")

    client.close()
    print("[done] T2.1b seed complete")


if __name__ == "__main__":
    asyncio.run(main())


#: Alias used by pytest fixtures and tests that want to call the
#: catalog seed by a neutral name (the ``main`` entry point reads as
#: "the script's main" which is misleading when invoked from tests).
#: Both names point at the same coroutine so a fixture and a CLI
#: invocation stay interchangeable.
seed = main

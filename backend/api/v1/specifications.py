"""Accessory compatibility reference data for the admin UI."""
from fastapi import APIRouter, Depends
from typing import Dict, Any
from core.security import get_current_user

router = APIRouter(prefix="/specifications", tags=["specifications"])

# Accessory compatibility reference data for the admin UI.
# These are static reference tables; runtime compatibility checking lives
# in services/rule_engine/compatibility.py.
COMPATIBILITY_STANDARDS: Dict[str, Any] = {
    "charger_wattage": [
        {"wattage": 20, "label": "20W", "description": "Sạc thường, đủ cho iPhone 15/16 tiêu chuẩn"},
        {"wattage": 35, "label": "35W", "description": "Sạc nhanh USB-C PD, tương thích hầu hết thiết bị"},
        {"wattage": 45, "label": "45W", "description": "Sạc nhanh laptop nhẹ, tablet"},
        {"wattage": 65, "label": "65W", "description": "Sạc GaN đa cổng, sạc laptop + điện thoại cùng lúc"},
        {"wattage": 100, "label": "100W", "description": "Sạc công suất cao, workstation di động"},
    ],
    "watch_band_sizes": [
        {"size_mm": 38, "label": "38mm / 40mm / 41mm", "compatible_watch_cases": ["38mm", "40mm", "41mm"]},
        {"size_mm": 42, "label": "42mm / 44mm / 45mm / 49mm", "compatible_watch_cases": ["42mm", "44mm", "45mm", "49mm"]},
    ],
    "cable_types": [
        {"connector": "USB-C", "description": "USB Type-C, tiêu chuẩn cho iPhone 15/16, Galaxy S24, Android mới"},
        {"connector": "Lightning", "description": "Apple Lightning, iPhone 14 trở về trước"},
        {"connector": "Micro-USB", "description": "Micro-USB, thiết bị cũ, một số tai nghe"},
        {"connector": "USB-A", "description": "USB Type-A, cáp sạc/transfer cổ điển"},
    ],
    "warranty_types": [
        {"type": "ChinhHang", "label": "Chính hãng", "description": "Bảo hành hãng, đổi mới 1-1"},
        {"type": "NhapKhau", "label": "Nhập khẩu", "description": "Bảo hành theo chính sách nhập khẩu, thường 6-12 tháng"},
    ],
}


@router.get("/")
async def get_compatibility_standards(
    _user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    return COMPATIBILITY_STANDARDS

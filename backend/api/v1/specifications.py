from fastapi import APIRouter, Depends
from typing import Dict, Any, List
from core.security import get_current_user

router = APIRouter(prefix="/specifications", tags=["specifications"])

HARDWARE_STANDARDS = {
    "cpu_sockets": [
        {"name": "LGA1700", "brand": "Intel", "generations": "12th, 13th, 14th Gen Core"},
        {"name": "AM5", "brand": "AMD", "generations": "Ryzen 7000, 8000, 9000 Series"},
        {"name": "AM4", "brand": "AMD", "generations": "Ryzen 3000, 5000 Series"},
        {"name": "LGA1851", "brand": "Intel", "generations": "Core Ultra 200 Series"}
    ],
    "memory_standards": [
        {"type": "DDR5", "speeds": ["5200MHz", "5600MHz", "6000MHz", "6400MHz", "7200MHz"]},
        {"type": "DDR4", "speeds": ["2666MHz", "3200MHz", "3600MHz"]}
    ],
    "form_factors": ["ATX", "Micro-ATX", "Mini-ITX", "E-ATX"],
    "pcie_standards": ["PCIe 4.0 x16", "PCIe 5.0 x16", "PCIe 4.0 x4 (M.2 NVMe)", "PCIe 5.0 x4 (M.2 NVMe)"],
    "psu_ratings": ["80 Plus Bronze", "80 Plus Gold", "80 Plus Platinum", "80 Plus Titanium"]
}

@router.get("/")
async def get_hardware_specifications(
    _user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    return HARDWARE_STANDARDS

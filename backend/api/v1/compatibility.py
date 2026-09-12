from fastapi import APIRouter, Query
from typing import List, Optional
from schemas import CompatibilityCheckRequest, CompatibilityCheckResponse, ProductResponse
from services.compatibility import compatibility_service
from repositories.products import product_repo

router = APIRouter(prefix="/compatibility", tags=["compatibility"])

@router.post("/check", response_model=CompatibilityCheckResponse)
async def check_compatibility(request: CompatibilityCheckRequest):
    return await compatibility_service.check_build_compatibility(request.items)

@router.get("/compatible-parts", response_model=List[ProductResponse])
async def get_compatible_parts(
    target_category_id: str = Query(...),
    cpu_product_id: Optional[str] = Query(None),
    motherboard_product_id: Optional[str] = Query(None)
):
    socket = None
    memory_type = None
    
    if cpu_product_id:
        cpu = await product_repo.get_by_id(cpu_product_id)
        if cpu:
            socket = cpu.get("compatibility_tags", {}).get("socket")
            
    if motherboard_product_id:
        mb = await product_repo.get_by_id(motherboard_product_id)
        if mb:
            if not socket:
                socket = mb.get("compatibility_tags", {}).get("socket")
            memory_type = mb.get("compatibility_tags", {}).get("memory")

    items, _ = await product_repo.search_and_filter(
        category_id=target_category_id,
        socket=socket,
        memory_type=memory_type,
        limit=50
    )
    return [ProductResponse(**i) for i in items]

from fastapi import APIRouter, Depends, Query
from core.security import get_current_user
from typing import Dict, Any, List, Optional
from schemas import CompatibilityCheckRequest, CompatibilityCheckResponse, ProductResponse
from services.compatibility import compatibility_service
from repositories.products import product_repo

router = APIRouter(prefix="/compatibility", tags=["compatibility"])


@router.post("/check", response_model=CompatibilityCheckResponse)
async def check_compatibility(
    request: CompatibilityCheckRequest,
    _user: Dict[str, Any] = Depends(get_current_user),
):
    return await compatibility_service.check_build_compatibility(request.items)


@router.get("/compatible-parts", response_model=List[ProductResponse])
async def get_compatible_parts(
    target_category_id: str = Query(...),
    model_family: Optional[str] = Query(None),
    _user: Dict[str, Any] = Depends(get_current_user),
):
    """T2.1b — list parts compatible with a given model_family.

    For accessories: returns accessories whose ``accessory_fits`` includes
    the supplied ``model_family``. For non-accessories: returns products in
    the target category (used as a fallback browsing view).
    """
    if model_family:
        items, _ = await product_repo.search_and_filter(
            category_id=target_category_id,
            model_family=model_family,
            limit=50,
        )
        return [ProductResponse(**i) for i in items]
    items, _ = await product_repo.search_and_filter(
        category_id=target_category_id,
        limit=50,
    )
    return [ProductResponse(**i) for i in items]

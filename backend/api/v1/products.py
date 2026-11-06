from fastapi import APIRouter, Depends, HTTPException, Query, status
from typing import List, Optional, Dict, Any
from datetime import datetime
from repositories.products import product_repo
from schemas import ProductCreate, ProductUpdate, ProductResponse
from core.security import get_current_user, require_admin
from core.rbac import Role, require_role
from core.rbac_sessions import is_catalogue_managed, may_edit_catalogue_row

router = APIRouter(prefix="/products", tags=["products"])

@router.get("/")
async def list_products(
    category_id: Optional[str] = Query(None),
    brand: Optional[str] = Query(None),
    min_price: Optional[float] = Query(None),
    max_price: Optional[float] = Query(None),
    search: Optional[str] = Query(None),
    in_stock_only: bool = Query(False),
    model_family: Optional[str] = Query(None),
    session_id: Optional[str] = Query(None, description="Override the current session id (admin tooling)."),
    session_filter: Optional[str] = Query(
        None,
        description="current | out_of_session | all. Empty = all (legacy).",
        pattern="^(current|out_of_session|all)?$",
    ),
    skip: int = Query(0, ge=0),
    limit: int = Query(24, ge=1, le=100),
    sort_by: str = Query("created_at"),
    descending: bool = Query(True),
    _user: dict = Depends(get_current_user),
):
    items, total = await product_repo.search_and_filter(
        category_id=category_id,
        brand=brand,
        min_price=min_price,
        max_price=max_price,
        search=search,
        in_stock_only=in_stock_only,
        model_family=model_family,
        session_id=session_id,
        session_filter=session_filter,
        skip=skip,
        limit=limit,
        sort_by=sort_by,
        descending=descending
    )
    from core.database import get_database
    db = get_database()
    current_session_id: Optional[str] = None
    if db is not None:
        try:
            cur = await db["docx_sessions"].find_one({"status": "Current"})
            current_session_id = str(cur.get("_id")) if cur else None
        except Exception:
            current_session_id = None
    return {
        "items": [ProductResponse(**item) for item in items],
        "total": total,
        "skip": skip,
        "limit": limit,
        "current_session_id": current_session_id,
    }

@router.get("/featured", response_model=List[ProductResponse])
async def get_featured_products(
    limit: int = Query(8, ge=1, le=20),
    _user: dict = Depends(get_current_user),
):
    items = await product_repo.get_featured(limit=limit)
    return [ProductResponse(**item) for item in items]

@router.get("/slug/{slug}", response_model=ProductResponse)
async def get_product_by_slug(
    slug: str,
    _user: dict = Depends(get_current_user),
):
    item = await product_repo.get_by_slug(slug)
    if not item:
        raise HTTPException(status_code=404, detail="Product not found")
    return ProductResponse(**item)

@router.get("/{product_id}", response_model=ProductResponse)
async def get_product_by_id(
    product_id: str,
    _user: dict = Depends(get_current_user),
):
    item = await product_repo.get_by_id(product_id)
    if not item:
        raise HTTPException(status_code=404, detail="Product not found")
    return ProductResponse(**item)

from services.ai import ai_service

@router.post("/", response_model=ProductResponse, status_code=status.HTTP_201_CREATED)
async def create_product(product_in: ProductCreate, user: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN))):
    prod_dict = product_in.model_dump()
    prod_dict["created_at"] = datetime.utcnow()
    prod_dict["rating"] = 5.0
    prod_dict["review_count"] = 0
    created = await product_repo.create(prod_dict)
    ai_service.refresh_context()
    return ProductResponse(**created)

@router.put("/{product_id}", response_model=ProductResponse)
async def update_product(product_id: str, product_in: ProductUpdate, user: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN))):
    existing = await product_repo.get_by_id(product_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Product not found")
    # Products written by an approved DOCX session are part of the
    # reviewed catalogue; editing them directly would bypass the
    # approval workflow. The operator must publish a new session.
    # SYSTEM_ADMIN is exempt — the RBAC matrix grants it full authority.
    if not may_edit_catalogue_row(user, existing):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
            "error": {
                "code": "PRODUCT_MANAGED_BY_SESSION",
                "message": (
                    "Sản phẩm này thuộc phiên bản dữ liệu đã duyệt. "
                    "Hãy nạp phiên DOCX mới để thay đổi. / "
                    "This product comes from an approved data session; "
                    "publish a new DOCX session to change it."
                ),
                "detail": {"product_id": product_id},
            },
        })
    update_data = {k: v for k, v in product_in.model_dump().items() if v is not None}
    # Guard against variant-wipe: an empty variants list must never
    # erase the stored variants. When the caller sends no meaningful
    # variant (e.g. legacy single-variant form), keep existing array.
    if "variants" in update_data and not update_data["variants"]:
        if existing.get("variants"):
            update_data.pop("variants", None)
    updated = await product_repo.update(product_id, update_data)
    if not updated:
        raise HTTPException(status_code=404, detail="Product not found")
    ai_service.refresh_context()
    return ProductResponse(**updated)

@router.delete("/{product_id}")
async def delete_product(product_id: str, user: dict = Depends(require_admin)):
    """Product deletion is permanently blocked.

    The product catalogue is now driven by an Approved DOCX session;
    removing products by hand would desynchronise the catalogue from
    the session. Use the next session to set ``sale_status=Ngưng bán``
    instead (mục 1.10 of the master doc)."""
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "error": {
                "code": "PRODUCT_DELETE_BLOCKED",
                "message": (
                    "Không thể xóa sản phẩm. Hãy đánh dấu "
                    "'Ngưng bán' trong phiên tài liệu tiếp theo. "
                    "/ Product deletion is blocked. Mark 'Ngưng bán' in the next DOCX session."
                ),
                "detail": {"product_id": product_id},
            }
        },
    )

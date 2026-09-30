from fastapi import APIRouter, Depends, HTTPException, status
from typing import List
from repositories.categories import category_repo
from repositories.products import product_repo
from schemas import CategoryCreate, CategoryUpdate, CategoryResponse
from core.security import get_current_user
from core.rbac import Role, require_role

router = APIRouter(prefix="/categories", tags=["categories"])

@router.get("/", response_model=List[CategoryResponse])
async def list_categories(
    _user: dict = Depends(get_current_user),
):
    cats = await category_repo.get_all(limit=100, sort_by="name", descending=False)
    responses = []
    for c in cats:
        count = await product_repo.count({"category_id": c["id"]})
        c["product_count"] = count
        responses.append(CategoryResponse(**c))
    return responses

@router.get("/{category_id}", response_model=CategoryResponse)
async def get_category(
    category_id: str,
    _user: dict = Depends(get_current_user),
):
    c = await category_repo.get_by_id(category_id)
    if not c:
        raise HTTPException(status_code=404, detail="Category not found")
    c["product_count"] = await product_repo.count({"category_id": c["id"]})
    return CategoryResponse(**c)

@router.post("/", response_model=CategoryResponse, status_code=status.HTTP_201_CREATED)
async def create_category(cat_in: CategoryCreate, user: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN))):
    data = cat_in.model_dump()
    created = await category_repo.create(data)
    created["product_count"] = 0
    return CategoryResponse(**created)

@router.put("/{category_id}", response_model=CategoryResponse)
async def update_category(category_id: str, cat_in: CategoryUpdate, user: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN))):
    update_data = {k: v for k, v in cat_in.model_dump().items() if v is not None}
    updated = await category_repo.update(category_id, update_data)
    if not updated:
        raise HTTPException(status_code=404, detail="Category not found")
    updated["product_count"] = await product_repo.count({"category_id": updated["id"]})
    return CategoryResponse(**updated)

@router.delete("/{category_id}")
async def delete_category(category_id: str, user: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN))):
    success = await category_repo.delete(category_id)
    if not success:
        raise HTTPException(status_code=404, detail="Category not found")
    return {"message": "Category deleted successfully"}

from fastapi import APIRouter, Depends, HTTPException, status
from typing import List, Optional
from datetime import datetime
from core.database import get_database
from core.security import get_current_user, require_staff_or_admin
from schemas import OrderCreate, OrderResponse
from repositories.orders import order_repo
from bson import ObjectId

router = APIRouter(prefix="/orders", tags=["orders"])

@router.post("/", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
async def create_order(order_in: OrderCreate, current_user: Optional[dict] = Depends(get_current_user)):
    data = order_in.model_dump()
    data["user_id"] = current_user.get("id") if current_user else None
    data["created_at"] = datetime.utcnow()
    data["status"] = "pending"
    
    total = sum(item["price"] * item["quantity"] for item in data["items"])
    data["total_amount"] = round(total, 2)
    
    created = await order_repo.create(data)
    return OrderResponse(**created)

@router.get("/", response_model=List[OrderResponse])
async def list_orders(current_user: dict = Depends(get_current_user)):
    if current_user.get("role") in ["admin", "staff"] or current_user.get("is_admin"):
        orders = await order_repo.get_all(limit=100)
    else:
        orders = await order_repo.get_by_user(current_user["id"])
    return [OrderResponse(**o) for o in orders]

@router.get("/{order_id}", response_model=OrderResponse)
async def get_order(order_id: str, current_user: dict = Depends(get_current_user)):
    order = await order_repo.get_by_id(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if (order.get("user_id") != current_user["id"] and 
        current_user.get("role") not in ["admin", "staff"] and 
        not current_user.get("is_admin")):
        raise HTTPException(status_code=403, detail="Not authorized to view this order")
    return OrderResponse(**order)

@router.put("/{order_id}/status", response_model=OrderResponse)
async def update_order_status(order_id: str, new_status: str, user: dict = Depends(require_staff_or_admin)):
    updated = await order_repo.update(order_id, {"status": new_status})
    if not updated:
        raise HTTPException(status_code=404, detail="Order not found")
    return OrderResponse(**updated)

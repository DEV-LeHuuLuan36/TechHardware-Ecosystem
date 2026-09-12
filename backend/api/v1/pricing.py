from fastapi import APIRouter, Depends, HTTPException, status
from typing import List
from core.database import get_database
from core.security import require_staff_or_admin
from schemas import PricingPolicyCreate, PricingPolicyResponse
from bson import ObjectId

router = APIRouter(prefix="/pricing", tags=["pricing"])

@router.get("/policies", response_model=List[PricingPolicyResponse])
async def list_pricing_policies():
    db = get_database()
    policies = []
    async for p in db["pricing_policies"].find():
        p["id"] = str(p["_id"])
        policies.append(PricingPolicyResponse(**p))
    return policies

from services.ai import ai_service

@router.post("/policies", response_model=PricingPolicyResponse, status_code=status.HTTP_201_CREATED)
async def create_pricing_policy(policy_in: PricingPolicyCreate, user: dict = Depends(require_staff_or_admin)):
    db = get_database()
    data = policy_in.model_dump()
    res = await db["pricing_policies"].insert_one(data)
    data["id"] = str(res.inserted_id)
    ai_service.refresh_context()
    return PricingPolicyResponse(**data)

@router.delete("/policies/{policy_id}")
async def delete_pricing_policy(policy_id: str, user: dict = Depends(require_staff_or_admin)):
    db = get_database()
    try:
        obj_id = ObjectId(policy_id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid policy ID")
    result = await db["pricing_policies"].delete_one({"_id": obj_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Pricing policy not found")
    ai_service.refresh_context()
    return {"message": "Pricing policy deleted successfully"}

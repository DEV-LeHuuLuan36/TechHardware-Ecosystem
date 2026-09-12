from fastapi import APIRouter, Depends, HTTPException, status
from typing import List
from core.database import get_database
from core.security import require_staff_or_admin
from schemas import WarrantyPolicyCreate, WarrantyPolicyResponse
from bson import ObjectId

router = APIRouter(prefix="/warranty", tags=["warranty"])

@router.get("/policies", response_model=List[WarrantyPolicyResponse])
async def list_warranty_policies():
    db = get_database()
    policies = []
    async for p in db["warranty_policies"].find():
        p["id"] = str(p["_id"])
        policies.append(WarrantyPolicyResponse(**p))
    return policies

@router.post("/policies", response_model=WarrantyPolicyResponse, status_code=status.HTTP_201_CREATED)
async def create_warranty_policy(policy_in: WarrantyPolicyCreate, user: dict = Depends(require_staff_or_admin)):
    db = get_database()
    data = policy_in.model_dump()
    res = await db["warranty_policies"].insert_one(data)
    data["id"] = str(res.inserted_id)
    return WarrantyPolicyResponse(**data)

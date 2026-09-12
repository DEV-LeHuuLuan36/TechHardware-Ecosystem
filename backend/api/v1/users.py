from fastapi import APIRouter, Depends, HTTPException, status
from typing import List
from core.database import get_database
from core.security import require_admin
from schemas import UserResponse
from bson import ObjectId

router = APIRouter(prefix="/users", tags=["users"])

@router.get("/", response_model=List[UserResponse])
async def list_users(admin_user: dict = Depends(require_admin)):
    db = get_database()
    users = []
    async for u in db["users"].find().limit(100):
        u["id"] = str(u["_id"])
        users.append(UserResponse(**u))
    return users

@router.delete("/{user_id}")
async def delete_user(user_id: str, admin_user: dict = Depends(require_admin)):
    db = get_database()
    try:
        res = await db["users"].delete_one({"_id": ObjectId(user_id)})
        if res.deleted_count == 0:
            raise HTTPException(status_code=404, detail="User not found")
        return {"message": "User deleted successfully"}
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid user ID")

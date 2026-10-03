from fastapi import APIRouter, Depends, HTTPException, status
from typing import List
from datetime import datetime

from core.database import get_database
from core.security import (
    get_current_user,
    get_password_hash,
    normalize_password,
    normalize_username,
    validate_password_shape,
    validate_username,
)
from core.rbac import Role, require_role
from schemas import UserResponse, UserCreateByAdmin, UserUpdateRole
from bson import ObjectId

router = APIRouter(prefix="/users", tags=["users"])

                                                              
_ADMIN_ONLY = [Depends(require_role(Role.SYSTEM_ADMIN))]


@router.get("/", response_model=List[UserResponse], dependencies=[Depends(require_role(Role.SYSTEM_ADMIN))])
async def list_users():
    """List all users."""
    db = get_database()
    users: List[UserResponse] = []
    async for u in db["users"].find().limit(100):
        u["id"] = str(u["_id"])
        users.append(UserResponse(**u))
    return users


@router.post("/", response_model=UserResponse, status_code=status.HTTP_201_CREATED,
             dependencies=_ADMIN_ONLY)
async def create_user(payload: UserCreateByAdmin):
    """Create a new user with an explicit role."""
    valid_roles = {r.value for r in Role}
    if payload.role not in valid_roles:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid role {payload.role!r}. Allowed: {sorted(valid_roles)}",
        )

    # Normalise + validate the username before we touch the DB. The
    # admin form already enforces min_length=3, but a malicious
    # client could send anything in JSON. Validate the raw input
    # first so a leading/trailing-whitespace password is rejected
    # with a clear error instead of being silently rewritten.
    try:
        validate_username(payload.username)
        validate_password_shape(payload.password)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    normalised_username = normalize_username(payload.username)
    password = normalize_password(payload.password)

    db = get_database()
    existing = await db["users"].find_one({
        "$or": [{"username": normalised_username}, {"email": payload.email}]
    })
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username or email already registered",
        )

    user_dict = {
        "username": normalised_username,
        "email": payload.email,
        "full_name": payload.full_name or normalised_username,
        "hashed_password": get_password_hash(password),
        "role": payload.role,
        "is_admin": payload.role == Role.SYSTEM_ADMIN.value,
        "is_active": payload.is_active,
        "created_at": datetime.utcnow(),
    }
    res = await db["users"].insert_one(user_dict)
    user_dict["id"] = str(res.inserted_id)
    return UserResponse(**user_dict)


@router.put("/{user_id}/role", response_model=UserResponse, dependencies=_ADMIN_ONLY)
async def update_user_role(
    user_id: str,
    payload: UserUpdateRole,
    actor: dict = Depends(get_current_user),
):
    """Change another user's role."""

    valid_roles = {r.value for r in Role}
    if payload.role not in valid_roles:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid role {payload.role!r}. Allowed: {sorted(valid_roles)}",
        )

    db = get_database()
    try:
        oid = ObjectId(user_id)
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid user ID")

    target = await db["users"].find_one({"_id": oid})
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    # Self-role-change guard.
    if str(target["_id"]) == str(actor.get("id")) and payload.role != Role.SYSTEM_ADMIN.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot change your own role away from SYSTEM_ADMIN. "
                   "Ask another SYSTEM_ADMIN to do this.",
        )

    update_fields = {
        "role": payload.role,
        "is_admin": payload.role == Role.SYSTEM_ADMIN.value,
    }
    if payload.is_active is not None:
        update_fields["is_active"] = payload.is_active

    await db["users"].update_one({"_id": oid}, {"$set": update_fields})
    updated = await db["users"].find_one({"_id": oid})
    updated["id"] = str(updated["_id"])
    return UserResponse(**updated)


@router.delete("/{user_id}", dependencies=_ADMIN_ONLY)
async def delete_user(user_id: str, actor: dict = Depends(get_current_user)):
    """Delete a user. SYSTEM_ADMIN cannot delete themselves."""
    db = get_database()
    try:
        oid = ObjectId(user_id)
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid user ID")

    target = await db["users"].find_one({"_id": oid})
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if str(target["_id"]) == str(actor.get("id")):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete your own account.",
        )

    res = await db["users"].delete_one({"_id": oid})
    if res.deleted_count == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return {"message": "User deleted successfully"}

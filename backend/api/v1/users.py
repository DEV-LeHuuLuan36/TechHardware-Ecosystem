from fastapi import APIRouter, Depends, HTTPException, status
from typing import List, Optional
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


async def _resolve_manager(manager_username: Optional[str]) -> Optional[str]:
    """Validate the direct-manager link used for team-scoped visibility.

    The manager must exist and hold the ``SALES_MANAGER`` role. An
    empty value means "no team" and is stored as ``None``.
    """
    if manager_username is None:
        return None
    name = normalize_username(manager_username)
    if not name:
        return None
    db = get_database()
    manager = await db["users"].find_one({"username": name})
    if manager is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Manager {manager_username!r} does not exist.",
        )
    if manager.get("role") != Role.SALES_MANAGER.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Manager {manager_username!r} must hold the "
                f"{Role.SALES_MANAGER.value} role."
            ),
        )
    return name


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

    try:
        validate_username(payload.username)
        validate_password_shape(payload.password)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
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

    manager_username = await _resolve_manager(payload.manager_username)

    user_dict = {
        "username": normalised_username,
        "email": payload.email,
        "full_name": payload.full_name or normalised_username,
        "hashed_password": get_password_hash(password),
        "role": payload.role,
        "is_admin": payload.role == Role.SYSTEM_ADMIN.value,
        "is_active": payload.is_active,
        "manager_username": manager_username,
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
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid user ID",
        ) from exc

    target = await db["users"].find_one({"_id": oid})
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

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
    if payload.manager_username is not None:
        manager = await _resolve_manager(payload.manager_username)
        if manager == target.get("username"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account cannot report to itself.",
            )
        update_fields["manager_username"] = manager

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
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid user ID",
        ) from exc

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

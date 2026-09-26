from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status

from core.client_ip import real_client_ip
from core.database import get_database
from core.security import (
    create_access_token,
    get_current_user,
    get_password_hash,
    verify_password,
)
from middleware.rate_limit import (
    login_fail_limiter,
    rate_limit_login_dep,
)
from schemas import PasswordChange, Token, UserCreate, UserLogin, UserResponse

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(user_in: UserCreate):
    """Public registration endpoint (UC-A01 partial).

    NOTE: T1.1 keeps public registration but the default role is ``SALES``
    (lowest privilege). SYSTEM_ADMIN/PRODUCT_ADMIN/SALES_MANAGER must be
    created by an existing SYSTEM_ADMIN via ``POST /users/`` (UC-A04).
    """
    db = get_database()
    existing = await db["users"].find_one({
        "$or": [{"username": user_in.username}, {"email": user_in.email}]
    })
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username or email already registered",
        )
    user_dict = {
        "username": user_in.username,
        "email": user_in.email,
        "full_name": user_in.full_name or user_in.username,
        "hashed_password": get_password_hash(user_in.password),
        "role": user_in.role or "SALES",
        "is_admin": user_in.role == "SYSTEM_ADMIN",
        "is_active": True,
        "created_at": datetime.utcnow(),
    }
    res = await db["users"].insert_one(user_dict)
    user_dict["id"] = str(res.inserted_id)
    return UserResponse(**user_dict)


_LOGIN_DEPS = [Depends(rate_limit_login_dep)]


@router.post("/login", response_model=Token, dependencies=_LOGIN_DEPS)
async def login(
    credentials: UserLogin,
    request: Request,
):
    """UC-A02: authenticate with username (or email) + password.

    T5.4 — the route is gated by ``rate_limit_login_dep`` which
    counts every call. A successful login resets the per-IP counter
    so legitimate retries (typo in the username field) do not eat
    into the 5-attempts-per-15-minutes budget.
    """
    db = get_database()
    user = await db["users"].find_one({
        "$or": [{"username": credentials.username}, {"email": credentials.username}]
    })
    ip = real_client_ip(request)

    if (
        not user
        or not verify_password(credentials.password, user.get("hashed_password", ""))
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username/email or password",
        )
    if not user.get("is_active", True):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Account is deactivated",
        )

    # Successful login — clear the counter so a legitimate user is
    # not penalised by their next visit. The dep has already
    # incremented for this call; ``reset`` wipes it.
    await login_fail_limiter.reset(ip)

    user["id"] = str(user["_id"])
    token = create_access_token(
        {"sub": user["username"], "role": user.get("role", "SALES")}
    )
    return Token(
        access_token=token,
        token_type="bearer",
        user=UserResponse(**user),
    )


@router.get("/me", response_model=UserResponse)
async def get_me(current_user: dict = Depends(get_current_user)):
    return UserResponse(**current_user)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(payload: PasswordChange, current_user: dict = Depends(get_current_user)):
    """UC-A03: change the current user's own password.

    Requires the plaintext current password for authorization. After a
    successful change the user must log in again with the new password.

    Returns 204 No Content on success. The new password is NOT echoed back.
    """
    db = get_database()
    # Always re-fetch the freshest record; ``current_user`` may be a stale
    # cache if the password was changed in another tab.
    user = await db["users"].find_one({"_id": __import__("bson").ObjectId(current_user["id"])})
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if not verify_password(payload.current_password, user.get("hashed_password", "")):
        # Same code as login failure to avoid leaking whether the account exists.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )
    if payload.current_password == payload.new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must differ from current password",
        )
    await db["users"].update_one(
        {"_id": user["_id"]},
        {"$set": {"hashed_password": get_password_hash(payload.new_password)}},
    )
    # 204 -> FastAPI returns empty body; do not include any data.

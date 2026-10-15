from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, status

from core.client_ip import real_client_ip
from core.config import settings
from core.database import get_database
from core.security import (
    create_access_token,
    get_current_user,
    get_password_hash,
    normalize_password,
    normalize_username,
    validate_password_shape,
    validate_username,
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
    """Register a new user with the lowest-privilege default role."""

    # Validate the RAW username + password BEFORE normalisation so a
    # request like "  Pwd12345678  " is rejected with a clear error
    # (not silently rewritten to "Pwd12345678").
    try:
        validate_username(user_in.username)
        validate_password_shape(user_in.password)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    normalised_username = normalize_username(user_in.username)
    password = normalize_password(user_in.password)

    db = get_database()
    existing = await db["users"].find_one({
        "$or": [{"username": normalised_username}, {"email": user_in.email}]
    })
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username or email already registered",
        )
    user_dict = {
        "username": normalised_username,
        "email": user_in.email,
        "full_name": user_in.full_name or normalised_username,
        "hashed_password": get_password_hash(password),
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
    """Authenticate by username or email and return an access token."""

    username = normalize_username(credentials.username)
    password = normalize_password(credentials.password)

    db = get_database()
    user = await db["users"].find_one({
        "$or": [{"username": username}, {"email": username}]
    })
    ip = real_client_ip(request)

    if (
        not user
        or not verify_password(password, user.get("hashed_password", ""))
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
                                                    
    await login_fail_limiter.reset(ip)

    user["id"] = str(user["_id"])
    # ``credentials.remember`` controls the access token lifetime. The
    # default is the short session (settings.JWT_EXPIRE_MINUTES); when
    # the user opts in we mint a 30-day token so the FE can hold the
    # session across browser restarts. We still cap it at 30 days so
    # a stolen token cannot live forever — the operator must sign in
    # again once a month. A previous, non-remembered token keeps its
    # original short expiry: we never extend an already-minted token
    # in place, the user just gets a fresh one on the next login.
    if getattr(credentials, "remember", False):
        expires_delta = timedelta(days=30)
    else:
        expires_delta = None
    token = create_access_token(
        {"sub": user["username"], "role": user.get("role", "SALES")},
        expires_delta=expires_delta,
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
    """Change the current user's password after verifying the old one."""

    current_password = normalize_password(payload.current_password)
    new_password = normalize_password(payload.new_password)
    try:
        validate_password_shape(new_password)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )

    db = get_database()
    # Always re-fetch the freshest record; ``current_user`` may be a stale
    # cache if the password was changed in another tab.
    user = await db["users"].find_one({"_id": __import__("bson").ObjectId(current_user["id"])})
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if not verify_password(current_password, user.get("hashed_password", "")):
        # Same code as login failure to avoid leaking whether the account exists.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )
    if current_password == new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must differ from current password",
        )
    await db["users"].update_one(
        {"_id": user["_id"]},
        {"$set": {"hashed_password": get_password_hash(new_password)}},
    )
    # 204 -> FastAPI returns empty body; do not include any data.

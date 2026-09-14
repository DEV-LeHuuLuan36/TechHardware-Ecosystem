from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any
from jose import JWTError, jwt
from passlib.context import CryptContext
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from core.config import settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

security = HTTPBearer()


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)


def create_access_token(data: Dict[str, Any], expires_delta: Optional[timedelta] = None) -> str:
    """Mint a signed JWT for ``data``.

    Args:
        data: Claims to embed in the token. Must NOT contain ``exp`` —
            the ``exp`` claim is owned by this function and computed
            from ``expires_delta`` (or the default ``JWT_EXPIRE_MINUTES``
            from settings).
        expires_delta: Optional override for the token lifetime. If
            ``None``, ``settings.JWT_EXPIRE_MINUTES`` is used.

    Raises:
        ValueError: if ``data`` already contains an ``exp`` claim. The
            caller should either remove it or pass the desired lifetime
            via ``expires_delta``. Silently overwriting ``exp`` was a
            silent-correctness bug: ``tests/test_rbac.py::test_expired_jwt_returns_401``
            used to pass ``{"exp": past_datetime}`` and expect a 401,
            but the override made the token valid for another 8 hours.

    Reference: TASKLIST.md T1.1 (NFR-09: JWT lifetime ≤ 8 hours).
    """
    if "exp" in data:
        raise ValueError(
            "create_access_token() owns the 'exp' claim; pass the "
            "desired lifetime via expires_delta instead of stuffing "
            "'exp' into data."
        )
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=settings.JWT_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)
    return encoded_jwt


async def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)) -> Dict[str, Any]:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    token = credentials.credentials
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    from core.database import get_database
    db = get_database()
    user = await db["users"].find_one({"username": username})
    if user is None:
        raise credentials_exception
    if not user.get("is_active", True):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Inactive user account")

    user["id"] = str(user["_id"])
    return user


# ---------------------------------------------------------------------------
# Legacy role-checking helpers (T0.x compat).
#
# Modules outside the scope of T1.1 still call ``require_admin`` and
# ``require_staff_or_admin`` (products, categories, knowledge, documents,
# pricing, orders, warranty). Refactoring all of those is OUT OF SCOPE for
# T1.1 ("khong refactor thu ngoai pham vi ke hoach"). Instead, these
# wrappers map the legacy 3-role world to the new T1.1 RBAC:
#
#   require_admin            -> require_role(SYSTEM_ADMIN)
#   require_staff_or_admin   -> require_role(SALES, PRODUCT_ADMIN,
#                                             SALES_MANAGER, SYSTEM_ADMIN)
#
# New code should import ``require_role`` directly from ``core.rbac``.
# ---------------------------------------------------------------------------
async def require_admin(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    """DEPRECATED: use core.rbac.require_role(Role.SYSTEM_ADMIN)."""
    from core.rbac import Role, check_role
    return check_role(current_user, [Role.SYSTEM_ADMIN])


async def require_staff_or_admin(current_user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    """DEPRECATED: use core.rbac.require_role(Role.SALES, ...)."""
    from core.rbac import Role, check_role
    return check_role(
        current_user,
        [Role.SALES, Role.PRODUCT_ADMIN, Role.SALES_MANAGER, Role.SYSTEM_ADMIN],
    )

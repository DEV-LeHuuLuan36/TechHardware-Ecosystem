from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any
from jose import JWTError, jwt
from passlib.context import CryptContext
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from core.config import settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


# ---------------------------------------------------------------------------
# Input normalisation (T45 §3).
#
# People type usernames with stray whitespace all the time — leading
# or trailing spaces, NBSP from copy-paste, the zero-width space that
# some IME inserts, BOM. We strip ALL of those from the username so
# ``sales`` and ``  sales  `` and ``sales\u00a0`` all log in as the
# same account.
#
# Passwords are stricter: we ONLY strip those characters from the
# start and end of the input, never the middle. A password that
# contains internal whitespace is meaningful ("correct horse battery
# staple" style) and must not be silently rewritten.
# ---------------------------------------------------------------------------
_USERNAME_TRIM_CHARS = " \t\n\r\v\f\u00a0\u200b\u200c\u200d\u2060\ufeff"


def normalize_username(value: Optional[str]) -> str:
    """Strip ALL zero-width/whitespace characters from the username and
    lower-case it. Returns ``""`` for a None/empty input so callers can
    use the result for both empty-checks and lookups.
    """
    if value is None:
        return ""
    s = str(value)
    s = s.translate({ord(c): None for c in _USERNAME_TRIM_CHARS})
    return s.casefold()


def normalize_password(value: Optional[str]) -> str:
    """Strip zero-width/whitespace characters from BOTH ends of the
    password only. The middle is left alone.
    """
    if value is None:
        return ""
    return str(value).strip(_USERNAME_TRIM_CHARS)


_USERNAME_BAD_CHARS = frozenset(_USERNAME_TRIM_CHARS)


def validate_username(value: str) -> None:
    """Raise :class:`ValueError` if ``value`` is not a valid username.

    Rules:
      * non-empty after normalization;
      * no whitespace or zero-width chars at any position;
      * length between 3 and 64 (matches ``UserCreateByAdmin.username``).
    """
    if value is None:
        raise ValueError("username_required")
    s = str(value)
    if not s:
        raise ValueError("username_required")
    if any(c in _USERNAME_BAD_CHARS for c in s):
        raise ValueError("username_contains_whitespace")
    if len(s) < 3 or len(s) > 64:
        raise ValueError("username_length_out_of_range")


def validate_password_shape(value: str) -> None:
    """Raise :class:`ValueError` if the password has leading or
    trailing whitespace. Internal whitespace is allowed.
    """
    if value is None or not str(value):
        raise ValueError("password_required")
    if value != value.strip(_USERNAME_TRIM_CHARS):
        raise ValueError("password_leading_or_trailing_whitespace")
    if len(value) < 8:
        raise ValueError("password_too_short")


security = HTTPBearer()


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)


def create_access_token(data: Dict[str, Any], expires_delta: Optional[timedelta] = None) -> str:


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
                                                                    
# ``require_staff_or_admin`` (products, categories, knowledge, documents,
# pricing, orders, warranty). Refactoring all of those is OUT OF SCOPE for
                                                               
                                                            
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

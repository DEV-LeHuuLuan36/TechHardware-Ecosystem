


from enum import Enum
from typing import Iterable, Set, Dict, Any, Sequence

from fastapi import Depends, HTTPException, status


class Role(str, Enum):
    SALES = "SALES"
    PRODUCT_ADMIN = "PRODUCT_ADMIN"
    SALES_MANAGER = "SALES_MANAGER"
    SYSTEM_ADMIN = "SYSTEM_ADMIN"


# Coarse permission groups, used by the frontend RoleGuard/AdminLayout to
# decide which nav items to show. Keep in sync with PHAN_TICH_THIET_KE_v2.md
# §6.1 (BUC-02 access matrix).
ROLE_PERMISSIONS: Dict[Role, Set[str]] = {
    Role.SALES: {
        "view_products",
        "use_copilot",
        "use_compatibility_checker",
        "view_own_history",
    },
    Role.PRODUCT_ADMIN: {
        "view_products",
        "edit_products",
        "edit_categories",
        "edit_policies",
        "upload_documents",
    },
    Role.SALES_MANAGER: {
        "view_products",
        "approve_documents",
        "approve_policies",
        "view_dashboard",
        "view_all_history",
    },
    Role.SYSTEM_ADMIN: {
        "view_products",
        "edit_products",
        "edit_categories",
        "edit_policies",
        "upload_documents",
        "approve_documents",
        "approve_policies",
        "view_dashboard",
        "view_all_history",
        "manage_users",
        "manage_ai_config",
        "view_audit_log",
    },
}


def check_role(user: Dict[str, Any], allowed: Sequence[Role]) -> Dict[str, Any]:
    """Pure function: raise 403 if ``user['role']`` is not in ``allowed``.

    Used both directly (for legacy wrappers and tests) and indirectly via
    :func:`require_role` (which injects the user via FastAPI).
    """
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user_role = user.get("role")
    allowed_values = {r.value for r in allowed}
    if user_role not in allowed_values:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": {
                    "code": "INSUFFICIENT_ROLE",
                    "message": "Bạn không có quyền thực hiện thao tác này.",
                    "detail": {
                        "required_roles": sorted(allowed_values),
                        "current_role": user_role,
                    },
                }
            },
        )
    return user


def require_role(*allowed: Role):


    # Lazy import here: routers call ``require_role`` AFTER ``core.security``
    # has been fully imported, which is when ``core.rbac`` is itself being
    # imported from inside ``core.security``.  Pulling in ``get_current_user``
    # lazily breaks the cycle.
    from core.security import get_current_user

    async def _checker(
        current_user: Dict[str, Any] = Depends(get_current_user),
    ) -> Dict[str, Any]:
        if current_user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return check_role(current_user, allowed)

    return _checker


def has_role(user: Dict[str, Any], *allowed: Role) -> bool:
    """Plain helper for non-FastAPI code (e.g., unit tests)."""
    if not user:
        return False
    return user.get("role") in {r.value for r in allowed}


def roles_for(user: Dict[str, Any]) -> Set[Role]:
    """Return the set of :class:`Role` values this user possesses. Currently
    each user has exactly one role; this helper exists so callers don't have
    to special-case the singular form."""
    if not user:
        return set()
    val = user.get("role")
    for r in Role:
        if r.value == val:
            return {r}
    return set()

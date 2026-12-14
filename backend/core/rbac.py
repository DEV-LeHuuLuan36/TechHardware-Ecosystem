"""Canonical RBAC for the platform.

Single source of truth for role → capability mapping. Endpoints gate on
``Role`` enum values only; a username never grants or removes a
capability.

Business roles (the DOCX workflow):

- ``SALES`` — uses the assistant and approved data only. Cannot upload
  or approve anything.
- ``SALES_MANAGER`` — uploads the catalogue DOCX, previews it, manages
  their own drafts and submits them for review. Cannot approve.
- ``PRODUCT_ADMIN`` — reviews submitted sessions (preview, diff, errors)
  and approves or rejects them with a reason.
- ``SYSTEM_ADMIN`` — manages accounts, roles, configuration and
  operations. Can perform every review action, with audit.
"""

from enum import Enum
from typing import Set, Dict, Any, Sequence

from fastapi import Depends, HTTPException, status


class Role(str, Enum):
    SALES = "SALES"
    PRODUCT_ADMIN = "PRODUCT_ADMIN"
    SALES_MANAGER = "SALES_MANAGER"
    SYSTEM_ADMIN = "SYSTEM_ADMIN"


#: Capabilities granted to each role. Kept coarse on purpose — the
#: endpoint layer still has to verify the object-level permission
#: (e.g. "only your own draft"), which a role string cannot express.
ROLE_PERMISSIONS: Dict[Role, Set[str]] = {
    Role.SALES: {
        "view_products",
        "use_copilot",
        "use_compatibility_checker",
        "view_own_history",
    },
    Role.SALES_MANAGER: {
        "view_products",
        "use_copilot",
        "use_compatibility_checker",
        "view_own_history",
        "view_dashboard",
        "view_team_history",
        "upload_documents",
        "submit_documents",
        "manage_own_drafts",
    },
    Role.PRODUCT_ADMIN: {
        "view_products",
        "use_copilot",
        "use_compatibility_checker",
        "view_own_history",
        "view_dashboard",
        "edit_products",
        "edit_categories",
        "edit_policies",
        "upload_documents",
        "submit_documents",
        "manage_own_drafts",
        "approve_documents",
        "reject_documents",
        "rebuild_knowledge",
    },
    Role.SYSTEM_ADMIN: {
        "view_products",
        "use_copilot",
        "use_compatibility_checker",
        "view_own_history",
        "view_dashboard",
        "view_all_history",
        "view_team_history",
        "edit_products",
        "edit_categories",
        "edit_policies",
        "upload_documents",
        "submit_documents",
        "manage_own_drafts",
        "approve_documents",
        "reject_documents",
        "rebuild_knowledge",
        "manage_users",
        "manage_ai_config",
        "manage_configuration",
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
    """FastAPI dependency: authenticate, then require one of ``allowed``."""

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


def has_permission(user: Dict[str, Any], permission: str) -> bool:
    """Return True when the user's role grants ``permission``."""
    return any(
        permission in ROLE_PERMISSIONS.get(role, set())
        for role in roles_for(user)
    )

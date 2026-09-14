"""AuditLog read API — T1.2.

Append-only log of every state-changing action performed by an admin.
SYSTEM_ADMIN can read; other roles get 403.
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, Query

from core.rbac import Role, require_role
from repositories.documents import audit_log_repo
from schemas import AuditLogResponse

router = APIRouter(prefix="/audit-logs", tags=["audit-logs"])


@router.get(
    "/",
    response_model=List[AuditLogResponse],
    dependencies=[Depends(require_role(Role.SYSTEM_ADMIN))],
)
async def list_audit_logs(
    target_type: Optional[str] = Query(
        default=None, description="Filter by target type (e.g. 'document')"
    ),
    target_id: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
):
    if target_type and target_id:
        rows = await audit_log_repo.list_for_target(
            target_type=target_type, target_id=target_id, limit=limit
        )
    else:
        rows = await audit_log_repo.list_recent(limit=limit)
    return [AuditLogResponse(**r) for r in rows]

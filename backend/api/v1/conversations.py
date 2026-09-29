"""T5.1 — Conversation history (UC-L01) and trace (UC-L02) endpoints.

Scope (TASKLIST.md §T5.1):
  UC-L01  GET  /api/v1/conversations                  — history list (RBAC-filtered)
  UC-L01  GET  /api/v1/conversations/{message_id}   — one message detail
  UC-L02  GET  /api/v1/messages/{id}/trace          — BR-10 provenance trail

RBAC (PHAN_TICH_THIET_KE_v2.md §6.1 BUC-02):
  UC-L01  SALES       → own messages only (IDOR: 404 for others)
  UC-L01  SM / SA    → all messages
  UC-L02  SM / SA    → trace (SALES cannot see the data trail)

No "conversation" entity is created. Each assistant message is listed
independently; the FE groups them by session. See §6 of the design
doc for the reasoning.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from typing import Any

from core.rbac import Role, check_role
from core.security import get_current_user
from schemas.conversations import (
    MessageListItem,
    MessageListResponse,
    TracePolicySnapshot,
    TraceResponse,
)
from services.history_service import get_message_history, get_message_trace


router = APIRouter(tags=["history"])


def _sales_or_manager() -> Any:
    """Allow SALES (with IDOR), SALES_MANAGER, SYSTEM_ADMIN."""
    async def _checker(
        current_user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return check_role(current_user, (Role.SALES, Role.SALES_MANAGER, Role.SYSTEM_ADMIN))
    return _checker


# ---------------------------------------------------------------------------
# UC-L01: History list  GET /conversations
# ---------------------------------------------------------------------------

@router.get(
    "/conversations",
    response_model=MessageListResponse,
)
async def list_conversations(
    limit: int = 50,
    current_user: dict[str, Any] = Depends(_sales_or_manager()),
) -> MessageListResponse:
    """Return the assistant message history for the current user (or all
    users for Sales Manager / System Admin).

    SALES     → only messages where ``user_id == current_user['_id']``
    SM / SA  → all messages

    Returns messages sorted ``created_at DESC`` (newest first).
    """
    items, total = await get_message_history(
        current_user=current_user,
        limit=limit,
    )
    return MessageListResponse(
        items=[MessageListItem(**r) for r in items],
        total=total,
    )


@router.get(
    "/history/{message_id}",
    response_model=MessageListItem,
)
async def get_conversation_message(
    message_id: str,
    current_user: dict[str, Any] = Depends(_sales_or_manager()),
) -> MessageListItem:
    """Return one assistant message by id (UC-L01 detail).

    SALES → 404 if the message belongs to another user (IDOR protection).
    SM / SA → can read any message.
    """
    # Reuse the history service; it already filters by user_id for SALES.
    items, _ = await get_message_history(
        current_user=current_user,
        limit=200,
    )
    for item in items:
        if item.get("message_id") == message_id:
            return MessageListItem(**item)
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="message_not_found",
    )


# ---------------------------------------------------------------------------
# UC-L02: Trace  GET /messages/{id}/trace
# ---------------------------------------------------------------------------

@router.get(
    "/messages/{message_id}/trace",
    response_model=TraceResponse,
)
async def get_message_trace_endpoint(
    message_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> TraceResponse:
    """Return the full provenance trail for one assistant message (BR-10).

    RBAC: SALES_MANAGER or SYSTEM_ADMIN only.
    SALES receives HTTP 403 (BR-01).

    The response includes:
      - message metadata (query, answer, outcome, tokens)
      - context build identity (snapshot_version, built_at, mode)
      - included document versions from the knowledge snapshot
      - included policy snapshots from the context build (BR-10)
      - per-citation segment tokens and snippets
    """
    # Explicit role check so we return 403 (not 404) for unauthorized roles.
    if not (current_user.get("role") in (Role.SALES_MANAGER.value, Role.SYSTEM_ADMIN.value)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": {
                    "code": "INSUFFICIENT_ROLE",
                    "message": "Bạn không có quyền xem lịch sử này.",
                    "detail": {
                        "required_roles": [
                            Role.SALES_MANAGER.value,
                            Role.SYSTEM_ADMIN.value,
                        ],
                        "current_role": current_user.get("role"),
                    },
                }
            },
        )

    trace = await get_message_trace(
        message_id=message_id,
        current_user=current_user,
    )
    if trace is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy câu trả lời này.",
        )

    # Serialize policy_snapshots → TracePolicySnapshot
    policy_snapshots_raw = trace.pop("policy_snapshots", []) or []
    policy_snapshots = [
        TracePolicySnapshot(
            policy_id=ps.get("policy_id", ""),
            version_no=ps.get("version_no", 0),
            title=ps.get("title", ""),
            approved_at=ps.get("approved_at").isoformat(timespec="seconds")
                if ps.get("approved_at") else None,
            tiers=ps.get("tiers") or [],
        )
        for ps in policy_snapshots_raw
    ]
    trace["included_policy_versions"] = policy_snapshots

    return TraceResponse(**trace)

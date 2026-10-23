


from __future__ import annotations

from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, status
from typing import Any

from core.rbac import Role, check_role
from core.security import get_current_user
from schemas.conversations import (
    ConversationRestoreResponse,
    ConversationStatePayload,
    ConversationTurn,
    MessageListItem,
    MessageListResponse,
    TracePolicySnapshot,
    TraceResponse,
)
from services.history_service import get_message_history, get_message_trace


router = APIRouter(tags=["history"])

# Placeholder shown when a stored draft has no approved text. The raw AI
# draft is deliberately NOT sent: it never passed validation.
_DRAFT_MISSING_TEXT = "⚠️ Bản lưu chưa có nội dung đã kiểm chứng."

# Which chat bubble a draft belongs to. Everything that is not a
# marketing type is a customer reply.
_DRAFT_KIND_BY_TYPE = {
    "marketing_post": "marketing",
    "marketing_description": "marketing",
}


def _sales_or_manager() -> Any:
    """Allow SALES (with IDOR), SALES_MANAGER, SYSTEM_ADMIN."""
    async def _checker(
        current_user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return check_role(current_user, (Role.SALES, Role.SALES_MANAGER, Role.SYSTEM_ADMIN))
    return _checker


# ---------------------------------------------------------------------------
# History list  GET /conversations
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
    """Return one assistant message by id."""

                                                                         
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
# Restore  GET /conversations/{conversation_id}
# ---------------------------------------------------------------------------

@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationRestoreResponse,
)
async def restore_conversation(
    conversation_id: str,
    limit: int = 200,
    current_user: dict[str, Any] = Depends(_sales_or_manager()),
) -> ConversationRestoreResponse:
    """Replay one conversation so the FE can rebuild the chat.

    The history list (``GET /conversations``) is message-oriented and
    newest-first, which is fine for an audit view but not for
    reopening a chat: the FE needs the turns in order AND the
    conversation pointers (active product, confirmed storage/colour,
    pending clarification) so a follow-up such as "256GB" is still
    understood.
    """
    from core.database import get_database
    from services.conversation_state import ensure_owned

    db = get_database()
    if db is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="database_unavailable",
        )

    # Owner check lives in conversation_state.ensure_owned: a row owned
    # by another Sales user resolves to None and we answer 404 so the
    # FE cannot probe for the existence of someone else's chat.
    state = await ensure_owned(conversation_id, current_user)
    uid = str(
        current_user.get("id") or current_user.get("_id") or ""
    )
    is_privileged = current_user.get("role") in (
        Role.SALES_MANAGER.value, Role.SYSTEM_ADMIN.value,
    )
    if state is None:
        # No state row. Fall back to a message-ownership check so a
        # conversation whose state was pruned still restores its text.
        owned = await db["messages"].find_one(
            {
                "conversation_id": conversation_id,
                "role": "assistant",
                **({} if is_privileged else {"user_id": uid}),
            },
            sort=[("created_at", -1)],
        )
        if owned is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="conversation_not_found",
            )

    query: dict[str, Any] = {"conversation_id": conversation_id}
    if not is_privileged:
        query["user_id"] = uid
    rows = await (
        db["messages"]
        .find(query)
        .sort("created_at", 1)
        .limit(max(1, min(limit, 500)))
        .to_list(length=max(1, min(limit, 500)))
    )

    # Only assistant rows are persisted (each carries the user query it
    # answered), so the user side of each exchange is rebuilt from
    # ``query`` right before its answer.
    turns: list[ConversationTurn] = []
    # Content / marketing drafts live in ``generated_contents``, not in
    # ``messages``. Merging them here (ordered by created_at) lets a
    # reload replay one thread with both kinds of turn in the order
    # they were written. Drafts with no conversation_id are left alone
    # — we never guess which chat they belong to.
    draft_query: dict[str, Any] = {"conversation_id": conversation_id}
    if not is_privileged:
        draft_query["user_id"] = uid
    draft_rows = await (
        db["generated_contents"]
        .find(draft_query)
        .sort("created_at", 1)
        .limit(max(1, min(limit, 500)))
        .to_list(length=max(1, min(limit, 500)))
    )

    def _draft_turn(r: dict[str, Any]) -> list[ConversationTurn]:
        """One user question + one draft answer, oldest first."""
        approved = r.get("content_final")
        if approved is None:
            # No approved text stored: show the notice instead of
            # substituting the raw, unverified AI draft.
            approved = _DRAFT_MISSING_TEXT
        asked = str(r.get("source_query") or "").strip()
        out: list[ConversationTurn] = []
        if asked:
            out.append(ConversationTurn(
                role="user",
                text=asked,
                created_at=r.get("created_at"),
            ))
        out.append(ConversationTurn(
            role="assistant",
            text=approved,
            outcome=r.get("outcome"),
            mode=r.get("content_type"),
            snapshot_version=r.get("snapshot_version"),
            draft_id=str(r.get("id") or r.get("_id") or "") or None,
            draft_kind=_DRAFT_KIND_BY_TYPE.get(str(r.get("content_type") or ""), "content"),
            draft_tone=r.get("tone"),
            draft_generated=r.get("content_generated") or "",
            feedback_rating=(r.get("feedback") or {}).get("rating"),
            created_at=r.get("created_at"),
        ))
        return out

    for r in rows:
        role = str(r.get("role") or "assistant")
        if role == "assistant":
            asked = str(r.get("query") or "").strip()
            if asked:
                turns.append(ConversationTurn(
                    role="user",
                    text=asked,
                    created_at=r.get("created_at"),
                ))
            turns.append(ConversationTurn(
                message_id=str(r.get("id") or r.get("_id") or "") or None,
                role="assistant",
                text=str(r.get("content") or ""),
                outcome=r.get("outcome"),
                mode=r.get("mode"),
                snapshot_version=r.get("snapshot_version"),
                citations=list(r.get("citations") or []),
                feedback_rating=(r.get("feedback") or {}).get("rating"),
                created_at=r.get("created_at"),
            ))
        elif role == "user":
            turns.append(ConversationTurn(
                message_id=str(r.get("id") or r.get("_id") or "") or None,
                role="user",
                text=str(r.get("query") or r.get("content") or ""),
                created_at=r.get("created_at"),
            ))

    for r in draft_rows:
        turns.extend(_draft_turn(r))

    # Interleave by creation time so the replayed thread reads in the
    # order it was actually produced. QA rows have no user-side row of
    # their own, so they are stamped slightly earlier than the draft
    # that was written after them.
    turns.sort(key=lambda t: (t.created_at is None, t.created_at or datetime.min))

    state_payload = ConversationStatePayload()
    if state is not None:
        state_payload = ConversationStatePayload(
            active_product_id=state.active_product_id,
            active_product_name=state.active_product_name,
            confirmed_storage=state.confirmed_storage,
            confirmed_color=state.confirmed_color,
            pending_clarification=state.pending_clarification,
            last_turn_kind=state.last_turn_kind,
            candidate_variants=list(state.candidate_variants or []),
        )

    return ConversationRestoreResponse(
        conversation_id=conversation_id,
        turns=turns,
        state=state_payload,
    )


# ---------------------------------------------------------------------------
# Trace  GET /messages/{id}/trace
# ---------------------------------------------------------------------------

@router.get(
    "/messages/{message_id}/trace",
    response_model=TraceResponse,
)
async def get_message_trace_endpoint(
    message_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> TraceResponse:
    """Return the full provenance trail for one message."""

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

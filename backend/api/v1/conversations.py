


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

_DRAFT_MISSING_TEXT = "⚠️ Bản lưu chưa có nội dung đã kiểm chứng."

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

    state = await ensure_owned(conversation_id, current_user)
    uid = str(
        current_user.get("id") or current_user.get("_id") or ""
    )
    from core.rbac_team import visible_user_ids

    # ``visible`` is None for SYSTEM_ADMIN (no restriction) and a set
    # of owner ids for everyone else (own + direct reports).
    visible = await visible_user_ids(current_user)
    is_privileged = visible is None
    allowed_ids = visible if visible is not None else set()
    scope: dict[str, Any] = (
        {"user_id": {"$in": sorted(allowed_ids)}}
        if allowed_ids
        else {"user_id": uid}
    )
    if state is None:
        owned = await db["messages"].find_one(
            {
                "conversation_id": conversation_id,
                "role": "assistant",
                **({} if is_privileged else scope),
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
        query.update(scope)
    rows = await (
        db["messages"]
        .find(query)
        .sort("created_at", 1)
        .limit(max(1, min(limit, 500)))
        .to_list(length=max(1, min(limit, 500)))
    )

    turns: list[ConversationTurn] = []
    draft_query: dict[str, Any] = {"conversation_id": conversation_id}
    if not is_privileged:
        draft_query.update(scope)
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
                stream_conflict=r.get("stream_conflict"),
                verified_alternative=r.get("verified_alternative"),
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

    turns.sort(key=lambda t: (t.created_at is None, t.created_at or datetime.min))

    state_payload = ConversationStatePayload()
    if state is not None:
        _cands = []
        for _c in list(state.candidate_variants or []):
            if not isinstance(_c, dict):
                continue
            _cands.append({
                "option_id": str(_c.get("option_id") or _c.get("product_id") or _c.get("variant_sku") or ""),
                "product_id": str(_c.get("product_id") or ""),
                "product_name": str(_c.get("product_name") or ""),
                "variant_sku": str(_c.get("variant_sku") or ""),
                "storage": str(_c.get("storage") or ""),
                "color": str(_c.get("color") or ""),
                "price": _c.get("price"),
                "stock_qty": _c.get("stock_qty"),
            })
        state_payload = ConversationStatePayload(
            active_product_id=state.active_product_id,
            active_product_name=state.active_product_name,
            confirmed_storage=state.confirmed_storage,
            confirmed_color=state.confirmed_color,
            confirmed_variant_sku=getattr(state, "confirmed_variant_sku", None),
            confirmed_qty=getattr(state, "confirmed_qty", None),
            pending_clarification=state.pending_clarification,
            pending_clarification_id=state.pending_clarification_id,
            pending_reason=getattr(state, "pending_reason", None),
            pending_intent=getattr(state, "pending_intent", None),
            last_turn_kind=state.last_turn_kind,
            candidate_variants=_cands,
        )

    return ConversationRestoreResponse(
        conversation_id=conversation_id,
        turns=turns,
        state=state_payload,
    )



@router.get(
    "/messages/{message_id}/trace",
    response_model=TraceResponse,
)
async def get_message_trace_endpoint(
    message_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> TraceResponse:
    """Return the full provenance trail for one message."""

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

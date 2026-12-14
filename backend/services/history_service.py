


from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from core.rbac import Role, has_role



def _serialize_dt(value: Any) -> Optional[str]:
    """Return ISO string for a datetime, or None."""
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    return None


def _extract_snippet(text: str | None, max_chars: int = 200) -> Optional[str]:
    """Return first ``max_chars`` of a text, stripping excess whitespace."""
    if not text:
        return None
    cleaned = re.sub(r"\s+", " ", text.strip())
    return cleaned[:max_chars] if len(cleaned) > max_chars else cleaned


                       

async def get_message_history(
    *,
    current_user: Dict[str, Any],
    limit: int = 50,
) -> tuple[List[Dict[str, Any]], int]:
    """Return assistant message rows for the history list.

    SALES     → filter ``user_id == current_user['_id']``
    SM        → own messages plus the direct reports' messages
    SA        → no filter (all users)

    Returns ``(rows, total_count)``. Rows are enriched with computed
    fields: ``has_citations``, ``has_feedback``.

    Rows are sorted ``created_at DESC``.
    """
    from repositories.messages import messages_repo
    from core.rbac_team import visible_user_ids

    query: Dict[str, Any] = {"role": "assistant"}
    if not (has_role(current_user, Role.SALES_MANAGER) or
            has_role(current_user, Role.SYSTEM_ADMIN)):
        # Everyone else (SALES) sees only their own messages.
        uid = str(current_user.get("id") or current_user.get("_id") or "")
        query["user_id"] = uid
    elif has_role(current_user, Role.SALES_MANAGER):
        allowed = await visible_user_ids(current_user)
        query["$or"] = [
            {"user_id": uid} for uid in sorted(allowed or set())
        ] or [{"user_id": str(current_user.get("id") or "")}]

    rows = await messages_repo.get_all(
        query=query,
        limit=limit,
        sort_by="created_at",
        descending=True,
    )

    total = await messages_repo.count(query=query)

    enriched: List[Dict[str, Any]] = []
    for r in rows:
        r["has_citations"] = bool(r.get("citations"))
        feedback = r.get("feedback")
        r["has_feedback"] = feedback is not None
        r["feedback_rating"] = feedback.get("rating") if feedback else None
        r["message_id"] = str(r.get("id") or r.get("_id") or "")
        r.pop("_id", None)
        r.pop("id", None)
        r["created_at"] = _serialize_dt(r.get("created_at"))
        enriched.append(r)

    return enriched, total


                

async def get_message_trace(
    *,
    message_id: str,
    current_user: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Return full provenance trail for one assistant message.

    RBAC: SALES_MANAGER or SYSTEM_ADMIN only.
    Returns ``None`` (404) for unauthorized roles or missing messages.

    Combines data from:
      - ``messages``        → query, content, outcome, tokens, latency
      - ``context_builds`` → snapshot_version, mode, token_budget, segments,
                              policy_snapshots, product_data_hash
      - ``knowledge_snapshots`` → included_doc_versions, included_policy_versions
    """
    if not (has_role(current_user, Role.SALES_MANAGER) or
            has_role(current_user, Role.SYSTEM_ADMIN)):
        return None

    from repositories.messages import messages_repo
    from repositories.context_builds import context_build_repo
    from repositories.knowledge_snapshots import knowledge_snapshot_repo

    msg = await messages_repo.get_by_id(message_id)
    if not msg:
        return None

    trace: Dict[str, Any] = {
        "message_id": str(msg.get("id") or msg.get("_id") or ""),
        "conversation_id": msg.get("conversation_id"),
        "user_id": str(msg.get("user_id") or ""),
        "username": msg.get("username", ""),
        "query": msg.get("query"),
        "content": msg.get("content"),
        "outcome": msg.get("outcome"),
        "llm_latency_ms": msg.get("latency_ms"),
        "prompt_tokens": msg.get("prompt_tokens"),
        "completion_tokens": msg.get("completion_tokens"),
    }

    ctx_id = msg.get("context_build_id")
    if ctx_id:
        try:
            ctx = await context_build_repo.get_by_build_id(ctx_id)
        except Exception:
            ctx = None
    else:
        ctx = None

    if ctx:
        trace["context_build_id"] = str(ctx.get("id") or ctx.get("_id") or "")
        trace["snapshot_version"] = int(ctx.get("snapshot_version") or 0)
        trace["snapshot_built_at"] = _serialize_dt(ctx.get("created_at"))
        trace["mode"] = ctx.get("mode")
        trace["token_budget"] = ctx.get("token_budget")
        trace["tokens_used"] = ctx.get("tokens_used")
        trace["build_latency_ms"] = ctx.get("build_latency_ms")
        trace["product_data_hash"] = ctx.get("product_data_hash")

        sv = ctx.get("snapshot_version")
        if sv:
            snap = await knowledge_snapshot_repo.get_by_version(int(sv))
            if snap:
                doc_vers = snap.get("included_doc_versions") or []
                for d in doc_vers:
                    if d.get("doc_id") is not None:
                        d["doc_id"] = str(d["doc_id"])
                    if d.get("version_id") is not None:
                        d["version_id"] = str(d["version_id"])
                trace["included_doc_versions"] = doc_vers
                trace["included_policy_versions"] = snap.get("included_policy_versions") or []

                                                      
        trace["policy_snapshots"] = ctx.get("policy_snapshots") or []

        citations_raw = msg.get("citations") or []
        segments = ctx.get("segments") or []

        seg_map: Dict[tuple, Dict] = {}
        for seg in segments:
            key = (
                str(seg.get("source_type") or ""),
                str(seg.get("source_id") or ""),
                int(seg.get("version_no") or 0),
            )
            if key not in seg_map:
                seg_map[key] = seg

        trace_citations: List[Dict[str, Any]] = []
        for c in citations_raw:
            key = (
                str(c.get("source_type") or ""),
                str(c.get("source_id") or ""),
                int(c.get("version_no") or 0),
            )
            seg = seg_map.get(key, {})
            trace_citations.append({
                "source_type": c.get("source_type"),
                "source_id": str(c.get("source_id") or ""),
                "version_no": c.get("version_no"),
                "title": c.get("title"),
                "snippet": _extract_snippet(c.get("excerpt")),
                "token_count": seg.get("token_count"),
            })
        trace["citations"] = trace_citations

    else:
        trace["context_build_id"] = None
        trace["snapshot_version"] = 0
        trace["snapshot_built_at"] = None
        trace["mode"] = msg.get("mode")
        trace["token_budget"] = None
        trace["tokens_used"] = None
        trace["build_latency_ms"] = None
        trace["product_data_hash"] = None
        trace["included_doc_versions"] = []
        trace["included_policy_versions"] = []
        trace["policy_snapshots"] = []
        trace["citations"] = []

    return trace

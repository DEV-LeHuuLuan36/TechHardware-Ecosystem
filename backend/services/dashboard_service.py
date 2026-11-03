


from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

from motor.motor_asyncio import AsyncIOMotorClient


def _client() -> AsyncIOMotorClient:


    from core.config import settings

    return AsyncIOMotorClient(settings.MONGODB_URI)


def _dt(days_ago: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days_ago)



async def _count(coll_name: str, match: dict[str, Any]) -> int:
    client = _client()
    db = client[os.environ.get("MONGODB_DATABASE", "tech_hardware_db")]
    return await db[coll_name].count_documents(match)


async def _aggregate(coll_name: str, pipeline: list[dict[str, Any]]) -> list[dict[str, Any]]:
    client = _client()
    db = client[os.environ.get("MONGODB_DATABASE", "tech_hardware_db")]
    cursor = db[coll_name].aggregate(pipeline)
    return await cursor.to_list(length=None)


async def _distinct_count(coll_name: str, field: str, match: dict[str, Any]) -> int:
    client = _client()
    db = client[os.environ.get("MONGODB_DATABASE", "tech_hardware_db")]
    vals = await db[coll_name].distinct(field, filter=match)
    return len([v for v in vals if v is not None])



async def usage_metrics(
    from_date: datetime,
    to_date: datetime,
    include_test: bool,
) -> dict[str, Any]:
    match: dict[str, Any] = {
        "role": "assistant",
        "created_at": {"$gte": from_date, "$lte": to_date},
    }
    if not include_test:
        match["source"] = {"$ne": "test"}

    total_queries = await _count("messages", match)

    active_users = await _distinct_count("messages", "user_id", match)

    pipeline = [
        {"$match": match},
        {
            "$group": {
                "_id": {
                    "$dateToString": {"format": "%Y-%m-%d", "date": "$created_at"}
                },
                "count": {"$sum": 1},
            }
        },
        {"$sort": {"_id": 1}},
    ]
    rows = await _aggregate("messages", pipeline)
    queries_per_day = [{"date": r["_id"], "count": r["count"]} for r in rows]

    return {
        "total_queries": total_queries,
        "active_users": active_users,
        "queries_per_day": queries_per_day,
    }



async def quality_metrics(
    from_date: datetime,
    to_date: datetime,
    include_test: bool,
) -> dict[str, Any]:
    # Citation/feedback/outcome rates over assistant messages. Missing
    # denominators return None so callers can render "missing".
    base_match: dict[str, Any] = {
        "role": "assistant",
        "created_at": {"$gte": from_date, "$lte": to_date},
    }
    if not include_test:
        base_match["source"] = {"$ne": "test"}

    non_no_data_match = {**base_match, "outcome": {"$ne": "NO_DATA"}}
    non_no_data_total = await _count("messages", non_no_data_match)

    if non_no_data_total > 0:
        cited_match = {
            **non_no_data_match,
            "citations.0": {"$exists": True},
        }
        cited_count = await _count("messages", cited_match)
        citation_rate = round(cited_count / non_no_data_total, 4)
    else:
        citation_rate = None

    has_feedback_match = {**base_match, "feedback": {"$exists": True, "$ne": None}}
    total_with_feedback = await _count("messages", has_feedback_match)
    if total_with_feedback > 0:
        up_match = {**has_feedback_match, "feedback.rating": "up"}
        up_count = await _count("messages", up_match)
        positive_feedback_rate = round(up_count / total_with_feedback, 4)
    else:
        positive_feedback_rate = None

    total_base = await _count("messages", base_match)
    if total_base > 0:
        no_data_count = await _count(
            "messages", {**base_match, "outcome": "NO_DATA"}
        )
        corrected_count = await _count(
            "messages", {**base_match, "outcome": "CORRECTED"}
        )
        fallback_count = await _count(
            "messages", {**base_match, "outcome": "FALLBACK"}
        )
        clarify_count = await _count(
            "messages", {**base_match, "outcome": "NEEDS_CLARIFICATION"}
        )
        no_data_rate = round(no_data_count / total_base, 4)
        corrected_rate = round(corrected_count / total_base, 4)
        # FALLBACK and NEEDS_CLARIFICATION are routing outcomes, not errors.
        fallback_rate = round(fallback_count / total_base, 4)
        needs_clarification_rate = round(clarify_count / total_base, 4)
    else:
        no_data_rate = None
        corrected_rate = None
        fallback_count = 0
        clarify_count = 0
        fallback_rate = None
        needs_clarification_rate = None

    return {
        "citation_rate": citation_rate,
        "positive_feedback_rate": positive_feedback_rate,
        "total_with_feedback": total_with_feedback,
        "no_data_rate": no_data_rate,
        "corrected_rate": corrected_rate,
        "fallback_rate": fallback_rate,
        "needs_clarification_rate": needs_clarification_rate,
        "fallback_count": fallback_count,
        "needs_clarification_count": clarify_count,
        "eligible_answers": total_base,
    }



async def performance_metrics(
    from_date: datetime,
    to_date: datetime,
    include_test: bool,
    b_eff: int,
) -> dict[str, Any]:
    # Latency/TTFT cover OK + CORRECTED only. ttft_ms is content
    # TTFT from the gateway; first SSE/meta is excluded.
    match: dict[str, Any] = {
        "role": "assistant",
        "created_at": {"$gte": from_date, "$lte": to_date},
        "outcome": {"$in": ["OK", "CORRECTED"]},
    }
    if not include_test:
        match["source"] = {"$ne": "test"}

    pipeline = [
        {"$match": match},
        {"$group": {"_id": None, "latencies": {"$push": "$latency_ms"}}},
    ]
    rows = await _aggregate("messages", pipeline)
    if rows:
        latencies = sorted(
            l for l in rows[0]["latencies"]
            if isinstance(l, (int, float)) and l >= 0
        )
        n = len(latencies)
        if n > 0:
            p50_idx = int(n * 0.50)
            p95_idx = min(int(n * 0.95), n - 1)
            latency_p50 = latencies[p50_idx]
            latency_p95 = latencies[p95_idx]
            latency_available = True
            latency_samples = n
        else:
            latency_p50 = None
            latency_p95 = None
            latency_available = False
            latency_samples = 0
    else:
        latency_p50 = None
        latency_p95 = None
        latency_available = False
        latency_samples = 0

                                                                 
    ttft_match = {**match, "ttft_ms": {"$exists": True, "$ne": None}}
    ttft_rows = await _aggregate("messages", [
        {"$match": ttft_match},
        {"$group": {"_id": None, "ttfts": {"$push": "$ttft_ms"}}},
    ])
    if ttft_rows and ttft_rows[0]["ttfts"]:
        ttfts = sorted(
            t for t in ttft_rows[0]["ttfts"]
            if isinstance(t, (int, float)) and t >= 0
        )
        n = len(ttfts)
        if n > 0:
            ttft_p50 = ttfts[int(n * 0.50)]
            ttft_p95 = ttfts[min(int(n * 0.95), n - 1)]
            ttft_available = True
            ttft_samples = n
        else:
            ttft_p50 = None
            ttft_p95 = None
            ttft_available = False
            ttft_samples = 0
    else:
        ttft_p50 = None
        ttft_p95 = None
        ttft_available = False
        ttft_samples = 0

    ctx_match: dict[str, Any] = {
        "created_at": {"$gte": from_date, "$lte": to_date},
    }
    if not include_test:
        ctx_match["_test_marker"] = {"$exists": False}

    ctx_pipeline = [
        {"$match": ctx_match},
        {
            "$group": {
                "_id": None,
                "avg_tokens_used": {"$avg": "$tokens_used"},
                "count": {"$sum": 1},
            }
        },
    ]
    ctx_rows = await _aggregate("context_builds", ctx_pipeline)
    if ctx_rows and ctx_rows[0]["count"] > 0:
        avg_tokens = ctx_rows[0]["avg_tokens_used"]
        if avg_tokens is None:
            context_utilisation = None
        else:
            context_utilisation = round(avg_tokens / b_eff, 4)
    else:
        context_utilisation = None

    return {
        "latency_p50_ms": latency_p50,
        "latency_p95_ms": latency_p95,
        "latency_available": latency_available,
        "latency_samples": latency_samples,
        "ttft_p50_ms": ttft_p50,
        "ttft_p95_ms": ttft_p95,
        "ttft_available": ttft_available,
        "ttft_samples": ttft_samples,
        "ttft_definition": "content",
        "first_sse_excluded": True,
        "context_utilisation": context_utilisation,
        "b_eff": b_eff,
    }



async def data_quality_metrics(
    from_date: datetime,
    to_date: datetime,
    include_test: bool,
) -> dict[str, Any]:
    pending_match: dict[str, Any] = {
        "status": "PendingApproval",
    }
    if not include_test:
        pending_match["is_synthetic"] = {"$ne": True}
    pending_docs = await _count("document_versions", pending_match)

    expired_match: dict[str, Any] = {
        "status": {"$in": ["Expired", "Superseded"]},
    }
    if not include_test:
        expired_match["is_synthetic"] = {"$ne": True}
    expired_docs = await _count("document_versions", expired_match)

    no_data_match: dict[str, Any] = {
        "role": "assistant",
        "outcome": "NO_DATA",
        "created_at": {"$gte": from_date, "$lte": to_date},
    }
    if not include_test:
        no_data_match["source"] = {"$ne": "test"}

    top_no_data_pipeline = [
        {"$match": no_data_match},
        {
            "$group": {
                "_id": "$query",
                "count": {"$sum": 1},
            }
        },
        {"$sort": {"count": -1}},
        {"$limit": 10},
        {"$project": {"_id": 0, "query": "$_id", "count": 1}},
    ]
    top_no_data = await _aggregate("messages", top_no_data_pipeline)

    return {
        "pending_approval_docs": pending_docs,
        "expired_superseded_docs": expired_docs,
        "top_no_data_queries": top_no_data,
    }


                                                        

async def ai_edit_metrics(
    from_date: datetime,
    to_date: datetime,
    include_test: bool,
) -> dict[str, Any]:
    match: dict[str, Any] = {
        "created_at": {"$gte": from_date, "$lte": to_date},
    }
    if not include_test:
        match["source"] = {"$ne": "test"}

    total = await _count("generated_contents", match)

    edited_match = {**match, "edited_at": {"$ne": None}}
    edited_count = await _count("generated_contents", edited_match)
    edit_rate = round(edited_count / total, 4) if total > 0 else None

    type_pipeline = [
        {"$match": match},
        {
            "$group": {
                "_id": "$content_type",
                "total": {"$sum": 1},
                "edited": {
                    "$sum": {"$cond": [{"$ne": ["$edited_at", None]}, 1, 0]}
                },
            }
        },
        {"$sort": {"_id": 1}},
    ]
    type_rows = await _aggregate("generated_contents", type_pipeline)

    by_type = []
    for row in type_rows:
        t = row["_id"] or "unknown"
        tot = row["total"]
        ed = row["edited"]
        by_type.append(
            {
                "content_type": t,
                "total": tot,
                "edited_count": ed,
                "edit_rate": round(ed / tot, 4) if tot > 0 else None,
            }
        )

    return {
        "total_contents": total,
        "edited_count": edited_count,
        "edit_rate": edit_rate,
        "by_content_type": by_type,
    }



async def sales_feedback_metrics(
    from_date: datetime,
    to_date: datetime,
    include_test: bool,
) -> dict[str, Any]:
    """Sales thumbs up/down from feedback.rating only.
    QA verdicts stay offline and never enter this denominator.
    """
    base_match: dict[str, Any] = {
        "created_at": {"$gte": from_date, "$lte": to_date},
    }
    if not include_test:
        base_match["source"] = {"$ne": "test"}

    msg_match = {
        **base_match,
        "role": "assistant",
    }
    msg_has_feedback = {
        **msg_match,
        "feedback.rating": {"$in": ["up", "down"]},
    }
    msg_total = await _count("messages", msg_has_feedback)
    msg_up = await _count("messages", {**msg_has_feedback, "feedback.rating": "up"})
    msg_down = await _count("messages", {**msg_has_feedback, "feedback.rating": "down"})

    draft_has_feedback = {
        **base_match,
        "feedback.rating": {"$in": ["up", "down"]},
    }
    draft_total = await _count("generated_contents", draft_has_feedback)
    draft_up = await _count("generated_contents", {**draft_has_feedback, "feedback.rating": "up"})
    draft_down = await _count("generated_contents", {**draft_has_feedback, "feedback.rating": "down"})

    total_ratings = msg_total + draft_total
    up_count = msg_up + draft_up
    down_count = msg_down + draft_down

    if total_ratings > 0:
        useful_rate = round(up_count / total_ratings, 4)
    else:
        useful_rate = None

    return {
        "total_ratings": total_ratings,
        "useful_count": up_count,
        "not_useful_count": down_count,
        "useful_rate": useful_rate,
    }



async def get_quality_dashboard(
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    include_test: bool = False,
    b_eff: int = 13884,
) -> dict[str, Any]:
    """Return all four metric groups + AI edit metrics for the given period.

    Args:
        from_date: Start of period (default: 7 days ago).
        to_date:   End of period (default: now).
        include_test: Include messages with source="test".
        b_eff:     Token budget constant (default 13884).
    """
    if to_date is None:
        to_date = datetime.now(timezone.utc)
    if from_date is None:
        from_date = _dt(7)

    usage = await usage_metrics(from_date, to_date, include_test)
    quality = await quality_metrics(from_date, to_date, include_test)
    perf = await performance_metrics(from_date, to_date, include_test, b_eff)
    data_q = await data_quality_metrics(from_date, to_date, include_test)
    ai_edit = await ai_edit_metrics(from_date, to_date, include_test)
    sales_feedback = await sales_feedback_metrics(from_date, to_date, include_test)

    return {
        "period": {
            "from": from_date.isoformat(),
            "to": to_date.isoformat(),
            "include_test": include_test,
        },
        "usage": usage,
        "quality": quality,
        "performance": perf,
        "data_quality": data_q,
        "ai_edit": ai_edit,
        "sales_feedback": sales_feedback,
    }

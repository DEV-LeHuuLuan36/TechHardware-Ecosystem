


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


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Group 1 — Usage
# ---------------------------------------------------------------------------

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

    # Queries per day — group by calendar day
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


# ---------------------------------------------------------------------------
# Group 2 — Quality
# ---------------------------------------------------------------------------

async def quality_metrics(
    from_date: datetime,
    to_date: datetime,
    include_test: bool,
) -> dict[str, Any]:
    base_match: dict[str, Any] = {
        "role": "assistant",
        "created_at": {"$gte": from_date, "$lte": to_date},
    }
    if not include_test:
        base_match["source"] = {"$ne": "test"}

    # Total non-NO_DATA messages (denominator for citation rate)
    non_no_data_match = {**base_match, "outcome": {"$ne": "NO_DATA"}}
    non_no_data_total = await _count("messages", non_no_data_match)

    # Citation rate: messages with at least one citation / non-NO_DATA total
    if non_no_data_total > 0:
        cited_match = {
            **non_no_data_match,
            "citations.0": {"$exists": True},
        }
        cited_count = await _count("messages", cited_match)
        citation_rate = round(cited_count / non_no_data_total, 4)
    else:
        citation_rate = 0.0

    # Feedback rate: messages with up/down rating / total with feedback
    has_feedback_match = {**base_match, "feedback": {"$exists": True, "$ne": None}}
    total_with_feedback = await _count("messages", has_feedback_match)
    if total_with_feedback > 0:
        up_match = {**has_feedback_match, "feedback.rating": "up"}
        up_count = await _count("messages", up_match)
        positive_feedback_rate = round(up_count / total_with_feedback, 4)
    else:
        positive_feedback_rate = 0.0

    # NO_DATA rate / CORRECTED rate (denominator = base_match total)
    total_base = await _count("messages", base_match)
    if total_base > 0:
        no_data_count = await _count(
            "messages", {**base_match, "outcome": "NO_DATA"}
        )
        corrected_count = await _count(
            "messages", {**base_match, "outcome": "CORRECTED"}
        )
        no_data_rate = round(no_data_count / total_base, 4)
        corrected_rate = round(corrected_count / total_base, 4)
    else:
        no_data_rate = 0.0
        corrected_rate = 0.0

    return {
        "citation_rate": citation_rate,
        "positive_feedback_rate": positive_feedback_rate,
        "total_with_feedback": total_with_feedback,
        "no_data_rate": no_data_rate,
        "corrected_rate": corrected_rate,
    }


# ---------------------------------------------------------------------------
# Group 3 — Performance
# ---------------------------------------------------------------------------

async def performance_metrics(
    from_date: datetime,
    to_date: datetime,
    include_test: bool,
    b_eff: int,
) -> dict[str, Any]:
    match: dict[str, Any] = {
        "role": "assistant",
        "created_at": {"$gte": from_date, "$lte": to_date},
        "outcome": {"$in": ["OK", "CORRECTED"]},
    }
    if not include_test:
        match["source"] = {"$ne": "test"}

    # Latency percentiles — MongoDB 5.0+ $percentile or approximation via sort
    pipeline = [
        {"$match": match},
        {"$group": {"_id": None, "latencies": {"$push": "$latency_ms"}}},
    ]
    rows = await _aggregate("messages", pipeline)
    if rows:
        latencies = sorted([l for l in rows[0]["latencies"] if l is not None])
        n = len(latencies)
        if n > 0:
            p50_idx = int(n * 0.50)
            p95_idx = min(int(n * 0.95), n - 1)
            latency_p50 = latencies[p50_idx]
            latency_p95 = latencies[p95_idx]
        else:
            latency_p50 = 0
            latency_p95 = 0
    else:
        latency_p50 = 0
        latency_p95 = 0

                                                                 
    ttft_match = {**match, "ttft_ms": {"$exists": True, "$ne": None}}
    ttft_rows = await _aggregate("messages", [
        {"$match": ttft_match},
        {"$group": {"_id": None, "ttfts": {"$push": "$ttft_ms"}}},
    ])
    if ttft_rows and ttft_rows[0]["ttfts"]:
        ttfts = sorted(ttft_rows[0]["ttfts"])
        n = len(ttfts)
        ttft_p50 = ttfts[int(n * 0.50)]
        ttft_p95 = ttfts[min(int(n * 0.95), n - 1)]
        ttft_available = True
    else:
        ttft_p50 = None
        ttft_p95 = None
        ttft_available = False

    # Context utilisation: avg(tokens_used / b_eff) from context_builds
    ctx_match: dict[str, Any] = {
        "created_at": {"$gte": from_date, "$lte": to_date},
    }
    if not include_test:
        # context_builds created by test scripts have a _test_marker field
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
        avg_tokens = ctx_rows[0]["avg_tokens_used"] or 0
        context_utilisation = round(avg_tokens / b_eff, 4)
    else:
        context_utilisation = 0.0

    return {
        "latency_p50_ms": latency_p50,
        "latency_p95_ms": latency_p95,
        "ttft_p50_ms": ttft_p50,
        "ttft_p95_ms": ttft_p95,
        "ttft_available": ttft_available,
        "context_utilisation": context_utilisation,
        "b_eff": b_eff,
    }


# ---------------------------------------------------------------------------
# Group 4 — Data Quality
# ---------------------------------------------------------------------------

async def data_quality_metrics(
    from_date: datetime,
    to_date: datetime,
    include_test: bool,
) -> dict[str, Any]:
    # Pending approval documents
    pending_match: dict[str, Any] = {
        "status": "PendingApproval",
    }
    if not include_test:
        pending_match["is_synthetic"] = {"$ne": True}
    pending_docs = await _count("document_versions", pending_match)

    # Expired + Superseded documents
    expired_match: dict[str, Any] = {
        "status": {"$in": ["Expired", "Superseded"]},
    }
    if not include_test:
        expired_match["is_synthetic"] = {"$ne": True}
    expired_docs = await _count("document_versions", expired_match)

    # Top-10 queries that returned NO_DATA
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


# ---------------------------------------------------------------------------
                                                        
# ---------------------------------------------------------------------------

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

    # Rate of edited (edited_at != null)
    edited_match = {**match, "edited_at": {"$ne": None}}
    edited_count = await _count("generated_contents", edited_match)
    edit_rate = round(edited_count / total, 4) if total > 0 else 0.0

    # Per content_type breakdown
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
                "edit_rate": round(ed / tot, 4) if tot > 0 else 0.0,
            }
        )

    return {
        "total_contents": total,
        "edited_count": edited_count,
        "edit_rate": edit_rate,
        "by_content_type": by_type,
    }


# ---------------------------------------------------------------------------
# Group 5 — Sales feedback (replaces the old "AI edit rate" card).
# ---------------------------------------------------------------------------

async def sales_feedback_metrics(
    from_date: datetime,
    to_date: datetime,
    include_test: bool,
) -> dict[str, Any]:
    """Counts of Sales user feedback (thumbs up / down) over the period.

    Counts BOTH assistant messages and generated content drafts.
    Only records whose ``feedback.rating`` is currently set count
    towards the totals. The Quality Dashboard renders "Chưa có đánh
    giá" when ``total_ratings == 0``; we still return zeroed numbers
    so the FE does not have to defend against nulls.

    NOTE: We intentionally ignore ``generated_contents.edited_at``
    here. Editing a content draft is not the same signal as the user
    finding an assistant answer helpful — they are orthogonal
    signals and were never correlated historically.
    """
    base_match: dict[str, Any] = {
        "created_at": {"$gte": from_date, "$lte": to_date},
    }
    if not include_test:
        base_match["source"] = {"$ne": "test"}

    # Assistant message bubble ratings.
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

    # Generated content drafts (customer_reply / quote_email /
    # cskh_script / marketing_post / marketing_description).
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
        # The FE renders "Chưa có đánh giá" in this case. Keep the
        # numeric value at 0 so any client expecting a number does
        # not crash.
        useful_rate = 0.0

    return {
        "total_ratings": total_ratings,
        "useful_count": up_count,
        "not_useful_count": down_count,
        "useful_rate": useful_rate,
    }


# ---------------------------------------------------------------------------
# Top-level aggregator
# ---------------------------------------------------------------------------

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
    # Group 5 in the Admin Quality Dashboard. The old `ai_edit`
    # field is still returned (in case any external report still
    # references it) but the Admin Quality page now renders
    # `sales_feedback` instead.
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

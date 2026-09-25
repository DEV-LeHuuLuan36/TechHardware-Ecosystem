# T5.2 — Quality Dashboard API (UC-L03, UC-L04).
#
# GET  /api/v1/dashboard/quality
# GET  /api/v1/dashboard/quality/export.csv
#
# Allowed roles: SALES_MANAGER, SYSTEM_ADMIN.
from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from api.v1.auth import get_current_user
from config.llm import B_EFF
from services.dashboard_service import get_quality_dashboard

# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------

class DashboardQuery(BaseModel):
    from_date: datetime | None = None
    to_date: datetime | None = None
    include_test: bool = False


class QualityDashboardResponse(BaseModel):
    period: dict[str, Any]
    usage: dict[str, Any]
    quality: dict[str, Any]
    performance: dict[str, Any]
    data_quality: dict[str, Any]
    ai_edit: dict[str, Any]


# ---------------------------------------------------------------------------
# Dependencies
# ---------------------------------------------------------------------------

ALLOWED_ROLES = ["SALES_MANAGER", "SYSTEM_ADMIN"]

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


async def require_manager_or_admin(
    current_user: dict = Depends(get_current_user),  # noqa: B008
) -> dict:
    if current_user.get("role") not in ALLOWED_ROLES:
        raise HTTPException(
            status_code=403,
            detail="Requires SALES_MANAGER or SYSTEM_ADMIN role",
        )
    return current_user


# ---------------------------------------------------------------------------
# GET /dashboard/quality
# ---------------------------------------------------------------------------

@router.get("/quality", response_model=QualityDashboardResponse)
async def get_quality_dashboard_endpoint(
    from_date: datetime | None = Query(  # noqa: B008
        default=None,
        description="Start of period (ISO 8601). Defaults to 7 days ago.",
    ),
    to_date: datetime | None = Query(  # noqa: B008
        default=None,
        description="End of period (ISO 8601). Defaults to now.",
    ),
    include_test: bool = Query(
        default=False,
        description="Include synthetic/test data in metrics. Default: false.",
    ),
    _user: dict = Depends(require_manager_or_admin),  # noqa: B008
) -> dict[str, Any]:
    """
    Return quality metrics across four groups for the specified period.

    **Allowed roles:** SALES_MANAGER, SYSTEM_ADMIN.

    Groups:
    1. **Usage** — total queries, active users, queries/day
    2. **Quality** — citation rate, positive feedback rate, NO_DATA rate, CORRECTED rate
    3. **Performance** — p50/p95 latency, TTFT (if available), context utilisation
    4. **Data quality** — pending docs, expired docs, top-N NO_DATA queries
    5. **AI Edit rate** — edit rate per content_type from generated_contents
    """
    data = await get_quality_dashboard(
        from_date=from_date,
        to_date=to_date,
        include_test=include_test,
        b_eff=B_EFF,
    )
    return data


# ---------------------------------------------------------------------------
# GET /dashboard/quality/export.csv
# ---------------------------------------------------------------------------


@router.get("/quality/export.csv")
async def export_quality_csv(
    from_date: datetime | None = Query(default=None),  # noqa: B008
    to_date: datetime | None = Query(default=None),  # noqa: B008
    include_test: bool = Query(default=False),
    _user: dict = Depends(require_manager_or_admin),  # noqa: B008
) -> StreamingResponse:
    """
    Export all dashboard metrics as a flat CSV file.

    Each row represents one metric with:
      period_start, period_end, include_test, group, metric_name, value
    """
    data = await get_quality_dashboard(
        from_date=from_date,
        to_date=to_date,
        include_test=include_test,
        b_eff=B_EFF,
    )

    period_from = data["period"]["from"]
    period_to = data["period"]["to"]
    inc_test = data["period"]["include_test"]

    rows: list[list[str]] = [
        ["period_from", "period_to", "include_test", "group", "metric", "value"],
    ]

    def add_row(group: str, metric: str, value: Any) -> None:
        rows.append([period_from, period_to, str(inc_test), group, metric, str(value)])

    # Usage
    u = data["usage"]
    add_row("usage", "total_queries", u["total_queries"])
    add_row("usage", "active_users", u["active_users"])
    for day_row in u.get("queries_per_day") or []:
        add_row(
            "usage",
            f"queries_per_day_{day_row['date']}",
            day_row["count"],
        )

    # Quality
    q = data["quality"]
    add_row("quality", "citation_rate", q["citation_rate"])
    add_row("quality", "positive_feedback_rate", q["positive_feedback_rate"])
    add_row("quality", "total_with_feedback", q["total_with_feedback"])
    add_row("quality", "no_data_rate", q["no_data_rate"])
    add_row("quality", "corrected_rate", q["corrected_rate"])

    # Performance
    p = data["performance"]
    add_row("performance", "latency_p50_ms", p["latency_p50_ms"])
    add_row("performance", "latency_p95_ms", p["latency_p95_ms"])
    add_row("performance", "ttft_available", p["ttft_available"])
    add_row("performance", "ttft_p50_ms", p["ttft_p50_ms"])
    add_row("performance", "ttft_p95_ms", p["ttft_p95_ms"])
    add_row("performance", "context_utilisation", p["context_utilisation"])
    add_row("performance", "b_eff", p["b_eff"])

    # Data quality
    dq = data["data_quality"]
    add_row("data_quality", "pending_approval_docs", dq["pending_approval_docs"])
    add_row("data_quality", "expired_superseded_docs", dq["expired_superseded_docs"])
    for i, q_item in enumerate(dq.get("top_no_data_queries") or []):
        add_row(
            "data_quality",
            f"top_no_data_query_{i + 1}",
            f"{q_item['query']} ({q_item['count']})",
        )

    # AI Edit
    ae = data["ai_edit"]
    add_row("ai_edit", "total_contents", ae["total_contents"])
    add_row("ai_edit", "edited_count", ae["edited_count"])
    add_row("ai_edit", "edit_rate", ae["edit_rate"])
    for ct_row in ae.get("by_content_type") or []:
        ct = ct_row["content_type"]
        add_row("ai_edit", f"edit_rate_{ct}", ct_row["edit_rate"])
        add_row("ai_edit", f"total_{ct}", ct_row["total"])
        add_row("ai_edit", f"edited_count_{ct}", ct_row["edited_count"])

    import csv
    import io

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerows(rows)
    output.seek(0)

    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=quality_dashboard.csv"
        },
    )

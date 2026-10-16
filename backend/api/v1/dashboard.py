                                         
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
    sales_feedback: dict[str, Any]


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
# GET /dashboard/quality/export.xlsx
# ---------------------------------------------------------------------------


@router.get("/quality/export.xlsx")
async def export_quality_xlsx(
    from_date: datetime | None = Query(default=None),  # noqa: B008
    to_date: datetime | None = Query(default=None),  # noqa: B008
    include_test: bool = Query(default=False),
    _user: dict = Depends(require_manager_or_admin),  # noqa: B008
) -> StreamingResponse:
    """
    Export all dashboard metrics as a 3-sheet XLSX workbook.

    Sheets:
      - "Tổng hợp"   : Nhóm | Chỉ số | Giá trị | Đơn vị | Giải thích
      - "Theo ngày"   : Ngày | Số truy vấn | Người dùng hoạt động
                        (every day in the period; 0 when missing)
      - "Câu hỏi chưa có dữ liệu" : Câu hỏi | Số lần
    """
    data = await get_quality_dashboard(
        from_date=from_date,
        to_date=to_date,
        include_test=include_test,
        b_eff=B_EFF,
    )

    # Late imports — openpyxl is heavy and not needed for the JSON path.
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()

    # ---- shared styles ----
    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(bold=True, color="F1F5F9")
    title_font = Font(bold=True, size=13, color="0F172A")
    thin = Side(border_style="thin", color="94A3B8")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center")

    # ---- Sheet 1: Tổng hợp ----
    ws = wb.active
    ws.title = "Tổng hợp"

    period_from = data["period"]["from"]
    period_to = data["period"]["to"]
    inc_test = data["period"]["include_test"]
    # Localised timestamp for the header.
    export_ts = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")

    # Period header.
    ws["A1"] = "Báo cáo Dashboard chất lượng"
    ws["A1"].font = title_font
    ws.merge_cells("A1:E1")

    ws["A2"] = f"Kỳ báo cáo: {period_from} → {period_to}"
    ws.merge_cells("A2:E2")
    ws["A3"] = f"Bao gồm dữ liệu thử nghiệm: {'Có' if inc_test else 'Không'}"
    ws.merge_cells("A3:E3")
    ws["A4"] = f"Thời điểm xuất: {export_ts}"
    ws.merge_cells("A4:E4")

    headers = ["Nhóm", "Chỉ số", "Giá trị", "Đơn vị", "Giải thích"]
    for col, name in enumerate(headers, start=1):
        cell = ws.cell(row=6, column=col, value=name)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center
        cell.border = border

    # Friendly metric labels (Vietnamese) keyed by (group, key).
    # Order matches the original CSV so the rows are predictable.
    metrics_rows: list[tuple[str, str, object, str, str]] = []

    # ----- Usage group -----
    u = data["usage"]
    metrics_rows.append(("Sử dụng", "Tổng số truy vấn", u["total_queries"], "truy vấn", "Số lượt người dùng đã hỏi trong kỳ"))
    metrics_rows.append(("Sử dụng", "Người dùng hoạt động", u["active_users"], "người", "Số tài khoản khác nhau đã gửi truy vấn"))
    metrics_rows.append(("Sử dụng", "Trung bình / ngày",
                         round(u["total_queries"] / max(len(u.get("queries_per_day") or []), 1), 2),
                         "truy vấn/ngày",
                         "Tổng truy vấn chia cho số ngày có dữ liệu trong kỳ"))

    # ----- Quality group -----
    q = data["quality"]
    metrics_rows.append(("Chất lượng", "Tỷ lệ có trích dẫn", q["citation_rate"], "%",
                         "Tỷ lệ câu trả lời có trích dẫn trên tổng số câu trả lời không phải NO_DATA"))
    metrics_rows.append(("Chất lượng", "Tỷ lệ phản hồi tích cực", q["positive_feedback_rate"], "%",
                         "Tỷ lệ đánh giá 'tốt' trên tổng số đánh giá"))
    metrics_rows.append(("Chất lượng", "Tổng số có đánh giá", q["total_with_feedback"], "đánh giá",
                         "Số câu trả lời đã được người dùng chấm sao"))
    metrics_rows.append(("Chất lượng", "Tỷ lệ NO_DATA", q["no_data_rate"], "%",
                         "Tỷ lệ câu trả lời 'chưa có dữ liệu' — hệ thống không gọi mô hình"))
    metrics_rows.append(("Chất lượng", "Tỷ lệ CORRECTED", q["corrected_rate"], "%",
                         "Tỷ lệ câu trả lời đã được sửa số liệu cho khớp"))

    # ----- Performance group -----
    p = data["performance"]
    metrics_rows.append(("Vận hành", "Độ trễ p50", p["latency_p50_ms"], "ms",
                         "Thời gian phản hồi trung vị (50% câu trả)"))
    metrics_rows.append(("Vận hành", "Độ trễ p95", p["latency_p95_ms"], "ms",
                         "Top 5% câu trả chậm nhất"))
    metrics_rows.append(("Vận hành", "TTFT khả dụng", p["ttft_available"], "Có/Không",
                         "Đã bật đo thời gian phản hồi đầu tiên hay chưa"))
    metrics_rows.append(("Vận hành", "TTFT p50",
                         p["ttft_p50_ms"] if p["ttft_p50_ms"] is not None else "",
                         "ms",
                         "Thời gian tới token đầu tiên — trung vị"))
    metrics_rows.append(("Vận hành", "TTFT p95",
                         p["ttft_p95_ms"] if p["ttft_p95_ms"] is not None else "",
                         "ms",
                         "Thời gian tới token đầu tiên — p95"))
    metrics_rows.append(("Vận hành", "Sử dụng ngữ cảnh", p["context_utilisation"], "%",
                         "Tỷ lệ dùng ngân sách token ngữ cảnh trung bình"))
    metrics_rows.append(("Vận hành", "Ngân sách ngữ cảnh (b_eff)", p["b_eff"], "token",
                         "Ngân sách token cho mỗi lượt gọi"))

    # ----- Data quality group -----
    dq = data["data_quality"]
    metrics_rows.append(("Chất lượng dữ liệu", "Tài liệu chờ duyệt", dq["pending_approval_docs"], "phiên bản",
                         "Phiên bản tài liệu đang chờ duyệt"))
    metrics_rows.append(("Chất lượng dữ liệu", "Tài liệu hết hạn / lỗi thời", dq["expired_superseded_docs"], "phiên bản",
                         "Phiên bản tài liệu đã hết hạn hoặc bị thay thế"))

    # ----- AI edit group -----
    ae = data["ai_edit"]
    metrics_rows.append(("Chỉnh sửa AI", "Tổng nội dung AI đã tạo", ae["total_contents"], "nội dung",
                         "Số nội dung do AI tạo trong kỳ"))
    metrics_rows.append(("Chỉnh sửa AI", "Đã được chỉnh sửa", ae["edited_count"], "nội dung",
                         "Số nội dung do AI tạo nhưng nhân viên đã sửa"))
    metrics_rows.append(("Chỉnh sửa AI", "Tỷ lệ chỉnh sửa", ae["edit_rate"], "%",
                         "Tỷ lệ nội dung AI bị nhân viên sửa lại"))

    # Sub-breakdown by content_type — localise the labels.
    type_labels = {
        "customer_reply": "Thư trả lời khách",
        "quote_email": "Báo giá sỉ",
        "cskh_script": "Kịch bản CSKH",
        "marketing_post": "Bài marketing",
        "marketing_description": "Mô tả sản phẩm",
    }
    for row in ae.get("by_content_type") or []:
        ct = row["content_type"]
        label = type_labels.get(ct, ct)
        metrics_rows.append((f"Chỉnh sửa AI – {label}", "Tổng", row["total"], "nội dung",
                             f"Số nội dung AI tạo cho loại '{label}'"))
        metrics_rows.append((f"Chỉnh sửa AI – {label}", "Đã sửa", row["edited_count"], "nội dung",
                             f"Số nội dung AI tạo cho '{label}' đã được sửa"))
        metrics_rows.append((f"Chỉnh sửa AI – {label}", "Tỷ lệ sửa", row["edit_rate"], "%",
                             f"Tỷ lệ sửa của loại nội dung '{label}'"))

    # Write the metric rows.
    pct_keys = {
        "Tỷ lệ có trích dẫn", "Tỷ lệ phản hồi tích cực", "Tỷ lệ NO_DATA",
        "Tỷ lệ CORRECTED", "Sử dụng ngữ cảnh", "Tỷ lệ sửa", "Tỷ lệ chỉnh sửa",
    }
    bool_keys = {"TTFT khả dụng"}
    for r_idx, (group, name, value, unit, desc) in enumerate(metrics_rows, start=7):
        ws.cell(row=r_idx, column=1, value=group).border = border
        ws.cell(row=r_idx, column=2, value=name).border = border
        val_cell = ws.cell(row=r_idx, column=3, value=value)
        val_cell.border = border
        if name in pct_keys and isinstance(value, (int, float)):
            val_cell.number_format = "0.00%"
        elif name in bool_keys:
            val_cell.value = "Có" if value else "Không"
        ws.cell(row=r_idx, column=4, value=unit).border = border
        ws.cell(row=r_idx, column=5, value=desc).border = border

    # Auto-width each column.
    widths = [22, 30, 14, 14, 60]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    # ---- Sheet 2: Theo ngày ----
    ws2 = wb.create_sheet("Theo ngày")
    headers2 = ["Ngày", "Số truy vấn", "Người dùng hoạt động"]
    for col, name in enumerate(headers2, start=1):
        cell = ws2.cell(row=1, column=col, value=name)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center
        cell.border = border

    # Materialise every day in the period so empty days still appear.
    from datetime import date, timedelta as _td
    try:
        start_day = date.fromisoformat(period_from[:10])
    except ValueError:
        start_day = datetime.fromisoformat(period_from).date()
    try:
        end_day = date.fromisoformat(period_to[:10])
    except ValueError:
        end_day = datetime.fromisoformat(period_to).date()

    by_day_queries = {row["date"]: row["count"] for row in (u.get("queries_per_day") or [])}

    # Active users per day need a separate aggregation. We use the
    # existing service data via the helper below so we don't change the
    # metric definitions.
    from services.dashboard_service import _aggregate
    users_match = {
        "created_at": {"$gte": datetime.fromisoformat(period_from), "$lte": datetime.fromisoformat(period_to)},
    }
    if not inc_test:
        users_match["source"] = {"$ne": "test"}
    users_pipeline = [
        {"$match": users_match},
        {
            "$group": {
                "_id": {
                    "$dateToString": {"format": "%Y-%m-%d", "date": "$created_at"}
                },
                "users": {"$addToSet": "$user_id"},
            }
        },
        {"$project": {"_id": 1, "users_count": {"$size": "$users"}}},
    ]
    users_rows = await _aggregate("messages", users_pipeline)
    by_day_users = {r["_id"]: r["users_count"] for r in users_rows}

    cursor = start_day
    day_idx = 2
    while cursor <= end_day:
        day_str = cursor.isoformat()
        ws2.cell(row=day_idx, column=1, value=day_str).border = border
        ws2.cell(row=day_idx, column=2, value=by_day_queries.get(day_str, 0)).border = border
        ws2.cell(row=day_idx, column=3, value=by_day_users.get(day_str, 0)).border = border
        cursor += _td(days=1)
        day_idx += 1

    for i, w in enumerate([14, 16, 22], start=1):
        ws2.column_dimensions[get_column_letter(i)].width = w

    # ---- Sheet 3: Câu hỏi chưa có dữ liệu ----
    ws3 = wb.create_sheet("Câu hỏi chưa có dữ liệu")
    headers3 = ["Câu hỏi", "Số lần"]
    for col, name in enumerate(headers3, start=1):
        cell = ws3.cell(row=1, column=col, value=name)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center
        cell.border = border
    for i, q_item in enumerate(dq.get("top_no_data_queries") or [], start=2):
        ws3.cell(row=i, column=1, value=q_item["query"]).border = border
        ws3.cell(row=i, column=2, value=q_item["count"]).border = border
    for i, w in enumerate([80, 12], start=1):
        ws3.column_dimensions[get_column_letter(i)].width = w

    # Serialise.
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    filename = "quality_dashboard.xlsx"
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"'
        },
    )


@router.get("/quality/export.csv")
async def export_quality_csv(
    from_date: datetime | None = Query(default=None),  # noqa: B008
    to_date: datetime | None = Query(default=None),  # noqa: B008
    include_test: bool = Query(default=False),
    _user: dict = Depends(require_manager_or_admin),  # noqa: B008
) -> StreamingResponse:
    """
    Legacy CSV export. Kept so older dashboards / curl scripts keep
    working until the operator migrates to the new XLSX route.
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

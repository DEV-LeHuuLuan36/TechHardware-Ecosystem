"""Tests for the Excel export endpoint.

The endpoint is read-only and shaped exactly like the dashboard service
output, so we exercise the XLSX serialisation against the real service
function with a freshly built MONGO database. No real data is touched.
"""

from __future__ import annotations

import io
from datetime import datetime
from typing import Any

import pytest
import pytest_asyncio
from openpyxl import load_workbook

from app.main import app
from core.config import settings
from core.database import connect_to_mongo, close_mongo_connection, get_database
from motor.motor_asyncio import AsyncIOMotorClient
from services.dashboard_service import (
    _aggregate,
    _count,
    get_quality_dashboard,
)


isolated_test_db = True


@pytest_asyncio.fixture(autouse=True)
async def _ensure_db():
    """Connect to the isolated MongoDB before any test runs."""
    await connect_to_mongo()
    yield
    await close_mongo_connection()


def _bearer(role: str = "SYSTEM_ADMIN", username: str = "sysadmin") -> dict[str, str]:
    from core.security import create_access_token
    tok = create_access_token({"sub": username, "username": username, "role": role})
    return {"Authorization": f"Bearer {tok}"}


@pytest.mark.asyncio
async def test_excel_export_three_sheets_and_headers(monkeypatch):
    """The XLSX endpoint returns a workbook with three sheets and the
    expected column headers."""
    import httpx

    # Seed a couple of synthetic rows so the export has data to format.
    db = get_database()
    now = datetime.utcnow()
    await db.messages.insert_many([
        {
            "role": "assistant",
            "outcome": "OK",
            "created_at": now,
            "user_id": "u1",
            "source": "production",
            "citations": [{"source_type": "doc", "source_id": "d1", "version_no": 1}],
            "latency_ms": 200,
            "ttft_ms": 50,
        },
        {
            "role": "assistant",
            "outcome": "NO_DATA",
            "created_at": now,
            "user_id": "u2",
            "source": "production",
            "query": "Test query 1",
            "citations": [],
        },
        {
            "role": "assistant",
            "outcome": "CORRECTED",
            "created_at": now,
            "user_id": "u1",
            "source": "production",
            "citations": [],
            "latency_ms": 350,
            "ttft_ms": 60,
        },
    ])
    await db.messages.create_index([("created_at", 1)])
    await db.context_builds.insert_one({
        "created_at": now,
        "tokens_used": 100,
        "source": "production",
    })
    await db.generated_contents.insert_many([
        {
            "created_at": now,
            "source": "production",
            "content_type": "customer_reply",
            "edited_at": now,
        },
        {
            "created_at": now,
            "source": "production",
            "content_type": "marketing_post",
            "edited_at": None,
        },
    ])

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        headers = {"Authorization": _bearer()["Authorization"]}
        resp = await client.get(
            "/api/v1/dashboard/quality/export.xlsx",
            params={"include_test": "true"},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )

        # Parse the file.
        wb = load_workbook(io.BytesIO(resp.content))
        assert set(wb.sheetnames) == {"Tổng hợp", "Theo ngày", "Câu hỏi chưa có dữ liệu"}

        # Sheet 1 headers
        ws1 = wb["Tổng hợp"]
        headers_row1 = [ws1.cell(row=6, column=c).value for c in range(1, 6)]
        assert headers_row1 == ["Nhóm", "Chỉ số", "Giá trị", "Đơn vị", "Giải thích"]

        # Sheet 2 headers
        ws2 = wb["Theo ngày"]
        headers_row2 = [ws2.cell(row=1, column=c).value for c in range(1, 4)]
        assert headers_row2 == ["Ngày", "Số truy vấn", "Người dùng hoạt động"]

        # Sheet 3 headers
        ws3 = wb["Câu hỏi chưa có dữ liệu"]
        headers_row3 = [ws3.cell(row=1, column=c).value for c in range(1, 3)]
        assert headers_row3 == ["Câu hỏi", "Số lần"]

    # Cleanup the seeded rows so other tests start clean.
    await db.messages.delete_many({"source": "production"})
    await db.context_builds.delete_many({"source": "production"})
    await db.generated_contents.delete_many({"source": "production"})


@pytest.mark.asyncio
async def test_excel_export_unauthenticated_rejected():
    """The XLSX endpoint refuses unauthenticated requests."""
    import httpx
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/v1/dashboard/quality/export.xlsx")
        assert resp.status_code in (401, 403)
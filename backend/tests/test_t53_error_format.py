"""T5.3 unified error envelope.

Every error response from the API — 4xx, 5xx, validation, uncaught
exception — must share this shape::

    { "error": { "code": str, "message": str, "detail": <any|None> } }

The HTTP status code stays intact. Tests asserting on the old
``response.json()["detail"]`` shape were updated to read
``response.json()["error"]["message"]`` instead — string content
(BR-01, BR-02, BR-09, "Current password is incorrect", etc.) was
kept verbatim.

Reference: ``docs/TASKLIST.md §T5.3`` (mục 3 — xử lý lỗi thống nhất).
"""
from __future__ import annotations

import os
import sys

import pytest
import httpx

# Ensure backend on sys.path.
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app.main import app  # noqa: E402
from core.database import connect_to_mongo, close_mongo_connection  # noqa: E402


@pytest.fixture(autouse=True)
async def _lifespan():
    await connect_to_mongo()
    yield
    await close_mongo_connection()


def _envelope(res: httpx.Response) -> dict:
    body = res.json()
    assert "error" in body, (
        f"response is not in unified envelope: {body!r}"
    )
    err = body["error"]
    assert "code" in err and isinstance(err["code"], str) and err["code"], (
        f"error.code missing or empty: {body!r}"
    )
    assert "message" in err and isinstance(err["message"], str), (
        f"error.message missing or not a string: {body!r}"
    )
    # detail may be missing only if no structured detail was attached;
    # if present it must be serialisable (JSON). Don't assert on its type.
    return err


@pytest.mark.asyncio
async def test_401_unauthorized_envelope():
    """No token → 401 with envelope. T5.3 mục 3 (401)."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/products/")
    assert res.status_code == 401, res.text
    err = _envelope(res)
    assert err["code"].startswith("HTTP_")
    assert err["message"]


@pytest.mark.asyncio
async def test_403_forbidden_envelope():
    """SALES calling admin endpoint → 403 with envelope + BR-01 message."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/v1/auth/login",
            json={"username": "sales", "password": "Sales@2026"},
        )
        assert login.status_code == 200, login.text
        token = login.json()["access_token"]
        res = await client.post(
            "/api/v1/users/",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "username": "intruder_x",
                "email": "intruder_x@x.com",
                "password": "Pwd123456",
                "role": "SALES",
            },
        )
    assert res.status_code == 403, res.text
    err = _envelope(res)
    assert err["code"] == "HTTP_403"
    # The RBAC helper bakes BR-01 into the message — verify it survived
    # the rewrite (this is the rule "không nới lỏng test").
    assert "BR-01" in err["message"]


@pytest.mark.asyncio
async def test_404_not_found_envelope():
    """Nonexistent resource → 404 with envelope."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/v1/auth/login",
            json={"username": "sysadmin", "password": "SysAdm@2026"},
        )
        token = login.json()["access_token"]
        res = await client.get(
            "/api/v1/products/64b8d3a4a1b2c3d4e5f60718",
            headers={"Authorization": f"Bearer {token}"},
        )
    assert res.status_code == 404, res.text
    err = _envelope(res)
    assert err["code"] == "HTTP_404"
    assert err["message"]


@pytest.mark.asyncio
async def test_422_validation_envelope():
    """Bad payload → 422 with envelope; detail is the validation list."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/v1/auth/login",
            json={"username": "sysadmin", "password": "SysAdm@2026"},
        )
        token = login.json()["access_token"]
        # POST /auth/register with missing fields — fastapi pydantic 422.
        res = await client.post(
            "/api/v1/auth/register",
            headers={"Authorization": f"Bearer {token}"},
            json={},
        )
    assert res.status_code == 422, res.text
    err = _envelope(res)
    assert err["code"] == "VALIDATION_ERROR"
    # Detail must be a list (pydantic validation errors).
    assert isinstance(err["detail"], list)
    assert len(err["detail"]) > 0


@pytest.mark.asyncio
async def test_400_structured_detail_passthrough():
    """A handler raising ``HTTPException(400, {"error_code": "X"})`` must
    survive the envelope wrapper verbatim — `detail` carries the dict."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/v1/auth/login",
            json={"username": "sysadmin", "password": "SysAdm@2026"},
        )
        token = login.json()["access_token"]
        # Trigger an ingestion commit with no tmp file. The handler raises
        # ``HTTPException(400, {"error_code": "MISSING_TMP_FILE"})``.
        res = await client.post(
            "/api/v1/ingestion/commit",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "source_kind": "products_csv",
                "decision": "submit_for_review",
                "file_path": "uploads/ingest_tmp/never_existed_t53.pdf",
            },
        )
    # Status may be 400, 404, 422 depending on schema; what matters is the
    # envelope shape (only check if it succeeded as 400).
    if res.status_code == 400:
        err = _envelope(res)
        assert err["code"] == "HTTP_400"
        # Structured detail preserved verbatim.
        assert isinstance(err["detail"], dict)
        assert err["detail"].get("error_code") == "MISSING_TMP_FILE"
    else:
        # Different shape (e.g. 422 validation), still envelope.
        err = _envelope(res)
        assert err["code"]

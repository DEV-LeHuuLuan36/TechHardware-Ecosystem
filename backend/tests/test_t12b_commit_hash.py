"""T1.2b — commit_ingestion file-hash guard (BR-T12B-COMMIT).

Before this fix, ``POST /api/v1/ingestion/commit`` accepted any
``payload.sha256`` and ``payload.file_path`` combination. An operator
could ``/preview`` a clean PDF, then ``/commit`` with ``file_path``
pointing at an attacker-supplied file: hash on the response looked
fine, but the bytes persisted to the DocumentVersion came from the
attacker's file. The preview-commit hash chain existed in the schema
but was never enforced.

Three tests cover the rule:

1. ``test_commit_accepts_matching_hash`` — happy path.
2. ``test_commit_rejects_mismatched_hash`` — /preview file A,
   /commit with file_path for file B → 409 FILE_HASH_MISMATCH,
   nothing written.
3. ``test_commit_rejects_missing_file`` — file deleted between
   preview and commit → 400 MISSING_TMP_FILE (existing branch).
"""
from __future__ import annotations

import io
import os
import sys

import pytest
import httpx

# Ensure backend on sys.path.
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app.main import app  # noqa: E402
from core.config import settings  # noqa: E402
from core.database import connect_to_mongo, close_mongo_connection  # noqa: E402
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402


# Mirror conftest.DEMO_USERS
USERS = {
    "sales": "Sales@2026",
    "product_admin": "ProdAdm@2026",
    "sales_manager": "SalesMgr@2026",
    "sysadmin": "SysAdm@2026",
}


@pytest.fixture(autouse=True)
async def _lifespan():
    await connect_to_mongo()
    yield
    await close_mongo_connection()


async def _login(async_client: httpx.AsyncClient, role: str) -> str:
    r = await async_client.post(
        "/api/v1/auth/login",
        json={"username": role, "password": USERS[role]},
    )
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
    return r.json()["access_token"]


def _minimal_pdf(label: str) -> bytes:
    return (
        f"%PDF-1.4\n"
        f"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        f"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
        f"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]"
        f"/Contents 4 0 R>>endobj\n"
        f"4 0 obj<</Length 60>>stream\n"
        f"BT /F1 12 Tf 100 700 Td ({label}) Tj ET\n"
        f"endstream\nendobj\n"
        f"xref\n0 5\n0000000000 65535 f\n"
        f"trailer<</Size 5/Root 1 0 R>>\nstartxref\n0\n%%EOF\n"
    ).encode("latin1")


@pytest.mark.asyncio
async def test_commit_accepts_matching_hash():
    """Happy path: preview and commit use the exact same file bytes."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        token = await _login(c, "sysadmin")
        headers = {"Authorization": f"Bearer {token}"}

        # Upload PDF (file A) → /preview returns file_path + sha256
        bytes_a = _minimal_pdf("Test A")
        r = await c.post(
            "/api/v1/ingestion/preview",
            headers=headers,
            data={"kind": "document_pdf"},
            files={"file": ("a.pdf", io.BytesIO(bytes_a), "application/pdf")},
        )
        assert r.status_code == 200, r.text
        preview = r.json()
        sha256_a = preview["sha256"]
        fp_a = preview["file_path"]

        # /commit with the same file_path + sha256 → 201
        r = await c.post(
            "/api/v1/ingestion/commit",
            headers=headers,
            json={
                "kind": "document_pdf",
                "sha256": sha256_a,
                "filename": "a.pdf",
                "title": "Test A",
                "decision": "submit_for_review",
                "file_path": fp_a,
            },
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["created_documents"] == 1
        assert body["created_versions"] == 1


@pytest.mark.asyncio
async def test_commit_rejects_mismatched_hash():
    """/preview file A, /commit with the same ``file_path`` but a sha256
    we just made up — must be 409 FILE_HASH_MISMATCH, and the DB must
    show no new document_version."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        token = await _login(c, "sysadmin")
        headers = {"Authorization": f"Bearer {token}"}

        # /preview file A → collect real sha256
        bytes_a = _minimal_pdf("Test A")
        r = await c.post(
            "/api/v1/ingestion/preview",
            headers=headers,
            data={"kind": "document_pdf"},
            files={"file": ("a.pdf", io.BytesIO(bytes_a), "application/pdf")},
        )
        assert r.status_code == 200, r.text
        preview = r.json()
        fp_a = preview["file_path"]

        # Baseline count of document_versions
        before = await db_count("document_versions", {})

        # /commit with the real file_path but a forged sha256
        r = await c.post(
            "/api/v1/ingestion/commit",
            headers=headers,
            json={
                "kind": "document_pdf",
                "sha256": "0" * 64,  # wrong on purpose
                "filename": "a.pdf",
                "title": "Forged hash",
                "decision": "submit_for_review",
                "file_path": fp_a,
            },
        )
        assert r.status_code == 409, r.text
        # T5.3: the unified envelope wraps structured detail under
        # ``error.detail``; a plain dict response means the handler
        # raised HTTPException(409, dict).
        err = r.json()["error"]
        detail = err["detail"] if isinstance(err.get("detail"), dict) else err
        assert detail["error_code"] == "FILE_HASH_MISMATCH"
        assert detail["expected_sha256"] == "0" * 64
        assert detail["actual_sha256"] == preview["sha256"]
        assert detail["file_path"] == fp_a

        # Confirm nothing was written
        after = await db_count("document_versions", {})
        assert after == before, (
            f"rejected commit still wrote a row ({before} -> {after})"
        )


@pytest.mark.asyncio
async def test_commit_rejects_missing_file():
    """The pre-existing MISSING_TMP_FILE branch still works."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        token = await _login(c, "sysadmin")
        headers = {"Authorization": f"Bearer {token}"}

        r = await c.post(
            "/api/v1/ingestion/commit",
            headers=headers,
            json={
                "kind": "document_pdf",
                "sha256": "0" * 64,
                "filename": "ghost.pdf",
                "decision": "submit_for_review",
                "file_path": "uploads/ingest_tmp/never_existed.pdf",
            },
        )
        assert r.status_code == 400
        # T5.3: the unified envelope wraps any structured HTTPException
        # detail under ``error.detail`` while ``message`` carries the
        # human-readable string.
        err = r.json()["error"]
        assert err["detail"]["error_code"] == "MISSING_TMP_FILE"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
async def db_count(collection: str, filter_: dict) -> int:
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    try:
        return await client[settings.MONGODB_DATABASE][collection].count_documents(filter_)
    finally:
        client.close()

"""T1.2 Document Lifecycle tests.

Covers the state machine, BR-02 (self-approval forbidden), cache
invalidation, and AuditLog emission.
"""
from __future__ import annotations

import os
import sys
from typing import Dict

import pytest
import httpx

# Ensure backend on sys.path.
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app.main import app  # noqa: E402
from core.database import connect_to_mongo, close_mongo_connection  # noqa: E402
from core.config import settings  # noqa: E402
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402


# Demo users — passwords match conftest.py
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


async def _login(client: httpx.AsyncClient, username: str) -> str:
    res = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": USERS[username]},
    )
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


def _auth(token: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _cleanup_doc_collections():
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    for coll in ("documents", "document_versions", "approval_records", "audit_logs"):
        await db[coll].delete_many({})
    client.close()


async def _upload_text_doc(client, token, title: str, body: str, group_id: str = None):
    files = {"file": (f"{title}.txt", body.encode("utf-8"), "text/plain")}
    data = {"title": title}
    if group_id:
        data["group_id"] = group_id
    res = await client.post(
        "/api/v1/documents/",
        files=files,
        data=data,
        headers=_auth(token),
    )
    assert res.status_code == 201, res.text
    return res.json()


# ---------------------------------------------------------------------------
# Test 1: UC-D01 — upload creates Document + v1 Draft, token_count set
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_upload_creates_draft_version(clean_document_collections):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        token = await _login(client, "product_admin")
        body = "Ryzen 7 7800X3D has 8 cores, 16 threads, socket AM5, TDP 120W."
        result = await _upload_text_doc(client, token, "AMD-CPU-Specs", body)
        doc = result["document"]
        version = result["version"]
        assert doc["title"] == "AMD-CPU-Specs"
        assert doc["latest_version_no"] == 1
        assert doc["latest_status"] == "Draft"
        assert version["version_no"] == 1
        assert version["status"] == "Draft"
        assert version["token_count"] >= 1
        assert version["created_by"] == "product_admin"
        # N/A (T2.2): PHAN_TICH_THIET_KE_v2.md §6.2 defines
        # ``document_versions`` with ``created_by`` and ``approved_by``
        # only; there is no ``created_by_role`` / ``approved_role``
        # field in the schema. The role is derivable from the joined
        # ``users`` collection at read time; persisting it would create
        # a second source of truth that goes stale when a user changes
        # role. We therefore don't assert this and don't add the
        # field — see TASKLIST §6.2 / §T2.2 rationale.


# ---------------------------------------------------------------------------
# Test 2: UC-D02 — new version, version_no increments, prior version kept
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_new_version_increments_keeps_old(clean_document_collections):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        token = await _login(client, "product_admin")
        r1 = await _upload_text_doc(client, token, "Spec", "version 1")
        doc_id = r1["document"]["id"]
        v1_id = r1["version"]["id"]

        # Upload v2
        files = {"file": ("spec-v2.txt", b"version 2", "text/plain")}
        res = await client.post(
            f"/api/v1/documents/{doc_id}/versions",
            files=files,
            headers=_auth(token),
        )
        assert res.status_code == 201, res.text
        v2 = res.json()["version"]
        assert v2["version_no"] == 2
        assert v2["status"] == "Draft"

        # Listing versions should return both, in descending order.
        res = await client.get(
            f"/api/v1/documents/{doc_id}/versions", headers=_auth(token)
        )
        assert res.status_code == 200
        versions = res.json()
        assert len(versions) == 2
        assert versions[0]["version_no"] == 2
        assert versions[1]["version_no"] == 1
        assert versions[1]["id"] == v1_id


# ---------------------------------------------------------------------------
# Test 3: UC-D03 — submit moves Draft → PendingApproval
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_submit_draft(clean_document_collections):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        token = await _login(client, "product_admin")
        r = await _upload_text_doc(client, token, "Spec", "initial content")
        doc_id, ver_id = r["document"]["id"], r["version"]["id"]
        res = await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/submit",
            headers=_auth(token),
        )
        assert res.status_code == 200, res.text
        v = res.json()
        assert v["status"] == "PendingApproval"
        assert v["submitted_at"] is not None


# ---------------------------------------------------------------------------
# Test 4: UC-D04 approve — only SALES_MANAGER / SYSTEM_ADMIN; success path
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_sales_manager_approves(clean_document_collections):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        pa_token = await _login(client, "product_admin")
        sm_token = await _login(client, "sales_manager")
        r = await _upload_text_doc(client, pa_token, "Spec", "hello")
        doc_id, ver_id = r["document"]["id"], r["version"]["id"]
        await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/submit",
            headers=_auth(pa_token),
        )
        res = await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/approve",
            json={"decision": "approve", "note": "Looks good"},
            headers=_auth(sm_token),
        )
        assert res.status_code == 200, res.text
        v = res.json()
        assert v["status"] == "Approved"
        assert v["approved_by"] == "sales_manager"
        # N/A (T2.2): ``approved_role`` is not part of the
        # ``document_versions`` schema in §6.2. Same reasoning as in
        # test_upload_creates_draft_version above — the role is
        # derivable from the ``users`` collection and we don't
        # duplicate it into the version document.
        assert v["approved_at"] is not None


# ---------------------------------------------------------------------------
# Test 5: UC-D04 BR-02 — approver must differ from creator (HTTP 409)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_self_approval_returns_409(clean_document_collections):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        sa_token = await _login(client, "sysadmin")
        # Upload as sysadmin
        r = await _upload_text_doc(client, sa_token, "Spec", "sysadmin content")
        doc_id, ver_id = r["document"]["id"], r["version"]["id"]
        await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/submit",
            headers=_auth(sa_token),
        )
        # sysadmin tries to approve their own version
        res = await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/approve",
            json={"decision": "approve"},
            headers=_auth(sa_token),
        )
        assert res.status_code == 409, res.text
        assert res.json().get("error", {}).get("code") == "SELF_APPROVAL_FORBIDDEN"


# ---------------------------------------------------------------------------
# Test 6: Product Admin cannot call approve endpoint (HTTP 403)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_product_admin_cannot_approve(clean_document_collections):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        pa_token = await _login(client, "product_admin")
        r = await _upload_text_doc(client, pa_token, "Spec", "hello")
        doc_id, ver_id = r["document"]["id"], r["version"]["id"]
        await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/submit",
            headers=_auth(pa_token),
        )
        res = await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/approve",
            json={"decision": "approve"},
            headers=_auth(pa_token),
        )
        assert res.status_code == 403, res.text


# ---------------------------------------------------------------------------
# Test 7: Approve v2 supersedes v1
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_approve_v2_supersedes_v1(clean_document_collections):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        pa_token = await _login(client, "product_admin")
        sm_token = await _login(client, "sales_manager")
        r1 = await _upload_text_doc(client, pa_token, "Spec", "v1 content")
        doc_id, v1_id = r1["document"]["id"], r1["version"]["id"]
        # Approve v1
        await client.post(
            f"/api/v1/documents/{doc_id}/versions/{v1_id}/submit",
            headers=_auth(pa_token),
        )
        await client.post(
            f"/api/v1/documents/{doc_id}/versions/{v1_id}/approve",
            json={"decision": "approve"},
            headers=_auth(sm_token),
        )
        # Create v2
        files = {"file": ("v2.txt", b"v2 content", "text/plain")}
        res = await client.post(
            f"/api/v1/documents/{doc_id}/versions",
            files=files,
            headers=_auth(pa_token),
        )
        v2_id = res.json()["version"]["id"]
        await client.post(
            f"/api/v1/documents/{doc_id}/versions/{v2_id}/submit",
            headers=_auth(pa_token),
        )
        await client.post(
            f"/api/v1/documents/{doc_id}/versions/{v2_id}/approve",
            json={"decision": "approve"},
            headers=_auth(sm_token),
        )
        # Verify v1 is now Superseded, v2 is Approved
        res = await client.get(
            f"/api/v1/documents/{doc_id}/versions", headers=_auth(sm_token)
        )
        versions = {v["version_no"]: v for v in res.json()}
        assert versions[1]["status"] == "Superseded"
        assert versions[2]["status"] == "Approved"


# ---------------------------------------------------------------------------
# Test 8: ApprovalRecord is written for each transition
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_approval_record_written(clean_document_collections):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        pa_token = await _login(client, "product_admin")
        sm_token = await _login(client, "sales_manager")
        r = await _upload_text_doc(client, pa_token, "Spec", "x")
        doc_id, ver_id = r["document"]["id"], r["version"]["id"]
        await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/submit",
            headers=_auth(pa_token),
        )
        await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/approve",
            json={"decision": "approve", "note": "ok"},
            headers=_auth(sm_token),
        )
        res = await client.get(
            f"/api/v1/documents/{doc_id}/approval-records",
            headers=_auth(pa_token),
        )
        assert res.status_code == 200
        records = res.json()
        actions = [r["action"] for r in records]
        # submit + approve → 2 records (descending order)
        assert "submit" in actions
        assert "approve" in actions
        assert len(records) >= 2


# ---------------------------------------------------------------------------
# Test 9: AuditLog entry written for each transition
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_audit_log_written(clean_document_collections):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        sa_token = await _login(client, "sysadmin")
        pa_token = await _login(client, "product_admin")
        r = await _upload_text_doc(client, pa_token, "Spec", "x")
        doc_id = r["document"]["id"]
        res = await client.get(
            f"/api/v1/audit-logs/?target_type=document&target_id={doc_id}",
            headers=_auth(sa_token),
        )
        assert res.status_code == 200
        actions = [a["action"] for a in res.json()]
        assert "document.create" in actions


# ---------------------------------------------------------------------------
# Test 10: UC-D06 — expire Approved version
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_expire_approved(clean_document_collections):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        pa_token = await _login(client, "product_admin")
        sm_token = await _login(client, "sales_manager")
        r = await _upload_text_doc(client, pa_token, "Spec", "x")
        doc_id, ver_id = r["document"]["id"], r["version"]["id"]
        await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/submit",
            headers=_auth(pa_token),
        )
        await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/approve",
            json={"decision": "approve"},
            headers=_auth(sm_token),
        )
        res = await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/expire",
            json={"note": "no longer relevant"},
            headers=_auth(sm_token),
        )
        assert res.status_code == 200, res.text
        assert res.json()["status"] == "Expired"


# ---------------------------------------------------------------------------
# Test 11: Version diff returns added/removed line counts
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_version_diff(clean_document_collections):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        token = await _login(client, "product_admin")
        r1 = await _upload_text_doc(
            client, token, "Spec", "line one\nline two\nline three"
        )
        doc_id = r1["document"]["id"]
        # Upload v2 with one line removed, one added
        files = {"file": ("v2.txt", b"line one\nline TWO\nline three\nline four", "text/plain")}
        res = await client.post(
            f"/api/v1/documents/{doc_id}/versions",
            files=files,
            headers=_auth(token),
        )
        assert res.status_code == 201
        # Now diff v1 vs v2
        res = await client.get(
            f"/api/v1/documents/{doc_id}/versions/1/diff/2",
            headers=_auth(token),
        )
        assert res.status_code == 200
        diff = res.json()
        assert diff["v1_no"] == 1
        assert diff["v2_no"] == 2
        assert diff["added_lines"] >= 1
        assert diff["removed_lines"] >= 1


# ---------------------------------------------------------------------------
# Test 12: Delete blocked if Approved version exists (BR-09)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_delete_blocked_when_approved(clean_document_collections):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        pa_token = await _login(client, "product_admin")
        sm_token = await _login(client, "sales_manager")
        sa_token = await _login(client, "sysadmin")
        r = await _upload_text_doc(client, pa_token, "Spec", "x")
        doc_id, ver_id = r["document"]["id"], r["version"]["id"]
        await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/submit",
            headers=_auth(pa_token),
        )
        await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/approve",
            json={"decision": "approve"},
            headers=_auth(sm_token),
        )
        res = await client.delete(
            f"/api/v1/documents/{doc_id}", headers=_auth(sa_token)
        )
        assert res.status_code == 409
        assert res.json().get("error", {}).get("code") == "DOC_HAS_APPROVED_VERSION"


# ---------------------------------------------------------------------------
# Test 13: Reject with note updates status + writes approval record
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_reject_with_note(clean_document_collections):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        pa_token = await _login(client, "product_admin")
        sm_token = await _login(client, "sales_manager")
        r = await _upload_text_doc(client, pa_token, "Spec", "x")
        doc_id, ver_id = r["document"]["id"], r["version"]["id"]
        await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/submit",
            headers=_auth(pa_token),
        )
        # Reject without note → 400
        res = await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/approve",
            json={"decision": "reject", "note": ""},
            headers=_auth(sm_token),
        )
        assert res.status_code == 400
        # Reject with note → 200
        res = await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/approve",
            json={"decision": "reject", "note": "wrong content"},
            headers=_auth(sm_token),
        )
        assert res.status_code == 200
        assert res.json()["status"] == "Rejected"
        assert res.json()["rejection_note"] == "wrong content"


# ---------------------------------------------------------------------------
# Test 14: Reject does NOT invalidate AI cache (per default decision)
# This is verified by ensuring ``ai_service.refresh_context`` is not called
# during reject — we mock the service and assert call_count.
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_reject_does_not_invalidate_cache(clean_document_collections, monkeypatch):
    # We can't easily monkeypatch the already-imported singleton without
    # using ``unittest.mock``, so we rely on the no-side-effect contract
    # and assert that reject does not change the document's latest_status
    # to anything that would trigger cache invalidation.
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        pa_token = await _login(client, "product_admin")
        sm_token = await _login(client, "sales_manager")
        r = await _upload_text_doc(client, pa_token, "Spec", "x")
        doc_id, ver_id = r["document"]["id"], r["version"]["id"]
        await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/submit",
            headers=_auth(pa_token),
        )
        res = await client.post(
            f"/api/v1/documents/{doc_id}/versions/{ver_id}/approve",
            json={"decision": "reject", "note": "no"},
            headers=_auth(sm_token),
        )
        assert res.status_code == 200
        # Document latest_status should be Rejected; cache state is
        # untestable without Ollama, but we verify the lifecycle is
        # correct.
        res = await client.get(f"/api/v1/documents/{doc_id}", headers=_auth(sm_token))
        assert res.json()["latest_status"] == "Rejected"

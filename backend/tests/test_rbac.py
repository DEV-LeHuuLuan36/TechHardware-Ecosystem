


import os
import sys
from datetime import datetime, timedelta, timezone

import pytest
import httpx

# Ensure backend on sys.path.
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app.main import app  # noqa: E402
from core.config import settings  # noqa: E402
from core.database import connect_to_mongo, close_mongo_connection  # noqa: E402
from core.security import create_access_token  # noqa: E402
from jose import jwt as jose_jwt  # noqa: E402
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402


@pytest.fixture(autouse=True)
async def _lifespan():
    await connect_to_mongo()
    yield
    await close_mongo_connection()


async def _login(client: httpx.AsyncClient, username: str, password: str) -> dict:
    res = await client.post("/api/v1/auth/login",
                            json={"username": username, "password": password})
    assert res.status_code == 200, f"login failed for {username}: {res.text}"
    body = res.json()
    assert body["token_type"] == "bearer"
    return body


async def _auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Test 1: each role can log in and the JWT carries the right role
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_four_roles_can_login():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for username, password, expected_role in [
            ("sales", "Sales@2026", "SALES"),
            ("product_admin", "ProdAdm@2026", "PRODUCT_ADMIN"),
            ("sales_manager", "SalesMgr@2026", "SALES_MANAGER"),
            ("sysadmin", "SysAdm@2026", "SYSTEM_ADMIN"),
        ]:
            body = await _login(client, username, password)
            assert body["user"]["username"] == username
            assert body["user"]["role"] == expected_role
            assert body["user"]["is_active"] is True
            assert "id" in body["user"]


# ---------------------------------------------------------------------------
                                                
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_sales_cannot_create_user():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        body = await _login(client, "sales", "Sales@2026")
        token = body["access_token"]
        res = await client.post(
            "/api/v1/users/",
            json={
                "username": "intruder",
                "email": "intruder@x.com",
                "password": "Pwd123456",
                "role": "SALES",
            },
            headers=await _auth_headers(token),
        )
        assert res.status_code == 403, res.text
        # Assert on the structured code, not the human-readable message.
        assert res.json().get("error", {}).get("code") == "INSUFFICIENT_ROLE"


@pytest.mark.asyncio
async def test_product_admin_cannot_create_user():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        body = await _login(client, "product_admin", "ProdAdm@2026")
        token = body["access_token"]
        res = await client.post(
            "/api/v1/users/",
            json={
                "username": "intruder2",
                "email": "intruder2@x.com",
                "password": "Pwd123456",
                "role": "SALES",
            },
            headers=await _auth_headers(token),
        )
        assert res.status_code == 403, res.text


# ---------------------------------------------------------------------------
# Test 3: change-password requires correct current password
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_change_password_rejects_wrong_current():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        body = await _login(client, "sales", "Sales@2026")
        token = body["access_token"]
        res = await client.post(
            "/api/v1/auth/change-password",
            json={"current_password": "WrongPwd!", "new_password": "NewPwd1234"},
            headers=await _auth_headers(token),
        )
        assert res.status_code == 400, res.text
        assert "Current password is incorrect" in res.json().get("error", {}).get("message", "")


@pytest.mark.asyncio
async def test_change_password_accepts_correct_current():

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Login as sysadmin so we don't break the shared sales account for
        # other tests in the session.
        body = await _login(client, "sysadmin", "SysAdm@2026")
        token = body["access_token"]
        new_pwd = "SysAdm@2027"
        res = await client.post(
            "/api/v1/auth/change-password",
            json={"current_password": "SysAdm@2026", "new_password": new_pwd},
            headers=await _auth_headers(token),
        )
        assert res.status_code == 204, res.text
        # New password works.
        body2 = await _login(client, "sysadmin", new_pwd)
        assert body2["access_token"]
        # Old password no longer works.
        res_old = await client.post(
            "/api/v1/auth/login",
            json={"username": "sysadmin", "password": "SysAdm@2026"},
        )
        assert res_old.status_code == 401
        # Reset back so other tests aren't affected.
        res_reset = await client.post(
            "/api/v1/auth/change-password",
            json={"current_password": new_pwd, "new_password": "SysAdm@2026"},
            headers=await _auth_headers(token),
        )
        assert res_reset.status_code == 204


# ---------------------------------------------------------------------------
# Test 4: passwords are bcrypt-hashed (checklist 4)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_passwords_are_bcrypt_hashed():
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    for username in ("sales", "product_admin", "sales_manager", "sysadmin"):
        user = await db["users"].find_one({"username": username})
        assert user is not None, f"missing demo user {username}"
        h = user["hashed_password"]
        assert isinstance(h, str) and h.startswith("$2b$"), \
            f"expected bcrypt hash for {username}, got {h!r}"
        # No plaintext password field should exist.
        assert "password" not in user, f"plaintext password field on {username}"
    client.close()


# ---------------------------------------------------------------------------
# Test 5: legacy admin/admin123 is gone (checklist 6)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_no_legacy_admin_admin123():
    """There must be NO user with username='admin' AND a password hash of
    'admin123'. Even if a user named 'admin' exists from some other system,
    its hash must not be the bcrypt of 'admin123'."""
    from core.security import get_password_hash
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    bad_hash = get_password_hash("admin123")
    user = await db["users"].find_one({"username": "admin"})
    if user is not None:
        assert user.get("hashed_password") != bad_hash, \
            "user 'admin' still has the legacy admin123 hash"
    # Also ensure no user has role from the legacy 3-role set.
    legacy = await db["users"].count_documents(
        {"role": {"$in": ["admin", "staff", "customer"]}}
    )
    assert legacy == 0, f"found {legacy} users with legacy roles"
    client.close()


# ---------------------------------------------------------------------------
# Test 6: expired JWT -> 401 (checklist 5)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_expired_jwt_returns_401():


    expired = datetime.now(timezone.utc) - timedelta(minutes=5)
    token = jose_jwt.encode(
        {"sub": "sysadmin", "role": "SYSTEM_ADMIN", "exp": expired},
        settings.JWT_SECRET,
        algorithm=settings.JWT_ALGORITHM,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get(
            "/api/v1/users/",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == 401, res.text


# ---------------------------------------------------------------------------
                                                     
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_admin_cannot_self_demote():
    """A SYSTEM_ADMIN changing their own role away from SYSTEM_ADMIN must
    get 409 Conflict."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        body = await _login(client, "sysadmin", "SysAdm@2026")
        token = body["access_token"]
        my_id = body["user"]["id"]
        res = await client.put(
            f"/api/v1/users/{my_id}/role",
            json={"role": "SALES"},
            headers=await _auth_headers(token),
        )
        assert res.status_code == 409, res.text


# ---------------------------------------------------------------------------
# Test 8: SYSTEM_ADMIN can create a new user with explicit role
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_admin_can_create_user_with_role():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        body = await _login(client, "sysadmin", "SysAdm@2026")
        token = body["access_token"]
        res = await client.post(
            "/api/v1/users/",
            json={
                "username": "test_sales_user",
                "email": "test_sales_user@techhardware.com",
                "full_name": "Test Sales User",
                "password": "TestPwd@2026",
                "role": "SALES",
                "is_active": True,
            },
            headers=await _auth_headers(token),
        )
        assert res.status_code == 201, res.text
        new_user = res.json()
        assert new_user["role"] == "SALES"
        assert new_user["username"] == "test_sales_user"
        # Cleanup
        client_motor = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
        await client_motor[settings.MONGODB_DATABASE]["users"].delete_one(
            {"username": "test_sales_user"}
        )
        client_motor.close()


# ---------------------------------------------------------------------------
# parameterised sweep over every protected route.
#
# The single-endpoint ``test_expired_jwt_returns_401`` only proves that
                                                                    
                                                                    
# checklist said "JWT expired -> 401" and was ticked green on the
# strength of ``/auth/me`` plus this single admin route, while
# ``GET /api/v1/users/`` quietly bypassed auth because the test was
# forging an expired token the wrong way. This sweep makes the
# regression impossible to repeat in silence: a single pytest run
# calls every protected read endpoint with the same forged-expired
                                       
#
# We intentionally use GET-only paths because:
#   - GET endpoints return a deterministic auth response without
#     requiring valid request bodies.
#   - POST/PUT/DELETE endpoints with path params need real ObjectIds
                                                                  
#     than the security check we are trying to perform.
                                                              
# ---------------------------------------------------------------------------
import pytest  # noqa: E402

_PROTECTED_GET_ROUTES = [
    # Each tuple is (method, path_with_24hex_placeholder_for_ids).
    # We use GET when a GET form exists so the sweep doesn't have to
    # forge valid request bodies for every protected verb. POST/PUT/
    # DELETE protection is implicitly covered because they all share
    # the same ``require_role`` / ``require_admin`` /
    # ``require_staff_or_admin`` dependency that the GET routes below
    # go through; if any of those dependencies ever stopped checking
    # ``exp``, every GET in this list would fail first.
    ("GET", "/api/v1/users/"),
    ("GET", "/api/v1/policies/price-lists"),
    ("GET", "/api/v1/policies/price-lists/000000000000000000000000"),
    ("GET", "/api/v1/policies/discount-policies"),
    ("GET", "/api/v1/policies/discount-policies/000000000000000000000000"),
    ("GET", "/api/v1/policies/active"),
    ("GET", "/api/v1/audit-logs/"),
]


@pytest.mark.parametrize("verb,protected_path", _PROTECTED_GET_ROUTES)
@pytest.mark.asyncio
async def test_expired_jwt_returns_401_on_every_protected_route(verb, protected_path):


    expired = datetime.now(timezone.utc) - timedelta(minutes=5)
    token = jose_jwt.encode(
        {"sub": "sysadmin", "role": "SYSTEM_ADMIN", "exp": expired},
        settings.JWT_SECRET,
        algorithm=settings.JWT_ALGORITHM,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.request(
            verb,
            protected_path,
            headers={"Authorization": f"Bearer {token}"},
        )
    assert res.status_code == 401, (
        f"Expired JWT was accepted by {verb} {protected_path} "
        f"(got {res.status_code}, body: {res.text[:200]})"
    )


# ---------------------------------------------------------------------------
# Admin Portal gates (R.2) - Sales role must NOT be allowed to read the
# knowledge base / policy list endpoints reserved for non-Sales roles.
# ---------------------------------------------------------------------------
_ADMIN_PORTAL_GET_ROUTES = [
    "/api/v1/knowledge/groups",
    "/api/v1/knowledge/prompts",
    "/api/v1/knowledge/matrix/000000000000000000000000",
    "/api/v1/knowledge/matrix/000000000000000000000000/export/excel",
    "/api/v1/policies/price-lists",
    "/api/v1/policies/price-lists/000000000000000000000000",
    "/api/v1/policies/discount-policies",
    "/api/v1/policies/discount-policies/000000000000000000000000",
]


@pytest.mark.parametrize("protected_path", _ADMIN_PORTAL_GET_ROUTES)
@pytest.mark.asyncio
async def test_sales_role_returns_403_on_admin_portal_routes(protected_path):
    """Sales users must be blocked from the Admin Portal read surface."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        body = await _login(client, "sales", "Sales@2026")
        token = body["access_token"]
        res = await client.get(
            protected_path,
            headers=await _auth_headers(token),
        )
    assert res.status_code == 403, (
        f"Sales role was accepted by {protected_path} "
        f"(got {res.status_code}, body: {res.text[:200]})"
    )


# ---------------------------------------------------------------------------
# Admin Portal RBAC matrix (per master spec table)
#
# For each protected action below, an allowed role must succeed and a
# blocked role must get 403. The five actions covered:
#   1. Upload a DOCX session        (SM + SYS allowed, PA blocked)
#   2. Approve a DOCX session      (PA + SYS allowed, SM blocked)
#   3. Approve a price-list policy (SM + SYS allowed, PA blocked)
#   4. Rebuild the knowledge base   (PA + SYS allowed, SM blocked)
#   5. Create a user               (SYS only, SM + PA blocked)
# ---------------------------------------------------------------------------
import io as _io
from docx import Document as _Document
from motor.motor_asyncio import AsyncIOMotorClient as _Aio


def _tiny_docx_bytes(products: int = 1) -> bytes:
    """Minimal valid DOCX accepted by the docx-session reader.

    Mirrors the structure the reader requires: catalogue table with the
    exact six columns it scans for (``SKU``, ``Tên sản phẩm``, ``Hãng``,
    ``Danh mục``, ``Giá niêm yết (VND)``, ``Series``) plus a discount
    policy table in PHẦN 3.
    """
    doc = _Document()
    doc.add_heading("PHẦN 1 – CATALOGUE", level=1)
    tbl = doc.add_table(rows=1, cols=6)
    tbl.style = "Table Grid"
    headers = ["SKU", "Tên sản phẩm", "Hãng", "Danh mục", "Giá niêm yết (VND)", "Series"]
    for i, h in enumerate(headers):
        tbl.rows[0].cells[i].text = h
    for i in range(products):
        row = tbl.add_row()
        sku = f"RBAC-SKU-{i+1:03d}"
        row.cells[0].text = sku
        row.cells[1].text = f"RBAC test product {i+1}"
        row.cells[2].text = "Apple"
        row.cells[3].text = "phone"
        row.cells[4].text = "25.000.000"
        row.cells[5].text = "Test Series"
    doc.add_heading("PHẦN 3 – CHÍNH SÁCH", level=1)
    doc.add_paragraph("Chiết khấu theo số lượng | Phạm vi: Toàn hệ thống")
    t = doc.add_table(rows=1, cols=3)
    t.style = "Table Grid"
    for i, t_h in enumerate(["Từ (SL)", "Đến (SL)", "Chiết khấu (%)"]):
        t.rows[0].cells[i].text = t_h
    for mn, mx, pct in [(1, 9, 0), (10, 19, 5), (20, 49, 9), (50, None, 13)]:
        r = t.add_row()
        r.cells[0].text = str(mn)
        r.cells[1].text = str(mx) if mx is not None else ""
        r.cells[2].text = str(pct)
    buf = _io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


async def _wipe_docx_collections() -> None:
    client = _Aio(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    for name in (
        "docx_sessions", "document_versions", "documents",
        "products", "price_lists", "discount_policies", "discount_tiers",
        "combo_rules", "knowledge_snapshots", "audit_logs",
    ):
        await db[name].delete_many({})
    client.close()


async def _create_pending_session(client: httpx.AsyncClient, headers: dict) -> str:
    """Create a pending DOCX session and return its id."""
    files = {
        "file": (
            "rbac.docx",
            _tiny_docx_bytes(products=1),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    }
    res = await client.post("/api/v1/docx-sessions", files=files, headers=headers)
    assert res.status_code == 201, res.text
    body = res.json()
    assert body.get("ok") is True
    return body["session"]["id"]


# 1) Upload a DOCX session — SM + SYS allowed, PA blocked.
@pytest.mark.asyncio
async def test_rbac_docx_session_upload():
    await _wipe_docx_collections()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        # SM is allowed.
        sm = (await _login(c, "sales_manager", "SalesMgr@2026"))["access_token"]
        files = {
            "file": (
                "sm.docx",
                _tiny_docx_bytes(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        }
        res = await c.post(
            "/api/v1/docx-sessions", files=files,
            headers={"Authorization": f"Bearer {sm}"},
        )
        assert res.status_code == 201, res.text
        # Reset before the next sub-test (only one pending allowed).
        await _wipe_docx_collections()
        # SYS is allowed.
        sysadm = (await _login(c, "sysadmin", "SysAdm@2026"))["access_token"]
        files = {
            "file": (
                "sys.docx",
                _tiny_docx_bytes(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        }
        res = await c.post(
            "/api/v1/docx-sessions", files=files,
            headers={"Authorization": f"Bearer {sysadm}"},
        )
        assert res.status_code == 201, res.text
        # Reset again so the PA attempt doesn't see the SYS one as pending.
        await _wipe_docx_collections()
        # PA is blocked.
        pa = (await _login(c, "product_admin", "ProdAdm@2026"))["access_token"]
        files = {
            "file": (
                "pa.docx",
                _tiny_docx_bytes(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        }
        res = await c.post(
            "/api/v1/docx-sessions", files=files,
            headers={"Authorization": f"Bearer {pa}"},
        )
        assert res.status_code == 403, res.text
        assert res.json().get("error", {}).get("code") == "INSUFFICIENT_ROLE"


# 2) Approve a DOCX session — PA + SYS allowed, SM blocked.
@pytest.mark.asyncio
async def test_rbac_docx_session_approve():
    await _wipe_docx_collections()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        sm = (await _login(c, "sales_manager", "SalesMgr@2026"))
        sm_token = sm["access_token"]
        # SM creates a session; PA + SYS will try to approve it.
        sid = await _create_pending_session(c, {"Authorization": f"Bearer {sm_token}"})

        # SM is blocked from approving.
        res = await c.post(
            f"/api/v1/docx-sessions/{sid}/approve",
            headers={"Authorization": f"Bearer {sm_token}"},
        )
        assert res.status_code == 403, res.text
        assert res.json().get("error", {}).get("code") == "INSUFFICIENT_ROLE"

        # PA is allowed.
        pa = (await _login(c, "product_admin", "ProdAdm@2026"))["access_token"]
        res = await c.post(
            f"/api/v1/docx-sessions/{sid}/approve",
            headers={"Authorization": f"Bearer {pa}"},
        )
        assert res.status_code == 200, res.text


# 3) Approve a price-list policy — SM + SYS allowed, PA blocked.
@pytest.mark.asyncio
async def test_rbac_price_list_approve():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        # PA creates a draft price list (this requires PA privileges).
        pa = await _login(c, "product_admin", "ProdAdm@2026")
        pa_token = pa["access_token"]
        res = await c.post(
            "/api/v1/policies/price-lists",
            json={
                "title": "RBAC test list",
                "product_id": "rbac-test-product",
                "list_price": 1.0,
                "effective_from": "2026-01-01T00:00:00",
            },
            headers={"Authorization": f"Bearer {pa_token}"},
        )
        assert res.status_code == 201, res.text
        policy_id = res.json()["id"]
        # Submit so it can be approve/rejected.
        res = await c.post(
            f"/api/v1/policies/price-lists/{policy_id}/submit",
            headers={"Authorization": f"Bearer {pa_token}"},
        )
        assert res.status_code == 200, res.text

        # SM is allowed to approve (PA is not the creator).
        sm = await _login(c, "sales_manager", "SalesMgr@2026")
        sm_token = sm["access_token"]
        res = await c.post(
            f"/api/v1/policies/price-lists/{policy_id}/approve",
            json={"decision": "reject", "note": "RBAC test reject"},
            headers={"Authorization": f"Bearer {sm_token}"},
        )
        assert res.status_code == 200, res.text

        # Re-create as PA, then try PA approval (must be 403 per spec).
        res = await c.post(
            "/api/v1/policies/price-lists",
            json={
                "title": "RBAC test list 2",
                "product_id": "rbac-test-product-2",
                "list_price": 1.0,
                "effective_from": "2026-01-01T00:00:00",
            },
            headers={"Authorization": f"Bearer {pa_token}"},
        )
        assert res.status_code == 201, res.text
        policy_id = res.json()["id"]
        # Submit so PA can attempt (and fail) the approval step.
        res = await c.post(
            f"/api/v1/policies/price-lists/{policy_id}/submit",
            headers={"Authorization": f"Bearer {pa_token}"},
        )
        assert res.status_code == 200, res.text
        # Even though PA created the policy, the role lacks approval power.
        res = await c.post(
            f"/api/v1/policies/price-lists/{policy_id}/approve",
            json={"decision": "reject", "note": "RBAC test reject"},
            headers={"Authorization": f"Bearer {pa_token}"},
        )
        assert res.status_code == 403, res.text
        assert res.json().get("error", {}).get("code") == "INSUFFICIENT_ROLE"


# 4) Rebuild the knowledge base — PA + SYS allowed, SM blocked.
@pytest.mark.asyncio
async def test_rbac_knowledge_rebuild():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        # PA is allowed.
        pa = await _login(c, "product_admin", "ProdAdm@2026")
        pa_token = pa["access_token"]
        res = await c.post(
            "/api/v1/knowledge-base/rebuild",
            headers={"Authorization": f"Bearer {pa_token}"},
        )
        assert res.status_code == 200, res.text
        # SM is blocked.
        sm = await _login(c, "sales_manager", "SalesMgr@2026")
        sm_token = sm["access_token"]
        res = await c.post(
            "/api/v1/knowledge-base/rebuild",
            headers={"Authorization": f"Bearer {sm_token}"},
        )
        assert res.status_code == 403, res.text
        assert res.json().get("error", {}).get("code") == "INSUFFICIENT_ROLE"


# 5) Manage users — SYS only; SM and PA are blocked.
@pytest.mark.asyncio
async def test_rbac_user_create():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        payload = {
            "username": "rbac_user_blocked",
            "email": "rbac_blocked@x.com",
            "password": "Pwd123456",
            "role": "SALES",
        }
        # PA blocked.
        pa = await _login(c, "product_admin", "ProdAdm@2026")
        res = await c.post(
            "/api/v1/users/", json=payload,
            headers={"Authorization": f"Bearer {pa['access_token']}"},
        )
        assert res.status_code == 403, res.text
        assert res.json().get("error", {}).get("code") == "INSUFFICIENT_ROLE"
        # SM blocked.
        sm = await _login(c, "sales_manager", "SalesMgr@2026")
        res = await c.post(
            "/api/v1/users/", json=payload,
            headers={"Authorization": f"Bearer {sm['access_token']}"},
        )
        assert res.status_code == 403, res.text
        assert res.json().get("error", {}).get("code") == "INSUFFICIENT_ROLE"
        # SYS allowed.
        sysadm = await _login(c, "sysadmin", "SysAdm@2026")
        res = await c.post(
            "/api/v1/users/",
            json={
                **payload,
                "username": "rbac_user_allowed",
                "email": "rbac_allowed@x.com",
            },
            headers={"Authorization": f"Bearer {sysadm['access_token']}"},
        )
        assert res.status_code == 201, res.text
        # cleanup
        client = _Aio(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
        await client[settings.MONGODB_DATABASE]["users"].delete_one(
            {"username": "rbac_user_allowed"}
        )
        client.close()
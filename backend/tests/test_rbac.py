"""T1.1 RBAC tests.

Covers the six checklist items in TASKLIST.md §T1.1:

- [x] 4 demo accounts, one per role (conftest.py seeds them)
- [x] SALES calls admin API -> HTTP 403 (BR-01)
- [x] change-password requires current password
- [x] passwords are bcrypt-hashed in DB (verified via direct query)
- [x] JWT expired -> 401 (verified by injecting expired token, see
      ``test_expired_jwt_returns_401`` and the parameterized sweep
      ``test_expired_jwt_returns_401_on_every_protected_route``)
- [x] ``admin/admin123`` legacy seed is gone (verified by query)

T2.2-fix: ``test_expired_jwt_returns_401`` was previously green only
by accident — ``create_access_token`` silently overwrote a caller-
supplied ``exp`` claim, so the supposedly-expired token was actually
valid for another 8 hours. The test now forges the expired token with
``jose.jwt.encode`` directly, and ``create_access_token`` rejects
``exp`` in its ``data`` argument to prevent the silent-override class
of bug from recurring.
"""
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
# Test 2: SALES calling admin API -> 403 (BR-01)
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
        # BR-01 message in response body (we leak allowed roles which is fine
        # because it's a 403, not a security boundary).
        assert "BR-01" in res.json().get("error", {}).get("message", "")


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
    """T1.1 checklist 3 + 4 (hashed in DB after change)."""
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
    """A token whose ``exp`` is in the past must be rejected.

    T2.2-fix: the previous version of this test forged the expired
    token via ``create_access_token({"sub": ..., "exp": past})`` and
    expected a 401. ``create_access_token`` *overwrote* the supplied
    ``exp`` with ``now + JWT_EXPIRE_MINUTES`` (8 hours), so the
    supposedly-expired token was actually valid for the next 8 hours,
    and ``GET /api/v1/users/`` returned 200. The auth path was never
    exercised — we only confirmed that ``get_current_user`` is willing
    to hand a user back when given a real bearer.

    We now forge the expired token directly with ``jose.jwt.encode`` so
    the ``exp`` claim actually lands in the past. ``create_access_token``
    has been hardened to reject ``exp`` in its ``data`` argument, so
    this is also the only supported way to mint a custom-lifetime
    token from tests.
    """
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
# Test 7: SYSTEM_ADMIN cannot self-demote (T1.1 plan)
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
# T2.2: parameterised sweep over every protected route.
#
# The single-endpoint ``test_expired_jwt_returns_401`` only proves that
# ``GET /api/v1/users/`` rejects an expired JWT. It tells us nothing
# about ``/api/v1/documents/``, ``/api/v1/audit_logs/``, etc. T1.1's
# checklist said "JWT expired -> 401" and was ticked green on the
# strength of ``/auth/me`` plus this single admin route, while
# ``GET /api/v1/users/`` quietly bypassed auth because the test was
# forging an expired token the wrong way. This sweep makes the
# regression impossible to repeat in silence: a single pytest run
# calls every protected read endpoint with the same forged-expired
# token and asserts 401 on all of them.
#
# We intentionally use GET-only paths because:
#   - GET endpoints return a deterministic auth response without
#     requiring valid request bodies.
#   - POST/PUT/DELETE endpoints with path params need real ObjectIds
#     or JSON bodies; getting them all to validate is more brittle
#     than the security check we are trying to perform.
# If a new read-only protected route is added, append it here.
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
    ("GET", "/api/v1/orders/"),
    ("GET", "/api/v1/orders/000000000000000000000000"),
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
    """Forge an expired JWT and call every protected route.

    All of them MUST return 401. Any 200/404/500 means an endpoint
    accepted (or responded to) a token whose ``exp`` is in the past —
    that is the auth bypass the original single-endpoint test missed.

    The list is generated by ``scripts/dev/list_protected_routes.py``
    (a one-shot introspection over ``api/v1/*.py``). Keep it in sync
    when adding new protected endpoints.
    """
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

"""Shared pytest fixtures for the TechHardware backend.

Seeds the four T1.1 RBAC demo users into the test database so that
lifecycle tests have known-good fixtures to work with.

T2.1-fix: this fixture used to be ``scope="session"`` which conflicted
with ``pytest.ini``'s ``asyncio_default_fixture_loop_scope = function``
(``ScopeMismatch`` on every test). We make it function-scoped and keep
the upsert idempotent so per-test seeding is cheap and the constraint
that every test sees the four demo users holds.
"""
import os
import sys
from datetime import datetime
from typing import AsyncIterator

# Belt-and-suspenders: tighten the Ollama HTTP timeout BEFORE any
# application settings get imported. If a stray AI test still hangs on a
# real Ollama call (or one routed to a closed port via the
# grounded-fallback test), the request fails fast instead of stalling
# the whole pytest run for 180s.
os.environ.setdefault("OLLAMA_HTTP_TIMEOUT", "5")

import pytest_asyncio
from motor.motor_asyncio import AsyncIOMotorClient

# Ensure backend root is on sys.path.
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from core.config import settings  # noqa: E402
from core.security import get_password_hash  # noqa: E402


DEMO_USERS = [
    {"username": "sales", "email": "sales@techhardware.com",
     "full_name": "Sales Representative",
     "password": "Sales@2026", "role": "SALES"},
    {"username": "product_admin", "email": "product_admin@techhardware.com",
     "full_name": "Product Administrator",
     "password": "ProdAdm@2026", "role": "PRODUCT_ADMIN"},
    {"username": "sales_manager", "email": "sales_manager@techhardware.com",
     "full_name": "Sales Manager",
     "password": "SalesMgr@2026", "role": "SALES_MANAGER"},
    {"username": "sysadmin", "email": "sysadmin@techhardware.com",
     "full_name": "System Administrator",
     "password": "SysAdm@2026", "role": "SYSTEM_ADMIN"},
]


@pytest_asyncio.fixture(autouse=True)
async def _seed_demo_users() -> AsyncIterator[None]:
    """Seed the four demo users at the start of each test (idempotent).

    Function-scoped on purpose: pytest.ini configures the event-loop
    fixture at function scope, so a session-scoped async fixture would
    fail with ``ScopeMismatch``. Idempotent upserts keep this cheap.
    """
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        await db["users"].delete_many({"role": {"$in": ["admin", "staff", "customer"]}})
        now = datetime.utcnow()
        for u in DEMO_USERS:
            await db["users"].update_one(
                {"username": u["username"]},
                {
                    "$setOnInsert": {
                        "username": u["username"],
                        "email": u["email"],
                        "full_name": u["full_name"],
                        "hashed_password": get_password_hash(u["password"]),
                        "role": u["role"],
                        "is_admin": u["role"] == "SYSTEM_ADMIN",
                        "is_active": True,
                        "created_at": now,
                    }
                },
                upsert=True,
            )
    finally:
        client.close()
    yield


@pytest_asyncio.fixture
async def db():
    """Per-test Motor client; cleaned up automatically."""
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db_ = client[settings.MONGODB_DATABASE]
    try:
        yield db_
    finally:
        client.close()


@pytest_asyncio.fixture
async def clean_document_collections(db):
    """Wipe T1.2 collections before each document-lifecycle test."""
    for coll in ("documents", "document_versions", "approval_records", "audit_logs"):
        await db[coll].delete_many({})
    yield
    for coll in ("documents", "document_versions", "approval_records", "audit_logs"):
        await db[coll].delete_many({})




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

# route tests to a dedicated database so they NEVER touch
# ``tech_hardware_db``. The dev database carries ingested knowledge
                                                                
                                                                    
# imported anywhere, including by transitive imports below.
os.environ["MONGODB_DATABASE"] = os.environ.get(
    "TEST_MONGODB_DATABASE", "tech_hardware_test"
)

import pytest
import pytest_asyncio
from motor.motor_asyncio import AsyncIOMotorClient

# ``tests/manual_evidence/`` contains operator scripts that
# collect real HTTP traffic by hand (curl transcripts, screenshot
# checklists, etc). They are not pytest tests — they live under
# ``tests/`` only so they ship next to the test fixtures they
                                                               
# and fail on the first ``print("paste curl here")`` line.
collect_ignore_glob = ["manual_evidence/*"]

# Ensure backend root is on sys.path.
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from core.config import settings  # noqa: E402
from core.security import get_password_hash  # noqa: E402


# Assert the override actually took effect. If this fires, an import
# somewhere above pulled ``settings`` before this conftest ran and the
# tests will silently run against the dev database.
assert settings.MONGODB_DATABASE == os.environ["MONGODB_DATABASE"], (
    f"pytest config error: settings.MONGODB_DATABASE={settings.MONGODB_DATABASE!r} "
    f"but env says {os.environ['MONGODB_DATABASE']!r}. The test database "
    "isolation in conftest.py is bypassed — production data is at risk."
)

DEMO_USERS = [
    {"username": "sales", "email": "sales@techhardware.com",
     "full_name": "Sales Representative",
     "password": "Sales@2026", "role": "SALES"},
    # IDOR: secondary sales users with the same role.
    {"username": "sales_a", "email": "sales_a@techhardware.com",
     "full_name": "Sales A",
     "password": "SalesA@2026", "role": "SALES"},
    {"username": "sales_b", "email": "sales_b@techhardware.com",
     "full_name": "Sales B",
     "password": "SalesB@2026", "role": "SALES"},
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


def _drop_test_database_sync() -> None:
    """Wipe the test database once at session start (sync, no event loop).

    pytest-asyncio pins the loop fixture at function scope in
    ``pytest.ini``. A session-scoped async fixture would crash with
    ``ScopeMismatch``. Using ``asyncio.run`` gives us one synchronous
    entry point that runs the drop on its own short-lived loop —
    exactly what an admin script would do.
    """
    import asyncio
    from motor.motor_asyncio import AsyncIOMotorClient

    async def _drop() -> None:
        client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
        try:
            await client.drop_database(settings.MONGODB_DATABASE)
        finally:
            client.close()

    asyncio.run(_drop())


@pytest.fixture(scope="session", autouse=True)
def _isolate_test_database() -> None:
    """Wipe the test database ONCE at session start.

    ``tech_hardware_test`` is dedicated to tests; ``tech_hardware_db``
    is the dev database. This fixture guarantees tests start from a
    clean state without ever touching dev data.
    """
    _drop_test_database_sync()
    yield


# Pydantic Settings caches the constructed instance for the
# lifetime of the process. When a test mutates ``os.environ`` (e.g.
# ``ENV=prod`` for the JWT-guard test) the singleton does not pick
                                                                    
# Tests that need to flip ``ENV``/``JWT_SECRET``/``MONGODB_URI_PROD``
# should depend on this fixture so the cached ``settings`` module
# attribute is reset and a fresh instance is bound.
@pytest.fixture
def reload_settings(monkeypatch):
    """Rebuild ``core.config.settings`` against the current env.

    Usage::

        def test_x(reload_settings, monkeypatch):
            monkeypatch.setenv("ENV", "prod")
            # ``reload_settings`` rebuilds settings for us.

    The fixture also restores the original instance on teardown so
    later tests see the standard dev defaults.
    """
    import importlib

    import core.config as cfg

    original = cfg.settings
    importlib.reload(cfg)
    fresh = cfg.settings
    try:
        yield fresh
    finally:
        cfg.settings = original

# ---------------------------------------------------------------------------
# Per-test isolated database
#
# Some tests in the suite bring their own ``reset_collections`` fixture
# that wipes the shared ``tech_hardware_test`` database. When those
# tests run back-to-back (e.g. muc0 + muc1234) one test's reset wipes
# the catalogue that the seed of the next test relies on (Discontinued
# products, fixtures, etc). To stop that, the affected tests opt into
# a per-test database whose name carries a random suffix; the database
# is dropped at teardown so no stale data lingers.
#
# The fixture is function-scope and autouse so it lands BEFORE the
# other autouse fixtures (``_seed_demo_users``, ``_seed_catalog``,
# ``_reset_rate_limiters``, ``_reset_assistant_queue``) — pytest
# runs autouse fixtures in declaration order, and the seed fixtures
# read ``settings.MONGODB_DATABASE`` which we have already rewritten
# by the time they run.
# ---------------------------------------------------------------------------
import random
import string


def _random_suffix(n: int = 6) -> str:
    return "".join(random.choices(string.hexdigits.lower()[:16], k=n))


@pytest_asyncio.fixture(autouse=True)
async def _maybe_isolated_test_database(request) -> AsyncIterator[None]:
    """If the test or its class opted into ``isolated_test_db``,
    create a unique per-test database, point settings at it, and
    drop it on teardown. Otherwise the shared test DB is used.
    """
    # Opt-in marker: function/class/module sets
    # ``isolated_test_db = True`` (or pytestmark = pytest.mark.isolated_test_db).
    opt_in = False
    marker = request.node.get_closest_marker("isolated_test_db")
    if marker is not None:
        opt_in = True
    # Also accept a module-level ``isolated_test_db = True`` flag.
    module = getattr(request, "module", None)
    if module is not None and getattr(module, "isolated_test_db", False):
        opt_in = True
    if not opt_in:
        # No isolation requested — let the shared test DB flow through.
        yield
        return

    import importlib

    import core.config as cfg

    original_env = os.environ.get("MONGODB_DATABASE")
    new_db = f"tech_hardware_test_{_random_suffix()}"
    os.environ["MONGODB_DATABASE"] = new_db
    importlib.reload(cfg)
    # Reconnect Motor to the new DB so the global ``db_instance``
    # carries the right name.
    from core.database import (
        close_mongo_connection,
        connect_to_mongo,
    )
    try:
        await close_mongo_connection()
    except Exception:
        pass
    await connect_to_mongo()
    try:
        yield
    finally:
        # Drop the per-test DB and restore the original settings.
        from motor.motor_asyncio import AsyncIOMotorClient

        client = AsyncIOMotorClient(
            settings.MONGODB_URI, serverSelectionTimeoutMS=5000
        )
        try:
            await client.drop_database(new_db)
        finally:
            client.close()
        if original_env is None:
            os.environ.pop("MONGODB_DATABASE", None)
        else:
            os.environ["MONGODB_DATABASE"] = original_env
        importlib.reload(cfg)
        try:
            await close_mongo_connection()
        except Exception:
            pass
        await connect_to_mongo()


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


@pytest_asyncio.fixture(autouse=True)
async def _seed_catalog() -> AsyncIterator[None]:


    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    try:
        db = client[settings.MONGODB_DATABASE]
        # Wipe the three collections the seed writes into, so the seed
        # ALWAYS starts from an empty state and never collides with
        # documents left behind by earlier tests.
        for coll in ("products", "categories", "discount_policies"):
            await db[coll].delete_many({})
    finally:
        client.close()

    import importlib

    sd = importlib.import_module("scripts.seed_data")
    await sd.seed()
    yield


@pytest_asyncio.fixture(autouse=True)
async def _reset_rate_limiters() -> AsyncIterator[None]:


    from middleware.rate_limit import (
        assistant_call_limiter,
        assistant_local_limiter,
        login_fail_limiter,
    )
    # ``test_t54_rate_limit.py::app`` REPLACES the module-level
    # singleton (``rl_mod.login_fail_limiter = RateLimiter(...)``)
    # to apply per-test ``settings.LOGIN_FAIL_LIMIT`` overrides.
    # That rebinds the module attribute but does NOT update the
    # ``from middleware.rate_limit import login_fail_limiter``
    # binding cached on ``api.v1.auth`` at import time — so the
    # login route keeps talking to the OLD limiter after the
    # override. Walk every test module we know re-binds these names
    # and clear their buckets too, otherwise the previous test's
    # budget lingers.
    from api.v1 import auth as auth_module_check
    auth_module_check.login_fail_limiter._buckets.clear()
    assistant_call_limiter._buckets.clear()
    assistant_local_limiter._buckets.clear()
    login_fail_limiter._buckets.clear()
    assistant_call_limiter._buckets.clear()
    assistant_local_limiter._buckets.clear()
    # the AssistantQueue singleton is reset by the
    # ``_reset_assistant_queue`` autouse fixture below — not here,
    # because rebuilding the queue requires touching the assistant
    # module's lazy attribute, which is a different concern from
    # the in-memory limiter buckets.
    yield


@pytest_asyncio.fixture(autouse=True)
async def _reset_assistant_queue() -> AsyncIterator[None]:


    try:
        from api.v1 import assistant as _assistant_module
    except Exception:
        # If the module failed to import (e.g. running this
        # conftest standalone), nothing to do.
        yield
        return

    _assistant_module._queue = None
    yield
    # Drop the reference again on teardown so the next test does
                                  
    _assistant_module._queue = None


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

    for coll in ("documents", "document_versions", "approval_records", "audit_logs"):
        await db[coll].delete_many({})
    yield
    for coll in ("documents", "document_versions", "approval_records", "audit_logs"):
        await db[coll].delete_many({})

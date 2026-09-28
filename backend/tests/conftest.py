"""Shared pytest fixtures for the TechHardware backend.

Seeds the four T1.1 RBAC demo users into the test database so that
lifecycle tests have known-good fixtures to work with.

T3.1b: tests MUST use a dedicated ``tech_hardware_test`` database
isolated from the dev database ``tech_hardware_db``. Sharing a
database meant a passing test could destroy real ingested
knowledge documents (T1.2 lifecycle collections are wiped by some
fixtures, ``knowledge_snapshots`` is wiped by
:func:`tests.test_knowledge_snapshot._clean_test_collections`, etc).
That is the same failure mode as T1.1/T1.2 where green tests masked
broken HTTP behaviour.

The override happens BEFORE ``core.config`` is imported because
``pydantic_settings.BaseSettings`` reads environment variables at
import time. Anything imported above this block that calls into
``settings`` will see the production database; nothing in this
project does.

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

# T3.1b: route tests to a dedicated database so they NEVER touch
# ``tech_hardware_db``. The dev database carries ingested knowledge
# documents from manual demos and the ingest scripts — wiping it
# would lose real T2.1b data. Setter must run before ``settings`` is
# imported anywhere, including by transitive imports below.
os.environ["MONGODB_DATABASE"] = os.environ.get(
    "TEST_MONGODB_DATABASE", "tech_hardware_test"
)

import pytest
import pytest_asyncio
from motor.motor_asyncio import AsyncIOMotorClient

# T5.4 — ``tests/manual_evidence/`` contains operator scripts that
# collect real HTTP traffic by hand (curl transcripts, screenshot
# checklists, etc). They are not pytest tests — they live under
# ``tests/`` only so they ship next to the test fixtures they
# reproduce. Without this guard pytest would try to import them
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
    # T5.1 IDOR: secondary sales users with the same role.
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


# T5.4 — Pydantic Settings caches the constructed instance for the
# lifetime of the process. When a test mutates ``os.environ`` (e.g.
# ``ENV=prod`` for the JWT-guard test) the singleton does not pick
# it up, which makes the runtime guard see a stale ``settings.ENV``.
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
    """Seed the product/category catalog at the start of each test.

    Runs AFTER ``_seed_demo_users`` so demo users are already in place,
    and BEFORE any test that depends on a populated catalog (rule
    engine tests, ``test_list_products_and_categories``, etc).

    Uses the same :func:`scripts.seed_data.seed` coroutine the CLI
    invocation runs, so the test catalog always matches what an
    operator gets after ``python scripts/seed_data.py``.

    Function-scoped (the seed is idempotent — it wipes products and
    categories then re-inserts). Per-test seeding is the only way to
    guarantee a test that mutates the catalog never sees stale data
    from the previous test.

    The :class:`MONGODB_DATABASE` env override set in conftest top
    routes this seed into ``tech_hardware_test`` — production data is
    never touched.

    T5.2 conftest-fix: wipe the THREE collections this seed touches
    (``products``, ``categories``, ``discount_policies``) BEFORE the
    seed runs, on the same fixture, so catalog state is identical
    regardless of test ordering. Previously, ``discount_policies``
    leaked between tests and ``products`` could hit ``DuplicateKeyError``
    on ``slug_1`` when a previous test had already inserted the same
    slug under a different ``_id``.
    """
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
    """Wipe in-memory rate-limiter buckets before each test.

    T5.4 ships three module-level singletons
    (``login_fail_limiter``, ``assistant_call_limiter``,
    ``assistant_local_limiter``) whose buckets live in process
    memory. Without this fixture, tests share state — e.g. the 6th
    login attempt from a test fixture IP gets a stale ``RATE_LIMITED``
    verdict because an earlier test already burned the budget for
    the same key.

    Each limiter's ``_buckets`` dict is the only state that needs
    resetting; the lock, max_calls and window are read-only config.
    Clearing the dict drops all recorded timestamps.
    """
    from middleware.rate_limit import (
        assistant_call_limiter,
        assistant_local_limiter,
        login_fail_limiter,
    )
    # T5.4 ``test_t54_rate_limit.py::app`` REPLACES the module-level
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
    # T5.4: the AssistantQueue singleton is reset by the
    # ``_reset_assistant_queue`` autouse fixture below — not here,
    # because rebuilding the queue requires touching the assistant
    # module's lazy attribute, which is a different concern from
    # the in-memory limiter buckets.
    yield


@pytest_asyncio.fixture(autouse=True)
async def _reset_assistant_queue() -> AsyncIterator[None]:
    """Rebuild the AssistantQueue before each test.

    T5.4 — the lazy module-level ``_queue`` in ``api.v1.assistant``
    creates an ``asyncio.Lock`` bound to whichever event loop
    happens to run first. With pytest-asyncio's
    ``asyncio_mode = auto`` and ``asyncio_default_fixture_loop_scope
    = function``, every test gets a fresh loop. The cached lock
    from test #1 then raises ``asyncio.Lock [locked] is bound to a
    different event loop`` on test #2 — and the previous test's
    queue (if it was cancelled mid-generation) also leaks a held
    lock, hence the ``[locked]`` modifier on top of the loop
    mismatch.

    Forcing a fresh ``AssistantQueue`` instance here means each
    test gets a lock bound to its own loop and starts with empty
    ``_waiters`` / ``_active`` state. The fixture is autouse so
    every test that touches the assistant endpoint (or imports
    ``api.v1.assistant`` which lazily calls
    ``get_assistant_queue()``) gets a clean slate without having
    to remember to opt in.
    """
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
    # not accidentally inherit it.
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
    """Wipe T1.2 collections before each document-lifecycle test."""
    for coll in ("documents", "document_versions", "approval_records", "audit_logs"):
        await db[coll].delete_many({})
    yield
    for coll in ("documents", "document_versions", "approval_records", "audit_logs"):
        await db[coll].delete_many({})

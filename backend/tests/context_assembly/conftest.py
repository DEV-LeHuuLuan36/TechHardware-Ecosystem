"""Local conftest for context_assembly tests.

Boots the MongoDB connection once per test (function-scoped to match
the asyncio loop scope) so tests that talk to ``repositories.*`` work.

Pure-unit tests that don't need MongoDB are unaffected; this conftest
just makes the connection available, it doesn't touch any data.
"""
from __future__ import annotations

import os

os.environ.setdefault("OLLAMA_HTTP_TIMEOUT", "5")

import pytest_asyncio
from motor.motor_asyncio import AsyncIOMotorClient

import os as _os
import sys as _sys

_backend_dir = _os.path.abspath(_os.path.join(_os.path.dirname(__file__), "..", ".."))
if _backend_dir not in _sys.path:
    _sys.path.insert(0, _backend_dir)

from core.config import settings  # noqa: E402
from core.database import connect_to_mongo, close_mongo_connection, get_database  # noqa: E402


@pytest_asyncio.fixture(autouse=True)
async def _mongo_connection():
    """Open the Motor connection before each test, close after."""
    await connect_to_mongo()
    try:
        yield
    finally:
        await close_mongo_connection()


@pytest_asyncio.fixture
async def clean_db():
    """Drop every collection the CAA tests touch, before & after."""
    db_ = get_database()
    touched = (
        "context_builds",
        "document_versions",
        "documents",
        "approval_records",
        "audit_logs",
    )
    try:
        for c in touched:
            await db_[c].delete_many({})
        yield db_
    finally:
        for c in touched:
            await db_[c].delete_many({})

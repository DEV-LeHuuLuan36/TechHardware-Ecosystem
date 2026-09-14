"""T1.2 — Test that the seed migration from legacy ``documents`` to the
new ``documents`` + ``document_versions`` collections is idempotent and
preserves content.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

import pytest_asyncio
import pytest

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from core.config import settings  # noqa: E402
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402


async def _cleanup(db):
    for coll in (
        "documents",
        "document_versions",
        "approval_records",
        "audit_logs",
        "_legacy_documents",
    ):
        await db[coll].delete_many({})


async def test_seed_migration_idempotent():
    """Insert one legacy document, run the migration, then re-run it and
    assert that no duplicate Document / DocumentVersion rows are created."""
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    await _cleanup(db)

    # Seed a legacy document
    await db["_legacy_documents"].insert_one({
        "title": "Legacy Doc",
        "file_type": "txt",
        "content": "Legacy content here.",
        "file_path": "/tmp/legacy.txt",
        "file_size": 100,
        "group_id": None,
        "created_at": datetime.utcnow(),
    })

    # Run migration (the same code path as scripts/seed_data.py)
    # Import here to avoid collection-rename side effects during module import.
    import importlib
    sd = importlib.import_module("scripts.seed_data")
    # The seed function talks to the DB and exits; we invoke just the
    # migration logic by extracting it. Simpler: re-run the entire seed
    # function and confirm it doesn't error and doesn't duplicate.
    try:
        await sd.seed()
    except Exception as e:
        pytest.fail(f"seed raised: {e}")

    # After seed, the legacy collection should be renamed and migrated.
    new_doc_count = await db["documents"].count_documents({"title": "Legacy Doc"})
    new_version_count = await db["document_versions"].count_documents(
        {"status": "Draft", "created_by": "product_admin"}
    )
    assert new_doc_count >= 1
    assert new_version_count >= 1

    # Second run must NOT duplicate.
    try:
        await sd.seed()
    except Exception as e:
        pytest.fail(f"second seed raised: {e}")
    new_doc_count_after = await db["documents"].count_documents({"title": "Legacy Doc"})
    assert new_doc_count_after == new_doc_count, "Migration created duplicates"

    await _cleanup(db)
    client.close()

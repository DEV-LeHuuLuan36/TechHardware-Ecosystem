"""T2.2 — KnowledgeSnapshot tests.

The hard requirements this test file proves:

- BR-03: only DocumentVersion rows with status="Approved" (and inside
  their effective window) make it into ``included_doc_versions``.
  A Draft row MUST NOT appear.
- BR-12: a rebuild that observes no change vs the previous snapshot
  does NOT bump ``snapshot_version``. After a new approval,
  the next rebuild DOES bump.
- NFR-09 / BR-11: ``total_tokens`` is the sum of token counts taken
  from the same LlamaTokenizer that the inference path uses.

Tests intentionally do NOT call Ollama. ``LlamaTokenizer.count`` is
monkeypatched in the tests that need a known token count; the
fallback path (``len(text)//4``) covers the rest.
"""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from unittest.mock import patch

import pytest
from motor.motor_asyncio import AsyncIOMotorClient

from core.config import settings
from repositories.documents import document_repo, document_version_repo
from repositories.knowledge_snapshots import knowledge_snapshot_repo
from services.knowledge_builder import (
    KnowledgeBuilder,
    knowledge_builder,
)


def _oid() -> str:
    from bson import ObjectId

    return str(ObjectId())


async def _clean_test_collections() -> None:
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        await db["documents"].delete_many({"_test_marker": True})
        await db["document_versions"].delete_many({"_test_marker": True})
        # Drop ALL knowledge snapshots between tests, not just
        # the ones this test created. Reason: every rebuild
        # consults the previous snapshot to decide whether to
        # bump ``snapshot_version``. A snapshot left over from a
        # prior test would silently make the next test's
        # "first rebuild" appear to be a no-op.
        await db["knowledge_snapshots"].delete_many({})
        await db["discount_policies"].delete_many({"_test_marker": True})
    finally:
        client.close()


async def _seed_doc(
    *,
    doc_id: Optional[str] = None,
    version_id: Optional[str] = None,
    status: str = "Approved",
    version_no: int = 1,
    content: str = "Sample content for token counting test.",
    title: str = "Sample Doc",
    effective_from: Optional[datetime] = None,
    effective_to: Optional[datetime] = None,
    token_count: Optional[int] = None,
) -> Dict[str, str]:
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    doc_id = doc_id or _oid()
    version_id = version_id or _oid()
    now = datetime.utcnow()
    try:
        await db["documents"].update_one(
            {"_id": _to_oid(doc_id)},
            {
                "$set": {
                    "title": title,
                    "file_type": "txt",
                    "group_id": None,
                    "latest_version_no": version_no,
                    "latest_status": status,
                    "created_at": now,
                    "_test_marker": True,
                }
            },
            upsert=True,
        )
        await db["document_versions"].update_one(
            {"_id": _to_oid(version_id)},
            {
                "$set": {
                    "document_id": doc_id,
                    "version_no": version_no,
                    "status": status,
                    "title": title,
                    "content_text": content,
                    "created_by": "test_seed",
                    "created_at": now,
                    "effective_from": effective_from,
                    "effective_to": effective_to,
                    "_test_marker": True,
                    **({"token_count": int(token_count)} if token_count is not None else {}),
                }
            },
            upsert=True,
        )
    finally:
        client.close()
    return {"doc_id": doc_id, "version_id": version_id}


def _to_oid(value: str):
    from bson import ObjectId

    return ObjectId(value)


@pytest.fixture(autouse=True)
async def _isolate():
    # The repository layer reads ``db_instance.db`` (set by
    # ``core.database.connect_to_mongo()``). Make sure the connection
    # is live for the duration of THIS test so the rebuild path can
    # use the repos without each test having to manage its own
    # Motor client. We close-and-reopen every test because the parent
    # ``tests/conftest.py::_seed_demo_users`` fixture creates and
    # destroys its own Motor client, leaving ``db_instance`` pointing
    # at an event loop that's already closed by the time the next
    # test runs.
    from core.database import (
        connect_to_mongo,
        close_mongo_connection,
        get_database,
    )

    try:
        await close_mongo_connection()
    except Exception:
        pass
    await connect_to_mongo()
    await _clean_test_collections()
    yield
    await _clean_test_collections()
    try:
        await close_mongo_connection()
    except Exception:
        pass


# ----------------------------------------------------------------------
# 1. Approved-only filter (BR-03)
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rebuild_returns_only_approved_in_effect_versions():
    # Three versions in the same document: one Approved, one Draft,
    # one Expired. Only the Approved one should land in the snapshot.
    approved = await _seed_doc(
        status="Approved", content="approved content", title="Approved Doc"
    )
    await _seed_doc(
        status="Draft", content="draft content", title="Draft Doc", version_no=2
    )
    await _seed_doc(
        status="Expired", content="expired content", title="Expired Doc", version_no=3
    )

    snapshot = await knowledge_builder.rebuild()

    included_ids = [d["version_id"] for d in snapshot["included_doc_versions"]]
    assert approved["version_id"] in included_ids
    assert len(snapshot["included_doc_versions"]) == 1
    assert snapshot["included_doc_versions"][0]["doc_id"] == approved["doc_id"]


# ----------------------------------------------------------------------
# 2. Token counter reads document_versions.token_count (T3.1b fix)
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_total_tokens_reads_from_document_versions():
    """rebuild() MUST use the ``token_count`` written at upload time on
    ``document_versions`` — not re-tokenise via Ollama.

    Tokenising per-version floods the daemon (one /api/generate per
    Approved version) and silently corrupts B_eff accounting when the
    daemon is wedged. The fix is to treat ``document_versions.token_count``
    as the single source of truth.
    """
    await _seed_doc(
        status="Approved", content="alpha", title="A", version_no=1, token_count=7
    )
    await _seed_doc(
        doc_id=_oid(), version_id=_oid(),
        status="Approved", content="beta", title="B", version_no=1,
        token_count=9,
    )

    # If rebuild EVER calls LlamaTokenizer.count the patch fires and
    # this assertion fails — the test is the guardrail for T3.1b.
    # The patch targets ``core.tokenizer`` directly (the actual module)
    # because rebuild.py no longer imports LlamaTokenizer at all —
    # a guarantee we want to preserve by failing any future
    # re-introduction.
    def _must_not_be_called(text: str) -> int:  # pragma: no cover - sentinel
        raise AssertionError(
            "rebuild() must read token_count from document_versions, "
            "not call LlamaTokenizer.count(text)"
        )

    with patch(
        "core.tokenizer.LlamaTokenizer.count",
        side_effect=_must_not_be_called,
    ):
        snapshot = await knowledge_builder.rebuild()

    assert snapshot["total_tokens"] == 7 + 9
    included = {d["title"]: d["token_count"] for d in snapshot["included_doc_versions"]}
    assert included == {"A": 7, "B": 9}


# ----------------------------------------------------------------------
# 3. Idempotent rebuild does not bump snapshot_version (BR-12 baseline)
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_idempotent_rebuild_does_not_bump_version():
    await _seed_doc(status="Approved", content="static", title="Static")

    first = await knowledge_builder.rebuild()
    second = await knowledge_builder.rebuild()

    assert first["snapshot_version"] == second["snapshot_version"]
    assert first["id"] == second["id"]


# ----------------------------------------------------------------------
# 4. Approving a new document bumps snapshot_version (BR-12)
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_approving_new_document_bumps_snapshot_version():
    # Pre-condition: the existing snapshot is empty (no Approved
    # versions in the test DB yet).
    first = await knowledge_builder.rebuild()
    assert first["snapshot_version"] == 1
    assert first["included_doc_versions"] == []

    await _seed_doc(
        doc_id=_oid(), version_id=_oid(),
        status="Approved", content="new", title="Newly Approved",
    )

    second = await knowledge_builder.rebuild()
    # BR-12: the new Approved version must cause snapshot_version
    # to bump.
    assert second["snapshot_version"] > first["snapshot_version"]
    assert len(second["included_doc_versions"]) == 1
    assert second["included_doc_versions"][0]["title"] == "Newly Approved"


# ----------------------------------------------------------------------
# 5. Draft versions are NEVER in the snapshot (BR-03)
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_draft_version_excluded_from_snapshot():
    draft = await _seed_doc(status="Draft", content="draft content", title="Draft Only")

    snapshot = await knowledge_builder.rebuild()

    included_ids = {d["version_id"] for d in snapshot["included_doc_versions"]}
    assert draft["version_id"] not in included_ids
    assert snapshot["included_doc_versions"] == []


# ----------------------------------------------------------------------
# 6. Effective window filter (BR-03)
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_future_effective_from_excluded():
    """A version with effective_from > now must NOT be included yet."""
    future = datetime.utcnow() + timedelta(days=30)
    future_doc = await _seed_doc(
        status="Approved", content="future", title="Future", effective_from=future
    )
    snapshot = await knowledge_builder.rebuild()
    included_ids = {d["version_id"] for d in snapshot["included_doc_versions"]}
    assert future_doc["version_id"] not in included_ids


@pytest.mark.asyncio
async def test_past_effective_to_excluded():
    """A version with effective_to <= now must NOT be included."""
    past = datetime.utcnow() - timedelta(days=1)
    past_doc = await _seed_doc(
        status="Approved", content="past", title="Past", effective_to=past
    )
    snapshot = await knowledge_builder.rebuild()
    included_ids = {d["version_id"] for d in snapshot["included_doc_versions"]}
    assert past_doc["version_id"] not in included_ids


# ----------------------------------------------------------------------
# 7. get_latest returns the highest snapshot_version
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_latest_returns_highest_version():
    s1 = await knowledge_builder.rebuild()
    await _seed_doc(
        doc_id=_oid(), version_id=_oid(),
        status="Approved", content="another", title="Another",
    )
    s2 = await knowledge_builder.rebuild()

    latest = await knowledge_builder.get_latest()
    assert latest is not None
    assert latest["snapshot_version"] == s2["snapshot_version"]
    assert latest["snapshot_version"] > s1["snapshot_version"]

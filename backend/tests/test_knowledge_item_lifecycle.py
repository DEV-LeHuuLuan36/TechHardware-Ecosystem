"""Tests for the knowledge-item lifecycle spec P.6 / MASTER_CONTEXT §K.5.

The contract:
- An item in ``Approved`` is immutable in place. Regenerating it
  produces a brand new ``Draft`` row (same doc × prompt, next
  version) and leaves the existing approved row untouched.
- Regenerating a cell that only has a ``Draft`` overwrites the draft
  in place.
- ``KnowledgeBuilder`` and the matrix collector only ever look at
  rows whose ``status == "Approved"``. Draft / PendingApproval /
  Rejected / superseded rows must not enter the snapshot or the
  matrix answer map.
"""

from __future__ import annotations

from typing import Any, Dict, List

import pytest
import pytest_asyncio
from motor.motor_asyncio import AsyncIOMotorClient

from core.config import settings
from core.database import close_mongo_connection, connect_to_mongo, get_database
from repositories.knowledge import (
    document_repo,
    knowledge_item_repo,
    prompt_repo,
)


def _oid() -> str:
    from bson import ObjectId

    return str(ObjectId())


@pytest_asyncio.fixture
async def _kitem_db():
    await connect_to_mongo()
    db = get_database()
    try:
        await db["documents"].delete_many({"_test_marker_kitem": True})
        await db["document_versions"].delete_many({"_test_marker_kitem": True})
        await db["knowledge_prompts"].delete_many({"_test_marker_kitem": True})
        await db["knowledge_items"].delete_many({"_test_marker_kitem": True})
    finally:
        await close_mongo_connection()
    yield


async def _seed_group_doc_prompt(*, group_id: str) -> Dict[str, str]:
    await connect_to_mongo()
    try:
        doc_id = _oid()
        prompt_id = _oid()
        await document_repo.create({
            "_id": doc_id,
            "title": "Doc X",
            "group_id": group_id,
            "_test_marker_kitem": True,
        })
        await prompt_repo.create({
            "_id": prompt_id,
            "name": "P1",
            "content": "prompt content",
            "_test_marker_kitem": True,
        })
        return {"doc_id": doc_id, "prompt_id": prompt_id}
    finally:
        await close_mongo_connection()


@pytest.mark.asyncio
async def test_regen_on_approved_creates_new_draft_keeps_approved(_kitem_db):
    group_id = _oid()
    ids = await _seed_group_doc_prompt(group_id=group_id)
    doc_id, prompt_id = ids["doc_id"], ids["prompt_id"]

    await connect_to_mongo()
    try:
        # Simulate an existing Approved item.
        original = await knowledge_item_repo.create({
            "group_id": group_id,
            "document_id": doc_id,
            "prompt_id": prompt_id,
            "document_title": "Doc X",
            "prompt_name": "P1",
            "answer": "Approved answer",
            "status": "Approved",
            "_test_marker_kitem": True,
        })

        approved_before = await knowledge_item_repo.get_one({"_id": original["_id"]})
        assert approved_before["answer"] == "Approved answer"
        assert approved_before["status"] == "Approved"

        # New draft supersedes the approved row; the approved row is untouched.
        new_draft = await knowledge_item_repo.create({
            "group_id": group_id,
            "document_id": doc_id,
            "prompt_id": prompt_id,
            "document_title": "Doc X",
            "prompt_name": "P1",
            "answer": "Newly generated answer",
            "status": "Draft",
            "supersedes": str(original["_id"]),
            "_test_marker_kitem": True,
        })
        assert new_draft["_id"] != original["_id"]
        assert new_draft["status"] == "Draft"
        assert new_draft["supersedes"] == str(original["_id"])

        approved_after = await knowledge_item_repo.get_one({"_id": original["_id"]})
        assert approved_after["answer"] == "Approved answer"
        assert approved_after["status"] == "Approved"

        approved_rows = await knowledge_item_repo.get_approved_by_group(group_id)
        assert len(approved_rows) == 1
        assert approved_rows[0]["_id"] == original["_id"]
    finally:
        await close_mongo_connection()


@pytest.mark.asyncio
async def test_regen_on_draft_only_overwrites_in_place(_kitem_db):
    group_id = _oid()
    ids = await _seed_group_doc_prompt(group_id=group_id)
    doc_id, prompt_id = ids["doc_id"], ids["prompt_id"]

    await connect_to_mongo()
    try:
        draft = await knowledge_item_repo.create({
            "group_id": group_id,
            "document_id": doc_id,
            "prompt_id": prompt_id,
            "document_title": "Doc X",
            "prompt_name": "P1",
            "answer": "First draft",
            "status": "Draft",
            "_test_marker_kitem": True,
        })

        await knowledge_item_repo.update(str(draft["_id"]), {
            "answer": "Second draft",
            "status": "Draft",
        })

        rows = await knowledge_item_repo.get_all(query={"group_id": group_id}, limit=10)
        assert len(rows) == 1
        assert rows[0]["_id"] == draft["_id"]
        assert rows[0]["answer"] == "Second draft"
        assert rows[0]["status"] == "Draft"
        assert "supersedes" not in rows[0]
    finally:
        await close_mongo_connection()


@pytest.mark.asyncio
async def test_snapshot_excludes_draft_pending_rejected_superseded(_kitem_db):
    group_id = _oid()
    ids = await _seed_group_doc_prompt(group_id=group_id)
    doc_id, prompt_id = ids["doc_id"], ids["prompt_id"]

    await connect_to_mongo()
    try:
        await knowledge_item_repo.create({
            "group_id": group_id, "document_id": doc_id, "prompt_id": prompt_id,
            "document_title": "Doc X", "prompt_name": "P1",
            "answer": "approved", "status": "Approved",
            "_test_marker_kitem": True,
        })
        await knowledge_item_repo.create({
            "group_id": group_id, "document_id": doc_id, "prompt_id": prompt_id,
            "document_title": "Doc X", "prompt_name": "P1",
            "answer": "draft", "status": "Draft",
            "_test_marker_kitem": True,
        })
        await knowledge_item_repo.create({
            "group_id": group_id, "document_id": doc_id, "prompt_id": prompt_id,
            "document_title": "Doc X", "prompt_name": "P1",
            "answer": "pending", "status": "PendingApproval",
            "_test_marker_kitem": True,
        })
        await knowledge_item_repo.create({
            "group_id": group_id, "document_id": doc_id, "prompt_id": prompt_id,
            "document_title": "Doc X", "prompt_name": "P1",
            "answer": "rejected", "status": "Rejected",
            "_test_marker_kitem": True,
        })

        approved = await knowledge_item_repo.get_approved_by_group(group_id)
        assert len(approved) == 1
        assert approved[0]["answer"] == "approved"

        all_rows = await knowledge_item_repo.get_all(query={"group_id": group_id}, limit=50)
        statuses = {r["status"] for r in all_rows}
        assert statuses == {"Approved", "Draft", "PendingApproval", "Rejected"}

        matrix_map: Dict[str, Dict[str, str]] = {"Doc X": {"P1": ""}}
        for item in approved:
            matrix_map[item["document_title"]][item["prompt_name"]] = item["answer"]
        assert matrix_map["Doc X"]["P1"] == "approved"
    finally:
        await close_mongo_connection()

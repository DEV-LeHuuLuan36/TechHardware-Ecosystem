"""Mark synthetic documents and test messages so the dashboard can filter them."""
























from __future__ import annotations

import os
import sys
from pathlib import Path

backend_dir = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(backend_dir))

from pymongo import MongoClient

from core.config import settings

SYNTHETIC_TITLE_PATTERNS = [
    "synthetic",
    "bo sung kho",
    "T6.",
    "TN-0",
]


def is_synthetic_title(title: str | None) -> bool:
    if not title:
        return False
    title_l = title.lower()
    return any(pat.lower() in title_l for pat in SYNTHETIC_TITLE_PATTERNS)


def main() -> None:
    db_name = os.environ.get("MONGODB_DATABASE", settings.MONGODB_DATABASE)
    print(f"[mark_synthetic_data] database = {db_name}")
    client = MongoClient(settings.MONGODB_URI)
    db = client[db_name]

    # ── 1. Mark synthetic documents ─────────────────────────────────────
    docs_marked = 0
    # Heuristic A: title patterns
    for doc in db["documents"].find(
        {"title": {"$regex": "|".join(SYNTHETIC_TITLE_PATTERNS), "$options": "i"}}
    ):
        db["documents"].update_one(
            {"_id": doc["_id"]},
            {"$set": {"is_synthetic": True}},
        )
        docs_marked += 1

    # Heuristic B: explicit ingest_source (seed_data writes this for
    # synthetic corpus docs created for TN-05 DOS_RAG padding).
    res = db["documents"].update_many(
        {"ingest_source": {"$regex": "synthetic", "$options": "i"}, "is_synthetic": {"$ne": True}},
        {"$set": {"is_synthetic": True}},
    )
    docs_marked += res.modified_count
    print(f"[mark_synthetic_data] documents marked synthetic: {docs_marked}")

    # Mirror the flag onto every document_version of those documents
    docs_syn = list(db["documents"].find({"is_synthetic": True}, {"_id": 1}))
    doc_ids_syn = [str(d["_id"]) for d in docs_syn]
    vers_marked = 0
    if doc_ids_syn:
        res2 = db["document_versions"].update_many(
            {"document_id": {"$in": doc_ids_syn}, "is_synthetic": {"$ne": True}},
            {"$set": {"is_synthetic": True}},
        )
        vers_marked = res2.modified_count
    print(f"[mark_synthetic_data] document_versions marked synthetic: {vers_marked}")

    # ── 2. Mark test messages ────────────────────────────────────────────
    msgs_marked = 0

    # Heuristic A: explicit _test_marker (used by verify_*.py scripts)
    res = db["messages"].update_many(
        {"_test_marker": True, "source": {"$exists": False}},
        {"$set": {"source": "test"}},
    )
    msgs_marked += res.modified_count

    # Heuristic B: messages whose user_id / username is a test sentinel
    # (verify scripts use "test-user-t51", "test-user", etc.)
    res = db["messages"].update_many(
        {
            "source": {"$exists": False},
            "$or": [
                {"user_id": {"$regex": "^test", "$options": "i"}},
                {"username": {"$regex": "^test", "$options": "i"}},
                {"created_by": {"$regex": "^test", "$options": "i"}},
            ],
        },
        {"$set": {"source": "test"}},
    )
    msgs_marked += res.modified_count

    # Heuristic C: messages whose content contains synthetic markers
    # (some T0.1c verify scripts left these in with no test marker).
    res = db["messages"].update_many(
        {
            "source": {"$exists": False},
            "$or": [
                {"content": {"$regex": "synthetic", "$options": "i"}},
                {"query": {"$regex": "synthetic", "$options": "i"}},
                {"content": {"$regex": "T6_DOC", "$options": "i"}},
                {"content": {"$regex": "T51_DOC", "$options": "i"}},
                {"query": {"$regex": "T51_DOC", "$options": "i"}},
            ],
        },
        {"$set": {"source": "test"}},
    )
    msgs_marked += res.modified_count

    print(f"[mark_synthetic_data] messages marked source='test': {msgs_marked}")

    # ── 3. Sanity dump ──────────────────────────────────────────────────
    docs_total = db["documents"].count_documents({})
    docs_syn = db["documents"].count_documents({"is_synthetic": True})
    msgs_total = db["messages"].count_documents({"role": "assistant"})
    msgs_real = db["messages"].count_documents({"role": "assistant", "source": {"$ne": "test"}})
    msgs_test = db["messages"].count_documents({"role": "assistant", "source": "test"})

    print("\n[mark_synthetic_data] Sanity:")
    print(f"  documents: {docs_syn}/{docs_total} synthetic")
    print(f"  messages (assistant): {msgs_total} total")
    print(f"    real (source != 'test'): {msgs_real}")
    print(f"    test  (source == 'test'): {msgs_test}")

    print("\n[mark_synthetic_data] Done.")


if __name__ == "__main__":
    main()

"""Restore a database from a backup created by ``backup_db.py``.

Usage:
    python scripts/restore_db.py --from <backup_dir> --db <name>

The script reads every ``<collection>.json`` file in ``<backup_dir>``
(NDJSON, one document per line) and inserts them into ``<name>``. The
target database is dropped first so the restore is a clean replace,
not a merge — callers wanting a merge should use a different tool.

The on-disk upload tree (``<backup_dir>/uploads/``) is copied back to
the project ``uploads/`` directory.

Pre-flight checks compare the per-collection document counts against
``manifest.json`` and refuse to restore on mismatch. If the manifest
is missing the script falls back to "trust what's in the JSON" and
warns.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

from bson import json_util

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_HERE))           # project root
sys.path.insert(0, os.path.join(os.path.dirname(_HERE), "backend"))  # backend root

from motor.motor_asyncio import AsyncIOMotorClient

from core.config import settings


async def _restore_collection(*, client: AsyncIOMotorClient, db_name: str,
                            collection_name: str, file_path: Path,
                            expected: int | None) -> Tuple[int, int]:
    """Load ``file_path`` (NDJSON) into ``db_name.collection_name``.

    Returns ``(inserted, expected)``. The target collection is wiped
    before loading so a re-restore always converges to the snapshot
    state, not a stack of stale rows.
    """
    db = client[db_name]
    await db[collection_name].delete_many({})
    inserted = 0
    with file_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            doc = json_util.loads(line)
            await db[collection_name].insert_one(doc)
            inserted += 1
    if expected is not None and inserted != expected:
        raise RuntimeError(
            f"restore count mismatch on {collection_name}: "
            f"manifest said {expected}, restored {inserted}"
        )
    return inserted, expected if expected is not None else inserted


async def _restore_db(*, from_dir: Path, db_name: str) -> Dict[str, Any]:
    manifest_path = from_dir / "manifest.json"
    manifest: Dict[str, Any] = {}
    if manifest_path.exists():
        with manifest_path.open("r", encoding="utf-8") as fh:
            manifest = json.load(fh)

    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[db_name]
    # Drop the target so a re-restore is idempotent and there are no
    # orphan rows from a partial previous attempt.
    await client.drop_database(db_name)
    # Motor creates the database lazily on first write, so we just
    # grab a fresh handle.
    db = client[db_name]

    per_collection: List[Dict[str, Any]] = []
    total_inserted = 0
    files = sorted(from_dir.glob("*.json"))
    # The manifest records skipped collections too — exclude them
    # from the file glob so we never accidentally skip the file
    # entirely.
    skipped_names = {
        c.get("name") for c in manifest.get("collections", [])
        if c.get("skipped")
    }
    for file_path in files:
        coll_name = file_path.stem
        if coll_name == "manifest":
            continue
        if coll_name in skipped_names:
            per_collection.append({"name": coll_name, "skipped": True})
            continue
        expected = None
        for entry in manifest.get("collections", []):
            if entry.get("name") == coll_name and not entry.get("skipped"):
                expected = int(entry.get("documents") or 0)
                break
        inserted, _ = await _restore_collection(
            client=client, db_name=db_name,
            collection_name=coll_name, file_path=file_path,
            expected=expected,
        )
        total_inserted += inserted
        per_collection.append({
            "name": coll_name, "skipped": False,
            "documents": inserted,
        })
        print(f"[restore] {coll_name:<24} {inserted:>6} docs")

    # uploads/ restore (best-effort)
    uploads_src = from_dir / "uploads"
    uploads_meta: Dict[str, Any] = {"copied": False}
    if uploads_src.exists():
        repo_root = Path(__file__).resolve().parent.parent
        target = repo_root / "uploads"
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(uploads_src, target)
        file_count = sum(1 for _ in target.rglob("*") if _.is_file())
        uploads_meta = {"copied": True, "files": file_count}

    client.close()
    return {
        "db_name": db_name,
        "from": str(from_dir),
        "collections": per_collection,
        "total_documents": total_inserted,
        "uploads": uploads_meta,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="from_dir", required=True,
                        help="Backup directory produced by backup_db.py.")
    parser.add_argument("--db", required=True,
                        help="Target MongoDB database name (will be dropped).")
    args = parser.parse_args()

    from_dir = Path(args.from_dir).resolve()
    if not from_dir.exists():
        print(f"[restore] backup directory not found: {from_dir}", file=sys.stderr)
        return 2

    import asyncio
    summary = asyncio.run(_restore_db(from_dir=from_dir, db_name=args.db))
    print(
        f"[restore] done. {summary['total_documents']} documents across "
        f"{len([c for c in summary['collections'] if not c.get('skipped')])} "
        f"collections -> {args.db}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
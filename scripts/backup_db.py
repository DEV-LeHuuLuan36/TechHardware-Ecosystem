"""Backup the entire MongoDB database to a local directory.

Usage:
    python scripts/backup_db.py --db <name> --out <directory>

The script dumps every collection under ``<db>`` as one ``<collection>.json``
file per collection (via ``bson.json_util`` so datetimes / ObjectIds round-trip
cleanly). It also copies the on-disk upload tree (under
``<repo>/uploads/``) and the original DOCX files (under
``<repo>/uploads/docx_sessions/``) so a restore can recreate the system
end-to-end without needing the originals.

The ``--out`` directory is created if missing. The manifest file
``manifest.json`` records the source database name, the timestamp, the
collection count per file and the total record counts so the matching
``restore_db.py`` can verify integrity.

This script does NOT take the application offline; production deployments
should run it during a low-traffic window or against a secondary.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List

from bson import json_util

# Path bootstrap so ``python scripts/backup_db.py`` works from project
# root OR backend/. Mirrors the pattern used by ``scripts/seed_data.py``.
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_HERE))           # project root
sys.path.insert(0, os.path.join(os.path.dirname(_HERE), "backend"))  # backend root

from motor.motor_asyncio import AsyncIOMotorClient

from core.config import settings


# Collections we always skip from the backup because they are session-
# scoped caches (snapshot) and don't belong to a portable backup. Keeping
# them out makes ``restore_db.py`` not worry about unique-index rebuilds.
_SKIP_COLLECTIONS: tuple[str, ...] = (
    "knowledge_snapshots",  # rebuilt from data, not part of source-of-truth
)


def _now() -> dt.datetime:
    return dt.datetime.utcnow()


async def _dump_db(*, db_name: str, out_dir: Path) -> Dict[str, Any]:
    """Dump every (non-skipped) collection under ``db_name`` to ``out_dir``.

    Returns a manifest dict with per-collection record counts. The dump
    runs one document per JSON line (NDJSON) so a single oversized
    document doesn't blow up the file parser on restore.
    """
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    try:
        db = client[db_name]
        collections = await db.list_collection_names()
    finally:
        # Keep the client alive for the dump loop below — Motor's
        # ``list_collection_names`` is lazy-iterating.
        pass
    manifest: Dict[str, Any] = {
        "db_name": db_name,
        "uri_redacted": _redact_uri(settings.MONGODB_URI),
        "backup_at": _now().isoformat(),
        "collections": [],
        "total_documents": 0,
    }
    for coll_name in sorted(collections):
        if coll_name in _SKIP_COLLECTIONS:
            manifest["collections"].append({
                "name": coll_name, "skipped": True,
            })
            continue
        out_path = out_dir / f"{coll_name}.json"
        count = 0
        with out_path.open("w", encoding="utf-8") as fh:
            cursor = db[coll_name].find({})
            async for doc in cursor:
                fh.write(json_util.dumps(doc, ensure_ascii=False))
                fh.write("\n")
                count += 1
        manifest["collections"].append({
            "name": coll_name,
            "skipped": False,
            "file": str(out_path.relative_to(out_dir)),
            "documents": count,
        })
        manifest["total_documents"] += count
        print(f"[backup] {coll_name:<24} {count:>6} docs -> {out_path.name}")
    client.close()
    return manifest


def _redact_uri(uri: str) -> str:
    """Strip the password from ``mongodb://user:pass@host`` style URIs."""
    if "@" not in uri:
        return uri
    head, tail = uri.split("@", 1)
    if ":" not in head:
        return uri
    scheme_user, _ = head.rsplit(":", 1)
    return f"{scheme_user}:***@{tail}"


def _copy_uploads(repo_root: Path, out_dir: Path) -> Dict[str, Any]:
    """Copy ``uploads/`` (images + original DOCX) into the backup.

    Returns a small dict describing what got copied. Files that are
    git-tracked are still copied — backups are content-agnostic.
    """
    src = repo_root / "uploads"
    if not src.exists():
        return {"copied": False, "reason": "no uploads/ directory"}
    target = out_dir / "uploads"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(src, target)
    file_count = sum(1 for _ in target.rglob("*") if _.is_file())
    total_bytes = sum(
        f.stat().st_size for f in target.rglob("*") if f.is_file()
    )
    return {
        "copied": True,
        "files": file_count,
        "bytes": total_bytes,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True,
                        help="Source MongoDB database name.")
    parser.add_argument("--out", required=True,
                        help="Output directory for the backup.")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # Per-run subdirectory keeps multiple backups side-by-side without
    # the operator needing to invent unique names. The subdirectory
    # is named <db>_<yyyyMMdd_HHmmss> so it's also chronologically
    # sortable.
    stamp = _now().strftime("%Y%m%d_%H%M%S")
    target_dir = out_dir / f"{args.db}_{stamp}"
    target_dir.mkdir(parents=False, exist_ok=False)
    print(f"[backup] target = {target_dir}")

    # 1. Dump collections
    import asyncio
    manifest = asyncio.run(_dump_db(db_name=args.db, out_dir=target_dir))
    # 2. Copy uploads (images + DOCX gốc)
    uploads_meta = _copy_uploads(repo_root=repo_root, out_dir=target_dir)
    manifest["uploads"] = uploads_meta

    manifest_path = target_dir / "manifest.json"
    with manifest_path.open("w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
    print(f"[backup] manifest -> {manifest_path}")
    print(
        f"[backup] done. {manifest['total_documents']} documents across "
        f"{len([c for c in manifest['collections'] if not c.get('skipped')])} "
        f"collections"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
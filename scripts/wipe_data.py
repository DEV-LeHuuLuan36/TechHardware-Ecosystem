"""Wipe operator-owned business data from a MongoDB database.

Usage:
    python scripts/wipe_data.py --db <name> [--dry-run] [--yes]

What is wiped (every collection listed below, ``delete_many`` so
indexes survive):
    products, price_lists, discount_policies, discount_tiers,
    combo_rules, docx_sessions, document_versions, documents,
    knowledge_items, knowledge_groups, knowledge_snapshots,
    audit_logs, categories, conversations, messages,
    generated_contents, context_builds, ingestion previews,
    quotations, approval_records, and any other business-data
    collection discovered at run time EXCEPT the keep-list.

What is preserved
    users and every collection tied to accounts / permissions /
    AI/LLM configuration / system settings (see ``_KEEP_COLLECTIONS``
    below). ``knowledge_prompts`` is also preserved because it is
    the operator's prompt template library, not session-derived data.

Filesystem wipe
    The ``uploads/products`` and ``uploads/docx_sessions`` directories
    are emptied (untracked files only — anything git tracks stays).
    The directories ``D:\\DoAn\\test-data`` and ``D:\\DoAn\\backup``
    are NEVER touched.

Dry-run
    Without ``--yes`` the script only PRINTS what would happen — the
    list of collections it would wipe / keep, the file counts it
    would delete and the row counts. No database write or file
    delete occurs.

The script refuses to run when ``settings.ENV == 'prod'`` to avoid
accidentally wiping a production database.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Set, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_HERE))           # project root
sys.path.insert(0, os.path.join(os.path.dirname(_HERE), "backend"))  # backend root

from motor.motor_asyncio import AsyncIOMotorClient

from core.config import settings


# Collections that contain operator-owned configuration or
# account/permission data. These are NEVER wiped, regardless of any
# other rule. New collections that look like accounts / settings /
# prompts must be added in the same commit that introduces them.
_KEEP_COLLECTIONS: frozenset[str] = frozenset({
    # Accounts + permissions
    "users",
    "rbac_roles",
    "rbac_permissions",
    # System / runtime configuration
    "system_settings",
    "feature_flags",
    # LLM / AI configuration (operator-managed)
    "llm_configs",
    "ai_settings",
    "llm_call_logs",   # audit trail; out of scope for a "wipe data" op
    # Prompt templates
    "knowledge_prompts",
    # Login rate-limit + tunnel-allowlist (in-memory at runtime; the
    # Mongo mirror lives here when the deployment persists them)
    "tunnel_allowlist",
    "login_audit",
})

# Filesystem trees that must NEVER be touched, even by accident.
_PROTECTED_DIRS: Tuple[Path, ...] = (
    Path("D:/DoAn/test-data"),
    Path("D:/DoAn/backup"),
)


def _resolve_uploads_root() -> Path:
    """Return the absolute path to the ``uploads/`` tree.

    ``settings.UPLOAD_DIR`` is a path relative to the project root
    (e.g. ``uploads``); the wipe must resolve against the project
    root so it doesn't accidentally delete the cwd-relative ``uploads``
    when the operator runs the script from a different directory.
    """
    repo_root = Path(__file__).resolve().parent.parent
    rel = Path(settings.UPLOAD_DIR)
    if rel.is_absolute():
        return rel
    return (repo_root / rel).resolve()


async def _collect_plan(db_name: str) -> Tuple[Set[str], Set[str], Dict[str, int]]:
    """Walk the target DB and decide what to wipe vs keep.

    Returns ``(wipe_collections, keep_collections, doc_counts)`` where
    ``doc_counts`` maps every collection name (kept or wiped) to its
    current document count so the dry-run report can show how many
    rows would be deleted.
    """
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    try:
        db = client[db_name]
        all_cols = await db.list_collection_names()
        wipe: Set[str] = set()
        keep: Set[str] = set()
        counts: Dict[str, int] = {}
        for name in all_cols:
            counts[name] = await db[name].count_documents({})
            if name in _KEEP_COLLECTIONS:
                keep.add(name)
            else:
                wipe.add(name)
    finally:
        client.close()
    return wipe, keep, counts


def _collect_upload_plan(uploads_root: Path) -> Tuple[List[Path], List[str]]:
    """Walk ``uploads_root`` and return files eligible for deletion.

    A file is eligible when:
      1. It sits under one of the target subdirs (``products`` or
         ``docx_sessions``) — those are session-derived uploads.
      2. It is NOT git-tracked (``git ls-files`` doesn't list it).
      3. Its absolute path is not under one of ``_PROTECTED_DIRS``.
    """
    import subprocess
    try:
        tracked = subprocess.check_output(
            ["git", "ls-files", "uploads"], cwd=str(uploads_root.parent),
            stderr=subprocess.DEVNULL,
        ).decode("utf-8", errors="ignore").splitlines()
        tracked_set = {
            (uploads_root.parent / p).resolve()
            for p in tracked if p.strip()
        }
    except Exception:
        tracked_set = set()

    eligible: List[Path] = []
    keep_paths: List[str] = []
    target_subs = ("products", "docx_sessions")
    for sub in target_subs:
        d = uploads_root / sub
        if not d.exists():
            continue
        for path in d.rglob("*"):
            if not path.is_file():
                continue
            abs_path = path.resolve()
            if abs_path in tracked_set:
                keep_paths.append(str(abs_path))
                continue
            if any(str(abs_path).startswith(str(p)) for p in _PROTECTED_DIRS):
                keep_paths.append(str(abs_path))
                continue
            eligible.append(abs_path)
    return eligible, keep_paths


def _print_plan(
    *, db_name: str, wipe: Set[str], keep: Set[str],
    counts: Dict[str, int],
    file_deletes: List[Path], file_kept: List[str],
    dry_run: bool,
) -> None:
    action = "WOULD" if dry_run else "WILL"
    print(f"=== wipe_data.py ({action} {db_name}) ===")
    print(f"\nDB collections to KEEP ({len(keep)}):")
    for name in sorted(keep):
        print(f"  KEEP  {name:<28} rows={counts.get(name, 0)}")
    print(f"\nDB collections to {action} WIPE ({len(wipe)}):")
    for name in sorted(wipe):
        print(f"  WIPE  {name:<28} rows={counts.get(name, 0)}")
    print(
        f"\nFiles to {action} DELETE under uploads/ "
        f"({len(file_deletes)}):"
    )
    for p in file_deletes[:50]:
        print(f"  DEL   {p}")
    if len(file_deletes) > 50:
        print(f"  ... and {len(file_deletes) - 50} more")
    print(f"\nFiles KEPT (git-tracked or protected) ({len(file_kept)}):")
    for p in file_kept[:50]:
        print(f"  KEEP  {p}")
    if len(file_kept) > 50:
        print(f"  ... and {len(file_kept) - 50} more")


async def _execute_wipe(db_name: str, wipe: Iterable[str]) -> Dict[str, int]:
    """Delete every row from every collection in ``wipe``.

    Returns the per-collection deleted-count for the post-run report.
    Uses ``delete_many({})`` so indexes survive.
    """
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    deleted: Dict[str, int] = {}
    try:
        db = client[db_name]
        for name in wipe:
            res = await db[name].delete_many({})
            deleted[name] = int(res.deleted_count or 0)
    finally:
        client.close()
    return deleted


def _execute_file_wipe(files: List[Path]) -> int:
    """Delete each file path; never follow symlinks; never recurse."""
    count = 0
    for p in files:
        try:
            if p.is_file() and not p.is_symlink():
                p.unlink()
                count += 1
        except Exception as exc:
            print(f"[wipe] could not delete {p}: {exc}", file=sys.stderr)
    # Remove now-empty parent dirs (best-effort, never raises)
    parents = {p.parent for p in files}
    for parent in parents:
        try:
            while parent.exists() and not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent
        except Exception:
            pass
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True,
                        help="Target MongoDB database name.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Only print what would happen.")
    parser.add_argument("--yes", action="store_true",
                        help="Skip the interactive confirmation.")
    args = parser.parse_args()

    if settings.ENV == "prod":
        print(
            "wipe_data.py refuses to run when ENV=prod — the script would "
            "delete business data with no undo. Unset ENV or set ENV=dev.",
            file=sys.stderr,
        )
        return 3

    import asyncio
    wipe, keep, counts = asyncio.run(_collect_plan(db_name=args.db))
    uploads_root = _resolve_uploads_root()
    file_deletes, file_kept = _collect_upload_plan(uploads_root=uploads_root)

    if args.dry_run:
        _print_plan(
            db_name=args.db, wipe=wipe, keep=keep, counts=counts,
            file_deletes=file_deletes, file_kept=file_kept, dry_run=True,
        )
        return 0

    if not args.yes:
        _print_plan(
            db_name=args.db, wipe=wipe, keep=keep, counts=counts,
            file_deletes=file_deletes, file_kept=file_kept, dry_run=False,
        )
        print("\nRefusing to wipe without --yes.")
        return 1

    # Real wipe.
    deleted = asyncio.run(_execute_wipe(db_name=args.db, wipe=wipe))
    files_deleted = _execute_file_wipe(files=file_deletes)

    print(f"[wipe] === WIPED {args.db} ===")
    total_rows = sum(deleted.values())
    print(f"[wipe] DB rows deleted: {total_rows} across {len(deleted)} collections")
    print(f"[wipe] Files deleted under uploads/: {files_deleted}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
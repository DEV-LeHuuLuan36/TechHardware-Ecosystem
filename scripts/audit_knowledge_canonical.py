"""Audit script for Task 5 — run the snapshot rebuild and build the
context for the canonical benchmark query without invoking the LLM.

Reports:
- doc count, total tokens, snapshot_version
- mode + citation count for the benchmark question

Re-runs against the dev DB (``tech_hardware_db``); no LLM calls.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List

import os
import sys

# Ensure backend root is on sys.path so we can import app modules.
HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.abspath(os.path.join(HERE, "..", "backend"))
sys.path.insert(0, BACKEND)
os.chdir(BACKEND)

from core.database import close_mongo_connection, connect_to_mongo  # noqa: E402
from services.knowledge_builder import knowledge_builder  # noqa: E402
from services.context_assembly import build_context  # noqa: E402

BENCHMARK_QUERY = (
    "Bên em muốn lấy 30 chiếc iPhone 18 Pro 256GB, có ốp chính hãng kèm không, "
    "bảo hành bao lâu, giá sỉ thế nào?"
)


async def main() -> int:
    await connect_to_mongo()
    try:
        snap = await knowledge_builder.rebuild()
        included = snap.get("included_doc_versions") or []
        total_tokens = snap.get("total_tokens") or 0
        version = snap.get("snapshot_version")
        print(f"snapshot_version: {version}")
        print(f"included_doc_count: {len(included)}")
        print(f"total_tokens: {total_tokens}")

        # Build context for benchmark query WITHOUT calling the LLM.
        from services.context_assembly.orchestrator import (
            ContextBuildOptions,
            build_context,
        )

        ctx = await build_context(
            ContextBuildOptions(
                query=BENCHMARK_QUERY,
                qty=30,
                persist=False,  # do not write a context_builds row
            )
        )
        mode = getattr(ctx, "mode", None)
        segments = getattr(ctx, "segments", None) or []
        unique_sources = sorted({getattr(s, "source_id", None) for s in segments if getattr(s, "source_id", None)})
        print(f"mode: {mode}")
        print(f"citation_count: {len(segments)}")
        print(f"unique_source_count: {len(unique_sources)}")
        for sid in unique_sources:
            print(f"  - {sid}")
        print("--- segments (first 24) ---")
        for c in segments[:24]:
            title = getattr(c, "title", None)
            sid = getattr(c, "source_id", None)
            print(f"  - {title} ({sid})")
    finally:
        await close_mongo_connection()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
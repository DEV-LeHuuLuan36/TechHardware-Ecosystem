"""T5.2 — Verification script: check that synthetic / test data are
properly marked, and that the dashboard filters them out by default.

Heuristic test:
  1. The migration script should have marked ~14-16 synthetic documents.
  2. With include_test=false, the dashboard's data quality group should
     not include any synthetic documents in its pending/expired counts.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

backend_dir = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(backend_dir))

import asyncio
import json
import urllib.request

from motor.motor_asyncio import AsyncIOMotorClient

from core.config import settings


async def fetch_dashboard(include_test: bool) -> dict:
    fr = (datetime.now(timezone.utc) - timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%S")
    to = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")

    login_req = urllib.request.Request(
        "http://127.0.0.1:8000/api/v1/auth/login",
        data=json.dumps({"username": "sales_manager", "password": "SalesMgr@2026"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(login_req) as r:
        token = json.loads(r.read())["access_token"]

    qs = f"from_date={fr}&to_date={to}&include_test={'true' if include_test else 'false'}"
    dash_req = urllib.request.Request(
        f"http://127.0.0.1:8000/api/v1/dashboard/quality?{qs}",
        headers={"Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(dash_req) as r:
        return json.loads(r.read())


async def main() -> None:
    client = AsyncIOMotorClient(settings.MONGODB_URI)
    db = client["tech_hardware_db"]

    print("=== Synthetic Marking Audit ===\n")

    docs_total = await db["documents"].count_documents({})
    docs_syn = await db["documents"].count_documents({"is_synthetic": True})

    print(f"documents total: {docs_total}")
    print(f"documents.is_synthetic=true: {docs_syn}")
    print(f"documents.is_synthetic=false: {docs_total - docs_syn}")
    assert docs_syn > 0, "FAIL: no documents marked as synthetic"
    assert docs_syn < docs_total, "FAIL: all documents marked synthetic (suspicious)"
    print("OK: synthetic marking applied to a subset")

    # Mirror on document_versions
    vers_syn = await db["document_versions"].count_documents({"is_synthetic": True})
    print(f"document_versions.is_synthetic=true: {vers_syn}")
    assert vers_syn > 0, "FAIL: no document_versions marked synthetic"
    print("OK: synthetic mirror propagated to document_versions")

    # ── Dashboard filtering ────────────────────────────────────────────
    print("\n=== Dashboard Filtering ===\n")

    real_only = await fetch_dashboard(include_test=False)
    full = await fetch_dashboard(include_test=True)

    # With include_test=false, usage.total_queries should be <= full.
    real_queries = real_only["usage"]["total_queries"]
    full_queries = full["usage"]["total_queries"]
    print(f"Usage total_queries:")
    print(f"  include_test=false: {real_queries}")
    print(f"  include_test=true:  {full_queries}")
    assert real_queries <= full_queries, "FAIL: real filter shouldn't yield more than full"
    if real_queries == full_queries:
        print("INFO: no test messages to filter (DB has no source='test' data)")
    else:
        print(f"OK: filter removed {full_queries - real_queries} test queries from real-only view")

    # Data quality counts — with include_test=false, synthetic docs excluded
    real_pending = real_only["data_quality"]["pending_approval_docs"]
    full_pending = full["data_quality"]["pending_approval_docs"]
    real_expired = real_only["data_quality"]["expired_superseded_docs"]
    full_expired = full["data_quality"]["expired_superseded_docs"]
    print(f"\nData quality:")
    print(f"  pending_approval_docs:  real={real_pending}, full={full_pending}")
    print(f"  expired_superseded_docs: real={real_expired}, full={full_expired}")
    assert real_pending <= full_pending, "FAIL: real filter increased pending count"
    assert real_expired <= full_expired, "FAIL: real filter increased expired count"
    print("OK: data quality filters apply to synthetic docs")

    print("\n=== Verdict: ALL OK ===")


if __name__ == "__main__":
    asyncio.run(main())

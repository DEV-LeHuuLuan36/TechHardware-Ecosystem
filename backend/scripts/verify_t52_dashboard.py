"""T5.2 — Standalone HTTP verifier for the Quality Dashboard.

Hits /api/v1/dashboard/quality and validates that each metric matches
the value computed by an independent MongoDB query on tech_hardware_db.

Runs without invoking the LLM (no /assistant/ask calls).
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

# CRITICAL: ensure we hit the dev DB for verification.
os.environ["MONGODB_DATABASE"] = "tech_hardware_db"

backend_dir = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(backend_dir))

import asyncio
import urllib.request
import urllib.error

from motor.motor_asyncio import AsyncIOMotorClient

from core.config import settings


async def fetch_dashboard(from_iso: str, to_iso: str, include_test: bool = False) -> dict:
    login_req = urllib.request.Request(
        "http://127.0.0.1:8000/api/v1/auth/login",
        data=json.dumps({"username": "sales_manager", "password": "SalesMgr@2026"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(login_req) as r:
        token = json.loads(r.read())["access_token"]

    qs = f"from_date={from_iso}&to_date={to_iso}&include_test={'true' if include_test else 'false'}"
    dash_req = urllib.request.Request(
        f"http://127.0.0.1:8000/api/v1/dashboard/quality?{qs}",
        headers={"Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(dash_req) as r:
        return json.loads(r.read())


async def main() -> None:
    to = datetime.now(timezone.utc)
    fr = to - timedelta(days=30)
    from_iso = fr.strftime("%Y-%m-%dT%H:%M:%S")
    to_iso = to.strftime("%Y-%m-%dT%H:%M:%S")

    print(f"=== T5.2 Dashboard Verification ===")
    print(f"Period: {from_iso} -> {to_iso}")
    print(f"Database: tech_hardware_db (real data only)")

    # ── 1. Independent MongoDB queries ─────────────────────────────────
    client = AsyncIOMotorClient(settings.MONGODB_URI)
    db = client["tech_hardware_db"]

    msgs = db["messages"]
    gen = db["generated_contents"]
    ctx = db["context_builds"]
    doc_vers = db["document_versions"]

    base_match = {
        "role": "assistant",
        "created_at": {"$gte": fr, "$lte": to},
    }

    total_queries = await msgs.count_documents(base_match)
    active_users = len(await msgs.distinct("user_id", base_match))

    non_no_data_match = {**base_match, "outcome": {"$ne": "NO_DATA"}}
    non_no_data_total = await msgs.count_documents(non_no_data_match)
    cited_count = await msgs.count_documents(
        {**non_no_data_match, "citations.0": {"$exists": True}}
    )
    citation_rate_mongo = (
        round(cited_count / non_no_data_total, 4) if non_no_data_total else 0
    )

    feedback_total = await msgs.count_documents(
        {**base_match, "feedback": {"$exists": True, "$ne": None}}
    )
    up_count = await msgs.count_documents(
        {**base_match, "feedback.rating": "up"}
    )
    positive_rate_mongo = (
        round(up_count / feedback_total, 4) if feedback_total else 0
    )

    no_data_count = await msgs.count_documents({**base_match, "outcome": "NO_DATA"})
    corrected_count = await msgs.count_documents({**base_match, "outcome": "CORRECTED"})
    no_data_rate_mongo = round(no_data_count / total_queries, 4) if total_queries else 0
    corrected_rate_mongo = round(corrected_count / total_queries, 4) if total_queries else 0

    # Latency (OK + CORRECTED only)
    latency_pipeline = [
        {"$match": {**base_match, "outcome": {"$in": ["OK", "CORRECTED"]}}},
        {"$group": {"_id": None, "lats": {"$push": "$latency_ms"}}},
    ]
    rows = await msgs.aggregate(latency_pipeline).to_list(length=None)
    if rows:
        lats = sorted(l for l in rows[0]["lats"] if l is not None)
        n = len(lats)
        p50 = lats[int(n * 0.5)] if n else 0
        p95 = lats[min(int(n * 0.95), n - 1)] if n else 0
    else:
        p50 = p95 = 0

    # AI Edit
    total_contents = await gen.count_documents({"created_at": {"$gte": fr, "$lte": to}})
    edited_contents = await gen.count_documents(
        {"created_at": {"$gte": fr, "$lte": to}, "edited_at": {"$ne": None}}
    )
    edit_rate_mongo = (
        round(edited_contents / total_contents, 4) if total_contents else 0
    )

    by_type = {}
    async for row in gen.aggregate([
        {"$match": {"created_at": {"$gte": fr, "$lte": to}}},
        {
            "$group": {
                "_id": "$content_type",
                "total": {"$sum": 1},
                "edited": {"$sum": {"$cond": [{"$ne": ["$edited_at", None]}, 1, 0]}},
            }
        },
    ]):
        ct = row["_id"]
        tot = row["total"]
        ed = row["edited"]
        by_type[ct] = {
            "total": tot,
            "edited_count": ed,
            "edit_rate": round(ed / tot, 4) if tot else 0,
        }

    # ── 2. Dashboard response ──────────────────────────────────────────
    dash = await fetch_dashboard(from_iso, to_iso, include_test=False)

    # ── 3. Side-by-side comparison ─────────────────────────────────────
    print()
    print(f"{'Metric':<40} {'Dashboard':>12} {'MongoDB':>12} {'Match':>8}")
    print("-" * 76)

    def check(label: str, dash_v, mongo_v) -> bool:
        ok = dash_v == mongo_v
        print(f"{label:<40} {str(dash_v):>12} {str(mongo_v):>12} {'OK' if ok else 'MISMATCH':>8}")
        return ok

    all_ok = True
    all_ok &= check("usage.total_queries", dash["usage"]["total_queries"], total_queries)
    all_ok &= check("usage.active_users", dash["usage"]["active_users"], active_users)
    all_ok &= check("quality.citation_rate", dash["quality"]["citation_rate"], citation_rate_mongo)
    all_ok &= check(
        "quality.positive_feedback_rate",
        dash["quality"]["positive_feedback_rate"],
        positive_rate_mongo,
    )
    all_ok &= check("quality.no_data_rate", dash["quality"]["no_data_rate"], no_data_rate_mongo)
    all_ok &= check("quality.corrected_rate", dash["quality"]["corrected_rate"], corrected_rate_mongo)
    all_ok &= check("performance.latency_p50_ms", dash["performance"]["latency_p50_ms"], p50)
    all_ok &= check("performance.latency_p95_ms", dash["performance"]["latency_p95_ms"], p95)
    all_ok &= check("ai_edit.total_contents", dash["ai_edit"]["total_contents"], total_contents)
    all_ok &= check("ai_edit.edited_count", dash["ai_edit"]["edited_count"], edited_contents)
    all_ok &= check("ai_edit.edit_rate", dash["ai_edit"]["edit_rate"], edit_rate_mongo)

    print()
    print("=== AI Edit by content_type ===")
    for row in dash["ai_edit"]["by_content_type"]:
        ct = row["content_type"]
        m = by_type.get(ct, {"total": 0, "edited_count": 0, "edit_rate": 0})
        all_ok &= check(f"  {ct}.total", row["total"], m["total"])
        all_ok &= check(f"  {ct}.edited_count", row["edited_count"], m["edited_count"])
        all_ok &= check(f"  {ct}.edit_rate", row["edit_rate"], m["edit_rate"])

    print()
    print("=== Verdict ===")
    print("ALL MATCH" if all_ok else "MISMATCH FOUND")
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    asyncio.run(main())

"""NFR-01 Bước 1: phân nhóm nguội/nóng từ messages có ttft_ms.

0 LLM call. Read-only trên tech_hardware_db.

Quy ước "nguội/nóng":
- Sắp messages theo created_at.
- Với mỗi message i, khoảng cách = created_at[i] - created_at[i-1].
- NGUỘI: khoảng cách > 5 phút (300 000 ms), HOẶC là message đầu tiên.
- NÓNG:   khoảng cách <= 5 phút.

Sau đó so p50/p95 TTFT của hai nhóm.
"""
from __future__ import annotations

import statistics
import sys
from datetime import timedelta, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

import asyncio

from motor.motor_asyncio import AsyncIOMotorClient

from core.config import settings

COLD_THRESHOLD_MS = 5 * 60 * 1000  # 5 minutes between messages


def percentile(values: list[int], p: float) -> int:
    """Index-based percentile (matches dashboard_service.py definition).

    p50 -> idx = int(n * 0.50); p95 -> idx = min(int(n * 0.95), n-1).
    """
    if not values:
        return 0
    s = sorted(values)
    n = len(s)
    if p >= 1.0:
        return s[-1]
    idx = int(n * p)
    idx = min(idx, n - 1)
    return s[idx]


async def main() -> None:
    client = AsyncIOMotorClient(settings.EFFECTIVE_MONGODB_URI)
    db = client[settings.MONGODB_DATABASE]
    col = db["messages"]

    cursor = col.find(
        {"ttft_ms": {"$exists": True, "$ne": None}},
        {"_id": 1, "created_at": 1, "ttft_ms": 1, "is_synthetic": 1,
         "role": 1, "conversation_id": 1},
    ).sort("created_at", 1)

    rows: list[dict] = []
    async for r in cursor:
        ca = r.get("created_at")
        if ca is None:
            continue
        # motor returns BSON datetime; convert to ms epoch via timestamp()
        ms = int(ca.timestamp() * 1000)
        rows.append({
            "id": str(r["_id"]),
            "ts_ms": ms,
            "ttft_ms": int(r["ttft_ms"]),
            "gap_ms": 0,  # filled below
            "group": "?",
            "is_synthetic": bool(r.get("is_synthetic", False)),
            "role": r.get("role"),
        })

    print(f"DB={settings.MONGODB_DATABASE}")
    print(f"Total messages with ttft_ms: {len(rows)}")
    if not rows:
        return

    # groups
    prev_ts = None
    for r in rows:
        if prev_ts is None:
            r["gap_ms"] = None
            r["group"] = "COLD"  # first call is a cold start by definition
        else:
            gap = r["ts_ms"] - prev_ts
            r["gap_ms"] = gap
            r["group"] = "COLD" if gap > COLD_THRESHOLD_MS else "HOT"
        prev_ts = r["ts_ms"]

    cold_ttft = [r["ttft_ms"] for r in rows if r["group"] == "COLD"]
    hot_ttft = [r["ttft_ms"] for r in rows if r["group"] == "HOT"]

    def stats_for(name: str, values: list[int]) -> None:
        if not values:
            print(f"  {name}: n=0, no data")
            return
        s = sorted(values)
        n = len(s)
        p50 = percentile(values, 0.50)
        p95 = percentile(values, 0.95)
        mn, mx = s[0], s[-1]
        avg = int(statistics.mean(s))
        print(
            f"  {name}: n={n}, min={mn}, avg={avg}, p50={p50}, "
            f"p95={p95}, max={mx}"
        )

    print()
    print("=== Overall ===")
    stats_for("ALL       ", [r["ttft_ms"] for r in rows])
    print()
    print("=== By group (threshold = 5 min between messages) ===")
    stats_for("COLD (>5m)", cold_ttft)
    stats_for("HOT  (<=5m)", hot_ttft)

    # Show distribution of gaps and per-row inspection
    print()
    print("=== Per-row (sorted by created_at) ===")
    print(f"{'idx':>3}  {'group':<5}  {'gap_s':>8}  {'ttft_ms':>8}  id(12)")
    for i, r in enumerate(rows):
        gap_s = "  --    " if r["gap_ms"] is None else f"{r['gap_ms']/1000:8.1f}"
        print(f"{i:>3}  {r['group']:<5}  {gap_s}  {r['ttft_ms']:>8}  {r['id'][-12:]}")

    # Same breakdown, synthetic-only
    syn_rows = [r for r in rows if r["is_synthetic"]]
    print()
    print(f"Synthetic messages with ttft_ms: {len(syn_rows)}")
    if syn_rows:
        cold_syn = [r["ttft_ms"] for r in syn_rows if r["group"] == "COLD"]
        hot_syn = [r["ttft_ms"] for r in syn_rows if r["group"] == "HOT"]
        stats_for("SYNTH ALL ", [r["ttft_ms"] for r in syn_rows])
        stats_for("SYNTH COLD", cold_syn)
        stats_for("SYNTH HOT ", hot_syn)

    client.close()


if __name__ == "__main__":
    asyncio.run(main())

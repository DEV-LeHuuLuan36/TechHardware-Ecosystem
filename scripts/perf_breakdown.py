"""Find where build_latency_ms actually spends its budget."""
import asyncio
import os
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("MONGODB_DATABASE", "tech_hardware_perf")

from core.config import settings
from motor.motor_asyncio import AsyncIOMotorClient
from bson import ObjectId
from datetime import datetime

from core.database import connect_to_mongo, close_mongo_connection


async def main():
    from core.local_tokenizer import LocalLlamaTokenizer
    from services.knowledge_builder import knowledge_builder

    await connect_to_mongo()
    client = AsyncIOMotorClient(settings.MONGODB_URI)
    db = client[settings.MONGODB_DATABASE]

    # Wipe + seed one large Approved doc.
    for coll in ("documents", "document_versions", "knowledge_snapshots"):
        await db[coll].delete_many({})

    text = ("iPhone 18 Pro chip A19 Pro màn hình OLED 6.3 inch cổng USB-C "
            "sạc nhanh 45W MagSafe 25W. Kháng nước IP68. Pin 4500mAh. ") * 50
    text = text * 25  # ~50k chars
    print(f"seed doc: {len(text)} chars, {LocalLlamaTokenizer.count(text)} tokens")

    doc_id = ObjectId()
    now = datetime.utcnow()
    await db["documents"].insert_one({
        "_id": doc_id, "title": "iPhone 18 Pro", "file_type": "txt",
        "group_id": None, "created_at": now,
        "latest_version_no": 1, "latest_status": "Approved",
    })
    await db["document_versions"].insert_one({
        "_id": ObjectId(), "document_id": str(doc_id),
        "version_no": 1, "content_text": text,
        "token_count": LocalLlamaTokenizer.count(text),
        "status": "Approved", "created_by": "perf",
        "created_at": now, "approved_at": now, "approved_by": "perf",
    })
    await knowledge_builder.rebuild()

    from services.context_assembly.extractor import extract
    from services.context_assembly.collector import collect
    from services.context_assembly.budgeter import choose
    from services.context_assembly.dos_rag import chunk_all, score_segments
    from services.context_assembly.layout import compose
    from services.context_assembly.pinning import build_metadata

    # Mirror build_context but with explicit timing.
    timings = {}
    t_total = time.perf_counter()
    entities = extract("iPhone 18 Pro")
    snapshot = await knowledge_builder.get_latest()
    t = time.perf_counter()
    plan_in = await collect(snapshot=snapshot, entities=entities,
                            count_tokens=LocalLlamaTokenizer.count)
    timings["collect"] = (time.perf_counter() - t) * 1000
    t = time.perf_counter()
    chunks = chunk_all(plan_in.D)
    timings["chunk_all"] = (time.perf_counter() - t) * 1000
    t = time.perf_counter()
    chunks = score_segments(chunks, query="iPhone 18 Pro", count_tokens=LocalLlamaTokenizer.count)
    timings["score_segments"] = (time.perf_counter() - t) * 1000
    t = time.perf_counter()
    plan = choose(plan_in, B_eff=3500, count_tokens=LocalLlamaTokenizer.count,
                  query="iPhone 18 Pro")
    timings["choose"] = (time.perf_counter() - t) * 1000
    t = time.perf_counter()
    C, segs = compose(plan, query="iPhone 18 Pro")
    timings["compose"] = (time.perf_counter() - t) * 1000
    t = time.perf_counter()
    build = build_metadata(
        snapshot_version=plan.snapshot_version, mode=plan.mode,
        B_eff=plan.B_eff, C=C, C_tokens=LocalLlamaTokenizer.count(C),
        segments=segs, query="iPhone 18 Pro",
        F_size=plan.F_tokens, R_size=plan.R_tokens,
        P_size=plan.P_tokens, D_size=plan.D_tokens,
        build_latency_ms=0,
    )
    timings["build_metadata"] = (time.perf_counter() - t) * 1000

    timings["TOTAL"] = (time.perf_counter() - t_total) * 1000
    print(f"mode={plan.mode} segments={len(chunks)} tokens_used={build.tokens_used}")
    print("---")
    for k, v in sorted(timings.items(), key=lambda x: -x[1]):
        print(f"  {k:<22} {v:>8.1f} ms")
    print("---")

    # Also benchmark _layout_overhead_tokens in isolation.
    from services.context_assembly.budgeter import _layout_overhead_tokens
    t = time.perf_counter()
    _layout_overhead_tokens(
        snapshot_version=1, mode="DOS_RAG", B_eff=3500, query="iPhone 18 Pro",
        D_text_len=50000, R_text_len=0, P_text_len=0, F_text_len=0, n_D_segments=25,
    )
    overhead_ms = (time.perf_counter() - t) * 1000
    print(f"  _layout_overhead_tokens (standalone) {overhead_ms:>8.1f} ms")

    client.close()
    await close_mongo_connection()


asyncio.run(main())

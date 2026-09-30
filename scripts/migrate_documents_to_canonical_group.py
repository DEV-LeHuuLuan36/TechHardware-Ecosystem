"""Move every knowledge document under the slug 'knowledge' into the
single canonical group (slug 'hardware-sales-knowledge').

The legacy ingestion scripts wrote documents with
``group_id='knowledge'`` (a slug), but the matrix endpoint expects
the group's MongoDB ``_id``. After the single-domain rename the
gap surfaced: ``document_repo.get_by_group('hardware-sales-knowledge')``
returned 0 docs even though the documents exist.

We migrate them in-place. Idempotent: running again does nothing if
the docs are already pointed at the canonical group's ``_id``.
"""

import asyncio
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "backend"))
os.chdir(os.path.join(_HERE, "..", "backend"))

from motor.motor_asyncio import AsyncIOMotorClient
from core.config import settings


GROUP_SLUG = "hardware-sales-knowledge"


async def main() -> None:
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]

    grp = await db["knowledge_groups"].find_one({"slug": GROUP_SLUG})
    if not grp:
        print(f"[migrate] FAIL: no group with slug={GROUP_SLUG!r}")
        return
    group_id = str(grp["_id"])
    print(f"[migrate] target group _id={group_id}")

    cursor = db["documents"].find({"group_id": {"$ne": group_id}})
    moved = 0
    async for d in cursor:
        await db["documents"].update_one(
            {"_id": d["_id"]},
            {"$set": {"group_id": group_id}},
        )
        moved += 1

    print(f"[migrate] updated {moved} documents -> group_id={group_id}")
    total = await db["documents"].count_documents({"group_id": group_id})
    print(f"[migrate] total documents now in canonical group: {total}")
    client.close()


if __name__ == "__main__":
    asyncio.run(main())
"""Ensure the single knowledge group is named "Tech devices".

The master context K requires exactly one knowledge domain. Earlier
work named it "SME Sales & Computer Hardware Knowledge Base" which
leaked the Sales context onto every page that reads the group name
(including the Admin Knowledge Matrix page and the Quality Dashboard).

This script is idempotent: it scans ``knowledge_groups`` and renames
any group whose ``slug == 'hardware-sales-knowledge'`` to the new
name + display description. Other slugs are left alone so the script
is safe to re-run.
"""

import asyncio
import os
import sys

# Allow running from project root OR backend dir: ensure backend root
# is importable for ``core.config``.
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "backend"))
os.chdir(os.path.join(_HERE, "..", "backend"))

from motor.motor_asyncio import AsyncIOMotorClient
from core.config import settings


TARGET_SLUG = "hardware-sales-knowledge"
TARGET_NAME = "Tech devices"
TARGET_DESC = "Devices and accessories sold as finished consumer electronics."


async def main() -> None:
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]

    cursor = db["knowledge_groups"].find({"slug": TARGET_SLUG})
    found = 0
    async for g in cursor:
        await db["knowledge_groups"].update_one(
            {"_id": g["_id"]},
            {"$set": {"name": TARGET_NAME, "description": TARGET_DESC}},
        )
        found += 1

    print(f"[rename] matched slug={TARGET_SLUG!r}: {found}")
    print("[done] single-domain rename complete")
    client.close()


if __name__ == "__main__":
    asyncio.run(main())
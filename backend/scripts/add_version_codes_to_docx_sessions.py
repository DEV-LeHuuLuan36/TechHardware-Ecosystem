"""
Add version code (PB-YYYYMMDD-HHmmss-NNNN) to existing docx_sessions
that do not have one.

Usage:
    python -m scripts.add_version_codes_to_docx_sessions
Run once; idempotent after that.
"""
import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path

from zoneinfo import ZoneInfo

# Ensure backend package is importable
backend_root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(backend_root))

from core.database import connect_to_mongo, get_database


def _hcm_now() -> datetime:
    return datetime.now(ZoneInfo("Asia/Ho_Chi_Minh"))


def _generate_code(session_no: int, created_at: datetime) -> str:
    hcm = created_at.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("Asia/Ho_Chi_Minh"))
    date_str = hcm.strftime("%Y%m%d")
    time_str = hcm.strftime("%H%M%S")
    return f"PB-{date_str}-{time_str}-{session_no:04d}"


async def main() -> None:
    await connect_to_mongo()
    db = get_database()
    coll = db["docx_sessions"]

    updated = 0
    cursor = coll.find({"code": {"$exists": False}})
    async for doc in cursor:
        session_no = int(doc.get("session_no") or 0)
        created_at = doc.get("uploaded_at") or doc.get("created_at") or datetime.utcnow()
        code = _generate_code(session_no, created_at)
        await coll.update_one({"_id": doc["_id"]}, {"$set": {"code": code}})
        updated += 1
        print(f"  {doc['_id']} -> {code}")

    print(f"Done. Updated {updated} sessions.")


if __name__ == "__main__":
    asyncio.run(main())

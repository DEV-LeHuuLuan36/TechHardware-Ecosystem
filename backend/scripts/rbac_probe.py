"""Read-only probe of the users / docx_sessions collections.

Used to verify RBAC against the live database without mutating it.
Run: python -m scripts.rbac_probe
"""

from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")

from core.database import connect_to_mongo, get_database, close_mongo_connection  # noqa: E402


async def main() -> None:
    await connect_to_mongo()
    db = get_database()
    print("=== users ===")
    async for u in db["users"].find(
        {},
        {"username": 1, "role": 1, "is_active": 1, "manager_username": 1},
    ).sort("role", 1):
        print(
            f"  {u.get('username'):<24} role={u.get('role'):<15} "
            f"active={u.get('is_active')} manager={u.get('manager_username')}"
        )
    print("=== docx_sessions ===")
    async for s in db["docx_sessions"].find(
        {}, {"data": 0, "file_path": 0}
    ).sort("created_at", -1).limit(20):
        print(
            f"  {_sid(s)} no={s.get('session_no')} status={s.get('status'):<18} "
            f"by={s.get('uploaded_by')} ({s.get('uploaded_by_role')}) "
            f"reason={s.get('rejection_reason')!r}"
        )
    print("=== products with current_session_id ===")
    total = await db["products"].count_documents({})
    scoped = await db["products"].count_documents(
        {"current_session_id": {"$ne": None}}
    )
    print(f"  total={total} bound_to_session={scoped}")
    await close_mongo_connection()


def _sid(s: dict) -> str:
    return str(s.get("_id") or s.get("id") or "")


if __name__ == "__main__":
    asyncio.run(main())

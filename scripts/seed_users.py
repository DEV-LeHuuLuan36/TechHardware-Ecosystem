"""T5.3 — Seed the 4 demo RBAC users.

Cheatsheet says ``scripts/seed_data.py`` is enough, but that file only
wipes & reseeds the T2.1b catalog (categories + products + discount
policy). It does NOT create the 4 RBAC users required for
``POST /auth/login`` to succeed.

Until T2.1b landed the users were created by an earlier T1.1 step; this
script fills the gap so a fresh ``git clone`` can complete README §7a
without manual intervention.

Idempotency: re-running only resets ``$setOnInsert`` fields, never
overwrites an existing user's password hash.

Usage::

    cd backend
    python scripts/seed_users.py              # uses MONGODB_DATABASE
    MONGODB_DATABASE=ipksa_fresh_install python scripts/seed_users.py

The 4 demo accounts and their passwords are documented in
``docs/TAI_KHOAN.md`` (gitignored).
"""
from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime, timezone

# Mirror scripts/seed_data.py path bootstrap so this script can be
# invoked identically from project root or backend/.
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_HERE))           # project root
sys.path.insert(0, os.path.join(os.path.dirname(_HERE), "backend"))  # backend root

from motor.motor_asyncio import AsyncIOMotorClient
from passlib.context import CryptContext

from core.config import settings


# Plaintext passwords live in docs/TAI_KHOAN.md (gitignored). Mirrored
# here only because this verify script lives in scripts/ which is
# committed; passlib hashes on the seed side.

#: Public list of plaintext demo passwords. ``app.main.DEMO_SEED_PASSWORDS``
#: must contain the same set so the prod startup guard (bcrypt-verify)
#: can refuse to boot when any seeded account still uses one of these.
DEMO_PASSWORDS: tuple[str, ...] = (
    "Sales@2026",
    "ProdAdm@2026",
    "SalesMgr@2026",
    "SysAdm@2026",
)

DEMO_USERS = [
    {
        "username": "sales",
        "email": "sales@techhardware.com",
        "password": "Sales@2026",
        "full_name": "Sales Representative",
        "role": "SALES",
    },
    {
        "username": "product_admin",
        "email": "product_admin@techhardware.com",
        "password": "ProdAdm@2026",
        "full_name": "Product Administrator",
        "role": "PRODUCT_ADMIN",
    },
    {
        "username": "sales_manager",
        "email": "sales_manager@techhardware.com",
        "password": "SalesMgr@2026",
        "full_name": "Sales Manager",
        "role": "SALES_MANAGER",
    },
    {
        "username": "sysadmin",
        "email": "sysadmin@techhardware.com",
        "password": "SysAdm@2026",
        "full_name": "System Administrator",
        "role": "SYSTEM_ADMIN",
    },
]


# Use passlib's bcrypt directly to avoid pulling in core.security (which
# imports FastAPI dependencies at collection time).
_pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def main() -> None:
    if settings.ENV == "prod":
        raise RuntimeError(
            "scripts/seed_users.py refuses to run when ENV=prod: the demo "
            "passwords it inserts are hard-coded and would let the prod "
            "guard (app.main._verify_no_demo_passwords) refuse to start. "
            "Provision real users via POST /auth/register (and a SYSTEM_ADMIN "
            "promotion via POST /users/) instead."
        )
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    print(f"[users] target db = {settings.MONGODB_DATABASE}")

    inserted = 0
    updated = 0
    for u in DEMO_USERS:
        username = u["username"]
        password_hash = _pwd.hash(u["password"])
        result = await db["users"].update_one(
            {"username": username},
            {
                "$setOnInsert": {
                    "username": username,
                    "email": u["email"],
                    "full_name": u["full_name"],
                    "role": u["role"],
                    "is_active": True,
                    "hashed_password": password_hash,
                    "created_at": _now(),
                },
                "$set": {"updated_at": _now()},
            },
            upsert=True,
        )
        if result.upserted_id is not None:
            inserted += 1
            print(f"[users] + {username:<14} ({u['role']})")
        else:
            updated += 1
            print(f"[users] = {username:<14} (already exists, password hash kept)")

    total = await db["users"].count_documents({"role": {"$in": [
        "SALES", "PRODUCT_ADMIN", "SALES_MANAGER", "SYSTEM_ADMIN",
    ]}})
    print(f"[users] inserted={inserted}, untouched={updated}, "
          f"RBAC-users-in-db={total}")
    client.close()


if __name__ == "__main__":
    asyncio.run(main())

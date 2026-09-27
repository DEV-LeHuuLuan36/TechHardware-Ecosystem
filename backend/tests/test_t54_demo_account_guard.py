"""T5.4 — Demo account / startup guard.

The production build MUST refuse to start when any user still has
one of the four seed passwords from ``scripts/seed_users.py``.
The guard verifies with ``bcrypt.verify`` (constant-time) rather
than comparing hashes directly — bcrypt salts each hash so the
same password yields a different hash every time, so a string
compare would always fail to detect the leak.

Coverage:

* ``_verify_no_demo_passwords`` exists and is importable.
* When ``ENV=prod`` and any user still uses a seed password, the
  guard must raise ``RuntimeError`` whose message lists the
  offending username(s).
* When ``ENV=dev`` (or no DB), the guard is a no-op.
* ``DEMO_SEED_PASSWORDS`` matches the four accounts seeded by
  ``scripts/seed_users.py`` so a future drift between the seed
  script and the guard trips a test.
"""
from __future__ import annotations

import os

import pytest


def test_demo_seed_passwords_matches_seed_users_script():
    """The guard and the seed script MUST agree on the four passwords.

    Drift between the two is a real-world failure mode (a developer
    rotates a demo password in one place but forgets the other) and
    would silently let a default password reach production.
    """
    import app.main as m
    from scripts.seed_users import DEMO_PASSWORDS  # type: ignore

    assert set(m.DEMO_SEED_PASSWORDS) == set(DEMO_PASSWORDS), (
        "demo passwords in app.main.DEMO_SEED_PASSWORDS and "
        "scripts.seed_users.DEMO_PASSWORDS drifted. Update both in the "
        "same commit so the prod guard stays effective."
    )


@pytest.mark.asyncio
async def test_verify_no_demo_passwords_no_db_is_noop(monkeypatch):
    """Without a DB the guard must skip silently (test fixture).

    The conftest session-scoped fixture connects Mongo on the first
    test that needs it, so a real DB handle may already be cached on
    ``core.database.db_instance`` when this test runs. We patch the
    handle to ``None`` so we exercise the "no DB at startup" path
    the guard takes in unit tests / minimal apps.
    """
    import app.main as m
    from core import database as db_mod

    original_db = db_mod.db_instance.db
    db_mod.db_instance.db = None
    try:
        rc = await m._verify_no_demo_passwords()
        assert rc is None
    finally:
        db_mod.db_instance.db = original_db


@pytest.mark.asyncio
async def test_verify_no_demo_passwords_passes_when_seeded(db, monkeypatch):
    """End-to-end: after seeding with hashed demo passwords, the guard
    in ENV=prod MUST raise and list the offending user(s).

    We use the per-test Mongo client (``db`` fixture) so the guard
    reads the same database the test seeded. We insert a synthetic
    user whose ``hashed_password`` is a real bcrypt hash of one of
    the demo passwords so the guard flags exactly that user.
    """
    from passlib.context import CryptContext

    from app.main import DEMO_SEED_PASSWORDS

    pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")
    flagged_user = f"__t54_test_{os.getpid()}__"
    flagged_pw = DEMO_SEED_PASSWORDS[3]  # SysAdm@2026

    # Patch the global Mongo singleton the guard uses.
    from core import database as db_mod
    original_db = db_mod.db_instance.db
    db_mod.db_instance.db = db

    try:
        await db["users"].delete_many({"username": flagged_user})
        await db["users"].insert_one(
            {
                "username": flagged_user,
                "hashed_password": pwd.hash(flagged_pw),
                "role": "SYSTEM_ADMIN",
            }
        )
        from app.main import _verify_no_demo_passwords
        from core.config import settings
        original_env = settings.ENV
        monkeypatch.setattr(settings, "ENV", "prod")
        try:
            with pytest.raises(RuntimeError) as exc_info:
                await _verify_no_demo_passwords()
            msg = str(exc_info.value)
            assert flagged_user in msg, (
                f"Expected guard message to list {flagged_user!r}; got: {msg!r}"
            )
            assert "ENV=prod refuses to start" in msg
        finally:
            monkeypatch.setattr(settings, "ENV", original_env)
            await db["users"].delete_many({"username": flagged_user})
    finally:
        db_mod.db_instance.db = original_db


@pytest.mark.asyncio
async def test_verify_no_demo_passwords_passes_when_clean(db, monkeypatch):
    """With every demo password rotated to a non-default value the
    guard must not raise. We patch the bcrypt verify to return False
    for every demo password so the test does not depend on the
    actual seeded hash values."""
    from unittest.mock import patch

    from app.main import _verify_no_demo_passwords
    from core.config import settings
    from core import database as db_mod

    original_db = db_mod.db_instance.db
    db_mod.db_instance.db = db

    original_env = settings.ENV
    monkeypatch.setattr(settings, "ENV", "prod")
    try:
        with patch("passlib.context.CryptContext.verify", return_value=False):
            rc = await _verify_no_demo_passwords()
            assert rc is None
    finally:
        monkeypatch.setattr(settings, "ENV", original_env)
        db_mod.db_instance.db = original_db


@pytest.mark.asyncio
async def test_verify_no_demo_passwords_flags_legacy_admin123(db, monkeypatch):
    """T5.4 — A user whose password is the legacy ``admin123`` MUST
    also be flagged in ENV=prod. The legacy default is not part of
    the four demo seed passwords but lives in
    :data:`app.main.LEGACY_DEFAULT_PASSWORDS` so an operator who
    restores the pre-T1.1 ``admin/admin123`` account from a backup
    cannot slip it into production.
    """
    from passlib.context import CryptContext

    from app.main import LEGACY_DEFAULT_PASSWORDS, _verify_no_demo_passwords
    from core.config import settings
    from core import database as db_mod

    pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")
    flagged_user = f"__t54_legacy_{os.getpid()}__"
    flagged_pw = LEGACY_DEFAULT_PASSWORDS[0]
    assert flagged_pw == "admin123", (
        "Sanity check: this test is here to guard admin123. If the "
        "legacy list changes, add a parallel test for the new entry."
    )

    original_db = db_mod.db_instance.db
    db_mod.db_instance.db = db
    original_env = settings.ENV
    monkeypatch.setattr(settings, "ENV", "prod")
    try:
        await db["users"].delete_many({"username": flagged_user})
        await db["users"].insert_one(
            {
                "username": flagged_user,
                "hashed_password": pwd.hash(flagged_pw),
                "role": "SYSTEM_ADMIN",
            }
        )
        with pytest.raises(RuntimeError) as exc_info:
            await _verify_no_demo_passwords()
        msg = str(exc_info.value)
        assert flagged_user in msg
        assert "ENV=prod refuses to start" in msg
    finally:
        monkeypatch.setattr(settings, "ENV", original_env)
        await db["users"].delete_many({"username": flagged_user})
        db_mod.db_instance.db = original_db

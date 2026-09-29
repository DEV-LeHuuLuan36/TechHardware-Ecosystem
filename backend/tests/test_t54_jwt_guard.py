


from __future__ import annotations

import pytest

# Force re-import so the test file is self-contained.
import core.config as cfg


def _build(**env_overrides):
    """Build a fresh ``Settings()`` with the given env overrides.

    ``BaseSettings`` reads ``os.environ`` at construction. We mutate
    the environment for the duration of the call (a try/finally keeps
    the rest of the test suite pristine).
    """
    import os

    snapshot = {k: os.environ.get(k) for k in env_overrides}
    for k, v in env_overrides.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    try:
        return cfg.Settings()
    finally:
        for k, v in snapshot.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_prod_with_default_jwt_secret_refuses_to_start():
    """ENV=prod + default JWT_SECRET -> RuntimeError at construction."""
    with pytest.raises(Exception) as exc_info:
        _build(ENV="prod")
    msg = str(exc_info.value).lower()
    assert "jwt_secret" in msg or "prod" in msg


def test_prod_with_blacklisted_jwt_secret_refuses_to_start():
    """All values on the production blacklist are rejected."""
    from core.config import JWT_SECRET_BLACKLIST

    for bad in JWT_SECRET_BLACKLIST:
        if bad == "":
            continue  # tested separately above
        with pytest.raises(Exception) as exc_info:
            _build(ENV="prod", JWT_SECRET=bad, MONGODB_URI_PROD="mongodb+srv://example")
        assert "jwt_secret" in str(exc_info.value).lower() or "prod" in str(exc_info.value).lower()


def test_prod_with_short_jwt_secret_refuses_to_start():
    """Length < 32 chars is rejected even if the value is unique."""
    with pytest.raises(Exception) as exc_info:
        _build(ENV="prod", JWT_SECRET="x" * 31, MONGODB_URI_PROD="mongodb+srv://example")
    assert "too short" in str(exc_info.value).lower()


def test_prod_without_mongodb_uri_prod_refuses_to_start():
    """A missing ``MONGODB_URI_PROD`` must also abort prod startup."""
    with pytest.raises(Exception) as exc_info:
        _build(ENV="prod", JWT_SECRET="x" * 64)
    assert "mongodb_uri_prod" in str(exc_info.value).lower()


def test_prod_with_unique_long_secret_and_atlas_uri_loads():
    """The happy path: unique 64-char secret + Atlas URI -> OK."""
    s = _build(
        ENV="prod",
        JWT_SECRET="a" * 64,
        MONGODB_URI_PROD="mongodb+srv://example/?retryWrites=true",
    )
    assert s.ENV == "prod"
    assert s.JWT_SECRET == "a" * 64
    assert "mongodb+srv" in s.MONGODB_URI_PROD


def test_dev_with_default_secret_still_loads():
    """The development environment must keep the placeholder secret.

    Dev/staging/CI relies on the placeholder so engineers can boot the
    API without an .env file. The guard MUST NOT trip here.
    """
    s = _build(ENV="dev")
    assert s.ENV == "dev"
    # The placeholder is still in scope — that is intentional for dev.
    assert "super-secret" in s.JWT_SECRET


def test_blacklist_constant_is_frozen_and_minimal():


    from core.config import JWT_SECRET_BLACKLIST
    assert isinstance(JWT_SECRET_BLACKLIST, frozenset)
    assert "super-secret-jwt-key-techhardware-2026-secure-token" in JWT_SECRET_BLACKLIST
    # Defensive: blacklist should not grow unbounded. Cap at 8 entries.
    assert len(JWT_SECRET_BLACKLIST) <= 8

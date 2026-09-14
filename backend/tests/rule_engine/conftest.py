"""Local conftest for the rule_engine unit tests.

The root ``tests/conftest.py`` declares a session-scoped autouse
fixture (``_seed_demo_users``) that conflicts with the pytest-asyncio
defaults configured in this project's pytest.ini. That conflict is a
pre-existing infrastructure problem not in scope for T2.1.

We override ``_seed_demo_users`` here as a function-scoped no-op so the
pure unit tests in this directory can run without touching MongoDB.
The DB-backed tests (``test_br05_discontinued_excluded.py`` and
``test_pc_builder_compat_regression.py``) connect on-demand using
their own motor client, so they do not need this fixture either.
"""
from __future__ import annotations

import os

# Match the root tests/conftest.py: tighten Ollama HTTP timeout so any
# AI-touching test that happens to land here fails fast.
os.environ.setdefault("OLLAMA_HTTP_TIMEOUT", "5")

import pytest


@pytest.fixture(autouse=True)
def _seed_demo_users():  # type: ignore[no-redef]
    """Function-scoped override of the parent session-scoped fixture.

    The pure unit tests under ``tests/rule_engine/`` don't need any
    DB seeding. The DB tests connect to ``tech_hardware_db`` themselves.
    """
    yield

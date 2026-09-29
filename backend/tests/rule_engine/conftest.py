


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

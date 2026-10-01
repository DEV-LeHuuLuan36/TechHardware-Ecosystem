"""Isolated test directory for the abbreviation-aware search engine.

This conftest overrides the autouse fixtures from the parent
``tests/conftest.py`` so the search-engine unit tests run WITHOUT a
live MongoDB / Ollama. The tests stub their own repository.
"""

# Override the parent conftest's autouse fixtures to no-ops. Pytest
# applies the closest conftest first, so re-defining the fixture
# here with the same name shadows the parent autouse fixture for
# any test in this directory.
import pytest


@pytest.fixture(autouse=True)
def _isolate_test_database():
    """Skip the Mongo wipe — this test directory uses stubs."""
    yield


@pytest.fixture(autouse=True)
def _seed_demo_users():
    yield


@pytest.fixture(autouse=True)
def _seed_catalog():
    yield


@pytest.fixture(autouse=True)
def _reset_rate_limiters():
    yield


@pytest.fixture(autouse=True)
def _reset_assistant_queue():
    yield

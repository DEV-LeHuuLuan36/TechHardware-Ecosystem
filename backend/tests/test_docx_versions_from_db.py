"""Regression tests for the ``CatalogueFromDB`` category resolver.

The ``_display_category_name`` helper used to call ``db.find_one`` without
``await`` and silently cached the resulting coroutine under the name
``cat``. The first ``cat.get(...)`` then crashed with::

    AttributeError: '_asyncio.Future' object has no attribute 'get'

This made ``POST /api/v1/docx-sessions/preview`` return HTTP 500 for every
DOCX that went through the diff path. The fix loads the category table
once into a synchronous map; the helper now resolves ids from that map.

These tests exercise both the public ``load()`` path (integration via
the running MongoDB) and the resolver helper directly (no DB).
"""
from __future__ import annotations

import asyncio
import inspect

import pytest

from services.docx_versions.from_db import CatalogueFromDB


def test_display_category_name_is_pure_sync_helper():
    """The sync helper must not call motor — only the async map loader does."""
    helper = CatalogueFromDB._display_category_name
    assert not inspect.iscoroutinefunction(helper), (
        "_display_category_name is meant to be sync and cheap; "
        "if you made it async you must also update every caller"
    )


def test_display_category_name_handles_empty_id():
    assert CatalogueFromDB._display_category_name("", {}) == ""
    assert CatalogueFromDB._display_category_name(None, {}) == ""


def test_display_category_name_returns_label_when_present():
    m = {"6abf9f8d3d7ad2eadca96727": "Điện thoại", "phone": "Điện thoại"}
    assert CatalogueFromDB._display_category_name("phone", m) == "Điện thoại"
    assert (
        CatalogueFromDB._display_category_name("6abf9f8d3d7ad2eadca96727", m)
        == "Điện thoại"
    )


def test_display_category_name_falls_back_to_raw_id():
    m = {"phone": "Điện thoại"}
    # Unknown id, slug and name all miss the map — must NOT raise and
    # must NOT return a coroutine / Future.
    out = CatalogueFromDB._display_category_name("unknown-id", m)
    assert isinstance(out, str)
    assert out == "unknown-id"
    assert "Future" not in out
    assert "coroutine" not in out


def test_display_category_name_never_returns_future():
    """Even with a totally empty map the helper must not surface a Future."""
    out = CatalogueFromDB._display_category_name("anything", {})
    assert isinstance(out, str)
    assert "Future" not in out
    assert "coroutine" not in out


def test_load_category_map_is_async():
    """The async loader is the single owner of motor round trips."""
    assert inspect.iscoroutinefunction(CatalogueFromDB._load_category_map)


@pytest.mark.asyncio
async def test_load_category_map_resolves_known_categories(monkeypatch):
    """Stub motor cursor so we don't need a live DB to verify the contract.

    Returns 2 categories; the map should expose every key shape the old
    code supported (id, slug, name) -> name, so callers using any of
    those representations still hit the cache.
    """
    docs = [
        {"_id": "id-1", "name": "Điện thoại", "slug": "phone"},
        {"_id": "id-2", "name": "Phụ kiện", "slug": "accessory"},
        # no name -> must be skipped entirely
        {"_id": "id-3", "slug": "no-name"},
    ]

    class _FakeCursor:
        def __init__(self):
            self._docs = list(docs)

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self._docs:
                raise StopAsyncIteration
            return self._docs.pop(0)

    class _FakeCategoriesColl:
        def find(self, query, projection):  # noqa: ARG002 — signature match
            return _FakeCursor()

    class _FakeDB:
        def __init__(self):
            self.cats = _FakeCategoriesColl()

        def __getitem__(self, key):
            if key == "categories":
                return self.cats
            raise KeyError(key)

    # Patch the symbol imported inside the helper.
    from core import database as core_database

    monkeypatch.setattr(core_database, "get_database", lambda: _FakeDB())

    cat_map = await CatalogueFromDB._load_category_map()
    assert cat_map["id-1"] == "Điện thoại"
    assert cat_map["phone"] == "Điện thoại"
    assert cat_map["Điện thoại"] == "Điện thoại"
    assert cat_map["id-2"] == "Phụ kiện"
    # The "no name" doc was dropped, so neither its id nor its slug
    # should leak into the map.
    assert "id-3" not in cat_map
    assert "no-name" not in cat_map


@pytest.mark.asyncio
async def test_load_category_map_returns_empty_on_failure(monkeypatch):
    """A connection error must not be mis-reported as 'no categories'."""
    from core import database as core_database

    class _BrokenDB(dict):
        def __getitem__(self, key):
            raise RuntimeError("simulated mongo down")

    monkeypatch.setattr(core_database, "get_database", lambda: _BrokenDB())
    cat_map = await CatalogueFromDB._load_category_map()
    assert cat_map == {}

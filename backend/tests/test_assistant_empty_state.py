"""Regression tests for the empty-state product-count fix.

The Sales Portal Assistant page used to show
"Chưa có sản phẩm trong kho tri thức" even when the current
catalogue had 50 products. The root cause was a field-name mismatch
in ``assistant_suggestions.py``: the suggestion engine was reading
``snap.get("session_id")`` while the snapshot writer stores
``docx_session_id``. With no session anchor, ``_eligible_product_names``
returned ``[]`` and no template could be grounded, so the response was
an empty list and the FE painted the "no products" hint.

These tests run pure: they monkey-patch ``get_database`` the same
way ``test_assistant_suggestions_ranking.py`` does, so no real Mongo
is required.
"""

from __future__ import annotations

import asyncio
import importlib
import sys
import types
from typing import Any, Dict, List


import pytest


@pytest.fixture
def sug(monkeypatch):
    fake_db = _FakeDB()
    fake_module = types.ModuleType("core.database")
    fake_module.get_database = lambda: fake_db
    sys.modules["core.database"] = fake_module
    if "services.assistant_suggestions" in sys.modules:
        del sys.modules["services.assistant_suggestions"]
    mod = importlib.import_module("services.assistant_suggestions")
    return mod, fake_db


class _FakeCursor:
    def __init__(self, docs):
        self._docs = docs

    def limit(self, n):
        return self

    def sort(self, *a, **k):
        return self

    def __aiter__(self):
        async def gen():
            for d in self._docs:
                yield d
        return gen()


class _FakeDB:
    def __init__(self):
        self.products: List[Dict[str, Any]] = []
        self.snapshots: List[Dict[str, Any]] = []
        self.combos: List[Dict[str, Any]] = []

    def __getitem__(self, name):
        if name == "products":
            return _ProductsView(self)
        if name == "knowledge_snapshots":
            return _SnapshotsView(self)
        if name == "combo_rules":
            return _CombosView(self)
        if name == "assistant_messages":
            return _FakeCursor([])
        raise KeyError(name)


class _ProductsView:
    def __init__(self, db):
        self.db = db

    def find(self, *args, **kwargs):
        # Filter products that match the same shape the engine
        # would query for.  The engine filters again inside
        # ``build_suggestions``; this stub just hands over every
        # product row.
        return _FakeCursor(self.db.products)

    def count_documents(self, query, *args, **kwargs):
        return _Awaitable(len(self.db.products))


class _SnapshotsView:
    def __init__(self, db):
        self.db = db

    def find_one(self, *args, **kwargs):
        if self.db.snapshots:
            return _Awaitable(self.db.snapshots[0])
        return _Awaitable({"snapshot_version": 1, "docx_session_id": "sess1"})


class _CombosView:
    def __init__(self, db):
        self.db = db

    def find(self, *args, **kwargs):
        return _FakeCursor(self.db.combos)


class _Awaitable:
    def __init__(self, v):
        self._v = v

    def __await__(self):
        async def gen():
            return self._v

        return gen().__await__()


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _make_product(pid: str, name: str, *, category: str = "phone", brand: str = "Apple") -> Dict[str, Any]:
    return {
        "_id": pid,
        "name": name,
        "brand": brand,
        "category": category,
        "category_id": category,
        "status": "Active",
        "current_session_id": "sess1",
    }


def test_snapshot_with_docx_session_id_anchors_templates(sug):
    """The pre-fix bug: snapshot row only had docx_session_id, so the
    suggestion engine could not find any product and returned no
    templates. With the fix, the templates render grounded names."""
    mod, db = sug
    db.snapshots = [{
        "snapshot_version": 1,
        # Only the new key exists; legacy keys are absent.
        "docx_session_id": "sess1",
    }]
    db.products = [
        _make_product("p1", "iPhone 18 Pro", category="phone", brand="Apple"),
        _make_product("p2", "AirPods Pro 3", category="accessory", brand="Apple"),
    ]
    out = _run(mod.build_suggestions(
        snapshot_version=1, mode="qa", limit=3, user_id="u1",
    ))
    assert len(out["suggestions"]) == 3
    assert out["current_product_count"] == 2
    text_blob = " ".join(s["text"] for s in out["suggestions"])
    assert "iPhone 18 Pro" in text_blob
    assert "AirPods Pro 3" in text_blob


def test_current_product_count_reported_even_when_pool_empty(sug):
    """When the catalogue is genuinely empty, the API must still
    surface ``current_product_count=0`` so the FE can decide which
    empty-state message to render."""
    mod, db = sug
    db.snapshots = [{"snapshot_version": 1, "docx_session_id": "sess1"}]
    db.products = []
    out = _run(mod.build_suggestions(
        snapshot_version=1, mode="qa", limit=3, user_id="u1",
    ))
    assert out["suggestions"] == []
    assert out["current_product_count"] == 0


def test_current_product_count_when_catalogue_has_rows_but_no_templates(sug):
    """Even with products in scope, the templates can be empty if no
    phone+accessory combination exists. The count must still be
    truthful so the FE does not show "Chưa có sản phẩm"."""
    mod, db = sug
    db.snapshots = [{"snapshot_version": 1, "docx_session_id": "sess1"}]
    # Three cables: no phone => templates that require a phone will
    # be skipped, but ``current_product_count`` is still 3.
    db.products = [
        _make_product("c1", "USB-C Cable 1m", category="cable"),
        _make_product("c2", "USB-C Cable 2m", category="cable"),
        _make_product("c3", "Lightning Cable 1m", category="cable"),
    ]
    out = _run(mod.build_suggestions(
        snapshot_version=1, mode="qa", limit=3, user_id="u1",
    ))
    assert out["current_product_count"] == 3


def test_snapshot_session_id_legacy_key_still_works(sug):
    """Snapshots written before the rename used ``session_id``. The
    fix must keep reading them so the engine does not silently break
    for older deployments."""
    mod, db = sug
    db.snapshots = [{
        "snapshot_version": 2,
        "session_id": "sess1",  # legacy key
    }]
    db.products = [
        _make_product("p1", "iPhone 18 Pro", category="phone", brand="Apple"),
        _make_product("p2", "AirPods Pro 3", category="accessory", brand="Apple"),
    ]
    out = _run(mod.build_suggestions(
        snapshot_version=2, mode="qa", limit=3, user_id="u1",
    ))
    assert len(out["suggestions"]) == 3
    assert "iPhone 18 Pro" in " ".join(s["text"] for s in out["suggestions"])
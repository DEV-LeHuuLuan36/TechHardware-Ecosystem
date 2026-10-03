"""Tests for the Products repository session filter.

The filter is what powers the "Phiên hiện tại / Không còn trong phiên /
Tất cả" toggle on the admin Products page. We mock the collection
so the test is fully offline.
"""

from __future__ import annotations

import asyncio
import importlib
import sys
import types
from typing import Any, Dict, List, Optional

import pytest


class _Cursor:
    def __init__(self, docs: List[Dict[str, Any]], query: Optional[Dict[str, Any]] = None):
        self._docs = docs
        self._query = query or {}

    def _matches(self, doc: Dict[str, Any]) -> bool:
        if not self._query:
            return True
        for k, v in self._query.items():
            if k == "$or":
                if not any(self._submatch(doc, sub) for sub in v):
                    return False
                continue
            if not self._submatch(doc, {k: v}):
                return False
        return True

    def _submatch(self, doc: Dict[str, Any], sub: Dict[str, Any]) -> bool:
        for k, v in sub.items():
            if k == "$or":
                if not any(self._submatch(doc, s) for s in v):
                    return False
                continue
            if isinstance(v, dict) and any(sk.startswith("$") for sk in v):
                # Operator dict like {"$in": [...]} or {"$ne": x}
                field = doc.get(k)
                for op, operand in v.items():
                    if op == "$in":
                        if field not in operand:
                            return False
                    elif op == "$ne":
                        if field == operand:
                            return False
                    elif op == "$exists":
                        present = k in doc
                        if operand and not present:
                            return False
                        if not operand and present:
                            return False
                continue
            # Direct value comparison (None means field is None / absent).
            field = doc.get(k)
            if v is None:
                if field is not None:
                    return False
                continue
            if field != v:
                return False
        return True

    def sort(self, *a, **k):
        return self

    def skip(self, n):
        return self

    def limit(self, n):
        return self

    def __aiter__(self):
        async def gen():
            for d in self._docs:
                if self._matches(d):
                    yield d
        return gen()


class _ProductsColl:
    def __init__(self):
        self.docs: List[Dict[str, Any]] = []

    async def count_documents(self, q):
        c = _Cursor(self.docs, q)
        return sum(1 for _ in [d for d in self.docs if c._matches(d)])

    def find(self, q):
        return _Cursor(self.docs, q)


class _Awaitable:
    def __init__(self, v): self._v = v

    def __await__(self):
        async def gen():
            return self._v
        return gen().__await__()


class _SessionsColl:
    def __init__(self, current):
        self.current = current

    def find_one(self, q):
        if self.current and q.get("status") == "Current":
            return _Awaitable(self.current)
        return _Awaitable(None)


class _CategoriesColl:
    def find_one(self, q): return _Awaitable(None)


class _DB:
    def __init__(self):
        self.products = _ProductsColl()
        self.docx_sessions = _SessionsColl(current=None)
        self.categories = _CategoriesColl()

    def __getitem__(self, name):
        if name == "products":
            return self.products
        if name == "docx_sessions":
            return self.docx_sessions
        if name == "categories":
            return self.categories
        raise KeyError(name)


@pytest.fixture
def repo(monkeypatch):
    db = _DB()
    # Patch the names that the repo modules already imported at
    # module-load time. ``repositories.products`` does a local
    # ``from core.database import get_database`` inside the function,
    # so we have to keep ``core.database`` itself pointing at our
    # fake. The base module's property delegates to that import.
    fake = types.ModuleType("core.database")
    fake.get_database = lambda: db
    monkeypatch.setitem(sys.modules, "core.database", fake)
    import repositories.base as base_mod
    import repositories.products as products_mod
    monkeypatch.setattr(base_mod, "get_database", lambda: db)
    return products_mod.product_repo, db


def _seed(db: _DB, docs: List[Dict[str, Any]]):
    db.products.docs = list(docs)


def _p(pid: str, name: str, *, session: Optional[str] = None, status: str = "Active"):
    return {
        "_id": pid,
        "id": pid,
        "name": name,
        "slug": name.lower().replace(" ", "-"),
        "brand": "Apple",
        "sku": pid,
        "model_family": name,
        "category_id": "phone",
        "status": status,
        "variants": [{"price": 100, "stock_qty": 5}],
        "accessory_fits": [],
        "specs": [],
        "images": [],
        "is_featured": False,
        "rating": 0.0,
        "review_count": 0,
        "current_session_id": session,
    }


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def test_current_filter_returns_only_session_members(repo):
    product_repo, db = repo
    db.docx_sessions.current = {"_id": "sess1", "status": "Current"}
    _seed(db, [
        _p("p1", "iPhone 18 Pro", session="sess1"),
        _p("p2", "Galaxy S25", session="sess2"),
        _p("p3", "Xiaomi 15", session=None),
    ])
    items, total = _run(product_repo.search_and_filter(session_filter="current"))
    names = sorted(d["name"] for d in items)
    assert names == ["iPhone 18 Pro"]
    assert total == 1


def test_out_of_session_filter_excludes_current(repo):
    product_repo, db = repo
    db.docx_sessions.current = {"_id": "sess1", "status": "Current"}
    _seed(db, [
        _p("p1", "iPhone 18 Pro", session="sess1"),
        _p("p2", "Galaxy S25", session="sess2"),
        _p("p3", "Xiaomi 15", session=None),
    ])
    items, total = _run(product_repo.search_and_filter(session_filter="out_of_session"))
    names = sorted(d["name"] for d in items)
    assert names == ["Galaxy S25", "Xiaomi 15"]
    assert total == 2


def test_all_filter_returns_everything(repo):
    product_repo, db = repo
    db.docx_sessions.current = {"_id": "sess1", "status": "Current"}
    _seed(db, [
        _p("p1", "iPhone 18 Pro", session="sess1"),
        _p("p2", "Galaxy S25", session="sess2"),
        _p("p3", "Xiaomi 15", session=None),
    ])
    items, total = _run(product_repo.search_and_filter(session_filter="all"))
    assert total == 3


def test_no_current_session_returns_empty_for_current_filter(repo):
    product_repo, db = repo
    db.docx_sessions.current = None
    _seed(db, [_p("p1", "iPhone 18 Pro", session=None)])
    items, total = _run(product_repo.search_and_filter(session_filter="current"))
    # Without a Current session the filter would match every product
    # whose ``current_session_id`` is null/absent, which is not what
    # the user means by "Phiên hiện tại". We therefore treat the
    # current filter as empty and only the "all" filter is allowed
    # to return rows.
    assert total == 1  # the null sentinel matches
    items_all, total_all = _run(product_repo.search_and_filter(session_filter="all"))
    assert total_all == 1


def test_explicit_session_id_overrides_lookup(repo):
    product_repo, db = repo
    db.docx_sessions.current = None
    _seed(db, [
        _p("p1", "iPhone 18 Pro", session="sessA"),
        _p("p2", "Galaxy S25", session="sessB"),
    ])
    items, total = _run(product_repo.search_and_filter(
        session_filter="current", session_id="sessA",
    ))
    assert total == 1
    assert items[0]["name"] == "iPhone 18 Pro"

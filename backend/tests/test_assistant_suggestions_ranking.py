"""Deterministic tests for the ranked suggestions engine.

The tests are pure: they monkey-patch ``get_database`` so we can
exercise the ranking, the PII filter, the deduplication, and the
"different set on consecutive calls" property without needing
MongoDB.
"""

from __future__ import annotations

import asyncio
import importlib
import re
import sys
import types
from datetime import datetime, timedelta
from typing import Any, Dict, List

import pytest


@pytest.fixture
def sug(monkeypatch):
    """Import assistant_suggestions with a stubbed get_database."""

    fake_db = _FakeDB()
    fake_module = types.ModuleType("core.database")
    fake_module.get_database = lambda: fake_db
    sys.modules["core.database"] = fake_module

    # Ensure the service module picks up the stub.
    if "services.assistant_suggestions" in sys.modules:
        del sys.modules["services.assistant_suggestions"]
    mod = importlib.import_module("services.assistant_suggestions")
    # Build a real module object the import can find.
    sys.modules["services"].assistant_suggestions = mod
    return mod, fake_db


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


class _FakeCursor:
    def __init__(self, docs):
        self._docs = docs

    def limit(self, n):  # noqa: D401
        return self

    def sort(self, *a, **k):  # noqa: D401
        return self

    def __aiter__(self):
        async def gen():
            for d in self._docs:
                yield d
        return gen()


class _FakeAggCursor:
    def __init__(self, rows):
        self._rows = rows

    def __aiter__(self):
        async def gen():
            for r in self._rows:
                yield r
        return gen()


class _FakeDB:
    def __init__(self):
        self.products: List[Dict[str, Any]] = []
        self.snapshots: List[Dict[str, Any]] = []
        self.combos: List[Dict[str, Any]] = []
        self.log: List[Dict[str, Any]] = []  # raw rows in assistant_messages

    def __getitem__(self, name):
        if name == "products":
            return self
        if name == "knowledge_snapshots":
            return _SnapshotsView(self)
        if name == "combo_rules":
            return _CombosView(self)
        if name == "assistant_messages":
            return _LogView(self)
        raise KeyError(name)

    def find(self, *args, **kwargs):
        return _FakeCursor(self.products)

    def aggregate(self, *args, **kwargs):
        return _FakeAggCursor([])

    def count_documents(self, query, *args, **kwargs):
        return _Awaitable(len(self.products))


class _SnapshotsView:
    def __init__(self, db): self.db = db

    def find_one(self, *args, **kwargs):
        if self.db.snapshots:
            return _Awaitable(self.db.snapshots[0])
        return _Awaitable({"snapshot_version": 1, "docx_session_id": "sess1"})


class _Awaitable:
    def __init__(self, v): self._v = v

    def __await__(self):
        async def gen():
            return self._v
        return gen().__await__()


class _CombosView:
    def __init__(self, db): self.db = db
    def find(self, *args, **kwargs):
        return _FakeCursor(self.db.combos)


class _LogView:
    def __init__(self, db): self.db = db
    def aggregate(self, *args, **kwargs):
        # Replicate the shape of the real pipeline: lowercase, trim,
        # group by text + count.
        from collections import Counter
        c = Counter()
        for row in self.db.log:
            txt = (row.get("content") or "").strip().lower()
            txt = re.sub(r"\s+", " ", txt)
            c[txt] += 1
        rows = [{"_id": k, "n": v} for k, v in c.items() if k]
        return _FakeAggCursor(rows)


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def test_pii_filter_drops_phone_email_long_digits(sug):
    mod, _ = sug
    assert mod._looks_like_pii("Gọi 0901234567 báo giá") is True
    assert mod._looks_like_pii("liên hệ sales@techhardware.com") is True
    assert mod._looks_like_pii("mã đơn 1234567890") is True
    assert mod._looks_like_pii("Báo giá 20 chiếc iPhone 18 Pro?") is False


def test_log_query_drops_when_no_eligible_product(sug):
    mod, db = sug
    db.snapshots = [{"snapshot_version": 1, "docx_session_id": "sess1"}]
    db.products = [_make_product("p1", "iPhone 18 Pro")]
    db.log = [
        {"role": "user", "content": "Báo giá OPPO Find X8?", "created_at": datetime.utcnow()},
        {"role": "user", "content": "Báo giá 20 chiếc iPhone 18 Pro?", "created_at": datetime.utcnow()},
    ]
    out = _run(mod._log_pool(
        db,
        now=datetime.utcnow(),
        eligible_product_ids={"p1", "iPhone 18 Pro"},
        eligible_product_names=db.products,
    ))
    texts = [e["text"] for e in out]
    assert "báo giá 20 chiếc iphone 18 pro" in texts
    assert "báo giá oppo find x8" not in texts


def test_pii_query_dropped_from_log(sug):
    mod, db = sug
    db.snapshots = [{"snapshot_version": 1, "docx_session_id": "sess1"}]
    db.products = [_make_product("p1", "iPhone 18 Pro")]
    db.log = [
        {"role": "user", "content": "Báo giá iPhone 18 Pro gọi 0901234567", "created_at": datetime.utcnow()},
    ]
    out = _run(mod._log_pool(
        db,
        now=datetime.utcnow(),
        eligible_product_ids={"p1", "iPhone 18 Pro"},
        eligible_product_names=db.products,
    ))
    assert out == []


def test_templates_reference_in_session_products(sug):
    mod, db = sug
    db.products = [
        _make_product("p1", "iPhone 18 Pro", category="phone", brand="Apple"),
        _make_product("p2", "AirPods Pro 3", category="accessory", brand="Apple"),
    ]
    items = mod._template_pool(
        mode="qa",
        product_names=db.products,
        combos=[],
    )
    texts = " | ".join(e["text"] for e in items)
    assert "iPhone 18 Pro" in texts
    assert "AirPods Pro 3" in texts


def test_build_returns_exactly_three_unique_suggestions(sug):
    mod, db = sug
    db.snapshots = [{"snapshot_version": 1, "docx_session_id": "sess1"}]
    db.products = [
        _make_product("p1", "iPhone 18 Pro", category="phone", brand="Apple"),
        _make_product("p2", "AirPods Pro 3", category="accessory", brand="Apple"),
        _make_product("p3", "Apple Watch Ultra 2", category="watch", brand="Apple"),
    ]
    now = datetime.utcnow()
    db.log = []
    out = _run(mod.build_suggestions(
        snapshot_version=1, mode="qa", limit=3, user_id="u1", now=now,
    ))
    assert out["mode"] == "qa"
    assert len(out["suggestions"]) == 3
    # Each suggestion is a dict with text + weight.
    for s in out["suggestions"]:
        assert s["text"]
        assert s["weight"] >= 0


def test_consecutive_calls_return_different_sets(sug):
    mod, db = sug
    db.snapshots = [{"snapshot_version": 1, "docx_session_id": "sess1"}]
    db.products = [
        _make_product(f"p{i}", name, category=cat, brand="Apple")
        for i, (name, cat) in enumerate([
            ("iPhone 18 Pro", "phone"),
            ("iPhone 18 Plus", "phone"),
            ("MacBook Pro M5", "laptop"),
            ("AirPods Pro 3", "accessory"),
            ("Apple Watch Ultra 2", "watch"),
            ("iPad Pro M4", "tablet"),
            ("Magic Mouse", "accessory"),
            ("Magic Keyboard", "accessory"),
        ])
    ]
    now = datetime.utcnow()
    seen_sets = set()
    for i in range(5):
        out = _run(mod.build_suggestions(
            snapshot_version=1, mode="qa", limit=3,
            user_id="u1", now=now + timedelta(minutes=i),
        ))
        seen_sets.add(tuple(s["text"] for s in out["suggestions"]))
    # 5 consecutive calls should not all collapse to a single triple.
    assert len(seen_sets) >= 2


def test_out_of_snapshot_product_not_in_suggestions(sug):
    mod, db = sug
    db.snapshots = [{"snapshot_version": 1, "docx_session_id": "sess1"}]
    db.products = [
        _make_product("p1", "iPhone 18 Pro", category="phone"),
    ]
    now = datetime.utcnow()
    out = _run(mod.build_suggestions(
        snapshot_version=1, mode="qa", limit=3, user_id="u1", now=now,
    ))
    all_text = " ".join(s["text"] for s in out["suggestions"])
    assert "OPPO Find X8" not in all_text
    assert "Galaxy Buds 3" not in all_text
    assert "Sony WF-1000XM5" not in all_text
    assert "JBL T280 Pro" not in all_text

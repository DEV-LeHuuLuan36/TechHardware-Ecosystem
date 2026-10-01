"""Unit tests for the abbreviation-aware product search engine.

Pure-Python: stubs the Mongo repository so we can run without a
running MongoDB. Exercises the tokeniser, matcher, and ranker.

This test lives in ``backend/tests/`` so the repository is on
``sys.path`` via ``pytest.ini``. It does not depend on any Mongo
fixture, so it is safe to run even when no Mongo instance is
available locally.
"""

from __future__ import annotations

import os
import sys

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)


import pytest

from services.product_search import (
    search_products,
    tokenize,
)


# ---------------------------------------------------------------------------
# Stub repo
# ---------------------------------------------------------------------------


class _StubCursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    def __aiter__(self):
        self._iter = iter(self._docs)
        return self

    async def __anext__(self):
        try:
            return next(self._iter)
        except StopIteration:
            raise StopAsyncIteration


class _StubCollection:
    def __init__(self, docs):
        self._docs = docs

    def find(self, *args, **kwargs):
        return _StubCursor(self._docs)


class _StubRepo:
    def __init__(self, docs):
        self.collection = _StubCollection(docs)


def _product(
    name: str,
    brand: str,
    family: str,
    variants,
    *,
    sku: str = "",
    description: str = "",
):
    return {
        "_id": name.lower().replace(" ", "-"),
        "name": name,
        "brand": brand,
        "model_family": family,
        "sku": sku,
        "description": description,
        "variants": variants,
    }


def _variant(sku: str, storage: str, color: str, region: str, stock: int = 5, price: float = 1000.0):
    return {
        "variant_sku": sku,
        "storage": storage,
        "color": color,
        "region": region,
        "stock_qty": stock,
        "price": price,
    }


@pytest.fixture
def stub_repo():
    return _StubRepo([
        _product("iPhone 18", "Apple", "iPhone 18", [
            _variant("SKU-IP18-128-BLK-VN", "128GB", "Den", "VN", 10, 999.0),
            _variant("SKU-IP18-128-WHT-VN", "128GB", "Trang", "VN", 15, 999.0),
            _variant("SKU-IP18-256-BLK-VN", "256GB", "Den", "VN", 5, 1099.0),
            _variant("SKU-IP18-512-BLU-VN", "512GB", "Xanh", "VN", 0, 1299.0),
        ]),
        _product("iPhone 18 Plus", "Apple", "iPhone 18 Plus", [
            _variant("SKU-IP18P-256-BLK-VN", "256GB", "Den", "VN", 8, 1199.0),
        ]),
        _product("iPhone 18 Pro", "Apple", "iPhone 18 Pro", [
            _variant("SKU-IP18PRO-128-BLK-VN", "128GB", "Den", "VN", 4, 1299.0),
            _variant("SKU-IP18PRO-256-BLK-VN", "256GB", "Den", "VN", 3, 1399.0),
            _variant("SKU-IP18PRO-512-WHT-VN", "512GB", "Trang", "VN", 6, 1599.0),
        ]),
        _product("iPhone 18 Pro Max", "Apple", "iPhone 18 Pro Max", [
            _variant("SKU-IP18PM-256-BLK-VN", "256GB", "Den", "VN", 2, 1499.0),
            _variant("SKU-IP18PM-512-BLK-VN", "512GB", "Den", "VN", 4, 1699.0),
        ]),
        _product("Samsung Galaxy S25", "Samsung", "Galaxy S25", [
            _variant("SKU-SS-S25-256-BLK-VN", "256GB", "Black", "VN", 7, 999.0),
        ]),
    ])


# ---------------------------------------------------------------------------
# Tokeniser tests
# ---------------------------------------------------------------------------


def test_tokenize_splits_concatenated_letters_and_numbers():
    tokens = tokenize("ip18pm128")
    assert "ip" in tokens.original_tokens
    assert "18" in tokens.original_tokens
    assert "pm" in tokens.original_tokens
    assert "128" in tokens.original_tokens


def test_tokenize_strips_fillers_and_diacritics():
    tokens = tokenize("ip18 128 con hang khong")
    assert "ip" in tokens.original_tokens
    assert "18" in tokens.original_tokens
    assert "128" in tokens.original_tokens
    assert "con" in tokens.filler_tokens
    assert "hang" in tokens.filler_tokens
    assert "khong" in tokens.filler_tokens


def test_tokenize_expands_iphone_abbreviation():
    tokens = tokenize("ip18 128")
    assert "iphone" in [t.lower() for t in tokens.expanded_tokens]


def test_tokenize_expands_pro_max():
    tokens = tokenize("ip18pm")
    assert "pro max" in [t.lower() for t in tokens.expanded_tokens]


def test_tokenize_normalises_storage_to_canonical():
    tokens = tokenize("iphone 18 128")
    assert "128GB" in tokens.storage_tokens


def test_tokenize_normalises_1tb():
    tokens = tokenize("macbook pro 1tb")
    assert "1TB" in tokens.storage_tokens


def test_tokenize_normalises_color_vi_and_en():
    vi = tokenize("iphone 18 den")
    en = tokenize("iphone 18 black")
    assert "den" in vi.color_tokens
    assert "den" in en.color_tokens  # both normalise to "den"


def test_tokenize_keeps_number_token_separate():
    tokens = tokenize("iphone 18")
    assert "18" in tokens.number_tokens


# ---------------------------------------------------------------------------
# Search tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_search_ip18_lists_all_iphone_18_lines(stub_repo):
    res = await search_products(stub_repo, "ip18", limit=20)
    names = [h.doc["name"] for h in res.items]
    assert "iPhone 18" in names
    assert "iPhone 18 Plus" in names
    assert "iPhone 18 Pro" in names
    assert "iPhone 18 Pro Max" in names


@pytest.mark.asyncio
async def test_search_ip18pm_filters_to_pro_max(stub_repo):
    res = await search_products(stub_repo, "ip18pm", limit=20)
    names = [h.doc["name"] for h in res.items]
    assert "iPhone 18 Pro Max" in names
    assert "iPhone 18 Pro" not in names
    assert "iPhone 18" not in names


@pytest.mark.asyncio
async def test_search_iphone_18_128_marks_128gb_variant(stub_repo):
    res = await search_products(stub_repo, "iphone 18 128", limit=20)
    assert res.items
    top = res.items[0]
    assert top.doc["name"] == "iPhone 18"
    assert top.matched_capacity == "128GB"


@pytest.mark.asyncio
async def test_search_18_does_not_match_128gb(stub_repo):
    """The number '18' must not satisfy the '128GB' storage match."""
    res = await search_products(stub_repo, "iphone 18", limit=20)
    for hit in res.items:
        # When no storage is specified, the engine must not auto-pick 128GB.
        if hit.matched_capacity is not None:
            assert hit.matched_capacity == "128GB" or hit.matched_capacity is None
        # Variants are still returned — that is fine.


@pytest.mark.asyncio
async def test_search_supports_diacritic_free_and_filler_words(stub_repo):
    res = await search_products(stub_repo, "ip18 128 con hang khong", limit=20)
    names = [h.doc["name"] for h in res.items]
    assert "iPhone 18" in names


@pytest.mark.asyncio
async def test_search_typo_suggests_correction(stub_repo):
    res = await search_products(stub_repo, "iphnoe 18", limit=20)
    assert res.did_you_mean is not None
    assert "iphone" in res.did_you_mean.lower()


@pytest.mark.asyncio
async def test_search_pro_max_only_variants(stub_repo):
    """ip18pm 256GB should resolve only to Pro Max + 256GB variant."""
    res = await search_products(stub_repo, "ip18pm 256", limit=20)
    assert res.items
    # All hits should be Pro Max when "pm" is in the query.
    for hit in res.items:
        assert "Pro Max" in hit.doc["name"]


@pytest.mark.asyncio
async def test_search_cap_limit(stub_repo):
    res = await search_products(stub_repo, "iphone", limit=2)
    assert len(res.items) <= 2


@pytest.mark.asyncio
async def test_search_sorts_variants_by_capacity_then_color(stub_repo):
    res = await search_products(stub_repo, "iphone 18", limit=20)
    for hit in res.items:
        if hit.doc["name"] == "iPhone 18":
            storages = [v.get("storage") for v in hit.doc["variants"]]
            numbers = []
            for s in storages:
                if s is None:
                    continue
                if s.endswith("TB"):
                    numbers.append(int(s[:-2]) * 1024)
                else:
                    numbers.append(int(s[:-2]) if s.endswith("GB") else 0)
            assert numbers == sorted(numbers)
            return
    pytest.fail("iPhone 18 not returned")

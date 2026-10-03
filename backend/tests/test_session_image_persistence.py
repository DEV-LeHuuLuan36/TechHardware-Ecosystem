"""Tests for the image persistence path in ``apply_products``.

The end-to-end apply is too heavy to spin up here (it needs Mongo +
the DOCX reader), so we exercise the small unit: given a list of
``ImageAssignment`` objects, ``_persist_image`` writes a file with
a deterministic, content-addressed name and returns a public URL
that round-trips through the catalogue.
"""

from __future__ import annotations

import asyncio
import importlib
import os
import sys
import tempfile
import types
from pathlib import Path
from typing import Any, Dict, List

import pytest


class _FakeAssignment:
    def __init__(self, sku: str, payload: bytes, mime: str = "image/jpeg", alt: str = ""):
        self.sku = sku
        self.image_bytes = payload
        self.mime_type = mime
        self.raw_alt = alt or sku
        self.extension = "jpg"
        self.source_index = 0


@pytest.fixture
def apply_mod(monkeypatch, tmp_path):
    """Import apply.py with a sandboxed UPLOAD_DIR."""
    # Stub the settings module so we control the upload dir.
    cfg = types.ModuleType("core.config")
    cfg.settings = types.SimpleNamespace(UPLOAD_DIR=str(tmp_path))
    sys.modules["core.config"] = cfg

    # base is imported transitively; we don't need a DB.
    if "services.docx_versions.apply" in sys.modules:
        del sys.modules["services.docx_versions.apply"]
    if "services.docx_versions" in sys.modules:
        del sys.modules["services.docx_versions"]
    mod = importlib.import_module("services.docx_versions.apply")
    return mod


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def test_persist_image_writes_jpeg_with_content_hash(apply_mod, tmp_path):
    img = _FakeAssignment("IPH18-256", b"fake-jpeg-bytes", mime="image/jpeg")
    url = _run(apply_mod._persist_image(img))
    assert url is not None
    assert url.startswith("/uploads/images/")
    fname = url.rsplit("/", 1)[-1]
    target = tmp_path / "images" / fname
    assert target.exists()
    # The URL must be content-addressed so re-running yields the same
    # name (idempotent apply).
    again = _run(apply_mod._persist_image(img))
    assert again == url
    # The PNG mime case produces a .png extension.
    png = _FakeAssignment("AIRP-PRO-3", b"\x89PNG\r\n\x1a\n", mime="image/png")
    png_url = _run(apply_mod._persist_image(png))
    assert png_url.endswith(".png")


def test_persist_image_rejects_empty_inputs(apply_mod):
    assert _run(apply_mod._persist_image(_FakeAssignment("", b"x"))) is None
    assert _run(apply_mod._persist_image(_FakeAssignment("SKU", b""))) is None


def test_images_by_sku_groups_only_sku_bound(apply_mod):
    images: List[Any] = [
        _FakeAssignment("SKU-1", b"a"),
        _FakeAssignment("", b"orphan"),
        _FakeAssignment("SKU-1", b"b"),
        _FakeAssignment("SKU-2", b"c"),
    ]
    grouped = apply_mod._images_by_sku(images)
    assert set(grouped.keys()) == {"SKU-1", "SKU-2"}
    assert len(grouped["SKU-1"]) == 2
    assert len(grouped["SKU-2"]) == 1

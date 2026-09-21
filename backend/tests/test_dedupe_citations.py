"""T4.1 A1 — citation dedupe.

DOS-RAG cuts each source at structural boundaries, so a single document
that contributes N chunks produces N duplicate citation rows. The FE
panel cannot render 29 identical entries for one source. This test
pins the dedupe behaviour to a fixed input so a regression in the
helper is caught before the panel breaks.

The test is a pure unit test — it does NOT touch MongoDB, the LLM, or
the HTTP layer. It exercises ``_dedupe_citations_by_source`` directly
with 143 hand-crafted citations that should collapse to 24 unique
sources.
"""
from __future__ import annotations

import os
import sys

# Ensure backend root is on sys.path
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest  # noqa: E402

from api.v1.assistant import _dedupe_citations_by_source  # noqa: E402
from schemas import AssistantCitation  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers — build a fixed corpus of 143 citations across 24 unique sources.
# ---------------------------------------------------------------------------

# 24 sources covering the three allowed source_types:
#   * 16 documents (IDs doc_01..doc_16), each cited 6 or 7 times (≈109)
#   * 5  products  (IDs prod_01..prod_05), each cited 3 times        ( 15)
#   * 3  policies  (IDs POL-A, POL-B, POL-C), cited 5 / 7 / 7 times   ( 19)
# Total: 109 + 15 + 19 = 143. Distinct (type, id, ver) = 16 + 5 + 3 = 24.

_DOC_SOURCES = [(f"doc_{i:02d}", 1 if i % 2 == 0 else 2) for i in range(1, 17)]
_PROD_SOURCES = [(f"prod_{i:02d}", 1) for i in range(1, 6)]
_POL_SOURCES = [("POL-A", 1), ("POL-B", 1), ("POL-C", 1)]

# Citation counts per source — picked so the total lands on 143.
# Documents: 7 each for doc_01..doc_08 (8*7=56), 6 each for doc_09..doc_16 (8*6=48) → 104
# Products : 3 each (5*3=15)                                                          →  15
# Policies : POL-A=4, POL-B=10, POL-C=10                                             →  24
# Total = 104 + 15 + 24 = 143
_DOC_COUNTS = {sid: 7 for sid, _ in _DOC_SOURCES[:8]} | {
    sid: 6 for sid, _ in _DOC_SOURCES[8:]
}
_POL_COUNTS = {"POL-A": 4, "POL-B": 10, "POL-C": 10}


def _build_143() -> list[tuple[AssistantCitation, float]]:
    items: list[tuple[AssistantCitation, float]] = []
    seg_idx = 0

    # documents
    for sid, ver in _DOC_SOURCES:
        for k in range(_DOC_COUNTS[sid]):
            seg_idx += 1
            # BM25 scores rise with later segments so the LAST one of
            # each source has the highest score — that's the one the
            # dedupe MUST pick as the excerpt for that source.
            bm25 = 0.1 + k * 0.01
            items.append((
                AssistantCitation(
                    source_type="document",
                    source_id=sid,
                    version_no=ver,
                    snippet_ref=None,
                    excerpt=f"Đoạn {k+1} của {sid}",
                ),
                bm25,
            ))

    # products
    for sid, ver in _PROD_SOURCES:
        for k in range(3):
            seg_idx += 1
            bm25 = 0.5 + k * 0.01
            items.append((
                AssistantCitation(
                    source_type="product",
                    source_id=sid,
                    version_no=ver,
                    snippet_ref=None,
                    excerpt=f"SP đoạn {k+1} của {sid}",
                ),
                bm25,
            ))

    # policies
    for sid, ver in _POL_SOURCES:
        for k in range(_POL_COUNTS[sid]):
            seg_idx += 1
            bm25 = 1.0 + k * 0.01
            items.append((
                AssistantCitation(
                    source_type="policy",
                    source_id=sid,
                    version_no=ver,
                    snippet_ref=None,
                    excerpt=f"Policy đoạn {k+1} của {sid}",
                ),
                bm25,
            ))

    assert len(items) == 143, f"corpus must have exactly 143 items, got {len(items)}"
    return items


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_dedupe_collapses_143_to_24():
    """The headline invariant from the user spec."""
    items = _build_143()
    assert len(items) == 143
    out = _dedupe_citations_by_source(items)
    assert len(out) == 24, (
        f"expected 24 unique sources after dedupe, got {len(out)}"
    )


def test_dedupe_total_segment_count_equals_input_size():
    """Sum of segment_count across output rows must equal the input size
    so the panel can show '+N more' without losing a single citation."""
    items = _build_143()
    out = _dedupe_citations_by_source(items)
    total = sum(c.segment_count or 0 for c in out)
    assert total == 143, f"segment_count sum = {total}, expected 143"


def test_dedupe_preserves_every_source():
    """No source may be lost across the merge."""
    items = _build_143()
    out = _dedupe_citations_by_source(items)
    keys_out = {(c.source_type, c.source_id, c.version_no) for c in out}
    expected = (
        {("document", sid, ver) for sid, ver in _DOC_SOURCES}
        | {("product", sid, ver) for sid, ver in _PROD_SOURCES}
        | {("policy", sid, ver) for sid, ver in _POL_SOURCES}
    )
    assert keys_out == expected, (
        f"missing sources: {expected - keys_out}; "
        f"extra sources: {keys_out - expected}"
    )


def test_dedupe_picks_highest_bm25_excerpt_not_first_one():
    """The user spec explicitly forbids the FIRST input excerpt. The
    chosen excerpt must come from the segment with the highest
    BM25 score among the segments for that source.

    In the corpus above, BM25 rises with each successive segment
    within a source, so the LAST segment's excerpt is the expected
    winner for every source.
    """
    items = _build_143()
    out = _dedupe_citations_by_source(items)

    expected_excerpts: dict[tuple[str, str, int], str] = {}
    # documents
    for sid, ver in _DOC_SOURCES:
        expected_excerpts[("document", sid, ver)] = (
            f"Đoạn {_DOC_COUNTS[sid]} của {sid}"
        )
    # products
    for sid, ver in _PROD_SOURCES:
        expected_excerpts[("product", sid, ver)] = f"SP đoạn 3 của {sid}"
    # policies
    for sid, ver in _POL_SOURCES:
        expected_excerpts[("policy", sid, ver)] = (
            f"Policy đoạn {_POL_COUNTS[sid]} của {sid}"
        )

    for c in out:
        key = (c.source_type, c.source_id, c.version_no)
        assert c.excerpt == expected_excerpts[key], (
            f"excerpt for {key} = {c.excerpt!r}, "
            f"expected {expected_excerpts[key]!r}"
        )


def test_dedupe_preserves_first_occurrence_order():
    """Output must follow the input order of FIRST appearance of each key.
    In the corpus the order is: 16 documents, then 5 products, then
    3 policies. So the output must be in that order."""
    items = _build_143()
    out = _dedupe_citations_by_source(items)

    actual_types = [c.source_type for c in out]
    assert actual_types == (
        ["document"] * 16 + ["product"] * 5 + ["policy"] * 3
    ), f"unexpected order: {actual_types}"


def test_dedupe_segment_count_per_source():
    """Spot-check that segment_count on each output row matches the
    number of input rows for that key."""
    items = _build_143()
    out = _dedupe_citations_by_source(items)

    expected_count = (
        {_DOC_COUNTS[sid] for sid in _DOC_COUNTS}  # 7, 6
        | {3}                                      # products
        | set(_POL_COUNTS.values())                # 4, 10, 10
    )
    actual_count = {c.segment_count for c in out}
    assert actual_count == expected_count, (
        f"segment_count values: {sorted(actual_count)}, "
        f"expected: {sorted(expected_count)}"
    )


def test_dedupe_empty_input_returns_empty_list():
    assert _dedupe_citations_by_source([]) == []


def test_dedupe_single_item_passes_through_with_count_1():
    items = [(AssistantCitation(
        source_type="document", source_id="doc_x", version_no=1,
        excerpt="only chunk",
    ), 2.5)]
    out = _dedupe_citations_by_source(items)
    assert len(out) == 1
    assert out[0].segment_count == 1
    assert out[0].excerpt == "only chunk"

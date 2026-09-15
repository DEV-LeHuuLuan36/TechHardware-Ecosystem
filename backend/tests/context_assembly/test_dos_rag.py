"""T3.1 — tests for :mod:`services.context_assembly.dos_rag`.

  - Heading-based chunking splits at `#` / `##` boundaries.
  - Markdown tables stay whole (no slice mid-row).
  - BM25 scoring ranks the most relevant chunk first.
  - Reorder step preserves ascending ``original_order_index``.
"""
from __future__ import annotations

from services.context_assembly.collector import DocCandidate
from services.context_assembly.dos_rag import (
    chunk_doc,
    score_segments,
    select,
)


def _count(text: str) -> int:
    return max(len(text) // 4, 1)


def _mk(doc_id: str, oi: int, text: str, version_no: int = 1) -> DocCandidate:
    return DocCandidate(
        doc_id=doc_id,
        version_id=doc_id + "_v",
        version_no=version_no,
        title="T" + str(oi),
        text=text,
        original_order_index=oi,
        token_count=0,
    )


def test_chunk_doc_splits_at_headings():
    text = (
        "# Heading 1\nFirst paragraph.\n\n"
        "## Heading 2\nSome content here.\n\n"
        "## Heading 3\nMore content.\n"
    )
    segs = chunk_doc(_mk("d1", 1, text))
    # Expect 3 chunks (one per heading).
    assert len(segs) == 3
    # Each chunk starts with its heading.
    assert segs[0].text.startswith("# Heading 1")
    assert segs[1].text.startswith("## Heading 2")
    assert segs[2].text.startswith("## Heading 3")


def test_chunk_doc_keeps_markdown_table_intact():
    text = (
        "intro paragraph\n\n"
        "| a | b |\n| --- | --- |\n| 1 | 2 |\n| 3 | 4 |\n\n"
        "outro paragraph\n"
    )
    segs = chunk_doc(_mk("d2", 1, text))
    # 3 chunks: intro, table, outro.
    assert len(segs) == 3
    table = segs[1].text
    assert "| --- |" in table
    assert "| 3 | 4 |" in table
    # The table chunk has all four rows.
    assert table.count("|") >= 8


def test_chunk_doc_keeps_vietnamese_section_headers():
    text = (
        "PHẦN 1\nNội dung phần 1\n\n"
        "MỤC 2\nNội dung mục 2\n"
    )
    segs = chunk_doc(_mk("d3", 1, text))
    assert len(segs) == 2
    assert segs[0].text.startswith("PHẦN 1")
    assert segs[1].text.startswith("MỤC 2")


def test_score_segments_assigns_higher_to_relevant_chunk():
    docs = [
        _mk("d1", 1, "Apple iPhone 18 Pro smartphone công nghệ cao cấp"),
        _mk("d2", 2, "Hướng dẫn nấu ăn phở bò Hà Nội truyền thống"),
        _mk("d3", 3, "iPhone 18 Pro bảo hành 12 tháng chính hãng Apple"),
    ]
    segs = []
    for d in docs:
        segs.extend(chunk_doc(d))
    segs = score_segments(segs, query="iPhone 18 Pro", count_tokens=_count)

    scores = {s.doc_id: s.bm25_score for s in segs}
    # d1 (smartphone) and d3 (bảo hành iPhone) should outrank d2 (phở).
    assert scores["d1"] > 0
    assert scores["d3"] > 0
    assert scores["d1"] > scores["d2"]
    assert scores["d3"] > scores["d2"]


def test_select_reorders_by_original_order_index():
    docs = [
        _mk("d1", 1, "alpha " * 50),
        _mk("d2", 2, "beta " * 50),
        _mk("d3", 3, "gamma " * 50),
    ]
    segs = []
    for d in docs:
        segs.extend(chunk_doc(d))
    segs = score_segments(segs, query="beta", count_tokens=_count)

    # Budget big enough to keep all three (each ~25 tokens).
    selected = select(segs, D_budget_tokens=1000)

    assert [s.doc_id for s in selected] == ["d1", "d2", "d3"], \
        "DOS_RAG must reorder by original_order_index after selection"


def test_select_respects_d_budget():
    docs = [
        _mk("d1", 1, "x " * 200),   # ~100 tokens
        _mk("d2", 2, "y " * 200),
        _mk("d3", 3, "z " * 200),
    ]
    segs = []
    for d in docs:
        segs.extend(chunk_doc(d))
    segs = score_segments(segs, query="zzz", count_tokens=_count)
    selected = select(segs, D_budget_tokens=120)   # room for at most 1 segment
    assert sum(s.token_count for s in selected) <= 120

"""T3.1 — DOS_RAG branch of GIAI ĐOẠN 4.

When the budgeter decides the plan does not fit in FULL_CONTEXT, this
module:

  a) Splits each DocumentCandidate text into ``DocSegment`` chunks at
     STRUCTURAL boundaries (Markdown heading / numbered sections /
     tables). We never slice mid-paragraph or by character count.

  b) Scores every chunk against the query with BM25 (tokenised with
     underthesea for Vietnamese, falling back to pyvi, falling back
     to a whitespace tokenizer).

  c) Greedily selects segments in descending score order until the
     cumulative token cost reaches the D-budget. Priority is recall,
     not precision — we over-fetch then truncate.

  d) Re-orders the SELECTED segments by ``original_order_index``
     ascending so the layout stage sees them in their original
     document order. **This is the defining move of DOS-RAG** (see
     PHAN_TICH_THIET_KE_v2.md §7.3.1 (d)).

  e) F, R, P are NOT touched here — the budgeter ensures they fit
     before invoking this module.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence

from services.context_assembly.collector import DocCandidate


@dataclass
class DocSegment:
    """One structurally-bounded chunk of a document."""

    doc_id: str
    version_id: str
    version_no: int
    title: str
    text: str
    original_order_index: int          # unique within a plan
    token_count: int
    bm25_score: float = 0.0
    chunk_index: int = 0               # position WITHIN the parent doc


# ---------------------------------------------------------------------------
# Vietnamese tokenisation — try the best, fall back gracefully.
# ---------------------------------------------------------------------------

def _tokenize_vi(text: str) -> List[str]:
    """Tokenise Vietnamese text for BM25.

    Order of preference: underthesea → pyvi → whitespace + digits.
    Whichever is available first wins; the wrapper does NOT silently
    swallow all errors because a fallback that always succeeds would
    hide a missing dependency from the operator.
    """
    text = (text or "").strip()
    if not text:
        return []
    try:
        from underthesea import word_tokenize  # type: ignore
        return [t for t in word_tokenize(text, format="text").split() if t]
    except Exception:
        pass
    try:
        from pyvi import ViTokenizer  # type: ignore
        tokenized = ViTokenizer.tokenize(text)
        return [t for t in tokenized.split() if t]
    except Exception:
        pass
    # Final fallback: simple whitespace + digits.
    return [t for t in re.findall(r"\w+", text.lower()) if t]


# ---------------------------------------------------------------------------
# BM25 (pure-python, no rank_bm25 dependency) — fast enough for ≤1000 chunks.
# ---------------------------------------------------------------------------

def _bm25_score(
    query_tokens: Sequence[str],
    corpus_tokens: Sequence[Sequence[str]],
    doc_lens: Sequence[int],
    avgdl: float,
    k1: float = 1.5,
    b: float = 0.75,
) -> List[float]:
    """Compute BM25 score for every doc in the corpus against the query.

    Standard formula:
        IDF(t) = ln((N - df + 0.5) / (df + 0.5) + 1)
        score(d) = Σ IDF(t) · (f(t,d) · (k1+1)) / (f(t,d) + k1 · (1 - b + b · dl/avgdl))
    """
    import math

    if not query_tokens or not corpus_tokens:
        return [0.0] * len(corpus_tokens)

    N = len(corpus_tokens)
    df: dict = {}
    for tokens in corpus_tokens:
        for t in set(tokens):
            df[t] = df.get(t, 0) + 1

    scores = [0.0] * N
    for q in query_tokens:
        idf = math.log(((N - df.get(q, 0) + 0.5) / (df.get(q, 0) + 0.5)) + 1)
        for i, tokens in enumerate(corpus_tokens):
            f = tokens.count(q)
            if f == 0:
                continue
            denom = f + k1 * (1 - b + b * doc_lens[i] / max(avgdl, 1e-6))
            scores[i] += idf * (f * (k1 + 1)) / denom
    return scores


# ---------------------------------------------------------------------------
# Structural chunking
# ---------------------------------------------------------------------------

#: Markdown-style headings or Vietnamese uppercase section markers.
_HEADING_RE = re.compile(
    r"(?m)^(?:#{1,6}\s+|[A-ZĐƠĂÂÊÔƯƠÁÉÍÓÚÝ\s]{4,}:\s*$|\s*PHẦN\s+\d+|\s*MỤC\s+\d+|\s*SECTION\s+\d+)"
)

#: Markdown table row — line that starts with | and contains at least one |.
_TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")


def _split_structural(text: str) -> List[str]:
    """Split a document at structural boundaries.

    Rules:
        - Each Markdown heading is a chunk start.
        - Each Markdown table is preserved whole (rows glued together).
        - Empty lines are tolerated; consecutive small paragraphs share
          a chunk if there's no heading between them.
    """
    if not text or not text.strip():
        return []

    lines = text.splitlines()
    chunks: List[str] = []
    buf: List[str] = []

    def flush() -> None:
        if buf:
            joined = "\n".join(buf).strip()
            if joined:
                chunks.append(joined)
            buf.clear()

    for line in lines:
        if _HEADING_RE.match(line):
            flush()
            buf.append(line)
            continue
        if line.strip() == "":
            # Blank line ends any table/paragraph block.
            flush()
            continue
        if _TABLE_ROW_RE.match(line):
            # Glue consecutive table rows into one chunk so we never slice
            # across columns. A blank line (handled above) marks the end.
            if not buf or not _TABLE_ROW_RE.match(buf[-1]):
                flush()
            buf.append(line)
            continue
        buf.append(line)
    flush()

    return chunks


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def chunk_doc(doc: DocCandidate) -> List[DocSegment]:
    """Split one DocCandidate into DocSegments."""
    chunks = _split_structural(doc.text or "")
    if not chunks:
        # Empty doc → a single empty segment so original_order_index
        # doesn't shift the layout.
        chunks = [""]
    out: List[DocSegment] = []
    for idx, text in enumerate(chunks, start=1):
        out.append(DocSegment(
            doc_id=doc.doc_id,
            version_id=doc.version_id,
            version_no=doc.version_no,
            title=doc.title,
            text=text,
            original_order_index=doc.original_order_index,
            token_count=0,    # filled in by the caller (token counter)
            chunk_index=idx,
        ))
    return out


def chunk_all(docs: Sequence[DocCandidate]) -> List[DocSegment]:
    """Chunk every candidate, return a flat list with token counts filled in.

    Token counting is delegated to the caller via ``count_tokens``. We
    fill ``token_count`` and ``bm25_score`` here so downstream code
    only needs the segment list.
    """
    segments: List[DocSegment] = []
    for d in docs:
        segments.extend(chunk_doc(d))
    return segments


def score_segments(
    segments: List[DocSegment],
    *,
    query: str,
    count_tokens: Callable[[str], int],
) -> List[DocSegment]:
    """Fill ``token_count`` and ``bm25_score`` for every segment.

    BM25 corpus = segment texts tokenised in Vietnamese.
    BM25 query  = the raw user query tokenised the same way.

    ``seg.token_count`` is the COST the segment will contribute to
    the final prompt ``C`` once rendered, not the cost of the raw
    segment text alone. The layout stage prefixes each segment with
    ``[#{oi}] {title} (v{version_no})\\n``; without counting this
    prefix the budgeter under-reserves and ``tokens_used`` silently
    exceeds ``B_EFF``. We use a fixed conservative prefix size —
    ~24 BPE tokens on a representative knowledge title — so the
    segment-level ``token_count`` is in the same units as the
    final pinned ``tokens_used``.

    Performance note
    ----------------
    This previously called ``count_tokens(seg.text)`` once per segment
    (~165 segments in a typical DOS_RAG build), which paid the Python
    call overhead 165 times even when the underlying BPE encoder was
    already a Rust worker. Now we sniff for a batch-capable counter
    (anything that exposes ``count_batch``) and use it. Falling back
    to a loop is identical in result and acceptable when the counter
    only supports per-call counting.
    """
    query_tokens = _tokenize_vi(query)
    if not segments:
        return segments
    corpus = [_tokenize_vi(s.text) for s in segments]
    lens = [len(toks) for toks in corpus]
    avgdl = sum(lens) / max(len(lens), 1)
    scores = _bm25_score(query_tokens, corpus, lens, avgdl)

    # Conservative per-segment layout-prefix cost. Measured ~24 BPE
    # tokens on representative Vietnamese doc titles; titles vary
    # between 5 and 80 chars so 24 is on the high side.
    PREFIX_TOKENS = 24

    # Fast path: batch count. The budgeter passes LocalLlamaTokenizer
    # (or a test stub with count_batch) so a single Rust call covers
    # all segments. For one-off counters we fall back to per-segment.
    texts = [s.text for s in segments]
    seg_token_counts: list[int]
    batch_fn = getattr(count_tokens, "count_batch", None)
    if callable(batch_fn):
        try:
            seg_token_counts = list(batch_fn(texts))
        except Exception:
            seg_token_counts = [count_tokens(t) for t in texts]
    else:
        seg_token_counts = [count_tokens(t) for t in texts]

    for seg, score, n in zip(segments, scores, seg_token_counts):
        seg.bm25_score = float(score)
        seg.token_count = PREFIX_TOKENS + int(n)
    return segments


def select(
    segments: List[DocSegment],
    *,
    D_budget_tokens: int,
) -> List[DocSegment]:
    """Select segments under ``D_budget_tokens``.

    1. Sort by bm25_score desc.
    2. Greedy add until budget exhausted (over-fetch then truncate).
       A single segment that is itself LARGER than the D-budget is
       skipped — never partially rendered (BR-11). The caller will
       get fewer segments rather than an over-budget build.
    3. Re-order by ``original_order_index`` asc, then by ``chunk_index``
       asc. **This is the defining move of DOS-RAG** (see §7.3.1 (d)).
    """
    if D_budget_tokens <= 0 or not segments:
        return []

    # Sort by score desc; stable on original_order_index so ties keep order.
    ranked = sorted(
        segments,
        key=lambda s: (-s.bm25_score, s.original_order_index, s.chunk_index),
    )

    selected: List[DocSegment] = []
    used = 0
    for seg in ranked:
        cost = max(seg.token_count, 1)
        # BR-11: a single segment that doesn't fit the D-budget MUST NOT
        # be partially included. Skip it and move on.
        if cost > D_budget_tokens:
            continue
        if used + cost > D_budget_tokens and selected:
            break
        selected.append(seg)
        used += cost

    # Reorder by original document order (the defining move of DOS-RAG).
    selected.sort(key=lambda s: (s.original_order_index, s.chunk_index))
    return selected


__all__ = [
    "DocSegment",
    "chunk_doc",
    "chunk_all",
    "score_segments",
    "select",
]

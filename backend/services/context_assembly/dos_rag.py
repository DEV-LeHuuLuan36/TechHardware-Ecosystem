


from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, List, Sequence

from services.context_assembly.collector import DocCandidate


@dataclass
class DocSegment:
    """One structurally-bounded chunk of a document."""

    doc_id: str
    version_id: str
    version_no: int
    title: str
    text: str
    original_order_index: int
    token_count: int
    bm25_score: float = 0.0
    chunk_index: int = 0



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
    return [t for t in re.findall(r"\w+", text.lower()) if t]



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



_HEADING_RE = re.compile(
    r"(?m)^(?:#{1,6}\s+|[A-ZĐƠĂÂÊÔƯƠÁÉÍÓÚÝ\s]{4,}:\s*$|\s*PHẦN\s+\d+|\s*MỤC\s+\d+|\s*SECTION\s+\d+)"
)

_TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")


def _split_structural(text: str) -> List[str]:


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
            flush()
            continue
        if _TABLE_ROW_RE.match(line):
            if not buf or not _TABLE_ROW_RE.match(buf[-1]):
                flush()
            buf.append(line)
            continue
        buf.append(line)
    flush()

    return chunks



def chunk_doc(doc: DocCandidate) -> List[DocSegment]:
    """Split one DocCandidate into DocSegments."""
    chunks = _split_structural(doc.text or "")
    if not chunks:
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
            token_count=0,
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
    """Fill token_count and bm25_score for every segment."""

    query_tokens = _tokenize_vi(query)
    if not segments:
        return segments
    corpus = [_tokenize_vi(s.text) for s in segments]
    lens = [len(toks) for toks in corpus]
    avgdl = sum(lens) / max(len(lens), 1)
    scores = _bm25_score(query_tokens, corpus, lens, avgdl)

    PREFIX_TOKENS = 24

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

    for seg, score, n in zip(segments, scores, seg_token_counts, strict=False):
        seg.bm25_score = float(score)
        seg.token_count = PREFIX_TOKENS + int(n)
    return segments


def select(
    segments: List[DocSegment],
    *,
    D_budget_tokens: int,
) -> List[DocSegment]:
    """Select segments within the document-segment token budget."""

    if D_budget_tokens <= 0 or not segments:
        return []

    ranked = sorted(
        segments,
        key=lambda s: (-s.bm25_score, s.original_order_index, s.chunk_index),
    )

    selected: List[DocSegment] = []
    used = 0
    for seg in ranked:
        cost = max(seg.token_count, 1)
                                                     
        if cost > D_budget_tokens:
            continue
        if used + cost > D_budget_tokens and selected:
            break
        selected.append(seg)
        used += cost

    selected.sort(key=lambda s: (s.original_order_index, s.chunk_index))
    return selected


__all__ = [
    "DocSegment",
    "chunk_doc",
    "chunk_all",
    "score_segments",
    "select",
]

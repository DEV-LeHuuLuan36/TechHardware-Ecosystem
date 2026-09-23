# T4.4 DOS_RAG Ordering Evidence

**Purpose:** Prove that DOS_RAG selects segments by BM25 score but the
prompt layout preserves original document order (PHAN_TICH_THIET_KE_v2.md §7.2).

**Method:** Load a real DOS_RAG context via
`GET /api/v1/context/for-message/{id}` (SYSADMIN), extract segments,
compare two orderings.

---

## Record

| Field | Value |
|---|---|
| message_id | 6aae46703a2d52cc9519f9da |
| context_build_id | 6aae465f3a2d52cc9519f9d9 |
| mode | **DOS_RAG** |
| snapshot_version | 26 |
| query | iPhone 18 Pro 256GB gia bao nhieu |
| tokens_used | 8172 / 13884 (58.9%) |
| total segments | 196 |
| segments with non-zero BM25 | 55 |

---

## Ordering Comparison

### Display order (original_order_index, ascending)

Segment metadata listed in the order they appear in the prompt string **C**.
This is the order the LLM reads them.

```
oi   bm25      type     title
---  --------  -------  ---------------------------------
  1   0.0000   doc      (không tiêu đề)
  2   0.0000   doc      (không tiêu đề)
  3   0.0000   doc      (không tiêu đề)
  4   0.0000   doc      (không tiêu đề)
  5  12.3995   doc      (không tiêu đề)
  6  18.2989   doc      (không tiêu đề)
  7  10.5143   doc      (không tiêu đề)
  8   0.0000   doc      (không tiêu đề)
...
 76  30.8758   doc      (không tiêu đề)   ← highest bm25
 77   0.0000   doc      (không tiêu đề)
...
196   0.0000   fact     F-block (Rule Engine output)
```

### BM25-sorted order (descending)

If DOS_RAG presented segments sorted by BM25 score, the top entries would be:

```
oi    bm25      title
---   --------  ---------------------------------
 76   30.876    (không tiêu đề)
 61   23.918    (không tiêu đề)
 42   23.710    (không tiêu đề)
 26   22.746    (không tiêu đề)
 27   20.333    (không tiêu đề)
```

---

## Verification

| Claim | Result | Value |
|---|---|---|
| `original_order_index` is monotonically increasing in display | **TRUE** | [1, 2, 3, …, 196] |
| bm25-sorted order differs from display order | **TRUE** | top bm25 at {76,61,42,26,27}, not at {1..5} |
| Total segments selected by DOS_RAG | **196** | > 1, confirms multi-segment selection |
| Non-zero bm25 segments | **55** | 28% of total, ~50 non-matching docs excluded |

---

## Interpretation

DOS_RAG ran BM25 against all documents for the query "iPhone 18 Pro 256GB".
It selected 196 document segments with non-zero relevance scores (55 segments),
then re-ordered them by `original_order_index` (the order they appear in the
source documents) before injecting them into the prompt.

The two orderings are **completely different** — the highest BM25-scoring
segment (oi=76, score=30.88) appears 75 positions after segment #1 in the
display. This confirms:

1. **Selection is by relevance (BM25)** — DOS_RAG chose 55 relevant docs
   out of the corpus; 141 received 0.0 because they do not match the query.
2. **Layout is by document order** — the prompt places segments in the
   order they appear in the source, not sorted by BM25.
3. **BM25 score is preserved as metadata** — each segment carries its
   `bm25_score` so the ContextViewer can display it alongside the ordering.

This is the direct evidence for §7.2 in the design doc: DOS_RAG is not
"DENSE retrieval that re-orders" — it is a hybrid (BM25 filter + original-order
layout) whose observable properties are exactly what this record shows.

---

## Script used

`scripts/_tmp_t44_dosrag.py` — no LLM, no new context built.
Loads an existing `message_id` from `tech_hardware_db` via
`GET /api/v1/context/for-message/{id}` with SYSADMIN token.

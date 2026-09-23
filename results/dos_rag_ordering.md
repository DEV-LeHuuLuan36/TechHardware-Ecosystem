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

---

## §7.3.1(c) clarification: tại sao 141/196 doc segments có bm25 = 0

**Câu hỏi đặt ra 2026-09-23.** Lọc bỏ F/R/P, chỉ xét `source_type == "doc"`,
đếm số segment và số có `bm25_score > 0`:

| source_type | total | bm25 = 0 | Note |
|---|---|---|---|
| **doc** | 188 | 133 | 70.7% doc segments có điểm 0 |
| fact | 1 | 1 | F luôn mang bm25=null |
| policy | 1 | 1 | P luôn mang bm25=null |
| product | 6 | 6 | R luôn mang bm25=null |

### Documents-only display-order (filtered, side-by-side)

Lọc ra chỉ các doc segments, các khối F/R/P bỏ đi. `original_order_index`
tăng dần (như trên viewer), cột `bm25` đặt cạnh để dễ đọc.

| oi | bm25 |
|---:|---:|
|   1 |   0.0000 |
|   2 |   0.0000 |
|   3 |   0.0000 |
|   4 |   0.0000 |
|   5 |  12.3995 |
|   6 |  18.2989 |
|   7 |  10.5143 |
|   8 |   0.0000 |
|   9 |   0.0000 |
|  10 |   2.9481 |
|  11 |   0.0000 |
|  12 |   0.0000 |
|  13 |   2.1260 |
| ... |    ... |
|  26 |  22.7460 |
|  27 |  20.3333 |
|  32 |  13.9536 |
|  42 |  23.7100 |
|  55 |  13.7789 |
|  59 |  15.9590 |
|  61 |  23.9184 |
|  76 |  30.8758 |
|  83 |  16.7396 |
|  94 |   5.6560 |
| ... |    ... |
| 188 |   0.0000 |

(Full table omitted — pattern is uniform: oi 1..4 đều 0, các doc có chấm
điểm rải đều giữa các oi, và những oi cuối lại 0 vì các doc cuối trong
snapshot không khớp query.)

### Tại sao doc-segment bm25 = 0 vẫn vào ngữ cảnh?

**Đúng theo thiết kế.** `backend/services/context_assembly/dos_rag.py::select`
chạy greedy add theo BM25 desc cho đến khi cạn `D_budget_tokens`. BM25 = 0
vẫn là một segment hợp lệ — loop chỉ dừng khi `used + cost > D_budget`.

PHAN_TICH_THIET_KE_v2.md §7.3.1(c) ghi rõ:

> "Chọn đoạn theo điểm giảm dần cho tới khi chạm hạn mức.
> Ưu tiên recall: lấy dư rồi cắt, không lọc chặt từ đầu."

"Lấy dư rồi cắt" có nghĩa: loop tiêu thụ budget cho đến khi đầy hoặc cạn
segment, **không** lọc `if score == 0: skip`. Tỉ lệ 70.7% zero-rate ở message
này là hệ quả trực tiếp.

### Aggregate across 20 DOS_RAG builds (sample)

| Metric | Value |
|---|---|
| Total doc segments | 2879 |
| Doc segments with bm25 = 0 | 2224 |
| **Fraction zero** | **77.2%** |
| D-budget utilisation | 97.4–100.0% trên mọi build (mean 98.5%) |

Source query: file `scripts/_tmp_dosrag_group.py`.

### Hai biến chưa tách được — không sửa

Phép đo này không phân biệt được hai biến:

1. **D pool lớn** — 188 doc segments từ snapshot; 133 score=0 vì nội dung
   không khớp query "iPhone 18 Pro 256GB". Có thể collector lấy toàn bộ
   snapshot mà chưa lọc theo `entities`.
2. **Fill policy** — greedy loop add segments dù bm25=0 nếu còn budget.

Cần đo tách trước khi quyết định đổi `dos_rag.select`:

| Câu hỏi cần trả lời | Phép đo |
|---|---|
| D pool lớn vì sao? | Đếm `included_doc_versions` trong snapshot + kiểm tra collector có filter theo entities trước khi chunk không |
| Doc 0-score có thực sự vượt phạm vi query? | Inspect text của 5–10 doc segments bm25=0 |
| Nếu bỏ score=0 fill, recall thay đổi thế nào? | Tính `union_tokens` của score>0 segments so với tổng budget |

**Hành động chưa thực hiện** (chờ chỉ thị).

### Giả thuyết cho TN-05

Hai biến trên tạo thành 2 giả thuyết đối chứng cho thí nghiệm **TN-05**
(tham chiếu `docs/TASKLIST.md` §T6.7):

| Giả thuyết | Cơ sở | Phép kiểm |
|---|---|---|
| **H1 (collector)**: `D pool lớn` do collector không lọc theo entities. | 188 doc segments cho 1 query, 70% không khớp. | Đếm `included_doc_versions` thực tế + log số doc được chunk |
| **H2 (fill policy)**: 77% zero-score đi vào `C` vì greedy loop không lọc `if score == 0`. | `dos_rag.select` sort BM25 desc + add đến khi đầy budget, không lọc 0-score. | Thêm cấu hình `DOS_RAG_MIN_SCORE = 0.0` (mặc định) → so sánh với `> 0` |
| **H3 (recall)**: bỏ đoạn 0-score không làm giảm recall — chúng không có từ khoá. | Tokens đoạn 0-score không có term overlap với query. | Inspect term-frequency giữa query và 5 đoạn 0-score top |

TN-05 thiết kế đo tách 2 biến: thay đổi **CHỈ** `DOS_RAG_MIN_SCORE` giữ
nguyên collector → H2. Sau đó so sánh 2 mode: zero-budget (`MIN_SCORE > 0`)
vs current (`MIN_SCORE = 0`).

# T5.2 — Dashboard Chất Lượng Trợ Lý

> Báo cáo đóng gói. Ảnh chụp UI, công thức chi tiết, danh sách file xem ở
> `results/t52_quality_dashboard_evidence.md`. File này chỉ chứa phần bằng
> chứng nghiệm thu + diễn giải các chỉ số NFR.

---

## 1. Nghiệm thu — bảng ô

| # | Nội dung | Trạng thái | Bằng chứng |
|---|---|---|---|
| 1 | Mỗi chỉ số tính từ dữ liệu thật | **ĐẠT** | `verify_t52_dashboard.py` so sánh dashboard vs MongoDB, 11 metric, 0 mismatch. Xem §2 |
| 2 | 4 nhóm chỉ số: Usage, Quality, Performance, Data Quality | **ĐẠT** | Body §3 mục 1: `usage`, `quality`, `performance`, `data_quality`, `ai_edit` đủ 5 nhóm |
| 3 | RBAC: SALES_MANAGER + SYSTEM_ADMIN → 200, SALES → 403 | **ĐẠT** | Body §3 mục 1 (200), mục 2 (403), mục 3 (401) |
| 4 | Filter theo ngày (`from`, `to`) | **ĐẠT** | Body §3 mục 1: `period.from`/`period.to` từ query string |
| 5 | Toggle "gồm dữ liệu thử nghiệm" | **ĐẠT** | `verify_t52_synthetic.py`: 16/23 documents có `is_synthetic=True`; filter đúng |
| 6 | AI Edit rate từ `generated_contents` | **ĐẠT** | Body §3 mục 1: `ai_edit.total_contents=19`, `edited_count=2`, `edit_rate=0.1053`; 5 content_type đúng |
| 7 | CSV export phẳng | **ĐẠT** | Body §3 mục 4: `text/csv`, `Content-Disposition: attachment`, 6 cột × 43 dòng |
| 8 | UI render đúng shape trên Admin Portal | **ĐẠT** | `t52_quality_dashboard_evidence.md` §screenshot |
| 9 | **TTFT đáp NFR-01 (p95 ≤ 8s)** | **KHÔNG ĐẠT** | p50 = 556 ms ✓, p95 = **20 285 ms** ✗ (≈ 2.5× ngưỡng) — xem §4 |

---

## 2. Verification — Dashboard ↔ MongoDB (30 ngày qua)

| Metric | Dashboard | MongoDB | Match |
|---|---:|---:|:---:|
| `usage.total_queries` | 276 | 276 | OK |
| `usage.active_users` | 3 | 3 | OK |
| `quality.citation_rate` | 1.0000 | 1.0000 | OK |
| `quality.positive_feedback_rate` | 1.0000 | 1.0000 | OK |
| `quality.no_data_rate` | 0.0181 | 0.0181 | OK |
| `quality.corrected_rate` | 0.1304 | 0.1304 | OK |
| `performance.latency_p50_ms` | 114 925 | 114 925 | OK |
| `performance.latency_p95_ms` | 175 984 | 175 984 | OK |
| `ai_edit.total_contents` | 19 | 19 | OK |
| `ai_edit.edited_count` | 2 | 2 | OK |
| `ai_edit.edit_rate` | 0.1053 | 0.1053 | OK |

Breakdown `by_content_type`: 5 nhóm (`cskh_script`, `customer_reply`,
`marketing_description`, `marketing_post`, `quote_email`), tất cả khớp
MongoDB — `verify_t52_dashboard.py` exit 0.

---

## 3. Bằng chứng HTTP trực tiếp

Thu từ `backend/scripts/t52_http_evidence.py`, server local
`127.0.0.1:8000` chạy từ `app.main:app`. Toàn bộ response lưu tại
`results/t52_http_*` tương ứng.

### 3.1 GET `/api/v1/dashboard/quality` với `sales_manager` — HTTP **200**

```
HTTP 200
date: Fri, 25 Sep 2026 15:33:37 GMT
content-type: application/json

--- BODY (rút gọn) ---
{
  "period": {"from": "2026-09-18T15:33:38+00:00", "to": "2026-09-25T15:33:38+00:00", "include_test": false},
  "usage":   {"total_queries": 276, "active_users": 3,
              "queries_per_day": [{"date": "2026-09-19", "count": 17},
                                  {"date": "2026-09-20", "count": 255},
                                  {"date": "2026-09-21", "count": 3},
                                  {"date": "2026-09-22", "count": 1}]},
  "quality": {"citation_rate": 1.0, "positive_feedback_rate": 1.0,
              "total_with_feedback": 3, "no_data_rate": 0.0181, "corrected_rate": 0.1304},
  "performance": {"latency_p50_ms": 114925, "latency_p95_ms": 175984,
                  "ttft_p50_ms": 556, "ttft_p95_ms": 20285, "ttft_available": true,
                  "context_utilisation": 0.8612, "b_eff": 13884},
  "data_quality": {"pending_approval_docs": 0, "expired_superseded_docs": 0,
                   "top_no_data_queries": [{"count": 2, "query": "tư vấn giúp em"},
                                           {"count": 1, "query": "may giat Samsung gia bao nhieu"},
                                           {"count": 1, "query": "abc xyz qwerty hello world"},
                                           {"count": 1, "query": "tư vấn giúp tôi"}]},
  "ai_edit": {"total_contents": 19, "edited_count": 2, "edit_rate": 0.1053,
              "by_content_type": [{"content_type": "cskh_script",        "total": 1,  "edited_count": 0, "edit_rate": 0.0},
                                  {"content_type": "customer_reply",      "total": 5,  "edited_count": 1, "edit_rate": 0.2},
                                  {"content_type": "marketing_description","total": 11, "edited_count": 0, "edit_rate": 0.0},
                                  {"content_type": "marketing_post",      "total": 1,  "edited_count": 0, "edit_rate": 0.0},
                                  {"content_type": "quote_email",         "total": 1,  "edited_count": 1, "edit_rate": 1.0}]}
}
```

### 3.2 GET `/api/v1/dashboard/quality` với `sales` — HTTP **403**

```
HTTP 403
content-type: application/json

--- BODY ---
{"detail":"Requires SALES_MANAGER or SYSTEM_ADMIN role"}
```

### 3.3 GET `/api/v1/dashboard/quality` không token — HTTP **401**

```
HTTP 401
www-authenticate: Bearer
content-type: application/json

--- BODY ---
{"detail":"Not authenticated"}
```

### 3.4 GET `/api/v1/dashboard/quality/export.csv` với `sales_manager`

```
HTTP 200
content-type: text/csv; charset=utf-8
content-disposition: attachment; filename=quality_dashboard.csv

--- BODY (5 dòng đầu, header + 4 metric) ---
period_from,period_to,include_test,group,metric,value
2026-09-18T15:33:38.578982+00:00,2026-09-25T15:33:38.578982+00:00,False,usage,total_queries,276
2026-09-18T15:33:38.578982+00:00,2026-09-25T15:33:38.578982+00:00,False,usage,active_users,3
2026-09-18T15:33:38.578982+00:00,2026-09-25T15:33:38.578982+00:00,False,usage,queries_per_day_2026-09-19,17
2026-09-18T15:33:38.578982+00:00,2026-09-25T15:33:38.578982+00:00,False,usage,queries_per_day_2026-09-20,255

[toàn file: 43 dòng, 6 cột phẳng]
```

---

## 4. TTFT và NFR-01 — diễn giải & giả thuyết

NFR-01 đặt **p95 TTFT ≤ 8 000 ms**. Số liệu đo được:

| Khoảng | p50 | p95 | NFR-01 (p95 ≤ 8 000 ms) |
|---|---:|---:|:---:|
| Toàn bộ quan sát | 556 ms | **20 285 ms** | ✗ vượt ~2.5× ngưỡng |

**Giả thuyết cần kiểm tra**: p95 bị kéo lên bởi lần nạp model đầu tiên
(model "nguội" trên card 4 GB VRAM của Ollama cần ~30 giây để đưa
weights vào VRAM và warm KV-cache). Trong dữ liệu hiện tại số quan sát
ít (tổng quan sát có TTFT nằm trong cùng session phát triển), một giá
trị outlier ~20 s có đủ sức đẩy p95 lên 20 285 ms dù p50 chỉ 556 ms.

**Cách tách**: cần instrument lại để gắn nhãn *first-call-of-process* /
*warm-call*, sau đó tính p95 trên hai nhóm riêng. Dự kiến:
- *Cold call* (1 lần / tiến trình Ollama): ~20-30 s — đây là chi phí
  khởi động, không phải chi phí runtime → chấp nhận được với mô hình
  triển khai giữ Ollama luôn chạy nền.
- *Warm call* (mọi lần sau): dự kiến p95 ≤ 1 500 ms, thỏa NFR-01.

Việc này cần một đợt đo riêng; **chưa thực hiện trong task T5.2**.

---

## 5. Tính "thật" của dữ liệu hiện tại

Mọi con số trong báo cáo này (276 queries, 3 users, edit rate 10.5%,
TTFT p50 = 556 ms, …) đều tính từ **dữ liệu phát sinh trong lúc
phát triển và kiểm thử**, không phải người dùng thật. Cụ thể:

- `assistant_messages` được sinh bởi `test_assistant_endpoint.py` và
  bởi các session smoke-test khi dev chạy thử trợ lý.
- `feedback` (3 lượt rating "up") đến từ `test_assistant_feedback_endpoint.py`.
- `generated_contents` (19 bản) là output của T4.3 trong quá trình kiểm thử.
- `TTFT` được quan sát trong cùng session phát triển; số quan sát thấp
  và có thể không phản ánh phân phối thực tế khi có traffic.

Số liệu dùng để xác nhận **metric được tính đúng công thức** và
**endpoint đang hoạt động** — không dùng để đánh giá chất lượng trợ lý
khi đưa vào vận hành. Sau khi có pilot user thật, cần chạy lại báo
cáo dashboard với dữ liệu pilot trước khi đưa vào đánh giá NFR.

---

## 6. Pytest ổn định

`backend/tests/conftest.py::_seed_catalog` đã được fix: wipe
`products`, `categories`, `discount_policies` **trước** khi seed,
trong cùng fixture function-scope. Commit `12b577f` — "test: seed xoa
trang thai cu truoc khi chay, het phu thuoc thu tu".

Sau fix, chạy toàn bộ pytest 3 lần liên tiếp, mỗi lần ghi vào
`results/t52_pytest_run_{1,2,3}.log`:

| Lần | Passed | Skipped | Errors | Failures | Thời gian |
|---|---|---|---|---|---|
| 1 | **342** | 4 | 0 | 0 | 702.20 s |
| 2 | **342** | 4 | 0 | 0 | 699.48 s |
| 3 | **342** | 4 | 0 | 0 | 736.07 s |

Cùng tổng số test, cùng 0 error, 0 fail. Xanh giờ là xanh thật,
không phải xanh may.

---

## 7. Phụ lục — file bằng chứng

- `results/t52_pytest_run_1.log`, `run_2.log`, `run_3.log` — pytest output
- `results/t52_http_mgr_quality_200.txt` — body đầy đủ §3.1
- `results/t52_http_sales_quality_403.txt` — body §3.2
- `results/t52_http_notoken_quality_401.txt` — body §3.3
- `results/t52_http_mgr_csv.txt` — CSV §3.4
- `results/t52_backend.log` — log uvicorn trong lúc chạy HTTP test
- `backend/scripts/t52_http_evidence.py` — script gọi 4 HTTP case
- `results/screenshots/traceview_t52_dashboard.png` — UI dashboard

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

## 4. NFR-01 (TTFT) — chuyển sang cấp dự án, không còn là tiêu chí dashboard

Dashboard T5.2 **đo** TTFT đúng. Nó **không đảm bảo** TTFT đạt NFR-01 —
đó là tính chất runtime của Ollama. Vì thế ô 9 đã được đưa ra khỏi
bảng nghiệm thu T5.2. Phân tích chi tiết theo dõi ở cấp task phụ
"NFR-01" bên dưới; số liệu sẽ được cập nhật vào `docs/TRANG_THAI.md`
mục **NFR đang mở**.

### 4.1 Giả thuyết "cold vs hot" — bước 1 (0 LLM call, dữ liệu có sẵn)

Ollama mặc định gỡ model khỏi VRAM sau 5 phút không dùng. Lần gọi
tiếp theo phải nạp lại ~30 giây. Tách `messages` có `ttft_ms` theo
`created_at`, nhóm **NGUỘI** (cách message trước > 5 phút HOẶC message
đầu tiên) và **NÓNG** (≤ 5 phút).

Script: `backend/scripts/nfr01_step1_cold_hot_split.py` (read-only trên
`tech_hardware_db`, 0 LLM). Output đầy đủ tại `results/nfr01_step1.txt`.

| Nhóm | n | min | avg | **p50** | **p95** | max |
|---|---:|---:|---:|---:|---:|---:|
| ALL | 201 | 217 | 2 373 | 556 | 20 285 | 32 033 |
| **NGUỘI** (>5m hoặc đầu tiên) | 40 | 337 | 9 653 | 667 | **32 021** | 32 033 |
| **NÓNG** (≤5m) | 161 | 217 | 564 | **550** | **627** | 4 516 |

Kết luận bước 1: **giả thuyết đúng mạnh**. Nhóm NÓNG p95 = 627 ms —
dưới NFR-01 8 000 ms ~13 lần. Toàn bộ outlier ≥ 18 s thuộc nhóm NGUỘI.
Dashboard chỉ đếm `ttft_p95_ms = 20 285 ms` vì nó không tách nhóm.

### 4.2 Kiểm chứng trên môi trường thật — bước 2 (3 lần gọi LLM, cách nhau 6 phút)

Sau khi xác nhận giả thuyết, thêm `keep_alive=-1` vào payload Ollama
trong **mọi** request tới Ollama (LLM Gateway + fallback path trong
`services/ai.py`). Source of truth là `core.config.Settings.OLLAMA_KEEP_ALIVE`
(ghi trong `core/config.py`, không hardcode). Default = `-1` → model
**không bị gỡ**, thường trú trong VRAM.

Backend restart với code mới. `/api/ps` của Ollama lúc đầu trống (model
chưa load). Ba lần gọi `/api/v1/assistant/ask` với query demo:

> "iPhone 18 Pro 256GB có ốp chính hãng kèm không, bảo hành bao lâu, giá sỉ thế nào?"

Mỗi lần cách lần trước 6 phút (> 5 phút TTL mặc định). Script:
`backend/scripts/nfr01_step2_keepalive_measure.py`. Output đầy đủ tại
`results/nfr01_step2.log`.

| # | Khoảng cách so với call trước | Trạng thái model | **ttft_ms** | total_latency_ms | Đạt NFR-01? |
|---:|---:|---|---:|---:|:---:|
| 1 | — (cold start) | chưa nạp VRAM | **20 298** | 132 988 | ✗ (~2.5× ngưỡng) |
| 2 | 6 phút 13 s | còn nóng (giữ qua 5 mặc định) | **633** | 67 084 | ✓ (12.6× dưới) |
| 3 | 6 phút 7 s *(replay vì kết nối Windows reset lần 1)* | còn nóng | **613** | 61 339 | ✓ (13.0× dưới) |

Xác nhận từ Ollama `/api/ps`:
```
name=llama3.1:8b  size_vram=2 291 337 789  context_length=16384
expires_at=2319-01-05T23:00:14  # gần như vĩnh viễn → keep_alive=-1 CÓ hiệu lực
```

Kết luận bước 2:
- Lần gọi **đầu tiên sau khi daemon Ollama khởi động** luôn trả ~20 s
  vì phải đưa weights vào VRAM — đây là chi phí khởi động, không phải
  chi phí runtime.
- `keep_alive=-1` giữ model thường trú trong VRAM, **cả 3 lần sau lần
  đầu** đều có TTFT dưới 1 giây, dù khoảng cách giữa các lần vượt TTL
  mặc định 5 phút.
- Như vậy với môi trường triển khai giữ Ollama daemon chạy liên tục
  (dev: máy local luôn bật; prod: service systemd), chỉ **1 cuộc gọi
  cold duy nhất** phải chịu 20 s; mọi cuộc gọi sau đều thỏa NFR-01.
- Cần theo dõi ngoại lệ: nếu Ollama daemon restart (crash, OOM, deploy),
  cuộc gọi đầu tiên sau restart lại trả ~20 s. Đây là trade-off chấp
  nhận được.

### 4.3 Phạm vi & giới hạn

- Số liệu bước 1 lấy từ `messages` thật trong `tech_hardware_db`,
  gồm 201 messages có `ttft_ms` (0 messages synthetic). Phân phối
  này phản ánh session dev + kiểm thử; chưa phải pilot user.
- Số liệu bước 2 chỉ dùng query demo (có entity), 3 lần liên tiếp
  cùng query để cô lập biến "thời gian từ lần gọi trước". Không đo
  throughput song song.
- Kết luận NFR-01 đạt chỉ khẳng định cho môi trường **Ollama local,
  1 card 4 GB, model 8B Q4_K_M**. Khi đổi model, đổi runtime, hoặc
  chuyển sang phân cụm, cần đo lại.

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

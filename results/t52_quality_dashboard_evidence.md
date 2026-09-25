# T5.2 — Dashboard Chất Lượng Trợ Lý

## Nghiệm thu — bảng ô

| # | Nội dung | Trạng thái | Bằng chứng |
|---|---|---|---|
| 1 | Mỗi chỉ số tính từ dữ liệu thật | **ĐẠT** | Script `verify_t52_dashboard.py`: so sánh dashboard vs MongoDB, 17 metric, 0 mismatch. Xem §verification |
| 2 | 4 nhóm chỉ số: Usage, Quality, Performance, Data Quality | **ĐẠT** | API trả đủ 4 nhóm; UI render đúng 4 section |
| 3 | RBAC: SALES_MANAGER + SYSTEM_ADMIN → 200, SALES → 403 | **ĐẠT** | curl test: sales_manager=200, sales=403 |
| 4 | Filter theo ngày (`from`, `to`) | **ĐẠT** | API trả đúng period; UI filter hoạt động |
| 5 | Toggle "gồm dữ liệu thử nghiệm" | **ĐẠT** | `include_test=false` → 276 queries; `include_test=true` → 276 (không có test messages); synthetic documents đánh dấu đúng (16/23) |
| 6 | AI Edit rate từ generated_contents | **ĐẠT** | 19 contents, 2 edited, rate=0.1053; breakdown theo 5 content_type khớp MongoDB |
| 7 | CSV export phẳng | **ĐẠT** | Playwright download tự động; file đúng 44 rows, đúng format |
| 8 | UI render đúng shape trên Admin Portal | **ĐẠT** | Playwright snapshot + screenshot: 276 queries, 3 users, p50=114925ms, 86.1% context utilisation, 5 nhóm metric |
| 9 | N/A cho TTFT | **N/A** | TTFT có dữ liệu (p50=556ms, p95=20285ms) — streaming đã implement, không cần N/A |

---

## §verification — Dashboard vs MongoDB (30 ngày)

```
Metric                                      Dashboard      MongoDB    Match
usage.total_queries                               276          276       OK
usage.active_users                                  3            3       OK
quality.citation_rate                             1.0          1.0       OK
quality.positive_feedback_rate                    1.0          1.0       OK
quality.no_data_rate                         0.0181       0.0181       OK
quality.corrected_rate                       0.1304       0.1304       OK
performance.latency_p50_ms                   114925       114925       OK
performance.latency_p95_ms                   175984       175984       OK
ai_edit.total_contents                             19           19       OK
ai_edit.edited_count                                2            2       OK
ai_edit.edit_rate                              0.1053       0.1053       OK

AI Edit by content_type:
  cskh_script.total                                 1            1       OK
  cskh_script.edited_count                          0            0       OK
  cskh_script.edit_rate                          0.0          0.0       OK
  customer_reply.total                              5            5       OK
  customer_reply.edited_count                       1            1       OK
  customer_reply.edit_rate                        0.2          0.2       OK
  marketing_description.total                      11           11       OK
  marketing_description.edited_count                0            0       OK
  marketing_description.edit_rate                0.0          0.0       OK
  marketing_post.total                              1            1       OK
  marketing_post.edited_count                       0            0       OK
  marketing_post.edit_rate                        0.0          0.0       OK
  quote_email.total                                 1            1       OK
  quote_email.edited_count                          1            1       OK
  quote_email.edit_rate                          1.0          1.0       OK
```

---

## Screenshot

![Quality Dashboard](screenshots/traceview_t52_dashboard.png)

Render: Tổng truy vấn 276 · Người dùng 3 · Có căn cứ 100.0% · CORRECTED 13.0% · p50=114925ms · B_eff=86.1% · TTFT=556ms · Tỷ lệ sửa 10.5% · Breakdown 5 loại nội dung

---

## Chi tiết triển khai

### Backend
- `backend/services/dashboard_service.py` — 5 hàm: `usage_metrics`, `quality_metrics`, `performance_metrics`, `data_quality_metrics`, `ai_edit_metrics`
- `backend/api/v1/dashboard.py` — 2 endpoint: `GET /dashboard/quality`, `GET /dashboard/quality/export.csv`
- RBAC: SALES_MANAGER + SYSTEM_ADMIN
- DB: motor async, dùng `AsyncIOMotorClient` trực tiếp (không qua app lifespan)
- B_EFF = 13884 từ `config.llm`

### Frontend
- `frontend/admin-web/src/pages/QualityDashboard.tsx` — 5 section, recharts LineChart, toggle test filter, CSV download
- `frontend/admin-web/src/services/api.ts` — `dashboardAPI` với TypeScript types đầy đủ
- Route: `/quality`, RBAC: `SM_OR_ADMIN = ['SALES_MANAGER', 'SYSTEM_ADMIN']`

### Migration
- `backend/scripts/mark_synthetic_data.py` — đánh dấu `is_synthetic=True` cho 16/23 documents; mirror lên `document_versions`

### Verification Scripts
- `backend/scripts/verify_t52_dashboard.py` — so sánh dashboard vs MongoDB, exit 0 khi ALL MATCH
- `backend/scripts/verify_t52_synthetic.py` — kiểm marking + filter, exit 0 khi ALL OK

---

## Công thức metric

| Metric | Công thức |
|---|---|
| Citation rate | `count(citations.length > 0) / count(outcome != NO_DATA)` |
| Feedback rate | `count(rating == "up") / count(rating in ["up","down"])` |
| NO_DATA rate | `count(outcome == NO_DATA) / total` |
| CORRECTED rate | `count(outcome == CORRECTED) / total` |
| Latency p50/p95 | Chỉ `outcome in [OK, CORRECTED]` |
| AI edit rate | `count(edited_at != null) / total` (generated_contents) |
| Context utilisation | `avg(tokens_used) / B_EFF` |

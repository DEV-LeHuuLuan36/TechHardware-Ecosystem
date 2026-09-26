# T5.3 — RBAC Sweep: Phát hiện bảo mật

## Tóm tắt

Trước T5.3, hệ thống có **28 route** không yêu cầu đăng nhập. Bất kỳ
ai cũng có thể gọi mà không cần token. Tất cả đã được đóng trong
commit `2c3aa74` của T5.3.

## Phương pháp phát hiện

Hai lớp kiểm tra song song:

1. **Static audit** (`scripts/dev/list_unprotected_routes.py`):
   quét AST từng file `backend/api/v1/*.py`, tìm các route không có
   bất kỳ `Depends(...)` nào trong decorator block hoặc signature.

2. **Runtime sweep** (`backend/tests/test_t53_rbac_sweep.py`):
   parametrize toàn bộ route từ `app.openapi()`, gọi HTTP không kèm
   Authorization header, kỳ vọng 401.

Lớp runtime đã phát hiện thêm 6 route mà static regex bỏ sót (đã sửa).

## Danh sách 28 route — trước khi đóng

| Verb | Route | File | Dữ liệu lộ |
|---|---|---|---|
| `GET` | `/api/v1/products/` | products.py | Toàn bộ catalog + giá bán |
| `GET` | `/api/v1/products/featured` | products.py | Sản phẩm nổi bật |
| `GET` | `/api/v1/products/slug/{slug}` | products.py | Chi tiết sản phẩm |
| `GET` | `/api/v1/products/{product_id}` | products.py | Chi tiết sản phẩm |
| `GET` | `/api/v1/categories/` | categories.py | Taxonomy đầy đủ |
| `GET` | `/api/v1/categories/{id}` | categories.py | Chi tiết nhóm |
| `GET` | `/api/v1/specifications/` | specifications.py | Tiêu chuẩn kỹ thuật |
| `GET` | `/api/v1/documents/` | documents.py | Danh sách tài liệu nội bộ |
| `GET` | `/api/v1/documents/{id}` | documents.py | Nội dung tài liệu |
| `GET` | `/api/v1/documents/{id}/versions` | documents.py | Lịch sử phiên bản |
| `GET` | `/api/v1/documents/{id}/versions/{vid}` | documents.py | Nội dung phiên bản |
| `GET` | `/api/v1/documents/{id}/versions/{v1}/diff/{v2}` | documents.py | Diff giữa 2 phiên bản |
| `GET` | `/api/v1/documents/{id}/approval-records` | documents.py | Audit duyệt |
| `GET` | `/api/v1/knowledge/groups` | knowledge.py | Nhóm tri thức nội bộ |
| `GET` | `/api/v1/knowledge/prompts` | knowledge.py | Prompt nội bộ |
| `GET` | `/api/v1/knowledge/matrix/{id}` | knowledge.py | Ma trận kỹ thuật |
| `GET` | `/api/v1/knowledge/matrix/{id}/export/excel` | knowledge.py | Xuất báo cáo nội bộ |
| `POST` | `/api/v1/compatibility/check` | compatibility.py | Check tương thích (free tier abuse) |
| `GET` | `/api/v1/compatibility/compatible-parts` | compatibility.py | Phụ kiện tương thích |
| `POST` | `/api/v1/ai/chat` | ai.py | Gọi LLM — tiêu tốn tài nguyên Ollama |
| `POST` | `/api/v1/ai/generate-customer-reply` | ai.py | Gọi LLM |
| `POST` | `/api/v1/ai/generate-sales-script` | ai.py | Gọi LLM |
| `POST` | `/api/v1/ai/generate-marketing-content` | ai.py | Gọi LLM |
| `POST` | `/api/v1/ai/refresh-context` | ai.py | Xoá cache LLM — DOS vector |
| `GET` | `/api/v1/ai/config` | ai.py | Lộ cấu hình LLM (model, URL) |
| `GET` | `/api/v1/pricing/policies` | pricing.py | Chính sách giá nội bộ (legacy adapter) |
| `POST` | `/api/v1/pricing/policies` | pricing.py | Legacy adapter (đã 410) |
| `DELETE` | `/api/v1/pricing/policies/{id}` | pricing.py | Legacy adapter (đã 410) |

**Tổng: 28 route.** Số 28 = 20 (static) + 8 (runtime phát hiện thêm).

## Bài học

> **Chặn ở giao diện không phải bảo mật — backend phải tự kiểm mọi route.**

Trước T5.3:

- Frontend Sales-Web có thể có header guard hoặc route guard ở phía
  React, làm cho tab `/dashboard` hay `/users` không hiển thị với user
  không đủ quyền. **Đó là UX, không phải bảo mật.** Bất kỳ client nào
  (Postman, curl, script tự động) đều có thể gọi trực tiếp.

- API endpoint cần tự reject: nếu thiếu token thì 401, nếu token hợp
  lệ nhưng role không đủ thì 403. Hai điều kiện đó phải được kiểm
  ngay tại route handler, không ở tầng nào khác.

- Trong 28 route bị đóng, **AI endpoints** là nguy hiểm nhất: một kẻ
  tấn công không cần đăng nhập có thể spam `/ai/chat` để ép Ollama
  (4GB VRAM) nghẽn request, hoặc gọi `/ai/refresh-context` liên tục
  để ép rebuild snapshot. Lỗ hổng này tồn tại từ trước T1.1.

- RBAC helper `core.rbac.require_role(...)` đã có sẵn từ T1.1, nhưng
  nhiều route mới thêm sau đó (T1.2 documents, T1.3 policies, T2.1b
  products) quên gắn. Nguyên nhân gốc: không có bài test nào **tự động
  phát hiện** route mới thiếu auth — chỉ có test cho từng role cụ
  thể. T5.3 đã thêm `test_t53_rbac_sweep.py` làm phao cứu sinh: bất
  kỳ route mới nào thêm mà không gắn `Depends(get_current_user)` sẽ
  fail ngay tại CI.

## Bằng chứng sau khi đóng

```
$ python scripts/dev/list_unprotected_routes.py --strict
Total endpoints scanned: 93
Unprotected (holes):     0

$ pytest tests/test_t53_rbac_sweep.py -q
94 passed, 0 failed
```

`/health`, `/healthz`, `/` và `/auth/login` nằm trong allowlist công
khai (xem `PUBLIC_PATHS` trong `tests/test_t53_rbac_sweep.py`).

## Tài liệu tham chiếu

- `docs/TASKLIST.md §T5.3`
- commit `2c3aa74` — RBAC sweep
- `backend/tests/test_t53_rbac_sweep.py` — runtime guarantee
- `scripts/dev/list_unprotected_routes.py` — static audit

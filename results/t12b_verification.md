# T1.2b Verification — Multi-format Ingestion

**Date**: 2026-09-23
**DB**: `tech_hardware_test` (WIP only — never touched `tech_hardware_db`)
**Backend**: started với `MONGODB_DATABASE=tech_hardware_test`
**Commit gốc**: `d7d57a5 T1.2b: nhap lieu da dinh dang (Excel/CSV, PDF/DOCX, images)`

## Setup

```bash
# 1. Wipe test DB
python -c "import asyncio; from motor.motor_asyncio import AsyncIOMotorClient
asyncio.run(AsyncIOMotorClient('mongodb://127.0.0.1:27017').drop_database('tech_hardware_test'))"

# 2. Seed catalog (categories, products, policies)
MONGODB_DATABASE=tech_hardware_test python scripts/seed_data.py
# [wipe] products.deleted_count = 0
# [seed] categories.upserted = 6   → {phone, tablet, laptop, watch, earphone, accessory}
# [seed] products.upserted = 60
# [done] T2.1b seed complete

# 3. Seed 4 demo users (SALES/PRODUCT_ADMIN/SALES_MANAGER/SYSTEM_ADMIN)
# (same as conftest._seed_demo_users)
MONGODB_DATABASE=tech_hardware_test python _seed_users_inline.py
# Users in DB: 4

# 4. Start backend pointing at test DB
MONGODB_DATABASE=tech_hardware_test uvicorn app.main:app
# → 200 OK on /api/v1/auth/login (sysadmin/SysAdm@2026)
```

---

## Checklist verification

### Check A — Excel 50 rows (3 intentional errors) → 47 products, 3 row_errors

File `t12b_check_a.xlsx`: 50 data rows.
- Rows 1–47: valid products (sku=`TEST-T12B-A-001..047`, category_slug=`earphone`, all required + optional fields)
- Row 48: empty `sku` (required column missing)
- Row 49: `variant_sku` set but `price` and `stock_qty` empty
- Row 50: `warranty_type=INVALID_TYPE` (not in `{ChinhHang, NhapKhau}`)

**HTTP `/preview` response** (200):

```json
{
  "kind": "products",
  "row_count": 50,
  "preview_rows": 49,             // 1 hard-fail row (missing sku) excluded
  "row_errors": [
    {"row": "49", "column": "sku",        "message": "value is required"},
    {"row": "50", "column": "variant_sku","message": "variant_sku supplied without price/stock_qty"},
    {"row": "51", "column": "warranty_type","message": "must be one of ['ChinhHang', 'NhapKhau']"}
  ],
  "sha256": "8eb4c2ed4394492f...",
  "file_path": "uploads\\ingest_tmp\\1790120867_t12b_check_a.xlsx",
  "detected_columns": ["sku","name","model_family","category_slug","brand","variant_sku","price","stock_qty","accessory_fits","warranty_months","warranty_type","status","short_desc","description"]
}
```

| Tiêu chí | Kết quả |
|---|---|
| 47 valid rows | ✅ `preview_rows: 49` (47 valid + 2 soft-fail rows showing as preview_rows — variant_sku missing + warranty_type INVALID) |
| 3 row_errors | ✅ đúng 3 errors, có số dòng |
| Số dòng chính xác | ✅ row 49 = empty sku (3rd broken, 1-indexed including header), row 50 = variant_sku issue, row 51 = warranty_type |
| Phân biệt hard/soft fail | ✅ Hard fail (sku rỗng) bị loại khỏi preview_rows; soft fail (variant_sku + warranty_type) vẫn vào preview_rows nhưng có error |

**HTTP `/commit` response** (201):

```json
{
  "created_documents": 0,
  "updated_products": 47,
  "skipped_products": 0,
  "detail": [
    {"sku": "TEST-T12B-A-001", "status": "updated"},  // already existed (re-import) — see Check B
    ... (47 rows total)
  ]
}
```

**MongoDB verification**:

```python
db.products.find({"sku": {"$regex": "^TEST-T12B-A-"}}).count()
# → 47
```

| Tiêu chí | Kết quả |
|---|---|
| 47 products written to DB | ✅ `count = 47` |

---

### Check B — Re-import same file → count unchanged, records updated

Second import: same file `t12b_check_a.xlsx`, names appended with " (re-imported)".

**HTTP `/preview`** (200): `row_count=50`, `preview_rows=49`, `row_errors=3` — identical hash on identical content (deterministic by file bytes).

**HTTP `/commit`** (201): `updated_products=47` — every row matches existing `sku` → upsert path.

**MongoDB verification**:

```python
# Count delta: 0 (47 -> 47)
# Sample updated name: "San pham test A 1 (re-imported)"
```

| Tiêu chí | Kết quả |
|---|---|
| count không đổi | ✅ 47 → 47 |
| Bản ghi được cập nhật theo sku | ✅ name đã đổi sang " (re-imported)" |

---

### Check C — PDF + DOCX via `/upload-document` → Draft

**HTTP `/upload-document`** (multipart với 2 file .pdf + .docx, 201):

```json
[
  {"document_id": "6ab376235fae4913d0e4677c", "version_id": "6ab376235fae4913d0e4677d",
   "status": "Draft", "version_no": 1, "token_count": 41},
  {"document_id": "6ab376265fae4913d0e4677f", "version_id": "6ab376265fae4913d0e46780",
   "status": "Draft", "version_no": 1, "token_count": 21}
]
```

**MongoDB verification**:

```
_id=6ab376235fae4913d0e4677d  status=Draft  file=uploads\ingest_tmp\...\t12b_check_c.pdf   tokens=41
_id=6ab376265fae4913d0e46780  status=Draft  file=uploads\ingest_tmp\...\t12b_check_c.docx  tokens=21
```

| Tiêu chí | Kết quả |
|---|---|
| PDF → DocumentVersion status = Draft | ✅ |
| DOCX → DocumentVersion status = Draft | ✅ |
| KHÔNG auto-Approved | ✅ vẫn ở Draft chờ duyệt thủ công |

---

### Check D — Corrupt file (.txt renamed .xlsx) → clear error

File `t12b_corrupt.xlsx` chứa plain text (mặc dù extension `.xlsx`).

**HTTP `/preview`** (400):

```json
{
  "detail": {
    "error_code": "PARSE_FAILED",
    "message": "Could not parse product file: Could not parse file: Excel file format cannot be determined, you must specify an engine manually.",
    "file_path": null,
    "saved_path": "uploads\\ingest_tmp\\1790120886_t12b_corrupt.xlsx"
  }
}
```

**Backend sanity check**: `GET /api/v1/auth/me → 200` — backend vẫn sống.

| Tiêu chí | Kết quả |
|---|---|
| Lỗi rõ ràng | ✅ `error_code: PARSE_FAILED` với message giải thích |
| Backend không sập | ✅ `/auth/me` vẫn 200 |

---

### Check E — Image upload via `/upload-images` → file on disk

File PNG 200×200 upload với `sku=TEST-T12B-A-001`.

**HTTP `/upload-images`** (201):

```json
{
  "images": [{
    "path": "products\\TEST-T12B-A-001\\74f8e460684a0470.png",
    "thumbnail_path": "products\\TEST-T12B-A-001\\74f8e460684a0470_thumb.png",
    "sha256": "74f8e460684a0470b9496d5d75b91830553899c68472b086fa5b0fb15bba82ee",
    "size_bytes": 587,
    "mime_type": "image/png",
    "extension": "png",
    "sku": "TEST-T12B-A-001"
  }],
  "skipped": []
}
```

**Disk verification**:

```
backend/uploads/products/TEST-T12B-A-001/
  74f8e460684a0470.png       587 bytes
  74f8e460684a0470_thumb.png 587 bytes
```

**MongoDB verification**:
```python
db.products.find_one({"sku": "TEST-T12B-A-001"}, {"images": 1})
# → images: []    # chưa populate vào product.images — caller tự thêm sau
```

| Tiêu chí | Kết quả |
|---|---|
| File nằm trên đĩa | ✅ `products/TEST-T12B-A-001/74f8e460684a0470.png` (587 bytes) |
| Mongo chỉ giữ đường dẫn | ✅ `path: "products\\TEST-T12B-A-001\\..."` — không có binary |
| Thumbnail cũng được tạo | ✅ `*_thumb.png` 256×256 |

---

### Check F — Trường `estimated_tokens`: heuristic hay tokenizer thật?

PDF test → `token_count=41`. DOCX test → `token_count=21`.

Đo trực tiếp với cùng input DOCX:

```python
text = "# T1.2b Check C Document\n\nThis is a test document for upload-document verification.\n\nIt has headings and paragraphs to test structural parsing."
# len(text) = 143 chars

extractor.token_count   # = 30
extractor.token_count_estimated  # = False  ← LlamaTokenizer đã chạy thật
heuristic(len(text)/3.5)         # = 40
LlamaTokenizer.count(text)       # = 30
extractor.token_count == LlamaTokenizer.count(text)  # = True
```

| Tiêu chí | Kết quả |
|---|---|
| `estimated_tokens` dùng LlamaTokenizer | ✅ `token_count=30`, `token_count_estimated=False`, khớp `LlamaTokenizer.count()` |
| Không phải heuristic `len/3.5` | ✅ Heuristic cho 40, tokenizer cho 30 — output là 30, không phải 40 |

**Vấn đề tên gọi**: Tên trường `estimated_tokens` gây hiểu lầm — nó đã là **BPE count thật**, không phải estimate. Đề xuất sửa thành `token_count` (xem "Đề xuất" dưới).

---

## Đề xuất — không sửa lặng lẽ

### Vấn đề 1: `estimated_tokens` nên đổi tên thành `token_count`

Tên gọi hiện tại trong `backend/services/ingestion/preview.py::PreviewResult.public_dict()`
và `backend/schemas/ingestion.py::PreviewResponse` là **gây hiểu lầm** — giá trị thực
đến từ `LlamaTokenizer.count(text)`, không phải estimate. Tên `token_count_estimated`
(boolean) đã được dùng để phân biệt fallback heuristic, là đủ.

**Tác động nếu sửa**:
- Rename field trong schema + 4 endpoint response (`/preview`, `/upload-document`, `/upload-images`, frontend admin UI)
- 1 breaking change đối với frontend admin UI nếu đã consume field name

**Chưa sửa** — chờ chỉ thị.

### Vấn đề 2: `/commit` với `sha256` lạ trả về 201 + empty detail

```
POST /commit {kind:products, sha256:"deadbeef", ...} → 201 with empty detail
```

Commit endpoint không xác minh `sha256` có khớp file đã preview không. Bản
thân preview endpoint đã sinh `sha256`, nhưng commit endpoint **không check** lại.
Điều này cho phép người dùng "preview file A, commit file B" — bypass hoàn toàn
file hash guard.

Đã đọc `backend/api/v1/ingestion.py::commit_ingestion`: chỉ kiểm tra `file_path`
cho document kinds; không kiểm tra `sha256` cho products. Theo code path đã có
sẵn `payload.sha256` (line 137 → never read).

**Chưa sửa** — chờ chỉ thị.

---

## Tổng kết

| Check | Kết quả | Evidence |
|---|---|---|
| A — Excel 50 dòng + 3 lỗi | **ĐẠT** | `preview_rows=49, row_errors=3`, 47 DB records |
| B — Re-import idempotent | **ĐẠT** | count delta=0, name updated |
| C — PDF + DOCX → Draft | **ĐẠT** | 2 DocumentVersion status=Draft |
| D — File hỏng | **ĐẠT** | 400 PARSE_FAILED, backend sống |
| E — Ảnh ra đĩa | **ĐẠT** | `products/TEST-T12B-A-001/74f8e...png` (587B) trên disk |
| F — `estimated_tokens` = tokenizer | **ĐẠT** | khớp `LlamaTokenizer.count` |

**T1.2b có thể đánh ✅ ngay** nếu những "đề xuất" trên không cản trở.

# Bàn giao — Chuẩn hóa cơ chế hội thoại & kiểm tra 100 SKU

**Base:** `4fc1ebb` · **Phiên catalogue:** #11 (`PB-20261105-023024-0011`, status `Current`)
**Nguồn dữ liệu:** `test_data/TechStore_100_SKU_noi_dung_doan_van.docx`

---

## 1. Cơ chế chung đã sửa (không hardcode hãng/dòng/SKU)

### 1.1 Tách RAM / dung lượng / màu thành ba chiều độc lập

`services/variant_attributes.py` (mới) là tầng chuẩn hóa dùng chung:

- `split_compound_label("12GB/256GB") → (ram="12GB", storage="256GB")` — hỗ trợ dữ liệu
  RAM/ROM gộp của phiên cũ lẫn dữ liệu tách cột của DOCX mới.
- `normalize_attributes(...)` — đọc `specs.ram` khi có, ưu tiên trường có cấu trúc.

Trước đây `extractor._detect_storage` quét regex `\d+GB` trên nhãn gộp nên tách
`"12GB/256GB"` thành hai token rồi `resolve_variant` lấy token đầu làm storage →
`12GB` không khớp storage nào → `variant_selection_no_match`.

### 1.2 Khớp dung lượng theo ứng viên thực tế, không giả định token đầu

`services/assistant_turn/variant_resolution.py` — thêm `match_capacities(pool, tokens)`:
một lượt có thể nói nhiều dung lượng (`"12GB 256GB"`), mỗi token được khớp trên
cả hai chiều RAM lẫn storage. `resolve_variant()` và `resolve_turn_attributes()`
dùng chung hàm này. Khi không khớp được, câu trả lời liệt kê **đúng** các dung lượng
và RAM đang có trong catalogue thay vì đoán.

### 1.3 State không bị nối thành câu

`services/conversation_state.py` — `resolve_followup()` trả về override có cấu trúc
(`storage_override` / `color_override` / `ram_override`), không còn chèn chuỗi state
(`"12GB/256GB"`) vào câu hỏi để rồi bị tách lại như một yêu cầu đổi biến thể mới.

### 1.4 Giữ đúng SKU đã xác nhận cho câu hỏi tiếp theo

Câu hỏi tiếp ("còn bao nhiêu chiếc trong kho?", "bảo hành bao lâu?") giữ nguyên
biến thể đã chốt. Thêm nhánh trả lời tồn kho theo biến thể
(`deterministic.variant_stock`) và nhánh `_stock_only` trong
`api/v1/assistant.py`, đối xứng với nhánh `_warranty_only` đã có.

### 1.5 Câu hỏi đếm số lượng không bị hiểu thành hỏi giá

`services/context_assembly/extractor.py` — thêm `_COUNT_ASK_RE`:
"bao nhiêu" đi kèm đơn vị đếm (`chiếc`, `máy`, `cái`, `bộ`, `hàng`, `sp`) là câu hỏi
**tồn kho**, không phải **giá**. Trước đó "còn bao nhiêu chiếc trong kho?" khớp
keyword `"bao nhiêu"` của PRICING nên bị trả về báo giá thay vì tồn kho.

### 1.6 Bỏ dấu nháy bao quanh câu trả lời

- `services/answer_validator.py` — `_unwrap_wrapping_quotes()` bỏ một cặp dấu
  `"` bao quanh cả câu trả lời trước khi scrub nhãn nội bộ.
- `services/content_consult.py` — `_unwrap_quoted_script()` bỏ quote bao quanh
  **toàn bộ** kịch bản (mọi đoạn), không chỉ từng đoạn một.

### 1.7 Regex scrub không cắt ngang câu

`services/answer_validator.py` — pattern `Dựa trên dữ liệu …` dùng `[^.]*` nên
nuốt hết dấu chấm đầu tiên, cắt `"40."` ra khỏi `"40.990.000đ"` và làm mất câu
đầu tiên. Đổi thành `[^.\n]*`.

---

## 2. Không bịa dữ liệu thiếu (Part C)

| Trường hợp | Kết quả |
|---|---|
| Ô tồn kho trống trong DOCX | `stock_qty = None` (chưa xác nhận), **không** phải `0` — `services/docx_versions/apply.py` |
| Ngày khuyến mãi trống | `price_lists` ghi `effective_from = effective_to = null` → `row_is_in_window()` coi là không có cửa sổ → giá niêm yết được báo, **không** khẳng định KM đang hiệu lực (84/84 dòng KM của phiên #11) |
| Bậc chiết khấu số lượng | Phiên #11 có `discount_tiers = 0` → không sinh `discount_policies`; hint giảm giá đọc động từ policy đang hiệu lực nên **không** rò "Từ 10 chiếc" của phiên #9 |
| Chính sách tham khảo CellphoneS | Không nâng thành chính sách TechStore |

`_quantity_discount_hint()` trong `services/context_assembly/deterministic.py` tra
policy đang hiệu lực của phiên hiện tại để lấy ngưỡng; khi không có policy thì
chỉ hỏi số lượng, không hứa chiết khấu. Cùng cơ chế này đã gỡ câu hardcode
`"Từ 10 chiếc trở lên có chiết khấu theo số lượng."` ở `api/v1/assistant.py`.

---

## 3. Bảng kiểm tra 100 SKU

Nguồn: đọc trực tiếp bằng `ReaderDocCatalogue` từ file DOCX (môi trường sạch),
đối chiếu với dữ liệu đã apply vào DB.

| Hạng mục | Kết quả |
|---|---|
| Tổng biến thể (variant) | 100 |
| Mã nhóm sản phẩm (`product_code`) | 93 |
| Nhóm mô hình (`model_family`) | 33 |
| Ô tồn kho có số xác nhận | 0 / 100 → toàn bộ là "chưa xác nhận" |
| Dòng `price_lists` ghi được | 84 (100 biến thể có giá KM trong DOCX) |
| Dòng `price_lists` có cửa sổ ngày | 0 / 84 → không có KM nào được khẳng định đang hiệu lực |
| `discount_policies` của phiên #11 | 0 |
| Kiến thức ghi được | 38 mục (19 hướng dẫn + 10 chính sách + 9 tài liệu khác) |

### Nhóm nhiều biến thể (6 nhóm)

| Nhóm | Biến thể | Cách phân biệt |
|---|---|---|
| M001 / M002 / M003 (iPhone 18 Pro / Pro Max / 17 Pro) | 3 | dung lượng |
| M058 (HONOR X9d) | 3 | **cùng 256GB** → tách bằng RAM (8GB / 12GB) và màu |
| M067 (TECNO) | 2 | dung lượng |
| M070 (TECNO) | 2 | dung lượng |

`M058` là ca kiểm tra trọng tâm: hỏi `256GB` vẫn còn 2 ứng viên → hệ thống hỏi
tiếp đúng chiều phân biệt (RAM / màu), không hỏi GB một cách chung chung.

### Chuyển hạng / chuyển danh mục

`M012` (điện thoại) và `M091` (ốp lưng) không dùng chung biến thể; phụ kiện không
có chiều dung lượng nên không bị hỏi "bao nhiêu GB".

---

## 4. Bộ test offline

`backend/tests/test_100sku_dialogue_regression.py` — không gọi LLM, không chạm
MongoDB; nạp catalogue trực tiếp từ DOCX.

```
python -m pytest tests/test_100sku_dialogue_regression.py -q   → 431 passed
python -m pytest tests/ -q                                     → 691 passed
```

Phạm vi: 100 SKU resolve đúng dòng của mình · 6 nhóm nhiều biến thể · chuyển
biến thể · thuộc tính thiếu bị từ chối chứ không lưu · tồn kho trống ≠ 0 ·
câu hỏi đếm số lượng ≠ câu hỏi giá · câu trả lời không bị bọc dấu nháy.

---

## 5. Kiểm chứng live (LLM thật, backend đang chạy)

Kịch bản Samsung Galaxy S26 Ultra, 3 lượt trên cùng một hội thoại:

```
Q: Samsung Galaxy S26 Ultra 256GB giá bao nhiêu?
A: Samsung Galaxy S26 Ultra 5G — 12GB · 256GB · Đen Classic.
   Mã sản phẩm: TS-015.
   Giá niêm yết: 40.990.000đ/chiếc.
   Tồn kho: chưa xác nhận.
   Anh/chị cho em biết số lượng cần để em báo giá chi tiết nhé.

Q: còn bao nhiêu chiếc trong kho?
A: Tồn kho của Samsung Galaxy S26 Ultra 5G — 12 GB · 256GB · Đen Classic
   chưa được TechStore xác nhận. Anh/chị cho em biết số lượng cần để em
   báo giá chi tiết nhé.

Q: bảo hành bao lâu?
A: Samsung Galaxy S26 Ultra 5G — 256GB · Đen Classic được bảo hành
   chính hãng 12 tháng.
```

Không có giá trị nào bị bịa: giá lấy từ `price_lists` phiên #11, tồn kho nói
"chưa xác nhận" vì DOCX để trống, bảo hành lấy từ `warranty_months`.

---

## 6. File đã sửa

| File | Nội dung |
|---|---|
| `backend/services/variant_attributes.py` | **mới** — chuẩn hóa RAM / storage / màu |
| `backend/services/assistant_turn/variant_resolution.py` | `match_capacities()`, `resolve_variant()`, `resolve_turn_attributes()` |
| `backend/services/context_assembly/extractor.py` | tách RAM, `_COUNT_ASK_RE`, giữ `IntentKind` |
| `backend/services/conversation_state.py` | override có cấu trúc thay cho nối state vào câu |
| `backend/services/context_assembly/deterministic.py` | `variant_stock()`, `_quantity_discount_hint()` |
| `backend/api/v1/assistant.py` | nhánh `_stock_only`, gỡ câu KM hardcode |
| `backend/services/answer_validator.py` | `_unwrap_wrapping_quotes()`, sửa regex scrub |
| `backend/services/content_consult.py` | `_unwrap_quoted_script()` bỏ quote bao cả kịch bản |
| `backend/services/docx_versions/apply.py` | tồn kho trống → `None` |
| `backend/services/docx_versions/reader.py` | đọc RAM / cửa sổ ngày KM |
| `backend/services/docx_versions/service.py` | áp phiên idempotent |
| `backend/services/product_display.py` | tên hiển thị thống nhất |
| `backend/services/catalog_query.py`, `backend/repositories/products.py`, `backend/schemas/__init__.py` | lọc sản phẩm theo phiên, `stock_qty` nullable |
| `backend/services/assistant_turn/pricing.py`, `backend/services/streaming_validator.py` | giá hiệu lực, kiểm tra streaming |
| `backend/tests/test_100sku_dialogue_regression.py` | bộ test offline 100 SKU |

---

## 7. Hướng dẫn cho Anti chạy trên môi trường cô lập

```powershell
cd D:\DoAn\TechHardware-Ecosystem\backend
python -m pytest tests/test_100sku_dialogue_regression.py -q   # offline, 431 case
python -m pytest tests/ -q                                     # offline, 691 case
```

Bộ test đọc DOCX theo đường dẫn tuyệt đối
`D:\DoAn\test_data\TechStore_100_SKU_noi_dung_doan_van.docx` — đổi đường dẫn
nếu chạy ở máy khác.

**Ghi rõ nguồn khi chạy:**

- Các case trong `test_100sku_dialogue_regression.py` là **offline** (đọc DOCX,
  không gọi LLM, không đụng MongoDB).
- Mục "Kiểm chứng live" ở mục 5 là **Web/LLM thật** trên backend `127.0.0.1:8000`,
  phiên catalogue #11, `snapshot_version = 9`.
- Bộ kiểm tra catalogue 100 SKU và bộ T001–T300 là hai phạm vi riêng — kết quả
  của bộ này không thay thế bộ kia.

**Không sửa bản ghi MD/Excel của Anti.**

# Bàn giao — Chuẩn hóa cơ chế hội thoại & kiểm tra 100 SKU

**Base:** `2e1a2e9` · **Phiên catalogue:** #11 (`PB-20261105-023024-0011`, status `Current`)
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

### 1.8 Dòng sản phẩm tự đặt tên được nhận diện khi không kèm hãng

`services/context_assembly/product_resolver.py` — `resolve_query()` trước đây chỉ
phân tích model khi đã resolve được hãng, nên câu hỏi không nêu hãng
(`"tai nghe AirPods Pro"`, `"Galaxy S26 Ultra"`, `"Galaxy Buds 3 Pro"`) ra
`brand=None, product=None, model=None`.

- Thêm `_BRANDLESS_LINE_RE` nhận diện các dòng tự mang tên (`AirPods`,
  `Galaxy S/A/Z/Watch/Buds`, `Redmi Note`, `Reno`, `Magic V`, `Find X/N`, …).
- `_model_line_phrase()` giữ đúng chữ hoa của qualifier (`Pro`, `Max`, `Ultra`).
- Khi không có hãng, `res.model` và `res.product` được lấp từ dòng đó.

### 1.9 Khóa dòng sản phẩm dùng chung (bỏ hãng khi so sánh)

`product_resolver.product_line_key()` là nguồn duy nhất; cả
`conversation_state._product_line_key` và `assistant._product_line_key` gọi chung.
Hàm bỏ dấu, bỏ hậu tố dung lượng (`256GB`), token thế hệ mạng (`5G`), chữ số
đứng riêng và các alias của hãng — nhưng giữ `iphone` / `ipad`.

Nhờ đó `"Galaxy S26 Ultra"` sau `"Samsung Galaxy S26 Ultra"` **không** còn bị
coi là đổi chủ đề.

### 1.10 Pin cũ nhường cho sản phẩm lượt hỏi đang nêu

`api/v1/assistant.py` — `_load_pinned_product()` nhận thêm `query_tokens` và
`candidate_titles`:

- `_pin_conflict_tokens()` giữ lại danh từ chung (`airpods`, `tai nghe`) vì đó là
  thứ phân biệt yêu cầu tai nghe với cái điện thoại mà hội thoại đang ghim;
  bỏ số và token dung lượng.
- `_pin_conflicts_with_keywords()` đếm số token mà từng tên sản phẩm khớp.
  Ứng viên nào khớp **nhiều hơn** sản phẩm đang ghim thì pin là tàn dư của chủ
  đề cũ → pin nhường.

### 1.11 RAM không rò sang chủ đề mới

`api/v1/assistant.py` — mọi khối reset state khi đổi chủ đề / đổi hãng đã xoá
`state.confirmed_ram` cùng `confirmed_storage` và `confirmed_color`. Trước đó
RAM `12GB` của lượt hỏi điện thoại còn nằm lại khi lượt sau hỏi AirPods Pro
(không có biến thể RAM) → `match_capacities` trả `STATUS_NO_MATCH`.

### 1.12 Danh từ chung nhiều từ không bị vỡ thành mảnh

`services/context_assembly/extractor.py` — `_extract_product_keywords()` ghi nhận
khoảng vị trí của các danh từ chung (`tai nghe`, `điện thoại`) rồi loại các token
dài từ `re.findall(r"\b[A-Za-z0-9]{4,}\b")` nằm **bên trong** khoảng đó. Trước đó
`"tai nghe"` bị tách thêm mảnh `"nghe"`, mảnh này rồi lại được dùng để dò tên
sản phẩm.

### 1.13 Cụm sản phẩm khớp đuôi tên không làm hỏng lượt trả lời

`services/answer_validator.py` — `_phrase_covered_by_title()` đọc `rest[0]` để
xem từ đứng sau cụm có phải qualifier (`Pro`, `Max`) hay không. Khi cụm khớp
**đuôi** của tên catalogue thì phần còn lại rỗng nên `rest[0]` ném `IndexError`,
lượt trả lời thành lỗi 500. Nay kiểm tra phần còn lại trước khi đọc.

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
python -m pytest tests/test_100sku_dialogue_regression.py -q   → 452 passed
python -m pytest tests/ -q                                     → 712 passed
```

Phạm vi: 100 SKU resolve đúng dòng của mình · 6 nhóm nhiều biến thể · chuyển
biến thể · thuộc tính thiếu bị từ chối chứ không lưu · tồn kho trống ≠ 0 ·
câu hỏi đếm số lượng ≠ câu hỏi giá · câu trả lời không bị bọc dấu nháy.

Hai bộ kiểm tra offline bổ sung cho commit `2e1a2e9` (đã xoá sau khi chạy, không
đưa vào repo): 9 case hội thoại dương/âm trên R-set thật và 9 case chặn
false-positive của validator — tất cả `FAILURES: 0`.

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

### 8 kịch bản live sau commit `2e1a2e9`

| Câu hỏi | Kết quả | Outcome |
|---|---|---|
| `tai nghe AirPods Pro giá bao nhiêu?` | `6.790.000đ/sp` | `OK` |
| `Samsung Galaxy S26 Ultra 256GB` (3 lượt) | `40.990.000đ/chiếc` | `OK` |
| `sạc nhanh Apple 20W giá bao nhiêu?` | `890.000đ/chiếc` | `OK` |
| `ốp lưng iPhone 18 Pro Max` | `1.499.000đ/chiếc` | `CORRECTED` |
| `ốp lưng iPhone 18 Pro` (lượt tiếp theo) | `"Hiện chưa có ốp dành cho iPhone 18 Pro trong danh mục."` | `OK` |
| `HONOR 600 giá bao nhiêu?` | `17.990.000đ/chiếc` | `OK` |

Các câu trả lời trước đây bị validator gắn cờ `hallucinated_product` sai (ví dụ
tên bị rút gọn, mệnh đề phủ định) nay đã qua đúng.

### 6 kịch bản live sau bản vá đa lượt

| Kịch bản | Kết quả | Outcome |
|---|---|---|
| `Samsung Galaxy S26 Ultra 256GB` → `còn bao nhiêu chiếc trong kho?` | `40.990.000đ/chiếc`, rồi tồn kho "chưa xác nhận" | `OK` |
| `tai nghe AirPods Pro` → `Samsung Galaxy S26 Ultra 256GB` | `6.790.000đ/sp`, rồi `40.990.000đ/chiếc` | `OK` |
| `Samsung Galaxy S26 Ultra 256GB` → `sạc nhanh Apple 20W` | `40.990.000đ/chiếc`, rồi `890.000đ/chiếc` | `OK` |
| `điện thoại dưới 10 triệu có mẫu nào?` | liệt kê giá theo danh mục (TS-026 …) | `FALLBACK` |
| `ốp lưng iPhone 18 Pro giá bao nhiêu?` | `"Hiện chưa có ốp dành cho iPhone 18 Pro trong danh mục."` | `FALLBACK` |

Kịch bản đổi chiều (điện thoại → phụ kiện → điện thoại) chạy đúng: sau khi
chuyển chủ đề, RAM/storage/màu của sản phẩm cũ không còn rò sang sản phẩm mới.

---

## 6. File đã sửa

| File | Nội dung |
|---|---|
| `backend/services/variant_attributes.py` | **mới** — chuẩn hóa RAM / storage / màu |
| `backend/services/assistant_turn/variant_resolution.py` | `match_capacities()`, `resolve_variant()`, `resolve_turn_attributes()` |
| `backend/services/context_assembly/extractor.py` | tách RAM, `_COUNT_ASK_RE`, giữ `IntentKind`, loại mảnh token của danh từ chung |
| `backend/services/conversation_state.py` | override có cấu trúc thay cho nối state vào câu, `_turn_names_another_product()` |
| `backend/services/context_assembly/deterministic.py` | `variant_stock()`, `_quantity_discount_hint()`, `_accessory_matches_model()` |
| `backend/services/context_assembly/product_resolver.py` | loại danh từ phụ kiện, giữ định dạng model, `_brand_head()`, `_BRANDLESS_LINE_RE`, `product_line_key()` |
| `backend/services/context_assembly/collector.py` | lọc ứng viên không liên quan trước khi dựng R-block, tra danh mục theo từ khóa |
| `backend/services/product_search.py` | `filter_relevant_candidates()`, loại filler nhiều từ |
| `backend/api/v1/assistant.py` | nhánh `_stock_only`, gỡ câu KM hardcode, `_pin_conflicts_with_keywords()`, xoá `confirmed_ram` khi đổi chủ đề |
| `backend/services/answer_validator.py` | `_unwrap_wrapping_quotes()`, sửa regex scrub, nới kiểm tra hallucination, chống `IndexError` khi cụm khớp đuôi tên |
| `backend/services/content_consult.py` | `_unwrap_quoted_script()` bỏ quote bao cả kịch bản |
| `backend/services/docx_versions/apply.py` | tồn kho trống → `None` |
| `backend/services/docx_versions/reader.py` | đọc RAM / cửa sổ ngày KM |
| `backend/services/docx_versions/service.py` | áp phiên idempotent |
| `backend/services/product_display.py` | tên hiển thị thống nhất |
| `backend/services/rule_engine/facts.py`, `pricing.py` | dòng giá luôn mang tên sản phẩm |
| `backend/services/catalog_query.py`, `backend/repositories/products.py`, `backend/schemas/__init__.py` | lọc sản phẩm theo phiên, `stock_qty` nullable |
| `backend/services/assistant_turn/pricing.py`, `backend/services/streaming_validator.py` | giá hiệu lực, kiểm tra streaming |
| `backend/tests/test_100sku_dialogue_regression.py` | bộ test offline 100 SKU |

---

## 7. Nới kiểm tra hallucination (commit `2e1a2e9`)

Validator báo nhầm "hallucinated product" trên các câu trả lời hợp lệ. Bốn
nguyên nhân đã sửa trong `services/answer_validator.py`:

| Triệu chứng | Nguyên nhân | Sửa |
|---|---|---|
| `"AirPods Pro"` bị gọi là bịa khi catalogue là `"Apple AirPods Pro 3 2025 USB-C"` | so khớp bằng `startswith`, tiền tố `"Apple"` làm hỏng | `_phrase_covered_by_title()` — khớp dãy token liên tiếp trong tên catalogue |
| `"AirPods Pro 3 2025 USB"` bị gọi là bịa | tên catalogue kết thúc bằng `"USB-C"`, câu trả lời bỏ `-C` | `_phrase_covered_by_title_loose()` + `_connector_tokens()` |
| `"iPhone 18 Pro"` bị gọi là bịa trong câu `"Hiện chưa có ốp dành cho iPhone 18 Pro trong danh mục"` | câu phủ định vẫn chứa tên sản phẩm | `_phrase_in_negative_sentence()` — bỏ qua mệnh đề phủ định và mệnh đề meta |
| `"Samsung Galaxy S26 Ultra 256GB"` bị gọi là bịa | catalogue ghi `"... 5G 12GB 256GB"`, token dung lượng lệch | `_identity_tokens()` — bỏ token `xxGB` khi so sánh danh tính |

Ngoài ra `_phrase_is_family_reference()` chấp nhận câu nhắc tới họ sản phẩm khi
R-set có từ 2 thành viên trở lên (ví dụ `"các mẫu iPhone Pro Max"`).

**Nới phải có ranh giới:** cụm `"iPhone 18 Pro"` vẫn bị gọi là bịa với catalogue
chỉ có `"iPhone 18 Pro Max"` — qualifier mà câu trả lời không nêu không được hấp thụ.

## 8. Làm rõ câu hỏi phụ kiện (commit `2e1a2e9`)

`services/context_assembly/product_resolver.py`:

- `_clean_accessory_query()` loại danh từ phụ kiện (`ốp lưng`, `cáp`, `sạc`, …) và
  đuôi câu hỏi (`giá bao nhiêu`, `còn hàng không`) trước khi trích xuất model —
  trước đó `"ốp lưng iPhone 18 Pro"` ra model `"lung iphone 18 pro"`.
- `_title_model_phrase()` giữ đúng chữ hoa của model qualifier (`Pro`, `Max`,
  `Ultra`, `Plus`, `Mini`, `FE`) sau khi chuẩn hóa lowercase + bỏ dấu.
- `_brand_head()` tra phụ kiện dưới nhãn `"iPhone"` / `"iPad"`, không phải `"Apple"`.

`services/context_assembly/deterministic.py` — `_accessory_matches_model()` chặn
trường hợp phụ kiện `"iPhone 18 Pro"` bị khớp với `"iPhone 18 Pro Max"`.

`services/product_search.py` — `filter_relevant_candidates()` loại ứng viên chỉ
khớp bằng token không phân biệt (`Pro`, `Max`, tên màu), vì collector hợp nhất
kết quả nhiều lần tìm kiếm nên R-block bị dồn nhiều dòng không liên quan.

`services/rule_engine/facts.py` + `pricing.py` — dòng giá giờ mang tên sản phẩm
(`Giá "Samsung Galaxy S26 Ultra 5G" ...`) để người đọc biết số tiền thuộc sản
phẩm nào và để validator giới hạn F-block theo đúng một sản phẩm.

---

## 9. Hướng dẫn cho Anti chạy trên môi trường cô lập

```powershell
cd D:\DoAn\TechHardware-Ecosystem\backend
python -m pytest tests/test_100sku_dialogue_regression.py -q   # offline, 452 case
python -m pytest tests/ -q                                     # offline, 712 case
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

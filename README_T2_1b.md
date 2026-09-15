# T2.1b — Domain Switch Notes

T2.1b chuyển domain dự án từ **linh kiện PC lắp ráp** sang **thiết bị
công nghệ nguyên bộ** (điện thoại, máy tính bảng, laptop, đồng hồ,
tai nghe, phụ kiện).

## Những gì đã thay đổi

### Schema sản phẩm (`backend/schemas/__init__.py`)

**BỎ:**
- `socket`, `memory`, `tdp_watts`, `form_factor` (compatibility_tags)
- `price` scalar
- `stock` scalar
- `warranty_months` (đã chuyển thành `warranty{}`)
- `specifications` Dict (đã chuyển thành `specs[]`)

**THÊM:**
- `sku` — BR-04 unique SKU ở cấp model
- `model_family` — "iPhone 18 Pro", "Galaxy S26 Ultra"
- `variants[]` — mỗi tổ hợp (dung lượng × màu × thị trường) có
  `variant_sku`, `price`, `stock_qty` riêng
- `accessory_fits[]` — danh sách `model_family` mà phụ kiện vừa
- `warranty{}` — `{months, type: ChinhHang|NhapKhau, conditions_doc_id}`
- `specs[]` — mảng `{key, value, unit, normalized_value}`

### Rule Engine

**XOÁ:**
- `services/rule_engine/power.py` — không còn khái niệm công suất PSU
- Các check socket/RAM type/form factor cho PC Builder

**GIỮ NGUYÊN:**
- `services/rule_engine/pricing.py` — bậc chiết khấu và BR-04/BR-06/BR-07
  vẫn đúng cho domain mới. Rule Engine tính tiền không đổi.

**MỚI:**
- `services/rule_engine/check_accessory_fits` — ốp/dây đồng hồ vừa model?
- `services/rule_engine/check_charger_wattage` — củ sạc có đủ W?
- `services/rule_engine/check_band_size` — dây đồng hồ khớp vỏ?
- `services/rule_engine/check_cable_type` — cáp khớp cổng thiết bị?
- `services/rule_engine/warranty.py` — resolve_warranty(product)
- `services/rule_engine/stock.py` — check_stock_sufficient(product, qty)

### `facts.py`

Sinh 4 khối: TƯƠNG THÍCH, BẢO HÀNH, TỒN KHO, GIÁ & CHIẾT KHẤU.

BR-05 (`status=Discontinued` → blocker) vẫn được tôn trọng: sản phẩm
Discontinued phát blocker line, KHÔNG phát price line và KHÔNG phát stock line.

### Sales Portal (`frontend/sales-web`)

**XOÁ:**
- `pages/Cart.tsx`, `pages/Checkout.tsx`, `pages/PCBuilder.tsx`, `pages/Compare.tsx`
- `context/CartContext.tsx`, `context/CompareContext.tsx`

**THÊM (stub cho T4.x):**
- `pages/Assistant.tsx` — Trợ lý AI
- `pages/ProductLookup.tsx` — Tra cứu sản phẩm và biến thể
- `pages/QuoteBuilder.tsx` — Soạn báo giá đơn số lượng lớn

### Kho tri thức (`knowledge/`)

06 file viết lại cho domain mới:
- `products_specifications.md`
- `compatibility_matrix.md`
- `pricing_discount_policies.md`
- `warranty_policies.md` (mới)
- `customer_service_templates.md`
- `sales_scripts.md`
- `marketing_knowledge.md`

**Kiểm tra domain sạch:**

```powershell
# Phải trả kết quả rỗng:
Select-String -Path "d:\Python_3.12.10\TechHardware-Ecosystem\knowledge\*.md" `
  -Pattern "socket|DDR4|DDR5|PSU|mainboard|form factor|ATX"
```

Sáu file mới KHÔNG chứa các từ khoá đó.

### Migration

`scripts/seed_data.py` xoá sạch `products` cũ (linh kiện) trước khi
insert 60 sản phẩm mới. Seed idempotent trên `sku`. Đảm bảo:

- ≥60 sản phẩm
- ≥6 nhóm (phone, tablet, laptop, watch, earphone, accessory)
- ≥15 sản phẩm có ≥2 variants
- ≥10 phụ kiện có `accessory_fits[]`
- ≥2 sản phẩm `Discontinued` (BR-05 coverage)
- 1 chính sách `discount_policies` với 4 tier 1–9 / 10–19 / 20–49 / 50+

### Ví dụ xuyên suốt

> Khách doanh nghiệp: "Bên em muốn lấy 30 chiếc iPhone 18 Pro 256GB,
> có ốp chính hãng kèm không, bảo hành bao lâu, giá sỉ thế nào?"

- Trả lời: Ốp "iPhone 18 Pro Silicone" vừa model này (giá 800k/chiếc).
- Bảo hành: 12 tháng ChinhHang.
- Bậc chiết khấu: 9% (SL 20–49).
- Tồn kho: variant IP18P-256-XAM-VN còn 45 máy, đơn 30 → đủ.
- Thành tiền 30 máy: 27.300.000 × 30 = 819.000.000đ.

## Tests

Đã có ~98 unit test cho domain mới:
- `test_rule_engine_compatibility.py` — 4 check mới
- `test_rule_engine_warranty_stock.py` — warranty + stock
- `test_rule_engine_facts.py` — F-block renderer
- `test_rule_engine_pricing.py` — pricing (giữ nguyên từ T2.1)
- `test_br05_discontinued_excluded.py` — BR-05 với seed thật
- `test_product_schema_status.py` — schema mới

Chạy:

```powershell
cd d:\Python_3.12.10\TechHardware-Ecosystem\backend
$env:OLLAMA_HTTP_TIMEOUT="5"
python -m pytest tests/rule_engine/ -v
```

# Kịch bản tư vấn doanh nghiệp — bản T2.1b

## 1. Khách doanh nghiệp mua số lượng lớn

**Bước 1 — Xác nhận sản phẩm:** hỏi model, biến thể (dung lượng/màu/thị trường), số lượng.

**Bước 2 — Báo giá theo bậc chiết khấu:**

| SL | Bậc | CK |
|---:|---|---:|
| 1–9 | không CK | 0% |
| 10–19 | bậc 1 | 5% |
| 20–49 | bậc 2 | 9% |
| 50+ | bậc 3 | 13% |

**Bước 3 — Hỏi nhu cầu phụ kiện:** ốp, dán màn hình, củ sạc, cáp — đề xuất các phụ kiện tương thích từ `compatibility_matrix.md`.

**Bước 4 — Xác nhận bảo hành:** ChinhHang / NhapKhau, số tháng.

**Bước 5 — Kiểm tra tồn kho:** dùng `check_stock_sufficient` từ Rule Engine.

## 2. Khách mua cho cá nhân / gia đình

**Bước 1 — Hỏi nhu cầu:** ngân sách, sử dụng chính (gaming, công việc, chụp ảnh...).

**Bước 2 — Đề xuất 2–3 sản phẩm cùng phân khúc.**

**Bước 3 — So sánh nhanh:** thông số khác biệt chính, bảo hành, giá.

**Bước 4 — Đề xuất phụ kiện đi kèm:** ốp, củ sạc, cáp — nêu giá từng món.

## 3. Khách hỏi cụ thể một sản phẩm

Ví dụ: "iPhone 18 Pro 256GB giá bao nhiêu?"

- Trả lời ngay giá niêm yết theo variant.
- Hỏi số lượng để áp bậc chiết khấu.
- Hỏi có cần ốp / sạc / cáp kèm không.

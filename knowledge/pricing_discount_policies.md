# Chính sách giá và chiết khấu — bản T2.1b

## 1. Bậc chiết khấu theo số lượng

Áp dụng cho mọi sản phẩm trong catalogue (chính sách "Sỉ theo bậc", v1, hiệu lực từ 01/01/2026):

| Số lượng | Chiết khấu |
|---:|---:|
| 1–9 | 0% |
| 10–19 | 5% |
| 20–49 | 9% |
| 50 trở lên | 13% |

**Công thức áp dụng:**

- Mỗi đơn hàng được áp một bậc duy nhất dựa trên tổng số lượng.
- Chiết khấu tính trên giá niêm yết (variant đầu tiên nếu nhiều biến thể).
- Tổng tiền = giá_niêm_yết × (1 - phần_trăm_chiết_khấu/100) × số_lượng.
- Sản phẩm `Discontinued` KHÔNG áp dụng chiết khấu và KHÔNG báo giá.

## 2. Ví dụ tính giá

Khách doanh nghiệp gọi mua 30 chiếc iPhone 18 Pro 256GB Xám VN.

- Giá niêm yết: 30.000.000đ/sp.
- Bậc 20–49 → chiết khấu 9%.
- Giá sau chiết khấu: 30.000.000 × 0.91 = 27.300.000đ/sp.
- Thành tiền: 27.300.000 × 30 = 819.000.000đ.

## 3. Quy tắc BR-06

- Chính sách chỉ có hiệu lực khi `status = "Approved"` và `effective_from ≤ ngày ≤ effective_to` (hoặc `effective_to = null`).
- Chính sách hết hạn KHÔNG BAO GIỜ được trả về (BR-06).

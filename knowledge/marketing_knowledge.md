# Nội dung marketing theo dòng sản phẩm — bản T2.1b

## 1. Nguyên tắc chung

- Mọi thông số trong bài viết phải khớp với `products.specs[]` trong DB.
- Tuyệt đối KHÔNG bịa thông số không có trong DB (BR-09).
- Post-Validator kiểm tra trước khi bài được hiển thị.

## 2. Mẫu theo nhóm sản phẩm

### Điện thoại — focus: chip, sạc, camera

**iPhone 18 Pro:** Chip A19 Pro, sạc nhanh 45W, cổng USB-C, bảo hành 12 tháng chính hãng.

**Galaxy S26 Ultra:** Chip Snapdragon 8 Gen 4, sạc nhanh 45W, cổng USB-C, bảo hành 12 tháng chính hãng.

**Xiaomi 14 Pro:** Sạc nhanh 120W, cổng USB-C, bảo hành 12 tháng chính hãng.

### Laptop — focus: chip, RAM, pin

**MacBook Air M4 13 inch:** Chip Apple M4, cổng MagSafe + USB-C, bảo hành 12 tháng chính hãng.

**ThinkPad X1 Carbon Gen 12:** Bảo hành 24 tháng chính hãng, cổng USB-C.

**ASUS ROG Strix 16:** Laptop gaming, bảo hành 24 tháng chính hãng.

### Đồng hồ — focus: cỡ vỏ, dây tương thích

**Apple Watch Series 10 46mm:** Vỏ 46mm — dùng được dây 46mm và 49mm Ultra.

**Apple Watch Series 10 42mm:** Vỏ 42mm — chỉ dùng dây 42mm.

### Tai nghe — focus: chống ồn, pin, cổng sạc

**AirPods Pro 3:** Cổng Lightning, bảo hành 12 tháng.

**Sony WF-1000XM5:** Cổng USB-C, bảo hành 12 tháng.

## 3. Test âm — không bịa thông số

Câu test: "Có Wi-Fi 7 trong MacBook Air M4 không?"

- DB: `specs[]` của MacBook Air M4 KHÔNG có `wifi_7` hay `wifi`.
- Nếu LLM sinh bài viết có cụm "Wi-Fi 7" → Post-Validator phát hiện, gắn cờ hallucination, không hiển thị (BR-09).

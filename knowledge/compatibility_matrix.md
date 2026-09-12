# BẢNG MA TRẬN VÀ QUY TẮC TƯƠNG THÍCH PHẦN CỨNG (HARDWARE COMPATIBILITY MATRIX)

## 1. QUY TẮC TƯƠNG THÍCH SOCKET CPU & MAINBOARD

### 1.1 Chuẩn Socket AMD AM5 (LGA 1718)
- **CPU tương thích**: AMD Ryzen 7000 Series (7600, 7700X, 7800X3D, 7950X...), Ryzen 8000G, Ryzen 9000 Series (9600X, 9700X, 9950X...).
- **Mainboard tương thích**: Chipset AMD A620, B650, B650E, X670, X670E, X870, X870E.
- **RÀNG BUỘC CỐT LÕI**:
  - Socket AM5 **BẮT BUỘC SỬ DỤNG RAM DDR5**. Không có bất kỳ mainboard AM5 nào hỗ trợ DDR4.
  - KHÔNG THỂ lắp CPU AM5 vào Mainboard AM4 hoặc Mainboard Intel.
  - Chân cắm trên mainboard dạng LGA (Land Grid Array), CPU có mặt tiếp xúc phẳng không có chân kim.

### 1.2 Chuẩn Socket Intel LGA 1700
- **CPU tương thích**: Intel Core thế hệ 12 (Alder Lake), thế hệ 13 (Raptor Lake), thế hệ 14 (Raptor Lake Refresh) như i5-13600K, i7-14700K, i9-14900K.
- **Mainboard tương thích**: Chipset Intel H610, B660, B760, Z690, Z790.
- **RÀNG BUỘC CỐT LÕI**:
  - Bộ điều khiển bộ nhớ (IMC) của CPU LGA 1700 hỗ trợ CẢ DDR4 VÀ DDR5, NHƯNG mỗi bo mạch chủ chỉ được sản xuất với 1 loại khe cắm duy nhất (DDR4 hoặc DDR5).
  - Mainboard ghi mã `D4` (ví dụ B760M-D4) chỉ lắp được RAM DDR4.
  - Mainboard DDR5 tiêu chuẩn chỉ lắp được RAM DDR5. Tuyệt đối không thể cắm lẫn.

### 1.3 Chuẩn Socket AMD AM4 (PGA 1331) - Legacy
- **CPU tương thích**: AMD Ryzen 1000 đến 5000 Series (5600X, 5700X3D, 5800X3D...).
- **RÀNG BUỘC**: Duy nhất RAM DDR4. Không tương thích với DDR5 hay AM5.

---

## 2. QUY TẮC TƯƠNG THÍCH BỘ NHỚ RAM

- **DDR4 và DDR5 không tương thích chân cắm**: Vị trí rãnh khóa (key notch) của DDR5 khác hoàn toàn DDR4. Cố tình cắm sai khe sẽ gây gãy chân cắm vật lý hoặc chập điện mạch RAM.
- **Điện áp định mức**: DDR4 chạy 1.2V - 1.35V. DDR5 chạy 1.1V - 1.45V (tích hợp mạch quản lý nguồn PMIC trực tiếp trên từng thanh RAM).
- **Cấu hình tối ưu kênh đôi (Dual-Channel)**: Khi cắm 2 thanh RAM trên bo mạch 4 khe, luôn cắm ở khe **A2 và B2** (khe thứ 2 và thứ 4 tính từ CPU sang) để đạt xung nhịp tối ưu và khả năng chạy XMP/EXPO ổn định nhất.

---

## 3. CÔNG THỨC TÍNH TOÁN CÔNG SUẤT NGUỒN (PSU) VÀ TDP

### 3.1 Công thức tổng công suất tiêu thụ thực tế (Total System TDP)
$$\text{Total System TDP (Watts)} = \text{TDP}_{\text{CPU}} + \text{TDP}_{\text{GPU}} + \text{TDP}_{\text{Mainboard, RAM, SSD, Fans (Buffer)}}$$
- **Phụ tải mặc định cho Mainboard + RAM + SSD + Quạt tản nhiệt/LED**: Mặc định tính **100 Watts**.

*Ví dụ tính toán thực tế cấu hình Flagship:*
- CPU AMD Ryzen 7 7800X3D: 120W
- GPU ASUS TUF RTX 4080 Super: 320W
- Phụ tải hệ thống: 100W
- **Tổng TDP ước tính**: $120 + 320 + 100 = 540\text{ Watts}$

### 3.2 Công thức khuyến nghị công suất nguồn tối thiểu (Recommended PSU Wattage)
$$\text{Recommended PSU} = \text{Total System TDP} \times 1.35 \text{ (Hệ số an toàn 135\%)}$$
- Làm tròn lên cấp công suất chuẩn thị trường gần nhất (ví dụ: 650W, 750W, 850W, 1000W).
- *Lý do*: Đáp ứng hiện tượng Transient Power Spike (dòng điện tăng đột ngột trong vài mili-giây của card đồ họa dòng RTX 3000/4000) và duy trì hiệu suất nguồn trong vùng hoạt động tối ưu 50% - 80% tải.

*Bảng tra cứu nhanh cấu hình GPU & PSU:*
- **RTX 4060 / 4060 Ti**: Tối thiểu 550W - 650W.
- **RTX 4070 / 4070 Super**: Tối thiểu 650W - 750W.
- **RTX 4070 Ti Super / 4080 Super**: Tối thiểu 750W - Khuyến nghị 850W ATX 3.0.
- **RTX 4090 / i9-14900K**: Bắt buộc tối thiểu 1000W ATX 3.0 chất lượng cao.

---

## 4. QUY TẮC KÍCH THƯỚC VẬT LÝ VÀ LƯU HÀNH KHÍ (DIMENSIONS & CLEARANCE)

- **Chiều dài Card màn hình (GPU Length)**: Phải nhỏ hơn hoặc bằng chiều dài tối đa của vỏ case hỗ trợ. (Ví dụ: RTX 4080 Super dài 348mm cần case hỗ trợ tối thiểu 360mm).
- **Chiều cao tản nhiệt khí CPU (CPU Cooler Height)**: Phải thấp hơn khoảng sáng hông của vỏ case (Clearance). (Ví dụ: Tản nhiệt DeepCool AK620 cao 160mm cần case hỗ trợ chiều cao tản nhiệt tối thiểu 165mm như Lian Li O11D EVO).
- **Chuẩn nguồn ATX 3.0 & Đầu cáp 12V-2x6 / 12VHPWR**: Với các card đồ họa từ RTX 4070 Ti trở lên, ưu tiên sử dụng nguồn có sẵn cổng và cáp 16-pin bản địa để đảm bảo tiếp xúc chân cắm chặt chẽ, chống cong gập trong phạm vi 3cm từ đầu cắm.

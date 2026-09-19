# TechHardware Ecosystem

Hệ thống AI nội bộ hỗ trợ bán thiết bị công nghệ nguyên bộ
(điện thoại, laptop, máy tính bảng, đồng hồ, tai nghe, phụ kiện).
Sales Staff dùng để tra cứu sản phẩm, soạn báo giá, tư vấn khách hàng.
Quản trị viên dùng để nhập liệu, duyệt tài liệu, quản lý chính sách giá.

Stack: **React + TypeScript + Vite + Tailwind · Python FastAPI · MongoDB · Ollama `llama3.1:8b`**

> **Khách hàng cuối KHÔNG đăng nhập hệ thống.** Sales là người đứng giữa
> giữa khách hàng và hệ thống. Không có giỏ hàng, thanh toán, hay
> đặt hàng trực tuyến — những thứ đó không thuộc phạm vi dự án này.

---

## 1. Yêu cầu môi trường

| Thành phần | Phiên bản / lệnh kiểm tra |
|---|---|
| Python | 3.12.x (`python --version`) |
| Node.js | 20.x LTS (`node --version`) |
| MongoDB | 6.x hoặc mới hơn, chạy local trên `localhost:27017` |
| Ollama | `ollama --version` — đã `ollama pull llama3.1:8b` |

## 2. Cài đặt lần đầu

```bash
# Backend
python -m venv backend/.venv
backend\.venv\Scripts\activate            # Windows
# source backend/.venv/bin/activate       # macOS / Linux
pip install -r backend/requirements.txt

# Frontend (Sales Portal chạy 5173, Admin Portal chạy 5174)
cd frontend
npm install
```

### 2.1 Tokeniser install (T3.1b)

File `backend/assets/llama31_tokenizer.json` (≈ 17 MB) **không commit** vì
sẽ phình repo vĩnh viễn. Lần đầu chạy backend, tải về một lần:

```bash
python scripts/setup_tokenizer.py
```

Script tải từ mirror unsloth trên Hugging Face, xác minh SHA-256 và
ghi vào `backend/assets/llama31_tokenizer.json`. Chạy lại an toàn
(không tải lại nếu file đã có).

Nếu môi trường không có internet, copy file thủ công từ máy đã cài:

```bash
# Trên máy đã có file, copy sang máy mới
scp backend/assets/llama31_tokenizer.json user@host:/path/to/repo/backend/assets/
```

Hoặc đặt biến môi trường trỏ tới file có sẵn:

```bash
# Windows PowerShell
$env:IPKSA_LLAMA_TOKENIZER_PATH = "D:\path\to\tokenizer.json"
# macOS / Linux
export IPKSA_LLAMA_TOKENIZER_PATH=/path/to/tokenizer.json
```

Nếu backend khởi động mà thiếu file, nó raise lỗi rõ ràng kèm hướng dẫn.

## 3. Chạy hệ thống (dev)

Mở 4 terminal:

```bash
# Terminal 1 — MongoDB
mongod --dbpath ./data/db

# Terminal 2 — Ollama
ollama serve

# Terminal 3 — Backend (FastAPI :8000)
cd backend
..\backend\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000

# Terminal 4 — Frontend Sales Portal (:5173)
cd frontend
npm run dev -- --port 5173

# Terminal 5 (tùy chọn) — Frontend Admin Portal (:5174)
cd frontend
npm run dev -- --port 5174
```

## 4. Seed dữ liệu mẫu

```bash
cd backend
python scripts/seed_data.py
```

Script này tạo ~60 sản phẩm nguyên bộ, 6 nhóm, 15 sản phẩm có
nhiều biến thể (dung lượng × màu × thị trường), 10 phụ kiện có
`accessory_fits`, và 1 discount policy 4 bậc (1-9, 10-19, 20-49, 50+).

## 5. Test

```bash
# Toàn bộ backend test suite (~5 phút)
python -m pytest backend/tests/ --tb=short

# Chỉ context_assembly + assistant endpoint (~1 phút)
python -m pytest backend/tests/context_assembly/ backend/tests/test_assistant_endpoint.py -v

# Hiệu chuẩn tokenizer (cần Ollama đang chạy)
python scripts/calibrate_tokenizer.py
```

## 6. Cấu hình môi trường

Sao chép `.env.example` thành `.env` và điền giá trị thực:

```bash
# Windows PowerShell
Copy-Item .env.example .env
# macOS / Linux
cp .env.example .env
```

Biến quan trọng:

| Biến | Mặc định dev | Ý nghĩa |
|---|---|---|
| `ENV` | `dev` | `dev` dùng MongoDB local; `prod` dùng Atlas (không tự đổi) |
| `MONGODB_URI` | `mongodb://localhost:27017/ipksa_dev` | Connection string dev |
| `OLLAMA_HOST` | `127.0.0.1:11434` | Ollama daemon; không bao giờ expose ra internet |
| `IPKSA_LLAMA_TOKENIZER_PATH` | (trống) | Đường dẫn tới tokenizer.json nếu không dùng mặc định |

## 7. Tài liệu tham chiếu

- `docs/PHAN_TICH_THIET_KE_v2.md` — phân tích thiết kế, use case, mô hình dữ liệu
- `docs/TASKLIST.md` — danh sách task và tiêu chí nghiệm thu
- `docs/QUY_TRINH_AGENT.md` — quy trình vận hành agent
- `README_T2_1b.md` — ghi chú khi chuyển domain từ linh kiện PC sang thiết bị nguyên bộ
- `docs/tokenizer_accuracy.md` — báo cáo hiệu chuẩn tokenizer (0% sai lệch trên 10 mẫu)

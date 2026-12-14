# TechHardware Ecosystem

Hệ thống nội bộ hỗ trợ bán thiết bị công nghệ nguyên bộ (điện thoại,
laptop, máy tính bảng, đồng hồ thông minh, tai nghe, phụ kiện). Nhân
viên sales dùng để tra cứu sản phẩm, soạn báo giá, soạn nội dung tư
vấn. Quản trị viên dùng để nhập liệu, quản lý chính sách giá, duyệt
phiên DOCX, quản lý knowledge base.

Repo này chứa ba thành phần chạy trên máy chủ:

- **Backend** — FastAPI + MongoDB, cung cấp REST API, quản lý phiên
  DOCX, tích hợp Ollama để sinh câu trả lời.
- **Admin Web** — React + Vite, cổng `5174`. Giao diện quản trị:
  sản phẩm, chính sách giá, knowledge, duyệt phiên, quản lý người dùng.
- **Sales Web** — React + Vite, cổng `5173`. Giao diện cho nhân viên
  sales: tra cứu nhanh, tạo báo giá, chat hỏi đáp theo knowledge.

App Flutter dành cho sales dùng độc lập nằm ở repo
[TechHardware-SalesApp](https://github.com/DEV-LeHuuLuan36/TechHardware-SalesApp).

Phạm vi: hệ thống không có giỏ hàng, thanh toán, đặt hàng trực tuyến.
Sales là người đứng giữa khách hàng và hệ thống.

---

## 1. Yêu cầu môi trường

| Thành phần | Phiên bản | Ghi chú |
|---|---|---|
| Python | 3.12.x | Bắt buộc. Các phiên bản khác có thể chạy nhưng chưa được kiểm chứng. |
| Node.js | 20.x LTS | Bắt buộc. |
| npm | 10.x | Đi kèm Node 20. |
| MongoDB | 6.0 trở lên | Chạy local, mặc định `127.0.0.1:27017`. Cài như Windows service hoặc chạy `mongod` thủ công. |
| Ollama | 0.3.x trở lên | Cài theo hướng dẫn tại [ollama.com](https://ollama.com). Model mặc định `llama3.1:8b` (~4.7 GB). |
| PowerShell | 7.x | Chỉ dùng trên Windows. Hướng dẫn này viết cho PowerShell 7. |

Yêu cầu phần cứng cho Ollama: model `llama3.1:8b` cần GPU VRAM khoảng
6 GB (khuyến nghị 8 GB) hoặc CPU với ít nhất 16 GB RAM. Repo không
khẳng định cấu hình tối thiểu — đây là yêu cầu phổ biến cho model
này; tùy máy có thể cần cao hơn.

Cổng mặc định:

- Backend FastAPI: `8000`
- Admin Web: `5174`
- Sales Web: `5173`
- MongoDB: `27017`
- Ollama: `11434`

---

## 2. Cấu trúc thư mục

```
.
├── backend/                  FastAPI service
│   ├── app/main.py           Điểm vào ứng dụng
│   ├── api/v1/               REST endpoints (auth, products, ...)
│   ├── core/                 Cấu hình, bảo mật, kết nối DB, runtime guards
│   ├── repositories/         Mongo data-access
│   ├── schemas/              Pydantic schemas
│   ├── services/             Domain services (rule engine, context assembly, ...)
│   ├── middleware/
│   ├── assets/               Tokenizer (download riêng, không commit)
│   ├── requirements.txt
│   └── pytest.ini
├── frontend/
│   ├── admin-web/            Vite + React, cổng 5174
│   └── sales-web/            Vite + React, cổng 5173
├── contracts/                JSON Schema cho API + ví dụ
├── knowledge/                Knowledge base dạng Markdown
├── scripts/                  Script vận hành (start từng phần, seed, ingest, ...)
├── Start_ALL.ps1             Script khởi động toàn bộ stack (Windows)
├── Stop_ALL.ps1              Script dừng toàn bộ stack (Windows)
├── .env.example              Mẫu biến môi trường
└── README.md
```

Thư mục `uploads/`, `venv/`, `node_modules/`, `__pycache__/`,
`.pytest_cache/`, `models/`, `ollama-data/` được tạo cục bộ và bị
`.gitignore` bỏ qua.

---

## 3. Cài đặt từ bản clone mới

Tất cả lệnh dưới đây giả định bạn đang ở thư mục gốc repo và dùng
PowerShell 7 trên Windows. Trên macOS / Linux thay thế đường dẫn
`\` bằng `/` và `Scripts\python.exe` bằng `bin/python`.

### 3.1. Clone

```powershell
git clone https://github.com/DEV-LeHuuLuan36/TechHardware-Ecosystem.git
cd TechHardware-Ecosystem
```

### 3.2. Tạo môi trường ảo và cài dependency backend

```powershell
cd backend
python -m venv venv
.\venv\Scripts\python.exe -m pip install --upgrade pip
.\venv\Scripts\python.exe -m pip install -r requirements.txt
cd ..
```

### 3.3. Cài dependency cho hai web

Hai web dùng npm riêng, cài từng thư mục:

```powershell
cd frontend\admin-web
npm install
cd ..\sales-web
npm install
cd ..\..
```

### 3.4. Tải tokenizer Llama 3.1

Backend cần file `backend/assets/llama31_tokenizer.json` (~17 MB)
để calibrate token. File không commit. Chạy một lần:

```powershell
cd backend
.\venv\Scripts\python.exe ..\scripts\setup_tokenizer.py
cd ..
```

Script tải từ mirror trên Hugging Face, xác minh SHA-256, ghi vào
`backend/assets/llama31_tokenizer.json`. Nếu môi trường không có
internet, copy file từ máy đã cài vào đúng vị trí hoặc đặt biến
môi trường `IPKSA_LLAMA_TOKENIZER_PATH` trỏ tới file đó.

### 3.5. Khởi động MongoDB

- Nếu cài MongoDB như Windows service, mặc định service tên `MongoDB`
  chạy nền khi khởi động. Kiểm tra bằng
  `Get-Service MongoDB`.
- Nếu dùng `mongod` thủ công: `mongod --dbpath <đường dẫn lưu dữ liệu>`.
- Cổng mặc định: `127.0.0.1:27017`.

### 3.6. Cài Ollama và tải model

Tải Ollama từ [ollama.com](https://ollama.com/download) và cài. Sau
đó:

```powershell
ollama pull llama3.1:8b
ollama serve
```

Ollama lắng nghe ở `127.0.0.1:11434`. Không cần expose ra ngoài —
backend gọi nội bộ.

### 3.7. Cấu hình backend

Backend đọc biến môi trường (hoặc file `.env` ở thư mục `backend/`).
Các biến có giá trị mặc định hợp lý cho môi trường dev; chỉ cần
ghi đè khi triển khai khác cấu hình mặc định.

| Biến | Mặc định | Mô tả |
|---|---|---|
| `ENV` | `dev` | Chế độ chạy. `prod` kích hoạt các guard bảo mật bắt buộc. |
| `MONGODB_URI` | `mongodb://127.0.0.1:27017` | Connection string MongoDB. |
| `MONGODB_DATABASE` | `tech_hardware_db` | Tên database. |
| `MONGODB_URI_PROD` | (trống) | Bắt buộc khi `ENV=prod`. |
| `JWT_SECRET` | (giá trị dev) | Bắt buộc đổi khi `ENV=prod`, tối thiểu 32 ký tự. |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | URL Ollama daemon. |
| `OLLAMA_MODEL` | `llama3.1:8b` | Tên model. |
| `OLLAMA_NUM_CTX` | `16384` | Context window (token). |
| `UPLOAD_DIR` | `<repo>/backend/uploads` | Thư mục lưu ảnh sản phẩm và DOCX nguồn. |
| `FRONTEND_SALES_URL` | `http://localhost:5173` | URL Sales Web. |
| `FRONTEND_ADMIN_URL` | `http://localhost:5174` | URL Admin Web. |
| `IPKSA_LLAMA_TOKENIZER_PATH` | (trống) | Đường dẫn tokenizer.json nếu không dùng mặc định. |

Ví dụ tạo file `backend/.env` cho môi trường dev:

```ini
ENV=dev
MONGODB_URI=mongodb://127.0.0.1:27017
MONGODB_DATABASE=tech_hardware_db
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=llama3.1:8b
```

Không commit file `.env` vào Git.

---

## 4. Khởi chạy

### 4.1. Từng thành phần

Mở terminal riêng cho mỗi lệnh:

```powershell
# Terminal 1 — Ollama (nếu chưa chạy)
ollama serve

# Terminal 2 — Backend
cd backend
.\venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

```powershell
# Terminal 3 — Admin Web
cd frontend\admin-web
npm run dev -- --host 127.0.0.1 --port 5174
```

```powershell
# Terminal 4 — Sales Web
cd frontend\sales-web
npm run dev -- --host 127.0.0.1 --port 5173
```

Sau khi backend chạy:

- Swagger UI: http://127.0.0.1:8000/docs
- Health: http://127.0.0.1:8000/api/v1/health
- Admin Web: http://127.0.0.1:5174
- Sales Web: http://127.0.0.1:5173

### 4.2. Script tổng hợp (Windows)

Cặp script `Start_ALL.ps1` và `Stop_ALL.ps1` ở thư mục gốc quản lý toàn bộ stack trên Windows:

```powershell
# Bật Backend, Admin Web, Sales Web, Tunnel (yêu cầu MongoDB + Ollama đã chạy)
.\Start_ALL.ps1

# Bật luôn cả MongoDB + Ollama nếu chưa chạy
.\Start_ALL.ps1 -All

# Khởi động lại Backend nếu đã chạy sẵn
.\Start_ALL.ps1 -RestartBackend
```

```powershell
# Tắt Backend, hai web, Tunnel
.\Stop_ALL.ps1

# Tắt cả stack, kể cả Ollama và MongoDB
.\Stop_ALL.ps1 -All
```

PID và log của các tiến trình do `Start_ALL.ps1` khởi chạy được lưu trong `.run_state/`.
Nếu dùng Cloudflare Tunnel, cấu hình qua các biến môi trường `CLOUDFLARE_TUNNEL_NAME`
(mặc định `my-tunnel`), `PUBLIC_API_URL` (mặc định `https://api.example.com`) và
`CLOUDFLARED_PATH` (xem `.env.example`).

### 4.3. Cloudflare Tunnel (tùy chọn, cho app Flutter từ xa)

Khi cần cho app Flutter truy cập backend từ thiết bị thật, dùng
Cloudflare named tunnel. File `cloudflared.exe` không nằm trong repo;
tải từ [developers.cloudflare.com](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/)
hoặc cài qua trình quản lý gói. Sau khi có binary:

```powershell
# Chạy tunnel
cloudflared tunnel run <tên-tunnel-của-bạn>
```

Tài khoản Cloudflare miễn phí giới hạn một named tunnel; cấu hình
tunnel (`config.yml` + chứng chỉ) nằm ở `%USERPROFILE%\.cloudflared\`
trên máy cá nhân, không commit vào repo.

---

## 5. Thiết lập dữ liệu lần đầu

Một bản clone mới **chưa có dữ liệu vận hành**: chưa có sản phẩm,
chưa có người dùng, chưa có knowledge, chưa có ảnh, chưa có phiên
DOCX. Chạy các script seed theo thứ tự:

```powershell
# Đứng ở thư mục gốc repo
cd backend

# 1. Catalog (categories, sản phẩm, chính sách giá)
.\venv\Scripts\python.exe ..\scripts\seed_data.py

# 2. Bốn tài khoản demo RBAC
.\venv\Scripts\python.exe ..\scripts\seed_users.py

# 3. Knowledge base: đọc các file Markdown trong knowledge/,
#    đi qua vòng đời tài liệu (Draft -> Approved) và rebuild
#    snapshot. Cần Ollama đang chạy.
.\venv\Scripts\python.exe ..\scripts\ingest_knowledge.py
```

Bốn tài khoản demo sau khi seed:

| Username | Role | Mật khẩu |
|---|---|---|
| `sales` | SALES | `Sales@2026` |
| `product_admin` | PRODUCT_ADMIN | `ProdAdm@2026` |
| `sales_manager` | SALES_MANAGER | `SalesMgr@2026` |
| `sysadmin` | SYSTEM_ADMIN | `SysAdm@2026` |

Tài khoản `admin` mặc định cũ đã được gỡ khỏi seed script. Khi
triển khai, đổi mật khẩu tất cả tài khoản demo và không dùng
các giá trị này ở môi trường thật.

### 5.1. Nhập DOCX và tạo phiên

Quy trình chuẩn:

1. Chuẩn bị file DOCX chứa danh sách sản phẩm / bảng giá.
2. Vào Admin Web (cổng 5174), đăng nhập bằng tài khoản
   `sales_manager` hoặc `sysadmin`.
3. Mở mục **Docx Sessions**, chọn file DOCX.
4. Xem trước (preview) — endpoint `POST /api/v1/docx-sessions/preview`
   trả về thống kê, cảnh báo, khác biệt so với phiên hiện tại
   (không ghi DB).
5. Upload và tạo phiên — endpoint `POST /api/v1/docx-sessions`,
   trạng thái `PendingApproval`.
6. Vào mục **Policy Approval** hoặc **Docx Sessions**, mở phiên,
   chọn **Approve** để phê duyệt. Sau khi approve, dữ liệu mới
   (sản phẩm, giá, ảnh) có hiệu lực cho Sales Web.

Ảnh sản phẩm và DOCX nguồn được lưu ở `<repo>/backend/uploads/`.
Thư mục này bị `.gitignore` bỏ qua và không tự có khi clone repo.
Sau khi áp dụng phiên DOCX, file ảnh được trích xuất tự động và
ghi vào đúng vị trí.

---

## 6. Contracts và Knowledge

- `contracts/` chứa JSON Schema cho `assistant_ask_response`,
  `feedback_request`, `knowledge_snapshot`. Khi backend thay đổi
  cấu trúc phản hồi, cập nhật schema tương ứng.
- `contracts/examples/` có ví dụ payload cho từng schema.
- `knowledge/` chứa bảy file Markdown dùng làm knowledge base.
  Có thể sửa trực tiếp rồi chạy lại `scripts/ingest_knowledge.py`
  để cập nhật snapshot.

---

## 7. Xử lý lỗi thường gặp

**Backend không kết nối được MongoDB.**

- Kiểm tra MongoDB đang chạy: `Get-Service MongoDB` (Windows service)
  hoặc `mongosh --eval "db.runCommand({ping:1})"` nếu có `mongosh`.
- Kiểm tra `MONGODB_URI` trong `backend/.env` khớp với cổng
  MongoDB thực tế.
- Khi `ENV=prod`, backend yêu cầu `MONGODB_URI_PROD` được đặt.

**Ollama không nhận model hoặc backend trả lỗi khi gọi LLM.**

- Kiểm tra daemon: `ollama list` phải liệt kê `llama3.1:8b`.
- Nếu thiếu: `ollama pull llama3.1:8b`.
- Kiểm tra `OLLAMA_BASE_URL` khớp với cổng daemon.
- Backend đặt `OLLAMA_NUM_CTX=16384`; model có context window nhỏ
  hơn sẽ bị từ chối.

**Frontend gọi API trả 401.**

- Token hết hạn hoặc chưa đăng nhập. Đăng nhập lại.
- Kiểm tra `VITE_API_BASE_URL` (nếu frontend dùng env var) trỏ
  đúng `http://127.0.0.1:8000` cho dev.
- Khi truy cập qua tunnel, URL phải là HTTPS, không phải HTTP.

**Ảnh sản phẩm không tải được.**

- File ảnh phải tồn tại ở `<repo>/backend/uploads/products/<sku>/<hash>.<ext>`.
- Backend phục vụ ảnh qua route
  `/api/v1/uploads/products/<sku>/<filename>` (không cần token).
- Nếu ảnh từ phiên DOCX cũ, có thể nằm ở thư mục `uploads/images/`
  cũ và được phục vụ qua route
  `/api/v1/uploads/images/<filename>`.
- Endpoint trả 404 với tên file không khớp whitelist
  `[A-Za-z0-9_.-]{1,128}` hoặc extension không phải ảnh.

**Port đã được sử dụng.**

- `Start_ALL.ps1` kiểm tra cổng đang listen (hoặc dùng `-RestartBackend` cho backend).
- Nếu cần dừng thủ công: chạy `.\Stop_ALL.ps1` hoặc tìm PID theo cổng rồi `Stop-Process`.

---

## 8. Công cụ hỗ trợ trong repo

Các script dưới đây nằm trong `scripts/`. Chạy từ thư mục gốc repo
trừ khi ghi khác.

| Script | Mục đích |
|---|---|
| `Start_ALL.ps1` / `Stop_ALL.ps1` | Quản lý toàn bộ stack (ở thư mục gốc repo). |
| `start_backend.ps1` | Chạy riêng backend (PowerShell). |
| `start_admin.ps1` / `start_sales.ps1` | Chạy riêng từng web portal. |
| `seed_data.py` | Tạo catalog sản phẩm, danh mục, chính sách giá. |
| `seed_database.ps1` | PowerShell wrapper cho `seed_data.py`. |
| `seed_users.py` | Tạo bốn tài khoản demo RBAC. |
| `ingest_knowledge.py` | Nạp knowledge từ `knowledge/*.md` qua vòng đời tài liệu. |
| `ingest_synthetic_docs.py` | Tạo knowledge mẫu cho môi trường test. |
| `setup_tokenizer.py` | Tải Llama 3.1 tokenizer một lần. |
| `calibrate_tokenizer.py` | Hiệu chuẩn tokenizer với model thực. Cần Ollama. |
| `audit_knowledge_canonical.py` | Kiểm tra tính canonical của knowledge. |
| `validate_contracts.py` | Kiểm tra JSON Schema trong `contracts/`. |
| `generate_docx_test_data.py` | Sinh DOCX mẫu cho operator, output ra ngoài repo. |
| `backup_db.py` / `restore_db.py` | Sao lưu / phục hồi MongoDB + uploads. |
| `check_i18n.py` | Kiểm tra parity VI/EN giữa hai web. |
| `dev/list_protected_routes.py` | Liệt kê API route yêu cầu xác thực. |
| `dev/list_unprotected_routes.py` | Liệt kê route không yêu cầu xác thực (RBAC audit). |

---

## 9. Giới hạn và ghi chú

- Repo công khai **chưa bao gồm bộ test nội bộ** (`backend/tests/`, frontend test).
  Người mới có thể tự viết test mới khi cần dựa theo cấu trúc trong `contracts/` và `backend/`.
- Tài liệu này chưa bao gồm hướng dẫn build production chi tiết.
  Repo có sẵn `Start_ALL.ps1` dùng cho khởi chạy nhanh trên Windows; triển khai
  thực tế (Docker, systemd, v.v.) cần cấu hình riêng.
- Triển khai Cloudflare Tunnel cần tài khoản Cloudflare và tên miền
  riêng; không nằm trong phạm vi repo.
- Cấu hình iOS chưa được kiểm chứng; repo có cấu trúc cho iOS
  (Flutter create mặc định) nhưng chưa build / chạy thử trên thiết
  bị iOS. Xem repo [TechHardware-SalesApp](https://github.com/DEV-LeHuuLuan36/TechHardware-SalesApp)
  cho ứng dụng sales dùng Flutter.

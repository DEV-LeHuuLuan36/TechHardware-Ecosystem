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
```

```bash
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

### 3a. Chạy nhanh trên Windows — một lệnh

Trên Windows có script `run-dev.ps1` ở thư mục gốc repo. Script này tự
kiểm tra MongoDB và Ollama, khởi động nếu thiếu, rồi mở 3 cửa sổ
PowerShell: backend (`:8000`), Admin Portal (`:5174`), Sales Portal
(`:5173`):

```powershell
.\run-dev.ps1
```

Sau ~10 giây mở `http://localhost:5174` và đăng nhập bằng một trong 4
tài khoản ở file `docs/TAI_KHOAN.md` (gitignored, không commit).

### 3a-2. Bật / tắt từng thành phần (mới)

Nếu muốn quản lý thủ công hoặc tự động hoá, dùng cặp script
`scripts/start-all.ps1` + `scripts/stop-all.ps1`:

```powershell
# Bật Ollama, MongoDB, backend 8000, admin-web 5174, sales-web 5173,
# cloudflared (tunnel ipksa). Mỗi thành phần một tab Windows Terminal;
# cổng đang mở thì bỏ qua.
.\scripts\start-all.ps1

# Không bật tunnel (chạy local-only)
.\scripts\start-all.ps1 -NoTunnel

# Không bật 2 web portal
.\scripts\start-all.ps1 -NoWeb

# Chỉ in lệnh sẽ chạy, không bật gì cả
.\scripts\start-all.ps1 -DryRun

# Tắt backend, hai web, tunnel (không đụng Ollama / MongoDB)
.\scripts\stop-all.ps1

# Tắt cả stack, kể cả Ollama và MongoDB
.\scripts\stop-all.ps1 -All

# Xem sẽ tắt cái gì trước khi tắt
.\scripts\stop-all.ps1 -DryRun
```

Các tiến trình do `start-all.ps1` sinh ra được lưu PID ở
`$env:TEMP\ipksa-run\pids.json`; `stop-all.ps1` ưu tiên đọc file này,
nếu thiếu sẽ tự dò theo cổng. Không đụng đến các tiến trình Node
khác đang chạy trên máy.

### 3b. Tokenizer ngoại tuyến

Nếu môi trường không có internet, copy `backend/assets/llama31_tokenizer.json`
từ máy đã cài hoặc đặt biến `IPKSA_LLAMA_TOKENIZER_PATH` trỏ tới file đó
(xem mục 2.1).

### 3c. Public tunnel (Flutter app từ xa)

Khi cần cho `sales_app` (Flutter) truy cập backend từ thiết bị thật,
dùng Cloudflare **named tunnel** `ipksa` trỏ vào `https://api.devhuuluan36.id.vn`.
Trên Windows có script `run-mobile.ps1` ở thư mục gốc repo:

```powershell
.\run-mobile.ps1
```

Script bật backend ở cổng 8000 với `TUNNEL_ENFORCE=1` (backend sẽ từ
chối request không đến qua public tunnel URL) rồi chạy
`cloudflared tunnel run ipksa`. Thứ tự tìm `cloudflared`:

1. Trong `PATH` (`where cloudflared`).
2. `D:\DoAn\cloudflared.exe`.

Nếu không có ở cả hai, script in lỗi rõ ràng và thoát — không tự ý tải
binary. Cloudflare tài khoản miễn phí giới hạn 1 named tunnel, nên khi
tạo trên máy mới phải đăng nhập lại và cấp quyền cho DNS record
`api.devhuuluan36.id.vn`.

> **File `config.yml` của named tunnel — chứa tunnel ID + đường dẫn tới
> cert.pem (credentials JSON) — nằm trên máy cá nhân, KHÔNG nằm trong
> repo.** Đường dẫn mặc định Cloudflare là
> `C:\Users\<user>\.cloudflared\config.yml`. Nếu muốn dùng thư mục
> khác, đặt biến `TUNNEL_CONFIG` hoặc sửa dòng `cloudflared tunnel
> run` trong `run-mobile.ps1`.

## 4. Seed dữ liệu mẫu

Hệ thống cần 3 lệnh seed, theo đúng thứ tự:

```bash
cd backend

# 1. Catalog (categories + products + discount policy) — T2.1b
python scripts/seed_data.py

# 2. 4 demo RBAC users (sales/product_admin/sales_manager/sysadmin).
#    `seed_data.py` không tạo users — nếu clone về thư mục trống,
#    phải chạy lệnh này sau.
python scripts/seed_users.py

# 3. Knowledge base: 7 file Markdown trong knowledge/*.md đi qua
#    vòng đời tài liệu (Draft -> Approved) của T1.2 + rebuild
#    snapshot. Không insert thẳng MongoDB.
python scripts/ingest_knowledge.py
```

Lệnh 1 tạo ~60 sản phẩm nguyên bộ, 6 nhóm, 15 sản phẩm có
nhiều biến thể (dung lượng × màu × thị trường), 10 phụ kiện có
`accessory_fits`, và 1 discount policy 4 bậc (1-9, 10-19, 20-49, 50+).
Tất cả idempotent — chạy lại an toàn.

Lệnh 3 cần Ollama đang chạy (snapshot rebuild chạm LLM để calibrate
token). Sau khi xong, `GET /api/v1/knowledge/snapshot` trả
`snapshot_version` ≥ 1, `total_tokens` ≤ 13884.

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

## 7. Kiểm tra sau khi cài (smoke test)

Sau khi backend + Ollama + ít nhất một frontend đang chạy, kiểm tra nhanh:

```powershell
# (a) 4 tài khoản đều đăng nhập được — mỗi cái phải trả 200 OK
$users = @(
    @{u='sales';          p='Sales@2026'},
    @{u='product_admin';  p='ProdAdm@2026'},
    @{u='sales_manager';  p='SalesMgr@2026'},
    @{u='sysadmin';       p='SysAdm@2026'},
)
foreach ($r in $users) {
    $body = @{username=$r.u; password=$r.p} | ConvertTo-Json
    try {
        $resp = Invoke-RestMethod -Method POST `
            -Uri 'http://127.0.0.1:8000/api/v1/auth/login' `
            -ContentType 'application/json' -Body $body
        "{0,-14} -> {1}" -f $r.u, $resp.user.role
    } catch { "{0,-14} -> FAIL: {1}" -f $r.u, $_.Exception.Message }
}
```

Kỳ vọng in ra cả 4 role: `SALES`, `PRODUCT_ADMIN`, `SALES_MANAGER`, `SYSTEM_ADMIN`.

```powershell
# (b) Kịch bản "iPhone 18 Pro x 30 chiếc" ra giá 819.000.000đ
$login = Invoke-RestMethod -Method POST `
    -Uri 'http://127.0.0.1:8000/api/v1/auth/login' `
    -ContentType 'application/json' `
    -Body (@{username='sysadmin'; password='SysAdm@2026'} | ConvertTo-Json)
$token = $login.access_token
$askBody = @{
    query = 'Khách doanh nghiệp muốn lấy 30 chiếc iPhone 18 Pro 256GB, có ốp chính hãng kèm không, bảo hành bao lâu, tính giá sỉ tổng cộng luôn.'
    mode  = 'qa'
} | ConvertTo-Json
$ask = Invoke-RestMethod -Method POST `
    -Uri 'http://127.0.0.1:8000/api/v1/assistant/ask' `
    -Headers @{Authorization="Bearer $token"} `
    -ContentType 'application/json' -Body $askBody
$ask.answer
```

Trong câu trả lời phải có chuỗi `819.000.000` (30 × 30.000.000 ×
(1 − 9%) = 819.000.000 VND; tier 20-49 của policy chiết khấu theo bậc).

### 7a. Verify bằng script tự động (DB riêng, không đụng `tech_hardware_db`)

Để chạy lại smoke test đầu cuối trên một DB mới (ví dụ sau khi sửa
seed hoặc BR), dùng `backend/scripts/t53_fresh_install.py` cùng với
`MONGODB_DATABASE` riêng:

```powershell
# Dừng backend đang chạy (nếu có) rồi seed lại vào DB riêng
Remove-Item env:MONGODB_DATABASE          # xoá env đang trỏ tech_hardware_db
$env:MONGODB_DATABASE = 'ipksa_fresh_install'
cd backend
python scripts/seed_data.py               # 60s
$env:MONGODB_DATABASE = 'tech_hardware_db' # khôi phục cho backend cũ
```

Khởi động backend với `MONGODB_DATABASE=ipksa_fresh_install`, chạy
script xong thì drop DB:

```powershell
$env:MONGODB_DATABASE = 'ipksa_fresh_install'
python -m uvicorn app.main:app --port 8000   # cửa sổ riêng
# (cửa sổ khác)
python backend/scripts/t53_fresh_install.py
# Khi pass, xoá DB
python -c "from pymongo import MongoClient; MongoClient().drop_database('ipksa_fresh_install')"
```

Script sẽ từ chối chạy nếu `MONGODB_DATABASE` trỏ vào `tech_hardware_db`.

## 8. Tài liệu tham chiếu

- `docs/PHAN_TICH_THIET_KE_v2.md` — phân tích thiết kế, use case, mô hình dữ liệu
- `docs/TASKLIST.md` — danh sách task và tiêu chí nghiệm thu
- `docs/QUY_TRINH_AGENT.md` — quy trình vận hành agent
- `README_T2_1b.md` — ghi chú khi chuyển domain từ linh kiện PC sang thiết bị nguyên bộ
- `docs/tokenizer_accuracy.md` — báo cáo hiệu chuẩn tokenizer (0% sai lệch trên 10 mẫu)

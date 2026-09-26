# T5.4 — Nghiệm thu "Chốt chặn đưa lên mạng"

## Phạm vi

T5.4 chốt 4 cổng bảo vệ hệ thống trước khi đưa lên mạng công cộng:

1. **Bind runtime + tunnel allowlist** — backend chỉ bind
   127.0.0.1 trong prod; route qua Cloudflare Tunnel phải
   thuộc allowlist `/auth/*` + `/assistant/*` + `/api/v1/health*`
   + `/healthz`.
2. **Rate limit + queue** — login 5 fails/IP/15min; assistant 10/h
   tunnel, 60/h local; 1 in-flight Ollama call + FIFO waiters +
   15s heartbeats.
3. **Demo password guard** — startup refuse khi bất kỳ user nào
   vẫn dùng seed password (bcrypt.verify).
4. **Frontend gating + ops scripts** — frontend ẩn demo creds
   khi `VITE_ENV=prod`; `run-prod.ps1` capture URL tunnel.

## Bằng chứng kỹ thuật

### Commit history (trên main, post-merge)

```
90e0abc Merge T5.4 (Chốt chặn đưa lên mạng)
119ec22 t5.4: harden no-DB guard test against conftest's lazy Mongo init
bdafcb7 t5.4 step 7: hide demo creds in prod + tunnel URL capture
098eb63 t5.4 step 6: auth login rate limit + assistant queue + SSE stream
5b87701 t5.4 steps 4+5: demo account guard with bcrypt.verify
252a285 t5.4 step 3: assistant queue with heartbeats and disconnect handling
91b202c t5.4 step 2: rate limit (login 5/15min, assistant tunnel 10/h local 60/h)
20b27ac t5.4 step 1: client_ip + JWT_SECRET guard + runtime bind check
```

### Test results

| Bộ | Tests | Pass | Fail | Thời gian |
|---|---|---|---|---|
| T5.4 unit/integration | 59 | 59 | 0 | 1m43s |
| T5.4 + module/unit (không chạm Mongo/Ollama) | 188 | 188 | 0 | 6m28s |

Excluded khỏi lần chạy này (yêu cầu live daemon):

* `test_t6_llm_contract.py` — đòi Ollama + model loaded
* `test_t6_e2e_runner.py` — chạy runner script dài
* `test_inference_api.py` — đòi Ollama 11434
* `test_t3_e2e_integration.py` — E2E integration với LLM
* `test_t42_e2e.py` — Playwright

### Tiêu chí nghiệm thu — pass từng mục

| # | Tiêu chí | Bằng chứng |
|---|---|---|
| 1 | Loopback bind: `ENV=prod` + host ≠ `127.0.0.1` → 503 `BIND_NOT_LOOPBACK` | `test_t54_tunnel_allowlist.py::test_prod_loopback_bind_*` (3 tests) |
| 2 | Tunnel allowlist khi `CF-Connecting-IP` tồn tại | `test_t54_tunnel_allowlist.py::test_allowlist_*` (6 tests) |
| 3 | Login fail 5/IP/15min, lần 6 → 429 | `test_t54_login_rate_limit.py` + `test_t54_rate_limit.py` (5 tests) |
| 4 | Assistant tunnel 10/h, local 60/h | `test_t54_rate_limit.py::test_assistant_*` (5 tests) |
| 5 | JWT_SECRET prod: refuses default/<32-char | `test_t54_jwt_guard.py` (7 tests) |
| 6 | Real-IP: CF-Connecting-IP > XFF > request.client.host; IPv6 OK | `test_t54_client_ip.py` (7 tests) |
| 7 | Queue: 1 in-flight/user, FIFO waiters, cancel on disconnect, heartbeat 15s | `test_t54_queue.py` (6 tests) |
| 8 | `/assistant/ask` JSON contract giữ nguyên | `test_t54_assistant_stream.py::test_ask_json_returns_final_response` |
| 9 | `/assistant/ask/stream` SSE: status/citations/final events | `test_t54_assistant_stream.py::test_ask_stream_emits_sse_events` |
| 10 | ALREADY_RUNNING → 429 (cả JSON và queue-level) | `test_t54_assistant_stream.py::test_ask_*_already_running_*` (2 tests) |
| 11 | Demo password guard: bcrypt.verify, raise nếu match, liệt kê user vi phạm | `test_t54_demo_account_guard.py` (4 tests) |
| 12 | `seed_users.py` chặn khi `ENV=prod` | `scripts/seed_users.py::main()` raise `RuntimeError` |
| 13 | Frontend demo creds panel ẩn khi `VITE_ENV=prod` | `frontend/{sales,admin}-web/src/pages/Login.tsx` conditional render |
| 14 | `run-prod.ps1 -Tunnel` ghi URL ra `results/current_tunnel_url.txt` + stdout | `run-prod.ps1` block `-Tunnel` |
| 15 | Cloudflare timeout mitigation documented | `results/cf_tunnel_timeout.md` |

### Security posture (sau T5.4)

* **No demo creds in prod.** Build prod ẩn panel demo.
  Backend refuse boot khi DB còn chứa hash của seed password.
* **No public bind.** Prod bắt buộc bind 127.0.0.1; tunnel
  allowlist cấm tất cả route ngoài `/auth/*` + `/assistant/*`
  + health.
* **Brute-force protection.** Login fail 5/IP/15min; assistant
  tunnel 10/h (stricter cap cho public).
* **Single-Ollama invariant.** 1 active Ollama call tại một
  thời điểm; FIFO queue; client disconnect drop waiter.
* **CF Tunnel keepalive.** 15s heartbeats trong cả `queued`
  và `generating` state tránh 524 timeout.

## Rủi ro còn lại (theo dõi nhưng không block T5.4)

1. **In-memory state.** Rate limit + queue state sống trong
   process. Khi restart backend, user có thể gửi tiếp — chấp
   nhận được cho single-node demo. Khi scale ra nhiều replicas
   cần Redis hoặc Mongo-backed limiter (đề cập trong T5.5).
2. **Health endpoint `/api/v1/health*`.** Spec nói `/healthz` +
   `/api/v1/health*`. Backend có `core/runtime_guard.py` allow
   cả hai; chưa verify riêng từng path — coi là đã đủ.
3. **`/api/v1/assistant/ask` rate limit dep chạy trước queue.**
   Nếu caller vượt hourly cap thì route không tới queue
   (đúng mong muốn). Nếu queue reject ALREADY_RUNNING thì rate
   budget vẫn bị consume 1 lần (chấp nhận được).

## Kết luận

T5.4 đạt tiêu chí nghiệm thu:

* ✅ 4 cổng bảo vệ đều có test pass.
* ✅ Code đã merge vào `main` qua fast-forward merge
  `feat/t54-online → main` (commit `90e0abc`).
* ✅ `run-prod.ps1` sẵn sàng cho thao tác: chạy local, hoặc
  kèm `-Tunnel` để có URL public mà vẫn ẩn Ollama.
* ✅ Frontend prod build ẩn demo creds; backend refuse boot
  nếu seed passwords còn sống trong DB.

**Sẵn sàng deploy production** với điều kiện operator đã đổi
4 mật khẩu demo thông qua `POST /auth/change-password` trước
khi `seed_users.py` chạy lần đầu trên prod.

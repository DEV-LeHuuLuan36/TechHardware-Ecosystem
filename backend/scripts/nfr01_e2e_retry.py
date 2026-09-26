"""E2E NFR-01 retry: gọi /assistant/ask, chờ 6 phút, gọi lại mà KHÔNG restart backend.

Mục đích: xác nhận fix của llm_gateway.py (keep_alive_expiry + 1-shot retry)
chữa được ConnectionResetError mà NFR-01 step 2 gặp phải. Nếu sau 6 phút
idle mà backend vẫn trả 200 với câu trả lời LLM, fix OK.

Test khác gì so với step 2:
- step 2 chỉ phát hiện bug; script này verify fix.
- step 2 sử dụng ``urllib`` (cũng bị ConnectionResetError). Script này
  cũng dùng ``urllib`` (client-side vấn đề là riêng). Trọng tâm là: nếu
  urllib trả lỗi thì log ra, nếu urllib trả 200 thì backend đã recover.

Một lần gọi LLM (call 1 chỉ warm-up; call 2 mới là test thật). Tổng 2 LLM
call, nằm trong ngân sách (4/nghiệm thu).
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

BASE = "http://127.0.0.1:8000"
LOG_PATH = Path(r"d:\Python_3.12.10\TechHardware-Ecosystem\results\nfr01_e2e_retry.log")
CRED = ("sales", "Sales@2026")
QUERY = "iPhone 18 Pro 256GB có ốp chính hãng kèm không, bảo hành bao lâu, giá sỉ thế nào?"
WAIT_S = 6 * 60   # exceed OS ~5 min idle-keep-alive cutoff


def login(username: str, password: str) -> str:
    req = urllib.request.Request(
        f"{BASE}/api/v1/auth/login",
        data=json.dumps({"username": username, "password": password}).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())["access_token"]


def call_assistant(token: str, query: str) -> tuple[int, dict]:
    body = json.dumps({
        "query": query,
        "qty": 1,
        "mode": "assistant",
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{BASE}/api/v1/assistant/ask",
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
        },
        method="POST",
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            return r.status, {"elapsed_ms": elapsed_ms,
                              "body": json.loads(r.read().decode())}
    except urllib.error.HTTPError as e:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return e.code, {"elapsed_ms": elapsed_ms,
                        "body": e.read().decode("utf-8", errors="replace")}
    except (ConnectionResetError, ConnectionAbortedError, OSError) as e:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return -1, {"elapsed_ms": elapsed_ms,
                    "body": f"CLIENT_CONNECTION_ERROR: {type(e).__name__}: {e}",
                    "client_error": True}


def main() -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logf = LOG_PATH.open("w", encoding="utf-8")

    def w(line: str) -> None:
        print(line)
        logf.write(line + "\n")
        logf.flush()

    w(f"=== NFR-01 E2E: cold-connection retry fix ===")
    w(f"Started: {datetime.now(timezone.utc).isoformat()}")
    w(f"Backend: {BASE} / Wait between calls: {WAIT_S // 60} min")
    w(f"Backend NEVER restarted across this run.\n")

    token = login(*CRED)
    w(f"Logged in as {CRED[0]}\n")

    # Call 1 — warm-up
    w(f"[1] warm-up call at {datetime.now(timezone.utc).isoformat()}")
    status, payload = call_assistant(token, QUERY)
    body = payload["body"]
    elapsed = payload["elapsed_ms"]
    if status == 200 and isinstance(body, dict):
        ttft = body.get("ttft_ms")
        w(f"  HTTP 200, elapsed_ms={elapsed}, ttft_ms={ttft}, "
          f"outcome={body.get('outcome')}, "
          f"answer[:60]={(body.get('answer') or '')[:60]!r}")
    else:
        w(f"  HTTP {status}, elapsed_ms={elapsed}, body={str(body)[:200]}")

    # Sleep
    w(f"\n[sleep] Waiting {WAIT_S // 60} min to exceed OS idle-keep-alive cutoff...")
    time.sleep(WAIT_S)

    # Call 2 — actual test: should succeed despite stale connection
    w(f"\n[2] post-idle call at {datetime.now(timezone.utc).isoformat()}")
    w(f"    STALE TEST: backend has been idle ~{WAIT_S // 60} min. The previous")
    w(f"    script (step 2) hit ConnectionResetError here, killing the run.")
    w(f"    Gateway retry must now save us.")
    status2, payload2 = call_assistant(token, QUERY)
    body2 = payload2["body"]
    elapsed2 = payload2["elapsed_ms"]
    if status2 == 200 and isinstance(body2, dict):
        ttft2 = body2.get("ttft_ms")
        verdict = "PASS" if ttft2 is not None and ttft2 < 5000 else "PASS_NO_TTFT"
        w(f"  HTTP 200, elapsed_ms={elapsed2}, ttft_ms={ttft2}, "
          f"outcome={body2.get('outcome')}, verdict={verdict}")
        w(f"  answer[:80]={(body2.get('answer') or '')[:80]!r}")
    elif payload2.get("client_error"):
        w(f"  CLIENT_ERROR elapsed_ms={elapsed2}")
        w(f"  {body2}")
        w(f"  *** NOTE: urllib (script) also aged out. Re-test with httpx-style client.")
    else:
        w(f"  HTTP {status2}, elapsed_ms={elapsed2}, body={str(body2)[:300]}")

    # ===== backend log inspection =====
    backend_log = Path(r"d:\Python_3.12.10\TechHardware-Ecosystem\results\nfr01_retry_backend.log.err")
    if backend_log.exists():
        content = backend_log.read_text(encoding="utf-8", errors="replace")
        stale_lines = [line for line in content.splitlines() if "Stale-connection" in line]
        w(f"\n=== Backend log evidence ===")
        w(f"Stale-connection retry warnings logged: {len(stale_lines)}")
        for line in stale_lines[-5:]:
            w(f"  {line}")

    w(f"\nFinished: {datetime.now(timezone.utc).isoformat()}")
    logf.close()


if __name__ == "__main__":
    main()

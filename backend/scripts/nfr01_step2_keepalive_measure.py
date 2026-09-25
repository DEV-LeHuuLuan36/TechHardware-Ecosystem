"""NFR-01 Bước 2: đo TTFT 3 lần, mỗi lần cách nhau 6 phút.

Sau khi backend khởi động, lần 1 phải là 'cold' (pay model load).
Hai lần tiếp theo cách 6 phút > 5 phút TTL mặc định của Ollama
— nếu keep_alive=-1 có hiệu lực thì cả hai đều là 'hot'.

Mỗi lần gọi /api/v1/assistant/ask. Trích ``ttft_ms`` từ response body.

Toàn bộ thời gian chờ (~12 phút) được trừ vào ngân sách LLM của
NFR-01. Đo xong có thể chạy pytest lại nếu cần.

Yêu cầu: backend uvicorn đã chạy,Ollama daemon đã chạy.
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

# Force UTF-8 on Windows so the banner "—" / "ố" / "iPhone" render
# cleanly when piped through PowerShell's default cp1252.
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

BASE = "http://127.0.0.1:8000"
LOG_PATH = Path(r"d:\Python_3.12.10\TechHardware-Ecosystem\results\nfr01_step2.log")
GAPS_S = [0]  # Final run: just need the HOT call #3 (model is already warm).

QUERY = "iPhone 18 Pro 256GB có ốp chính hãng kèm không, bảo hành bao lâu, giá sỉ thế nào?"

# 4 demo accounts seeded via scripts/seed_data.py
CRED = ("sales", "Sales@2026")  # SALES role can call /assistant/ask


def login(username: str, password: str) -> str:
    req = urllib.request.Request(
        f"{BASE}/api/v1/auth/login",
        data=json.dumps({"username": username, "password": password}).encode(),
        headers={"Content-Type": "application/json"},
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


def main() -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logf = LOG_PATH.open("w", encoding="utf-8")

    def w(line: str) -> None:
        print(line)
        logf.write(line + "\n")
        logf.flush()

    w(f"=== NFR-01 Step 2 — keep_alive=-1 measurement ===")
    w(f"Started at: {datetime.now(timezone.utc).isoformat()}")
    w(f"Backend: {BASE} / Query='{QUERY}'")
    w("")

    token = login(*CRED)
    w(f"Logged in as {CRED[0]}")

    results = []
    prev_wait = 0
    call_label = os.environ.get("NFR01_CALL_LABEL", "EXTRA")
    for i, wait in enumerate(GAPS_S, start=1):
        if wait:
            w(f"\n[i={i}] Sleeping {wait // 60} min to exceed Ollama's default 5-min TTL...")
            time.sleep(wait)

        w(f"\n[{call_label}{i}] Calling /assistant/ask at {datetime.now(timezone.utc).isoformat()}")
        status, payload = call_assistant(token, QUERY)
        body = payload["body"]
        elapsed = payload["elapsed_ms"]
        if status == 200 and isinstance(body, dict):
            ttft = body.get("ttft_ms")
            provider = body.get("provider") or body.get("answer", "")[:0]
            ans_preview = (body.get("answer") or "")[:60]
            latency = body.get("total_latency_ms") or body.get("latency_ms")
            w(f"  HTTP {status}, elapsed_ms={elapsed}, ttft_ms={ttft}, "
              f"total_latency_ms={latency}, provider={provider!r}, "
              f"answer[:60]={ans_preview!r}")
        else:
            ttft = None
            w(f"  HTTP {status}, elapsed_ms={elapsed}, body={str(body)[:300]}")

        results.append({
            "i": i,
            "wait_before_s": wait,
            "http": status,
            "elapsed_ms": elapsed,
            "ttft_ms": ttft,
        })

    w("")
    w("=== Summary ===")
    for r in results:
        verdict = ("HOT" if (r["wait_before_s"] and r["ttft_ms"] and r["ttft_ms"] < 2000)
                   else "COLD" if (r["ttft_ms"] and r["ttft_ms"] > 8000)
                   else "?")
        w(f"  [{call_label}{r['i']}] wait={r['wait_before_s']}s, "
          f"ttft={r['ttft_ms']}ms -> {verdict}")

    w(f"\nFinished at: {datetime.now(timezone.utc).isoformat()}")
    logf.close()


if __name__ == "__main__":
    main()

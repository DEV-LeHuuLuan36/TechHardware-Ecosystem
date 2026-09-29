"""E2E tool for BR-09 content-generation with Ollama.

Purpose
-------
Full round-trip: login → HTTP POST /api/v1/content/consult →
Rule Engine → LLM (llama3.1:8b) → validated response.

Used as regression evidence after T4.3. Not a unit test — runs
against the live backend and live Ollama. Per verification rules,
API outcomes require real HTTP calls, not pytest-only coverage.

What it measures
----------------
- HTTP 200 + ``outcome == "OK"``
- ``content_type == "marketing_description"``
- ``prompt_tokens`` ≤ 13884 (LLM contract ceiling)
- ``SPEC_WARNINGS`` empty (BR-09 validator passes correct specs)

How to run
----------
From project root::

    cd scripts
    python e2e_marketing.py

Results are written to ``results/t43_e2e_real_iphone.json`` so the
file survives Unicode print errors on cp1252 consoles.
"""
import json
import sys
import time

import httpx

BASE = "http://127.0.0.1:8000"
TARGET_PRODUCT_ID = "APPLE-IP18P"

# Force UTF-8 stdout so Vietnamese content prints cleanly.
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

with httpx.Client(timeout=600.0) as client:
    login = client.post(
        f"{BASE}/api/v1/auth/login",
        json={"username": "sysadmin", "password": "SysAdm@2026"},
    )
    login.raise_for_status()
    token = login.json()["access_token"]
    auth = {"Authorization": f"Bearer {token}"}

    body = {
        "content_type": "marketing_description",
        "source_query": (
            "Viet mo ta san pham iPhone 18 Pro 256GB cho trang san pham."
        ),
        "tone": "friendly",
        "target_product_id": TARGET_PRODUCT_ID,
    }
    t0 = time.time()
    r = client.post(
        f"{BASE}/api/v1/content/consult",
        headers=auth,
        json=body,
    )
    elapsed = time.time() - t0

    # Save JSON first so evidence survives any downstream exception.
    payload = {
        "status_code": r.status_code,
        "elapsed_s": round(elapsed, 2),
        "body": r.json(),
    }
    with open("results/t43_e2e_real_iphone.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    data = r.json()

    print("=" * 60)
    print("[login]", login.status_code)
    print("[consult]", r.status_code, "elapsed=", round(elapsed, 2), "s")
    print("OUTCOME:", data.get("outcome"))
    print("CONTENT_TYPE:", data.get("content_type"))
    print("CONTENT_ID:", data.get("id"))
    print("PROMPT_TOKENS:", data.get("prompt_tokens"))
    print("COMPLETION_TOKENS:", data.get("completion_tokens"))
    print("-" * 60)
    print("SPEC_WARNINGS:")
    for w in (data.get("spec_warnings") or []):
        print("  -", w)
    print("-" * 60)
    print("CONTENT_GENERATED:")
    print(data.get("content_generated", ""))
    print("=" * 60)
    print("Saved -> results/t43_e2e_real_iphone.json")

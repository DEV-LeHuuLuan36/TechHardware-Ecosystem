"""End-to-end marketing content generator smoke test through the live API."""



























import json
import os
import sys
import tempfile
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
    # Write evidence to a temp directory outside the repo. ``results/``
    # was removed during the repo cleanup; this script is now a manual
    # smoke check, not a CI artefact collector.
    out_dir = tempfile.mkdtemp(prefix="th_e2e_marketing_")
    out_path = os.path.join(out_dir, "t43_e2e_real_iphone.json")
    with open(out_path, "w", encoding="utf-8") as f:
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
    print(f"Saved -> {out_path}")

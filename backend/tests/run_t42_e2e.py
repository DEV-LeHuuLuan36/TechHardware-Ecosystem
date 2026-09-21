"""T4.2 — Standalone E2E runner. Skips the project's conftest seed/print
to keep PowerShell stdout clean (cp1252).

Calls each of the three content_type EXACTLY ONCE.  Total LLM calls = 3.

Run:
    RUN_E2E=1 python backend/tests/run_t42_e2e.py
"""
import os
import sys
import requests

BASE = "http://127.0.0.1:8000/api/v1"


def _login() -> str:
    r = requests.post(
        f"{BASE}/auth/login",
        json={"username": "sales", "password": "Sales@2026"},
        timeout=10,
    )
    r.raise_for_status()
    return r.json()["access_token"]


def main() -> int:
    if "RUN_E2E" not in os.environ:
        print("Set RUN_E2E=1 to run this script.")
        return 1
    token = _login()
    headers = {"Authorization": f"Bearer {token}"}

    queries = {
        "customer_reply": (
            "Khách hỏi iPhone 18 Pro 256GB giá bao nhiêu, "
            "bảo hành ra sao, có ốp chính hãng không."
        ),
        "quote_email": (
            "Khách doanh nghiệp cần báo giá 30 chiếc iPhone 18 "
            "Pro 256GB cho nhân viên."
        ),
        "cskh_script": (
            "Khách mua iPhone 18 Pro 256GB đã 2 tuần hỏi thủ tục "
            "đổi trả khi bị lỗi màn hình."
        ),
    }

    created_ids = []
    for ct, query in queries.items():
        print(f"[CALL] {ct} ...", flush=True)
        r = requests.post(
            f"{BASE}/content/consult",
            headers=headers,
            json={"content_type": ct, "source_query": query},
            timeout=180,
        )
        print(f"[RESP] {ct}: HTTP {r.status_code}", flush=True)
        assert r.status_code == 200, f"{ct}: {r.status_code} {r.text[:200]}"
        data = r.json()
        assert data["content_type"] == ct, data
        assert data["id"], data
        if data["outcome"] != "NO_DATA":
            assert data["content_generated"], f"empty generated for {ct}: {data}"
        print(
            f"  outcome={data['outcome']} "
            f"len(generated)={len(data.get('content_generated') or '')} "
            f"prompt_tokens={data.get('prompt_tokens')} "
            f"completion_tokens={data.get('completion_tokens')}",
            flush=True,
        )
        created_ids.append(data["id"])

    # PATCH
    target_id = created_ids[0]
    edited = "Nội dung Sales đã sửa — kiểm tra DB."
    print(f"[CALL] PATCH {target_id}", flush=True)
    r = requests.patch(
        f"{BASE}/content/consult/{target_id}",
        headers=headers,
        json={"content": edited, "title": "Bản Sales sửa"},
        timeout=10,
    )
    print(f"[RESP] PATCH: HTTP {r.status_code}", flush=True)
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True

    # LIST
    print("[CALL] GET /content/consult", flush=True)
    r = requests.get(
        f"{BASE}/content/consult", headers=headers, timeout=10
    )
    print(f"[RESP] LIST: HTTP {r.status_code}", flush=True)
    assert r.status_code == 200
    items = r.json()["items"]
    assert any(it["id"] == target_id for it in items), items
    target = next(it for it in items if it["id"] == target_id)
    assert target["content_final"] == edited, target
    assert target["edited_at"] is not None, target

    print("E2E OK", flush=True)
    for cid in created_ids:
        print(f"  created_id={cid}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

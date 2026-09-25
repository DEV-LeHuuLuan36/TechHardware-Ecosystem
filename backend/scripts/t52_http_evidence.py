"""T5.2 — HTTP evidence collector.

Hits the dashboard endpoints with three credential scenarios and saves
each response to a separate file so the report can quote them verbatim.
"""
from __future__ import annotations

import json
import os
import sys

import urllib.request
import urllib.error

BASE = "http://127.0.0.1:8000"
RESULTS = r"d:\Python_3.12.10\TechHardware-Ecosystem\results"


def login(username: str, password: str) -> str:
    req = urllib.request.Request(
        f"{BASE}/api/v1/auth/login",
        data=json.dumps({"username": username, "password": password}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        payload = json.loads(r.read().decode())
        return payload["access_token"]


def call(method: str, path: str, token: str | None = None) -> tuple[int, dict, str]:
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"{BASE}{path}", headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return (
                r.status,
                dict(r.headers),
                r.read().decode("utf-8", errors="replace"),
            )
    except urllib.error.HTTPError as e:
        return (
            e.code,
            dict(e.headers or {}),
            e.read().decode("utf-8", errors="replace") if e.fp else "",
        )


def save(scenario: str, status: int, headers: dict, body: str) -> None:
    out = os.path.join(RESULTS, f"t52_http_{scenario}.txt")
    with open(out, "w", encoding="utf-8") as f:
        f.write(f"HTTP {status}\n")
        for k, v in headers.items():
            f.write(f"{k}: {v}\n")
        f.write("\n--- BODY ---\n")
        # truncate CSV preview to first 5 lines after header for CSV
        if scenario.endswith("csv"):
            lines = body.splitlines()
            f.write("\n".join(lines[:5 + 1]) + "\n")
            f.write(f"\n[truncated; full CSV has {len(lines)} lines]\n")
        else:
            f.write(body[:2000] + ("\n... [truncated]" if len(body) > 2000 else ""))
    print(f"[saved] {out} (HTTP {status})")


def main() -> int:
    mgr = login("sales_manager", "SalesMgr@2026")
    sales = login("sales", "Sales@2026")
    print(f"mgr token len = {len(mgr)}, sales token len = {len(sales)}")

    # Scenario A — manager (expect 200)
    s, h, b = call("GET", "/api/v1/dashboard/quality", mgr)
    save("mgr_quality_200", s, h, b)

    # Scenario B — sales (expect 403)
    s, h, b = call("GET", "/api/v1/dashboard/quality", sales)
    save("sales_quality_403", s, h, b)

    # Scenario C — no token (expect 401)
    s, h, b = call("GET", "/api/v1/dashboard/quality", None)
    save("notoken_quality_401", s, h, b)

    # Scenario D — CSV (manager)
    s, h, b = call("GET", "/api/v1/dashboard/quality/export.csv", mgr)
    save("mgr_csv", s, h, b)

    return 0


if __name__ == "__main__":
    sys.exit(main())

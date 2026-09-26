"""T5.3 Mục 1: verify fresh install end-to-end.

Runs against a DEDICATED database (``$MONGODB_DATABASE`` must already be
set by the caller to e.g. ``ipksa_fresh_install``). Never touches
``tech_hardware_db``.

Steps:
 1. Run ``scripts/seed_data.py`` (catalog) + ``scripts/seed_users.py``
    + ``scripts/ingest_knowledge.py`` (knowledge snapshot via T1.2).
 2. POST /api/v1/auth/login for 4 demo users -> expect 4x200
 3. POST /api/v1/assistant/ask with the iPhone-30-chiếc scenario ->
    expect substring "819.000.000" (or "819000000") in the answer

Exit code 0 on success, 1 on failure.

Usage (PowerShell):

    $env:MONGODB_DATABASE = "ipksa_fresh_install"
    $env:OLLAMA_HTTP_TIMEOUT = "180"
    python backend/scripts/t53_fresh_install.py

Usage (Bash):

    MONGODB_DATABASE=ipksa_fresh_install python backend/scripts/t53_fresh_install.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

# Where the project root lives relative to this script (backend/scripts/).
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# --- 1. Base URL & timeout ---------------------------------------------------
BASE_URL = os.getenv("T53_BASE_URL", "http://127.0.0.1:8000")
HTTP_TIMEOUT_S = float(os.getenv("T53_HTTP_TIMEOUT", "210"))

# --- 2. The 4 demo accounts are TAI_KHOAN.md, header says they're gitignored.
#    We keep them in code here ONLY because this verify script lives in
#    scripts/ (which is committed); the encryption is bcrypt on the seed
#    side, the verify side just needs plaintext to POST /auth/login. --------
USERS = [
    ("sales",         "Sales@2026"),
    ("product_admin", "ProdAdm@2026"),
    ("sales_manager", "SalesMgr@2026"),
    ("sysadmin",      "SysAdm@2026"),
]

# --- 3. Scenario: iPhone 30 chiếc + ốp + bảo hành + giá sỉ -------------------
SCENARIO_QUERY = (
    "Khách doanh nghiệp muốn lấy 30 chiếc iPhone 18 Pro 256GB, "
    "có ốp chính hãng kèm không, bảo hành bao lâu, "
    "tính giá sỉ tổng cộng luôn."
)

# Expected substring. Discount tiers (from scripts/seed_data.py):
#   1-9   -> 0%
#   10-19 -> 5%
#   20-49 -> 9%
#   50+   -> 13%
# iPhone 18 Pro 256GB VN price = 30,000,000 VND (SKU IP18P-256-XAM-VN).
# 30 units -> tier 20-49 -> 9% discount.
# Phone line:     30 * 30,000,000 * (1 - 0.09) = 819,000,000 VND
# Case line:      30 * 800,000    * (1 - 0.09) =  21,840,000 VND
# Grand total:    840,840,000 VND  (only if accessory is included)
# We assert that the phone-only line ``819.000.000`` appears — that is
# the canonical "30 chiếc iPhone 18 Pro" price advertised in the cheatsheet.
EXPECTED_PRICE_VARIANTS = [
    "819.000.000",
    "819000000",
    "840.840.000",
    "840840000",
]


def _check_db_env() -> None:
    """Refuse to run against ``tech_hardware_db`` — this script is for
    fresh-install verification on a disposable DB."""
    db = os.getenv("MONGODB_DATABASE", "")
    if not db:
        print("FATAL: MONGODB_DATABASE env var is not set.", file=sys.stderr)
        print("       Set it to a disposable name before running:", file=sys.stderr)
        print("       Windows:  $env:MONGODB_DATABASE = 'ipksa_fresh_install'", file=sys.stderr)
        print("       Bash:     MONGODB_DATABASE=ipksa_fresh_install ...", file=sys.stderr)
        sys.exit(2)
    if db == "tech_hardware_db":
        print("FATAL: refusing to run against 'tech_hardware_db'.", file=sys.stderr)
        print("       Use a disposable DB name.", file=sys.stderr)
        sys.exit(2)
    print(f"[db] using MONGODB_DATABASE={db}")


def _login(username: str, password: str) -> str:
    import httpx

    r = httpx.post(
        f"{BASE_URL}/api/v1/auth/login",
        json={"username": username, "password": password},
        timeout=HTTP_TIMEOUT_S,
    )
    r.raise_for_status()
    body = r.json()
    token = body.get("access_token")
    if not token:
        raise RuntimeError(f"{username}: no access_token in response")
    return token


def _ask(token: str, query: str) -> str:
    import httpx

    r = httpx.post(
        f"{BASE_URL}/api/v1/assistant/ask",
        headers={"Authorization": f"Bearer {token}"},
        json={"query": query, "mode": "qa"},
        timeout=HTTP_TIMEOUT_S,
    )
    r.raise_for_status()
    body = r.json()
    return (body.get("answer") or "")


def _run_seed() -> None:
    """Invoke the three official seed scripts in order, against the
    same ``MONGODB_DATABASE`` we are about to verify. Each must exit 0.
    Seed 1 = catalog (T2.1b). Seed 2 = 4 RBAC users (T5.3). Seed 3 =
    knowledge ingest via T1.2 lifecycle (T2.1b/c2).
    """
    for script in ("seed_data.py", "seed_users.py", "ingest_knowledge.py"):
        path = PROJECT_ROOT / "scripts" / script
        print(f"[seed] running {script}")
        env = os.environ.copy()
        proc = subprocess.run(
            [sys.executable, str(path)],
            cwd=str(PROJECT_ROOT),
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            print(f"[seed] FAILED ({script}, exit {proc.returncode})")
            print("  stdout tail:", proc.stdout.splitlines()[-15:])
            print("  stderr tail:", proc.stderr.splitlines()[-15:])
            raise SystemExit(1)


def main() -> int:
    _check_db_env()

    print(f"[base] {BASE_URL}")

    # --- Phase 0: ensure the DB has catalog + users + knowledge snapshot.
    _run_seed()

    # --- Phase 1: 4x login -------------------------------------------------
    tokens: dict[str, str] = {}
    t0 = time.perf_counter()
    for username, password in USERS:
        try:
            token = _login(username, password)
            tokens[username] = token
            print(f"[login] {username:<14} -> 200 OK  token=...{token[-8:]}")
        except Exception as exc:  # noqa: BLE001
            print(f"[login] {username:<14} -> FAIL: {exc}")
            return 1
    login_elapsed = time.perf_counter() - t0
    print(f"[login] 4/4 OK in {login_elapsed:.2f}s")

    # --- Phase 2: scenario -> expect price in answer ----------------------
    sysadmin_token = tokens["sysadmin"]
    print(f"[scenario] query={SCENARIO_QUERY!r}")
    t1 = time.perf_counter()
    try:
        answer = _ask(sysadmin_token, SCENARIO_QUERY)
    except Exception as exc:  # noqa: BLE001
        print(f"[scenario] FAIL: {exc}")
        return 1
    ask_elapsed = time.perf_counter() - t1
    print(f"[scenario] /assistant/ask answered in {ask_elapsed:.1f}s")
    print(f"[scenario] answer (first 500 chars):")
    print("    " + answer[:500].replace("\n", "\n    "))

    if not any(needle in answer for needle in EXPECTED_PRICE_VARIANTS):
        print(
            f"[scenario] FAIL: none of {EXPECTED_PRICE_VARIANTS!r} found in answer.",
            file=sys.stderr,
        )
        return 1

    matched = next(n for n in EXPECTED_PRICE_VARIANTS if n in answer)
    print(f"[scenario] PASS: expected price '{matched}' present.")

    print("\nALL GREEN.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

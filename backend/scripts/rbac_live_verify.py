"""Live RBAC verification against a running API.

Runs against the isolated verification database (``MONGODB_DATABASE``
pointing at a throw-away DB) so the real catalogue, the real accounts
and the Current session are never touched. Every assertion covers one
rule of ``docs/rbac/RBAC_PERMISSION_MATRIX.md``.
"""

from __future__ import annotations

import argparse
import sys
from typing import Optional

import httpx

sys.path.insert(0, ".")

PREFIX = "rbacv"
PASSWORD = "RbacVerify@2026"

FAILURES: list[str] = []
PASSES = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASSES
    if ok:
        PASSES += 1
        print(f"  PASS  {name}")
    else:
        FAILURES.append(f"{name} :: {detail}")
        print(f"  FAIL  {name} :: {detail}")


def login(client: httpx.Client, username: str, password: str) -> Optional[str]:
    resp = client.post(
        "/auth/login", json={"username": username, "password": password}
    )
    if resp.status_code != 200:
        print(f"  login failed for {username}: {resp.status_code} {resp.text[:200]}")
        return None
    return resp.json()["access_token"]


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def docx_bytes() -> bytes:
    """Build a valid catalogue DOCX with the project's own exporter.

    Using the exporter guarantees the reader accepts the file, so the
    upload path is exercised end to end instead of stopping at the
    "cannot open DOCX" error.
    """
    from services.docx_versions.exporter import ExporterDocCatalogue
    from services.docx_versions.reader import CatalogueData, ProductRow, VariantRow

    variant = VariantRow(
        sku="RBACV-SKU-001",
        product_name="SP kiểm chứng RBAC",
        brand="TechStore",
        category="phone",
        list_price=1_000_000.0,
        product_code="RBACV-CODE-001",
        storage="256GB",
        color="Đen",
        region="VN",
        stock=10,
    )
    product = ProductRow(
        product_code="RBACV-CODE-001",
        variants=[variant],
        category="phone",
        brand="TechStore",
    )
    data = CatalogueData(
        session_name="RBAC verify",
        products=[product],
        guides=[],
        policies=[],
        discount_tiers=[],
        combos=[],
        others=[],
    )
    return ExporterDocCatalogue().write(data)


def clear_pending_sessions(client: httpx.Client, admin: dict) -> None:
    """Reject any leftover pending session so the script can be re-run.

    The verification database is disposable, but a pending session
    left behind by an earlier run would block the next upload with
    ``PENDING_SESSION_EXISTS``. The admin account clears the queue.
    """
    resp = client.get("/docx-sessions/pending", headers=admin)
    if resp.status_code != 200:
        return
    pending = resp.json()
    session_id = pending.get("id") if isinstance(pending, dict) else None
    if not session_id:
        return
    resp = client.post(
        f"/docx-sessions/{session_id}/reject",
        headers=admin,
        json={"reason": "RBAC verify: reset the queue before a new run"},
    )
    print(f"  reset leftover pending session {session_id} -> {resp.status_code}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8001/api/v1")
    parser.add_argument("--admin-user", default="rbacvadmin")
    parser.add_argument("--admin-password", default=PASSWORD)
    args = parser.parse_args()

    with httpx.Client(base_url=args.base, timeout=60.0, follow_redirects=True) as client:
        admin_token = login(client, args.admin_user, args.admin_password)
        if not admin_token:
            print("FATAL: could not log in as the admin account")
            return 2
        admin = auth(admin_token)
        clear_pending_sessions(client, admin)

        accounts = [
            (f"{PREFIX}sm", "SALES_MANAGER"),
            (f"{PREFIX}sm2", "SALES_MANAGER"),
            (f"{PREFIX}pa", "PRODUCT_ADMIN"),
            (f"{PREFIX}sl", "SALES"),
            (f"{PREFIX}sl2", "SALES"),
        ]

        tokens: dict[str, str] = {}
        for username, _role in accounts:
            tok = login(client, username, PASSWORD)
            if not tok:
                return 2
            tokens[username] = tok

        sm = auth(tokens[f"{PREFIX}sm"])
        sm2 = auth(tokens[f"{PREFIX}sm2"])
        pa = auth(tokens[f"{PREFIX}pa"])
        sl = auth(tokens[f"{PREFIX}sl"])
        sl2 = auth(tokens[f"{PREFIX}sl2"])

        print()
        print("=== 1. sales_manager: upload + submit allowed ===")
        resp = client.post(
            "/docx-sessions",
            headers=sm,
            files={"file": ("rbacv.docx", docx_bytes(), "application/vnd.ms-word")},
            data={"session_name": "RBAC verify session"},
        )
        check(
            "manager can submit a session (201)",
            resp.status_code == 201,
            f"{resp.status_code} {resp.text[:300]}",
        )
        session_id = resp.json()["session"]["id"] if resp.status_code == 201 else None
        if session_id:
            check(
                "the new session is PendingApproval",
                resp.json()["session"]["status"] == "PendingApproval",
                str(resp.json()["session"].get("status")),
            )
            check(
                "the new session records the uploader",
                resp.json()["session"]["uploaded_by"] == f"{PREFIX}sm",
                str(resp.json()["session"].get("uploaded_by")),
            )

        print()
        print("=== 2. sales_manager: approve / reject forbidden ===")
        if session_id:
            resp = client.post(f"/docx-sessions/{session_id}/approve", headers=sm)
            check(
                "manager approve -> 403",
                resp.status_code == 403,
                f"{resp.status_code} {resp.text[:300]}",
            )
            resp = client.post(
                f"/docx-sessions/{session_id}/reject", headers=sm, json={"reason": "x"}
            )
            check(
                "manager reject -> 403",
                resp.status_code == 403,
                f"{resp.status_code} {resp.text[:300]}",
            )

        print()
        print("=== 3. product_admin: review queue visible, reject with reason ===")
        resp = client.get("/docx-sessions/pending", headers=pa)
        check(
            "product_admin reads the pending queue (200)",
            resp.status_code == 200,
            f"{resp.status_code} {resp.text[:300]}",
        )
        resp = client.get("/docx-sessions", headers=pa)
        check(
            "product_admin lists sessions (200)",
            resp.status_code == 200,
            f"{resp.status_code} {resp.text[:300]}",
        )
        if session_id:
            resp = client.get(f"/docx-sessions/{session_id}/diff", headers=pa)
            check(
                "product_admin reads the session diff (200)",
                resp.status_code == 200,
                f"{resp.status_code} {resp.text[:300]}",
            )
            if resp.status_code == 200:
                diff = resp.json().get("diff_vs_current") or {}
                check(
                    "the diff carries real added/removed counts",
                    "products_added" in diff and "products_removed" in diff,
                    f"diff keys={sorted(diff.keys())}",
                )
            resp = client.get(f"/docx-sessions/{session_id}/diff", headers=sm2)
            check(
                "another manager cannot read the diff -> 403",
                resp.status_code == 403,
                f"{resp.status_code} {resp.text[:200]}",
            )
            # A blank reason must fail on the reason rule, so the session
            # has to still be PendingApproval.
            resp = client.post(
                f"/docx-sessions/{session_id}/reject", headers=pa, json={"reason": "   "}
            )
            check(
                "product_admin reject without a reason -> 422/400",
                resp.status_code in (400, 422),
                f"{resp.status_code} {resp.text[:300]}",
            )
            resp = client.post(
                f"/docx-sessions/{session_id}/reject",
                headers=pa,
                json={"reason": "RBAC verify: giá sai"},
            )
            check(
                "product_admin rejects with a reason (200)",
                resp.status_code == 200,
                f"{resp.status_code} {resp.text[:300]}",
            )

        print()
        print("=== 4. manager: sees the rejection reason, can resubmit ===")
        resp = client.get("/docx-sessions", headers=sm)
        rows = resp.json() if resp.status_code == 200 else []
        mine = [r for r in rows if r.get("uploaded_by") == f"{PREFIX}sm"]
        foreign = [
            r
            for r in rows
            if r.get("uploaded_by") not in (f"{PREFIX}sm", None)
            and r.get("status") != "Current"
        ]
        check(
            "manager sees no foreign draft (the Current session stays visible)",
            not foreign,
            f"rows={[(r.get('uploaded_by'), r.get('status')) for r in rows]}",
        )
        rejected = [
            r
            for r in mine
            if r.get("status") == "Rejected" and r.get("id") == session_id
        ]
        check(
            "the rejection reason is stored on the session",
            bool(rejected) and bool(rejected[0].get("rejection_reason")),
            f"rejected={rejected}",
        )
        if rejected:
            resp = client.post(f"/docx-sessions/{rejected[0]['id']}/resubmit", headers=sm)
            check(
                "manager resubmits the rejected session (200)",
                resp.status_code == 200,
                f"{resp.status_code} {resp.text[:300]}",
            )
            resp = client.get("/docx-sessions", headers=sm)
            now = [r for r in resp.json() if r["id"] == rejected[0]["id"]]
            check(
                "the resubmitted session is PendingApproval again",
                bool(now) and now[0]["status"] == "PendingApproval",
                f"status={now[0]['status'] if now else None}",
            )

        print()
        print("=== 5. second manager: cannot see or touch another manager's draft ===")
        resp = client.get("/docx-sessions", headers=sm2)
        rows = resp.json() if resp.status_code == 200 else []
        check(
            "second manager does not see the first manager's draft",
            all(r.get("uploaded_by") != f"{PREFIX}sm" for r in rows),
            f"rows={[(r.get('uploaded_by'), r.get('status')) for r in rows]}",
        )
        if session_id:
            resp = client.get(f"/docx-sessions/{session_id}", headers=sm2)
            check(
                "second manager cannot open the first manager's session -> 403",
                resp.status_code == 403,
                f"{resp.status_code} {resp.text[:200]}",
            )

        print()
        print("=== 6. sales: no upload, no review, no session list ===")
        resp = client.get("/docx-sessions", headers=sl)
        check("sales list sessions -> 403", resp.status_code == 403, f"{resp.status_code}")
        resp = client.post(
            "/docx-sessions/preview",
            headers=sl,
            files={"file": ("rbacv.docx", docx_bytes(), "application/vnd.ms-word")},
        )
        check("sales preview -> 403", resp.status_code == 403, f"{resp.status_code}")
        resp = client.post(
            "/docx-sessions",
            headers=sl,
            files={"file": ("rbacv.docx", docx_bytes(), "application/vnd.ms-word")},
        )
        check("sales upload -> 403", resp.status_code == 403, f"{resp.status_code}")
        resp = client.post("/users", headers=sl, json={"username": "x"})
        check("sales cannot create accounts -> 403", resp.status_code == 403, f"{resp.status_code}")

        print()
        print("=== 7. product_admin: no upload ===")
        resp = client.post(
            "/docx-sessions/preview",
            headers=pa,
            files={"file": ("rbacv.docx", docx_bytes(), "application/vnd.ms-word")},
        )
        check("product_admin preview -> 403", resp.status_code == 403, f"{resp.status_code}")

        print()
        print("=== 8. conversation scope ===")
        resp = client.get("/conversations", headers=sl)
        check("sales list conversations -> 200", resp.status_code == 200, f"{resp.status_code}")
        if resp.status_code == 200:
            items = resp.json().get("items", [])
            check(
                "sales sees only their own conversations",
                all(i.get("username") == f"{PREFIX}sl" for i in items),
                f"usernames={sorted({i.get('username') for i in items})}",
            )
        resp = client.get("/conversations", headers=sl2)
        if resp.status_code == 200:
            items = resp.json().get("items", [])
            check(
                "a second sales account sees only its own conversations",
                all(i.get("username") == f"{PREFIX}sl2" for i in items),
                f"usernames={sorted({i.get('username') for i in items})}",
            )
        resp = client.get("/conversations", headers=sm)
        check(
            "sales_manager sees the team scope (own + direct report)",
            resp.status_code == 200
            and {i.get("username") for i in resp.json().get("items", [])}
            == {f"{PREFIX}sl"},
            f"status={resp.status_code} "
            f"usernames={sorted({i.get('username') for i in resp.json().get('items', [])})}"
            if resp.status_code == 200
            else f"{resp.status_code} {resp.text[:200]}",
        )
        resp = client.get("/conversations", headers=pa)
        check(
            "product_admin list conversations -> 403",
            resp.status_code == 403,
            f"{resp.status_code} {resp.text[:200]}",
        )
        resp = client.get("/conversations", headers=admin)
        check(
            "sysadmin list conversations -> 200 (global view)",
            resp.status_code == 200,
            f"{resp.status_code}",
        )

        print()
        print("=== 9. catalogue lock: session-bound product cannot be edited ===")
        resp = client.get("/products", headers=pa)
        items = resp.json().get("items", []) if resp.status_code == 200 else []
        bound = [p for p in items if p.get("current_session_id")]
        check("the catalogue has a session-bound product", bool(bound), f"items={len(items)}")
        if bound:
            resp = client.put(
                f"/products/{bound[0]['id']}",
                headers=pa,
                json={"name": bound[0]["name"] + " (rbac-verify)"},
            )
            check(
                "edit a session-bound product -> 409 PRODUCT_MANAGED_BY_SESSION",
                resp.status_code == 409 and "PRODUCT_MANAGED_BY_SESSION" in resp.text,
                f"{resp.status_code} {resp.text[:300]}",
            )
            unbound = [p for p in items if not p.get("current_session_id")]
            if unbound:
                resp = client.put(
                    f"/products/{unbound[0]['id']}",
                    headers=pa,
                    json={"name": unbound[0]["name"]},
                )
                check(
                    "a product outside a session stays editable",
                    resp.status_code == 200,
                    f"{resp.status_code} {resp.text[:300]}",
                )

        print()
        print("=== 10. Current catalogue untouched by the run ===")
        resp = client.get("/docx-sessions/current", headers=pa)
        check("current session readable", resp.status_code == 200, f"{resp.status_code}")
        if resp.status_code == 200:
            current = resp.json()
            check(
                "the current session was not the RBAC-verify session",
                current.get("uploaded_by") != f"{PREFIX}sm",
                f"current uploaded_by={current.get('uploaded_by')}",
            )
            print(
                f"  current session no={current.get('session_no')} "
                f"uploaded_by={current.get('uploaded_by')}"
            )
        resp = client.get("/docx-sessions/pending", headers=admin)
        pending = resp.json() if resp.status_code == 200 else None
        check(
            "the verify session is the only pending one",
            bool(pending) and pending.get("uploaded_by") == f"{PREFIX}sm",
            f"pending={pending}",
        )

        print()
        print("=== 11. audit trail for the state transitions ===")
        resp = client.get(
            "/audit-logs", headers=admin, params={"target_type": "docx_session"}
        )
        entries = resp.json() if resp.status_code == 200 else []
        actions = {e.get("action") for e in entries}
        check(
            "audit records the reject transition",
            "docx_session.reject" in actions,
            f"actions={sorted(actions)}",
        )
        reject_entry = next(
            (e for e in entries if e.get("action") == "docx_session.reject"), None
        )
        if reject_entry:
            details = reject_entry.get("details") or {}
            check(
                "the reject audit stores actor, role and status before/after",
                bool(reject_entry.get("actor_username"))
                and bool(reject_entry.get("actor_role"))
                and details.get("status_before") == "PendingApproval"
                and details.get("status_after") == "Rejected"
                and bool(details.get("reason")),
                f"entry={reject_entry}",
            )

        print()
        print(f"=== summary: {PASSES} passed, {len(FAILURES)} failed ===")
        for f in FAILURES:
            print(f"  - {f}")
        return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())

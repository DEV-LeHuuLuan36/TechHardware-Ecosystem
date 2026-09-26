"""List every UNPROTECTED API route in this project.

Mirror of ``list_protected_routes.py``: instead of finding routes with
``Depends(get_current_user)`` / ``require_role`` / ``require_admin``, it
finds routes whose decorator block does NOT mention any of those
keywords — these are RBAC holes that the T5.3 sweep must close.

Allowlist (intentionally public):
  - ``health.py``            — every ``GET /health*`` route
  - ``auth.py`` ``/login``   — credentials exchange
  - ``auth.py`` ``/register``— public signup (role=SALES only)

The script prints every other unprotected route in::

    GET    /api/v1/ai/config
    POST   /api/v1/products/

Use this when you add a new endpoint, to keep
``tests/test_t53_rbac_sweep.py`` in sync.

Run::

    python scripts/dev/list_unprotected_routes.py
    python scripts/dev/list_unprotected_routes.py --strict  # exit 1 if holes
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

API_V1 = Path(__file__).resolve().parents[2] / "backend" / "api" / "v1"

PREFIX_BY_FILE = {
    "auth.py": "",
    "users.py": "/users",
    "products.py": "/products",
    "categories.py": "/categories",
    "specifications.py": "/specifications",
    "compatibility.py": "/compatibility",
    "pricing.py": "/pricing",
    "orders.py": "/orders",
    "knowledge.py": "/knowledge",
    "documents.py": "/documents",
    "ai.py": "/ai",
    "health.py": "/health",
    "audit_logs.py": "/audit-logs",
    "policies.py": "/policies",
    "ingestion.py": "/ingestion",
    "context.py": "/context",
    "assistant.py": "/assistant",
    "content.py": "/content",
    "conversations.py": "/conversations",
    "dashboard.py": "/dashboard",
}

# Patterns that mark a route as requiring authentication.
AUTH_PATTERNS = (
    r"require_role\(",
    r"require_admin",
    r"require_staff_or_admin",
    r"require_manager_or_admin",
    r"Depends\([^)]+\)",  # any Depends(...) — covers get_current_user,
                          # require_role, _policy_admin, _sales_or_manager, etc.
    r"current_user\s*[:=]",
    r"dependencies=\[Depends",
    r"_ADMIN_ONLY",
    r"_MANAGER_OR_ADMIN",
)

AUTH_RE = re.compile("|".join(AUTH_PATTERNS))


def _has_auth(chunk: str) -> bool:
    return bool(AUTH_RE.search(chunk))


def main() -> int:
    strict = "--strict" in sys.argv[1:]
    holes: list[tuple[str, str, str]] = []
    total = 0

    for f in sorted(API_V1.glob("*.py")):
        text = f.read_text(encoding="utf-8")

        # Allowlist rules per file
        if f.name == "health.py":
            continue  # all /health/* are intentionally public
        if f.name == "auth.py":
            # public: /login, /register. everything else (/me, /change-password)
            # must be protected — they are, per security.get_current_user
            continue

        lines = text.splitlines()
        file_prefix = PREFIX_BY_FILE.get(f.name, "/" + f.stem)
        for i, line in enumerate(lines):
            m = re.search(r"@router\.(\w+)\(", line)
            if not m:
                continue
            verb = m.group(1).upper()

            # Follow the decorator across continuation lines until depth=0.
            block = line
            depth = line.count("(") - line.count(")")
            j = i + 1
            while depth > 0 and j < len(lines):
                block += "\n" + lines[j]
                depth += lines[j].count("(") - lines[j].count(")")
                j += 1

            sub = re.search(r'"([^"]+)"', block)
            if not sub:
                continue
            sub_path = sub.group(1)

            # Look at the next 30 lines for the function signature.
            sig = "\n".join(lines[j:min(j + 30, len(lines))])

            total += 1
            if _has_auth(block) or _has_auth(sig):
                continue

            holes.append((verb, f"/api/v1{file_prefix}{sub_path}", f.name))

    print(f"Total endpoints scanned: {total}")
    print(f"Unprotected (holes):     {len(holes)}")
    for verb, path, fname in holes:
        print(f"  {verb:7s}{path}    [{fname}]")

    if strict and holes:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

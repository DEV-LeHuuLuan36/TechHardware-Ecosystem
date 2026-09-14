"""List every protected API route in this project.

Scans ``backend/api/v1/*.py`` for routes that require authentication
(``require_role``, ``require_admin``, ``require_staff_or_admin``, or
``get_current_user``). Output is one route per line::

    GET    /api/v1/users/
    POST   /api/v1/documents/
    ...

Use this when you add a new protected endpoint, to keep
``tests/test_rbac.py::test_expired_jwt_returns_401_on_every_protected_route``
in sync.

Run::

    python scripts/dev/list_protected_routes.py
"""
import os
import re

API_V1 = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..", "..", "backend", "api", "v1",
)
API_V1 = os.path.normpath(API_V1)

PREFIX_BY_FILE = {
    "auth.py": "",
    "users.py": "/users",
    "products.py": "/products",
    "categories.py": "/categories",
    "specifications.py": "/specifications",
    "compatibility.py": "/compatibility",
    "pricing.py": "/pricing",
    "warranty.py": "/warranty",
    "orders.py": "/orders",
    "knowledge.py": "/knowledge",
    "documents.py": "/documents",
    "ai.py": "/ai",
    "health.py": "/health",
    "audit_logs.py": "/audit-logs",
    "policies.py": "/policies",
}

AUTH_KEYWORDS = (
    "require_role(",
    "require_admin",
    "require_staff_or_admin",
    "Depends(get_current_user)",
)
EXCLUDE = ("auth.py",)  # auth router has its own auth lifecycle

routes = []
for fname in sorted(os.listdir(API_V1)):
    if not fname.endswith(".py") or fname in EXCLUDE:
        continue
    src = open(os.path.join(API_V1, fname), encoding="utf-8").read()
    lines = src.splitlines()
    file_prefix = PREFIX_BY_FILE.get(fname, "/" + fname.replace(".py", ""))
    for i, line in enumerate(lines):
        m = re.search(r"@router\.(\w+)\(", line)
        if not m:
            continue
        verb = m.group(1).upper()
        block = line
        depth = line.count("(") - line.count(")")
        j = i + 1
        while depth > 0 and j < len(lines):
            block += "\n" + lines[j]
            depth += lines[j].count("(") - lines[j].count(")")
            j += 1
        path_m = re.search(r'"([^"]+)"', block)
        if not path_m:
            continue
        sub_path = path_m.group(1)
        sig_lines = []
        for k in range(j, min(j + 30, len(lines))):
            sig_lines.append(lines[k])
            if lines[k].rstrip().endswith("):"):
                break
        sig = "\n".join(sig_lines)
        has_dep = False
        if any(kw in sig for kw in AUTH_KEYWORDS):
            has_dep = True
        if "dependencies=" in block and "Depends(require_role" in block:
            has_dep = True
        if "dependencies=_ADMIN_ONLY" in block:
            has_dep = True
        if not has_dep:
            continue
        routes.append((verb, f"/api/v1{file_prefix}{sub_path}"))

for verb, path in routes:
    print(f"{verb:7s}{path}")

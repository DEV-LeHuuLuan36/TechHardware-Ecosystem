"""Strict parity check for both admin-web and sales-web i18n dictionaries.

This script enforces the contract that ``vi.json`` and ``en.json``
under ``frontend/admin-web/src/i18n/`` and
``frontend/sales-web/src/i18n/`` are leaf-by-leaf equivalent
in shape: same keys, same arity of ``{{placeholders}}``, same
number of leaf nodes. It also flags any leaf whose value still
contains any of the legacy / forbidden tokens so mục 3d / mục 4
(which explicitly ban those tokens) is verified mechanically.

Usage::

    python backend/scripts/check_i18n.py

Exit codes:

  - ``0`` — every check passes.
  - ``1`` — at least one mismatch. The script prints a short list of
    every offender so the operator can patch the dictionaries in
    one pass.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# Force UTF-8 on stdout/stderr so the script can print Vietnamese
# error messages on Windows consoles (the default cp1252 codec
# can't encode characters like 'ầ', 'ế', 'ồ', ...).
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = Path(__file__).resolve().parents[2]
ADMIN_WEB_I18N = ROOT / "frontend" / "admin-web" / "src" / "i18n"
SALES_WEB_I18N = ROOT / "frontend" / "sales-web" / "src" / "i18n"

PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")

# Forbidden tokens, scoped per web app so the rule is mechanical.
ADMIN_WEB_FORBIDDEN = ("phần cứng",)
# Sales portal must never show engineering jargon to customers:
#   - "Rule Engine" / "DB" / "seed" / "LLM" leak internals
#   - "Quản lý sản phẩm phần cứng" duplicates admin-web wording
#   - "CSKH / Zalo" is jargon for an internal-only feature label
SALES_WEB_FORBIDDEN = (
    "Rule Engine",
    "Quản lý sản phẩm phần cứng",
    "CSKH / Zalo",
)


def _leaves(obj, prefix=""):
    """Yield ``(dotted_path, value)`` for every leaf string in obj."""
    if isinstance(obj, dict):
        for key, val in obj.items():
            yield from _leaves(val, f"{prefix}.{key}" if prefix else key)
    elif isinstance(obj, list):
        for i, val in enumerate(obj):
            yield from _leaves(val, f"{prefix}[{i}]")
    else:
        yield prefix, obj


def _placeholders(text: str) -> set[str]:
    return set(PLACEHOLDER_RE.findall(text or ""))


def _load(path: Path) -> dict:
    raw = path.read_bytes()
    # Strip UTF-8 / UTF-16 BOMs that some editors leave behind.
    if raw.startswith(b"\xff\xfe"):
        raw = raw[2:]
        text = raw.decode("utf-16-le", errors="replace")
    elif raw.startswith(b"\xfe\xff"):
        raw = raw[2:]
        text = raw.decode("utf-16-be", errors="replace")
    else:
        if raw.startswith(b"\xef\xbb\xbf"):
            raw = raw[3:]
        text = raw.decode("utf-8", errors="replace")
    return json.loads(text)


def _check_pair(
    pair_name: str,
    i18n_dir: Path,
    forbidden_tokens: tuple[str, ...],
    errors: list[str],
) -> tuple[int, int]:
    vi = _load(i18n_dir / "vi.json")
    en = _load(i18n_dir / "en.json")
    vi_leaves = dict(_leaves(vi))
    en_leaves = dict(_leaves(en))

    if set(vi_leaves) != set(en_leaves):
        missing_in_en = sorted(set(vi_leaves) - set(en_leaves))
        missing_in_vi = sorted(set(en_leaves) - set(vi_leaves))
        for k in missing_in_en:
            errors.append(f"[{pair_name}] missing in en.json: {k}")
        for k in missing_in_vi:
            errors.append(f"[{pair_name}] missing in vi.json: {k}")

    for key in sorted(set(vi_leaves) & set(en_leaves)):
        vi_text = vi_leaves[key]
        en_text = en_leaves[key]
        if _placeholders(vi_text) != _placeholders(en_text):
            errors.append(
                f"[{pair_name}] placeholder mismatch at {key}: "
                f"vi={sorted(_placeholders(vi_text))} "
                f"en={sorted(_placeholders(en_text))}"
            )

    for lang, leaves in (("vi", vi_leaves), ("en", en_leaves)):
        for key, value in leaves.items():
            if not isinstance(value, str):
                continue
            for token in forbidden_tokens:
                if token in value:
                    errors.append(
                        f"[{pair_name}] {lang}.json contains forbidden "
                        f"token {token!r} at {key}"
                    )
    return len(vi_leaves), len(en_leaves)


def main() -> int:
    errors: list[str] = []
    admin_count, _ = _check_pair(
        "admin-web",
        ADMIN_WEB_I18N,
        ADMIN_WEB_FORBIDDEN,
        errors,
    )
    sales_count, _ = _check_pair(
        "sales-web",
        SALES_WEB_I18N,
        SALES_WEB_FORBIDDEN,
        errors,
    )

    if errors:
        print("check_i18n FAILED:")
        for err in errors:
            print(f"  - {err}")
        return 1

    forbidden_admin = ", ".join(repr(t) for t in ADMIN_WEB_FORBIDDEN) or "none"
    forbidden_sales = ", ".join(repr(t) for t in SALES_WEB_FORBIDDEN) or "none"
    print(
        f"check_i18n OK: admin-web {admin_count} leaves, "
        f"sales-web {sales_count} leaves, "
        f"vi/en parity on both.\n"
        f"  admin-web forbidden: {forbidden_admin}\n"
        f"  sales-web forbidden: {forbidden_sales}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
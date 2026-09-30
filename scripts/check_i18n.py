"""Static i18n checker for admin-web and sales-web.

Verifies:
- every key used in the JS/TS source has an entry in BOTH en.json and vi.json
  of the same app;
- en.json and vi.json have the same set of leaf keys (no orphans);
- placeholder names ({name}) match across the two locales of each app.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(r"D:\DoAn\Python_3.12.10\TechHardware-Ecosystem")
APPS = [
    ROOT / "frontend" / "admin-web",
    ROOT / "frontend" / "sales-web",
]
SRC_EXTS = {".ts", ".tsx", ".js", ".jsx"}
KEY_RE = re.compile(r"\bt\(\s*['\"]([A-Za-z0-9_.\-]+)['\"](?:\s*[,)])")
PLACEHOLDER_RE = re.compile(r"\{([A-Za-z0-9_]+)\}")


def collect_keys(obj: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in obj.items():
        path = f"{prefix}.{k}" if prefix else k
        if isinstance(v, dict):
            out.update(collect_keys(v, path))
        else:
            out[path] = "" if v is None else str(v)
    return out


def collect_used_keys(src_root: Path) -> set[str]:
    used: set[str] = set()
    for path in src_root.rglob("*"):
        if path.suffix not in SRC_EXTS:
            continue
        if "node_modules" in path.parts or "dist" in path.parts:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for m in KEY_RE.finditer(text):
            used.add(m.group(1))
    return used


def placeholder_set(value: str) -> set[str]:
    return set(PLACEHOLDER_RE.findall(value))


def main() -> int:
    failures: list[str] = []
    for app in APPS:
        i18n = app / "src" / "i18n"
        en_path = i18n / "en.json"
        vi_path = i18n / "vi.json"
        if not (en_path.exists() and vi_path.exists()):
            failures.append(f"{app}: missing i18n json")
            continue
        en = json.loads(en_path.read_text(encoding="utf-8"))
        vi = json.loads(vi_path.read_text(encoding="utf-8"))
        en_keys = collect_keys(en)
        vi_keys = collect_keys(vi)
        en_set, vi_set = set(en_keys), set(vi_keys)
        only_en = sorted(en_set - vi_set)
        only_vi = sorted(vi_set - en_set)
        if only_en:
            failures.append(f"{app.name}: keys missing in vi.json: {only_en}")
        if only_vi:
            failures.append(f"{app.name}: keys missing in en.json: {only_vi}")
        used = collect_used_keys(app / "src")
        missing = sorted(used - en_set)
        if missing:
            failures.append(f"{app.name}: used keys not in en.json: {missing}")
        for k in en_set & vi_set:
            en_ph = placeholder_set(en_keys[k])
            vi_ph = placeholder_set(vi_keys[k])
            if en_ph != vi_ph:
                failures.append(
                    f"{app.name}: placeholder mismatch on {k}: en={sorted(en_ph)} vi={sorted(vi_ph)}"
                )
        print(
            f"{app.name}: en={len(en_set)} vi={len(vi_set)} used={len(used)} ok"
        )
    if failures:
        print("FAIL")
        for line in failures:
            print(f"  - {line}")
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())

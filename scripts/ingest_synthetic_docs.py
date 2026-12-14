"""Generate extra synthetic documents so the corpus exceeds the DOS_RAG threshold."""








from __future__ import annotations

import io
import os
import random
import string
import sys
from typing import Any, Dict, List

import requests

API = "http://127.0.0.1:8000/api/v1"
CREATOR = ("product_admin", "ProdAdm@2026")
APPROVER = ("sales_manager", "SalesMgr@2026")

NUM_EXTRA_DOCS = 12
TARGET_TOKENS_PER_DOC = 1100  # buffer >1000 de chac chan > B_eff

# Canonical knowledge group. The previous lượt migrated every document
# into this single group (slug ``hardware-sales-knowledge``). Scripts
# must resolve the group by slug, not by the legacy string "knowledge"
# (which was a slug used before the migration).
CANONICAL_GROUP_SLUG = "hardware-sales-knowledge"


def _canonical_group_id(token: str) -> str:
    """Return the canonical group's ``id`` so new docs land under it."""
    res = requests.get(
        f"{API}/knowledge/groups", headers=_h(token), timeout=30
    )
    res.raise_for_status()
    for g in res.json():
        if g.get("slug") == CANONICAL_GROUP_SLUG:
            return str(g["id"])
    raise RuntimeError(
        f"Canonical knowledge group (slug={CANONICAL_GROUP_SLUG!r}) "
        "not found. Run scripts/seed_data.py first."
    )


def _login(username: str, password: str) -> str:
    res = requests.post(
        f"{API}/auth/login", json={"username": username, "password": password}, timeout=30
    )
    res.raise_for_status()
    return res.json()["access_token"]


def _h(token: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _make_fake_doc(idx: int) -> str:
    """Generate a synthetic markdown document ~1100 tokens.

    Pure Lorem-ipsum-style Vietnamese to exercise the corpus without
    contaminating real domain content. The T2.1b corpus already has the
    real product/policy documents; we just need enough bulk to push
    total_tokens above B_eff."""
    rng = random.Random(42 + idx)
    paragraphs: List[str] = []
    paragraphs.append(f"# Bo sung kho tri thuc so {idx}")
    paragraphs.append(
        f"Tai lieu nay duoc tao tu dong de kiem thu nhanh DOS-RAG. "
        f"No khong phai noi dung nghiep vu that; chi de chiem dung token "
        f"budget cua B_eff. Muc dich: xac nhan rang nhanh DOS-RAG cua "
        f"CAA (T3.1) duoc kich hoat khi tong corpus vuot {13884} tokens."
    )
    sections = [
        "Tuong thich phu kien",
        "Chinh sach gia va chiet khau",
        "Bao hanh chinh hang va nhap khau",
        "Kich ban tu van doanh nghiep",
        "Quy trinh nhap lieu va duyet",
        "Mau noi dung CSKH",
    ]
    for s in sections:
        paragraphs.append(f"## {s} {idx}")
        # 5 doan ~100 tu moi doan => ~500 tokens moi section
        for k in range(5):
            words = []
            for _ in range(rng.randint(40, 60)):
                wlen = rng.randint(3, 9)
                w = "".join(rng.choices(string.ascii_lowercase, k=wlen))
                words.append(w)
            paragraphs.append(" ".join(words) + ".")
    body = "\n\n".join(paragraphs)
    return body


def _ingest_one(name: str, content: str, creator_token: str, approver_token: str, group_id: str) -> Dict[str, Any]:
    files = {"file": (name, io.BytesIO(content.encode("utf-8")), "text/markdown")}
    data = {"title": name, "group_id": group_id}
    res = requests.post(
        f"{API}/documents/", files=files, data=data, headers=_h(creator_token), timeout=180
    )
    res.raise_for_status()
    payload = res.json()
    doc_id = payload["document"]["id"]
    version_id = payload["version"]["id"]
    token_count = payload["version"].get("token_count", 0)

    res = requests.post(
        f"{API}/documents/{doc_id}/versions/{version_id}/submit",
        headers=_h(creator_token), timeout=60
    )
    res.raise_for_status()

    res = requests.post(
        f"{API}/documents/{doc_id}/versions/{version_id}/approve",
        json={"decision": "approve", "note": "synthetic filler for DOS-RAG test"},
        headers=_h(approver_token), timeout=240
    )
    res.raise_for_status()
    final = res.json()
    return {
        "name": name, "doc_id": doc_id, "version_id": version_id,
        "version_no": final.get("version_no"), "token_count": final.get("token_count"),
        "status": final.get("status"),
    }


def _rebuild_snapshot(token: str) -> Dict[str, Any]:
    res = requests.post(f"{API}/knowledge/rebuild", headers=_h(token), timeout=120)
    res.raise_for_status()
    return res.json()


def main() -> int:
    print("[1/3] login creator + approver")
    creator = _login(*CREATOR)
    approver = _login(*APPROVER)
    group_id = _canonical_group_id(approver)
    print(f"      canonical group_id: {group_id}")

    print(f"[2/3] ingest {NUM_EXTRA_DOCS} synthetic docs (target ~{TARGET_TOKENS_PER_DOC} tokens each)")
    results: List[Dict[str, Any]] = []
    for i in range(NUM_EXTRA_DOCS):
        name = f"synthetic_dos_rag_{i+1:02d}.md"
        content = _make_fake_doc(i + 1)
        r = _ingest_one(name, content, creator, approver, group_id)
        results.append(r)
        print(f"      {r['name']} tokens={r['token_count']}")

    print("[3/3] rebuild snapshot + read back")
    snap = _rebuild_snapshot(approver)
    print(f"      snapshot_version: {snap.get('snapshot_version')}")
    print(f"      total_tokens:     {snap.get('total_tokens')}")
    print(f"      included_doc_versions: {len(snap.get('included_doc_versions') or [])}")
    print(f"      B_eff (constraint): 13884")
    over_budget = (snap.get("total_tokens") or 0) > 13884
    print(f"      over B_eff:        {over_budget}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

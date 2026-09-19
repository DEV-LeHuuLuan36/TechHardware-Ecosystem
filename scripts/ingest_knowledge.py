"""T2.1b(c2) - Ingest ``knowledge/*.md`` qua vòng đời tài liệu T1.2.

Đây là tiêu chí cuối của mục c2 trong TASKLIST:
  "Tất cả nạp vào hệ thống qua vòng đời Draft -> Approved của T1.2,
   không insert thẳng vào DB."

Script gọi HTTP THẬT tới backend đang chạy (mặc định localhost:8000).
Không bypass vòng đời, không insert thẳng MongoDB. Mỗi file qua đúng:

  1. POST /api/v1/documents/        multipart upload -> v1 Draft
                                   (yêu cầu PRODUCT_ADMIN hoặc SYSTEM_ADMIN)
  2. POST /api/v1/documents/{id}/versions/{vid}/submit
                                   Draft -> PendingApproval
                                   (cùng creator)
  3. POST /api/v1/documents/{id}/versions/{vid}/approve
                                   PendingApproval -> Approved
                                   (SALES_MANAGER / SYSTEM_ADMIN, KHÁC creator - BR-02)

Sau mỗi lần approve, lifecycle service tự gọi ``knowledge_builder.rebuild()``
(xem services/document_lifecycle.py), nên snapshot sẽ tự cập nhật.
Script gọi thêm POST /knowledge/rebuild cuối cùng để chắc chắn (idempotent).

Nghiệm thu:
    documents: 7
    document_versions (status=Approved): 7
    knowledge_snapnapshot.mới nhất.total_tokens > 0
    included_doc_versions có 7 mục
"""
from __future__ import annotations

import io
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional

import requests

HERE = os.path.abspath(os.path.dirname(__file__))
PROJECT_ROOT = os.path.dirname(HERE)
KNOWLEDGE_DIR = os.path.join(PROJECT_ROOT, "knowledge")
API = "http://127.0.0.1:8000/api/v1"

CREATOR = ("product_admin", "ProdAdm@2026")
APPROVER = ("sales_manager", "SalesMgr@2026")

FILES = [
    "products_specifications.md",
    "compatibility_matrix.md",
    "pricing_discount_policies.md",
    "warranty_policies.md",
    "customer_service_templates.md",
    "sales_scripts.md",
    "marketing_knowledge.md",
]


def _login(username: str, password: str) -> str:
    res = requests.post(
        f"{API}/auth/login",
        json={"username": username, "password": password},
        timeout=30,
    )
    if res.status_code != 200:
        raise RuntimeError(
            f"login failed for {username}: HTTP {res.status_code} body={res.text!r}"
        )
    return res.json()["access_token"]


def _h(token: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _ingest_one(
    *, name: str, content: str, creator_token: str, approver_token: str
) -> Dict[str, Any]:
    """Upload + submit + approve một file qua HTTP. Trả về dict với
    document_id, version_id, version_no, token_count, status."""
    # 1) Upload Draft
    files = {
        "file": (name, io.BytesIO(content.encode("utf-8")), "text/markdown"),
    }
    data = {"title": name, "group_id": "knowledge"}
    res = requests.post(
        f"{API}/documents/",
        files=files,
        data=data,
        headers=_h(creator_token),
        timeout=120,
    )
    if res.status_code != 201:
        raise RuntimeError(
            f"Draft upload failed for {name}: HTTP {res.status_code} body={res.text!r}"
        )
    payload = res.json()
    doc_id = payload["document"]["id"]
    version_id = payload["version"]["id"]
    version_no = payload["version"]["version_no"]
    token_count = payload["version"].get("token_count", 0)

    # 2) Submit Draft -> PendingApproval (cùng creator)
    res = requests.post(
        f"{API}/documents/{doc_id}/versions/{version_id}/submit",
        headers=_h(creator_token),
        timeout=30,
    )
    if res.status_code != 200:
        raise RuntimeError(
            f"submit failed for {name}: HTTP {res.status_code} body={res.text!r}"
        )

    # 3) Approve PendingApproval -> Approved (APPROVER khác creator - BR-02)
    res = requests.post(
        f"{API}/documents/{doc_id}/versions/{version_id}/approve",
        json={"decision": "approve", "note": "ingest từ knowledge/*.md qua T1.2"},
        headers=_h(approver_token),
        timeout=60,
    )
    if res.status_code != 200:
        raise RuntimeError(
            f"approve failed for {name}: HTTP {res.status_code} body={res.text!r}"
        )
    final = res.json()
    return {
        "name": name,
        "doc_id": doc_id,
        "version_id": version_id,
        "version_no": final.get("version_no", version_no),
        "token_count": final.get("token_count", token_count),
        "status": final.get("status"),
    }


def _rebuild_snapshot(token: str) -> Dict[str, Any]:
    res = requests.post(
        f"{API}/knowledge/rebuild",
        headers=_h(token),
        timeout=120,
    )
    if res.status_code != 200:
        raise RuntimeError(
            f"rebuild failed: HTTP {res.status_code} body={res.text!r}"
        )
    return res.json()


def _get_snapshot(token: str) -> Optional[Dict[str, Any]]:
    res = requests.get(
        f"{API}/knowledge/snapshot",
        headers=_h(token),
        timeout=30,
    )
    if res.status_code == 404:
        return None
    if res.status_code != 200:
        raise RuntimeError(
            f"get snapshot failed: HTTP {res.status_code} body={res.text!r}"
        )
    return res.json()


def main() -> int:
    if not os.path.isdir(KNOWLEDGE_DIR):
        raise SystemExit(f"knowledge/ dir not found at {KNOWLEDGE_DIR}")

    print("[1/4] login product_admin (creator) + sales_manager (approver)")
    creator_token = _login(*CREATOR)
    approver_token = _login(*APPROVER)
    print(f"      creator token OK, approver token OK")

    print("[2/4] read 7 files from knowledge/*.md")
    items: List[Dict[str, Any]] = []
    for name in FILES:
        path = os.path.join(KNOWLEDGE_DIR, name)
        if not os.path.isfile(path):
            raise SystemExit(f"missing knowledge file: {path}")
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        items.append({"name": name, "content": content})
        print(f"      {name:40s} {len(content):>6} chars")

    print("[3/4] ingest each file: upload Draft -> submit -> approve")
    results: List[Dict[str, Any]] = []
    for it in items:
        r = _ingest_one(
            name=it["name"],
            content=it["content"],
            creator_token=creator_token,
            approver_token=approver_token,
        )
        results.append(r)
        print(
            f"      {r['name']:40s} doc={r['doc_id']} v={r['version_no']} "
            f"status={r['status']} tokens={r['token_count']}"
        )

    print("[4/4] rebuild snapshot + read back")
    snap = _rebuild_snapshot(approver_token)
    print(f"      snapshot_version: {snap.get('snapshot_version')}")
    print(f"      total_tokens:     {snap.get('total_tokens')}")
    print(f"      included_doc_versions: {len(snap.get('included_doc_versions') or [])}")
    print(f"      product_data_hash: {snap.get('product_data_hash', '')[:24]}...")
    for v in (snap.get("included_doc_versions") or []):
        print(
            f"        - {v.get('title'):40s} v={v.get('version_no')} "
            f"tokens={v.get('token_count')}"
        )

    # Tổng kết
    total_v_tokens = sum(v.get("token_count", 0) or 0 for v in (snap.get("included_doc_versions") or []))
    print()
    print("=" * 64)
    print("SUMMARY")
    print(f"  documents:                          {len(results)}")
    print(f"  document_versions (Approved):       {len(results)}")
    print(f"  snapshot_version:                   {snap.get('snapshot_version')}")
    print(f"  total_tokens (snapshot.total_tokens): {snap.get('total_tokens')}")
    print(f"  total_tokens (sum from included):   {total_v_tokens}")
    print(f"  B_eff (constraint):                 13884")
    print("=" * 64)
    return 0


if __name__ == "__main__":
    sys.exit(main())

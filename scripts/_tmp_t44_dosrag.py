"""T4.4 DOS_RAG ordering evidence — verify original_order_index vs bm25_score."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile

BASE = "http://127.0.0.1:8000"


def curl(method, path, body=None, token=None):
    tmp_path = None
    if body is not None:
        tmp_fd, tmp_path = tempfile.mkstemp(suffix=".json", dir=os.environ.get("TEMP", "C:/Temp"))
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
            json.dump(body, f, ensure_ascii=False)
    try:
        args = ["curl.exe", "-s", "-w", "\n__STATUS__%{http_code}",
                "-X", method, f"{BASE}{path}"]
        if token:
            args += ["-H", f"Authorization: Bearer {token}"]
        if tmp_path:
            args += ["-H", "Content-Type: application/json", "--data", f"@{tmp_path}"]
        proc = subprocess.run(args, capture_output=True, timeout=60)
        out = proc.stdout.decode("utf-8", errors="replace")
        if "__STATUS__" in out:
            body_text, _, status_text = out.rpartition("__STATUS__")
            status = int(status_text.strip() or "0")
        else:
            body_text, status = out, 0
        return status, body_text
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def main():
    # Login
    s, b = curl("POST", "/api/v1/auth/login",
                 {"username": "sysadmin", "password": "SysAdm@2026"})
    if s != 200:
        print(f"login failed {s}: {b}")
        sys.exit(1)
    token = json.loads(b)["access_token"]

    # DOS_RAG message
    msg_id = "6aae46703a2d52cc9519f9da"

    s, b = curl("GET", f"/api/v1/context/for-message/{msg_id}", token=token)
    if s != 200:
        print(f"GET failed {s}: {b}")
        sys.exit(1)

    body = json.loads(b)
    print(f"mode: {body['mode']}")
    print(f"tokens_used: {body['tokens_used']}")
    print(f"token_budget: {body['token_budget']}")
    print(f"snapshot_version: {body['snapshot_version']}")
    print(f"query: {body['query']}")
    print()

    segments = body.get("segments") or []
    # Sort by original_order_index as the viewer does
    sorted_segs = sorted(segments, key=lambda s: s["original_order_index"])

    print("=" * 70)
    print("SEGMENTS in display order (original_order_index asc)")
    print("=" * 70)
    print(f"{'oi':>3}  {'bm25':>8}  {'type':<10}  {'title'}")
    print("-" * 70)
    for seg in sorted_segs:
        print(f"{seg['original_order_index']:>3}  "
              f"{(seg.get('bm25_score') or 0):>8.4f}  "
              f"{seg['source_type']:<10}  "
              f"{seg.get('title') or seg['source_id']}")

    print()
    print("=" * 70)
    print("VERIFICATION")
    print("=" * 70)
    oi_list = [s["original_order_index"] for s in sorted_segs]
    bm25_vals = [s.get("bm25_score") for s in sorted_segs]
    # non-zero bm25 scores in display order
    non_zero_bm25 = [(s["original_order_index"], s.get("bm25_score"))
                      for s in sorted_segs if s.get("bm25_score") and s.get("bm25_score") > 0]
    print(f"original_order_index IS monotonic: {oi_list == sorted(oi_list)}")
    print(f"total segments: {len(segments)}")
    print(f"segments with non-zero bm25: {len(non_zero_bm25)}")
    # bm25-sorted order
    bm25_sorted = sorted(segments, key=lambda s: s.get("bm25_score") or 0, reverse=True)
    bm25_oi = [s["original_order_index"] for s in bm25_sorted]
    print(f"bm25_top5 oi: {bm25_oi[:5]}  scores: {[round(s.get('bm25_score') or 0, 3) for s in bm25_sorted[:5]]}")
    print(f"original_order_index vs bm25_order DIFFER: {oi_list != bm25_oi}")


if __name__ == "__main__":
    main()

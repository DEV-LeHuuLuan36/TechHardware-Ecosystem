"""Standalone calibration script: compare LocalLlamaTokenizer against Ollama.

Used during T3.1b acceptance to prove the local Llama-3.1 tokenizer
matches the live runtime within 2% on real Vietnamese prompts.

Usage:
    python scripts/calibrate_tokenizer.py
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

# Ensure backend root on sys.path so 'core.local_tokenizer' is importable.
BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))

from core.local_tokenizer import LocalLlamaTokenizer  # noqa: E402


def probe(prompt: str, *, model: str = "llama3.1:8b", timeout: float = 60.0) -> int:
    """Call Ollama /api/generate and return prompt_eval_count."""
    payload = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {"num_predict": 1, "num_ctx": 16384},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return int(json.loads(r.read())["prompt_eval_count"])


SAMPLES = [
    "Xin chào Việt Nam",
    "iPhone 18 Pro 256GB chính hãng VN",
    "Bảo hành 12 tháng chính hãng Apple Việt Nam",
    "Chiết khấu 5% cho đơn hàng từ 10 chiếc trở lên",
    "Cổng Type-C, hỗ trợ sạc nhanh 20W",
    "Màn hình OLED 6.7 inch, tần số quét 120Hz",
    "Sạc không dây MagSafe 15W, tương thích Qi",
    "Pin 4500mAh, sử dụng liên tục 20 giờ",
    "Kháng nước IP68, chống bụi IP6X",
    "Bộ xử lý Apple A19 Pro, 8GB RAM LPDDR5",
]


def main() -> int:
    # /api/generate wraps the prompt in a chat template that adds
    # BOS + role markers. To compare apples-to-apples with our local
    # counter (which counts ONLY text tokens), we measure the
    # template overhead once with a single-char prompt and subtract
    # the local count for that char.
    sentinel = "x"
    sentinel_total = probe(sentinel)
    sentinel_local = LocalLlamaTokenizer.count(sentinel)
    template_overhead = sentinel_total - sentinel_local
    print(f"chat-template overhead (single-char probe): {template_overhead}")
    print(f"  sentinel total={sentinel_total}, sentinel local={sentinel_local}")

    print(f"{'sample':<55} {'local':>7} {'ollama':>9} {'diff%':>8}")
    print("-" * 82)
    diffs: list[float] = []
    for s in SAMPLES:
        local_n = LocalLlamaTokenizer.count(s)
        ollama_n = probe(s) - template_overhead
        diff_pct = 100 * (local_n - ollama_n) / ollama_n if ollama_n else 0.0
        diffs.append(abs(diff_pct))
        print(f"{s:<55} {local_n:>7} {ollama_n:>9} {diff_pct:>+8.2f}%")
    print("-" * 82)
    max_diff = max(diffs)
    mean_diff = sum(diffs) / len(diffs)
    print(f"Max abs diff: {max_diff:.2f}%")
    print(f"Mean abs diff: {mean_diff:.2f}%")

    # Acceptance threshold per T3.1b contract: <= 2% mean diff.
    if mean_diff > 2.0:
        print(f"FAIL: mean diff {mean_diff:.2f}% exceeds 2% threshold")
        return 1
    print("PASS: local tokenizer within 2% of Ollama runtime")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

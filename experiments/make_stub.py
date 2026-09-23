"""TN-05 dataset — stub for harness testing.

Real dataset (120 questions × 3 MIN_SCORE = 360 runs) to be generated later.
This stub has 5 records for dry-run validation of the runner.
"""
import json, os

queries = [
    "iPhone 18 Pro 256GB giá bao nhiêu?",
    "Galaxy S26 Ultra có ốp chính hãng không?",
    "Báo giá 50 chiếc iPad Air 7 256GB cho doanh nghiệp",
    "Tai nghe Sony WH-1000XM5 tương thích iPhone 16 không?",
    "Laptop Dell XPS 15 bảo hành bao lâu, có bảo hành quốc tế không?",
]

# 3 MIN_SCORE conditions × 5 queries = 15 stub records
stub = []
for min_score in [0.0, 1.0, 3.0]:
    for i, q in enumerate(queries):
        stub.append({
            "query": q,
            "qty": 1,
            "min_score": min_score,
            "run_index": i + 1,
        })

os.makedirs(os.path.dirname(__file__), exist_ok=True)
with open(os.path.join(os.path.dirname(__file__), "dataset", "tn05_stub.jsonl"), "w", encoding="utf-8") as f:
    for r in stub:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")

print(f"Written {len(stub)} stub records to experiments/dataset/tn05_stub.jsonl")

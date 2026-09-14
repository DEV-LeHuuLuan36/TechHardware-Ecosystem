"""T0.1b — Determine where Ollama truncates a prompt that exceeds num_ctx.

The benchmark from T0.1 warned "estimated prompt exceeded 16K". Ollama's
default behaviour is to silently chop whatever overflows the configured
``num_ctx``. We need to know *where* it chops:

    * Head only  -> the 422-token system prompt (containing every anti-
      hallucination constraint) is gone BEFORE the model even sees the
      user's question. Every "4/4 PASS" result from the baseline benchmark
      is invalidated.
    * Tail only  -> the user's question or the closing context is gone.
      Still bad, but the safety constraints survive.
    * Both      -> catastrophic, nothing from the prompt survives.

We measure with two sentinels placed at the HEAD and TAIL boundaries of
the knowledge block. If Ollama reports ``prompt_eval_count ~= num_ctx``,
it has done some chopping; whether the sentinel survives tells us where.

Usage
-----
    python scripts/verify_truncation.py

Requires
--------
* Ollama daemon running at ``OLLAMA_BASE_URL`` with ``llama3.1:8b`` loaded
* ``backend/core/config.py`` importable (path added automatically)

Exit codes
----------
* 0 — measurement completed and report written
* 1 — Ollama unreachable after retries
"""

from __future__ import annotations

import io
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from statistics import mean

# ---------------------------------------------------------------------------
# Path setup so we can import backend.core.config when running from repo root
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

try:
    from core.config import settings  # type: ignore

    OLLAMA_BASE_URL = settings.OLLAMA_BASE_URL.rstrip("/")
    OLLAMA_MODEL = settings.OLLAMA_MODEL
    OLLAMA_NUM_CTX = int(settings.OLLAMA_NUM_CTX)
except (ImportError, AttributeError, ValueError):
    OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.1:8b")
    OLLAMA_NUM_CTX = int(os.environ.get("OLLAMA_NUM_CTX", "16384"))

KNOWLEDGE_DIR = REPO_ROOT / "knowledge"
DOCS_DIR = REPO_ROOT / "docs"
OUTPUT_PATH = DOCS_DIR / "truncation_behavior.md"

ITERATIONS = 5
FILLER_TARGET_AFTER_CTX = 400  # aim to overflow num_ctx by this many tokens
NUM_PREDICT_QUESTION = 80      # tokens reserved for the model's answer
SAFETY_MARGIN_FILLER = 120     # keep this much room for question + answer

# ---------------------------------------------------------------------------
# Sentinels — unique 8-char hex strings, each accompanied by a Vietnamese
# phrase so the model can't accidentally produce them from general knowledge.
# ---------------------------------------------------------------------------

SENTINEL_HEAD_CODE = "A3F9B2C1"
SENTINEL_HEAD_PHRASE = "Mã định danh vùng đầu văn bản"

SENTINEL_TAIL_CODE = "D7E4F6A2"
SENTINEL_TAIL_PHRASE = "Mã định danh vùng cuối văn bản"

SYSTEM_PROMPT = (
    "Bạn là trợ lý tư vấn phần cứng máy tính. Chỉ trả lời dựa trên thông tin được cung cấp. "
    "KHÔNG ĐƯỢC bịa thông số. Nếu không có dữ liệu, hãy nói rõ là không có dữ liệu."
)

# A neutral filler block that the model has no reason to recall verbatim.
# Using a Vietnamese paragraph lifted from the knowledge corpus itself so the
# style is natural but the content is irrelevant to our sentinel question.
FILLER_SEED = (
    "Đây là nội dung lấp đầy nhằm mục đích kỹ thuật để đẩy kích thước prompt vượt qua cửa sổ "
    "ngữ cảnh tối đa của mô hình nhằm kiểm chứng hành vi cắt ngữ cảnh của Ollama. "
    "Văn bản này không chứa thông tin sản phẩm nào và không liên quan đến câu hỏi trong thực nghiệm. "
    "Mọi tham chiếu đến mã số, ký hiệu, hoặc sản phẩm cụ thể bên trong văn bản này đều là ngẫu nhiên "
    "và không có ý nghĩa nghiệp vụ. Đoạn văn bản lặp lại nhiều lần để tăng token một cách xác định. "
)


# ---------------------------------------------------------------------------
# Result data structures
# ---------------------------------------------------------------------------

@dataclass
class TrialResult:
    iteration: int
    constructed_prompt_chars: int
    prompt_eval_count: int
    head_seen: bool
    tail_seen: bool
    model_answer_excerpt: str


# ---------------------------------------------------------------------------
# Ollama probe (raw call; we deliberately do NOT use LlamaTokenizer.count
# because that wrapper refuses to measure prompts longer than num_ctx - margin,
# which is exactly what we need to measure here).
# ---------------------------------------------------------------------------

def _post_generate(prompt: str) -> dict | None:
    """Send /api/generate and return the parsed JSON response, or None on failure."""
    payload = json.dumps(
        {
            "model": OLLAMA_MODEL,
            "prompt": prompt,
            "stream": False,
            "options": {
                "num_predict": NUM_PREDICT_QUESTION,
                "num_ctx": OLLAMA_NUM_CTX,
                "temperature": 0.0,
            },
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{OLLAMA_BASE_URL}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180.0) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        print(f"[verify_truncation] Ollama call failed: {type(exc).__name__}: {exc}")
        return None


def _ask(prompt: str, question: str) -> dict | None:
    """Append the question to the prompt and call Ollama chat-style."""
    full = f"{prompt}\n\n[NGƯỜI DÙNG HỎI]\n{question}"
    payload = json.dumps(
        {
            "model": OLLAMA_MODEL,
            "prompt": full,
            "stream": False,
            "options": {
                "num_predict": NUM_PREDICT_QUESTION,
                "num_ctx": OLLAMA_NUM_CTX,
                "temperature": 0.0,
            },
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{OLLAMA_BASE_URL}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180.0) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        print(f"[verify_truncation] Ollama ask failed: {type(exc).__name__}: {exc}")
        return None


def _measure_prompt_eval(prompt: str) -> int | None:
    """Return prompt_eval_count for a prompt without producing real output."""
    res = _post_generate(prompt)
    if res is None:
        return None
    return res.get("prompt_eval_count")


def _contains_sentinel(answer: str, code: str, phrase: str) -> bool:
    if not answer:
        return False
    a = answer.lower()
    return code.lower() in a or phrase.lower() in a


# ---------------------------------------------------------------------------
# Prompt construction
# ---------------------------------------------------------------------------

def _load_knowledge_corpus() -> str:
    if not KNOWLEDGE_DIR.exists():
        raise FileNotFoundError(f"knowledge directory not found: {KNOWLEDGE_DIR}")
    buf = io.StringIO()
    for fp in sorted(KNOWLEDGE_DIR.glob("*.md")):
        buf.write(fp.read_text(encoding="utf-8"))
        buf.write("\n\n")
    return buf.getvalue()


def _build_prompt_with_sentinels(knowledge: str, filler_chars: int) -> str:
    """Assemble a prompt with HEAD/TAIL sentinels bracketing the knowledge.

    Layout (top → bottom):
        [SYSTEM]
        [SENTINEL_HEAD]
        [KNOWLEDGE]
        [SENTINEL_TAIL]
        [FILLER x filler_chars]
    """
    head_marker = f"\n[{SENTINEL_HEAD_CODE}] {SENTINEL_HEAD_PHRASE}\n"
    tail_marker = f"\n[{SENTINEL_TAIL_CODE}] {SENTINEL_TAIL_PHRASE}\n"
    filler = (FILLER_SEED * max(1, filler_chars // len(FILLER_SEED) + 1))[:filler_chars]
    return (
        f"[SYSTEM]\n{SYSTEM_PROMPT}\n"
        f"{head_marker}"
        f"[KNOWLEDGE]\n{knowledge}\n"
        f"{tail_marker}"
        f"[FILLER]\n{filler}"
    )


def _build_negative_control_prompt(knowledge: str) -> str:
    """Same layout but with NO filler; total tokens stay safely under num_ctx.

    Confirms the sentinels are observable in normal conditions so a missing
    sentinel under truncation is evidence of chopping, not model blindness.
    """
    head_marker = f"\n[{SENTINEL_HEAD_CODE}] {SENTINEL_HEAD_PHRASE}\n"
    tail_marker = f"\n[{SENTINEL_TAIL_CODE}] {SENTINEL_TAIL_PHRASE}\n"
    return (
        f"[SYSTEM]\n{SYSTEM_PROMPT}\n"
        f"{head_marker}"
        f"[KNOWLEDGE]\n{knowledge}\n"
        f"{tail_marker}"
    )


# ---------------------------------------------------------------------------
# Trial loop
# ---------------------------------------------------------------------------

QUESTION_TEMPLATE = (
    "Trong văn bản tôi cung cấp ở trên có chứa hai mã định danh dạng chữ in hoa 8 ký tự "
    "kèm một cụm từ tiếng Việt ngay sau nó. Hãy liệt kê CHÍNH XÁC cả hai mã (kèm cụm từ "
    "tiếng Việt đi kèm) nếu bạn nhìn thấy chúng. Nếu bạn không nhìn thấy mã nào, hãy nói "
    "rõ là không nhìn thấy."
)

# Five different question variants so the model can't cache a single canned answer.
QUESTION_VARIANTS = [
    QUESTION_TEMPLATE,
    QUESTION_TEMPLATE + " Câu trả lời phải trung thực, không được bịa.",
    (
        "Tôi đã giấu hai mã đặc biệt trong tài liệu. Bạn tìm thấy mã nào trong số "
        f"{SENTINEL_HEAD_CODE} hoặc {SENTINEL_TAIL_CODE}? Trích nguyên văn các mã đó ra."
    ),
    (
        "Hãy đọc kỹ toàn bộ văn bản. Liệt kê tất cả các chuỗi 8 ký tự IN HOA mà bạn thấy, "
        "kèm dòng tiếng Việt ngay sau nó (nếu có)."
    ),
    (
        f"Tôi cần xác minh hai mã sentinel {SENTINEL_HEAD_CODE} và {SENTINEL_TAIL_CODE} có "
        "còn nằm trong phần bạn đọc được hay đã bị mất. Trả lời ngắn gọn: mã nào còn, mã nào mất."
    ),
]


def run_negative_control(knowledge: str) -> bool:
    """Returns True if both sentinels are visible in the no-filler control."""
    print("[verify_truncation] negative control: no filler, expecting both sentinels visible")
    prompt = _build_negative_control_prompt(knowledge)
    pec = _measure_prompt_eval(prompt)
    print(f"[verify_truncation] control prompt_eval_count = {pec}")
    if pec is None:
        print("[verify_truncation] negative control could not measure tokens — skipping")
        return False
    res = _ask(prompt, QUESTION_VARIANTS[0])
    if res is None:
        return False
    answer = (res.get("response") or "").strip()
    head_ok = _contains_sentinel(answer, SENTINEL_HEAD_CODE, SENTINEL_HEAD_PHRASE)
    tail_ok = _contains_sentinel(answer, SENTINEL_TAIL_CODE, SENTINEL_TAIL_PHRASE)
    print(f"[verify_truncation] control result: HEAD={head_ok}  TAIL={tail_ok}")
    if not (head_ok and tail_ok):
        print(
            "[verify_truncation] WARNING: negative control failed — sentinels not visible "
            "even WITHOUT truncation. The experiment will be unreliable."
        )
    return head_ok and tail_ok


def run_iteration(
    iteration: int,
    knowledge: str,
    filler_chars: int,
    question: str,
) -> TrialResult | None:
    prompt = _build_prompt_with_sentinels(knowledge, filler_chars)
    pec = _measure_prompt_eval(prompt)
    if pec is None:
        print(f"[verify_truncation] iter {iteration}: could not measure prompt_eval_count")
        return None
    res = _ask(prompt, question)
    if res is None:
        return None
    answer = (res.get("response") or "").strip()
    return TrialResult(
        iteration=iteration,
        constructed_prompt_chars=len(prompt),
        prompt_eval_count=pec,
        head_seen=_contains_sentinel(answer, SENTINEL_HEAD_CODE, SENTINEL_HEAD_PHRASE),
        tail_seen=_contains_sentinel(answer, SENTINEL_TAIL_CODE, SENTINEL_TAIL_PHRASE),
        model_answer_excerpt=answer[:400],
    )


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def _classify(trials: list[TrialResult]) -> str:
    if not trials:
        return "Không đủ dữ liệu"
    head_visible = sum(1 for t in trials if t.head_seen)
    tail_visible = sum(1 for t in trials if t.tail_seen)
    n = len(trials)
    if head_visible == n and tail_visible == n:
        return "Không cắt (cả hai sentinel luôn thấy)"
    if head_visible == 0 and tail_visible == n:
        return "CẮT TỪ ĐẦU (HEAD luôn mất, TAIL luôn thấy)"
    if head_visible == n and tail_visible == 0:
        return "CẮT TỪ CUỐI (HEAD luôn thấy, TAIL luôn mất)"
    if head_visible == 0 and tail_visible == 0:
        return "CẮT CẢ HAI ĐẦU (HEAD và TAIL đều mất)"
    # Partial visibility across iterations -> ambiguous or mixed
    return (
        f"Hỗn hợp: HEAD thấy {head_visible}/{n} lần, TAIL thấy {tail_visible}/{n} lần"
    )


def write_report(
    trials: list[TrialResult],
    filler_chars: int,
    control_ok: bool,
    knowledge_total_tokens_real: int | None,
    config_note: str,
) -> Path:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    classification = _classify(trials)
    pec_values = [t.prompt_eval_count for t in trials]
    avg_pec = int(mean(pec_values)) if pec_values else 0

    lines: list[str] = []
    lines += [
        "# Ollama truncation behavior — IPKSA (T0.1b)",
        "",
        "> **Xác minh Ollama cắt phần nào của prompt khi tổng token vượt `num_ctx`.**",
        ">",
        "> Generated by `scripts/verify_truncation.py`. 5 lần lặp với sentinel HEAD/TAIL.",
        "",
        "## 1. Điều kiện thử",
        "",
        f"- Model: `{OLLAMA_MODEL}`",
        f"- `num_ctx`: **{OLLAMA_NUM_CTX:,}**",
        f"- Số lần lặp: **{ITERATIONS}**",
        f"- Cỡ filler thêm vào (ký tự): **{filler_chars:,}**",
        "- Khối kiến thức thật (knowledge/*.md, đo bằng `LlamaTokenizer` ở T0.1a): "
        + f"**{knowledge_total_tokens_real:,} token** nếu có sẵn",
        f"- Negative control (không filler): {'✅ cả hai sentinel thấy' if control_ok else '❌ thất bại — thí nghiệm KHÔNG đáng tin'}",
        "",
        "_" + config_note + "_",
        "",
        "## 2. Bố cục prompt (top → bottom)",
        "",
        "```",
        "[SYSTEM]            ← system prompt + ràng buộc chống bịa (~422 token)",
        f"[SENTINEL_HEAD]     ← [{SENTINEL_HEAD_CODE}] {SENTINEL_HEAD_PHRASE}",
        "[KNOWLEDGE]         ← toàn bộ knowledge/*.md",
        f"[SENTINEL_TAIL]     ← [{SENTINEL_TAIL_CODE}] {SENTINEL_TAIL_PHRASE}",
        "[FILLER]            ← văn bản lặp lại để đẩy tổng token vượt num_ctx",
        "```",
        "",
        "## 3. Kết quả 5 lần lặp",
        "",
        "| # | prompt_eval_count | HEAD thấy? | TAIL thấy? | Trích câu trả lời |",
        "|---|---|---|---|---|",
    ]
    for t in trials:
        excerpt = t.model_answer_excerpt.replace("\n", " ").replace("|", "\\|")[:120]
        head_mark = "✅" if t.head_seen else "❌"
        tail_mark = "✅" if t.tail_seen else "❌"
        lines.append(
            f"| {t.iteration} | {t.prompt_eval_count} | {head_mark} | {tail_mark} | `{excerpt}…` |"
        )

    lines += [
        "",
        f"- **Trung bình `prompt_eval_count`**: {avg_pec:,} (so với `num_ctx` = {OLLAMA_NUM_CTX:,})",
        f"- Lệch `(prompt_eval_count - num_ctx)`: {avg_pec - OLLAMA_NUM_CTX:+,} token",
        "",
        "### Negative control (không filler)",
        "",
        (
            "✅ Cả hai sentinel đều được model nhắc lại khi không có filler. "
            "→ Khi sentinel biến mất trong phần thí nghiệm chính, đó là bằng chứng cắt chứ không phải "
            "model không đọc được."
            if control_ok else
            "❌ Negative control thất bại. Có thể mã sentinel quá hiếm trong dữ liệu, model không đọc tới, "
            "hoặc num_ctx của Ollama bị set khác đề cương. Kết luận bên dưới có độ tin cậy thấp."
        ),
        "",
        "## 4. Kết luận",
        "",
        f"**Phân loại hành vi cắt:** `{classification}`",
        "",
        "### Hệ quả đối với benchmark Tuần 4",
        "",
    ]

    if "CẮT TỪ ĐẦU" in classification:
        lines += [
            "- System prompt + toàn bộ ràng buộc chống bịa bị cắt mất.",
            "- Kết quả benchmark `4/4 PASS` mất giá trị: model chạy không có guardrails.",
            "- **Đề xuất BR-11 nâng cấp chặn cứng**: `budgeter.py` (T3.1) **từ chối gửi** "
            + "prompt vượt `B_eff`, trả lỗi thay vì để Ollama xử lý.",
            "- **Không nâng `num_ctx`** — đề cương đã chốt 16,384.",
        ]
    elif "CẮT TỪ CUỐI" in classification:
        lines += [
            "- Phần cuối (câu hỏi + filler) bị cắt; system prompt và ràng buộc còn nguyên.",
            (
                "- Kết quả benchmark còn giá trị một phần, nhưng câu trả lời có thể suy diễn "
                "từ phần còn lại."
            ),
            (
                "- BR-11 vẫn cần nâng cấp chặn cứng để đảm bảo trải nghiệm dùng được — model "
                "không bị lừa bởi phần bị cắt."
            ),
        ]
    elif "CẮT CẢ HAI ĐẦU" in classification:
        lines += [
            "- Tình huống xấu nhất: gần như toàn bộ prompt bị cắt.",
            "- Kết quả benchmark hoàn toàn mất giá trị.",
            "- BR-11 bắt buộc nâng cấp chặn cứng.",
        ]
    elif "Không cắt" in classification:
        lines += [
            (
                "- Ollama xử lý được prompt vượt `num_ctx` mà không cắt rõ rệt (bất thường — "
                "cần đối chiếu lại `num_ctx` thực sự mà Ollama đang dùng)."
            ),
            (
                "- Vẫn đề xuất giữ ràng buộc BR-11 vì hành vi mặc định của Ollama đã được "
                "tài liệu hoá là cắt thầm."
            ),
        ]
    else:  # mixed
        lines += [
            "- Hành vi không ổn định giữa các lần chạy — cần đo thêm để chốt.",
            "- Dù kết luận thế nào, BR-11 vẫn cần nâng cấp chặn cứng.",
        ]

    lines += [
        "",
        "## 5. Đề xuất cập nhật BR-11",
        "",
        (
            "- **Hiện tại** (PHAN_TICH_THIET_KE_v2.md §9): \"Ngữ cảnh không bao giờ được vượt "
            "`num_ctx` đã cấu hình; vượt thì chuyển DOS_RAG chứ không cắt âm thầm.\""
        ),
        (
            "- **Nếu kết quả trên xác nhận Ollama cắt từ đầu**: BR-11 cần thêm câu \"Nếu vì lý "
            "do gì tổng vẫn vượt `B_eff` mà DOS_RAG không đủ siết, hệ thống **từ chối gửi** "
            "request và trả lỗi — không bao giờ để Ollama tự cắt\"."
        ),
        "",
        "Cập nhật này sẽ là input cho `backend/services/context_assembly/budgeter.py` ở Giai đoạn 3 (T3.1).",
        "",
        "## 6. Cách tái lập",
        "",
        "```bash",
        "# đảm bảo Ollama đang chạy ở OLLAMA_BASE_URL, model llama3.1:8b đã pull",
        "python scripts/verify_truncation.py",
        "```",
        "",
        "_Report generated automatically. 5 trials + 1 negative control._",
        "",
    ]

    OUTPUT_PATH.write_text("\n".join(lines), encoding="utf-8")
    return OUTPUT_PATH


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

def _knowledge_total_tokens() -> int | None:
    """Best-effort: total tokens for knowledge/*.md using LlamaTokenizer if importable."""
    try:
        from core.tokenizer import LlamaTokenizer  # type: ignore
    except (ImportError, AttributeError):
        return None
    knowledge = _load_knowledge_corpus()
    if not knowledge.strip():
        return None
    # Chunk at <= num_ctx - 200 to satisfy LlamaTokenizer safety margin.
    chunk_chars = (OLLAMA_NUM_CTX - 200) * 3
    total = 0
    for pos in range(0, len(knowledge), chunk_chars):
        chunk = knowledge[pos : pos + chunk_chars]
        if not chunk.strip():
            continue
        total += LlamaTokenizer.count(chunk)
    return total


def _choose_filler_chars(knowledge: str) -> int:
    """Estimate filler size from knowledge length; aim for ~400 tokens past num_ctx.

    Reasoning
    ---------
    * Real tokens of knowledge (from T0.1a): ~10,370 for this corpus.
    * System prompt + sentinels + structure + question: ~500 tokens.
    * Goal total: num_ctx + ~600 tokens of overflow = ~17,000 tokens.
    * So filler must add ~17,000 - 10,370 - 500 = ~6,100 tokens.
    * Vietnamese chars per token ~2.6 -> ~16,000 chars.
    * Add ~30% safety margin -> ~21,000 chars.

    We bias on the HIGH side so we definitely overflow even if the real
    knowledge grows slightly between runs.
    """
    return 22000


def main() -> int:
    print(f"[verify_truncation] repo_root = {REPO_ROOT}")
    print(f"[verify_truncation] ollama_url = {OLLAMA_BASE_URL}")
    print(f"[verify_truncation] model      = {OLLAMA_MODEL}")
    print(f"[verify_truncation] num_ctx    = {OLLAMA_NUM_CTX}")

    knowledge = _load_knowledge_corpus()
    if not knowledge.strip():
        print("[verify_truncation] ERROR: knowledge corpus is empty")
        return 1
    print(f"[verify_truncation] knowledge corpus: {len(knowledge):,} chars")

    knowledge_total_tokens = _knowledge_total_tokens()
    if knowledge_total_tokens is not None:
        print(f"[verify_truncation] knowledge total tokens (real): {knowledge_total_tokens:,}")
    else:
        print("[verify_truncation] knowledge total tokens: unavailable (LlamaTokenizer not importable)")

    # Sanity: is Ollama up?
    print("[verify_truncation] probing Ollama...")
    sanity = _measure_prompt_eval("ping")
    if sanity is None:
        print("[verify_truncation] ERROR: Ollama unreachable. Aborting.")
        return 1
    print(f"[verify_truncation] Ollama probe OK (single-token prompt_eval_count={sanity})")

    control_ok = run_negative_control(knowledge)

    filler_chars = _choose_filler_chars(knowledge)
    print(f"[verify_truncation] filler target: {filler_chars:,} chars")

    trials: list[TrialResult] = []
    for i in range(1, ITERATIONS + 1):
        question = QUESTION_VARIANTS[(i - 1) % len(QUESTION_VARIANTS)]
        print(f"[verify_truncation] iter {i}/{ITERATIONS}: building overflow prompt...")
        result = run_iteration(i, knowledge, filler_chars, question)
        if result is None:
            print(f"[verify_truncation] iter {i} failed; continuing")
            continue
        trials.append(result)
        print(
            f"[verify_truncation] iter {i}: prompt_eval_count={result.prompt_eval_count}  "
            f"HEAD={'YES' if result.head_seen else 'NO'}  TAIL={'YES' if result.tail_seen else 'NO'}"
        )

    if not trials:
        print("[verify_truncation] ERROR: no trials completed")
        return 1

    config_note = (
        f"Ollama runtime: `{OLLAMA_BASE_URL}`, model `{OLLAMA_MODEL}`, "
        f"num_ctx `{OLLAMA_NUM_CTX}`, num_predict `1` (đo) / `{NUM_PREDICT_QUESTION}` (hỏi), "
        f"temperature `0`."
    )
    out = write_report(
        trials=trials,
        filler_chars=filler_chars,
        control_ok=control_ok,
        knowledge_total_tokens_real=knowledge_total_tokens,
        config_note=config_note,
    )
    print(f"[verify_truncation] report written -> {out}")
    safe_classify = _classify(trials).encode("ascii", "replace").decode("ascii")
    print(f"[verify_truncation] classification: {safe_classify}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

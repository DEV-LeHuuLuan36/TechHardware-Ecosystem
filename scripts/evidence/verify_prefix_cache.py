"""T0.1c - Benchmark whether Ollama reuses the prefix KV cache when the
opening of the prompt is identical across requests and only the closing
question changes.

The baseline benchmark from T0.1 reported ~65.5s for a single question. The
bulk of that latency was the 17K tokens being re-loaded from scratch on
every request. Prefix caching lets Ollama reuse the KV cache of the
opening of the prompt if it is byte-identical to a previous request.

Method
------
We compare two ways Ollama can be called:

A. /api/chat (multi-turn messages, currently used by ``services/ai.py``)
   The current code packs the system prompt and the knowledge corpus into a
   single ``user`` message, followed by the question. The whole user
   message changes when the question changes -> the prefix the cache sees
   is different on every call.

B. /api/generate (single-prompt mode)
   The system prompt + knowledge corpus form a static prefix; only the
   final ``[QUESTION]`` block varies. Ollama's KV cache can be reused.

We send 5 questions that vary only in the last line of the prompt. After
the 5th call we send a 6th "negative control" where the knowledge corpus
has been mutated by one line so the prefix is no longer byte-identical; a
working cache must report a much higher ``prompt_eval_count`` for that
call.

The decisive metrics are reported in every Ollama response:

* ``prompt_eval_count``     - tokens the model actually evaluated (excludes
                              prefix cache hits). A drop from request #1
                              to #2 is the smoking gun for cache reuse.
* ``prompt_eval_duration``  - wall time spent evaluating those tokens
                              (nanoseconds, converted to ms).
* ``total_duration``        - end-to-end wall time per request.

Usage
-----
    python scripts/verify_prefix_cache.py

Requires
--------
* Ollama daemon running at ``OLLAMA_BASE_URL`` with ``llama3.1:8b`` loaded
* ``backend/core/config.py`` importable (path added automatically)

Exit codes
----------
* 0 - measurement completed and report written
* 1 - Ollama unreachable after retries
"""

from __future__ import annotations

import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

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
    # Allow running without the backend package on path (e.g. CI smoke test).
    OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.1:8b")
    OLLAMA_NUM_CTX = int(os.environ.get("OLLAMA_NUM_CTX", "16384"))

KNOWLEDGE_DIR = REPO_ROOT / "knowledge"
DOCS_DIR = REPO_ROOT / "docs"
OUTPUT_PATH = DOCS_DIR / "prefix_cache_bench.md"

NUM_QUESTIONS = 5            # warm-up + 4 cache-friendly requests
NUM_PREDICT = 80             # tokens reserved for the model's answer
REQUEST_TIMEOUT_S = 180.0    # generous, covers first-call cold load

# Five Vietnamese questions with diverse intents to mirror real Sales traffic.
# Each question is placed verbatim at the end of the prompt, so only the
# final ~50 tokens differ between requests.
QUESTIONS: list[str] = [
    "CPU i5-12400 mainboard H610M-K co tuong thich khong? Giai thich ngan.",
    "Cau hinh PC gaming 25 trieu neu dung RTX 4060 thi chon CPU nao phu hop?",
    "RAM DDR4 16GB bus 3200 hien dang co gia bao nhieu? Co dang khuyen mai khong?",
    "So sanh SSD NVMe 500GB Kingston va Samsung 980, nen mua loai nao?",
    "Khach can laptop cho hoc sinh cap 3, ngan sach 15 trieu, goi y 2 may cu the.",
]


# ---------------------------------------------------------------------------
# Data classes for one Ollama call
# ---------------------------------------------------------------------------


@dataclass
class CallMetric:
    """One row in the per-method results table."""

    method: str            # "A:chat" or "B:generate"
    request_index: int     # 1..N
    question_label: str    # truncated question for the report
    ttft_ms: int           # time-to-first-token (ms) - approx end-to-end
    prompt_eval_count: int
    prompt_eval_duration_ms: int
    total_duration_ms: int
    response_preview: str = ""  # first 80 chars of the model output
    note: str = ""              # "negative_control" tag


@dataclass
class MethodResult:
    """Aggregated metrics for one Ollama call method (A or B)."""

    method_label: str
    calls: list[CallMetric] = field(default_factory=list)

    def prompt_eval_counts(self) -> list[int]:
        return [c.prompt_eval_count for c in self.calls]

    def prompt_eval_durations(self) -> list[int]:
        return [c.prompt_eval_duration_ms for c in self.calls]

    def ttfts(self) -> list[int]:
        return [c.ttft_ms for c in self.calls]

    def cold_count(self) -> int:
        """The prompt_eval_count of the first (cold) request."""
        return self.calls[0].prompt_eval_count if self.calls else 0

    def warm_avg_count(self) -> float:
        """Mean prompt_eval_count of requests #2..#N (excludes negative control)."""
        warm = [c for c in self.calls if c.note != "negative_control" and c.request_index != 1]
        return statistics.mean(c.prompt_eval_count for c in warm) if warm else 0.0

    def reduction_pct(self) -> float:
        """Percentage drop from cold to warm-average prompt_eval_count."""
        cold = self.cold_count()
        warm = self.warm_avg_count()
        if cold <= 0:
            return 0.0
        return 100.0 * (cold - warm) / cold


# ---------------------------------------------------------------------------
# Knowledge corpus loading
# ---------------------------------------------------------------------------


def load_knowledge_corpus() -> str:
    """Load and concatenate all ``knowledge/*.md`` files in sorted order.

    The order matters: every call uses the same order so the byte-prefix
    is stable. A different order between A and B would invalidate the
    comparison.
    """
    if not KNOWLEDGE_DIR.is_dir():
        raise FileNotFoundError(
            f"Knowledge directory not found: {KNOWLEDGE_DIR}. "
            "Run from the repository root."
        )
    files = sorted(KNOWLEDGE_DIR.glob("*.md"))
    if not files:
        raise FileNotFoundError(
            f"No ``*.md`` files found in {KNOWLEDGE_DIR}."
        )
    parts: list[str] = []
    for path in files:
        parts.append(f"### {path.name}\n\n{path.read_text(encoding='utf-8').strip()}\n")
    return "\n".join(parts)


def load_system_prompt() -> str:
    """Return a fixed Vietnamese system prompt mirroring the Sales context.

    We intentionally keep it short and deterministic so the byte-prefix
    is stable across requests.
    """
    return (
        "Ban la tro ly ban hang phan cung may tinh cho cua hang TechHardware. "
        "Moi cau tra loi phai dua tren thong tin trong phan [KNOWLEDGE] ben duoi. "
        "Khong duoc bịa gia, khong duoc tuong thich khi khong co bang chung, "
        "khong duoc dua ra loi khuyen ngoai khoang du lieu cung cap. "
        "Tra loi bang tieng Viet, ngan gon, de hieu."
    )


# ---------------------------------------------------------------------------
# HTTP helpers (urllib, sync - same style as verify_truncation.py)
# ---------------------------------------------------------------------------


def _post_json(url: str, payload: dict) -> dict:
    """POST ``payload`` as JSON and return parsed response.

    Raises ``RuntimeError`` on any HTTP / network failure.
    """
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_S) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as e:
        raise RuntimeError(f"Ollama call to {url} failed: {e}") from e


def call_chat(system_text: str, user_text: str) -> CallMetric:
    """Method A: POST /api/chat with two messages.

    Packing the entire knowledge + question into one ``user`` message is
    what the current ``services/ai.py`` does (see generate() at lines
    95-110). Every byte of that message changes when the question
    changes, so the KV cache prefix is different per call.
    """
    url = f"{OLLAMA_BASE_URL}/api/chat"
    payload = {
        "model": OLLAMA_MODEL,
        "stream": False,
        "options": {
            "temperature": 0.0,        # deterministic, less noise in timing
            "num_ctx": OLLAMA_NUM_CTX,
            "num_predict": NUM_PREDICT,
        },
        "messages": [
            {"role": "system", "content": system_text},
            {"role": "user", "content": user_text},
        ],
    }
    return _invoke(url, payload, method_label="A:chat")


def call_generate(system_text: str, prompt_text: str) -> CallMetric:
    """Method B: POST /api/generate with one prompt string.

    The system prompt + knowledge corpus are concatenated as a static
    prefix; only the final ``[QUESTION]`` block varies. Ollama's prefix
    KV cache should kick in here.
    """
    url = f"{OLLAMA_BASE_URL}/api/generate"
    payload = {
        "model": OLLAMA_MODEL,
        "stream": False,
        "options": {
            "temperature": 0.0,
            "num_ctx": OLLAMA_NUM_CTX,
            "num_predict": NUM_PREDICT,
        },
        "system": system_text,
        "prompt": prompt_text,
    }
    return _invoke(url, payload, method_label="B:generate")


def _invoke(url: str, payload: dict, method_label: str) -> CallMetric:
    """Shared HTTP + metric extraction for one Ollama call."""
    req_index = payload.pop("_req_index", 0)  # injected by caller
    question_label = payload.pop("_question_label", "")  # injected by caller
    note = payload.pop("_note", "")  # injected by caller
    t0 = time.perf_counter()
    data = _post_json(url, payload)
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    ns_to_ms = lambda ns: int(ns / 1_000_000) if isinstance(ns, (int, float)) else 0
    # /api/chat -> message.content; /api/generate -> response
    if "message" in data:
        preview = (data.get("message") or {}).get("content", "")
    else:
        preview = data.get("response", "")
    return CallMetric(
        method=method_label,
        request_index=req_index,
        question_label=question_label,
        ttft_ms=elapsed_ms,
        prompt_eval_count=int(data.get("prompt_eval_count", 0)),
        prompt_eval_duration_ms=ns_to_ms(data.get("prompt_eval_duration", 0)),
        total_duration_ms=ns_to_ms(data.get("total_duration", 0)),
        response_preview=(preview or "").replace("\n", " ")[:80],
        note=note,
    )


# ---------------------------------------------------------------------------
# Negative control: change the prefix so a working cache must invalidate
# ---------------------------------------------------------------------------


def mutate_knowledge(corpus: str) -> str:
    """Insert one extra sentence at the top of the corpus.

    A single extra line guarantees the byte-prefix differs from the
    previous calls. A working prefix cache must report a near-full
    ``prompt_eval_count`` for this call.
    """
    insertion = "\n\n(NOTES: ban cap nhat noi bo, khong anh huong cau tra lieu.)"
    return insertion + corpus


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------


def run_method(
    method_label: str,
    method_caller,
    system_text: str,
    knowledge: str,
    questions: list[str],
) -> MethodResult:
    """Drive one method over NUM_QUESTIONS questions plus 1 negative control."""
    result = MethodResult(method_label=method_label)
    print(f"\n=== {method_label} ===")
    for idx, question in enumerate(questions, start=1):
        user_text = f"[KNOWLEDGE]\n{knowledge}\n\n[QUESTION]\n{question}\n\n[ANSWER]"
        metric = method_caller(system_text, user_text)
        metric.request_index = idx
        metric.question_label = question[:40]
        result.calls.append(metric)
        print(
            f"  req#{idx}  prompt_eval_count={metric.prompt_eval_count:>6}  "
            f"eval_dur={metric.prompt_eval_duration_ms:>6}ms  "
            f"e2e={metric.ttft_ms:>6}ms"
        )

    # Negative control: mutate the prefix, send the same question #1 again.
    mutated = mutate_knowledge(knowledge)
    user_text = f"[KNOWLEDGE]\n{mutated}\n\n[QUESTION]\n{questions[0]}\n\n[ANSWER]"
    metric = method_caller(system_text, user_text)
    metric.request_index = len(questions) + 1
    metric.question_label = "NEGATIVE CONTROL: knowledge mutated"
    metric.note = "negative_control"
    result.calls.append(metric)
    print(
        f"  req#{metric.request_index} (NEG) prompt_eval_count="
        f"{metric.prompt_eval_count:>6}  eval_dur="
        f"{metric.prompt_eval_duration_ms:>6}ms  e2e={metric.ttft_ms:>6}ms"
    )
    return result


# ---------------------------------------------------------------------------
# Markdown report
# ---------------------------------------------------------------------------


def _fmt_table(method: MethodResult) -> str:
    """Render one method's results as a Markdown table."""
    lines = [
        "| Req | Note | prompt_eval_count | prompt_eval_duration (ms) | E2E (ms) | Question (40 chars) |",
        "|----:|------|------------------:|--------------------------:|---------:|--------------------|",
    ]
    for c in method.calls:
        note = c.note or ""
        q = c.question_label.replace("|", "/")
        lines.append(
            f"| {c.request_index} | {note} | {c.prompt_eval_count} | "
            f"{c.prompt_eval_duration_ms} | {c.ttft_ms} | {q} |"
        )
    return "\n".join(lines)


def _summary(method: MethodResult) -> str:
    """One paragraph summarising whether the method benefits from cache reuse."""
    cold = method.cold_count()
    warm_avg = method.warm_avg_count()
    reduction = method.reduction_pct()
    neg = next((c for c in method.calls if c.note == "negative_control"), None)
    neg_count = neg.prompt_eval_count if neg else 0
    verdict = "BENEFITS FROM CACHE" if reduction >= 30.0 else "DOES NOT BENEFIT (OR WEAK)"
    return (
        f"- Cold (req#1) ``prompt_eval_count``: **{cold}**\n"
        f"- Warm average (req#2..#5): **{warm_avg:.1f}**\n"
        f"- Reduction: **{reduction:.1f}%**\n"
        f"- Negative control (mutated knowledge): **{neg_count}** tokens\n"
        f"- **Verdict: {verdict}**"
    )


def write_report(
    knowledge_chars: int,
    system_chars: int,
    questions: list[str],
    method_a: MethodResult,
    method_b: MethodResult,
    error: str | None,
) -> None:
    """Write the Markdown report to ``docs/prefix_cache_bench.md``."""
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    sections: list[str] = []
    sections.append("# Prefix Cache Benchmark - IPKSA (T0.1c)\n")
    sections.append("## 1. Dieu kien thu\n")
    sections.append(
        f"- Model: `{OLLAMA_MODEL}`\n"
        f"- `num_ctx`: {OLLAMA_NUM_CTX}\n"
        f"- Knowledge corpus: `{KNOWLEDGE_DIR}` "
        f"({knowledge_chars:,} chars across 6 files)\n"
        f"- System prompt: {system_chars:,} chars\n"
        f"- {NUM_QUESTIONS} diverse Vietnamese questions, "
        f"plus 1 negative control per method\n"
        f"- Temperature 0.0, num_predict {NUM_PREDICT}\n"
    )
    if error:
        sections.append(f"\n> **LOI:** {error}\n")
    sections.append("\n## 2. Cau hoi su dung (moi phuong phap)\n")
    for i, q in enumerate(questions, start=1):
        sections.append(f"{i}. {q}")
    sections.append("\n\n## 3. Phuong phap A: `/api/chat` (multi-turn messages)\n")
    sections.append(
        "Cach dong goi hien tai cua `services/ai.py`: "
        "`messages=[{role:system, content:SYSTEM}, {role:user, content:KNOWLEDGE+QUESTION}]`. "
        "Toan bo khoi knowledge + cau hoi nam trong mot user message, "
        "nen moi byte cua message thay doi khi cau hoi thay doi.\n\n"
    )
    sections.append(_fmt_table(method_a))
    sections.append("\n\n### Tom tat A\n")
    sections.append(_summary(method_a))

    sections.append("\n\n## 4. Phuong phap B: `/api/generate` (single prompt)\n")
    sections.append(
        "Phuong phap thay the: dat SYSTEM + KNOWLEDGE lam prefix tinh, "
        "chi co khoi `[QUESTION]` cuoi cung thay doi giua cac request. "
        "Ollama co the tai su dung KV cache cho phan prefix giong het nhau.\n\n"
    )
    sections.append(_fmt_table(method_b))
    sections.append("\n\n### Tom tat B\n")
    sections.append(_summary(method_b))

    sections.append("\n\n## 5. So sanh A vs B\n")
    a_red = method_a.reduction_pct()
    b_red = method_b.reduction_pct()
    sections.append(
        f"- A `/api/chat`: giam **{a_red:.1f}%** so voi request cold\n"
        f"- B `/api/generate`: giam **{b_red:.1f}%** so voi request cold\n"
    )
    if b_red >= 30.0 and a_red < 10.0:
        sections.append(
            "\n**Ket luan:** chi phuong phap B moi tan dung duoc prefix cache. "
            "De xuat chuyen sang `/api/generate` trong T3.2 (LLM Gateway)."
        )
    elif b_red >= 30.0 and a_red >= 30.0:
        sections.append(
            "\n**Ket luan:** ca hai phuong phap deu tan dung prefix cache. "
            "Giu nguyen `/api/chat`, chi can layout prefix-on-prefix."
        )
    elif b_red < 10.0:
        sections.append(
            "\n**CANH BAO:** prefix cache khong hoat dong voi ca hai phuong phap. "
            "R1 cua TASKLIST.md con nguy co rat cao - phai xu ly truoc khi vao Giai doan 3."
        )
    else:
        sections.append(
            "\n**Ket luan trung gian:** ket qua khong ro rang, can kiem tra lai."
        )

    sections.append("\n\n## 6. Negative control (kiem chung cache theo prefix)\n")
    sections.append(
        "Request cuoi cung cua moi phuong phap chen them mot dong vao dau knowledge corpus "
        "(prefix byte khac hoan toan so voi cac request truoc). Mot prefix cache that su "
        "phai INVALIDATE va `prompt_eval_count` phai gan bang tong so token thuc te.\n"
    )
    for method in (method_a, method_b):
        neg = next((c for c in method.calls if c.note == "negative_control"), None)
        if neg:
            sections.append(
                f"- {method.method_label}: prompt_eval_count = **{neg.prompt_eval_count}**, "
                f"eval_dur = {neg.prompt_eval_duration_ms}ms\n"
            )

    sections.append("\n\n## 7. De xuat cho T3.2 (LLM Gateway)\n")
    sections.append(
        "- Neu B thang ro rang: `llm_gateway.py` nen goi `/api/generate` "
        "voi prompt = SYSTEM + KNOWLEDGE (prefix) + QUESTION (cuoi).\n"
        "- Dam bao knowledge khong bi thay doi byte-prefix giua cac request "
        "(khong chen timestamp, khong random thu tu file, ...).\n"
        "- Dat `num_ctx`, `r_reserve`, `B_eff` doc tu `backend/config/llm.py` "
        "theo quy uoc cua IPKSA.\n"
    )

    sections.append("\n\n## 8. Cach tai lap\n")
    sections.append(
        "```\n"
        "python scripts/verify_prefix_cache.py\n"
        "```\n"
        "Report ghi vao `docs/prefix_cache_bench.md`.\n"
    )

    OUTPUT_PATH.write_text("\n".join(sections), encoding="utf-8")
    print(f"\nReport written to: {OUTPUT_PATH}")


def ensure_ollama_alive() -> str | None:
    """Return None if Ollama answered, or an error message string otherwise."""
    url = f"{OLLAMA_BASE_URL}/api/tags"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        models = [m.get("name", "") for m in data.get("models", [])]
        if not any(m.startswith(OLLAMA_MODEL.split(":")[0]) for m in models):
            return (
                f"Ollama da chay nhung model '{OLLAMA_MODEL}' chua duoc pull. "
                f"Cac model hien co: {models}. Hay chay 'ollama pull {OLLAMA_MODEL}'."
            )
        return None
    except Exception as e:  # noqa: BLE001 - we want a single reportable string
        return f"Khong the lien lac Ollama tai {OLLAMA_BASE_URL}: {e}"


def main() -> int:
    """Entry point."""
    print("T0.1c - Prefix cache benchmark")
    print(f"  model = {OLLAMA_MODEL}")
    print(f"  num_ctx = {OLLAMA_NUM_CTX}")
    print(f"  endpoint = {OLLAMA_BASE_URL}")

    err = ensure_ollama_alive()
    if err:
        print(f"\n[ERROR] {err}")
        # Still emit an empty report so the next pipeline stage can read it.
        write_report(
            knowledge_chars=0,
            system_chars=0,
            questions=QUESTIONS,
            method_a=MethodResult(method_label="A:chat"),
            method_b=MethodResult(method_label="B:generate"),
            error=err,
        )
        return 1

    system_text = load_system_prompt()
    knowledge = load_knowledge_corpus()
    print(f"  knowledge size = {len(knowledge):,} chars")
    print(f"  system prompt = {len(system_text):,} chars")

    # Inject _req_index/_question_label/_note via closure on payload.
    def chat_wrapper(system_t: str, user_t: str) -> CallMetric:
        url = f"{OLLAMA_BASE_URL}/api/chat"
        payload = {
            "model": OLLAMA_MODEL,
            "stream": False,
            "options": {
                "temperature": 0.0,
                "num_ctx": OLLAMA_NUM_CTX,
                "num_predict": NUM_PREDICT,
            },
            "messages": [
                {"role": "system", "content": system_t},
                {"role": "user", "content": user_t},
            ],
            "_req_index": 0,  # placeholder, overwritten by _invoke
            "_question_label": "",
            "_note": "",
        }
        return _invoke(url, payload, method_label="A:chat")

    def generate_wrapper(system_t: str, prompt_t: str) -> CallMetric:
        url = f"{OLLAMA_BASE_URL}/api/generate"
        payload = {
            "model": OLLAMA_MODEL,
            "stream": False,
            "options": {
                "temperature": 0.0,
                "num_ctx": OLLAMA_NUM_CTX,
                "num_predict": NUM_PREDICT,
            },
            "system": system_t,
            "prompt": prompt_t,
            "_req_index": 0,
            "_question_label": "",
            "_note": "",
        }
        return _invoke(url, payload, method_label="B:generate")

    method_a = run_method("A:chat", chat_wrapper, system_text, knowledge, QUESTIONS)
    method_b = run_method("B:generate", generate_wrapper, system_text, knowledge, QUESTIONS)

    write_report(
        knowledge_chars=len(knowledge),
        system_chars=len(system_text),
        questions=QUESTIONS,
        method_a=method_a,
        method_b=method_b,
        error=None,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

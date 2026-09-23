"""T6 experiment runner — shared infrastructure.

This module is the shared harness for all TN-01 … TN-05 experiments.
Each experiment is a *scenario*: a callable that, given one input record,
calls the backend (or a test stub) and returns a structured result dict.

The harness drives scenarios over a JSONL input file, writes results
incremental to a JSONL output file, and is fully resumable — a run that
is interrupted mid-way can be restarted and will skip all records that
already have a result.

Design constraints
-----------------
- Card: RTX 3050 4GB → one Ollama request at a time.
- Serial execution enforced by the harness. Parallel execution in the
  harness is NOT supported (card 4GB can handle exactly one context at a
  time).
- Timeout: if Ollama does not respond within OLLAMA_HTTP_TIMEOUT seconds,
  the run records an error for that record and continues. It does NOT
  abort the entire run.
- Idempotent by design: each input record has a deterministic unique
  key (hash of its fields). A record is skipped if its key already
  appears in the output JSONL — this makes runs fully resumable without
  any lock file.

Usage
-----
```python
# Define a scenario (pure function, no I/O in the function itself)
from experiments.runner import ExperimentRunner

async def my_scenario(record: dict) -> dict:
    # call backend here
    return {
        "prompt_tokens": n,
        "completion_tokens": m,
        "answer": answer,
        "accuracy": score,
    }

runner = ExperimentRunner(
    scenario=my_scenario,
    input_path="experiments/dataset/my_inputs.jsonl",
    output_path="experiments/results/my_results.jsonl",
    max_consecutive_failures=10,
   ollama_timeout=180.0,
)
await runner.run()
```

Output format
-------------
Each line in the output JSONL is a JSON object:

{
  "run_id": "20260923-143000",
  "experiment": "TN-05",
  "input_key": "<sha256 of input record>",
  "input": { ... the full input record ... },
  "output": { ... result from scenario ... },
  "started_at": "2026-09-23T14:30:01.234Z",
  "completed_at": "2026-09-23T14:32:05.678Z",
  "duration_ms": 124444,
  "error": null,               # null = success, string = error message
  "ollama_model": "llama3.1:8b",
}
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional

import httpx

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

# How long to wait after one Ollama call finishes before starting the next.
# On RTX 3050 4GB a context switch takes ~2 s; 5 s gives margin.
INTER_CALL_DELAY_SECONDS: float = 5.0

# Ollama HTTP timeout. Tests can override via the constructor.
DEFAULT_OLLAMA_TIMEOUT: float = 180.0


# ---------------------------------------------------------------------------
# Output record
# ---------------------------------------------------------------------------

@dataclass
class RunRecord:
    run_id: str
    experiment: str
    input_key: str          # sha256 of input record
    input: dict              # full input record
    output: Optional[dict] = None   # None when error
    started_at: str = ""     # ISO-8601
    completed_at: str = ""   # ISO-8601
    duration_ms: int = 0
    error: Optional[str] = None
    ollama_model: str = "llama3.1:8b"


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

class ExperimentRunner:
    """Resumable serial runner for T6 experiments.

    Parameters
    ----------
    scenario : callable
        ``async def scenario(input_record: dict) -> dict``
        Raises ``asyncio.TimeoutError`` or any exception on failure;
        the harness catches it and records an error.
    input_path : str
        Path to the input JSONL file.
    output_path : str
        Path to the output JSONL file. Will be appended to if it already
        exists (resumable: already-completed keys are skipped).
    experiment : str
        Short experiment name used in ``run_id`` and output records
        (e.g. ``"TN-01"``, ``"TN-05"``).
    max_consecutive_failures : int
        Stop the run if this many consecutive records fail.
    ollama_timeout : float
        Seconds to wait for one Ollama response.
    dry_run : bool
        If True, skip the LLM call entirely and call
        ``scenario(record)`` but swallow all errors. Use to test the
        harness without burning GPU time.
    """

    def __init__(
        self,
        scenario: Callable[[dict], Awaitable[dict]],
        input_path: str,
        output_path: str,
        experiment: str = "UNKNOWN",
        max_consecutive_failures: int = 10,
        ollama_timeout: float = DEFAULT_OLLAMA_TIMEOUT,
        dry_run: bool = False,
    ) -> None:
        self.scenario = scenario
        self.input_path = input_path
        self.output_path = output_path
        self.experiment = experiment
        self.max_consecutive_failures = max_consecutive_failures
        self.ollama_timeout = ollama_timeout
        self.dry_run = dry_run

        self._run_id: str = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        self._completed_keys: set[str] = self._load_completed_keys()
        self._consecutive_failures: int = 0
        self._total: int = 0
        self._done: int = 0
        self._errors: int = 0

    # ------------------------------------------------------------------
    # Public
    # ------------------------------------------------------------------

    async def run(self) -> None:
        """Run the experiment over all input records, appending results."""
        if not os.path.exists(self.input_path):
            raise FileNotFoundError(f"Input file not found: {self.input_path}")

        # Ensure output dir exists
        os.makedirs(os.path.dirname(self.output_path) or ".", exist_ok=True)

        with open(self.input_path, encoding="utf-8") as inp:
            lines = [line for line in (line.strip() for line in inp) if line]

        self._total = len(lines)
        print(f"[{self.experiment}] run_id={self._run_id}  "
              f"total={self._total}  "
              f"already_done={len(self._completed_keys)}  "
              f"dry_run={self.dry_run}")

        for i, line in enumerate(lines, 1):
            record = json.loads(line)
            key = self._input_key(record)

            if key in self._completed_keys:
                print(f"  [{i}/{self._total}] SKIP {key[:8]}... (already done)")
                continue

            self._total += 0   # keep as-is
            result = await self._run_one(record)
            self._append_result(result)
            self._completed_keys.add(key)
            self._done += 1

            if result.error:
                self._errors += 1
                self._consecutive_failures += 1
                print(f"  [{i}/{self._total}] ERROR {key[:8]}... "
                      f"({self._errors} total, "
                      f"{self._consecutive_failures} consecutive)")
                if self._consecutive_failures >= self.max_consecutive_failures:
                    print(f"[ABORT] {self.max_consecutive_failures} consecutive "
                          "failures reached. Check Ollama.")
                    break
            else:
                self._consecutive_failures = 0

            # Wait between calls — avoid back-pressure on the GPU
            if i < self._total and not self.dry_run:
                await asyncio.sleep(INTER_CALL_DELAY_SECONDS)

        print(f"[{self.experiment}] DONE  done={self._done}  "
              f"errors={self._errors}  "
              f"run_id={self._run_id}")

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    @staticmethod
    def _input_key(record: dict) -> str:
        """Deterministic key from the input record for deduplication."""
        canonical = json.dumps(record, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(canonical.encode()).hexdigest()

    def _load_completed_keys(self) -> set[str]:
        """Read already-completed keys from the output JSONL (resumable).

        A record is considered complete if it has a non-null output (success).
        We do NOT check run_id here — any previous successful run with this
        output file counts as done, so a restart with a fresh run_id will
        still skip completed records.
        """
        completed: set[str] = set()
        if not os.path.exists(self.output_path):
            return completed
        with open(self.output_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    # Only count records that succeeded (have output).
                    # Records with errors are re-tried on resume.
                    if obj.get("output") is not None:
                        completed.add(obj["input_key"])
                except json.JSONDecodeError:
                    pass
        return completed

    async def _run_one(self, record: dict) -> RunRecord:
        started = datetime.now(timezone.utc)
        started_at = started.isoformat()
        key = self._input_key(record)
        output: Optional[dict] = None
        error: Optional[str] = None

        try:
            if self.dry_run:
                try:
                    output = await asyncio.wait_for(
                        self.scenario(record), timeout=self.ollama_timeout
                    )
                except Exception as exc:
                    error = f"DRY_RUN_ERROR: {exc!s}"
            else:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(self.ollama_timeout, connect=10.0)
                ) as client:
                    output = await asyncio.wait_for(
                        self.scenario(record, client=client), timeout=self.ollama_timeout
                    )
        except asyncio.TimeoutError:
            error = f"OLLAMA_TIMEOUT after {self.ollama_timeout}s"
        except httpx.ConnectError as exc:
            error = f"OLLAMA_CONNECT_ERROR: {exc!s}"
        except httpx.HTTPStatusError as exc:
            error = f"OLLAMA_HTTP_{exc.response.status_code}: {exc!s}"
        except Exception as exc:  # pragma: no cover — defensive
            error = f"UNEXPECTED: {type(exc).__name__}: {exc!s}"

        completed = datetime.now(timezone.utc)
        completed_at = completed.isoformat()
        duration_ms = int((completed - started).total_seconds() * 1000)

        return RunRecord(
            run_id=self._run_id,
            experiment=self.experiment,
            input_key=key,
            input=record,
            output=output,
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
            error=error,
        )

    def _append_result(self, result: RunRecord) -> None:
        """Append one JSON line to the output file."""
        with open(self.output_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(result), ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# Stub scenarios for testing the harness (no LLM calls)
# ---------------------------------------------------------------------------

async def stub_tn05_scenario(record: dict, *, client: httpx.AsyncClient = None) -> dict:
    """Stub for TN-05 — no LLM, no I/O.

    Simulates:
    - DOS_RAG context build (fast, using a mock)
    - Ollama call that returns after 1 second
    - Accuracy = 1.0 for all
    """
    await asyncio.sleep(0.01)  # simulate async I/O

    # Simulate Ollama round-trip latency
    await asyncio.sleep(0.5)

    tokens_in = 8000 + hash(record.get("query", ""), 0) % 4000
    tokens_out = 200 + hash(record.get("query", ""), 1) % 300
    return {
        "mode": "DOS_RAG",
        "tokens_used": tokens_in,
        "completion_tokens": tokens_out,
        "build_latency_ms": 800 + hash(record.get("query", ""), 2) % 400,
        "llm_latency_ms": tokens_out * 300,  # ~300 ms/token on 4GB
        "num_bm25_zero_in_C": 100 + hash(record.get("query", ""), 3) % 80,
        "num_bm25_pos_in_C": 20 + hash(record.get("query", ""), 4) % 30,
        "answer": "Simulated answer.",
        "accuracy": 1.0,
        "min_score": record.get("min_score", 0.0),
    }


def hash(s: str, seed: int) -> int:
    """Deterministic int from string + seed (no import needed)."""
    h = hashlib.sha256(f"{s}:{seed}".encode()).digest()
    return int.from_bytes(h[:4], "big")

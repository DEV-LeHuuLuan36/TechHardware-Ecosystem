"""T3.1 — GIAI ĐOẠN 6: build immutable ContextBuild metadata.

Produces the trace record that downstream code (T4.x message store,
audit log, TN-03 heatmap) reads to answer "what data did the model
see when it answered?". Persists one row to the ``context_builds``
collection (append-only) so every AI message can be re-traced.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

from repositories.context_builds import context_build_repo

from core.local_tokenizer import LocalLlamaTokenizer
from services.context_assembly.layout import SegmentMeta


@dataclass
class ContextBuild:
    """One immutable record of a CAA invocation."""

    snapshot_version: int
    mode: str
    token_budget: int
    tokens_used: int
    segments: List[SegmentMeta]
    build_latency_ms: int
    query: str
    C: str
    F_size: int
    R_size: int
    P_size: int
    D_size: int
    #: T4.1 BR-10 fix — immutable snapshot of the DiscountPolicy
    #: rows that were rendered into the P-block. Stored alongside
    #: ``segments`` so the trace endpoint can answer "what tier did
    #: the model see?" without re-reading ``discount_policies``.
    policy_snapshots: List[Dict[str, Any]] = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.utcnow)
    id: Optional[str] = None

    def to_doc(self) -> Dict[str, Any]:
        """Mongo shape — segments are dicts, datetimes are kept."""
        return {
            "snapshot_version": self.snapshot_version,
            "mode": self.mode,
            "token_budget": self.token_budget,
            "tokens_used": self.tokens_used,
            "segments": [asdict(s) for s in self.segments],
            "build_latency_ms": self.build_latency_ms,
            "query": self.query,
            "C": self.C,
            "F_size": self.F_size,
            "R_size": self.R_size,
            "P_size": self.P_size,
            "D_size": self.D_size,
            "policy_snapshots": list(self.policy_snapshots),
            "created_at": self.created_at,
        }


async def persist(build: ContextBuild) -> ContextBuild:
    """Write the build to MongoDB and attach the new id.

    Append-only: never updates or deletes a row.
    """
    row = build.to_doc()
    created = await context_build_repo.create(row)
    build.id = str(created.get("id") or created.get("_id") or "")
    return build


def build_metadata(
    *,
    snapshot_version: int,
    mode: str,
    B_eff: int,
    C: str,
    C_tokens: int,
    segments: List[SegmentMeta],
    query: str,
    F_size: int,
    R_size: int,
    P_size: int,
    D_size: int,
    build_latency_ms: int,
    policy_snapshots: Optional[List[Dict[str, Any]]] = None,
) -> ContextBuild:
    """Construct a ContextBuild in memory (no DB write).

    Used by the orchestrator which then calls :func:`persist` once.

    The ``tokens_used`` field is the conservative runtime estimate for
    the absolute constraint #1 (``tokens(C) <= B_eff``). We re-tokenise
    ``C`` once with :class:`LocalLlamaTokenizer` (real BPE, no Ollama
    call) here so the value downstream consumers see is grounded in the
    same prompt string we hand to the LLM, not in a stale or heuristic
    sum from earlier stages.

    Per calibration results/tokenizer_accuracy.md (2026-09-19), the
    BPE local counter is consistently ~3% ABOVE the runtime Ollama
    count. This direction is the safe one: ``tokens_used`` is the
    upper bound, so BR-11 (``tokens(C) <= B_eff``) is never violated
    because the budget was set against a conservative number.

    If this number exceeds ``B_eff``, the budgeter has under-counted
    layout overhead (heading lines, system prompt, tail constraint
    block, question). The orchestrator subtracts that overhead from
    ``B_eff`` before segment selection; see :mod:`budgeter`.
    """
    real_tokens_used = LocalLlamaTokenizer.count(C)
    return ContextBuild(
        snapshot_version=int(snapshot_version),
        mode=mode,
        token_budget=int(B_eff),
        tokens_used=int(real_tokens_used),
        segments=list(segments),
        build_latency_ms=int(build_latency_ms),
        query=query,
        C=C,
        F_size=int(F_size),
        R_size=int(R_size),
        P_size=int(P_size),
        D_size=int(D_size),
        policy_snapshots=list(policy_snapshots or []),
    )


__all__ = ["ContextBuild", "build_metadata", "persist"]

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

from services.context_assembly.layout import SegmentMeta, split_and_count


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
    #: T5.7 — the two halves as actually sent to the gateway.
    #:
    #: The LLM never receives ``C``. It receives ``system_prompt`` as
    #: the system message and ``user_prompt`` as the user message, and
    #: Ollama counts their SUM (``prompt_eval_count``). Storing both
    #: makes the stored record match the wire, so the transparency
    #: tool shows what was really sent instead of a joined blob that
    #: never existed on the wire.
    #:
    #: ``C`` is kept alongside them for the full-prompt view and for
    #: back-compat with rows written before T5.7.
    system_prompt: str = ""
    user_prompt: str = ""
    system_tokens: int = 0
    user_tokens: int = 0
    #: T4.1 BR-10 fix — immutable snapshot of the DiscountPolicy
    #: rows that were rendered into the P-block. Stored alongside
    #: ``segments`` so the trace endpoint can answer "what tier did
    #: the model see?" without re-reading ``discount_policies``.
    policy_snapshots: List[Dict[str, Any]] = field(default_factory=list)
    #: T5.9-fix — the structured PricingResult list that fed the
    #: F-block text (``C``). The post-validator (BR-07 / BR-09)
    #: uses these for VND/% matching so a format change in the
    #: F-block text cannot silently disable the guard. Stored as
    #: plain dicts so they survive MongoDB round-trips.
    F_pricing_results: List[Dict[str, Any]] = field(default_factory=list)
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
            "system_prompt": self.system_prompt,
            "user_prompt": self.user_prompt,
            "system_tokens": self.system_tokens,
            "user_tokens": self.user_tokens,
            "policy_snapshots": list(self.policy_snapshots),
            "F_pricing_results": list(self.F_pricing_results),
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
    F_pricing_results: Optional[List[Dict[str, Any]]] = None,
) -> ContextBuild:
    """Construct a ContextBuild in memory (no DB write).

    Used by the orchestrator which then calls :func:`persist` once.

    The ``tokens_used`` field is the conservative runtime estimate for
    the absolute constraint #1 (``token(system) + token(user) <=
    B_eff``). Since T5.7 it is measured the way the constraint is
    stated: both chat halves are tokenised with the real BPE (no
    Ollama call) and summed, because that sum is exactly what Ollama
    reports as ``prompt_eval_count``. See :func:`split_and_count`.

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
    # T5.7 — ``tokens_used`` is the sum of tokens on the wire,
    # not a tokenisation of the joiner string ``C``.
    #
    # Old behaviour: ``tokens_used = count(C)``. That was an
    # approximation of ``prompt_eval_count`` — close, but it counted
    # the joiner text between the system half and the user half,
    # which the gateway never sends. The difference was within
    # ±1 token on every measured case, but it was structurally
    # wrong: the BR-11 invariant is over the wire, so the
    # measurement must be over the wire too.
    #
    # ``split_and_count`` runs the same BPE on the system half and
    # the user half separately, then sums. The result is exactly
    # the number of tokens the model will load into its KV cache.
    system_prompt, user_prompt, sys_tokens, user_tokens, total = split_and_count(C)

    return ContextBuild(
        snapshot_version=int(snapshot_version),
        mode=mode,
        token_budget=int(B_eff),
        tokens_used=int(total),
        segments=list(segments),
        build_latency_ms=int(build_latency_ms),
        query=query,
        C=C,
        F_size=int(F_size),
        R_size=int(R_size),
        P_size=int(P_size),
        D_size=int(D_size),
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        system_tokens=int(sys_tokens),
        user_tokens=int(user_tokens),
        policy_snapshots=list(policy_snapshots or []),
        F_pricing_results=list(F_pricing_results or []),
    )


__all__ = ["ContextBuild", "build_metadata", "persist"]

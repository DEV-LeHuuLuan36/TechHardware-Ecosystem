"""T3.1 — GIAI ĐOẠN 4: pick FULL_CONTEXT vs DOS_RAG.

The budgeter owns the BR-11 contract:

    tokens(F) + tokens(R) + tokens(P) + tokens(D) ≤ B_EFF

It enforces it in three steps:

  1. Sum the static parts F + R + P. If they ALONE exceed B_EFF,
     raise :class:`ContextBudgetExceeded` — this is a configuration
     problem, not a runtime one (the corpus is too large to ever fit).

  2. Add the FULL_D cost. If the total fits B_EFF, return
     ``mode=FULL_CONTEXT`` with D as-is.

  3. Otherwise call :func:`dos_rag.select` with the D-budget and
     return ``mode=DOS_RAG``. The dos_rag module guarantees the
     final D fits (it trims at segment boundaries).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional

from config.llm import B_EFF

from services.context_assembly.collector import CollectionPlan, DocCandidate
from services.context_assembly.dos_rag import (
    DocSegment,
    chunk_all,
    score_segments,
    select as dos_rag_select,
)


class ContextBudgetExceeded(RuntimeError):
    """Raised when F + R + P alone exceed B_EFF.

    This is a configuration error (the snapshot is too large to ever
    fit). It is NOT a recoverable runtime condition — the orchestrator
    surfaces it to the caller as a 500.
    """


@dataclass
class BuildPlan:
    mode: str                                # "FULL_CONTEXT" | "DOS_RAG"
    F: str
    R: list                                  # List[ProductRecord]
    P: list                                  # List[PolicyVersion]
    D_segments: List[DocSegment]             # one entry per included segment
    full_D: bool                             # True if D was kept whole
    F_tokens: int
    R_tokens: int
    P_tokens: int
    D_tokens: int
    B_eff: int
    snapshot_version: int

    @property
    def tokens_used(self) -> int:
        return self.F_tokens + self.R_tokens + self.P_tokens + self.D_tokens


def _sum_F_R_P(plan: CollectionPlan) -> int:
    return plan.F_token_count + plan.R_token_count + plan.P_token_count


def _render_full_D(docs: List[DocCandidate], count_tokens: Callable[[str], int]) -> List[DocSegment]:
    """Treat each document as a single big segment, preserving order."""
    out: List[DocSegment] = []
    for d in docs:
        out.append(DocSegment(
            doc_id=d.doc_id,
            version_id=d.version_id,
            version_no=d.version_no,
            title=d.title,
            text=d.text,
            original_order_index=d.original_order_index,
            token_count=d.token_count or count_tokens(d.text),
            bm25_score=0.0,
            chunk_index=1,
        ))
    return out


def choose(
    plan_in: CollectionPlan,
    *,
    B_eff: int = B_EFF,
    count_tokens: Callable[[str], int],
    query: str = "",
) -> BuildPlan:
    """Decide which mode to use and shape the D segment list.

    Raises :class:`ContextBudgetExceeded` if F+R+P > B_eff.
    """
    static_cost = _sum_F_R_P(plan_in)
    if static_cost > B_eff:
        raise ContextBudgetExceeded(
            f"F+R+P alone use {static_cost} tokens, which exceeds B_EFF={B_eff}. "
            "Snapshot is too large to ever fit — this is a configuration problem."
        )

    full_D_cost = sum(d.token_count for d in plan_in.D)
    if full_D_cost + static_cost <= B_eff:
        # FULL_CONTEXT path — keep documents whole, in original order.
        segs = _render_full_D(plan_in.D, count_tokens)
        return BuildPlan(
            mode="FULL_CONTEXT",
            F=plan_in.F,
            R=plan_in.R,
            P=plan_in.P,
            D_segments=segs,
            full_D=True,
            F_tokens=plan_in.F_token_count,
            R_tokens=plan_in.R_token_count,
            P_tokens=plan_in.P_token_count,
            D_tokens=full_D_cost,
            B_eff=B_eff,
            snapshot_version=plan_in.snapshot_version,
        )

    # DOS_RAG path.
    chunks = chunk_all(plan_in.D)
    chunks = score_segments(chunks, query=query or plan_in.entities.raw_query, count_tokens=count_tokens)
    D_budget = B_eff - static_cost
    chosen = dos_rag_select(chunks, D_budget_tokens=D_budget)
    chosen_cost = sum(s.token_count for s in chosen)
    return BuildPlan(
        mode="DOS_RAG",
        F=plan_in.F,
        R=plan_in.R,
        P=plan_in.P,
        D_segments=chosen,
        full_D=False,
        F_tokens=plan_in.F_token_count,
        R_tokens=plan_in.R_token_count,
        P_tokens=plan_in.P_token_count,
        D_tokens=chosen_cost,
        B_eff=B_eff,
        snapshot_version=plan_in.snapshot_version,
    )


__all__ = ["BuildPlan", "ContextBudgetExceeded", "choose"]

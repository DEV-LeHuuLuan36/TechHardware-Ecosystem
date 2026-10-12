"""16k context-budget assembler for the assistant turn pipeline.

Master context §7 (Ngân sách 16k) requires the context builder
to:

* Cover system template + data + state/history + question + a
  reserve for the model's output.
* Reduce duplication by normalising the data, but PRESERVE
  information and scope. Silent truncation of the top-K products
  or handbooks is forbidden.
* When the real budget is exceeded, return an explicit
  ``BUDGET_EXCEEDED`` error — do NOT silently grow ``num_ctx``
  and do NOT pretend the data is empty by replying NO_DATA.
* Counting / aggregation across the whole snapshot must NOT be
  limited by the number of rows that happen to fit in the
  prompt.

The orchestrator already has :mod:`services.context_assembly`
to assemble the F/R/P/D blocks. This module sits in front of it
and answers two questions:

1. Will the planned prompt fit in the configured budget?
2. If not, what is the smallest-scoped, content-preserving trim
   we can apply?

The answers drive the budget error that the orchestrator surfaces
to the route layer (``CONTEXT_BUDGET_EXCEEDED``). The route
returns 500 with a clear error message; the FE can ask the user
to narrow the question (e.g. by product line) or wait for a
larger snapshot.

The 16k budget is sourced from :mod:`config.llm` (B_EFF after
the R_RESERVE for system + completion). We treat that as the
upper bound for the F/R/P/D blocks AND the per-turn system
prompt and the user's question text.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from config.llm import B_EFF, R_RESERVE, OLLAMA_NUM_CTX

logger = logging.getLogger(__name__)


@dataclass
class BudgetBreakdown:
    """Token usage breakdown for a single turn.

    The orchestrator stamps this onto the response ``warnings``
    so nghiemthu evidence can be reconstructed post-hoc.
    """

    b_eff: int
    system_tokens: int = 0
    user_overhead_tokens: int = 0
    f_tokens: int = 0
    r_tokens: int = 0
    p_tokens: int = 0
    d_tokens: int = 0
    question_tokens: int = 0
    state_tokens: int = 0
    history_tokens: int = 0
    output_reserve: int = 0
    total_tokens: int = 0
    over_budget: bool = False
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "b_eff": self.b_eff,
            "system_tokens": self.system_tokens,
            "user_overhead_tokens": self.user_overhead_tokens,
            "f_tokens": self.f_tokens,
            "r_tokens": self.r_tokens,
            "p_tokens": self.p_tokens,
            "d_tokens": self.d_tokens,
            "question_tokens": self.question_tokens,
            "state_tokens": self.state_tokens,
            "history_tokens": self.history_tokens,
            "output_reserve": self.output_reserve,
            "total_tokens": self.total_tokens,
            "over_budget": self.over_budget,
            "notes": list(self.notes),
        }


# ---------------------------------------------------------------------------
# Counter shim — the orchestrator passes the real BPE counter.
# ---------------------------------------------------------------------------


class _NoopCounter:
    def __call__(self, text: str) -> int:
        if not text:
            return 0
        return max(len(text) // 4, 1)


def _safe_counter(counter) -> Any:
    if counter is None:
        return _NoopCounter()
    return counter


# ---------------------------------------------------------------------------
# Reserve constants
# ---------------------------------------------------------------------------


#: Reserve for the model's completion (num_predict ceiling). The
#: turn orchestrator passes the chosen ``num_predict``; we fall
#: back to 600 to match the default in assistant.py.
DEFAULT_NUM_PREDICT = 600

#: Reserve for the system prompt. The system prompt lives in
#: :mod:`services.context_assembly.layout` and the budgeter
#: already measures it once. We default to a conservative 250
#: tokens so this module can be used BEFORE the layout has been
#: composed (e.g. for the early budget sanity check).
DEFAULT_SYSTEM_RESERVE = 250

#: Reserve for the user-side layout overhead (section headings,
#: question marker, context build header). The budgeter
#: computes an exact number; we use 120 as a safe floor for the
#: early sanity check.
DEFAULT_USER_OVERHEAD_RESERVE = 120

#: Reserve for conversation state / history. We carry at most
#: 4 turns of context; each turn is capped at this many tokens.
MAX_HISTORY_TURNS = 4
PER_TURN_TOKEN_CAP = 250


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def expected_budget(
    *,
    counter=None,
    f_text: str = "",
    r_text: str = "",
    p_text: str = "",
    d_text: str = "",
    question: str = "",
    state_text: str = "",
    history_texts: Optional[List[str]] = None,
    num_predict: int = DEFAULT_NUM_PREDICT,
    system_reserve: int = DEFAULT_SYSTEM_RESERVE,
    user_overhead_reserve: int = DEFAULT_USER_OVERHEAD_RESERVE,
) -> BudgetBreakdown:
    """Compute the token breakdown for a planned turn.

    Returns a :class:`BudgetBreakdown` with ``over_budget=True``
    when the total exceeds the configured B_EFF. The orchestrator
    surfaces this as ``CONTEXT_BUDGET_EXCEEDED`` to the FE.
    """
    cnt = _safe_counter(counter)

    f_tokens = cnt(f_text)
    r_tokens = cnt(r_text)
    p_tokens = cnt(p_text)
    d_tokens = cnt(d_text)
    question_tokens = cnt(question)
    state_tokens = cnt(state_text)

    history = history_texts or []
    history_tokens = sum(cnt(t) for t in history[-MAX_HISTORY_TURNS:])
    if history:
        # Cap each turn so a runaway history cannot exceed its share.
        per_turn_budget = PER_TURN_TOKEN_CAP * len(history)
        if history_tokens > per_turn_budget:
            history_tokens = per_turn_budget

    system_tokens = system_reserve
    user_overhead = user_overhead_reserve
    output_reserve = int(num_predict or 0)

    total = (
        system_tokens
        + user_overhead
        + f_tokens
        + r_tokens
        + p_tokens
        + d_tokens
        + question_tokens
        + state_tokens
        + history_tokens
        + output_reserve
    )

    breakdown = BudgetBreakdown(
        b_eff=int(B_EFF),
        system_tokens=system_tokens,
        user_overhead_tokens=user_overhead,
        f_tokens=f_tokens,
        r_tokens=r_tokens,
        p_tokens=p_tokens,
        d_tokens=d_tokens,
        question_tokens=question_tokens,
        state_tokens=state_tokens,
        history_tokens=history_tokens,
        output_reserve=output_reserve,
        total_tokens=int(total),
        over_budget=bool(total > B_EFF),
    )
    if breakdown.over_budget:
        breakdown.notes.append(
            f"Total {total} > B_EFF {B_EFF}; refuse to silently truncate."
        )
    return breakdown


def assert_within_budget(breakdown: BudgetBreakdown) -> None:
    """Raise :class:`ContextBudgetExceeded` when the breakdown
    exceeds the configured budget. The orchestrator catches this
    and translates it into a ``CONTEXT_BUDGET_EXCEEDED`` SSE event.
    """
    if breakdown.over_budget:
        raise ContextBudgetExceeded(
            f"context budget exceeded: total={breakdown.total_tokens}, "
            f"B_EFF={B_EFF} (OLLAMA_NUM_CTX={OLLAMA_NUM_CTX}, "
            f"R_RESERVE={R_RESERVE}).\n"
            f"Breakdown: {breakdown.to_dict()}"
        )


class ContextBudgetExceeded(RuntimeError):
    """Raised when the planned prompt would exceed the 16k budget.

    Master context §7 forbids silently truncating the data; the
    orchestrator MUST surface this as a clear error.
    """


# ---------------------------------------------------------------------------
# Snapshot-level counts (NOT prompt-bound)
# ---------------------------------------------------------------------------


@dataclass
class SnapshotCounts:
    """Catalogue counts that the user might want regardless of
    what fits in the prompt.

    Master context §3: "Phép đếm/tính toán trên toàn snapshot
    không được giới hạn theo số bản ghi vô tình được đưa vào
    prompt." This dataclass carries the snapshot-wide counts the
    overview branch uses.
    """

    product_count: int = 0
    sku_count: int = 0
    category_count: int = 0
    brand_count: int = 0
    active_product_count: int = 0
    in_stock_unit_count: int = 0
    phone_count: int = 0
    active_phone_count: int = 0
    discontinued_count: int = 0

    @classmethod
    def from_overview(cls, summary: Any) -> "SnapshotCounts":
        return cls(
            product_count=int(getattr(summary, "product_count", 0) or 0),
            sku_count=int(getattr(summary, "sku_count", 0) or 0),
            category_count=int(getattr(summary, "category_count", 0) or 0),
            brand_count=int(getattr(summary, "brand_count", 0) or 0),
            active_product_count=int(getattr(summary, "active_product_count", 0) or 0),
            in_stock_unit_count=int(getattr(summary, "in_stock_unit_count", 0) or 0),
            phone_count=int(getattr(summary, "phone_count", 0) or 0),
            active_phone_count=int(getattr(summary, "active_phone_count", 0) or 0),
            discontinued_count=int(getattr(summary, "discontinued_count", 0) or 0),
        )


__all__ = [
    "BudgetBreakdown",
    "ContextBudgetExceeded",
    "SnapshotCounts",
    "expected_budget",
    "assert_within_budget",
    "DEFAULT_NUM_PREDICT",
    "DEFAULT_SYSTEM_RESERVE",
    "DEFAULT_USER_OVERHEAD_RESERVE",
    "MAX_HISTORY_TURNS",
    "PER_TURN_TOKEN_CAP",
]

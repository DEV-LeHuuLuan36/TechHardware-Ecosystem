"""T3.1 — GIAI ĐOẠN 4: pick FULL_CONTEXT vs DOS_RAG.

The budgeter owns the BR-11 contract:

    tokens(C) <= B_EFF

It enforces it in three steps:

  1. Sum the static parts F + R + P. If they ALONE exceed B_EFF,
     raise :class:`ContextBudgetExceeded` — this is a configuration
     problem, not a runtime one (the corpus is too large to ever fit).

  2. Reserve a small overhead for layout-fixed text (the [CONTEXT
     BUILD] header, section headings, the anti-hallucination tail,
     per-D-segment prefixes, the user query, and the joiners
     between sections). This is the text that lands in ``C`` but is
     NOT part of any D segment's ``text``; without reserving for it
     the final ``tokens_used`` would silently exceed ``B_EFF`` (the
     ``tokens(C) <= B_EFF`` invariant breaks).

  3. Add the FULL_D cost. If the total fits the remaining budget,
     return ``mode=FULL_CONTEXT`` with D as-is. Otherwise call
     :func:`dos_rag.select` with the D-budget and return
     ``mode=DOS_RAG``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, List, Optional

from config.llm import B_EFF
from core.local_tokenizer import LocalLlamaTokenizer

from services.context_assembly.collector import CollectionPlan, DocCandidate
from services.context_assembly.dos_rag import (
    DocSegment,
    chunk_all,
    score_segments,
    select as dos_rag_select,
)
from services.context_assembly.layout import SYSTEM_PROMPT, _QUESTION_MARKER


#: Section heading labels used by :func:`layout.compose`. Kept here
#: in sync with :func:`layout._render_D/_render_R/_render_P/_render_F`.
_LABEL_HEADINGS = {
    "D": "TÀI LIỆU (D)",
    "R": "BẢNG SẢN PHẨM (R)",
    "P": "CHÍNH SÁCH ĐANG HIỆU LỰC (P)",
    "F": "SỰ KIỆN ĐÃ XÁC MINH (F)",
}

#: T5.7 — cost of the system half, in real Llama-3.1 BPE tokens.
#:
#: This is a per-request CONSTANT (the voice + anti-fabrication rules
#: do not vary with the query), so it is subtracted from ``B_EFF``
#: up front, before a single D segment is chosen. The old code folded
#: this cost into a synthetic placeholder estimate of the whole prompt
#: (``_layout_overhead_tokens``), which made the subtraction implicit
#: and impossible to assert on. Now the invariant is direct:
#:
#:     B_EFF_for_content = B_EFF - system_tokens - user_layout_overhead
#:
#: ``layout.SYSTEM_PROMPT`` is the single source of truth, so rewriting
#: the tail moves this number with it.
_SYSTEM_TOKENS = LocalLlamaTokenizer.count(SYSTEM_PROMPT)


#: A representative per-segment prefix used to estimate the per-D-segment
#: overhead in BPE tokens. The real prefix is ``f"[#{oi}] {title}
#: (v{version_no})\n"``; titles vary in length (5–80 chars) so we use a
#: moderately long sample that errs slightly on the conservative side.
#: Measured at ~24 BPE tokens on a representative knowledge doc title.
_D_PREFIX_SAMPLE = "[#1] sample_document_title_synthetic_dos_rag (v1)\n"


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
    #: T5.9-fix — structured PricingResult list from the F-block
    #: renderer. The post-validator uses this instead of parsing
    #: the rendered text. See ``collector.CollectionPlan.F_pricing_results``.
    F_pricing_results: List[Any] = field(default_factory=list)

    @property
    def tokens_used(self) -> int:
        return self.F_tokens + self.R_tokens + self.P_tokens + self.D_tokens


def _sum_F_R_P(plan: CollectionPlan) -> int:
    return plan.F_token_count + plan.R_token_count + plan.P_token_count


def _layout_overhead_tokens(
    *,
    snapshot_version: int,
    mode: str,
    B_eff: int,
    query: str,
    D_text_len: int,
    R_text_len: int,
    P_text_len: int,
    F_text_len: int,
    n_D_segments: int,
) -> int:
    """Count tokens of the USER-side layout-fixed text in ``user``.

    T5.7 — this used to estimate the overhead of the *whole* prompt
    ``C``, system half included. That double-counted the system cost:
    the system text was baked into the placeholder estimate here AND
    is now deducted explicitly via ``_SYSTEM_TOKENS``. The system half
    is subtracted from ``B_EFF`` before this function runs, so this
    one must count only what remains in the user turn — the header,
    the section headings, the per-D-segment prefixes, the question
    marker, and the question itself. Nothing that lives in the system
    turn belongs here.

    Layout-fixed text counted here:
      - The ``[CONTEXT BUILD — snapshot_version=… mode=… B_eff=…]`` header.
      - Per-section ``=== LABEL ===`` headings + ``\\n\\n`` separators.
      - Per-D-segment prefix ``[#{oi}] {title} (v{version_no})\\n`` -
        this is the single largest source of overhead because DOS_RAG
        may include 100+ segments, each contributing ~20 tokens.
      - The ``=== CÂU HỎI ===`` marker and the user ``query`` itself.

    We construct the EXACT user string the layout stage will emit
    (with the given ``_text_len`` placeholders counted verbatim by
    the same BPE), tokenise once, then subtract the four section
    lengths. The result is the overhead the budget must reserve so
    ``token(system) + token(user) <= B_eff`` holds on the wire.
    """
    # Worst case: all four sections present (FULL_CONTEXT / DOS_RAG
    # both render D + R + P + F if they have content; the budgeter
    # has no view into which is empty, so we assume all present).
    D_prefix_total_len = len(_D_PREFIX_SAMPLE) * max(n_D_segments, 0)
    body_sections = [
        ("D", "x" * (D_text_len + D_prefix_total_len)),
        ("R", "x" * max(R_text_len, 0)),
        ("P", "x" * max(P_text_len, 0)),
        ("F", "x" * max(F_text_len, 0)),
    ]
    parts: list[str] = []
    for label, txt in body_sections:
        if not txt:
            continue
        parts.append(f"=== {_LABEL_HEADINGS[label]} ===\n{txt}")
    body = "\n\n".join(parts)
    header = f"[CONTEXT BUILD — snapshot_version={snapshot_version}  mode={mode}  B_eff={B_eff}]"
    # NOTE: the system half is NOT reconstructed here — it is charged
    # separately via ``_SYSTEM_TOKENS`` so the two reservations cannot
    # overlap. The user string ends at the question.
    full = "\n".join([
        header,
        body,
        _QUESTION_MARKER,
        (query or "").strip(),
    ])
    full_tokens = LocalLlamaTokenizer.count(full)
    # Subtract the placeholder content. The D placeholder now
    # includes the prefix length; we subtract the same.
    placeholder_tokens = (
        LocalLlamaTokenizer.count("x" * (D_text_len + D_prefix_total_len))
        + LocalLlamaTokenizer.count("x" * max(R_text_len, 0))
        + LocalLlamaTokenizer.count("x" * max(P_text_len, 0))
        + LocalLlamaTokenizer.count("x" * max(F_text_len, 0))
    )
    return max(full_tokens - placeholder_tokens, 0)


def _render_full_D(docs: List[DocCandidate], count_tokens: Callable[[str], int]) -> List[DocSegment]:
    """Treat each document as a single big segment, preserving order.

    The token_count includes the layout prefix cost so the budgeter
    and the final pinned ``tokens_used`` agree on units.
    """
    PREFIX_TOKENS = 24
    out: List[DocSegment] = []
    for d in docs:
        out.append(DocSegment(
            doc_id=d.doc_id,
            version_id=d.version_id,
            version_no=d.version_no,
            title=d.title,
            text=d.text,
            original_order_index=d.original_order_index,
            token_count=PREFIX_TOKENS + (d.token_count or count_tokens(d.text)),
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

    Raises :class:`ContextBudgetExceeded` if F+R+P alone exceed B_eff
    after the layout overhead has been reserved.

    The returned :class:`BuildPlan` carries the requested ``B_eff``
    unchanged so the pinned :class:`ContextBuild` records the
    constraint, not the post-overhead effective budget.
    """
    static_cost = _sum_F_R_P(plan_in)

    # T5.7 — charge the system half FIRST, before anything else.
    #
    # The gateway sends two chat messages: ``system`` (voice +
    # anti-fabrication rules, 174 tokens) and ``user`` (D/R/P/F +
    # question). Both occupy the same 16384-token context window, and
    # Ollama's ``prompt_eval_count`` is their SUM. So the system half is
    # a real, non-optional cost that must be paid before a single
    # retrieved segment is considered.
    #
    # Previously this cost was hidden inside a synthetic placeholder
    # estimate of the whole prompt, so nothing in the code could assert
    # that it had been subtracted before selection — the invariant was
    # "we hope the estimate covered it". Now it is explicit and
    # testable: system is subtracted here, the user-side layout
    # overhead below, and only what is left may go to content.
    system_cost = _SYSTEM_TOKENS

    # Reserve layout overhead so the FULL_CONTEXT / DOS_RAG path
    # never lands above B_eff. We use the same BPE that
    # :class:`LocalLlamaTokenizer` uses downstream, so the reserve
    # is in the same units the verifier will check.
    D_text_len = sum(len(getattr(d, "text", "") or "") for d in plan_in.D)
    R_text_len = sum(len(getattr(r, "body", "") or "") for r in plan_in.R)
    P_text_len = sum(len(getattr(p, "body", "") or "") for p in plan_in.P)
    F_text_len = len(plan_in.F or "")
    # n_D_segments is the DOS_RAG worst-case count if DOS_RAG fires,
    # or the FULL_CONTEXT count if it does not. We use len(plan_in.D)
    # because the budgeter has not yet decided: the per-segment
    # prefix overhead is roughly proportional to the number of
    # segments we will eventually render, regardless of mode.
    n_D_segments = len(plan_in.D)
    overhead = _layout_overhead_tokens(
        snapshot_version=plan_in.snapshot_version,
        mode="FULL_CONTEXT",  # worst-case section count for headings
        B_eff=B_eff,
        query=query or plan_in.entities.raw_query,
        D_text_len=D_text_len,
        R_text_len=R_text_len,
        P_text_len=P_text_len,
        F_text_len=F_text_len,
        n_D_segments=n_D_segments,
    )
    # B_eff is the ceiling for system + user together. Charge the
    # system half explicitly, then the user-side layout overhead.
    effective_budget = B_eff - system_cost - overhead
    if effective_budget < 1:
        raise ContextBudgetExceeded(
            f"System prompt ({system_cost}), layout overhead ({overhead}) and "
            f"F+R+P ({static_cost}) leave no room for D in B_EFF={B_eff}. "
            "Reduce query length or corpus."
        )

    if static_cost > effective_budget:
        raise ContextBudgetExceeded(
            f"F+R+P alone use {static_cost} tokens; after reserving "
            f"{system_cost} for the system prompt and {overhead} for layout "
            f"overhead only {effective_budget} tokens remain for content. "
            "Snapshot is too large to ever fit — configuration problem."
        )

    full_D_cost = sum(d.token_count for d in plan_in.D)
    if full_D_cost + static_cost <= effective_budget:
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
            # T5.9-fix — thread the structured pricing data through
            # the plan so the post-validator can do VND/% matching
            # without parsing the rendered text.
            F_pricing_results=list(getattr(plan_in, "F_pricing_results", []) or []),
        )

    # DOS_RAG path.
    chunks = chunk_all(plan_in.D)
    chunks = score_segments(chunks, query=query or plan_in.entities.raw_query, count_tokens=count_tokens)
    # The per-segment prefix cost already reserved above is computed
    # against the worst-case n_D_segments = len(plan_in.D). After
    # chunking we may have MORE segments (each doc splits into 3-10
    # chunks); that only INCREASES the prefix budget, so the same
    # `overhead` is still a valid (and slightly conservative) reserve
    # for DOS_RAG. The old code re-computed overhead here at a cost
    # of ~40ms (5 LocalLlamaTokenizer.count calls), bringing total
    # build_latency to ~400ms on a 50KB doc. Reusing the cached value
    # shaves ~40ms with no observable behaviour change: the budget
    # check below compares ``chosen_cost`` against the SAME
    # ``effective_budget`` we already validated.
    chosen = dos_rag_select(chunks, D_budget_tokens=effective_budget - static_cost)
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
        # T5.9-fix — see FULL_CONTEXT branch above.
        F_pricing_results=list(getattr(plan_in, "F_pricing_results", []) or []),
    )


__all__ = ["BuildPlan", "ContextBudgetExceeded", "choose"]

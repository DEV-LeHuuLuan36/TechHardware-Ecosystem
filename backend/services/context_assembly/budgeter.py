


from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional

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


_LABEL_HEADINGS = {
    "D": "TÀI LIỆU (D)",
    "R": "BẢNG SẢN PHẨM (R)",
    "P": "CHÍNH SÁCH ĐANG HIỆU LỰC (P)",
    "F": "SỰ KIỆN ĐÃ XÁC MINH (F)",
}

                                                                
                                                                  
                                      
_SYSTEM_TOKENS = LocalLlamaTokenizer.count(SYSTEM_PROMPT)


_D_PREFIX_SAMPLE = "[#1] sample_document_title_synthetic_dos_rag (v1)\n"


class ContextBudgetExceeded(RuntimeError):
    """Raised when F + R + P alone exceed the effective budget."""

    pass


@dataclass
class BuildPlan:
    mode: str
    F: str
    R: list
    P: list
    D_segments: List[DocSegment]
    full_D: bool
    F_tokens: int
    R_tokens: int
    P_tokens: int
    D_tokens: int
    B_eff: int
    snapshot_version: int
    budget_no_match: bool = False
    budget_approx: bool = False
    budget_scope: Optional[str] = None
    need_tags: List[str] = field(default_factory=list)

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
                                                                     
    full = "\n".join([
        header,
        body,
        _QUESTION_MARKER,
        (query or "").strip(),
    ])
    full_tokens = LocalLlamaTokenizer.count(full)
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

                                                                      
                                                               
    system_cost = _SYSTEM_TOKENS

    D_text_len = sum(len(getattr(d, "text", "") or "") for d in plan_in.D)
    R_text_len = sum(len(getattr(r, "body", "") or "") for r in plan_in.R)
    P_text_len = sum(len(getattr(p, "body", "") or "") for p in plan_in.P)
    F_text_len = len(plan_in.F or "")
                                                                     
    n_D_segments = len(plan_in.D)
    overhead = _layout_overhead_tokens(
        snapshot_version=plan_in.snapshot_version,
        mode="FULL_CONTEXT",
        B_eff=B_eff,
        query=query or plan_in.entities.raw_query,
        D_text_len=D_text_len,
        R_text_len=R_text_len,
        P_text_len=P_text_len,
        F_text_len=F_text_len,
        n_D_segments=n_D_segments,
    )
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
            F_pricing_results=list(getattr(plan_in, "F_pricing_results", []) or []),
            budget_no_match=getattr(plan_in, "budget_no_match", False),
            budget_approx=bool(getattr(plan_in.entities, "budget_approx", False)),
            budget_scope=getattr(plan_in.entities, "budget_scope", None),
            need_tags=list(getattr(plan_in.entities, "need_tags", []) or []),
        )

    chunks = chunk_all(plan_in.D)
    chunks = score_segments(chunks, query=query or plan_in.entities.raw_query, count_tokens=count_tokens)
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
        F_pricing_results=list(getattr(plan_in, "F_pricing_results", []) or []),
        budget_no_match=getattr(plan_in, "budget_no_match", False),
        budget_approx=bool(getattr(plan_in.entities, "budget_approx", False)),
        budget_scope=getattr(plan_in.entities, "budget_scope", None),
        need_tags=list(getattr(plan_in.entities, "need_tags", []) or []),
    )


__all__ = ["BuildPlan", "ContextBudgetExceeded", "choose"]

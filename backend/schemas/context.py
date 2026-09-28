"""T3.1 — Pydantic schemas for the Context Assembly API surface.

These shapes are the public contract for ``/context/preview`` and
any future endpoint that exposes CAA output. The internal
``build_context`` orchestrator returns the same dataclasses; the
HTTP layer only marshals to these models.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, Field


#: Valid modes for a ContextBuild. ``NO_DATA`` is set when the extractor
#: returns an empty Entities object (BR-08) — CAA MUST NOT call the LLM
#: in that case.
ContextMode = Literal["FULL_CONTEXT", "DOS_RAG", "NO_DATA"]


class ContextSegmentMeta(BaseModel):
    """One included segment in the built context."""

    source_type: Literal["doc", "product", "policy", "fact"]
    source_id: str
    version_no: Optional[int] = Field(
        default=None,
        description=(
            "Version of the source. Mandatory (non-null) for source_type "
            "in {'doc','policy'}. Null is acceptable for 'product' "
            "since products don't carry a version_no."
        ),
    )
    original_order_index: int = Field(
        ...,
        ge=0,
        description="Position the segment occupies in the final prompt layout.",
    )
    token_count: int = Field(..., ge=0)
    bm25_score: Optional[float] = Field(
        default=None,
        description="Relevance score (DOS_RAG only). Null for FULL_CONTEXT / NO_DATA.",
    )
    title: Optional[str] = None


class ContextBuildResponse(BaseModel):
    id: str
    snapshot_version: int
    mode: ContextMode
    token_budget: int
    tokens_used: int
    segments: List[ContextSegmentMeta]
    build_latency_ms: int
    created_at: datetime
    query: str
    F_size: int
    R_size: int
    P_size: int
    D_size: int
    #: The full prompt string assembled by the Layout stage.
    C: str = Field(
        ...,
        description="Final context string in §7.3.2 order (D R P F q).",
    )
    #: T5.7 — the system half, exactly as delivered to the LLM.
    #:
    #: Empty/absent for builds written before T5.7 and for NO_DATA
    #: stubs (which never compose a rules block), so clients must
    #: treat ``None`` as "not recorded" rather than "no rules".
    system_prompt: Optional[str] = Field(
        default=None,
        description="System message: voice + anti-fabrication rules.",
    )
    #: T5.7 — the user half, exactly as delivered to the LLM: the
    #: retrieved data (D/R/P/F) followed by the question.
    user_prompt: Optional[str] = Field(
        default=None,
        description="User message: retrieved data (D/R/P/F) + question.",
    )
    #: T5.7 — per-half token counts. ``tokens_used`` is their sum,
    #: which is what Ollama reports as ``prompt_eval_count``.
    system_tokens: int = Field(default=0, ge=0)
    user_tokens: int = Field(default=0, ge=0)


class ContextPreviewRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=4000)
    mode: Optional[ContextMode] = Field(
        default=None,
        description=(
            "Optional override. When omitted CAA picks FULL_CONTEXT "
            "or DOS_RAG automatically based on token budget. NO_DATA is "
            "always emitted by CAA when the extractor returns no entities."
        ),
    )
    qty: int = Field(default=1, ge=1, le=10_000)
    product_keywords: Optional[List[str]] = Field(
        default=None,
        description=(
            "Optional pre-filter hint: when set, only products whose "
            "name/brand/model_family matches one of these tokens are "
            "included in R. Useful for the UI 'product chips' UX."
        ),
    )

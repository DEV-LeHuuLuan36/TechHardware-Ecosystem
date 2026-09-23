"""T5.1 — Schemas for conversation history and trace endpoints.

Defines the HTTP contract for:

  GET  /api/v1/conversations                 UC-L01  (list, RBAC-filtered)
  GET  /api/v1/conversations/{message_id}  UC-L01  (detail of one "conversation")
  GET  /api/v1/messages/{id}/trace          UC-L02  (BR-10 trace)

Design decisions (PHAN_TICH_THIET_KE_v2.md §6.2):
  - No "conversation" entity is created — every assistant message is
    independent. The list endpoint returns individual message rows
    sorted by ``created_at`` descending, grouped by the FE as sessions.
  - Trace endpoint is at ``/messages/{id}/trace`` (not
    ``/conversations/{id}/trace``) because tracing is per-message:
    one conversation has N user+assistant message pairs, each with its
    own context_build.
  - Only SALES_MANAGER and SYSTEM_ADMIN can call the trace endpoint;
    Sales Staff can view their own history but not the provenance
    trail of other users' answers.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict, Field


# ---------------------------------------------------------------------------
# Shared sub-models
# ---------------------------------------------------------------------------

class MessageSummary(BaseModel):
    """One message row in a conversation / history list item."""
    model_config = ConfigDict(populate_by_name=True)

    message_id: str = Field(..., min_length=1)
    role: str  # "user" | "assistant"
    query: Optional[str] = None      # null for assistant rows
    content: Optional[str] = None    # null for user rows
    outcome: Optional[str] = None    # "OK" | "NO_DATA" | "FALLBACK" | "CORRECTED"
    snapshot_version: Optional[int] = None
    created_at: Optional[datetime] = None
    has_citations: bool = False      # True when citations list is non-empty

    feedback_rating: Optional[str] = None  # "up" | "down" | null


class TracePolicySnapshot(BaseModel):
    """One DiscountPolicy snapshot entry from ``context_builds.policy_snapshots``."""
    policy_id: str
    version_no: int
    title: str
    approved_at: Optional[str] = None   # ISO datetime string
    tiers: List[dict[str, Any]] = Field(default_factory=list)


class TraceCitation(BaseModel):
    """One citation from the message's context_build segments."""
    source_type: str   # "document" | "product" | "policy" | "fact"
    source_id: str
    version_no: Optional[int] = None
    title: Optional[str] = None
    snippet: Optional[str] = None
    token_count: Optional[int] = None


# ---------------------------------------------------------------------------
# GET  /api/v1/conversations  (UC-L01)
# ---------------------------------------------------------------------------

class MessageListItem(BaseModel):
    """One assistant message row for the history list.

    Mirrors the ``messages`` collection document shape with fields
    renamed for the FE (``id`` → ``message_id``).
    """
    model_config = ConfigDict(populate_by_name=True)

    message_id: str = Field(..., min_length=1)
    user_id: str
    username: str
    user_role: str
    query: Optional[str] = None          # the user's question text
    content: Optional[str] = None        # the assistant's answer text
    outcome: Optional[str] = None
    mode: Optional[str] = None           # "FULL_CONTEXT" | "DOS_RAG" | "FALLBACK"
    snapshot_version: Optional[int] = None
    latency_ms: Optional[int] = None
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    ttft_ms: Optional[int] = None
    has_citations: bool = False
    has_feedback: bool = False
    feedback_rating: Optional[str] = None
    created_at: Optional[datetime] = None


class MessageListResponse(BaseModel):
    """Response for GET /conversations."""
    items: List[MessageListItem] = Field(default_factory=list)
    total: int = 0


# ---------------------------------------------------------------------------
# GET  /api/v1/messages/{id}/trace  (UC-L02)
# ---------------------------------------------------------------------------

class TraceResponse(BaseModel):
    """Full provenance trail for one assistant message.

    Returns the ``context_build`` data alongside the message metadata
    so the FE can display what data the model saw when it answered.

    RBAC: SALES_MANAGER or SYSTEM_ADMIN only (UC-L02).
    """
    model_config = ConfigDict(populate_by_name=True)

    # --- message identity ---
    message_id: str
    conversation_id: Optional[str] = None
    user_id: str
    username: str
    query: Optional[str] = None
    content: Optional[str] = None
    outcome: Optional[str] = None

    # --- context build identity (BR-10 contract) ---
    context_build_id: Optional[str] = None
    snapshot_version: int = 0
    snapshot_built_at: Optional[str] = None   # ISO datetime string

    # --- included doc versions ---
    included_doc_versions: List[dict[str, Any]] = Field(default_factory=list)

    # --- included policy versions (BR-10) ---
    included_policy_versions: List[TracePolicySnapshot] = Field(default_factory=list)

    # --- product data hash ---
    product_data_hash: Optional[str] = None

    # --- build mode and budget ---
    mode: Optional[str] = None
    token_budget: Optional[int] = None
    tokens_used: Optional[int] = None

    # --- latency breakdown ---
    build_latency_ms: Optional[int] = None
    llm_latency_ms: Optional[int] = None

    # --- token usage ---
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None

    # --- outcome and citations ---
    citations: List[TraceCitation] = Field(default_factory=list)

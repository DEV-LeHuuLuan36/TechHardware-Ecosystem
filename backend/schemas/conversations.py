


from __future__ import annotations

from datetime import datetime
from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict, Field



class MessageSummary(BaseModel):
    """One message row in a conversation / history list item."""
    model_config = ConfigDict(populate_by_name=True)

    message_id: str = Field(..., min_length=1)
    role: str
    query: Optional[str] = None
    content: Optional[str] = None
    outcome: Optional[str] = None
    snapshot_version: Optional[int] = None
    created_at: Optional[datetime] = None
    has_citations: bool = False

    feedback_rating: Optional[str] = None


class TracePolicySnapshot(BaseModel):
    """One DiscountPolicy snapshot entry from ``context_builds.policy_snapshots``."""
    policy_id: str
    version_no: int
    title: str
    approved_at: Optional[str] = None
    tiers: List[dict[str, Any]] = Field(default_factory=list)


class TraceCitation(BaseModel):
    """One citation from the message's context_build segments."""
    source_type: str
    source_id: str
    version_no: Optional[int] = None
    title: Optional[str] = None
    snippet: Optional[str] = None
    token_count: Optional[int] = None


                                      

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
    query: Optional[str] = None
    content: Optional[str] = None
    outcome: Optional[str] = None
    mode: Optional[str] = None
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



class ConversationTurn(BaseModel):
    """One replayable turn of a conversation, oldest first."""

    message_id: Optional[str] = None
    role: str
    text: str = ""
    outcome: Optional[str] = None
    mode: Optional[str] = None
    snapshot_version: Optional[int] = None
    citations: List[dict[str, Any]] = Field(default_factory=list)
    feedback_rating: Optional[str] = None
    created_at: Optional[datetime] = None
    draft_id: Optional[str] = None
    draft_kind: Optional[str] = None
    draft_tone: Optional[str] = None
    draft_generated: str = ""
    stream_conflict: Optional[str] = None
    verified_alternative: Optional[str] = None


class ConversationStatePayload(BaseModel):
    """The per-conversation pointers the FE needs to continue a chat."""

    active_product_id: Optional[str] = None
    active_product_name: Optional[str] = None
    confirmed_storage: Optional[str] = None
    confirmed_color: Optional[str] = None
    confirmed_variant_sku: Optional[str] = None
    confirmed_qty: Optional[int] = None
    pending_clarification: Optional[str] = None
    pending_clarification_id: Optional[str] = None
    pending_reason: Optional[str] = None
    pending_intent: Optional[str] = None
    last_turn_kind: Optional[str] = None
    candidate_variants: List[dict[str, Any]] = Field(default_factory=list)


class ConversationRestoreResponse(BaseModel):
    """Everything the FE needs to reopen one conversation."""

    conversation_id: str
    turns: List[ConversationTurn] = Field(default_factory=list)
    state: ConversationStatePayload = Field(
        default_factory=ConversationStatePayload
    )


                                            

class TraceResponse(BaseModel):
    """Full provenance trail for one assistant message."""

    model_config = ConfigDict(populate_by_name=True)

    message_id: str
    conversation_id: Optional[str] = None
    user_id: str
    username: str
    query: Optional[str] = None
    content: Optional[str] = None
    outcome: Optional[str] = None

                                                     
    context_build_id: Optional[str] = None
    snapshot_version: int = 0
    snapshot_built_at: Optional[str] = None

    included_doc_versions: List[dict[str, Any]] = Field(default_factory=list)

                                              
    included_policy_versions: List[TracePolicySnapshot] = Field(default_factory=list)

    product_data_hash: Optional[str] = None

    mode: Optional[str] = None
    token_budget: Optional[int] = None
    tokens_used: Optional[int] = None

    build_latency_ms: Optional[int] = None
    llm_latency_ms: Optional[int] = None

    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None

    citations: List[TraceCitation] = Field(default_factory=list)

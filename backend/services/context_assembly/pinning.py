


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
                                                             
    #:
                                                                     
    #: the system message and ``user_prompt`` as the user message, and
    #: Ollama counts their SUM (``prompt_eval_count``). Storing both
    #: makes the stored record match the wire, so the transparency
    #: tool shows what was really sent instead of a joined blob that
    #: never existed on the wire.
    #:
                                                                    
                                                 
    system_prompt: str = ""
    user_prompt: str = ""
    system_tokens: int = 0
    user_tokens: int = 0
                                                                
    #: rows that were rendered into the P-block. Stored alongside
    #: ``segments`` so the trace endpoint can answer "what tier did
    #: the model see?" without re-reading ``discount_policies``.
    policy_snapshots: List[Dict[str, Any]] = field(default_factory=list)
                                                                
                                                               
    #: uses these for VND/% matching so a format change in the
    #: F-block text cannot silently disable the guard. Stored as
    #: plain dicts so they survive MongoDB round-trips.
    F_pricing_results: List[Dict[str, Any]] = field(default_factory=list)
    budget_no_match: bool = False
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
            "budget_no_match": bool(self.budget_no_match),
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
    budget_no_match: bool = False,
) -> ContextBuild:
    """Construct a ContextBuild in memory without writing to the DB."""

    # ``tokens_used`` is the sum of tokens on the wire,
    # not a tokenisation of the joiner string ``C``.
    #
    # Old behaviour: ``tokens_used = count(C)``. That was an
                                                                    
    # the joiner text between the system half and the user half,
    # which the gateway never sends. The difference was within
                                                              
                                                         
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
        budget_no_match=bool(budget_no_match),
    )


__all__ = ["ContextBuild", "build_metadata", "persist"]

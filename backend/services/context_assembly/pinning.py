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
) -> ContextBuild:
    """Construct a ContextBuild in memory (no DB write).

    Used by the orchestrator which then calls :func:`persist` once.
    """
    return ContextBuild(
        snapshot_version=int(snapshot_version),
        mode=mode,
        token_budget=int(B_eff),
        tokens_used=int(C_tokens),
        segments=list(segments),
        build_latency_ms=int(build_latency_ms),
        query=query,
        C=C,
        F_size=int(F_size),
        R_size=int(R_size),
        P_size=int(P_size),
        D_size=int(D_size),
    )


__all__ = ["ContextBuild", "build_metadata", "persist"]

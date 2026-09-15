"""T3.1 — HTTP entry points for the Context Assembly Algorithm.

POST /api/v1/context/preview
    Authenticated. Runs CAA against the current Knowledge Snapshot
    and returns the full prompt + trace metadata. Used by T4.1 to
    render a "what will the AI see?" preview, and by tests as the
    end-to-end HTTP entry point.

GET /api/v1/context/builds/recent
    Authenticated. Lists the most recent ``context_builds`` rows —
    debug helper for ops.

GET /api/v1/context/budget
    Authenticated. Returns the resolved B_EFF / R_RESERVE /
    OLLAMA_NUM_CTX triple from ``config.llm``.
"""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status

from config.llm import describe_budget
from core.security import get_current_user
from repositories.context_builds import context_build_repo
from schemas.context import (
    ContextBuildResponse,
    ContextPreviewRequest,
    ContextSegmentMeta,
)
from services.context_assembly import ContextBuildOptions, build_context
from services.context_assembly.orchestrator import (
    ContextBudgetExceeded,
    SnapshotNotBuilt,
)

router = APIRouter(prefix="/context", tags=["context"])


def _build_to_response(row: dict) -> ContextBuildResponse:
    return ContextBuildResponse(
        id=str(row.get("id") or row.get("_id") or ""),
        snapshot_version=int(row.get("snapshot_version") or 0),
        mode=row.get("mode") or "NO_DATA",
        token_budget=int(row.get("token_budget") or 0),
        tokens_used=int(row.get("tokens_used") or 0),
        segments=[
            ContextSegmentMeta(
                source_type=s.get("source_type"),
                source_id=s.get("source_id"),
                version_no=s.get("version_no"),
                original_order_index=int(s.get("original_order_index") or 0),
                token_count=int(s.get("token_count") or 0),
                bm25_score=s.get("bm25_score"),
                title=s.get("title"),
            )
            for s in (row.get("segments") or [])
        ],
        build_latency_ms=int(row.get("build_latency_ms") or 0),
        created_at=row.get("created_at"),
        query=row.get("query") or "",
        F_size=int(row.get("F_size") or 0),
        R_size=int(row.get("R_size") or 0),
        P_size=int(row.get("P_size") or 0),
        D_size=int(row.get("D_size") or 0),
        C=row.get("C") or "",
    )


@router.post("/preview", response_model=ContextBuildResponse)
async def preview_context(
    payload: ContextPreviewRequest,
    user: dict = Depends(get_current_user),
) -> ContextBuildResponse:
    """Build a context for a query and return it.

    - 200 with ``mode=NO_DATA`` when nothing matches the query (BR-08).
    - 200 with ``mode=FULL_CONTEXT`` or ``DOS_RAG`` on the happy path.
    - 500 if F+R+P alone exceed ``B_EFF`` (configuration error, BR-11).
    - 503 if no Knowledge Snapshot exists yet.
    """
    try:
        build = await build_context(
            ContextBuildOptions(
                query=payload.query,
                qty=payload.qty,
                product_keywords=payload.product_keywords,
            )
        )
    except SnapshotNotBuilt as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        )
    except ContextBudgetExceeded as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"context budget exceeded: {exc}",
        )

    # NO_DATA builds are NOT persisted (orchestrator skips), so build.id
    # is None — synthesise a transient id for the response.
    row = {
        "id": build.id or "no_data",
        "snapshot_version": build.snapshot_version,
        "mode": build.mode,
        "token_budget": build.token_budget,
        "tokens_used": build.tokens_used,
        "segments": [s.__dict__ for s in build.segments],
        "build_latency_ms": build.build_latency_ms,
        "created_at": build.created_at,
        "query": build.query,
        "F_size": build.F_size,
        "R_size": build.R_size,
        "P_size": build.P_size,
        "D_size": build.D_size,
        "C": build.C,
    }
    return _build_to_response(row)


@router.get("/builds/recent", response_model=List[ContextBuildResponse])
async def list_recent_builds(
    limit: int = 20,
    user: dict = Depends(get_current_user),
) -> List[ContextBuildResponse]:
    rows = await context_build_repo.list_recent(limit=min(limit, 200))
    return [_build_to_response(r) for r in rows]


@router.get("/budget")
async def get_budget(user: dict = Depends(get_current_user)) -> dict:
    """Return the resolved CAA budget constants (debug)."""
    return describe_budget()

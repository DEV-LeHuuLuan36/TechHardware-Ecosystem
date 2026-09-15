"""T3.1 — Package facade for the Context Assembly Algorithm.

Public entry point: :func:`build_context`. Returns a fully-laid-out
context string ``C`` plus a :class:`ContextBuild` trace record, and
persists one ``context_builds`` row to MongoDB for audit.

The package is import-only — no FastAPI dependency, no MongoDB driver
at import time. The orchestrator pulls the database handle lazily so
``build_context`` can be unit-tested with stubs.

Sub-modules (one per CAA stage):
    extractor    — GIAI ĐOẠN 1
    collector    — GIAI ĐOẠN 3
    budgeter     — GIAI ĐOẠN 4
    dos_rag      — GIAI ĐOẠN 4 (nhánh DOS_RAG)
    layout       — GIAI ĐOẠN 5
    pinning      — GIAI ĐOẠN 6
"""
from __future__ import annotations

from services.context_assembly.orchestrator import (
    build_context,
    ContextBuild,
    ContextBuildOptions,
    NO_DATA,
)

__all__ = ["build_context", "ContextBuild", "ContextBuildOptions", "NO_DATA"]

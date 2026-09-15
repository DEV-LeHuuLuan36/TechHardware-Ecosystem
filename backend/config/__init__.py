"""T3.1 — package re-exports so callers can do ``from config import B_EFF``.

The package ``backend/config/`` previously did not exist; this package
is the canonical home for the CAA budget constants. ``__init__.py``
re-exports them so the public surface stays small.
"""
from config.llm import B_EFF, OLLAMA_NUM_CTX, R_RESERVE, describe_budget

__all__ = ["OLLAMA_NUM_CTX", "R_RESERVE", "B_EFF", "describe_budget"]

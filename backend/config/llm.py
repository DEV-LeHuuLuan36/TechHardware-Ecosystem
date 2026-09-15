"""T3.1 — Single source of truth for the Context Assembly budget.

The three constants below are pinned at design time
(PHAN_TICH_THIET_KE_v2.md §7.3, §10.2 NFR-05). They are the
authoritative numbers for the Context Assembly Algorithm; other
modules MUST import them from here instead of hardcoding.

  OLLAMA_NUM_CTX   — context window declared by the runtime
                     (defaults to 16384; matches the 4GB-VRAM
                     benchmark in the design doc).
  R_RESERVE        — tokens reserved for system prompt + completion.
                     The current value (2500) covers a typical
                     sales-copilot system prompt and a ~600-token
                     answer.
  B_EFF            — effective prompt budget (OLLAMA_NUM_CTX - R_RESERVE).
                     Anything in the CAA output above this number
                     triggers DOS_RAG; exceeding it after DOS_RAG
                     packing is a hard error (BR-11).

``core.config.settings`` is the only reading source, so tests can
override any of the three via environment variables without
touching this file.
"""
from __future__ import annotations

from core.config import settings

#: Context window sent to Ollama. Configurable via OLLAMA_NUM_CTX env var.
OLLAMA_NUM_CTX: int = int(settings.OLLAMA_NUM_CTX)

#: Reserve for system prompt + completion. Fixed by the design doc.
R_RESERVE: int = 2500

#: Effective prompt budget for the LLM. Never exceed this — BR-11.
B_EFF: int = OLLAMA_NUM_CTX - R_RESERVE


def describe_budget() -> dict:
    """Return a dict snapshot of the budget.

    Useful for ``/context/preview`` debugging and for nghiemthu evidence.
    """
    return {
        "ollama_num_ctx": OLLAMA_NUM_CTX,
        "r_reserve": R_RESERVE,
        "b_eff": B_EFF,
    }

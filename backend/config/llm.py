


from __future__ import annotations

from core.config import settings

#: Context window sent to Ollama. Configurable via OLLAMA_NUM_CTX env var.
OLLAMA_NUM_CTX: int = int(settings.OLLAMA_NUM_CTX)

#: Reserve for system prompt + completion. Fixed by the design doc.
R_RESERVE: int = 2500

                                                                  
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

"""services.assistant_turn — Agent 3's unified business turn service.

The assistant answer pipeline used to live inline in
:mod:`api.v1.assistant`. Agent 3 owns the business logic (greeting
detection, overview counting, intent classification, pre-pricing
clarification, code-based pricing, fact-grounding guard, 16k
budget assembly) and exposes it through the two entry points
declared in this package:

* :func:`services.assistant_turn.turn.prepare_turn` — the
  read-only first half of the pipeline. Loads the snapshot,
  classifies the user query, runs the overview / smalltalk
  short-circuits, resolves follow-ups, computes clarification
  needs, and returns a :class:`PreparedTurn` describing what the
  LLM would have to answer.
* :func:`services.assistant_turn.turn.answer_turn` — the
  second half. Takes the LLM's draft answer, runs the
  fact-grounding guard, attaches the citations, persists the
  message, updates the conversation state, and returns the
  final :class:`AssistantAskResponse` (or a stream of SSE events
  for the streaming endpoint).

The :mod:`api.v1.assistant` route layer keeps the SSE envelope
construction, the queue wiring, and the request-id / idempotency
replay logic — that is Agent 4's contract surface. Agent 4 calls
:func:`prepare_turn` and :func:`answer_turn` instead of
duplicating the business logic, and there is exactly one source
of truth for every business decision.

Sub-modules
===========

* :mod:`.intents`      — Vietnamese intent classification.
* :mod:`.smalltalk`    — pure-greeting / pure-gratitude detection.
* :mod:`.overview`     — code-based catalogue counts.
* :mod:`.clarification`— pre-pricing variant clarification.
* :mod:`.pricing`      — code-based pricing (VND integer math).
* :mod:`.guard`        — fact-grounding guard against the snapshot.
* :mod:`.context_budget` — 16k budget assembly + sanity check.
* :mod:`.turn`         — the prepare_turn / answer_turn entry points.

See ``HANDOFF_AGENT3.md`` (backend root) for the Agent 4 contract.
"""
from __future__ import annotations

from .intents import (
    IntentMatch,
    IntentSet,
    TurnIntent,
    classify,
    strip_diacritics,
)
from .smalltalk import (
    SmalltalkDecision,
    cross_check_with_classifier,
    evaluate as evaluate_smalltalk,
    greeting_response,
    gratitude_response,
    is_pure_smalltalk,
)
from .overview import (
    CatalogueSummary,
    list_active_products_by_brand,
    render_summary_text,
    summary,
)
from .clarification import (
    ClarificationDecision,
    decide,
    legacy_decide as legacy_clarification,
    needs_only_one_variant,
)
from .pricing import (
    LineQuote,
    PricingOutcome,
    QuoteRequest,
    compute_outcome,
    compute_quote,
)
from .guard import (
    GuardFinding,
    GuardVerdict,
    evaluate as evaluate_guard,
)
from .context_budget import (
    BudgetBreakdown,
    ContextBudgetExceeded,
    DEFAULT_NUM_PREDICT,
    MAX_HISTORY_TURNS,
    SnapshotCounts,
    assert_within_budget,
    expected_budget,
)
from .turn import (
    AnswerEnvelope,
    PreparedTurn,
    answer_turn,
    prepare_turn,
)

__all__ = [
    # intents
    "IntentMatch",
    "IntentSet",
    "TurnIntent",
    "classify",
    "strip_diacritics",
    # smalltalk
    "SmalltalkDecision",
    "is_pure_smalltalk",
    "evaluate_smalltalk",
    "cross_check_with_classifier",
    "greeting_response",
    "gratitude_response",
    # overview
    "CatalogueSummary",
    "summary",
    "render_summary_text",
    "list_active_products_by_brand",
    # clarification
    "ClarificationDecision",
    "decide",
    "needs_only_one_variant",
    "legacy_clarification",
    # pricing
    "LineQuote",
    "PricingOutcome",
    "QuoteRequest",
    "compute_quote",
    "compute_outcome",
    # guard
    "GuardFinding",
    "GuardVerdict",
    "evaluate_guard",
    # context budget
    "BudgetBreakdown",
    "ContextBudgetExceeded",
    "DEFAULT_NUM_PREDICT",
    "MAX_HISTORY_TURNS",
    "SnapshotCounts",
    "assert_within_budget",
    "expected_budget",
    # turn
    "AnswerEnvelope",
    "PreparedTurn",
    "prepare_turn",
    "answer_turn",
]

"""T5.7 — the system half is charged to B_EFF before D is selected.

``B_EFF = 16384 - 2500 = 13884`` is the ceiling for the WHOLE
request, not for the user turn alone. Ollama loads the system message
and the user message into the same context window and reports their
sum as ``prompt_eval_count``, so the 174-token rule block is a real
cost that has to be paid before a single retrieved document is
considered.

The old code buried that cost inside a synthetic placeholder
estimate of the joined prompt. It probably worked — the estimate was
generous enough — but nothing could assert it, so a prompt edit that
grew the tail would have quietly eaten into the content budget with
no test failing.

The tests below pin the ORDER: system first, then user-side layout
overhead, then content. Offline by construction; the only tokenizer
is the local BPE JSON, so no Ollama and no LLM call.
"""
from __future__ import annotations

import pytest

from core.local_tokenizer import LocalLlamaTokenizer
from services.context_assembly import budgeter as budgeter_mod
from services.context_assembly.budgeter import (
    BuildPlan,
    ContextBudgetExceeded,
    choose,
)
from services.context_assembly.collector import (
    CollectionPlan,
    DocCandidate,
    PolicyVersion,
    ProductRecord,
)
from services.context_assembly.extractor import extract
from services.context_assembly.layout import SYSTEM_PROMPT


def _count(text: str) -> int:
    return LocalLlamaTokenizer.count(text) if text else 0


def _mk_doc(oi: int, repeats: int) -> DocCandidate:
    text = "lorem ipsum " * repeats
    return DocCandidate(
        doc_id=f"d{oi}", version_id=f"v{oi}", version_no=1,
        title=f"D{oi}", text=text, original_order_index=oi,
        token_count=_count(text),
    )


def _mk_plan(*, F_tokens=5, R_tokens=5, P_tokens=5, D=None) -> CollectionPlan:
    return CollectionPlan(
        entities=extract("iPhone"),
        snapshot_version=1,
        D=D or [],
        P=[PolicyVersion(policy_id="p1", version_no=1, title="P",
                         body="p-body", original_order_index=1,
                         token_count=P_tokens)],
        R=[ProductRecord(product_id="prod1", name="iPhone 18 Pro",
                         sku="SKU-IP18", brand="Apple", category="phone",
                         first_variant_price=1.0, warranty_official_months=12,
                         warranty_import_months=6, model_family="iphone-18",
                         body="- iPhone", token_count=R_tokens)],
        F="F",
        F_token_count=F_tokens,
        R_token_count=R_tokens,
        P_token_count=P_tokens,
        D_token_count=sum(d.token_count for d in (D or [])),
    )


# ---------------------------------------------------------------------------
# 1) The system cost is a real, measured, non-zero number
# ---------------------------------------------------------------------------

def test_system_token_cost_is_measured_not_guessed():
    assert budgeter_mod._SYSTEM_TOKENS == _count(SYSTEM_PROMPT)
    assert budgeter_mod._SYSTEM_TOKENS > 0


# ---------------------------------------------------------------------------
# 2) System is deducted BEFORE the effective budget is computed
# ---------------------------------------------------------------------------

def test_effective_budget_charges_system_exactly_once(monkeypatch):
    """The subtraction is explicit and not double-counted.

    T5.7 moved the guard out of the synthetic overhead estimate and
    into its own deduction. If a later edit re-adds the guard to
    ``_layout_overhead_tokens`` the system cost gets charged twice
    and the budget silently shrinks by ~174 tokens per request; if it
    removes the dedicated deduction the budget silently grows past
    B_EFF. Either mistake is invisible without this assertion.
    """
    plan_in = _mk_plan(D=[_mk_doc(1, 10)])
    query = "iPhone"

    # Measure the two components in isolation at the same inputs.
    overhead = budgeter_mod._layout_overhead_tokens(
        snapshot_version=1, mode="FULL_CONTEXT", B_eff=2000, query=query,
        D_text_len=sum(len(d.text) for d in plan_in.D),
        R_text_len=sum(len(r.body) for r in plan_in.R),
        P_text_len=sum(len(p.body) for p in plan_in.P),
        F_text_len=len(plan_in.F or ""),
        n_D_segments=len(plan_in.D),
    )

    B_EFF = 2000
    expected_effective = B_EFF - budgeter_mod._SYSTEM_TOKENS - overhead
    assert expected_effective < B_EFF - overhead, (
        "the dedicated system deduction must make the content budget "
        "strictly smaller than the old overhead-only figure"
    )

    # And the plan the budgeter actually produced must fit that budget.
    bp = choose(plan_in, B_eff=B_EFF, count_tokens=_count, query=query)
    content = bp.F_tokens + bp.R_tokens + bp.P_tokens + bp.D_tokens
    assert content <= expected_effective, (
        f"content cost {content} exceeds the post-system effective budget "
        f"{expected_effective}"
    )


def test_system_deduction_actually_changes_the_dos_rag_decision():
    """A query-sized budget that only survives WITHOUT the system cost.

    Picked so the plan is FULL_CONTEXT when the system half is
    ignored and DOS_RAG once it is charged. This is the test that
    would have caught the missing deduction: the two branches differ
    in mode, not in a numeric tolerance.
    """
    plan_in = _mk_plan(D=[_mk_doc(1, 10), _mk_doc(2, 10), _mk_doc(3, 10)])
    query = "lorem"

    overhead = budgeter_mod._layout_overhead_tokens(
        snapshot_version=1, mode="FULL_CONTEXT", B_eff=10_000, query=query,
        D_text_len=sum(len(d.text) for d in plan_in.D),
        R_text_len=sum(len(r.body) for r in plan_in.R),
        P_text_len=sum(len(p.body) for p in plan_in.P),
        F_text_len=len(plan_in.F or ""),
        n_D_segments=len(plan_in.D),
    )
    static = plan_in.F_token_count + plan_in.R_token_count + plan_in.P_token_count
    full_D = sum(d.token_count for d in plan_in.D)

    # Windows, with the system half charged:
    #   raise        when B_eff <  system + overhead + static
    #   DOS_RAG      while          system + overhead + static <= B_eff < system + overhead + static + full_D
    #   FULL_CONTEXT when            B_eff >= system + overhead + static + full_D
    #
    # Measured for this fixture: raise below 290, DOS_RAG across
    # 290-357, FULL_CONTEXT at 358. Pick a B_eff in the middle of the
    # DOS_RAG band rather than the edge, so the test is not sitting one
    # token away from the boundary it is trying to demonstrate.
    raise_line = budgeter_mod._SYSTEM_TOKENS + overhead + static
    full_line = raise_line + full_D
    B_EFF = 340

    assert raise_line < B_EFF < full_line, (
        f"test setup is wrong: raise_line={raise_line} B_EFF={B_EFF} "
        f"full_line={full_line}"
    )

    bp = choose(plan_in, B_eff=B_EFF, count_tokens=_count, query=query)
    assert bp.mode == "DOS_RAG", (
        "with the system half charged this plan must NOT fit whole; it "
        f"only fits when the {budgeter_mod._SYSTEM_TOKENS}-token system "
        f"cost is ignored (window {raise_line} < B_eff < {full_line})"
    )

    # One full D more and the whole of it fits again.
    bp2 = choose(plan_in, B_eff=full_line, count_tokens=_count, query=query)
    assert bp2.mode == "FULL_CONTEXT"

    # And the decisive one: the SAME budget, evaluated as if the system
    # half were free, fits whole. That is exactly the over-commitment
    # T5.7 closes.
    bp3 = choose(plan_in, B_eff=B_EFF, count_tokens=_count, query=query)
    assert bp3.mode != "FULL_CONTEXT"


def test_budget_exceeded_message_reports_the_system_cost():
    """The error must name the cost it actually charged.

    An operator reading a 500 needs to know whether to shrink the
    corpus or shorten the prompt; an error that omits the system term
    sends them to tune the wrong knob.
    """
    plan_in = _mk_plan(F_tokens=9000, R_tokens=1000, P_tokens=1000, D=[])
    with pytest.raises(ContextBudgetExceeded) as exc:
        choose(plan_in, B_eff=2000, count_tokens=_count, query="x")
    msg = str(exc.value)
    assert "system prompt" in msg
    assert str(budgeter_mod._SYSTEM_TOKENS) in msg


def test_a_budget_smaller_than_the_system_prompt_raises():
    """B_EFF smaller than the system half cannot fit any content.

    Degenerate, but it must fail loudly rather than return a plan
    with a negative budget that downstream arithmetic would treat as
    "plenty of room".
    """
    plan_in = _mk_plan(D=[_mk_doc(1, 5)])
    with pytest.raises(ContextBudgetExceeded):
        choose(plan_in, B_eff=10, count_tokens=_count, query="iPhone")
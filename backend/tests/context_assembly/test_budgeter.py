


from __future__ import annotations

import pytest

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


def _count(text: str) -> int:


    if not text:
        return 0
    from core.local_tokenizer import LocalLlamaTokenizer
    return LocalLlamaTokenizer.count(text)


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


def test_full_context_when_total_fits():
    plan_in = _mk_plan(D=[_mk_doc(1, 100), _mk_doc(2, 100)])  # ~50 tokens each
    bp = choose(plan_in, B_eff=2000, count_tokens=_count, query="iPhone")
    assert isinstance(bp, BuildPlan)
    assert bp.mode == "FULL_CONTEXT"
    assert bp.full_D is True
    assert len(bp.D_segments) == 2
    # D stays in original order.
    assert [s.doc_id for s in bp.D_segments] == ["d1", "d2"]
    assert bp.tokens_used <= 2000


def test_dos_rag_when_total_overflows():
    # 3 docs of "lorem ipsum " × 10 → 23 real BPE tokens each (70 total
    # for D), plus a layout overhead of ~100 tokens that the budget
    # reserves out of B_eff for the [CONTEXT BUILD] header, section
    # headings, and per-segment prefixes, plus the 174-token system
                                                                      
    # B_eff too, because Ollama loads the system message into the same
    # context window as the user message).
    #
    # The window where DOS_RAG fires is:
    #     system + overhead + F+R+P < B_eff < system + overhead + F+R+P + D_total
    #     290 < B_eff < 359
                                                   
    plan_in = _mk_plan(
        F_tokens=5, R_tokens=5, P_tokens=5,
        D=[
            _mk_doc(1, 10),
            _mk_doc(2, 10),
            _mk_doc(3, 10),
        ],
    )
    # static=15 (real BPE), D≈69, overhead≈101, system=174.
    # B_eff=340 → 340 - 174 - 101 - 15 = 50 for D → DOS_RAG must prune.
    bp = choose(plan_in, B_eff=340, count_tokens=_count, query="lorem")
    assert bp.mode == "DOS_RAG"
    assert bp.full_D is False
    # F, R, P must NEVER be truncated.
    assert bp.F_tokens == 5
    assert bp.R_tokens == 5
    assert bp.P_tokens == 5
    # Budget respected (B_eff is the hard ceiling).
    assert bp.tokens_used <= 340
    # Reordered by original_order_index.
    oi_seq = [s.original_order_index for s in bp.D_segments]
    assert oi_seq == sorted(oi_seq)


def test_static_alone_exceeds_budget_raises():
    plan_in = _mk_plan(F_tokens=9000, R_tokens=1000, P_tokens=1000, D=[])
    with pytest.raises(ContextBudgetExceeded):
        choose(plan_in, B_eff=2000, count_tokens=_count, query="x")

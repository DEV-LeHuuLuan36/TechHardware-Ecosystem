"""T3.1 — tests for :mod:`services.context_assembly.layout`.

Verifies §7.3.2 layout: D → R → P → F → q order, monotonic
``original_order_index`` in the output.
"""
from __future__ import annotations

from services.context_assembly.budgeter import BuildPlan
from services.context_assembly.collector import (
    PolicyVersion,
    ProductRecord,
)
from services.context_assembly.dos_rag import DocSegment
from services.context_assembly.layout import compose


def _doc(oi: int, title: str, text: str = "doc body") -> DocSegment:
    return DocSegment(
        doc_id=f"d{oi}", version_id=f"v{oi}", version_no=1,
        title=title, text=text,
        original_order_index=oi, token_count=10,
        bm25_score=0.0, chunk_index=1,
    )


def _prod(oi: int, name: str = "iPhone") -> ProductRecord:
    return ProductRecord(
        product_id=f"p{oi}", name=name, sku=f"SKU{oi}", brand="Apple",
        category="phone", first_variant_price=1.0,
        warranty_official_months=12, warranty_import_months=6,
        model_family="iphone-18", body=f"- {name}", token_count=10,
    )


def _pol(oi: int) -> PolicyVersion:
    return PolicyVersion(
        policy_id=f"pol{oi}", version_no=1, title=f"Pol {oi}",
        body="policy body", original_order_index=oi, token_count=10,
    )


def _plan(D, R, P, F="SỰ KIỆN ĐÃ XÁC MINH — F body") -> BuildPlan:
    return BuildPlan(
        mode="FULL_CONTEXT", F=F, R=R, P=P, D_segments=D,
        full_D=True, F_tokens=10, R_tokens=10, P_tokens=10, D_tokens=10,
        B_eff=13884, snapshot_version=1,
    )


def test_layout_sections_in_design_order():
    plan = _plan(
        D=[_doc(1, "Doc 1"), _doc(2, "Doc 2")],
        R=[_prod(1)],
        P=[_pol(1)],
    )
    C, metas = compose(plan, query="giá iPhone?")
    # Use Python's str.encode to find indices — py3 source already
    # decode to bytes, avoiding Windows cp1252 console garble.
    c_bytes = C.encode("utf-8")
    def find(needle: str) -> int:
        return c_bytes.find(needle.encode("utf-8"))
    # D must appear before R, R before P, P before F, F before q.
    idx_d = find("=== TÀI LIỆU")
    idx_r = find("=== BẢNG SẢN PHẨM")
    idx_p = find("=== CHÍNH SÁCH")
    idx_f = find("SỰ KIỆN")
    idx_q = find("=== CÂU HỎI")
    assert idx_d >= 0 and idx_r >= 0 and idx_p >= 0 and idx_f >= 0 and idx_q >= 0
    assert idx_d < idx_r < idx_p < idx_f < idx_q
    assert metas  # at least one segment


def test_layout_oi_is_monotonic_in_output():
    plan = _plan(
        D=[_doc(1, "Doc 1"), _doc(2, "Doc 2"), _doc(3, "Doc 3")],
        R=[_prod(1), _prod(2)],
        P=[_pol(1)],
    )
    _, metas = compose(plan, query="test")
    oi = [m.original_order_index for m in metas]
    assert oi == sorted(oi)
    assert all(b >= 1 for b in oi)


def test_layout_empty_F_still_works():
    plan = BuildPlan(
        mode="FULL_CONTEXT", F="", R=[_prod(1)], P=[_pol(1)],
        D_segments=[_doc(1, "D")], full_D=True,
        F_tokens=0, R_tokens=10, P_tokens=10, D_tokens=10,
        B_eff=13884, snapshot_version=1,
    )
    C, metas = compose(plan, query="x")
    assert "F body" not in C
    # F segment should not appear in metas.
    assert not any(m.source_type == "fact" for m in metas)


def test_layout_returns_prompt_with_query_at_end():
    plan = _plan(D=[_doc(1, "D")], R=[], P=[])
    q = "câu hỏi đặc biệt"
    C, _ = compose(plan, query=q)
    assert C.rstrip().endswith(q)

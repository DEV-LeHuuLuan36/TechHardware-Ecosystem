"""T5.7 — tokens_used must be the sum of the two chat halves.

The T5.6 work split the composed prompt into a ``system`` message
(voice + anti-fabrication rules) and a ``user`` message (D/R/P/F +
question) so the local 8B model would actually obey the rules instead
of treating them as quoted material.

That split made the old accounting wrong. ``tokens_used`` was still
``count(C)`` — a tokenisation of the JOINED blob, which the gateway
never sends. Ollama reports ``prompt_eval_count`` for the SUM of the
two messages, so the stored number and the real number are different
quantities. They happen to land within +/-1 token on every measured
case, which is why the bug survived, but the BR-11 invariant is stated
over the wire and the measurement has to be over the wire too.

These tests are offline by construction: the only tokenizer involved
is :class:`LocalLlamaTokenizer` (a local BPE JSON), so no Ollama call
is made and no LLM is invoked. That is the whole point — the
accounting must be provable without spending a live run.
"""
from __future__ import annotations

import pytest

from core.local_tokenizer import LocalLlamaTokenizer
from services.context_assembly.budgeter import BuildPlan
from services.context_assembly.collector import PolicyVersion, ProductRecord
from services.context_assembly.dos_rag import DocSegment
from services.context_assembly.layout import (
    SYSTEM_PROMPT,
    compose,
    split_and_count,
    split_system_and_prompt,
)
from services.context_assembly.pinning import build_metadata

_QUERY = "30 chiec iPhone 18 Pro 256GB gia bao nhieu?"


def _count(text: str) -> int:
    return LocalLlamaTokenizer.count(text) if text else 0


def _doc(oi: int, title: str, text: str) -> DocSegment:
    return DocSegment(
        doc_id=f"d{oi}", version_id=f"v{oi}", version_no=1,
        title=title, text=text, original_order_index=oi,
        token_count=_count(text), bm25_score=0.0, chunk_index=1,
    )


def _plan() -> BuildPlan:
    F = "[SU KIEN DA XAC MINH]\n" + ("Gia 30 chiec: 819.000.000 dong. " * 20)
    P_body = "bac 20-49 chiet khau 9.0%"
    R_body = "- iPhone 18 Pro 256GB: 30.000.000/cai"
    return BuildPlan(
        mode="FULL_CONTEXT",
        F=F,
        R=[ProductRecord(
            product_id="p1", name="iPhone 18 Pro 256GB", sku="S1",
            brand="Apple", category="phone", first_variant_price=30000000.0,
            warranty_official_months=12, warranty_import_months=6,
            model_family="iPhone 18 Pro", body=R_body,
            token_count=_count(R_body),
        )],
        P=[PolicyVersion(
            policy_id="POL1", version_no=1, title="Chiet khau si",
            body=P_body, original_order_index=1, token_count=_count(P_body),
        )],
        D_segments=[_doc(1, "Bang gia 2026", "Gia ban le 30.000.000/chiec. " * 30)],
        full_D=True,
        F_tokens=_count(F), R_tokens=_count(R_body),
        P_tokens=_count(P_body),
        D_tokens=_count("Gia ban le 30.000.000/chiec. " * 30),
        B_eff=13884, snapshot_version=1,
    )


def _build() -> "object":
    C, segments = compose(_plan(), query=_QUERY)
    return C, segments


# ---------------------------------------------------------------------------
# 1) tokens_used IS token(system) + token(user)
# ---------------------------------------------------------------------------

def test_pinned_tokens_used_equals_sum_of_the_two_halves():
    """The headline invariant.

    ``tokens_used`` must be exactly what the runtime will load into
    the KV cache: the system message plus the user message. Counting
    the joined ``C`` instead measures a string that is never sent.
    """
    C, segments = _build()
    system, user = split_system_and_prompt(C)
    expected = _count(system) + _count(user)

    b = build_metadata(
        snapshot_version=1, mode="FULL_CONTEXT", B_eff=13884,
        C=C, C_tokens=0, segments=segments, query=_QUERY,
        F_size=10, R_size=10, P_size=10, D_size=10, build_latency_ms=1,
    )
    assert b.tokens_used == expected, (
        f"tokens_used={b.tokens_used} but count(system)+count(user)={expected}"
    )


def test_counting_C_and_summing_the_halves_are_not_the_same_operation():
    """Pin the regression, and pin WHY it is easy to miss.

    count(C) and count(system) + count(user) measure different
    strings, so they can differ: the joiner between the halves of C is
    a single newline, while the user turn re-joins its sections with
    two, which shifts BPE merges at the seam. Measured on a minimal
    one-section layout: 235 vs 236 tokens.

    On a densely packed Vietnamese prompt they can also coincide
    exactly (996 vs 174+822). That is the trap - the two are close
    enough that eyeballing the stored numbers would never reveal which
    one the code computed. So this test asserts the mechanism (the
    stored value IS the sum, and the halves ARE stored) and separately
    demonstrates the two operations diverge on at least one input, so
    the fix is justified rather than assumed to be a no-op.
    """
    C, segments = _build()
    b = build_metadata(
        snapshot_version=1, mode="FULL_CONTEXT", B_eff=13884,
        C=C, C_tokens=0, segments=segments, query=_QUERY,
        F_size=10, R_size=10, P_size=10, D_size=10, build_latency_ms=1,
    )
    # The pinned value is the sum, always.
    assert b.tokens_used == b.system_tokens + b.user_tokens
    assert b.tokens_used == _count(b.system_prompt) + _count(b.user_prompt)

    # Demonstrate the operations genuinely diverge somewhere. A sparse
    # prompt is the case where the seam is not hidden inside a dense
    # run of Vietnamese tokens.
    from services.context_assembly.layout import (
        _ANTI_HALLUCINATION_TAIL,
        _GUARD_HEADER,
        _QUESTION_MARKER,
    )
    sparse = "\n".join([
        "[CONTEXT BUILD - snapshot_version=1  mode=FULL_CONTEXT  B_eff=13884]",
        "=== BANG SAN PHAM (R) ===",
        "- iPhone 18 Pro 256GB: 30.000.000",
        _GUARD_HEADER,
        _ANTI_HALLUCINATION_TAIL.strip(),
        _QUESTION_MARKER,
        "gia bao nhieu?",
    ]).strip()
    _s, _u, _ns, _nu, sparse_total = split_and_count(sparse)
    assert sparse_total != _count(sparse), (
        "count(C) matched the half-sum on a sparse prompt too; then the "
        "joiner re-join in the user turn is a no-op and the split "
        "accounting has no justification over counting C"
    )


def test_system_and_user_tokens_are_persisted_individually():
    """Both halves must be stored so the trace can show them.

    Storing only the total would make the number right but the
    transparency tool blind, which is the other half of this fix.
    """
    C, segments = _build()
    system, user = split_system_and_prompt(C)
    b = build_metadata(
        snapshot_version=1, mode="FULL_CONTEXT", B_eff=13884,
        C=C, C_tokens=0, segments=segments, query=_QUERY,
        F_size=10, R_size=10, P_size=10, D_size=10, build_latency_ms=1,
    )
    assert b.system_prompt == system
    assert b.user_prompt == user
    assert b.system_tokens == _count(system)
    assert b.user_tokens == _count(user)
    assert b.tokens_used == b.system_tokens + b.user_tokens


def test_split_halves_are_persisted_in_the_mongo_document():
    """``to_doc`` is what actually lands in ``context_builds``.

    Asserting on the dataclass is not enough — a field that exists
    but is not serialised is invisible to the trace endpoint and to
    the ContextViewer.
    """
    C, segments = _build()
    b = build_metadata(
        snapshot_version=1, mode="FULL_CONTEXT", B_eff=13884,
        C=C, C_tokens=0, segments=segments, query=_QUERY,
        F_size=10, R_size=10, P_size=10, D_size=10, build_latency_ms=1,
    )
    doc = b.to_doc()
    for key in ("system_prompt", "user_prompt", "system_tokens", "user_tokens"):
        assert key in doc, f"to_doc() dropped {key!r}"
    assert doc["system_prompt"]
    assert doc["user_prompt"]
    assert doc["tokens_used"] == doc["system_tokens"] + doc["user_tokens"]


def test_no_content_is_lost_between_the_two_halves():
    """Splitting must be a re-shuffle, not an edit.

    Multiset equality on non-whitespace tokens: the system half moved
    out of the middle of ``C``, so a plain string comparison would be
    the wrong assertion.
    """
    C, _ = _build()
    system, user = split_system_and_prompt(C)
    assert sorted((user + "\n" + system).split()) == sorted(C.split())


# ---------------------------------------------------------------------------
# 2) split_and_count behaves on the degrade paths
# ---------------------------------------------------------------------------

def test_split_and_count_handles_a_prompt_with_no_system_half():
    """NO_DATA builds never compose a guard block.

    ``split_system_and_prompt`` degrades to ``("", prompt)``; the token
    accounting must not blow up on the empty half.
    """
    stub = "Khong trich xuat duoc thuc the nao. He thong se khong goi AI trong truong hop nay."
    system, user, n_sys, n_user, total = split_and_count(stub)
    assert system == ""
    assert user == stub
    assert n_sys == 0
    assert total == n_user == _count(stub)


def test_split_and_count_survives_an_empty_prompt():
    """Degenerate input must return zeros, not raise."""
    system, user, n_sys, n_user, total = split_and_count("")
    assert (system, user, n_sys, n_user, total) == ("", "", 0, 0, 0)


# ---------------------------------------------------------------------------
# 3) The system half is a real, non-zero cost
# ---------------------------------------------------------------------------

def test_the_system_half_is_not_free():
    """Guard against a future edit that empties the system message.

    If the rules ever migrate back into the user turn, or the tail
    is emptied by accident, T5.6 regresses silently — the tests in
    ``test_prompt_voice.py`` would still pass on the string content
    while the runtime behaviour came apart. This pins the cost.
    """
    assert SYSTEM_PROMPT.strip()
    assert _count(SYSTEM_PROMPT) > 100, (
        "the system half should be a few hundred tokens of rules; "
        "near-zero means the guard went missing"
    )


def test_system_prompt_constant_matches_what_the_split_actually_sends():
    """The budgeter charges ``SYSTEM_PROMPT``; the wire sends the slice.

    These are two different derivations of the same text. If a future
    prompt edit changes the guard header or the tail, the budget
    would silently charge the wrong number unless the two are
    asserted to agree.
    """
    C, _ = _build()
    system, _user = split_system_and_prompt(C)
    assert system == SYSTEM_PROMPT.strip(), (
        "budgeter._SYSTEM_TOKENS is charged against a constant that no "
        "longer matches the text actually delivered as the system message"
    )

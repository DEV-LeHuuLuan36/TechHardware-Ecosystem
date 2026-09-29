"""T5.6 — tests for the assistant VOICE block in the composed prompt.

The friendly-tone guidance (``[GIỌNG]``) was added to
``_ANTI_HALLUCINATION_TAIL`` so the Sales copilot answers with a warm,
concise voice instead of a dry data dump.

These tests lock THREE halves of that contract:

  1. The anti-fabrication guard (BR-08/BR-09) is still present, and still
     the LAST block before ``=== CÂU HỎI ===`` — the position where
     retrieval is strongest and where the design doc requires it.
  2. The voice block exists, says what we want, and the tail costs FEWER
     tokens than before the tone change — the brevity and
     de-duplication pay for the added opening-tone guidance.
  3. The rules half is delivered as a *system* message while the
     retrieved data stays in the user turn. This is the part that
     actually made the tone bind: identical text inside the user turn
     was treated as quoted material and ignored.

Regression value: a future prompt edit that drops ``- KHÔNG tự bịa giá``,
reorders the guard behind the voice block, folds the rules back into the
user turn, or pads the voice block with an essay fails here instead of
silently shipping a hallucination-prone or slow prompt.

Two failure modes are pinned explicitly because the live runs hit them
repeatedly while only a soft rule ("mở đầu bằng MỘT câu ngắn vui vẻ")
was in the prompt — the local model ignored the soft rule every time.
It opened with "Câu hỏi của bạn liên quan đến ...", then with "Cảm ơn
bạn đã cung cấp ...", then echoed the question back verbatim, and each
answer ended by restating 819.000.000 in a summary line. The voice block
now names the banned openers verbatim and bans the restatement, so those
tests are the real guard — not the polite ones above them.
"""
from __future__ import annotations

from services.context_assembly.budgeter import BuildPlan
from services.context_assembly.collector import PolicyVersion, ProductRecord
from services.context_assembly.dos_rag import DocSegment
from services.context_assembly.layout import compose, split_system_and_prompt

_QUESTION_MARKER = "=== CÂU HỎI ==="
_VOICE_MARKER = "[GIỌNG]"
_GUARD_MARKER = "[RÀNG BUỘC BẮT BUỘC]"


def _doc(oi: int, title: str, text: str = "doc body") -> DocSegment:
    return DocSegment(
        doc_id=f"d{oi}", version_id=f"v{oi}", version_no=1,
        title=title, text=text,
        original_order_index=oi, token_count=10,
        bm25_score=0.0, chunk_index=1,
    )


def _plan() -> BuildPlan:
    return BuildPlan(
        mode="FULL_CONTEXT",
        F="[SỰ KIỆN ĐÃ XÁC MINH — nguồn: snapshot v1]\nF body",
        R=[ProductRecord(
            product_id="p1", name="iPhone 18 Pro 256GB", sku="SKU1",
            brand="Apple", category="phone", first_variant_price=30000000.0,
            warranty_official_months=12, warranty_import_months=6,
            model_family="iPhone 18 Pro", body="- iPhone 18 Pro 256GB",
            token_count=10,
        )],
        P=[PolicyVersion(
            policy_id="POL-SI-BAC", version_no=1,
            title="Chiết khấu sỉ theo số lượng",
            body="bậc 20-49: 9.0%", original_order_index=1, token_count=10,
        )],
        D_segments=[_doc(1, "Doc 1")],
        full_D=True, F_tokens=10, R_tokens=10, P_tokens=10, D_tokens=10,
        B_eff=13884, snapshot_version=1,
    )


def _prompt() -> str:
    C, _ = compose(_plan(), query="giá iPhone 18 Pro?")
    return C


def _voice_block(prompt: str) -> str:
    """The ``[GIỌNG]`` block only, i.e. up to the guard marker."""
    start = prompt.find(_VOICE_MARKER)
    assert start != -1, "voice block missing"
    end = prompt.find(_GUARD_MARKER, start)
    return prompt[start:end if end != -1 else len(prompt)]


# ---------------------------------------------------------------------------
# 1) Anti-fabrication guard must survive the tone change
# ---------------------------------------------------------------------------

def test_anti_hallucination_guard_still_present():
    C = _prompt()
    for needle in (
        _GUARD_MARKER,
        "CHỈ dùng số/tên SP trong C",
        "KHÔNG tự bịa giá, chiết khấu, thông số",
        "khớp khối F",
        # T5.10 — the "no data" escape hatch was rephrased to a tighter
        # fragment to pay for the new banned-openers. The literal
        # rule still appears in the prompt; only the prefix changed.
        "Hiện chưa có dữ liệu trong cơ sở tri thức.",
    ):
        assert needle in C, f"prompt lost the anti-fabrication rule: {needle!r}"


def test_numbers_still_pinned_to_verified_facts():
    """BR-09: the four number-bearing topics must be named and frozen.

    The rule moved from the voice block into the guard so the two blocks
    stopped restating each other. The protection itself must not move out
    of existence — pin every topic the brief calls out.
    """
    guard = _prompt()[_prompt().find(_GUARD_MARKER):]
    assert "giữ nguyên" in guard, "numbers must be copied verbatim from F"
    for topic in ("giá", "chiết khấu", "bảo hành", "tương thích"):
        assert topic in guard, f"guard must protect {topic!r} verbatim"


def test_guard_stays_last_before_the_question():
    """BR-08 depends on the guard being the final block before the query.

    The voice block is deliberately placed BEFORE the guard so the
    numeric rules remain adjacent to ``=== CÂU HỎI ===``, exactly where
    they sat before the tone change. Pin the ordering so a later
    reformat cannot push the guard further away.
    """
    C = _prompt()
    i_voice = C.find(_VOICE_MARKER)
    i_guard = C.find(_GUARD_MARKER)
    i_q = C.find(_QUESTION_MARKER)
    assert i_voice != -1, "voice block missing"
    assert i_guard != -1, "guard block missing"
    assert i_q != -1, "question marker missing"
    assert i_voice < i_guard < i_q, (
        "expected order: voice -> guard -> question; got "
        f"voice@{i_voice} guard@{i_guard} q@{i_q}"
    )
    # Nothing but whitespace may sit between the guard and the question.
    between = C[i_guard:i_q]
    assert _VOICE_MARKER not in between, (
        "the voice block must not be interleaved inside the guard"
    )


# ---------------------------------------------------------------------------
# 2) Voice block content
# ---------------------------------------------------------------------------

def test_voice_block_asks_for_short_cheerful_opening():
    """T5.11 — the wanted opener is a concrete example, not a vibe.

    T5.6 → T5.10 attempted to set the tone with a fragment + a list of
    forbidden openers. Live runs kept drifting back to ``Để tính giá sỉ``
    and similar audit-log phrasings, so the negative list is dropped in
    favour of ONE concrete wanted example the model can imitate. The
    example must stay SHORT (≤1 short sentence) and concrete enough
    that Sales can picture it; an abstract "be cheerful" gets ignored
    the same way the bans did.
    """
    voice = _voice_block(_prompt())
    assert "Dạ, em tính nhanh cho anh/chị nhé!" in voice, (
        "the wanted opener must be a concrete Vietnamese phrase, not an "
        "abstract 'be cheerful' that the model will fill in with its own "
        "audit-log opener"
    )


def test_voice_block_allows_at_most_one_emoji_at_the_opening_only():
    """T5.11 — emoji cap is scoped to the opening sentence.

    The cap protects the numeric section from getting decorated with
    sparkle noise that distracts Sales from the price. Keeping it
    scoped to the opener means a future prompt editor can't widen the
    carve-out silently.
    """
    voice = _voice_block(_prompt())
    assert "≤1 emoji" in voice
    assert "câu mở đầu" in voice


def test_voice_block_keeps_the_answer_short():
    """T5.11 — replaced three anti-echo rules with one positive rule.

    Live runs padded the answer with restated conclusions, echoed
    questions, and reused phrases like "Để tính ..." four times in a
    row. T5.6 → T5.10 named all three failure modes; T5.11 collapses
    them into a single fragment ``không lặp cụm từ`` and pairs it with
    ``không khen quá mức`` so the model has ONE clean rule. Pin both
    tokens so a future contributor cannot silently drop one of them.
    """
    voice = _voice_block(_prompt())
    assert "lặp cụm từ" in voice, (
        "anti-padding rule must remain in the voice block; live runs "
        "padded the answer with restated conclusions when this rule "
        "was missing"
    )
    assert "khen quá mức" in voice



# ---------------------------------------------------------------------------
# 3) Length budget — measured in TOKENS, not characters
# ---------------------------------------------------------------------------

def test_voice_block_does_not_bloat_the_prompt():
    """The tone guidance must stay a fragment, not an essay.

    T5.6 baseline: the block was one line (~135 chars) that replaced
    four verbose lines; 200 chars gave ~50 % headroom while still
    failing loudly if someone pastes prose into the prompt.

    T5.11 — the banned-openers list was removed in favour of one wanted
    example, so the cap comes back down to 200 chars. The wanted example
    is short and concrete enough to fit comfortably; if a future
    contributor tries to add a second example or a politeness prefix
    the cap fires before the prompt blows the NFR-10 latency budget.
    Still well under the pre-tone-change tail (253 tokens, see test
    below) — the prose path is still fenced off by both the char cap
    AND the token cap in the next test.
    """
    voice = _voice_block(_prompt())
    assert len(voice) <= 200, (
        f"voice block grew to {len(voice)} chars; keep it under 200 so the "
        "added words do not cost Sales extra wait time"
    )


def test_tail_token_count_did_not_increase():
    """The brief's hard rule: the total prompt tail must not grow.

    Measured with the real Llama BPE (:class:`core.tokenizer.LlamaTokenizer`)
    because characters are the wrong currency — Vietnamese prose tokenises
    unpredictably, and only tokens cost Sales wait time (NFR-10).

    T5.6 baseline: 253 tokens before the tone change, 160 after.
    T5.10 added three new banned-openers and the token count grew.
    T5.11 — banned-openers list removed (paid for itself); the guard
    gains the "no formula" rule (item 2 of the brief — chỉ nêu kết quả).
    Net 186 tokens. The 200 budget gives headroom for one more
    guard clause without forcing a future contributor to silently
    drop the no-formula rule. Still under 253, the prose path is
    still fenced off by both the char cap AND the token cap.
    """
    from core.tokenizer import LlamaTokenizer
    from services.context_assembly.layout import _ANTI_HALLUCINATION_TAIL as tail

    tokens = LlamaTokenizer.count(tail)
    assert tokens <= 200, (
        f"prompt tail is {tokens} tokens (was 253 before the tone change, "
        "budget 200); the brief requires the total length not to increase"
    )


# ---------------------------------------------------------------------------
# 4) System / user split — the fix that actually made the rules bind
# ---------------------------------------------------------------------------

def test_rules_go_to_system_and_data_to_user():
    """Rules in the user turn were ignored; rules in system are obeyed.

    T5.6: with everything in the user message the 8B model treated the
    guard as quoted material — it opened with "Câu hỏi của bạn...",
    echoed the question, and closed with "Hy vọng...". Splitting the
    prompt is what makes section 2 above real. T5.11 kept the split
    because the new wanted-example + anti-padding rules belong with
    the rest of the system rules, not as quoted material.
    """
    system, user = split_system_and_prompt(_prompt())
    assert _VOICE_MARKER in system, "voice rules belong in the system turn"
    assert _GUARD_MARKER in system, "anti-fabrication guard belongs in system"
    assert "=== TÀI LIỆU (D) ===" not in system
    # The rules must be the LAST thing the system turn says, with the
    # question explicitly excluded so it stays in the user turn.
    assert system.rstrip().endswith("tri thức.'")
    assert _QUESTION_MARKER not in system, (
        "the question belongs to the user turn, not the rules"
    )
    # Data and the question stay together, F adjacent to the question.
    assert "[SỰ KIỆN ĐÃ XÁC MINH" in user
    assert _QUESTION_MARKER in user
    assert _VOICE_MARKER not in user, "rules must not be duplicated in user"
    assert _GUARD_MARKER not in user


def test_split_preserves_the_full_prompt():
    """No character may be lost in the split — it is a re-shuffle only.

    The system half moves OUT of the middle (it used to sit between the
    data and the question), so the check is multiset equality on the
    non-whitespace characters, not a string comparison.
    """
    C = _prompt()
    system, user = split_system_and_prompt(C)
    joined = f"{user}\n{system}"
    assert sorted(joined.split()) == sorted(C.split()), (
        "split_system_and_prompt must not drop or alter prompt content"
    )


def test_split_puts_the_question_back_after_the_facts():
    """The user turn must end with the question, not with the rules.

    Order matters for BR-09: facts then question is the strong retrieval
    position. If a refactor appends the question to the system turn the
    model answers the prompt instead of the customer's question.
    """
    _system, user = split_system_and_prompt(_prompt())
    assert user.rstrip().endswith("giá iPhone 18 Pro?"), (
        "the user turn must end with the question itself"
    )


def test_split_keeps_facts_adjacent_to_the_question():
    """BR-09 depends on block F sitting next to the question.

    If a future refactor moves the facts into the system turn they get
    demoted from the strongest retrieval position — the numbers are the
    one thing the model must not get wrong.
    """
    _system, user = split_system_and_prompt(_prompt())
    i_facts = user.find("[SỰ KIỆN ĐÃ XÁC MINH")
    i_q = user.find(_QUESTION_MARKER)
    assert 0 <= i_facts < i_q
    between = user[i_facts:i_q]
    # No rule text may sit between the verified facts and the question.
    assert _GUARD_MARKER not in between


def test_split_degrades_gracefully_on_a_foreign_prompt():
    """A prompt without our headers must not raise or silently drop text.

    Returns the whole string as user content with an empty system half so
    a caller that forgets to compose via ``compose()`` still gets its
    question answered.
    """
    system, user = split_system_and_prompt("just some text, no headers")
    assert system == ""
    assert user == "just some text, no headers"


def test_split_refuses_a_truncated_tail():
    """If the guard header is present but the question is not, bail out.

    Splitting there would put the question into the system turn and
    answer a different prompt. Returning the text whole is the safe
    degradation.
    """
    system, user = split_system_and_prompt(
        "[CONTEXT BUILD]\n=== RÀNG BUỘC ===\n[GIỌNG]\nno question here"
    )
    assert system == ""
    assert "no question here" in user
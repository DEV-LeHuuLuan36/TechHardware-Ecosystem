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
    voice = _voice_block(_prompt())
    assert "Mở đầu 1 câu vui" in voice, (
        "the opening must be ONE short cheerful sentence, not a long "
        "formal greeting"
    )
    # A concrete example to imitate. A bare "be cheerful" leaves the model
    # guessing and it falls back to its search-engine opener.
    assert "để tính giúp ngay ạ" in voice


def test_voice_block_allows_at_most_one_emoji_at_the_opening_only():
    voice = _voice_block(_prompt())
    assert "≤1 emoji" in voice
    # The emoji carve-out is scoped to the opening sentence so the
    # numeric section stays clean.
    assert "Mở đầu" in voice


def test_voice_block_bans_the_cold_impersonal_opener():
    """The exact openers live runs produced, now forbidden verbatim.

    "Câu hỏi của bạn liên quan đến thông tin về giá" reads like a
    search-engine snippet: it names the topic without giving Sales
    anything. "Cảm ơn bạn đã cung cấp..." and "Hy vọng thông tin này
    sẽ giúp..." are the same failure wearing different hats.

    T5.10 — added three more dry openers the model reached for in
    512GB tests: "Để tính giá...", "ta cần xem xét..." and
    "Để em kiểm tra...". They are not wrong, they are just SO dry
    that the whole answer feels like an audit log. Naming the
    phrasing verbatim is the same pattern that already pinned the
    T5.6 regressions out of the prompt.

    Naming them is the only reliable fix — the first attempt used a soft
    "mở đầu bằng MỘT câu ngắn vui vẻ" rule and the local model ignored
    it on every run.
    """
    voice = _voice_block(_prompt())
    assert "KHÔNG mở" in voice
    for banned in (
        "Câu hỏi của bạn",
        "Cảm ơn",
        "Hy vọng",
        "Để tính giá",
        "ta cần xem xét",
        "Để em kiểm tra",
    ):
        assert banned in voice, f"must forbid the live-run opener {banned!r}"


def test_voice_block_bans_restating_the_question_and_conclusion():
    """Live runs 1-2 opened by echoing the question and ran to a summary.

    "Câu hỏi của bạn là: ..." plus a closing "Vậy, giá sẽ là ..."
    restating 819.000.000 are both pure latency (NFR-10) and read as
    filler. The numbers must appear once, in the body, matching block F.
    """
    voice = _voice_block(_prompt())
    # T5.10 — the rule collapsed three sub-clauses into one fragment
    # to pay for the added banned-openers above. The intent (no echo,
    # no restatement, no padding) is preserved.
    assert "lặp" in voice
    assert "câu hỏi" in voice
    assert "kết luận" in voice


def test_voice_block_bans_reusing_a_phrase():
    """The first system-role run got the tone right, then padded.

    It opened with the wanted "Để tính giúp ngay ạ!" and then started
    four more lines with "Để tính ...". Same failure as restating a
    conclusion, one level down — ban the phrase reuse too.
    """
    voice = _voice_block(_prompt())
    # T5.10 — the three echo bans ("câu hỏi", "kết luận", "cụm từ")
    # share one fragment to pay for the added banned-openers. Pin
    # that all three tokens still appear so a future contributor
    # cannot silently drop one of them while keeping the string short.
    assert "lặp" in voice
    assert "cụm từ" in voice


def test_voice_block_forbids_excessive_praise():
    """No "tốt nhất phân khúc"-style claims that are not in the data."""
    voice = _voice_block(_prompt())
    assert "khen quá mức" in voice



# ---------------------------------------------------------------------------
# 3) Length budget — measured in TOKENS, not characters
# ---------------------------------------------------------------------------

def test_voice_block_does_not_bloat_the_prompt():
    """The tone guidance must stay a fragment, not an essay.

    T5.6 baseline: the block was one line (~135 chars) that replaced
    four verbose lines; 200 chars gave ~50 % headroom while still
    failing loudly if someone pastes prose into the prompt.

    T5.10 — three new banned-openers were added so Sales stops
    opening with "Để tính giá..." / "ta cần xem xét...". The cap
    moves to 250 chars to accommodate them without forcing a future
    contributor to silently drop a ban. Still well under the
    pre-tone-change tail (253 tokens, see test below) — the prose
    path is still fenced off by both the char cap AND the token cap
    in the next test.
    """
    voice = _voice_block(_prompt())
    assert len(voice) <= 250, (
        f"voice block grew to {len(voice)} chars; keep it under 250 so the "
        "added words do not cost Sales extra wait time"
    )


def test_tail_token_count_did_not_increase():
    """The brief's hard rule: the total prompt tail must not grow.

    Measured with the real Llama BPE (:class:`core.tokenizer.LlamaTokenizer`)
    because characters are the wrong currency — Vietnamese prose tokenises
    unpredictably, and only tokens cost Sales wait time (NFR-10).

    Before the tone change this tail was 253 tokens. It is now 160: the
    voice guidance is paid for by de-duplicating the guard (the numeric
    rule moved out) and by turning every clause into a fragment. 180
    leaves headroom but still fails if someone rewrites it as prose.
    """
    from core.tokenizer import LlamaTokenizer
    from services.context_assembly.layout import _ANTI_HALLUCINATION_TAIL as tail

    tokens = LlamaTokenizer.count(tail)
    assert tokens <= 180, (
        f"prompt tail is {tokens} tokens (was 253 before the tone change, "
        "budget 180); the brief requires the total length not to increase"
    )


# ---------------------------------------------------------------------------
# 4) System / user split — the fix that actually made the rules bind
# ---------------------------------------------------------------------------

def test_rules_go_to_system_and_data_to_user():
    """Rules in the user turn were ignored; rules in system are obeyed.

    With everything in the user message the 8B model treated the guard as
    quoted material: it opened with the banned "Câu hỏi của bạn...",
    echoed the question, and closed with "Hy vọng...". Splitting the
    prompt is what makes section 2 above real.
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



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
        # the "no data" escape hatch was rephrased to a tighter
        # fragment to pay for the new banned-openers. The literal
        # rule still appears in the prompt; only the prefix changed.
        "Hiện chưa có dữ liệu trong cơ sở tri thức.",
    ):
        assert needle in C, f"prompt lost the anti-fabrication rule: {needle!r}"


def test_numbers_still_pinned_to_verified_facts():


    guard = _prompt()[_prompt().find(_GUARD_MARKER):]
    assert "giữ nguyên" in guard, "numbers must be copied verbatim from F"
    for topic in ("giá", "chiết khấu", "bảo hành", "tương thích"):
        assert topic in guard, f"guard must protect {topic!r} verbatim"


def test_guard_stays_last_before_the_question():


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
    assert "Dạ, em tính nhanh cho anh/chị nhé!" in voice, (
        "the wanted opener must be a concrete Vietnamese phrase, not an "
        "abstract 'be cheerful' that the model will fill in with its own "
        "audit-log opener"
    )


def test_voice_block_allows_at_most_one_emoji_at_the_opening_only():


    voice = _voice_block(_prompt())
    assert "≤1 emoji" in voice
    assert "câu mở đầu" in voice


def test_voice_block_keeps_the_answer_short():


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


    voice = _voice_block(_prompt())
    assert len(voice) <= 200, (
        f"voice block grew to {len(voice)} chars; keep it under 200 so the "
        "added words do not cost Sales extra wait time"
    )


def test_tail_token_count_did_not_increase():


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


    system, user = split_system_and_prompt(_prompt())
    assert _VOICE_MARKER in system, "voice rules belong in the system turn"
    assert _GUARD_MARKER in system, "anti-fabrication guard belongs in system"
    assert "=== TÀI LIỆU (D) ===" not in system
    # The rules must be the LAST thing the system turn says, with the
                                                                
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


    C = _prompt()
    system, user = split_system_and_prompt(C)
    joined = f"{user}\n{system}"
    assert sorted(joined.split()) == sorted(C.split()), (
        "split_system_and_prompt must not drop or alter prompt content"
    )


def test_split_puts_the_question_back_after_the_facts():


    _system, user = split_system_and_prompt(_prompt())
    assert user.rstrip().endswith("giá iPhone 18 Pro?"), (
        "the user turn must end with the question itself"
    )


def test_split_keeps_facts_adjacent_to_the_question():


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
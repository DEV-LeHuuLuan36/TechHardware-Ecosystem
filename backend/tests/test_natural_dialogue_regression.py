"""Offline regression for the natural-dialogue Sales assistant.

Every case here replays a real failure of the conversation flow at the
path that actually produced it, with the catalogue rows injected as
fixtures. No LLM call and no MongoDB connection is involved.

Fixtures deliberately use values that differ from the iPhone examples so
a hardcoded answer cannot pass them.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from api.v1 import assistant as asst
from config.assistant_identity import capability_answer
from services.answer_validator import (
    RULE_ARITHMETIC_MISMATCH,
    _money_role_in_expression,
    _normalize_answer_numeric_consistency,
    _verify_multiplication_expressions,
)
from services.assistant_turn.dialogue import (
    no_match_question,
    product_line_question,
    qty_request_text,
    variant_question,
)
from services.assistant_turn.variant_resolution import resolve_variant
from services.conversation_state import ConversationState, resolve_followup


# --- fixtures ---------------------------------------------------------------

# A multi-brand product with several storages and colours.
PHONE_X = {
    "_id": "p-x1",
    "name": "Nova X9 Pro 512GB",
    "brand": "Nova",
    "model_family": "Nova X9 Pro",
    "current_session_id": None,
    "variants": [
        {"variant_sku": "NXP-256-BLK", "storage": "256GB", "color": "Đen",
         "price": 12_000_000.0, "stock_qty": 40},
        {"variant_sku": "NXP-256-SLV", "storage": "256GB", "color": "Bạc",
         "price": 12_500_000.0, "stock_qty": 25},
        {"variant_sku": "NXP-512-SLV", "storage": "512GB", "color": "Bạc",
         "price": 17_000_000.0, "stock_qty": 12},
        {"variant_sku": "NXP-512-BLU", "storage": "512GB", "color": "Xanh",
         "price": 17_400_000.0, "stock_qty": 8},
    ],
}

# A product with exactly one variant: no clarification must be built.
TABLET_Y = {
    "_id": "p-y1",
    "name": "Slate Tab 5 128GB",
    "brand": "Slate",
    "model_family": "Slate Tab 5",
    "current_session_id": None,
    "variants": [
        {"variant_sku": "SLT-128-GRY", "storage": "128GB", "color": "Xám",
         "price": 5_600_000.0, "stock_qty": 60},
    ],
}

# An accessory: no storage dimension at all.
CASE_Z = {
    "_id": "p-z1",
    "name": "Ốp lưng Nova X9 Pro",
    "brand": "Nova",
    "model_family": "Ốp lưng Nova X9 Pro",
    "current_session_id": None,
    "variants": [
        {"variant_sku": "CASE-X9-BLK", "storage": None, "color": "Đen",
         "price": 250_000.0, "stock_qty": 200},
    ],
}

CATALOGUE = {d["_id"]: d for d in (PHONE_X, TABLET_Y, CASE_Z)}


def _state(**kw):
    st = ConversationState()
    st.conversation_id = "conv-reg"
    st.user_id = "u1"
    for k, v in kw.items():
        setattr(st, k, v)
    return st


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    """Every case reads the catalogue from the fixture, never from Mongo."""

    async def _get(_id):
        return CATALOGUE.get(str(_id))

    monkeypatch.setattr(
        "services.conversation_state.product_repo.get_by_id", _get
    )


# --- B: no chip wording, natural questions -----------------------------------

class TestNaturalClarification:
    def test_product_line_question_names_real_rows(self):
        text = product_line_question(
            ["Nova X9 Pro", "Nova X9 Air"], subject="dòng Nova X9"
        )
        assert "Nova X9 Pro" in text and "Nova X9 Air" in text
        assert "bên dưới" not in text.lower()
        assert "lựa chọn" not in text.lower()

    def test_variant_question_lists_only_real_attributes(self):
        text = variant_question(
            field_name="storage",
            product_name="Nova X9 Pro",
            candidates=PHONE_X["variants"],
        )
        assert "256GB" in text and "512GB" in text
        assert "bên dưới" not in text.lower()

    def test_variant_question_never_invents_storage_for_accessory(self):
        text = variant_question(
            field_name="storage",
            product_name="Ốp lưng Nova X9 Pro",
            candidates=CASE_Z["variants"],
        )
        assert "GB" not in text.upper().replace("NOVA", "")

    def test_no_match_question_lists_available_values(self):
        text = no_match_question(
            product_name="Nova X9 Pro",
            given="1TB",
            available=["256GB · Đen", "512GB · Bạc"],
        )
        assert "1TB" in text and "512GB" in text

    def test_qty_request_is_a_question(self):
        text = qty_request_text(variant_label="bản này")
        assert text.endswith("?")
        assert "bên dưới" not in text.lower()

    def test_backend_never_emits_chip_wording(self):
        source = open(
            "api/v1/assistant.py", encoding="utf-8"
        ).read()
        assert "Em để các lựa chọn" not in source
        assert "Em để các dòng máy" not in source


# --- C: state carry-over across turns ---------------------------------------

class TestStateCarryOver:
    async def test_qty_change_keeps_the_confirmed_variant(self):
        st = _state(
            active_product_id="p-x1",
            active_product_name="Nova X9 Pro 512GB",
            confirmed_storage="512GB",
            confirmed_color="Bạc",
            confirmed_variant_sku="NXP-512-SLV",
            pending_clarification="qty",
        )
        out = await resolve_followup(state=st, raw_query="Đổi thành 3 chiếc")
        assert out["qty_override"] == 3
        assert out["storage_override"] == "512GB"
        assert out["color_override"] == "Bạc"
        assert out["resolved"] is True

    async def test_variant_and_qty_change_in_one_turn(self):
        """“512GB màu Bạc, vẫn lấy 3 chiếc” updates both, asks nothing."""
        st = _state(
            active_product_id="p-x1",
            active_product_name="Nova X9 Pro 512GB",
            confirmed_storage="256GB",
            confirmed_color="Đen",
            confirmed_variant_sku="NXP-256-BLK",
            pending_clarification="qty",
        )
        out = await resolve_followup(
            state=st, raw_query="Đổi sang 512GB màu Bạc, vẫn lấy 3 chiếc"
        )
        assert out["qty_override"] == 3
        assert out["storage_override"] == "512GB"
        assert out["color_override"] == "Bạc"

    async def test_bare_digit_is_qty_only_while_waiting_for_qty(self):
        st = _state(
            active_product_id="p-x1",
            active_product_name="Nova X9 Pro 512GB",
            confirmed_storage="512GB",
            confirmed_color="Bạc",
            confirmed_variant_sku="NXP-512-SLV",
            pending_clarification="qty",
        )
        out = await resolve_followup(state=st, raw_query="2")
        assert out["qty_override"] == 2

    async def test_bare_digit_outside_qty_state_is_not_a_quantity(self):
        st = _state(
            active_product_id="p-x1",
            active_product_name="Nova X9 Pro 512GB",
            confirmed_storage="256GB",
            confirmed_color="Đen",
            confirmed_variant_sku="NXP-256-BLK",
            pending_clarification="variant",
        )
        out = await resolve_followup(state=st, raw_query="2")
        assert out.get("qty_override") is None

    async def test_new_turn_facts_win_over_the_saved_ones(self):
        st = _state(
            active_product_id="p-x1",
            active_product_name="Nova X9 Pro 512GB",
            confirmed_storage="256GB",
            confirmed_color="Đen",
            confirmed_variant_sku="NXP-256-BLK",
            pending_clarification=None,
        )
        out = await resolve_followup(state=st, raw_query="chuyển sang 512GB")
        assert out["storage_override"] == "512GB"

    async def test_unknown_storage_is_not_silently_swapped(self):
        st = _state(
            active_product_id="p-x1",
            active_product_name="Nova X9 Pro 512GB",
            confirmed_storage="256GB",
            confirmed_color="Đen",
            confirmed_variant_sku="NXP-256-BLK",
            pending_clarification=None,
        )
        out = await resolve_followup(state=st, raw_query="chuyển sang 1TB")
        assert out.get("storage_override") in (None, "256GB")

    async def test_new_conversation_inherits_nothing(self):
        st = _state(conversation_id="conv-new")
        out = await resolve_followup(state=st, raw_query="3 chiếc")
        assert out.get("qty_override") is None
        assert out.get("active_product_id") is None


# --- D: resolver never invents a variant -------------------------------------

class TestVariantResolution:
    def test_storage_and_colour_pick_exactly_one_row(self):
        res = resolve_variant(
            product=PHONE_X,
            storage_tokens=["512GB"],
            color_tokens=["Bạc"],
            needs_variant_facts=True,
        )
        assert res.resolved
        assert res.variant["variant_sku"] == "NXP-512-SLV"

    def test_missing_colour_asks_in_words(self):
        res = resolve_variant(
            product=PHONE_X,
            storage_tokens=["512GB"],
            color_tokens=[],
            needs_variant_facts=True,
        )
        assert res.needs_clarification
        assert res.field_name == "color"

    def test_single_variant_product_needs_no_clarification(self):
        res = resolve_variant(
            product=TABLET_Y,
            storage_tokens=[],
            color_tokens=[],
            needs_variant_facts=True,
        )
        assert res.resolved
        assert res.variant["variant_sku"] == "SLT-128-GRY"

    def test_accessory_without_storage_resolves(self):
        res = resolve_variant(
            product=CASE_Z,
            storage_tokens=[],
            color_tokens=["Đen"],
            needs_variant_facts=True,
        )
        assert res.resolved
        assert res.variant["variant_sku"] == "CASE-X9-BLK"

    def test_unknown_storage_reports_no_match(self):
        res = resolve_variant(
            product=PHONE_X,
            storage_tokens=["1TB"],
            color_tokens=[],
            needs_variant_facts=True,
        )
        assert res.status == "no_match"
        assert res.needs_clarification


# --- D: arithmetic is checked on both operands and the result ---------------

class TestArithmeticVerification:
    def _pricing(self, **kw):
        base = {
            "qty": 3,
            "list_price": 15_000_000.0,
            "unit_price_after_discount": 15_000_000.0,
            "total_price": 45_000_000.0,
            "data_error": False,
            "discontinued": False,
        }
        base.update(kw)
        return base

    def test_correct_expression_passes(self):
        findings = _verify_multiplication_expressions(
            "Phép tính: 3 × 15.000.000đ = 45.000.000đ",
            [self._pricing()],
        )
        assert findings == []

    def test_wrong_operand_is_rejected(self):
        findings = _verify_multiplication_expressions(
            "Phép tính: 3 × 90.000.000đ = 45.000.000đ",
            [self._pricing()],
        )
        assert findings
        assert findings[0].rule == RULE_ARITHMETIC_MISMATCH
        assert findings[0].field == "unit_price_vnd"

    def test_wrong_result_is_rejected(self):
        findings = _verify_multiplication_expressions(
            "Phép tính: 3 × 15.000.000đ = 90.000.000đ",
            [self._pricing()],
        )
        assert findings
        assert findings[0].field == "total_price_vnd"

    def test_wrong_quantity_is_rejected(self):
        findings = _verify_multiplication_expressions(
            "Phép tính: 9 × 15.000.000đ = 45.000.000đ",
            [self._pricing()],
        )
        assert findings
        assert findings[0].field == "qty"

    def test_quote_facts_state_the_multiplication(self):
        priced = SimpleNamespace(
            list_price=15_000_000.0,
            discount_percent=0.0,
            price_list_promo=False,
            tier_min_qty=1,
            tier_max_qty=9,
            unit_price_after_discount=15_000_000.0,
            total_price=45_000_000.0,
        )
        facts = asst._build_quote_facts(
            display="Nova X9 Pro 512GB Bạc",
            sku="NXP-512-SLV",
            qty=3,
            priced=priced,
            stock=SimpleNamespace(stock_qty=12, enough=True),
            approx=False,
        )
        assert "3" in facts and "45.000.000" in facts
        assert "×" in facts


class TestExpressionOperandsAreNotRewritten:
    """A correct equation must survive the numeric normalizer untouched.

    The live bug: "Tổng tiền cho 3 chiếc là 3 × 30.000.000đ = 90.000.000đ"
    was classified as a *total* mention, rewritten to 90.000.000đ and
    then rejected as a broken equation, so a correct draft fell back.
    """

    def _draft(self) -> str:
        return (
            "Giá niêm yết của sản phẩm này là 15.000.000đ/chiếc. "
            "Tổng tiền cho 3 chiếc là 3 × 15.000.000đ = 45.000.000đ."
        )

    def _pricing(self):
        return [{
            "qty": 3,
            "list_price": 15_000_000.0,
            "unit_price_after_discount": 15_000_000.0,
            "total_price": 45_000_000.0,
            "data_error": False,
            "discontinued": False,
        }]

    def _fblock(self) -> str:
        return (
            "- Đơn giá: 15.000.000đ/chiếc\n"
            "- Số lượng: 3 chiếc\n"
            "- Tổng tiền: 45.000.000đ\n"
        )

    def test_leading_total_keyword_does_not_rebind_the_unit_operand(self):
        role = _money_role_in_expression(
            self._draft(),
            self._draft().index("15.000.000đ ="),
            self._draft().index("15.000.000đ =") + len("15.000.000đ"),
        )
        assert role == "unit"

    def test_equation_survives_the_normalizer_unchanged(self):
        corrected, findings = _normalize_answer_numeric_consistency(
            self._draft(), self._fblock(),
            structured_pricing_results=self._pricing(),
        )
        assert "3 × 15.000.000đ = 45.000.000đ" in corrected
        assert not [
            f for f in findings
            if f.rule == RULE_ARITHMETIC_MISMATCH
        ]

    def test_correct_equation_is_not_rejected_after_normalization(self):
        corrected, _ = _normalize_answer_numeric_consistency(
            self._draft(), self._fblock(),
            structured_pricing_results=self._pricing(),
        )
        findings = _verify_multiplication_expressions(
            corrected, self._pricing(),
        )
        assert findings == []

    def test_equals_sign_is_not_swallowed_by_the_unit_suffix(self):
        corrected, _ = _normalize_answer_numeric_consistency(
            "Tổng tiền cho 3 chiếc là 3 × 99.000.000đ = 45.000.000đ.",
            self._fblock(),
            structured_pricing_results=self._pricing(),
        )
        assert "==" not in corrected


# --- B: greeting and capability come from the config -------------------------

class TestIdentityAndCapability:
    def test_capability_query_is_recognised(self):
        assert asst._is_capability_query("Chào bạn, bạn hỗ trợ được gì?")
        assert asst._is_capability_query("bạn làm được gì")
        assert not asst._is_capability_query("iPhone 18 Pro giá bao nhiêu?")
        assert not asst._is_capability_query("còn hàng không")

    def test_capability_answer_lists_the_configured_capabilities(self):
        answer = capability_answer()
        assert "tra cứu sản phẩm" in answer
        assert "báo giá" in answer

    def test_greeting_with_capability_question_is_not_a_pure_greeting(self):
        """The old bug: the greeting branch swallowed the question."""
        assert asst._is_pure_greeting("chào bạn")
        assert not asst._is_pure_greeting("Chào bạn, bạn hỗ trợ được gì?")

    def test_capability_query_is_not_refused_as_out_of_scope(self):
        query = "Chào bạn, bạn hỗ trợ được gì?"
        assert asst._is_capability_query(query)
        assert not asst._is_pure_greeting(query)


# --- B: pending clarification is answerable with plain text ------------------

class TestPendingSelectionByText:
    async def test_text_answer_is_not_blocked_by_a_missing_option_id(self):
        st = _state(
            pending_clarification="variant",
            pending_clarification_id="clar-1",
            candidate_variants=PHONE_X["variants"],
            active_product_id="p-x1",
            active_product_name="Nova X9 Pro",
            confirmed_storage=None,
            confirmed_color=None,
        )
        from services.context_assembly.extractor import extract as extract_entities

        entities = extract_entities("512GB màu Bạc")
        status, info = await asst._resolve_pending_selection(
            state=st,
            entities=entities,
            raw_query="512GB màu Bạc",
            product_repo=None,
        )
        # No option_id was sent: the turn must still resolve by text.
        assert status in ("resolved", "ambiguous")
        if status == "resolved":
            assert info["variant"]["variant_sku"] == "NXP-512-SLV"


# --- E: the fallback must not dump the whole catalogue ----------------------

FBLOCK = "\n".join([
    "[SỰ KIỆN ĐÃ XÁC MINH — nguồn: snapshot v8]",
    "--- BẢO HÀNH ---",
    'Bảo hành "Nova X9 Pro 512GB": 12 tháng chính hãng.',
    'Bảo hành "Slate Tab 5 128GB": 12 tháng chính hãng.',
    "--- TỒN KHO ---",
    'Đủ tồn kho: "Nova X9 Pro 512GB" còn 40 máy, đơn 1 máy → OK.',
    'Đủ tồn kho: "Slate Tab 5 128GB" còn 60 máy, đơn 1 máy → OK.',
    "--- GIÁ & CHIẾT KHẤU ---",
    "Giá NXP-256-BLK / 256GB / Đen: 12.000.000đ/sp, còn 40 máy",
    "Giá SLT-128-GRY / 128GB / Xám: 5.600.000đ/sp, còn 60 máy",
    "Chiết khấu 0% (áp dụng cho đơn từ 1 đến 9 chiếc).",
])


class TestScopedFallback:
    def test_only_the_resolved_product_survives(self):
        from services.answer_validator import _scope_fblock_to_product

        out = _scope_fblock_to_product(
            FBLOCK, product_name="Nova X9 Pro 512GB",
            variant_skus=["NXP-256-BLK"],
        )
        assert "Nova X9 Pro 512GB" in out
        assert "Slate Tab 5 128GB" not in out
        assert "SLT-128-GRY" not in out

    def test_the_quote_fact_without_a_product_is_kept(self):
        from services.answer_validator import _scope_fblock_to_product

        out = _scope_fblock_to_product(
            FBLOCK, product_name="Nova X9 Pro 512GB",
            variant_skus=["NXP-256-BLK"],
        )
        assert "Chiết khấu" in out

    def test_scoping_without_a_product_keeps_everything(self):
        from services.answer_validator import _scope_fblock_to_product

        out = _scope_fblock_to_product(FBLOCK, product_name="")
        assert "Slate Tab 5 128GB" in out

    async def test_fallback_answer_names_one_product_only(self):
        st = _state(active_product_name="Nova X9 Pro 512GB")
        out = await asst._scoped_fallback_facts(
            f_block_text=FBLOCK,
            primary_product=PHONE_X,
            state=st,
            variant_skus=["NXP-256-BLK"],
            grounded_lines=[],
        )
        assert "Nova X9 Pro" in out
        assert "Slate Tab 5" not in out


class TestWarrantyNamesTheConfirmedVariant:
    """The catalogue row carries the base name, not the variant.

    A customer who switched to 512GB must not be told about the 256GB
    row the catalogue file happens to be named after.
    """

    def test_warranty_label_appends_the_confirmed_variant(self):
        out = asst._label_warranty_variant(
            "Nova X9 Pro 256GB được bảo hành chính hãng 12 tháng.",
            product_name="Nova X9 Pro 256GB",
            confirmed_variant_sku="NXP-512-SLV",
            variants=PHONE_X["variants"],
        )
        assert out == (
            "Nova X9 Pro — 512GB · Bạc được bảo hành chính hãng 12 tháng."
        )

    def test_without_a_confirmed_variant_the_name_is_untouched(self):
        original = "Nova X9 Pro 256GB được bảo hành chính hãng 12 tháng."
        out = asst._label_warranty_variant(
            original,
            product_name="Nova X9 Pro 256GB",
            confirmed_variant_sku="",
            variants=PHONE_X["variants"],
        )
        assert out == original

    def test_an_unknown_sku_leaves_the_name_untouched(self):
        original = "Nova X9 Pro 256GB được bảo hành chính hãng 12 tháng."
        out = asst._label_warranty_variant(
            original,
            product_name="Nova X9 Pro 256GB",
            confirmed_variant_sku="NXP-UNKNOWN",
            variants=PHONE_X["variants"],
        )
        assert out == original


# --- E: the model must not answer with a script ----------------------------

class TestScriptLeak:
    def test_a_script_answer_is_refused(self):
        assert asst._is_template_leak(
            "Câu hỏi: Có những hãng điện thoại nào?\n\n"
            "Đáp: Chúng tôi có: Apple, Samsung."
        )

    def test_a_role_play_answer_is_refused(self):
        assert asst._is_template_leak(
            "Khách hàng: iPhone 18 Pro giá bao nhiêu?\n"
            "Tôi: Dạ 38.990.000đ ạ."
        )

    def test_a_normal_answer_is_kept(self):
        assert not asst._is_template_leak(
            "Giá niêm yết của iPhone 18 Pro 256GB Đen là 38.990.000đ."
        )

    def test_the_word_inside_a_sentence_is_kept(self):
        """A reply that mentions the word is not a script header."""
        assert not asst._is_template_leak(
            "Em đã trả lời: giá niêm yết là 38.990.000đ."
        )

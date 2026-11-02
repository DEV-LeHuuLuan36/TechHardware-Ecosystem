"""Branch A/B streaming gate (pure unit, no DB/Ollama)."""
from __future__ import annotations

from types import SimpleNamespace

from services.streaming_validator import (
    STREAM_FALLBACK_NOTICE,
    STREAM_MISMATCH_NOTICE,
    STREAM_NEGATION_NOTICE,
    STREAM_REPLACEMENT_LABEL,
    STREAM_RETRACTED_LABEL,
    StreamCheckContext,
    check_unit,
    corrected_prefix_matches,
    extract_complete_units,
    partition_in_order,
    remainder_negates_prefix,
    resolve_stream_final,
    verified_replacement_for,
)


def _ctx() -> StreamCheckContext:
    seg = SimpleNamespace(
        source_type="product",
        source_id="p1",
        title="Phone",
        version_no=None,
        original_order_index=1,
        token_count=10,
        text="Phone 8GB 128GB",
        specs=[],
        variants=[],
        variant_sku="SKU-1",
    )
    build = SimpleNamespace(segments=[seg], C="", id="b1", snapshot_version=1)
    return StreamCheckContext(build=build, f_block_text="", pricing_results=[])


def _two_product_ctx() -> StreamCheckContext:
    def _seg(pid: str, title: str) -> SimpleNamespace:
        return SimpleNamespace(
            source_type="product",
            source_id=pid,
            title=title,
            version_no=None,
            original_order_index=1,
            token_count=10,
            text=f"{title} 8GB 128GB",
            specs=[],
            variants=[],
            variant_sku=f"SKU-{pid}",
        )

    build = SimpleNamespace(
        segments=[_seg("p1", "Phone A"), _seg("p2", "Phone B")],
        C="",
        id="b1",
        snapshot_version=1,
    )
    return StreamCheckContext(
        build=build, f_block_text="", pricing_results=[],
        target_product_ids=["p1"], target_variant_skus=[],
    )


class TestExtractUnits:
    def test_price_with_dots_never_splits(self):
        units, rem = extract_complete_units("Gia 27.290.900d. Tong: 55 tr")
        assert units == ["Gia 27.290.900d. "]
        assert rem == "Tong: 55 tr"

    def test_newline_boundary(self):
        units, rem = extract_complete_units("Dong mot\nDong hai\nduoi")
        assert units == ["Dong mot\n", "Dong hai\n"]
        assert rem == "duoi"

    def test_empty_buffer(self):
        assert extract_complete_units("") == ([], "")


class TestCheckUnit:
    def test_reasoning_echo_is_hold(self):
        st, _, reason = check_unit("Suy luan: chon mau nay. ", _ctx())
        assert st == "HOLD"
        assert reason == "reasoning_or_fblock_echo"

    def test_cart_total_with_money_is_hold(self):
        st, _, reason = check_unit("Tong cong 55.000.000d. ", _ctx())
        assert st == "HOLD"
        assert reason == "cart_total_needs_full"

    def test_plain_sentence_passes_without_future(self):
        st, text, _ = check_unit("Xin chao ban. ", _ctx())
        assert st in ("PASS", "CORRECTED")
        assert text.strip()


class TestHoldInMiddle:
    def test_unit3_never_overtakes_unit2(self):
        ctx = _ctx()
        units = [
            "Xin chao ban. ",
            "Tong cong 55.000.000d. ",
            "Hen gap lai. ",
        ]
        emitted, held = partition_in_order(units, ctx)
        assert len(emitted) == 1
        assert "".join(emitted).strip() != ""
        assert held == units[1:]
        assert "".join(emitted + held) == "".join(units)

    def test_nothing_lost_or_duplicated(self):
        ctx = _ctx()
        units = ["Xin chao ban. ", "Tong cong 55.000.000d. ", "Hen gap lai. "]
        emitted, held = partition_in_order(units, ctx)
        assert emitted + held != sorted(emitted + held)
        assert "".join(emitted + held) == "".join(units)
        assert len("".join(emitted + held)) == len("".join(units))


class TestCrossUnitRelations:
    def test_conditional_is_hold(self):
        st, _, reason = check_unit("Neu ban mua 2 chiec, gia se tot hon. ", _ctx())
        assert st == "HOLD"
        assert reason == "conditional_needs_full"

    def test_negation_is_hold(self):
        st, _, reason = check_unit(
            "Nhung thuc ra khong ap dung cho mau nay. ", _ctx()
        )
        assert st == "HOLD"
        assert reason == "negation_needs_full"

    def test_anaphora_is_hold(self):
        st, _, reason = check_unit("Mau nay con hang. ", _ctx())
        assert st == "HOLD"
        assert reason == "anaphora_needs_full"

    def test_product_switch_is_hold(self):
        ctx = _two_product_ctx()
        st, _, reason = check_unit("Phone B gia tot. ", ctx)
        assert st == "HOLD"
        assert reason == "product_switch_needs_full"

    def test_on_target_product_not_flagged_as_switch(self):
        ctx = _two_product_ctx()
        st, _, reason = check_unit("Phone A gia tot. ", ctx)
        assert reason != "product_switch_needs_full"

    def test_multiline_qty_total_is_hold(self):
        st, _, reason = check_unit("Lay 2 chiec gia 55.000.000d. ", _ctx())
        assert st == "HOLD"
        assert reason == "cart_total_needs_full"


class TestPrefixLock:
    def test_empty_prefix_matches(self):
        assert corrected_prefix_matches("anything", "") is True

    def test_conflict_detected(self):
        assert corrected_prefix_matches("XYZ", "abc") is False
        assert corrected_prefix_matches("abcDEF", "abc") is True


class TestPrefixConflict:
    def test_fallback_keeps_prefix_with_notice(self):
        display, kind, warnings = resolve_stream_final(
            "Gia tot. ", "FALLBACK", "F-block verbatim", ["w1"]
        )
        assert kind == "fallback"
        assert display.startswith("Gia tot. ")
        assert STREAM_FALLBACK_NOTICE in display
        assert STREAM_RETRACTED_LABEL in display
        assert "F-block verbatim" not in display
        assert verified_replacement_for("fallback", "FALLBACK", "F-block verbatim") is None
        assert any("fallback" in w for w in warnings)

    def test_mismatch_keeps_prefix_with_notice(self):
        display, kind, warnings = resolve_stream_final(
            "abc", "CORRECTED", "XYZ", []
        )
        assert kind == "prefix_mismatch"
        assert display.startswith("abc")
        assert "XYZ" not in display
        assert STREAM_MISMATCH_NOTICE in display
        assert STREAM_RETRACTED_LABEL in display
        assert verified_replacement_for("prefix_mismatch", "CORRECTED", "XYZ") == "XYZ"
        assert verified_replacement_for("prefix_mismatch", "FALLBACK", "XYZ") is None
        assert any("prefix_mismatch" in w for w in warnings)

    def test_suffix_negation_flagged_not_silently_appended(self):
        prefix = "Gia tot. "
        final = "Gia tot. Nhung thuc ra khong ap dung. "
        assert remainder_negates_prefix(final, prefix) is True
        display, kind, warnings = resolve_stream_final(
            prefix, "CORRECTED", final, []
        )
        assert kind == "suffix_negation"
        assert display.startswith(prefix)
        assert STREAM_NEGATION_NOTICE in display
        assert STREAM_RETRACTED_LABEL in display
        assert "khong ap dung" not in display
        assert verified_replacement_for("suffix_negation", "CORRECTED", final) is None
        assert any("suffix_negates" in w for w in warnings)

    def test_clean_match_returns_validator_answer(self):
        display, kind, _ = resolve_stream_final(
            "Xin chao. ", "CORRECTED", "Xin chao. Hen gap lai.", []
        )
        assert kind == "none"
        assert display == "Xin chao. Hen gap lai."


class TestFinalEnvelopeDefaults:
    def test_deterministic_final_defaults_to_branch_b(self):
        from api.v1.assistant import _response_to_envelope_dict
        from schemas import AssistantAskResponse

        resp = AssistantAskResponse(
            answer="Xin chao",
            citations=[],
            context_build_id="greeting",
            outcome="OK",
            mode="FALLBACK",
            snapshot_version=1,
            latency_ms=5,
        )
        env = _response_to_envelope_dict(resp)
        assert env["stream_branch"] == "B"
        assert env["stream_mode"] == "gated_full"

    def test_sse_final_carries_done_true(self):
        import api.v1.assistant as asst

        src = open(asst.__file__, encoding="utf-8").read()
        assert 'envelope.setdefault("done", True)' in src

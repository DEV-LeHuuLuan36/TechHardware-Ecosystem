"""Branch A/B streaming gate (pure unit, no DB/Ollama)."""
from __future__ import annotations

from types import SimpleNamespace

from services.streaming_validator import (
    StreamCheckContext,
    check_unit,
    corrected_prefix_matches,
    extract_complete_units,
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


class TestPrefixLock:
    def test_empty_prefix_matches(self):
        assert corrected_prefix_matches("anything", "") is True

    def test_conflict_detected(self):
        assert corrected_prefix_matches("XYZ", "abc") is False
        assert corrected_prefix_matches("abcDEF", "abc") is True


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
        )
        env = _response_to_envelope_dict(resp)
        assert env["stream_branch"] == "B"
        assert env["stream_mode"] == "gated_full"

    def test_sse_final_carries_done_true(self):
        import api.v1.assistant as asst

        src = open(asst.__file__, encoding="utf-8").read()
        assert 'envelope.setdefault("done", True)' in src

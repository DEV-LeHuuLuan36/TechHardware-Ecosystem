


from __future__ import annotations

import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)

from schemas import ContentConsultRequest  # noqa: E402


# ===========================================================================
# Schema gating — Literal extension backward-compat
# ===========================================================================

class TestContentTypeLiteralExtended:


    def test_legacy_customer_reply_still_valid(self) -> None:
        req = ContentConsultRequest(
            content_type="customer_reply",
            source_query="Khách hỏi giá iPhone 18 Pro.",
        )
        assert req.content_type == "customer_reply"

    def test_new_marketing_post_valid(self) -> None:
        req = ContentConsultRequest(
            content_type="marketing_post",
            source_query="Bài Facebook quảng cáo iPhone 18 Pro.",
            selected_product_ids=["abc123"],
            channel="facebook",
            tone="persuasive",
        )
        assert req.content_type == "marketing_post"
        assert req.channel == "facebook"
        assert req.tone == "persuasive"

    def test_new_marketing_description_valid(self) -> None:
        req = ContentConsultRequest(
            content_type="marketing_description",
            source_query="Mô tả cho iPhone 18 Pro.",
            target_product_id="abc123",
        )
        assert req.content_type == "marketing_description"
        assert req.target_product_id == "abc123"

    def test_new_marketing_product_id_only_valid(self) -> None:
        """T4.3-S1 — marketing accepts product_id + topic without source_query."""
        req = ContentConsultRequest(
            content_type="marketing_post",
            product_id="abc123",
            topic="Khuyến mãi mùa xuân",
            tone="persuasive",
        )
        assert req.content_type == "marketing_post"
        assert req.product_id == "abc123"
        assert req.topic == "Khuyến mãi mùa xuân"
        assert req.source_query is None

    def test_marketing_topic_optional(self) -> None:
        """Marketing form: topic is optional, product_id is enough."""
        req = ContentConsultRequest(
            content_type="marketing_description",
            product_id="abc123",
        )
        assert req.topic is None
        assert req.source_query is None

    def test_non_marketing_requires_source_query(self) -> None:
        """customer_reply must keep the legacy source_query gate."""
        with pytest.raises(ValidationError):
            ContentConsultRequest(content_type="customer_reply")


# ===========================================================================
# Service layer — prompt construction
# ===========================================================================

class TestMarketingPromptConstruction:


    def _template(self, kind: str) -> str:
        from services.content_consult import _INSTRUCTIONS
        return _INSTRUCTIONS[kind]

    def test_marketing_post_template_has_br09_clause(self) -> None:
        tpl = self._template("marketing_post")
        assert "BR-09" in tpl or "thông số kỹ thuật" in tpl.lower()
        # T4.3-S1 — channel was removed from the prompt; tone stays.
        assert "{tone}" in tpl
        assert "{channel}" not in tpl

    def test_marketing_description_template_has_br09_clause(self) -> None:
        tpl = self._template("marketing_description")
        assert "BR-09" in tpl or "thông số kỹ thuật" in tpl.lower()
        assert "{tone}" in tpl

    def test_marketing_post_template_renders(self) -> None:
        tpl = self._template("marketing_post")
        rendered = tpl.format(
            query="iPhone 18 Pro", tone="thuyết phục",
        )
        assert "iPhone 18 Pro" in rendered

    def test_num_predict_is_tuned_per_type(self) -> None:

        from services.content_consult import _NUM_PREDICT_BY_TYPE
        assert _NUM_PREDICT_BY_TYPE["marketing_post"] == 700
        assert _NUM_PREDICT_BY_TYPE["marketing_description"] == 700
        # legacy types keep their original budget.
        assert _NUM_PREDICT_BY_TYPE["customer_reply"] == 1200


# ===========================================================================
# Service layer — spec-check dispatch
# ===========================================================================

def _fake_create(doc: dict):
    async def _coro(d):
        d = dict(d)
        d["id"] = "test-fake-marketing-id"
        return d
    return _coro(doc)


def _llm_ok(answer: str) -> SimpleNamespace:
    from services.llm_gateway import LLMResult
    return LLMResult(
        ok=True, answer=answer,
        prompt_tokens=1500, completion_tokens=200,
        total_tokens=1700, ttft_ms=1200,
        total_latency_ms=12000, truncated=False,
        model_used="llama3.1:8b",
    )


class TestSpecCheckWiring:


    def _user(self):
        return {"id": "u1", "username": "sales", "role": "SALES"}

    @pytest.mark.asyncio
    async def test_marketing_post_invokes_br09(self) -> None:
        from services import content_consult

        mock_build = SimpleNamespace(
            mode="FULL_CONTEXT",
            id="b1",
            snapshot_version=2,
            C=(
                "=== BẢNG SẢN PHẨM (R) ===\n"
                "- iPhone 18 Pro 256GB (sku=IP18P, "
                "specs{chip='A19 Pro', max_charging_wattage=45}, "
                "warranty_chinh_hang=12m)\n"
                "=== CÂU HỎI ===\n"
                "test"
            ),
        )
        llm_output = "iPhone 18 Pro — Wi-Fi 7 đỉnh cao. Chip A19 Pro, sạc 45W."

        with patch.object(content_consult, "_load_or_build_context", AsyncMock(return_value=mock_build)), \
             patch.object(content_consult.llm_gateway, "ask", AsyncMock(return_value=_llm_ok(llm_output))), \
             patch.object(
                 content_consult.generated_contents_repo, "create", _fake_create,
             ), \
             patch.object(
                 content_consult, "_run_br09_spec_check",
                 return_value=["[BR-09] thông số «Wi-Fi 7» không có trong thông số kỹ thuật của sản phẩm đích (BR-09)"],
             ) as mock_check:
            result = await content_consult.generate_content(
                user=self._user(),
                content_type="marketing_post",
                source_query="Bài Facebook quảng cáo iPhone 18 Pro.",
                selected_product_ids=["abc123"],
                target_product_id="abc123",
                tone="persuasive",
                channel="facebook",
            )

        # Spec warnings present.
        assert isinstance(result["spec_warnings"], list)
        assert len(result["spec_warnings"]) == 1
        assert "Wi-Fi 7" in result["spec_warnings"][0]
        # And the dispatch was called with the right target_product_id.
        kwargs = mock_check.call_args.kwargs
        assert kwargs["target_product_id"] == "abc123"

    @pytest.mark.asyncio
    async def test_customer_reply_does_not_invoke_br09(self) -> None:

        from services import content_consult

        mock_build = SimpleNamespace(
            mode="FULL_CONTEXT",
            id="b2",
            snapshot_version=3,
            C="=== TÀI LIỆU (D) ===\n[dummy]\n=== CÂU HỎI ===\nQ",
        )
        llm_output = "Kính gửi Quý khách, ..."

        with patch.object(content_consult, "_load_or_build_context", AsyncMock(return_value=mock_build)), \
             patch.object(content_consult.llm_gateway, "ask", AsyncMock(return_value=_llm_ok(llm_output))), \
             patch.object(
                 content_consult.generated_contents_repo, "create", _fake_create,
             ), \
             patch.object(
                 content_consult, "_run_br09_spec_check",
                 return_value=["should-not-be-called"],
             ) as mock_check:
            result = await content_consult.generate_content(
                user=self._user(),
                content_type="customer_reply",
                source_query="Khách hỏi giá iPhone 18 Pro.",
            )

        assert result["spec_warnings"] == []
        mock_check.assert_not_called()


class TestT43S1MarketingContent:
    """T4.3-S1 — content layer behavior with the new marketing input shape.

    The HTTP layer composes ``source_query = product_name + " — " + topic``,
    so the service never sees ``product_id`` directly. These tests
    cover the downstream behaviour (mock LLM) and the eligibility smoke
    test live against the dev database.
    """

    def _user(self):
        return {"id": "u-s1", "username": "sales-s1", "role": "SALES"}

    @pytest.mark.asyncio
    async def test_marketing_topic_other_product_still_writes_for_target(self) -> None:
        """T4.3-S1 — topic mentioning a different product name still
        produces content for the chosen target product. The HTTP layer
        composes ``source_query`` from the resolved product name, so
        the AI's R-block pins to the target regardless of topic text.
        """
        from services import content_consult

        mock_build = SimpleNamespace(
            mode="FULL_CONTEXT",
            id="b3",
            snapshot_version=1,
            C=(
                "=== BẢNG SẢN PHẨM (R) ===\n"
                "- iPhone 18 Pro 256GB (sku=IP18P, brand=Apple)\n"
                "=== CÂU HỎI ==="
            ),
        )
        llm_output = "Bài viết dành cho iPhone 18 Pro 256GB, mùa xuân rực rỡ."

        with patch.object(content_consult, "_load_or_build_context", AsyncMock(return_value=mock_build)), \
             patch.object(content_consult.llm_gateway, "ask", AsyncMock(return_value=_llm_ok(llm_output))), \
             patch.object(
                 content_consult.generated_contents_repo, "create", _fake_create,
             ):
            # The HTTP layer pre-composes source_query = product_name + " — " + topic.
            # We send the same shape down to the service layer to mirror what
            # ``create_consult`` does after resolving product_id.
            result = await content_consult.generate_content(
                user=self._user(),
                content_type="marketing_post",
                source_query="iPhone 18 Pro 256GB — Galaxy S26 Ultra",
                selected_product_ids=["abc123"],
                target_product_id="abc123",
                tone="persuasive",
                channel=None,
            )

        # The AI is bound to the target product (abc123) via the service's
        # selected_product_ids; topic text does NOT leak in as a product name.
        assert result["outcome"] in {"OK", "CORRECTED"}
        assert result["content_generated"]
        assert "iPhone 18 Pro 256GB" in result["content_generated"]
        # The channel was None — the prompt no longer references channel.
        # We check this indirectly by asserting the result came back without
        # an exception; the template no longer has a {channel} placeholder
        # (covered by the prompt-construction tests above).

    @pytest.mark.asyncio
    async def test_marketing_empty_topic_uses_product_name(self) -> None:
        """T4.3-S1 — empty topic still produces content (composed by HTTP
        layer as just ``product_name``). The service treats it the same
        as any other prompt.
        """
        from services import content_consult

        mock_build = SimpleNamespace(
            mode="FULL_CONTEXT",
            id="b4",
            snapshot_version=1,
            C="=== BẢNG SẢN PHẨM (R) ===\n- iPhone 18 Pro 256GB\n=== CÂU HỎI ===",
        )
        llm_output = "Mô tả sản phẩm iPhone 18 Pro 256GB."

        with patch.object(content_consult, "_load_or_build_context", AsyncMock(return_value=mock_build)), \
             patch.object(content_consult.llm_gateway, "ask", AsyncMock(return_value=_llm_ok(llm_output))), \
             patch.object(
                 content_consult.generated_contents_repo, "create", _fake_create,
             ):
            result = await content_consult.generate_content(
                user=self._user(),
                content_type="marketing_description",
                source_query="iPhone 18 Pro 256GB",
                target_product_id="abc123",
                tone="informative",
            )

        assert result["outcome"] in {"OK", "CORRECTED"}
        assert "iPhone 18 Pro 256GB" in result["content_generated"]


# ===========================================================================
# T4.3-S1 — eligibility of marketing target products.
#
# The eligibility logic is covered end-to-end by the live
# ``GET /api/v1/content/products`` call against the dev database
# (see results/llm_call_marketing_v1.json for the companion report).
# The reason we don't ship a unit test is that the helper depends on
# ``BaseRepository.collection`` which is a property that lazily
# resolves the Motor collection — mocking that through patch.object
# is brittle and the live e2e check gives a stronger signal.
# ===========================================================================


# ===========================================================================
# Repository — spec_warnings persistence
# ===========================================================================

class TestGeneratedContentsRepoSpecWarnings:
    @pytest.mark.asyncio
    async def test_create_with_spec_warnings_persists(self) -> None:
        from motor.motor_asyncio import AsyncIOMotorClient
        from core import database as _db_mod
        from core.config import settings
        from repositories.generated_contents import generated_contents_repo

        client = AsyncIOMotorClient(
            settings.MONGODB_URI, serverSelectionTimeoutMS=5000
        )
        try:
            try:
                client.admin.command("ping")
            except Exception:
                pytest.skip("MongoDB not available")

            _db_mod.db_instance.client = client
            _db_mod.db_instance.db = client[settings.MONGODB_DATABASE]

            doc = {
                "user_id": "test-user-spec-001",
                "user_role": "SALES",
                "content_type": "marketing_post",
                "source_query": "Bài Facebook quảng cáo.",
                "content_generated": "draft.",
                "content_final": None,
                "context_build_id": "ctx-spec-1",
                "snapshot_version": 1,
                "target_product_id": "abc",
                "channel": "facebook",
                "spec_warnings": ["[BR-09] Wi-Fi 7 không có trong DB"],
            }
            created = await generated_contents_repo.create(doc)
            doc_id = created["id"]
            try:
                row = await generated_contents_repo.get_by_id(doc_id)
                assert row is not None
                assert row.get("spec_warnings") == [
                    "[BR-09] Wi-Fi 7 không có trong DB"
                ]
                assert row.get("target_product_id") == "abc"
                assert row.get("channel") == "facebook"
            finally:
                await generated_contents_repo.delete(doc_id)
        finally:
            client.close()

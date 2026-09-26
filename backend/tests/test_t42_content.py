"""T4.2 — Unit tests for content consultation.

Strategy: test every layer that does NOT call the LLM (repo, schema,
prompt construction) plus a mocked-gateway path for the orchestrator.
We deliberately avoid live LLM calls so this test stays fast.

The live LLM path is exercised once per content type in the E2E
test (see scripts/test_t42_e2e.py).
"""
from __future__ import annotations

import asyncio
import os
import sys
from unittest.mock import AsyncMock, patch
from typing import Any

import pytest
from pydantic import ValidationError

# Ensure the backend root is on sys.path so imports work in pytest.
BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)

from schemas import (  # noqa: E402
    ContentConsultRequest,
    ContentPatchRequest,
)


# ===========================================================================
# Schema validation
# ===========================================================================

class TestContentConsultRequest:
    def test_minimal_valid(self) -> None:
        req = ContentConsultRequest(
            content_type="customer_reply",
            source_query="Khách hỏi về giá iPhone 18 Pro 256GB.",
        )
        assert req.content_type == "customer_reply"
        assert req.tone == "friendly"
        assert req.selected_product_ids is None
        assert req.context_build_id is None

    def test_all_content_types(self) -> None:
        for ct in ("customer_reply", "quote_email", "cskh_script"):
            req = ContentConsultRequest(
                content_type=ct,
                source_query="Khách hỏi thông tin.",
            )
            assert req.content_type == ct

    def test_invalid_content_type_rejected(self) -> None:
        with pytest.raises(ValidationError):
            ContentConsultRequest(
                content_type="marketing",  # not in enum
                source_query="Test query content here.",
            )

    def test_short_query_rejected(self) -> None:
        with pytest.raises(ValidationError):
            ContentConsultRequest(
                content_type="cskh_script",
                source_query="abc",  # < 5 chars
            )

    def test_tone_optional(self) -> None:
        req = ContentConsultRequest(
            content_type="quote_email",
            source_query="Khách hỏi số lượng 30 chiếc.",
            tone="formal",
        )
        assert req.tone == "formal"


class TestContentPatchRequest:
    def test_content_required(self) -> None:
        req = ContentPatchRequest(content="Nội dung sửa")
        assert req.content == "Nội dung sửa"
        assert req.title is None

    def test_title_optional(self) -> None:
        req = ContentPatchRequest(content="X", title="Tiêu đề")
        assert req.title == "Tiêu đề"

    def test_empty_content_rejected(self) -> None:
        with pytest.raises(ValidationError):
            ContentPatchRequest(content="")


# ===========================================================================
# Service — prompt construction (no LLM call)
# ===========================================================================

class TestPromptConstruction:
    def test_system_prompt_includes_tone(self) -> None:
        from services.content_consult import _build_system_prompt

        prompt = _build_system_prompt("formal")
        assert "trang trọng" in prompt
        assert "KHÔNG bịa" in prompt or "Không bịa" in prompt

    def test_customer_reply_instruction(self) -> None:
        from services.content_consult import CUSTOMER_REPLY_INSTRUCTION

        rendered = CUSTOMER_REPLY_INSTRUCTION.format(query="Test query")
        assert "Kính gửi Quý khách hàng" in rendered
        assert "Test query" in rendered

    def test_quote_email_instruction_has_table(self) -> None:
        from services.content_consult import QUOTE_EMAIL_INSTRUCTION

        rendered = QUOTE_EMAIL_INSTRUCTION.format(query="Test")
        assert "BÁO GIÁ" in rendered
        assert "đơn giá" in rendered or "thành tiền" in rendered

    def test_cskh_script_instruction_has_steps(self) -> None:
        from services.content_consult import CSKH_SCRIPT_INSTRUCTION

        rendered = CSKH_SCRIPT_INSTRUCTION.format(query="Test")
        assert "Mở đầu" in rendered
        assert "Kết thúc" in rendered


def _fake_create(doc: dict):
    """Async stub: returns a coroutine that yields a dict with id.

    The repository's `create` method is `async def`, so the mock must
    return a coroutine (this one), not a plain dict.
    """
    async def _coro(d: dict) -> dict:
        d = dict(d)
        d["id"] = "test-fake-id-001"
        return d
    return _coro(doc)


def _llm_ok(answer: str, **overrides) -> Any:
    """Build a minimal LLMResult for ok=True."""
    from services.llm_gateway import LLMResult
    defaults = dict(
        ok=True, answer=answer,
        prompt_tokens=1500, completion_tokens=200,
        total_tokens=1700, ttft_ms=1200,
        total_latency_ms=12000, truncated=False,
        model_used="llama3.1:8b",
    )
    defaults.update(overrides)
    return LLMResult(**defaults)


def _llm_fail(error_class: str) -> Any:
    """Build a minimal LLMResult for ok=False."""
    from services.llm_gateway import LLMResult
    return LLMResult(
        ok=False, answer="",
        prompt_tokens=None, completion_tokens=None,
        total_tokens=None, ttft_ms=None,
        total_latency_ms=0, truncated=False,
        model_used="llama3.1:8b", error_class=error_class,
    )


# ===========================================================================
# Service — orchestrator with mocked gateway
# ===========================================================================

class TestGenerateContentOrchestrator:
    """Test the full orchestrator path without touching Ollama."""

    def _user(self) -> dict:
        return {"id": "u1", "username": "sales", "role": "SALES"}

    @pytest.mark.asyncio
    async def test_no_data_returns_empty_content(self) -> None:
        """When build_context returns NO_DATA, no LLM call and empty content."""
        from services import content_consult

        # Mock build_context to return a NO_DATA-like build
        mock_build = type("B", (), {"mode": "NO_DATA", "id": "x", "snapshot_version": 1, "C": ""})()
        # Mock the repo so we don't need a live Mongo connection
        with patch.object(content_consult, "_load_or_build_context", AsyncMock(return_value=mock_build)):
            with patch.object(
                content_consult.generated_contents_repo,
                "create",
                _fake_create,
            ):
                result = await content_consult.generate_content(
                    user=self._user(),
                    content_type="customer_reply",
                    source_query="Không tìm thấy dữ liệu gì hết",
                )
        assert result["outcome"] == "NO_DATA"
        assert result["content_generated"] == ""
        assert result["context_build_id"]  # set even in NO_DATA

    @pytest.mark.asyncio
    async def test_llm_unavailable_returns_fallback(self) -> None:
        """When LLM is down, outcome MUST be FALLBACK, not OK.

        Bug-fix invariant (T4.3 close-out): previously this test
        asserted outcome=="OK" because the service silently defaulted
        to OK when the LLM gateway returned ok=False. That made
        silent-OK-with-empty-content possible in production.
        """
        from services import content_consult

        mock_build = type("B", (), {
            "mode": "FULL_CONTEXT",
            "id": "b1",
            "snapshot_version": 2,
            "C": "[SỰ KIỆN ĐÃ XÁC MINH] iPhone 18 giá 30 triệu.",
        })()
        with patch.object(content_consult, "_load_or_build_context", AsyncMock(return_value=mock_build)):
            with patch.object(
                content_consult.llm_gateway,
                "ask",
                AsyncMock(return_value=_llm_fail("timeout")),
            ):
                with patch.object(
                    content_consult.generated_contents_repo,
                    "create",
                    _fake_create,
                ):
                    result = await content_consult.generate_content(
                        user=self._user(),
                        content_type="customer_reply",
                        source_query="Khách hỏi iPhone 18 giá bao nhiêu.",
                    )
        # INVARIANT: content rỗng → outcome MUST NOT be OK
        assert result["outcome"] == "FALLBACK", (
            f"BUG: empty content with outcome={result['outcome']!r}; "
            f"warnings={result['warnings']}"
        )
        assert result["content_generated"] == ""
        # error_class MUST be surfaced so the operator can see WHY
        assert any("llm_unavailable" in w for w in result["warnings"]), (
            f"error_class not surfaced in warnings: {result['warnings']}"
        )

    @pytest.mark.asyncio
    async def test_llm_unavailable_connect_error(self) -> None:
        """Connect errors must also surface, not be silently OK."""
        from services import content_consult

        mock_build = type("B", (), {
            "mode": "FULL_CONTEXT",
            "id": "b1",
            "snapshot_version": 2,
            "C": "[SỰ KIỆN ĐÃ XÁC MINH] iPhone 18 giá 30 triệu.",
        })()
        with patch.object(content_consult, "_load_or_build_context", AsyncMock(return_value=mock_build)):
            with patch.object(
                content_consult.llm_gateway,
                "ask",
                AsyncMock(return_value=_llm_fail("connect")),
            ):
                with patch.object(
                    content_consult.generated_contents_repo,
                    "create",
                    _fake_create,
                ):
                    result = await content_consult.generate_content(
                        user=self._user(),
                        content_type="customer_reply",
                        source_query="Khách hỏi iPhone 18 giá bao nhiêu.",
                    )
        assert result["outcome"] == "FALLBACK"
        assert any("llm_unavailable:connect" in w for w in result["warnings"])

    @pytest.mark.asyncio
    async def test_llm_returns_empty_with_ok_true_is_forced_fallback(self) -> None:
        """Defensive: if the gateway ever sets ok=True but answer='',
        the invariant guard at the persist layer MUST downgrade to
        FALLBACK. Simulates an Ollama-side anomaly.

        We use a build whose C has no F-block, so the validator has
        no numbers to scrub — meaning the validator's PASSTHROUGH /
        CORRECTED / FALLBACK branches all leave outcome at the
        default ("OK"), and only the invariant guard at the persist
        step can catch the empty-content case.
        """
        from services import content_consult
        from services.llm_gateway import LLMResult

        mock_build = type("B", (), {
            "mode": "FULL_CONTEXT",
            "id": "b1",
            "snapshot_version": 2,
            # No F-block pattern → validator's f_block_text is "" →
            # FALLBACK guard never fires.
            "C": "RANG BUOC KHONG CO F-BLOCK DE SCRUB.",
        })()
        anomalous = LLMResult(
            ok=True, answer="",
            prompt_tokens=100, completion_tokens=0,
            total_tokens=100, ttft_ms=10,
            total_latency_ms=100, truncated=False,
            model_used="llama3.1:8b", error_class=None,
        )
        with patch.object(content_consult, "_load_or_build_context", AsyncMock(return_value=mock_build)):
            with patch.object(
                content_consult.llm_gateway,
                "ask",
                AsyncMock(return_value=anomalous),
            ):
                with patch.object(
                    content_consult.generated_contents_repo,
                    "create",
                    _fake_create,
                ):
                    result = await content_consult.generate_content(
                        user=self._user(),
                        content_type="customer_reply",
                        source_query="Khách hỏi iPhone 18 giá bao nhiêu.",
                    )
        assert result["outcome"] == "FALLBACK", (
            f"BUG: empty content but outcome={result['outcome']!r}"
        )
        assert any("invariant_violation" in w for w in result["warnings"]), (
            f"invariant guard did not fire; warnings={result['warnings']}"
        )

    @pytest.mark.asyncio
    async def test_full_path_saves_both_versions(self) -> None:
        """When LLM succeeds and validator does NOT intervene,
        content_generated == llm output, content_final == generated,
        outcome == OK.

        The mock_build.C carries an F-block that does NOT contain
        any number that the LLM can hallucinate a 0 for, so the
        validator's FALLBACK guard does not fire.
        """
        from services import content_consult

        mock_build = type("B", (), {
            "mode": "FULL_CONTEXT",
            "id": "b2",
            "snapshot_version": 3,
            # F-block format matches ``re.search(r"\[SỰ KIỆN ĐÃ XÁC MINH\s*[-–—]\s*nguồn:([^\]]+)\]"``
            # plus a follow-up section that the regex parser strips cleanly.
            "C": (
                "[SỰ KIỆN ĐÃ XÁC MINH — nguồn:test]\n"
                "F1. iPhone 18 giá 30 triệu VND.\n"
                "---\n"
                "[RÀNG BUỘC]\n"
                "khong co rang buoc dac biet."
            ),
        })()
        llm_output = "Kính gửi Quý khách, iPhone 18 giá 30 triệu VND."
        with patch.object(content_consult, "_load_or_build_context", AsyncMock(return_value=mock_build)):
            with patch.object(
                content_consult.llm_gateway,
                "ask",
                AsyncMock(return_value=_llm_ok(llm_output)),
            ):
                with patch.object(
                    content_consult.generated_contents_repo,
                    "create",
                    _fake_create,
                ):
                    result = await content_consult.generate_content(
                        user=self._user(),
                        content_type="customer_reply",
                        source_query="Khách hỏi giá iPhone 18.",
                    )
        assert result["content_generated"] == llm_output
        # In the full path, content_final is set to corrected_answer (== generated when no validator intervention)
        assert result["content"] == llm_output
        assert result["outcome"] == "OK", (
            f"Expected OK; got {result['outcome']!r} with warnings={result['warnings']}"
        )
        assert result["model_used"] == "llama3.1:8b"


# ===========================================================================
# Repo — CRUD with real MongoDB (uses existing dev DB)
# ===========================================================================

class TestGeneratedContentsRepo:
    @pytest.mark.asyncio
    async def test_create_get_patch_delete(self) -> None:
        from motor.motor_asyncio import AsyncIOMotorClient
        from core import database as _db_mod
        from core.config import settings
        from repositories.generated_contents import generated_contents_repo

        client = AsyncIOMotorClient(
            settings.MONGODB_URI, serverSelectionTimeoutMS=5000
        )
        try:
            try:
                client.admin.command("ping")  # confirm reachable; raises if not
            except Exception:
                pytest.skip("MongoDB not available")

            # GeneratedContentsRepo.coll reads the module-level singleton
            # ``db_instance.db`` (set by ``connect_to_mongo`` at app lifespan).
            # Tests don't run that lifespan, so we inject the test db directly.
            _db_mod.db_instance.client = client
            _db_mod.db_instance.db = client[settings.MONGODB_DATABASE]

            doc = {
                "user_id": "test-user-uuid",
                "user_role": "SALES",
                "content_type": "cskh_script",
                "source_query": "Khách hỏi bảo hành.",
                "content_generated": "Bảo hành 12 tháng.",
                "content_final": None,
                "context_build_id": "ctx-1",
                "snapshot_version": 1,
            }
            created = await generated_contents_repo.create(doc)
            doc_id = created["id"]
            assert doc_id

            row = await generated_contents_repo.get_by_id(doc_id)
            assert row is not None
            assert row["content_generated"] == "Bảo hành 12 tháng."
            assert row["content_final"] is None
            assert row["created_at"] is not None

            # PATCH must NOT touch content_generated
            ok = await generated_contents_repo.patch_content(
                doc_id,
                content="Bảo hành 12 tháng (Sales sửa).",
                title="Kịch bản BH",
            )
            assert ok is True
            row2 = await generated_contents_repo.get_by_id(doc_id)
            assert row2["content_final"] == "Bảo hành 12 tháng (Sales sửa)."
            assert row2["content_generated"] == "Bảo hành 12 tháng."  # unchanged
            assert row2["edited_at"] is not None
            assert row2["title"] == "Kịch bản BH"

            # Cleanup
            assert await generated_contents_repo.delete(doc_id) is True
            assert await generated_contents_repo.get_by_id(doc_id) is None
        finally:
            client.close()

    @pytest.mark.asyncio
    async def test_list_filters_by_user(self) -> None:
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

            # Seed 3 docs for user A, 1 for user B
            for i in range(3):
                await generated_contents_repo.create({
                    "user_id": "user-A",
                    "content_type": "customer_reply",
                    "source_query": f"Q{i}",
                    "content_generated": f"draft {i}",
                })
            await generated_contents_repo.create({
                "user_id": "user-B",
                "content_type": "quote_email",
                "source_query": "Q",
                "content_generated": "draft",
            })

            items, total = await generated_contents_repo.list_by_user(
                "user-A", limit=10
            )
            assert total >= 3
            assert all(it["user_id"] == "user-A" for it in items)

            items_b, total_b = await generated_contents_repo.list_by_user(
                "user-B", limit=10
            )
            assert total_b >= 1
            assert all(it["user_id"] == "user-B" for it in items_b)
        finally:
            client.close()

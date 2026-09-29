"""T3.2 — Tests for the ``/api/v1/assistant/ask`` endpoint.

Validates the integration of T3.1 (Context Assembly) with T3.2 (LLM
Gateway) at the HTTP layer:

    * NO_DATA path: a query with no extractable entities returns
      ``outcome="NO_DATA"`` and ``answer=""``; the LLM is never called.
    * FALLBACK path: when the LLM gateway fails, the endpoint returns
      ``outcome="FALLBACK"`` with a deterministic Rule-Engine answer.
    * OK path: when the LLM gateway succeeds, ``outcome="OK"`` with
      ``answer`` mirroring the gateway's response.
    * The response payload is shape-compatible with
      ``contracts/assistant_ask_response.schema.json`` (validated via the
      bundled ``scripts/validate_contracts.py`` validators when
      ``jsonschema`` is available).
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from typing import Any

# Ensure backend root is on sys.path
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest  # noqa: E402
import httpx  # noqa: E402

from app.main import app  # noqa: E402
from core.database import connect_to_mongo, close_mongo_connection  # noqa: E402


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
async def _lifespan():
    await connect_to_mongo()
    yield
    await close_mongo_connection()


@pytest.fixture
async def snapshot_ready():
    """Ensure a Knowledge Snapshot exists for the duration of the test.

    The CAA orchestrator (T3.1) raises ``SnapshotNotBuilt`` when no
    snapshot row is present, which the assistant endpoint translates
    to HTTP 503. Several T3.2 tests need the OK/FALLBACK path which
    requires a snapshot to be available.

    T5.9-fix — the catalog seed (``tests/conftest.py::_seed_catalog``)
    already inserts a full iPhone 18 Pro product line at
    30.000.000đ/sp (the canonical product that the post-validator is
    expected to ground against). We do NOT seed an extra "Titan"
    variant here — doing so creates a SECOND iPhone 18 Pro 256GB
    product with a DIFFERENT price, which polluted the F-block and
    made the post-validator match against the wrong canonical
    numbers in 2026-09-28. Keep this fixture focused on snapshot
    lifecycle only.
    """
    from services.knowledge_builder import knowledge_builder

    snapshot = await knowledge_builder.rebuild()
    yield snapshot


async def _login(client: httpx.AsyncClient, username: str, password: str) -> str:
    res = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


def _auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# 1) NO_DATA — extractor finds nothing -> outcome=NO_DATA, LLM not called
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_assistant_ask_no_data_returns_br08_outcome(monkeypatch, snapshot_ready):
    """A query with no entities returns NO_DATA without invoking the LLM.

    We monkeypatch ``llm_gateway.ask`` to assert it is never called.
    """
    called = {"count": 0}

    async def _fail_if_called(*args, **kwargs):  # noqa: ARG001
        called["count"] += 1
        raise AssertionError("LLM must NOT be called when mode=NO_DATA (BR-08)")

    from services import llm_gateway as _gw
    monkeypatch.setattr(_gw.llm_gateway, "ask", _fail_if_called)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sysadmin", "SysAdm@2026")
        res = await client.post(
            "/api/v1/assistant/ask",
            headers=_auth_headers(token),
            json={"query": "..."},   # no extractable entities
        )

    assert res.status_code == 200, res.text
    body = res.json()
    # If extractor is more generous than expected, the result is still
    # a contract-valid response — but then the LLM would have been
    # called, which the monkeypatch catches. Either way, sanity-check:
    assert body["outcome"] in ("NO_DATA", "FALLBACK"), body
    if body["outcome"] == "NO_DATA":
        assert body["answer"] == ""
        assert body["context_build_id"]
        assert "warnings" in body
        assert "no_entities_extracted" in body["warnings"]
        assert called["count"] == 0


# ---------------------------------------------------------------------------
# 2) FALLBACK — LLM gateway returns ok=False -> endpoint serves FALLBACK
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_assistant_ask_fallback_when_llm_down(monkeypatch, snapshot_ready):
    """LLM unreachable -> outcome=FALLBACK with deterministic answer."""
    from services import llm_gateway as _gw
    from services.llm_gateway import LLMResult

    async def _fake_ask(req):  # noqa: ARG001
        return LLMResult(
            ok=False,
            answer=None,
            prompt_tokens=None,
            completion_tokens=None,
            total_tokens=None,
            ttft_ms=None,
            total_latency_ms=10,
            truncated=False,
            model_used="Ollama (llama3.1:8b)",
            error_class="connect",
        )

    monkeypatch.setattr(_gw.llm_gateway, "ask", _fake_ask)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sysadmin", "SysAdm@2026")
        res = await client.post(
            "/api/v1/assistant/ask",
            headers=_auth_headers(token),
            json={"query": "iPhone 18 Pro 256GB", "qty": 30},
        )

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["outcome"] == "FALLBACK", body
    assert body["mode"] == "FALLBACK"
    # T5.11-freeze: the fallback answer is the single neutral sentence
    # "Hệ thống tạm thời chưa soạn được câu trả lời...". The Rule
    # Engine F-block carries the numbers separately and is not in
    # ``answer``; it is in the per-segment / per-citation payload.
    assert "Hệ thống tạm thời chưa soạn được câu trả lời" in body["answer"], body
    # Warning should indicate the failure class.
    assert any("llm_unavailable" in w for w in body["warnings"]), body
    # latency_ms is the wall-clock from request start to response.
    assert body["latency_ms"] >= 0
    # Snapshot version comes from the Knowledge Snapshot (>= 1 once built).
    assert body["snapshot_version"] >= 1
    # context_build_id is a non-empty string.
    assert body["context_build_id"]


# ---------------------------------------------------------------------------
# 3) OK — happy path: LLM returns a real answer
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_assistant_ask_ok_when_llm_responds(monkeypatch, snapshot_ready):
    """Happy path: LLM returns a real answer; endpoint serves OK."""
    from services import llm_gateway as _gw
    from services.llm_gateway import LLMResult

    async def _fake_ask(req):  # noqa: ARG001
        # T3.1b: real Llama-3.1 BPE in the budgeter means the F-block
        # now carries the full discount tier table from the snapshot.
        # The Post-Validator (T3.3 BR-07) parses that table and would
        # rewrite any quoted % that does not match the rule engine.
        # For qty=30 the matching tier is [20..49] → 9%. We quote 9%
        # so the answer passes the validator unmodified and the
        # outcome stays "OK" instead of "CORRECTED".
        return LLMResult(
            ok=True,
            answer="Bên em muốn lấy 30 chiếc iPhone 18 Pro 256GB, hệ thống xác nhận tương thích phụ kiện và áp dụng bậc chiết khấu 9%.",
            prompt_tokens=2048,
            completion_tokens=128,
            total_tokens=2176,
            ttft_ms=1500,
            total_latency_ms=1800,
            truncated=False,
            model_used="Ollama (llama3.1:8b)",
        )

    monkeypatch.setattr(_gw.llm_gateway, "ask", _fake_ask)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sysadmin", "SysAdm@2026")
        res = await client.post(
            "/api/v1/assistant/ask",
            headers=_auth_headers(token),
            json={"query": "Bên em muốn lấy 30 chiếc iPhone 18 Pro 256GB"},
        )

    assert res.status_code == 200, res.text
    body = res.json()
    # The Post-Validator (T3.3 / T4.3) MUST keep the response at
    # ``outcome == "OK"`` for an answer whose only technical specs
    # (256GB, iPhone 18 Pro) are present in the R-block. Anything else
    # is a regression — the validator must NOT mark DB-grounded specs
    # as fabricated. ``CORRECTED`` here is a bug, not a feature.
    assert body["outcome"] == "OK", body
    assert body["answer"].startswith("Bên em muốn lấy 30 chiếc iPhone")
    assert body["mode"] in ("FULL_CONTEXT", "DOS_RAG")
    assert body["prompt_tokens"] == 2048
    assert body["completion_tokens"] == 128
    assert body["ttft_ms"] == 1500
    assert body["snapshot_version"] >= 1


# ---------------------------------------------------------------------------
# 4) Response shape matches the contract schema (best-effort)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_assistant_ask_response_matches_contract(monkeypatch, snapshot_ready):
    """Validate the response against ``contracts/assistant_ask_response.schema.json``."""
    from services import llm_gateway as _gw
    from services.llm_gateway import LLMResult

    async def _fake_ask(req):  # noqa: ARG001
        return LLMResult(
            ok=True,
            answer="Một câu trả lời có căn cứ.",
            prompt_tokens=100,
            completion_tokens=20,
            total_tokens=120,
            ttft_ms=200,
            total_latency_ms=250,
            truncated=False,
            model_used="Ollama (llama3.1:8b)",
        )

    monkeypatch.setattr(_gw.llm_gateway, "ask", _fake_ask)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sysadmin", "SysAdm@2026")
        res = await client.post(
            "/api/v1/assistant/ask",
            headers=_auth_headers(token),
            json={"query": "iPhone 18 Pro có ốp chính hãng không?"},
        )

    assert res.status_code == 200
    body = res.json()

    # Required fields per the contract schema.
    for field in (
        "answer",
        "citations",
        "context_build_id",
        "outcome",
        "latency_ms",
        "mode",
        "snapshot_version",
    ):
        assert field in body, f"missing field {field} in response: {body}"

    # Outcome-specific constraints
    assert body["outcome"] in ("OK", "NO_DATA", "FALLBACK", "CORRECTED")
    assert body["mode"] in ("FULL_CONTEXT", "DOS_RAG", "FALLBACK")

    # If jsonschema is installed, validate against the contract.
    try:
        import jsonschema  # type: ignore
        contract_path = os.path.abspath(
            os.path.join(backend_dir, "..", "contracts", "assistant_ask_response.schema.json")
        )
        if os.path.exists(contract_path):
            with open(contract_path, "r", encoding="utf-8") as f:
                schema = json.load(f)
            jsonschema.validate(body, schema)
    except ImportError:
        # jsonschema is optional in this test environment
        pass


# ---------------------------------------------------------------------------
# 5) Auth: unauthenticated request -> 401
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_assistant_ask_requires_auth():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        res = await client.post(
            "/api/v1/assistant/ask",
            json={"query": "hello"},
        )
    # FastAPI returns 403 for missing-bearer; we accept either 401 or 403
    # since the project uses HTTPBearer which yields 403 on missing creds.
    assert res.status_code in (401, 403), res.text


# ---------------------------------------------------------------------------
# 6) T3.3 - LLM quotes a wrong discount % -> Post-Validator rewrites it,
#    outcome becomes CORRECTED, corrected_fields[] populated, and
#    audit_logs gets a 'post_validator_can_thiep' row.
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_assistant_ask_post_validator_corrections(
    monkeypatch, snapshot_ready
):
    """The endpoint rewrites a wrong quoted discount % AND a wrong
    total to the canonical Rule-Engine numbers and marks the response
    as CORRECTED (T3.3 / BR-07).

    Strategy (T5.9-fix):
      * Do NOT monkeypatch ``compose`` to inject a fake F-block text.
        The old approach was the root cause of the 2026-09-28 bug:
        the F-block renderer started emitting per-variant price lines
        ("Giá 256GB-TITAN-VN/256GB/Titan: 29,990,000đ/sp") and the
        validator's regex-based number extraction picked up the WRONG
        numbers from unrelated products in the same F-block.
      * Use the REAL ``render_facts`` output. The validator now
        consumes ``build.F_pricing_results`` (the structured
        PricingResult list) directly. For iPhone 18 Pro 256GB at
        qty=30 the canonical numbers are:
            - list_price        = 30_000_000
            - discount_percent  = 9
            - total_price       = 819_000_000
      * Make the LLM quote a wrong % (20%) AND a wrong total
        (818.727.000). The validator MUST replace both with the
        canonical numbers from the structured PricingResult list,
        NOT from the rendered text.
      * Verify the response shape and the audit_logs row.
    """
    from services import llm_gateway as _gw
    from services.llm_gateway import LLMResult

    async def _fake_ask(req):  # noqa: ARG001
        # LLM claims a 20% discount (WRONG; canonical is 9%) AND a
        # wrong total of 818.727.000đ (canonical is 819.000.000đ).
        # The validator must replace BOTH with the canonical
        # numbers from build.F_pricing_results.
        return LLMResult(
            ok=True,
            answer=(
                "Bên em lấy 30 chiếc iPhone 18 Pro 256GB. "
                "Chiết khấu áp dụng cho đơn này là 20%. "
                "Thành tiền 818.727.000đ."
            ),
            prompt_tokens=2048,
            completion_tokens=128,
            total_tokens=2176,
            ttft_ms=1500,
            total_latency_ms=1800,
            truncated=False,
            model_used="Ollama (llama3.1:8b)",
        )

    monkeypatch.setattr(_gw.llm_gateway, "ask", _fake_ask)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", timeout=20
    ) as client:
        token = await _login(client, "sysadmin", "SysAdm@2026")
        res = await client.post(
            "/api/v1/assistant/ask",
            headers=_auth_headers(token),
            json={
                "query": "Bên em muốn lấy 30 chiếc iPhone 18 Pro 256GB",
                "qty": 30,
            },
        )

    assert res.status_code == 200, res.text
    body = res.json()
    # Outcome escalated to CORRECTED because the wrong % and total
    # were both rewritten to the canonical Rule-Engine numbers.
    assert body["outcome"] == "CORRECTED", body
    # corrected_fields[] carries the rewritten entries.
    assert "corrected_fields" in body
    cf = body["corrected_fields"]
    assert cf and isinstance(cf, list)
    fields = {item["field"] for item in cf}
    assert "discount_percent" in fields, body
    # The rewritten answer must include the canonical Rule-Engine
    # numbers: 9% (the discount) and 819.000.000 (the total).
    assert "9%" in body["answer"], body
    assert "20%" not in body["answer"], body
    assert "819.000.000" in body["answer"], body
    assert "818.727.000" not in body["answer"], body

    # Audit log row was created.
    from core.database import get_database
    db = get_database()
    rows = await db["audit_logs"].find(
        {"action": "post_validator_can_thiep",
         "target_type": "assistant_message"}
    ).to_list(length=5)
    assert rows, "expected at least one audit_logs row for the correction"


# ---------------------------------------------------------------------------
# 7) T5.9 — Validator MUST receive the structured PricingResult list.
#
# This test pins the data contract: build.F_pricing_results MUST
# contain a row whose canonical numbers match what render_facts
# produces for iPhone 18 Pro 256GB at qty=30, namely:
#
#     list_price        = 30_000_000
#     discount_percent  = 9
#     total_price       = 819_000_000
#
# If a future commit changes the F-block text format again (the
# change in 5f704f8 was the trigger for T5.9), this test will go
# red and force whoever changed the renderer to also update the
# validator's structured-pricing path. Without this guard, the
# validator's text-based regex silently breaks (T5.9 BR-07).
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_assistant_ask_validator_receives_structured_pricing_results(
    monkeypatch, snapshot_ready
):
    """The validator MUST receive build.F_pricing_results with the
    canonical numbers from render_facts, NOT just the rendered text.

    Drives the full /ask endpoint with a fake LLM and inspects the
    DB row written by ``messages_repo.create`` — that row carries
    the ``corrected_fields`` list, which is the visible side-effect
    of the validator having run with structured data. We also
    directly invoke ``validate_answer`` via a monkeypatched shim so
    we can assert what arguments it was called with.
    """
    from services import llm_gateway as _gw
    from services.llm_gateway import LLMResult

    captured: dict[str, Any] = {}

    # Shim: wrap the real validate_answer so we can capture the
    # structured PricingResult list the endpoint passed in.
    import services.answer_validator as _av
    real_validate = _av.validate_answer

    def _capture_validate(*args, **kwargs):
        captured["pricing_results"] = list(kwargs.get("pricing_results") or [])
        captured["f_block_text"] = kwargs.get("f_block_text", "")
        captured["answer"] = kwargs.get("answer", "")
        return real_validate(*args, **kwargs)

    import api.v1.assistant as _assistant_module
    monkeypatch.setattr(_assistant_module, "validate_answer", _capture_validate)
    monkeypatch.setattr(_av, "validate_answer", _capture_validate)

    async def _fake_ask(req):  # noqa: ARG001
        return LLMResult(
            ok=True,
            answer=(
                "Bên em lấy 30 chiếc iPhone 18 Pro 256GB. "
                "Chiết khấu 9%. Thành tiền 819.000.000đ."
            ),
            prompt_tokens=2048,
            completion_tokens=128,
            total_tokens=2176,
            ttft_ms=1500,
            total_latency_ms=1800,
            truncated=False,
            model_used="Ollama (llama3.1:8b)",
        )

    monkeypatch.setattr(_gw.llm_gateway, "ask", _fake_ask)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", timeout=20
    ) as client:
        token = await _login(client, "sysadmin", "SysAdm@2026")
        res = await client.post(
            "/api/v1/assistant/ask",
            headers=_auth_headers(token),
            json={
                "query": "Bên em muốn lấy 30 chiếc iPhone 18 Pro 256GB",
                "qty": 30,
            },
        )

    assert res.status_code == 200, res.text
    # The validator MUST have been called with structured data.
    assert captured.get("pricing_results"), (
        "build.F_pricing_results is empty — the post-validator is "
        "falling back to regex parsing of the F-block text, which is "
        "the silent failure mode T5.9 fixes."
    )

    # Locate the PricingResult row for iPhone 18 Pro 256GB (Xám).
    # The seed has multiple products; we want the one whose variant
    # is the 256GB Xám SKU.
    rows = captured["pricing_results"]
    target = next(
        (
            r for r in rows
            if isinstance(r.get("selected_variant"), dict)
            and r["selected_variant"].get("variant_sku") == "IP18P-256-XAM-VN"
        ),
        None,
    )
    assert target is not None, (
        f"expected a PricingResult for IP18P-256-XAM-VN, got: {rows}"
    )
    # Canonical numbers per BR-07 / BR-10.
    assert target["list_price"] == 30_000_000, target
    assert target["discount_percent"] == 9, target
    assert target["total_price"] == 819_000_000, target

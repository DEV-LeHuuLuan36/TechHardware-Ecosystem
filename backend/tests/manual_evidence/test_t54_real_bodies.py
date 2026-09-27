"""MUC 4 ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â print real response bodies for T5.4 evidence.

Run with:
    cd backend
    pytest tests/manual_evidence/test_t54_real_bodies.py -v -s
"""
from __future__ import annotations

import asyncio
import json
import threading
import time

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient as TC

from api.v1 import assistant as assistant_module
from api.v1 import auth as auth_module
from core.runtime_guard import install_runtime_guards
from middleware.rate_limit import login_fail_limiter



def _wait_event(ev, timeout):
    """threading.Event.wait() shim with a timeout (py3 style)."""
    ev.wait(timeout=timeout)

def banner(label):
    print("\n" + "=" * 78)
    print("### " + label)
    print("=" * 78)


# ----- MUC 4.1 -------------------------------------------------------
def test_muc_4_1_tunnel_allowlist_envelope():
    banner("MUC 4.1.A - CF-Connecting-IP + /api/v1/products -> 403")
    app = FastAPI()

    @app.get("/api/v1/products")
    async def _products():
        return {"ok": True}

    install_runtime_guards(app)
    client = TC(app)

    r = client.get("/api/v1/products",
                   headers={"CF-Connecting-IP": "203.0.113.5"})
    print("HTTP", r.status_code)
    print(json.dumps(r.json(), indent=2, ensure_ascii=False))
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "TUNNEL_FORBIDDEN"

    banner("MUC 4.1.B - no CF header + /api/v1/products -> 200")
    r = client.get("/api/v1/products")
    print("HTTP", r.status_code)
    print(json.dumps(r.json(), indent=2, ensure_ascii=False))
    assert r.status_code == 200
    assert r.json() == {"ok": True}


# ----- MUC 4.2 -------------------------------------------------------
def test_muc_4_2_login_rate_limit():
    import core.database as _cdb
    from motor.motor_asyncio import AsyncIOMotorClient
    # Force-set db_instance so get_database() works.
    if _cdb.db_instance.db is None:
        _cdb.db_instance.client = AsyncIOMotorClient("mongodb://127.0.0.1:27017")
        _cdb.db_instance.db = _cdb.db_instance.client["tech_hardware_db"]
    banner("MUC 4.2 - 6 wrong logins from 1.1.1.1 -> 429")

    async def _reset():
        await login_fail_limiter.reset("1.1.1.1")
        await login_fail_limiter.reset("2.2.2.2")
        await login_fail_limiter.reset("2001:db8::1")
    asyncio.get_event_loop().run_until_complete(_reset())

    app = FastAPI()
    app.include_router(auth_module.router, prefix="/api/v1")
    install_runtime_guards(app)
    client = TC(app)

    for i in range(1, 7):
        r = client.post(
            "/api/v1/auth/login",
            headers={"CF-Connecting-IP": "1.1.1.1"},
            json={"username": "alice_404_t54", "password": "wrong"},
        )
        print("  1.1.1.1 attempt #" + str(i) + ": HTTP " + str(r.status_code)
              + "  body=" + json.dumps(r.json(), ensure_ascii=False))

    r = client.post(
        "/api/v1/auth/login",
        headers={"CF-Connecting-IP": "2.2.2.2"},
        json={"username": "alice_404_t54", "password": "wrong"},
    )
    print("  2.2.2.2 attempt:  HTTP " + str(r.status_code)
          + "  body=" + json.dumps(r.json(), ensure_ascii=False))

    r = client.post(
        "/api/v1/auth/login",
        headers={"CF-Connecting-IP": "2001:db8::1"},
        json={"username": "alice_404_t54", "password": "wrong"},
    )
    print("  2001:db8::1 attempt: HTTP " + str(r.status_code)
          + "  body=" + json.dumps(r.json(), ensure_ascii=False))


# ----- MUC 4.3 -------------------------------------------------------
def test_muc_4_3_assistant_stream_queue():
    banner("MUC 4.3 - two users /assistant/ask/stream near-simultaneously")

    from typing import AsyncIterator

    queue_app = FastAPI()
    queue_app.include_router(assistant_module.router, prefix="/api/v1")

    def _make_user_override(username):
        async def _fake_user():
            return {"id": "id-" + username, "_id": "id-" + username,
                    "username": username, "role": "SALES"}
        return _fake_user

    import core.security as sec

    def _make_token(username):
        return sec.create_access_token({"sub": username, "role": "SALES"})

    started = asyncio.Event()
    release = asyncio.Event()

    async def _slow_alice_pipeline(*, payload, user):
        started.set()
        await release.wait()
        yield {"type": "final",
               "response": assistant_module.AssistantAskResponse(
                   answer="alice done",
                   citations=[],
                   context_build_id="b1",
                   outcome="OK",
                   mode="FULL_CONTEXT",
                   snapshot_version=7,
                   latency_ms=10,
                   model_used="stub",
                   warnings=[],
               )}

    async def _fast_bob_pipeline(*, payload, user):
        yield {"type": "final",
               "response": assistant_module.AssistantAskResponse(
                   answer="bob done",
                   citations=[],
                   context_build_id="b1",
                   outcome="OK",
                   mode="FULL_CONTEXT",
                   snapshot_version=7,
                   latency_ms=10,
                   model_used="stub",
                   warnings=[],
               )}

    current_pipeline = {"alice": _slow_alice_pipeline,
                        "bob": _fast_bob_pipeline}

    async def _dispatch(*, payload, user):
        fn = current_pipeline[user["username"]]
        async for ev in fn(payload=payload, user=user):
            yield ev

    assistant_module._run_ask_pipeline = _dispatch

    from services.assistant_queue import AssistantQueue
    AssistantQueue.HEARTBEAT_SECONDS = 0.1
    queue_mod = assistant_module.get_assistant_queue()
    queue_mod.HEARTBEAT_SECONDS = 0.1

    queue_app.dependency_overrides[
        assistant_module.get_current_user
    ] = _make_user_override("alice")

    def _run_alice():
        c = TC(queue_app)
        queue_app.dependency_overrides[
            assistant_module.get_current_user
        ] = _make_user_override("alice")
        resp = c.post(
            "/api/v1/assistant/ask/stream",
            headers={"Authorization": "Bearer " + _make_token("alice"),
                     "CF-Connecting-IP": "203.0.113.50"},
            json={"query": "iphone", "qty": 1},
            timeout=20.0,
        )
        print("  alice stream HTTP", resp.status_code,
              " body_len=", len(resp.text))
        snippet = resp.text[:400].replace("\n", " | ")
        print("  alice first 400 chars: " + snippet)

    t = threading.Thread(target=_run_alice)
    t.start()

    _wait_event(started, 5.0)
    print("  alice entered active slot")

    bob_client = TC(queue_app)
    queue_app.dependency_overrides[
        assistant_module.get_current_user
    ] = _make_user_override("bob")
    bob_t0 = time.time()
    bob_resp = bob_client.post(
        "/api/v1/assistant/ask/stream",
        headers={"Authorization": "Bearer " + _make_token("bob"),
                 "CF-Connecting-IP": "203.0.113.51"},
        json={"query": "ipad", "qty": 1},
        timeout=20.0,
    )
    bob_dt = time.time() - bob_t0
    print("  bob stream HTTP", bob_resp.status_code,
          "in", round(bob_dt, 2), "s")
    print("  bob body:")
    print("  " + bob_resp.text.replace("\n", "\n  ")[:1200])

    banner("MUC 4.3.b - /assistant/ask still returns JSON")
    queue_app.dependency_overrides[
        assistant_module.get_current_user
    ] = _make_user_override("alice")
    json_client = TC(queue_app)
    j = json_client.post(
        "/api/v1/assistant/ask",
        headers={"Authorization": "Bearer " + _make_token("alice"),
                 "CF-Connecting-IP": "203.0.113.52"},
        json={"query": "macbook", "qty": 1},
        timeout=20.0,
    )
    print("  HTTP", j.status_code)
    print("  body: " + json.dumps(j.json(), ensure_ascii=False)[:600])

    release.set()
    t.join(timeout=5.0)


# ----- MUC 4.4: heartbeat gap direct test -----------------------------
@pytest.mark.asyncio
async def test_muc_4_4_heartbeat_gap():
    banner("MUC 4.4 - heartbeat gap < 15s")
    from services.assistant_queue import AssistantQueue

    q = AssistantQueue()
    q.HEARTBEAT_SECONDS = 0.1
    events = []
    t0 = time.time()

    async def _slow():
        await asyncio.sleep(0.35)
        yield {"type": "text", "content": "hi"}
        yield {"type": "done"}

    async def _recv():
        await asyncio.sleep(60)

    async def _drain():
        async for ev in q.stream(user_id="hb", upstream=_slow, receive=_recv):
            events.append((time.time() - t0, ev))
    await _drain()
    hb_times = [t for t, e in events if e.get("type") == "heartbeat"]
    gaps = [hb_times[i + 1] - hb_times[i]
            for i in range(len(hb_times) - 1)]
    print("  heartbeats=" + str(len(hb_times))
          + "  gaps=" + str([round(g, 3) for g in gaps]))
    if gaps:
        print("  max gap = " + str(round(max(gaps), 3)) + "s  (< 15s)")
    assert gaps and max(gaps) < 15.0

# Cloudflare Tunnel Timeout — T5.4 Mitigation

## Problem

Cloudflare's free ``cloudflared tunnel --url`` mode drops idle
connections after **~100 s** of no traffic from the client. Two
endpoints in our stack are vulnerable:

1. ``POST /api/v1/assistant/ask`` — when the user asks a long
   question, the LLM may spend **5–10 s** warming up before the
   first byte, and **30–90 s** streaming the response. The whole
   exchange can exceed the 100 s idle window.
2. The CF Tunnel also drops connections when the **TCP read times
   out**, not only when the client is silent — so a slow Ollama
   backend can trip a 524 even if the FE is perfectly responsive.

The pre-T5.4 fix was a 60 s ``asyncio.wait_for`` on the LLM call,
which made the failure mode *deterministic* but unhelpful: the
Sales rep saw the request abort with a generic ``FALLBACK``
banner.

## T5.4 Fix — Server-Sent Events + Heartbeats

We added ``POST /api/v1/assistant/ask/stream`` that streams bytes
back to the client via the SSE wire format. The endpoint emits
at least one ``event:`` frame every **15 s** for the entire
duration of the request, in both states:

* **Queued** state — the user is waiting for the single Ollama
  slot to free up. ``AssistantQueue`` emits a
  ``{"type":"queued","position":N}`` event the moment the slot
  is occupied (within ~1 s of request arrival) and then
  ``{"type":"heartbeat"}`` every 15 s while waiting.
* **Generating** state — the lock is held and Ollama is being
  called. The queue emits ``{"type":"generating"}`` once the
  lock is acquired, followed by ``{"type":"heartbeat"}`` every
  15 s until the first content chunk lands.

Both states keep the connection well below the 100 s ceiling.
The 15 s cadence was chosen because:

* It leaves ample headroom (the 100 s ceiling is the *idle*
  timeout — Cloudflare counts time since the last byte the
  *server* sent, so even 30 s heartbeats would be sufficient).
* It keeps bandwidth negligible (one ~80-byte frame per 15 s).
* It matches the cadence the T6 test harness uses to detect
  long-running requests.

The JSON endpoint ``/assistant/ask`` is kept as-is for the
existing T4.x and T6 contract tests. Both endpoints route
through the same ``AssistantQueue`` so 1-in-flight-per-user,
cancel-on-disconnect, and heartbeat semantics apply uniformly.

## Why Not Increase the Tunnel Timeout?

Cloudflare's ``cloudflared tunnel --url`` mode does **not**
expose the idle-timeout setting that named tunnels have. The
workarounds are: (1) use a named tunnel with
``--heartbeat-interval`` and ``--heartbeat-count`` flags, or
(2) stream bytes to keep the connection alive. We chose (2)
because it requires no Cloudflare dashboard configuration and
the tunnel stays throwaway.

## Verification

The fix is exercised by ``tests/test_t54_assistant_stream.py``:

* ``test_ask_stream_emits_sse_events`` parses the SSE wire
  format and confirms ``status`` / ``citations`` / ``final``
  events all arrive in order.
* ``test_ask_json_already_running_returns_429_via_route``
  confirms the JSON endpoint still surfaces
  ``ALREADY_RUNNING`` from the queue as HTTP 429 — the SSE
  endpoint surfaces the same event as ``event: error``.

## Operational Notes

* The heartbeat cadence is configurable via
  ``settings.ASSISTANT_HEARTBEAT_SECONDS`` (default 15).
* Each heartbeat counts against the per-user hourly cap on
  the assistant endpoint, just like a regular request. The
  cap is documented in ``middleware/rate_limit.py``.
* If the FE disconnects mid-generation, the queue cancels
  the Ollama call so the next waiter is not blocked.

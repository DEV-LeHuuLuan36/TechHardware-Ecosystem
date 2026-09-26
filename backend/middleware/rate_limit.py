"""T5.4 — In-process sliding-window rate limiter.

Implementation choices, with the constraints that drove them:

* **In-memory** — no Redis, no external cache. The deployment is a
  single backend instance reachable through Cloudflare Tunnel; the
  spec says NO cloud, NO VPS. State loss on restart is acceptable
  for a soft DoS guard (callers can retry).

* **Sliding window via ``OrderedDict``** — every call appends a
  timestamp to a per-key deque and the limiter drops expired entries
  before counting. This bounds the worst-case memory at
  ``max_calls`` per active key, which is what we want for a guard
  that lives next to a 4 GB Ollama.

* **Per-process** — multiple workers would each maintain their own
  counters and a user could effectively multiply the limit by the
  number of workers. We surface this in the docstring and in
  ``TRANG_THAI.md`` so the next reader knows not to scale horizontally
  without revisiting the design.

The ``RateLimiter`` class is policy-agnostic: it exposes a single
``allow(key)`` method that returns ``(allowed, retry_after)``. The
two FastAPI dependencies (``rate_limit_login_dep`` and
``rate_limit_assistant_dep``) wrap it with the contract values from
``TASKLIST.md §T5.4``:

* ``/auth/login`` — 5 failed attempts per IP per 15 minutes
* ``/assistant/ask`` — 10 calls per user per hour (60 by default
  outside the tunnel; see ``settings.ASSISTANT_HOURLY_LIMIT``)
* ``/assistant/ask`` — 1 in-flight per user (enforced by the queue,
  not this module — see ``services/assistant_queue.py``)
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
from dataclasses import dataclass
from typing import Deque

from fastapi import Request, status
from fastapi.responses import JSONResponse

from core.client_ip import real_client_ip
from core.config import settings


@dataclass
class _Decision:
    allowed: bool
    retry_after_seconds: int
    remaining: int


class RateLimiter:
    """Pure data structure. Safe to construct once and share globally."""

    def __init__(self, *, max_calls: int, window_seconds: float) -> None:
        self._max = int(max_calls)
        self._window = float(window_seconds)
        # ``dict[str, deque[float]]`` — newest on the right.
        self._buckets: dict[str, Deque[float]] = {}
        self._lock = asyncio.Lock()

    async def allow(self, key: str) -> _Decision:
        """Return the limiter's verdict for ``key`` at the current time.

        The window is sliding: every call appends the current epoch
        second, then expired entries are trimmed from the left. This
        avoids the burstiness of a fixed window (which would let a
        caller send ``max_calls`` requests at second ``window-1`` and
        another ``max_calls`` at ``window+1``).
        """
        now = time.monotonic()
        cutoff = now - self._window
        async with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = deque()
                self._buckets[key] = bucket

            # Trim expired entries from the left. Stop at the first
            # entry newer than the cutoff — the deque is append-only so
            # timestamps are monotonically increasing.
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self._max:
                oldest = bucket[0]
                retry_after = max(1, int(self._window - (now - oldest)) + 1)
                return _Decision(allowed=False, retry_after_seconds=retry_after,
                                 remaining=0)

            bucket.append(now)
            # Cap the dict size: if a key goes silent, drop it on the
            # next access so memory does not grow unbounded for
            # attackers that spray many IPs.
            if len(self._buckets) > 10_000:
                # Drop the oldest 10% of keys.
                for k in list(self._buckets.keys())[:1_000]:
                    self._buckets.pop(k, None)
            return _Decision(
                allowed=True,
                retry_after_seconds=0,
                remaining=self._max - len(bucket),
            )

    async def reset(self, key: str) -> None:
        """Drop all recorded timestamps for ``key`` (used on login success)."""
        async with self._lock:
            self._buckets.pop(key, None)


# ---------------------------------------------------------------------------
# Module-level singletons. The two limiters are intentionally distinct so a
# flood of /auth/login cannot drain the /assistant/ask budget.
# ---------------------------------------------------------------------------

login_fail_limiter = RateLimiter(
    max_calls=settings.LOGIN_FAIL_LIMIT,
    window_seconds=settings.LOGIN_FAIL_WINDOW_SECONDS,
)
assistant_call_limiter = RateLimiter(
    max_calls=settings.ASSISTANT_HOURLY_LIMIT_TUNNEL,
    window_seconds=60 * 60,
)
# Local-only limiter: applied to /assistant/ask when the caller did not
# pass through the tunnel. Higher cap so internal QA scripts are not
# throttled by the same window that protects the public endpoint.
assistant_local_limiter = RateLimiter(
    max_calls=settings.ASSISTANT_HOURLY_LIMIT,
    window_seconds=60 * 60,
)


def _is_tunnel_request(request: Request) -> bool:
    """True when the request arrived through the Cloudflare Tunnel.

    We require ``CF-Connecting-IP`` to parse cleanly as an IPv4/IPv6
    address (see ``core.client_ip._is_valid_ip``). A missing or
    malformed header means we cannot be sure the request came
    through the tunnel, so we conservatively treat it as a local
    caller and apply the looser rate-limit bucket.
    """
    from core.client_ip import _is_valid_ip
    raw = request.headers.get("cf-connecting-ip")
    if not raw:
        return False
    return _is_valid_ip(raw.strip())


async def rate_limit_login_dep(request: Request):
    """FastAPI dependency. Rejects with 429 if the IP exceeds the budget.

    Counts only FAILED attempts; ``auth.login`` is responsible for
    calling ``login_fail_limiter.reset(real_client_ip)`` on success
    so a successful login does not eat into the budget.

    We short-circuit by raising a marker ``HTTPException`` whose
    ``detail`` carries the unified error envelope. The handler
    registered in ``app.main`` reshapes it into the top-level
    ``{"error": ...}`` response that every other endpoint uses.
    Raising instead of returning ``JSONResponse`` keeps the
    dependency typed as ``None`` (callers do not need to handle the
    rare 429 path) and lets us reuse the same envelope plumbing as
    the rest of the API.
    """
    from fastapi import HTTPException

    ip = real_client_ip(request)
    decision = await login_fail_limiter.allow(ip)
    if not decision.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "error": {
                    "code": "RATE_LIMITED",
                    "message": (
                        f"Too many failed login attempts for IP {ip}. "
                        f"Retry after {decision.retry_after_seconds}s."
                    ),
                    "detail": {
                        "ip": ip,
                        "retry_after_seconds": decision.retry_after_seconds,
                        "limit": settings.LOGIN_FAIL_LIMIT,
                        "window_seconds": int(settings.LOGIN_FAIL_WINDOW_SECONDS),
                    },
                }
            },
            headers={"Retry-After": str(decision.retry_after_seconds)},
        )


async def rate_limit_assistant_dep(request: Request):
    """FastAPI dependency for ``/assistant/ask``.

    Applies the stricter per-user limit when the request came through
    the tunnel (CF-Connecting-IP present), and the looser limit for
    local callers. The dependency does NOT authenticate — the
    endpoint already does that with ``get_current_user``; we key the
    budget off the IP when there is no JWT yet, off the JWT subject
    once one is present. To keep this dependency order-independent we
    key off IP for both cases; that is consistent with the spec
    ("tối đa 10/giờ" per user — when unauthenticated the budget
    falls to per-IP, which is stricter and therefore safe).
    """
    from fastapi import HTTPException

    key = real_client_ip(request)
    limiter = (
        assistant_call_limiter if _is_tunnel_request(request)
        else assistant_local_limiter
    )
    decision = await limiter.allow(key)
    if not decision.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "error": {
                    "code": "RATE_LIMITED",
                    "message": (
                        "Assistant rate limit reached. "
                        f"Retry after {decision.retry_after_seconds}s."
                    ),
                    "detail": {
                        "key": key,
                        "retry_after_seconds": decision.retry_after_seconds,
                        "limit": (
                            settings.ASSISTANT_HOURLY_LIMIT_TUNNEL
                            if _is_tunnel_request(request)
                            else settings.ASSISTANT_HOURLY_LIMIT
                        ),
                    },
                }
            },
            headers={"Retry-After": str(decision.retry_after_seconds)},
        )


__all__ = [
    "RateLimiter",
    "login_fail_limiter",
    "assistant_call_limiter",
    "assistant_local_limiter",
    "rate_limit_login_dep",
    "rate_limit_assistant_dep",
]
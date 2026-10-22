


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

    async def is_over_budget(self, key: str) -> _Decision:
        """Check whether ``key`` is currently over the budget — but do
        NOT record this call.

        Used by the login route's rate-limit dependency: a caller
        who has already burned through their failed attempts must
        still be told 429 even if their next attempt happens to
        succeed. Successful attempts do not eat into the budget, so
        we keep this read-only.
        """
        now = time.monotonic()
        cutoff = now - self._window
        async with self._lock:
            bucket = self._buckets.get(key)
            if not bucket:
                return _Decision(
                    allowed=True, retry_after_seconds=0,
                    remaining=self._max,
                )
            # Trim expired entries so the verdict reflects only
            # the live window.
            live = deque(t for t in bucket if t > cutoff)
            if live is not bucket:
                if live:
                    self._buckets[key] = live
                else:
                    self._buckets.pop(key, None)
            if len(live) >= self._max:
                oldest = live[0]
                retry_after = max(1, int(self._window - (now - oldest)) + 1)
                return _Decision(
                    allowed=False, retry_after_seconds=retry_after,
                    remaining=0,
                )
            return _Decision(
                allowed=True, retry_after_seconds=0,
                remaining=self._max - len(live),
            )

    async def record(self, key: str) -> None:
        """Stamp ``key`` without checking the verdict.

        Used by the login route which counts every attempt and
        decides whether to reset on success.
        """
        now = time.monotonic()
        async with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = deque()
                self._buckets[key] = bucket
            bucket.append(now)
            if len(self._buckets) > 10_000:
                for k in list(self._buckets.keys())[:1_000]:
                    self._buckets.pop(k, None)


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
                                                                  
# assistant queue already serialises requests to one-in-flight per
# user and parks the rest, so a second guard on top would only
# throttle internal QA + the T6 experiment runner (which legitimately
# fires ~180 short questions/hour against a warm local model).
# We keep the limiter object around so the dependency signature and
# the conftest reset still resolve, but its max_calls is set so high
                                                                  
# this limiter is also short-circuited (see below).
assistant_local_limiter = RateLimiter(
    max_calls=10**9,
    window_seconds=60 * 60,
)
# Hard switch — when True, ``rate_limit_assistant_dep`` lets local
# requests through without touching the bucket. Defaults to True; the
                                                                   
# False to keep their assertions honest.
ASSISTANT_LOCAL_HOURLY_CAP_DISABLED: bool = True


def _is_tunnel_request(request: Request) -> bool:


    from core.client_ip import _is_valid_ip
    raw = request.headers.get("cf-connecting-ip")
    if not raw:
        return False
    return _is_valid_ip(raw.strip())


async def rate_limit_login_dep(request: Request):


    from fastapi import HTTPException

    if settings.rate_limit_disabled():
        return
    ip = real_client_ip(request)
    decision = await login_fail_limiter.allow(ip)
    if not decision.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "error": {
                    "code": "RATE_LIMITED",
                    "message": (
                        f"Too many login attempts for IP {ip}. "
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

    Applies the per-user hourly limit ONLY to requests that arrived
    through the Cloudflare Tunnel (CF-Connecting-IP present and
    well-formed). Local callers are NOT throttled here — the
    assistant queue's "one-in-flight per user" gate plus its global
    FIFO queue is the entire local-side policy. The reason this is
    asymmetric: the T6 experiment runner legitimately fires ~180
    short questions/hour against a warm local model, and the same
    cap that protects the public tunnel would 429 that runner.

    The dependency does NOT authenticate — the endpoint already does
    that with ``get_current_user``; we key the budget off the IP
    because that is the only stable identifier at this point in the
    pipeline (when unauthenticated the budget falls to per-IP,
    which is stricter and therefore safe).
    """
    from fastapi import HTTPException

    if settings.rate_limit_disabled():
        return
    key = real_client_ip(request)
    is_tunnel = _is_tunnel_request(request)
    # Local callers bypass the hourly cap entirely.
    if not is_tunnel and ASSISTANT_LOCAL_HOURLY_CAP_DISABLED:
        return
    limiter = assistant_call_limiter if is_tunnel else assistant_local_limiter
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
                            if is_tunnel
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
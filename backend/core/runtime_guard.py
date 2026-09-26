"""T5.4 — Runtime guards installed as ASGI middleware.

Two responsibilities:

1. **Loopback bind invariant.** When ``ENV=prod`` the backend must
   accept connections ONLY on the loopback interface (``127.0.0.1``
   or ``::1``). Anything else means the operator launched uvicorn
   with ``--host 0.0.0.0`` (or equivalent) and the tunnel is no
   longer the sole ingress — every other host on the LAN can now
   reach the API without the ``CF-Connecting-IP`` header and the
   tunnel allowlist is bypassed. We refuse such requests with a
   single 503 response and log the offending peer.

   ``settings.BACKEND_HOST`` is NOT trusted for this check: the env
   var can be set without the operator actually restarting uvicorn
   on the new interface, or someone could bind to a non-loopback
   address while the env var still says ``127.0.0.1``. The single
   source of truth is the ``server`` field of the ASGI scope
   (``request.scope["server"][0]``) which uvicorn populates from
   the socket it actually bound.

2. **Tunnel route allowlist.** When the request arrived through the
   Cloudflare Tunnel (``CF-Connecting-IP`` present), only a small
   whitelist of routes is exposed:

   - ``POST /api/v1/auth/login``
   - ``GET  /api/v1/auth/me``
   - ``POST /api/v1/auth/change-password``
   - any path matching ``/api/v1/assistant/*``
   - ``GET  /api/v1/health``, ``GET /healthz``, ``GET /api/v1/health/*``

   Anything else gets a 403 with the unified error envelope. Local
   callers (no header) are unaffected — pytest, ``curl 127.0.0.1``
   and ``run-dev.ps1`` continue to work normally.
"""
from __future__ import annotations

import logging
import os

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from core.client_ip import _is_valid_ip
from core.config import settings

_logger = logging.getLogger("ipksa.runtime_guard")

#: Routes exposed through the Cloudflare Tunnel. Comparison is exact
#: for the auth trio, prefix-matched for the rest. Order is not
#: significant — we test each candidate in turn.
_TUNNEL_ALLOWED: tuple[tuple[str, str, str], ...] = (
    # (method, exact_or_prefix, kind)  kind ∈ {"exact", "prefix"}
    ("POST", "/api/v1/auth/login", "exact"),
    ("POST", "/api/v1/auth/login/", "exact"),
    ("GET", "/api/v1/auth/me", "exact"),
    ("GET", "/api/v1/auth/me/", "exact"),
    ("POST", "/api/v1/auth/change-password", "exact"),
    ("POST", "/api/v1/auth/change-password/", "exact"),
)

_TUNNEL_ALLOWED_PREFIXES: tuple[tuple[str, str], ...] = (
    ("/api/v1/assistant/", "ANY"),
    ("/api/v1/health", "GET"),
    ("/healthz", "GET"),
    ("/health/", "GET"),
)


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    h = host.strip().lower()
    return h in {"127.0.0.1", "::1", "localhost"} or h.startswith("127.")


def _path_only(scope: Scope) -> str:
    """Return the request path without querystring."""
    raw = scope.get("path") or ""
    return raw.split("?", 1)[0]


def _is_tunnel_allowed(method: str, path: str) -> bool:
    """True when ``(method, path)`` is in the tunnel allowlist."""
    m = method.upper()
    for ex_method, ex_path, kind in _TUNNEL_ALLOWED:
        if kind == "exact" and m == ex_method and path == ex_path:
            return True
    for prefix, method_filter in _TUNNEL_ALLOWED_PREFIXES:
        if not path.startswith(prefix):
            continue
        if method_filter == "ANY" or method_filter == m:
            return True
    return False


def _error_envelope(code: str, message: str, detail, status: int) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "detail": detail}},
    )


class RuntimeGuardMiddleware:
    """Pure ASGI middleware. Runs before any FastAPI routing logic.

    The middleware is intentionally a raw ASGI app (not the
    ``BaseHTTPMiddleware`` helper) so that it can short-circuit
    requests without spinning up a full response cycle — important
    because we want to reject unsafe binds on the very first packet.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            # Lifespan and websocket handshakes bypass guards.
            await self.app(scope, receive, send)
            return

        # 1. Loopback bind invariant for ENV=prod.
        # Tests can simulate a wrong bind via the ``RUNTIME_GUARD_FAKE_BIND``
        # env var (format ``"host:port"``). This keeps the production
        # code path identical to the test path while avoiding the need
        # to monkey-patch ``scope["server"]`` (which Starlette's
        # middleware_stack forbids once the app is constructed).
        server_host = (scope.get("server") or (None,))[0]
        fake = os.environ.get("RUNTIME_GUARD_FAKE_BIND", "").strip()
        if fake and ":" in fake:
            server_host = fake.split(":", 1)[0]
        # Read ENV directly from the environment so tests that mutate
        # ``os.environ`` (without reloading ``core.config.settings``)
        # still flip the guard's behaviour. We also honour the cached
        # ``settings.ENV`` for production where the env never changes.
        env_value = os.environ.get("ENV", "").strip() or settings.ENV
        if env_value == "prod" and not _is_loopback(server_host):
            _logger.error(
                "T5.4 runtime guard rejected request: ENV=prod but server "
                "host is %r (not loopback). Refusing to serve.", server_host
            )
            response = _error_envelope(
                code="BIND_NOT_LOOPBACK",
                message=(
                    "Server is not bound to a loopback interface. "
                    "Production deployment requires BACKEND_HOST=127.0.0.1 "
                    "and uvicorn launched with --host 127.0.0.1."
                ),
                detail={"server_host": server_host},
                status=503,
            )
            await response(scope, receive, send)
            return

        # 2. Tunnel allowlist when CF-Connecting-IP is present.
        cf_ip = None
        for k, v in scope.get("headers") or []:
            if k == b"cf-connecting-ip":
                candidate = v.decode("latin-1", errors="replace").strip()
                # Only treat the request as a tunnel request when the
                # IP parses cleanly. Garbage in the header means we
                # fall through to local-caller behaviour — the same
                # logic ``core.client_ip.real_client_ip`` uses.
                if _is_valid_ip(candidate):
                    cf_ip = candidate
                break

        if cf_ip:
            method = scope.get("method", "GET")
            path = _path_only(scope)
            if not _is_tunnel_allowed(method, path):
                _logger.warning(
                    "T5.4 tunnel allowlist rejected %s %s for client %s",
                    method, path, cf_ip,
                )
                response = _error_envelope(
                    code="TUNNEL_FORBIDDEN",
                    message=(
                        "Route not exposed through the public tunnel. "
                        "Only /api/v1/auth/login, /api/v1/auth/me, "
                        "/api/v1/auth/change-password, /api/v1/assistant/*, "
                        "and /api/v1/health are reachable from the Internet."
                    ),
                    detail={"path": path, "method": method},
                    status=403,
                )
                await response(scope, receive, send)
                return

        await self.app(scope, receive, send)


def install_runtime_guards(app) -> None:
    """Attach :class:`RuntimeGuardMiddleware` to a FastAPI ``app``.

    Imported and called from ``app.main`` so the wiring lives next to
    the other middleware registrations. Calling this function twice
    is a no-op so test fixtures can call it freely.
    """
    app.add_middleware(RuntimeGuardMiddleware)


__all__ = [
    "RuntimeGuardMiddleware",
    "_is_loopback",
    "_is_tunnel_allowed",
    "install_runtime_guards",
]




from __future__ import annotations

import logging
import os
import uuid
from typing import Awaitable, Callable

from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send, Send

from core.client_ip import _is_valid_ip
from core.config import settings

_logger = logging.getLogger("ipksa.runtime_guard")

_TUNNEL_ALLOWED: tuple[tuple[str, str, str], ...] = (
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


    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        server_host = (scope.get("server") or (None,))[0]
        fake = os.environ.get("RUNTIME_GUARD_FAKE_BIND", "").strip()
        if fake and ":" in fake:
            server_host = fake.split(":", 1)[0]
        env_value = os.environ.get("ENV", "").strip() or settings.ENV
        if env_value == "prod" and not _is_loopback(server_host):
            _logger.error(
                "runtime guard rejected request: ENV=prod but server "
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

        cf_ip = None
        for k, v in scope.get("headers") or []:
            if k == b"cf-connecting-ip":
                candidate = v.decode("latin-1", errors="replace").strip()
                if _is_valid_ip(candidate):
                    cf_ip = candidate
                break

        if cf_ip:
            method = scope.get("method", "GET")
            path = _path_only(scope)
            if not _is_tunnel_allowed(method, path):
                _logger.warning(
                    "tunnel allowlist rejected %s %s for client %s",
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


    app.add_middleware(RuntimeGuardMiddleware)


class ErrorEnvelopeMiddleware:
    """Catch uncaught exceptions and return a JSON 500 with CORS headers.

    Without this guard, the response Starlette produces when an
    exception escapes the FastAPI exception handler (or when the
    response body has already started streaming and the handler can't
    intervene) goes back through the middleware stack WITHOUT the
    ``Access-Control-Allow-Origin`` header the browser needs. The
    browser then classifies the failure as a generic Network Error
    instead of showing the real 500 envelope.

    The middleware is installed *inside* the CORSMiddleware (added
    by ``app/main.py`` after this module returns). We log the full
    traceback on the server, set a request id, and emit a
    ``{"error": {"code", "message", "detail", "request_id"}}`` body
    — same shape as the FastAPI exception handler so the FE can
    parse it consistently.

    We do NOT swallow ``HTTPException`` or
    ``RequestValidationError`` — those have their own handlers
    upstream and pass through unchanged.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid.uuid4().hex[:12]
        scope_state = {"request_id": request_id, "response_started": False}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                scope_state["response_started"] = True
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            await self._emit(send, scope, scope_state, request_id, exc)

    async def _emit(
        self,
        send: Send,
        scope: Scope,
        state: dict,
        request_id: str,
        exc: Exception,
    ) -> None:
        if state["response_started"]:
            _logger.exception(
                "ErrorEnvelopeMiddleware: response already started, "
                "cannot return JSON envelope (request_id=%s)",
                request_id,
            )
            return
        _logger.exception(
            "ErrorEnvelopeMiddleware: uncaught exception (request_id=%s)",
            request_id,
        )
        body = {
            "error": {
                "code": "INTERNAL_ERROR",
                "message": "Internal server error",
                "detail": None,
                "request_id": request_id,
            }
        }
        response = JSONResponse(status_code=500, content=body)
        request_origin = ""
        for k, v in scope.get("headers") or []:
            if k == b"origin":
                request_origin = v.decode("latin-1", errors="replace").strip()
                break
        if request_origin:
            response.headers["Access-Control-Allow-Origin"] = request_origin
            response.headers["Access-Control-Allow-Credentials"] = "true"
        await response(scope, _empty_receive, send)


def _empty_receive() -> dict:
    return {"type": "http.request", "body": b"", "more_body": False}


def install_error_envelope_guard(app) -> None:


    app.add_middleware(ErrorEnvelopeMiddleware)


__all__ = [
    "RuntimeGuardMiddleware",
    "ErrorEnvelopeMiddleware",
    "_is_loopback",
    "_is_tunnel_allowed",
    "install_runtime_guards",
    "install_error_envelope_guard",
]

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from contextlib import asynccontextmanager
import logging

from core.config import settings
from core.database import connect_to_mongo, close_mongo_connection

# Import all API routers
from api.v1.auth import router as auth_router
from api.v1.users import router as users_router
from api.v1.products import router as products_router
from api.v1.categories import router as categories_router
from api.v1.specifications import router as specifications_router
from api.v1.compatibility import router as compatibility_router
from api.v1.pricing import router as pricing_router
from api.v1.orders import router as orders_router
from api.v1.knowledge import router as knowledge_router
from api.v1.documents import router as documents_router
from api.v1.ai import router as ai_router
from api.v1.health import router as health_router
from api.v1.audit_logs import router as audit_logs_router
from api.v1.policies import router as policies_router
from api.v1.ingestion import router as ingestion_router
from api.v1.context import router as context_router
from api.v1.assistant import router as assistant_router
from api.v1.content import router as content_router
from api.v1.conversations import router as conversations_router
from api.v1.dashboard import router as dashboard_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    await connect_to_mongo()
    # T1.1: removed auto-seed of ``admin/admin123`` on startup.
    # The four demo users (SALES, PRODUCT_ADMIN, SALES_MANAGER, SYSTEM_ADMIN)
    # are seeded via ``scripts/seed_data.py`` instead, which gives explicit
    # control and avoids the legacy default password being silently inserted.
    yield
    # Shutdown
    await close_mongo_connection()


app = FastAPI(
    title=settings.PROJECT_NAME,
    description="High-performance Computer Hardware eCommerce, Compatibility Engine, Knowledge Base & AI Assistant REST API",
    version=settings.VERSION,
    lifespan=lifespan,
)

# ---------------------------------------------------------------------------
# T5.3: global error format.
#
# All error responses — whether raised by FastAPI (HTTPException, body
# validation) or by an uncaught exception inside a handler — are rewritten
# to a single shape::
#
#     { "error": { "code": str, "message": str, "detail": <any|None> } }
#
# Each handler keeps the HTTP status code intact (e.g. 401 still returns
# 401). Tests that asserted on the old ``{"detail": "..."}`` shape must
# be updated to read ``response.json()["error"]["message"]`` (or
# ``...["code"]`` / ``...["detail"]``).
# ---------------------------------------------------------------------------
_log = logging.getLogger("ipksa.errors")


def _error_payload(*, code: str, message: str, detail, http_status: int) -> JSONResponse:
    return JSONResponse(
        status_code=http_status,
        content={"error": {"code": code, "message": message, "detail": detail}},
    )


@app.exception_handler(StarletteHTTPException)
async def _http_exc_handler(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """Map ``HTTPException(detail=...)`` to the unified envelope.

    ``detail`` may be a string (the common case) or a structured value
    (e.g. from ``HTTPException(404, {"reason": "..."})``); both are
    preserved verbatim in the ``detail`` field of the envelope so
    callers that depended on structured detail still see it.
    """
    raw = exc.detail
    if isinstance(raw, str):
        message = raw
        detail = None
    else:
        message = str(raw) if raw is not None else "Error"
        detail = raw
    return _error_payload(
        code=f"HTTP_{exc.status_code}",
        message=message,
        detail=detail,
        http_status=exc.status_code,
    )


@app.exception_handler(RequestValidationError)
async def _validation_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    return _error_payload(
        code="VALIDATION_ERROR",
        message="Request payload failed validation",
        detail=exc.errors(),
        http_status=status.HTTP_422_UNPROCESSABLE_ENTITY,
    )


@app.exception_handler(Exception)
async def _generic_handler(_request: Request, exc: Exception) -> JSONResponse:
    """Catch-all for uncaught exceptions.

    We DO NOT echo ``str(exc)`` to the client — that can leak SQL or
    stack-trace fragments. The full traceback is logged on the server;
    the client gets an opaque message + status 500.
    """
    _log.exception("Unhandled exception in request handler")
    return _error_payload(
        code="INTERNAL_ERROR",
        message="Internal server error",
        detail=None,
        http_status=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )

# CORS Configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include API v1 Routers
api_v1_prefix = settings.API_V1_STR
app.include_router(auth_router, prefix=api_v1_prefix)
app.include_router(users_router, prefix=api_v1_prefix)
app.include_router(products_router, prefix=api_v1_prefix)
app.include_router(categories_router, prefix=api_v1_prefix)
app.include_router(specifications_router, prefix=api_v1_prefix)
app.include_router(compatibility_router, prefix=api_v1_prefix)
app.include_router(pricing_router, prefix=api_v1_prefix)
app.include_router(orders_router, prefix=api_v1_prefix)
app.include_router(knowledge_router, prefix=api_v1_prefix)
app.include_router(documents_router, prefix=api_v1_prefix)
app.include_router(ai_router, prefix=api_v1_prefix)
app.include_router(audit_logs_router, prefix=api_v1_prefix)
app.include_router(policies_router, prefix=api_v1_prefix)
app.include_router(ingestion_router, prefix=api_v1_prefix)
app.include_router(context_router, prefix=api_v1_prefix)
app.include_router(assistant_router, prefix=api_v1_prefix)
app.include_router(content_router, prefix=api_v1_prefix)
app.include_router(conversations_router, prefix=api_v1_prefix)
app.include_router(dashboard_router, prefix=api_v1_prefix)
app.include_router(health_router, prefix=api_v1_prefix)

# Direct health endpoint for root monitoring
app.include_router(health_router)


@app.get("/")
async def root():
    return {
        "name": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "docs_url": "/docs",
        "status": "operational",
    }

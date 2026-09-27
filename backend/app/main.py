from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from contextlib import asynccontextmanager
import logging

from core.config import settings
from core.database import connect_to_mongo, close_mongo_connection
from core.runtime_guard import install_runtime_guards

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
    # T5.4 — refuse to start when ENV=prod and any user still uses a
    # plaintext password from ``scripts/seed_users.py``. We VERIFY
    # against the hash (bcrypt-verbatim), not the hash string itself,
    # because bcrypt salts the hash so the same password yields a
    # different hash every time.
    if settings.ENV == "prod":
        await _verify_no_demo_passwords()
    # T1.1: removed auto-seed of ``admin/admin123`` on startup.
    # The four demo users (SALES, PRODUCT_ADMIN, SALES_MANAGER, SYSTEM_ADMIN)
    # are seeded via ``scripts/seed_data.py`` instead, which gives explicit
    # control and avoids the legacy default password being silently inserted.
    yield
    # Shutdown
    await close_mongo_connection()


#: Plaintext passwords that seed ``scripts/seed_users.py`` writes into
#: the four RBAC demo accounts. The list lives here (not in the seed
#: script) because the prod guard MUST be able to verify the same set
#: even when the seed script is not in the production image.
DEMO_SEED_PASSWORDS: tuple[str, ...] = (
    "Sales@2026",
    "ProdAdm@2026",
    "SalesMgr@2026",
    "SysAdm@2026",
)


#: T5.4 — Legacy default passwords that the prod startup guard MUST
#: also reject. These were used by the pre-T1.1 ``admin/admin123``
#: bootstrap account (removed from the seed script but still worth
#: catching if someone restores the legacy account manually or
#: imports a database dump). They live in their own tuple — distinct
#: from :data:`DEMO_SEED_PASSWORDS` — so the two lists stay easy to
#: audit separately and the seed-password drift test only checks the
#: four demo entries.
LEGACY_DEFAULT_PASSWORDS: tuple[str, ...] = (
    "admin123",
)


async def _verify_no_demo_passwords() -> None:
    """Hard-fail ENV=prod when any user is still using a seed password.

    We use ``passlib.verify`` (constant-time) against every user's
    stored ``hashed_password``; a single match aborts startup with a
    clear message. The check runs only when ``ENV=prod`` so dev and
    CI never trip on it.

    The function takes no arguments and reads the singleton Mongo
    client via :func:`core.database.get_database`. Tests that want
    to exercise the happy/sad path without a live DB should patch
    ``passlib.context.CryptContext.verify`` directly (see
    ``tests/test_t54_demo_account_guard.py``).
    """
    from passlib.context import CryptContext

    from core.database import get_database

    _pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")
    db = get_database()
    if db is None:
        # No DB at startup (tests can construct Settings without
        # Mongo); skip the check rather than crash before app boots.
        return

    users = await db["users"].find(
        {}, {"username": 1, "hashed_password": 1}
    ).to_list(length=None)

    # T5.4 — combine the demo seed passwords with the legacy default
    # list (``admin123`` and friends). The legacy list catches
    # accounts someone may have re-created by hand or restored from
    # a database dump. Both lists are checked in a single pass so a
    # bcrypt-verify failure on one does not leak timing information
    # about which list matched.
    forbidden_passwords = DEMO_SEED_PASSWORDS + LEGACY_DEFAULT_PASSWORDS

    offenders: list[str] = []
    for u in users:
        stored = u.get("hashed_password") or ""
        if not stored:
            continue
        for pw in forbidden_passwords:
            try:
                if _pwd.verify(pw, stored):
                    offenders.append(str(u.get("username") or "<no-username>"))
                    break
            except Exception:
                # Malformed hash (e.g. legacy plaintext) — treat as a
                # verification failure. The next passlib call would
                # also fail, so we continue rather than crash the loop.
                continue

    if offenders:
        raise RuntimeError(
            "ENV=prod refuses to start: the following users still have a "
            "default password (demo seed or legacy default). Reset their "
            "passwords (e.g. via POST /auth/change-password) before "
            "deploying: "
            + ", ".join(offenders)
        )


app = FastAPI(
    title=settings.PROJECT_NAME,
    description="High-performance Computer Hardware eCommerce, Compatibility Engine, Knowledge Base & AI Assistant REST API",
    version=settings.VERSION,
    lifespan=lifespan,
)

# T5.4 — Runtime guards (loopback bind + tunnel allowlist). Must be
# installed BEFORE any router so they can short-circuit before routing
# cost is paid.
install_runtime_guards(app)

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

    ``detail`` may be a string (the common case), a structured value
    (e.g. from ``HTTPException(404, {"reason": "..."})``) or a
    pre-built envelope from a dependency that already followed the
    ``{"error": {"code", "message", "detail"}}`` shape (e.g.
    ``middleware/rate_limit.py``). The handler is idempotent: a
    pre-built envelope is returned verbatim so the caller sees the
    dependency's own ``code``/``message`` instead of the generic
    ``HTTP_<status>`` fallback.
    """
    raw = exc.detail
    headers = getattr(exc, "headers", None)

    # Case 1: dependency already produced the envelope.
    if (
        isinstance(raw, dict)
        and isinstance(raw.get("error"), dict)
        and "code" in raw["error"]
        and "message" in raw["error"]
    ):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": raw["error"]},
            headers=headers,
        )

    # Case 2: plain string detail.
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

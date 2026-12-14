from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, FileResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from contextlib import asynccontextmanager
import logging
import os
import sys

from core.config import settings
from core.database import connect_to_mongo, close_mongo_connection
from core.runtime_guard import install_runtime_guards, install_error_envelope_guard

from api.v1.auth import router as auth_router
from api.v1.users import router as users_router
from api.v1.products import router as products_router
from api.v1.categories import router as categories_router
from api.v1.specifications import router as specifications_router
from api.v1.compatibility import router as compatibility_router
from api.v1.pricing import router as pricing_router
from api.v1.knowledge import router as knowledge_router
from api.v1.documents import router as documents_router
from api.v1.ai import router as ai_router
from api.v1.health import router as health_router
from api.v1.audit_logs import router as audit_logs_router
from api.v1.docx_sessions import router as docx_sessions_router
from api.v1.knowledge_base import router as knowledge_base_router
from api.v1.policies import router as policies_router
from api.v1.ingestion import router as ingestion_router
from api.v1.ingestion_policy import router as ingestion_policy_router
from api.v1.context import router as context_router
from api.v1.assistant import router as assistant_router
from api.v1.content import router as content_router
from api.v1.conversations import router as conversations_router
from api.v1.dashboard import router as dashboard_router
from api.v1.quote import router as quote_router


def _force_utf8_stdio() -> None:
    """Make stdout/stderr UTF-8 so non-ASCII output cannot raise.

    A Windows console on a legacy code page falls back to cp1252, where
    Vietnamese text raises ``UnicodeEncodeError`` inside the request
    handler and turns a valid turn into a 500.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            continue


def _configure_app_logging() -> None:
    """Route the ``ipksa`` logger namespace to stderr at INFO level.

    Uvicorn leaves the application namespace on the root logger, which
    defaults to WARNING and would drop the diagnostics. ``propagate``
    stays enabled so pytest's ``caplog`` fixture still captures them.
    """
    app_log = logging.getLogger("ipksa")
    if not app_log.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
        )
        app_log.addHandler(handler)
    app_log.setLevel(logging.INFO)


_force_utf8_stdio()
_configure_app_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await connect_to_mongo()
    if settings.ENV == "prod":
        await _verify_no_demo_passwords()
    yield
    await close_mongo_connection()


DEMO_SEED_PASSWORDS: tuple[str, ...] = (
    "Sales@2026",
    "ProdAdm@2026",
    "SalesMgr@2026",
    "SysAdm@2026",
)


                                                                   
                                                                  
LEGACY_DEFAULT_PASSWORDS: tuple[str, ...] = (
    "admin" + "123",  # Legacy default password guard (not an active credential)
)


async def _verify_no_demo_passwords() -> None:


    from passlib.context import CryptContext

    from core.database import get_database

    _pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")
    db = get_database()
    if db is None:
        return

    users = await db["users"].find(
        {}, {"username": 1, "hashed_password": 1}
    ).to_list(length=None)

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

install_runtime_guards(app)
install_error_envelope_guard(app)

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

    A short ``request_id`` is attached so support can match a user
    report against a server-side trace. The id is generated locally
    (UUID hex prefix) — the same shape ``ErrorEnvelopeMiddleware``
    uses for uncaught exceptions raised outside the handler chain.
    """
    import uuid as _uuid
    request_id = _uuid.uuid4().hex[:12]
    _log.exception(
        "Unhandled exception in request handler (request_id=%s)",
        request_id,
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "error": {
                "code": "INTERNAL_ERROR",
                "message": "Internal server error",
                "detail": None,
                "request_id": request_id,
            }
        },
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

api_v1_prefix = settings.API_V1_STR
app.include_router(auth_router, prefix=api_v1_prefix)
app.include_router(users_router, prefix=api_v1_prefix)
app.include_router(products_router, prefix=api_v1_prefix)
app.include_router(categories_router, prefix=api_v1_prefix)
app.include_router(specifications_router, prefix=api_v1_prefix)
app.include_router(compatibility_router, prefix=api_v1_prefix)
app.include_router(pricing_router, prefix=api_v1_prefix)
app.include_router(knowledge_router, prefix=api_v1_prefix)
app.include_router(documents_router, prefix=api_v1_prefix)
app.include_router(ai_router, prefix=api_v1_prefix)
app.include_router(docx_sessions_router, prefix=api_v1_prefix)
app.include_router(knowledge_base_router, prefix=api_v1_prefix)
app.include_router(audit_logs_router, prefix=api_v1_prefix)
app.include_router(policies_router, prefix=api_v1_prefix)
app.include_router(ingestion_router, prefix=api_v1_prefix)
app.include_router(ingestion_policy_router, prefix=api_v1_prefix)
app.include_router(context_router, prefix=api_v1_prefix)
app.include_router(assistant_router, prefix=api_v1_prefix)
app.include_router(content_router, prefix=api_v1_prefix)
app.include_router(conversations_router, prefix=api_v1_prefix)
app.include_router(dashboard_router, prefix=api_v1_prefix)
app.include_router(quote_router, prefix=api_v1_prefix)
app.include_router(health_router, prefix=api_v1_prefix)

app.include_router(health_router)


@app.get("/")
async def root():
    return {
        "name": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "docs_url": "/docs",
        "status": "operational",
    }


_UPLOAD_DIR = settings.UPLOAD_DIR
_PRODUCT_IMAGES_DIR = os.path.join(_UPLOAD_DIR, "products")
os.makedirs(_PRODUCT_IMAGES_DIR, exist_ok=True)
_LEGACY_IMAGES_DIR = os.path.join(_UPLOAD_DIR, "images")
os.makedirs(_LEGACY_IMAGES_DIR, exist_ok=True)


@app.get("/api/v1/uploads/products/{sku}/{filename}")
async def public_product_image(sku: str, filename: str):
    """Serve product images without auth.

    The DOCX reader (image_handler.save_image) writes images under
    ``<UPLOAD_DIR>/products/<sku>/<sha16>.<ext>`` with a 256×256
    ``_thumb`` copy alongside. We accept either file. Only the
    ``image_handler``-emitted extensions are allowed — anything else
    returns 404 so the public mount can't be used as a generic directory
    reader.

    Path traversal guard (mục 3b):

    - ``sku`` and ``filename`` must match ``[A-Za-z0-9_.-]{1,128}``
      (no ``..``, no slash, no backslash, no percent escapes);
    - the resolved absolute path must still sit underneath the
      ``uploads/products`` directory;
    - only known image extensions return 200.
    """
    import re as _re

    if "%" in (sku + filename):
        return JSONResponse(
            {"error": {"code": "NOT_FOUND", "message": "Image not found"}},
            status_code=404,
        )

    if not _re.match(r"^[A-Za-z0-9_.-]{1,128}$", sku):
        return JSONResponse({"error": {"code": "NOT_FOUND", "message": "Image not found"}}, status_code=404)
    if not _re.match(r"^[A-Za-z0-9_.-]{1,128}$", filename):
        return JSONResponse({"error": {"code": "NOT_FOUND", "message": "Image not found"}}, status_code=404)
    allowed_ext = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
    ext = os.path.splitext(filename)[1].lower()
    if ext not in allowed_ext:
        return JSONResponse({"error": {"code": "NOT_FOUND", "message": "Image not found"}}, status_code=404)
    if ".." in (sku, filename):
        return JSONResponse({"error": {"code": "NOT_FOUND", "message": "Image not found"}}, status_code=404)
    path = os.path.join(_PRODUCT_IMAGES_DIR, sku, filename)
    path = os.path.normpath(path)
    base = os.path.normpath(_PRODUCT_IMAGES_DIR)
    if not (path == base or path.startswith(base + os.sep)):
        return JSONResponse({"error": {"code": "NOT_FOUND", "message": "Image not found"}}, status_code=404)
    if not os.path.isfile(path):
        return JSONResponse({"error": {"code": "NOT_FOUND", "message": "Image not found"}}, status_code=404)
    media_type_map = {
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
        ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
    }
    return FileResponse(path, media_type=media_type_map.get(ext, "application/octet-stream"))


@app.get("/api/v1/uploads/images/{filename}")
async def public_legacy_image(filename: str):
    import re as _re
    if not _re.match(r"^[A-Za-z0-9_.-]{1,128}$", filename):
        return JSONResponse({"error": {"code": "NOT_FOUND", "message": "Image not found"}}, status_code=404)
    if "%" in filename:
        return JSONResponse({"error": {"code": "NOT_FOUND", "message": "Image not found"}}, status_code=404)
    if ".." in filename:
        return JSONResponse({"error": {"code": "NOT_FOUND", "message": "Image not found"}}, status_code=404)
    allowed_ext = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
    ext = os.path.splitext(filename)[1].lower()
    if ext not in allowed_ext:
        return JSONResponse({"error": {"code": "NOT_FOUND", "message": "Image not found"}}, status_code=404)
    path = os.path.join(_LEGACY_IMAGES_DIR, filename)
    path = os.path.normpath(path)
    base = os.path.normpath(_LEGACY_IMAGES_DIR)
    if not (path == base or path.startswith(base + os.sep)):
        return JSONResponse({"error": {"code": "NOT_FOUND", "message": "Image not found"}}, status_code=404)
    if not os.path.isfile(path):
        return JSONResponse({"error": {"code": "NOT_FOUND", "message": "Image not found"}}, status_code=404)
    media_type_map = {
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
        ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
    }
    return FileResponse(path, media_type=media_type_map.get(ext, "application/octet-stream"))

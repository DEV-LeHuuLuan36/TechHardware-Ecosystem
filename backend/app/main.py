from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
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

from fastapi import APIRouter
from datetime import datetime
from core.database import get_database
from schemas import HealthResponse

router = APIRouter(tags=["health"])

@router.get("/health", response_model=HealthResponse)
@router.get("/healthz", response_model=HealthResponse)
async def health_check():
    db = get_database()
    db_status = "connected"
    try:
        if db is not None:
            await db.command("ping")
        else:
            db_status = "disconnected"
    except Exception as e:
        db_status = f"error: {str(e)}"

    return HealthResponse(
        status="healthy",
        database=db_status,
        ai_provider="ready (Ollama / Hardware Advisory Fallback Engine)",
        timestamp=datetime.utcnow()
    )

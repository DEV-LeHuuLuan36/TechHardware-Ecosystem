from pydantic_settings import BaseSettings
from typing import List
import os

class Settings(BaseSettings):
    PROJECT_NAME: str = "TechHardware & Knowledge Ecosystem"
    VERSION: str = "1.0.0"
    API_V1_STR: str = "/api/v1"
    
    # Server configuration
    BACKEND_HOST: str = "127.0.0.1"
    BACKEND_PORT: int = 8000
    
    # MongoDB configuration
    ENV: str = "dev"
    MONGODB_URI: str = "mongodb://127.0.0.1:27017"
    MONGODB_DATABASE: str = "tech_hardware_db"
    MONGODB_URI_PROD: str = ""

    @property
    def EFFECTIVE_MONGODB_URI(self) -> str:
        if self.ENV == "prod" and self.MONGODB_URI_PROD:
            return self.MONGODB_URI_PROD
        return self.MONGODB_URI

    # Security & Auth
    JWT_SECRET: str = "super-secret-jwt-key-techhardware-2026-secure-token"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 480  # 8 hours (NFR-09: JWT exp <= 8h)

    # T1.1: removed ADMIN_USERNAME/EMAIL/PASSWORD fields — the legacy
    # ``admin/admin123`` default account is no longer auto-seeded. Four demo
    # users (SALES/PRODUCT_ADMIN/SALES_MANAGER/SYSTEM_ADMIN) are seeded via
    # ``scripts/seed_data.py`` instead.

    # AI / LLM Configuration (Strict local Ollama runtime)
    OLLAMA_BASE_URL: str = "http://127.0.0.1:11434"
    OLLAMA_MODEL: str = "llama3.1:8b"
    OLLAMA_NUM_CTX: int = 16384
    # HTTP timeout (seconds) for each Ollama request. Override via
    # ``OLLAMA_HTTP_TIMEOUT`` env var; tests set this to a short value
    # so a stuck Ollama daemon fails the test fast instead of hanging.
    OLLAMA_HTTP_TIMEOUT: float = 180.0
    # NFR-01: keep Ollama model resident in VRAM. Ollama's ``/api/chat``
    # accepts an integer second count or a duration string ("5m", "1h").
    # ``-1`` means "never evict" (permanent residency). Default is
    # permanent so a freshly started daemon does not pay the ~30 s
    # model-load cost on the first user-facing call after idle.
    OLLAMA_KEEP_ALIVE: int = -1
    
    # Media / Cloudinary (Optional)
    CLOUDINARY_CLOUD_NAME: str = ""
    CLOUDINARY_API_KEY: str = ""
    CLOUDINARY_API_SECRET: str = ""
    
    # Frontend URLs
    FRONTEND_SALES_URL: str = "http://localhost:5173"
    FRONTEND_ADMIN_URL: str = "http://localhost:5174"
    
    # CORS Origins
    ALLOWED_ORIGINS: List[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
    ]
    
    UPLOAD_DIR: str = "uploads"
    MAX_UPLOAD_SIZE_MB: int = 25

    class Config:
        env_file = ".env"
        extra = "ignore"

settings = Settings()

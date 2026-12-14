import json
from pathlib import Path
from typing import Annotated, Any
from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode

                                                                   
                                                                    
JWT_SECRET_BLACKLIST: frozenset[str] = frozenset({
    "super-secret-jwt-key-techhardware-2026-secure-token",
    "changeme",
    "secret",
    "your-secret-key",
    "default",
    "dev-secret",
    "",
})


class Settings(BaseSettings):
    PROJECT_NAME: str = "TechHardware & Knowledge Ecosystem"
    VERSION: str = "1.0.0"
    API_V1_STR: str = "/api/v1"

    BACKEND_HOST: str = "127.0.0.1"
    BACKEND_PORT: int = 8000

    ENV: str = "dev"
    MONGODB_URI: str = "mongodb://127.0.0.1:27017"
    MONGODB_DATABASE: str = "tech_hardware_db"
    MONGODB_URI_PROD: str = ""

    @property
    def EFFECTIVE_MONGODB_URI(self) -> str:
        if self.ENV == "prod" and self.MONGODB_URI_PROD:
            return self.MONGODB_URI_PROD
        return self.MONGODB_URI

    JWT_SECRET: str = "super-secret-jwt-key-techhardware-2026-secure-token"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 480                                   

                                                                     
    @model_validator(mode="after")
    def _validate_prod_secrets(self) -> "Settings":
        if self.ENV == "prod":
            if not self.JWT_SECRET or self.JWT_SECRET in JWT_SECRET_BLACKLIST:
                raise RuntimeError(
                    "ENV=prod refuses to start: JWT_SECRET is unset or "
                    "matches a known default. Set JWT_SECRET in .env to "
                    "a unique value before launching."
                )
            if len(self.JWT_SECRET) < 32:
                raise RuntimeError(
                    f"ENV=prod refuses to start: JWT_SECRET is too short "
                    f"({len(self.JWT_SECRET)} chars). Minimum is 32."
                )
            if not self.MONGODB_URI_PROD:
                raise RuntimeError(
                    "ENV=prod refuses to start: MONGODB_URI_PROD is empty. "
                    "Set the Atlas connection string in .env."
                )
        return self

                                                                  
    ASSISTANT_HOURLY_LIMIT_TUNNEL: int = 60
    ASSISTANT_HOURLY_LIMIT: int = 60
    LOGIN_FAIL_LIMIT: int = 5
    LOGIN_FAIL_WINDOW_SECONDS: int = 15 * 60
    ASSISTANT_HEARTBEAT_SECONDS: float = 15.0

    RATE_LIMIT_DISABLED: bool = False

    def rate_limit_disabled(self) -> bool:
        if self.ENV == "prod":
            return False
        return self.RATE_LIMIT_DISABLED


    OLLAMA_BASE_URL: str = "http://127.0.0.1:11434"
    OLLAMA_MODEL: str = "llama3.1:8b"
    OLLAMA_NUM_CTX: int = 16384
    OLLAMA_HTTP_TIMEOUT: float = 180.0
    OLLAMA_KEEP_ALIVE: int = -1

    CLOUDINARY_CLOUD_NAME: str = ""
    CLOUDINARY_API_KEY: str = ""
    CLOUDINARY_API_SECRET: str = ""

    FRONTEND_SALES_URL: str = "http://localhost:5173"
    FRONTEND_ADMIN_URL: str = "http://localhost:5174"

    ALLOWED_ORIGINS: Annotated[list[str], NoDecode] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
    ]

    @field_validator("ALLOWED_ORIGINS", mode="before")
    @classmethod
    def _parse_allowed_origins(cls, v: Any) -> Any:
        if isinstance(v, list):
            return [str(item).strip() for item in v if str(item).strip()]
        if isinstance(v, str):
            raw = v.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in raw.split(",") if item.strip()]
        return v

    UPLOAD_DIR: str = str((Path(__file__).resolve().parent.parent / "uploads"))
    MAX_UPLOAD_SIZE_MB: int = 25

    class Config:
        env_file = ".env"
        extra = "ignore"

settings = Settings()

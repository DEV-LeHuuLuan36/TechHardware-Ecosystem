from pathlib import Path
from pydantic import model_validator
from pydantic_settings import BaseSettings

                                                                   
#: in production. We deliberately do NOT consult ``.env.example`` here:
#: if a deployment forgets to override the default secret, the
#: application must refuse to start even when ``.env`` is present.
                                                                    
#: in a glance. New defaults MUST be added here in the same commit.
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
    JWT_EXPIRE_MINUTES: int = 480                                   

    # When ENV=prod, ``JWT_SECRET`` must be a unique value not
    # on ``JWT_SECRET_BLACKLIST`` and at least 32 characters long.
    # ``field_validator`` is unsuitable for cross-field checks (and
    # ``info.data`` is unreliable across declaration order in
                                                                     
    # runs after every field is bound and gives a single, stable
    # surface for cross-field invariants.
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

    # In-memory sliding-window rate limits for the tunnel
    # ingress. The default of 60 requests/hour/user is the contract
    # value for the public tunnel endpoint (was 10 in an earlier
                                                                  
    # match the approved spec: tunnel 60/h, local no hourly cap).
    # Local callers (no ``CF-Connecting-IP``) are NOT throttled by
    # this middleware at all — the assistant queue already enforces
    # "1 in-flight per user" and a global queue, so the only
    # additional guard a local caller needs is the queue itself.
    # The runner for T6 hits the local endpoint ~180 times/hour on
    # short questions; capping local at 60/h would 429 that runner
    # and corrupt the experiment numbers, hence the asymmetry.
    ASSISTANT_HOURLY_LIMIT_TUNNEL: int = 60
    ASSISTANT_HOURLY_LIMIT: int = 60  # legacy setting, no longer applied
    LOGIN_FAIL_LIMIT: int = 5
    LOGIN_FAIL_WINDOW_SECONDS: int = 15 * 60
    ASSISTANT_HEARTBEAT_SECONDS: float = 15.0

    # Debug-only kill switch for load-testing: when True, /auth/login and
    # /assistant/ask skip the in-memory rate-limit buckets. Honoured only
    # when ENV is not "prod", so production can never be unlimited.
    RATE_LIMIT_DISABLED: bool = False

    def rate_limit_disabled(self) -> bool:
        if self.ENV == "prod":
            return False
        return self.RATE_LIMIT_DISABLED

    # removed ADMIN_USERNAME/EMAIL/PASSWORD fields — the legacy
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
    # keep Ollama model resident in VRAM. Ollama's ``/api/chat``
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
    ALLOWED_ORIGINS: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
    ]

    # UPLOAD_DIR is resolved to an absolute path so it is stable regardless
    # of the process CWD. pydantic's env override still wins when set
    # explicitly (tests + production overrides); the default only fires
    # when nothing in the environment or ``.env`` pins a value. Previously
    # the default was a relative ``"uploads"`` string, which silently
    # changed meaning with every script that launched uvicorn from a
    # different working directory — the most common cause of the
    # "DB has a thumbnail path, but the file is missing on disk" symptom.
    UPLOAD_DIR: str = str((Path(__file__).resolve().parent.parent / "uploads"))
    MAX_UPLOAD_SIZE_MB: int = 25

    class Config:
        env_file = ".env"
        extra = "ignore"

settings = Settings()

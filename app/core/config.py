"""Application configuration loaded from environment variables and .env."""

from functools import lru_cache
from urllib.parse import urlparse

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class Settings(BaseSettings):
    """Central runtime configuration for LocalMind.

    All secrets must be supplied via environment variables or a local `.env`
    file. No credentials are hardcoded in source code.
    """

    model_config = SettingsConfigDict(
        env_prefix="LOCALMIND_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Server
    app_name: str = "LocalMind"
    environment: str = "development"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: str = "INFO"
    docs_enabled: bool = True

    # Administrator authentication (fail-closed if neither is set)
    admin_api_key: str = ""
    admin_api_key_hash: str = ""

    # Optional server-side HMAC pepper for client API key hashing
    api_key_pepper: str = ""

    # Database
    database_url: str = "sqlite:///./data/localmind.db"

    # Local Ollama runtime
    ollama_base_url: str = "http://127.0.0.1:11434"
    default_model_alias: str = "local-model"
    default_ollama_model: str = "llama3.2:3b"
    ollama_connect_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    ollama_request_timeout_seconds: float = Field(default=120.0, gt=0, le=600)
    ollama_health_check_timeout_seconds: float = Field(default=2.0, gt=0, le=15)

    # Guardrails & limits
    max_request_body_bytes: int = Field(default=262144, ge=1024, le=10 * 1024 * 1024)
    max_messages: int = Field(default=50, ge=1, le=200)
    max_message_chars: int = Field(default=16000, ge=1, le=200000)
    max_total_prompt_chars: int = Field(default=32000, ge=1, le=400000)
    max_completion_tokens: int = Field(default=2048, ge=1, le=32768)
    default_completion_tokens: int = Field(default=512, ge=1, le=32768)
    tool_timeout_seconds: float = Field(default=5.0, gt=0, le=60)

    # Default client API key policies
    default_key_expiry_days: int = Field(default=90, ge=1, le=3650)
    max_key_expiry_days: int = Field(default=365, ge=1, le=3650)
    default_rate_limit_per_minute: int = Field(default=30, ge=1, le=10000)
    default_max_requests_per_day: int = Field(default=500, ge=1, le=1000000)

    # Unauthenticated health endpoint limit
    health_rate_limit_per_minute: int = Field(default=60, ge=1, le=10000)

    # Optional comma-separated CORS origins (empty disables CORS middleware)
    cors_origins: str = ""

    @field_validator("ollama_base_url")
    @classmethod
    def validate_ollama_base_url(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("LOCALMIND_OLLAMA_BASE_URL must be a valid http(s) URL.")
        return cleaned

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        level = value.strip().upper()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if level not in allowed:
            raise ValueError(f"LOCALMIND_LOG_LEVEL must be one of {sorted(allowed)}.")
        return level

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith("sqlite:///"):
            raise ValueError(
                "Phase 1 supports SQLite database URLs starting with 'sqlite:///'."
            )
        return cleaned

    @field_validator("admin_api_key_hash")
    @classmethod
    def validate_admin_hash(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if cleaned and (len(cleaned) != 64 or any(c not in "0123456789abcdef" for c in cleaned)):
            raise ValueError(
                "LOCALMIND_ADMIN_API_KEY_HASH must be a 64-character SHA-256 hex digest."
            )
        return cleaned

    @property
    def is_ollama_local(self) -> bool:
        """Return True when Ollama is configured on a loopback interface."""
        host = urlparse(self.ollama_base_url).hostname or ""
        return host.lower() in _LOOPBACK_HOSTS

    @property
    def is_admin_configured(self) -> bool:
        """Return True if admin authentication credentials are configured."""
        return bool(self.admin_api_key_hash.strip() or self.admin_api_key.strip())

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse comma-separated CORS origins cleanly."""
        if not self.cors_origins.strip():
            return []
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def sensitive_values(self) -> tuple[str, ...]:
        """Return secret strings that must never appear in application logs."""
        values = (self.admin_api_key, self.api_key_pepper)
        return tuple(v for v in values if v and len(v) >= 6)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()

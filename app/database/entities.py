"""SQLAlchemy ORM entities for LocalMind.

Security notes:
- API keys are stored ONLY as cryptographic hashes (`key_hash`), never plaintext.
- Usage logs store metadata only — conversation prompts and model outputs are
  intentionally NOT persisted.
"""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base


def utc_now() -> datetime:
    """Return current UTC timestamp (timezone-aware)."""
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime | None:
    """Normalize datetimes returned from SQLite to timezone-aware UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _new_uuid() -> str:
    return str(uuid4())


class Client(Base):
    """Registered external consumer permitted to hold API keys."""

    __tablename__ = "clients"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    api_keys: Mapped[list["ApiKey"]] = relationship(
        "ApiKey", back_populates="client", cascade="save-update, merge"
    )
    usage_logs: Mapped[list["UsageLog"]] = relationship("UsageLog", back_populates="client")


class ApiKey(Base):
    """Scoped API key bound to a client. Only the hash is persisted."""

    __tablename__ = "api_keys"
    __table_args__ = (
        CheckConstraint("rate_limit_per_minute > 0", name="ck_api_keys_rpm_positive"),
        CheckConstraint("max_requests_per_day > 0", name="ck_api_keys_daily_positive"),
        Index("ix_api_keys_client_active", "client_id", "is_active"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    client_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("clients.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    rotated_from_key_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("api_keys.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Explicit allowlists (fail-closed when empty).
    allowed_models: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    allowed_endpoints: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    allowed_tools: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)

    # Usage restrictions.
    rate_limit_per_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    max_requests_per_day: Mapped[int] = mapped_column(Integer, nullable=False, default=500)

    client: Mapped[Client] = relationship("Client", back_populates="api_keys")
    usage_logs: Mapped[list["UsageLog"]] = relationship("UsageLog", back_populates="api_key")


class ModelConfig(Base):
    """Administrator-managed mapping from public model aliases to local Ollama models."""

    __tablename__ = "model_configs"
    __table_args__ = (
        CheckConstraint("max_context_tokens > 0", name="ck_model_context_positive"),
        CheckConstraint("default_max_tokens > 0", name="ck_model_max_tokens_positive"),
        CheckConstraint(
            "default_temperature >= 0.0 AND default_temperature <= 2.0",
            name="ck_model_temperature_range",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    alias: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    ollama_model: Mapped[str] = mapped_column(String(128), nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    max_context_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=4096)
    default_temperature: Mapped[float] = mapped_column(Float, nullable=False, default=0.7)
    default_max_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=512)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class ToolConfig(Base):
    """Administrator-controlled tool registry entry bound to an allowlisted handler."""

    __tablename__ = "tool_registry"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    input_schema: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    handler_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class UsageLog(Base):
    """Metadata-only audit record for API requests.

    Prompt messages, model outputs, and API keys are never stored here.
    """

    __tablename__ = "usage_logs"
    __table_args__ = (
        CheckConstraint("latency_ms >= 0", name="ck_usage_latency_non_negative"),
        Index("ix_usage_logs_key_timestamp", "api_key_id", "timestamp"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    client_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("clients.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    api_key_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("api_keys.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    endpoint: Mapped[str] = mapped_column(String(128), nullable=False)
    method: Mapped[str] = mapped_column(String(10), nullable=False)
    model_identifier: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    tool_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )

    client: Mapped[Client | None] = relationship("Client", back_populates="usage_logs")
    api_key: Mapped[ApiKey | None] = relationship("ApiKey", back_populates="usage_logs")

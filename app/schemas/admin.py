"""Administrator API schemas for client registration and API key management."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ClientCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    contact_email: str | None = Field(default=None, max_length=255)


class ClientResponse(BaseModel):
    id: str
    name: str
    description: str | None
    contact_email: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class ClientListResponse(BaseModel):
    data: list[ClientResponse]


class ApiKeyCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=120)
    allowed_models: list[str] | None = Field(default=None, max_length=20)
    allowed_endpoints: list[str] | None = Field(default=None, max_length=20)
    allowed_tools: list[str] = Field(default_factory=list, max_length=20)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)
    expires_at: datetime | None = None
    rate_limit_per_minute: int | None = Field(default=None, ge=1, le=10000)
    max_requests_per_day: int | None = Field(default=None, ge=1, le=1000000)


class ApiKeyMetadataResponse(BaseModel):
    """Non-secret API key metadata (never contains raw key or hash)."""

    id: str
    key_prefix: str
    client_id: str
    name: str
    status: str
    is_active: bool
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    last_used_at: datetime | None
    rotated_from_key_id: str | None
    allowed_models: list[str]
    allowed_endpoints: list[str]
    allowed_tools: list[str]
    rate_limit_per_minute: int
    max_requests_per_day: int


class ApiKeyCreatedResponse(ApiKeyMetadataResponse):
    """Returned ONCE when a key is created or rotated."""

    api_key: str
    warning: str = "Store this API key securely now. It will not be shown again."


class ApiKeyListResponse(BaseModel):
    data: list[ApiKeyMetadataResponse]


class ApiKeyRevokeResponse(BaseModel):
    id: str
    status: str
    is_active: bool
    revoked_at: datetime | None


class ApiKeyRotateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expires_in_days: int | None = Field(default=None, ge=1, le=3650)
    revoke_old: bool = True


class ApiKeyRotateResponse(ApiKeyCreatedResponse):
    old_key_id: str
    old_key_revoked: bool

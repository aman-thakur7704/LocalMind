"""API key creation, verification, revocation, and rotation service."""

import hmac
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.auth.permissions import (
    DEFAULT_CLIENT_ENDPOINTS,
    AuthenticatedClient,
    validate_endpoint_list,
    validate_model_list,
    validate_tool_list,
)
from app.core.config import Settings
from app.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    ResourceNotFoundError,
    ValidationError,
)
from app.core.security import generate_api_key, hash_api_key, is_client_api_key_format
from app.database.entities import ApiKey, Client, ensure_utc, utc_now


def compute_key_status(api_key: ApiKey, now: datetime | None = None) -> str:
    """Return human-readable lifecycle status for an API key."""
    if not api_key.is_active or api_key.revoked_at is not None:
        return "revoked"
    reference_now = now or utc_now()
    expires_at = ensure_utc(api_key.expires_at)
    if expires_at is not None and expires_at <= reference_now:
        return "expired"
    return "active"


class ApiKeyService:
    """Manages cryptographically secure, hashed API keys in SQLite."""

    def __init__(self, session: Session, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    def create_api_key(
        self,
        *,
        client_id: str,
        name: str,
        allowed_models: list[str] | None = None,
        allowed_endpoints: list[str] | None = None,
        allowed_tools: list[str] | None = None,
        expires_in_days: int | None = None,
        expires_at: datetime | None = None,
        rate_limit_per_minute: int | None = None,
        max_requests_per_day: int | None = None,
        rotated_from_key_id: str | None = None,
        commit: bool = True,
    ) -> tuple[ApiKey, str]:
        """Generate and persist a hashed API key.

        Returns:
            (api_key_record, raw_api_key). Caller must return raw_api_key once
            and never log or persist it.
        """
        client = self._session.get(Client, client_id)
        if client is None:
            raise ResourceNotFoundError(
                f"Client '{client_id}' was not found.", error_code="client_not_found"
            )
        if not client.is_active:
            raise ConflictError(
                "Cannot issue an API key for a disabled client.", error_code="client_disabled"
            )

        cleaned_name = name.strip()
        if not cleaned_name:
            raise ValidationError("API key name must not be empty.")

        models = validate_model_list(
            allowed_models if allowed_models is not None else [self._settings.default_model_alias]
        )
        endpoints = validate_endpoint_list(
            allowed_endpoints if allowed_endpoints is not None else list(DEFAULT_CLIENT_ENDPOINTS)
        )
        tools = validate_tool_list(allowed_tools or [])

        now = utc_now()
        resolved_expiry = self._resolve_expiry(
            now=now, expires_in_days=expires_in_days, expires_at=expires_at
        )

        rpm = (
            rate_limit_per_minute
            if rate_limit_per_minute is not None
            else self._settings.default_rate_limit_per_minute
        )
        daily_max = (
            max_requests_per_day
            if max_requests_per_day is not None
            else self._settings.default_max_requests_per_day
        )
        if rpm <= 0 or daily_max <= 0:
            raise ValidationError("Rate limit and daily quota must be positive integers.")

        raw_key, key_prefix = generate_api_key()
        key_hash = hash_api_key(raw_key, pepper=self._settings.api_key_pepper)

        record = ApiKey(
            client_id=client.id,
            name=cleaned_name,
            key_prefix=key_prefix,
            key_hash=key_hash,
            created_at=now,
            expires_at=resolved_expiry,
            is_active=True,
            rotated_from_key_id=rotated_from_key_id,
            allowed_models=models,
            allowed_endpoints=endpoints,
            allowed_tools=tools,
            rate_limit_per_minute=rpm,
            max_requests_per_day=daily_max,
        )
        self._session.add(record)
        if commit:
            self._session.commit()
            self._session.refresh(record)
        else:
            self._session.flush()

        return record, raw_key

    def _resolve_expiry(
        self,
        *,
        now: datetime,
        expires_in_days: int | None,
        expires_at: datetime | None,
    ) -> datetime:
        max_expiry = now + timedelta(days=self._settings.max_key_expiry_days)
        if expires_at is not None and expires_in_days is not None:
            raise ValidationError("Specify either 'expires_in_days' or 'expires_at', not both.")

        if expires_at is not None:
            candidate = (
                expires_at.replace(tzinfo=timezone.utc)
                if expires_at.tzinfo is None
                else expires_at.astimezone(timezone.utc)
            )
            if candidate <= now:
                raise ValidationError("Expiration timestamp must be in the future.")
            if candidate > max_expiry:
                raise ValidationError(
                    f"Expiration exceeds maximum allowed window of {self._settings.max_key_expiry_days} days."
                )
            return candidate

        days = (
            expires_in_days
            if expires_in_days is not None
            else self._settings.default_key_expiry_days
        )
        if days < 1 or days > self._settings.max_key_expiry_days:
            raise ValidationError(
                f"expires_in_days must be between 1 and {self._settings.max_key_expiry_days}."
            )
        return now + timedelta(days=days)

    def authenticate_key(self, raw_key: str) -> AuthenticatedClient:
        """Verify an incoming raw client API key and return its scoped principal."""
        if not raw_key or not is_client_api_key_format(raw_key):
            raise AuthenticationError("Invalid API key.", error_code="invalid_api_key")

        candidate_hash = hash_api_key(raw_key, pepper=self._settings.api_key_pepper)
        stmt = (
            select(ApiKey)
            .options(joinedload(ApiKey.client))
            .where(ApiKey.key_hash == candidate_hash)
        )
        record = self._session.execute(stmt).scalar_one_or_none()
        if record is None or not hmac.compare_digest(candidate_hash, record.key_hash):
            raise AuthenticationError("Invalid API key.", error_code="invalid_api_key")

        if not record.is_active or record.revoked_at is not None:
            raise AuthenticationError("API key has been revoked.", error_code="api_key_revoked")

        now = utc_now()
        expires_at = ensure_utc(record.expires_at)
        if expires_at is not None and expires_at <= now:
            raise AuthenticationError("API key has expired.", error_code="api_key_expired")

        if not record.client.is_active:
            raise AuthorizationError("Client account is disabled.", error_code="client_disabled")

        record.last_used_at = now
        self._session.commit()

        return AuthenticatedClient(
            client_id=record.client_id,
            client_name=record.client.name,
            api_key_id=record.id,
            api_key_prefix=record.key_prefix,
            allowed_models=frozenset(record.allowed_models or ()),
            allowed_endpoints=frozenset(record.allowed_endpoints or ()),
            allowed_tools=frozenset(record.allowed_tools or ()),
            rate_limit_per_minute=record.rate_limit_per_minute,
            max_requests_per_day=record.max_requests_per_day,
        )

    def get_key(self, key_id: str) -> ApiKey:
        """Retrieve API key metadata by identifier."""
        record = self._session.get(ApiKey, key_id)
        if record is None:
            raise ResourceNotFoundError(
                f"API key '{key_id}' was not found.", error_code="api_key_not_found"
            )
        return record

    def list_keys(
        self, *, client_id: str | None = None, include_inactive: bool = True
    ) -> list[ApiKey]:
        """List API key metadata records ordered newest first."""
        stmt = select(ApiKey).order_by(ApiKey.created_at.desc())
        if client_id:
            stmt = stmt.where(ApiKey.client_id == client_id)
        if not include_inactive:
            stmt = stmt.where(ApiKey.is_active.is_(True))
        return list(self._session.execute(stmt).scalars().all())

    def revoke_key(self, key_id: str) -> ApiKey:
        """Revoke an API key immediately."""
        record = self.get_key(key_id)
        if record.is_active:
            record.is_active = False
            record.revoked_at = utc_now()
            self._session.commit()
            self._session.refresh(record)
        return record

    def rotate_key(
        self,
        key_id: str,
        *,
        expires_in_days: int | None = None,
        revoke_old: bool = True,
    ) -> tuple[ApiKey, str, bool]:
        """Issue a replacement key inheriting scopes from an existing key.

        Revoked keys cannot be rotated; issue a new key explicitly instead.
        """
        old_key = self.get_key(key_id)
        if not old_key.is_active or old_key.revoked_at is not None:
            raise ConflictError(
                "Revoked API keys cannot be rotated. Issue a new key instead.",
                error_code="api_key_revoked",
            )

        new_key, raw_key = self.create_api_key(
            client_id=old_key.client_id,
            name=old_key.name,
            allowed_models=list(old_key.allowed_models or ()),
            allowed_endpoints=list(old_key.allowed_endpoints or ()),
            allowed_tools=list(old_key.allowed_tools or ()),
            expires_in_days=expires_in_days,
            rate_limit_per_minute=old_key.rate_limit_per_minute,
            max_requests_per_day=old_key.max_requests_per_day,
            rotated_from_key_id=old_key.id,
            commit=False,
        )

        old_revoked = False
        if revoke_old:
            old_key.is_active = False
            old_key.revoked_at = utc_now()
            old_revoked = True

        self._session.commit()
        self._session.refresh(new_key)
        return new_key, raw_key, old_revoked

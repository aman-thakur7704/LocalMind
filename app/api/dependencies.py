"""FastAPI dependencies for database sessions, auth, permissions, and limits."""

from collections.abc import Callable, Generator

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.auth.api_keys import ApiKeyService
from app.auth.permissions import AuthenticatedClient, check_endpoint_permission
from app.core.config import Settings
from app.core.exceptions import (
    AdminNotConfiguredError,
    AuthenticationError,
    QuotaExceededError,
    RateLimitExceededError,
)
from app.core.security import extract_bearer_token, verify_admin_key
from app.llm.llamaindex_service import LlamaIndexService
from app.llm.ollama_client import OllamaClient
from app.middleware.rate_limiting import SlidingWindowRateLimiter
from app.services.usage_service import UsageService


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Generator[Session, None, None]:
    session_factory = request.app.state.session_factory
    session = session_factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_rate_limiter(request: Request) -> SlidingWindowRateLimiter:
    return request.app.state.rate_limiter


def get_ollama_client(request: Request) -> OllamaClient:
    return request.app.state.ollama_client


def get_llamaindex_service(request: Request) -> LlamaIndexService:
    return request.app.state.llamaindex_service


def require_admin(
    request: Request,
    settings: Settings = Depends(get_app_settings),
) -> bool:
    """Protect /admin/* endpoints with separate administrator credentials."""
    candidate = request.headers.get("X-Admin-Key")
    if not candidate:
        candidate = extract_bearer_token(request.headers.get("Authorization"))

    is_configured, is_valid = verify_admin_key(candidate, settings)
    if not is_configured:
        raise AdminNotConfiguredError(
            "Administrator authentication is not configured on this server."
        )
    if not is_valid:
        raise AuthenticationError(
            "Valid administrator credentials are required.",
            error_code="invalid_admin_credentials",
        )
    return True


def require_client(
    endpoint_template: str,
) -> Callable[..., AuthenticatedClient]:
    """Dependency factory verifying API key, endpoint scope, rate limit, and quota."""

    def _dependency(
        request: Request,
        db: Session = Depends(get_db),
        settings: Settings = Depends(get_app_settings),
        rate_limiter: SlidingWindowRateLimiter = Depends(get_rate_limiter),
    ) -> AuthenticatedClient:
        request.state.endpoint_template = endpoint_template

        raw_token = extract_bearer_token(request.headers.get("Authorization"))
        if not raw_token:
            raise AuthenticationError(
                "Missing or malformed Authorization header. Expected 'Bearer <api_key>'.",
                error_code="missing_api_key",
            )

        principal = ApiKeyService(db, settings).authenticate_key(raw_token)
        # Attach identifiers early so 403/429 audit logs attribute accurately.
        request.state.client_id = principal.client_id
        request.state.api_key_id = principal.api_key_id

        check_endpoint_permission(principal, endpoint_template)

        allowed, retry_after = rate_limiter.check_and_record(
            bucket=f"key:{principal.api_key_id}",
            limit=principal.rate_limit_per_minute,
            window_seconds=60.0,
        )
        if not allowed:
            raise RateLimitExceededError(
                "Per-minute rate limit exceeded for this API key.",
                headers={"Retry-After": str(retry_after)},
            )

        used_today = UsageService(db).count_daily_requests(principal.api_key_id)
        if used_today >= principal.max_requests_per_day:
            raise QuotaExceededError(
                "Daily request quota exceeded for this API key."
            )

        return principal

    return _dependency

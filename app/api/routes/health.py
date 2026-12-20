"""Health check endpoint."""

from fastapi import APIRouter, Depends, Request

from app import __version__
from app.api.dependencies import get_app_settings, get_ollama_client, get_rate_limiter
from app.core.config import Settings
from app.core.exceptions import RateLimitExceededError
from app.llm.ollama_client import OllamaClient
from app.middleware.rate_limiting import SlidingWindowRateLimiter
from app.schemas.health import HealthResponse, OllamaHealthInfo

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health_check(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    ollama_client: OllamaClient = Depends(get_ollama_client),
    rate_limiter: SlidingWindowRateLimiter = Depends(get_rate_limiter),
) -> HealthResponse:
    """Return gateway status and sanitized local Ollama reachability."""
    client_host = request.client.host if request.client else "unknown"
    allowed, retry_after = rate_limiter.check_and_record(
        bucket=f"health:{client_host}",
        limit=settings.health_rate_limit_per_minute,
        window_seconds=60.0,
    )
    if not allowed:
        raise RateLimitExceededError(
            "Too many health check requests.",
            headers={"Retry-After": str(retry_after)},
        )

    ollama_reachable, _version = ollama_client.check_health()
    return HealthResponse(
        status="ok" if ollama_reachable else "degraded",
        service=settings.app_name,
        version=__version__,
        ollama=OllamaHealthInfo(reachable=ollama_reachable),
    )

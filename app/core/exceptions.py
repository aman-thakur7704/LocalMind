"""Domain exceptions and safe OpenAI-compatible HTTP error handlers."""

import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger("localmind.errors")


class LocalMindError(Exception):
    """Base domain exception mapped to a sanitized JSON HTTP response."""

    status_code: int = 500
    error_type: str = "server_error"
    error_code: str = "internal_error"

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_type: str | None = None,
        error_code: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        if error_type is not None:
            self.error_type = error_type
        if error_code is not None:
            self.error_code = error_code
        self.headers = headers or {}


class AdminNotConfiguredError(LocalMindError):
    status_code = 503
    error_type = "configuration_error"
    error_code = "admin_not_configured"


class AuthenticationError(LocalMindError):
    status_code = 401
    error_type = "authentication_error"
    error_code = "invalid_api_key"


class AuthorizationError(LocalMindError):
    status_code = 403
    error_type = "permission_error"
    error_code = "forbidden"


class ResourceNotFoundError(LocalMindError):
    status_code = 404
    error_type = "not_found_error"
    error_code = "not_found"


class ConflictError(LocalMindError):
    status_code = 409
    error_type = "conflict_error"
    error_code = "conflict"


class ValidationError(LocalMindError):
    status_code = 400
    error_type = "invalid_request_error"
    error_code = "invalid_request"


class PayloadTooLargeError(LocalMindError):
    status_code = 413
    error_type = "invalid_request_error"
    error_code = "payload_too_large"


class RateLimitExceededError(LocalMindError):
    status_code = 429
    error_type = "rate_limit_error"
    error_code = "rate_limit_exceeded"


class QuotaExceededError(LocalMindError):
    status_code = 429
    error_type = "rate_limit_error"
    error_code = "daily_quota_exceeded"


class ModelNotFoundError(LocalMindError):
    status_code = 404
    error_type = "invalid_request_error"
    error_code = "model_not_found"


class ModelUnavailableError(LocalMindError):
    status_code = 503
    error_type = "model_error"
    error_code = "model_unavailable"


class ModelTimeoutError(LocalMindError):
    status_code = 504
    error_type = "model_error"
    error_code = "model_timeout"


class ModelExecutionError(LocalMindError):
    status_code = 502
    error_type = "model_error"
    error_code = "model_execution_error"


class ToolNotFoundError(LocalMindError):
    status_code = 404
    error_type = "invalid_request_error"
    error_code = "tool_not_found"


class ToolExecutionError(LocalMindError):
    status_code = 400
    error_type = "tool_error"
    error_code = "tool_execution_error"


class ToolTimeoutError(LocalMindError):
    status_code = 504
    error_type = "tool_error"
    error_code = "tool_timeout"


def error_envelope(message: str, error_type: str, error_code: str) -> dict[str, Any]:
    """Build a consistent, OpenAI-compatible error payload."""
    return {
        "error": {
            "message": message,
            "type": error_type,
            "code": error_code,
        }
    }


def _http_status_to_error_type(status_code: int) -> tuple[str, str]:
    mapping = {
        400: ("invalid_request_error", "bad_request"),
        401: ("authentication_error", "unauthorized"),
        403: ("permission_error", "forbidden"),
        404: ("not_found_error", "not_found"),
        405: ("invalid_request_error", "method_not_allowed"),
        413: ("invalid_request_error", "payload_too_large"),
        422: ("invalid_request_error", "validation_error"),
        429: ("rate_limit_error", "rate_limit_exceeded"),
    }
    return mapping.get(status_code, ("server_error", "http_error"))


def register_exception_handlers(app: FastAPI) -> None:
    """Attach safe exception handlers that never leak internals or secrets."""

    @app.exception_handler(LocalMindError)
    async def handle_localmind_error(request: Request, exc: LocalMindError) -> JSONResponse:
        request.state.error_code = exc.error_code
        return JSONResponse(
            status_code=exc.status_code,
            content=error_envelope(exc.message, exc.error_type, exc.error_code),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        request.state.error_code = "validation_error"
        # Summarize field locations and messages without echoing raw input values
        # (which could accidentally contain secrets).
        issues = []
        for err in exc.errors()[:10]:
            loc = ".".join(str(part) for part in err.get("loc", ()) if part != "body")
            msg = err.get("msg", "Invalid value")
            issues.append(f"{loc}: {msg}" if loc else msg)
        summary = "Invalid request payload."
        if issues:
            summary = f"Invalid request payload ({'; '.join(issues)})."
        return JSONResponse(
            status_code=422,
            content=error_envelope(summary, "invalid_request_error", "validation_error"),
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(request: Request, exc: HTTPException) -> JSONResponse:
        error_type, error_code = _http_status_to_error_type(exc.status_code)
        request.state.error_code = error_code
        message = exc.detail if isinstance(exc.detail, str) else "Request failed."
        return JSONResponse(
            status_code=exc.status_code,
            content=error_envelope(message, error_type, error_code),
            headers=dict(exc.headers or {}),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "unknown")
        request.state.error_code = "internal_error"
        logger.error(
            "Unhandled server error request_id=%s type=%s",
            request_id,
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=500,
            content=error_envelope(
                "An unexpected internal server error occurred.",
                "server_error",
                "internal_error",
            ),
        )

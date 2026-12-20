"""Permission model and authorization checks for authenticated clients."""

import re
from dataclasses import dataclass

from app.core.exceptions import AuthorizationError, ValidationError

# Canonical route templates that client API keys may be granted access to.
# Admin routes (/admin/*) are NEVER grantable via client API keys.
ENDPOINT_MODELS = "/v1/models"
ENDPOINT_CHAT_COMPLETIONS = "/v1/chat/completions"
ENDPOINT_TOOLS_LIST = "/v1/tools"
ENDPOINT_TOOL_EXECUTE = "/v1/tools/{name}"

DEFAULT_CLIENT_ENDPOINTS: tuple[str, ...] = (
    ENDPOINT_MODELS,
    ENDPOINT_CHAT_COMPLETIONS,
    ENDPOINT_TOOLS_LIST,
    ENDPOINT_TOOL_EXECUTE,
)
ALLOWED_ENDPOINT_TEMPLATES: frozenset[str] = frozenset(DEFAULT_CLIENT_ENDPOINTS)

MODEL_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
TOOL_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,63}$")


@dataclass(frozen=True)
class AuthenticatedClient:
    """Resolved identity and scoped permissions for an authenticated API key."""

    client_id: str
    client_name: str
    api_key_id: str
    api_key_prefix: str
    allowed_models: frozenset[str]
    allowed_endpoints: frozenset[str]
    allowed_tools: frozenset[str]
    rate_limit_per_minute: int
    max_requests_per_day: int


def validate_endpoint_list(endpoints: list[str]) -> list[str]:
    """Validate and deduplicate endpoint scopes against canonical templates."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in endpoints:
        endpoint = raw.strip()
        if endpoint not in ALLOWED_ENDPOINT_TEMPLATES:
            allowed_str = ", ".join(sorted(ALLOWED_ENDPOINT_TEMPLATES))
            raise ValidationError(
                f"Unsupported endpoint permission '{endpoint}'. Allowed values: {allowed_str}.",
                error_code="invalid_endpoint_scope",
            )
        if endpoint not in seen:
            seen.add(endpoint)
            cleaned.append(endpoint)
    return cleaned


def validate_model_identifier(model_id: str) -> str:
    """Validate that a model identifier matches safe character constraints."""
    cleaned = model_id.strip()
    if not MODEL_ID_PATTERN.fullmatch(cleaned) or ".." in cleaned:
        raise ValidationError(
            "Invalid model identifier format.",
            error_code="invalid_model_identifier",
        )
    return cleaned


def validate_model_list(models: list[str]) -> list[str]:
    """Validate and deduplicate allowed model identifiers (no wildcards)."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in models:
        model_id = validate_model_identifier(raw)
        if model_id not in seen:
            seen.add(model_id)
            cleaned.append(model_id)
    return cleaned


def validate_tool_name(tool_name: str) -> str:
    """Validate a tool identifier against strict naming rules."""
    cleaned = tool_name.strip()
    if not TOOL_NAME_PATTERN.fullmatch(cleaned):
        raise ValidationError(
            "Invalid tool name format.",
            error_code="invalid_tool_name",
        )
    return cleaned


def validate_tool_list(tools: list[str]) -> list[str]:
    """Validate and deduplicate allowed tool names (no wildcards)."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in tools:
        tool_name = validate_tool_name(raw)
        if tool_name not in seen:
            seen.add(tool_name)
            cleaned.append(tool_name)
    return cleaned


def check_endpoint_permission(principal: AuthenticatedClient, endpoint_template: str) -> None:
    """Ensure the authenticated API key is authorized for the endpoint."""
    if endpoint_template not in principal.allowed_endpoints:
        raise AuthorizationError(
            f"API key is not authorized to access endpoint '{endpoint_template}'.",
            error_code="endpoint_not_allowed",
        )


def check_model_permission(principal: AuthenticatedClient, model_id: str) -> None:
    """Ensure the authenticated API key is authorized for the requested model."""
    if model_id not in principal.allowed_models:
        raise AuthorizationError(
            f"API key is not authorized to use model '{model_id}'.",
            error_code="model_not_allowed",
        )


def check_tool_permission(principal: AuthenticatedClient, tool_name: str) -> None:
    """Ensure the authenticated API key is authorized to invoke the tool."""
    if tool_name not in principal.allowed_tools:
        raise AuthorizationError(
            f"API key is not authorized to execute tool '{tool_name}'.",
            error_code="tool_not_allowed",
        )

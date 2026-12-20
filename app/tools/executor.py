"""Controlled tool executor enforcing authorization, validation, and timeouts."""

import logging
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from typing import Any

from pydantic import ValidationError as PydanticValidationError

from app.auth.permissions import check_tool_permission, validate_tool_name, AuthenticatedClient
from app.core.config import Settings
from app.core.exceptions import ToolExecutionError, ToolTimeoutError, ValidationError
from app.tools.registry import ToolRegistryService

logger = logging.getLogger("localmind.tools")


class ToolExecutor:
    """Executes only explicitly registered, client-authorized tools safely."""

    def __init__(self, registry: ToolRegistryService, settings: Settings) -> None:
        self._registry = registry
        self._settings = settings

    def execute_for_client(
        self,
        *,
        principal: AuthenticatedClient,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> tuple[str, dict[str, Any]]:
        """Authorize, validate arguments, and execute a registered tool with timeout."""
        cleaned_name = validate_tool_name(tool_name)
        check_tool_permission(principal, cleaned_name)

        tool_config = self._registry.get_enabled_tool(cleaned_name)
        spec = self._registry.get_tool_spec(tool_config)

        try:
            validated_args = spec.args_model.model_validate(arguments)
        except PydanticValidationError as exc:
            details = "; ".join(
                f"{'.'.join(str(p) for p in e.get('loc', ()))}: {e.get('msg', 'invalid')}"
                for e in exc.errors()[:5]
            )
            raise ValidationError(
                f"Invalid arguments for tool '{cleaned_name}' ({details}).",
                error_code="invalid_tool_arguments",
            ) from exc

        kwargs = validated_args.model_dump()
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(spec.handler, **kwargs)
        try:
            result = future.result(timeout=self._settings.tool_timeout_seconds)
        except FuturesTimeoutError as exc:
            logger.warning("Tool execution timed out tool=%s", cleaned_name)
            raise ToolTimeoutError(
                f"Tool '{cleaned_name}' timed out during execution."
            ) from exc
        except ValueError as exc:
            raise ToolExecutionError(
                str(exc), status_code=400, error_code="tool_input_error"
            ) from exc
        except Exception as exc:
            logger.error(
                "Unexpected error executing tool=%s type=%s",
                cleaned_name,
                type(exc).__name__,
            )
            raise ToolExecutionError(
                f"Tool '{cleaned_name}' failed to execute safely.",
                status_code=500,
                error_code="tool_execution_error",
            ) from exc
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

        return cleaned_name, result

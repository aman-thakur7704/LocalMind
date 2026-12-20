"""High-level LLM orchestration separating API routes from model inference."""

import time
from dataclasses import dataclass
from uuid import uuid4

import anyio

from app.auth.permissions import AuthenticatedClient, check_tool_permission
from app.core.config import Settings
from app.core.exceptions import ValidationError
from app.llm.llamaindex_service import InferenceResult, LlamaIndexService
from app.schemas.chat import (
    ChatCompletionChoice,
    ChatCompletionMessageResponse,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatCompletionUsage,
)
from app.services.model_service import ModelService
from app.tools.builtin_tools import ToolSpec
from app.tools.registry import ToolRegistryService


@dataclass(frozen=True)
class OrchestratedChatOutput:
    """Internal result combining API payload with usage-logging metadata."""

    response: ChatCompletionResponse
    model_identifier: str
    prompt_tokens: int | None
    completion_tokens: int | None


class LLMOrchestrationService:
    """Applies model/tool guardrails and delegates inference to LlamaIndexService."""

    def __init__(
        self,
        *,
        settings: Settings,
        model_service: ModelService,
        tool_registry: ToolRegistryService,
        llamaindex_service: LlamaIndexService,
    ) -> None:
        self._settings = settings
        self._model_service = model_service
        self._tool_registry = tool_registry
        self._llamaindex_service = llamaindex_service

    def _validate_request_guardrails(self, payload: ChatCompletionRequest) -> None:
        if payload.stream:
            raise ValidationError(
                "Streaming responses are not supported in Phase 1. Set 'stream' to false.",
                error_code="streaming_not_supported",
            )
        if payload.n is not None and payload.n != 1:
            raise ValidationError(
                "Only n=1 completion is supported in Phase 1.",
                error_code="unsupported_n_value",
            )
        if len(payload.messages) > self._settings.max_messages:
            raise ValidationError(
                f"Too many messages. Maximum allowed is {self._settings.max_messages}.",
                error_code="too_many_messages",
            )

        total_chars = 0
        for msg in payload.messages:
            if len(msg.content) > self._settings.max_message_chars:
                raise ValidationError(
                    f"Single message exceeds maximum length of {self._settings.max_message_chars} characters.",
                    error_code="message_too_long",
                )
            total_chars += len(msg.content)

        if total_chars > self._settings.max_total_prompt_chars:
            raise ValidationError(
                f"Combined prompt exceeds maximum length of {self._settings.max_total_prompt_chars} characters.",
                error_code="prompt_too_long",
            )

        if (
            payload.max_tokens is not None
            and payload.max_tokens > self._settings.max_completion_tokens
        ):
            raise ValidationError(
                f"max_tokens exceeds gateway maximum of {self._settings.max_completion_tokens}.",
                error_code="max_tokens_exceeded",
            )

    def _resolve_authorized_tools(
        self,
        principal: AuthenticatedClient,
        requested_tool_names: list[str] | None,
    ) -> list[ToolSpec]:
        if not requested_tool_names:
            return []
        specs: list[ToolSpec] = []
        seen: set[str] = set()
        for raw_name in requested_tool_names:
            name = raw_name.strip()
            if name in seen:
                continue
            seen.add(name)
            check_tool_permission(principal, name)
            config = self._tool_registry.get_enabled_tool(name)
            specs.append(self._tool_registry.get_tool_spec(config))
        return specs

    async def execute_chat_completion(
        self,
        *,
        principal: AuthenticatedClient,
        payload: ChatCompletionRequest,
    ) -> OrchestratedChatOutput:
        """Validate, authorize, orchestrate, and format a chat completion request."""
        self._validate_request_guardrails(payload)

        public_model_id, ollama_model_tag, model_config = (
            self._model_service.resolve_model_for_client(principal, payload.model)
        )
        authorized_tools = self._resolve_authorized_tools(principal, payload.allowed_tools)

        temperature = (
            payload.temperature
            if payload.temperature is not None
            else model_config.default_temperature
        )
        max_tokens = (
            payload.max_tokens
            if payload.max_tokens is not None
            else min(model_config.default_max_tokens, self._settings.max_completion_tokens)
        )

        stop_sequences: list[str] | None = None
        if isinstance(payload.stop, str):
            stop_sequences = [payload.stop] if payload.stop else None
        elif isinstance(payload.stop, list):
            stop_sequences = [s for s in payload.stop if s][:4] or None

        serialized_messages = [
            {"role": msg.role, "content": msg.content} for msg in payload.messages
        ]

        result: InferenceResult = await anyio.to_thread.run_sync(
            lambda: self._llamaindex_service.generate_chat(
                ollama_model=ollama_model_tag,
                model_alias=public_model_id,
                messages=serialized_messages,
                context_window=model_config.max_context_tokens,
                temperature=temperature,
                max_tokens=max_tokens,
                top_p=payload.top_p,
                stop=stop_sequences,
                authorized_tools=authorized_tools,
            )
        )

        prompt_tokens = result.prompt_tokens if result.prompt_tokens is not None else 0
        completion_tokens = (
            result.completion_tokens if result.completion_tokens is not None else 0
        )

        response = ChatCompletionResponse(
            id=f"chatcmpl-{uuid4().hex}",
            created=int(time.time()),
            model=public_model_id,
            choices=[
                ChatCompletionChoice(
                    index=0,
                    message=ChatCompletionMessageResponse(
                        role="assistant",
                        content=result.content,
                    ),
                    finish_reason=result.finish_reason,
                )
            ],
            usage=ChatCompletionUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
            ),
        )
        return OrchestratedChatOutput(
            response=response,
            model_identifier=public_model_id,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
        )

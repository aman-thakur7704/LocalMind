"""LlamaIndex integration layer for local Ollama inference and tool hooks."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from llama_index.core.base.llms.types import (
    ChatMessage,
    ChatResponse,
    CompletionResponse,
    CompletionResponseGen,
    LLMMetadata,
    MessageRole,
)
from llama_index.core.llms.callbacks import llm_chat_callback, llm_completion_callback
from llama_index.core.llms.custom import CustomLLM
from llama_index.core.tools import FunctionTool
from pydantic import PrivateAttr

from app.core.config import Settings
from app.core.exceptions import ModelExecutionError
from app.llm.ollama_client import OllamaClient
from app.tools.builtin_tools import ToolSpec

_ROLE_MAP: dict[str, MessageRole] = {
    "system": MessageRole.SYSTEM,
    "user": MessageRole.USER,
    "assistant": MessageRole.ASSISTANT,
    "tool": MessageRole.TOOL,
}


@dataclass(frozen=True)
class InferenceResult:
    """Standardized output produced by the LlamaIndex service."""

    content: str
    finish_reason: str
    prompt_tokens: int | None
    completion_tokens: int | None


class LocalOllamaLlamaIndexLLM(CustomLLM):
    """LlamaIndex CustomLLM adapter backed by LocalMind's hardened OllamaClient.

    Routing all Ollama calls through `OllamaClient` ensures consistent local-only
    host validation, timeouts, and sanitized error handling while exposing the
    full LlamaIndex `LLM` interface for orchestration, tools, and future RAG.
    """

    model: str
    context_window: int = 4096
    max_tokens: int = 512
    temperature: float = 0.7
    top_p: float | None = None
    stop_sequences: list[str] | None = None

    _ollama_client: OllamaClient = PrivateAttr()

    def __init__(self, ollama_client: OllamaClient, **data: Any) -> None:
        super().__init__(**data)
        self._ollama_client = ollama_client

    @property
    def metadata(self) -> LLMMetadata:
        return LLMMetadata(
            context_window=self.context_window,
            num_output=self.max_tokens,
            is_chat_model=True,
            is_function_calling_model=False,
            model_name=self.model,
        )

    @llm_chat_callback()
    def chat(self, messages: Sequence[ChatMessage], **kwargs: Any) -> ChatResponse:
        serialized_messages = [
            {
                "role": msg.role.value if isinstance(msg.role, MessageRole) else str(msg.role),
                "content": msg.content or "",
            }
            for msg in messages
        ]
        raw = self._ollama_client.chat(
            model=self.model,
            messages=serialized_messages,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            top_p=self.top_p,
            stop=self.stop_sequences,
        )
        message_obj = raw.get("message") or {}
        content = message_obj.get("content", "")
        if not isinstance(content, str):
            raise ModelExecutionError("Local model returned non-text response content.")
        return ChatResponse(
            message=ChatMessage(role=MessageRole.ASSISTANT, content=content),
            raw=raw,
        )

    @llm_completion_callback()
    def complete(
        self, prompt: str, formatted: bool = False, **kwargs: Any
    ) -> CompletionResponse:
        response = self.chat([ChatMessage(role=MessageRole.USER, content=prompt)])
        return CompletionResponse(text=response.message.content or "", raw=response.raw)

    @llm_completion_callback()
    def stream_complete(
        self, prompt: str, formatted: bool = False, **kwargs: Any
    ) -> CompletionResponseGen:
        raise NotImplementedError("Streaming completions are not enabled in Phase 1.")


class LlamaIndexService:
    """Manages prompt formatting, LlamaIndex LLM invocation, and extension hooks."""

    def __init__(self, settings: Settings, ollama_client: OllamaClient) -> None:
        self._settings = settings
        self._ollama_client = ollama_client

    def build_llm(
        self,
        *,
        ollama_model: str,
        context_window: int,
        temperature: float,
        max_tokens: int,
        top_p: float | None = None,
        stop: list[str] | None = None,
    ) -> LocalOllamaLlamaIndexLLM:
        """Construct a LlamaIndex LLM instance configured for a local Ollama model."""
        return LocalOllamaLlamaIndexLLM(
            ollama_client=self._ollama_client,
            model=ollama_model,
            context_window=context_window,
            temperature=temperature,
            max_tokens=max_tokens,
            top_p=top_p,
            stop_sequences=stop,
        )

    def convert_messages(self, messages: list[dict[str, str]]) -> list[ChatMessage]:
        """Convert validated API chat messages into LlamaIndex ChatMessage objects."""
        converted: list[ChatMessage] = []
        for item in messages:
            role = _ROLE_MAP.get(item["role"], MessageRole.USER)
            converted.append(ChatMessage(role=role, content=item["content"]))
        return converted

    def build_function_tools(self, specs: list[ToolSpec]) -> list[FunctionTool]:
        """Wrap administrator-authorized ToolSpecs as LlamaIndex FunctionTools."""
        tools: list[FunctionTool] = []
        for spec in specs:
            tools.append(
                FunctionTool.from_defaults(
                    fn=spec.handler,
                    name=spec.name,
                    description=spec.description,
                )
            )
        return tools

    def retrieve_rag_context(
        self,
        messages: list[ChatMessage],
        model_alias: str,
    ) -> str | None:
        """Extension hook for future Phase 2+ RAG retrieval via LlamaIndex.

        In Phase 1 no vector store is attached, so this safely returns None.
        """
        _ = (messages, model_alias)
        return None

    def generate_chat(
        self,
        *,
        ollama_model: str,
        model_alias: str,
        messages: list[dict[str, str]],
        context_window: int,
        temperature: float,
        max_tokens: int,
        top_p: float | None = None,
        stop: list[str] | None = None,
        authorized_tools: list[ToolSpec] | None = None,
    ) -> InferenceResult:
        """Execute a chat completion workflow through LlamaIndex."""
        chat_messages = self.convert_messages(messages)

        rag_context = self.retrieve_rag_context(chat_messages, model_alias)
        if rag_context:
            chat_messages.insert(
                0,
                ChatMessage(
                    role=MessageRole.SYSTEM,
                    content=f"Retrieved reference context:\n{rag_context}",
                ),
            )

        # Build LlamaIndex FunctionTools only from pre-authorized registry specs
        # so tool metadata can be injected safely into the workflow.
        function_tools = (
            self.build_function_tools(authorized_tools) if authorized_tools else []
        )
        if function_tools:
            tool_summary = "; ".join(
                f"{tool.metadata.name}: {tool.metadata.description}"
                for tool in function_tools
            )
            chat_messages.insert(
                0,
                ChatMessage(
                    role=MessageRole.SYSTEM,
                    content=(
                        "Authorized tools available via the LocalMind tools API "
                        f"(/v1/tools/{{name}}): {tool_summary}."
                    ),
                ),
            )

        llm = self.build_llm(
            ollama_model=ollama_model,
            context_window=context_window,
            temperature=temperature,
            max_tokens=max_tokens,
            top_p=top_p,
            stop=stop,
        )
        response = llm.chat(chat_messages)

        raw = response.raw if isinstance(response.raw, dict) else {}
        prompt_tokens = _safe_int(raw.get("prompt_eval_count"))
        completion_tokens = _safe_int(raw.get("eval_count"))
        raw_reason = str(raw.get("done_reason") or "stop")
        finish_reason = "length" if raw_reason == "length" else "stop"

        return InferenceResult(
            content=response.message.content or "",
            finish_reason=finish_reason,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )


def _safe_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int) and value >= 0:
        return value
    return None

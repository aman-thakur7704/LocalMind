"""OpenAI-compatible /v1/chat/completions endpoint."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.dependencies import (
    get_app_settings,
    get_db,
    get_llamaindex_service,
    require_client,
)
from app.auth.permissions import (
    ENDPOINT_CHAT_COMPLETIONS,
    MODEL_ID_PATTERN,
    AuthenticatedClient,
)
from app.core.config import Settings
from app.llm.llamaindex_service import LlamaIndexService
from app.llm.orchestration import LLMOrchestrationService
from app.schemas.chat import ChatCompletionRequest, ChatCompletionResponse
from app.services.model_service import ModelService
from app.tools.registry import ToolRegistryService

router = APIRouter(prefix="/v1", tags=["chat"])


@router.post("/chat/completions", response_model=ChatCompletionResponse)
async def create_chat_completion(
    payload: ChatCompletionRequest,
    request: Request,
    principal: AuthenticatedClient = Depends(require_client(ENDPOINT_CHAT_COMPLETIONS)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
    llamaindex_service: LlamaIndexService = Depends(get_llamaindex_service),
) -> ChatCompletionResponse:
    """Process an authorized chat completion via LlamaIndex and local Ollama."""
    if MODEL_ID_PATTERN.fullmatch(payload.model):
        request.state.model_identifier = payload.model

    orchestrator = LLMOrchestrationService(
        settings=settings,
        model_service=ModelService(db, settings),
        tool_registry=ToolRegistryService(db),
        llamaindex_service=llamaindex_service,
    )
    output = await orchestrator.execute_chat_completion(
        principal=principal,
        payload=payload,
    )

    request.state.model_identifier = output.model_identifier
    request.state.prompt_tokens = output.prompt_tokens
    request.state.completion_tokens = output.completion_tokens
    return output.response

"""Optional live integration tests against a running local Ollama daemon."""

import pytest

from app.core.config import get_settings
from app.llm.llamaindex_service import LlamaIndexService
from app.llm.ollama_client import OllamaClient


@pytest.mark.ollama
def test_live_ollama_model_available_and_chat_works() -> None:
    settings = get_settings()
    ollama = OllamaClient(settings)

    reachable, _version = ollama.check_health()
    assert reachable, "Ollama daemon is not running locally."
    assert ollama.has_model(settings.default_ollama_model), (
        f"Pull '{settings.default_ollama_model}' before running live Ollama tests."
    )

    service = LlamaIndexService(settings, ollama)
    result = service.generate_chat(
        ollama_model=settings.default_ollama_model,
        model_alias=settings.default_model_alias,
        messages=[{"role": "user", "content": "Reply with the single word: OK"}],
        context_window=2048,
        temperature=0.0,
        max_tokens=16,
    )
    assert result.content.strip()

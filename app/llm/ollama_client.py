"""HTTP client communicating exclusively with the local Ollama runtime."""

import logging
from typing import Any

import httpx

from app.core.config import Settings
from app.core.exceptions import (
    ModelExecutionError,
    ModelNotFoundError,
    ModelTimeoutError,
    ModelUnavailableError,
)

logger = logging.getLogger("localmind.ollama")


class OllamaClient:
    """Thin, hardened HTTP client for Ollama's local REST API.

    Ollama must stay bound to localhost and never be exposed directly to
    external clients. All error messages returned by this client are sanitized
    so internal URLs and stack details are not leaked to API callers.
    """

    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = settings.ollama_base_url
        self._connect_timeout = settings.ollama_connect_timeout_seconds
        self._request_timeout = settings.ollama_request_timeout_seconds
        self._health_timeout = settings.ollama_health_check_timeout_seconds
        self._transport = transport

    def _build_client(self, timeout_seconds: float) -> httpx.Client:
        timeout = httpx.Timeout(
            timeout=timeout_seconds,
            connect=min(self._connect_timeout, timeout_seconds),
        )
        return httpx.Client(
            base_url=self._base_url,
            timeout=timeout,
            transport=self._transport,
            follow_redirects=False,
            trust_env=False,
        )

    def check_health(self) -> tuple[bool, str | None]:
        """Check whether the local Ollama daemon responds.

        Returns:
            (is_reachable, ollama_version_or_none)
        """
        try:
            with self._build_client(self._health_timeout) as client:
                response = client.get("/api/version")
            if response.status_code != 200:
                return False, None
            payload = response.json()
            version = payload.get("version")
            return True, str(version) if version is not None else None
        except (httpx.HTTPError, ValueError):
            return False, None

    def list_models(self) -> list[dict[str, Any]]:
        """Query local models currently downloaded in Ollama via /api/tags."""
        try:
            with self._build_client(self._health_timeout + 3.0) as client:
                response = client.get("/api/tags")
        except httpx.TimeoutException as exc:
            logger.warning("Timed out listing Ollama models.")
            raise ModelTimeoutError(
                "Timed out while querying the local model runtime."
            ) from exc
        except httpx.ConnectError as exc:
            logger.warning("Unable to connect to local Ollama runtime.")
            raise ModelUnavailableError(
                "The local model runtime is currently unavailable."
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning("HTTP error querying Ollama tags: %s", type(exc).__name__)
            raise ModelExecutionError(
                "Failed to query models from the local model runtime."
            ) from exc

        if response.status_code != 200:
            raise ModelExecutionError(
                "The local model runtime returned an unexpected response."
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise ModelExecutionError(
                "The local model runtime returned an invalid response payload."
            ) from exc
        models = data.get("models")
        return list(models) if isinstance(models, list) else []

    def has_model(self, model_name: str) -> bool:
        """Return True if the specified Ollama model tag appears locally."""
        models = self.list_models()
        target = model_name.strip()
        target_with_latest = target if ":" in target else f"{target}:latest"
        for item in models:
            name = str(item.get("name", "")).strip()
            model_id = str(item.get("model", "")).strip()
            if target in {name, model_id} or target_with_latest in {name, model_id}:
                return True
        return False

    def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
        top_p: float | None = None,
        stop: list[str] | None = None,
    ) -> dict[str, Any]:
        """Execute a non-streaming chat completion request via Ollama /api/chat."""
        options: dict[str, Any] = {}
        if temperature is not None:
            options["temperature"] = float(temperature)
        if max_tokens is not None:
            options["num_predict"] = int(max_tokens)
        if top_p is not None:
            options["top_p"] = float(top_p)
        if stop:
            options["stop"] = list(stop)

        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
        }
        if options:
            payload["options"] = options

        try:
            with self._build_client(self._request_timeout) as client:
                response = client.post("/api/chat", json=payload)
        except httpx.TimeoutException as exc:
            logger.warning("Ollama chat request timed out for model=%s", model)
            raise ModelTimeoutError(
                "The local model took too long to respond."
            ) from exc
        except httpx.ConnectError as exc:
            logger.warning("Ollama runtime unreachable for model=%s", model)
            raise ModelUnavailableError(
                "The local model runtime is currently unavailable."
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning("Ollama HTTP error type=%s", type(exc).__name__)
            raise ModelExecutionError(
                "Failed to communicate with the local model runtime."
            ) from exc

        if response.status_code == 404:
            raise ModelNotFoundError(
                "The requested local model is not downloaded or available in Ollama.",
                error_code="ollama_model_missing",
            )
        if response.status_code >= 500:
            logger.warning("Ollama returned status=%d", response.status_code)
            raise ModelExecutionError(
                "The local model runtime failed to process the request."
            )
        if response.status_code >= 400:
            logger.warning("Ollama rejected request with status=%d", response.status_code)
            raise ModelExecutionError(
                "The local model runtime rejected the inference request."
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise ModelExecutionError(
                "The local model runtime returned malformed JSON."
            ) from exc

        if not isinstance(data, dict) or "message" not in data:
            raise ModelExecutionError(
                "The local model runtime returned an incomplete response."
            )

        return data

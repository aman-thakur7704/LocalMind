"""Shared Pytest fixtures using isolated SQLite databases and mocked Ollama."""

import json
from collections.abc import Generator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import generate_admin_key, hash_admin_key
from app.llm.ollama_client import OllamaClient
from app.main import create_app


class FakeOllamaState:
    """Mutable controller driving httpx.MockTransport responses in tests."""

    def __init__(self) -> None:
        self.reachable = True
        self.version = "0.40.24"
        self.models: list[dict[str, Any]] = [
            {"name": "llama3.2:3b", "model": "llama3.2:3b", "size": 2_000_000_000}
        ]
        self.chat_status = 200
        self.chat_reply = "APIs let software systems communicate over structured HTTP calls."
        self.prompt_eval_count = 14
        self.eval_count = 12
        self.raise_exc: Exception | None = None
        self.captured_requests: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.captured_requests.append(
            {
                "method": request.method,
                "path": request.url.path,
                "body": json.loads(request.content.decode("utf-8")) if request.content else None,
            }
        )
        if self.raise_exc is not None:
            raise self.raise_exc

        if request.url.path == "/api/version":
            if not self.reachable:
                raise httpx.ConnectError("Connection refused")
            return httpx.Response(200, json={"version": self.version})

        if request.url.path == "/api/tags":
            if not self.reachable:
                raise httpx.ConnectError("Connection refused")
            return httpx.Response(200, json={"models": self.models})

        if request.url.path == "/api/chat":
            if self.chat_status != 200:
                return httpx.Response(self.chat_status, json={"error": "simulated failure"})
            return httpx.Response(
                200,
                json={
                    "model": "llama3.2:3b",
                    "message": {"role": "assistant", "content": self.chat_reply},
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": self.prompt_eval_count,
                    "eval_count": self.eval_count,
                },
            )

        return httpx.Response(404, json={"error": "unknown endpoint"})


@pytest.fixture()
def admin_key() -> str:
    return generate_admin_key()


@pytest.fixture()
def fake_ollama() -> FakeOllamaState:
    return FakeOllamaState()


@pytest.fixture()
def test_settings(tmp_path: Path, admin_key: str) -> Settings:
    db_file = tmp_path / "test_localmind.db"
    return Settings(
        _env_file=None,
        environment="testing",
        database_url=f"sqlite:///{db_file.as_posix()}",
        admin_api_key="",
        admin_api_key_hash=hash_admin_key(admin_key),
        api_key_pepper="test-pepper-secret-value",
        ollama_base_url="http://127.0.0.1:11434",
        default_model_alias="local-model",
        default_ollama_model="llama3.2:3b",
        max_request_body_bytes=16384,
        max_messages=10,
        max_message_chars=4000,
        max_total_prompt_chars=6000,
        max_completion_tokens=1024,
        default_completion_tokens=256,
        default_rate_limit_per_minute=30,
        default_max_requests_per_day=500,
        health_rate_limit_per_minute=60,
    )


@pytest.fixture()
def app(test_settings: Settings, fake_ollama: FakeOllamaState):
    ollama_client = OllamaClient(
        test_settings, transport=httpx.MockTransport(fake_ollama.handler)
    )
    return create_app(settings=test_settings, ollama_client=ollama_client)


@pytest.fixture()
def client(app) -> Generator[TestClient, None, None]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def admin_headers(admin_key: str) -> dict[str, str]:
    return {"X-Admin-Key": admin_key}


@pytest.fixture()
def registered_client(client: TestClient, admin_headers: dict[str, str]) -> dict[str, Any]:
    resp = client.post(
        "/admin/clients",
        headers=admin_headers,
        json={"name": "external-test-client", "description": "Pytest client"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def issue_key(
    client: TestClient,
    admin_headers: dict[str, str],
    client_id: str,
    **overrides: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "client_id": client_id,
        "name": "test-key",
        "allowed_models": ["local-model"],
        "allowed_endpoints": [
            "/v1/models",
            "/v1/chat/completions",
            "/v1/tools",
            "/v1/tools/{name}",
        ],
        "allowed_tools": ["get_current_time", "calculate_math"],
        "expires_in_days": 30,
        "rate_limit_per_minute": 30,
        "max_requests_per_day": 100,
    }
    payload.update(overrides)
    resp = client.post("/admin/keys", headers=admin_headers, json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()

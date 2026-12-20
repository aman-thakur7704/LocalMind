"""Tests for /v1/models, /v1/chat/completions, LlamaIndex flow, and Ollama errors."""

import httpx
from fastapi.testclient import TestClient

from tests.conftest import issue_key


def test_list_models_filtered_to_authorized_keys(
    client: TestClient,
    admin_headers: dict[str, str],
    registered_client: dict,
) -> None:
    authorized = issue_key(
        client, admin_headers, registered_client["id"], allowed_models=["local-model"]
    )
    none_allowed = issue_key(
        client, admin_headers, registered_client["id"], allowed_models=[]
    )

    resp1 = client.get(
        "/v1/models", headers={"Authorization": f"Bearer {authorized['api_key']}"}
    )
    assert resp1.status_code == 200
    data1 = resp1.json()
    assert data1["object"] == "list"
    assert [m["id"] for m in data1["data"]] == ["local-model"]

    resp2 = client.get(
        "/v1/models", headers={"Authorization": f"Bearer {none_allowed['api_key']}"}
    )
    assert resp2.status_code == 200
    assert resp2.json()["data"] == []


def test_chat_completion_success_via_llamaindex_and_ollama(
    client: TestClient,
    admin_headers: dict[str, str],
    registered_client: dict,
    fake_ollama,
) -> None:
    issued = issue_key(client, admin_headers, registered_client["id"])
    headers = {"Authorization": f"Bearer {issued['api_key']}"}

    resp = client.post(
        "/v1/chat/completions",
        headers=headers,
        json={
            "model": "local-model",
            "messages": [
                {"role": "system", "content": "Be concise."},
                {"role": "user", "content": "Explain how APIs work."},
            ],
            "temperature": 0.2,
            "max_tokens": 128,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["object"] == "chat.completion"
    assert body["id"].startswith("chatcmpl-")
    assert body["model"] == "local-model"
    assert body["choices"][0]["message"]["role"] == "assistant"
    assert body["choices"][0]["message"]["content"] == fake_ollama.chat_reply
    assert body["choices"][0]["finish_reason"] == "stop"
    assert body["usage"] == {
        "prompt_tokens": fake_ollama.prompt_eval_count,
        "completion_tokens": fake_ollama.eval_count,
        "total_tokens": fake_ollama.prompt_eval_count + fake_ollama.eval_count,
    }

    # Verify alias resolved to configured local Ollama model tag.
    chat_calls = [r for r in fake_ollama.captured_requests if r["path"] == "/api/chat"]
    assert len(chat_calls) == 1
    sent = chat_calls[0]["body"]
    assert sent["model"] == "llama3.2:3b"
    assert sent["stream"] is False
    assert sent["options"]["temperature"] == 0.2
    assert sent["options"]["num_predict"] == 128
    assert len(sent["messages"]) == 2


def test_model_failures_return_sanitized_errors(
    client: TestClient,
    admin_headers: dict[str, str],
    registered_client: dict,
    fake_ollama,
) -> None:
    issued = issue_key(client, admin_headers, registered_client["id"])
    headers = {"Authorization": f"Bearer {issued['api_key']}"}
    req_body = {
        "model": "local-model",
        "messages": [{"role": "user", "content": "Hello"}],
    }

    # Model missing in Ollama (404)
    fake_ollama.chat_status = 404
    r404 = client.post("/v1/chat/completions", headers=headers, json=req_body)
    assert r404.status_code == 404
    assert r404.json()["error"]["code"] == "ollama_model_missing"
    assert "11434" not in r404.text

    # Ollama server failure (500 -> 502)
    fake_ollama.chat_status = 500
    r502 = client.post("/v1/chat/completions", headers=headers, json=req_body)
    assert r502.status_code == 502
    assert r502.json()["error"]["code"] == "model_execution_error"

    # Ollama offline (ConnectError -> 503)
    fake_ollama.chat_status = 200
    fake_ollama.raise_exc = httpx.ConnectError("Connection refused")
    r503 = client.post("/v1/chat/completions", headers=headers, json=req_body)
    assert r503.status_code == 503
    assert r503.json()["error"]["code"] == "model_unavailable"

    # Ollama timeout (ReadTimeout -> 504)
    fake_ollama.raise_exc = httpx.ReadTimeout("timed out")
    r504 = client.post("/v1/chat/completions", headers=headers, json=req_body)
    assert r504.status_code == 504
    assert r504.json()["error"]["code"] == "model_timeout"

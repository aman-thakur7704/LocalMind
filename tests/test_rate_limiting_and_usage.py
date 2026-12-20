"""Tests for rate limiting, daily quotas, and metadata-only usage logging."""

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database.entities import UsageLog
from tests.conftest import issue_key


def test_per_key_rate_limit_enforced(
    client: TestClient,
    admin_headers: dict[str, str],
    registered_client: dict,
) -> None:
    issued = issue_key(
        client,
        admin_headers,
        registered_client["id"],
        rate_limit_per_minute=2,
        max_requests_per_day=50,
    )
    headers = {"Authorization": f"Bearer {issued['api_key']}"}

    assert client.get("/v1/models", headers=headers).status_code == 200
    assert client.get("/v1/models", headers=headers).status_code == 200
    limited = client.get("/v1/models", headers=headers)
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "rate_limit_exceeded"
    assert limited.headers.get("retry-after")


def test_daily_quota_enforced(
    client: TestClient,
    admin_headers: dict[str, str],
    registered_client: dict,
) -> None:
    issued = issue_key(
        client,
        admin_headers,
        registered_client["id"],
        rate_limit_per_minute=100,
        max_requests_per_day=2,
    )
    headers = {"Authorization": f"Bearer {issued['api_key']}"}

    assert client.get("/v1/models", headers=headers).status_code == 200
    assert client.get("/v1/models", headers=headers).status_code == 200
    blocked = client.get("/v1/models", headers=headers)
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "daily_quota_exceeded"


def test_usage_logs_store_metadata_only(
    app,
    client: TestClient,
    admin_headers: dict[str, str],
    registered_client: dict,
    fake_ollama,
) -> None:
    issued = issue_key(client, admin_headers, registered_client["id"])
    secret_prompt = "CONFIDENTIAL_PROMPT_MARKER_99182"
    fake_ollama.chat_reply = "CONFIDENTIAL_OUTPUT_MARKER_77441"

    resp = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {issued['api_key']}"},
        json={
            "model": "local-model",
            "messages": [{"role": "user", "content": secret_prompt}],
        },
    )
    assert resp.status_code == 200

    session = app.state.session_factory()
    try:
        logs = list(session.execute(select(UsageLog)).scalars().all())
        assert len(logs) == 1
        entry = logs[0]
        assert entry.client_id == registered_client["id"]
        assert entry.api_key_id == issued["id"]
        assert entry.model_identifier == "local-model"
        assert entry.endpoint == "/v1/chat/completions"
        assert entry.status_code == 200
        assert entry.latency_ms >= 0
        assert entry.prompt_tokens == fake_ollama.prompt_eval_count
        assert entry.completion_tokens == fake_ollama.eval_count

        # Verify column set excludes prompt/response/key content.
        column_names = set(UsageLog.__table__.columns.keys())
        assert not ({"prompt", "messages", "response", "content", "api_key"} & column_names)
    finally:
        session.close()

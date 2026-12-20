"""Tests for authentication, permission guardrails, payload caps, and log redaction."""

import logging

from fastapi.testclient import TestClient

from app.core.logging_config import SensitiveDataFilter
from app.core.security import redact_sensitive_text
from tests.conftest import issue_key


def test_invalid_and_missing_api_keys_rejected(client: TestClient, admin_key: str) -> None:
    assert client.get("/v1/models").status_code == 401
    assert client.get("/v1/models", headers={"Authorization": "Basic abc"}).status_code == 401
    assert (
        client.get("/v1/models", headers={"Authorization": "Bearer lm_sk_invalid_12345678901234567890"}).status_code
        == 401
    )
    # Admin key cannot impersonate a client key on /v1/*.
    assert (
        client.get("/v1/models", headers={"Authorization": f"Bearer {admin_key}"}).status_code
        == 401
    )


def test_endpoint_and_model_scope_enforcement(
    client: TestClient,
    admin_headers: dict[str, str],
    registered_client: dict,
) -> None:
    limited = issue_key(
        client,
        admin_headers,
        registered_client["id"],
        allowed_models=["local-model"],
        allowed_endpoints=["/v1/models"],
        allowed_tools=[],
    )
    headers = {"Authorization": f"Bearer {limited['api_key']}"}

    assert client.get("/v1/models", headers=headers).status_code == 200
    assert (
        client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "local-model", "messages": [{"role": "user", "content": "hi"}]},
        ).status_code
        == 403
    )
    assert client.get("/v1/tools", headers=headers).status_code == 403

    # Reject admin scopes inside client keys.
    bad_scope = client.post(
        "/admin/keys",
        headers=admin_headers,
        json={
            "client_id": registered_client["id"],
            "name": "bad",
            "allowed_endpoints": ["/admin/keys"],
        },
    )
    assert bad_scope.status_code == 400


def test_disallowed_model_and_malformed_payload_rejected(
    client: TestClient,
    admin_headers: dict[str, str],
    registered_client: dict,
) -> None:
    issued = issue_key(client, admin_headers, registered_client["id"])
    headers = {"Authorization": f"Bearer {issued['api_key']}"}

    # Unauthorized model
    resp = client.post(
        "/v1/chat/completions",
        headers=headers,
        json={"model": "other-model", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "model_not_allowed"

    # Malformed / unexpected field rejected (extra="forbid")
    bad = client.post(
        "/v1/chat/completions",
        headers=headers,
        json={
            "model": "local-model",
            "messages": [{"role": "user", "content": "hi"}],
            "unexpected_field": "nope",
        },
    )
    assert bad.status_code == 422

    # Unsupported streaming rejected cleanly
    stream_resp = client.post(
        "/v1/chat/completions",
        headers=headers,
        json={
            "model": "local-model",
            "stream": True,
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert stream_resp.status_code == 400
    assert stream_resp.json()["error"]["code"] == "streaming_not_supported"


def test_oversized_request_body_rejected(
    client: TestClient,
    admin_headers: dict[str, str],
    registered_client: dict,
) -> None:
    issued = issue_key(client, admin_headers, registered_client["id"])
    headers = {"Authorization": f"Bearer {issued['api_key']}"}

    big_text = "a" * 20000  # Exceeds test_settings.max_request_body_bytes (16384)
    resp = client.post(
        "/v1/chat/completions",
        headers=headers,
        json={"model": "local-model", "messages": [{"role": "user", "content": big_text}]},
    )
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "payload_too_large"


def test_sensitive_data_redaction_filter() -> None:
    sample_key = "lm_sk_a1b2c3d4_superSecretTokenValueXYZ"
    sample_admin = "lm_admin_verySecretAdminKey12345"
    redacted = redact_sensitive_text(
        f"Authorization: Bearer {sample_key} and X-Admin-Key: {sample_admin}",
        extra_secrets=("my-pepper-secret",),
    )
    assert sample_key not in redacted
    assert sample_admin not in redacted
    assert "REDACTED" in redacted

    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="leaked %s",
        args=(sample_key,),
        exc_info=None,
    )
    assert SensitiveDataFilter().filter(record) is True
    assert sample_key not in record.getMessage()

    # Preserve 5-tuple args shape required by uvicorn.access AccessFormatter.
    access_record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("127.0.0.1:5000", "GET", f"/v1/models?key={sample_key}", "1.1", 200),
        exc_info=None,
    )
    assert SensitiveDataFilter().filter(access_record) is True
    assert isinstance(access_record.args, tuple)
    assert len(access_record.args) == 5
    assert sample_key not in access_record.getMessage()


def test_malformed_json_payload_returns_sanitized_422(
    client: TestClient,
    admin_headers: dict[str, str],
    registered_client: dict,
) -> None:
    issued = issue_key(client, admin_headers, registered_client["id"])
    resp = client.post(
        "/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {issued['api_key']}",
            "Content-Type": "application/json",
        },
        content="{not valid json",
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"

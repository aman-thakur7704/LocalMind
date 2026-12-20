"""Health endpoint and security header tests."""

from fastapi.testclient import TestClient


def test_health_ok_when_ollama_reachable(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["service"] == "LocalMind"
    assert data["ollama"] == {"reachable": True}
    # Ensure internal Ollama URL is not exposed.
    assert "11434" not in resp.text
    # Ensure security headers are attached.
    assert resp.headers.get("x-content-type-options") == "nosniff"
    assert resp.headers.get("x-frame-options") == "DENY"
    assert resp.headers.get("referrer-policy") == "no-referrer"
    assert resp.headers.get("cache-control") == "no-store"
    assert resp.headers.get("x-request-id")


def test_health_degraded_when_ollama_unreachable(client: TestClient, fake_ollama) -> None:
    fake_ollama.reachable = False
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "degraded"
    assert data["ollama"] == {"reachable": False}

"""Tests for admin auth, client registration, hashing, revocation, and rotation."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings
from app.core.security import hash_api_key
from app.database.entities import ApiKey
from app.main import create_app
from tests.conftest import issue_key


def test_admin_endpoints_fail_closed_when_unconfigured(tmp_path: Path) -> None:
    unconfigured = Settings(
        _env_file=None,
        database_url=f"sqlite:///{(tmp_path / 'unconf.db').as_posix()}",
        admin_api_key="",
        admin_api_key_hash="",
    )
    app = create_app(settings=unconfigured)
    with TestClient(app) as tc:
        resp = tc.post("/admin/clients", json={"name": "alice"})
        assert resp.status_code == 503
        assert resp.json()["error"]["code"] == "admin_not_configured"


def test_unauthorized_admin_requests_rejected(
    client: TestClient, registered_client: dict, admin_headers: dict[str, str]
) -> None:
    # No credentials
    assert client.post("/admin/clients", json={"name": "bob"}).status_code == 401
    assert client.get("/admin/keys").status_code == 401
    assert client.post("/admin/keys", json={"client_id": "x", "name": "k"}).status_code == 401
    assert client.delete("/admin/keys/fake-id").status_code == 401

    # Wrong admin key
    bad = {"X-Admin-Key": "wrong-admin-key"}
    assert client.get("/admin/keys", headers=bad).status_code == 401

    # Valid client API key MUST NOT grant admin access
    issued = issue_key(client, admin_headers, registered_client["id"])
    client_headers = {"Authorization": f"Bearer {issued['api_key']}"}
    assert client.get("/admin/keys", headers=client_headers).status_code == 401
    assert client.post("/admin/clients", headers=client_headers, json={"name": "evil"}).status_code == 401


def test_client_registration_and_duplicate_rejected(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    first = client.post(
        "/admin/clients",
        headers=admin_headers,
        json={"name": "acme-app", "contact_email": "ops@example.com"},
    )
    assert first.status_code == 201
    dup = client.post("/admin/clients", headers=admin_headers, json={"name": "acme-app"})
    assert dup.status_code == 409

    listing = client.get("/admin/clients", headers=admin_headers)
    assert listing.status_code == 200
    assert any(item["name"] == "acme-app" for item in listing.json()["data"])


def test_api_key_stored_as_hash_and_shown_once(
    app,
    client: TestClient,
    admin_headers: dict[str, str],
    registered_client: dict,
    test_settings: Settings,
) -> None:
    created = issue_key(client, admin_headers, registered_client["id"])
    raw_key = created["api_key"]
    assert raw_key.startswith("lm_sk_")

    # Verify DB stores only the hash, never plaintext.
    session = app.state.session_factory()
    try:
        record = session.execute(select(ApiKey).where(ApiKey.id == created["id"])).scalar_one()
        assert record.key_hash != raw_key
        assert raw_key not in record.key_hash
        assert record.key_hash == hash_api_key(raw_key, pepper=test_settings.api_key_pepper)
    finally:
        session.close()

    # GET /admin/keys must NOT expose raw key or hash.
    meta_resp = client.get("/admin/keys", headers=admin_headers)
    assert meta_resp.status_code == 200
    text = meta_resp.text
    assert raw_key not in text
    assert "key_hash" not in text
    item = meta_resp.json()["data"][0]
    assert item["id"] == created["id"]
    assert item["status"] == "active"


def test_key_revocation_and_rotation(
    client: TestClient,
    admin_headers: dict[str, str],
    registered_client: dict,
) -> None:
    first = issue_key(client, admin_headers, registered_client["id"])
    old_raw = first["api_key"]
    old_id = first["id"]

    # Rotate key and atomically revoke old key.
    rot = client.post(
        f"/admin/keys/{old_id}/rotate",
        headers=admin_headers,
        json={"expires_in_days": 45, "revoke_old": True},
    )
    assert rot.status_code == 200, rot.text
    rot_data = rot.json()
    new_raw = rot_data["api_key"]
    new_id = rot_data["id"]
    assert new_raw != old_raw
    assert rot_data["old_key_revoked"] is True
    assert rot_data["rotated_from_key_id"] == old_id

    # Old key rejected; new key works.
    old_call = client.get("/v1/models", headers={"Authorization": f"Bearer {old_raw}"})
    assert old_call.status_code == 401
    assert old_call.json()["error"]["code"] == "api_key_revoked"

    new_call = client.get("/v1/models", headers={"Authorization": f"Bearer {new_raw}"})
    assert new_call.status_code == 200

    # Rotating an already-revoked key fails cleanly.
    assert client.post(f"/admin/keys/{old_id}/rotate", headers=admin_headers).status_code == 409

    # Explicit DELETE revokes the new key.
    rev = client.delete(f"/admin/keys/{new_id}", headers=admin_headers)
    assert rev.status_code == 200
    assert rev.json()["status"] == "revoked"
    after = client.get("/v1/models", headers={"Authorization": f"Bearer {new_raw}"})
    assert after.status_code == 401
    assert after.json()["error"]["code"] == "api_key_revoked"


def test_expired_key_rejected(
    app,
    client: TestClient,
    admin_headers: dict[str, str],
    registered_client: dict,
) -> None:
    created = issue_key(client, admin_headers, registered_client["id"])
    raw_key = created["api_key"]

    # Force expires_at into the past directly in SQLite.
    session = app.state.session_factory()
    try:
        record = session.get(ApiKey, created["id"])
        assert record is not None
        record.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        session.commit()
    finally:
        session.close()

    resp = client.get("/v1/models", headers={"Authorization": f"Bearer {raw_key}"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "api_key_expired"

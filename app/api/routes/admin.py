"""Administrator-protected client registration and API key management routes."""

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_app_settings, get_db, require_admin
from app.auth.api_keys import ApiKeyService, compute_key_status
from app.core.config import Settings
from app.database.entities import ApiKey
from app.schemas.admin import (
    ApiKeyCreatedResponse,
    ApiKeyCreateRequest,
    ApiKeyListResponse,
    ApiKeyMetadataResponse,
    ApiKeyRevokeResponse,
    ApiKeyRotateRequest,
    ApiKeyRotateResponse,
    ClientCreateRequest,
    ClientListResponse,
    ClientResponse,
)
from app.services.client_service import ClientService

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)


def _to_key_metadata(record: ApiKey) -> ApiKeyMetadataResponse:
    return ApiKeyMetadataResponse(
        id=record.id,
        key_prefix=record.key_prefix,
        client_id=record.client_id,
        name=record.name,
        status=compute_key_status(record),
        is_active=record.is_active,
        created_at=record.created_at,
        expires_at=record.expires_at,
        revoked_at=record.revoked_at,
        last_used_at=record.last_used_at,
        rotated_from_key_id=record.rotated_from_key_id,
        allowed_models=list(record.allowed_models or ()),
        allowed_endpoints=list(record.allowed_endpoints or ()),
        allowed_tools=list(record.allowed_tools or ()),
        rate_limit_per_minute=record.rate_limit_per_minute,
        max_requests_per_day=record.max_requests_per_day,
    )


@router.post("/clients", response_model=ClientResponse, status_code=status.HTTP_201_CREATED)
def register_client(
    payload: ClientCreateRequest,
    db: Session = Depends(get_db),
) -> ClientResponse:
    """Register a new external client."""
    client = ClientService(db).create_client(
        name=payload.name,
        description=payload.description,
        contact_email=payload.contact_email,
    )
    return ClientResponse(
        id=client.id,
        name=client.name,
        description=client.description,
        contact_email=client.contact_email,
        is_active=client.is_active,
        created_at=client.created_at,
        updated_at=client.updated_at,
    )


@router.get("/clients", response_model=ClientListResponse)
def list_clients(
    include_inactive: bool = Query(default=True),
    db: Session = Depends(get_db),
) -> ClientListResponse:
    """List registered clients."""
    clients = ClientService(db).list_clients(include_inactive=include_inactive)
    return ClientListResponse(
        data=[
            ClientResponse(
                id=c.id,
                name=c.name,
                description=c.description,
                contact_email=c.contact_email,
                is_active=c.is_active,
                created_at=c.created_at,
                updated_at=c.updated_at,
            )
            for c in clients
        ]
    )


@router.post("/keys", response_model=ApiKeyCreatedResponse, status_code=status.HTTP_201_CREATED)
def create_api_key(
    payload: ApiKeyCreateRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> ApiKeyCreatedResponse:
    """Generate a scoped API key. The plaintext key is returned only once."""
    record, raw_key = ApiKeyService(db, settings).create_api_key(
        client_id=payload.client_id,
        name=payload.name,
        allowed_models=payload.allowed_models,
        allowed_endpoints=payload.allowed_endpoints,
        allowed_tools=payload.allowed_tools,
        expires_in_days=payload.expires_in_days,
        expires_at=payload.expires_at,
        rate_limit_per_minute=payload.rate_limit_per_minute,
        max_requests_per_day=payload.max_requests_per_day,
    )
    meta = _to_key_metadata(record)
    return ApiKeyCreatedResponse(**meta.model_dump(), api_key=raw_key)


@router.get("/keys", response_model=ApiKeyListResponse)
def list_api_keys(
    client_id: str | None = Query(default=None),
    include_inactive: bool = Query(default=True),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> ApiKeyListResponse:
    """View metadata for issued API keys (never returns secrets or hashes)."""
    records = ApiKeyService(db, settings).list_keys(
        client_id=client_id, include_inactive=include_inactive
    )
    return ApiKeyListResponse(data=[_to_key_metadata(record) for record in records])


@router.delete("/keys/{key_id}", response_model=ApiKeyRevokeResponse)
def revoke_api_key(
    key_id: str,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> ApiKeyRevokeResponse:
    """Revoke an API key immediately."""
    record = ApiKeyService(db, settings).revoke_key(key_id)
    return ApiKeyRevokeResponse(
        id=record.id,
        status=compute_key_status(record),
        is_active=record.is_active,
        revoked_at=record.revoked_at,
    )


@router.post("/keys/{key_id}/rotate", response_model=ApiKeyRotateResponse)
def rotate_api_key(
    key_id: str,
    payload: ApiKeyRotateRequest | None = None,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> ApiKeyRotateResponse:
    """Rotate an API key, issuing a replacement and optionally revoking the old key."""
    req = payload or ApiKeyRotateRequest()
    new_record, raw_key, old_revoked = ApiKeyService(db, settings).rotate_key(
        key_id,
        expires_in_days=req.expires_in_days,
        revoke_old=req.revoke_old,
    )
    meta = _to_key_metadata(new_record)
    return ApiKeyRotateResponse(
        **meta.model_dump(),
        api_key=raw_key,
        old_key_id=key_id,
        old_key_revoked=old_revoked,
    )

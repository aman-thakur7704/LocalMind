"""OpenAI-compatible /v1/models endpoint."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.dependencies import get_app_settings, get_db, require_client
from app.auth.permissions import ENDPOINT_MODELS, AuthenticatedClient
from app.core.config import Settings
from app.database.entities import ensure_utc
from app.schemas.chat import ModelListResponse, ModelObject
from app.services.model_service import ModelService

router = APIRouter(prefix="/v1", tags=["models"])


@router.get("/models", response_model=ModelListResponse)
def list_models(
    principal: AuthenticatedClient = Depends(require_client(ENDPOINT_MODELS)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> ModelListResponse:
    """List enabled models that the authenticated API key is permitted to access."""
    models = ModelService(db, settings).list_models_for_client(principal)
    data = []
    for model in models:
        created_dt = ensure_utc(model.created_at)
        created_ts = int(created_dt.timestamp()) if created_dt else 0
        # Return the exact identifier the client is allowed to invoke.
        public_id = (
            model.alias
            if model.alias in principal.allowed_models
            else model.ollama_model
        )
        data.append(
            ModelObject(
                id=public_id,
                created=created_ts,
                owned_by="localmind",
                display_name=model.display_name,
                description=model.description,
            )
        )
    return ModelListResponse(data=data)

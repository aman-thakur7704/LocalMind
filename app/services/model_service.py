"""Model configuration catalog and client access resolution."""

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.auth.permissions import (
    AuthenticatedClient,
    check_model_permission,
    validate_model_identifier,
)
from app.core.config import Settings
from app.core.exceptions import ModelNotFoundError
from app.database.entities import ModelConfig


class ModelService:
    """Manages local Ollama model aliases and enforces per-key model access."""

    def __init__(self, session: Session, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    def ensure_default_model(self) -> ModelConfig:
        """Seed the default local model alias if no models are configured yet."""
        existing_any = self._session.execute(select(ModelConfig).limit(1)).scalar_one_or_none()
        if existing_any is not None:
            return existing_any

        default_config = ModelConfig(
            alias=self._settings.default_model_alias,
            ollama_model=self._settings.default_ollama_model,
            display_name=self._settings.default_model_alias,
            description=(
                "Default open-weight model hosted locally via Ollama. "
                "Update LOCALMIND_DEFAULT_OLLAMA_MODEL to match your pulled model."
            ),
            is_enabled=True,
            is_default=True,
            max_context_tokens=4096,
            default_temperature=0.7,
            default_max_tokens=self._settings.default_completion_tokens,
        )
        self._session.add(default_config)
        self._session.commit()
        self._session.refresh(default_config)
        return default_config

    def list_enabled_models(self) -> list[ModelConfig]:
        """List all administrator-enabled model configurations."""
        stmt = (
            select(ModelConfig)
            .where(ModelConfig.is_enabled.is_(True))
            .order_by(ModelConfig.is_default.desc(), ModelConfig.alias.asc())
        )
        return list(self._session.execute(stmt).scalars().all())

    def list_models_for_client(self, principal: AuthenticatedClient) -> list[ModelConfig]:
        """Return enabled models permitted for the authenticated API key."""
        if not principal.allowed_models:
            return []
        enabled = self.list_enabled_models()
        return [
            model
            for model in enabled
            if model.alias in principal.allowed_models
            or model.ollama_model in principal.allowed_models
        ]

    def resolve_model_for_client(
        self, principal: AuthenticatedClient, requested_model: str
    ) -> tuple[str, str, ModelConfig]:
        """Validate model syntax, key authorization, and resolve local Ollama tag.

        Returns:
            (public_model_identifier, ollama_model_tag, model_config)
        """
        cleaned_model = validate_model_identifier(requested_model)
        check_model_permission(principal, cleaned_model)

        stmt = select(ModelConfig).where(
            ModelConfig.is_enabled.is_(True),
            or_(
                ModelConfig.alias == cleaned_model,
                ModelConfig.ollama_model == cleaned_model,
            ),
        )
        model_config = self._session.execute(stmt).scalar_one_or_none()
        if model_config is None:
            raise ModelNotFoundError(
                f"Model '{cleaned_model}' is not configured or enabled on this gateway.",
                error_code="model_not_found",
            )
        return cleaned_model, model_config.ollama_model, model_config

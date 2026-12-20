"""LocalMind FastAPI application entry point."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.routes import admin, chat, health, models, tools
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging_config import configure_logging
from app.database.connection import (
    create_database_engine,
    create_session_factory,
    init_database,
)
from app.llm.llamaindex_service import LlamaIndexService
from app.llm.ollama_client import OllamaClient
from app.middleware.authentication import RequestGuardrailMiddleware
from app.middleware.rate_limiting import SlidingWindowRateLimiter
from app.services.model_service import ModelService
from app.tools.registry import ToolRegistryService

logger = logging.getLogger("localmind.app")


def create_app(
    *,
    settings: Settings | None = None,
    ollama_client: OllamaClient | None = None,
    llamaindex_service: LlamaIndexService | None = None,
) -> FastAPI:
    """Build and configure a LocalMind FastAPI application instance."""
    resolved_settings = settings or get_settings()
    configure_logging(
        log_level=resolved_settings.log_level,
        extra_secrets=resolved_settings.sensitive_values,
    )

    engine = create_database_engine(resolved_settings.database_url)
    session_factory = create_session_factory(engine)
    resolved_ollama = ollama_client or OllamaClient(resolved_settings)
    resolved_llamaindex = llamaindex_service or LlamaIndexService(
        resolved_settings, resolved_ollama
    )
    rate_limiter = SlidingWindowRateLimiter()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        init_database(engine)
        session = session_factory()
        try:
            ModelService(session, resolved_settings).ensure_default_model()
            ToolRegistryService(session).sync_builtin_tools()
        finally:
            session.close()

        if not resolved_settings.is_ollama_local:
            logger.warning(
                "Configured Ollama URL is not a loopback address. "
                "Keep Ollama private and do not expose it directly to the internet."
            )
        if not resolved_settings.is_admin_configured:
            logger.warning(
                "Admin credentials are not configured; /admin/* endpoints will return 503."
            )
        logger.info(
            "LocalMind v%s started (environment=%s).",
            __version__,
            resolved_settings.environment,
        )
        yield
        engine.dispose()
        logger.info("LocalMind stopped cleanly.")

    docs_url = "/docs" if resolved_settings.docs_enabled else None
    redoc_url = "/redoc" if resolved_settings.docs_enabled else None
    openapi_url = "/openapi.json" if resolved_settings.docs_enabled else None

    app = FastAPI(
        title=resolved_settings.app_name,
        version=__version__,
        description=(
            "Self-hosted LLM access gateway exposing a locally running Ollama "
            "open-weight model through authenticated, policy-controlled HTTP APIs."
        ),
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
        lifespan=lifespan,
    )

    # Wire shared state for dependencies and middleware.
    app.state.settings = resolved_settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.ollama_client = resolved_ollama
    app.state.llamaindex_service = resolved_llamaindex
    app.state.rate_limiter = rate_limiter

    if resolved_settings.cors_origins_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=resolved_settings.cors_origins_list,
            allow_credentials=False,
            allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Admin-Key"],
        )

    app.add_middleware(
        RequestGuardrailMiddleware,
        max_body_bytes=resolved_settings.max_request_body_bytes,
    )

    register_exception_handlers(app)

    app.include_router(health.router)
    app.include_router(models.router)
    app.include_router(chat.router)
    app.include_router(tools.router)
    app.include_router(admin.router)

    return app


app = create_app()

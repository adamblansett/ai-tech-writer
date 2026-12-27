from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_v1_router
from app.core.config import APP_VERSION, Settings, get_settings, validate_production_security
from app.core.database import create_engine_and_sessionmaker, init_db
from app.core.llm import LLMRouter
from app.core.middleware import RateLimitMiddleware, SecurityHeadersMiddleware
from app.core.seed import seed_demo_data
from app.core.telemetry import (
    PROMETHEUS_CONTENT_TYPE,
    PrometheusTelemetryMiddleware,
    telemetry,
)


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Construct and configure the FastAPI application."""
    cfg = settings_override or get_settings()
    validate_production_security(cfg)

    engine, session_factory = create_engine_and_sessionmaker(cfg.database_url)
    llm_router = LLMRouter(cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await init_db(engine)
        if cfg.auto_seed_demo_data and cfg.app_env.strip().lower() != "production":
            await seed_demo_data(session_factory, cfg)
        await telemetry.refresh_live_gauges(session_factory)
        try:
            yield
        finally:
            await engine.dispose()

    application = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version or APP_VERSION,
        description=(
            "Open-source, self-hosted AI technical writer and knowledge base engineering "
            "platform for doc ingestion, API drift detection, editorial style linting, "
            "HITL-gated publishing, scheduled Celery Beat sweeps, and Prometheus observability."
        ),
        lifespan=lifespan,
    )
    application.state.settings = cfg
    application.state.engine = engine
    application.state.session_factory = session_factory
    application.state.llm_router = llm_router
    application.state.telemetry = telemetry

    application.add_middleware(RateLimitMiddleware, settings=cfg)
    application.add_middleware(PrometheusTelemetryMiddleware, telemetry_manager=telemetry)
    application.add_middleware(SecurityHeadersMiddleware, settings=cfg)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.include_router(api_v1_router, prefix=cfg.api_v1_prefix)

    @application.get("/metrics", include_in_schema=False)
    async def prometheus_metrics() -> Response:
        """Expose Prometheus 0.0.4 metrics with live DB and SHA-256 audit-chain gauges."""
        await telemetry.refresh_live_gauges(application.state.session_factory)
        return Response(
            content=telemetry.render_latest(),
            media_type=PROMETHEUS_CONTENT_TYPE,
        )

    return application


app = create_app()

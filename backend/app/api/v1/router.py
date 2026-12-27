from fastapi import APIRouter

from app.api.v1.audit import router as audit_router
from app.api.v1.dashboard import router as dashboard_router
from app.api.v1.health import router as health_router
from app.drift.router import router as drift_router
from app.ingestion.router import router as ingestion_router
from app.publishing.router import router as publishing_router
from app.style_lint.router import router as style_lint_router
from app.workers.router import router as workers_router

api_v1_router = APIRouter()
api_v1_router.include_router(health_router)
api_v1_router.include_router(dashboard_router)
api_v1_router.include_router(ingestion_router)
api_v1_router.include_router(drift_router)
api_v1_router.include_router(style_lint_router)
api_v1_router.include_router(publishing_router)
api_v1_router.include_router(audit_router)
api_v1_router.include_router(workers_router)

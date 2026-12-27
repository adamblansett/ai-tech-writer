from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel

from app.core.config import Settings
from app.core.security import AuthenticatedPrincipal, require_roles
from app.workers.celery_app import WORKER_SCHEDULES, celery_app
from app.workers.tasks import (
    TASK_KEY_TO_CELERY_TASK,
    run_audit_chain_verify,
    run_openapi_drift_sweep,
    run_stale_pr_sla_check,
    run_style_lint_sweep,
)

router = APIRouter(prefix="/workers", tags=["workers"])

_WORKER_TRIGGER_ROLES = ("admin", "ops", "staff_writer")


class WorkerScheduleOut(BaseModel):
    task_key: str
    beat_name: str
    celery_task: str
    description: str
    schedule_display: str
    interval_seconds: int
    queue: str
    enabled: bool


class WorkerSchedulesResponse(BaseModel):
    execution_mode: str
    task_always_eager: bool
    broker_url: str
    schedules: list[WorkerScheduleOut]


class WorkerRunResponse(BaseModel):
    task_key: str
    dispatch_mode: str
    triggered_by: str
    role: str
    task_id: str | None = None
    status: str
    result: dict[str, Any] | None = None


def _redact_broker_url(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.password:
        netloc = f"{parsed.username or ''}:***@{parsed.hostname or ''}"
        if parsed.port:
            netloc = f"{netloc}:{parsed.port}"
        return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))
    return url


@router.get("/schedules", response_model=WorkerSchedulesResponse)
async def list_worker_schedules(request: Request) -> WorkerSchedulesResponse:
    """List configured Celery Beat periodic worker schedules and execution mode."""
    settings: Settings = request.app.state.settings
    eager = bool(celery_app.conf.task_always_eager or settings.celery_task_always_eager)
    return WorkerSchedulesResponse(
        execution_mode=settings.task_execution_mode,
        task_always_eager=eager,
        broker_url=_redact_broker_url(settings.celery_broker_url),
        schedules=[
            WorkerScheduleOut(
                task_key=entry["task_key"],
                beat_name=entry["beat_name"],
                celery_task=entry["celery_task"],
                description=entry["description"],
                schedule_display=entry["schedule_display"],
                interval_seconds=int(entry["interval_seconds"]),
                queue=entry["queue"],
                enabled=bool(entry["enabled"]),
            )
            for entry in WORKER_SCHEDULES
        ],
    )


@router.post("/tasks/{task_key}/run", response_model=WorkerRunResponse)
async def trigger_worker_task(
    task_key: str,
    request: Request,
    dispatch_mode: Literal["auto", "inline", "celery"] = Query(default="auto"),
    sla_hours: int | None = Query(default=None, ge=0, le=720),
    principal: AuthenticatedPrincipal = Depends(require_roles(*_WORKER_TRIGGER_ROLES)),
) -> WorkerRunResponse:
    """Trigger a scheduled background sweep manually (RBAC-protected)."""
    if task_key not in TASK_KEY_TO_CELERY_TASK:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown worker task key '{task_key}'.",
        )

    settings: Settings = request.app.state.settings
    resolved_mode = settings.task_execution_mode if dispatch_mode == "auto" else dispatch_mode

    if resolved_mode == "inline":
        session_factory = request.app.state.session_factory
        if task_key == "openapi_drift_sweep":
            result = await run_openapi_drift_sweep(
                session_factory, settings, actor=principal.actor, mode="inline"
            )
        elif task_key == "style_lint_sweep":
            result = await run_style_lint_sweep(
                session_factory, settings, actor=principal.actor, mode="inline"
            )
        elif task_key == "stale_pr_sla_check":
            result = await run_stale_pr_sla_check(
                session_factory,
                settings,
                actor=principal.actor,
                mode="inline",
                sla_hours=sla_hours,
            )
        else:
            result = await run_audit_chain_verify(
                session_factory, settings, actor=principal.actor, mode="inline"
            )
        return WorkerRunResponse(
            task_key=task_key,
            dispatch_mode="inline",
            triggered_by=principal.actor,
            role=principal.role,
            status=str(result.get("status", "ok")),
            result=result,
        )

    celery_task = TASK_KEY_TO_CELERY_TASK[task_key]
    kwargs: dict[str, Any] = {
        "database_url": settings.database_url,
        "actor": principal.actor,
    }
    if task_key == "stale_pr_sla_check" and sla_hours is not None:
        kwargs["sla_hours"] = sla_hours

    prev_eager = bool(celery_app.conf.task_always_eager)
    if settings.celery_task_always_eager:
        celery_app.conf.task_always_eager = True

    try:
        async_result = celery_task.apply_async(kwargs=kwargs)
        if bool(celery_app.conf.task_always_eager):
            eager_output = async_result.get()
            return WorkerRunResponse(
                task_key=task_key,
                dispatch_mode="celery_eager",
                triggered_by=principal.actor,
                role=principal.role,
                task_id=str(async_result.id),
                status=str(eager_output.get("status", "ok")),
                result=eager_output,
            )
    finally:
        if settings.celery_task_always_eager:
            celery_app.conf.task_always_eager = prev_eager

    return WorkerRunResponse(
        task_key=task_key,
        dispatch_mode="celery_async",
        triggered_by=principal.actor,
        role=principal.role,
        task_id=str(async_result.id),
        status="queued",
        result=None,
    )

from typing import Any

from celery import Celery
from celery.schedules import crontab

from app.core.config import Settings, get_settings

WORKER_SCHEDULES: tuple[dict[str, Any], ...] = (
    {
        "task_key": "openapi_drift_sweep",
        "beat_name": "openapi-drift-scan-sweep",
        "celery_task": "app.workers.tasks.openapi_drift_sweep",
        "description": (
            "Periodic OpenAPI & GitHub PR vs. Markdown documentation drift scan sweep."
        ),
        "schedule_display": "Every 30 minutes (*/30 * * * *)",
        "interval_seconds": 1800,
        "crontab": crontab(minute="*/30"),
        "queue": "tech_writer.default",
        "enabled": True,
    },
    {
        "task_key": "style_lint_sweep",
        "beat_name": "glossary-style-lint-sweep",
        "celery_task": "app.workers.tasks.style_lint_sweep",
        "description": (
            "Periodic glossary & deterministic Markdown style-guide lint sweep across sources."
        ),
        "schedule_display": "Hourly (0 * * * *)",
        "interval_seconds": 3600,
        "crontab": crontab(minute=0),
        "queue": "tech_writer.default",
        "enabled": True,
    },
    {
        "task_key": "stale_pr_sla_check",
        "beat_name": "stale-changelog-pr-sla-check",
        "celery_task": "app.workers.tasks.stale_pr_sla_check",
        "description": (
            "Periodic stale changelog & pending HITL editorial PR SLA breach check."
        ),
        "schedule_display": "Every 15 minutes (*/15 * * * *)",
        "interval_seconds": 900,
        "crontab": crontab(minute="*/15"),
        "queue": "tech_writer.default",
        "enabled": True,
    },
    {
        "task_key": "audit_chain_verify",
        "beat_name": "sha256-audit-chain-verify",
        "celery_task": "app.workers.tasks.audit_chain_verify",
        "description": (
            "Periodic cryptographic SHA-256 hash-chain audit ledger integrity verification."
        ),
        "schedule_display": "Every 10 minutes (*/10 * * * *)",
        "interval_seconds": 600,
        "crontab": crontab(minute="*/10"),
        "queue": "tech_writer.security",
        "enabled": True,
    },
)


def build_celery_app(settings: Settings | None = None) -> Celery:
    """Create and configure the Celery application with Beat schedules and offline eager support."""
    cfg = settings or get_settings()
    eager_mode = cfg.celery_task_always_eager or cfg.app_env.strip().lower() == "test"

    app = Celery(
        "ai_tech_writer",
        broker=cfg.celery_broker_url,
        backend=cfg.celery_result_backend,
        include=["app.workers.tasks"],
    )
    app.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        task_track_started=True,
        task_always_eager=eager_mode,
        task_eager_propagates=True,
        task_store_eager_result=False,
        worker_prefetch_multiplier=1,
        beat_schedule={
            entry["beat_name"]: {
                "task": entry["celery_task"],
                "schedule": entry["crontab"],
                "options": {"queue": entry["queue"]},
            }
            for entry in WORKER_SCHEDULES
            if entry["enabled"]
        },
    )
    return app


celery_app = build_celery_app()

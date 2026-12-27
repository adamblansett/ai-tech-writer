from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from app.core.config import Settings
from app.core.models import AuditLog
from app.core.security import create_access_token
from app.ingestion.models import DocSource
from app.main import create_app
from app.publishing.models import DocPullRequest
from app.workers.celery_app import celery_app
from app.workers.tasks import (
    audit_chain_verify_task,
    openapi_drift_sweep_task,
    stale_pr_sla_check_task,
    style_lint_sweep_task,
)


@asynccontextmanager
async def _test_env(
    tmp_path: Path,
    *,
    db_name: str = "ai_tech_writer_v12.db",
    rate_limit_enabled: bool = False,
    rate_limit_requests: int = 120,
    task_execution_mode: str = "inline",
    celery_task_always_eager: bool = True,
) -> AsyncIterator[tuple[FastAPI, AsyncClient, Settings]]:
    db_file = tmp_path / db_name
    cfg = Settings(
        app_env="test",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        auto_seed_demo_data=True,
        rate_limit_enabled=rate_limit_enabled,
        rate_limit_requests=rate_limit_requests,
        rate_limit_window_seconds=60,
        task_execution_mode="celery" if task_execution_mode == "celery" else "inline",
        celery_task_always_eager=celery_task_always_eager,
    )
    application = create_app(cfg)
    transport = ASGITransport(app=application)
    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        yield application, client, cfg


async def test_v12_health_reports_version_120(tmp_path: Path) -> None:
    async with _test_env(tmp_path) as (application, client, _cfg):
        assert application.version == "1.2.0"
        for path in ("/api/v1/health", "/api/v1/health/live", "/api/v1/health/ready"):
            res = await client.get(path)
            assert res.status_code == 200
            assert res.json()["version"] == "1.2.0"


async def test_v12_worker_schedules_and_beat_catalog(tmp_path: Path) -> None:
    async with _test_env(tmp_path) as (_application, client, _cfg):
        res = await client.get("/api/v1/workers/schedules")
        assert res.status_code == 200
        body = res.json()
        task_keys = [item["task_key"] for item in body["schedules"]]
        assert task_keys == [
            "openapi_drift_sweep",
            "style_lint_sweep",
            "stale_pr_sla_check",
            "audit_chain_verify",
        ]
        assert len(celery_app.conf.beat_schedule) == 4
        beat_tasks = {entry["task"] for entry in celery_app.conf.beat_schedule.values()}
        assert beat_tasks == {
            "app.workers.tasks.openapi_drift_sweep",
            "app.workers.tasks.style_lint_sweep",
            "app.workers.tasks.stale_pr_sla_check",
            "app.workers.tasks.audit_chain_verify",
        }


async def test_v12_worker_api_rbac_enforcement(tmp_path: Path) -> None:
    async with _test_env(tmp_path) as (_application, client, cfg):
        # Missing credentials -> 401
        unauth = await client.post("/api/v1/workers/tasks/openapi_drift_sweep/run")
        assert unauth.status_code == 401

        # Invalid bearer signature -> 401
        bad_bearer = await client.post(
            "/api/v1/workers/tasks/openapi_drift_sweep/run",
            headers={"Authorization": "Bearer invalid.token"},
        )
        assert bad_bearer.status_code == 401

        # Insufficient role via header -> 403
        viewer_header = await client.post(
            "/api/v1/workers/tasks/openapi_drift_sweep/run",
            headers={"X-User-Role": "viewer"},
        )
        assert viewer_header.status_code == 403

        # Insufficient role via signed bearer token -> 403
        viewer_token = create_access_token("reader-1", "viewer", cfg.auth_secret_key)
        viewer_bearer = await client.post(
            "/api/v1/workers/tasks/openapi_drift_sweep/run",
            headers={"Authorization": f"Bearer {viewer_token}"},
        )
        assert viewer_bearer.status_code == 403

        # Unknown task key for authorized admin -> 404
        admin_token = create_access_token("lead-editor", "admin", cfg.auth_secret_key)
        missing_task = await client.post(
            "/api/v1/workers/tasks/does_not_exist/run",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert missing_task.status_code == 404

        # Authorized bearer token -> 200
        allowed = await client.post(
            "/api/v1/workers/tasks/audit_chain_verify/run",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert allowed.status_code == 200
        assert allowed.json()["triggered_by"] == "lead-editor"
        assert allowed.json()["role"] == "admin"


async def test_v12_all_four_worker_tasks_inline_execution(tmp_path: Path) -> None:
    async with _test_env(tmp_path) as (application, client, _cfg):
        admin_headers = {"X-User-Role": "staff_writer", "X-Actor": "ops-editor"}

        # Seed an extra OpenAPI source with uncovered endpoint + glossary/style violations
        src_res = await client.post(
            "/api/v1/ingestion",
            json={
                "source_name": "billing-openapi.yaml",
                "source_type": "openapi_spec",
                "version_tag": "v3.2.0",
                "target_doc_path": "docs/api/billing.md",
                "excerpt": (
                    "You can simply configure the IP whitelist before calling "
                    "POST /v2/billing/refunds in production."
                ),
            },
        )
        assert src_res.status_code == 201

        # Backdate an existing pending PR and changelog so SLA check detects staleness
        old_ts = datetime.now(UTC) - timedelta(hours=48)
        async with application.state.session_factory() as db:
            await db.execute(
                update(DocPullRequest)
                .where(DocPullRequest.status == "pending_approval")
                .values(created_at=old_ts)
            )
            await db.execute(
                update(DocSource)
                .where(DocSource.source_type == "changelog")
                .values(created_at=old_ts)
            )
            await db.commit()

        # 1. OpenAPI vs Markdown drift scan sweep
        drift_res = await client.post(
            "/api/v1/workers/tasks/openapi_drift_sweep/run",
            headers=admin_headers,
        )
        assert drift_res.status_code == 200
        drift_data = drift_res.json()
        assert drift_data["dispatch_mode"] == "inline"
        assert drift_data["result"]["new_findings"] >= 1
        assert drift_data["result"]["open_findings"] >= 3

        # 2. Glossary & Markdown style-guide lint sweep
        style_res = await client.post(
            "/api/v1/workers/tasks/style_lint_sweep/run",
            headers=admin_headers,
        )
        assert style_res.status_code == 200
        style_data = style_res.json()
        assert style_data["result"]["new_flagged_runs"] >= 1
        assert style_data["result"]["total_violations"] >= 2

        # 3. Stale changelog / pending editorial PR SLA check
        sla_res = await client.post(
            "/api/v1/workers/tasks/stale_pr_sla_check/run",
            headers=admin_headers,
        )
        assert sla_res.status_code == 200
        sla_data = sla_res.json()
        assert sla_data["result"]["stale_prs"] >= 1
        assert sla_data["result"]["stale_changelogs"] >= 1

        # Verify HITL gate remains intact (SLA check must never auto-approve PRs)
        prs = (await client.get("/api/v1/publishing/prs")).json()
        assert all(pr["status"] == "pending_approval" for pr in prs)

        # 4. SHA-256 audit-chain integrity verification
        audit_res = await client.post(
            "/api/v1/workers/tasks/audit_chain_verify/run",
            headers=admin_headers,
        )
        assert audit_res.status_code == 200
        audit_data = audit_res.json()
        assert audit_data["result"]["valid"] is True
        assert audit_data["result"]["broken_at_sequence"] is None


async def test_v12_offline_celery_always_eager_dispatch(tmp_path: Path) -> None:
    async with _test_env(
        tmp_path,
        db_name="eager_celery.db",
        task_execution_mode="celery",
        celery_task_always_eager=True,
    ) as (_application, client, cfg):
        prev_eager = bool(celery_app.conf.task_always_eager)
        celery_app.conf.task_always_eager = True
        try:
            # Direct offline Celery eager dispatch for all 4 tasks
            r1 = openapi_drift_sweep_task.apply_async(
                kwargs={"database_url": cfg.database_url, "actor": "pytest-eager"}
            ).get()
            assert r1["task_key"] == "openapi_drift_sweep"
            assert r1["status"] == "ok"

            r2 = style_lint_sweep_task.apply_async(
                kwargs={"database_url": cfg.database_url, "actor": "pytest-eager"}
            ).get()
            assert r2["task_key"] == "style_lint_sweep"
            assert r2["status"] == "ok"

            r3 = stale_pr_sla_check_task.apply_async(
                kwargs={"database_url": cfg.database_url, "actor": "pytest-eager", "sla_hours": 1}
            ).get()
            assert r3["task_key"] == "stale_pr_sla_check"
            assert r3["status"] == "ok"

            r4 = audit_chain_verify_task.apply_async(
                kwargs={"database_url": cfg.database_url, "actor": "pytest-eager"}
            ).get()
            assert r4["task_key"] == "audit_chain_verify"
            assert r4["valid"] is True

            # API dispatch in Celery eager mode
            api_run = await client.post(
                "/api/v1/workers/tasks/openapi_drift_sweep/run?dispatch_mode=celery",
                headers={"X-User-Role": "ops", "X-Actor": "celery-api-test"},
            )
            assert api_run.status_code == 200
            body = api_run.json()
            assert body["dispatch_mode"] == "celery_eager"
            assert body["task_id"] is not None
            assert body["status"] == "ok"
        finally:
            celery_app.conf.task_always_eager = prev_eager


async def test_v12_metrics_exposition_hitl_counters_and_rate_limit_exemption(
    tmp_path: Path,
) -> None:
    async with _test_env(
        tmp_path,
        db_name="metrics_ratelimit.db",
        rate_limit_enabled=True,
        rate_limit_requests=4,
    ) as (_application, client, _cfg):
        # Exercise HITL blocked-409 and approval counters within the 4-request budget
        prs = (await client.get("/api/v1/publishing/prs")).json()
        pr_id = prs[0]["id"]

        blocked = await client.post(f"/api/v1/publishing/prs/{pr_id}/publish")
        assert blocked.status_code == 409

        approved = await client.post(
            f"/api/v1/publishing/prs/{pr_id}/approve",
            json={"approved_by": "Principal Technical Writer"},
        )
        assert approved.status_code == 200

        worker_run = await client.post(
            "/api/v1/workers/tasks/audit_chain_verify/run",
            headers={"X-User-Role": "admin"},
        )
        assert worker_run.status_code == 200

        # 5th non-exempt API request must be rate-limited (HTTP 429)
        throttled = await client.get("/api/v1/dashboard/summary")
        assert throttled.status_code == 429

        # Root /metrics and /api/v1/health/live remain rate-limit exempt across repeated scrapes
        for _ in range(6):
            health_res = await client.get("/api/v1/health/live")
            assert health_res.status_code == 200
            metrics_res = await client.get("/metrics")
            assert metrics_res.status_code == 200
            assert "text/plain" in metrics_res.headers["content-type"]
            assert "version=0.0.4" in metrics_res.headers["content-type"]

        payload = metrics_res.text
        assert "ai_tech_writer_http_requests_total" in payload
        assert "ai_tech_writer_http_request_duration_seconds_bucket" in payload
        assert "ai_tech_writer_doc_drift_open" in payload
        assert "ai_tech_writer_style_violations_total" in payload
        assert "ai_tech_writer_hitl_pr_approvals_total" in payload
        assert "ai_tech_writer_hitl_pr_publish_blocked_409_total" in payload
        assert "ai_tech_writer_worker_runs_total" in payload
        assert "ai_tech_writer_audit_chain_valid 1.0" in payload


async def test_v12_metrics_live_audit_chain_tamper_gauge_flip(tmp_path: Path) -> None:
    async with _test_env(tmp_path, db_name="audit_tamper.db") as (application, client, _cfg):
        healthy_metrics = await client.get("/metrics")
        assert healthy_metrics.status_code == 200
        assert "ai_tech_writer_audit_chain_valid 1.0" in healthy_metrics.text

        # Simulate out-of-band tampering of the first immutable audit log entry
        async with application.state.session_factory() as db:
            first_entry = (
                await db.execute(select(AuditLog).order_by(AuditLog.sequence_num.asc()).limit(1))
            ).scalar_one()
            first_entry.summary = "TAMPERED_SUMMARY_OUT_OF_BAND"
            await db.commit()

        # Next /metrics scrape must immediately flip gauge to 0.0
        tampered_metrics = await client.get("/metrics")
        assert tampered_metrics.status_code == 200
        assert "ai_tech_writer_audit_chain_valid 0.0" in tampered_metrics.text

        # Worker audit-chain verifier must also flag the tamper without masking it
        verify_worker = await client.post(
            "/api/v1/workers/tasks/audit_chain_verify/run",
            headers={"X-User-Role": "admin"},
        )
        assert verify_worker.status_code == 200
        result = verify_worker.json()["result"]
        assert result["valid"] is False
        assert result["status"] == "tampered"
        assert result["broken_at_sequence"] == 1

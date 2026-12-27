import time

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.audit import verify_audit_chain
from app.drift.models import DriftFinding
from app.ingestion.models import DocSource
from app.publishing.models import DocPullRequest
from app.style_lint.models import StyleLintRun

PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
_HTTP_LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
_DRIFT_SEVERITIES = ("high", "medium", "low")


class TelemetryManager:
    """Dedicated Prometheus 0.0.4 metrics registry for AI Technical Writer observability."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry(auto_describe=True)

        self.http_requests_total = Counter(
            "ai_tech_writer_http_requests_total",
            "Total HTTP requests served by AI Technical Writer API",
            labelnames=("method", "path", "status"),
            registry=self.registry,
        )
        self.http_request_duration_seconds = Histogram(
            "ai_tech_writer_http_request_duration_seconds",
            "HTTP request latency in seconds",
            labelnames=("method", "path"),
            buckets=_HTTP_LATENCY_BUCKETS,
            registry=self.registry,
        )

        self.indexed_sources = Gauge(
            "ai_tech_writer_indexed_sources",
            "Total indexed OpenAPI, changelog, and GitHub PR documentation sources",
            registry=self.registry,
        )
        self.doc_drift_open = Gauge(
            "ai_tech_writer_doc_drift_open",
            "Current open code-to-documentation drift findings",
            registry=self.registry,
        )
        self.doc_drift_by_severity = Gauge(
            "ai_tech_writer_doc_drift_by_severity",
            "Current open documentation drift findings partitioned by severity",
            labelnames=("severity",),
            registry=self.registry,
        )
        self.style_violations_total = Gauge(
            "ai_tech_writer_style_violations_total",
            "Total style-guide and glossary violations across linted documentation runs",
            registry=self.registry,
        )
        self.style_flagged_docs = Gauge(
            "ai_tech_writer_style_flagged_docs",
            "Number of documentation lint runs currently flagged with style violations",
            registry=self.registry,
        )
        self.style_avg_score = Gauge(
            "ai_tech_writer_style_avg_score",
            "Mean editorial style-guide quality score (0-100)",
            registry=self.registry,
        )
        self.pending_editorial_prs = Gauge(
            "ai_tech_writer_pending_editorial_prs",
            "Number of documentation pull requests awaiting HITL editorial approval",
            registry=self.registry,
        )

        self.hitl_pr_approvals_total = Counter(
            "ai_tech_writer_hitl_pr_approvals_total",
            "Total HITL editorial approvals granted on documentation pull requests",
            registry=self.registry,
        )
        self.hitl_pr_published_total = Counter(
            "ai_tech_writer_hitl_pr_published_total",
            "Total documentation pull requests published after HITL approval",
            registry=self.registry,
        )
        self.hitl_pr_publish_blocked_409_total = Counter(
            "ai_tech_writer_hitl_pr_publish_blocked_409_total",
            "Total doc publish attempts blocked with HTTP 409 due to missing HITL approval",
            registry=self.registry,
        )

        self.worker_runs_total = Counter(
            "ai_tech_writer_worker_runs_total",
            "Total scheduled or manual background worker sweep executions",
            labelnames=("task_key", "status", "mode"),
            registry=self.registry,
        )
        self.worker_last_run_timestamp_seconds = Gauge(
            "ai_tech_writer_worker_last_run_timestamp_seconds",
            "Unix timestamp of the latest completion for each scheduled worker task",
            labelnames=("task_key",),
            registry=self.registry,
        )

        self.audit_chain_valid = Gauge(
            "ai_tech_writer_audit_chain_valid",
            "Live SHA-256 hash-chain audit integrity gauge (1 = valid, 0 = tampered/broken)",
            registry=self.registry,
        )
        self.audit_chain_entries = Gauge(
            "ai_tech_writer_audit_chain_entries",
            "Total audit ledger entries verified in the SHA-256 hash chain",
            registry=self.registry,
        )

        # Initialize deterministic zero baselines so gauges always appear on first scrape.
        for severity in _DRIFT_SEVERITIES:
            self.doc_drift_by_severity.labels(severity=severity).set(0.0)
        self.audit_chain_valid.set(1.0)
        self.audit_chain_entries.set(0.0)

    def record_http_request(
        self,
        method: str,
        path: str,
        status_code: int,
        duration_seconds: float,
    ) -> None:
        """Record an HTTP request count and duration observation."""
        self.http_requests_total.labels(
            method=method.upper(),
            path=path,
            status=str(status_code),
        ).inc()
        self.http_request_duration_seconds.labels(
            method=method.upper(),
            path=path,
        ).observe(max(duration_seconds, 0.0))

    def record_hitl_approval(self) -> None:
        """Increment HITL editorial PR approval counter."""
        self.hitl_pr_approvals_total.inc()

    def record_hitl_publish(self) -> None:
        """Increment published documentation PR counter."""
        self.hitl_pr_published_total.inc()

    def record_hitl_blocked_409(self) -> None:
        """Increment HTTP 409 HITL publish gate block counter."""
        self.hitl_pr_publish_blocked_409_total.inc()

    def record_worker_run(self, task_key: str, status: str, mode: str) -> None:
        """Increment worker execution counter and update completion timestamp."""
        self.worker_runs_total.labels(
            task_key=task_key,
            status=status,
            mode=mode,
        ).inc()
        self.worker_last_run_timestamp_seconds.labels(task_key=task_key).set(time.time())

    def set_audit_chain_health(self, *, valid: bool, total_entries: int) -> None:
        """Set live SHA-256 audit-chain integrity gauges."""
        self.audit_chain_valid.set(1.0 if valid else 0.0)
        self.audit_chain_entries.set(float(total_entries))

    async def refresh_live_gauges(
        self, session_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        """Refresh DB-backed drift, style, PR, and live SHA-256 audit-chain gauges."""
        async with session_factory() as db:
            sources_count = (
                await db.execute(select(func.count()).select_from(DocSource))
            ).scalar_one()
            self.indexed_sources.set(float(sources_count))

            open_drifts = (
                (await db.execute(select(DriftFinding).where(DriftFinding.status == "open")))
                .scalars()
                .all()
            )
            self.doc_drift_open.set(float(len(open_drifts)))
            severity_counts: dict[str, int] = dict.fromkeys(_DRIFT_SEVERITIES, 0)
            for drift in open_drifts:
                sev = drift.severity.lower()
                if sev in severity_counts:
                    severity_counts[sev] += 1
            for severity, count in severity_counts.items():
                self.doc_drift_by_severity.labels(severity=severity).set(float(count))

            style_runs = (await db.execute(select(StyleLintRun))).scalars().all()
            total_violations = sum(r.issues_count for r in style_runs)
            flagged_docs = sum(1 for r in style_runs if r.status == "flagged")
            avg_score = (
                round(sum(r.score for r in style_runs) / len(style_runs), 2)
                if style_runs
                else 100.0
            )
            self.style_violations_total.set(float(total_violations))
            self.style_flagged_docs.set(float(flagged_docs))
            self.style_avg_score.set(float(avg_score))

            pending_prs = (
                await db.execute(
                    select(func.count())
                    .select_from(DocPullRequest)
                    .where(DocPullRequest.status == "pending_approval")
                )
            ).scalar_one()
            self.pending_editorial_prs.set(float(pending_prs))

            audit_state = await verify_audit_chain(db)
            self.set_audit_chain_health(
                valid=bool(audit_state["valid"]),
                total_entries=int(audit_state["total_entries"]),
            )

    def render_latest(self) -> bytes:
        """Render all registered metrics in Prometheus 0.0.4 text exposition format."""
        return generate_latest(self.registry)


telemetry = TelemetryManager()


class PrometheusTelemetryMiddleware:
    """Pure ASGI middleware recording HTTP request counts and latency histograms."""

    def __init__(self, app: ASGIApp, telemetry_manager: TelemetryManager) -> None:
        self.app = app
        self.telemetry = telemetry_manager

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "GET"))
        raw_path = str(scope.get("path", "/"))
        status_code = 500
        start = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            route = scope.get("route")
            path_label = str(getattr(route, "path", raw_path))
            duration = time.perf_counter() - start
            self.telemetry.record_http_request(
                method=method,
                path=path_label,
                status_code=status_code,
                duration_seconds=duration,
            )

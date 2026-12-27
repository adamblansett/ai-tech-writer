import asyncio
import concurrent.futures
import re
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.audit import record_audit_event, verify_audit_chain
from app.core.config import Settings, get_settings
from app.core.database import create_engine_and_sessionmaker, init_db
from app.core.telemetry import telemetry
from app.drift.models import DriftFinding
from app.ingestion.models import DocSource
from app.publishing.models import DocPullRequest
from app.style_lint.models import StyleLintRun
from app.style_lint.router import lint_markdown
from app.workers.celery_app import celery_app

logger = structlog.get_logger(__name__)

_ENDPOINT_PATTERN = re.compile(r"\b(?:GET|POST|PUT|PATCH|DELETE)\s+/[A-Za-z0-9_/{}.-]+")
_CLI_FLAG_PATTERN = re.compile(r"(?<!\w)--[a-z0-9][a-z0-9-]+")

_GLOSSARY_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"\bwhitelist\b", flags=re.IGNORECASE),
        "Glossary violation: replace 'whitelist' with 'allowlist'.",
    ),
    (
        re.compile(r"\bblacklist\b", flags=re.IGNORECASE),
        "Glossary violation: replace 'blacklist' with 'denylist'.",
    ),
    (
        re.compile(r"\bmaster\s*/\s*slave\b", flags=re.IGNORECASE),
        "Glossary violation: replace 'master/slave' with 'primary/replica'.",
    ),
    (
        re.compile(r"\bsanity\s+check\b", flags=re.IGNORECASE),
        "Glossary violation: replace 'sanity check' with 'confidence check'.",
    ),
)


def lint_glossary_and_markdown(text: str) -> tuple[list[str], int]:
    """Run deterministic Markdown style rules plus inclusive technical glossary checks."""
    findings, _ = lint_markdown(text)
    for pattern, message in _GLOSSARY_REPLACEMENTS:
        if pattern.search(text):
            findings.append(message)
    score = max(40, 100 - len(findings) * 15)
    return findings, score


def _extract_symbols_from_excerpt(excerpt: str) -> list[str]:
    symbols: list[str] = []
    seen: set[str] = set()
    for match in _ENDPOINT_PATTERN.findall(excerpt):
        cleaned = match.strip().rstrip(".,;:")
        if cleaned not in seen:
            seen.add(cleaned)
            symbols.append(cleaned)
    for flag in _CLI_FLAG_PATTERN.findall(excerpt):
        cleaned_flag = flag.strip()
        if cleaned_flag not in seen:
            seen.add(cleaned_flag)
            symbols.append(cleaned_flag)
    return symbols


def _run_coro_sync[T](coro_factory: Callable[[], Coroutine[Any, Any, T]]) -> T:
    """Execute an async coroutine safely from synchronous Celery task contexts."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro_factory())

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(lambda: asyncio.run(coro_factory())).result()


async def _run_with_database_url(
    database_url: str | None,
    runner: Callable[
        [async_sessionmaker[AsyncSession], Settings], Coroutine[Any, Any, dict[str, Any]]
    ],
) -> dict[str, Any]:
    cfg = get_settings()
    resolved_url = database_url or cfg.database_url
    engine, session_factory = create_engine_and_sessionmaker(resolved_url)
    try:
        await init_db(engine)
        return await runner(session_factory, cfg)
    finally:
        await engine.dispose()


async def run_openapi_drift_sweep(
    session_factory: async_sessionmaker[AsyncSession],
    _settings: Settings,
    *,
    actor: str = "celery-beat",
    mode: str = "inline",
) -> dict[str, Any]:
    """Scan indexed OpenAPI/changelog/PR sources and surface uncovered drift findings."""
    async with session_factory() as db:
        sources = (await db.execute(select(DocSource))).scalars().all()
        existing_findings = (await db.execute(select(DriftFinding))).scalars().all()
        existing_keys = {
            (f.doc_path.strip(), f.endpoint_or_symbol.strip()) for f in existing_findings
        }

        created_findings: list[DriftFinding] = []
        for src in sources:
            extracted = _extract_symbols_from_excerpt(src.excerpt)
            for symbol in extracted:
                key = (src.target_doc_path.strip(), symbol)
                if key in existing_keys:
                    continue
                # Avoid duplicating a CLI flag already tracked with an argument placeholder.
                if symbol.startswith("--") and any(
                    doc == src.target_doc_path.strip() and existing_sym.startswith(symbol)
                    for doc, existing_sym in existing_keys
                ):
                    continue
                severity = (
                    "high"
                    if any(method in symbol for method in ("POST ", "PUT ", "DELETE "))
                    else "medium"
                )
                finding = DriftFinding(
                    doc_path=src.target_doc_path.strip(),
                    endpoint_or_symbol=symbol,
                    drift_type="scheduled_drift_sweep",
                    severity=severity,
                    suggested_patch=(
                        f"Sync `{symbol}` from `{src.source_name}` ({src.version_tag}) "
                        f"into `{src.target_doc_path}`."
                    ),
                    status="open",
                )
                db.add(finding)
                created_findings.append(finding)
                existing_keys.add(key)

        await db.flush()
        all_open = (
            (await db.execute(select(DriftFinding).where(DriftFinding.status == "open")))
            .scalars()
            .all()
        )
        high_open = sum(1 for item in all_open if item.severity.lower() == "high")

        await record_audit_event(
            db,
            actor=actor,
            action="worker_openapi_drift_sweep",
            entity_type="worker_task",
            entity_id="openapi_drift_sweep",
            summary=(
                f"Drift sweep scanned {len(sources)} source(s); "
                f"created {len(created_findings)} new finding(s), {len(all_open)} open."
            ),
            metadata={
                "mode": mode,
                "sources_scanned": len(sources),
                "new_findings": len(created_findings),
                "open_findings": len(all_open),
            },
        )
        await db.commit()

    telemetry.record_worker_run("openapi_drift_sweep", "success", mode)
    await telemetry.refresh_live_gauges(session_factory)
    return {
        "task_key": "openapi_drift_sweep",
        "status": "ok",
        "sources_scanned": len(sources),
        "new_findings": len(created_findings),
        "open_findings": len(all_open),
        "high_severity_open": high_open,
        "executed_at": datetime.now(UTC).isoformat(),
    }


async def run_style_lint_sweep(
    session_factory: async_sessionmaker[AsyncSession],
    _settings: Settings,
    *,
    actor: str = "celery-beat",
    mode: str = "inline",
) -> dict[str, Any]:
    """Run deterministic glossary and Markdown style-guide lint sweep across indexed sources."""
    async with session_factory() as db:
        sources = (await db.execute(select(DocSource))).scalars().all()
        new_runs: list[StyleLintRun] = []

        for src in sources:
            findings, score = lint_glossary_and_markdown(src.excerpt)
            if findings:
                run = StyleLintRun(
                    doc_path=src.target_doc_path.strip(),
                    issues_count=len(findings),
                    score=score,
                    findings=" | ".join(findings),
                    status="flagged",
                )
                db.add(run)
                new_runs.append(run)

        await db.flush()
        all_runs = (await db.execute(select(StyleLintRun))).scalars().all()
        flagged_docs = sum(1 for r in all_runs if r.status == "flagged")
        total_violations = sum(r.issues_count for r in all_runs)
        avg_score = (
            round(sum(r.score for r in all_runs) / len(all_runs), 1) if all_runs else 100.0
        )

        await record_audit_event(
            db,
            actor=actor,
            action="worker_style_lint_sweep",
            entity_type="worker_task",
            entity_id="style_lint_sweep",
            summary=(
                f"Style/glossary sweep checked {len(sources)} source(s); "
                f"new_flagged={len(new_runs)}, total_violations={total_violations}."
            ),
            metadata={
                "mode": mode,
                "sources_checked": len(sources),
                "new_flagged_runs": len(new_runs),
                "total_violations": total_violations,
            },
        )
        await db.commit()

    telemetry.record_worker_run("style_lint_sweep", "success", mode)
    await telemetry.refresh_live_gauges(session_factory)
    return {
        "task_key": "style_lint_sweep",
        "status": "ok",
        "sources_checked": len(sources),
        "new_flagged_runs": len(new_runs),
        "flagged_docs": flagged_docs,
        "total_violations": total_violations,
        "avg_style_score": avg_score,
        "executed_at": datetime.now(UTC).isoformat(),
    }


async def run_stale_pr_sla_check(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    actor: str = "celery-beat",
    mode: str = "inline",
    sla_hours: int | None = None,
) -> dict[str, Any]:
    """Identify stale changelogs and pending HITL editorial PRs breaching SLA thresholds."""
    resolved_sla = sla_hours if sla_hours is not None else settings.stale_pr_sla_hours
    cutoff = datetime.now(UTC) - timedelta(hours=max(resolved_sla, 0))

    async with session_factory() as db:
        pending_prs = (
            (
                await db.execute(
                    select(DocPullRequest).where(DocPullRequest.status == "pending_approval")
                )
            )
            .scalars()
            .all()
        )
        stale_pr_ids: list[str] = []
        for pr in pending_prs:
            created = pr.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            if created <= cutoff:
                stale_pr_ids.append(pr.id)

        changelogs = (
            (await db.execute(select(DocSource).where(DocSource.source_type == "changelog")))
            .scalars()
            .all()
        )
        stale_changelog_ids: list[str] = []
        for changelog in changelogs:
            created = changelog.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            if created <= cutoff:
                stale_changelog_ids.append(changelog.id)

        await record_audit_event(
            db,
            actor=actor,
            action="worker_stale_pr_sla_check",
            entity_type="worker_task",
            entity_id="stale_pr_sla_check",
            summary=(
                f"SLA check ({resolved_sla}h): {len(stale_pr_ids)}/{len(pending_prs)} "
                f"pending PR(s) stale; {len(stale_changelog_ids)} stale changelog(s)."
            ),
            metadata={
                "mode": mode,
                "sla_hours": resolved_sla,
                "pending_prs": len(pending_prs),
                "stale_pr_ids": stale_pr_ids,
                "stale_changelog_ids": stale_changelog_ids,
            },
        )
        await db.commit()

    telemetry.record_worker_run("stale_pr_sla_check", "success", mode)
    await telemetry.refresh_live_gauges(session_factory)
    return {
        "task_key": "stale_pr_sla_check",
        "status": "ok",
        "sla_hours": resolved_sla,
        "pending_prs": len(pending_prs),
        "stale_prs": len(stale_pr_ids),
        "stale_pr_ids": stale_pr_ids,
        "stale_changelogs": len(stale_changelog_ids),
        "stale_changelog_ids": stale_changelog_ids,
        "executed_at": datetime.now(UTC).isoformat(),
    }


async def run_audit_chain_verify(
    session_factory: async_sessionmaker[AsyncSession],
    _settings: Settings,
    *,
    actor: str = "celery-beat",
    mode: str = "inline",
) -> dict[str, Any]:
    """Verify full SHA-256 hash-chain integrity across all persisted audit entries."""
    async with session_factory() as db:
        result = await verify_audit_chain(db)
        valid = bool(result["valid"])
        total_entries = int(result["total_entries"])
        latest_hash = result["latest_hash"]
        broken_at = result["broken_at_sequence"]

        if valid:
            await record_audit_event(
                db,
                actor=actor,
                action="worker_audit_chain_verified",
                entity_type="audit_chain",
                entity_id="ledger",
                summary=f"SHA-256 audit chain verified intact across {total_entries} entry(ies).",
                metadata={"mode": mode, "verified_entries": total_entries},
            )
            await db.commit()
            refreshed = await verify_audit_chain(db)
            total_entries = int(refreshed["total_entries"])
            latest_hash = refreshed["latest_hash"]
        else:
            logger.error(
                "audit_chain_integrity_violation",
                broken_at_sequence=broken_at,
                total_entries=total_entries,
                actor=actor,
            )

    telemetry.set_audit_chain_health(valid=valid, total_entries=total_entries)
    telemetry.record_worker_run("audit_chain_verify", "success" if valid else "failed", mode)
    return {
        "task_key": "audit_chain_verify",
        "status": "ok" if valid else "tampered",
        "valid": valid,
        "total_entries": total_entries,
        "latest_hash": latest_hash,
        "broken_at_sequence": broken_at,
        "executed_at": datetime.now(UTC).isoformat(),
    }


@celery_app.task(name="app.workers.tasks.openapi_drift_sweep")
def openapi_drift_sweep_task(
    database_url: str | None = None,
    actor: str = "celery-worker",
) -> dict[str, Any]:
    """Celery task executing the periodic OpenAPI vs. Markdown drift scan sweep."""
    return _run_coro_sync(
        lambda: _run_with_database_url(
            database_url,
            lambda sf, cfg: run_openapi_drift_sweep(sf, cfg, actor=actor, mode="celery"),
        )
    )


@celery_app.task(name="app.workers.tasks.style_lint_sweep")
def style_lint_sweep_task(
    database_url: str | None = None,
    actor: str = "celery-worker",
) -> dict[str, Any]:
    """Celery task executing the periodic glossary and Markdown style-guide lint sweep."""
    return _run_coro_sync(
        lambda: _run_with_database_url(
            database_url,
            lambda sf, cfg: run_style_lint_sweep(sf, cfg, actor=actor, mode="celery"),
        )
    )


@celery_app.task(name="app.workers.tasks.stale_pr_sla_check")
def stale_pr_sla_check_task(
    database_url: str | None = None,
    actor: str = "celery-worker",
    sla_hours: int | None = None,
) -> dict[str, Any]:
    """Celery task checking stale changelogs and pending HITL editorial PRs against SLA."""
    return _run_coro_sync(
        lambda: _run_with_database_url(
            database_url,
            lambda sf, cfg: run_stale_pr_sla_check(
                sf, cfg, actor=actor, mode="celery", sla_hours=sla_hours
            ),
        )
    )


@celery_app.task(name="app.workers.tasks.audit_chain_verify")
def audit_chain_verify_task(
    database_url: str | None = None,
    actor: str = "celery-worker",
) -> dict[str, Any]:
    """Celery task verifying SHA-256 hash-chain audit integrity."""
    return _run_coro_sync(
        lambda: _run_with_database_url(
            database_url,
            lambda sf, cfg: run_audit_chain_verify(sf, cfg, actor=actor, mode="celery"),
        )
    )


TASK_KEY_TO_CELERY_TASK: dict[str, Any] = {
    "openapi_drift_sweep": openapi_drift_sweep_task,
    "style_lint_sweep": style_lint_sweep_task,
    "stale_pr_sla_check": stale_pr_sla_check_task,
    "audit_chain_verify": audit_chain_verify_task,
}

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.audit import record_audit_event
from app.core.config import Settings
from app.drift.models import DriftFinding
from app.ingestion.models import DocSource
from app.publishing.models import DocPullRequest
from app.style_lint.models import StyleLintRun


async def seed_demo_data(
    session_factory: async_sessionmaker[AsyncSession], _settings: Settings
) -> None:
    """Idempotently populate doc sources, drift findings, style checks, and PR drafts."""
    async with session_factory() as db:
        count = (
            await db.execute(select(func.count()).select_from(DocSource))
        ).scalar_one()
        if count > 0:
            return

        s1 = DocSource(
            source_name="payments-api-openapi.yaml",
            source_type="openapi_spec",
            version_tag="v2.4.0",
            target_doc_path="docs/api/payments.md",
            excerpt="Added POST /v2/webhooks/replay endpoint and idempotency_key header.",
            status="indexed",
        )
        s2 = DocSource(
            source_name="cli-release-changelog",
            source_type="changelog",
            version_tag="v1.8.0",
            target_doc_path="docs/cli/flags.md",
            excerpt="Introduced --sarif output flag and deprecation notice for --legacy-xml.",
            status="indexed",
        )
        db.add_all([s1, s2])

        d1 = DriftFinding(
            doc_path="docs/api/payments.md",
            endpoint_or_symbol="POST /v2/webhooks/replay",
            drift_type="undocumented_symbol",
            severity="high",
            suggested_patch=(
                "Document `POST /v2/webhooks/replay` request schema in `docs/api/payments.md`."
            ),
            status="open",
        )
        d2 = DriftFinding(
            doc_path="docs/cli/flags.md",
            endpoint_or_symbol="--sarif <path>",
            drift_type="undocumented_symbol",
            severity="medium",
            suggested_patch="Add CLI flag reference example for `--sarif reports/out.sarif`.",
            status="open",
        )
        db.add_all([d1, d2])

        r1 = StyleLintRun(
            doc_path="docs/quickstart.md",
            issues_count=1,
            score=85,
            findings="Avoid dismissive adverbs ('simply', 'just', 'obviously', 'easily').",
            status="flagged",
        )
        db.add(r1)

        pr1 = DocPullRequest(
            title="docs(api): document POST /v2/webhooks/replay idempotency contract",
            doc_path="docs/api/payments.md",
            diff_summary="[mock] Drafted endpoint payload table, curl snippet, and 409 behavior.",
            status="pending_approval",
        )
        db.add(pr1)
        await db.flush()

        await record_audit_event(
            db,
            actor="ai-tech-writer-bootstrap",
            action="kb_workspace_seeded",
            entity_type="doc_pull_request",
            entity_id=pr1.id,
            summary="Seeded OpenAPI/changelog sources, drift findings, style runs, and PR.",
        )
        await db.commit()

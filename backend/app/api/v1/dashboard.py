from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.drift.models import DriftFinding
from app.ingestion.models import DocSource
from app.publishing.models import DocPullRequest
from app.style_lint.models import StyleLintRun

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


class DashboardSummary(BaseModel):
    indexed_sources: int
    open_drift_findings: int
    flagged_style_docs: int
    pending_editorial_prs: int
    published_prs: int
    avg_style_score: float


@router.get("/summary", response_model=DashboardSummary)
async def get_dashboard_summary(db: AsyncSession = Depends(get_db)) -> DashboardSummary:
    """Return Knowledge Base health KPIs for AI Technical Writer."""
    sources = (await db.execute(select(func.count()).select_from(DocSource))).scalar_one()
    open_drift = (
        await db.execute(
            select(func.count()).select_from(DriftFinding).where(DriftFinding.status == "open")
        )
    ).scalar_one()
    style_runs = (await db.execute(select(StyleLintRun))).scalars().all()
    flagged_style = sum(1 for r in style_runs if r.status == "flagged")
    avg_score = (
        round(sum(r.score for r in style_runs) / len(style_runs), 1) if style_runs else 100.0
    )
    pending_prs = (
        await db.execute(
            select(func.count())
            .select_from(DocPullRequest)
            .where(DocPullRequest.status == "pending_approval")
        )
    ).scalar_one()
    published_prs = (
        await db.execute(
            select(func.count())
            .select_from(DocPullRequest)
            .where(DocPullRequest.status == "published")
        )
    ).scalar_one()

    return DashboardSummary(
        indexed_sources=sources,
        open_drift_findings=open_drift,
        flagged_style_docs=flagged_style,
        pending_editorial_prs=pending_prs,
        published_prs=published_prs,
        avg_style_score=avg_score,
    )

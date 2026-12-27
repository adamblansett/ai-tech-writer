from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.database import get_db
from app.core.llm import LLMRequest, LLMRouter
from app.core.telemetry import telemetry
from app.publishing.models import DocPullRequest

router = APIRouter(prefix="/publishing", tags=["publishing"])


class DocPrDraftIn(BaseModel):
    title: str = Field(..., min_length=3, max_length=160)
    doc_path: str = Field(..., min_length=3, max_length=160)
    notes: str = Field(..., min_length=5)


class ApprovePrIn(BaseModel):
    approved_by: str = Field(..., min_length=2, max_length=120)


class DocPrOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    doc_path: str
    diff_summary: str
    status: str
    approved_by: str | None
    approved_at: datetime | None
    published_at: datetime | None
    created_at: datetime


@router.get("/prs", response_model=list[DocPrOut])
async def list_prs(db: AsyncSession = Depends(get_db)) -> list[DocPrOut]:
    """List documentation pull requests and their HITL editorial state."""
    rows = (
        (await db.execute(select(DocPullRequest).order_by(DocPullRequest.created_at.desc())))
        .scalars()
        .all()
    )
    return [DocPrOut.model_validate(r) for r in rows]


@router.post("/prs", response_model=DocPrOut, status_code=status.HTTP_201_CREATED)
async def draft_doc_pr(
    payload: DocPrDraftIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> DocPrOut:
    """Draft a documentation PR requiring human editorial review before publish."""
    llm_router: LLMRouter = request.app.state.llm_router
    llm_res = await llm_router.generate(
        LLMRequest(
            task="draft_doc_pr",
            system_prompt="You are a technical writer drafting crisp API reference updates.",
            user_prompt=payload.notes,
        )
    )
    pr = DocPullRequest(
        title=payload.title.strip(),
        doc_path=payload.doc_path.strip(),
        diff_summary=f"[{llm_res.provider}] {llm_res.content} ({payload.notes.strip()})",
        status="pending_approval",
    )
    db.add(pr)
    await db.flush()
    await record_audit_event(
        db,
        actor="ai-tech-writer-publisher",
        action="doc_pr_drafted",
        entity_type="doc_pull_request",
        entity_id=pr.id,
        summary=f"Drafted doc PR '{pr.title}' targeting {pr.doc_path}",
    )
    await db.commit()
    await db.refresh(pr)
    return DocPrOut.model_validate(pr)


@router.post("/prs/{pr_id}/approve", response_model=DocPrOut)
async def approve_doc_pr(
    pr_id: str,
    payload: ApprovePrIn,
    db: AsyncSession = Depends(get_db),
) -> DocPrOut:
    """Grant explicit HITL editorial sign-off for publishing a documentation PR."""
    pr = (
        await db.execute(select(DocPullRequest).where(DocPullRequest.id == pr_id))
    ).scalar_one_or_none()
    if pr is None:
        raise HTTPException(status_code=404, detail="Documentation PR not found")
    pr.status = "approved"
    pr.approved_by = payload.approved_by.strip()
    pr.approved_at = datetime.now(UTC)
    await record_audit_event(
        db,
        actor=pr.approved_by,
        action="doc_pr_approved",
        entity_type="doc_pull_request",
        entity_id=pr.id,
        summary=f"Approved doc PR '{pr.title}'",
    )
    await db.commit()
    await db.refresh(pr)
    telemetry.record_hitl_approval()
    return DocPrOut.model_validate(pr)


@router.post("/prs/{pr_id}/publish", response_model=DocPrOut)
async def publish_doc_pr(pr_id: str, db: AsyncSession = Depends(get_db)) -> DocPrOut:
    """Publish documentation PR; blocks with HTTP 409 if HITL editorial sign-off is missing."""
    pr = (
        await db.execute(select(DocPullRequest).where(DocPullRequest.id == pr_id))
    ).scalar_one_or_none()
    if pr is None:
        raise HTTPException(status_code=404, detail="Documentation PR not found")
    if pr.status != "approved" or not pr.approved_by:
        telemetry.record_hitl_blocked_409()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "HITL editorial approval required before publishing documentation PR "
                f"'{pr.title}'."
            ),
        )
    pr.status = "published"
    pr.published_at = datetime.now(UTC)
    await record_audit_event(
        db,
        actor=pr.approved_by,
        action="doc_pr_published",
        entity_type="doc_pull_request",
        entity_id=pr.id,
        summary=f"Published doc PR '{pr.title}' to {pr.doc_path}",
    )
    await db.commit()
    await db.refresh(pr)
    telemetry.record_hitl_publish()
    return DocPrOut.model_validate(pr)

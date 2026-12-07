import hashlib
import hmac
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.database import get_db
from app.ingestion.models import DocSource
from app.publishing.models import DocPullRequest

router = APIRouter(prefix="/ingestion", tags=["ingestion"])

_API_PATH_MARKERS = ("openapi", "swagger", "router.py", "routes/", "/api/", "schema")


class DocSourceCreateIn(BaseModel):
    source_name: str = Field(..., min_length=2, max_length=120)
    source_type: str = Field(default="openapi_spec", max_length=32)
    version_tag: str = Field(default="v1.0.0", max_length=32)
    target_doc_path: str = Field(..., min_length=3, max_length=160)
    excerpt: str = Field(..., min_length=5)


class DocSourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    source_name: str
    source_type: str
    version_tag: str
    target_doc_path: str
    excerpt: str
    status: str
    created_at: datetime


class GitHubPrWebhookIn(BaseModel):
    repository: str = Field(..., min_length=3, max_length=160)
    pr_number: int = Field(..., ge=1)
    title: str = Field(..., min_length=3, max_length=160)
    head_sha: str = Field(..., min_length=7, max_length=64)
    changed_files: list[str] = Field(default_factory=list)
    diff_summary: str = Field(..., min_length=5)


class GitHubPrWebhookOut(BaseModel):
    status: str
    source_id: str
    api_files_detected: list[str]
    drafted_pr_id: str | None
    hitl_gate: str


@router.get("", response_model=list[DocSourceOut])
async def list_sources(db: AsyncSession = Depends(get_db)) -> list[DocSourceOut]:
    """List ingested technical documentation sources."""
    rows = (
        (await db.execute(select(DocSource).order_by(DocSource.created_at.desc())))
        .scalars()
        .all()
    )
    return [DocSourceOut.model_validate(r) for r in rows]


@router.post("", response_model=DocSourceOut, status_code=status.HTTP_201_CREATED)
async def register_source(
    payload: DocSourceCreateIn, db: AsyncSession = Depends(get_db)
) -> DocSourceOut:
    """Register an OpenAPI spec, changelog, or schema diff for documentation sync."""
    src = DocSource(
        source_name=payload.source_name.strip(),
        source_type=payload.source_type.strip(),
        version_tag=payload.version_tag.strip(),
        target_doc_path=payload.target_doc_path.strip(),
        excerpt=payload.excerpt.strip(),
        status="indexed",
    )
    db.add(src)
    await db.flush()
    await record_audit_event(
        db,
        actor="ai-tech-writer-ingest",
        action="source_registered",
        entity_type="doc_source",
        entity_id=src.id,
        summary=f"Indexed {src.source_name} ({src.version_tag}) -> {src.target_doc_path}",
    )
    await db.commit()
    await db.refresh(src)
    return DocSourceOut.model_validate(src)


def _verify_github_signature(secret: str, body: bytes, signature_header: str | None) -> None:
    if not signature_header or not signature_header.startswith("sha256="):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or malformed X-Hub-Signature-256 header.",
        )
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature_header.strip()):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid GitHub webhook signature.",
        )


@router.post("/webhooks/github-pr", response_model=GitHubPrWebhookOut)
async def handle_github_pr_webhook(
    payload: GitHubPrWebhookIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> GitHubPrWebhookOut:
    """Ingest a signed GitHub PR event and auto-draft a 409-gated doc PR on API changes."""
    settings = request.app.state.settings
    secret = getattr(settings, "github_webhook_secret", "")
    if secret:
        raw_body = await request.body()
        _verify_github_signature(secret, raw_body, request.headers.get("X-Hub-Signature-256"))

    api_files = [
        file_path
        for file_path in payload.changed_files
        if any(marker in file_path.lower() for marker in _API_PATH_MARKERS)
    ]
    target_doc = "docs/api-reference.md" if api_files else "docs/changelog.md"

    src = DocSource(
        source_name=f"{payload.repository}#PR-{payload.pr_number}",
        source_type="github_pr",
        version_tag=payload.head_sha[:12],
        target_doc_path=target_doc,
        excerpt=f"{payload.title.strip()} — {payload.diff_summary.strip()}",
        status="indexed",
    )
    db.add(src)
    await db.flush()

    drafted_pr_id: str | None = None
    if api_files:
        pr_title = (
            f"docs(api): sync {payload.repository} PR #{payload.pr_number} "
            f"({payload.title.strip()})"
        )[:160]
        draft_pr = DocPullRequest(
            title=pr_title,
            doc_path=target_doc,
            diff_summary=(
                f"Changed API files: {', '.join(api_files)} | {payload.diff_summary.strip()}"
            ),
            status="pending_approval",
        )
        db.add(draft_pr)
        await db.flush()
        drafted_pr_id = draft_pr.id

    await record_audit_event(
        db,
        actor="ai-tech-writer-github-webhook",
        action="github_pr_synced",
        entity_type="doc_source",
        entity_id=src.id,
        summary=(
            f"Synced {payload.repository} PR #{payload.pr_number} "
            f"(api_files={len(api_files)}, drafted_pr={drafted_pr_id is not None})"
        ),
        metadata={"api_files": api_files, "drafted_pr_id": drafted_pr_id},
    )
    await db.commit()

    return GitHubPrWebhookOut(
        status="drafted" if drafted_pr_id else "indexed_only",
        source_id=src.id,
        api_files_detected=api_files,
        drafted_pr_id=drafted_pr_id,
        hitl_gate="pending_approval" if drafted_pr_id else "none",
    )

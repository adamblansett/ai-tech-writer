from datetime import datetime

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.database import get_db
from app.ingestion.models import DocSource

router = APIRouter(prefix="/ingestion", tags=["ingestion"])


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

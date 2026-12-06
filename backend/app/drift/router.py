from datetime import datetime

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.database import get_db
from app.drift.models import DriftFinding

router = APIRouter(prefix="/drift", tags=["drift"])


class DriftScanIn(BaseModel):
    doc_path: str = Field(..., min_length=3, max_length=160)
    code_symbols: list[str] = Field(..., min_length=1)
    documented_symbols: list[str] = Field(default_factory=list)


class DriftFindingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    doc_path: str
    endpoint_or_symbol: str
    drift_type: str
    severity: str
    suggested_patch: str
    status: str
    detected_at: datetime


@router.get("", response_model=list[DriftFindingOut])
async def list_drift_findings(db: AsyncSession = Depends(get_db)) -> list[DriftFindingOut]:
    """List code-vs-documentation drift findings ordered newest first."""
    rows = (
        (await db.execute(select(DriftFinding).order_by(DriftFinding.detected_at.desc())))
        .scalars()
        .all()
    )
    return [DriftFindingOut.model_validate(r) for r in rows]


@router.post("/scan", response_model=list[DriftFindingOut], status_code=status.HTTP_201_CREATED)
async def scan_drift(
    payload: DriftScanIn, db: AsyncSession = Depends(get_db)
) -> list[DriftFindingOut]:
    """Compare live code/OpenAPI symbols against documented symbols and record drift."""
    documented = {s.strip() for s in payload.documented_symbols if s.strip()}
    missing = [s.strip() for s in payload.code_symbols if s.strip() and s.strip() not in documented]
    created: list[DriftFinding] = []

    for sym in missing:
        finding = DriftFinding(
            doc_path=payload.doc_path.strip(),
            endpoint_or_symbol=sym,
            drift_type="undocumented_symbol",
            severity="high" if "/v1/" in sym or "POST" in sym else "medium",
            suggested_patch=f"Document `{sym}` request/response schema in `{payload.doc_path}`.",
            status="open",
        )
        db.add(finding)
        created.append(finding)

    if not missing:
        finding = DriftFinding(
            doc_path=payload.doc_path.strip(),
            endpoint_or_symbol="all_symbols",
            drift_type="in_sync",
            severity="low",
            suggested_patch="Documentation matches current API surface.",
            status="resolved",
        )
        db.add(finding)
        created.append(finding)

    await db.flush()
    await record_audit_event(
        db,
        actor="ai-tech-writer-drift",
        action="drift_scan_completed",
        entity_type="drift_finding",
        entity_id=created[0].id,
        summary=f"Scanned {payload.doc_path}: {len(missing)} undocumented symbol(s) found.",
    )
    await db.commit()
    for row in created:
        await db.refresh(row)
    return [DriftFindingOut.model_validate(r) for r in created]

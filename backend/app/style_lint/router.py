import re
from datetime import datetime

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.database import get_db
from app.style_lint.models import StyleLintRun

router = APIRouter(prefix="/style-lint", tags=["style-lint"])


class StyleCheckIn(BaseModel):
    doc_path: str = Field(..., min_length=3, max_length=160)
    markdown_content: str = Field(..., min_length=5)


class StyleLintOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    doc_path: str
    issues_count: int
    score: int
    findings: str
    status: str
    checked_at: datetime


def lint_markdown(text: str) -> tuple[list[str], int]:
    """Check Markdown for passive voice, weak words, broken relative links, and untyped fences."""
    findings: list[str] = []
    if re.search(r"\b(simply|just|obviously|easily)\b", text, flags=re.IGNORECASE):
        findings.append("Avoid dismissive adverbs ('simply', 'just', 'obviously', 'easily').")
    if re.search(r"\b(is|was|were|be|been)\s+\w+ed\b", text, flags=re.IGNORECASE):
        findings.append("Prefer active voice over passive construction.")
    if re.search(r"\]\((?!https?://|#|/)[^)]*\s+[^)]*\)", text):
        findings.append("Relative Markdown link contains spaces.")
    if "```\n" in text:
        findings.append("Fenced code block is missing an explicit language tag.")
    for sentence in re.split(r"[.!?]+", text):
        words = [w for w in sentence.strip().split() if w]
        if len(words) > 35:
            findings.append(f"Sentence exceeds 35 words ({len(words)} words); split for clarity.")
            break
    score = max(40, 100 - len(findings) * 15)
    return findings, score


@router.get("", response_model=list[StyleLintOut])
async def list_style_runs(db: AsyncSession = Depends(get_db)) -> list[StyleLintOut]:
    """List style-guide lint runs ordered newest first."""
    rows = (
        (await db.execute(select(StyleLintRun).order_by(StyleLintRun.checked_at.desc())))
        .scalars()
        .all()
    )
    return [StyleLintOut.model_validate(r) for r in rows]


@router.post("/check", response_model=StyleLintOut, status_code=status.HTTP_201_CREATED)
async def check_style(payload: StyleCheckIn, db: AsyncSession = Depends(get_db)) -> StyleLintOut:
    """Run deterministic editorial style linter on Markdown content."""
    findings, score = lint_markdown(payload.markdown_content)
    run = StyleLintRun(
        doc_path=payload.doc_path.strip(),
        issues_count=len(findings),
        score=score,
        findings=" | ".join(findings) if findings else "Clean: meets technical writing standard.",
        status="flagged" if findings else "passed",
    )
    db.add(run)
    await db.flush()
    await record_audit_event(
        db,
        actor="ai-tech-writer-linter",
        action="style_checked",
        entity_type="style_lint_run",
        entity_id=run.id,
        summary=f"Style checked {run.doc_path}: score={score}, issues={len(findings)}",
    )
    await db.commit()
    await db.refresh(run)
    return StyleLintOut.model_validate(run)

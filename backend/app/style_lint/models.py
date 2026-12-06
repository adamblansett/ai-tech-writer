import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class StyleLintRun(Base):
    """Documentation style-guide and Markdown quality lint result."""

    __tablename__ = "style_lint_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    doc_path: Mapped[str] = mapped_column(String(160), index=True)
    issues_count: Mapped[int] = mapped_column(Integer, default=0)
    score: Mapped[int] = mapped_column(Integer, default=100)
    findings: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="passed", index=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)

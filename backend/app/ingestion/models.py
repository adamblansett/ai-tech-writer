import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class DocSource(Base):
    """Registered OpenAPI spec, code changelog, or release note tracked for doc drift."""

    __tablename__ = "doc_sources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    source_name: Mapped[str] = mapped_column(String(120), index=True)
    source_type: Mapped[str] = mapped_column(String(32), index=True)
    version_tag: Mapped[str] = mapped_column(String(32))
    target_doc_path: Mapped[str] = mapped_column(String(160))
    excerpt: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="indexed", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)

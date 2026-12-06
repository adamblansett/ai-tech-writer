import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class DriftFinding(Base):
    """Detected synchronization drift between code/OpenAPI schemas and published docs."""

    __tablename__ = "drift_findings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    doc_path: Mapped[str] = mapped_column(String(160), index=True)
    endpoint_or_symbol: Mapped[str] = mapped_column(String(120))
    drift_type: Mapped[str] = mapped_column(String(48))
    severity: Mapped[str] = mapped_column(String(24), index=True)
    suggested_patch: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="open", index=True)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)

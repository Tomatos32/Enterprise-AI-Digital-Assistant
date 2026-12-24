"""Route Hard-Case Capture SQLAlchemy 2.0 ORM Model."""

from datetime import datetime
from typing import Optional
from sqlalchemy import DateTime, Float, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from backend.db.session import Base


class RouteHardCase(Base):
    """PII-redacted hard routing cases queued for offline distillation review.

    Intentionally omits ``user_id`` and avoids hard foreign keys on ``session_id``
    so ephemeral/test sessions never fail persistence.
    """

    __tablename__ = "route_hard_cases"
    __table_args__ = (
        Index("ix_route_hard_cases_status_created", "status", "created_at"),
        Index("ix_route_hard_cases_signal_created", "signal_type", "created_at"),
        Index("ix_route_hard_cases_session_msg", "session_id", "message_id"),
        {
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_unicode_ci",
            "mysql_engine": "InnoDB",
        },
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    message_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    query_redacted: Mapped[str] = mapped_column(Text, nullable=False)
    predicted_label: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    predicted_method: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    signal_type: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    labeled_label: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
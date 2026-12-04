"""SQLAlchemy Model for Human Feedback (RLHF / DPO)."""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.db.session import Base

if TYPE_CHECKING:
    from backend.models.chat import ChatSession


class FeedbackRecord(Base):
    """
    Records explicit user ratings (like=1, dislike=-1), user corrections,
    and runtime context snapshots for continuous DPO/RLHF alignment.
    """

    __tablename__ = "feedback_records"
    __table_args__ = (
        Index("ix_feedback_records_thread_created", "thread_id", "created_at"),
        Index("ix_feedback_records_score_created", "score", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[Optional[str]] = mapped_column(
        String(64),
        ForeignKey("chat_sessions.session_id", ondelete="SET NULL", name="fk_feedback_records_session_id"),
        index=True,
        nullable=True,
    )
    thread_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    message_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)  # 1 = like, -1 = dislike
    user_correction: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    context_snapshot: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    session: Mapped[Optional["ChatSession"]] = relationship("ChatSession", back_populates="feedback_records")

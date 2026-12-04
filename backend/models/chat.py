"""Chat Session and Message SQLAlchemy 2.0 ORM Models."""

from datetime import datetime
from typing import TYPE_CHECKING, List, Optional
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.db.session import Base

if TYPE_CHECKING:
    from backend.models.feedback import FeedbackRecord


class ChatSession(Base):
    """Chat Session ORM Model for managing user conversations."""

    __tablename__ = "chat_sessions"
    __table_args__ = (
        Index("ix_chat_sessions_user_deleted_updated", "user_id", "is_deleted", "updated_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False, default="u_ws_default")
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="新对话")
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )

    messages: Mapped[List["ChatMessage"]] = relationship(
        "ChatMessage",
        back_populates="session",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    feedback_records: Mapped[List["FeedbackRecord"]] = relationship(
        "FeedbackRecord",
        back_populates="session",
    )


class ChatMessage(Base):
    """Chat Message ORM Model for persisting user and assistant dialog turns."""

    __tablename__ = "chat_messages"
    __table_args__ = (
        Index("ix_chat_messages_session_created", "session_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("chat_sessions.session_id", ondelete="CASCADE", name="fk_chat_messages_session_id"),
        index=True,
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)  # 'user', 'assistant', 'system', 'tool'
    content: Mapped[str] = mapped_column(Text, nullable=False)
    sources: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # JSON-encoded reference metadata
    thought: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # Full reasoning thought trace
    duration_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)  # Thinking elapsed seconds
    thought_steps: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # JSON-encoded ThoughtLine steps list
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)

    session: Mapped["ChatSession"] = relationship("ChatSession", back_populates="messages")

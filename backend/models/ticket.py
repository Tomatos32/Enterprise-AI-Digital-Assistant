"""Ticket SQLAlchemy ORM Model."""

from datetime import datetime
from typing import Optional
from sqlalchemy import Boolean, String, Integer, Text, DateTime
from sqlalchemy.orm import Mapped, mapped_column
from backend.db.session import Base


class Ticket(Base):
    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True)
    ticket_id: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    ticket_type: Mapped[str] = mapped_column(String(50), default="GENERAL")
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    priority: Mapped[str] = mapped_column(String(20), default="P3")
    department: Mapped[str] = mapped_column(String(50), default="IT")
    status: Mapped[str] = mapped_column(String(30), default="OPEN")
    applicant_username: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    applicant_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    applicant_department: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    assignee_username: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    assignee_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    reviewer_username: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    reviewer_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    review_comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resolution_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    workflow_logs: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    response_sla: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    resolution_sla: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    action_taken: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=True
    )

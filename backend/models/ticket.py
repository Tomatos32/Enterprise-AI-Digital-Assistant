"""Ticket SQLAlchemy ORM Model."""

from datetime import datetime
from typing import TYPE_CHECKING, List, Optional
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.db.session import Base

if TYPE_CHECKING:
    from backend.models.approval import Approval
    from backend.models.purchase import Purchase
    from backend.models.user import User


class Ticket(Base):
    __tablename__ = "tickets"
    __table_args__ = (
        Index("ix_tickets_department_status", "department", "status"),
        Index("ix_tickets_applicant_status", "applicant_username", "status"),
        Index("ix_tickets_priority_status_created", "priority", "status", "created_at"),
        Index("ix_tickets_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True)
    ticket_id: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    ticket_type: Mapped[str] = mapped_column(String(50), default="GENERAL")
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    priority: Mapped[str] = mapped_column(String(20), default="P3")
    department: Mapped[str] = mapped_column(String(50), default="IT")
    status: Mapped[str] = mapped_column(String(30), default="OPEN")
    applicant_employee_id: Mapped[Optional[str]] = mapped_column(
        String(50),
        ForeignKey("users.employee_id", ondelete="SET NULL", name="fk_tickets_applicant_employee_id"),
        index=True,
        nullable=True,
    )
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

    applicant: Mapped[Optional["User"]] = relationship("User", back_populates="tickets")
    purchases: Mapped[List["Purchase"]] = relationship("Purchase", back_populates="ticket")
    approvals: Mapped[List["Approval"]] = relationship("Approval", back_populates="ticket")

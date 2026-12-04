"""Approval SQLAlchemy ORM Model."""

from datetime import datetime
from typing import TYPE_CHECKING, Optional
from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.db.session import Base

if TYPE_CHECKING:
    from backend.models.purchase import Purchase
    from backend.models.ticket import Ticket


class Approval(Base):
    __tablename__ = "approvals"
    __table_args__ = (
        Index("ix_approvals_department_status", "department", "status"),
        Index("ix_approvals_applicant_status", "applicant_username", "status"),
        Index("ix_approvals_status_created_at", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True)
    approval_id: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    thread_id: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    purchase_id: Mapped[Optional[str]] = mapped_column(
        String(50),
        ForeignKey("purchases.purchase_id", ondelete="SET NULL", name="fk_approvals_purchase_id"),
        index=True,
        nullable=True,
    )
    ticket_id: Mapped[Optional[str]] = mapped_column(
        String(50),
        ForeignKey("tickets.ticket_id", ondelete="SET NULL", name="fk_approvals_ticket_id"),
        index=True,
        nullable=True,
    )
    item_name: Mapped[str] = mapped_column(String(100), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[float] = mapped_column(Float, nullable=False)
    total_price: Mapped[float] = mapped_column(Float, nullable=False)
    department: Mapped[str] = mapped_column(String(100), nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(50), default="PENDING", nullable=False)
    applicant_username: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    applicant_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    approver_username: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    approver_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    comment: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=True
    )

    purchase: Mapped[Optional["Purchase"]] = relationship("Purchase", back_populates="approvals")
    ticket: Mapped[Optional["Ticket"]] = relationship("Ticket", back_populates="approvals")

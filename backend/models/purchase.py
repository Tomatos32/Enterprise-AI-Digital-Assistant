"""Purchase SQLAlchemy ORM Model."""

from datetime import datetime
from typing import TYPE_CHECKING, List, Optional
from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.db.session import Base

if TYPE_CHECKING:
    from backend.models.approval import Approval
    from backend.models.inventory import Inventory
    from backend.models.ticket import Ticket


class Purchase(Base):
    __tablename__ = "purchases"
    __table_args__ = (
        Index("ix_purchases_department_status", "department", "approval_status"),
        Index("ix_purchases_applicant_status", "applicant_username", "approval_status"),
        Index("ix_purchases_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True)
    purchase_id: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    item_id: Mapped[Optional[str]] = mapped_column(
        String(50),
        ForeignKey("inventories.item_id", ondelete="SET NULL", name="fk_purchases_item_id"),
        index=True,
        nullable=True,
    )
    ticket_id: Mapped[Optional[str]] = mapped_column(
        String(50),
        ForeignKey("tickets.ticket_id", ondelete="SET NULL", name="fk_purchases_ticket_id"),
        index=True,
        nullable=True,
    )
    applicant_username: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    item_name: Mapped[str] = mapped_column(String(100), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[float] = mapped_column(Float, nullable=False)
    total_price: Mapped[float] = mapped_column(Float, nullable=False)
    department: Mapped[str] = mapped_column(String(100), nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    approval_status: Mapped[str] = mapped_column(String(50), nullable=False)
    approval_node: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    action_note: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    inventory: Mapped[Optional["Inventory"]] = relationship("Inventory", back_populates="purchases")
    ticket: Mapped[Optional["Ticket"]] = relationship("Ticket", back_populates="purchases")
    approvals: Mapped[List["Approval"]] = relationship("Approval", back_populates="purchase")

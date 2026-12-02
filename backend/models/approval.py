"""Approval SQLAlchemy ORM Model."""

from datetime import datetime
from typing import Optional
from sqlalchemy import String, Integer, Float, DateTime
from sqlalchemy.orm import Mapped, mapped_column
from backend.db.session import Base


class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True)
    approval_id: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    thread_id: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    purchase_id: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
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

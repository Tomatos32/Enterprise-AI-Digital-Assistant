"""User SQLAlchemy ORM Model."""

from typing import TYPE_CHECKING, List, Optional
from sqlalchemy import Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.db.session import Base

if TYPE_CHECKING:
    from backend.models.ticket import Ticket


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("ix_users_department_status", "department", "status"),
        Index("ix_users_email", "email"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True)
    employee_id: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    department: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(100), nullable=False)
    rank: Mapped[str] = mapped_column(String(20), nullable=False)
    email: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="Active")
    join_date: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    username: Mapped[Optional[str]] = mapped_column(String(64), unique=True, index=True, nullable=True)
    hashed_password: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    role: Mapped[Optional[str]] = mapped_column(String(30), default="employee", nullable=True)
    role_label: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    department_code: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)

    tickets: Mapped[List["Ticket"]] = relationship("Ticket", back_populates="applicant")

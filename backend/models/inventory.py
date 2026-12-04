"""Inventory SQLAlchemy ORM Model."""

from typing import TYPE_CHECKING, List
from sqlalchemy import Float, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.db.session import Base

if TYPE_CHECKING:
    from backend.models.purchase import Purchase


class Inventory(Base):
    __tablename__ = "inventories"
    __table_args__ = (
        Index("ix_inventories_department_status", "department", "status"),
        Index("ix_inventories_item_name_status", "item_name", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True)
    item_id: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    item_name: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    spec: Mapped[str] = mapped_column(String(200), nullable=False)
    unit_price: Mapped[float] = mapped_column(Float, nullable=False)
    stock: Mapped[int] = mapped_column(Integer, nullable=False)
    department: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(50), default="In Stock")

    purchases: Mapped[List["Purchase"]] = relationship("Purchase", back_populates="inventory")

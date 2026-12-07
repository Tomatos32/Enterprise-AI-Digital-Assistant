"""SQLAlchemy ORM Models for Persistent LangGraph State Checkpointing."""

from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Index, Integer, LargeBinary, String
from sqlalchemy.dialects.mysql import LONGBLOB
from sqlalchemy.orm import Mapped, mapped_column

from backend.db.session import Base


class LangGraphCheckpoint(Base):
    __tablename__ = "lg_checkpoints"
    __table_args__ = (
        Index("ix_lg_checkpoints_thread_ns", "thread_id", "checkpoint_ns"),
        Index("ix_lg_checkpoints_parent_id", "parent_checkpoint_id"),
    )

    thread_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    checkpoint_ns: Mapped[str] = mapped_column(String(128), primary_key=True, default="")
    checkpoint_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    parent_checkpoint_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    type: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    checkpoint: Mapped[bytes] = mapped_column(
        LargeBinary().with_variant(LONGBLOB(), "mysql"),
        nullable=False,
    )
    metadata_blob: Mapped[bytes] = mapped_column(
        "metadata",
        LargeBinary().with_variant(LONGBLOB(), "mysql"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)


class LangGraphCheckpointBlob(Base):
    __tablename__ = "lg_checkpoint_blobs"
    __table_args__ = (
        Index("ix_lg_checkpoint_blobs_thread_ns", "thread_id", "checkpoint_ns"),
    )

    thread_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    checkpoint_ns: Mapped[str] = mapped_column(String(128), primary_key=True, default="")
    channel: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[str] = mapped_column(String(64), primary_key=True)
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    blob: Mapped[Optional[bytes]] = mapped_column(
        LargeBinary().with_variant(LONGBLOB(), "mysql"),
        nullable=True,
    )


class LangGraphCheckpointWrite(Base):
    __tablename__ = "lg_checkpoint_writes"
    __table_args__ = (
        Index("ix_lg_checkpoint_writes_thread_ns_ckpt", "thread_id", "checkpoint_ns", "checkpoint_id"),
    )

    thread_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    checkpoint_ns: Mapped[str] = mapped_column(String(128), primary_key=True, default="")
    checkpoint_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    idx: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    channel: Mapped[str] = mapped_column(String(64), nullable=False)
    type: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    blob: Mapped[bytes] = mapped_column(
        LargeBinary().with_variant(LONGBLOB(), "mysql"),
        nullable=False,
    )
    task_path: Mapped[str] = mapped_column(String(255), nullable=False, default="")

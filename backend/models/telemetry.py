"""Telemetry, Trace & Knowledge Task Ledger SQLAlchemy 2.0 ORM Models."""

from datetime import datetime
from typing import Optional
from sqlalchemy import Boolean, DateTime, Float, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from backend.db.session import Base


class TelemetryEvent(Base):
    """Persistent event log for metrics, tool audits, cognitive stats, and faithfulness."""

    __tablename__ = "telemetry_events"
    __table_args__ = (
        Index("uq_telemetry_events_event_uid", "event_uid", unique=True),
        Index("ix_telemetry_events_cat_time", "category", "occurred_at"),
        Index("ix_telemetry_events_cat_name_time", "category", "name", "occurred_at"),
        Index("ix_telemetry_events_trace_id", "trace_id"),
        Index("ix_telemetry_events_session_id", "session_id"),
        Index("ix_telemetry_events_occurred_at", "occurred_at"),
        {
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_unicode_ci",
            "mysql_engine": "InnoDB",
        },
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_uid: Mapped[str] = mapped_column(String(64), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    trace_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    session_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    metric_value: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    latency_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    summary: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    payload_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="runtime")
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)


class TraceRecord(Base):
    """Persistent turn-level trace summary and post-stream faithfulness evaluation."""

    __tablename__ = "trace_records"
    __table_args__ = (
        Index("uq_trace_records_trace_id", "trace_id", unique=True),
        Index("ix_trace_records_occurred_at", "occurred_at"),
        Index("ix_trace_records_session_id", "session_id"),
        Index("ix_trace_records_intent_time", "intent", "occurred_at"),
        {
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_unicode_ci",
            "mysql_engine": "InnoDB",
        },
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    session_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    thread_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    message_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    intent: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    total_latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    top_rerank_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cached_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cache_hit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    node_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    faithfulness_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    faithfulness_alert: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="runtime")
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)


class KnowledgeTaskRecord(Base):
    """Persistent knowledge ingestion and synchronization task ledger."""

    __tablename__ = "knowledge_task_records"
    __table_args__ = (
        Index("uq_knowledge_task_records_task_id", "task_id", unique=True),
        Index("ix_knowledge_task_records_status_created", "status", "created_at"),
        Index("ix_knowledge_task_records_filename", "filename"),
        {
            "mysql_charset": "utf8mb4",
            "mysql_collate": "utf8mb4_unicode_ci",
            "mysql_engine": "InnoDB",
        },
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(String(128), nullable=False)
    task_type: Mapped[str] = mapped_column(String(32), nullable=False, default="upload")
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    filepath: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    category: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="sync")
    fallback_reason: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    uploader: Mapped[str] = mapped_column(String(64), nullable=False, default="admin")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    stage: Mapped[str] = mapped_column(String(32), nullable=False, default="QUEUED")
    stage_label: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    progress_current: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    message: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    result_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    failed_stage: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow
    )

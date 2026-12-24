"""Add telemetry_events, trace_records, and knowledge_task_records persistence tables.

Revision ID: 20261223_0004
Revises: 20261206_0003
Create Date: 2026-12-23 15:45:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "20261223_0004"
down_revision: Union[str, Sequence[str], None] = "20261206_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create telemetry_events, trace_records, and knowledge_task_records tables."""
    op.create_table(
        "telemetry_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event_uid", sa.String(length=64), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=True),
        sa.Column("trace_id", sa.String(length=64), nullable=True),
        sa.Column("session_id", sa.String(length=64), nullable=True),
        sa.Column("metric_value", sa.Float(), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("summary", sa.String(length=255), nullable=True),
        sa.Column("payload_json", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False, server_default="runtime"),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
        mysql_engine="InnoDB",
    )
    op.create_index("uq_telemetry_events_event_uid", "telemetry_events", ["event_uid"], unique=True)
    op.create_index("ix_telemetry_events_cat_time", "telemetry_events", ["category", "occurred_at"], unique=False)
    op.create_index(
        "ix_telemetry_events_cat_name_time",
        "telemetry_events",
        ["category", "name", "occurred_at"],
        unique=False,
    )
    op.create_index("ix_telemetry_events_trace_id", "telemetry_events", ["trace_id"], unique=False)
    op.create_index("ix_telemetry_events_session_id", "telemetry_events", ["session_id"], unique=False)
    op.create_index("ix_telemetry_events_occurred_at", "telemetry_events", ["occurred_at"], unique=False)

    op.create_table(
        "trace_records",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.Column("session_id", sa.String(length=64), nullable=True),
        sa.Column("thread_id", sa.String(length=128), nullable=True),
        sa.Column("message_id", sa.String(length=64), nullable=True),
        sa.Column("intent", sa.String(length=32), nullable=True),
        sa.Column("total_latency_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("top_rerank_score", sa.Float(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cached_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cache_hit", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("node_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("faithfulness_score", sa.Float(), nullable=True),
        sa.Column("faithfulness_alert", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("source", sa.String(length=32), nullable=False, server_default="runtime"),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
        mysql_engine="InnoDB",
    )
    op.create_index("uq_trace_records_trace_id", "trace_records", ["trace_id"], unique=True)
    op.create_index("ix_trace_records_occurred_at", "trace_records", ["occurred_at"], unique=False)
    op.create_index("ix_trace_records_session_id", "trace_records", ["session_id"], unique=False)
    op.create_index("ix_trace_records_intent_time", "trace_records", ["intent", "occurred_at"], unique=False)

    op.create_table(
        "knowledge_task_records",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("task_id", sa.String(length=128), nullable=False),
        sa.Column("task_type", sa.String(length=32), nullable=False, server_default="upload"),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("filepath", sa.String(length=512), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("category", sa.String(length=64), nullable=True),
        sa.Column("execution_mode", sa.String(length=32), nullable=False, server_default="sync"),
        sa.Column("fallback_reason", sa.String(length=512), nullable=True),
        sa.Column("uploader", sa.String(length=64), nullable=False, server_default="admin"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="PENDING"),
        sa.Column("stage", sa.String(length=32), nullable=False, server_default="QUEUED"),
        sa.Column("stage_label", sa.String(length=128), nullable=True),
        sa.Column("progress_current", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("message", sa.String(length=512), nullable=True),
        sa.Column("result_json", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("failed_stage", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
        mysql_engine="InnoDB",
    )
    op.create_index("uq_knowledge_task_records_task_id", "knowledge_task_records", ["task_id"], unique=True)
    op.create_index(
        "ix_knowledge_task_records_status_created",
        "knowledge_task_records",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index("ix_knowledge_task_records_filename", "knowledge_task_records", ["filename"], unique=False)


def downgrade() -> None:
    """Drop telemetry_events, trace_records, and knowledge_task_records tables."""
    op.drop_index("ix_knowledge_task_records_filename", table_name="knowledge_task_records")
    op.drop_index("ix_knowledge_task_records_status_created", table_name="knowledge_task_records")
    op.drop_index("uq_knowledge_task_records_task_id", table_name="knowledge_task_records")
    op.drop_table("knowledge_task_records")

    op.drop_index("ix_trace_records_intent_time", table_name="trace_records")
    op.drop_index("ix_trace_records_session_id", table_name="trace_records")
    op.drop_index("ix_trace_records_occurred_at", table_name="trace_records")
    op.drop_index("uq_trace_records_trace_id", table_name="trace_records")
    op.drop_table("trace_records")

    op.drop_index("ix_telemetry_events_occurred_at", table_name="telemetry_events")
    op.drop_index("ix_telemetry_events_session_id", table_name="telemetry_events")
    op.drop_index("ix_telemetry_events_trace_id", table_name="telemetry_events")
    op.drop_index("ix_telemetry_events_cat_name_time", table_name="telemetry_events")
    op.drop_index("ix_telemetry_events_cat_time", table_name="telemetry_events")
    op.drop_index("uq_telemetry_events_event_uid", table_name="telemetry_events")
    op.drop_table("telemetry_events")

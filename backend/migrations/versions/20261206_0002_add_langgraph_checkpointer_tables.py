"""Add LangGraph persistent checkpointer tables (lg_checkpoints, lg_checkpoint_blobs, lg_checkpoint_writes).

Revision ID: 20261206_0002
Revises: 20261203_0001
Create Date: 2026-12-06 07:30:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


# revision identifiers, used by Alembic.
revision: str = "20261206_0002"
down_revision: Union[str, Sequence[str], None] = "20261203_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the 3 LangGraph persistent checkpointer tables."""
    op.create_table(
        "lg_checkpoints",
        sa.Column("thread_id", sa.String(length=128), nullable=False),
        sa.Column("checkpoint_ns", sa.String(length=128), nullable=False),
        sa.Column("checkpoint_id", sa.String(length=64), nullable=False),
        sa.Column("parent_checkpoint_id", sa.String(length=64), nullable=True),
        sa.Column("type", sa.String(length=64), nullable=True),
        sa.Column(
            "checkpoint",
            sa.LargeBinary().with_variant(mysql.LONGBLOB(), "mysql"),
            nullable=False,
        ),
        sa.Column(
            "metadata",
            sa.LargeBinary().with_variant(mysql.LONGBLOB(), "mysql"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("thread_id", "checkpoint_ns", "checkpoint_id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(
        "ix_lg_checkpoints_thread_ns",
        "lg_checkpoints",
        ["thread_id", "checkpoint_ns"],
        unique=False,
    )
    op.create_index(
        "ix_lg_checkpoints_parent_id",
        "lg_checkpoints",
        ["parent_checkpoint_id"],
        unique=False,
    )

    op.create_table(
        "lg_checkpoint_blobs",
        sa.Column("thread_id", sa.String(length=128), nullable=False),
        sa.Column("checkpoint_ns", sa.String(length=128), nullable=False),
        sa.Column("channel", sa.String(length=64), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column("type", sa.String(length=64), nullable=False),
        sa.Column(
            "blob",
            sa.LargeBinary().with_variant(mysql.LONGBLOB(), "mysql"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("thread_id", "checkpoint_ns", "channel", "version"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(
        "ix_lg_checkpoint_blobs_thread_ns",
        "lg_checkpoint_blobs",
        ["thread_id", "checkpoint_ns"],
        unique=False,
    )

    op.create_table(
        "lg_checkpoint_writes",
        sa.Column("thread_id", sa.String(length=128), nullable=False),
        sa.Column("checkpoint_ns", sa.String(length=128), nullable=False),
        sa.Column("checkpoint_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("idx", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("channel", sa.String(length=64), nullable=False),
        sa.Column("type", sa.String(length=64), nullable=True),
        sa.Column(
            "blob",
            sa.LargeBinary().with_variant(mysql.LONGBLOB(), "mysql"),
            nullable=False,
        ),
        sa.Column("task_path", sa.String(length=255), nullable=False),
        sa.PrimaryKeyConstraint("thread_id", "checkpoint_ns", "checkpoint_id", "task_id", "idx"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(
        "ix_lg_checkpoint_writes_thread_ns_ckpt",
        "lg_checkpoint_writes",
        ["thread_id", "checkpoint_ns", "checkpoint_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop the 3 LangGraph persistent checkpointer tables."""
    op.drop_index("ix_lg_checkpoint_writes_thread_ns_ckpt", table_name="lg_checkpoint_writes")
    op.drop_table("lg_checkpoint_writes")
    op.drop_index("ix_lg_checkpoint_blobs_thread_ns", table_name="lg_checkpoint_blobs")
    op.drop_table("lg_checkpoint_blobs")
    op.drop_index("ix_lg_checkpoints_parent_id", table_name="lg_checkpoints")
    op.drop_index("ix_lg_checkpoints_thread_ns", table_name="lg_checkpoints")
    op.drop_table("lg_checkpoints")

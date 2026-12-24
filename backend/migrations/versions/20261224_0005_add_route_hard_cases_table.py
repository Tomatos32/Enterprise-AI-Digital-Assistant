"""Add route_hard_cases table for PII-redacted routing hard-case capture.

Revision ID: 20261224_0005
Revises: 20261223_0004
Create Date: 2026-12-24 09:00:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "20261224_0005"
down_revision: Union[str, Sequence[str], None] = "20261223_0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create route_hard_cases table and query indexes."""
    op.create_table(
        "route_hard_cases",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("session_id", sa.String(length=64), nullable=True),
        sa.Column("message_id", sa.String(length=64), nullable=True),
        sa.Column("query_redacted", sa.Text(), nullable=False),
        sa.Column("predicted_label", sa.String(length=120), nullable=True),
        sa.Column("predicted_method", sa.String(length=64), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("signal_type", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("labeled_label", sa.String(length=120), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.PrimaryKeyConstraint("id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(
        "ix_route_hard_cases_status_created",
        "route_hard_cases",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_route_hard_cases_signal_created",
        "route_hard_cases",
        ["signal_type", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_route_hard_cases_session_msg",
        "route_hard_cases",
        ["session_id", "message_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop route_hard_cases table and its indexes."""
    op.drop_index("ix_route_hard_cases_session_msg", table_name="route_hard_cases")
    op.drop_index("ix_route_hard_cases_signal_created", table_name="route_hard_cases")
    op.drop_index("ix_route_hard_cases_status_created", table_name="route_hard_cases")
    op.drop_table("route_hard_cases")
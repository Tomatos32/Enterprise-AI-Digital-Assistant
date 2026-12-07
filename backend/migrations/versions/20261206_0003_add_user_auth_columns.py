"""Add nullable user auth and RBAC columns to users table.

Revision ID: 20261206_0003
Revises: 20261206_0002
Create Date: 2026-12-06 17:40:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "20261206_0003"
down_revision: Union[str, Sequence[str], None] = "20261206_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add nullable auth/RBAC columns and unique username index to users."""
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("username", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("hashed_password", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("role", sa.String(length=30), nullable=True))
        batch_op.add_column(sa.Column("role_label", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("department_code", sa.String(length=50), nullable=True))
        batch_op.create_index(op.f("ix_users_username"), ["username"], unique=True)


def downgrade() -> None:
    """Drop auth/RBAC columns and username index from users."""
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_index(op.f("ix_users_username"))
        batch_op.drop_column("department_code")
        batch_op.drop_column("role_label")
        batch_op.drop_column("role")
        batch_op.drop_column("hashed_password")
        batch_op.drop_column("username")

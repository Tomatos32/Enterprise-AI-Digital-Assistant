"""Initial MySQL 8.4 baseline schema with 8 tables, FKs, and composite indexes.

Revision ID: 20261203_0001
Revises:
Create Date: 2026-12-03 15:50:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "20261203_0001"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create all 8 baseline tables in strict parent-to-child topological order."""
    # 1. Parent table: users
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("employee_id", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("department", sa.String(length=100), nullable=False),
        sa.Column("title", sa.String(length=100), nullable=False),
        sa.Column("rank", sa.String(length=20), nullable=False),
        sa.Column("email", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("join_date", sa.String(length=20), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(op.f("ix_users_id"), "users", ["id"], unique=False)
    op.create_index(op.f("ix_users_employee_id"), "users", ["employee_id"], unique=True)
    op.create_index(op.f("ix_users_name"), "users", ["name"], unique=False)
    op.create_index(op.f("ix_users_department"), "users", ["department"], unique=False)
    op.create_index("ix_users_department_status", "users", ["department", "status"], unique=False)
    op.create_index("ix_users_email", "users", ["email"], unique=False)

    # 2. Parent table: inventories
    op.create_table(
        "inventories",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("item_id", sa.String(length=50), nullable=False),
        sa.Column("item_name", sa.String(length=100), nullable=False),
        sa.Column("spec", sa.String(length=200), nullable=False),
        sa.Column("unit_price", sa.Float(), nullable=False),
        sa.Column("stock", sa.Integer(), nullable=False),
        sa.Column("department", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(op.f("ix_inventories_id"), "inventories", ["id"], unique=False)
    op.create_index(op.f("ix_inventories_item_id"), "inventories", ["item_id"], unique=True)
    op.create_index(op.f("ix_inventories_item_name"), "inventories", ["item_name"], unique=False)
    op.create_index(op.f("ix_inventories_department"), "inventories", ["department"], unique=False)
    op.create_index("ix_inventories_department_status", "inventories", ["department", "status"], unique=False)
    op.create_index("ix_inventories_item_name_status", "inventories", ["item_name", "status"], unique=False)

    # 3. Parent table: chat_sessions
    op.create_table(
        "chat_sessions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("session_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(op.f("ix_chat_sessions_id"), "chat_sessions", ["id"], unique=False)
    op.create_index(op.f("ix_chat_sessions_session_id"), "chat_sessions", ["session_id"], unique=True)
    op.create_index(op.f("ix_chat_sessions_user_id"), "chat_sessions", ["user_id"], unique=False)
    op.create_index(
        "ix_chat_sessions_user_deleted_updated",
        "chat_sessions",
        ["user_id", "is_deleted", "updated_at"],
        unique=False,
    )

    # 4. Child level 1: tickets -> users.employee_id
    op.create_table(
        "tickets",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("ticket_id", sa.String(length=50), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("ticket_type", sa.String(length=50), nullable=False),
        sa.Column("requires_approval", sa.Boolean(), nullable=False),
        sa.Column("priority", sa.String(length=20), nullable=False),
        sa.Column("department", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("applicant_employee_id", sa.String(length=50), nullable=True),
        sa.Column("applicant_username", sa.String(length=64), nullable=True),
        sa.Column("applicant_name", sa.String(length=100), nullable=True),
        sa.Column("applicant_department", sa.String(length=100), nullable=True),
        sa.Column("assignee_username", sa.String(length=64), nullable=True),
        sa.Column("assignee_name", sa.String(length=100), nullable=True),
        sa.Column("reviewer_username", sa.String(length=64), nullable=True),
        sa.Column("reviewer_name", sa.String(length=100), nullable=True),
        sa.Column("review_comment", sa.Text(), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("workflow_logs", sa.Text(), nullable=True),
        sa.Column("response_sla", sa.String(length=50), nullable=True),
        sa.Column("resolution_sla", sa.String(length=50), nullable=True),
        sa.Column("action_taken", sa.String(length=200), nullable=True),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("closed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["applicant_employee_id"],
            ["users.employee_id"],
            name="fk_tickets_applicant_employee_id",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(op.f("ix_tickets_id"), "tickets", ["id"], unique=False)
    op.create_index(op.f("ix_tickets_ticket_id"), "tickets", ["ticket_id"], unique=True)
    op.create_index(op.f("ix_tickets_applicant_employee_id"), "tickets", ["applicant_employee_id"], unique=False)
    op.create_index(op.f("ix_tickets_applicant_username"), "tickets", ["applicant_username"], unique=False)
    op.create_index("ix_tickets_department_status", "tickets", ["department", "status"], unique=False)
    op.create_index("ix_tickets_applicant_status", "tickets", ["applicant_username", "status"], unique=False)
    op.create_index(
        "ix_tickets_priority_status_created",
        "tickets",
        ["priority", "status", "created_at"],
        unique=False,
    )
    op.create_index("ix_tickets_created_at", "tickets", ["created_at"], unique=False)

    # 5. Child level 2: purchases -> inventories.item_id, tickets.ticket_id
    op.create_table(
        "purchases",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("purchase_id", sa.String(length=50), nullable=False),
        sa.Column("item_id", sa.String(length=50), nullable=True),
        sa.Column("ticket_id", sa.String(length=50), nullable=True),
        sa.Column("applicant_username", sa.String(length=64), nullable=True),
        sa.Column("item_name", sa.String(length=100), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Float(), nullable=False),
        sa.Column("total_price", sa.Float(), nullable=False),
        sa.Column("department", sa.String(length=100), nullable=False),
        sa.Column("reason", sa.String(length=200), nullable=True),
        sa.Column("approval_status", sa.String(length=50), nullable=False),
        sa.Column("approval_node", sa.String(length=100), nullable=True),
        sa.Column("action_note", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["inventories.item_id"],
            name="fk_purchases_item_id",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.ticket_id"],
            name="fk_purchases_ticket_id",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(op.f("ix_purchases_id"), "purchases", ["id"], unique=False)
    op.create_index(op.f("ix_purchases_purchase_id"), "purchases", ["purchase_id"], unique=True)
    op.create_index(op.f("ix_purchases_item_id"), "purchases", ["item_id"], unique=False)
    op.create_index(op.f("ix_purchases_ticket_id"), "purchases", ["ticket_id"], unique=False)
    op.create_index(op.f("ix_purchases_applicant_username"), "purchases", ["applicant_username"], unique=False)
    op.create_index("ix_purchases_department_status", "purchases", ["department", "approval_status"], unique=False)
    op.create_index(
        "ix_purchases_applicant_status",
        "purchases",
        ["applicant_username", "approval_status"],
        unique=False,
    )
    op.create_index("ix_purchases_created_at", "purchases", ["created_at"], unique=False)

    # 6. Child level 3: approvals -> purchases.purchase_id, tickets.ticket_id
    op.create_table(
        "approvals",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("approval_id", sa.String(length=50), nullable=False),
        sa.Column("thread_id", sa.String(length=100), nullable=False),
        sa.Column("purchase_id", sa.String(length=50), nullable=True),
        sa.Column("ticket_id", sa.String(length=50), nullable=True),
        sa.Column("item_name", sa.String(length=100), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Float(), nullable=False),
        sa.Column("total_price", sa.Float(), nullable=False),
        sa.Column("department", sa.String(length=100), nullable=False),
        sa.Column("reason", sa.String(length=200), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("applicant_username", sa.String(length=64), nullable=True),
        sa.Column("applicant_name", sa.String(length=100), nullable=True),
        sa.Column("approver_username", sa.String(length=64), nullable=True),
        sa.Column("approver_name", sa.String(length=100), nullable=True),
        sa.Column("comment", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["purchase_id"],
            ["purchases.purchase_id"],
            name="fk_approvals_purchase_id",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.ticket_id"],
            name="fk_approvals_ticket_id",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(op.f("ix_approvals_id"), "approvals", ["id"], unique=False)
    op.create_index(op.f("ix_approvals_approval_id"), "approvals", ["approval_id"], unique=True)
    op.create_index(op.f("ix_approvals_thread_id"), "approvals", ["thread_id"], unique=False)
    op.create_index(op.f("ix_approvals_purchase_id"), "approvals", ["purchase_id"], unique=False)
    op.create_index(op.f("ix_approvals_ticket_id"), "approvals", ["ticket_id"], unique=False)
    op.create_index(op.f("ix_approvals_applicant_username"), "approvals", ["applicant_username"], unique=False)
    op.create_index("ix_approvals_department_status", "approvals", ["department", "status"], unique=False)
    op.create_index("ix_approvals_applicant_status", "approvals", ["applicant_username", "status"], unique=False)
    op.create_index("ix_approvals_status_created_at", "approvals", ["status", "created_at"], unique=False)

    # 7. Child table: chat_messages -> chat_sessions.session_id (CASCADE)
    op.create_table(
        "chat_messages",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("session_id", sa.String(length=64), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("sources", sa.Text(), nullable=True),
        sa.Column("thought", sa.Text(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("thought_steps", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["chat_sessions.session_id"],
            name="fk_chat_messages_session_id",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(op.f("ix_chat_messages_id"), "chat_messages", ["id"], unique=False)
    op.create_index(op.f("ix_chat_messages_session_id"), "chat_messages", ["session_id"], unique=False)
    op.create_index("ix_chat_messages_session_created", "chat_messages", ["session_id", "created_at"], unique=False)

    # 8. Child table: feedback_records -> chat_sessions.session_id (SET NULL)
    op.create_table(
        "feedback_records",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("session_id", sa.String(length=64), nullable=True),
        sa.Column("thread_id", sa.String(length=128), nullable=False),
        sa.Column("message_id", sa.String(length=128), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("user_correction", sa.Text(), nullable=True),
        sa.Column("context_snapshot", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["chat_sessions.session_id"],
            name="fk_feedback_records_session_id",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_unicode_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(op.f("ix_feedback_records_session_id"), "feedback_records", ["session_id"], unique=False)
    op.create_index(op.f("ix_feedback_records_thread_id"), "feedback_records", ["thread_id"], unique=False)
    op.create_index(op.f("ix_feedback_records_message_id"), "feedback_records", ["message_id"], unique=False)
    op.create_index(
        "ix_feedback_records_thread_created",
        "feedback_records",
        ["thread_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_feedback_records_score_created",
        "feedback_records",
        ["score", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    """Drop all 8 baseline tables in strict reverse child-to-parent FK order."""
    op.drop_table("feedback_records")
    op.drop_table("chat_messages")
    op.drop_table("approvals")
    op.drop_table("purchases")
    op.drop_table("tickets")
    op.drop_table("chat_sessions")
    op.drop_table("inventories")
    op.drop_table("users")

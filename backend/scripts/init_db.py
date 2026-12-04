"""Idempotent MySQL 8.4 Database Bootstrap, Alembic Migration, Seed & 8-Table Verification CLI."""

from __future__ import annotations

import argparse
import logging
import re
import sys
import uuid
from pathlib import Path
from typing import Dict

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
import pymysql  # noqa: E402

from backend.core.config import settings  # noqa: E402
from backend.db.seed import seed_initial_data  # noqa: E402
from backend.db.session import SessionLocal, verify_mysql_connection  # noqa: E402
from backend.models.approval import Approval  # noqa: E402
from backend.models.chat import ChatMessage, ChatSession  # noqa: E402
from backend.models.feedback import FeedbackRecord  # noqa: E402
from backend.models.inventory import Inventory  # noqa: E402
from backend.models.purchase import Purchase  # noqa: E402
from backend.models.ticket import Ticket  # noqa: E402
from backend.models.user import User  # noqa: E402

logger = logging.getLogger("init_db")
_SAFE_DB_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")


def ensure_database_exists() -> None:
    """Creates the target MySQL database idempotently with utf8mb4_unicode_ci charset."""
    if settings.DATABASE_URL and settings.DATABASE_URL.startswith("sqlite"):
        logger.info("[init_db] Explicit SQLite DATABASE_URL detected; skipping MySQL CREATE DATABASE.")
        return

    db_name = settings.MYSQL_DB.strip()
    if not _SAFE_DB_NAME_RE.match(db_name):
        raise ValueError(f"Unsafe MySQL database identifier: {db_name!r}")

    conn = pymysql.connect(
        host=settings.MYSQL_SERVER,
        port=settings.MYSQL_PORT,
        user=settings.MYSQL_USER,
        password=settings.MYSQL_PASSWORD,
        charset="utf8mb4",
        connect_timeout=10,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        conn.commit()
        logger.info("[init_db] Ensured MySQL database '%s' (utf8mb4_unicode_ci).", db_name)
    finally:
        conn.close()


def run_alembic_upgrade(alembic_ini_path: Path | None = None) -> None:
    """Executes Alembic 'upgrade head' against the configured database."""
    ini_path = alembic_ini_path or (REPO_ROOT / "alembic.ini")
    cfg = Config(str(ini_path))
    command.upgrade(cfg, "head")
    logger.info("[init_db] Executed Alembic upgrade head via %s.", ini_path.name)


def verify_all_tables() -> Dict[str, int]:
    """Performs an end-to-end read/write/FK smoke check across all 8 ORM tables and cleans up."""
    suffix = uuid.uuid4().hex[:8]
    emp_id = f"SMK-EMP-{suffix}"
    item_id = f"SMK-ITM-{suffix}"
    session_id = f"SMK-SES-{suffix}"
    ticket_id = f"SMK-TCK-{suffix}"
    purchase_id = f"SMK-PO-{suffix}"
    approval_id = f"SMK-APR-{suffix}"
    thread_id = f"SMK-THR-{suffix}"
    message_id = f"SMK-MSG-{suffix}"

    with SessionLocal() as db:
        try:
            smoke_user = User(
                employee_id=emp_id,
                name="冒烟测试员工",
                department="IT运维部",
                title="测试工程师",
                rank="P5",
                email=f"smoke_{suffix}@company.com",
                status="Active",
            )
            smoke_item = Inventory(
                item_id=item_id,
                item_name="冒烟测试设备",
                spec="Verification Spec",
                unit_price=1999.0,
                stock=3,
                department="IT运维部",
                status="In Stock",
            )
            smoke_session = ChatSession(
                session_id=session_id,
                user_id="smoke_tester",
                title="MySQL 8.4 全表冒烟校验",
                is_deleted=False,
            )
            db.add_all([smoke_user, smoke_item, smoke_session])
            db.flush()

            smoke_ticket = Ticket(
                ticket_id=ticket_id,
                title="MySQL 8.4 冒烟工单",
                description="验证 tickets 外键与 utf8mb4 读写",
                ticket_type="GENERAL",
                requires_approval=False,
                priority="P3",
                department="IT",
                status="OPEN",
                applicant_employee_id=emp_id,
                applicant_username="smoke_tester",
                applicant_name="冒烟测试员工",
            )
            db.add(smoke_ticket)
            db.flush()

            smoke_purchase = Purchase(
                purchase_id=purchase_id,
                item_id=item_id,
                ticket_id=ticket_id,
                applicant_username="smoke_tester",
                item_name="冒烟测试设备",
                quantity=1,
                unit_price=1999.0,
                total_price=1999.0,
                department="IT运维部",
                reason="MySQL 8.4 冒烟验证",
                approval_status="AUTO_APPROVED",
            )
            db.add(smoke_purchase)
            db.flush()

            smoke_approval = Approval(
                approval_id=approval_id,
                thread_id=thread_id,
                purchase_id=purchase_id,
                ticket_id=ticket_id,
                item_name="冒烟测试设备",
                quantity=1,
                unit_price=1999.0,
                total_price=1999.0,
                department="IT运维部",
                reason="MySQL 8.4 冒烟验证",
                status="PENDING",
                applicant_username="smoke_tester",
            )
            smoke_message = ChatMessage(
                session_id=session_id,
                role="user",
                content="MySQL 8.4 中文 UTF-8 冒烟消息",
            )
            smoke_feedback = FeedbackRecord(
                session_id=session_id,
                thread_id=thread_id,
                message_id=message_id,
                score=1,
                user_correction="校验反馈外键",
                context_snapshot={"smoke": True},
            )
            db.add_all([smoke_approval, smoke_message, smoke_feedback])
            db.commit()
        except Exception:
            db.rollback()
            raise

    with SessionLocal() as db:
        try:
            loaded_approval = db.query(Approval).filter(Approval.approval_id == approval_id).first()
            loaded_purchase = db.query(Purchase).filter(Purchase.purchase_id == purchase_id).first()
            loaded_ticket = db.query(Ticket).filter(Ticket.ticket_id == ticket_id).first()
            loaded_session = db.query(ChatSession).filter(ChatSession.session_id == session_id).first()
            loaded_message = db.query(ChatMessage).filter(ChatMessage.session_id == session_id).first()
            loaded_feedback = db.query(FeedbackRecord).filter(FeedbackRecord.message_id == message_id).first()
            loaded_user = db.query(User).filter(User.employee_id == emp_id).first()
            loaded_item = db.query(Inventory).filter(Inventory.item_id == item_id).first()

            assert loaded_user is not None and loaded_user.name == "冒烟测试员工"
            assert loaded_item is not None and loaded_item.item_name == "冒烟测试设备"
            assert loaded_ticket is not None and loaded_ticket.applicant is not None
            assert loaded_purchase is not None and loaded_purchase.inventory is not None
            assert loaded_approval is not None and loaded_approval.purchase is not None
            assert loaded_session is not None and loaded_message is not None
            assert loaded_feedback is not None and loaded_feedback.session is not None

            counts: Dict[str, int] = {
                "users": db.query(User).count(),
                "inventories": db.query(Inventory).count(),
                "chat_sessions": db.query(ChatSession).count(),
                "tickets": db.query(Ticket).count(),
                "purchases": db.query(Purchase).count(),
                "approvals": db.query(Approval).count(),
                "chat_messages": db.query(ChatMessage).count(),
                "feedback_records": db.query(FeedbackRecord).count(),
            }
        finally:
            # Clean up synthetic smoke rows in reverse FK order
            db.query(FeedbackRecord).filter(FeedbackRecord.message_id == message_id).delete(synchronize_session=False)
            db.query(Approval).filter(Approval.approval_id == approval_id).delete(synchronize_session=False)
            db.query(Purchase).filter(Purchase.purchase_id == purchase_id).delete(synchronize_session=False)
            db.query(Ticket).filter(Ticket.ticket_id == ticket_id).delete(synchronize_session=False)
            db.query(ChatMessage).filter(ChatMessage.session_id == session_id).delete(synchronize_session=False)
            db.query(ChatSession).filter(ChatSession.session_id == session_id).delete(synchronize_session=False)
            db.query(Inventory).filter(Inventory.item_id == item_id).delete(synchronize_session=False)
            db.query(User).filter(User.employee_id == emp_id).delete(synchronize_session=False)
            db.commit()

    logger.info("[init_db] Verified read/write + FK relations across all 8 tables: %s", counts)
    return counts


def initialize_database(verify: bool = False) -> Dict[str, int]:
    """Runs idempotent DB creation, Alembic upgrade, connectivity verification, seeding, and optional smoke check."""
    ensure_database_exists()
    run_alembic_upgrade()
    verify_mysql_connection()
    logger.info("[init_db] Database connectivity verified (SELECT 1).")

    with SessionLocal() as db:
        inserted = seed_initial_data(db)
        logger.info("[init_db] Seed completed (inserted_rows=%d).", inserted)

    if verify:
        return verify_all_tables()
    return {}


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] [%(levelname)s] %(message)s")
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s"))
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    parser = argparse.ArgumentParser(description="Initialize and verify MySQL 8.4 database via Alembic.")
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Run end-to-end 8-table read/write smoke verification after seeding.",
    )
    args = parser.parse_args(argv)

    try:
        counts = initialize_database(verify=args.verify)
        if args.verify:
            logger.info("[init_db] Verification PASSED. Table snapshot during smoke: %s", counts)
        else:
            logger.info("[init_db] Initialization PASSED.")
        return 0
    except Exception as exc:
        logger.error("[init_db] Initialization FAILED: %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

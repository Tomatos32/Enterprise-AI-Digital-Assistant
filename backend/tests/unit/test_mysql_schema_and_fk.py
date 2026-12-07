"""Unit tests for 8-table MySQL 8.4 schema, FK semantics, composite indexes, and init_db CLI."""

from pathlib import Path
import pytest
from sqlalchemy import String, create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.models  # noqa: F401
from backend.db.session import Base
from backend.models.approval import Approval
from backend.models.chat import ChatMessage, ChatSession
from backend.models.feedback import FeedbackRecord
from backend.models.inventory import Inventory
from backend.models.purchase import Purchase
from backend.models.ticket import Ticket
from backend.models.user import User
from backend.scripts import init_db


def _create_fk_enforced_sqlite_session():
    """Creates an in-memory SQLite engine with PRAGMA foreign_keys=ON."""
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(eng, "connect")
    def _set_sqlite_pragma(dbapi_conn, _connection_record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=eng)
    return eng, sessionmaker(autocommit=False, autoflush=False, bind=eng)


def test_nullable_fk_backward_compatibility_and_set_null_behavior():
    """Verify standalone child inserts work with NULL FKs and parent deletes SET NULL safely."""
    eng, SessionFactory = _create_fk_enforced_sqlite_session()
    try:
        with SessionFactory() as db:
            # Standalone creation without parent links (caller-safe compatibility)
            standalone_approval = Approval(
                approval_id="APR-STANDALONE-1",
                thread_id="thr-1",
                item_name="MacBook Pro",
                quantity=1,
                unit_price=18000.0,
                total_price=18000.0,
                department="研发部",
                status="PENDING",
            )
            standalone_ticket = Ticket(
                ticket_id="TCK-STANDALONE-1",
                title="VPN 故障",
                description="无法登录公司内网",
                department="IT",
                status="OPEN",
            )
            standalone_feedback = FeedbackRecord(
                thread_id="thr-1",
                message_id="msg-standalone-1",
                score=1,
            )
            db.add_all([standalone_approval, standalone_ticket, standalone_feedback])
            db.commit()

            # Linked chain: User -> Ticket -> Purchase -> Approval, Inventory -> Purchase
            user = User(
                employee_id="EMP-FK-01",
                name="测试用户",
                department="研发部",
                title="工程师",
                rank="P6",
                email="fk01@company.com",
                status="Active",
            )
            item = Inventory(
                item_id="ITM-FK-01",
                item_name="测试主机",
                spec="32G",
                unit_price=6000.0,
                stock=5,
                department="IT运维部",
                status="In Stock",
            )
            db.add_all([user, item])
            db.flush()

            linked_ticket = Ticket(
                ticket_id="TCK-LINKED-01",
                title="申领设备",
                description="入职设备申领",
                department="IT",
                status="OPEN",
                applicant_employee_id="EMP-FK-01",
            )
            db.add(linked_ticket)
            db.flush()

            linked_purchase = Purchase(
                purchase_id="PO-LINKED-01",
                item_id="ITM-FK-01",
                ticket_id="TCK-LINKED-01",
                applicant_username="emp_fk",
                item_name="测试主机",
                quantity=1,
                unit_price=6000.0,
                total_price=6000.0,
                department="研发部",
                approval_status="PENDING_SUPERVISOR_APPROVAL",
            )
            db.add(linked_purchase)
            db.flush()

            linked_approval = Approval(
                approval_id="APR-LINKED-01",
                thread_id="thr-linked",
                purchase_id="PO-LINKED-01",
                ticket_id="TCK-LINKED-01",
                item_name="测试主机",
                quantity=1,
                unit_price=6000.0,
                total_price=6000.0,
                department="研发部",
                status="PENDING",
            )
            db.add(linked_approval)
            db.commit()

            # Deleting User should SET NULL on linked_ticket.applicant_employee_id
            db.delete(user)
            db.commit()
            db.refresh(linked_ticket)
            assert linked_ticket.applicant_employee_id is None

            # Deleting Purchase should SET NULL on linked_approval.purchase_id
            db.delete(linked_purchase)
            db.commit()
            db.refresh(linked_approval)
            assert linked_approval.purchase_id is None
            assert linked_approval.ticket_id == "TCK-LINKED-01"
    finally:
        eng.dispose()


def test_chat_message_fk_and_cascade_delete():
    """Verify ChatMessage enforces parent ChatSession FK and cascades on parent delete."""
    eng, SessionFactory = _create_fk_enforced_sqlite_session()
    try:
        with SessionFactory() as db:
            orphan_msg = ChatMessage(
                session_id="nonexistent_session",
                role="user",
                content="orphan",
            )
            db.add(orphan_msg)
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            sess = ChatSession(
                session_id="sess_cascade_01",
                user_id="employee",
                title="级联测试会话",
            )
            db.add(sess)
            db.flush()

            msg = ChatMessage(session_id="sess_cascade_01", role="user", content="你好")
            fb = FeedbackRecord(
                session_id="sess_cascade_01",
                thread_id="sess_cascade_01",
                message_id="msg-casc-1",
                score=1,
            )
            db.add_all([msg, fb])
            db.commit()

            db.delete(sess)
            db.commit()

            assert db.query(ChatMessage).filter(ChatMessage.session_id == "sess_cascade_01").count() == 0
            db.refresh(fb)
            assert fb.session_id is None
    finally:
        eng.dispose()


def test_innodb_utf8mb4_index_lengths_and_fk_column_compatibility():
    """Verify all composite indexes fit InnoDB utf8mb4 3072-byte limit and FK column types match."""
    for table in Base.metadata.tables.values():
        for idx in table.indexes:
            byte_budget = 0
            for col in idx.columns:
                if isinstance(col.type, String) and col.type.length:
                    byte_budget += col.type.length * 4
                else:
                    byte_budget += 8
            assert byte_budget <= 3072, f"Index {idx.name} on {table.name} exceeds 3072 bytes ({byte_budget})"

        for fk in table.foreign_keys:
            parent_col = fk.column
            child_col = fk.parent
            assert parent_col.unique or parent_col.primary_key
            if isinstance(parent_col.type, String) and isinstance(child_col.type, String):
                assert parent_col.type.length == child_col.type.length


def test_init_db_orchestration_with_isolated_sqlite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify init_db.initialize_database(verify=True) works end-to-end and fails non-zero on DB error."""
    db_file = tmp_path / "init_smoke.db"
    db_url = f"sqlite:///{db_file.as_posix()}"

    eng = create_engine(
        db_url,
        connect_args={"check_same_thread": False},
    )
    TestSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    monkeypatch.setattr(init_db.settings, "DATABASE_URL", db_url)
    monkeypatch.setattr(init_db, "SessionLocal", TestSessionLocal)

    def _upgrade_to_tmp():
        from alembic import command
        from alembic.config import Config

        repo_root = Path(__file__).resolve().parents[3]
        cfg = Config(str(repo_root / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", db_url)
        command.upgrade(cfg, "head")

    monkeypatch.setattr(init_db, "run_alembic_upgrade", _upgrade_to_tmp)
    monkeypatch.setattr(init_db, "verify_mysql_connection", lambda: None)

    try:
        counts = init_db.initialize_database(verify=True)
        assert counts["users"] >= 11  # 10 seeded + 1 smoke row during snapshot
        assert counts["inventories"] >= 6  # 5 seeded + 1 smoke row during snapshot

        # After verify_all_tables cleanup, only seeded rows remain
        with TestSessionLocal() as db:
            assert db.query(User).count() == 10
            assert db.query(Inventory).count() == 5
            assert db.query(Ticket).count() == 0
            assert db.query(Purchase).count() == 0
            assert db.query(Approval).count() == 0
            assert db.query(ChatSession).count() == 0
            assert db.query(ChatMessage).count() == 0
            assert db.query(FeedbackRecord).count() == 0
    finally:
        eng.dispose()


def test_init_db_fails_loudly_without_sqlite_fallback(monkeypatch: pytest.MonkeyPatch):
    """Verify init_db CLI exits non-zero if MySQL connection fails."""
    monkeypatch.setattr(
        init_db,
        "ensure_database_exists",
        lambda: (_ for _ in ()).throw(RuntimeError("MySQL connection refused")),
    )
    exit_code = init_db.main(["--verify"])
    assert exit_code == 1


def test_user_auth_columns_alembic_0003_and_idempotent_backfill(tmp_path: Path):
    """Verify Alembic 20261206_0003 upgrade/downgrade and idempotent backfill of legacy users."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect as sa_inspect, text
    from backend.db.seed import seed_demo_users

    db_file = tmp_path / "alembic_0003.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = Path(__file__).resolve().parents[3]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "20261206_0002")
    eng = create_engine(db_url, connect_args={"check_same_thread": False})
    try:
        # Insert a pre-0003 user row without auth columns
        with eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (employee_id, name, department, title, rank, email, status, join_date) "
                    "VALUES ('EMP-1001', '张伟', 'IT运维部', '资深运维工程师', 'P6', 'zhangwei@company.com', 'Active', '2022-03-15')"
                )
            )

        command.upgrade(cfg, "head")
        inspector = sa_inspect(eng)
        user_cols = {c["name"] for c in inspector.get_columns("users")}
        assert {"username", "hashed_password", "role", "role_label", "department_code"}.issubset(user_cols)
        user_indexes = {ix["name"]: ix for ix in inspector.get_indexes("users")}
        assert "ix_users_username" in user_indexes
        assert user_indexes["ix_users_username"]["unique"]

        Sess = sessionmaker(autocommit=False, autoflush=False, bind=eng)
        with Sess() as db:
            changed_first = seed_demo_users(db)
            assert changed_first == 10
            changed_second = seed_demo_users(db)
            assert changed_second == 0
            assert db.query(User).count() == 10
            emp_1001 = db.query(User).filter(User.employee_id == "EMP-1001").first()
            assert emp_1001 is not None and emp_1001.username == "mgr_it" and emp_1001.hashed_password
            emp_1003 = db.query(User).filter(User.employee_id == "EMP-1003").first()
            assert emp_1003 is not None and emp_1003.username is None

        command.downgrade(cfg, "20261206_0002")
        cols_after_down = {c["name"] for c in sa_inspect(eng).get_columns("users")}
        assert "username" not in cols_after_down
        command.upgrade(cfg, "head")
        cols_after_reup = {c["name"] for c in sa_inspect(eng).get_columns("users")}
        assert {"username", "hashed_password", "role", "role_label", "department_code"}.issubset(cols_after_reup)
    finally:
        eng.dispose()


"""SQLAlchemy 2.0 Database Session Manager."""

import logging
from typing import Dict, Optional, Tuple
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from backend.core.config import settings

logger = logging.getLogger(__name__)


# 1. Base Model Class
class Base(DeclarativeBase):
    pass


_SCHEMA_COLUMN_MIGRATIONS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    "tickets": (
        ("ticket_type", "VARCHAR(50) DEFAULT 'GENERAL'"),
        ("requires_approval", "BOOLEAN DEFAULT 0"),
        ("applicant_username", "VARCHAR(64)"),
        ("applicant_name", "VARCHAR(100)"),
        ("applicant_department", "VARCHAR(100)"),
        ("assignee_username", "VARCHAR(64)"),
        ("assignee_name", "VARCHAR(100)"),
        ("reviewer_username", "VARCHAR(64)"),
        ("reviewer_name", "VARCHAR(100)"),
        ("review_comment", "TEXT"),
        ("resolution_note", "TEXT"),
        ("workflow_logs", "TEXT"),
        ("approved_at", "DATETIME"),
        ("started_at", "DATETIME"),
        ("resolved_at", "DATETIME"),
        ("closed_at", "DATETIME"),
        ("updated_at", "DATETIME"),
    ),
    "approvals": (
        ("applicant_username", "VARCHAR(64)"),
        ("applicant_name", "VARCHAR(100)"),
        ("approver_username", "VARCHAR(64)"),
        ("approver_name", "VARCHAR(100)"),
        ("comment", "VARCHAR(500)"),
    ),
}


def ensure_schema_columns(target_engine: Optional[Engine | Connection] = None) -> None:
    """Idempotently adds newly introduced ORM columns to existing SQLite/MySQL tables."""
    raw_bind = target_engine or engine
    if raw_bind is None:
        return
    eng: Engine = raw_bind.engine if isinstance(raw_bind, Connection) else raw_bind

    inspector = inspect(eng)
    for table_name, columns in _SCHEMA_COLUMN_MIGRATIONS.items():
        if not inspector.has_table(table_name):
            continue
        existing_cols = {col["name"] for col in inspector.get_columns(table_name)}
        missing = [(col_name, col_ddl) for col_name, col_ddl in columns if col_name not in existing_cols]
        if not missing:
            continue
        with eng.begin() as conn:
            for col_name, col_ddl in missing:
                try:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}"))
                    logger.info("[Database] Migrated missing column %s.%s", table_name, col_name)
                except Exception as col_err:
                    err_msg = str(col_err).lower()
                    if "duplicate column" in err_msg or "already exists" in err_msg:
                        continue
                    logger.warning("[Database] Could not add column %s.%s: %s", table_name, col_name, col_err)


def _create_db_engine():
    uri = settings.SQLALCHEMY_DATABASE_URI
    if "sqlite" in uri:
        eng = create_engine(uri, connect_args={"check_same_thread": False})
        Base.metadata.create_all(bind=eng)
        ensure_schema_columns(eng)
        return eng

    # Try connecting to configured database
    try:
        eng = create_engine(
            uri,
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=20
        )
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        ensure_schema_columns(eng)
        return eng
    except Exception as e:
        if settings.ENVIRONMENT in ("development", "test"):
            logger.warning(
                f"[Database] Target database unreachable ({e}). "
                "Falling back to local SQLite demo database ('sqlite:///./enterprise_ai_demo.db')."
            )
            fallback_eng = create_engine(
                "sqlite:///./enterprise_ai_demo.db",
                connect_args={"check_same_thread": False}
            )
            Base.metadata.create_all(bind=fallback_eng)
            ensure_schema_columns(fallback_eng)
            try:
                from backend.db.seed import seed_initial_data
                with sessionmaker(bind=fallback_eng)() as s:
                    seed_initial_data(s)
            except Exception as seed_err:
                logger.warning(f"[Database] Seed warning: {seed_err}")
            return fallback_eng
        raise


engine = _create_db_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db():
    """
    Dependency generator for DB sessions.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_mysql_health() -> bool:
    """
    Checks database connectivity.
    """
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


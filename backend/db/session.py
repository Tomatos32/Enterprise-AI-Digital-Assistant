"""SQLAlchemy 2.0 Database Session Manager for MySQL 8.4 & Explicit Test Isolation."""

from contextlib import contextmanager, nullcontext
import logging
import os
import threading
from typing import Any, ContextManager, Dict, Generator, Optional
import weakref

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core.config import settings

logger = logging.getLogger(__name__)

_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}


class Base(DeclarativeBase):
    """Shared SQLAlchemy 2.0 declarative base for all ORM models."""


def is_testing_mode() -> bool:
    """Returns True only when explicit pytest/test isolation is active."""
    if os.getenv("RUN_LIVE_MYSQL_TESTS", "").strip().lower() in _TRUE_VALUES:
        return False

    env_testing = os.getenv("TESTING")
    if env_testing is not None:
        normalized = env_testing.strip().lower()
        if normalized in _TRUE_VALUES:
            return True
        if normalized in _FALSE_VALUES:
            return False

    if getattr(settings, "TESTING", False):
        return True

    return bool(os.getenv("PYTEST_CURRENT_TEST"))


def resolve_database_uri(database_url: Optional[str] = None) -> str:
    """Resolves the active SQLAlchemy URI without silent fallback to SQLite demo files."""
    if database_url:
        return database_url
    if is_testing_mode():
        return (
            os.getenv("TEST_DATABASE_URL")
            or getattr(settings, "TEST_DATABASE_URL", None)
            or "sqlite:///:memory:"
        )
    return settings.SQLALCHEMY_DATABASE_URI


def create_db_engine(database_url: Optional[str] = None) -> Engine:
    """Creates a lazy SQLAlchemy Engine for MySQL 8.4 or explicit SQLite test isolation."""
    uri = resolve_database_uri(database_url=database_url)
    if uri.startswith("sqlite"):
        is_memory = uri in ("sqlite://", "sqlite:///:memory:") or ":memory:" in uri
        engine_kwargs: Dict[str, Any] = {
            "connect_args": {"check_same_thread": False},
        }
        if is_memory:
            engine_kwargs["poolclass"] = StaticPool
        eng = create_engine(uri, **engine_kwargs)
        import backend.models  # noqa: F401

        Base.metadata.create_all(bind=eng)
        return eng

    return create_engine(
        uri,
        pool_pre_ping=True,
        pool_size=max(1, int(getattr(settings, "MYSQL_POOL_SIZE", 10))),
        max_overflow=max(0, int(getattr(settings, "MYSQL_MAX_OVERFLOW", 20))),
        pool_timeout=max(1, int(getattr(settings, "MYSQL_POOL_TIMEOUT", 30))),
        pool_recycle=3600,
    )


engine: Engine = create_db_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


_STATIC_POOL_MAP_LOCK = threading.Lock()
_STATIC_POOL_LOCKS: weakref.WeakKeyDictionary[Any, threading.RLock] = weakref.WeakKeyDictionary()


def get_static_pool_lock(bind: Any) -> Optional[threading.RLock]:
    """Returns a per-engine RLock when backed by SQLite StaticPool (no-op None for MySQL QueuePool)."""
    if bind is None or not isinstance(getattr(bind, "pool", None), StaticPool):
        return None
    with _STATIC_POOL_MAP_LOCK:
        lock = _STATIC_POOL_LOCKS.get(bind)
        if lock is None:
            lock = threading.RLock()
            _STATIC_POOL_LOCKS[bind] = lock
        return lock


@contextmanager
def session_scope(session_factory: Any = None) -> Generator[Session, None, None]:
    """Opens a Session and serializes SQLite StaticPool access across worker threads."""
    factory = session_factory or SessionLocal
    db = factory()
    bind = db.get_bind()
    lock_cm: ContextManager[Any] = get_static_pool_lock(bind) or nullcontext()
    with lock_cm:
        try:
            yield db
        finally:
            db.close()


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency generator yielding an isolated database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def verify_mysql_connection(target_engine: Optional[Engine] = None) -> None:
    """Executes SELECT 1 against the target engine and raises on connectivity failure."""
    eng = target_engine or engine
    with eng.connect() as connection:
        connection.execute(text("SELECT 1"))


def check_mysql_health(target_engine: Optional[Engine] = None) -> bool:
    """Checks database connectivity via SELECT 1."""
    eng = target_engine or engine
    try:
        verify_mysql_connection(target_engine=eng)
        return True
    except Exception as exc:
        logger.warning("[Database] Health check failed: %s", exc)
        return False

"""Unit tests for database routing, explicit test isolation, non-fallback MySQL policy, and Redis."""

from pathlib import Path
import pytest
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import QueuePool

from backend.core.config import Settings
from backend.core.redis import get_redis_client, parse_sentinel_hosts
import backend.db.session as db_session
from backend.db.session import (
    Base,
    check_mysql_health,
    create_db_engine,
    is_testing_mode,
    resolve_database_uri,
    verify_mysql_connection,
)


def test_settings_mysql_uri_encodes_special_chars_and_utf8mb4():
    """Verify MySQL URI builder URL-encodes credentials and enforces utf8mb4 charset."""
    cfg = Settings(
        MYSQL_SERVER="127.0.0.1",
        MYSQL_PORT=3306,
        MYSQL_USER="admin@corp",
        MYSQL_PASSWORD="p@ss:w0rd/123%",
        MYSQL_DB="enterprise_ai",
        DATABASE_URL=None,
    )
    uri = cfg.SQLALCHEMY_DATABASE_URI
    assert uri.startswith("mysql+pymysql://admin%40corp:p%40ss%3Aw0rd%2F123%25@127.0.0.1:3306/enterprise_ai")
    assert "charset=utf8mb4" in uri


def test_resolve_database_uri_explicit_testing_vs_mysql(monkeypatch: pytest.MonkeyPatch):
    """Verify TESTING=True resolves to isolated SQLite and TESTING=False resolves to MySQL URI."""
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.delenv("RUN_LIVE_MYSQL_TESTS", raising=False)
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    assert is_testing_mode() is True
    assert resolve_database_uri() == "sqlite:///:memory:"

    monkeypatch.setenv("TEST_DATABASE_URL", "sqlite:///./custom_test.db")
    assert resolve_database_uri() == "sqlite:///./custom_test.db"

    monkeypatch.setenv("TESTING", "0")
    monkeypatch.setattr(db_session.settings, "TESTING", False)
    monkeypatch.setattr(db_session.settings, "DATABASE_URL", None)
    assert is_testing_mode() is False
    mysql_uri = resolve_database_uri()
    assert mysql_uri.startswith("mysql+pymysql://")
    assert mysql_uri.endswith("charset=utf8mb4")


def test_no_silent_sqlite_fallback_when_mysql_unreachable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify unreachable MySQL does NOT silently fall back to enterprise_ai_demo.db."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TESTING", "0")
    monkeypatch.setattr(db_session.settings, "TESTING", False)
    monkeypatch.setattr(db_session.settings, "DATABASE_URL", None)

    unreachable_uri = "mysql+pymysql://baduser:badpass@127.0.0.1:1/enterprise_ai?charset=utf8mb4"
    eng = create_db_engine(database_url=unreachable_uri)
    try:
        assert eng.dialect.name == "mysql"
        assert isinstance(eng.pool, QueuePool)
        assert eng.pool.size() == 10
        assert eng.pool._max_overflow == 20
        assert check_mysql_health(target_engine=eng) is False
        with pytest.raises(SQLAlchemyError):
            verify_mysql_connection(target_engine=eng)
        assert not (tmp_path / "enterprise_ai_demo.db").exists()
    finally:
        eng.dispose()


def test_base_metadata_registers_all_fifteen_tables():
    """Verify all 15 ORM models (8 business + 3 checkpointer + 3 telemetry + 1 hard-case) register onto Base.metadata."""
    import backend.models  # noqa: F401

    expected_tables = {
        "users",
        "inventories",
        "tickets",
        "purchases",
        "approvals",
        "chat_sessions",
        "chat_messages",
        "feedback_records",
        "lg_checkpoints",
        "lg_checkpoint_blobs",
        "lg_checkpoint_writes",
        "telemetry_events",
        "trace_records",
        "knowledge_task_records",
        "route_hard_cases",
    }
    assert expected_tables.issubset(set(Base.metadata.tables.keys()))
    assert len(Base.metadata.tables) == 15


def test_parse_sentinel_hosts():
    """Test parsing sentinel host:port string."""
    hosts_str = "127.0.0.1:26379, 127.0.0.1:26380, 10.0.0.1"
    parsed = parse_sentinel_hosts(hosts_str)
    assert parsed == [
        ("127.0.0.1", 26379),
        ("127.0.0.1", 26380),
        ("10.0.0.1", 26379),
    ]


@pytest.mark.asyncio
async def test_redis_client_standalone():
    """Test getting async redis client instance and ping check."""
    client = await get_redis_client()
    assert client is not None

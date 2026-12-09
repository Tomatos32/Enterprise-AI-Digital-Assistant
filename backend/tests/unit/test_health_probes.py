"""Unit tests for Issue-0078 real DB/HTTP health probes and dynamic status aggregation."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import backend.adapters.factory as factory_module
from backend.adapters.mock_impl import MockERPAdapter, MockHRAdapter, MockOAAdapter
import backend.api.v1.health as health_api_module
import backend.db.session as db_session_module
from backend.main import app


class _DummyHttpClient:
    def __init__(self, handler: Any) -> None:
        self._handler = handler

    async def get(self, url: str, **kwargs: Any) -> Any:
        return self._handler(url, kwargs)


class _DummySyncClient:
    def __init__(self, handler: Any) -> None:
        self._handler = handler

    def __enter__(self) -> "_DummySyncClient":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def get(self, url: str, **kwargs: Any) -> Any:
        return self._handler(url, kwargs)


@pytest.mark.asyncio
async def test_mock_adapters_ping_probes_real_db_select_1_and_offloads_async(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mock HR/ERP/OA ping_sync and async ping execute SELECT 1 and degrade to DOWN on DB error."""
    db_file = tmp_path / "probe_test.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    LocalSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    monkeypatch.setattr(db_session_module, "SessionLocal", LocalSession)

    try:
        adapters: list[tuple[Any, str, str]] = [
            (MockHRAdapter(), "HR", "local://mock/hr"),
            (MockERPAdapter(), "ERP", "local://mock/erp"),
            (MockOAAdapter(), "OA", "local://mock/oa"),
        ]
        for adapter, expected_name, expected_endpoint in adapters:
            sync_res = adapter.ping_sync()
            assert sync_res.service_name == expected_name
            assert sync_res.adapter_type == "MOCK"
            assert sync_res.status == "UP"
            assert sync_res.endpoint == expected_endpoint
            assert sync_res.latency_ms >= 0.0
            assert "SELECT 1" in sync_res.message

            async_res = await adapter.ping()
            assert async_res.status == "UP"
            assert async_res.service_name == expected_name

        # Verify async ping offloads via asyncio.to_thread
        called_threads: list[Any] = []
        orig_to_thread = asyncio.to_thread

        async def _spy_to_thread(func: Any, *args: Any, **kwargs: Any) -> Any:
            called_threads.append(func)
            return await orig_to_thread(func, *args, **kwargs)

        monkeypatch.setattr("backend.adapters.mock_impl.asyncio.to_thread", _spy_to_thread)
        hr_async = await MockHRAdapter().ping()
        assert hr_async.status == "UP"
        assert len(called_threads) == 1

        # Simulate DB outage -> adapters MUST report DOWN, never fake UP
        def _broken_session() -> Any:
            raise RuntimeError("MySQL connection refused")

        monkeypatch.setattr(db_session_module, "SessionLocal", _broken_session)
        for adapter, expected_name, _ in adapters:
            down_sync = adapter.ping_sync()
            assert down_sync.service_name == expected_name
            assert down_sync.status == "DOWN"
            assert "MySQL connection refused" in down_sync.message

            down_async = await adapter.ping()
            assert down_async.status == "DOWN"
    finally:
        eng.dispose()


@pytest.mark.asyncio
async def test_factory_wecom_and_dify_not_configured_never_hardcodes_up_or_0_1ms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When WeCom/Dify are unconfigured, even USE_MOCK_SYSTEMS=True reports NOT_CONFIGURED and 0.0ms."""
    monkeypatch.setattr(factory_module.settings, "USE_MOCK_SYSTEMS", True)
    monkeypatch.setattr(factory_module.settings, "WECOM_WEBHOOK_URL", None)
    monkeypatch.setattr(factory_module.settings, "DIFY_API_BASE", None)
    monkeypatch.setattr(factory_module.settings, "DIFY_API_KEY", None)

    async_matrix = await factory_module.check_all_adapters_health()
    assert async_matrix["overall_status"] in ("HEALTHY", "DEGRADED")
    for key in ("wecom", "dify"):
        entry = async_matrix["integrations"][key]
        assert entry["status"] == "NOT_CONFIGURED"
        assert entry["latency_ms"] == 0.0

    sync_matrix = factory_module.check_all_adapters_health_sync()
    assert set(["hr", "erp", "oa", "wecom", "dify"]).issubset(sync_matrix["integrations"].keys())
    assert sync_matrix["integrations"]["wecom"]["status"] == "NOT_CONFIGURED"
    assert sync_matrix["integrations"]["wecom"]["latency_ms"] == 0.0
    assert sync_matrix["integrations"]["dify"]["status"] == "NOT_CONFIGURED"
    assert sync_matrix["integrations"]["dify"]["latency_ms"] == 0.0


@pytest.mark.asyncio
async def test_factory_configured_wecom_and_dify_http_probes_and_dynamic_overall_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Configured WeCom/Dify run real HTTP probes and degrade overall_status dynamically."""
    monkeypatch.setattr(factory_module.settings, "USE_MOCK_SYSTEMS", True)
    monkeypatch.setattr(
        factory_module.settings,
        "WECOM_WEBHOOK_URL",
        "https://qyapi.example.test/cgi-bin/webhook/send?key=abc",
    )
    monkeypatch.setattr(factory_module.settings, "DIFY_API_BASE", "https://dify.example.test/v1")
    monkeypatch.setattr(factory_module.settings, "DIFY_API_KEY", "app-secret-token")

    def _ok_handler(url: str, kwargs: dict[str, Any]) -> Any:
        resp = MagicMock()
        resp.status_code = 200
        return resp

    monkeypatch.setattr(
        factory_module,
        "get_async_http_client",
        lambda **kwargs: _DummyHttpClient(_ok_handler),
    )
    ok_matrix = await factory_module.check_all_adapters_health()
    assert ok_matrix["integrations"]["wecom"]["status"] == "UP"
    assert ok_matrix["integrations"]["dify"]["status"] == "UP"
    assert ok_matrix["overall_status"] == "HEALTHY"

    # Dify returns 401 -> DEGRADED propagates to overall_status
    def _dify_401_handler(url: str, kwargs: dict[str, Any]) -> Any:
        resp = MagicMock()
        resp.status_code = 401 if "dify.example.test" in url else 200
        return resp

    monkeypatch.setattr(
        factory_module,
        "get_async_http_client",
        lambda **kwargs: _DummyHttpClient(_dify_401_handler),
    )
    degraded_matrix = await factory_module.check_all_adapters_health()
    assert degraded_matrix["integrations"]["dify"]["status"] == "DEGRADED"
    assert degraded_matrix["overall_status"] == "DEGRADED"

    # Sync check: ConnectError on WeCom marks wecom=DOWN and overall_status=DEGRADED
    def _sync_fail_handler(url: str, kwargs: dict[str, Any]) -> Any:
        if "qyapi.example.test" in url:
            raise httpx.ConnectError("Connection refused")
        resp = MagicMock()
        resp.status_code = 200
        return resp

    monkeypatch.setattr(
        factory_module.httpx,
        "Client",
        lambda **kwargs: _DummySyncClient(_sync_fail_handler),
    )
    sync_degraded = factory_module.check_all_adapters_health_sync()
    assert sync_degraded["integrations"]["wecom"]["status"] == "DOWN"
    assert sync_degraded["overall_status"] == "DEGRADED"


def test_health_endpoints_return_timed_checks_celery_and_langfuse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """/api/v1/health and /api/v1/health/integrations expose real checks, Celery, and Langfuse probes."""
    client = TestClient(app)

    # 1. Redis offline -> DEGRADED + fast-circuited celery_worker=DOWN (0.0ms)
    async def _redis_down() -> bool:
        return False

    monkeypatch.setattr(health_api_module, "check_mysql_health", lambda: True)
    monkeypatch.setattr(health_api_module, "check_redis_health", _redis_down)
    monkeypatch.setattr(health_api_module, "check_qdrant_health", lambda: True)

    resp_down = client.get("/api/v1/health")
    assert resp_down.status_code == 200
    body_down = resp_down.json()
    assert body_down["status"] == "DEGRADED"
    assert body_down["services"]["mysql"] == "UP"
    assert body_down["services"]["redis"] == "DOWN"
    assert body_down["services"]["qdrant"] == "UP"
    assert body_down["services"]["celery_worker"] == "DOWN"
    assert body_down["checks"]["celery_worker"]["latency_ms"] == 0.0
    assert body_down["checks"]["celery_worker"]["workers"] == 0

    # 2. All core services UP + Celery inspect responds pong -> HEALTHY
    async def _redis_up() -> bool:
        return True

    monkeypatch.setattr(health_api_module, "check_redis_health", _redis_up)
    monkeypatch.setattr(
        health_api_module,
        "_inspect_celery_workers_sync",
        lambda timeout: {
            "status": "UP",
            "latency_ms": 12.5,
            "workers": 1,
            "message": "1 worker(s) responded",
        },
    )

    resp_up = client.get("/api/v1/health")
    assert resp_up.status_code == 200
    body_up = resp_up.json()
    assert body_up["status"] == "HEALTHY"
    assert body_up["services"]["celery_worker"] == "UP"
    assert body_up["checks"]["celery_worker"]["workers"] == 1
    assert isinstance(body_up["checks"]["mysql"]["latency_ms"], float)

    # 3. /api/v1/health/integrations includes dependencies + mocked Langfuse probe
    monkeypatch.setattr(health_api_module.settings, "LANGFUSE_ENABLED", True)
    monkeypatch.setattr(health_api_module.settings, "LANGFUSE_HOST", "http://langfuse.test:3000")
    monkeypatch.setattr(health_api_module.settings, "LANGFUSE_PUBLIC_KEY", "pk-lf-test")
    monkeypatch.setattr(health_api_module.settings, "LANGFUSE_SECRET_KEY", "sk-lf-test")

    def _langfuse_ok(url: str, kwargs: dict[str, Any]) -> Any:
        resp = MagicMock()
        resp.status_code = 200
        return resp

    monkeypatch.setattr(
        health_api_module,
        "get_async_http_client",
        lambda **kwargs: _DummyHttpClient(_langfuse_ok),
    )

    int_resp = client.get("/api/v1/health/integrations")
    assert int_resp.status_code == 200
    int_body = int_resp.json()
    assert "overall_status" in int_body
    assert "integrations" in int_body
    assert "dependencies" in int_body
    deps = int_body["dependencies"]
    assert set(["mysql", "redis", "qdrant", "celery_worker", "langfuse"]).issubset(deps.keys())
    assert deps["langfuse"]["status"] == "UP"
    assert deps["celery_worker"]["status"] == "UP"

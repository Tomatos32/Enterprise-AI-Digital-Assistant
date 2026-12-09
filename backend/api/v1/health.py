"""Health Probe Endpoint with Real Physical Service Checks and External Integration Matrix."""

import asyncio
import time
from typing import Any, Awaitable, Callable, Dict, Tuple
from fastapi import APIRouter
from backend.core.config import settings
from backend.core.http_pool import get_async_http_client
from backend.core.redis import check_redis_health
from backend.db.session import check_mysql_health
from backend.rag.vector_store import acheck_qdrant_health, check_qdrant_health
from backend.adapters.factory import check_all_adapters_health

router = APIRouter()
_ORIG_HEALTH_CHECK_QDRANT = check_qdrant_health


def _probe_timeout() -> float:
    return max(0.2, float(getattr(settings, "HEALTH_PROBE_TIMEOUT", 2.0)))


async def _run_timed_bool_probe(
    probe_fn: Callable[[], Awaitable[bool]],
) -> Tuple[bool, Dict[str, Any]]:
    start_time = time.perf_counter()
    timeout = _probe_timeout()
    try:
        ok = bool(await asyncio.wait_for(probe_fn(), timeout=timeout))
    except Exception:
        ok = False
    latency_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
    return ok, {"status": "UP" if ok else "DOWN", "latency_ms": latency_ms}


def _inspect_celery_workers_sync(timeout: float) -> Dict[str, Any]:
    start_time = time.perf_counter()
    try:
        from backend.tasks.celery_app import celery_app

        inspector = celery_app.control.inspect(timeout=timeout)
        ping_resp = inspector.ping()
        latency_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        if isinstance(ping_resp, dict) and len(ping_resp) > 0:
            worker_count = len(ping_resp)
            return {
                "status": "UP",
                "latency_ms": latency_ms,
                "workers": worker_count,
                "message": f"{worker_count} worker(s) responded",
            }
        return {
            "status": "DOWN",
            "latency_ms": latency_ms,
            "workers": 0,
            "message": "No active Celery workers responded",
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        return {
            "status": "DOWN",
            "latency_ms": latency_ms,
            "workers": 0,
            "message": f"Celery inspect failed: {exc}",
        }


async def _probe_celery_worker(redis_ok: bool) -> Dict[str, Any]:
    if not redis_ok:
        return {
            "status": "DOWN",
            "latency_ms": 0.0,
            "workers": 0,
            "message": "Redis broker offline; Celery worker check skipped",
        }
    timeout = min(1.0, _probe_timeout())
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_inspect_celery_workers_sync, timeout),
            timeout=timeout + 0.5,
        )
    except Exception as exc:
        return {
            "status": "DOWN",
            "latency_ms": round(timeout * 1000.0, 2),
            "workers": 0,
            "message": f"Celery inspect timed out: {exc}",
        }


async def _probe_langfuse() -> Dict[str, Any]:
    if not getattr(settings, "LANGFUSE_ENABLED", True):
        return {
            "status": "NOT_CONFIGURED",
            "latency_ms": 0.0,
            "endpoint": None,
            "configured_keys": False,
            "message": "Langfuse tracing disabled",
        }

    host = (getattr(settings, "LANGFUSE_HOST", None) or "").strip().rstrip("/")
    has_keys = bool(
        (getattr(settings, "LANGFUSE_PUBLIC_KEY", None) or "").strip()
        and (getattr(settings, "LANGFUSE_SECRET_KEY", None) or "").strip()
    )
    if not host:
        return {
            "status": "NOT_CONFIGURED",
            "latency_ms": 0.0,
            "endpoint": None,
            "configured_keys": has_keys,
            "message": "Langfuse host not configured",
        }

    endpoint = f"{host}/api/public/health"
    timeout = _probe_timeout()
    start_time = time.perf_counter()
    try:
        client = get_async_http_client(trust_env=False, timeout=timeout)
        resp = await client.get(endpoint, timeout=timeout)
        latency_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        if resp.status_code < 500:
            msg = (
                f"HTTP {resp.status_code}"
                if has_keys
                else f"HTTP {resp.status_code} (API keys not configured)"
            )
            return {
                "status": "UP",
                "latency_ms": latency_ms,
                "endpoint": endpoint,
                "configured_keys": has_keys,
                "message": msg,
            }
        return {
            "status": "DOWN",
            "latency_ms": latency_ms,
            "endpoint": endpoint,
            "configured_keys": has_keys,
            "message": f"HTTP {resp.status_code}",
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        if not has_keys:
            return {
                "status": "NOT_CONFIGURED",
                "latency_ms": latency_ms,
                "endpoint": endpoint,
                "configured_keys": False,
                "message": "Langfuse API keys not configured and host unreachable",
            }
        return {
            "status": "DOWN",
            "latency_ms": latency_ms,
            "endpoint": endpoint,
            "configured_keys": True,
            "message": f"Connection failure: {exc}",
        }


async def _collect_dependency_checks(include_langfuse: bool = False) -> Tuple[bool, bool, bool, Dict[str, Any]]:
    mysql_task = _run_timed_bool_probe(lambda: asyncio.to_thread(check_mysql_health))
    redis_task = _run_timed_bool_probe(check_redis_health)
    qdrant_fn = (
        acheck_qdrant_health
        if check_qdrant_health is _ORIG_HEALTH_CHECK_QDRANT
        else (lambda: asyncio.to_thread(check_qdrant_health))
    )
    qdrant_task = _run_timed_bool_probe(qdrant_fn)

    (mysql_ok, mysql_chk), (redis_ok, redis_chk), (qdrant_ok, qdrant_chk) = await asyncio.gather(
        mysql_task,
        redis_task,
        qdrant_task,
    )

    if include_langfuse:
        celery_chk, langfuse_chk = await asyncio.gather(
            _probe_celery_worker(redis_ok),
            _probe_langfuse(),
        )
        checks = {
            "mysql": mysql_chk,
            "redis": redis_chk,
            "qdrant": qdrant_chk,
            "celery_worker": celery_chk,
            "langfuse": langfuse_chk,
        }
    else:
        celery_chk = await _probe_celery_worker(redis_ok)
        checks = {
            "mysql": mysql_chk,
            "redis": redis_chk,
            "qdrant": qdrant_chk,
            "celery_worker": celery_chk,
        }

    return mysql_ok, redis_ok, qdrant_ok, checks


@router.get("/health")
async def health_check():
    """
    Liveness and Readiness probe endpoint inspecting MySQL, Redis, Qdrant, and Celery worker connectivity.
    """
    mysql_ok, redis_ok, qdrant_ok, checks = await _collect_dependency_checks(include_langfuse=False)

    all_healthy = mysql_ok and redis_ok and qdrant_ok
    status_str = "HEALTHY" if all_healthy else "DEGRADED"

    return {
        "status": status_str,
        "version": settings.VERSION,
        "services": {
            "mysql": checks["mysql"]["status"],
            "redis": checks["redis"]["status"],
            "qdrant": checks["qdrant"]["status"],
            "celery_worker": checks["celery_worker"]["status"],
        },
        "checks": checks,
    }


@router.get("/health/integrations")
async def health_integrations_check():
    """
    Dynamic Integration Probe inspecting connectivity and latency of external enterprise systems
    (HR OpenAPI, ERP MM/OData, OA/Jira, WeCom Webhook, Dify Workflows) and core dependencies.
    """
    adapters_result, (_, _, _, dependency_checks) = await asyncio.gather(
        check_all_adapters_health(),
        _collect_dependency_checks(include_langfuse=True),
    )
    return {
        **adapters_result,
        "dependencies": dependency_checks,
    }

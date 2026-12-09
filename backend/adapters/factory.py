"""Factory Pattern for Dynamic Assembly of Enterprise Adapters."""

import asyncio
import time
from typing import Any, Dict, Optional
import httpx

from backend.core.config import settings
from backend.core.http_pool import get_async_http_client
from backend.adapters.base import (
    BaseHRAdapter,
    BaseERPAdapter,
    BaseOAAdapter,
    AdapterHealthStatus,
)
from backend.adapters.mock_impl import (
    MockHRAdapter,
    MockERPAdapter,
    MockOAAdapter,
)
from backend.adapters.production_impl import (
    ProductionHRAdapter,
    ProductionERPAdapter,
    ProductionOAAdapter,
)

# Global adapter singletons
_hr_adapter: Optional[BaseHRAdapter] = None
_erp_adapter: Optional[BaseERPAdapter] = None
_oa_adapter: Optional[BaseOAAdapter] = None


def get_hr_adapter(force_mock: Optional[bool] = None) -> BaseHRAdapter:
    """
    Returns the appropriate HR adapter based on system configuration.
    If settings.USE_MOCK_SYSTEMS is True, returns MockHRAdapter; otherwise ProductionHRAdapter.
    """
    global _hr_adapter
    use_mock = settings.USE_MOCK_SYSTEMS if force_mock is None else force_mock
    if use_mock:
        return MockHRAdapter()
    if _hr_adapter is None:
        _hr_adapter = ProductionHRAdapter()
    return _hr_adapter


def get_erp_adapter(force_mock: Optional[bool] = None) -> BaseERPAdapter:
    """
    Returns the appropriate ERP adapter based on system configuration.
    """
    global _erp_adapter
    use_mock = settings.USE_MOCK_SYSTEMS if force_mock is None else force_mock
    if use_mock:
        return MockERPAdapter()
    if _erp_adapter is None:
        _erp_adapter = ProductionERPAdapter()
    return _erp_adapter


def get_oa_adapter(force_mock: Optional[bool] = None) -> BaseOAAdapter:
    """
    Returns the appropriate OA adapter based on system configuration.
    """
    global _oa_adapter
    use_mock = settings.USE_MOCK_SYSTEMS if force_mock is None else force_mock
    if use_mock:
        return MockOAAdapter()
    if _oa_adapter is None:
        _oa_adapter = ProductionOAAdapter()
    return _oa_adapter


def _adapter_mode_label() -> str:
    return "MOCK" if settings.USE_MOCK_SYSTEMS else "PRODUCTION"


def _not_configured_status(
    service_name: str,
    message: str,
    endpoint: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "service_name": service_name,
        "adapter_type": _adapter_mode_label(),
        "status": "NOT_CONFIGURED",
        "latency_ms": 0.0,
        "endpoint": endpoint,
        "message": message,
    }


def _classify_http_status(status_code: int, auth_fail_degraded: bool) -> str:
    if auth_fail_degraded and status_code in (401, 403):
        return "DEGRADED"
    return "UP" if status_code < 500 else "DOWN"


async def _probe_http_endpoint(
    service_name: str,
    endpoint: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    auth_fail_degraded: bool = False,
) -> Dict[str, Any]:
    timeout = max(0.2, float(getattr(settings, "HEALTH_PROBE_TIMEOUT", 2.0)))
    start_time = time.perf_counter()
    try:
        client = get_async_http_client(trust_env=False, timeout=timeout)
        resp = await client.get(endpoint, headers=headers or {}, timeout=timeout)
        latency_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        return {
            "service_name": service_name,
            "adapter_type": _adapter_mode_label(),
            "status": _classify_http_status(resp.status_code, auth_fail_degraded),
            "latency_ms": latency_ms,
            "endpoint": endpoint,
            "message": f"HTTP {resp.status_code}",
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        return {
            "service_name": service_name,
            "adapter_type": _adapter_mode_label(),
            "status": "DOWN",
            "latency_ms": latency_ms,
            "endpoint": endpoint,
            "message": f"Connection failure: {exc}",
        }


def _probe_http_endpoint_sync(
    service_name: str,
    endpoint: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    auth_fail_degraded: bool = False,
) -> Dict[str, Any]:
    timeout = max(0.2, float(getattr(settings, "HEALTH_PROBE_TIMEOUT", 2.0)))
    start_time = time.perf_counter()
    try:
        with httpx.Client(trust_env=False, timeout=timeout) as client:
            resp = client.get(endpoint, headers=headers or {})
        latency_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        return {
            "service_name": service_name,
            "adapter_type": _adapter_mode_label(),
            "status": _classify_http_status(resp.status_code, auth_fail_degraded),
            "latency_ms": latency_ms,
            "endpoint": endpoint,
            "message": f"HTTP {resp.status_code}",
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        return {
            "service_name": service_name,
            "adapter_type": _adapter_mode_label(),
            "status": "DOWN",
            "latency_ms": latency_ms,
            "endpoint": endpoint,
            "message": f"Connection failure: {exc}",
        }


async def _probe_wecom_async() -> Dict[str, Any]:
    wecom_url = (getattr(settings, "WECOM_WEBHOOK_URL", None) or "").strip()
    if not wecom_url:
        return _not_configured_status("WeCom", "WeCom webhook URL not configured")
    return await _probe_http_endpoint("WeCom", wecom_url)


def _probe_wecom_sync() -> Dict[str, Any]:
    wecom_url = (getattr(settings, "WECOM_WEBHOOK_URL", None) or "").strip()
    if not wecom_url:
        return _not_configured_status("WeCom", "WeCom webhook URL not configured")
    return _probe_http_endpoint_sync("WeCom", wecom_url)


async def _probe_dify_async() -> Dict[str, Any]:
    dify_base = (getattr(settings, "DIFY_API_BASE", None) or "").strip().rstrip("/")
    dify_key = (getattr(settings, "DIFY_API_KEY", None) or "").strip()
    if not dify_base or not dify_key:
        return _not_configured_status(
            "Dify",
            "Dify API base URL or API key not configured",
            endpoint=dify_base or None,
        )
    return await _probe_http_endpoint(
        "Dify",
        f"{dify_base}/parameters",
        headers={"Authorization": f"Bearer {dify_key}"},
        auth_fail_degraded=True,
    )


def _probe_dify_sync() -> Dict[str, Any]:
    dify_base = (getattr(settings, "DIFY_API_BASE", None) or "").strip().rstrip("/")
    dify_key = (getattr(settings, "DIFY_API_KEY", None) or "").strip()
    if not dify_base or not dify_key:
        return _not_configured_status(
            "Dify",
            "Dify API base URL or API key not configured",
            endpoint=dify_base or None,
        )
    return _probe_http_endpoint_sync(
        "Dify",
        f"{dify_base}/parameters",
        headers={"Authorization": f"Bearer {dify_key}"},
        auth_fail_degraded=True,
    )


def _aggregate_overall_status(services_health: Dict[str, Dict[str, Any]]) -> str:
    for entry in services_health.values():
        if entry.get("status") in ("DOWN", "DEGRADED"):
            return "DEGRADED"
    return "HEALTHY"


async def check_all_adapters_health() -> Dict[str, Any]:
    """
    Asynchronously ping all enterprise integration endpoints (HR, ERP, OA, WeCom, Dify)
    and return an aggregated integration health matrix.
    """
    hr_adapter = get_hr_adapter()
    erp_adapter = get_erp_adapter()
    oa_adapter = get_oa_adapter()

    hr_res, erp_res, oa_res, wecom_res, dify_res = await asyncio.gather(
        hr_adapter.ping(),
        erp_adapter.ping(),
        oa_adapter.ping(),
        _probe_wecom_async(),
        _probe_dify_async(),
    )

    core_results: tuple[AdapterHealthStatus, ...] = (hr_res, erp_res, oa_res)
    services_health: Dict[str, Dict[str, Any]] = {
        res.service_name.lower(): res.model_dump() for res in core_results
    }
    services_health["wecom"] = wecom_res
    services_health["dify"] = dify_res

    return {
        "overall_status": _aggregate_overall_status(services_health),
        "use_mock_systems": settings.USE_MOCK_SYSTEMS,
        "integrations": services_health,
    }


def check_all_adapters_health_sync() -> Dict[str, Any]:
    """
    Synchronous probe for CLI or synchronous diagnostics across HR, ERP, OA, WeCom, and Dify.
    """
    hr_res = get_hr_adapter().ping_sync()
    erp_res = get_erp_adapter().ping_sync()
    oa_res = get_oa_adapter().ping_sync()

    services_health: Dict[str, Dict[str, Any]] = {
        "hr": hr_res.model_dump(),
        "erp": erp_res.model_dump(),
        "oa": oa_res.model_dump(),
        "wecom": _probe_wecom_sync(),
        "dify": _probe_dify_sync(),
    }
    return {
        "overall_status": _aggregate_overall_status(services_health),
        "use_mock_systems": settings.USE_MOCK_SYSTEMS,
        "integrations": services_health,
    }

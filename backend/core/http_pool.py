"""Event-Loop-Safe Pooled Async HTTP Client Manager.

Provides loop-scoped pooled `httpx.AsyncClient` instances with `trust_env=False`
by default for local/direct connections, WeakKeyDictionary loop cleanup across
async tests, and `close_if_not_pooled()` compatibility for test mock clients.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
import logging
import threading
from typing import Any, Dict, Optional, Tuple, Union
import weakref

import httpx

from backend.core.config import settings

logger = logging.getLogger(__name__)

_POOL_LOCK = threading.RLock()
_LOOP_POOLS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, Dict[Tuple[Any, ...], httpx.AsyncClient]
] = weakref.WeakKeyDictionary()
_POOLED_CLIENTS: weakref.WeakSet[httpx.AsyncClient] = weakref.WeakSet()


def _normalize_timeout(timeout: Optional[Union[httpx.Timeout, float]]) -> httpx.Timeout:
    if isinstance(timeout, httpx.Timeout):
        return timeout
    t = max(0.2, float(timeout if timeout is not None else 30.0))
    return httpx.Timeout(
        connect=min(5.0, t),
        read=t,
        write=min(10.0, t),
        pool=min(5.0, t),
    )


def _timeout_key(
    timeout: httpx.Timeout,
) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
    return (
        round(float(timeout.connect), 2) if timeout.connect is not None else None,
        round(float(timeout.read), 2) if timeout.read is not None else None,
        round(float(timeout.write), 2) if timeout.write is not None else None,
        round(float(timeout.pool), 2) if timeout.pool is not None else None,
    )


def _prune_closed_loops_locked() -> None:
    for lp in [k for k in list(_LOOP_POOLS.keys()) if k.is_closed()]:
        _LOOP_POOLS.pop(lp, None)


def _build_limits(
    max_connections: Optional[int] = None,
    max_keepalive_connections: Optional[int] = None,
    keepalive_expiry: Optional[float] = None,
) -> Tuple[httpx.Limits, Tuple[int, int, float]]:
    max_conn = max(
        1,
        int(
            max_connections
            if max_connections is not None
            else getattr(settings, "HTTP_POOL_MAX_CONNECTIONS", 100)
        ),
    )
    max_ka = max(
        0,
        int(
            max_keepalive_connections
            if max_keepalive_connections is not None
            else getattr(settings, "HTTP_POOL_MAX_KEEPALIVE_CONNECTIONS", 20)
        ),
    )
    ka_exp = max(
        1.0,
        float(
            keepalive_expiry
            if keepalive_expiry is not None
            else getattr(settings, "HTTP_POOL_KEEPALIVE_EXPIRY", 30.0)
        ),
    )
    limits = httpx.Limits(
        max_connections=max_conn,
        max_keepalive_connections=min(max_ka, max_conn),
        keepalive_expiry=ka_exp,
    )
    return limits, (max_conn, min(max_ka, max_conn), round(ka_exp, 2))


def get_async_http_client(
    *,
    trust_env: bool = False,
    timeout: Optional[Union[httpx.Timeout, float]] = None,
    max_connections: Optional[int] = None,
    max_keepalive_connections: Optional[int] = None,
    keepalive_expiry: Optional[float] = None,
) -> httpx.AsyncClient:
    """Returns a pooled `httpx.AsyncClient` bound to the current running event loop."""
    loop = asyncio.get_running_loop()
    resolved_timeout = _normalize_timeout(timeout)
    limits, limits_key = _build_limits(
        max_connections=max_connections,
        max_keepalive_connections=max_keepalive_connections,
        keepalive_expiry=keepalive_expiry,
    )
    profile: Tuple[Any, ...] = (bool(trust_env), _timeout_key(resolved_timeout), limits_key)

    with _POOL_LOCK:
        _prune_closed_loops_locked()
        loop_clients = _LOOP_POOLS.get(loop)
        if loop_clients is None:
            loop_clients = {}
            _LOOP_POOLS[loop] = loop_clients
        existing = loop_clients.get(profile)
        if existing is not None and not existing.is_closed:
            return existing
        client = httpx.AsyncClient(
            trust_env=bool(trust_env),
            timeout=resolved_timeout,
            limits=limits,
        )
        loop_clients[profile] = client
        _POOLED_CLIENTS.add(client)
        return client


def get_async_http_client_or_ephemeral(
    *,
    trust_env: bool = False,
    timeout: Optional[Union[httpx.Timeout, float]] = None,
    max_connections: Optional[int] = None,
    max_keepalive_connections: Optional[int] = None,
    keepalive_expiry: Optional[float] = None,
) -> httpx.AsyncClient:
    """Returns a loop-pooled AsyncClient when inside an event loop, or an unpooled client otherwise."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        resolved_timeout = _normalize_timeout(timeout)
        limits, _ = _build_limits(
            max_connections=max_connections,
            max_keepalive_connections=max_keepalive_connections,
            keepalive_expiry=keepalive_expiry,
        )
        return httpx.AsyncClient(
            trust_env=bool(trust_env),
            timeout=resolved_timeout,
            limits=limits,
        )
    return get_async_http_client(
        trust_env=trust_env,
        timeout=timeout,
        max_connections=max_connections,
        max_keepalive_connections=max_keepalive_connections,
        keepalive_expiry=keepalive_expiry,
    )


def is_pooled_http_client(client: Any) -> bool:
    """Returns True if `client` is managed by the shared HTTP pool."""
    if client is None:
        return False
    try:
        return client in _POOLED_CLIENTS
    except TypeError:
        return False


async def close_if_not_pooled(client: Any) -> None:
    """Closes ephemeral/mock async clients while keeping shared pooled clients open."""
    if client is None or is_pooled_http_client(client):
        return
    if hasattr(client, "aclose"):
        with suppress(Exception):
            await client.aclose()


async def aclose_all_http_clients() -> int:
    """Gracefully closes pooled `httpx.AsyncClient` instances (typically on FastAPI shutdown)."""
    current_loop = asyncio.get_running_loop()
    with _POOL_LOCK:
        items = []
        for lp, mapping in list(_LOOP_POOLS.items()):
            for client in mapping.values():
                items.append((lp, client))
        _LOOP_POOLS.clear()

    closed = 0
    for lp, client in items:
        if client.is_closed:
            continue
        if lp is current_loop or not lp.is_closed():
            with suppress(Exception):
                await client.aclose()
                closed += 1
    return closed

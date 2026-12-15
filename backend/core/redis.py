"""Redis Connection Manager supporting Standalone & Sentinel High Availability."""

from contextlib import suppress
import logging
import threading
import time
from typing import List, Optional, Tuple
import redis.asyncio as aioredis
from redis.asyncio.sentinel import Sentinel
from backend.core.config import settings

logger = logging.getLogger("redis_manager")

REDIS_CONNECT_TIMEOUT_SECONDS: float = 0.5
REDIS_SOCKET_TIMEOUT_SECONDS: float = 0.8
REDIS_CIRCUIT_COOLDOWN_SECONDS: float = 30.0

# Global Redis Connection Pool / Client
redis_pool: Optional[aioredis.ConnectionPool] = None
redis_client: Optional[aioredis.Redis] = None

_circuit_lock = threading.Lock()
_redis_circuit_open_until: float = 0.0
_redis_last_failure_reason: str = ""


def _normalize_redis_host(host: str) -> str:
    """Normalizes 'localhost' to '127.0.0.1' to avoid Windows IPv6 ::1 connection backoff."""
    cleaned = (host or "").strip()
    if cleaned.lower() == "localhost":
        return "127.0.0.1"
    return cleaned


def is_redis_circuit_open() -> bool:
    """Returns True while the Redis circuit breaker is within its cooldown window."""
    with _circuit_lock:
        if _redis_circuit_open_until <= 0.0:
            return False
        return time.monotonic() < _redis_circuit_open_until


def mark_redis_unavailable(
    reason: str = "",
    *,
    cooldown_seconds: Optional[float] = None,
) -> None:
    """Opens the Redis circuit breaker for `cooldown_seconds` after a connection/timeout failure."""
    global _redis_circuit_open_until, _redis_last_failure_reason
    cooldown = max(
        0.0,
        float(REDIS_CIRCUIT_COOLDOWN_SECONDS if cooldown_seconds is None else cooldown_seconds),
    )
    now = time.monotonic()
    clean_reason = str(reason or "").strip()
    with _circuit_lock:
        was_open = _redis_circuit_open_until > now
        _redis_circuit_open_until = now + cooldown
        _redis_last_failure_reason = clean_reason
    if not was_open and cooldown > 0.0:
        logger.warning(
            "Redis unavailable (%s); opening circuit breaker for %.1fs.",
            clean_reason or "connection_error",
            cooldown,
        )


def mark_redis_available() -> None:
    """Closes the Redis circuit breaker after a successful probe or operation."""
    global _redis_circuit_open_until, _redis_last_failure_reason
    with _circuit_lock:
        was_open = _redis_circuit_open_until > 0.0
        _redis_circuit_open_until = 0.0
        _redis_last_failure_reason = ""
    if was_open:
        logger.info("Redis connectivity restored; circuit breaker closed.")


def reset_redis_circuit_breaker() -> None:
    """Resets Redis circuit breaker state cleanly (primarily for test isolation)."""
    global _redis_circuit_open_until, _redis_last_failure_reason
    with _circuit_lock:
        _redis_circuit_open_until = 0.0
        _redis_last_failure_reason = ""


def parse_sentinel_hosts(sentinel_hosts_str: str) -> List[Tuple[str, int]]:
    """Parses comma-separated host:port string into a list of tuples."""
    hosts: List[Tuple[str, int]] = []
    for item in sentinel_hosts_str.split(","):
        item = item.strip()
        if not item:
            continue
        if ":" in item:
            host, port = item.split(":", 1)
            hosts.append((_normalize_redis_host(host), int(port.strip())))
        else:
            hosts.append((_normalize_redis_host(item), 26379))
    return hosts


async def get_redis_client() -> aioredis.Redis:
    """
    Returns an async Redis client instance.
    Supports:
    1. Sentinel Mode if REDIS_USE_SENTINEL=True
    2. Standalone Pooled Redis instance as default fallback
    """
    global redis_pool, redis_client

    use_sentinel = getattr(settings, "REDIS_USE_SENTINEL", False)
    sentinel_hosts_str = getattr(settings, "REDIS_SENTINEL_HOSTS", "")
    sentinel_master_name = getattr(settings, "REDIS_SENTINEL_MASTER_NAME", "mymaster")

    if use_sentinel and sentinel_hosts_str:
        try:
            sentinels = parse_sentinel_hosts(sentinel_hosts_str)
            sentinel_timeout = float(
                getattr(settings, "REDIS_SENTINEL_TIMEOUT", REDIS_SOCKET_TIMEOUT_SECONDS)
            )
            sentinel = Sentinel(
                sentinels,
                socket_connect_timeout=REDIS_CONNECT_TIMEOUT_SECONDS,
                socket_timeout=sentinel_timeout,
                decode_responses=True,
            )
            return sentinel.master_for(
                sentinel_master_name,
                db=settings.REDIS_DB,
                socket_connect_timeout=REDIS_CONNECT_TIMEOUT_SECONDS,
                socket_timeout=REDIS_SOCKET_TIMEOUT_SECONDS,
                decode_responses=True,
            )
        except Exception as e:
            logger.warning(f"Redis Sentinel connection failed, falling back to standalone: {e}")

    host = _normalize_redis_host(getattr(settings, "REDIS_HOST", "127.0.0.1") or "127.0.0.1") or "127.0.0.1"
    port = int(getattr(settings, "REDIS_PORT", 6379))
    db = int(getattr(settings, "REDIS_DB", 0))

    if redis_pool is not None:
        ck = getattr(redis_pool, "connection_kwargs", {})
        if ck.get("host") != host or ck.get("port") != port or ck.get("db") != db:
            old_pool = redis_pool
            redis_pool = None
            with suppress(Exception):
                await old_pool.disconnect(inuse_connections=True)

    if redis_pool is None:
        redis_pool = aioredis.ConnectionPool(
            host=host,
            port=port,
            db=db,
            max_connections=getattr(settings, "REDIS_MAX_CONNECTIONS", 100),
            socket_connect_timeout=REDIS_CONNECT_TIMEOUT_SECONDS,
            socket_timeout=REDIS_SOCKET_TIMEOUT_SECONDS,
            decode_responses=True,
        )
    return aioredis.Redis(connection_pool=redis_pool)


async def get_optional_redis_client() -> Optional[aioredis.Redis]:
    """Returns an async Redis client, or None immediately while the circuit breaker is open."""
    if is_redis_circuit_open():
        return None
    try:
        return await get_redis_client()
    except Exception as exc:
        mark_redis_unavailable(str(exc))
        return None


async def check_redis_health() -> bool:
    """Checks Redis connectivity (works with both Sentinel and Standalone)."""
    if is_redis_circuit_open():
        return False
    try:
        client = await get_redis_client()
        ok = bool(await client.ping())
        if ok:
            mark_redis_available()
        else:
            mark_redis_unavailable("ping returned false")
        return ok
    except Exception as e:
        mark_redis_unavailable(str(e))
        logger.warning(f"Redis health check failed: {e}")
        return False


async def aclose_redis_pool() -> None:
    """Gracefully closes the shared async Redis client and connection pool."""
    global redis_pool, redis_client
    if redis_client is not None:
        try:
            await redis_client.aclose()
        except Exception as exc:
            logger.debug("Redis client close skipped: %s", exc)
        redis_client = None
    if redis_pool is not None:
        try:
            await redis_pool.disconnect(inuse_connections=True)
        except Exception as exc:
            logger.debug("Redis pool disconnect skipped: %s", exc)
        redis_pool = None

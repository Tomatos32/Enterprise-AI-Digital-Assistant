"""Async Concurrency Semaphores & Exponential Backoff with Jitter."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
import logging
import random
import threading
from typing import AsyncIterator, Awaitable, Callable, Dict, Optional, Tuple, TypeVar
import weakref

import httpx

from backend.core.config import settings

logger = logging.getLogger(__name__)

T = TypeVar("T")

_RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})
_RETRYABLE_EXC_NAMES = frozenset(
    {
        "RateLimitError",
        "APITimeoutError",
        "APIConnectionError",
        "InternalServerError",
        "ServiceUnavailableError",
    }
)

_SEM_LOCK = threading.RLock()
_LOOP_SEMAPHORES: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, Dict[Tuple[str, int], asyncio.Semaphore]
] = weakref.WeakKeyDictionary()
_ACTIVE_SEMAPHORES: ContextVar[frozenset[str]] = ContextVar(
    "_ACTIVE_SEMAPHORES",
    default=frozenset(),
)


def resolve_concurrency_limit(subsystem: str, limit: Optional[int] = None) -> int:
    """Resolves positive concurrency bound for a named subsystem."""
    if limit is not None:
        return max(1, int(limit))
    norm = (subsystem or "llm").strip().lower()
    attr_map = {
        "llm": "LLM_MAX_CONCURRENCY",
        "embedding": "EMBEDDING_MAX_CONCURRENCY",
        "rerank": "RERANK_MAX_CONCURRENCY",
        "adapter": "ADAPTER_MAX_CONCURRENCY",
    }
    attr_name = attr_map.get(norm, "LLM_MAX_CONCURRENCY")
    default_val = 8 if norm == "rerank" else 16
    return max(1, int(getattr(settings, attr_name, default_val)))


def get_async_semaphore(subsystem: str, limit: Optional[int] = None) -> asyncio.Semaphore:
    """Returns a loop-scoped `asyncio.Semaphore` for the given subsystem."""
    loop = asyncio.get_running_loop()
    norm = (subsystem or "llm").strip().lower()
    resolved_limit = resolve_concurrency_limit(norm, limit=limit)
    key = (norm, resolved_limit)

    with _SEM_LOCK:
        for lp in [k for k in list(_LOOP_SEMAPHORES.keys()) if k.is_closed()]:
            _LOOP_SEMAPHORES.pop(lp, None)
        loop_map = _LOOP_SEMAPHORES.get(loop)
        if loop_map is None:
            loop_map = {}
            _LOOP_SEMAPHORES[loop] = loop_map
        sem = loop_map.get(key)
        if sem is None:
            sem = asyncio.Semaphore(resolved_limit)
            loop_map[key] = sem
        return sem


@asynccontextmanager
async def acquire_subsystem_semaphore(
    subsystem: Optional[str],
    limit: Optional[int] = None,
) -> AsyncIterator[None]:
    """Acquires loop-scoped subsystem semaphore once per call chain (re-entrant safe)."""
    if not subsystem:
        yield
        return
    norm = subsystem.strip().lower()
    active = _ACTIVE_SEMAPHORES.get()
    if norm in active:
        yield
        return
    sem = get_async_semaphore(norm, limit=limit)
    token = _ACTIVE_SEMAPHORES.set(active | {norm})
    try:
        async with sem:
            yield
    finally:
        _ACTIVE_SEMAPHORES.reset(token)


def is_retryable_error(exc: BaseException) -> bool:
    """Determines whether an HTTP/LLM error is transient and eligible for backoff retry."""
    if isinstance(exc, (httpx.TimeoutException, httpx.RequestError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in _RETRYABLE_STATUS_CODES
    status_code = getattr(exc, "status_code", None)
    if status_code is None:
        resp = getattr(exc, "response", None)
        status_code = getattr(resp, "status_code", None)
    if isinstance(status_code, int) and status_code in _RETRYABLE_STATUS_CODES:
        return True
    if type(exc).__name__ in _RETRYABLE_EXC_NAMES:
        return True
    return False


def parse_retry_after_seconds(exc: BaseException) -> Optional[float]:
    """Extracts numeric `Retry-After` seconds from HTTP 429/503 responses when present."""
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None)
    if not headers:
        return None
    raw = headers.get("Retry-After") or headers.get("retry-after")
    if raw is None:
        return None
    try:
        val = float(str(raw).strip())
        return max(0.0, val)
    except (TypeError, ValueError):
        return None


def compute_backoff_delay(
    attempt: int,
    base_delay: float = 0.2,
    max_delay: float = 4.0,
    retry_after: Optional[float] = None,
) -> float:
    """Computes capped exponential backoff with positive uniform jitter."""
    safe_base = max(0.001, float(base_delay))
    safe_max = max(safe_base, float(max_delay))
    exp = min(safe_max, safe_base * (2 ** max(0, int(attempt))))
    jitter = random.uniform(0.0, exp * 0.35)
    delay = min(safe_max, exp + jitter)
    if retry_after is not None:
        delay = min(safe_max, max(delay, max(0.0, float(retry_after))))
    return max(0.0, delay)


async def async_retry_with_backoff(
    fn: Callable[[], Awaitable[T]],
    *,
    max_attempts: Optional[int] = None,
    base_delay: Optional[float] = None,
    max_delay: Optional[float] = None,
    semaphore_name: Optional[str] = None,
    concurrency_limit: Optional[int] = None,
    is_retryable: Optional[Callable[[BaseException], bool]] = None,
    on_retry: Optional[Callable[[int, BaseException, float], None]] = None,
) -> T:
    """Executes an async operation under optional semaphore bounds with jittered exponential backoff."""
    attempts = max(
        1,
        int(
            max_attempts
            if max_attempts is not None
            else getattr(settings, "HTTP_RETRY_MAX_ATTEMPTS", 3)
        ),
    )
    eff_base = float(
        base_delay
        if base_delay is not None
        else getattr(settings, "HTTP_RETRY_BASE_DELAY", 0.2)
    )
    eff_max = float(
        max_delay
        if max_delay is not None
        else getattr(settings, "HTTP_RETRY_MAX_DELAY", 4.0)
    )
    predicate = is_retryable or is_retryable_error

    for attempt in range(attempts):
        try:
            async with acquire_subsystem_semaphore(semaphore_name, limit=concurrency_limit):
                return await fn()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if attempt >= attempts - 1 or not predicate(exc):
                raise
            retry_after = parse_retry_after_seconds(exc)
            delay = compute_backoff_delay(
                attempt=attempt,
                base_delay=eff_base,
                max_delay=eff_max,
                retry_after=retry_after,
            )
            if on_retry is not None:
                on_retry(attempt + 1, exc, delay)
            await asyncio.sleep(delay)

    raise RuntimeError("async_retry_with_backoff exhausted unexpectedly")

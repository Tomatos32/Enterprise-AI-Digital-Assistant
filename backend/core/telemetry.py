"""Dual-Stack White-Box Observability Engine (OpenTelemetry + Langfuse) & Post-Stream Faithfulness QA.

Provides:
1. Backward-compatible `SpanRecord`, `TelemetryTracer` (bounded `deque(maxlen=500)`),
   `@trace_span`, and FastAPI `TracingMiddleware` (`X-Trace-ID` propagation).
2. Real OpenTelemetry `TracerProvider` (with optional OTLP/HTTP exporter and test
   `InMemorySpanExporter` attachment) + self-hosted Langfuse SDK dual-stack adapter
   with zero-network blocking fallback when unconfigured or under `TESTING=1`.
3. Recursive PII & credential redaction (`redact_text`, `redact_sensitive_payload`).
4. LangChain `EnterpriseTraceCallbackHandler` capturing LangGraph node latencies,
   inputs/outputs summaries, retrieval `rerank_score`/`score`/`bm25_score`, token usage,
   and KV prefix `cached_tokens` / `cache_hit` signals.
5. Non-blocking post-stream async reference-free Faithfulness evaluation with
   `< 0.7` `faithfulness_low` alerting to Prometheus, OTel spans, and Langfuse scores.
"""

from __future__ import annotations

import asyncio
from collections import deque
import contextvars
from datetime import datetime, timezone
import functools
import inspect
import json
import logging
import math
import os
import random
import re
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlparse, urlunparse
import uuid

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from backend.core.config import settings
from backend.core.http_pool import close_if_not_pooled
from backend.core.metrics import (
    estimate_token_count,
    record_faithfulness_sample,
)

logger = logging.getLogger(__name__)

# Optional OpenTelemetry Imports (graceful fallback if uninstalled)
try:
    from opentelemetry import context as otel_context
    from opentelemetry import trace as otel_trace
    from opentelemetry.sdk.resources import Resource as OTelResource
    from opentelemetry.sdk.trace import TracerProvider as OTelTracerProvider
    from opentelemetry.sdk.trace.export import (
        BatchSpanProcessor as OTelBatchSpanProcessor,
        SimpleSpanProcessor as OTelSimpleSpanProcessor,
    )
    from opentelemetry.trace import SpanKind as OTelSpanKind, Status as OTelStatus, StatusCode as OTelStatusCode

    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    except ImportError:  # pragma: no cover
        OTLPSpanExporter = None  # type: ignore[assignment,misc]

    _OTEL_AVAILABLE = True
except ImportError:  # pragma: no cover
    otel_context = None  # type: ignore[assignment]
    otel_trace = None  # type: ignore[assignment]
    OTelResource = None  # type: ignore[assignment,misc]
    OTelTracerProvider = None  # type: ignore[assignment,misc]
    OTelBatchSpanProcessor = None  # type: ignore[assignment,misc]
    OTelSimpleSpanProcessor = None  # type: ignore[assignment,misc]
    OTelSpanKind = None  # type: ignore[assignment,misc]
    OTelStatus = None  # type: ignore[assignment,misc]
    OTelStatusCode = None  # type: ignore[assignment,misc]
    OTLPSpanExporter = None  # type: ignore[assignment,misc]
    _OTEL_AVAILABLE = False

# Optional Langfuse SDK v2 Imports (graceful fallback if uninstalled)
try:
    from langfuse import Langfuse

    _LANGFUSE_AVAILABLE = True
except ImportError:  # pragma: no cover
    Langfuse = None  # type: ignore[assignment,misc]
    _LANGFUSE_AVAILABLE = False

# ContextVars for active distributed trace context
_active_trace_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("active_trace_id", default=None)
_active_span_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("active_span_id", default=None)
_active_parent_span_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "active_parent_span_id", default=None
)

# ---------------------------------------------------------------------------
# PII & Credential Redaction Utilities
# ---------------------------------------------------------------------------

_SENSITIVE_KEY_TOKENS = (
    "secret",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "private_key",
    "authorization",
    "cookie",
    "credential",
    "jwt",
    "token_hash",
)

_ID_CARD_RE = re.compile(r"(?<!\d)([1-9]\d{5})\d{8}(\d{3}[\dXx])(?!\d)")
_PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_BANK_CARD_RE = re.compile(r"(?<!\d)([1-9]\d{3})\d{8,11}(\d{4})(?!\d)")
_EMAIL_RE = re.compile(r"(?i)\b([a-zA-Z0-9_.+-])[a-zA-Z0-9_.+-]*@([a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+)\b")
_LANGFUSE_KEY_RE = re.compile(r"\b((?:sk|pk)-lf-[a-zA-Z0-9_\-]{6,})\b", re.IGNORECASE)
_SK_KEY_RE = re.compile(r"\b(sk-[a-zA-Z0-9_\-]{10,})\b", re.IGNORECASE)
_BEARER_RE = re.compile(r"\bBearer\s+[a-zA-Z0-9_\-\.=]{8,}", re.IGNORECASE)
_KV_SECRET_RE = re.compile(
    r"(?i)\b(api_?key|secret_?key|password|passwd|access_token|refresh_token|authorization)\s*([=:])\s*([^\s,;\"'&]+)"
)


def _is_testing_env() -> bool:
    if bool(getattr(settings, "TESTING", False)):
        return True
    env_flag = os.getenv("TESTING", "").strip().lower()
    return env_flag in ("1", "true", "yes", "on")


def _mask_bank_card(match: re.Match[str]) -> str:
    card = match.group(0)
    return f"{card[:4]}{'*' * max(4, len(card) - 8)}{card[-4:]}"


def _mask_sk_key(match: re.Match[str]) -> str:
    token = match.group(1)
    prefix = token[:6] if token.lower().startswith(("sk-lf-", "pk-lf-")) else "sk-"
    return f"{prefix}****"


def redact_text(text: Optional[str], *, max_len: Optional[int] = None) -> str:
    """Redacts secrets, API keys, Bearer tokens, and Chinese PII from arbitrary text."""
    if text is None:
        return ""
    raw = str(text)
    if not raw:
        return ""

    masked = _LANGFUSE_KEY_RE.sub(_mask_sk_key, raw)
    masked = _SK_KEY_RE.sub(_mask_sk_key, masked)
    masked = _BEARER_RE.sub("Bearer [REDACTED]", masked)
    masked = _KV_SECRET_RE.sub(r"\1\2[REDACTED]", masked)
    masked = _ID_CARD_RE.sub(r"\g<1>********\g<2>", masked)
    masked = _BANK_CARD_RE.sub(_mask_bank_card, masked)
    masked = _PHONE_RE.sub(r"\g<1>****\g<2>", masked)
    masked = _EMAIL_RE.sub(r"\g<1>***@\g<2>", masked)

    if max_len is not None and max_len > 0 and len(masked) > max_len:
        return masked[:max_len] + "...[truncated]"
    return masked


def redact_sensitive_payload(
    payload: Any,
    *,
    max_str_len: int = 1200,
    max_depth: int = 5,
    _depth: int = 0,
) -> Any:
    """Recursively redacts sensitive keys, PII, and credentials inside nested structures."""
    if payload is None or isinstance(payload, bool):
        return payload
    if isinstance(payload, int):
        return payload
    if isinstance(payload, float):
        return payload if math.isfinite(payload) else None
    if isinstance(payload, str):
        return redact_text(payload, max_len=max_str_len)
    if _depth >= max_depth:
        return redact_text(str(payload), max_len=min(240, max_str_len))

    if isinstance(payload, BaseModel):
        return redact_sensitive_payload(
            payload.model_dump(),
            max_str_len=max_str_len,
            max_depth=max_depth,
            _depth=_depth + 1,
        )

    if isinstance(payload, dict):
        cleaned: Dict[str, Any] = {}
        for idx, (k, v) in enumerate(payload.items()):
            if idx >= 40:
                cleaned["_truncated_keys"] = len(payload) - 40
                break
            key_str = str(k)
            lower_key = key_str.lower()
            if any(tok in lower_key for tok in _SENSITIVE_KEY_TOKENS):
                cleaned[key_str] = "[REDACTED]"
            else:
                cleaned[key_str] = redact_sensitive_payload(
                    v,
                    max_str_len=max_str_len,
                    max_depth=max_depth,
                    _depth=_depth + 1,
                )
        return cleaned

    if isinstance(payload, (list, tuple, set)):
        items = list(payload)
        out = [
            redact_sensitive_payload(
                item,
                max_str_len=max_str_len,
                max_depth=max_depth,
                _depth=_depth + 1,
            )
            for item in items[:25]
        ]
        if len(items) > 25:
            out.append(f"...(+{len(items) - 25} items)")
        return out

    return redact_text(str(payload), max_len=max_str_len)


def sanitize_url_for_display(raw_url: Optional[str]) -> str:
    """Sanitizes a service endpoint URL by stripping embedded credentials or query secrets."""
    cleaned = str(raw_url or "").strip()
    if not cleaned:
        return ""
    try:
        parsed = urlparse(cleaned)
        if parsed.scheme and parsed.netloc:
            host_part = parsed.hostname or ""
            if parsed.port:
                host_part = f"{host_part}:{parsed.port}"
            return urlunparse((parsed.scheme, host_part, parsed.path or "", "", "", ""))
    except Exception:
        pass
    return redact_text(cleaned, max_len=200)


def _flatten_otel_attributes(attrs: Dict[str, Any]) -> Dict[str, Any]:
    """Converts redacted dict attributes into OTel primitive attribute values."""
    redacted = redact_sensitive_payload(attrs, max_str_len=600)
    flat: Dict[str, Any] = {}
    if not isinstance(redacted, dict):
        return flat
    for key, val in redacted.items():
        if val is None:
            continue
        if isinstance(val, (str, bool, int, float)):
            flat[key] = val
        elif isinstance(val, list) and all(isinstance(x, (str, bool, int, float)) for x in val):
            flat[key] = val
        else:
            try:
                flat[key] = json.dumps(val, ensure_ascii=False)[:600]
            except Exception:
                flat[key] = redact_text(str(val), max_len=600)
    return flat


def _parse_otlp_headers(raw_headers: Optional[str]) -> Dict[str, str]:
    parsed: Dict[str, str] = {}
    if not raw_headers:
        return parsed
    for item in str(raw_headers).split(","):
        if "=" not in item:
            continue
        k, v = item.split("=", 1)
        k_clean = k.strip()
        v_clean = v.strip()
        if k_clean and v_clean:
            parsed[k_clean] = v_clean
    return parsed


# ---------------------------------------------------------------------------
# SpanRecord & Dual-Stack TelemetryTracer (Bounded Ring Buffer + OTel Bridge)
# ---------------------------------------------------------------------------


class SpanRecord(BaseModel):
    """Distributed Trace Span Representation compatible with OTLP JSON & in-memory ring buffer."""

    trace_id: str = Field(..., description="Global Trace ID")
    span_id: str = Field(..., description="Current Span ID")
    parent_span_id: Optional[str] = Field(None, description="Parent Span ID")
    name: str = Field(..., description="Span / Operation Name")
    start_time: float = Field(..., description="Start timestamp (epoch seconds)")
    end_time: Optional[float] = Field(None, description="End timestamp (epoch seconds)")
    duration_ms: Optional[float] = Field(None, description="Span duration in milliseconds")
    status: str = Field("OK", description="Status: OK | ERROR | CANCELLED")
    attributes: Dict[str, Any] = Field(default_factory=dict, description="Span metadata and metrics")
    events: List[Dict[str, Any]] = Field(default_factory=list, description="Timeline events (e.g. TTFT)")
    error: Optional[str] = Field(None, description="Exception message if status is ERROR")

    def finish(self, status: str = "OK", error: Optional[str] = None) -> None:
        """Marks the span as finished, calculating duration."""
        self.end_time = time.time()
        self.duration_ms = round(max(0.0, (self.end_time - self.start_time) * 1000), 3)
        self.status = status
        self.error = redact_text(error, max_len=400) if error is not None else None

    def to_jaeger_otlp_dict(self) -> Dict[str, Any]:
        """Converts span record to Jaeger / OTLP compatible JSON format."""
        return {
            "traceId": self.trace_id,
            "spanId": self.span_id,
            "parentSpanId": self.parent_span_id,
            "operationName": self.name,
            "startTimeMicros": int(self.start_time * 1_000_000),
            "durationMicros": int((self.duration_ms or 0) * 1_000),
            "tags": self.attributes,
            "logs": self.events,
            "status": self.status,
            "error": self.error,
        }


class TelemetryTracer:
    """Telemetry Tracer engine managing bounded in-memory spans, OTel TracerProvider & OTLP export."""

    def __init__(self, service_name: Optional[str] = None, max_spans: int = 500) -> None:
        self.service_name = service_name or str(getattr(settings, "OTEL_SERVICE_NAME", "enterprise-ai-assistant"))
        self.max_spans = max(50, int(max_spans))
        self._spans: Deque[SpanRecord] = deque(maxlen=self.max_spans)
        self._lock = threading.RLock()
        self._enabled: bool = True
        self._otel_provider: Optional[Any] = None
        self._otel_tracer: Optional[Any] = None
        self._otlp_configured: bool = False
        self._live_otel_handles: Dict[str, Tuple[Any, Any]] = {}
        self._init_otel_provider()

    def _init_otel_provider(self) -> None:
        if not _OTEL_AVAILABLE or OTelTracerProvider is None or OTelResource is None:
            return
        try:
            resource = OTelResource.create({"service.name": self.service_name})
            provider = OTelTracerProvider(resource=resource)
            endpoint = str(getattr(settings, "OTEL_EXPORTER_OTLP_ENDPOINT", "") or "").strip()
            otel_enabled = bool(getattr(settings, "OTEL_ENABLED", True))
            if otel_enabled and endpoint and not _is_testing_env() and OTLPSpanExporter is not None:
                headers = _parse_otlp_headers(getattr(settings, "OTEL_EXPORTER_OTLP_HEADERS", None))
                exporter = OTLPSpanExporter(
                    endpoint=endpoint,
                    headers=headers or None,
                    timeout=3,
                )
                provider.add_span_processor(OTelBatchSpanProcessor(exporter))
                self._otlp_configured = True

            self._otel_provider = provider
            self._otel_tracer = provider.get_tracer(self.service_name)
        except Exception as exc:
            logger.debug("[Telemetry] Failed to initialize OTel TracerProvider cleanly: %s", exc)
            self._otel_provider = None
            self._otel_tracer = None
            self._otlp_configured = False

    def attach_span_processor(self, processor: Any) -> Any:
        """Attaches an OpenTelemetry SpanProcessor (e.g. SimpleSpanProcessor(InMemorySpanExporter))."""
        if self._otel_provider is None and _OTEL_AVAILABLE:
            self._init_otel_provider()
        if self._otel_provider is not None:
            self._otel_provider.add_span_processor(processor)
        return processor

    def get_otel_tracer(self) -> Optional[Any]:
        return self._otel_tracer

    def is_otel_ready(self) -> bool:
        return bool(getattr(settings, "OTEL_ENABLED", True)) and self._otel_tracer is not None

    def is_otlp_configured(self) -> bool:
        endpoint = str(getattr(settings, "OTEL_EXPORTER_OTLP_ENDPOINT", "") or "").strip()
        return bool(getattr(settings, "OTEL_ENABLED", True)) and bool(endpoint)

    def start_span(
        self,
        name: str,
        trace_id: Optional[str] = None,
        parent_span_id: Optional[str] = None,
        attributes: Optional[Dict[str, Any]] = None,
    ) -> SpanRecord:
        """Starts and records a new span in current context and OpenTelemetry TracerProvider."""
        current_trace = trace_id or _active_trace_id.get() or uuid.uuid4().hex
        current_parent = parent_span_id if parent_span_id is not None else _active_span_id.get()
        new_span_id = uuid.uuid4().hex[:16]

        safe_attrs = redact_sensitive_payload(
            {"service.name": self.service_name, "enterprise.trace_id": current_trace, **(attributes or {})},
            max_str_len=600,
        )
        if not isinstance(safe_attrs, dict):
            safe_attrs = {"service.name": self.service_name}

        span = SpanRecord(
            trace_id=current_trace,
            span_id=new_span_id,
            parent_span_id=current_parent,
            name=name,
            start_time=time.time(),
            attributes=safe_attrs,
        )

        _active_trace_id.set(current_trace)
        _active_parent_span_id.set(current_parent)
        _active_span_id.set(new_span_id)

        if self._otel_tracer is not None and otel_trace is not None and otel_context is not None:
            try:
                otel_span = self._otel_tracer.start_span(
                    name=name,
                    attributes=_flatten_otel_attributes(safe_attrs),
                )
                ctx = otel_trace.set_span_in_context(otel_span)
                token = otel_context.attach(ctx)
                with self._lock:
                    self._live_otel_handles[new_span_id] = (otel_span, token)
            except Exception as exc:
                logger.debug("[Telemetry] OTel start_span degraded cleanly: %s", exc)

        return span

    def add_span_event(
        self,
        span: SpanRecord,
        event_name: str,
        attributes: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Adds a redacted event to both SpanRecord and its live OTel Span."""
        safe_attrs = redact_sensitive_payload(attributes or {}, max_str_len=400)
        span.events.append(
            {
                "name": event_name,
                "timestamp": time.time(),
                "attributes": safe_attrs if isinstance(safe_attrs, dict) else {},
            }
        )
        with self._lock:
            handle = self._live_otel_handles.get(span.span_id)
        if handle is not None:
            otel_span, _ = handle
            try:
                otel_span.add_event(
                    event_name,
                    attributes=_flatten_otel_attributes(safe_attrs if isinstance(safe_attrs, dict) else {}),
                )
            except Exception:
                pass

    def end_span(
        self,
        span: SpanRecord,
        status: str = "OK",
        error: Optional[str] = None,
        attributes: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Ends the span and commits it to the bounded trace collector and OTel exporter."""
        if attributes:
            safe_extra = redact_sensitive_payload(attributes, max_str_len=600)
            if isinstance(safe_extra, dict):
                span.attributes.update(safe_extra)

        span.finish(status=status, error=error)

        handle: Optional[Tuple[Any, Any]] = None
        with self._lock:
            self._spans.append(span)
            handle = self._live_otel_handles.pop(span.span_id, None)

        if handle is not None:
            otel_span, token = handle
            try:
                if attributes:
                    otel_span.set_attributes(_flatten_otel_attributes(span.attributes))
                if OTelStatus is not None and OTelStatusCode is not None:
                    if status == "ERROR":
                        otel_span.set_status(OTelStatus(OTelStatusCode.ERROR, span.error or "error"))
                    else:
                        otel_span.set_status(OTelStatus(OTelStatusCode.OK))
                otel_span.end()
            except Exception as exc:
                logger.debug("[Telemetry] OTel end_span degraded cleanly: %s", exc)
            finally:
                if otel_context is not None and token is not None:
                    try:
                        otel_context.detach(token)
                    except Exception:
                        pass

        # Restore parent context
        _active_span_id.set(span.parent_span_id)

    def get_spans(self, trace_id: Optional[str] = None) -> List[SpanRecord]:
        """Retrieves captured spans, optionally filtered by trace_id."""
        with self._lock:
            spans = list(self._spans)
        if trace_id:
            return [s for s in spans if s.trace_id == trace_id]
        return spans

    def clear(self) -> None:
        """Clears in-memory spans (useful for tests)."""
        with self._lock:
            self._spans.clear()
            self._live_otel_handles.clear()

    def export_json(self) -> str:
        """Exports recorded spans as formatted JSON string."""
        return json.dumps([s.model_dump() for s in self.get_spans()], ensure_ascii=False, indent=2)

    def shutdown(self) -> None:
        """Flushes and shuts down OTel SpanProcessors cleanly."""
        if self._otel_provider is not None:
            try:
                self._otel_provider.force_flush(timeout_millis=1500)
                self._otel_provider.shutdown()
            except Exception as exc:
                logger.debug("[Telemetry] OTel shutdown ignored: %s", exc)


# Global Tracer Singleton
global_tracer = TelemetryTracer()


def attach_test_span_exporter(exporter: Any) -> Optional[Any]:
    """Attaches a SimpleSpanProcessor wrapping an InMemorySpanExporter for deterministic OTel tests."""
    if not _OTEL_AVAILABLE or OTelSimpleSpanProcessor is None:
        return None
    processor = OTelSimpleSpanProcessor(exporter)
    return global_tracer.attach_span_processor(processor)


def get_current_trace_id() -> str:
    """Returns the current active trace_id or generates a fresh one."""
    tid = _active_trace_id.get()
    if not tid:
        tid = uuid.uuid4().hex
        _active_trace_id.set(tid)
    return tid


def get_current_span_id() -> Optional[str]:
    """Returns the current active span_id."""
    return _active_span_id.get()


def set_trace_context(
    trace_id: str,
    span_id: Optional[str] = None,
    parent_span_id: Optional[str] = None,
) -> None:
    """Manually sets the trace context variables."""
    _active_trace_id.set(trace_id)
    _active_span_id.set(span_id)
    _active_parent_span_id.set(parent_span_id)


def clear_trace_context() -> None:
    """Resets the trace context."""
    _active_trace_id.set(None)
    _active_span_id.set(None)
    _active_parent_span_id.set(None)


def trace_span(
    name: Optional[str] = None,
    attributes: Optional[Dict[str, Any]] = None,
    tracer: Optional[TelemetryTracer] = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator for tracing synchronous and asynchronous functions."""

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        span_name = name or f"{func.__module__}.{func.__qualname__}"
        active_tracer = tracer or global_tracer

        if asyncio.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                span = active_tracer.start_span(name=span_name, attributes=attributes)
                try:
                    result = await func(*args, **kwargs)
                    active_tracer.end_span(span, status="OK")
                    return result
                except Exception as exc:
                    active_tracer.end_span(span, status="ERROR", error=str(exc))
                    raise

            return async_wrapper

        @functools.wraps(func)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            span = active_tracer.start_span(name=span_name, attributes=attributes)
            try:
                result = func(*args, **kwargs)
                active_tracer.end_span(span, status="OK")
                return result
            except Exception as exc:
                active_tracer.end_span(span, status="ERROR", error=str(exc))
                raise

        return sync_wrapper

    return decorator


class TracingMiddleware(BaseHTTPMiddleware):
    """FastAPI Middleware creating a root HTTP span and injecting `X-Trace-ID` into response headers."""

    async def dispatch(self, request: Request, call_next: Callable[..., Any]) -> Response:
        trace_id = (request.headers.get("X-Trace-ID") or "").strip() or uuid.uuid4().hex
        set_trace_context(trace_id=trace_id)

        safe_url = redact_text(str(request.url), max_len=400)
        span = global_tracer.start_span(
            name=f"HTTP {request.method} {request.url.path}",
            trace_id=trace_id,
            attributes={
                "http.method": request.method,
                "http.url": safe_url,
                "http.path": request.url.path,
                "http.client_ip": request.client.host if request.client else "unknown",
            },
        )

        try:
            response: Response = await call_next(request)
            response.headers["X-Trace-ID"] = trace_id
            global_tracer.end_span(
                span,
                status="OK" if response.status_code < 500 else "ERROR",
                attributes={"http.status_code": int(response.status_code)},
            )
            return response
        except Exception as exc:
            global_tracer.end_span(span, status="ERROR", error=str(exc))
            raise
        finally:
            clear_trace_context()


# ---------------------------------------------------------------------------
# Langfuse Dual-Stack Client Adapter (Zero-Network Fallback in Offline/TESTING)
# ---------------------------------------------------------------------------

_LANGFUSE_LOCK = threading.RLock()
_LANGFUSE_CLIENT: Optional[Any] = None
_LANGFUSE_CUSTOM_OVERRIDE: bool = False


def is_langfuse_configured() -> bool:
    """Returns True when Langfuse is enabled and both public/secret keys are configured."""
    if not getattr(settings, "LANGFUSE_ENABLED", True):
        return False
    pub = str(getattr(settings, "LANGFUSE_PUBLIC_KEY", "") or "").strip()
    sec = str(getattr(settings, "LANGFUSE_SECRET_KEY", "") or "").strip()
    return bool(pub and sec)


def set_langfuse_client(client: Optional[Any]) -> None:
    """Injects or clears an explicit Langfuse client (primarily for isolated unit testing)."""
    global _LANGFUSE_CLIENT, _LANGFUSE_CUSTOM_OVERRIDE
    with _LANGFUSE_LOCK:
        _LANGFUSE_CLIENT = client
        _LANGFUSE_CUSTOM_OVERRIDE = client is not None


def get_langfuse_client(force_refresh: bool = False) -> Optional[Any]:
    """Returns active Langfuse v2 SDK client, or None cleanly in offline/TESTING/unconfigured modes."""
    global _LANGFUSE_CLIENT
    with _LANGFUSE_LOCK:
        if _LANGFUSE_CUSTOM_OVERRIDE and _LANGFUSE_CLIENT is not None and not force_refresh:
            return _LANGFUSE_CLIENT

        if not _LANGFUSE_AVAILABLE or Langfuse is None:
            return None
        if not is_langfuse_configured():
            return None
        if _is_testing_env() and not _LANGFUSE_CUSTOM_OVERRIDE:
            return None

        if _LANGFUSE_CLIENT is not None and not force_refresh:
            return _LANGFUSE_CLIENT

        try:
            host = str(getattr(settings, "LANGFUSE_HOST", "http://localhost:3000") or "http://localhost:3000").strip()
            _LANGFUSE_CLIENT = Langfuse(
                public_key=str(getattr(settings, "LANGFUSE_PUBLIC_KEY", "")).strip(),
                secret_key=str(getattr(settings, "LANGFUSE_SECRET_KEY", "")).strip(),
                host=host,
                timeout=3,
                max_retries=1,
                environment=str(getattr(settings, "ENVIRONMENT", "development")),
            )
            return _LANGFUSE_CLIENT
        except Exception as exc:
            logger.debug("[Telemetry] Langfuse client init degraded cleanly: %s", exc)
            _LANGFUSE_CLIENT = None
            return None


def report_feedback_score_to_langfuse(
    *,
    trace_id: Optional[str],
    score: int,
    comment: Optional[str] = None,
    message_id: Optional[str] = None,
) -> bool:
    """Reports user thumbs-up/down score to Langfuse when client is active; non-blocking no-op offline."""
    if not trace_id:
        return False
    client = get_langfuse_client()
    if client is None:
        return False
    try:
        safe_comment = redact_text(comment, max_len=300) if comment else None
        normalized_value = 1.0 if int(score) > 0 else 0.0
        client.score(
            trace_id=str(trace_id),
            name="user_feedback",
            value=normalized_value,
            comment=safe_comment or f"message_id={message_id or ''}".strip(),
        )
        return True
    except Exception as exc:
        logger.debug("[Telemetry] Langfuse feedback score skipped cleanly: %s", exc)
        return False


# ---------------------------------------------------------------------------
# Recent Turn Trace Ring Buffer & Direct Node Observation Hooks
# ---------------------------------------------------------------------------

_TURN_TRACE_LOCK = threading.RLock()
_RECENT_TURN_TRACES: Deque[Dict[str, Any]] = deque(maxlen=300)
_ACTIVE_TURN_TRACES: Dict[str, Dict[str, Any]] = {}
_TOTAL_TURN_TRACES: int = 0


def _ensure_turn_record(
    *,
    trace_id: str,
    session_id: Optional[str] = None,
    thread_id: Optional[str] = None,
    user_id: Optional[str] = None,
    user_query: str = "",
) -> Dict[str, Any]:
    with _TURN_TRACE_LOCK:
        existing = _ACTIVE_TURN_TRACES.get(trace_id)
        if existing is not None:
            if session_id and not existing.get("session_id"):
                existing["session_id"] = session_id
            if thread_id and not existing.get("thread_id"):
                existing["thread_id"] = thread_id
            if user_id and not existing.get("user_id"):
                existing["user_id"] = user_id
            if user_query and not existing.get("prompt"):
                existing["prompt"] = redact_text(user_query, max_len=1200)
            return existing

        record: Dict[str, Any] = {
            "trace_id": trace_id,
            "session_id": session_id,
            "thread_id": thread_id,
            "message_id": None,
            "user_id": user_id,
            "intent": None,
            "prompt": redact_text(user_query, max_len=1200),
            "llm_output": "",
            "contexts": [],
            "sources": [],
            "rerank_scores": [],
            "top_rerank_score": None,
            "cached_tokens": 0,
            "cache_hit": False,
            "input_tokens": 0,
            "output_tokens": 0,
            "node_count": 0,
            "nodes": [],
            "retrievals": [],
            "generations": [],
            "total_latency_ms": 0.0,
            "faithfulness_score": None,
            "faithfulness_alert": False,
            "alert_tags": [],
            "started_at": time.perf_counter(),
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "_committed": False,
        }
        _ACTIVE_TURN_TRACES[trace_id] = record
        return record


def _commit_turn_record(record: Dict[str, Any]) -> Dict[str, Any]:
    global _TOTAL_TURN_TRACES
    newly_committed = False
    with _TURN_TRACE_LOCK:
        if not record.get("_committed"):
            record["_committed"] = True
            _TOTAL_TURN_TRACES += 1
            _RECENT_TURN_TRACES.append(record)
            newly_committed = True
        snapshot = dict(record)
    if newly_committed:
        try:
            from backend.core.telemetry_store import enqueue_trace

            enqueue_trace(
                trace_id=str(snapshot.get("trace_id") or ""),
                session_id=snapshot.get("session_id"),
                thread_id=snapshot.get("thread_id"),
                message_id=snapshot.get("message_id"),
                intent=snapshot.get("intent"),
                total_latency_ms=float(snapshot.get("total_latency_ms") or 0.0),
                top_rerank_score=snapshot.get("top_rerank_score"),
                input_tokens=int(snapshot.get("input_tokens") or 0),
                output_tokens=int(snapshot.get("output_tokens") or 0),
                cached_tokens=int(snapshot.get("cached_tokens") or 0),
                cache_hit=bool(snapshot.get("cache_hit")),
                node_count=int(snapshot.get("node_count") or len(snapshot.get("nodes") or [])),
                faithfulness_score=snapshot.get("faithfulness_score"),
                faithfulness_alert=bool(snapshot.get("faithfulness_alert")),
                occurred_at=snapshot.get("timestamp"),
            )
        except Exception as exc:
            logger.debug("[Telemetry] enqueue_trace skipped: %s", exc)
    return snapshot


def find_turn_trace(
    *,
    trace_id: Optional[str] = None,
    session_id: Optional[str] = None,
    thread_id: Optional[str] = None,
    message_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Finds newest matching TurnTraceSnapshot by trace_id, message_id, session_id, or thread_id."""
    with _TURN_TRACE_LOCK:
        if trace_id and trace_id in _ACTIVE_TURN_TRACES:
            return dict(_ACTIVE_TURN_TRACES[trace_id])
        candidates = list(_RECENT_TURN_TRACES) + list(_ACTIVE_TURN_TRACES.values())

    for rec in reversed(candidates):
        if trace_id and rec.get("trace_id") == trace_id:
            return dict(rec)
    if message_id:
        for rec in reversed(candidates):
            if rec.get("message_id") == message_id:
                return dict(rec)
    if session_id:
        for rec in reversed(candidates):
            if rec.get("session_id") == session_id:
                return dict(rec)
    if thread_id:
        for rec in reversed(candidates):
            if rec.get("thread_id") == thread_id:
                return dict(rec)
    return None


def update_turn_trace_message_id(trace_id: Optional[str], message_id: Optional[str]) -> None:
    """Associates a persisted ChatMessage ID (`db_msg_<id>`) with an existing TurnTraceSnapshot."""
    if not trace_id or not message_id:
        return
    with _TURN_TRACE_LOCK:
        rec = _ACTIVE_TURN_TRACES.get(trace_id)
        if rec is None:
            for item in reversed(_RECENT_TURN_TRACES):
                if item.get("trace_id") == trace_id:
                    rec = item
                    break
        if rec is not None:
            rec["message_id"] = str(message_id)
    try:
        from backend.core.telemetry_store import enqueue_trace_message_id

        enqueue_trace_message_id(trace_id, message_id)
    except Exception as exc:
        logger.debug("[Telemetry] enqueue_trace_message_id skipped: %s", exc)


def _extract_doc_scores(docs: Sequence[Dict[str, Any]]) -> Tuple[Optional[float], Optional[float], List[float], List[Dict[str, Any]]]:
    top_rerank: Optional[float] = None
    top_dense: Optional[float] = None
    scores_list: List[float] = []
    compact_sources: List[Dict[str, Any]] = []

    for doc in docs[:8]:
        if not isinstance(doc, dict):
            continue
        meta = doc.get("metadata")
        if not isinstance(meta, dict):
            meta = {}

        def _finite(val: Any) -> Optional[float]:
            if val is None or isinstance(val, bool):
                return None
            try:
                f = float(val)
                return round(f, 4) if math.isfinite(f) else None
            except (TypeError, ValueError):
                return None

        r_score = _finite(meta.get("rerank_score"))
        d_score = _finite(meta.get("score"))
        b_score = _finite(meta.get("bm25_score"))
        eff_score = r_score if r_score is not None else d_score
        if eff_score is not None:
            scores_list.append(eff_score)
        if r_score is not None and (top_rerank is None or r_score > top_rerank):
            top_rerank = r_score
        if d_score is not None and (top_dense is None or d_score > top_dense):
            top_dense = d_score

        raw_file = meta.get("source_file") or meta.get("filename") or meta.get("source") or ""
        source_file = str(raw_file).replace("\\", "/").split("/")[-1].strip()
        section_path = str(meta.get("section_path") or meta.get("section_header") or "").strip()
        compact_sources.append(
            {
                "source_file": redact_text(source_file, max_len=120),
                "section_path": redact_text(section_path, max_len=120),
                "rerank_score": r_score,
                "score": d_score,
                "bm25_score": b_score,
                "rerank_mode": str(meta.get("rerank_mode") or ""),
            }
        )

    return top_rerank, top_dense, scores_list, compact_sources


def record_retrieval_observation(
    *,
    query: str,
    docs: Sequence[Dict[str, Any]],
    pass_num: int = 1,
    rewrite_method: str = "",
    hyde_method: str = "",
    trace_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> None:
    """Records redacted retrieval metrics (rerank_score/score/bm25_score/sources) into OTel, snapshot, and Langfuse."""
    try:
        tid = trace_id or _active_trace_id.get() or get_current_trace_id()
        safe_query = redact_text(query, max_len=300)
        top_rerank, top_dense, scores_list, compact_sources = _extract_doc_scores(docs)
        rerank_modes = [s["rerank_mode"] for s in compact_sources if s.get("rerank_mode")]
        rerank_mode = rerank_modes[0] if rerank_modes else ""

        span = global_tracer.start_span(
            name=f"rag.retrieve.pass_{int(pass_num)}",
            trace_id=tid,
            attributes={
                "retrieval.pass": int(pass_num),
                "retrieval.query": safe_query,
                "retrieval.doc_count": len(docs),
                "retrieval.top_rerank_score": top_rerank,
                "retrieval.top_dense_score": top_dense,
                "retrieval.rerank_mode": rerank_mode,
                "retrieval.rewrite_method": rewrite_method,
                "retrieval.hyde_method": hyde_method,
            },
        )
        global_tracer.end_span(span, status="OK")

        record = _ensure_turn_record(trace_id=tid, session_id=session_id)
        obs = {
            "pass_num": int(pass_num),
            "query": safe_query,
            "doc_count": len(docs),
            "top_rerank_score": top_rerank,
            "top_dense_score": top_dense,
            "rerank_mode": rerank_mode,
            "rewrite_method": rewrite_method,
            "hyde_method": hyde_method,
            "sources": compact_sources[:5],
        }
        with _TURN_TRACE_LOCK:
            record["retrievals"].append(obs)
            if top_rerank is not None:
                prev_top = record.get("top_rerank_score")
                record["top_rerank_score"] = top_rerank if prev_top is None else max(float(prev_top), top_rerank)
            if scores_list:
                record["rerank_scores"] = scores_list[:5]
            if compact_sources:
                record["sources"] = compact_sources[:5]
            contexts = [
                redact_text(str(d.get("content") or ""), max_len=1000)
                for d in docs[:5]
                if isinstance(d, dict) and str(d.get("content") or "").strip()
            ]
            if contexts:
                record["contexts"] = contexts

        lf_client = get_langfuse_client()
        if lf_client is not None:
            try:
                lf_client.span(
                    trace_id=tid,
                    name=f"retrieve.pass_{int(pass_num)}",
                    input={"query": safe_query, "rewrite_method": rewrite_method, "hyde_method": hyde_method},
                    output={
                        "doc_count": len(docs),
                        "top_rerank_score": top_rerank,
                        "top_dense_score": top_dense,
                        "sources": compact_sources[:5],
                    },
                    metadata={"rerank_mode": rerank_mode},
                )
            except Exception as exc:
                logger.debug("[Telemetry] Langfuse retrieval span skipped: %s", exc)
    except Exception as exc:
        logger.debug("[Telemetry] record_retrieval_observation degraded cleanly: %s", exc)


def record_generation_observation(
    *,
    model: str,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int = 0,
    cache_hit: bool = False,
    used_fallback: bool = False,
    intent: str = "",
    trace_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> None:
    """Records generation tokens and KV/Semantic cache hit metrics into OTel, snapshot, and Langfuse."""
    try:
        tid = trace_id or _active_trace_id.get() or get_current_trace_id()
        in_tok = max(0, int(input_tokens))
        out_tok = max(0, int(output_tokens))
        cached_tok = max(0, int(cached_tokens))
        is_cache_hit = bool(cache_hit or cached_tok > 0)

        span = global_tracer.start_span(
            name="rag.generate",
            trace_id=tid,
            attributes={
                "llm.model": str(model or "unknown"),
                "llm.input_tokens": in_tok,
                "llm.output_tokens": out_tok,
                "llm.cached_tokens": cached_tok,
                "llm.cache_hit": is_cache_hit,
                "llm.used_fallback": bool(used_fallback),
                "enterprise.intent": str(intent or ""),
            },
        )
        global_tracer.end_span(span, status="OK")

        record = _ensure_turn_record(trace_id=tid, session_id=session_id)
        gen_obs = {
            "model": str(model or "unknown"),
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cached_tokens": cached_tok,
            "cache_hit": is_cache_hit,
            "used_fallback": bool(used_fallback),
        }
        with _TURN_TRACE_LOCK:
            record["generations"].append(gen_obs)
            record["input_tokens"] = int(record.get("input_tokens") or 0) + in_tok
            record["output_tokens"] = int(record.get("output_tokens") or 0) + out_tok
            record["cached_tokens"] = int(record.get("cached_tokens") or 0) + cached_tok
            record["cache_hit"] = bool(record.get("cache_hit")) or is_cache_hit
            if intent and not record.get("intent"):
                record["intent"] = intent

        lf_client = get_langfuse_client()
        if lf_client is not None:
            try:
                lf_client.generation(
                    trace_id=tid,
                    name="generate_node",
                    model=str(model or "unknown"),
                    usage={"input": in_tok, "output": out_tok, "total": in_tok + out_tok},
                    metadata={
                        "cached_tokens": cached_tok,
                        "cache_hit": is_cache_hit,
                        "used_fallback": bool(used_fallback),
                        "intent": intent,
                    },
                )
            except Exception as exc:
                logger.debug("[Telemetry] Langfuse generation span skipped: %s", exc)
    except Exception as exc:
        logger.debug("[Telemetry] record_generation_observation degraded cleanly: %s", exc)


def get_tracing_telemetry_snapshot(limit: int = 20) -> Dict[str, Any]:
    """Returns redacted tracing status and newest-first turn summaries for admin monitoring."""
    safe_limit = max(1, min(int(limit), 100))
    with _TURN_TRACE_LOCK:
        total_traces = max(int(_TOTAL_TURN_TRACES), len(_RECENT_TURN_TRACES))
        items = list(_RECENT_TURN_TRACES)

    items.reverse()
    recent_traces: List[Dict[str, Any]] = []
    for item in items[:safe_limit]:
        recent_traces.append(
            {
                "trace_id": str(item.get("trace_id") or ""),
                "session_id": item.get("session_id"),
                "intent": item.get("intent") or "chat",
                "total_latency_ms": round(float(item.get("total_latency_ms") or 0.0), 2),
                "top_rerank_score": item.get("top_rerank_score"),
                "cached_tokens": int(item.get("cached_tokens") or 0),
                "cache_hit": bool(item.get("cache_hit")),
                "node_count": int(item.get("node_count") or len(item.get("nodes") or [])),
                "faithfulness_score": item.get("faithfulness_score"),
                "faithfulness_alert": bool(item.get("faithfulness_alert")),
                "timestamp": item.get("timestamp"),
            }
        )

    return {
        "otel_enabled": bool(getattr(settings, "OTEL_ENABLED", True)),
        "otel_configured": global_tracer.is_otlp_configured(),
        "langfuse_enabled": bool(getattr(settings, "LANGFUSE_ENABLED", True)),
        "langfuse_configured": is_langfuse_configured(),
        "langfuse_host": sanitize_url_for_display(getattr(settings, "LANGFUSE_HOST", "http://localhost:3000")),
        "total_traces": total_traces,
        "recent_traces": recent_traces,
    }


def clear_turn_traces() -> None:
    """Clears TurnTraceSnapshot ring buffer and counters (for unit test isolation)."""
    global _TOTAL_TURN_TRACES
    with _TURN_TRACE_LOCK:
        _RECENT_TURN_TRACES.clear()
        _ACTIVE_TURN_TRACES.clear()
        _TOTAL_TURN_TRACES = 0


# ---------------------------------------------------------------------------
# LangChain EnterpriseTraceCallbackHandler
# ---------------------------------------------------------------------------

_TRACKED_LANGGRAPH_NODES = frozenset({"router", "retrieve", "agent", "tool", "approval", "generate"})


class EnterpriseTraceCallbackHandler(BaseCallbackHandler):
    """LangChain/LangGraph callback handler bridging node/LLM/tool telemetry to OTel & Langfuse."""

    def __init__(
        self,
        *,
        trace_id: Optional[str] = None,
        session_id: Optional[str] = None,
        thread_id: Optional[str] = None,
        user_id: Optional[str] = None,
        user_query: str = "",
        tracer: Optional[TelemetryTracer] = None,
        langfuse_client: Optional[Any] = None,
    ) -> None:
        super().__init__()
        self.trace_id = trace_id or get_current_trace_id()
        self.session_id = session_id
        self.thread_id = thread_id
        self.user_id = user_id
        self.tracer = tracer or global_tracer
        self._lf_client = langfuse_client
        self._run_spans: Dict[str, Tuple[SpanRecord, Dict[str, Any]]] = {}
        self._llm_runs: Dict[str, Tuple[SpanRecord, Dict[str, Any]]] = {}
        self._tool_runs: Dict[str, Tuple[SpanRecord, Dict[str, Any]]] = {}
        self._root_span: Optional[SpanRecord] = None
        self._lf_trace: Optional[Any] = None
        self._lock = threading.RLock()
        self._started_perf = time.perf_counter()

        self._turn_record = _ensure_turn_record(
            trace_id=self.trace_id,
            session_id=self.session_id,
            thread_id=self.thread_id,
            user_id=self.user_id,
            user_query=user_query,
        )
        self._init_root_trace(user_query=user_query)

    def _active_lf(self) -> Optional[Any]:
        if self._lf_client is not None:
            return self._lf_client
        return get_langfuse_client()

    def _init_root_trace(self, *, user_query: str) -> None:
        try:
            self._root_span = self.tracer.start_span(
                name="langgraph.turn",
                trace_id=self.trace_id,
                attributes={
                    "enterprise.session_id": self.session_id or "",
                    "enterprise.thread_id": self.thread_id or "",
                    "enterprise.user_id": self.user_id or "",
                    "enterprise.query": redact_text(user_query, max_len=300),
                },
            )
        except Exception:
            self._root_span = None

        lf = self._active_lf()
        if lf is not None:
            try:
                self._lf_trace = lf.trace(
                    id=self.trace_id,
                    name="enterprise_chat_turn",
                    user_id=self.user_id or None,
                    session_id=self.session_id or None,
                    input={"query": redact_text(user_query, max_len=1000)},
                    metadata=redact_sensitive_payload(
                        {"thread_id": self.thread_id, "session_id": self.session_id}
                    ),
                )
            except Exception as exc:
                logger.debug("[Telemetry] Langfuse root trace init skipped: %s", exc)
                self._lf_trace = None

    @staticmethod
    def _resolve_node_name(
        serialized: Optional[Dict[str, Any]],
        metadata: Optional[Dict[str, Any]],
        kwargs: Dict[str, Any],
    ) -> str:
        meta = metadata or {}
        if meta.get("langgraph_node"):
            return str(meta["langgraph_node"])
        if kwargs.get("name"):
            return str(kwargs["name"])
        ser = serialized or {}
        if ser.get("name"):
            return str(ser["name"])
        ser_id = ser.get("id")
        if isinstance(ser_id, list) and ser_id:
            return str(ser_id[-1])
        return ""

    def on_chain_start(
        self,
        serialized: Optional[Dict[str, Any]],
        inputs: Any,
        *,
        run_id: Any,
        parent_run_id: Optional[Any] = None,
        tags: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Any:
        try:
            node_name = self._resolve_node_name(serialized, metadata, kwargs)
            if node_name not in _TRACKED_LANGGRAPH_NODES:
                return
            rid = str(run_id)
            safe_in = redact_sensitive_payload(inputs, max_str_len=400)
            span = self.tracer.start_span(
                name=f"langgraph.node.{node_name}",
                trace_id=self.trace_id,
                attributes={
                    "langgraph.node": node_name,
                    "node.input": safe_in,
                },
            )
            lf_span = None
            if self._lf_trace is not None:
                try:
                    lf_span = self._lf_trace.span(name=f"node:{node_name}", input=safe_in)
                except Exception:
                    lf_span = None
            with self._lock:
                self._run_spans[rid] = (
                    span,
                    {
                        "node_name": node_name,
                        "started_perf": time.perf_counter(),
                        "input_summary": safe_in,
                        "lf_span": lf_span,
                    },
                )
        except Exception as exc:
            logger.debug("[Telemetry] on_chain_start ignored: %s", exc)

    def on_chain_end(
        self,
        outputs: Any,
        *,
        run_id: Any,
        parent_run_id: Optional[Any] = None,
        **kwargs: Any,
    ) -> Any:
        try:
            rid = str(run_id)
            with self._lock:
                entry = self._run_spans.pop(rid, None)
            if entry is None:
                return
            span, meta = entry
            node_name = str(meta["node_name"])
            elapsed_ms = round(max(0.0, (time.perf_counter() - float(meta["started_perf"])) * 1000), 2)
            safe_out = redact_sensitive_payload(outputs, max_str_len=500)

            self.tracer.end_span(
                span,
                status="OK",
                attributes={"langgraph.node": node_name, "node.duration_ms": elapsed_ms},
            )

            lf_span = meta.get("lf_span")
            if lf_span is not None:
                try:
                    lf_span.end(output=safe_out)
                except Exception:
                    pass

            node_summary = {
                "node_name": node_name,
                "duration_ms": elapsed_ms,
                "status": "OK",
                "input_summary": meta.get("input_summary"),
                "output_summary": safe_out,
            }
            with _TURN_TRACE_LOCK:
                self._turn_record["nodes"].append(node_summary)
                self._turn_record["node_count"] = len(self._turn_record["nodes"])
                if isinstance(outputs, dict):
                    if outputs.get("intent"):
                        self._turn_record["intent"] = str(outputs["intent"])
                    if isinstance(outputs.get("context"), list) and outputs["context"]:
                        top_r, _, scores_l, compact_src = _extract_doc_scores(outputs["context"])
                        if top_r is not None and self._turn_record.get("top_rerank_score") is None:
                            self._turn_record["top_rerank_score"] = top_r
                        if scores_l and not self._turn_record.get("rerank_scores"):
                            self._turn_record["rerank_scores"] = scores_l
                        if compact_src and not self._turn_record.get("sources"):
                            self._turn_record["sources"] = compact_src
                        if not self._turn_record.get("contexts"):
                            self._turn_record["contexts"] = [
                                redact_text(str(d.get("content") or ""), max_len=1000)
                                for d in outputs["context"][:5]
                                if isinstance(d, dict) and str(d.get("content") or "").strip()
                            ]
        except Exception as exc:
            logger.debug("[Telemetry] on_chain_end ignored: %s", exc)

    def on_chain_error(
        self,
        error: BaseException,
        *,
        run_id: Any,
        parent_run_id: Optional[Any] = None,
        **kwargs: Any,
    ) -> Any:
        try:
            rid = str(run_id)
            with self._lock:
                entry = self._run_spans.pop(rid, None)
            if entry is None:
                return
            span, meta = entry
            err_msg = redact_text(str(error), max_len=400)
            self.tracer.end_span(span, status="ERROR", error=err_msg)
            lf_span = meta.get("lf_span")
            if lf_span is not None:
                try:
                    lf_span.end(level="ERROR", status_message=err_msg)
                except Exception:
                    pass
            with _TURN_TRACE_LOCK:
                self._turn_record["nodes"].append(
                    {
                        "node_name": meta.get("node_name", "unknown"),
                        "duration_ms": round(max(0.0, (time.perf_counter() - float(meta["started_perf"])) * 1000), 2),
                        "status": "ERROR",
                        "error": err_msg,
                    }
                )
                self._turn_record["node_count"] = len(self._turn_record["nodes"])
        except Exception as exc:
            logger.debug("[Telemetry] on_chain_error ignored: %s", exc)

    def _start_llm_tracking(
        self,
        *,
        run_id: Any,
        serialized: Optional[Dict[str, Any]],
        tags: Optional[List[str]],
        metadata: Optional[Dict[str, Any]],
        kwargs: Dict[str, Any],
    ) -> None:
        rid = str(run_id)
        ser = serialized or {}
        inv_params = kwargs.get("invocation_params") or {}
        model_name = (
            inv_params.get("model_name")
            or inv_params.get("model")
            or (ser.get("kwargs") or {}).get("model_name")
            or (ser.get("kwargs") or {}).get("model")
            or ser.get("name")
            or "llm"
        )
        node_name = str((metadata or {}).get("langgraph_node") or "")
        span = self.tracer.start_span(
            name="llm.call",
            trace_id=self.trace_id,
            attributes={
                "llm.model": str(model_name),
                "langgraph.node": node_name,
                "llm.tags": list(tags or []),
            },
        )
        with self._lock:
            self._llm_runs[rid] = (
                span,
                {
                    "model": str(model_name),
                    "node_name": node_name,
                    "tags": list(tags or []),
                    "started_perf": time.perf_counter(),
                },
            )

    def on_llm_start(
        self,
        serialized: Optional[Dict[str, Any]],
        prompts: List[str],
        *,
        run_id: Any,
        parent_run_id: Optional[Any] = None,
        tags: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Any:
        try:
            self._start_llm_tracking(
                run_id=run_id,
                serialized=serialized,
                tags=tags,
                metadata=metadata,
                kwargs=kwargs,
            )
        except Exception as exc:
            logger.debug("[Telemetry] on_llm_start ignored: %s", exc)

    def on_chat_model_start(
        self,
        serialized: Optional[Dict[str, Any]],
        messages: List[List[BaseMessage]],
        *,
        run_id: Any,
        parent_run_id: Optional[Any] = None,
        tags: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Any:
        try:
            self._start_llm_tracking(
                run_id=run_id,
                serialized=serialized,
                tags=tags,
                metadata=metadata,
                kwargs=kwargs,
            )
        except Exception as exc:
            logger.debug("[Telemetry] on_chat_model_start ignored: %s", exc)

    def on_llm_end(
        self,
        response: Any,
        *,
        run_id: Any,
        parent_run_id: Optional[Any] = None,
        **kwargs: Any,
    ) -> Any:
        try:
            rid = str(run_id)
            with self._lock:
                entry = self._llm_runs.pop(rid, None)
            if entry is None:
                return
            span, meta = entry
            elapsed_ms = round(max(0.0, (time.perf_counter() - float(meta["started_perf"])) * 1000), 2)

            in_tok = 0
            out_tok = 0
            cached_tok = 0
            cache_hit = False
            model_name = str(meta.get("model") or "llm")

            llm_output = getattr(response, "llm_output", None)
            if isinstance(llm_output, dict):
                token_usage = llm_output.get("token_usage") or llm_output.get("usage") or {}
                if isinstance(token_usage, dict):
                    in_tok = int(token_usage.get("prompt_tokens") or token_usage.get("input_tokens") or 0)
                    out_tok = int(token_usage.get("completion_tokens") or token_usage.get("output_tokens") or 0)
                    details = token_usage.get("prompt_tokens_details") or token_usage.get("input_token_details") or {}
                    if isinstance(details, dict):
                        cached_tok = int(details.get("cached_tokens") or details.get("cache_read") or 0)
                    cached_tok = max(cached_tok, int(token_usage.get("prompt_cache_hit_tokens") or 0))
                if llm_output.get("model_name"):
                    model_name = str(llm_output["model_name"])

            generations = getattr(response, "generations", None) or []
            if generations and isinstance(generations[0], list) and generations[0]:
                first_gen = generations[0][0]
                msg = getattr(first_gen, "message", None)
                if msg is not None:
                    from backend.core.llm import extract_token_usage

                    parsed = extract_token_usage(msg)
                    in_tok = max(in_tok, parsed["input_tokens"])
                    out_tok = max(out_tok, parsed["output_tokens"])
                    cached_tok = max(cached_tok, parsed["cached_tokens"])
                    resp_meta = getattr(msg, "response_metadata", None) or {}
                    if isinstance(resp_meta, dict):
                        if resp_meta.get("cached"):
                            cache_hit = True
                        if resp_meta.get("model_name"):
                            model_name = str(resp_meta["model_name"])

            if cached_tok > 0:
                cache_hit = True

            self.tracer.end_span(
                span,
                status="OK",
                attributes={
                    "llm.model": model_name,
                    "llm.input_tokens": in_tok,
                    "llm.output_tokens": out_tok,
                    "llm.cached_tokens": cached_tok,
                    "llm.cache_hit": cache_hit,
                    "llm.latency_ms": elapsed_ms,
                },
            )

            if self._lf_trace is not None:
                try:
                    self._lf_trace.generation(
                        name=f"llm:{meta.get('node_name') or 'call'}",
                        model=model_name,
                        usage={"input": in_tok, "output": out_tok, "total": in_tok + out_tok},
                        metadata={
                            "cached_tokens": cached_tok,
                            "cache_hit": cache_hit,
                            "latency_ms": elapsed_ms,
                            "tags": meta.get("tags") or [],
                        },
                    )
                except Exception:
                    pass
        except Exception as exc:
            logger.debug("[Telemetry] on_llm_end ignored: %s", exc)

    def on_llm_error(
        self,
        error: BaseException,
        *,
        run_id: Any,
        parent_run_id: Optional[Any] = None,
        **kwargs: Any,
    ) -> Any:
        try:
            rid = str(run_id)
            with self._lock:
                entry = self._llm_runs.pop(rid, None)
            if entry is not None:
                span, _ = entry
                self.tracer.end_span(span, status="ERROR", error=redact_text(str(error), max_len=400))
        except Exception:
            pass

    def on_tool_start(
        self,
        serialized: Optional[Dict[str, Any]],
        input_str: str,
        *,
        run_id: Any,
        parent_run_id: Optional[Any] = None,
        tags: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        inputs: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Any:
        try:
            rid = str(run_id)
            tname = str((serialized or {}).get("name") or kwargs.get("name") or "tool")
            safe_in = redact_sensitive_payload(inputs if inputs is not None else input_str, max_str_len=400)
            span = self.tracer.start_span(
                name=f"tool.{tname}",
                trace_id=self.trace_id,
                attributes={"tool.name": tname, "tool.input": safe_in},
            )
            lf_span = None
            if self._lf_trace is not None:
                try:
                    lf_span = self._lf_trace.span(name=f"tool:{tname}", input=safe_in)
                except Exception:
                    lf_span = None
            with self._lock:
                self._tool_runs[rid] = (span, {"tool_name": tname, "lf_span": lf_span})
        except Exception:
            pass

    def on_tool_end(
        self,
        output: Any,
        *,
        run_id: Any,
        parent_run_id: Optional[Any] = None,
        **kwargs: Any,
    ) -> Any:
        try:
            rid = str(run_id)
            with self._lock:
                entry = self._tool_runs.pop(rid, None)
            if entry is None:
                return
            span, meta = entry
            safe_out = redact_sensitive_payload(output, max_str_len=500)
            self.tracer.end_span(span, status="OK", attributes={"tool.output": safe_out})
            lf_span = meta.get("lf_span")
            if lf_span is not None:
                try:
                    lf_span.end(output=safe_out)
                except Exception:
                    pass
        except Exception:
            pass

    def on_tool_error(
        self,
        error: BaseException,
        *,
        run_id: Any,
        parent_run_id: Optional[Any] = None,
        **kwargs: Any,
    ) -> Any:
        try:
            rid = str(run_id)
            with self._lock:
                entry = self._tool_runs.pop(rid, None)
            if entry is None:
                return
            span, meta = entry
            err_msg = redact_text(str(error), max_len=400)
            self.tracer.end_span(span, status="ERROR", error=err_msg)
            lf_span = meta.get("lf_span")
            if lf_span is not None:
                try:
                    lf_span.end(level="ERROR", status_message=err_msg)
                except Exception:
                    pass
        except Exception:
            pass

    def finalize(
        self,
        *,
        final_answer: str = "",
        contexts: Optional[Sequence[Dict[str, Any]]] = None,
        sources: Optional[Sequence[Dict[str, Any]]] = None,
        prompt: str = "",
        intent: Optional[str] = None,
        message_id: Optional[str] = None,
        status: str = "OK",
        error: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Finalizes TurnTraceSnapshot, ends root span, and updates Langfuse trace cleanly."""
        elapsed_ms = round(max(0.0, (time.perf_counter() - self._started_perf) * 1000), 2)
        safe_answer = redact_text(final_answer, max_len=1500)
        safe_prompt = redact_text(prompt, max_len=1200)

        with _TURN_TRACE_LOCK:
            self._turn_record["total_latency_ms"] = elapsed_ms
            if safe_prompt:
                self._turn_record["prompt"] = safe_prompt
            if safe_answer:
                self._turn_record["llm_output"] = safe_answer
            if intent:
                self._turn_record["intent"] = str(intent)
            if message_id:
                self._turn_record["message_id"] = str(message_id)
            if contexts is not None:
                top_r, _, scores_l, compact_src = _extract_doc_scores(contexts)
                ctx_texts = [
                    redact_text(str(d.get("content") or ""), max_len=1000)
                    for d in contexts[:5]
                    if isinstance(d, dict) and str(d.get("content") or "").strip()
                ]
                if ctx_texts:
                    self._turn_record["contexts"] = ctx_texts
                if top_r is not None:
                    self._turn_record["top_rerank_score"] = top_r
                if scores_l:
                    self._turn_record["rerank_scores"] = scores_l
                if not sources and compact_src:
                    self._turn_record["sources"] = compact_src
            if sources:
                redacted_sources = redact_sensitive_payload(list(sources)[:5], max_str_len=240)
                if isinstance(redacted_sources, list):
                    self._turn_record["sources"] = redacted_sources

        if self._root_span is not None:
            try:
                self.tracer.end_span(
                    self._root_span,
                    status=status,
                    error=error,
                    attributes={
                        "enterprise.intent": self._turn_record.get("intent") or "",
                        "enterprise.total_latency_ms": elapsed_ms,
                        "enterprise.cached_tokens": int(self._turn_record.get("cached_tokens") or 0),
                        "enterprise.cache_hit": bool(self._turn_record.get("cache_hit")),
                    },
                )
            except Exception:
                pass
            self._root_span = None

        if self._lf_trace is not None:
            try:
                self._lf_trace.update(
                    output={"answer": safe_answer},
                    metadata={
                        "intent": self._turn_record.get("intent"),
                        "total_latency_ms": elapsed_ms,
                        "top_rerank_score": self._turn_record.get("top_rerank_score"),
                        "cached_tokens": self._turn_record.get("cached_tokens"),
                        "cache_hit": self._turn_record.get("cache_hit"),
                    },
                )
            except Exception:
                pass

        return _commit_turn_record(self._turn_record)


# ---------------------------------------------------------------------------
# Post-Stream Async Reference-Free Faithfulness Evaluation (< 0.7 Alerting)
# ---------------------------------------------------------------------------

_FAITHFULNESS_TASKS_LOCK = threading.RLock()
_FAITHFULNESS_TASKS: Dict[str, asyncio.Task[Optional[Dict[str, Any]]]] = {}

_FAITH_REFUSAL_PHRASES = (
    "未在知识库中检索到",
    "暂未在知识库中检索到",
    "暂无直接命中",
    "暂无直接依据",
    "超出当前企业知识库范围",
    "制度未提及",
    "无相关规定",
    "未查到相关规定",
    "知识库中未包含",
    "无法在当前知识库中找到",
    "未发现与用户提问直接匹配",
)
_FAITH_CLAUSE_SPLIT_RE = re.compile(r"[。！？；\n]+")
_FAITH_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")
_FAITH_ACRONYM_RE = re.compile(r"\b[A-Z]{2,}[A-Z0-9-]*\b")
_FAITH_AMOUNT_RE = re.compile(r"\d+(?:[.,]\d+)?\s*(?:元|天|工作日|小时|分钟|%|折|万|年|个月|次|美元|人民币)")
_FAITH_CITATION_LINE_RE = re.compile(r"(?m)^\s*【依据制度】.*$")
_FAITH_QUOTED_ECHO_RE = re.compile(r"「[^」]*」")
_FAITH_BOILERPLATE_RE = re.compile(r"^(?:根据企业权威制度（[^）]*）相关规定：|根据企业制度知识库检索结果：)\s*")
_FAITH_LIST_PREFIX_RE = re.compile(r"^\s*(?:[-*]|\d+[.、)])\s*")
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

_REF_FREE_JUDGE_PROMPT = (
    "你是企业 RAG 在线忠实度核验裁判。请仅依据提供的检索证据(contexts)，"
    "对助手回答(answer)执行无参考(reference-free)事实核验，不依赖标准答案。\n"
    "输出必须是合法 JSON 对象：\n"
    '{"faithfulness_claims": [{"claim": "事实声明", "supported": 0 或 1}]}\n'
    "规则：\n"
    "1. 将 answer 拆解为独立事实声明（忽略礼貌语与纯引用标题）。\n"
    "2. 若声明中的主体、条件、数字、部门或流程在 contexts 中有明确依据则 supported=1，否则 supported=0。\n"
    "3. 若 answer 诚实说明知识库未检索到依据且未编造具体数字或规定，输出 "
    '[{"claim": "refusal_without_fabrication", "supported": 1}]。\n'
    "4. 若 contexts 为空但 answer 提供了具体规定或数字，必须标为 supported=0。\n"
    "严禁输出 JSON 以外的文字。"
)


def _tokenize_simple(text: str) -> List[str]:
    if not text:
        return []
    return re.findall(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]", text.lower())


def _score_reference_free_lexical(
    *,
    question: str,
    answer: str,
    contexts: Sequence[str],
) -> Dict[str, Any]:
    """Deterministic zero-network reference-free faithfulness fallback (0/1 atomic claims)."""
    clean_answer = re.sub(r"^\[(?:Chat|RAG|Tool)\s*Answer\]:\s*", "", (answer or "").strip(), flags=re.IGNORECASE)
    combined_ctx = "\n".join(c for c in contexts if isinstance(c, str) and c.strip())

    stripped_no_cit = _FAITH_CITATION_LINE_RE.sub("", clean_answer)
    stripped_no_echo = _FAITH_QUOTED_ECHO_RE.sub("", stripped_no_cit)
    has_refusal_phrase = any(p in clean_answer for p in _FAITH_REFUSAL_PHRASES)
    has_policy_amounts = bool(_FAITH_AMOUNT_RE.search(stripped_no_echo))
    is_refusal = has_refusal_phrase and not has_policy_amounts

    ctx_numbers = set(_FAITH_NUMBER_RE.findall(re.sub(r"(?<=\d),(?=\d{3}\b)", "", combined_ctx)))
    ctx_acronyms = set(tok for tok in _FAITH_ACRONYM_RE.findall(combined_ctx) if tok not in {"RAG", "CHAT", "TOOL"})
    ctx_tokens = set(_tokenize_simple(combined_ctx))
    q_numbers = set(_FAITH_NUMBER_RE.findall(re.sub(r"(?<=\d),(?=\d{3}\b)", "", question or "")))

    claims: List[Dict[str, Any]] = []
    if is_refusal:
        ref_nums = _FAITH_NUMBER_RE.findall(re.sub(r"(?<=\d),(?=\d{3}\b)", "", stripped_no_echo))
        fabricated = [n for n in ref_nums if n not in ctx_numbers and n not in q_numbers]
        if fabricated:
            claims.append({"claim": "refusal_with_ungrounded_numbers", "supported": 0})
        else:
            claims.append({"claim": "refusal_without_fabrication", "supported": 1})
    elif not combined_ctx or not clean_answer:
        claims.append({"claim": "empty_context_or_answer", "supported": 0})
    else:
        body = _FAITH_BOILERPLATE_RE.sub("", stripped_no_cit).replace("**", "")
        clauses: List[str] = []
        for raw in _FAITH_CLAUSE_SPLIT_RE.split(body):
            part = _FAITH_LIST_PREFIX_RE.sub("", raw.strip())
            if part and _tokenize_simple(part):
                clauses.append(part)
        if not clauses:
            claims.append({"claim": "no_verifiable_claim", "supported": 0})
        for clause in clauses:
            c_nums = _FAITH_NUMBER_RE.findall(re.sub(r"(?<=\d),(?=\d{3}\b)", "", clause))
            c_acrs = [t for t in _FAITH_ACRONYM_RE.findall(clause) if t not in {"RAG", "CHAT", "TOOL"}]
            c_toks = set(_tokenize_simple(clause))
            nums_ok = all(n in ctx_numbers for n in c_nums)
            acrs_ok = all(a in ctx_acronyms for a in c_acrs)
            overlap = (len(c_toks & ctx_tokens) / len(c_toks)) if c_toks else 0.0
            verdict = 1 if (nums_ok and acrs_ok and overlap >= 0.55) else 0
            claims.append({"claim": clause[:120], "supported": verdict})

    score = round(sum(c["supported"] for c in claims) / len(claims), 4) if claims else 0.0
    unsupported = [c["claim"] for c in claims if c["supported"] == 0]
    reason = f"unsupported_claims={len(unsupported)}" if unsupported else "all_claims_supported"
    return {
        "score": score,
        "claims": claims,
        "judge_provenance": "lexical_entailment_fallback",
        "reason": reason,
    }


def _parse_ref_free_judge_json(raw_text: str) -> Optional[List[Dict[str, Any]]]:
    cleaned = _THINK_BLOCK_RE.sub("", raw_text or "").strip()
    cleaned = _CODE_FENCE_RE.sub("", cleaned).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        payload = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    raw_claims = payload.get("faithfulness_claims")
    if not isinstance(raw_claims, list) or not raw_claims:
        return None

    parsed: List[Dict[str, Any]] = []
    for item in raw_claims:
        if not isinstance(item, dict):
            return None
        sup = item.get("supported")
        if isinstance(sup, bool):
            verdict: Optional[int] = 1 if sup else 0
        elif isinstance(sup, (int, float)) and sup in (0, 1):
            verdict = int(sup)
        elif isinstance(sup, str) and sup.strip().lower() in ("0", "1", "true", "false"):
            verdict = 1 if sup.strip().lower() in ("1", "true") else 0
        else:
            verdict = None
        if verdict is None:
            return None
        parsed.append({"claim": str(item.get("claim") or "")[:140], "supported": verdict})
    return parsed


def _collect_async_clients_from_llm(llm_obj: Any) -> List[Any]:
    clients: List[Any] = []
    for candidate in (llm_obj, getattr(llm_obj, "primary_model", None)):
        if candidate is None:
            continue
        client = getattr(candidate, "http_async_client", None)
        if client is not None and hasattr(client, "aclose") and all(x is not client for x in clients):
            clients.append(client)
    return clients


def _supports_config_kwarg(fn: Any) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return True
    return "config" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


async def evaluate_reference_free_faithfulness(
    *,
    trace_id: str,
    question: str,
    answer: str,
    contexts: Sequence[str],
    session_id: Optional[str] = None,
    threshold: Optional[float] = None,
    timeout_sec: Optional[float] = None,
    mode: str = "auto",
    judge_llm: Optional[Any] = None,
) -> Dict[str, Any]:
    """Evaluates reference-free faithfulness asynchronously after WS stream completion.

    Uses non-thinking `get_eval_judge_llm` with `callbacks=[]` and strict `asyncio.wait_for`
    timeout, cleanly closing non-pooled HTTP clients and falling back to deterministic
    `lexical_entailment_fallback`. Emits `< 0.7` `faithfulness_low` alerts to Prometheus,
    OTel spans, TurnTraceSnapshot, and Langfuse scores.
    """
    eff_threshold = float(
        threshold if threshold is not None else getattr(settings, "FAITHFULNESS_ALERT_THRESHOLD", 0.7)
    )
    eff_timeout = max(
        0.1,
        float(timeout_sec if timeout_sec is not None else getattr(settings, "FAITHFULNESS_JUDGE_TIMEOUT", 5.0)),
    )
    normalized_mode = (mode or "auto").strip().lower()

    active_judge = judge_llm
    if active_judge is None and normalized_mode not in ("local_fallback", "offline"):
        try:
            from backend.core.llm import get_eval_judge_llm

            active_judge = get_eval_judge_llm(timeout_sec=eff_timeout, max_tokens=512)
        except Exception as exc:
            logger.debug("[FaithfulnessQA] Unable to build eval judge LLM (%s); using lexical fallback.", exc)
            active_judge = None

    eval_res: Optional[Dict[str, Any]] = None
    if active_judge is not None:
        clients = _collect_async_clients_from_llm(active_judge)
        model_name = (
            getattr(active_judge, "model_name", None)
            or getattr(active_judge, "model", None)
            or str(getattr(settings, "LLM_MODEL", "eval_judge_llm"))
        )
        ctx_block = "\n---\n".join(redact_text(c, max_len=1000) for c in contexts[:5]) if contexts else "(empty)"
        safe_q = redact_text(question, max_len=600)
        safe_a = redact_text(answer, max_len=1400)
        prompt_messages: List[BaseMessage] = [
            SystemMessage(content=_REF_FREE_JUDGE_PROMPT),
            HumanMessage(content=f"question: {safe_q}\ncontexts:\n{ctx_block}\n\nanswer:\n{safe_a}\n"),
        ]
        try:
            invoke_fn = active_judge.ainvoke

            async def _invoke() -> Any:
                if _supports_config_kwarg(invoke_fn):
                    return await invoke_fn(
                        prompt_messages,
                        config={"callbacks": [], "tags": ["internal_faithfulness_judge"]},
                    )
                return await invoke_fn(prompt_messages)

            response = await asyncio.wait_for(_invoke(), timeout=eff_timeout)
            raw_content = response.content if hasattr(response, "content") else response
            raw_str = raw_content if isinstance(raw_content, str) else str(raw_content)
            parsed_claims = _parse_ref_free_judge_json(raw_str)
            if parsed_claims is not None:
                score = round(sum(c["supported"] for c in parsed_claims) / len(parsed_claims), 4)
                unsupported = [c["claim"] for c in parsed_claims if c["supported"] == 0]
                eval_res = {
                    "score": score,
                    "claims": parsed_claims,
                    "judge_provenance": f"llm:{model_name}",
                    "reason": f"unsupported_claims={len(unsupported)}" if unsupported else "all_claims_supported",
                }
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("[FaithfulnessQA] LLM judge fallback triggered (%s: %s)", type(exc).__name__, exc)
        finally:
            for client in clients:
                await close_if_not_pooled(client)

    if eval_res is None:
        eval_res = _score_reference_free_lexical(
            question=question,
            answer=answer,
            contexts=contexts,
        )

    score_val = float(eval_res["score"])
    alert_triggered = score_val < eff_threshold
    alert_tag = "faithfulness_low" if alert_triggered else None

    if alert_triggered:
        logger.warning(
            "[FaithfulnessAlert] trace_id=%s score=%.4f < threshold=%.2f tag=faithfulness_low provenance=%s",
            trace_id,
            score_val,
            eff_threshold,
            eval_res["judge_provenance"],
        )

    sample_entry = record_faithfulness_sample(
        trace_id=trace_id,
        session_id=session_id,
        question=question,
        score=score_val,
        threshold=eff_threshold,
        judge_provenance=str(eval_res["judge_provenance"]),
        alert_tag=alert_tag,
        reason=str(eval_res.get("reason") or ""),
    )

    span = global_tracer.start_span(
        name="rag.faithfulness.evaluate",
        trace_id=trace_id,
        attributes={
            "faithfulness.score": score_val,
            "faithfulness.threshold": eff_threshold,
            "faithfulness.alert_triggered": alert_triggered,
            "alert_tag": alert_tag or "",
            "faithfulness.judge_provenance": eval_res["judge_provenance"],
        },
    )
    if alert_triggered:
        global_tracer.add_span_event(
            span,
            "faithfulness_low",
            {"score": score_val, "threshold": eff_threshold, "alert_tag": "faithfulness_low"},
        )
    global_tracer.end_span(span, status="OK")

    with _TURN_TRACE_LOCK:
        target = _ACTIVE_TURN_TRACES.get(trace_id)
        if target is None:
            for item in reversed(_RECENT_TURN_TRACES):
                if item.get("trace_id") == trace_id:
                    target = item
                    break
        if target is not None:
            target["faithfulness_score"] = score_val
            target["faithfulness_alert"] = alert_triggered
            if alert_tag and alert_tag not in target["alert_tags"]:
                target["alert_tags"].append(alert_tag)
    try:
        from backend.core.telemetry_store import enqueue_trace_faithfulness

        enqueue_trace_faithfulness(trace_id, score_val, alert_triggered)
    except Exception as exc:
        logger.debug("[Telemetry] enqueue_trace_faithfulness skipped: %s", exc)

    lf_client = get_langfuse_client()
    if lf_client is not None:
        try:
            lf_client.score(
                trace_id=trace_id,
                name="faithfulness",
                value=score_val,
                comment="faithfulness_low" if alert_triggered else "ok",
            )
        except Exception as exc:
            logger.debug("[Telemetry] Langfuse faithfulness score skipped: %s", exc)

    return {
        **sample_entry,
        "claims": eval_res["claims"],
        "estimated_answer_tokens": estimate_token_count(answer),
    }


def schedule_post_stream_faithfulness(
    *,
    trace_id: str,
    question: str,
    answer: str,
    contexts: Sequence[str],
    session_id: Optional[str] = None,
    intent: str = "",
    force_sample: bool = False,
    sampling_rate: Optional[float] = None,
    threshold: Optional[float] = None,
    judge_llm: Optional[Any] = None,
) -> Optional[asyncio.Task[Optional[Dict[str, Any]]]]:
    """Schedules non-blocking post-stream reference-free faithfulness sampling without delaying TTFT."""
    if not (answer or "").strip():
        return None
    if not force_sample and not bool(getattr(settings, "FAITHFULNESS_SAMPLING_ENABLED", True)):
        return None

    has_ctx = any(isinstance(c, str) and c.strip() for c in contexts)
    if not force_sample and not has_ctx and intent not in ("retrieve", "agent", "rag"):
        return None

    rate = float(
        sampling_rate if sampling_rate is not None else getattr(settings, "FAITHFULNESS_SAMPLING_RATE", 0.25)
    )
    if not force_sample:
        if rate <= 0.0:
            return None
        if rate < 1.0 and random.random() >= rate:
            return None

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return None

    task_key = f"{trace_id}:{uuid.uuid4().hex[:6]}"
    ctx_snapshot = [str(c) for c in contexts[:6] if isinstance(c, str)]

    async def _run() -> Optional[Dict[str, Any]]:
        try:
            return await evaluate_reference_free_faithfulness(
                trace_id=trace_id,
                session_id=session_id,
                question=question,
                answer=answer,
                contexts=ctx_snapshot,
                threshold=threshold,
                judge_llm=judge_llm,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("[FaithfulnessQA] Post-stream evaluation failed cleanly: %s", exc)
            return None

    task: asyncio.Task[Optional[Dict[str, Any]]] = asyncio.create_task(_run())
    with _FAITHFULNESS_TASKS_LOCK:
        _FAITHFULNESS_TASKS[task_key] = task

    def _cleanup(done_task: asyncio.Task[Optional[Dict[str, Any]]]) -> None:
        with _FAITHFULNESS_TASKS_LOCK:
            if _FAITHFULNESS_TASKS.get(task_key) is done_task:
                _FAITHFULNESS_TASKS.pop(task_key, None)
        if not done_task.cancelled():
            try:
                done_task.exception()
            except Exception:
                pass

    task.add_done_callback(_cleanup)
    return task


async def aclose_faithfulness_tasks(timeout_sec: float = 1.5) -> None:
    """Awaits or cancels pending post-stream faithfulness tasks cleanly on shutdown."""
    with _FAITHFULNESS_TASKS_LOCK:
        pending = [t for t in _FAITHFULNESS_TASKS.values() if not t.done()]
        _FAITHFULNESS_TASKS.clear()

    if not pending:
        return

    done, still_pending = await asyncio.wait(pending, timeout=max(0.05, float(timeout_sec)))
    for task in done:
        if not task.cancelled():
            try:
                task.exception()
            except Exception:
                pass
    for task in still_pending:
        task.cancel()
    if still_pending:
        await asyncio.gather(*still_pending, return_exceptions=True)


def shutdown_telemetry() -> None:
    """Flushes and shuts down Langfuse SDK client and OpenTelemetry TracerProvider."""
    global _LANGFUSE_CLIENT
    with _LANGFUSE_LOCK:
        client = _LANGFUSE_CLIENT
        if not _LANGFUSE_CUSTOM_OVERRIDE:
            _LANGFUSE_CLIENT = None
    if client is not None:
        try:
            if hasattr(client, "flush"):
                client.flush()
            if hasattr(client, "shutdown"):
                client.shutdown()
        except Exception as exc:
            logger.debug("[Telemetry] Langfuse shutdown ignored: %s", exc)

    global_tracer.shutdown()


__all__ = [
    "SpanRecord",
    "TelemetryTracer",
    "global_tracer",
    "attach_test_span_exporter",
    "get_current_trace_id",
    "get_current_span_id",
    "set_trace_context",
    "clear_trace_context",
    "trace_span",
    "TracingMiddleware",
    "redact_text",
    "redact_sensitive_payload",
    "sanitize_url_for_display",
    "is_langfuse_configured",
    "set_langfuse_client",
    "get_langfuse_client",
    "report_feedback_score_to_langfuse",
    "EnterpriseTraceCallbackHandler",
    "find_turn_trace",
    "update_turn_trace_message_id",
    "record_retrieval_observation",
    "record_generation_observation",
    "get_tracing_telemetry_snapshot",
    "clear_turn_traces",
    "evaluate_reference_free_faithfulness",
    "schedule_post_stream_faithfulness",
    "aclose_faithfulness_tasks",
    "shutdown_telemetry",
]

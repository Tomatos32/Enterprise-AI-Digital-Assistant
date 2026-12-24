"""Prometheus Metrics Collector & Sanitized Tool Audit Buffer for Enterprise AI Digital Assistant.

Defines production-grade Prometheus metrics for LLM token usage, TTFT latency,
cache hits/misses, active WebSocket connections, Celery queue depth, and tool
execution telemetry/audits.
"""

from collections import deque
from datetime import datetime, timezone
import math
import re
import threading
from typing import Any, Deque, Dict, List, Optional, Sequence, Tuple, Union
import uuid
from prometheus_client import (
    Counter,
    Gauge,
    Histogram,
    generate_latest,
    CONTENT_TYPE_LATEST,
    REGISTRY,
)

from backend.core.telemetry_store import enqueue_event

# 1. LLM Token Usage Counter
llm_token_total = Counter(
    "llm_token_total",
    "Total number of tokens consumed by LLM models",
    ["model", "type"],  # label 'type': 'input' or 'output'
)

llm_cached_tokens_total = Counter(
    "llm_cached_tokens_total",
    "Total number of KV prefix cached input tokens reported by LLM providers",
    ["model"],
)

# 2. Time to First Token (TTFT) Histogram (seconds)
llm_time_to_first_token_seconds = Histogram(
    "llm_time_to_first_token_seconds",
    "Time to first token (TTFT) latency for LLM streaming responses in seconds",
    buckets=(0.02, 0.05, 0.1, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 5.0, 10.0),
)

# 3. Prompt Cache Hit / Miss Counters
prompt_cache_hits_total = Counter(
    "prompt_cache_hits_total",
    "Total number of LLM prompt cache hits",
)

prompt_cache_misses_total = Counter(
    "prompt_cache_misses_total",
    "Total number of LLM prompt cache misses",
)

# 4. Active WebSocket Connections Gauge
active_websocket_connections = Gauge(
    "active_websocket_connections",
    "Current number of active real-time WebSocket client connections",
)

# 5. Celery Queue Depth Gauge
celery_queue_depth = Gauge(
    "celery_queue_depth",
    "Current depth / pending task count in Celery worker queues",
)

# 6. Tool Execution Counters & Latency Histogram
tool_executions_total = Counter(
    "tool_executions_total",
    "Total number of business and RAG tool invocations",
    ["tool_name", "status"],  # label 'status': 'success' or 'error'
)

tool_execution_duration_seconds = Histogram(
    "tool_execution_duration_seconds",
    "Execution duration of registered tools in seconds",
    ["tool_name"],
    buckets=(0.005, 0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

# 7. Post-Stream Online Reference-Free Faithfulness Metrics & Alert Counters
rag_faithfulness_samples_total = Counter(
    "rag_faithfulness_samples_total",
    "Total number of post-stream online faithfulness evaluations",
    ["status", "provenance"],  # status: 'ok' | 'alert'
)

rag_faithfulness_score = Histogram(
    "rag_faithfulness_score",
    "Distribution of post-stream online reference-free faithfulness scores",
    buckets=(0.0, 0.25, 0.5, 0.65, 0.7, 0.8, 0.9, 1.0),
)

rag_faithfulness_low_alerts_total = Counter(
    "rag_faithfulness_low_alerts_total",
    "Total number of online faithfulness scores falling below alert threshold",
)

# Thread-safe bounded ring buffer for sanitized recent tool execution audits
_TOOL_AUDIT_LOCK = threading.RLock()
_RECENT_TOOL_AUDITS: Deque[Dict[str, Any]] = deque(maxlen=200)
_SECRET_SNIPPET_RE = re.compile(
    r"((?:sk-lf-|pk-lf-|sk-)[a-zA-Z0-9_\-]{8,}|Bearer\s+[a-zA-Z0-9_\-\.]{12,})",
    re.IGNORECASE,
)

# Thread-safe ring buffer for online faithfulness sampling & low-score alerts
_FAITHFULNESS_LOCK = threading.RLock()
_FAITHFULNESS_STATS: Dict[str, Any] = {
    "total_sampled": 0,
    "low_score_alerts": 0,
    "score_sum": 0.0,
}
_RECENT_FAITHFULNESS_SAMPLES: Deque[Dict[str, Any]] = deque(maxlen=200)
_RECENT_FAITHFULNESS_ALERTS: Deque[Dict[str, Any]] = deque(maxlen=100)
_FAITH_PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_FAITH_ID_RE = re.compile(r"(?<!\d)([1-9]\d{5})\d{8}(\d{3}[\dXx])(?!\d)")
_FAITH_EMAIL_RE = re.compile(r"(?i)\b([a-zA-Z0-9_.+-])[a-zA-Z0-9_.+-]*@([a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+)\b")


def _sanitize_audit_summary(summary: str) -> str:
    """Redacts any credential-like pattern from audit summaries."""
    cleaned = (summary or "").strip()
    if not cleaned:
        return ""
    return _SECRET_SNIPPET_RE.sub("[REDACTED]", cleaned)[:180]


def estimate_token_count(text: str) -> int:
    """Estimates token count for mixed CJK and Latin text safely."""
    if not text:
        return 0
    cleaned = text.strip()
    if not cleaned:
        return 0
    cjk_chars = sum(1 for c in cleaned if "一" <= c <= "鿿")
    non_cjk_len = len(cleaned) - cjk_chars
    return max(1, cjk_chars + max(0, non_cjk_len // 4))


def record_llm_tokens(model: str, token_type: str, count: Union[int, float] = 1) -> None:
    """Record LLM token consumption by model and type (input/output)."""
    if count <= 0:
        return
    norm_type = "output" if str(token_type).lower() == "output" else "input"
    norm_model = str(model or "unknown")
    llm_token_total.labels(model=norm_model, type=norm_type).inc(count)
    enqueue_event(
        category="llm_tokens",
        name=norm_model,
        status=norm_type,
        metric_value=float(count),
    )


def record_llm_cached_tokens(model: str, count: Union[int, float] = 0) -> None:
    """Record provider-reported KV prefix cached input tokens by model."""
    if not count or count <= 0:
        return
    norm_model = str(model or "unknown")
    llm_cached_tokens_total.labels(model=norm_model).inc(count)
    enqueue_event(
        category="llm_tokens",
        name=norm_model,
        status="cached",
        metric_value=float(count),
    )


def record_ttft(seconds: float) -> None:
    """Record Time to First Token (TTFT) in seconds."""
    safe_sec = max(0.0, float(seconds))
    llm_time_to_first_token_seconds.observe(safe_sec)
    enqueue_event(
        category="ttft",
        name="runtime",
        status="ok",
        metric_value=safe_sec,
        latency_ms=round(safe_sec * 1000.0, 2),
    )


def record_cache_hit(count: int = 1) -> None:
    """Increment prompt cache hit counter."""
    prompt_cache_hits_total.inc(count)
    if count > 0:
        enqueue_event(
            category="prompt_cache",
            name="prompt_cache",
            status="hit",
            metric_value=float(count),
        )


def record_cache_miss(count: int = 1) -> None:
    """Increment prompt cache miss counter."""
    prompt_cache_misses_total.inc(count)
    if count > 0:
        enqueue_event(
            category="prompt_cache",
            name="prompt_cache",
            status="miss",
            metric_value=float(count),
        )


def set_active_ws_connections(count: int) -> None:
    """Set the number of active WebSocket connections."""
    active_websocket_connections.set(max(0, int(count)))


def inc_active_ws_connections() -> None:
    """Increment active WebSocket connections count by 1."""
    active_websocket_connections.inc()


def dec_active_ws_connections() -> None:
    """Decrement active WebSocket connections count by 1."""
    active_websocket_connections.dec()


def set_celery_queue_depth(depth: int) -> None:
    """Set current Celery queue depth."""
    celery_queue_depth.set(depth)


def record_tool_execution(
    tool_name: str,
    status: str,
    duration_seconds: float,
    summary: str = "",
) -> None:
    """Records tool invocation Prometheus counters/histogram and sanitized audit metadata."""
    normalized_status = "error" if str(status).lower() in ("error", "failed", "failure") else "success"
    elapsed = max(0.0, float(duration_seconds))

    tool_executions_total.labels(tool_name=tool_name, status=normalized_status).inc()
    tool_execution_duration_seconds.labels(tool_name=tool_name).observe(elapsed)

    audit_entry: Dict[str, Any] = {
        "audit_id": f"AUD-{uuid.uuid4().hex[:8].upper()}",
        "tool_name": tool_name,
        "status": normalized_status,
        "duration_ms": round(elapsed * 1000, 2),
        "summary": _sanitize_audit_summary(summary),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    with _TOOL_AUDIT_LOCK:
        _RECENT_TOOL_AUDITS.append(audit_entry)
    enqueue_event(
        event_uid=audit_entry["audit_id"],
        category="tool_call",
        name=tool_name,
        status=normalized_status,
        metric_value=elapsed,
        latency_ms=audit_entry["duration_ms"],
        summary=audit_entry["summary"],
        occurred_at=audit_entry["timestamp"],
    )


record_tool_audit = record_tool_execution


def get_recent_tool_audits(limit: int = 20) -> List[Dict[str, Any]]:
    """Returns newest-first list of sanitized recent tool execution audit entries."""
    safe_limit = max(1, min(int(limit), 100))
    with _TOOL_AUDIT_LOCK:
        items = list(_RECENT_TOOL_AUDITS)
    items.reverse()
    return items[:safe_limit]


def clear_tool_audits() -> None:
    """Clears in-memory tool execution audit entries (intended for unit test isolation)."""
    with _TOOL_AUDIT_LOCK:
        _RECENT_TOOL_AUDITS.clear()


def _sanitize_faithfulness_text(text: str, max_len: int = 160) -> str:
    """Redacts credentials and PII before storing sampled questions/reasons in memory."""
    cleaned = (text or "").strip()
    if not cleaned:
        return ""
    cleaned = _SECRET_SNIPPET_RE.sub("[REDACTED]", cleaned)
    cleaned = _FAITH_ID_RE.sub(r"\g<1>********\g<2>", cleaned)
    cleaned = _FAITH_PHONE_RE.sub(r"\g<1>****\g<2>", cleaned)
    cleaned = _FAITH_EMAIL_RE.sub(r"\g<1>***@\g<2>", cleaned)
    return cleaned[:max_len]


def record_faithfulness_sample(
    *,
    trace_id: str,
    question: str,
    score: float,
    threshold: float = 0.7,
    judge_provenance: str = "lexical_entailment_fallback",
    alert_tag: Optional[str] = None,
    session_id: Optional[str] = None,
    sample_id: Optional[str] = None,
    reason: str = "",
) -> Dict[str, Any]:
    """Records an online post-stream faithfulness sample and emits alert counters when below threshold."""
    raw_score = float(score) if math.isfinite(float(score)) else 0.0
    bounded_score = round(max(0.0, min(1.0, raw_score)), 4)
    raw_thresh = float(threshold) if math.isfinite(float(threshold)) else 0.7
    bounded_thresh = round(max(0.0, min(1.0, raw_thresh)), 4)
    alert_triggered = bounded_score < bounded_thresh
    effective_alert_tag = alert_tag if alert_tag is not None else ("faithfulness_low" if alert_triggered else None)

    raw_prov = str(judge_provenance or "lexical_entailment_fallback").strip()
    prov_label = "llm" if raw_prov.startswith("llm:") else (raw_prov or "lexical_entailment_fallback")
    status_label = "alert" if alert_triggered else "ok"

    rag_faithfulness_samples_total.labels(status=status_label, provenance=prov_label).inc()
    rag_faithfulness_score.observe(bounded_score)
    if alert_triggered:
        rag_faithfulness_low_alerts_total.inc()

    entry: Dict[str, Any] = {
        "sample_id": sample_id or f"FAITH-{uuid.uuid4().hex[:8].upper()}",
        "trace_id": str(trace_id or ""),
        "session_id": str(session_id or "") or None,
        "question": _sanitize_faithfulness_text(question, max_len=160),
        "score": bounded_score,
        "threshold": bounded_thresh,
        "alert_triggered": alert_triggered,
        "alert_tag": effective_alert_tag,
        "judge_provenance": raw_prov,
        "reason": _sanitize_faithfulness_text(reason, max_len=180),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    with _FAITHFULNESS_LOCK:
        _FAITHFULNESS_STATS["total_sampled"] += 1
        _FAITHFULNESS_STATS["score_sum"] += bounded_score
        if alert_triggered:
            _FAITHFULNESS_STATS["low_score_alerts"] += 1
            _RECENT_FAITHFULNESS_ALERTS.append(entry)
        _RECENT_FAITHFULNESS_SAMPLES.append(entry)

    enqueue_event(
        event_uid=entry["sample_id"],
        category="faithfulness",
        name=raw_prov,
        status=status_label,
        trace_id=entry["trace_id"] or None,
        session_id=entry["session_id"],
        metric_value=bounded_score,
        summary=entry["question"],
        payload={
            "threshold": bounded_thresh,
            "alert_tag": effective_alert_tag,
            "reason": entry["reason"],
        },
        occurred_at=entry["timestamp"],
    )
    return dict(entry)


def get_faithfulness_telemetry_snapshot(
    limit: int = 20,
    *,
    sampling_enabled: Optional[bool] = None,
    sampling_rate: Optional[float] = None,
    alert_threshold: Optional[float] = None,
) -> Dict[str, Any]:
    """Returns thread-safe aggregate and newest-first samples for online faithfulness monitoring."""
    from backend.core.config import settings

    safe_limit = max(1, min(int(limit), 100))
    eff_enabled = (
        bool(sampling_enabled)
        if sampling_enabled is not None
        else bool(getattr(settings, "FAITHFULNESS_SAMPLING_ENABLED", True))
    )
    eff_rate = (
        float(sampling_rate)
        if sampling_rate is not None
        else float(getattr(settings, "FAITHFULNESS_SAMPLING_RATE", 0.25))
    )
    eff_thresh = (
        float(alert_threshold)
        if alert_threshold is not None
        else float(getattr(settings, "FAITHFULNESS_ALERT_THRESHOLD", 0.7))
    )

    with _FAITHFULNESS_LOCK:
        total_sampled = int(_FAITHFULNESS_STATS["total_sampled"])
        low_alerts = int(_FAITHFULNESS_STATS["low_score_alerts"])
        score_sum = float(_FAITHFULNESS_STATS["score_sum"])
        recent_samples = list(_RECENT_FAITHFULNESS_SAMPLES)
        recent_alerts = list(_RECENT_FAITHFULNESS_ALERTS)

    recent_samples.reverse()
    recent_alerts.reverse()
    avg_score = round(score_sum / total_sampled, 4) if total_sampled > 0 else 0.0
    alert_rate = round((low_alerts / total_sampled) * 100.0, 1) if total_sampled > 0 else 0.0

    return {
        "sampling_enabled": eff_enabled,
        "sampling_rate": round(max(0.0, min(1.0, eff_rate)), 4),
        "alert_threshold": round(max(0.0, min(1.0, eff_thresh)), 4),
        "total_sampled": total_sampled,
        "low_score_alerts": low_alerts,
        "alert_rate_percent": alert_rate,
        "avg_score": avg_score,
        "recent_samples": recent_samples[:safe_limit],
        "recent_alerts": recent_alerts[:safe_limit],
    }


def clear_faithfulness_telemetry() -> None:
    """Clears in-memory online faithfulness samples and counters (intended for unit test isolation)."""
    with _FAITHFULNESS_LOCK:
        _FAITHFULNESS_STATS["total_sampled"] = 0
        _FAITHFULNESS_STATS["low_score_alerts"] = 0
        _FAITHFULNESS_STATS["score_sum"] = 0.0
        _RECENT_FAITHFULNESS_SAMPLES.clear()
        _RECENT_FAITHFULNESS_ALERTS.clear()


# ---------------------------------------------------------------------------
# Thread-Safe Cognitive Pipeline Telemetry Aggregators (Routing / Rewriting / Slots)
# ---------------------------------------------------------------------------

_COGNITIVE_LOCK = threading.RLock()

_INTENT_LABELS: List[Tuple[str, str]] = [
    ("retrieve", "制度检索"),
    ("tool", "工具执行"),
    ("approval", "审批流转"),
    ("chat", "常规对话"),
]

_TIER_LABELS: List[Tuple[str, str]] = [
    ("tier_0_override", "显式覆盖与结构化调用"),
    ("tier_1_directive", "确定性指令/数据源"),
    ("tier_1_5_semantic", "语义向量路由"),
    ("tier_1_guard", "确定性规则护栏"),
    ("tier_2_llm", "轻量认知分类器"),
    ("tier_3_fallback", "多轮规则降级兜底"),
    ("tier_historical", "历史回溯"),
]

_DEFAULT_DOMAINS: Tuple[str, ...] = ("IT", "HR", "FINANCE", "ADMIN")

_ROUTING_STATS: Dict[str, Any] = {
    "total_routed": 0,
    "compound_count": 0,
    "llm_fallback_count": 0,
    "by_intent": {k: 0 for k, _ in _INTENT_LABELS},
    "by_tier": {k: 0 for k, _ in _TIER_LABELS},
}
_RECENT_ROUTING_DECISIONS: Deque[Dict[str, Any]] = deque(maxlen=100)

_REWRITE_STATS: Dict[str, Any] = {
    "total_rewrites": 0,
    "llm_rewrite_count": 0,
    "deterministic_count": 0,
    "coreference_resolved_count": 0,
    "fallback_count": 0,
    "unified_pass_count": 0,
    "total_latency_ms": 0.0,
    "by_domain": {d: 0 for d in _DEFAULT_DOMAINS},
}
_RECENT_REWRITE_SAMPLES: Deque[Dict[str, Any]] = deque(maxlen=100)

_SLOT_STATS: Dict[str, int] = {
    "total_extractions": 0,
    "complete_count": 0,
    "clarification_count": 0,
    "hybrid_llm_count": 0,
    "multi_turn_merge_count": 0,
}

_HYDE_DOMAINS: Tuple[str, ...] = (
    "IT",
    "HR",
    "FINANCE",
    "PROCUREMENT",
    "SECURITY",
    "CS",
    "GENERAL",
)

_HYDE_STATS: Dict[str, Any] = {
    "total_generations": 0,
    "llm_count": 0,
    "deterministic_count": 0,
    "disabled_count": 0,
    "cache_hit_count": 0,
    "fallback_count": 0,
    "unified_pass_count": 0,
    "total_latency_ms": 0.0,
    "by_domain": {d: 0 for d in _HYDE_DOMAINS},
}
_RECENT_HYDE_SAMPLES: Deque[Dict[str, Any]] = deque(maxlen=100)


def _sanitize_cognitive_text(text: str, max_len: int = 160) -> str:
    """Sanitizes credential patterns and truncates text to <= max_len characters."""
    return _sanitize_audit_summary(text)[:max_len]


def record_routing_event(
    *,
    intent: str,
    tier: str,
    routing_method: str,
    confidence: float = 0.0,
    secondary_intent: str = "",
    fallback_triggered: bool = False,
) -> None:
    """Records a cognitive intent routing decision into thread-safe memory counters and ring buffer."""
    norm_intent = (intent or "chat").strip().lower()
    norm_tier = (tier or "tier_1_guard").strip().lower()
    norm_secondary = (secondary_intent or "").strip().lower()
    norm_method = _sanitize_cognitive_text(routing_method or "unknown", max_len=64)
    raw_conf = float(confidence)
    safe_conf = round(max(0.0, min(1.0, raw_conf if math.isfinite(raw_conf) else 0.0)), 3)

    entry: Dict[str, Any] = {
        "decision_id": f"RTE-{uuid.uuid4().hex[:8].upper()}",
        "intent": norm_intent,
        "secondary_intent": norm_secondary,
        "routing_method": norm_method,
        "tier": norm_tier,
        "confidence": safe_conf,
        "fallback_triggered": bool(fallback_triggered),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    with _COGNITIVE_LOCK:
        _ROUTING_STATS["total_routed"] += 1
        if norm_secondary:
            _ROUTING_STATS["compound_count"] += 1
        if fallback_triggered:
            _ROUTING_STATS["llm_fallback_count"] += 1
        _ROUTING_STATS["by_intent"][norm_intent] = _ROUTING_STATS["by_intent"].get(norm_intent, 0) + 1
        _ROUTING_STATS["by_tier"][norm_tier] = _ROUTING_STATS["by_tier"].get(norm_tier, 0) + 1
        _RECENT_ROUTING_DECISIONS.append(entry)
    enqueue_event(
        event_uid=entry["decision_id"],
        category="routing",
        name=norm_intent,
        status=norm_tier,
        metric_value=safe_conf,
        summary=norm_method,
        payload={
            "secondary_intent": norm_secondary,
            "fallback_triggered": bool(fallback_triggered),
            "routing_method": norm_method,
        },
        occurred_at=entry["timestamp"],
    )


def record_rewrite_event(
    *,
    original_query: str,
    standalone_query: str,
    sub_queries: Optional[Sequence[str]] = None,
    domains: Optional[Sequence[str]] = None,
    rewrite_method: str = "deterministic",
    coreference_resolved: bool = False,
    fallback_triggered: bool = False,
    latency_ms: float = 0.0,
    unified_pass: bool = False,
) -> None:
    """Records a query rewriting diagnostic sample into thread-safe memory counters and ring buffer."""
    norm_method = (rewrite_method or "deterministic").strip().lower()
    raw_latency = float(latency_ms)
    safe_latency = round(max(0.0, raw_latency if math.isfinite(raw_latency) else 0.0), 2)
    safe_domains = [
        str(d).strip().upper()
        for d in (domains or [])
        if str(d).strip()
    ][:6]
    safe_sub_queries = [
        _sanitize_cognitive_text(str(sq), max_len=160)
        for sq in (sub_queries or [])
        if str(sq).strip()
    ][:6]

    sample: Dict[str, Any] = {
        "rewrite_id": f"RWT-{uuid.uuid4().hex[:8].upper()}",
        "original_query": _sanitize_cognitive_text(original_query, max_len=160),
        "standalone_query": _sanitize_cognitive_text(standalone_query, max_len=160),
        "sub_queries": safe_sub_queries,
        "domains": safe_domains,
        "rewrite_method": norm_method,
        "coreference_resolved": bool(coreference_resolved),
        "fallback_triggered": bool(fallback_triggered),
        "unified_pass": bool(unified_pass),
        "latency_ms": safe_latency,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    with _COGNITIVE_LOCK:
        _REWRITE_STATS["total_rewrites"] += 1
        if norm_method in ("llm", "llm_rewrite"):
            _REWRITE_STATS["llm_rewrite_count"] += 1
        else:
            _REWRITE_STATS["deterministic_count"] += 1
        if coreference_resolved:
            _REWRITE_STATS["coreference_resolved_count"] += 1
        if fallback_triggered:
            _REWRITE_STATS["fallback_count"] += 1
        if unified_pass:
            _REWRITE_STATS["unified_pass_count"] += 1
        _REWRITE_STATS["total_latency_ms"] += safe_latency
        for dom in safe_domains:
            _REWRITE_STATS["by_domain"][dom] = _REWRITE_STATS["by_domain"].get(dom, 0) + 1
        _RECENT_REWRITE_SAMPLES.append(sample)
    enqueue_event(
        event_uid=sample["rewrite_id"],
        category="rewrite",
        name=norm_method,
        status="fallback" if fallback_triggered else "ok",
        latency_ms=safe_latency,
        summary=sample["original_query"],
        payload={
            "standalone_query": sample["standalone_query"],
            "sub_queries": safe_sub_queries,
            "domains": safe_domains,
            "coreference_resolved": bool(coreference_resolved),
            "fallback_triggered": bool(fallback_triggered),
            "unified_pass": bool(unified_pass),
        },
        occurred_at=sample["timestamp"],
    )


def record_slot_extraction_event(
    *,
    is_complete: bool,
    extraction_method: str = "deterministic",
    merged_from_history: bool = False,
) -> None:
    """Records a semantic slot extraction outcome into thread-safe counters."""
    norm_method = (extraction_method or "deterministic").strip().lower()
    with _COGNITIVE_LOCK:
        _SLOT_STATS["total_extractions"] += 1
        if is_complete:
            _SLOT_STATS["complete_count"] += 1
        else:
            _SLOT_STATS["clarification_count"] += 1
        if norm_method == "hybrid_llm":
            _SLOT_STATS["hybrid_llm_count"] += 1
        if merged_from_history:
            _SLOT_STATS["multi_turn_merge_count"] += 1
    enqueue_event(
        category="slot_extraction",
        name=norm_method,
        status="complete" if is_complete else "clarification",
        payload={"merged_from_history": bool(merged_from_history)},
    )


def record_hyde_event(
    *,
    query: str,
    hyde_excerpt: str,
    method: str = "deterministic",
    domain: Optional[str] = None,
    cache_hit: bool = False,
    fallback_triggered: bool = False,
    latency_ms: float = 0.0,
    unified_pass: bool = False,
) -> None:
    """Records a HyDE generation diagnostic sample into thread-safe counters and ring buffer."""
    raw_method = (method or "deterministic").strip().lower()
    if raw_method in ("llm", "llm_hyde"):
        norm_method = "llm"
    elif raw_method == "disabled":
        norm_method = "disabled"
    else:
        norm_method = "deterministic"

    norm_domain = (domain or "GENERAL").strip().upper() or "GENERAL"
    raw_latency = float(latency_ms)
    safe_latency = round(max(0.0, raw_latency if math.isfinite(raw_latency) else 0.0), 2)

    sample: Dict[str, Any] = {
        "hyde_id": f"HYD-{uuid.uuid4().hex[:8].upper()}",
        "query": _sanitize_cognitive_text(query, max_len=160),
        "hyde_excerpt": _sanitize_cognitive_text(hyde_excerpt, max_len=160),
        "method": norm_method,
        "domain": norm_domain,
        "cache_hit": bool(cache_hit),
        "fallback_triggered": bool(fallback_triggered),
        "unified_pass": bool(unified_pass),
        "latency_ms": safe_latency,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    with _COGNITIVE_LOCK:
        _HYDE_STATS["total_generations"] += 1
        if norm_method == "llm":
            _HYDE_STATS["llm_count"] += 1
        elif norm_method == "disabled":
            _HYDE_STATS["disabled_count"] += 1
        else:
            _HYDE_STATS["deterministic_count"] += 1
        if cache_hit:
            _HYDE_STATS["cache_hit_count"] += 1
        if fallback_triggered:
            _HYDE_STATS["fallback_count"] += 1
        if unified_pass:
            _HYDE_STATS["unified_pass_count"] += 1
        _HYDE_STATS["total_latency_ms"] += safe_latency
        _HYDE_STATS["by_domain"][norm_domain] = _HYDE_STATS["by_domain"].get(norm_domain, 0) + 1
        _RECENT_HYDE_SAMPLES.append(sample)
    enqueue_event(
        event_uid=sample["hyde_id"],
        category="hyde",
        name=norm_domain,
        status=norm_method,
        latency_ms=safe_latency,
        summary=sample["query"],
        payload={
            "hyde_excerpt": sample["hyde_excerpt"],
            "cache_hit": bool(cache_hit),
            "fallback_triggered": bool(fallback_triggered),
            "unified_pass": bool(unified_pass),
        },
        occurred_at=sample["timestamp"],
    )


def get_cognitive_telemetry_snapshot(limit: int = 20) -> Dict[str, Any]:
    """Returns a thread-safe snapshot of routing, rewriting, and slot extraction telemetry."""
    safe_limit = max(1, min(int(limit), 100))
    with _COGNITIVE_LOCK:
        total_routed = int(_ROUTING_STATS["total_routed"])
        intent_counts: Dict[str, int] = dict(_ROUTING_STATS["by_intent"])
        tier_counts: Dict[str, int] = dict(_ROUTING_STATS["by_tier"])

        by_intent: List[Dict[str, Any]] = []
        seen_intents = set()
        for code, label in _INTENT_LABELS:
            cnt = int(intent_counts.get(code, 0))
            share = round((cnt / total_routed) * 100.0, 1) if total_routed > 0 else 0.0
            by_intent.append({"intent": code, "label": label, "count": cnt, "share_percent": share})
            seen_intents.add(code)
        for code, cnt in intent_counts.items():
            if code not in seen_intents and cnt > 0:
                share = round((cnt / total_routed) * 100.0, 1) if total_routed > 0 else 0.0
                by_intent.append({"intent": code, "label": code, "count": int(cnt), "share_percent": share})

        by_tier: List[Dict[str, Any]] = []
        seen_tiers = set()
        for code, label in _TIER_LABELS:
            cnt = int(tier_counts.get(code, 0))
            share = round((cnt / total_routed) * 100.0, 1) if total_routed > 0 else 0.0
            by_tier.append({"tier": code, "label": label, "count": cnt, "share_percent": share})
            seen_tiers.add(code)
        for code, cnt in tier_counts.items():
            if code not in seen_tiers and cnt > 0:
                share = round((cnt / total_routed) * 100.0, 1) if total_routed > 0 else 0.0
                by_tier.append({"tier": code, "label": code, "count": int(cnt), "share_percent": share})

        recent_decisions = list(_RECENT_ROUTING_DECISIONS)
        recent_decisions.reverse()

        total_rewrites = int(_REWRITE_STATS["total_rewrites"])
        llm_rewrite_count = int(_REWRITE_STATS["llm_rewrite_count"])
        rewrite_fallback_count = int(_REWRITE_STATS["fallback_count"])
        rewrite_unified_count = int(_REWRITE_STATS["unified_pass_count"])
        rewrite_unified_rate = (
            round((rewrite_unified_count / total_rewrites) * 100.0, 1) if total_rewrites > 0 else 0.0
        )
        rewrite_llm_hit_rate = (
            round((llm_rewrite_count / total_rewrites) * 100.0, 1) if total_rewrites > 0 else 0.0
        )
        rewrite_fallback_rate = (
            round((rewrite_fallback_count / total_rewrites) * 100.0, 1) if total_rewrites > 0 else 0.0
        )
        avg_latency = (
            round(float(_REWRITE_STATS["total_latency_ms"]) / total_rewrites, 2)
            if total_rewrites > 0
            else 0.0
        )
        domain_counts: Dict[str, int] = dict(_REWRITE_STATS["by_domain"])
        by_domain: List[Dict[str, Any]] = []
        seen_domains = set()
        for dom in _DEFAULT_DOMAINS:
            by_domain.append({"domain": dom, "count": int(domain_counts.get(dom, 0))})
            seen_domains.add(dom)
        for dom, cnt in sorted(domain_counts.items()):
            if dom not in seen_domains and cnt > 0:
                by_domain.append({"domain": dom, "count": int(cnt)})

        recent_samples = list(_RECENT_REWRITE_SAMPLES)
        recent_samples.reverse()

        total_hyde = int(_HYDE_STATS["total_generations"])
        hyde_llm_count = int(_HYDE_STATS["llm_count"])
        hyde_fallback_count = int(_HYDE_STATS["fallback_count"])
        hyde_unified_count = int(_HYDE_STATS["unified_pass_count"])
        hyde_unified_rate = (
            round((hyde_unified_count / total_hyde) * 100.0, 1) if total_hyde > 0 else 0.0
        )
        hyde_llm_hit_rate = (
            round((hyde_llm_count / total_hyde) * 100.0, 1) if total_hyde > 0 else 0.0
        )
        hyde_fallback_rate = (
            round((hyde_fallback_count / total_hyde) * 100.0, 1) if total_hyde > 0 else 0.0
        )
        hyde_cache_hits = int(_HYDE_STATS["cache_hit_count"])
        hyde_cache_hit_rate = (
            round((hyde_cache_hits / total_hyde) * 100.0, 1) if total_hyde > 0 else 0.0
        )
        hyde_avg_latency = (
            round(float(_HYDE_STATS["total_latency_ms"]) / total_hyde, 2)
            if total_hyde > 0
            else 0.0
        )
        hyde_domain_counts: Dict[str, int] = dict(_HYDE_STATS["by_domain"])
        hyde_by_domain: List[Dict[str, Any]] = []
        seen_hyde_domains = set()
        for dom in _HYDE_DOMAINS:
            hyde_by_domain.append({"domain": dom, "count": int(hyde_domain_counts.get(dom, 0))})
            seen_hyde_domains.add(dom)
        for dom, cnt in sorted(hyde_domain_counts.items()):
            if dom not in seen_hyde_domains and cnt > 0:
                hyde_by_domain.append({"domain": dom, "count": int(cnt)})

        recent_hyde_samples = list(_RECENT_HYDE_SAMPLES)
        recent_hyde_samples.reverse()

        snapshot: Dict[str, Any] = {
            "routing": {
                "total_routed": total_routed,
                "compound_count": int(_ROUTING_STATS["compound_count"]),
                "llm_fallback_count": int(_ROUTING_STATS["llm_fallback_count"]),
                "by_intent": by_intent,
                "by_tier": by_tier,
                "recent_decisions": recent_decisions[:safe_limit],
            },
            "rewriting": {
                "total_rewrites": total_rewrites,
                "llm_rewrite_count": llm_rewrite_count,
                "deterministic_count": int(_REWRITE_STATS["deterministic_count"]),
                "coreference_resolved_count": int(_REWRITE_STATS["coreference_resolved_count"]),
                "fallback_count": rewrite_fallback_count,
                "unified_pass_count": rewrite_unified_count,
                "unified_pass_rate_percent": rewrite_unified_rate,
                "llm_hit_rate_percent": rewrite_llm_hit_rate,
                "fallback_rate_percent": rewrite_fallback_rate,
                "avg_latency_ms": avg_latency,
                "by_domain": by_domain,
                "recent_samples": recent_samples[:safe_limit],
            },
            "slots": {
                "total_extractions": int(_SLOT_STATS["total_extractions"]),
                "complete_count": int(_SLOT_STATS["complete_count"]),
                "clarification_count": int(_SLOT_STATS["clarification_count"]),
                "hybrid_llm_count": int(_SLOT_STATS["hybrid_llm_count"]),
                "multi_turn_merge_count": int(_SLOT_STATS["multi_turn_merge_count"]),
            },
            "hyde": {
                "total_generations": total_hyde,
                "llm_count": hyde_llm_count,
                "deterministic_count": int(_HYDE_STATS["deterministic_count"]),
                "disabled_count": int(_HYDE_STATS["disabled_count"]),
                "cache_hit_count": hyde_cache_hits,
                "cache_hit_rate_percent": hyde_cache_hit_rate,
                "fallback_count": hyde_fallback_count,
                "unified_pass_count": hyde_unified_count,
                "unified_pass_rate_percent": hyde_unified_rate,
                "llm_hit_rate_percent": hyde_llm_hit_rate,
                "fallback_rate_percent": hyde_fallback_rate,
                "avg_latency_ms": hyde_avg_latency,
                "by_domain": hyde_by_domain,
                "recent_samples": recent_hyde_samples[:safe_limit],
            },
        }

    catalog_status: Dict[str, Any] = {
        "version": 0,
        "doc_count": 0,
        "builtin_count": 0,
        "uploaded_count": 0,
        "estimated_tokens": 0,
        "updated_at": None,
    }
    try:
        from backend.rag.kb_catalog import get_kb_catalog_status

        live_catalog = get_kb_catalog_status()
        if isinstance(live_catalog, dict):
            catalog_status.update(live_catalog)
    except Exception:
        pass
    snapshot["catalog"] = catalog_status
    return snapshot


def clear_cognitive_telemetry() -> None:
    """Resets in-memory cognitive routing, rewriting, slot extraction, and HyDE telemetry (for test isolation)."""
    with _COGNITIVE_LOCK:
        _ROUTING_STATS["total_routed"] = 0
        _ROUTING_STATS["compound_count"] = 0
        _ROUTING_STATS["llm_fallback_count"] = 0
        _ROUTING_STATS["by_intent"] = {k: 0 for k, _ in _INTENT_LABELS}
        _ROUTING_STATS["by_tier"] = {k: 0 for k, _ in _TIER_LABELS}
        _RECENT_ROUTING_DECISIONS.clear()

        _REWRITE_STATS["total_rewrites"] = 0
        _REWRITE_STATS["llm_rewrite_count"] = 0
        _REWRITE_STATS["deterministic_count"] = 0
        _REWRITE_STATS["coreference_resolved_count"] = 0
        _REWRITE_STATS["fallback_count"] = 0
        _REWRITE_STATS["unified_pass_count"] = 0
        _REWRITE_STATS["total_latency_ms"] = 0.0
        _REWRITE_STATS["by_domain"] = {d: 0 for d in _DEFAULT_DOMAINS}
        _RECENT_REWRITE_SAMPLES.clear()

        _SLOT_STATS["total_extractions"] = 0
        _SLOT_STATS["complete_count"] = 0
        _SLOT_STATS["clarification_count"] = 0
        _SLOT_STATS["hybrid_llm_count"] = 0
        _SLOT_STATS["multi_turn_merge_count"] = 0

        _HYDE_STATS["total_generations"] = 0
        _HYDE_STATS["llm_count"] = 0
        _HYDE_STATS["deterministic_count"] = 0
        _HYDE_STATS["disabled_count"] = 0
        _HYDE_STATS["cache_hit_count"] = 0
        _HYDE_STATS["fallback_count"] = 0
        _HYDE_STATS["unified_pass_count"] = 0
        _HYDE_STATS["total_latency_ms"] = 0.0
        _HYDE_STATS["by_domain"] = {d: 0 for d in _HYDE_DOMAINS}
        _RECENT_HYDE_SAMPLES.clear()


def get_metrics_payload() -> bytes:
    """Generate Prometheus metric scrape payload."""
    return generate_latest(REGISTRY)


__all__ = [
    "llm_token_total",
    "llm_cached_tokens_total",
    "llm_time_to_first_token_seconds",
    "prompt_cache_hits_total",
    "prompt_cache_misses_total",
    "active_websocket_connections",
    "celery_queue_depth",
    "tool_executions_total",
    "tool_execution_duration_seconds",
    "rag_faithfulness_samples_total",
    "rag_faithfulness_score",
    "rag_faithfulness_low_alerts_total",
    "estimate_token_count",
    "record_llm_tokens",
    "record_llm_cached_tokens",
    "record_ttft",
    "record_cache_hit",
    "record_cache_miss",
    "set_active_ws_connections",
    "inc_active_ws_connections",
    "dec_active_ws_connections",
    "set_celery_queue_depth",
    "record_tool_execution",
    "record_tool_audit",
    "get_recent_tool_audits",
    "clear_tool_audits",
    "record_faithfulness_sample",
    "get_faithfulness_telemetry_snapshot",
    "clear_faithfulness_telemetry",
    "record_routing_event",
    "record_rewrite_event",
    "record_slot_extraction_event",
    "record_hyde_event",
    "get_cognitive_telemetry_snapshot",
    "clear_cognitive_telemetry",
    "get_metrics_payload",
    "CONTENT_TYPE_LATEST",
]

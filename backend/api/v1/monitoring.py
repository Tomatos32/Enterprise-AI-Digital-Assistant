"""Admin-Exclusive System Telemetry, Tool Audit & Enterprise SLA Monitoring Router."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
from typing import Any, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, Query
from prometheus_client import REGISTRY
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import backend.tools.impl  # noqa: F401  # Ensure all built-in tools are registered in ToolRegistry
from backend.api.v1.mock.oa_mock import SLA_METRICS
from backend.core.config import settings
from backend.core.departments import (
    extract_latest_transfer_at,
    get_department_name,
    normalize_department_code,
    normalize_ticket_type,
)
from backend.core.exceptions import StandardResponse
from backend.core.knowledge_ledger import list_task_records
from backend.core.llm import get_llm_info
from backend.core.metrics import (
    _DEFAULT_DOMAINS,
    _HYDE_DOMAINS,
    _INTENT_LABELS,
    _TIER_LABELS,
    get_cognitive_telemetry_snapshot,
    get_faithfulness_telemetry_snapshot,
    get_recent_tool_audits,
)
from backend.core.rbac import RoleEnum, UserPayload, require_role
from backend.core.redis import check_redis_health
from backend.core.runtime_config import get_sanitized_admin_config
from backend.core.telemetry import get_tracing_telemetry_snapshot
from backend.core.telemetry_store import flush_telemetry_queue
from backend.db.session import check_mysql_health, get_db
from backend.models.approval import Approval
from backend.models.chat import ChatMessage, ChatSession
from backend.models.telemetry import TelemetryEvent, TraceRecord
from backend.models.ticket import Ticket
from backend.rag.vector_store import (
    acheck_qdrant_health,
    aget_qdrant_info,
    check_qdrant_health,
    get_qdrant_info,
)
from backend.tools.registry import registry

logger = logging.getLogger(__name__)

router = APIRouter()
_ORIG_MONITORING_CHECK_QDRANT = check_qdrant_health
_ORIG_MONITORING_GET_QDRANT_INFO = get_qdrant_info

# Ordered 5-bucket TTFT boundaries matching llm_time_to_first_token_seconds histogram buckets
TTFT_BUCKET_SPECS: List[Tuple[str, str, Optional[float]]] = [
    ("<= 100ms", "0.1", 100.0),
    ("100ms - 250ms", "0.25", 250.0),
    ("250ms - 500ms", "0.5", 500.0),
    ("500ms - 1.5s", "1.5", 1500.0),
    ("> 1.5s", "+Inf", None),
]

PRIORITY_ORDER: List[str] = ["P0", "P1", "P2", "P3", "P4"]
PRIORITY_META: Dict[str, Dict[str, Any]] = {
    "P0": {"label": "灾难级", "limit_minutes": 30},
    "P1": {"label": "紧急", "limit_minutes": 120},
    "P2": {"label": "重要", "limit_minutes": 480},
    "P3": {"label": "一般", "limit_minutes": 1440},
    "P4": {"label": "咨询", "limit_minutes": 2880},
}
ACTIVE_TASK_STATUSES = {"PENDING", "PROGRESS", "STARTED", "RETRY"}
CLOSED_TICKET_STATUSES = {"RESOLVED", "CLOSED", "DONE", "COMPLETED", "REJECTED"}
CANCELLED_TICKET_STATUSES = {"CANCELLED"}
WindowLiteral = Literal["all", "24h", "7d", "30d"]


def _resolve_window_start(window: WindowLiteral, now_utc: datetime) -> Optional[datetime]:
    if window == "24h":
        return now_utc - timedelta(hours=24)
    if window == "7d":
        return now_utc - timedelta(days=7)
    if window == "30d":
        return now_utc - timedelta(days=30)
    return None


def _to_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _format_utc_iso(dt: Optional[datetime]) -> Optional[str]:
    naive = _to_naive_utc(dt)
    return naive.replace(tzinfo=timezone.utc).isoformat() if naive is not None else None


def _safe_parse_json_dict(raw: Optional[str]) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _get_registered_tool_meta() -> Dict[str, str]:
    registered_meta: Dict[str, str] = {}
    for tool_def in registry.get_openai_tools():
        fn = tool_def.get("function", {})
        tname = str(fn.get("name") or "")
        if tname:
            registered_meta[tname] = str(fn.get("description") or "")
    return registered_meta


def _build_tool_stats(
    registered_meta: Dict[str, str],
    tool_counts: Dict[str, Dict[str, int]],
    tool_duration_sum: Dict[str, float],
    tool_duration_count: Dict[str, int],
) -> Tuple[List[Dict[str, Any]], int, int, int, float]:
    all_tool_names = list(registered_meta.keys())
    for seen_name in sorted(tool_counts.keys()):
        if seen_name not in registered_meta:
            all_tool_names.append(seen_name)
    tool_stats: List[Dict[str, Any]] = []
    total_success = 0
    total_error = 0
    for tname in all_tool_names:
        counts = tool_counts.get(tname, {"success": 0, "error": 0})
        succ, err = counts["success"], counts["error"]
        t_total = succ + err
        total_success += succ
        total_error += err
        dur_cnt = tool_duration_count.get(tname, 0)
        avg_ms = round((tool_duration_sum.get(tname, 0.0) / dur_cnt) * 1000.0, 2) if dur_cnt > 0 else 0.0
        tool_stats.append(
            {
                "tool_name": tname,
                "description": registered_meta.get(tname, "动态调用工具"),
                "registered": tname in registered_meta,
                "success_count": succ,
                "error_count": err,
                "total_count": t_total,
                "success_rate_percent": round((succ / t_total) * 100.0, 1) if t_total > 0 else 0.0,
                "avg_latency_ms": avg_ms,
            }
        )
    tool_stats.sort(key=lambda item: (-item["total_count"], item["tool_name"]))
    total_calls = total_success + total_error
    return tool_stats, total_calls, total_success, total_error, (round((total_success / total_calls) * 100.0, 1) if total_calls > 0 else 0.0)


def _collect_prometheus_snapshot(audit_limit: int) -> Dict[str, Any]:
    """Collects non-cumulative TTFT buckets, token usage, cache rates, WS, Celery, tool, and cognitive (unified pass, HyDE, catalog) metrics."""
    active_ws = 0
    celery_depth = 0
    cache_hits = 0
    cache_misses = 0

    input_tokens = 0
    output_tokens = 0
    cached_tokens = 0
    tokens_by_model: Dict[str, Dict[str, int]] = {}
    cached_tokens_by_model: Dict[str, int] = {}

    ttft_raw_buckets: Dict[str, float] = {}
    ttft_total_count = 0
    ttft_total_sum = 0.0

    tool_counts: Dict[str, Dict[str, int]] = {}
    tool_duration_sum: Dict[str, float] = {}
    tool_duration_count: Dict[str, int] = {}

    for metric_family in REGISTRY.collect():
        for sample in metric_family.samples:
            sname = sample.name
            labels = sample.labels or {}
            val = float(sample.value)

            if sname == "active_websocket_connections":
                active_ws = max(0, int(round(val)))
            elif sname == "celery_queue_depth":
                celery_depth = max(0, int(round(val)))
            elif sname == "prompt_cache_hits_total":
                cache_hits += max(0, int(round(val)))
            elif sname == "prompt_cache_misses_total":
                cache_misses += max(0, int(round(val)))
            elif sname == "llm_token_total":
                model_name = str(labels.get("model") or "unknown")
                tok_type = str(labels.get("type") or "input")
                tok_int = max(0, int(round(val)))
                entry = tokens_by_model.setdefault(model_name, {"input": 0, "output": 0})
                if tok_type == "output":
                    output_tokens += tok_int
                    entry["output"] += tok_int
                else:
                    input_tokens += tok_int
                    entry["input"] += tok_int
            elif sname == "llm_cached_tokens_total":
                model_name = str(labels.get("model") or "unknown")
                tok_int = max(0, int(round(val)))
                cached_tokens += tok_int
                cached_tokens_by_model[model_name] = cached_tokens_by_model.get(model_name, 0) + tok_int
            elif sname == "llm_time_to_first_token_seconds_bucket":
                le_val = str(labels.get("le") or "")
                if le_val:
                    ttft_raw_buckets[le_val] = val
            elif sname == "llm_time_to_first_token_seconds_count":
                ttft_total_count = max(0, int(round(val)))
            elif sname == "llm_time_to_first_token_seconds_sum":
                ttft_total_sum = max(0.0, val)
            elif sname == "tool_executions_total":
                tname = str(labels.get("tool_name") or "unknown")
                tstatus = str(labels.get("status") or "success")
                tentry = tool_counts.setdefault(tname, {"success": 0, "error": 0})
                if tstatus == "error":
                    tentry["error"] += max(0, int(round(val)))
                else:
                    tentry["success"] += max(0, int(round(val)))
            elif sname == "tool_execution_duration_seconds_sum":
                tname = str(labels.get("tool_name") or "unknown")
                tool_duration_sum[tname] = max(0.0, val)
            elif sname == "tool_execution_duration_seconds_count":
                tname = str(labels.get("tool_name") or "unknown")
                tool_duration_count[tname] = max(0, int(round(val)))

    # Convert cumulative Prometheus histogram buckets into discrete non-cumulative intervals
    ttft_buckets: List[Dict[str, Any]] = []
    prev_cumulative = 0.0
    for label, le_key, upper_ms in TTFT_BUCKET_SPECS:
        if le_key == "+Inf" and "+Inf" not in ttft_raw_buckets:
            cumulative_val = float(ttft_total_count)
        else:
            cumulative_val = float(ttft_raw_buckets.get(le_key, prev_cumulative))
        discrete_count = max(0, int(round(cumulative_val - prev_cumulative)))
        prev_cumulative = max(prev_cumulative, cumulative_val)
        share_pct = round((discrete_count / ttft_total_count) * 100, 1) if ttft_total_count > 0 else 0.0
        ttft_buckets.append(
            {
                "bucket": label,
                "le_key": le_key,
                "upper_ms": upper_ms,
                "count": discrete_count,
                "share_percent": share_pct,
            }
        )

    ttft_avg_ms = round((ttft_total_sum / ttft_total_count) * 1000, 1) if ttft_total_count > 0 else 0.0

    # Prompt cache hit rate & KV prefix cached_tokens rate
    total_lookups = cache_hits + cache_misses
    cache_hit_rate = round((cache_hits / total_lookups) * 100, 1) if total_lookups > 0 else 0.0
    prefix_cache_hit_rate = (
        min(100.0, round((cached_tokens / input_tokens) * 100, 1)) if input_tokens > 0 else 0.0
    )

    # Model token breakdown
    model_breakdown: List[Dict[str, Any]] = []
    for model_name in sorted(set(tokens_by_model.keys()) | set(cached_tokens_by_model.keys())):
        counts = tokens_by_model.get(model_name, {"input": 0, "output": 0})
        m_cached = cached_tokens_by_model.get(model_name, 0)
        m_total = counts["input"] + counts["output"]
        if m_total > 0 or m_cached > 0:
            model_breakdown.append(
                {
                    "model": model_name,
                    "input_tokens": counts["input"],
                    "output_tokens": counts["output"],
                    "cached_tokens": m_cached,
                    "total_tokens": m_total,
                }
            )
    model_breakdown.sort(key=lambda item: item["total_tokens"], reverse=True)

    # Merge ToolRegistry registered tools with Prometheus tool invocation counters
    registered_meta: Dict[str, str] = {}
    for tool_def in registry.get_openai_tools():
        fn = tool_def.get("function", {})
        tname = str(fn.get("name") or "")
        if tname:
            registered_meta[tname] = str(fn.get("description") or "")

    all_tool_names = list(registered_meta.keys())
    for seen_name in sorted(tool_counts.keys()):
        if seen_name not in registered_meta:
            all_tool_names.append(seen_name)

    tool_stats: List[Dict[str, Any]] = []
    total_tool_success = 0
    total_tool_error = 0
    for tname in all_tool_names:
        counts = tool_counts.get(tname, {"success": 0, "error": 0})
        succ = counts["success"]
        err = counts["error"]
        t_total = succ + err
        total_tool_success += succ
        total_tool_error += err
        dur_cnt = tool_duration_count.get(tname, 0)
        avg_ms = round((tool_duration_sum.get(tname, 0.0) / dur_cnt) * 1000, 2) if dur_cnt > 0 else 0.0
        succ_rate = round((succ / t_total) * 100, 1) if t_total > 0 else 0.0
        tool_stats.append(
            {
                "tool_name": tname,
                "description": registered_meta.get(tname, "动态调用工具"),
                "registered": tname in registered_meta,
                "success_count": succ,
                "error_count": err,
                "total_count": t_total,
                "success_rate_percent": succ_rate,
                "avg_latency_ms": avg_ms,
            }
        )
    tool_stats.sort(key=lambda item: (-item["total_count"], item["tool_name"]))

    total_tool_calls = total_tool_success + total_tool_error
    tool_success_rate = round((total_tool_success / total_tool_calls) * 100, 1) if total_tool_calls > 0 else 0.0

    return {
        "active_websocket_connections": active_ws,
        "celery_queue_depth": celery_depth,
        "tokens": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cached_tokens": cached_tokens,
            "prefix_cache_hit_rate_percent": prefix_cache_hit_rate,
            "total_tokens": input_tokens + output_tokens,
            "by_model": model_breakdown,
        },
        "prompt_cache": {
            "hits": cache_hits,
            "misses": cache_misses,
            "total_lookups": total_lookups,
            "hit_rate_percent": cache_hit_rate,
            "cached_tokens": cached_tokens,
            "prefix_cache_rate_percent": prefix_cache_hit_rate,
        },
        "ttft": {
            "total_observations": ttft_total_count,
            "avg_ms": ttft_avg_ms,
            "buckets": ttft_buckets,
        },
        "tools": {
            "registered_count": len(registered_meta),
            "total_calls": total_tool_calls,
            "success_calls": total_tool_success,
            "error_calls": total_tool_error,
            "success_rate_percent": tool_success_rate,
            "by_tool": tool_stats,
            "recent_audits": get_recent_tool_audits(limit=audit_limit),
        },
        "cognitive": get_cognitive_telemetry_snapshot(limit=audit_limit),
        "tracing": get_tracing_telemetry_snapshot(limit=audit_limit),
        "faithfulness": {**get_faithfulness_telemetry_snapshot(limit=audit_limit)},
    }


def _aggregate_tokens_from_db(db: Session, window_start: Optional[datetime]) -> Dict[str, Any]:
    stmt = select(TelemetryEvent).where(TelemetryEvent.category == "llm_tokens")
    if window_start is not None:
        stmt = stmt.where(TelemetryEvent.occurred_at >= window_start)
    rows = db.scalars(stmt).all()
    input_tokens = output_tokens = cached_tokens = 0
    by_model: Dict[str, Dict[str, int]] = {}
    cached_by_model: Dict[str, int] = {}
    for row in rows:
        model_name = str(row.name or "unknown")
        val = max(0, int(round(float(row.metric_value or 0.0))))
        st = str(row.status or "input").lower()
        if st == "cached":
            cached_tokens += val
            cached_by_model[model_name] = cached_by_model.get(model_name, 0) + val
        elif st == "output":
            output_tokens += val
            by_model.setdefault(model_name, {"input": 0, "output": 0})["output"] += val
        else:
            input_tokens += val
            by_model.setdefault(model_name, {"input": 0, "output": 0})["input"] += val
    prefix_rate = min(100.0, round((cached_tokens / input_tokens) * 100.0, 1)) if input_tokens > 0 else 0.0
    breakdown: List[Dict[str, Any]] = [
        {
            "model": m,
            "input_tokens": by_model.get(m, {"input": 0, "output": 0})["input"],
            "output_tokens": by_model.get(m, {"input": 0, "output": 0})["output"],
            "cached_tokens": cached_by_model.get(m, 0),
            "total_tokens": by_model.get(m, {"input": 0, "output": 0})["input"]
            + by_model.get(m, {"input": 0, "output": 0})["output"],
        }
        for m in sorted(set(by_model) | set(cached_by_model))
    ]
    breakdown = [b for b in breakdown if int(b["total_tokens"]) > 0 or int(b["cached_tokens"]) > 0]
    breakdown.sort(key=lambda item: int(item["total_tokens"]), reverse=True)
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cached_tokens": cached_tokens,
        "prefix_cache_hit_rate_percent": prefix_rate,
        "total_tokens": input_tokens + output_tokens,
        "by_model": breakdown,
    }


def _aggregate_prompt_cache_from_db(
    db: Session, window_start: Optional[datetime], cached_tokens: int, prefix_rate: float
) -> Dict[str, Any]:
    stmt = select(TelemetryEvent).where(TelemetryEvent.category == "prompt_cache")
    if window_start is not None:
        stmt = stmt.where(TelemetryEvent.occurred_at >= window_start)
    hits = misses = 0
    for row in db.scalars(stmt).all():
        cnt = max(0, int(round(float(row.metric_value if row.metric_value is not None else 1.0))))
        if str(row.status or "").lower() == "hit":
            hits += cnt
        else:
            misses += cnt
    total = hits + misses
    return {
        "hits": hits,
        "misses": misses,
        "total_lookups": total,
        "hit_rate_percent": round((hits / total) * 100.0, 1) if total > 0 else 0.0,
        "cached_tokens": cached_tokens,
        "prefix_cache_rate_percent": prefix_rate,
    }


def _aggregate_ttft_from_db(db: Session, window_start: Optional[datetime]) -> Dict[str, Any]:
    stmt = select(TelemetryEvent.metric_value).where(TelemetryEvent.category == "ttft")
    if window_start is not None:
        stmt = stmt.where(TelemetryEvent.occurred_at >= window_start)
    vals = [max(0.0, float(v)) for v in db.scalars(stmt).all() if v is not None]
    counts = [0] * len(TTFT_BUCKET_SPECS)
    total_sum = 0.0
    for sec in vals:
        total_sum += sec
        idx = 0 if sec <= 0.1 else 1 if sec <= 0.25 else 2 if sec <= 0.5 else 3 if sec <= 1.5 else 4
        counts[idx] += 1
    total = len(vals)
    buckets = [
        {
            "bucket": label,
            "le_key": le_key,
            "upper_ms": upper_ms,
            "count": counts[i],
            "share_percent": round((counts[i] / total) * 100.0, 1) if total > 0 else 0.0,
        }
        for i, (label, le_key, upper_ms) in enumerate(TTFT_BUCKET_SPECS)
    ]
    return {"total_observations": total, "avg_ms": round((total_sum / total) * 1000.0, 1) if total > 0 else 0.0, "buckets": buckets}


def _aggregate_tools_from_db(db: Session, window_start: Optional[datetime], audit_limit: int) -> Dict[str, Any]:
    stmt = (
        select(TelemetryEvent)
        .where(TelemetryEvent.category == "tool_call")
        .order_by(TelemetryEvent.occurred_at.desc(), TelemetryEvent.id.desc())
    )
    if window_start is not None:
        stmt = stmt.where(TelemetryEvent.occurred_at >= window_start)
    tool_counts: Dict[str, Dict[str, int]] = {}
    dur_sum: Dict[str, float] = {}
    dur_cnt: Dict[str, int] = {}
    recent: List[Dict[str, Any]] = []
    for idx, row in enumerate(db.scalars(stmt).all()):
        tname = str(row.name or "unknown")
        status = "error" if str(row.status or "").lower() == "error" else "success"
        tool_counts.setdefault(tname, {"success": 0, "error": 0})[status] += 1
        sec = max(0.0, float(row.metric_value) if row.metric_value is not None else float(row.latency_ms or 0.0) / 1000.0)
        dur_sum[tname] = dur_sum.get(tname, 0.0) + sec
        dur_cnt[tname] = dur_cnt.get(tname, 0) + 1
        if idx < audit_limit:
            ms = float(row.latency_ms) if row.latency_ms is not None else sec * 1000.0
            recent.append({"audit_id": row.event_uid, "tool_name": tname, "status": status, "duration_ms": round(max(0.0, ms), 2), "summary": row.summary or "", "timestamp": _format_utc_iso(row.occurred_at)})
    reg_meta = _get_registered_tool_meta()
    by_tool, total_calls, succ_calls, err_calls, succ_rate = _build_tool_stats(reg_meta, tool_counts, dur_sum, dur_cnt)
    return {
        "registered_count": len(reg_meta),
        "total_calls": total_calls,
        "success_calls": succ_calls,
        "error_calls": err_calls,
        "success_rate_percent": succ_rate,
        "by_tool": by_tool,
        "recent_audits": recent,
    }


def _aggregate_labeled_dist(
    labels: List[Tuple[str, str]], counts: Dict[str, int], total: int, key_name: str
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    for code, label in labels:
        cnt = int(counts.get(code, 0))
        out.append({key_name: code, "label": label, "count": cnt, "share_percent": round((cnt / total) * 100.0, 1) if total > 0 else 0.0})
        seen.add(code)
    for code, cnt in counts.items():
        if code not in seen and cnt > 0:
            out.append({key_name: code, "label": code, "count": int(cnt), "share_percent": round((cnt / total) * 100.0, 1) if total > 0 else 0.0})
    return out


def _aggregate_routing_from_db(db: Session, window_start: Optional[datetime], limit: int) -> Dict[str, Any]:
    stmt = (
        select(TelemetryEvent)
        .where(TelemetryEvent.category == "routing")
        .order_by(TelemetryEvent.occurred_at.desc(), TelemetryEvent.id.desc())
    )
    if window_start is not None:
        stmt = stmt.where(TelemetryEvent.occurred_at >= window_start)
    rows = db.scalars(stmt).all()
    intent_counts = {k: 0 for k, _ in _INTENT_LABELS}
    tier_counts = {k: 0 for k, _ in _TIER_LABELS}
    compound = llm_fb = 0
    recent: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows):
        intent = str(row.name or "chat").strip().lower()
        tier = str(row.status or "tier_1_guard").strip().lower()
        payload = _safe_parse_json_dict(row.payload_json)
        secondary = str(payload.get("secondary_intent") or "").strip().lower()
        fallback = bool(payload.get("fallback_triggered"))
        method = str(payload.get("routing_method") or row.summary or "unknown")
        intent_counts[intent] = intent_counts.get(intent, 0) + 1
        tier_counts[tier] = tier_counts.get(tier, 0) + 1
        compound += 1 if secondary else 0
        llm_fb += 1 if fallback else 0
        if idx < limit:
            recent.append({"decision_id": row.event_uid, "intent": intent, "secondary_intent": secondary, "routing_method": method, "tier": tier, "confidence": round(max(0.0, min(1.0, float(row.metric_value or 0.0))), 3), "fallback_triggered": fallback, "timestamp": _format_utc_iso(row.occurred_at)})
    total = len(rows)
    return {
        "total_routed": total,
        "compound_count": compound,
        "llm_fallback_count": llm_fb,
        "by_intent": _aggregate_labeled_dist(_INTENT_LABELS, intent_counts, total, "intent"),
        "by_tier": _aggregate_labeled_dist(_TIER_LABELS, tier_counts, total, "tier"),
        "recent_decisions": recent,
    }


def _aggregate_rewriting_from_db(db: Session, window_start: Optional[datetime], limit: int) -> Dict[str, Any]:
    stmt = (
        select(TelemetryEvent)
        .where(TelemetryEvent.category == "rewrite")
        .order_by(TelemetryEvent.occurred_at.desc(), TelemetryEvent.id.desc())
    )
    if window_start is not None:
        stmt = stmt.where(TelemetryEvent.occurred_at >= window_start)
    rows = db.scalars(stmt).all()
    llm_cnt = det_cnt = coref_cnt = fb_cnt = uni_cnt = 0
    lat_sum = 0.0
    dom_counts = {d: 0 for d in _DEFAULT_DOMAINS}
    recent: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows):
        method = str(row.name or "deterministic").strip().lower()
        payload = _safe_parse_json_dict(row.payload_json)
        domains_raw = payload.get("domains")
        domains: List[Any] = domains_raw if isinstance(domains_raw, list) else []
        sub_qs_raw = payload.get("sub_queries")
        sub_qs: List[Any] = sub_qs_raw if isinstance(sub_qs_raw, list) else []
        coref = bool(payload.get("coreference_resolved"))
        fb = bool(payload.get("fallback_triggered")) or str(row.status or "") == "fallback"
        uni = bool(payload.get("unified_pass"))
        lat = max(0.0, float(row.latency_ms or 0.0))
        llm_cnt += 1 if method in ("llm", "llm_rewrite") else 0
        det_cnt += 0 if method in ("llm", "llm_rewrite") else 1
        coref_cnt += 1 if coref else 0
        fb_cnt += 1 if fb else 0
        uni_cnt += 1 if uni else 0
        lat_sum += lat
        for d in domains:
            dk = str(d).strip().upper()
            if dk:
                dom_counts[dk] = dom_counts.get(dk, 0) + 1
        if idx < limit:
            recent.append({"rewrite_id": row.event_uid, "original_query": row.summary or "", "standalone_query": str(payload.get("standalone_query") or ""), "sub_queries": [str(sq) for sq in sub_qs[:6]], "domains": [str(d).upper() for d in domains[:6]], "rewrite_method": method, "coreference_resolved": coref, "fallback_triggered": fb, "unified_pass": uni, "latency_ms": round(lat, 2), "timestamp": _format_utc_iso(row.occurred_at)})
    total = len(rows)
    by_domain = [{"domain": d, "count": int(dom_counts.get(d, 0))} for d in _DEFAULT_DOMAINS]
    by_domain.extend({"domain": d, "count": int(c)} for d, c in sorted(dom_counts.items()) if d not in _DEFAULT_DOMAINS and c > 0)
    return {
        "total_rewrites": total,
        "llm_rewrite_count": llm_cnt,
        "deterministic_count": det_cnt,
        "coreference_resolved_count": coref_cnt,
        "fallback_count": fb_cnt,
        "unified_pass_count": uni_cnt,
        "unified_pass_rate_percent": round((uni_cnt / total) * 100.0, 1) if total > 0 else 0.0,
        "llm_hit_rate_percent": round((llm_cnt / total) * 100.0, 1) if total > 0 else 0.0,
        "fallback_rate_percent": round((fb_cnt / total) * 100.0, 1) if total > 0 else 0.0,
        "avg_latency_ms": round(lat_sum / total, 2) if total > 0 else 0.0,
        "by_domain": by_domain,
        "recent_samples": recent,
    }


def _aggregate_slots_from_db(db: Session, window_start: Optional[datetime]) -> Dict[str, int]:
    stmt = select(TelemetryEvent).where(TelemetryEvent.category == "slot_extraction")
    if window_start is not None:
        stmt = stmt.where(TelemetryEvent.occurred_at >= window_start)
    rows = db.scalars(stmt).all()
    complete = clar = hybrid = merged = 0
    for row in rows:
        complete += 1 if str(row.status or "") == "complete" else 0
        clar += 0 if str(row.status or "") == "complete" else 1
        hybrid += 1 if str(row.name or "").lower() == "hybrid_llm" else 0
        merged += 1 if _safe_parse_json_dict(row.payload_json).get("merged_from_history") else 0
    return {"total_extractions": len(rows), "complete_count": complete, "clarification_count": clar, "hybrid_llm_count": hybrid, "multi_turn_merge_count": merged}


def _aggregate_hyde_from_db(db: Session, window_start: Optional[datetime], limit: int) -> Dict[str, Any]:
    stmt = (
        select(TelemetryEvent)
        .where(TelemetryEvent.category == "hyde")
        .order_by(TelemetryEvent.occurred_at.desc(), TelemetryEvent.id.desc())
    )
    if window_start is not None:
        stmt = stmt.where(TelemetryEvent.occurred_at >= window_start)
    rows = db.scalars(stmt).all()
    llm_cnt = det_cnt = dis_cnt = cache_hits = fb_cnt = uni_cnt = 0
    lat_sum = 0.0
    dom_counts = {d: 0 for d in _HYDE_DOMAINS}
    recent: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows):
        domain = str(row.name or "GENERAL").strip().upper() or "GENERAL"
        method = str(row.status or "deterministic").strip().lower()
        payload = _safe_parse_json_dict(row.payload_json)
        cache_hit = bool(payload.get("cache_hit"))
        fb = bool(payload.get("fallback_triggered"))
        uni = bool(payload.get("unified_pass"))
        lat = max(0.0, float(row.latency_ms or 0.0))
        if method == "llm":
            llm_cnt += 1
        elif method == "disabled":
            dis_cnt += 1
        else:
            det_cnt += 1
        cache_hits += 1 if cache_hit else 0
        fb_cnt += 1 if fb else 0
        uni_cnt += 1 if uni else 0
        lat_sum += lat
        dom_counts[domain] = dom_counts.get(domain, 0) + 1
        if idx < limit:
            recent.append({"hyde_id": row.event_uid, "query": row.summary or "", "hyde_excerpt": str(payload.get("hyde_excerpt") or ""), "method": method, "domain": domain, "cache_hit": cache_hit, "fallback_triggered": fb, "unified_pass": uni, "latency_ms": round(lat, 2), "timestamp": _format_utc_iso(row.occurred_at)})
    total = len(rows)
    by_domain = [{"domain": d, "count": int(dom_counts.get(d, 0))} for d in _HYDE_DOMAINS]
    by_domain.extend({"domain": d, "count": int(c)} for d, c in sorted(dom_counts.items()) if d not in _HYDE_DOMAINS and c > 0)
    return {
        "total_generations": total,
        "llm_count": llm_cnt,
        "deterministic_count": det_cnt,
        "disabled_count": dis_cnt,
        "cache_hit_count": cache_hits,
        "cache_hit_rate_percent": round((cache_hits / total) * 100.0, 1) if total > 0 else 0.0,
        "fallback_count": fb_cnt,
        "unified_pass_count": uni_cnt,
        "unified_pass_rate_percent": round((uni_cnt / total) * 100.0, 1) if total > 0 else 0.0,
        "llm_hit_rate_percent": round((llm_cnt / total) * 100.0, 1) if total > 0 else 0.0,
        "fallback_rate_percent": round((fb_cnt / total) * 100.0, 1) if total > 0 else 0.0,
        "avg_latency_ms": round(lat_sum / total, 2) if total > 0 else 0.0,
        "by_domain": by_domain,
        "recent_samples": recent,
    }


def _aggregate_faithfulness_from_db(db: Session, window_start: Optional[datetime], limit: int) -> Dict[str, Any]:
    stmt = (
        select(TelemetryEvent)
        .where(TelemetryEvent.category == "faithfulness")
        .order_by(TelemetryEvent.occurred_at.desc(), TelemetryEvent.id.desc())
    )
    if window_start is not None:
        stmt = stmt.where(TelemetryEvent.occurred_at >= window_start)
    rows = db.scalars(stmt).all()
    default_thresh = round(max(0.0, min(1.0, float(getattr(settings, "FAITHFULNESS_ALERT_THRESHOLD", 0.7)))), 4)
    low_alerts = 0
    score_sum = 0.0
    recent_samples: List[Dict[str, Any]] = []
    recent_alerts: List[Dict[str, Any]] = []
    for row in rows:
        score = round(max(0.0, min(1.0, float(row.metric_value or 0.0))), 4)
        payload = _safe_parse_json_dict(row.payload_json)
        thresh = round(max(0.0, min(1.0, float(payload.get("threshold", default_thresh)))), 4)
        is_alert = str(row.status or "") == "alert" or score < thresh
        score_sum += score
        low_alerts += 1 if is_alert else 0
        entry = {"sample_id": row.event_uid, "trace_id": row.trace_id or "", "session_id": row.session_id, "question": row.summary or "", "score": score, "threshold": thresh, "alert_triggered": is_alert, "alert_tag": payload.get("alert_tag") or ("faithfulness_low" if is_alert else None), "judge_provenance": row.name or "lexical_entailment_fallback", "reason": str(payload.get("reason") or ""), "timestamp": _format_utc_iso(row.occurred_at)}
        if len(recent_samples) < limit:
            recent_samples.append(entry)
        if is_alert and len(recent_alerts) < limit:
            recent_alerts.append(entry)
    total = len(rows)
    return {
        "sampling_enabled": bool(getattr(settings, "FAITHFULNESS_SAMPLING_ENABLED", True)),
        "sampling_rate": round(max(0.0, min(1.0, float(getattr(settings, "FAITHFULNESS_SAMPLING_RATE", 0.25)))), 4),
        "alert_threshold": default_thresh,
        "total_sampled": total,
        "low_score_alerts": low_alerts,
        "alert_rate_percent": round((low_alerts / total) * 100.0, 1) if total > 0 else 0.0,
        "avg_score": round(score_sum / total, 4) if total > 0 else 0.0,
        "recent_samples": recent_samples,
        "recent_alerts": recent_alerts,
    }


def _aggregate_tracing_from_db(
    db: Session, window_start: Optional[datetime], limit: int, base_cfg: Dict[str, Any]
) -> Dict[str, Any]:
    count_stmt = select(func.count(TraceRecord.id))
    rows_stmt = select(TraceRecord).order_by(TraceRecord.occurred_at.desc(), TraceRecord.id.desc()).limit(limit)
    if window_start is not None:
        count_stmt = count_stmt.where(TraceRecord.occurred_at >= window_start)
        rows_stmt = rows_stmt.where(TraceRecord.occurred_at >= window_start)
    total = int(db.scalar(count_stmt) or 0)
    recent = [
        {
            "trace_id": r.trace_id,
            "session_id": r.session_id,
            "intent": r.intent or "chat",
            "total_latency_ms": round(float(r.total_latency_ms or 0.0), 2),
            "top_rerank_score": r.top_rerank_score,
            "cached_tokens": int(r.cached_tokens or 0),
            "cache_hit": bool(r.cache_hit),
            "node_count": int(r.node_count or 0),
            "faithfulness_score": r.faithfulness_score,
            "faithfulness_alert": bool(r.faithfulness_alert),
            "timestamp": _format_utc_iso(r.occurred_at),
        }
        for r in db.scalars(rows_stmt).all()
    ]
    return {
        "otel_enabled": bool(base_cfg.get("otel_enabled", True)),
        "otel_configured": bool(base_cfg.get("otel_configured", False)),
        "langfuse_enabled": bool(base_cfg.get("langfuse_enabled", True)),
        "langfuse_configured": bool(base_cfg.get("langfuse_configured", False)),
        "langfuse_host": base_cfg.get("langfuse_host", ""),
        "total_traces": total,
        "recent_traces": recent,
    }


def _collect_telemetry_db_first(
    db: Session, *, window: WindowLiteral, window_start: Optional[datetime], audit_limit: int, db_dialect: str
) -> Dict[str, Any]:
    mem_snap = _collect_prometheus_snapshot(audit_limit=audit_limit)
    force_db = window != "all"

    cat_stmt = select(TelemetryEvent.category, func.count(TelemetryEvent.id)).group_by(TelemetryEvent.category)
    meta_stmt = select(func.count(TelemetryEvent.id), func.max(TelemetryEvent.occurred_at))
    bf_stmt = select(func.count(TelemetryEvent.id)).where(TelemetryEvent.source != "runtime")
    tr_cnt_stmt = select(func.count(TraceRecord.id))
    if window_start is not None:
        cat_stmt = cat_stmt.where(TelemetryEvent.occurred_at >= window_start)
        meta_stmt = meta_stmt.where(TelemetryEvent.occurred_at >= window_start)
        bf_stmt = bf_stmt.where(TelemetryEvent.occurred_at >= window_start)
        tr_cnt_stmt = tr_cnt_stmt.where(TraceRecord.occurred_at >= window_start)

    cat_counts: Dict[str, int] = {str(c): int(n) for c, n in db.execute(cat_stmt).all()}
    ev_cnt_raw, last_ev_dt = db.execute(meta_stmt).one()
    ev_cnt = int(ev_cnt_raw or 0)
    bf_cnt = int(db.scalar(bf_stmt) or 0)
    tr_cnt = int(db.scalar(tr_cnt_stmt) or 0)

    tokens_data = _aggregate_tokens_from_db(db, window_start) if (force_db or cat_counts.get("llm_tokens", 0) > 0) else mem_snap["tokens"]
    cached_tok = int(tokens_data.get("cached_tokens") or 0)
    prefix_rate = float(tokens_data.get("prefix_cache_hit_rate_percent") or 0.0)
    prompt_cache_data = (
        _aggregate_prompt_cache_from_db(db, window_start, cached_tok, prefix_rate)
        if (force_db or cat_counts.get("prompt_cache", 0) > 0)
        else mem_snap["prompt_cache"]
    )
    ttft_data = _aggregate_ttft_from_db(db, window_start) if (force_db or cat_counts.get("ttft", 0) > 0) else mem_snap["ttft"]
    tools_data = _aggregate_tools_from_db(db, window_start, audit_limit) if (force_db or cat_counts.get("tool_call", 0) > 0) else mem_snap["tools"]
    routing_data = _aggregate_routing_from_db(db, window_start, audit_limit) if (force_db or cat_counts.get("routing", 0) > 0) else mem_snap["cognitive"]["routing"]
    rewriting_data = _aggregate_rewriting_from_db(db, window_start, audit_limit) if (force_db or cat_counts.get("rewrite", 0) > 0) else mem_snap["cognitive"]["rewriting"]
    slots_data = _aggregate_slots_from_db(db, window_start) if (force_db or cat_counts.get("slot_extraction", 0) > 0) else mem_snap["cognitive"]["slots"]
    hyde_data = _aggregate_hyde_from_db(db, window_start, audit_limit) if (force_db or cat_counts.get("hyde", 0) > 0) else mem_snap["cognitive"]["hyde"]
    tracing_data = _aggregate_tracing_from_db(db, window_start, audit_limit, mem_snap["tracing"]) if (force_db or tr_cnt > 0) else mem_snap["tracing"]
    faithfulness_data = _aggregate_faithfulness_from_db(db, window_start, audit_limit) if (force_db or cat_counts.get("faithfulness", 0) > 0) else mem_snap["faithfulness"]
    faithfulness_data.setdefault("recent_alerts", [])

    norm_dialect = "mysql" if db_dialect.startswith("mysql") else ("sqlite" if db_dialect.startswith("sqlite") else db_dialect)
    return {
        "persistence": {
            "backend": norm_dialect if (force_db or ev_cnt > 0 or tr_cnt > 0) else "memory",
            "window": window,
            "window_start": _format_utc_iso(window_start),
            "event_count": ev_cnt,
            "trace_count": tr_cnt,
            "backfilled_event_count": bf_cnt,
            "last_event_at": _format_utc_iso(last_ev_dt),
        },
        "active_websocket_connections": mem_snap["active_websocket_connections"],
        "celery_queue_depth": mem_snap["celery_queue_depth"],
        "tokens": tokens_data,
        "prompt_cache": prompt_cache_data,
        "ttft": ttft_data,
        "tools": tools_data,
        "cognitive": {
            "routing": routing_data,
            "rewriting": rewriting_data,
            "slots": slots_data,
            "hyde": hyde_data,
            "catalog": mem_snap["cognitive"]["catalog"],
        },
        "tracing": tracing_data,
        "faithfulness": faithfulness_data,
    }


def _collect_business_and_sla_stats(
    db: Session,
    ticket_limit: int,
    window_start: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Aggregates ChatSession, ChatMessage, Approval, and P0-P4 Ticket SLA compliance from ORM."""
    sess_active_q = db.query(func.count(ChatSession.id)).filter(ChatSession.is_deleted == False)  # noqa: E712
    sess_total_q = db.query(func.count(ChatSession.id))
    msg_total_q = db.query(func.count(ChatMessage.id))
    msg_user_q = db.query(func.count(ChatMessage.id)).filter(ChatMessage.role == "user")
    msg_asst_q = db.query(func.count(ChatMessage.id)).filter(ChatMessage.role == "assistant")
    msg_avg_q = db.query(func.avg(ChatMessage.duration_seconds)).filter(ChatMessage.duration_seconds.isnot(None))
    appr_pending_q = db.query(func.count(Approval.id)).filter(Approval.status == "PENDING")
    appr_approved_q = db.query(func.count(Approval.id)).filter(Approval.status == "APPROVED")
    appr_rejected_q = db.query(func.count(Approval.id)).filter(Approval.status == "REJECTED")
    appr_total_q = db.query(func.count(Approval.id))
    ticket_q = db.query(Ticket)

    if window_start is not None:
        sess_active_q = sess_active_q.filter(ChatSession.created_at >= window_start)
        sess_total_q = sess_total_q.filter(ChatSession.created_at >= window_start)
        msg_total_q = msg_total_q.filter(ChatMessage.created_at >= window_start)
        msg_user_q = msg_user_q.filter(ChatMessage.created_at >= window_start)
        msg_asst_q = msg_asst_q.filter(ChatMessage.created_at >= window_start)
        msg_avg_q = msg_avg_q.filter(ChatMessage.created_at >= window_start)
        appr_pending_q = appr_pending_q.filter(Approval.created_at >= window_start)
        appr_approved_q = appr_approved_q.filter(Approval.created_at >= window_start)
        appr_rejected_q = appr_rejected_q.filter(Approval.created_at >= window_start)
        appr_total_q = appr_total_q.filter(Approval.created_at >= window_start)
        ticket_q = ticket_q.filter(Ticket.created_at >= window_start)

    active_sessions = int(sess_active_q.scalar() or 0)
    total_sessions = int(sess_total_q.scalar() or 0)
    total_messages = int(msg_total_q.scalar() or 0)
    user_messages = int(msg_user_q.scalar() or 0)
    assistant_messages = int(msg_asst_q.scalar() or 0)
    avg_thinking_seconds = round(float(msg_avg_q.scalar() or 0.0), 2)

    pending_approvals = int(appr_pending_q.scalar() or 0)
    approved_approvals = int(appr_approved_q.scalar() or 0)
    rejected_approvals = int(appr_rejected_q.scalar() or 0)
    total_approvals = int(appr_total_q.scalar() or 0)
    closed_approvals = approved_approvals + rejected_approvals
    approval_closure_rate = round((closed_approvals / total_approvals) * 100, 1) if total_approvals > 0 else 0.0

    # Ticket & P0-P4 SLA Aggregation aligned with backend/core/departments.py
    now_utc = datetime.utcnow()
    tickets = ticket_q.order_by(Ticket.created_at.desc(), Ticket.id.desc()).all()

    tier_accum: Dict[str, Dict[str, int]] = {
        p: {"total": 0, "open": 0, "closed": 0, "cancelled": 0, "within_sla": 0, "breached": 0}
        for p in PRIORITY_ORDER
    }
    recent_tickets: List[Dict[str, Any]] = []
    total_within_sla = total_open_tickets = total_closed_tickets = total_cancelled_tickets = total_breached_tickets = 0

    for idx, t in enumerate(tickets):
        p_code = str(t.priority or "P3").upper()
        if p_code not in PRIORITY_META:
            p_code = "P3"

        status_upper = str(t.status or "OPEN").upper()
        is_cancelled = status_upper in CANCELLED_TICKET_STATUSES
        is_closed = status_upper in CLOSED_TICKET_STATUSES

        created_naive = _to_naive_utc(t.created_at) or now_utc
        transfer_naive = _to_naive_utc(extract_latest_transfer_at(getattr(t, "workflow_logs", None)))
        anchor_naive = max(created_naive, transfer_naive) if transfer_naive is not None else created_naive
        limit_minutes = int(PRIORITY_META[p_code]["limit_minutes"])
        closed_naive = _to_naive_utc(getattr(t, "resolved_at", None) or getattr(t, "closed_at", None))

        tier_accum[p_code]["total"] += 1
        if is_cancelled:
            age_minutes = max(0.0, ((closed_naive or now_utc) - anchor_naive).total_seconds() / 60.0)
            within_sla = True
            sla_state = "已取消"
            total_cancelled_tickets += 1
            tier_accum[p_code]["cancelled"] += 1
        elif is_closed:
            if closed_naive is not None:
                age_minutes = max(0.0, (closed_naive - anchor_naive).total_seconds() / 60.0)
                within_sla = age_minutes <= limit_minutes
            else:
                age_minutes = max(0.0, (now_utc - anchor_naive).total_seconds() / 60.0)
                within_sla = True
            sla_state = "已闭环"
            total_closed_tickets += 1
            tier_accum[p_code]["closed"] += 1
            if within_sla:
                total_within_sla += 1
                tier_accum[p_code]["within_sla"] += 1
            else:
                total_breached_tickets += 1
                tier_accum[p_code]["breached"] += 1
        else:
            age_minutes = max(0.0, (now_utc - anchor_naive).total_seconds() / 60.0)
            within_sla = age_minutes <= limit_minutes
            sla_state = "履约中" if within_sla else "已超期"
            total_open_tickets += 1
            tier_accum[p_code]["open"] += 1
            if within_sla:
                total_within_sla += 1
                tier_accum[p_code]["within_sla"] += 1
            else:
                total_breached_tickets += 1
                tier_accum[p_code]["breached"] += 1

        if idx < ticket_limit:
            sla_baseline = SLA_METRICS.get(p_code, SLA_METRICS["P3"])
            dept_code = normalize_department_code(t.department)
            t_type = normalize_ticket_type(getattr(t, "ticket_type", None), department=dept_code)
            recent_tickets.append(
                {
                    "ticket_id": t.ticket_id,
                    "title": t.title,
                    "ticket_type": t_type,
                    "requires_approval": bool(getattr(t, "requires_approval", False)),
                    "priority": p_code,
                    "department": dept_code,
                    "department_name": get_department_name(dept_code),
                    "status": status_upper,
                    "applicant_name": getattr(t, "applicant_name", None) or getattr(t, "applicant_username", None),
                    "assignee_name": getattr(t, "assignee_name", None) or getattr(t, "assignee_username", None),
                    "response_sla": t.response_sla or sla_baseline["response_sla"],
                    "resolution_sla": t.resolution_sla or sla_baseline["resolution_sla"],
                    "action_taken": t.action_taken or sla_baseline["action"],
                    "sla_state": sla_state,
                    "within_sla": within_sla,
                    "age_minutes": round(age_minutes, 1),
                    "created_at": created_naive.replace(tzinfo=timezone.utc).isoformat(),
                }
            )

    sla_tiers: List[Dict[str, Any]] = []
    for p_code in PRIORITY_ORDER:
        acc = tier_accum[p_code]
        baseline = SLA_METRICS[p_code]
        meta = PRIORITY_META[p_code]
        t_total = acc["total"]
        evaluable = t_total - acc["cancelled"]
        compliance = round((acc["within_sla"] / evaluable) * 100, 1) if evaluable > 0 else 100.0
        sla_tiers.append(
            {
                "priority": p_code,
                "level_label": meta["label"],
                "response_sla": baseline["response_sla"],
                "resolution_sla": baseline["resolution_sla"],
                "action_policy": baseline["action"],
                "resolution_limit_minutes": meta["limit_minutes"],
                "total_count": t_total,
                "open_count": acc["open"],
                "closed_count": acc["closed"],
                "cancelled_count": acc["cancelled"],
                "within_sla_count": acc["within_sla"],
                "breached_count": acc["breached"],
                "has_tickets": t_total > 0,
                "compliance_rate_percent": compliance,
            }
        )

    total_tickets = len(tickets)
    evaluable_total = total_tickets - total_cancelled_tickets
    overall_sla_compliance = round((total_within_sla / evaluable_total) * 100, 1) if evaluable_total > 0 else 100.0

    return {
        "chat": {
            "active_sessions": active_sessions,
            "total_sessions": total_sessions,
            "total_messages": total_messages,
            "user_messages": user_messages,
            "assistant_messages": assistant_messages,
            "avg_thinking_seconds": avg_thinking_seconds,
        },
        "approvals": {
            "pending_count": pending_approvals,
            "approved_count": approved_approvals,
            "rejected_count": rejected_approvals,
            "closed_count": closed_approvals,
            "total_count": total_approvals,
            "closure_rate_percent": approval_closure_rate,
        },
        "sla": {
            "total_tickets": total_tickets,
            "open_tickets": total_open_tickets,
            "closed_tickets": total_closed_tickets,
            "cancelled_tickets": total_cancelled_tickets,
            "breached_tickets": total_breached_tickets,
            "overall_compliance_percent": overall_sla_compliance,
            "tiers": sla_tiers,
            "recent_tickets": recent_tickets,
        },
    }


@router.get("/overview", response_model=StandardResponse)
async def get_monitoring_overview(
    window: WindowLiteral = Query("all", description="统计时间窗口 (all/24h/7d/30d)"),
    audit_limit: int = Query(20, ge=1, le=100, description="近期工具调用审计返回条数"),
    ticket_limit: int = Query(20, ge=1, le=100, description="近期企业工单台账返回条数"),
    db: Session = Depends(get_db),
    current_user: UserPayload = Depends(require_role([RoleEnum.ADMIN])),
) -> StandardResponse:
    """Returns DB-persisted telemetry, tool audits, system health, and aligned P0-P4 SLA stats."""
    window_start = _resolve_window_start(window, datetime.utcnow())
    await asyncio.to_thread(flush_telemetry_queue, 0.15)

    mysql_task = asyncio.to_thread(check_mysql_health)
    redis_task = check_redis_health()
    qdrant_health_task = (
        acheck_qdrant_health()
        if check_qdrant_health is _ORIG_MONITORING_CHECK_QDRANT
        else asyncio.to_thread(check_qdrant_health)
    )
    qdrant_info_task = (
        aget_qdrant_info()
        if get_qdrant_info is _ORIG_MONITORING_GET_QDRANT_INFO
        else asyncio.to_thread(get_qdrant_info)
    )
    mysql_ok, redis_ok, qdrant_ok, qdrant_info = await asyncio.gather(
        mysql_task, redis_task, qdrant_health_task, qdrant_info_task
    )
    llm_info = get_llm_info()
    sanitized_cfg = get_sanitized_admin_config()

    bind = db.get_bind()
    db_dialect = str(getattr(getattr(bind, "dialect", None), "name", "sqlite"))

    task_records = await asyncio.to_thread(list_task_records, limit=80)
    active_ingestion_tasks = sum(
        1 for t in task_records if str(t.get("status", "")).upper() in ACTIVE_TASK_STATUSES
    )

    telemetry = await asyncio.to_thread(
        _collect_telemetry_db_first,
        db,
        window=window,
        window_start=window_start,
        audit_limit=audit_limit,
        db_dialect=db_dialect,
    )
    business = await asyncio.to_thread(
        _collect_business_and_sla_stats,
        db=db,
        ticket_limit=ticket_limit,
        window_start=window_start,
    )

    all_core_up = mysql_ok and redis_ok and qdrant_ok
    overall_status = "HEALTHY" if all_core_up else "DEGRADED"
    active_engine = str(llm_info.get("active_engine") or llm_info.get("provider") or "auto")
    llm_status = "FALLBACK" if active_engine == "LocalEnterpriseChatModel" else "READY"

    components = [
        {
            "key": "database",
            "name": "关系型数据库",
            "status": "UP" if mysql_ok else "DOWN",
            "mode": db_dialect,
            "detail": f"连接池正常 ({db_dialect})" if mysql_ok else "数据库连接异常",
        },
        {
            "key": "redis",
            "name": "Redis 缓存与队列",
            "status": "UP" if redis_ok else "DOWN",
            "mode": "standalone" if redis_ok else "local_fallback",
            "detail": "分布式缓存与队列就绪" if redis_ok else "内存降级模式",
        },
        {
            "key": "qdrant",
            "name": "Qdrant 向量知识库",
            "status": "UP" if qdrant_ok else "DOWN",
            "mode": str(qdrant_info.get("client_mode") or "local_storage"),
            "detail": f"{qdrant_info.get('points_count', 0)} 切片 · {qdrant_info.get('vector_size', 1024)} 维",
        },
        {
            "key": "llm_engine",
            "name": "大模型推理引擎",
            "status": llm_status,
            "mode": active_engine,
            "detail": f"{llm_info.get('model')} · {'深度思考' if llm_info.get('thinking') else '极速模式'}",
        },
    ]

    data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "operator": {
            "username": current_user.username,
            "display_name": current_user.display_name,
            "role": current_user.role.value,
            "department": current_user.department,
        },
        "system_health": {
            "overall_status": overall_status,
            "components": components,
            "llm_engine": {
                "provider": llm_info.get("provider"),
                "model": llm_info.get("model"),
                "active_engine": llm_info.get("active_engine"),
                "status": llm_status,
                "thinking": bool(llm_info.get("thinking")),
                "has_api_key": bool(llm_info.get("has_api_key")),
                "api_key_masked": sanitized_cfg.get("api_key_masked", ""),
                "endpoint": llm_info.get("api_base"),
            },
            "qdrant": {
                "status": qdrant_info.get("status"),
                "client_mode": qdrant_info.get("client_mode"),
                "collection_name": qdrant_info.get("collection_name"),
                "points_count": int(qdrant_info.get("points_count") or 0),
                "vector_size": int(qdrant_info.get("vector_size") or 1024),
            },
            "active_ingestion_tasks": active_ingestion_tasks,
        },
        "telemetry": telemetry,
        "business": business,
    }

    return StandardResponse(
        code=200,
        message="监控全景已加载",
        data=data,
    )

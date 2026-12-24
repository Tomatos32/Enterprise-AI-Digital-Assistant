"""Non-Blocking Telemetry Persistence Store & Idempotent Historical Backfill.

Persists runtime metrics, tool execution audits, cognitive telemetry events, and
turn-level traces into MySQL 8.4 (or isolated SQLite in tests) via a bounded
background daemon writer so streaming chat hot paths are never blocked.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import logging
import math
from pathlib import Path
import queue
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.db.session import SessionLocal, is_testing_mode, session_scope
from backend.models.chat import ChatMessage
from backend.models.route_hard_case import RouteHardCase
from backend.models.telemetry import KnowledgeTaskRecord, TelemetryEvent, TraceRecord

logger = logging.getLogger(__name__)

VALID_HARD_CASE_SIGNALS = frozenset(
    {
        "semantic_ambiguous_or_miss",
        "llm_head_disagreement",
        "slot_clarification_escape_or_cancelled",
        "user_thumbs_down",
    }
)

QUEUE_MAXSIZE = 2048
FLUSH_BATCH_SIZE = 64
FLUSH_INTERVAL_SEC = 0.25
DEFAULT_LEDGER_PATH = Path("logs/knowledge_tasks_ledger.json")

_SECRET_RE = re.compile(
    r"((?:sk-lf-|pk-lf-|sk-)[a-zA-Z0-9_\-]{8,}|Bearer\s+[a-zA-Z0-9_\-\.]{12,})",
    re.IGNORECASE,
)
_PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_ID_CARD_RE = re.compile(r"(?<!\d)([1-9]\d{5})\d{8}(\d{3}[\dXx])(?!\d)")
_EMAIL_RE = re.compile(
    r"(?i)(?<![a-zA-Z0-9_.+-])([a-zA-Z0-9_.+-])[a-zA-Z0-9_.+-]*@([a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+)(?![a-zA-Z0-9-.])"
)

_queue: "queue.Queue[Tuple[str, Dict[str, Any]]]" = queue.Queue(maxsize=QUEUE_MAXSIZE)
_writer_lock = threading.Lock()
_writer_thread: Optional[threading.Thread] = None
_wakeup_event = threading.Event()
_drain_cond = threading.Condition()
_in_flight_count = 0
_dropped_count = 0
_last_drop_warn_ts = 0.0
_test_session_factory: Optional[Callable[[], Session]] = None


def redact_text(value: Optional[str], max_len: int = 255) -> Optional[str]:
    """Redacts API keys, bearer tokens, phone numbers, ID cards, and emails."""
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return ""
    cleaned = _SECRET_RE.sub("[REDACTED]", cleaned)
    cleaned = _ID_CARD_RE.sub(r"\g<1>********\g<2>", cleaned)
    cleaned = _PHONE_RE.sub(r"\g<1>****\g<2>", cleaned)
    cleaned = _EMAIL_RE.sub(r"\g<1>***@\g<2>", cleaned)
    return cleaned[:max_len]


def _redact_payload_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value, max_len=240)
    if isinstance(value, list):
        return [_redact_payload_value(item) for item in value[:20]]
    if isinstance(value, dict):
        return {str(k)[:64]: _redact_payload_value(v) for k, v in list(value.items())[:30]}
    if isinstance(value, float) and not math.isfinite(value):
        return 0.0
    return value


def serialize_redacted_payload(payload: Optional[Dict[str, Any]]) -> Optional[str]:
    """Serializes a dictionary payload after recursive PII and credential redaction."""
    if not payload:
        return None
    try:
        sanitized = _redact_payload_value(payload)
        return json.dumps(sanitized, ensure_ascii=False)
    except Exception as exc:
        logger.debug("[TelemetryStore] Failed to serialize payload_json: %s", exc)
        return None


def to_naive_utc(value: Any = None) -> datetime:
    """Converts datetime or ISO-8601 string into naive UTC datetime matching ORM columns."""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value
    if isinstance(value, str):
        text = value.strip()
        if text:
            normalized = f"{text[:-1]}+00:00" if text.endswith("Z") else text
            try:
                parsed = datetime.fromisoformat(normalized)
                if parsed.tzinfo is not None:
                    return parsed.astimezone(timezone.utc).replace(tzinfo=None)
                return parsed
            except ValueError:
                pass
    return datetime.now(timezone.utc).replace(tzinfo=None)


def get_active_session_factory() -> Optional[Callable[[], Session]]:
    """Returns active session factory, or None when persistence is disabled during unit tests."""
    if _test_session_factory is not None:
        return _test_session_factory
    if is_testing_mode():
        return None
    return SessionLocal


def is_persistence_enabled() -> bool:
    """Returns True when telemetry persistence is enabled for the active environment."""
    return get_active_session_factory() is not None


def get_test_session_factory() -> Optional[Callable[[], Session]]:
    """Returns explicitly configured test session factory if set."""
    return _test_session_factory


def configure_test_persistence(session_factory: Callable[[], Session]) -> None:
    """Enables telemetry persistence against an isolated SQLAlchemy session factory in tests."""
    global _test_session_factory
    flush_telemetry_queue(timeout_sec=1.0)
    _drain_queue_discard()
    _test_session_factory = session_factory


def reset_test_persistence() -> None:
    """Flushes pending items and disables test telemetry persistence override."""
    global _test_session_factory
    flush_telemetry_queue(timeout_sec=1.5)
    _drain_queue_discard()
    _test_session_factory = None


def _drain_queue_discard() -> None:
    """Empties any remaining queued items without writing (used strictly during test reset)."""
    while True:
        try:
            _queue.get_nowait()
            _queue.task_done()
        except queue.Empty:
            break


def _ensure_writer_started() -> None:
    global _writer_thread
    if _writer_thread is not None and _writer_thread.is_alive():
        return
    with _writer_lock:
        if _writer_thread is not None and _writer_thread.is_alive():
            return
        thread = threading.Thread(
            target=_writer_loop,
            name="telemetry-db-writer",
            daemon=True,
        )
        thread.start()
        _writer_thread = thread


def _enqueue_item(kind: str, data: Dict[str, Any]) -> bool:
    """Enqueues a persistence item without ever blocking hot request/streaming threads."""
    global _dropped_count, _last_drop_warn_ts
    if get_active_session_factory() is None:
        return False

    _ensure_writer_started()
    item = (kind, data)
    try:
        _queue.put_nowait(item)
        if _queue.qsize() >= FLUSH_BATCH_SIZE:
            _wakeup_event.set()
        return True
    except queue.Full:
        # Drop oldest item once to preserve recent telemetry under burst load.
        try:
            _queue.get_nowait()
            _queue.task_done()
        except queue.Empty:
            pass
        try:
            _queue.put_nowait(item)
            _dropped_count += 1
        except queue.Full:
            _dropped_count += 1
        now_mono = time.monotonic()
        if now_mono - _last_drop_warn_ts >= 10.0:
            _last_drop_warn_ts = now_mono
            logger.warning("[TelemetryStore] Queue full (%d); dropped oldest item(s), total_dropped=%d", QUEUE_MAXSIZE, _dropped_count)
        _wakeup_event.set()
        return False


def _persist_batch(
    batch: List[Tuple[str, Dict[str, Any]]],
    session_factory: Callable[[], Session],
) -> None:
    events: List[Dict[str, Any]] = []
    traces: List[Dict[str, Any]] = []
    faith_updates: List[Dict[str, Any]] = []
    msg_id_updates: List[Dict[str, Any]] = []
    hard_cases: List[Dict[str, Any]] = []

    for kind, data in batch:
        if kind == "event":
            events.append(data)
        elif kind == "trace":
            traces.append(data)
        elif kind == "trace_faithfulness":
            faith_updates.append(data)
        elif kind == "trace_message_id":
            msg_id_updates.append(data)
        elif kind == "hard_case":
            hard_cases.append(data)

    with session_scope(session_factory) as db:
        if events:
            _write_events_idempotent(db, events)
        if traces:
            _write_traces_idempotent(db, traces)
        if msg_id_updates:
            _apply_trace_message_id_updates(db, msg_id_updates)
        if faith_updates:
            _apply_trace_faithfulness_updates(db, faith_updates)
        if hard_cases:
            _write_hard_cases(db, hard_cases)


def _write_hard_cases(db: Session, hard_cases: List[Dict[str, Any]]) -> None:
    rows = [RouteHardCase(**item) for item in hard_cases if item.get("query_redacted")]
    if not rows:
        return
    try:
        db.add_all(rows)
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.warning("[TelemetryStore] Batch hard-case commit failed (%s); retrying per row.", exc)
        for obj in rows:
            try:
                db.add(obj)
                db.commit()
            except Exception:
                db.rollback()


def _write_events_idempotent(db: Session, events: List[Dict[str, Any]]) -> None:
    deduped: Dict[str, Dict[str, Any]] = {}
    for ev in events:
        uid = str(ev.get("event_uid") or "")[:64]
        if uid and uid not in deduped:
            deduped[uid] = ev
    if not deduped:
        return

    existing_uids: Set[str] = set(
        db.scalars(
            select(TelemetryEvent.event_uid).where(TelemetryEvent.event_uid.in_(list(deduped.keys())))
        ).all()
    )
    to_insert = [
        TelemetryEvent(**ev)
        for uid, ev in deduped.items()
        if uid not in existing_uids
    ]
    if not to_insert:
        return

    try:
        db.add_all(to_insert)
        db.commit()
    except IntegrityError:
        db.rollback()
        for obj in to_insert:
            try:
                db.add(obj)
                db.commit()
            except IntegrityError:
                db.rollback()


def _write_traces_idempotent(db: Session, traces: List[Dict[str, Any]]) -> None:
    deduped: Dict[str, Dict[str, Any]] = {}
    for tr in traces:
        tid = str(tr.get("trace_id") or "")[:64]
        if tid:
            deduped[tid] = tr
    if not deduped:
        return

    existing_rows = {
        row.trace_id: row
        for row in db.scalars(
            select(TraceRecord).where(TraceRecord.trace_id.in_(list(deduped.keys())))
        ).all()
    }

    new_rows: List[TraceRecord] = []
    for tid, tr in deduped.items():
        existing = existing_rows.get(tid)
        if existing is None:
            new_rows.append(TraceRecord(**tr))
            continue
        if tr.get("session_id"):
            existing.session_id = tr["session_id"]
        if tr.get("thread_id"):
            existing.thread_id = tr["thread_id"]
        if tr.get("message_id"):
            existing.message_id = tr["message_id"]
        if tr.get("intent"):
            existing.intent = tr["intent"]
        if float(tr.get("total_latency_ms") or 0.0) > 0:
            existing.total_latency_ms = float(tr["total_latency_ms"])
        if tr.get("top_rerank_score") is not None:
            existing.top_rerank_score = float(tr["top_rerank_score"])
        existing.input_tokens = max(int(existing.input_tokens or 0), int(tr.get("input_tokens") or 0))
        existing.output_tokens = max(int(existing.output_tokens or 0), int(tr.get("output_tokens") or 0))
        existing.cached_tokens = max(int(existing.cached_tokens or 0), int(tr.get("cached_tokens") or 0))
        existing.cache_hit = bool(existing.cache_hit or tr.get("cache_hit"))
        existing.node_count = max(int(existing.node_count or 0), int(tr.get("node_count") or 0))
        if tr.get("faithfulness_score") is not None:
            existing.faithfulness_score = float(tr["faithfulness_score"])
        if tr.get("faithfulness_alert"):
            existing.faithfulness_alert = True

    if not new_rows and not existing_rows:
        return

    try:
        if new_rows:
            db.add_all(new_rows)
        db.commit()
    except IntegrityError:
        db.rollback()
        for obj in new_rows:
            try:
                db.add(obj)
                db.commit()
            except IntegrityError:
                db.rollback()


def _apply_trace_message_id_updates(db: Session, updates: List[Dict[str, Any]]) -> None:
    tids = [str(u["trace_id"])[:64] for u in updates if u.get("trace_id") and u.get("message_id")]
    if not tids:
        return
    rows = {
        row.trace_id: row
        for row in db.scalars(select(TraceRecord).where(TraceRecord.trace_id.in_(tids))).all()
    }
    changed = False
    for upd in updates:
        row = rows.get(str(upd.get("trace_id") or "")[:64])
        msg_id = upd.get("message_id")
        if row is not None and msg_id:
            row.message_id = str(msg_id)[:64]
            changed = True
    if changed:
        db.commit()


def _apply_trace_faithfulness_updates(db: Session, updates: List[Dict[str, Any]]) -> None:
    tids = [str(u["trace_id"])[:64] for u in updates if u.get("trace_id")]
    if not tids:
        return
    rows = {
        row.trace_id: row
        for row in db.scalars(select(TraceRecord).where(TraceRecord.trace_id.in_(tids))).all()
    }
    changed = False
    for upd in updates:
        row = rows.get(str(upd.get("trace_id") or "")[:64])
        if row is None:
            continue
        score = upd.get("faithfulness_score")
        if score is not None:
            row.faithfulness_score = float(score)
        row.faithfulness_alert = bool(upd.get("faithfulness_alert"))
        changed = True
    if changed:
        db.commit()


def _writer_loop() -> None:
    global _in_flight_count
    while True:
        _wakeup_event.wait(timeout=FLUSH_INTERVAL_SEC)
        _wakeup_event.clear()

        while True:
            batch: List[Tuple[str, Dict[str, Any]]] = []
            while len(batch) < FLUSH_BATCH_SIZE:
                try:
                    batch.append(_queue.get_nowait())
                except queue.Empty:
                    break

            if not batch:
                break

            with _drain_cond:
                _in_flight_count += len(batch)

            session_factory = get_active_session_factory()
            try:
                if session_factory is not None:
                    _persist_batch(batch, session_factory)
            except Exception as exc:
                logger.warning("[TelemetryStore] Failed flushing batch (%d items): %s", len(batch), exc)
            finally:
                for _ in batch:
                    _queue.task_done()
                with _drain_cond:
                    _in_flight_count = max(0, _in_flight_count - len(batch))
                    if _queue.empty() and _in_flight_count == 0:
                        _drain_cond.notify_all()


def flush_telemetry_queue(timeout_sec: float = 0.15) -> bool:
    """Signals the daemon writer to flush immediately and waits up to timeout_sec."""
    if get_active_session_factory() is None:
        return True
    if _queue.empty() and _in_flight_count == 0:
        return True
    _ensure_writer_started()
    _wakeup_event.set()
    deadline = time.monotonic() + max(0.0, float(timeout_sec))
    with _drain_cond:
        while not (_queue.empty() and _in_flight_count == 0):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            _drain_cond.wait(timeout=min(remaining, 0.05))
    return True


def enqueue_event(
    *,
    category: str,
    name: Optional[str] = None,
    status: Optional[str] = None,
    trace_id: Optional[str] = None,
    session_id: Optional[str] = None,
    metric_value: Optional[float] = None,
    latency_ms: Optional[float] = None,
    summary: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
    event_uid: Optional[str] = None,
    source: str = "runtime",
    occurred_at: Any = None,
) -> bool:
    """Queues a redacted TelemetryEvent for non-blocking background persistence."""
    safe_metric: Optional[float] = None
    if metric_value is not None:
        val = float(metric_value)
        safe_metric = val if math.isfinite(val) else 0.0
    safe_latency: Optional[float] = None
    if latency_ms is not None:
        val = float(latency_ms)
        safe_latency = max(0.0, val) if math.isfinite(val) else 0.0

    uid = (str(event_uid).strip()[:64] if event_uid else f"ev_{uuid.uuid4().hex}")
    record: Dict[str, Any] = {
        "event_uid": uid,
        "category": str(category)[:32],
        "name": (str(name)[:120] if name is not None else None),
        "status": (str(status)[:32] if status is not None else None),
        "trace_id": (str(trace_id)[:64] if trace_id else None),
        "session_id": (str(session_id)[:64] if session_id else None),
        "metric_value": safe_metric,
        "latency_ms": safe_latency,
        "summary": redact_text(summary, max_len=255),
        "payload_json": serialize_redacted_payload(payload),
        "source": str(source or "runtime")[:32],
        "occurred_at": to_naive_utc(occurred_at),
    }
    return _enqueue_item("event", record)


def enqueue_trace(
    *,
    trace_id: str,
    session_id: Optional[str] = None,
    thread_id: Optional[str] = None,
    message_id: Optional[str] = None,
    intent: Optional[str] = None,
    total_latency_ms: float = 0.0,
    top_rerank_score: Optional[float] = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cached_tokens: int = 0,
    cache_hit: bool = False,
    node_count: int = 0,
    faithfulness_score: Optional[float] = None,
    faithfulness_alert: bool = False,
    source: str = "runtime",
    occurred_at: Any = None,
) -> bool:
    """Queues a TraceRecord upsert for non-blocking background persistence."""
    tid = str(trace_id or "").strip()[:64]
    if not tid:
        return False
    lat = float(total_latency_ms or 0.0)
    safe_lat = round(max(0.0, lat), 2) if math.isfinite(lat) else 0.0
    rerank_val = float(top_rerank_score) if top_rerank_score is not None and math.isfinite(float(top_rerank_score)) else None
    faith_val = float(faithfulness_score) if faithfulness_score is not None and math.isfinite(float(faithfulness_score)) else None

    record: Dict[str, Any] = {
        "trace_id": tid,
        "session_id": (str(session_id)[:64] if session_id else None),
        "thread_id": (str(thread_id)[:128] if thread_id else None),
        "message_id": (str(message_id)[:64] if message_id else None),
        "intent": (str(intent)[:32] if intent else None),
        "total_latency_ms": safe_lat,
        "top_rerank_score": rerank_val,
        "input_tokens": max(0, int(input_tokens or 0)),
        "output_tokens": max(0, int(output_tokens or 0)),
        "cached_tokens": max(0, int(cached_tokens or 0)),
        "cache_hit": bool(cache_hit),
        "node_count": max(0, int(node_count or 0)),
        "faithfulness_score": faith_val,
        "faithfulness_alert": bool(faithfulness_alert),
        "source": str(source or "runtime")[:32],
        "occurred_at": to_naive_utc(occurred_at),
    }
    return _enqueue_item("trace", record)


def build_hard_case_record(
    *,
    query: str,
    signal_type: str,
    predicted_label: Optional[str] = None,
    predicted_method: Optional[str] = None,
    confidence: Optional[float] = None,
    session_id: Optional[str] = None,
    message_id: Optional[str] = None,
    labeled_label: Optional[str] = None,
    status: str = "pending",
    created_at: Any = None,
) -> Optional[Dict[str, Any]]:
    """Build a strictly PII-redacted ``RouteHardCase`` dict (never stores ``user_id``)."""
    clean_signal = str(signal_type or "").strip()[:64]
    if clean_signal not in VALID_HARD_CASE_SIGNALS:
        logger.debug("[TelemetryStore] Ignored unknown hard-case signal_type=%r", clean_signal)
        return None
    redacted_query = (redact_text(query, max_len=500) or "").strip()
    if not redacted_query:
        return None
    safe_conf: Optional[float] = None
    if confidence is not None:
        try:
            val = float(confidence)
            if math.isfinite(val):
                safe_conf = round(max(0.0, min(1.0, val)), 6)
        except (TypeError, ValueError):
            safe_conf = None
    return {
        "session_id": (str(session_id).strip()[:64] if session_id else None),
        "message_id": (str(message_id).strip()[:64] if message_id else None),
        "query_redacted": redacted_query,
        "predicted_label": (str(predicted_label).strip()[:120] if predicted_label else None),
        "predicted_method": (str(predicted_method).strip()[:64] if predicted_method else None),
        "confidence": safe_conf,
        "signal_type": clean_signal,
        "created_at": to_naive_utc(created_at),
        "labeled_label": (str(labeled_label).strip()[:120] if labeled_label else None),
        "status": (str(status or "pending").strip()[:24] or "pending"),
    }


def enqueue_hard_case(
    *,
    query: str,
    signal_type: str,
    predicted_label: Optional[str] = None,
    predicted_method: Optional[str] = None,
    confidence: Optional[float] = None,
    session_id: Optional[str] = None,
    message_id: Optional[str] = None,
    created_at: Any = None,
) -> bool:
    """Queue a PII-redacted hard case for non-blocking persistence (no-op in isolated tests)."""
    from backend.core.config import settings

    if not bool(getattr(settings, "ROUTER_HARD_CASE_CAPTURE_ENABLED", True)):
        return False
    record = build_hard_case_record(
        query=query,
        signal_type=signal_type,
        predicted_label=predicted_label,
        predicted_method=predicted_method,
        confidence=confidence,
        session_id=session_id,
        message_id=message_id,
        created_at=created_at,
    )
    if record is None:
        return False
    return _enqueue_item("hard_case", record)


def write_hard_case_sync(
    db: Session,
    *,
    query: str,
    signal_type: str,
    predicted_label: Optional[str] = None,
    predicted_method: Optional[str] = None,
    confidence: Optional[float] = None,
    session_id: Optional[str] = None,
    message_id: Optional[str] = None,
    created_at: Any = None,
) -> Optional[RouteHardCase]:
    """Synchronously persist a single PII-redacted hard case inside an existing DB session."""
    from backend.core.config import settings

    if not bool(getattr(settings, "ROUTER_HARD_CASE_CAPTURE_ENABLED", True)):
        return None
    record = build_hard_case_record(
        query=query,
        signal_type=signal_type,
        predicted_label=predicted_label,
        predicted_method=predicted_method,
        confidence=confidence,
        session_id=session_id,
        message_id=message_id,
        created_at=created_at,
    )
    if record is None:
        return None
    row = RouteHardCase(**record)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def enqueue_trace_message_id(trace_id: Optional[str], message_id: Optional[str]) -> bool:
    """Queues a TraceRecord.message_id update for non-blocking persistence."""
    if not trace_id or not message_id:
        return False
    return _enqueue_item(
        "trace_message_id",
        {"trace_id": str(trace_id)[:64], "message_id": str(message_id)[:64]},
    )


def enqueue_trace_faithfulness(
    trace_id: Optional[str],
    faithfulness_score: Optional[float],
    faithfulness_alert: bool,
) -> bool:
    """Queues a TraceRecord faithfulness evaluation update for non-blocking persistence."""
    if not trace_id:
        return False
    safe_score: Optional[float] = None
    if faithfulness_score is not None:
        val = float(faithfulness_score)
        safe_score = round(max(0.0, min(1.0, val)), 4) if math.isfinite(val) else 0.0
    return _enqueue_item(
        "trace_faithfulness",
        {
            "trace_id": str(trace_id)[:64],
            "faithfulness_score": safe_score,
            "faithfulness_alert": bool(faithfulness_alert),
        },
    )


def _classify_intent_from_thought_steps(steps: List[Any]) -> str:
    """Deterministically classifies legacy assistant turn intent strictly from observed thought_steps."""
    parts: List[str] = []
    for item in steps:
        if isinstance(item, dict):
            for key in ("title", "label", "content", "detail", "step", "text"):
                val = item.get(key)
                if val:
                    parts.append(str(val))
        elif item is not None:
            parts.append(str(item))
    combined = " ".join(parts)
    if "准备审批" in combined:
        return "approval"
    if "查询数据" in combined or "整理工单" in combined:
        return "tool"
    if "查阅制度" in combined or "参考《" in combined:
        return "retrieve"
    return "chat"


def _parse_top_rerank_score(sources_raw: Optional[str]) -> Optional[float]:
    if not sources_raw:
        return None
    try:
        parsed = json.loads(sources_raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, list):
        return None
    scores: List[float] = []
    for entry in parsed:
        if not isinstance(entry, dict):
            continue
        raw_score = entry.get("rerank_score")
        if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool):
            val = float(raw_score)
            if math.isfinite(val):
                scores.append(val)
    return max(scores) if scores else None


def _parse_thought_steps(raw: Optional[str]) -> Optional[List[Any]]:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if isinstance(parsed, list) and len(parsed) > 0:
        return parsed
    return None


def backfill_historical_telemetry(
    db: Session,
    ledger_path: Optional[Path] = None,
) -> Dict[str, int]:
    """Idempotently backfills strictly observed historical facts from chat_messages & legacy ledger JSON.

    NEVER fabricates tool calls, rewrite/HyDE/slot/faithfulness samples, or guessed LLM token counts.
    """
    counts = {
        "ttft_events": 0,
        "routing_events": 0,
        "trace_records": 0,
        "knowledge_tasks": 0,
        "total_inserted": 0,
    }

    existing_bf_events: Set[str] = set(
        db.scalars(
            select(TelemetryEvent.event_uid).where(TelemetryEvent.event_uid.like("bf_msg_%"))
        ).all()
    )
    existing_bf_traces: Set[str] = set(
        db.scalars(
            select(TraceRecord.trace_id).where(TraceRecord.trace_id.like("bf_msg_%"))
        ).all()
    )

    assistant_msgs = db.scalars(
        select(ChatMessage).where(ChatMessage.role == "assistant").order_by(ChatMessage.id.asc())
    ).all()

    new_events: List[TelemetryEvent] = []
    new_traces: List[TraceRecord] = []

    for msg in assistant_msgs:
        occurred_at = to_naive_utc(msg.created_at)
        trace_id = f"bf_msg_{msg.id}"

        duration_val: Optional[float] = None
        if msg.duration_seconds is not None:
            cand = float(msg.duration_seconds)
            if math.isfinite(cand) and cand >= 0:
                duration_val = cand

        if duration_val is not None:
            ttft_uid = f"bf_msg_ttft_{msg.id}"
            if ttft_uid not in existing_bf_events:
                new_events.append(
                    TelemetryEvent(
                        event_uid=ttft_uid,
                        category="ttft",
                        name="historical",
                        status="ok",
                        trace_id=trace_id,
                        session_id=msg.session_id,
                        metric_value=duration_val,
                        latency_ms=round(duration_val * 1000.0, 2),
                        summary="historical_duration_seconds",
                        payload_json=None,
                        source="backfill_chat_messages",
                        occurred_at=occurred_at,
                    )
                )
                existing_bf_events.add(ttft_uid)
                counts["ttft_events"] += 1

        steps = _parse_thought_steps(msg.thought_steps)
        derived_intent: Optional[str] = None
        node_count = 0
        if steps is not None:
            derived_intent = _classify_intent_from_thought_steps(steps)
            node_count = len(steps)
            route_uid = f"bf_msg_route_{msg.id}"
            if route_uid not in existing_bf_events:
                new_events.append(
                    TelemetryEvent(
                        event_uid=route_uid,
                        category="routing",
                        name=derived_intent,
                        status="tier_historical",
                        trace_id=trace_id,
                        session_id=msg.session_id,
                        metric_value=0.0,
                        latency_ms=None,
                        summary="historical_thought_steps",
                        payload_json=json.dumps(
                            {
                                "secondary_intent": "",
                                "fallback_triggered": False,
                                "routing_method": "historical_thought_steps",
                            },
                            ensure_ascii=False,
                        ),
                        source="backfill_chat_messages",
                        occurred_at=occurred_at,
                    )
                )
                existing_bf_events.add(route_uid)
                counts["routing_events"] += 1

        if trace_id not in existing_bf_traces:
            top_rerank = _parse_top_rerank_score(msg.sources)
            new_traces.append(
                TraceRecord(
                    trace_id=trace_id,
                    session_id=msg.session_id,
                    thread_id=msg.session_id,
                    message_id=f"db_msg_{msg.id}",
                    intent=derived_intent,
                    total_latency_ms=round(duration_val * 1000.0, 2) if duration_val is not None else 0.0,
                    top_rerank_score=top_rerank,
                    input_tokens=0,
                    output_tokens=0,
                    cached_tokens=0,
                    cache_hit=False,
                    node_count=node_count,
                    faithfulness_score=None,
                    faithfulness_alert=False,
                    source="backfill_chat_messages",
                    occurred_at=occurred_at,
                )
            )
            existing_bf_traces.add(trace_id)
            counts["trace_records"] += 1

    target_ledger = ledger_path or DEFAULT_LEDGER_PATH
    new_tasks = _build_legacy_ledger_task_rows(db, target_ledger)
    counts["knowledge_tasks"] = len(new_tasks)

    if new_events or new_traces or new_tasks:
        try:
            db.add_all(new_events)
            db.add_all(new_traces)
            db.add_all(new_tasks)
            db.commit()
        except IntegrityError:
            db.rollback()
            logger.warning("[TelemetryStore] Concurrent backfill conflict detected; retrying per row")
            counts["ttft_events"] = _insert_rows_individually(db, [e for e in new_events if e.category == "ttft"])
            counts["routing_events"] = _insert_rows_individually(db, [e for e in new_events if e.category == "routing"])
            counts["trace_records"] = _insert_rows_individually(db, new_traces)
            counts["knowledge_tasks"] = _insert_rows_individually(db, new_tasks)

    counts["total_inserted"] = (
        counts["ttft_events"]
        + counts["routing_events"]
        + counts["trace_records"]
        + counts["knowledge_tasks"]
    )
    return counts


def _insert_rows_individually(db: Session, rows: List[Any]) -> int:
    inserted = 0
    for obj in rows:
        try:
            db.add(obj)
            db.commit()
            inserted += 1
        except IntegrityError:
            db.rollback()
    return inserted


def _build_legacy_ledger_task_rows(db: Session, ledger_path: Path) -> List[KnowledgeTaskRecord]:
    if not ledger_path.exists():
        return []
    try:
        raw = json.loads(ledger_path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("[TelemetryStore] Failed reading legacy knowledge ledger %s: %s", ledger_path, exc)
        return []

    raw_tasks = raw.get("tasks") if isinstance(raw, dict) else None
    if not isinstance(raw_tasks, list) or not raw_tasks:
        return []

    existing_ids: Set[str] = set(db.scalars(select(KnowledgeTaskRecord.task_id)).all())
    rows: List[KnowledgeTaskRecord] = []
    for item in raw_tasks:
        if not isinstance(item, dict):
            continue
        task_id = str(item.get("task_id") or "").strip()[:128]
        if not task_id or task_id in existing_ids:
            continue
        progress = item.get("progress")
        progress_current = int(progress.get("current", 0) or 0) if isinstance(progress, dict) else int(item.get("progress_current", 0) or 0)
        result_val = item.get("result")
        result_json = json.dumps(result_val, ensure_ascii=False) if result_val is not None else None
        rows.append(
            KnowledgeTaskRecord(
                task_id=task_id,
                task_type=str(item.get("task_type") or "upload")[:32],
                filename=str(item.get("filename") or "unknown")[:255],
                filepath=(str(item["filepath"])[:512] if item.get("filepath") else None),
                size_bytes=max(0, int(item.get("size_bytes") or 0)),
                category=(str(item["category"])[:64] if item.get("category") else None),
                execution_mode=str(item.get("execution_mode") or "sync")[:32],
                fallback_reason=(str(item["fallback_reason"])[:512] if item.get("fallback_reason") else None),
                uploader=str(item.get("uploader") or "admin")[:64],
                status=str(item.get("status") or "PENDING")[:32],
                stage=str(item.get("stage") or "QUEUED")[:32],
                stage_label=(str(item["stage_label"])[:128] if item.get("stage_label") else None),
                progress_current=max(0, min(100, progress_current)),
                message=(str(item["message"])[:512] if item.get("message") else None),
                result_json=result_json,
                error=(str(item["error"]) if item.get("error") is not None else None),
                failed_stage=(str(item["failed_stage"])[:32] if item.get("failed_stage") else None),
                created_at=to_naive_utc(item.get("created_at")),
                updated_at=to_naive_utc(item.get("updated_at") or item.get("created_at")),
            )
        )
        existing_ids.add(task_id)
    return rows


def get_persistence_backend_name(db: Session) -> str:
    """Returns normalized database dialect name ('mysql', 'sqlite', etc.)."""
    bind = db.get_bind()
    return str(getattr(getattr(bind, "dialect", None), "name", "sqlite"))


def _cli_main() -> int:
    parser = argparse.ArgumentParser(description="Telemetry persistence maintenance CLI")
    parser.add_argument("--backfill", action="store_true", help="Idempotently backfill historical facts")
    args = parser.parse_args()

    if not args.backfill:
        parser.print_help()
        return 0

    from sqlalchemy import func
    import sys

    with SessionLocal() as db:
        result = backfill_historical_telemetry(db)
        totals = {
            "telemetry_events": int(db.scalar(select(func.count(TelemetryEvent.id))) or 0),
            "trace_records": int(db.scalar(select(func.count(TraceRecord.id))) or 0),
            "knowledge_task_records": int(db.scalar(select(func.count(KnowledgeTaskRecord.id))) or 0),
        }
    sys.stdout.write(json.dumps({"backfill": result, "totals": totals}, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())

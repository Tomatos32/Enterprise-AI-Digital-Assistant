"""Comprehensive tests for telemetry DB persistence, backfill, window slicing, SLA alignment, and RBAC."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any, Dict, Generator

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import backend.api.v1.monitoring as monitoring_api
import backend.core.knowledge_ledger as ledger_module
import backend.core.runtime_config as runtime_config_module
from backend.core.metrics import (
    clear_cognitive_telemetry,
    clear_faithfulness_telemetry,
    clear_tool_audits,
    record_cache_hit,
    record_cache_miss,
    record_faithfulness_sample,
    record_hyde_event,
    record_llm_cached_tokens,
    record_llm_tokens,
    record_rewrite_event,
    record_routing_event,
    record_slot_extraction_event,
    record_tool_execution,
    record_ttft,
)
from backend.core.telemetry import clear_turn_traces
from backend.core.telemetry_store import (
    backfill_historical_telemetry,
    configure_test_persistence,
    enqueue_event,
    enqueue_trace,
    enqueue_trace_faithfulness,
    flush_telemetry_queue,
    reset_test_persistence,
)
from backend.db.session import Base, get_db
from backend.main import app
from backend.models.approval import Approval
from backend.models.chat import ChatMessage, ChatSession
from backend.models.telemetry import KnowledgeTaskRecord, TelemetryEvent, TraceRecord
from backend.models.ticket import Ticket


@pytest.fixture
def persisted_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Dict[str, Any], None, None]:
    """Creates an isolated SQLite DB wired into FastAPI get_db and telemetry_store writer."""
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=eng)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    def _override_get_db() -> Generator[Session, None, None]:
        db = SessionFactory()
        try:
            yield db
        finally:
            db.close()

    orig_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = _override_get_db
    monkeypatch.setattr(runtime_config_module, "RUNTIME_CONFIG_PATH", tmp_path / "runtime_config.json")
    runtime_config_module.reset_runtime_config(updated_by="telemetry_persist_test")

    async def _redis_up() -> bool:
        return True

    monkeypatch.setattr(monitoring_api, "check_redis_health", _redis_up)
    monkeypatch.setattr(monitoring_api, "check_mysql_health", lambda: True)
    monkeypatch.setattr(monitoring_api, "check_qdrant_health", lambda: True)

    configure_test_persistence(SessionFactory)
    clear_tool_audits()
    clear_cognitive_telemetry()
    clear_faithfulness_telemetry()
    clear_turn_traces()

    yield {
        "engine": eng,
        "session_factory": SessionFactory,
        "tmp_path": tmp_path,
        "client": TestClient(app),
    }

    reset_test_persistence()
    clear_tool_audits()
    clear_cognitive_telemetry()
    clear_faithfulness_telemetry()
    clear_turn_traces()
    app.dependency_overrides = orig_overrides
    runtime_config_module.reset_runtime_config(updated_by="telemetry_persist_teardown")
    eng.dispose()


def _auth_headers(client: TestClient, username: str) -> Dict[str, str]:
    resp = client.post("/api/v1/auth/switch-role", json={"username": username})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['data']['access_token']}"}


def test_persistence_write_flush_survives_memory_reset_and_redacts_pii(persisted_env: Dict[str, Any]) -> None:
    """Events and traces survive clearing in-memory buffers and redact secrets + PII."""
    client: TestClient = persisted_env["client"]
    sf = persisted_env["session_factory"]

    record_llm_tokens("deepseek-chat", "input", 320)
    record_llm_tokens("deepseek-chat", "output", 180)
    record_llm_cached_tokens("deepseek-chat", 160)
    record_cache_hit(1)
    record_cache_miss(1)
    record_ttft(0.18)
    record_tool_execution(
        "query_inventory",
        "success",
        0.042,
        summary="Bearer eyJhbGciOiJIUzI1NiJ9.supersecret123 13812345678 110101199001011234 user@corp.com",
    )
    record_routing_event(
        intent="retrieve",
        tier="tier_2_llm",
        routing_method="llm_classifier",
        confidence=0.91,
        secondary_intent="tool",
        fallback_triggered=False,
    )
    record_rewrite_event(
        original_query="联系 sk-secretkeyvalue9988 报销标准",
        standalone_query="差旅报销标准",
        sub_queries=["差旅报销"],
        domains=["FINANCE"],
        rewrite_method="llm",
        coreference_resolved=True,
        unified_pass=True,
        latency_ms=11.2,
    )
    record_slot_extraction_event(is_complete=True, extraction_method="hybrid_llm", merged_from_history=True)
    record_hyde_event(
        query="报销 13900001111",
        hyde_excerpt="假设文档 alice@example.com",
        method="llm",
        domain="FINANCE",
        cache_hit=True,
        unified_pass=True,
        latency_ms=9.5,
    )
    record_faithfulness_sample(
        trace_id="tr-persist-001",
        session_id="sess-persist-1",
        question="我的手机 13812345678 能报销吗",
        score=0.52,
        threshold=0.7,
        judge_provenance="llm:deepseek-chat",
        reason="缺少依据 sk-abc1234567890",
    )
    enqueue_trace(
        trace_id="tr-persist-001",
        session_id="sess-persist-1",
        thread_id="thr-1",
        intent="retrieve",
        total_latency_ms=245.5,
        top_rerank_score=0.88,
        input_tokens=320,
        output_tokens=180,
        cached_tokens=160,
        cache_hit=True,
        node_count=4,
    )
    enqueue_trace_faithfulness("tr-persist-001", 0.52, True)
    assert flush_telemetry_queue(timeout_sec=2.0) is True

    # Simulate process restart: clear all in-memory telemetry buffers
    clear_tool_audits()
    clear_cognitive_telemetry()
    clear_faithfulness_telemetry()
    clear_turn_traces()

    # Check raw DB rows are PII & secret redacted
    with sf() as db:
        all_rows = db.scalars(select(TelemetryEvent)).all()
        blob = " ".join(f"{r.summary or ''} {r.payload_json or ''}" for r in all_rows)
        for leak in ("eyJhbGciOiJIUzI1NiJ9", "sk-secretkeyvalue9988", "sk-abc1234567890", "13812345678", "13900001111", "110101199001011234", "user@corp.com", "alice@example.com"):
            assert leak not in blob

    admin_headers = _auth_headers(client, "admin")
    resp = client.get("/api/v1/admin/monitoring/overview", headers=admin_headers)
    assert resp.status_code == 200
    tel = resp.json()["data"]["telemetry"]

    assert tel["persistence"]["backend"] == "sqlite"
    assert tel["persistence"]["event_count"] >= 12
    assert tel["persistence"]["trace_count"] == 1
    assert tel["tokens"]["input_tokens"] == 320
    assert tel["tokens"]["output_tokens"] == 180
    assert tel["tokens"]["cached_tokens"] == 160
    assert tel["tokens"]["prefix_cache_hit_rate_percent"] == 50.0
    assert tel["prompt_cache"]["hits"] == 1
    assert tel["prompt_cache"]["misses"] == 1
    assert tel["ttft"]["total_observations"] == 1
    assert tel["tools"]["total_calls"] == 1
    assert tel["tools"]["recent_audits"][0]["tool_name"] == "query_inventory"
    assert tel["cognitive"]["routing"]["total_routed"] == 1
    assert tel["cognitive"]["routing"]["compound_count"] == 1
    assert tel["cognitive"]["rewriting"]["total_rewrites"] == 1
    assert tel["cognitive"]["rewriting"]["unified_pass_count"] == 1
    assert tel["cognitive"]["slots"]["total_extractions"] == 1
    assert tel["cognitive"]["slots"]["hybrid_llm_count"] == 1
    assert tel["cognitive"]["hyde"]["total_generations"] == 1
    assert tel["tracing"]["total_traces"] == 1
    assert tel["tracing"]["recent_traces"][0]["faithfulness_score"] == 0.52
    assert tel["tracing"]["recent_traces"][0]["faithfulness_alert"] is True
    assert tel["faithfulness"]["total_sampled"] == 1
    assert tel["faithfulness"]["low_score_alerts"] == 1
    assert len(tel["faithfulness"]["recent_alerts"]) == 1


def test_zero_double_counting_between_db_and_memory(persisted_env: Dict[str, Any]) -> None:
    """When DB contains events for a domain, overview reports DB totals only (never DB + memory)."""
    client: TestClient = persisted_env["client"]
    sf = persisted_env["session_factory"]

    with sf() as db:
        for i in range(2):
            db.add(
                TelemetryEvent(
                    event_uid=f"db_only_tool_{i}",
                    category="tool_call",
                    name="query_inventory",
                    status="success",
                    metric_value=0.01,
                    latency_ms=10.0,
                    summary="db_row",
                    source="runtime",
                )
            )
        db.commit()

    # Record extra events directly to in-memory buffer only by disabling persistence momentarily
    reset_test_persistence()
    for _ in range(5):
        record_tool_execution("query_inventory", "success", 0.02, summary="mem_only")
    configure_test_persistence(sf)

    admin_headers = _auth_headers(client, "admin")
    resp = client.get("/api/v1/admin/monitoring/overview", headers=admin_headers)
    assert resp.status_code == 200
    tools_data = resp.json()["data"]["telemetry"]["tools"]
    assert tools_data["total_calls"] == 2
    assert len(tools_data["recent_audits"]) == 2
    assert all(a["summary"] == "db_row" for a in tools_data["recent_audits"])


def test_window_filtering_and_rbac(persisted_env: Dict[str, Any]) -> None:
    """Window parameter filters telemetry and business entities consistently; non-admin gets 401/403."""
    client: TestClient = persisted_env["client"]
    sf = persisted_env["session_factory"]
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    with sf() as db:
        db.add_all(
            [
                ChatSession(session_id="w-new", user_id="employee", title="新会话", created_at=now - timedelta(hours=2)),
                ChatSession(session_id="w-old", user_id="employee", title="旧会话", created_at=now - timedelta(days=40)),
                ChatMessage(session_id="w-new", role="user", content="Q-new", created_at=now - timedelta(hours=2)),
                ChatMessage(session_id="w-old", role="user", content="Q-old", created_at=now - timedelta(days=40)),
                Approval(
                    approval_id="APR-W-NEW", thread_id="t1", item_name="A", quantity=1, unit_price=10.0,
                    total_price=10.0, department="IT", status="PENDING", created_at=now - timedelta(hours=2),
                ),
                Approval(
                    approval_id="APR-W-OLD", thread_id="t2", item_name="B", quantity=1, unit_price=10.0,
                    total_price=10.0, department="IT", status="APPROVED", created_at=now - timedelta(days=40),
                ),
                Ticket(
                    ticket_id="TCK-W-NEW", title="new", description="d", priority="P3", department="IT",
                    status="OPEN", created_at=now - timedelta(hours=2),
                ),
                Ticket(
                    ticket_id="TCK-W-OLD", title="old", description="d", priority="P3", department="IT",
                    status="OPEN", created_at=now - timedelta(days=40),
                ),
                TelemetryEvent(
                    event_uid="ev-w-new", category="routing", name="chat", status="tier_1_guard",
                    occurred_at=now - timedelta(hours=2),
                ),
                TelemetryEvent(
                    event_uid="ev-w-3d", category="routing", name="retrieve", status="tier_2_llm",
                    occurred_at=now - timedelta(days=3),
                ),
                TelemetryEvent(
                    event_uid="ev-w-10d", category="routing", name="tool", status="tier_1_directive",
                    occurred_at=now - timedelta(days=10),
                ),
                TraceRecord(trace_id="tr-w-new", intent="chat", occurred_at=now - timedelta(hours=2)),
                TraceRecord(trace_id="tr-w-10d", intent="tool", occurred_at=now - timedelta(days=10)),
            ]
        )
        db.commit()

    assert client.get("/api/v1/admin/monitoring/overview?window=24h").status_code == 401
    emp_headers = _auth_headers(client, "employee")
    assert client.get("/api/v1/admin/monitoring/overview?window=24h", headers=emp_headers).status_code == 403

    admin_headers = _auth_headers(client, "admin")
    d24 = client.get("/api/v1/admin/monitoring/overview?window=24h", headers=admin_headers).json()["data"]
    assert d24["telemetry"]["persistence"]["event_count"] == 1
    assert d24["telemetry"]["persistence"]["trace_count"] == 1
    assert d24["business"]["chat"]["total_sessions"] == 1
    assert d24["business"]["approvals"]["total_count"] == 1
    assert d24["business"]["sla"]["total_tickets"] == 1

    d7 = client.get("/api/v1/admin/monitoring/overview?window=7d", headers=admin_headers).json()["data"]
    assert d7["telemetry"]["cognitive"]["routing"]["total_routed"] == 2

    d30 = client.get("/api/v1/admin/monitoring/overview?window=30d", headers=admin_headers).json()["data"]
    assert d30["telemetry"]["cognitive"]["routing"]["total_routed"] == 3
    assert d30["telemetry"]["tracing"]["total_traces"] == 2
    assert d30["business"]["chat"]["total_sessions"] == 1

    dall = client.get("/api/v1/admin/monitoring/overview?window=all", headers=admin_headers).json()["data"]
    assert dall["business"]["chat"]["total_sessions"] == 2
    assert dall["business"]["approvals"]["total_count"] == 2
    assert dall["business"]["sla"]["total_tickets"] == 2


def test_idempotent_historical_backfill_zero_fake_data(persisted_env: Dict[str, Any]) -> None:
    """Backfill derives strictly observed facts only and adds 0 rows on second execution."""
    sf = persisted_env["session_factory"]
    tmp_path: Path = persisted_env["tmp_path"]
    legacy_ledger = tmp_path / "legacy_ledger.json"
    legacy_ledger.write_text(
        json.dumps(
            {
                "tasks": [
                    {
                        "task_id": "legacy-task-1",
                        "task_type": "upload",
                        "filename": "handbook.md",
                        "size_bytes": 2048,
                        "category": "HR",
                        "execution_mode": "sync",
                        "uploader": "admin",
                        "status": "SUCCESS",
                        "stage": "COMPLETED",
                        "progress": {"current": 100, "total": 100},
                        "result": {"chunks_indexed": 12},
                        "created_at": "2026-12-10T08:00:00+00:00",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    with sf() as db:
        db.add(ChatSession(session_id="bf-sess-1", user_id="employee", title="历史会话"))
        db.flush()
        db.add_all(
            [
                ChatMessage(session_id="bf-sess-1", role="user", content="查年假"),
                ChatMessage(
                    session_id="bf-sess-1",
                    role="assistant",
                    content="参考制度",
                    duration_seconds=1.2,
                    thought_steps=json.dumps([{"title": "查阅制度", "detail": "参考《考勤制度》"}], ensure_ascii=False),
                    sources=json.dumps([{"title": "考勤制度", "rerank_score": 0.91}], ensure_ascii=False),
                ),
                ChatMessage(
                    session_id="bf-sess-1",
                    role="assistant",
                    content="已创建审批",
                    duration_seconds=0.8,
                    thought_steps=json.dumps([{"title": "准备审批"}], ensure_ascii=False),
                ),
                ChatMessage(
                    session_id="bf-sess-1",
                    role="assistant",
                    content="查询库存",
                    duration_seconds=0.5,
                    thought_steps=json.dumps([{"title": "查询数据"}], ensure_ascii=False),
                ),
                ChatMessage(
                    session_id="bf-sess-1",
                    role="assistant",
                    content="普通回答",
                    duration_seconds=None,
                    thought_steps=None,
                ),
            ]
        )
        db.commit()

        first = backfill_historical_telemetry(db, ledger_path=legacy_ledger)
        assert first["ttft_events"] == 3
        assert first["routing_events"] == 3
        assert first["trace_records"] == 4
        assert first["knowledge_tasks"] == 1

        # Strictly zero fabricated categories
        cats = set(db.scalars(select(TelemetryEvent.category)).all())
        assert cats == {"ttft", "routing"}
        routing_intents = sorted(
            db.scalars(select(TelemetryEvent.name).where(TelemetryEvent.category == "routing")).all()
        )
        assert routing_intents == ["approval", "retrieve", "tool"]
        tiers = set(
            db.scalars(select(TelemetryEvent.status).where(TelemetryEvent.category == "routing")).all()
        )
        assert tiers == {"tier_historical"}
        max_rerank = db.scalar(select(func.max(TraceRecord.top_rerank_score)))
        assert max_rerank == pytest.approx(0.91)

        # Idempotent second run inserts 0
        second = backfill_historical_telemetry(db, ledger_path=legacy_ledger)
        assert second["total_inserted"] == 0
        assert db.scalar(select(func.count(KnowledgeTaskRecord.id))) == 1


def test_sla_alignment_transfer_closed_breach_and_cancelled(persisted_env: Dict[str, Any]) -> None:
    """Verifies transfer anchor reset, closed ticket resolved_at check, and CANCELLED separation."""
    client: TestClient = persisted_env["client"]
    sf = persisted_env["session_factory"]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    recent_transfer_iso = (now - timedelta(minutes=10)).replace(tzinfo=timezone.utc).isoformat()

    with sf() as db:
        db.add_all(
            [
                # Transferred P0 created 90m ago, transferred 10m ago -> within 30m SLA
                Ticket(
                    ticket_id="SLA-TRANSFER-OK",
                    title="转派工单",
                    description="d",
                    priority="P0",
                    department="IT",
                    status="OPEN",
                    created_at=now - timedelta(minutes=90),
                    workflow_logs=json.dumps([{"action": "transfer", "timestamp_utc": recent_transfer_iso}]),
                ),
                # Closed P1 resolved after 180m (> 120m limit) -> breached
                Ticket(
                    ticket_id="SLA-CLOSED-LATE",
                    title="超时闭环",
                    description="d",
                    priority="P1",
                    department="IT",
                    status="RESOLVED",
                    created_at=now - timedelta(minutes=240),
                    resolved_at=now - timedelta(minutes=60),
                ),
                # Closed legacy P2 with null resolved_at/closed_at -> fallback within_sla=True
                Ticket(
                    ticket_id="SLA-CLOSED-LEGACY",
                    title="历史闭环",
                    description="d",
                    priority="P2",
                    department="HR",
                    status="CLOSED",
                    created_at=now - timedelta(days=5),
                ),
                # Cancelled P0 -> excluded from breached & compliance denominator
                Ticket(
                    ticket_id="SLA-CANCELLED",
                    title="已取消工单",
                    description="d",
                    priority="P0",
                    department="IT",
                    status="CANCELLED",
                    created_at=now - timedelta(minutes=300),
                ),
            ]
        )
        db.commit()

    admin_headers = _auth_headers(client, "admin")
    sla = client.get("/api/v1/admin/monitoring/overview", headers=admin_headers).json()["data"]["business"]["sla"]
    assert sla["total_tickets"] == 4
    assert sla["open_tickets"] == 1
    assert sla["closed_tickets"] == 2
    assert sla["cancelled_tickets"] == 1
    assert sla["open_tickets"] + sla["closed_tickets"] + sla["cancelled_tickets"] == sla["total_tickets"]
    assert sla["breached_tickets"] == 1
    # 2 within SLA out of 3 evaluable (non-cancelled) = 66.7%
    assert sla["overall_compliance_percent"] == 66.7

    by_id = {t["ticket_id"]: t for t in sla["recent_tickets"]}
    assert by_id["SLA-TRANSFER-OK"]["within_sla"] is True
    assert by_id["SLA-CLOSED-LATE"]["within_sla"] is False
    assert by_id["SLA-CLOSED-LEGACY"]["within_sla"] is True
    assert by_id["SLA-CANCELLED"]["sla_state"] == "已取消"


def test_knowledge_ledger_db_primary_persistence(persisted_env: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Knowledge task ledger reads/writes MySQL/SQLite table primary and survives JSON cache reset."""
    tmp_path: Path = persisted_env["tmp_path"]
    monkeypatch.setattr(ledger_module, "LEDGER_PATH", ledger_module._DEFAULT_LEDGER_PATH)
    # Redirect JSON mirror safety away from repo logs/ only via fallback; DB writes happen first.
    ledger_module.reset_ledger_cache()

    created = ledger_module.record_task_created(
        task_id="db-ledger-task-1",
        task_type="upload",
        filename="security_policy_test.md",
        category="SECURITY",
        execution_mode="sync",
        uploader="admin",
        size_bytes=512,
        status="PROGRESS",
        stage="INDEXING",
    )
    assert created["task_id"] == "db-ledger-task-1"
    updated = ledger_module.update_task_record(
        "db-ledger-task-1",
        status="SUCCESS",
        stage="COMPLETED",
        progress_current=100,
        result={"chunks_indexed": 7},
    )
    assert updated is not None and updated["status"] == "SUCCESS"

    # Simulate fresh container with cleared cache
    ledger_module.reset_ledger_cache()
    fetched = ledger_module.get_task_record("db-ledger-task-1")
    assert fetched is not None and fetched["result"]["chunks_indexed"] == 7
    tasks = ledger_module.list_task_records(limit=10)
    assert any(t["task_id"] == "db-ledger-task-1" for t in tasks)
    docs_map = ledger_module.get_uploaded_documents_map()
    assert docs_map["security_policy_test.md"]["chunks_indexed"] == 7
    assert docs_map["security_policy_test.md"]["category"] == "SECURITY"

    # Verify duplicate enqueue_event idempotency on DB
    assert enqueue_event(event_uid="dup-uid-1", category="ttft", name="t", metric_value=0.1) is True
    assert enqueue_event(event_uid="dup-uid-1", category="ttft", name="t", metric_value=0.2) is True
    assert flush_telemetry_queue(timeout_sec=2.0) is True
    with persisted_env["session_factory"]() as db:
        cnt = db.scalar(select(func.count(TelemetryEvent.id)).where(TelemetryEvent.event_uid == "dup-uid-1"))
        assert cnt == 1
    _ = tmp_path

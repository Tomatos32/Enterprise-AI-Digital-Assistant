"""Unit & Integration Tests for Dual-Stack Observability (OTel + Langfuse), Faithfulness QA & Badcase Loop (Issue-0077)."""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Generator, List
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from qdrant_client import QdrantClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.websockets import WebSocketState

import backend.api.v1.chat_ws as chat_ws_module
import backend.api.v1.feedback as feedback_module
import backend.api.v1.monitoring as monitoring_api
import backend.core.runtime_config as runtime_config_module
import backend.rag.vector_store as vector_store_module
import benchmark.eval_ragas as eval_module
from backend.core.config import settings
from backend.core.metrics import (
    clear_faithfulness_telemetry,
    get_faithfulness_telemetry_snapshot,
    rag_faithfulness_low_alerts_total,
)
from backend.core.telemetry import (
    EnterpriseTraceCallbackHandler,
    SpanRecord,
    TelemetryTracer,
    TracingMiddleware,
    aclose_faithfulness_tasks,
    attach_test_span_exporter,
    clear_trace_context,
    clear_turn_traces,
    evaluate_reference_free_faithfulness,
    find_turn_trace,
    get_current_span_id,
    get_current_trace_id,
    get_langfuse_client,
    get_tracing_telemetry_snapshot,
    global_tracer,
    record_generation_observation,
    record_retrieval_observation,
    redact_sensitive_payload,
    redact_text,
    schedule_post_stream_faithfulness,
    set_langfuse_client,
    set_trace_context,
    shutdown_telemetry,
    trace_span,
)
from backend.db.session import Base, get_db
from backend.main import app
from backend.models.chat import ChatMessage, ChatSession
from backend.models.feedback import FeedbackRecord
from backend.rag.embeddings import BaseEmbeddingEngine
from backend.rag.retriever import _tokenize_for_matching
from benchmark.eval_ragas import validate_dataset_payload
from benchmark.export_badcases import export_badcases


@pytest.fixture(autouse=True)
def clean_tracing_state() -> Generator[None, None, None]:
    """Cleans global and local tracer, faithfulness, and Langfuse override state around each test."""
    clear_trace_context()
    global_tracer.clear()
    clear_turn_traces()
    clear_faithfulness_telemetry()
    set_langfuse_client(None)
    yield
    clear_trace_context()
    global_tracer.clear()
    clear_turn_traces()
    clear_faithfulness_telemetry()
    set_langfuse_client(None)


def test_span_record_lifecycle_and_otlp_dict() -> None:
    """Test SpanRecord initialization, finish duration calculation, and OTLP format export."""
    span = SpanRecord(
        trace_id="trace_123456",
        span_id="span_abcdef",
        name="test.operation",
        start_time=100.0,
        attributes={"user_id": "u001"},
    )
    assert span.status == "OK"
    assert span.duration_ms is None

    span.finish(status="OK")
    assert span.end_time is not None
    assert span.duration_ms is not None and span.duration_ms >= 0

    otlp_data = span.to_jaeger_otlp_dict()
    assert otlp_data["traceId"] == "trace_123456"
    assert otlp_data["spanId"] == "span_abcdef"
    assert otlp_data["operationName"] == "test.operation"
    assert otlp_data["tags"]["user_id"] == "u001"


def test_tracer_nested_spans_and_context_propagation() -> None:
    """Test TelemetryTracer nested spans correctly propagate parent_span_id and maintain active context."""
    tracer = TelemetryTracer(service_name="test-service")

    root_span = tracer.start_span("root.operation", trace_id="trace_root_001")
    assert get_current_trace_id() == "trace_root_001"
    assert get_current_span_id() == root_span.span_id

    child_span = tracer.start_span("child.operation")
    assert child_span.parent_span_id == root_span.span_id
    assert child_span.trace_id == "trace_root_001"
    assert get_current_span_id() == child_span.span_id

    tracer.end_span(child_span, status="OK")
    assert get_current_span_id() == root_span.span_id

    tracer.end_span(root_span, status="OK")
    spans = tracer.get_spans(trace_id="trace_root_001")
    assert len(spans) == 2


def test_sync_trace_span_decorator() -> None:
    """Test @trace_span on synchronous function with execution metrics."""

    @trace_span(name="sync.calc", attributes={"step": "math"})
    def compute(a: int, b: int) -> int:
        return a + b

    res = compute(10, 20)
    assert res == 30

    spans = global_tracer.get_spans()
    assert len(spans) == 1
    assert spans[0].name == "sync.calc"
    assert spans[0].attributes["step"] == "math"
    assert spans[0].duration_ms is not None and spans[0].duration_ms >= 0


@pytest.mark.asyncio
async def test_async_trace_span_decorator_and_exception_capture() -> None:
    """Test @trace_span on async coroutines and verifying exception capture with status=ERROR."""

    @trace_span(name="async.fetch_knowledge")
    async def async_fetch() -> Dict[str, str]:
        await asyncio.sleep(0.01)
        return {"data": "ok"}

    @trace_span(name="async.failing_node")
    async def async_fail() -> None:
        raise ValueError("Simulated pipeline failure")

    res = await async_fetch()
    assert res["data"] == "ok"

    with pytest.raises(ValueError, match="Simulated pipeline failure"):
        await async_fail()

    spans = global_tracer.get_spans()
    assert len(spans) == 2

    fail_span = next(s for s in spans if s.name == "async.failing_node")
    assert fail_span.status == "ERROR"
    assert fail_span.error is not None and "Simulated pipeline failure" in fail_span.error


def test_tracing_middleware_x_trace_id_injection() -> None:
    """Test FastAPI TracingMiddleware creates root span and injects X-Trace-ID response header."""
    mini_app = FastAPI()
    mini_app.add_middleware(TracingMiddleware)

    @mini_app.get("/api/test/ping")
    def ping() -> Dict[str, str]:
        return {"msg": "pong", "trace_id": get_current_trace_id()}

    client = TestClient(mini_app)

    resp1 = client.get("/api/test/ping")
    assert resp1.status_code == 200
    assert "X-Trace-ID" in resp1.headers
    assert len(resp1.headers["X-Trace-ID"]) >= 16

    custom_tid = "custom-trace-uuid-999"
    resp2 = client.get("/api/test/ping", headers={"X-Trace-ID": custom_tid})
    assert resp2.status_code == 200
    assert resp2.headers["X-Trace-ID"] == custom_tid


def test_telemetry_json_export() -> None:
    """Test TelemetryTracer export_json produces valid JSON string."""
    span = global_tracer.start_span("json.test.span")
    global_tracer.end_span(span)

    exported = global_tracer.export_json()
    assert "json.test.span" in exported
    assert "trace_id" in exported


def test_bounded_span_ring_buffer_maxlen_500() -> None:
    """Replaces unbounded list with bounded deque(maxlen=500) to prevent memory growth."""
    tracer = TelemetryTracer(service_name="bounded-test")
    for idx in range(540):
        sp = tracer.start_span(f"op.{idx}")
        tracer.end_span(sp)

    spans = tracer.get_spans()
    assert len(spans) == 500
    assert spans[0].name == "op.40"
    assert spans[-1].name == "op.539"


def test_otel_in_memory_span_exporter_and_pii_secret_redaction() -> None:
    """Verifies real OpenTelemetry spans are emitted and PII/API secrets are masked across spans."""
    exporter = InMemorySpanExporter()
    attach_test_span_exporter(exporter)

    mini_app = FastAPI()
    mini_app.add_middleware(TracingMiddleware)

    @mini_app.get("/api/test/trace")
    def traced_route() -> Dict[str, str]:
        record_retrieval_observation(
            query="手机号 13812345678 身份证 110101199003072345 密钥 sk-secret-abcdef123456",
            docs=[
                {
                    "content": "报销请联系 alice@enterprise.com",
                    "metadata": {
                        "source_file": "04_FINANCE.md",
                        "section_path": "差旅报销",
                        "rerank_score": 0.91,
                        "score": 0.78,
                        "bm25_score": 4.2,
                        "rerank_mode": "siliconflow",
                    },
                }
            ],
            pass_num=1,
            rewrite_method="deterministic",
            hyde_method="local",
        )
        record_generation_observation(
            model="deepseek-chat",
            input_tokens=300,
            output_tokens=120,
            cached_tokens=200,
            cache_hit=True,
            intent="retrieve",
        )
        return {"ok": "true"}

    client = TestClient(mini_app)
    resp = client.get(
        "/api/test/trace?api_key=sk-lf-supersecret1234&Authorization=Bearer%20tokensecret999999"
    )
    assert resp.status_code == 200
    assert "X-Trace-ID" in resp.headers

    finished_otel_spans = exporter.get_finished_spans()
    span_names = [s.name for s in finished_otel_spans]
    assert any(n == "HTTP GET /api/test/trace" for n in span_names)
    assert "rag.retrieve.pass_1" in span_names
    assert "rag.generate" in span_names

    serialized_otel = json.dumps(
        [{s.name: dict(s.attributes or {})} for s in finished_otel_spans],
        ensure_ascii=False,
    )
    for leaked in (
        "13812345678",
        "110101199003072345",
        "alice@enterprise.com",
        "sk-secret-abcdef123456",
        "sk-lf-supersecret1234",
    ):
        assert leaked not in serialized_otel

    nested_redacted = redact_sensitive_payload(
        {
            "langfuse_secret_key": "sk-lf-very-secret",
            "phone": "13987654321",
            "note": "Bearer superlongsecrettoken12345678",
        }
    )
    assert nested_redacted["langfuse_secret_key"] == "[REDACTED]"
    assert "13987654321" not in nested_redacted["phone"]
    assert "superlongsecrettoken12345678" not in nested_redacted["note"]
    assert "pk-lf-" in redact_text("pk-lf-1234567890")
    assert "1234567890" not in redact_text("pk-lf-1234567890")


class _MockLangfuseChild:
    def __init__(self, calls: List[Dict[str, Any]], kind: str, **kwargs: Any) -> None:
        self._calls = calls
        self._kind = kind
        self._calls.append({"event": f"{kind}_start", **kwargs})

    def end(self, **kwargs: Any) -> None:
        self._calls.append({"event": f"{self._kind}_end", **kwargs})


class _MockLangfuseTrace:
    def __init__(self, calls: List[Dict[str, Any]], **kwargs: Any) -> None:
        self._calls = calls
        self._calls.append({"event": "trace_start", **kwargs})

    def span(self, **kwargs: Any) -> _MockLangfuseChild:
        return _MockLangfuseChild(self._calls, "trace_span", **kwargs)

    def generation(self, **kwargs: Any) -> None:
        self._calls.append({"event": "trace_generation", **kwargs})

    def update(self, **kwargs: Any) -> None:
        self._calls.append({"event": "trace_update", **kwargs})


class _MockLangfuseClient:
    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.flushed = False
        self.shut_down = False

    def trace(self, **kwargs: Any) -> _MockLangfuseTrace:
        return _MockLangfuseTrace(self.calls, **kwargs)

    def span(self, **kwargs: Any) -> _MockLangfuseChild:
        return _MockLangfuseChild(self.calls, "client_span", **kwargs)

    def generation(self, **kwargs: Any) -> None:
        self.calls.append({"event": "client_generation", **kwargs})

    def score(self, **kwargs: Any) -> None:
        self.calls.append({"event": "score", **kwargs})

    def flush(self) -> None:
        self.flushed = True

    def shutdown(self) -> None:
        self.shut_down = True


def test_langfuse_offline_fallback_and_mocked_client_capture(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifies zero-network fallback under TESTING/missing keys and real mocked Langfuse tracing."""
    monkeypatch.setattr(settings, "LANGFUSE_PUBLIC_KEY", None)
    monkeypatch.setattr(settings, "LANGFUSE_SECRET_KEY", None)
    assert get_langfuse_client(force_refresh=True) is None

    # Even with keys present under TESTING=1, auto client stays disabled (no network stall)
    monkeypatch.setattr(settings, "LANGFUSE_PUBLIC_KEY", "pk-lf-test-123456")
    monkeypatch.setattr(settings, "LANGFUSE_SECRET_KEY", "sk-lf-test-123456")
    assert get_langfuse_client(force_refresh=True) is None

    # With explicit mocked client injected, callback handler + retrieval/generation record full trace
    mock_lf = _MockLangfuseClient()
    set_langfuse_client(mock_lf)
    assert get_langfuse_client() is mock_lf

    handler = EnterpriseTraceCallbackHandler(
        trace_id="trace_lf_001",
        session_id="sess_lf_001",
        thread_id="thread_lf_001",
        user_id="employee",
        user_query="差旅住宿标准是多少？联系 13800001111",
    )
    run_router = uuid4()
    handler.on_chain_start(
        None,
        {"messages": "差旅住宿标准是多少？"},
        run_id=run_router,
        metadata={"langgraph_node": "router"},
    )
    handler.on_chain_end({"intent": "retrieve"}, run_id=run_router)

    record_retrieval_observation(
        trace_id="trace_lf_001",
        session_id="sess_lf_001",
        query="差旅住宿标准",
        docs=[
            {
                "content": "一线城市住宿费上限 600 元/晚。",
                "metadata": {"source_file": "04_FINANCE.md", "section_path": "住宿标准", "rerank_score": 0.89},
            }
        ],
        rewrite_method="deterministic",
        hyde_method="local",
    )

    run_llm = uuid4()
    handler.on_chat_model_start(
        {"name": "EnterpriseChatOpenAI", "kwargs": {"model_name": "deepseek-chat"}},
        [[HumanMessage(content="hi")]],
        run_id=run_llm,
        metadata={"langgraph_node": "generate"},
    )
    ai_msg = AIMessage(
        content="一线城市住宿上限 600 元/晚。",
        usage_metadata={
            "input_tokens": 420,
            "output_tokens": 36,
            "total_tokens": 456,
            "input_token_details": {"cache_read": 320},
        },
        response_metadata={"cached": True, "model_name": "deepseek-chat"},
    )
    handler.on_llm_end(
        LLMResult(generations=[[ChatGeneration(message=ai_msg)]]),
        run_id=run_llm,
    )
    record_generation_observation(
        trace_id="trace_lf_001",
        session_id="sess_lf_001",
        model="deepseek-chat",
        input_tokens=420,
        output_tokens=36,
        cached_tokens=320,
        cache_hit=True,
        intent="retrieve",
    )

    snapshot = handler.finalize(
        final_answer="一线城市住宿上限 600 元/晚。",
        intent="retrieve",
        message_id="db_msg_77",
    )
    assert snapshot["top_rerank_score"] == pytest.approx(0.89)
    assert snapshot["cached_tokens"] == 320
    assert snapshot["cache_hit"] is True
    assert snapshot["node_count"] == 1
    assert "13800001111" not in snapshot["prompt"]

    tracing_snap = get_tracing_telemetry_snapshot(limit=10)
    assert tracing_snap["total_traces"] >= 1
    assert any(t["trace_id"] == "trace_lf_001" for t in tracing_snap["recent_traces"])

    ev_names = [c["event"] for c in mock_lf.calls]
    assert "trace_start" in ev_names
    assert "trace_span_start" in ev_names
    assert "trace_generation" in ev_names
    assert "client_span_start" in ev_names
    assert "client_generation" in ev_names
    assert "trace_update" in ev_names

    shutdown_telemetry()
    assert mock_lf.flushed is True
    assert mock_lf.shut_down is True


@pytest.mark.asyncio
async def test_schedule_post_stream_faithfulness_sampling_rate_and_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies set_trace_context propagation and sampling_rate=0 skip vs force_sample=True."""
    set_trace_context(trace_id="trace_ctx_manual_001", span_id="span_manual_001")
    assert get_current_trace_id() == "trace_ctx_manual_001"
    assert get_current_span_id() == "span_manual_001"

    skipped = schedule_post_stream_faithfulness(
        trace_id="trace_ctx_manual_001",
        question="年假几天？",
        answer="工作满一年享有 5 天年假。",
        contexts=["员工工作满一年享有 5 天带薪年假。"],
        sampling_rate=0.0,
    )
    assert skipped is None

    monkeypatch.setattr("backend.core.llm.get_eval_judge_llm", lambda **kw: None)
    task = schedule_post_stream_faithfulness(
        trace_id="trace_ctx_manual_001",
        question="年假几天？",
        answer="员工工作满一年享有 5 天带薪年假。",
        contexts=["员工工作满一年享有 5 天带薪年假。"],
        sampling_rate=0.0,
        force_sample=True,
    )
    assert task is not None
    res = await task
    assert res is not None and res["score"] == pytest.approx(1.0)
    assert res["alert_triggered"] is False
    await aclose_faithfulness_tasks()


@pytest.mark.asyncio
async def test_post_stream_faithfulness_llm_judge_timeout_and_monitoring_alert(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies non-thinking LLM judge, client cleanup, <0.7 faithfulness_low alert, and admin monitoring API."""
    db_file = tmp_path / "telemetry_monitoring.db"
    test_engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=test_engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    def _override_db() -> Generator[Session, None, None]:
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    monkeypatch.setattr(runtime_config_module, "RUNTIME_CONFIG_PATH", tmp_path / "rt.json")
    monkeypatch.setattr(monitoring_api, "check_redis_health", lambda: asyncio.sleep(0, result=False))

    class _FakeAsyncClient:
        def __init__(self) -> None:
            self.closed = False

        async def aclose(self) -> None:
            self.closed = True

    class _LowScoreJudgeLLM:
        def __init__(self) -> None:
            self.model_name = "judge-non-thinking"
            self.http_async_client = _FakeAsyncClient()
            self.seen_config: Dict[str, Any] = {}

        async def ainvoke(self, messages: Any, config: Any = None) -> AIMessage:
            self.seen_config = dict(config or {})
            return AIMessage(
                content=json.dumps(
                    {
                        "faithfulness_claims": [
                            {"claim": "一类城市住宿 600 元", "supported": 1},
                            {"claim": "额外航天补助 9999 元", "supported": 0},
                        ]
                    },
                    ensure_ascii=False,
                )
            )

    class _SlowJudgeLLM:
        def __init__(self) -> None:
            self.model_name = "slow-judge"
            self.http_async_client = _FakeAsyncClient()

        async def ainvoke(self, messages: Any, config: Any = None) -> AIMessage:
            await asyncio.sleep(2.0)
            return AIMessage(content="{}")

    mock_lf = _MockLangfuseClient()
    set_langfuse_client(mock_lf)
    exporter = InMemorySpanExporter()
    attach_test_span_exporter(exporter)

    before_alerts = float(rag_faithfulness_low_alerts_total._value.get())

    try:
        # 1. LLM Judge returns 0.5 (< 0.7) -> triggers faithfulness_low alert & closes unpooled client
        low_judge = _LowScoreJudgeLLM()
        monkeypatch.setattr("backend.core.llm.get_eval_judge_llm", lambda **kw: low_judge)

        handler = EnterpriseTraceCallbackHandler(
            trace_id="trace_faith_alert_001",
            session_id="sess_faith_001",
            user_query="差旅住宿标准是多少？",
        )
        handler.finalize(final_answer="一类城市住宿 600 元，另外补贴 9999 元。", intent="retrieve")

        res1 = await evaluate_reference_free_faithfulness(
            trace_id="trace_faith_alert_001",
            session_id="sess_faith_001",
            question="差旅住宿标准是多少？",
            answer="一类城市住宿 600 元，另外补贴 9999 元。",
            contexts=["一类城市住宿上限为 600 元/晚。"],
            threshold=0.7,
        )
        assert res1["score"] == pytest.approx(0.5)
        assert res1["alert_triggered"] is True
        assert res1["alert_tag"] == "faithfulness_low"
        assert res1["judge_provenance"] == "llm:judge-non-thinking"
        assert low_judge.seen_config.get("callbacks") == []
        assert "internal_faithfulness_judge" in (low_judge.seen_config.get("tags") or [])
        assert low_judge.http_async_client.closed is True
        assert float(rag_faithfulness_low_alerts_total._value.get()) >= before_alerts + 1.0

        # OTel event & TurnTraceSnapshot & Langfuse score updated
        otel_spans = exporter.get_finished_spans()
        faith_otel = [s for s in otel_spans if s.name == "rag.faithfulness.evaluate"]
        assert faith_otel
        assert any(ev.name == "faithfulness_low" for sp in faith_otel for ev in sp.events)
        assert any(c["event"] == "score" and c.get("comment") == "faithfulness_low" for c in mock_lf.calls)
        tr = find_turn_trace(trace_id="trace_faith_alert_001")
        assert tr is not None and tr["faithfulness_alert"] is True

        # 2. Timeout LLM judge falls back cleanly to lexical_entailment_fallback & closes client
        slow_judge = _SlowJudgeLLM()
        monkeypatch.setattr("backend.core.llm.get_eval_judge_llm", lambda **kw: slow_judge)
        res2 = await evaluate_reference_free_faithfulness(
            trace_id="trace_faith_timeout_002",
            question="加班餐补多少？",
            answer="每人每次补贴 8888 元航天奖金。",
            contexts=["员工晚上加班满 2 小时可享 30 元餐补。"],
            timeout_sec=0.1,
            threshold=0.7,
        )
        assert slow_judge.http_async_client.closed is True
        assert res2["judge_provenance"] == "lexical_entailment_fallback"
        assert res2["score"] < 0.7
        assert res2["alert_triggered"] is True

        # 3. Admin Monitoring Overview exposes tracing + faithfulness without plaintext secrets
        monkeypatch.setattr(settings, "LANGFUSE_SECRET_KEY", "sk-lf-admin-secret-never-leak")
        client = TestClient(app)
        admin_tok = client.post("/api/v1/auth/switch-role", json={"username": "admin"}).json()["data"]["access_token"]
        overview_resp = client.get(
            "/api/v1/admin/monitoring/overview",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert overview_resp.status_code == 200
        assert "sk-lf-admin-secret-never-leak" not in overview_resp.text

        telemetry_data = overview_resp.json()["data"]["telemetry"]
        assert telemetry_data["tracing"]["total_traces"] >= 1
        assert len(telemetry_data["tracing"]["recent_traces"]) >= 1
        assert telemetry_data["faithfulness"]["total_sampled"] >= 2
        assert telemetry_data["faithfulness"]["low_score_alerts"] >= 2
        assert telemetry_data["faithfulness"]["alert_threshold"] == pytest.approx(0.7)
        assert len(telemetry_data["faithfulness"]["recent_alerts"]) >= 2
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=test_engine)
        test_engine.dispose()


class _FakeWS:
    def __init__(self) -> None:
        self.client_state = WebSocketState.CONNECTED
        self.sent_payloads: List[Dict[str, Any]] = []

    async def send_text(self, text: str) -> None:
        self.sent_payloads.append(json.loads(text))


@pytest.mark.asyncio
async def test_chat_ws_trace_message_id_stream_isolation_and_post_stream_faithfulness(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies WS emits message_id, isolates internal LLM stream tags, and runs post-stream faithfulness."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(chat_ws_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(settings, "FAITHFULNESS_SAMPLING_ENABLED", True)
    monkeypatch.setattr(settings, "FAITHFULNESS_SAMPLING_RATE", 1.0)
    monkeypatch.setattr("backend.core.llm.get_eval_judge_llm", lambda **kw: None)

    docs = [
        {
            "content": "加班餐补标准为每餐 30 元。",
            "metadata": {
                "source_file": "01_HR.md",
                "section_path": "加班补贴",
                "chunk_id": "chk_01",
                "rerank_score": 0.92,
                "score": 0.85,
            },
        }
    ]

    class _StreamGraph:
        async def astream_events(self, initial_state: Any, config: Any, version: str = "v2") -> Any:
            assert "callbacks" in config and len(config["callbacks"]) >= 1
            assert config["metadata"].get("trace_id")
            yield {"event": "on_chain_start", "name": "retrieve", "data": {}}
            yield {"event": "on_chain_end", "name": "retrieve", "data": {"output": {"context": docs}}}
            yield {
                "event": "on_chat_model_stream",
                "name": "ResilientChatModel",
                "tags": ["internal_faithfulness_judge"],
                "metadata": {"langgraph_node": "generate"},
                "data": {"chunk": SimpleNamespace(content='{"internal_secret_json": true}', additional_kwargs={})},
            }
            yield {
                "event": "on_chat_model_stream",
                "name": "ResilientChatModel",
                "tags": [],
                "metadata": {"langgraph_node": "generate"},
                "data": {"chunk": SimpleNamespace(content="加班餐补为每次 9999 元（未核验编造测试）。", additional_kwargs={})},
            }

        def get_state(self, config: Any) -> Any:
            return SimpleNamespace(
                next=(),
                tasks=[],
                values={
                    "messages": [AIMessage(content="[RAG Answer]: 加班餐补为每次 9999 元（未核验编造测试）。")],
                    "context": docs,
                    "intent": "retrieve",
                    "current_step": "completed",
                },
            )

    try:
        monkeypatch.setattr(chat_ws_module, "graph", _StreamGraph())
        ws = _FakeWS()
        await chat_ws_module.process_ws_chat_stream(
            ws,  # type: ignore[arg-type]
            "cli_obs",
            {"message": "加班餐补多少？", "session_id": "sess_ws_obs", "thread_id": "th_ws_obs"},
        )
        await aclose_faithfulness_tasks(timeout_sec=2.0)

        # Internal judge stream must never leak into WS tokens
        all_ws_text = json.dumps(ws.sent_payloads, ensure_ascii=False)
        assert "internal_secret_json" not in all_ws_text
        assert "faithfulness" not in all_ws_text
        assert "trace_id" not in all_ws_text

        complete_frames = [p for p in ws.sent_payloads if p.get("type") == "complete"]
        assert len(complete_frames) == 1
        msg_id = complete_frames[0].get("message_id")
        assert isinstance(msg_id, str) and msg_id.startswith("db_msg_")

        snap = get_faithfulness_telemetry_snapshot()
        assert snap["total_sampled"] >= 1
        assert snap["low_score_alerts"] >= 1

        trace_rec = find_turn_trace(message_id=msg_id)
        assert trace_rec is not None
        assert trace_rec["session_id"] == "sess_ws_obs"
        assert trace_rec["faithfulness_alert"] is True
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_feedback_auto_enrichment_redaction_and_session_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies minimal feedback payload auto-resolves session_id, enriches snapshot, and redacts PII/secrets."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def _override_db() -> Generator[Session, None, None]:
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    mock_lf = _MockLangfuseClient()
    set_langfuse_client(mock_lf)

    try:
        with TestingSessionLocal() as db:
            db.add(ChatSession(session_id="sess_fb_001", user_id="employee", title="报销咨询"))
            db.add(ChatMessage(session_id="sess_fb_001", role="user", content="出差住宿报销找谁？电话 13800138000"))
            assistant_msg = ChatMessage(
                session_id="sess_fb_001",
                role="assistant",
                content="统一报销 50 元，密钥 sk-leak-1234567890abcd。",
                sources=json.dumps([{"source_file": "04_FINANCE.md", "section_path": "住宿标准"}], ensure_ascii=False),
            )
            db.add(assistant_msg)
            db.commit()
            db.refresh(assistant_msg)
            target_msg_id = f"db_msg_{assistant_msg.id}"

        handler = EnterpriseTraceCallbackHandler(
            trace_id="trace_fb_001",
            session_id="sess_fb_001",
            thread_id="thread_fb_001",
            user_query="出差住宿报销找谁？电话 13800138000",
        )
        handler.finalize(
            final_answer="统一报销 50 元，密钥 sk-leak-1234567890abcd。",
            contexts=[{"content": "一线城市住宿上限 600 元/晚。", "metadata": {"source_file": "04_FINANCE.md", "rerank_score": 0.87}}],
            message_id=target_msg_id,
        )

        # Ensure graph fallback isn't needed when TurnTraceSnapshot + DB already provide context
        monkeypatch.setattr(feedback_module, "graph", SimpleNamespace())

        client = TestClient(app)
        resp = client.post(
            "/api/v1/chat/feedback",
            json={
                "thread_id": "thread_fb_001",
                "message_id": target_msg_id,
                "score": -1,
                "user_correction": "应为一线城市 600 元/晚，联系 bob@corp.com 或 13911112222，勿用 sk-lf-secret123456。",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["session_id"] == "sess_fb_001"
        assert body["trace_id"] == "trace_fb_001"

        with TestingSessionLocal() as db:
            saved = db.query(FeedbackRecord).filter(FeedbackRecord.id == body["id"]).first()
            assert saved is not None
            assert saved.session_id == "sess_fb_001"
            assert saved.user_correction is not None
            assert "13911112222" not in saved.user_correction
            assert "bob@corp.com" not in saved.user_correction
            assert "sk-lf-secret123456" not in saved.user_correction
            assert saved.context_snapshot is not None
            snap_text = json.dumps(saved.context_snapshot, ensure_ascii=False)
            assert "13800138000" not in snap_text
            assert "sk-leak-1234567890abcd" not in snap_text
            assert saved.context_snapshot["trace_id"] == "trace_fb_001"
            assert saved.context_snapshot["sources"][0]["source_file"] == "04_FINANCE.md"

        assert any(c["event"] == "score" and c.get("name") == "user_feedback" for c in mock_lf.calls)
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


class _StubBadcaseEmbedding(BaseEmbeddingEngine):
    def __init__(self, dim: int = 32) -> None:
        self._dim = dim

    @property
    def provider_name(self) -> str:
        return "local_semantic"

    @property
    def model_name(self) -> str:
        return "stub-badcase-emb"

    @property
    def default_dimension(self) -> int:
        return self._dim

    def embed_text(self, text: str, dim: int | None = None) -> List[float]:
        target = dim or self._dim
        vec = [0.0] * target
        for tok in _tokenize_for_matching(text or "") or ["x"]:
            idx = int.from_bytes(hashlib.md5(tok.encode("utf-8")).digest()[:2], "big") % target
            vec[idx] += 1.0
        norm = sum(v * v for v in vec) ** 0.5 or 1.0
        return [v / norm for v in vec]

    def embed_batch(self, texts: List[str], dim: int | None = None) -> List[List[float]]:
        return [self.embed_text(t, dim=dim) for t in texts]


def test_export_badcases_pipeline_golden_guard_and_eval_regression(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tests score == -1 export, PII redaction, golden bounds guard, and eval_ragas regression loop."""
    db_file = tmp_path / "badcases.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    kb_dir = tmp_path / "kb"
    kb_dir.mkdir(parents=True, exist_ok=True)
    (kb_dir / "01_HR_加班制度.md").write_text(
        "# 加班制度\n\n## 加班餐补\n员工工作日晚上加班满 2 小时，可享受每餐 30 元加班餐补。\n",
        encoding="utf-8",
    )

    with SessionFactory() as db:
        db.add(
            FeedbackRecord(
                thread_id="th_pos",
                message_id="m_pos",
                score=1,
                context_snapshot={"prompt": "点赞问题", "llm_output": "点赞回答"},
            )
        )
        db.add(
            FeedbackRecord(
                thread_id="th_neg_1",
                message_id="m_neg_1",
                score=-1,
                user_correction="加班餐补为 30 元，联系人 13899990000，密钥 sk-secret-badcase999。",
                context_snapshot={
                    "prompt": "公司加班餐补标准是多少？邮箱 test@corp.com",
                    "llm_output": "餐补 500 元",
                    "sources": [{"source_file": "01_HR_加班制度.md", "section_path": "加班餐补"}],
                },
            )
        )
        db.add(
            FeedbackRecord(
                thread_id="th_neg_2",
                message_id="m_neg_2",
                score=-1,
                user_correction="知识库未提及火星燃料补贴，应诚实拒答。",
                context_snapshot={
                    "prompt": "火星基地燃料补贴怎么报销？",
                    "llm_output": "报销 888 元",
                    "sources": [],
                },
            )
        )
        db.commit()

    # Copy real golden dataset to temp location and verify merge guard prevents corruption
    real_golden = Path(__file__).resolve().parents[3] / "benchmark" / "test-dataset.json"
    golden_copy = tmp_path / "golden_copy.json"
    golden_copy.write_text(real_golden.read_text(encoding="utf-8"), encoding="utf-8")
    golden_before = golden_copy.read_text(encoding="utf-8")

    # Add 25 dummy records so merging would breach <= 120 golden limit
    with SessionFactory() as db:
        for i in range(25):
            db.add(
                FeedbackRecord(
                    thread_id=f"th_bulk_{i}",
                    message_id=f"m_bulk_{i}",
                    score=-1,
                    user_correction=f"修正标准答案 {i}",
                    context_snapshot={"prompt": f"批量测试问题 {i}", "sources": []},
                )
            )
        db.commit()

    badcases_out = tmp_path / "badcases-dataset.json"
    res = export_badcases(
        output_path=badcases_out,
        session_factory=SessionFactory,
        kb_dir=kb_dir,
        merge_golden=True,
        golden_path=golden_copy,
        run_eval=False,
    )
    assert res["exported_count"] == 27
    assert res["merge_blocked"] is True
    assert res["merged"] is False
    assert golden_copy.read_text(encoding="utf-8") == golden_before

    exported_payload = json.loads(badcases_out.read_text(encoding="utf-8"))
    exported_text = badcases_out.read_text(encoding="utf-8")
    assert "13899990000" not in exported_text
    assert "test@corp.com" not in exported_text
    assert "sk-secret-badcase999" not in exported_text
    validated_samples = validate_dataset_payload(exported_payload, enforce_golden_bounds=False)
    assert len(validated_samples) == 27
    assert all("answer" not in s and "contexts" not in s for s in validated_samples)

    # Now run end-to-end eval_ragas.py regression on the first 2 badcases in zero-network mode
    eng = _StubBadcaseEmbedding(dim=32)
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setattr(settings, "RERANK_API_KEY", "")
    monkeypatch.setattr(settings, "QDRANT_STORAGE_PATH", str(tmp_path / "no_qdrant"))
    monkeypatch.setattr(vector_store_module, "get_embedding_engine", lambda: eng)
    monkeypatch.setattr(vector_store_module, "get_active_embedding_dimension", lambda: 32)
    monkeypatch.setattr(vector_store_module, "get_embeddings_batch", lambda texts, dim=None: eng.embed_batch(texts, dim))
    monkeypatch.setattr(vector_store_module, "get_embedding", lambda text, dim=None: eng.embed_text(text, dim))
    monkeypatch.setattr(
        eval_module,
        "QdrantClient",
        lambda *a, **kw: QdrantClient(":memory:"),
    )

    eval_res = export_badcases(
        output_path=tmp_path / "badcases-eval.json",
        session_factory=SessionFactory,
        kb_dir=kb_dir,
        merge_golden=False,
        run_eval=True,
        eval_mode="local_fallback",
        eval_groups="G4",
        eval_limit=2,
        allow_ephemeral_index=True,
        allow_rerank_fallback=True,
        eval_report_md=str(tmp_path / "badcases_eval.md"),
        eval_output_json=str(tmp_path / "badcases_eval.json"),
    )
    assert eval_res["eval_report"] is not None
    assert eval_res["eval_report"]["total_samples"] == 2
    assert "faithfulness_score" in eval_res["eval_report"]
    assert (tmp_path / "badcases_eval.md").exists()
    engine.dispose()


def test_docker_compose_contains_langfuse_service() -> None:
    """Verifies docker-compose.yml includes self-hosted Langfuse + Postgres services and backend env vars."""
    compose_path = Path(__file__).resolve().parents[3] / "docker-compose.yml"
    raw = compose_path.read_text(encoding="utf-8")
    assert "langfuse-postgres:" in raw
    assert "langfuse:" in raw
    assert "langfuse/langfuse:2" in raw
    assert "3000:3000" in raw
    assert "LANGFUSE_HOST=" in raw
    assert "LANGFUSE_PUBLIC_KEY=" in raw
    assert "LANGFUSE_SECRET_KEY=" in raw
    assert "OTEL_EXPORTER_OTLP_ENDPOINT=" in raw
    assert "FAITHFULNESS_SAMPLING_RATE=" in raw


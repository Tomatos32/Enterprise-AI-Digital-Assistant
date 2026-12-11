"""Isolated Unit & Integration Tests for Engineering-Layer Hard Refusal & Traceable Citations (Issue-0069 CP-5)."""

import importlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.websockets import WebSocketState

import backend.api.v1.chat_ws as chat_ws_module
import backend.core.runtime_config as runtime_config_module
from backend.api.v1.chat_ws import build_traceable_sources, process_ws_chat_stream
from backend.db.session import Base
from backend.graph.nodes.generate_node import (
    _is_low_confidence_context,
    generate_node,
    resolve_effective_min_score,
)
from backend.graph.state import AgentState
from backend.models.chat import ChatMessage

generate_node_module = importlib.import_module("backend.graph.nodes.generate_node")


@pytest.fixture(autouse=True)
def isolated_runtime_cfg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Isolates runtime configuration JSON persistence across every test."""
    cfg_path = tmp_path / "runtime_config.json"
    monkeypatch.setattr(runtime_config_module, "RUNTIME_CONFIG_PATH", cfg_path)
    runtime_config_module.reset_runtime_config(updated_by="cp5_test_setup")
    yield
    runtime_config_module.reset_runtime_config(updated_by="cp5_test_teardown")


# ---------------------------------------------------------------------------
# 1. _is_low_confidence_context & resolve_effective_min_score
# ---------------------------------------------------------------------------


def test_is_low_confidence_context_rejects_noise_and_length_bypass() -> None:
    """Verifies len > 20 bypass is gone and low rerank_score cannot be overridden."""
    long_irrelevant = "这是一段超过二十个字符的无关企业制度噪声内容，用于验证工程层阈值拦截生效。"
    assert len(long_irrelevant) > 20

    # Empty context
    assert _is_low_confidence_context([], min_score=0.16) is True

    # Content > 20 chars with missing scores -> rejected
    assert _is_low_confidence_context(
        [{"content": long_irrelevant, "metadata": {"filename": "noise.md"}}],
        min_score=0.16,
    ) is True

    # Content > 20 chars with rerank_score < floor -> rejected
    assert _is_low_confidence_context(
        [{"content": long_irrelevant, "metadata": {"rerank_score": 0.11}}],
        min_score=0.16,
    ) is True

    # bm25_score > 0 MUST NOT override a low rerank_score
    assert _is_low_confidence_context(
        [
            {
                "content": long_irrelevant,
                "metadata": {"rerank_score": 0.08, "bm25_score": 6.4, "score": 0.72},
            }
        ],
        min_score=0.16,
    ) is True

    # Dense score below max(0.20, floor) -> rejected
    assert _is_low_confidence_context(
        [{"content": long_irrelevant, "metadata": {"score": 0.18}}],
        min_score=0.16,
    ) is True

    # Malformed/NaN rerank_score must not fall through to bm25_score
    assert _is_low_confidence_context(
        [{"content": long_irrelevant, "metadata": {"rerank_score": float("nan"), "bm25_score": 3.0}}],
        min_score=0.16,
    ) is True

    # Unscored synthetic reasoning metadata (including removed legacy bypass type) -> rejected
    legacy_reasoning_type = "graph" + "_rag_topological_reasoning"
    assert _is_low_confidence_context(
        [
            {
                "content": long_irrelevant,
                "metadata": {"type": legacy_reasoning_type, "triples_count": 0},
            }
        ],
        min_score=0.16,
    ) is True
    assert _is_low_confidence_context(
        [
            {
                "content": "实体路径：采购申请 -> 超过5万元 -> CFO与分管VP审批",
                "metadata": {"type": legacy_reasoning_type, "triples_count": 2},
            }
        ],
        min_score=0.16,
    ) is True


def test_is_low_confidence_context_accepts_valid_signals_and_min_score_precedence() -> None:
    """Validates confident rerank, dense, and pure-BM25 signals plus threshold precedence."""
    assert _is_low_confidence_context(
        [{"content": "一线城市住宿标准 600 元/晚。", "metadata": {"rerank_score": 0.16}}],
        min_score=0.16,
    ) is False

    assert _is_low_confidence_context(
        [{"content": "一线城市住宿标准 600 元/晚。", "metadata": {"score": 0.25}}],
        min_score=0.16,
    ) is False

    # Pure BM25 hit (neither rerank_score nor score present) with non-empty content
    assert _is_low_confidence_context(
        [{"content": "年假标准：工作满一年享有5天带薪年假。", "metadata": {"bm25_score": 2.4}}],
        min_score=0.16,
    ) is False

    # Cross-track threshold contract: rerank_min_score overrides rag_min_score when present
    assert resolve_effective_min_score(SimpleNamespace(rag_min_score=0.16)) == pytest.approx(0.16)
    assert resolve_effective_min_score(
        SimpleNamespace(rag_min_score=0.16, rerank_min_score=0.42)
    ) == pytest.approx(0.42)


# ---------------------------------------------------------------------------
# 2. generate_node Engineering-Layer Hard Refusal & Grounding Preservation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_generate_node_hard_refusal_blocks_hallucinating_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When retrieval confidence is low or empty, get_chat_llm() MUST NOT be called."""
    get_llm_calls = 0
    ainvoke_calls = 0

    class HallucinatingLLM:
        async def ainvoke(self, messages: Any) -> AIMessage:
            nonlocal ainvoke_calls
            ainvoke_calls += 1
            return AIMessage(content="火星基地飞船燃油补贴每公里报销 9999 元。")

    def _forbidden_get_chat_llm() -> Any:
        nonlocal get_llm_calls
        get_llm_calls += 1
        return HallucinatingLLM()

    monkeypatch.setattr(generate_node_module, "get_chat_llm", _forbidden_get_chat_llm)

    low_conf_cases: List[List[Dict[str, Any]]] = [
        [],
        [
            {
                "content": "公司员工工作满一年可享受带薪年假五天，这是无关的检索噪音文档。",
                "metadata": {
                    "source_file": "01_HR_ATTENDANCE_LEAVE.md",
                    "rerank_score": 0.04,
                    "bm25_score": 4.8,
                },
            }
        ],
        [
            {
                "content": "没有分数字段的超长文本片段，绝对不能再因为长度大于二十就放行。",
                "metadata": {"filename": "unscored_doc.md"},
            }
        ],
    ]

    forbidden_debug_tokens = [
        "0.16",
        "effective_floor",
        "rerank_min_score",
        "rag_min_score",
        "rerank_score",
        "bm25_score",
        "generate_node",
        "retrieve_node",
        "router_node",
        "LangGraph",
        "Self-Correction",
        "Low Confidence",
        "local_fallback",
        "火星基地飞船燃油补贴每公里报销",
    ]

    for ctx in low_conf_cases:
        state: AgentState = {
            "messages": [HumanMessage(content="外星飞船补给报销额度是多少？")],
            "user_id": "emp_refusal",
            "session_id": "sess_refusal",
            "intent": "retrieve",
            "context": ctx,
            "metadata": {},
        }
        result = await generate_node(state)
        answer = result["messages"][0].content

        assert get_llm_calls == 0
        assert ainvoke_calls == 0
        assert "[RAG Answer]" not in answer
        assert "【依据制度】" not in answer
        assert "暂未在知识库中检索到" in answer
        assert result["metadata"]["answer_kind"] == "refusal"
        assert any(owner in answer for owner in ("HR", "财务部", "归口部门"))
        for bad in forbidden_debug_tokens:
            assert bad not in answer, f"Leaked forbidden token '{bad}' in refusal: {answer}"


@pytest.mark.asyncio
async def test_generate_node_preserves_grounding_and_prefix_cache_for_confident_contexts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Confident rerank and dense contexts invoke get_chat_llm() with byte-identical Prefix Cache layout."""
    captured_batches: List[List[Any]] = []

    class GroundedFakeLLM:
        async def ainvoke(self, messages: Any) -> AIMessage:
            captured_batches.append(list(messages))
            return AIMessage(content="[RAG Answer]: 依据制度规定，采购超过50000元需CFO与VP联合审批。")

    monkeypatch.setattr(generate_node_module, "get_chat_llm", lambda: GroundedFakeLLM())

    # 1. Confident rerank_score >= floor
    res_rerank = await generate_node(
        {
            "messages": [HumanMessage(content="超5万元采购谁审批？")],
            "user_id": "emp_ok",
            "session_id": "sess_ok",
            "intent": "retrieve",
            "context": [
                {
                    "content": "采购金额在 50,000 元以上的重大采购，须由 CFO 与分管 VP 联合审批。",
                    "metadata": {
                        "source_file": "02_PROCUREMENT.md",
                        "section_path": "审批权限",
                        "rerank_score": 0.78,
                    },
                }
            ],
            "metadata": {},
        }
    )
    assert len(captured_batches) == 1
    batch1 = captured_batches[0]
    assert "02_PROCUREMENT.md" not in str(batch1[0].content)
    dynamic_1 = "\n".join(str(m.content) for m in batch1[1:-1])
    assert "02_PROCUREMENT.md" in dynamic_1
    assert "审批权限" in dynamic_1
    assert "[RAG Answer]" not in res_rerank["messages"][0].content
    assert "【依据制度】" not in res_rerank["messages"][0].content
    assert "CFO" in res_rerank["messages"][0].content
    assert res_rerank["metadata"]["answer_kind"] == "rag"

    # 2. Confident dense score >= max(0.20, floor) without rerank_score
    res_dense = await generate_node(
        {
            "messages": [HumanMessage(content="一线城市出差住宿上限是多少？")],
            "user_id": "emp_dense",
            "session_id": "sess_dense",
            "intent": "retrieve",
            "context": [
                {
                    "content": "一线城市出差住宿标准上限为 600 元/晚，需附合规发票。",
                    "metadata": {
                        "source_file": "04_FINANCE_TRAVEL.md",
                        "section_path": "住宿标准",
                        "score": 0.65,
                    },
                }
            ],
            "metadata": {},
        }
    )
    assert len(captured_batches) == 2
    batch2 = captured_batches[1]
    assert "04_FINANCE_TRAVEL.md" not in str(batch2[0].content)
    dynamic_2 = "\n".join(str(m.content) for m in batch2[1:-1])
    assert "04_FINANCE_TRAVEL.md" in dynamic_2
    assert "住宿标准" in dynamic_2
    assert batch1[0].content == batch2[0].content
    assert "[RAG Answer]" not in res_dense["messages"][0].content
    assert "【依据制度】" not in res_dense["messages"][0].content
    assert "依据制度规定" in res_dense["messages"][0].content
    assert res_dense["metadata"]["answer_kind"] == "rag"


# ---------------------------------------------------------------------------
# 3. build_traceable_sources & process_ws_chat_stream Citations / Suppression
# ---------------------------------------------------------------------------


def test_build_traceable_sources_eliminates_fake_ids_and_supports_bm25_fallback() -> None:
    """Verifies real source_file + section_path + chunk_id doc_id and zero SOP-2026-0."""
    context = [
        {
            "content": "一线城市出差住宿报销上限为 600 元/晚，须附合规发票。",
            "metadata": {
                "source_file": "docs/sample_kb/04_FINANCE_TRAVEL.md",
                "section_path": "差旅报销 > 住宿标准",
                "chunk_id": "chunk_02_ab12cd34",
                "point_id": "uuid-point-001",
                "category": "FINANCE",
                "score": 0.61234,
                "rerank_score": 0.89123,
            },
        },
        {
            "content": "BM25 命中的员工考勤打卡弹性时间规定，每月豁免3次。",
            "metadata": {
                "source": r"docs\sample_kb\01_HR_ATTENDANCE.md",
                "section_header": "弹性打卡",
                "chunk_index": 4,
                "bm25_score": 3.2,
                "score": 0.0,
            },
        },
        # Duplicate chunk of item 1 should be deduplicated
        {
            "content": "一线城市出差住宿报销上限为 600 元/晚，须附合规发票。",
            "metadata": {
                "source_file": "04_FINANCE_TRAVEL.md",
                "section_path": "差旅报销 > 住宿标准",
                "chunk_id": "chunk_02_ab12cd34",
                "point_id": "uuid-point-001",
            },
        },
    ]

    sources = build_traceable_sources(context, limit=5)
    assert len(sources) == 2
    serialized = json.dumps(sources, ensure_ascii=False)
    assert "SOP-2026-0" not in serialized

    first = sources[0]
    assert first["source_file"] == "04_FINANCE_TRAVEL.md"
    assert first["section_path"] == "差旅报销 > 住宿标准"
    assert first["chunk_id"] == "chunk_02_ab12cd34"
    assert first["point_id"] == "uuid-point-001"
    assert first["doc_id"] == "04_FINANCE_TRAVEL.md::差旅报销 > 住宿标准::chunk_02_ab12cd34"
    assert first["score"] == pytest.approx(0.6123)
    assert first["rerank_score"] == pytest.approx(0.8912)
    assert first["tag"] == "FINANCE"

    second = sources[1]
    assert second["source_file"] == "01_HR_ATTENDANCE.md"
    assert second["section_path"] == "弹性打卡"
    assert second["chunk_id"].startswith("01_HR_ATTENDANCE.md#chunk_4_")
    assert second["point_id"] is None
    assert second["doc_id"] == f"01_HR_ATTENDANCE.md::弹性打卡::{second['chunk_id']}"
    # 0.0 score preserved rather than coerced to None
    assert second["score"] == 0.0
    assert second["rerank_score"] is None


class _FakeWebSocket:
    """In-memory WebSocket test double capturing transmitted JSON payloads."""

    def __init__(self) -> None:
        self.client_state = WebSocketState.CONNECTED
        self.sent_payloads: List[Dict[str, Any]] = []

    async def send_text(self, text: str) -> None:
        self.sent_payloads.append(json.loads(text))


@pytest.mark.asyncio
async def test_process_ws_chat_stream_emits_real_citations_and_suppresses_low_confidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tests WS event emission & DB persistence for both confident and low-confidence retrieval."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(chat_ws_module, "SessionLocal", TestingSessionLocal)

    try:
        # --- Case 1: High-confidence retrieval emits traceable sources & persists structured JSON ---
        high_conf_docs = [
            {
                "content": "标准差旅一线城市住宿费报销上限为 600 元/晚。",
                "metadata": {
                    "source_file": "04_FINANCE_TRAVEL.md",
                    "section_path": "住宿报销标准",
                    "chunk_id": "chunk_01_11223344",
                    "point_id": "pt-1122",
                    "category": "FINANCE",
                    "score": 0.72,
                    "rerank_score": 0.91,
                },
            }
        ]

        class _HighConfGraph:
            async def astream_events(self, initial_state: Any, config: Any, version: str = "v2") -> Any:
                yield {"event": "on_chain_start", "name": "retrieve", "data": {}}
                yield {
                    "event": "on_chain_end",
                    "name": "retrieve",
                    "data": {"output": {"context": high_conf_docs}},
                }
                yield {"event": "on_chain_start", "name": "generate", "data": {}}

            def get_state(self, config: Any) -> Any:
                return SimpleNamespace(
                    next=(),
                    tasks=[],
                    values={
                        "messages": [AIMessage(content="[RAG Answer]: 一线城市住宿上限为 600 元/晚。")],
                        "context": high_conf_docs,
                        "current_step": "completed",
                    },
                )

        monkeypatch.setattr(chat_ws_module, "graph", _HighConfGraph())
        ws_high = _FakeWebSocket()
        await process_ws_chat_stream(
            ws_high,  # type: ignore[arg-type]
            "client_high",
            {"message": "一线城市住宿报销标准", "session_id": "sess_ws_high", "thread_id": "t_high"},
        )

        high_source_events = [p for p in ws_high.sent_payloads if p.get("type") == "sources"]
        high_rerank_steps = [
            p for p in ws_high.sent_payloads if p.get("type") == "thought_step" and p.get("step") == "rerank"
        ]
        assert len(high_source_events) == 1
        assert len(high_rerank_steps) == 1
        emitted_sources = high_source_events[0]["sources"]
        assert len(emitted_sources) == 1
        assert "SOP-2026-0" not in json.dumps(emitted_sources, ensure_ascii=False)
        assert emitted_sources[0]["doc_id"] == "04_FINANCE_TRAVEL.md::住宿报销标准::chunk_01_11223344"
        assert emitted_sources[0]["rerank_score"] == 0.91

        with TestingSessionLocal() as db:
            saved_high = (
                db.query(ChatMessage)
                .filter(ChatMessage.session_id == "sess_ws_high", ChatMessage.role == "assistant")
                .first()
            )
            assert saved_high is not None
            assert saved_high.sources is not None
            parsed_db_sources = json.loads(saved_high.sources)
            assert isinstance(parsed_db_sources, list)
            assert parsed_db_sources[0]["doc_id"] == "04_FINANCE_TRAVEL.md::住宿报销标准::chunk_01_11223344"
            assert parsed_db_sources[0]["chunk_id"] == "chunk_01_11223344"

        # --- Case 2: Low-confidence retrieval suppresses WS sources, rerank trace & DB persistence ---
        low_conf_docs = [
            {
                "content": "这是一条长度超过20但重排分极低的干扰噪声段落，禁止向员工展示为参考依据。",
                "metadata": {
                    "source_file": "01_HR_ATTENDANCE.md",
                    "section_path": "考勤总则",
                    "chunk_id": "chunk_09_deadbeef",
                    "rerank_score": 0.05,
                    "bm25_score": 3.5,
                },
            }
        ]

        class _LowConfGraph:
            async def astream_events(self, initial_state: Any, config: Any, version: str = "v2") -> Any:
                yield {"event": "on_chain_start", "name": "retrieve", "data": {}}
                yield {
                    "event": "on_chain_end",
                    "name": "retrieve",
                    "data": {"output": {"context": low_conf_docs}},
                }
                yield {"event": "on_chain_start", "name": "generate", "data": {}}

            def get_state(self, config: Any) -> Any:
                return SimpleNamespace(
                    next=(),
                    tasks=[],
                    values={
                        "messages": [AIMessage(content="[RAG Answer]: 暂未检索到相关条款，请联系归口部门核实。")],
                        "context": low_conf_docs,
                        "current_step": "completed",
                    },
                )

        monkeypatch.setattr(chat_ws_module, "graph", _LowConfGraph())
        ws_low = _FakeWebSocket()
        await process_ws_chat_stream(
            ws_low,  # type: ignore[arg-type]
            "client_low",
            {"message": "火星基地补给标准是什么？", "session_id": "sess_ws_low", "thread_id": "t_low"},
        )

        low_source_events = [p for p in ws_low.sent_payloads if p.get("type") == "sources"]
        low_rerank_steps = [
            p for p in ws_low.sent_payloads if p.get("type") == "thought_step" and p.get("step") == "rerank"
        ]
        assert low_source_events == []
        assert low_rerank_steps == []

        with TestingSessionLocal() as db:
            saved_low = (
                db.query(ChatMessage)
                .filter(ChatMessage.session_id == "sess_ws_low", ChatMessage.role == "assistant")
                .first()
            )
            assert saved_low is not None
            assert saved_low.sources is None
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()

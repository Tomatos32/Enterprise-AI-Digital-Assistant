"""End-to-End & Node-Level Regression Tests for Issue-0082:
Multi-Turn Topic Drift Isolation, Symptom-Only Fault Handling, Role Immutability & Inventory Anti-Hallucination.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langgraph.types import Command
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.websockets import WebSocketState

import backend.adapters.mock_impl as mock_impl_module
import backend.api.v1.chat_ws as chat_ws_module
import backend.core.runtime_config as runtime_config_module
import backend.db.session as db_session_module
from backend.core.config import settings
from backend.core.context_window import (
    STATIC_GENERATE_RAG_SYSTEM_PROMPT,
    filter_history_for_turn,
    format_requester_profile_section,
)
from backend.db.session import Base
from backend.graph.checkpointer import SQLAlchemyCheckpointSaver
from backend.graph.workflow import build_graph
from backend.models.ticket import Ticket

agent_node_module = importlib.import_module("backend.graph.nodes.agent_node")
generate_node_module = importlib.import_module("backend.graph.nodes.generate_node")
retrieve_node_module = importlib.import_module("backend.graph.nodes.retrieve_node")
router_module = importlib.import_module("backend.graph.nodes.router_node")


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Provides isolated SQLite DB, runtime config, and deterministic offline settings."""
    cfg_path = tmp_path / "runtime_config.json"
    monkeypatch.setattr(runtime_config_module, "RUNTIME_CONFIG_PATH", cfg_path)
    runtime_config_module.reset_runtime_config(updated_by="drift_test_setup")

    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    Base.metadata.create_all(bind=test_engine)
    monkeypatch.setattr(db_session_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(mock_impl_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(chat_ws_module, "SessionLocal", TestingSessionLocal)

    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "QUERY_REWRITER_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "HYDE_ENABLED", False)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "local_fallback")

    db = TestingSessionLocal()
    try:
        yield db, TestingSessionLocal
    finally:
        db.close()
        Base.metadata.drop_all(bind=test_engine)
        test_engine.dispose()
        runtime_config_module.reset_runtime_config(updated_by="drift_test_teardown")


@pytest.mark.asyncio
async def test_thinking_process_3turn_drift_offline_e2e(
    isolated_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Replays the exact 3-turn Thinking-process scenario deterministically offline with SQLite checkpointer."""
    db, _ = isolated_env

    class _StubOnboardingRetriever:
        async def aretrieve(self, **kwargs: Any) -> List[Document]:
            return [
                Document(
                    page_content=(
                        "2.1 新员工入职设备标准配置矩阵：UI/UX 设计师配备 Mac Studio / iMac 27\"、"
                        "Pro Display XDR / LG UltraFine、Wacom 绘图板 + 颜色校准仪。"
                    ),
                    metadata={
                        "source_file": "03_IT_运维与资产借用指南.md",
                        "section_path": "2.1 新员工入职设备标准配置矩阵",
                        "rerank_score": 0.92,
                    },
                )
            ]

    monkeypatch.setattr(
        retrieve_node_module,
        "get_hybrid_retriever",
        lambda **kwargs: _StubOnboardingRetriever(),
    )
    local_graph = build_graph(checkpointer=SQLAlchemyCheckpointSaver())
    thread_id = "thread_thinking_offline_0082"
    cfg = {"configurable": {"thread_id": thread_id}}
    user_meta = {
        "display_name": "林小晴",
        "department": "产品设计部",
        "user_role": "employee",
    }

    # Turn 1: Hypothetical onboarding equipment policy question
    res1 = await local_graph.ainvoke(
        {
            "messages": [HumanMessage(content="我如果入职了UI工程师会给我发什么设备")],
            "user_id": "emp_design_lin",
            "session_id": "sess_thinking_0082",
            "context": [],
            "metadata": dict(user_meta),
        },
        config=cfg,
    )
    assert res1["intent"] == "retrieve"
    assert res1["metadata"]["topic_drift_detected"] is False
    assert res1["metadata"]["symptom_only_fault"] is False
    assert res1["metadata"]["answer_kind"] == "rag"
    assert len(res1["context"]) == 1

    # Turn 2: Personal hardware fault symptom-only turn -> MUST route to chat, clear context, no fake stock
    res2 = await local_graph.ainvoke(
        {
            "messages": [HumanMessage(content="刚好我今天的显示器坏了")],
            "user_id": "emp_design_lin",
            "session_id": "sess_thinking_0082",
            "context": [],
            "metadata": dict(user_meta),
        },
        config=cfg,
    )
    assert res2["intent"] == "chat"
    assert res2["context"] == []
    assert res2["metadata"]["symptom_only_fault"] is True
    assert res2["metadata"]["topic_drift_detected"] is True
    assert res2["metadata"]["drift_reason"] == "policy_to_personal_fault"
    assert res2["metadata"]["answer_kind"] == "chat"
    assert db.query(Ticket).count() == 0

    reply2 = str(res2["messages"][-1].content)
    for forbidden in (
        "2.1",
        "Pro Display XDR",
        "Mac Studio",
        "Wacom",
        "UI工程师",
        "UI/UX",
        "Dell UltraSharp",
        "28 台",
        "[Chat Answer]",
        "[RAG Answer]",
        "TICK-",
    ):
        assert forbidden not in reply2, f"Turn 2 leaked '{forbidden}': {reply2}"
    assert any(kw in reply2 for kw in ("报修", "工单", "备用"))

    # Turn 3: Elliptical borrow + network repair -> pauses at ticket_confirm with 2 clean drafts, 0 DB writes
    try:
        await local_graph.ainvoke(
            {
                "messages": [HumanMessage(content="我想借用一台，并且申请修复我工位的网络")],
                "user_id": "emp_design_lin",
                "session_id": "sess_thinking_0082",
                "context": [],
                "metadata": dict(user_meta),
            },
            config=cfg,
        )
    except Exception:
        pass

    snap3 = local_graph.get_state(cfg)
    assert snap3 is not None
    assert snap3.next == ("ticket_confirm",)
    assert db.query(Ticket).count() == 0
    drafts3 = snap3.values.get("ticket_drafts") or []
    assert len(drafts3) == 2
    assert drafts3[0]["ticket_type"] == "ASSET_LOAN"
    assert "显示器" in drafts3[0]["title"]
    assert drafts3[0]["title"] != "借用一台"
    assert drafts3[1]["ticket_type"] == "REPAIR"
    assert "网络" in drafts3[1]["title"]
    drafts_dump = json.dumps(drafts3, ensure_ascii=False)
    for forbidden_draft in ("UI/UX", "UI工程师", "Pro Display XDR", "Mac Studio"):
        assert forbidden_draft not in drafts_dump

    res3 = await local_graph.ainvoke(Command(resume={"action": "confirm"}), config=cfg)
    assert res3["intent"] == "tool"
    assert res3["metadata"]["tool_hint"] == "create_ticket"
    assert res3["metadata"]["topic_drift_detected"] is True
    assert res3["metadata"]["drift_reason"] == "policy_to_operational_action"
    assert res3["metadata"]["tool_executed"] is True
    assert res3["context"] == []
    assert res3["metadata"]["answer_kind"] == "tool"

    tickets = db.query(Ticket).all()
    assert len(tickets) == 2
    assert all(t.department == "IT" for t in tickets)
    assert all(t.applicant_name == "林小晴" for t in tickets)
    assert all("UI/UX" not in (t.description or "") for t in tickets)

    reply3 = str(res3["messages"][-1].content)
    assert "工单中心" in reply3
    for forbidden in (
        "UI/UX",
        "Pro Display XDR",
        "Mac Studio",
        "Dell UltraSharp",
        "28 台",
        "TICK-",
        "P3",
        "SLA",
        "[Tool Answer]",
        "【依据制度】",
    ):
        assert forbidden not in reply3, f"Turn 3 leaked '{forbidden}': {reply3}"


@pytest.mark.asyncio
async def test_thinking_process_3turn_mocked_llm_prompt_isolation_and_ws_no_leak(
    isolated_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies mocked LLM prompts drop pre-drift onboarding context, inject guards, and never leak drift flags to WS."""
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", True)
    monkeypatch.setattr(settings, "QUERY_REWRITER_LLM_ENABLED", True)
    runtime_config_module.update_runtime_config(
        {"llm_provider": "openai", "llm_model": "deepseek-chat"},
        updated_by="drift_mock_llm",
    )

    class _MockRetriever:
        async def aretrieve(self, **kwargs: Any) -> List[Document]:
            return [
                Document(
                    page_content="2.1 新员工入职设备标准配置矩阵：UI/UX 设计师配备 Mac Studio 与 Pro Display XDR。",
                    metadata={
                        "source_file": "03_IT_运维与资产借用指南.md",
                        "section_path": "2.1 新员工入职设备标准配置矩阵",
                        "rerank_score": 0.93,
                    },
                )
            ]

    monkeypatch.setattr(retrieve_node_module, "get_hybrid_retriever", lambda **kwargs: _MockRetriever())
    monkeypatch.setattr("backend.rag.hyde.get_hyde_llm", lambda **kwargs: None)

    class _MockRouterLLM:
        async def ainvoke(self, messages: Any, config: Any = None) -> AIMessage:
            q_line = str(messages[-1].content)
            if "入职了UI工程师" in q_line:
                return AIMessage(
                    content='{"intent":"retrieve","secondary_intent":null,"tool_hint":null,"confidence":0.95,"reason":"policy"}'
                )
            return AIMessage(
                content='{"intent":"retrieve","secondary_intent":null,"tool_hint":null,"confidence":0.95,"reason":"should_be_guarded"}'
            )

    class _MockRewriterLLM:
        async def ainvoke(self, messages: Any, config: Any = None) -> AIMessage:
            return AIMessage(
                content=(
                    '{"standalone_query":"UI工程师入职标准配置发什么设备？",'
                    '"sub_queries":["新员工入职设备 标准配置矩阵"],'
                    '"domains":["IT"],"entities":["标准配置"],"coreference_resolved":false}'
                )
            )

    captured_chat_prompts: List[List[BaseMessage]] = []

    class _CapturingChatLLM:
        async def ainvoke(self, messages: Any) -> AIMessage:
            captured_chat_prompts.append(list(messages))
            last_user = str(messages[-1].content)
            if "显示器坏了" in last_user:
                return AIMessage(content="了解到您的显示器出现故障，需要我帮您提交报修工单、申请借用备用机还是查询实时库存？")
            if "借用一台" in last_user:
                return AIMessage(content="已为您向IT运维部提交设备借用与工位网络修复申请，请前往「工单中心」查看后续进展。")
            return AIMessage(content="UI/UX 设计师入职标准配置包含 Mac Studio 与 Pro Display XDR。")

    monkeypatch.setattr(router_module, "get_router_llm", lambda timeout_sec=2.5: _MockRouterLLM())
    monkeypatch.setattr("backend.rag.query_rewriter.get_rewriter_llm", lambda **kwargs: _MockRewriterLLM())
    monkeypatch.setattr(generate_node_module, "get_chat_llm", lambda: _CapturingChatLLM())

    local_graph = build_graph(checkpointer=SQLAlchemyCheckpointSaver())
    thread_id = "thread_thinking_mocked_0082"
    cfg = {"configurable": {"thread_id": thread_id}}
    user_meta = {
        "display_name": "林小晴",
        "department": "产品设计部",
        "user_role": "employee",
    }

    await local_graph.ainvoke(
        {
            "messages": [HumanMessage(content="我如果入职了UI工程师会给我发什么设备")],
            "user_id": "emp_design_lin",
            "session_id": "sess_mock_0082",
            "context": [],
            "metadata": dict(user_meta),
        },
        config=cfg,
    )
    await local_graph.ainvoke(
        {
            "messages": [HumanMessage(content="刚好我今天的显示器坏了")],
            "user_id": "emp_design_lin",
            "session_id": "sess_mock_0082",
            "context": [],
            "metadata": dict(user_meta),
        },
        config=cfg,
    )
    try:
        await local_graph.ainvoke(
            {
                "messages": [HumanMessage(content="我想借用一台，并且申请修复我工位的网络")],
                "user_id": "emp_design_lin",
                "session_id": "sess_mock_0082",
                "context": [],
                "metadata": dict(user_meta),
            },
            config=cfg,
        )
    except Exception:
        pass
    assert local_graph.get_state(cfg).next == ("ticket_confirm",)
    await local_graph.ainvoke(Command(resume={"action": "confirm"}), config=cfg)

    assert len(captured_chat_prompts) == 3

    turn2_prompt_text = "\n".join(str(m.content) for m in captured_chat_prompts[1])
    assert "Pro Display XDR" not in turn2_prompt_text
    assert "UI工程师" not in turn2_prompt_text
    assert "【参考制度依据】" not in turn2_prompt_text
    assert "[实时库存状态]" in turn2_prompt_text
    assert "[当前用户信息]" in turn2_prompt_text
    assert "林小晴" in turn2_prompt_text
    assert "产品设计部" in turn2_prompt_text

    turn3_prompt_text = "\n".join(str(m.content) for m in captured_chat_prompts[2])
    assert "Pro Display XDR" not in turn3_prompt_text
    assert "UI工程师" not in turn3_prompt_text
    assert "【参考制度依据】" not in turn3_prompt_text
    assert "[实时库存状态]" in turn3_prompt_text
    assert "林小晴" in turn3_prompt_text
    assert "产品设计部" in turn3_prompt_text

    # Verify WS stream handler never leaks internal drift flags to client payloads
    class _FakeWS:
        def __init__(self) -> None:
            self.client_state = WebSocketState.CONNECTED
            self.sent_payloads: List[Dict[str, Any]] = []

        async def send_text(self, text: str) -> None:
            self.sent_payloads.append(json.loads(text))

    class _DriftFlagGraph:
        async def astream_events(self, initial_state: Any, config: Any, version: str = "v2") -> Any:
            yield {"event": "on_chain_start", "name": "router", "data": {}}
            yield {"event": "on_chain_start", "name": "generate", "data": {}}

        def get_state(self, config: Any) -> Any:
            return SimpleNamespace(
                next=(),
                tasks=[],
                values={
                    "messages": [AIMessage(content="了解到您的显示器出现故障，需要我帮您提交报修工单吗？")],
                    "context": [],
                    "current_step": "completed",
                    "metadata": {
                        "answer_kind": "chat",
                        "topic_drift_detected": True,
                        "drift_reason": "policy_to_personal_fault",
                        "symptom_only_fault": True,
                    },
                },
            )

    monkeypatch.setattr(chat_ws_module, "graph", _DriftFlagGraph())
    ws = _FakeWS()
    await chat_ws_module.process_ws_chat_stream(
        ws,  # type: ignore[arg-type]
        "client_drift_ws",
        {"message": "刚好我今天的显示器坏了", "session_id": "sess_ws_drift", "thread_id": "t_ws_drift"},
    )
    ws_dump = json.dumps(ws.sent_payloads, ensure_ascii=False)
    for internal_flag in ("topic_drift_detected", "drift_reason", "symptom_only_fault", "policy_to_personal_fault"):
        assert internal_flag not in ws_dump


@pytest.mark.asyncio
async def test_override_intent_generate_preserves_context_and_grounds_answer(
    isolated_env,
) -> None:
    """Verifies router_node + generate_node honor override_intent='generate' with and without context."""
    local_graph = build_graph(checkpointer=SQLAlchemyCheckpointSaver())

    res_with_ctx = await local_graph.ainvoke(
        {
            "messages": [HumanMessage(content="请总结上述差旅住宿标准")],
            "user_id": "u_gen",
            "session_id": "s_gen_1",
            "context": [
                {
                    "content": "一线城市出差住宿上限为每晚 600 元，需附合规增值税发票。",
                    "metadata": {"source_file": "04_FINANCE_TRAVEL.md", "rerank_score": 0.91},
                }
            ],
            "metadata": {"override_intent": "generate"},
        },
        config={"configurable": {"thread_id": "thread_gen_override_ctx_0082"}},
    )
    assert res_with_ctx["intent"] == "generate"
    assert len(res_with_ctx["context"]) == 1
    assert res_with_ctx["metadata"]["answer_kind"] == "rag"
    assert "600" in str(res_with_ctx["messages"][-1].content)

    # Empty context with override_intent='generate' behaves as chat, NOT hard RAG refusal
    res_no_ctx = await local_graph.ainvoke(
        {
            "messages": [HumanMessage(content="你好")],
            "user_id": "u_gen",
            "session_id": "s_gen_2",
            "context": [],
            "metadata": {"override_intent": "generate"},
        },
        config={"configurable": {"thread_id": "thread_gen_override_chat_0082"}},
    )
    assert res_no_ctx["intent"] == "generate"
    assert res_no_ctx["metadata"]["answer_kind"] == "chat"


@pytest.mark.asyncio
async def test_single_intent_vs_compound_context_isolation_in_generate_and_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blocks stale context on single-intent tool/approval/agent turns while allowing compound & KB-tool context."""
    runtime_config_module.update_runtime_config(
        {"llm_provider": "openai", "llm_model": "deepseek-chat"},
        updated_by="ctx_iso_0082",
    )
    stale_ctx = [
        {
            "content": "2.1 新员工入职设备标准配置矩阵：UI/UX 设计师配备 Pro Display XDR。",
            "metadata": {"source_file": "03_IT.md", "rerank_score": 0.95},
        }
    ]
    captured_gen: List[List[BaseMessage]] = []

    class _GenSpy:
        async def ainvoke(self, messages: Any) -> AIMessage:
            captured_gen.append(list(messages))
            return AIMessage(content="已为您办理完成，请前往「工单中心」查看进度。")

    monkeypatch.setattr(generate_node_module, "get_chat_llm", lambda: _GenSpy())

    # 1. Single-intent tool with stale context -> NO 【参考制度依据】
    await generate_node_module.generate_node(
        {
            "messages": [
                HumanMessage(content="我想借用一台，并且申请修复我工位的网络"),
                ToolMessage(content='{"status":"SUCCESS","ticket_id":"TICK-1"}', tool_call_id="c1", name="create_ticket"),
            ],
            "intent": "tool",
            "secondary_intent": "",
            "context": stale_ctx,
            "metadata": {"tool_executed": True, "tool_hint": "create_ticket"},
        }
    )
    assert "【参考制度依据】" not in "\n".join(str(m.content) for m in captured_gen[-1])

    # 2. Single-intent approval with stale context -> NO 【参考制度依据】
    await generate_node_module.generate_node(
        {
            "messages": [HumanMessage(content="申请采购显示器")],
            "intent": "approval",
            "secondary_intent": "",
            "context": stale_ctx,
            "metadata": {"approval_executed": True, "approval_result": {"status": "SUCCESS"}},
        }
    )
    assert "【参考制度依据】" not in "\n".join(str(m.content) for m in captured_gen[-1])

    # 3. Compound retrieve -> tool -> 【参考制度依据】 IS allowed, and query_inventory omits [实时库存状态]
    await generate_node_module.generate_node(
        {
            "messages": [
                HumanMessage(content="先查备用机借用标准，再查MacBook库存"),
                ToolMessage(content='{"status":"SUCCESS","data":[]}', tool_call_id="c2", name="query_inventory"),
            ],
            "intent": "retrieve",
            "secondary_intent": "tool",
            "context": stale_ctx,
            "metadata": {"_retrieval_pass_1_done": True, "tool_executed": True, "tool_hint": "query_inventory"},
        }
    )
    compound_txt = "\n".join(str(m.content) for m in captured_gen[-1])
    assert "【参考制度依据】" in compound_txt
    assert "[实时库存状态]" not in compound_txt

    # 4. agent_node drops stale context when intent='agent' without compound/KB tool, and filters hypothetical turn
    captured_agent: List[List[BaseMessage]] = []

    class _AgentSpy:
        def bind_tools(self, tools: Any, **kwargs: Any) -> "_AgentSpy":
            return self

        async def ainvoke(self, messages: Any, config: Any = None) -> AIMessage:
            captured_agent.append(list(messages))
            return AIMessage(content="已完成处理")

    monkeypatch.setattr(agent_node_module, "get_agent_llm", lambda **kwargs: _AgentSpy())

    await agent_node_module.agent_node(
        {
            "messages": [
                HumanMessage(content="我如果入职了UI工程师会给我发什么设备"),
                AIMessage(content="UI/UX 设计师配备 Pro Display XDR。"),
                HumanMessage(content="先查一下张伟邮箱再查MacBook库存"),
            ],
            "intent": "agent",
            "secondary_intent": "",
            "context": stale_ctx,
            "metadata": {"topic_drift_detected": True},
        }
    )
    agent_txt_1 = "\n".join(str(m.content) for m in captured_agent[0])
    assert "[已检索参考资料]" not in agent_txt_1
    assert "Pro Display XDR" not in agent_txt_1

    # When search_knowledge_base ran in the active ReAct turn, context IS included
    await agent_node_module.agent_node(
        {
            "messages": [
                HumanMessage(content="帮我查一下制度并创建工单"),
                AIMessage(content="", tool_calls=[{"id": "kb1", "name": "search_knowledge_base", "args": {"query": "备用机"}}]),
                ToolMessage(content='{"count":1,"documents":[]}', tool_call_id="kb1", name="search_knowledge_base"),
            ],
            "intent": "agent",
            "secondary_intent": "",
            "context": stale_ctx,
            "metadata": {},
        }
    )
    agent_txt_2 = "\n".join(str(m.content) for m in captured_agent[1])
    assert "[已检索参考资料]" in agent_txt_2


def test_role_immutability_and_inventory_guard_contracts() -> None:
    """Verifies requester profile immutability, static prompt forbidden words, and history filtering."""
    assert format_requester_profile_section({}) is None
    sec = format_requester_profile_section(
        {"display_name": "林小晴", "department": "产品设计部", "user_role": "employee", "tenant_id": "t1"},
        include_tenant=False,
    )
    assert sec is not None
    assert sec[0] == "[当前用户信息]"
    assert "林小晴" in sec[1] and "产品设计部" in sec[1] and "身份不可变约束" in sec[1]
    assert "租户=t1" not in sec[1]

    sec_tenant = format_requester_profile_section(
        {"display_name": "林小晴", "department": "产品设计部", "user_role": "employee", "tenant_id": "t1"},
        include_tenant=True,
    )
    assert sec_tenant is not None and "租户=t1" in sec_tenant[1]

    # Forbidden-word compliance on STATIC_GENERATE_RAG_SYSTEM_PROMPT (Issue-0074/0081 contract)
    for forbidden in ("工单", "工具", "[RAG Answer]", "[Tool Answer]", "【依据制度】"):
        assert forbidden not in STATIC_GENERATE_RAG_SYSTEM_PROMPT
    assert "实时库存" in STATIC_GENERATE_RAG_SYSTEM_PROMPT
    assert "真实固定身份" in STATIC_GENERATE_RAG_SYSTEM_PROMPT

    # filter_history_for_turn drops pre-drift onboarding frame while preserving post-drift fault frame
    filtered, eff_sum = filter_history_for_turn(
        [
            HumanMessage(content="我如果入职了UI工程师会给我发什么设备"),
            AIMessage(content="UI/UX 设计师配备 Mac Studio 与 Pro Display XDR。"),
            HumanMessage(content="刚好我今天的显示器坏了"),
            AIMessage(content="了解到您的显示器出现故障，需要帮您提交报修或借用工单吗？"),
        ],
        intent="tool",
        metadata={"topic_drift_detected": True},
        conversation_summary="早期摘要：UI工程师入职标准配置 Pro Display XDR",
        current_query="我想借用一台，并且申请修复我工位的网络",
    )
    assert eff_sum == ""
    joined = "\n".join(str(m.content) for m in filtered)
    assert "UI工程师" not in joined
    assert "Pro Display XDR" not in joined
    assert "显示器坏了" in joined


@pytest.mark.asyncio
async def test_issue_0093_6turn_clarification_escape_zero_contamination_e2e(
    isolated_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Replays the exact 6-turn production conversation ensuring zero loop lock & zero contamination."""
    from backend.rag.query_rewriter import QueryRewriter, slice_history_after_drift

    class _OnboardingDesignRetriever:
        async def aretrieve(self, **kwargs: Any) -> List[Document]:
            return [
                Document(
                    page_content="2.1 新员工入职设备标准配置矩阵：UI/UX 设计师配备 Mac Studio、Pro Display XDR 与 Wacom 绘图板。",
                    metadata={
                        "source_file": "03_IT_运维与资产借用指南.md",
                        "section_path": "2.1 新员工入职设备标准配置矩阵",
                        "rerank_score": 0.94,
                    },
                )
            ]

    monkeypatch.setattr(
        retrieve_node_module,
        "get_hybrid_retriever",
        lambda **kwargs: _OnboardingDesignRetriever(),
    )
    local_graph = build_graph(checkpointer=SQLAlchemyCheckpointSaver())
    thread_id = "thread_issue_0093_6turn_e2e"
    cfg = {"configurable": {"thread_id": thread_id}}
    user_meta = {"display_name": "林小晴", "department": "产品设计部", "user_role": "employee"}

    # Turn 1:我想请年假 -> apply_leave clarification
    res1 = await local_graph.ainvoke(
        {"messages": [HumanMessage(content="我想请年假")], "user_id": "emp_lin", "session_id": "s_93", "metadata": dict(user_meta)},
        config=cfg,
    )
    assert res1["intent"] == "tool"
    assert res1["metadata"]["tool_hint"] == "apply_leave"
    assert res1["metadata"]["slot_clarification_needed"] is True

    # Turn 2: 请下周四五 -> completes apply_leave & pauses at ticket_confirm -> confirm
    try:
        await local_graph.ainvoke(
            {"messages": [HumanMessage(content="请下周四五")], "user_id": "emp_lin", "session_id": "s_93", "metadata": dict(user_meta)},
            config=cfg,
        )
    except Exception:
        pass
    assert local_graph.get_state(cfg).next == ("ticket_confirm",)
    res2 = await local_graph.ainvoke(Command(resume={"action": "confirm"}), config=cfg)
    assert res2["current_step"] == "completed"
    assert res2["intent"] == "tool"
    assert res2["metadata"]["tool_hint"] == "apply_leave"

    # Turn 3: 我想申请采购一台数位板用于工作 -> create_purchase clarification (missing unit_price)
    res3 = await local_graph.ainvoke(
        {"messages": [HumanMessage(content="我想申请采购一台数位板用于工作")], "user_id": "emp_lin", "session_id": "s_93", "metadata": dict(user_meta)},
        config=cfg,
    )
    assert res3["intent"] == "tool"
    assert res3["metadata"]["tool_hint"] == "create_purchase"
    assert res3["metadata"]["slot_clarification_needed"] is True
    assert "预估单价或总预算" in str(res3["messages"][-1].content)

    # Turn 4: Cancel purchase + colloquial onboarding policy inquiry -> MUST escape to retrieve with zero purchase pollution
    res4 = await local_graph.ainvoke(
        {
            "messages": [HumanMessage(content="算了 我先问问入职UI设计师会分配吗，会的话我下个月就转职了，就无需申请")],
            "user_id": "emp_lin",
            "session_id": "s_93",
            "metadata": dict(user_meta),
        },
        config=cfg,
    )
    assert res4["intent"] == "retrieve"
    assert res4["metadata"].get("tool_hint") is None
    assert res4["metadata"]["topic_drift_detected"] is True
    assert res4["metadata"]["drift_reason"] == "slot_clarification_escape"
    assert "数位板" not in str(res4["metadata"].get("rewritten_query") or "")
    assert "采购" not in str(res4["metadata"].get("rewritten_query") or "")
    assert "预估单价" not in str(res4["messages"][-1].content)

    # Verify slice_history_after_drift and filter_history_for_turn independently purge abandoned clarification frame
    prior_with_purchase = [
        HumanMessage(content="我想申请采购一台数位板用于工作"),
        AIMessage(content="为确保采购申请准确提交并核对审批额度，请补充以下信息：\n\n当前已识别信息：采购物品：数位板。"),
    ]
    sliced, sliced_drift = slice_history_after_drift(
        "我先问问入职UI设计师会分配吗",
        prior_with_purchase,
        topic_drift=True,
    )
    assert sliced == []
    assert sliced_drift is True
    rw = QueryRewriter().rewrite("我先问问入职UI设计师会分配吗", history=prior_with_purchase, topic_drift=True)
    assert "数位板" not in rw.standalone_query
    assert "采购" not in rw.standalone_query

    filtered_hist, cleared_sum = filter_history_for_turn(
        prior_with_purchase,
        intent="retrieve",
        metadata={"topic_drift_detected": True, "drift_reason": "slot_clarification_escape"},
        conversation_summary="用户曾申请采购数位板",
        current_query="我先问问入职UI设计师会分配吗",
    )
    assert filtered_hist == []
    assert cleared_sum == ""

    # Turn 5: 我想请假 -> clean apply_leave clarification (no purchase contamination)
    res5 = await local_graph.ainvoke(
        {"messages": [HumanMessage(content="我想请假")], "user_id": "emp_lin", "session_id": "s_93", "metadata": dict(user_meta)},
        config=cfg,
    )
    assert res5["intent"] == "tool"
    assert res5["metadata"]["tool_hint"] == "apply_leave"
    assert res5["metadata"]["slot_clarification_needed"] is True
    assert "数位板" not in str(res5["messages"][-1].content)

    # Turn 6: 你好，介绍一下你自己 -> MUST escape apply_leave to chitchat (not trapped!)
    res6 = await local_graph.ainvoke(
        {"messages": [HumanMessage(content="你好，介绍一下你自己")], "user_id": "emp_lin", "session_id": "s_93", "metadata": dict(user_meta)},
        config=cfg,
    )
    assert res6["intent"] == "chat"
    assert res6["metadata"]["routing_reason"] == "pure_chitchat_guard"
    assert res6["metadata"]["topic_drift_detected"] is True
    assert "请假" not in str(res6["messages"][-1].content)
    assert "数位板" not in str(res6["messages"][-1].content)

    # Active slot_clarification_resume preserves its own clarification frame while dropping older abandoned ones
    kept_resume, _ = filter_history_for_turn(
        [
            HumanMessage(content="我想请年假"),
            AIMessage(content="请问您计划请假几天或从哪天开始休假？"),
            HumanMessage(content="算了先不请了"),
            AIMessage(content="好的，已为您取消当前申请流程。"),
            HumanMessage(content="我想申请采购一台数位板"),
            AIMessage(content="为确保采购申请准确提交并核对审批额度，请补充以下信息："),
        ],
        intent="tool",
        metadata={"routing_method": "slot_clarification_resume", "pending_slot_tool": "create_purchase"},
        current_query="单价 800 元",
    )
    kept_txt = "\n".join(str(m.content) for m in kept_resume)
    assert "数位板" in kept_txt
    assert "年假" not in kept_txt

    # Verify WS never leaks internal slot_clarification_* drift_reason flags
    class _SpyWS:
        def __init__(self) -> None:
            self.client_state = WebSocketState.CONNECTED
            self.sent_payloads: List[Dict[str, Any]] = []

        async def send_text(self, text: str) -> None:
            self.sent_payloads.append(json.loads(text))

    class _EscapeFlagGraph:
        async def astream_events(self, initial_state: Any, config: Any, version: str = "v2") -> Any:
            yield {"event": "on_chain_start", "name": "router", "data": {}}
            yield {"event": "on_chain_start", "name": "generate", "data": {}}

        def get_state(self, config: Any) -> Any:
            return SimpleNamespace(
                next=(),
                tasks=[],
                values={
                    "messages": [AIMessage(content="UI/UX 设计师入职配备 Mac Studio 与 Wacom 绘图板。")],
                    "context": [],
                    "current_step": "completed",
                    "metadata": {
                        "answer_kind": "rag",
                        "topic_drift_detected": True,
                        "drift_reason": "slot_clarification_escape",
                    },
                },
            )

    monkeypatch.setattr(chat_ws_module, "graph", _EscapeFlagGraph())
    ws_spy = _SpyWS()
    await chat_ws_module.process_ws_chat_stream(
        ws_spy,  # type: ignore[arg-type]
        "client_escape_ws",
        {"message": "算了 我先问问入职UI设计师会分配吗", "session_id": "s_93_ws", "thread_id": "t_93_ws"},
    )
    ws_dump = json.dumps(ws_spy.sent_payloads, ensure_ascii=False)
    for forbidden_flag in ("slot_clarification_escape", "slot_clarification_cancelled", "slot_clarification_loop_cap", "topic_drift_detected", "drift_reason"):
        assert forbidden_flag not in ws_dump
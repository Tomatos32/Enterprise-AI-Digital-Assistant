"""Unit & Integration Tests for Issue-0083:
Multi-Turn Ticket Draft Distillation, Compound Splitting, HITL Confirm Protocol, WS & REST Confirm APIs.
"""

from __future__ import annotations

import asyncio
import importlib
import json
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.types import Command
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.adapters.mock_impl as mock_impl_module
import backend.api.v1.chat_ws as chat_ws_module
import backend.api.v1.workflow as workflow_api_module
import backend.core.runtime_config as runtime_config_module
import backend.db.session as db_session_module
import backend.tools.impl.purchase_tools as purchase_tools_module
import backend.tools.impl.ticket_tools as ticket_tools_module
from backend.core.config import settings
from backend.core.departments import CANONICAL_DEPARTMENTS, TICKET_SLA_METRICS, TICKET_TYPE_REGISTRY
from backend.core.llm import get_slot_extractor_llm
from backend.db.session import Base, get_db
from backend.graph.checkpointer import SQLAlchemyCheckpointSaver
from backend.graph.workflow import build_graph, graph
from backend.main import app
from backend.models.approval import Approval
from backend.models.chat import ChatMessage
from backend.models.ticket import Ticket
from backend.tools import registry
from backend.tools.impl.ticket_tools import (
    adistill_ticket_drafts,
    build_ticket_draft_confirm_payload,
    distill_ticket_drafts_deterministic,
)
from backend.tools.slot_extractor import extract_ticket_drafts

agent_node_module = importlib.import_module("backend.graph.nodes.agent_node")
approval_node_module = importlib.import_module("backend.graph.nodes.approval_node")


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Provides isolated SQLite DB, runtime config, and deterministic offline settings."""
    cfg_path = tmp_path / "runtime_config.json"
    monkeypatch.setattr(runtime_config_module, "RUNTIME_CONFIG_PATH", cfg_path)
    runtime_config_module.reset_runtime_config(updated_by="issue_0083_test")

    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    Base.metadata.create_all(bind=test_engine)

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    monkeypatch.setattr(db_session_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(mock_impl_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(chat_ws_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(approval_node_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(purchase_tools_module, "SessionLocal", TestingSessionLocal, raising=False)

    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "QUERY_REWRITER_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "HYDE_ENABLED", False)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "local_fallback")

    workflow_api_module.EVENT_HISTORY.clear()
    workflow_api_module.MOCK_WECOM_MESSAGES.clear()

    db = TestingSessionLocal()
    try:
        yield db, TestingSessionLocal
    finally:
        db.close()
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=test_engine)
        test_engine.dispose()
        runtime_config_module.reset_runtime_config(updated_by="issue_0083_teardown")


def _login_headers(client: TestClient, username: str) -> Dict[str, str]:
    resp = client.post("/api/v1/auth/switch-role", json={"username": username})
    assert resp.status_code == 200
    token = resp.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_distill_single_compound_and_multi_turn_anti_pollution():
    """Verifies single distillation, compound splitting, elliptical resolution, and hypothetical history pruning."""
    # 1. Single request
    single = await adistill_ticket_drafts(
        query="公司 VPN 无法登录，紧急报修",
        messages=[HumanMessage(content="公司 VPN 无法登录，紧急报修")],
    )
    assert single["is_complete"] is True
    assert len(single["drafts"]) == 1
    d1 = single["drafts"][0]
    assert d1["department"] == "IT"
    assert d1["ticket_type"] == "REPAIR"
    assert d1["priority"] == "P1"
    assert d1["requires_approval"] is False
    assert "VPN" in d1["title"]
    assert len(d1["description"]) >= 8

    # 2. Multi-turn with hypothetical onboarding noise -> filtered, elliptical loan + repair split into 2
    history: List[BaseMessage] = [
        HumanMessage(content="我如果入职了UI工程师会给我发什么设备"),
        AIMessage(content="UI/UX 设计师配备 Mac Studio 与 Pro Display XDR 绘图板。"),
        HumanMessage(content="刚好我今天的显示器坏了"),
        AIMessage(content="了解到您的显示器出现故障，需要帮您申请借用备用设备或提交报修工单吗？"),
        HumanMessage(content="我想借用一台，并且申请修复我工位的网络"),
    ]
    compound = await extract_ticket_drafts(
        query="我想借用一台，并且申请修复我工位的网络",
        messages=history,
        metadata={"topic_drift_detected": True},
    )
    assert compound["is_complete"] is True
    assert len(compound["drafts"]) == 2
    loan_d, repair_d = compound["drafts"]
    assert loan_d["ticket_type"] == "ASSET_LOAN"
    assert loan_d["requires_approval"] is True
    assert "显示器" in loan_d["title"]
    assert loan_d["title"] != "借用一台"
    assert repair_d["ticket_type"] == "REPAIR"
    assert repair_d["requires_approval"] is False
    assert "网络" in repair_d["title"]
    dumped = json.dumps(compound["drafts"], ensure_ascii=False)
    for pruned in ("Pro Display XDR", "Mac Studio", "UI/UX", "UI工程师"):
        assert pruned not in dumped

    # 3. Plus-delimited and 3-way cross-department compound split
    plus_res = distill_ticket_drafts_deterministic(query="借显示器 + 修工位网络")
    assert plus_res["is_complete"] is True
    assert len(plus_res["drafts"]) == 2
    assert {d["ticket_type"] for d in plus_res["drafts"]} == {"ASSET_LOAN", "REPAIR"}

    three_way = distill_ticket_drafts_deterministic(
        query="帮我借一台显示器，另外Wi-Fi一直掉线需要报修，还要补办工牌"
    )
    assert len(three_way["drafts"]) == 3
    assert [d["department"] for d in three_way["drafts"]] == ["IT", "IT", "HR"]
    assert [d["ticket_type"] for d in three_way["drafts"]] == ["ASSET_LOAN", "REPAIR", "HR_SERVICE"]

    # 4. Explicit singular HR ticket stays 1 draft
    hr_single = distill_ticket_drafts_deterministic(
        query="请帮我提交一个行政人事工单，需要开具在职证明并补打卡"
    )
    assert len(hr_single["drafts"]) == 1
    assert hr_single["drafts"][0]["department"] == "HR"
    assert hr_single["drafts"][0]["ticket_type"] == "HR_SERVICE"


@pytest.mark.asyncio
async def test_distill_llm_non_thinking_tags_timeout_and_pruned_entity_guard(
    monkeypatch: pytest.MonkeyPatch,
):
    """Verifies non-thinking LLM config, callbacks=[], http client close, timeout fallback & entity guard."""
    runtime_config_module.update_runtime_config(
        {"llm_provider": "ollama", "llm_model": "qwen3.5:9b"},
        updated_by="slot_non_thinking_check",
    )
    ollama_slot_llm = get_slot_extractor_llm(timeout_sec=1.5)
    assert ollama_slot_llm is not None
    assert getattr(ollama_slot_llm, "think", None) is False
    assert getattr(ollama_slot_llm, "streaming", None) is False

    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True)
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_TIMEOUT", 0.2)

    class _FakeAsyncClient:
        def __init__(self) -> None:
            self.closed = False

        async def aclose(self) -> None:
            self.closed = True

    class _FakeSlotLLM:
        def __init__(self, response_text: str, delay: float = 0.0) -> None:
            self.response_text = response_text
            self.delay = delay
            self.http_async_client = _FakeAsyncClient()
            self.calls: List[Dict[str, Any]] = []

        async def ainvoke(self, messages: Any, config: Any = None) -> AIMessage:
            self.calls.append({"messages": messages, "config": config})
            if self.delay > 0:
                await asyncio.sleep(self.delay)
            return AIMessage(content=self.response_text)

    # A. Valid non-thinking JSON + <think> stripping + tags/callbacks/aclose
    good_llm = _FakeSlotLLM(
        "<think>internal reasoning</think>\n"
        '{"drafts":[{"title":"备用显示器借用申请","description":"当前显示器故障，申请借用一台备用显示器。","department":"IT","ticket_type":"ASSET_LOAN","priority":"P2"},'
        '{"title":"工位网络故障报修","description":"工位网络异常，申请IT排查修复。","department":"IT","ticket_type":"REPAIR","priority":"P2"}]}'
    )
    monkeypatch.setattr(ticket_tools_module, "get_slot_extractor_llm", lambda **kwargs: good_llm)
    msgs = [
        HumanMessage(content="刚好我今天的显示器坏了"),
        HumanMessage(content="我想借用一台，并且申请修复我工位的网络"),
    ]
    res_llm = await adistill_ticket_drafts(
        query="我想借用一台，并且申请修复我工位的网络",
        messages=msgs,
    )
    assert res_llm["extraction_method"] == "hybrid_llm"
    assert len(res_llm["drafts"]) == 2
    assert good_llm.http_async_client.closed is True
    assert good_llm.calls[0]["config"] == {
        "callbacks": [],
        "tags": ["internal_slot_extractor", "internal_ticket_draft"],
    }

    # B. Timeout degrades cleanly to local_fallback
    slow_llm = _FakeSlotLLM('{"drafts":[]}', delay=0.45)
    monkeypatch.setattr(ticket_tools_module, "get_slot_extractor_llm", lambda **kwargs: slow_llm)
    res_timeout = await adistill_ticket_drafts(
        query="借显示器 + 修工位网络",
        messages=[HumanMessage(content="借显示器 + 修工位网络")],
    )
    assert res_timeout["extraction_method"] == "local_fallback"
    assert len(res_timeout["drafts"]) == 2
    assert slow_llm.http_async_client.closed is True

    # C. Pruned hypothetical entity hallucinated by LLM is rejected in favor of local_fallback
    polluted_llm = _FakeSlotLLM(
        '{"drafts":[{"title":"借用 Pro Display XDR","description":"申请借用 Pro Display XDR 显示器。","department":"IT","ticket_type":"ASSET_LOAN","priority":"P2"}]}'
    )
    monkeypatch.setattr(ticket_tools_module, "get_slot_extractor_llm", lambda **kwargs: polluted_llm)
    drift_msgs = [
        HumanMessage(content="我如果入职了UI工程师会给我发什么设备"),
        AIMessage(content="UI/UX 设计师配备 Mac Studio 与 Pro Display XDR。"),
        HumanMessage(content="刚好我今天的显示器坏了"),
        HumanMessage(content="我想借用一台"),
    ]
    res_guarded = await adistill_ticket_drafts(
        query="我想借用一台",
        messages=drift_msgs,
        metadata={"topic_drift_detected": True},
    )
    assert res_guarded["extraction_method"] == "local_fallback"
    assert "Pro Display XDR" not in json.dumps(res_guarded["drafts"], ensure_ascii=False)
    assert "显示器" in res_guarded["drafts"][0]["title"]


@pytest.mark.asyncio
async def test_langgraph_ticket_confirm_zero_writes_before_confirm_edit_cancel_and_no_sibling_replay(
    isolated_env,
    monkeypatch: pytest.MonkeyPatch,
):
    """Tests LangGraph ticket_confirm HITL pause, 0 DB writes on cancel, edited multi-draft persist, and no ReAct sibling replay."""
    db, _ = isolated_env
    local_graph = build_graph(checkpointer=SQLAlchemyCheckpointSaver())

    # 1. Cancel path: pause -> 0 DB writes -> cancel -> 0 DB writes
    cfg_cancel = {"configurable": {"thread_id": "thread_ticket_cancel_0083"}}
    try:
        await local_graph.ainvoke(
            {
                "messages": [HumanMessage(content="帮我借用一台显示器，并且申请修复我工位的网络")],
                "user_id": "emp_rd",
                "session_id": "sess_cancel_0083",
                "metadata": {"thread_id": "thread_ticket_cancel_0083", "display_name": "李娜", "department": "研发部"},
            },
            config=cfg_cancel,
        )
    except Exception:
        pass

    snap_cancel = local_graph.get_state(cfg_cancel)
    assert snap_cancel.next == ("ticket_confirm",)
    assert db.query(Ticket).count() == 0

    cancel_res = await local_graph.ainvoke(Command(resume={"action": "cancel"}), config=cfg_cancel)
    assert db.query(Ticket).count() == 0
    assert cancel_res["metadata"]["tool_executed"] is False
    cancel_reply = str(cancel_res["messages"][-1].content)
    assert "取消" in cancel_reply
    assert "TICK-" not in cancel_reply

    # 2. Edit + Confirm path: pause -> edit draft -> persist 2 tickets with authenticated owner
    cfg_edit = {"configurable": {"thread_id": "thread_ticket_edit_0083"}}
    try:
        await local_graph.ainvoke(
            {
                "messages": [HumanMessage(content="帮我借用一台显示器，并且申请修复我工位的网络")],
                "user_id": "emp_rd",
                "session_id": "sess_edit_0083",
                "metadata": {"thread_id": "thread_ticket_edit_0083", "display_name": "李娜", "department": "研发部"},
            },
            config=cfg_edit,
        )
    except Exception:
        pass

    snap_edit = local_graph.get_state(cfg_edit)
    assert snap_edit.next == ("ticket_confirm",)
    assert db.query(Ticket).count() == 0
    payload = snap_edit.tasks[0].interrupts[0].value
    assert payload["type"] == "ticket_draft_confirm"
    assert len(payload["drafts"]) == 2
    assert payload["editable_fields"] == ["title", "description", "department", "ticket_type", "priority"]

    edited_drafts = list(payload["drafts"])
    edited_drafts[0] = {
        **edited_drafts[0],
        "title": "紧急借用27寸备用显示器",
        "priority": "P1",
    }
    edit_res = await local_graph.ainvoke(
        Command(resume={"action": "edit", "drafts": edited_drafts}),
        config=cfg_edit,
    )
    assert edit_res["metadata"]["tool_executed"] is True
    created = db.query(Ticket).order_by(Ticket.id.asc()).all()
    assert len(created) == 2
    assert created[0].title == "紧急借用27寸备用显示器"
    assert created[0].priority == "P1"
    assert created[0].applicant_username == "emp_rd"
    assert created[0].applicant_name == "李娜"
    edit_reply = str(edit_res["messages"][-1].content)
    assert "工单中心" in edit_reply
    for forbidden in ("TICK-", "P1", "P2", "P3", "SLA", "[Tool Answer]"):
        assert forbidden not in edit_reply

    # 3. Mixed ReAct batch (query_inventory + create_ticket) does NOT replay query_inventory upon confirm
    inv_calls = 0
    orig_execute = registry.execute_tool

    async def _spy_execute(tool_name: str, args: Dict[str, Any]) -> Any:
        nonlocal inv_calls
        if tool_name == "query_inventory":
            inv_calls += 1
        return await orig_execute(tool_name, args)

    monkeypatch.setattr(registry, "execute_tool", _spy_execute)

    class _MixedAgentLLM:
        def bind_tools(self, tools: Any, **kwargs: Any) -> "_MixedAgentLLM":
            return self

        async def ainvoke(self, messages: Any, config: Any = None) -> AIMessage:
            return AIMessage(
                content="",
                tool_calls=[
                    {"id": "call_inv_mix", "name": "query_inventory", "args": {"item_name": "MacBook Pro"}},
                    {
                        "id": "call_tkt_mix",
                        "name": "create_ticket",
                        "args": {
                            "title": "备用机借用申请",
                            "description": "出差演示借用备用机",
                            "department": "IT",
                            "ticket_type": "ASSET_LOAN",
                            "priority": "P2",
                        },
                    },
                ],
            )

    monkeypatch.setattr(agent_node_module, "get_agent_llm", lambda **kwargs: _MixedAgentLLM())
    cfg_mix = {"configurable": {"thread_id": "thread_ticket_mixed_0083"}}
    try:
        await local_graph.ainvoke(
            {
                "messages": [HumanMessage(content="先查MacBook库存并申请借用一台")],
                "user_id": "emp_rd",
                "session_id": "sess_mix_0083",
                "metadata": {"override_intent": "agent", "thread_id": "thread_ticket_mixed_0083"},
            },
            config=cfg_mix,
        )
    except Exception:
        pass

    assert inv_calls == 1
    assert local_graph.get_state(cfg_mix).next == ("ticket_confirm",)
    assert db.query(Ticket).count() == 2  # still unchanged before confirm

    await local_graph.ainvoke(Command(resume={"action": "confirm"}), config=cfg_mix)
    assert inv_calls == 1  # sibling tool NOT replayed
    assert db.query(Ticket).count() == 3


def test_ws_ticket_draft_confirm_event_and_rest_confirm_realtime_notification(isolated_env):
    """Tests WS `ticket_draft_confirm` emission -> REST POST /tickets/confirm -> WS `ticket_created` + ChatMessage + webhook."""
    _, TestingSessionLocal = isolated_env
    client = TestClient(app)
    emp_headers = _login_headers(client, "emp_rd")
    token = emp_headers["Authorization"].split(" ", 1)[1]

    with client.websocket_connect(f"/api/v1/ws/chat/client_ws_0083?token={token}") as ws:
        ws.send_json(
            {
                "message": "帮我借用一台显示器，并且申请修复我工位的网络",
                "thread_id": "thread_ws_confirm_0083",
                "session_id": "sess_ws_confirm_0083",
            }
        )
        start_frame = ws.receive_json()
        assert start_frame["type"] == "start"

        confirm_frame = None
        for _ in range(30):
            frame = ws.receive_json()
            assert "internal_ticket_draft" not in json.dumps(frame, ensure_ascii=False)
            if frame.get("type") == "ticket_draft_confirm":
                confirm_frame = frame
                break

        assert confirm_frame is not None
        assert confirm_frame["thread_id"] == "thread_ws_confirm_0083"
        assert confirm_frame["session_id"] == "sess_ws_confirm_0083"
        assert len(confirm_frame["drafts"]) == 2
        assert confirm_frame["editable_fields"] == ["title", "description", "department", "ticket_type", "priority"]
        assert set(confirm_frame["sla_metadata"].keys()) == set(TICKET_SLA_METRICS.keys())
        assert {d["code"] for d in confirm_frame["department_options"]} == set(CANONICAL_DEPARTMENTS.keys())
        assert {t["code"] for t in confirm_frame["ticket_type_options"]} == set(TICKET_TYPE_REGISTRY.keys())
        assert confirm_frame["priority_options"] == ["P0", "P1", "P2", "P3", "P4"]

        for draft in confirm_frame["drafts"]:
            for key in (
                "draft_id",
                "title",
                "description",
                "department",
                "department_name",
                "ticket_type",
                "ticket_type_label",
                "priority",
                "requires_approval",
                "response_sla",
                "resolution_sla",
                "sla_action",
                "sla",
            ):
                assert key in draft

        # Zero DB tickets before confirm
        with TestingSessionLocal() as s:
            assert s.query(Ticket).count() == 0

        # Confirm via REST API while WS stays connected
        edited = list(confirm_frame["drafts"])
        edited[1] = {**edited[1], "title": "三楼工位网口故障报修"}
        rest_resp = client.post(
            "/api/v1/tickets/confirm",
            json={
                "thread_id": "thread_ws_confirm_0083",
                "action": "edit",
                "drafts": edited,
            },
            headers=emp_headers,
        )
        assert rest_resp.status_code == 200
        body = rest_resp.json()
        assert body["status"] == "SUCCESS"
        assert body["action"] == "edit"
        assert body["thread_id"] == "thread_ws_confirm_0083"
        assert body["count"] == 2
        assert len(body["tickets"]) == 2
        assert body["realtime_notified"] is True
        assert "工单中心" in body["message"]
        for forbidden in ("TICK-", "P0", "P1", "P2", "P3", "P4", "SLA"):
            assert forbidden not in body["message"]

        # Receive real-time WS `ticket_created` event
        rt_frame = ws.receive_json()
        assert rt_frame["type"] == "ticket_created"
        assert rt_frame["thread_id"] == "thread_ws_confirm_0083"
        assert rt_frame["count"] == 2
        assert len(rt_frame["tickets"]) == 2
        assert "工单中心" in rt_frame["message"]
        for forbidden in ("TICK-", "P0", "P1", "P2", "P3", "P4", "SLA"):
            assert forbidden not in rt_frame["message"]

    # Verify DB persistence, ChatMessage persistence & webhook dispatch
    with TestingSessionLocal() as s:
        assert s.query(Ticket).count() == 2
        msgs = (
            s.query(ChatMessage)
            .filter(ChatMessage.session_id == "sess_ws_confirm_0083", ChatMessage.role == "assistant")
            .all()
        )
        assert len(msgs) >= 1
        assert "工单中心" in msgs[-1].content
    assert any(ev["event_type"] == "ticket.created" for ev in workflow_api_module.MOCK_WECOM_MESSAGES)


@pytest.mark.asyncio
async def test_tickets_confirm_validation_400_auth_401_and_rbac_403(isolated_env):
    """Tests 401 unauthenticated, 403 cross-user non-admin, 400 invalid enum fields, and admin override."""
    db, _ = isolated_env
    client = TestClient(app)
    emp_rd_headers = _login_headers(client, "emp_rd")
    other_emp_headers = _login_headers(client, "employee")
    mgr_it_headers = _login_headers(client, "mgr_it")
    admin_headers = _login_headers(client, "admin")

    thread_id = "thread_rbac_confirm_0083"
    cfg = {"configurable": {"thread_id": thread_id}}
    try:
        await graph.ainvoke(
            {
                "messages": [HumanMessage(content="公司 VPN 无法登录，紧急报修")],
                "user_id": "emp_rd",
                "session_id": "sess_rbac_0083",
                "metadata": {"thread_id": thread_id, "display_name": "李娜", "department": "研发部"},
            },
            config=cfg,
        )
    except Exception:
        pass
    assert graph.get_state(cfg).next == ("ticket_confirm",)

    # 1. Unauthenticated -> 401
    unauth = client.post(
        "/api/v1/tickets/confirm",
        json={"thread_id": thread_id, "action": "confirm"},
    )
    assert unauth.status_code == 401

    # 2. Validation errors -> 400
    bad_dept = client.post(
        "/api/v1/tickets/confirm",
        json={
            "thread_id": thread_id,
            "action": "edit",
            "drafts": [{"title": "VPN报修", "description": "VPN异常", "department": "ALIEN_DEPT", "ticket_type": "REPAIR", "priority": "P1"}],
        },
        headers=emp_rd_headers,
    )
    assert bad_dept.status_code == 400

    bad_type = client.post(
        "/api/v1/tickets/confirm",
        json={
            "thread_id": thread_id,
            "action": "edit",
            "drafts": [{"title": "VPN报修", "description": "VPN异常", "department": "IT", "ticket_type": "INVALID_TYPE", "priority": "P1"}],
        },
        headers=emp_rd_headers,
    )
    assert bad_type.status_code == 400

    bad_prio = client.post(
        "/api/v1/tickets/confirm",
        json={
            "thread_id": thread_id,
            "action": "edit",
            "drafts": [{"title": "VPN报修", "description": "VPN异常", "department": "IT", "ticket_type": "REPAIR", "priority": "P9"}],
        },
        headers=emp_rd_headers,
    )
    assert bad_prio.status_code == 400

    # 3. Cross-user non-admin -> 403 (both employee & non-admin manager)
    cross_emp = client.post(
        "/api/v1/tickets/confirm",
        json={"thread_id": thread_id, "action": "confirm"},
        headers=other_emp_headers,
    )
    assert cross_emp.status_code == 403

    cross_mgr = client.post(
        "/api/v1/tickets/confirm",
        json={"thread_id": thread_id, "action": "cancel"},
        headers=mgr_it_headers,
    )
    assert cross_mgr.status_code == 403
    assert db.query(Ticket).count() == 0

    # 4. Admin can cancel safely with 0 DB writes
    admin_cancel = client.post(
        "/api/v1/tickets/confirm",
        json={"thread_id": thread_id, "action": "cancel", "comment": "管理员协助撤回"},
        headers=admin_headers,
    )
    assert admin_cancel.status_code == 200
    assert admin_cancel.json()["action"] == "cancel"
    assert admin_cancel.json()["count"] == 0
    assert db.query(Ticket).count() == 0


@pytest.mark.asyncio
async def test_high_value_purchase_approval_flow_no_regression(isolated_env):
    """Ensures >5,000 RMB purchase approval interrupt & resume flow remains 100% intact."""
    db, _ = isolated_env
    client = TestClient(app)
    thread_id = "thread_purchase_reg_0083"
    cfg = {"configurable": {"thread_id": thread_id}}
    try:
        await graph.ainvoke(
            {
                "messages": [HumanMessage(content="申请大额设备采购：MacBook Pro 16 1台，单价 22999 元")],
                "intent": "approval",
                "user_id": "emp_rd",
                "session_id": "sess_purchase_reg_0083",
                "metadata": {
                    "thread_id": thread_id,
                    "purchase_args": {
                        "item_name": "MacBook Pro 16",
                        "quantity": 1,
                        "unit_price": 22999.0,
                        "department": "研发部",
                        "reason": "AI 开发",
                    },
                },
            },
            config=cfg,
        )
    except Exception:
        pass

    snap = graph.get_state(cfg)
    assert snap.next == ("approval",)
    pending = db.query(Approval).filter(Approval.thread_id == thread_id).first()
    assert pending is not None and pending.status == "PENDING"
    assert db.query(Ticket).count() == 0

    mgr_headers = _login_headers(client, "mgr_it")
    app_resp = client.post(
        "/api/v1/approval/action",
        json={"approval_id": pending.approval_id, "action": "approve", "comment": "同意采购"},
        headers=mgr_headers,
    )
    assert app_resp.status_code == 200
    assert app_resp.json()["db_status"] == "APPROVED"


def test_build_ticket_draft_confirm_payload_contract():
    """Verifies build_ticket_draft_confirm_payload matches Issue-0083 locked interface contract."""
    payload = build_ticket_draft_confirm_payload(
        drafts=[{"title": "测试工单", "description": "工单描述", "department": "财务部", "priority": "P2"}],
        thread_id="t1",
        session_id="s1",
    )
    assert payload["type"] == "ticket_draft_confirm"
    assert payload["thread_id"] == "t1"
    assert payload["session_id"] == "s1"
    d = payload["drafts"][0]
    assert d["department"] == "FINANCE"
    assert d["department_name"] == "财务部"
    assert d["ticket_type"] == "FINANCE_REQUEST"
    assert d["requires_approval"] is True
    assert d["priority"] == "P2"
    assert d["sla"]["response_sla"] == TICKET_SLA_METRICS["P2"]["response_sla"]


def test_stale_ticket_interrupt_expires_on_new_turn_and_emits_expired_event(
    isolated_env,
    monkeypatch: pytest.MonkeyPatch,
):
    """Creates real ticket_confirm interrupt on Turn 2, then sends Turn 3 -> emits ticket_draft_expired and clears old interrupt."""
    db, _ = isolated_env
    local_graph = build_graph(checkpointer=SQLAlchemyCheckpointSaver())
    monkeypatch.setattr(chat_ws_module, "graph", local_graph)

    client = TestClient(app)
    emp_headers = _login_headers(client, "emp_rd")
    token = emp_headers["Authorization"].split(" ", 1)[1]
    thread_id = "t_stale_expire_0092"
    session_id = "sess_stale_expire_0092"
    cfg = {"configurable": {"thread_id": thread_id}}

    with client.websocket_connect(f"/api/v1/ws/chat/client_stale_0092?token={token}") as ws:
        # Turn 2: unconfirmed leave ticket request triggers ticket_confirm interrupt
        ws.send_json(
            {
                "message": "我要请3天年假，下周一到周三",
                "thread_id": thread_id,
                "session_id": session_id,
                "request_id": "req_turn2_leave",
            }
        )
        confirm_frame = None
        for _ in range(30):
            frame = ws.receive_json()
            if frame.get("type") == "ticket_draft_confirm":
                confirm_frame = frame
                break
        assert confirm_frame is not None
        assert confirm_frame["request_id"] == "req_turn2_leave"
        draft_ids = [d["draft_id"] for d in confirm_frame["drafts"]]
        assert len(draft_ids) >= 1
        assert local_graph.get_state(cfg).next == ("ticket_confirm",)

        # Turn 3: user abandons draft and asks a normal policy question (non-resume)
        ws.send_json(
            {
                "message": "一线城市出差住宿标准是多少",
                "thread_id": thread_id,
                "session_id": session_id,
                "request_id": "req_turn3_policy",
            }
        )
        turn3_frames: List[Dict[str, Any]] = []
        for _ in range(5000):
            frame = ws.receive_json()
            turn3_frames.append(frame)
            if frame.get("type") == "complete":
                break

        assert turn3_frames[0]["type"] == "start"
        assert turn3_frames[0]["request_id"] == "req_turn3_policy"
        assert turn3_frames[1]["type"] == "ticket_draft_expired"
        assert turn3_frames[1]["request_id"] == "req_turn3_policy"
        assert turn3_frames[1]["expired_request_id"] == "req_turn2_leave"
        assert turn3_frames[1]["draft_ids"] == draft_ids
        assert turn3_frames[1]["reason"] == "superseded_by_new_turn"
        assert "ticket_draft_confirm" not in [f.get("type") for f in turn3_frames]
        assert any(f.get("type") == "complete" for f in turn3_frames)

    assert local_graph.get_state(cfg).next == ()
    assert db.query(Ticket).count() == 0


@pytest.mark.asyncio
async def test_ws_ticket_draft_confirm_current_turn_guard_blocks_stale_leak(
    isolated_env,
    monkeypatch: pytest.MonkeyPatch,
):
    """Simulates post-stream next=('ticket_confirm',) when ticket_confirm was NOT entered -> suppresses confirm and emits expired."""
    from types import SimpleNamespace
    from langchain_core.messages import AIMessageChunk
    from starlette.websockets import WebSocketState
    from backend.api.v1.chat_ws import process_ws_chat_stream

    class _FakeWS:
        def __init__(self) -> None:
            self.client_state = WebSocketState.CONNECTED
            self.sent: list[dict] = []

        async def send_text(self, text: str) -> None:
            self.sent.append(json.loads(text))

    class _LeakingStaleStateGraph:
        def __init__(self) -> None:
            self.updated_payloads: list[tuple[Any, Any]] = []

        async def astream_events(self, initial_state, config, version="v2"):
            yield {"event": "on_chain_start", "name": "router", "metadata": {}, "tags": [], "data": {}}
            yield {"event": "on_chain_start", "name": "generate", "metadata": {}, "tags": [], "data": {}}
            yield {
                "event": "on_chat_model_stream",
                "name": "LocalEnterpriseChatModel",
                "metadata": {"langgraph_node": "generate"},
                "tags": [],
                "data": {"chunk": AIMessageChunk(content="您好，正常问答回复。")},
            }
            yield {"event": "on_chain_end", "name": "generate", "metadata": {}, "tags": [], "data": {}}

        def get_state(self, config):
            return SimpleNamespace(
                next=("ticket_confirm",),
                tasks=[
                    SimpleNamespace(
                        interrupts=[
                            SimpleNamespace(
                                value={
                                    "type": "ticket_draft_confirm",
                                    "drafts": [{"draft_id": "draft_stale_99", "title": "旧请假工单"}],
                                }
                            )
                        ]
                    )
                ],
                values={
                    "messages": [AIMessage(content="您好，正常问答回复。")],
                    "session_id": "sess_guard_0092",
                    "ticket_drafts": [{"draft_id": "draft_stale_99", "title": "旧请假工单"}],
                    "metadata": {"trace_id": "stale_trace_old", "request_id": "req_old_2"},
                },
            )

        def update_state(self, config, values, as_node=None):
            self.updated_payloads.append((values, as_node))

    fake_graph = _LeakingStaleStateGraph()
    monkeypatch.setattr(chat_ws_module, "graph", fake_graph)
    ws = _FakeWS()
    await process_ws_chat_stream(
        ws,  # type: ignore[arg-type]
        "client_guard_0092",
        {
            "message": "你好",
            "session_id": "sess_guard_0092",
            "thread_id": "t_guard_0092",
            "request_id": "req_guard_new",
        },
    )

    types = [f.get("type") for f in ws.sent]
    assert "ticket_draft_confirm" not in types
    assert "ticket_draft_expired" in types
    exp_frame = next(f for f in ws.sent if f.get("type") == "ticket_draft_expired")
    assert exp_frame["request_id"] == "req_guard_new"
    assert exp_frame["expired_request_id"] == "req_old_2"
    assert exp_frame["draft_ids"] == ["draft_stale_99"]
    assert exp_frame["reason"] == "stale_interrupt_cleared"
    assert len(fake_graph.updated_payloads) == 1
    assert fake_graph.updated_payloads[0][0]["ticket_drafts"] == []
    assert fake_graph.updated_payloads[0][1] == "generate"


@pytest.mark.asyncio
async def test_router_node_resets_stale_ticket_draft_metadata_and_state():
    """Verifies router_node clears all residual ticket_drafts / ticket_confirm_* / ticket_applicant state."""
    from backend.graph.nodes.router_node import router_node

    out = await router_node(
        {
            "messages": [HumanMessage(content="你好")],
            "ticket_drafts": [{"draft_id": "draft_1", "title": "旧请假工单"}],
            "metadata": {
                "thread_id": "t_router_reset",
                "ticket_drafts": [{"draft_id": "draft_1"}],
                "escalate_to_ticket_confirm": True,
                "ticket_confirm_call_ids": ["call_1"],
                "ticket_confirm_cancelled": False,
                "ticket_confirm_result": {"status": "PENDING"},
                "ticket_confirm_expired": True,
                "ticket_confirm_request_id": "req_old",
                "ticket_confirm_extra_flag": "stale",
                "ticket_applicant": {"applicant_username": "emp_rd"},
            },
        }
    )

    assert out["ticket_drafts"] == []
    out_meta = out["metadata"]
    for cleared_key in (
        "ticket_drafts",
        "escalate_to_ticket_confirm",
        "ticket_confirm_call_ids",
        "ticket_confirm_cancelled",
        "ticket_confirm_result",
        "ticket_confirm_expired",
        "ticket_confirm_request_id",
        "ticket_confirm_extra_flag",
        "ticket_applicant",
    ):
        assert cleared_key not in out_meta


def test_six_turn_unconfirmed_leave_draft_then_aborted_turn_isolation(
    isolated_env,
    monkeypatch: pytest.MonkeyPatch,
):
    """End-to-end 6-turn regression matching sess_cef3d1767ce3: Turn 2 unconfirmed leave -> Turns 3-5 -> Turn 6 aborted."""
    db, _ = isolated_env
    local_graph = build_graph(checkpointer=SQLAlchemyCheckpointSaver())
    monkeypatch.setattr(chat_ws_module, "graph", local_graph)

    client = TestClient(app)
    emp_headers = _login_headers(client, "emp_rd")
    token = emp_headers["Authorization"].split(" ", 1)[1]
    thread_id = "t_six_turn_0092"
    session_id = "sess_six_turn_0092"
    cfg = {"configurable": {"thread_id": thread_id}}

    def _run_turn(ws, message: str, req_id: str, stop_on_type: str = "complete") -> List[Dict[str, Any]]:
        ws.send_json(
            {
                "message": message,
                "thread_id": thread_id,
                "session_id": session_id,
                "request_id": req_id,
            }
        )
        collected: List[Dict[str, Any]] = []
        for _ in range(5000):
            frame = ws.receive_json()
            collected.append(frame)
            if frame.get("type") == stop_on_type:
                break
        return collected

    with client.websocket_connect(f"/api/v1/ws/chat/client_6turn_0092?token={token}") as ws:
        # Turn 1: greeting
        f1 = _run_turn(ws, "你好", "req_6t_1")
        assert f1[0]["type"] == "start"
        assert f1[-1]["type"] == "complete"
        assert local_graph.get_state(cfg).next == ()

        # Turn 2: unconfirmed leave draft triggers ticket_confirm interrupt
        f2 = _run_turn(ws, "我要请3天年假，下周一到周三", "req_6t_2", stop_on_type="ticket_draft_confirm")
        assert any(f.get("type") == "ticket_draft_confirm" for f in f2)
        assert local_graph.get_state(cfg).next == ("ticket_confirm",)

        # Turn 3: new policy question expires Turn 2 draft without emitting ticket_draft_confirm
        f3 = _run_turn(ws, "一线城市出差住宿标准是多少", "req_6t_3")
        assert f3[0]["type"] == "start"
        assert f3[1]["type"] == "ticket_draft_expired"
        assert "ticket_draft_confirm" not in [f.get("type") for f in f3]
        assert f3[-1]["type"] == "complete"

        # Turn 4 & 5: normal follow-up turns remain clean
        f4 = _run_turn(ws, "报销流程有哪些要求", "req_6t_4")
        assert "ticket_draft_confirm" not in [f.get("type") for f in f4]
        assert f4[-1]["type"] == "complete"

        f5 = _run_turn(ws, "加班调休怎么计算", "req_6t_5")
        assert "ticket_draft_confirm" not in [f.get("type") for f in f5]
        assert f5[-1]["type"] == "complete"

        # Turn 6: slow generation aborted mid-stream via native WS abort frame
        orig_generate = local_graph.nodes["generate"].bound.afunc

        async def _slow_turn6_generate(state, *args, **kwargs):
            await asyncio.sleep(3.0)
            return await orig_generate(state, *args, **kwargs)

        monkeypatch.setattr(local_graph.nodes["generate"].bound, "afunc", _slow_turn6_generate)

        ws.send_json(
            {
                "message": "请汇总所有财务报销细则",
                "thread_id": thread_id,
                "session_id": session_id,
                "request_id": "req_6t_6",
            }
        )
        t6_frames: List[Dict[str, Any]] = []
        for _ in range(30):
            fr = ws.receive_json()
            t6_frames.append(fr)
            if fr.get("type") == "node_start" and fr.get("node") == "generate":
                ws.send_json(
                    {
                        "type": "abort",
                        "thread_id": thread_id,
                        "session_id": session_id,
                        "request_id": "req_6t_6",
                    }
                )
            if fr.get("type") == "cancelled":
                break

        assert "ticket_draft_confirm" not in [f.get("type") for f in t6_frames]
        cancelled_t6 = [f for f in t6_frames if f.get("type") == "cancelled"]
        assert len(cancelled_t6) == 1
        assert cancelled_t6[0]["request_id"] == "req_6t_6"

    final_snap = local_graph.get_state(cfg)
    assert final_snap.next == ()
    assert final_snap.values.get("ticket_drafts") == []
    assert final_snap.values.get("metadata", {}).get("status") == "CANCELLED"
    assert db.query(Ticket).count() == 0

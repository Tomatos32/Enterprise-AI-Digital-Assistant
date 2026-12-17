"""Unit Tests for ToolRegistry, 5 Core Enterprise Tools, and LangGraph Tool Node Integration."""

import asyncio
import importlib
import json
import sys
import time
import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, AIMessage, ToolMessage
from langgraph.types import Command
from backend.core.llm import (
    LocalEnterpriseChatModel,
    NativeOllamaChatModel,
    ResilientChatModel,
    get_agent_llm,
)
from backend.tools import registry
from backend.tools.registry import ToolArgumentError, repair_and_parse_json_args
from backend.tools.impl import (
    query_employee,
    query_inventory,
    create_ticket,
    create_purchase,
    send_email,
    search_knowledge_base,
    grant_system_permission,
    submit_reimbursement,
)
from backend.graph.nodes.approval_node import ticket_confirm_node
from backend.graph.nodes.tool_node import tool_node
from backend.graph.workflow import graph
from backend.graph.state import AgentState


def test_tool_registry_openai_schema_export():
    """Tests ToolRegistry schema generation compliant with OpenAI / Qwen specs (16 tools, sorted)."""
    tools_schema = registry.get_openai_tools()
    assert isinstance(tools_schema, list)
    assert len(tools_schema) == 16

    ordered_names = [t["function"]["name"] for t in tools_schema]
    assert ordered_names == sorted(ordered_names)
    tool_names = set(ordered_names)
    assert tool_names == {
        "query_employee",
        "query_inventory",
        "create_ticket",
        "create_purchase",
        "send_email",
        "search_knowledge_base",
        "grant_system_permission",
        "submit_reimbursement",
        "apply_leave",
        "apply_attendance_correction",
        "apply_hr_workflow",
        "request_it_asset",
        "apply_finance_special_request",
        "submit_procurement_service",
        "submit_security_compliance",
        "apply_customer_refund",
    }
    assert callable(grant_system_permission)
    assert callable(submit_reimbursement)

    for item in tools_schema:
        assert item["type"] == "function"
        fn = item["function"]
        assert "name" in fn
        assert "description" in fn
        assert "parameters" in fn
        assert fn["parameters"]["type"] == "object"


def test_query_employee_tool():
    """Tests query_employee tool logic."""
    res = query_employee("张伟")
    assert res["status"] == "SUCCESS"
    assert res["count"] >= 1
    emp = res["data"][0]
    assert emp["name"] == "张伟"
    assert emp["department"] == "IT运维部"
    assert emp["rank"] == "P6"

    not_found = query_employee("不存在的神秘员工")
    assert not_found["status"] == "NOT_FOUND"
    assert not_found["count"] == 0


def test_query_inventory_tool():
    """Tests query_inventory tool logic."""
    res = query_inventory("MacBook")
    assert res["status"] == "SUCCESS"
    assert res["count"] >= 1
    assert res["data"][0]["unit_price"] == 22999

    res_screen = query_inventory("显示器")
    assert res_screen["status"] == "SUCCESS"
    assert res_screen["data"][0]["stock"] == 28


def test_create_ticket_tool():
    """Tests create_ticket tool SLA and ID generation."""
    res_p1 = create_ticket(title="核心网络崩溃", description="交换机宕机", priority="P1")
    assert res_p1["status"] == "SUCCESS"
    assert res_p1["ticket_id"].startswith("TICK-")
    assert res_p1["priority"] == "P1"
    assert res_p1["response_sla"] == "< 15 分钟"

    res_p3 = create_ticket(title="密码重置", description="重置域账号密码", priority="P3")
    assert res_p3["response_sla"] == "< 4 小时"


def test_create_purchase_tool_approval_thresholds():
    """Tests create_purchase tool threshold approval logic (SOP DOC-PROC-2026-002)."""
    # 1. <= 5000 RMB -> Auto Approved
    res_small = create_purchase(item_name="显示器", quantity=1, unit_price=3499.0, department="IT运维部")
    assert res_small["status"] == "SUCCESS"
    assert res_small["total_price"] == 3499.0
    assert res_small["approval_status"] == "AUTO_APPROVED"

    # 2. 5000 < price <= 50000 -> Pending Supervisor
    res_medium = create_purchase(item_name="MacBook Pro", quantity=2, unit_price=22999.0, department="研发部")
    assert res_medium["total_price"] == 45998.0
    assert res_medium["approval_status"] == "PENDING_SUPERVISOR_APPROVAL"

    # 3. > 200000 -> Pending Board
    res_large = create_purchase(item_name="IDC 服务器", quantity=5, unit_price=85000.0, department="IT运维部")
    assert res_large["total_price"] == 425000.0
    assert res_large["approval_status"] == "PENDING_BOARD_APPROVAL"


def test_send_email_tool():
    """Tests send_email tool logic."""
    res = send_email(to_email="zhangwei@company.com", subject="测试邮件", body="此为测试邮件正文")
    assert res["status"] == "SENT"
    assert res["message_id"].startswith("MSG-EML-")

    err = send_email(to_email="invalid_email_str", subject="错误测试", body="正文")
    assert err["status"] == "ERROR"


def test_search_knowledge_base_tool():
    """Tests search_knowledge_base tool logic."""
    res = search_knowledge_base(query="出差临时借用备用机期限", top_k=3)
    assert res["status"] == "SUCCESS"
    assert res["count"] > 0
    assert any("03_IT" in d["metadata"].get("source", "") or "借用" in d["content"] for d in res["documents"])


@pytest.mark.asyncio
async def test_tool_node_executes_tool_calls_and_returns_tool_messages(monkeypatch):
    """Tests tool_node executes immediate tools and intercepts create_ticket until confirm."""
    approval_node_module = importlib.import_module("backend.graph.nodes.approval_node")

    inv_msg = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "query_inventory",
                "args": {"item_name": "MacBook Pro"},
                "id": "call_inv_9918",
            }
        ],
    )
    inv_res = await tool_node({"messages": [inv_msg], "user_id": "u_tool", "session_id": "s_tool", "metadata": {}})
    assert inv_res["current_step"] == "tool_executed"
    assert isinstance(inv_res["messages"][0], ToolMessage)
    assert inv_res["messages"][0].tool_call_id == "call_inv_9918"

    ai_msg = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "create_ticket",
                "args": {"title": "紧急P1网络中断", "description": "核心网关拥堵", "priority": "P1"},
                "id": "call_ticket_9918",
            }
        ],
    )
    state: AgentState = {
        "messages": [ai_msg],
        "user_id": "u_tool",
        "session_id": "s_tool",
        "metadata": {},
    }

    result = await tool_node(state)
    assert result["current_step"] == "escalated_to_ticket_confirm"
    assert result["metadata"].get("escalate_to_ticket_confirm") is True
    assert result["metadata"].get("tool_executed") is False
    assert len(result["ticket_drafts"]) == 1

    monkeypatch.setattr(approval_node_module, "interrupt", lambda payload: {"action": "confirm"})
    confirm_state: AgentState = {
        "messages": [ai_msg],
        "user_id": "u_tool",
        "session_id": "s_tool",
        "ticket_drafts": result["ticket_drafts"],
        "metadata": result["metadata"],
    }
    confirm_res = await ticket_confirm_node(confirm_state)
    assert confirm_res["current_step"] == "ticket_confirm_completed"
    tool_msg = confirm_res["messages"][0]
    assert isinstance(tool_msg, ToolMessage)
    assert tool_msg.tool_call_id == "call_ticket_9918"
    assert tool_msg.name == "create_ticket"
    assert "TICK-" in tool_msg.content


@pytest.mark.asyncio
async def test_langgraph_full_tool_execution_trajectory():
    """Tests full LangGraph execution for create_ticket: pause at ticket_confirm -> resume -> generate -> END."""
    initial_state: AgentState = {
        "messages": [HumanMessage(content="帮我创建工单，申请设备硬件故障排查")],
        "user_id": "u_flow",
        "session_id": "s_flow",
        "current_step": "init",
        "metadata": {}
    }
    config = {"configurable": {"thread_id": "thread_tool_full"}}

    try:
        await graph.ainvoke(initial_state, config=config)
    except Exception:
        pass

    paused = graph.get_state(config)
    assert paused is not None
    assert paused.next == ("ticket_confirm",)
    assert paused.values.get("metadata", {}).get("tool_executed") is False

    result = await graph.ainvoke(Command(resume={"action": "confirm"}), config=config)

    assert result is not None
    assert result["intent"] == "tool"
    assert result["metadata"].get("tool_executed") is True

    # State messages should contain HumanMessage, ToolMessage, and AIMessage
    has_tool_msg = any(isinstance(m, ToolMessage) for m in result["messages"])
    assert has_tool_msg is True
    final_reply = result["messages"][-1].content
    assert "[Tool Answer]" not in final_reply
    assert "TICK-" not in final_reply
    assert "P3" not in final_reply
    assert "SLA" not in final_reply
    assert "工单中心" in final_reply
    assert result["metadata"]["answer_kind"] == "tool"


@pytest.mark.asyncio
async def test_llm_bind_tools_resilient_and_local_model(monkeypatch):
    """Tests bind_tools() across LocalEnterpriseChatModel and ResilientChatModel while keeping BaseChatModel type."""
    local_orig = LocalEnterpriseChatModel()
    local_bound = local_orig.bind_tools(registry.get_openai_tools())
    assert local_orig.bound_tools is None
    assert local_bound.bound_tools is not None and len(local_bound.bound_tools) >= 6

    resilient = ResilientChatModel(
        primary_model=LocalEnterpriseChatModel(),
        fallback_model=LocalEnterpriseChatModel(),
    )
    resilient_bound = resilient.bind_tools(registry.get_openai_tools())
    assert isinstance(resilient_bound, ResilientChatModel)
    assert isinstance(resilient_bound.primary_model, BaseChatModel)
    assert resilient_bound.bound_tools is not None and len(resilient_bound.bound_tools) >= 6
    assert getattr(resilient_bound._effective_primary({}), "bound_tools", None) is not None

    from backend.core.config import settings
    monkeypatch.setattr(settings, "LLM_PROVIDER", "local_fallback")
    agent_llm = get_agent_llm().bind_tools(registry.get_openai_tools())
    ai_msg = await agent_llm.ainvoke([HumanMessage(content="先查一下张伟的邮箱，再查一下MacBook库存")])
    names = {c["name"] for c in (ai_msg.tool_calls or [])}
    assert {"query_employee", "query_inventory"}.issubset(names)


def test_native_ollama_model_tool_calls_and_tool_message_formatting():
    """Tests NativeOllamaChatModel message conversion and tool_call parsing (valid & invalid JSON)."""
    model = NativeOllamaChatModel(model_name="qwen2.5", base_url="http://127.0.0.1:11434")
    bound = model.bind_tools(registry.get_openai_tools())
    assert bound.bound_tools is not None and len(bound.bound_tools) >= 6

    msgs = [
        HumanMessage(content="查张伟"),
        AIMessage(
            content="",
            tool_calls=[{"id": "call_1", "name": "query_employee", "args": {"name": "张伟"}}],
        ),
        ToolMessage(content='{"status":"SUCCESS"}', tool_call_id="call_1", name="query_employee"),
    ]
    converted = bound._convert_messages(msgs)
    assert converted[1]["role"] == "assistant"
    assert converted[1]["tool_calls"][0]["function"]["name"] == "query_employee"
    assert converted[2]["role"] == "tool"
    assert converted[2]["tool_name"] == "query_employee"

    payload = bound._build_payload(msgs, stream=False, kwargs={})
    assert "tools" in payload and len(payload["tools"]) >= 6

    parsed_ai = bound._build_ai_message_from_data(
        {
            "message": {
                "content": "",
                "tool_calls": [
                    {"id": "c_ok", "function": {"name": "query_inventory", "arguments": '{"item_name":"MacBook"}'}},
                    {"id": "c_bad", "function": {"name": "query_employee", "arguments": "{bad_json"}},
                ],
            }
        }
    )
    assert len(parsed_ai.tool_calls) == 1
    assert parsed_ai.tool_calls[0]["args"] == {"item_name": "MacBook"}
    assert len(parsed_ai.invalid_tool_calls) == 1
    assert parsed_ai.invalid_tool_calls[0]["name"] == "query_employee"


def test_json_repair_and_pydantic_args_validation(monkeypatch):
    """Tests json-repair and deterministic regex fallback plus Pydantic ToolArgumentError."""
    malformed = "<think>内部分析</think>\n```json\n{'item_name': '人体工学椅', 'quantity': 2, 'unit_price': 1800, 'department': 'IT运维部',}\n```"
    parsed_main = repair_and_parse_json_args(malformed)
    assert parsed_main == {"item_name": "人体工学椅", "quantity": 2, "unit_price": 1800, "department": "IT运维部"}

    validated = registry.validate_and_repair_args("create_purchase", malformed)
    assert validated["item_name"] == "人体工学椅"
    assert validated["quantity"] == 2
    assert validated["unit_price"] == 1800.0
    assert validated["department"] == "IT运维部"

    # Force deterministic fallback by blocking json_repair import
    monkeypatch.setitem(sys.modules, "json_repair", None)
    parsed_fallback = repair_and_parse_json_args(malformed)
    assert parsed_fallback["item_name"] == "人体工学椅"
    assert parsed_fallback["quantity"] == 2

    with pytest.raises(ToolArgumentError) as err_info:
        registry.validate_and_repair_args("create_purchase", {"quantity": 2})
    assert err_info.value.tool_name == "create_purchase"
    assert err_info.value.error_summary
    assert "properties" in err_info.value.expected_schema

    # New Issue-0075 tools: Pydantic validation, alias normalization & JSON repair
    repaired_perm = registry.validate_and_repair_args(
        "grant_system_permission",
        "{'system_name': 'GitLab', 'permission_level': '只读', 'reason': '代码审计需要',}",
    )
    assert repaired_perm["system_name"] == "GitLab"
    assert repaired_perm["permission_level"] == "read"
    assert repaired_perm["duration_days"] == 30

    with pytest.raises(ToolArgumentError) as perm_err:
        registry.validate_and_repair_args(
            "grant_system_permission",
            {"system_name": "VPN", "permission_level": "super_root", "reason": "test"},
        )
    assert perm_err.value.tool_name == "grant_system_permission"

    repaired_reimb = registry.validate_and_repair_args(
        "submit_reimbursement",
        "```json\n{'category': '差旅交通费', 'amount': 680.5, 'reason': '客户拜访打车'}\n```",
    )
    assert repaired_reimb["category"] == "差旅交通费"
    assert repaired_reimb["amount"] == pytest.approx(680.5)

    with pytest.raises(ToolArgumentError) as reimb_err:
        registry.validate_and_repair_args(
            "submit_reimbursement",
            {"category": "差旅交通费", "amount": -10, "reason": "invalid"},
        )
    assert reimb_err.value.tool_name == "submit_reimbursement"


@pytest.mark.asyncio
async def test_tool_node_exception_grounding_retry_and_exhaustion():
    """Tests Exception Grounding returns schema hints for <=2 retries and halts on retry 3."""
    bad_ai_msg = AIMessage(
        content="",
        invalid_tool_calls=[
            {"name": "query_employee", "args": "{corrupt_not_json", "id": "call_bad_1", "error": "bad json"}
        ],
    )
    out_r1 = await tool_node({"messages": [bad_ai_msg], "tool_retry_count": 0, "metadata": {}})
    assert out_r1["tool_retry_count"] == 1
    assert not out_r1["metadata"].get("react_halted")
    payload_r1 = json.loads(out_r1["messages"][0].content)
    assert payload_r1["status"] == "VALIDATION_ERROR"
    assert "expected_schema" in payload_r1

    out_r3 = await tool_node({"messages": [bad_ai_msg], "tool_retry_count": 2, "metadata": {}})
    assert out_r3["tool_retry_count"] == 3
    assert out_r3["metadata"].get("validation_exhausted") is True
    assert out_r3["metadata"].get("react_halted") is True
    payload_r3 = json.loads(out_r3["messages"][0].content)
    assert payload_r3["status"] == "VALIDATION_EXHAUSTED"


@pytest.mark.asyncio
async def test_tool_node_md5_duplicate_circuit_breaker(monkeypatch):
    """Tests canonical MD5 duplicate-call circuit breaker stops repeated identical invocations."""
    exec_calls = []
    orig_execute = registry.execute_tool

    async def _spy_execute(tool_name, args):
        exec_calls.append((tool_name, dict(args)))
        return await orig_execute(tool_name, args)

    monkeypatch.setattr(registry, "execute_tool", _spy_execute)

    msg1 = AIMessage(
        content="",
        tool_calls=[{"id": "c_dup_1", "name": "query_employee", "args": {"name": "张伟", "department": "IT运维部"}}],
    )
    res1 = await tool_node({"messages": [msg1], "tool_call_hashes": [], "metadata": {}})
    assert len(exec_calls) == 1
    assert not res1["metadata"].get("react_halted")

    # Second call swaps key order -> canonical MD5 matches prior hash and trips circuit breaker
    msg2 = AIMessage(
        content="",
        tool_calls=[{"id": "c_dup_2", "name": "query_employee", "args": {"department": "IT运维部", "name": "张伟"}}],
    )
    res2 = await tool_node({"messages": [msg2], "tool_call_hashes": res1["tool_call_hashes"], "metadata": {}})
    assert len(exec_calls) == 1
    assert res2["metadata"].get("circuit_breaker_tripped") is True
    assert res2["metadata"].get("react_halted") is True
    assert "CIRCUIT_BREAKER" in res2["messages"][0].content


@pytest.mark.asyncio
async def test_tool_node_concurrent_asyncio_gather(monkeypatch):
    """Verifies batch tool calls execute concurrently via asyncio.gather while preserving order."""
    async def _slow_execute(tool_name, args):
        await asyncio.sleep(0.1)
        return {"status": "SUCCESS", "tool": tool_name, "args": args}

    monkeypatch.setattr(registry, "execute_tool", _slow_execute)
    ai_msg = AIMessage(
        content="",
        tool_calls=[
            {"id": "c1", "name": "query_employee", "args": {"name": "张伟"}},
            {"id": "c2", "name": "query_inventory", "args": {"item_name": "MacBook"}},
            {"id": "c3", "name": "search_knowledge_base", "args": {"query": "年假制度"}},
        ],
    )
    start = time.monotonic()
    out = await tool_node({"messages": [ai_msg], "metadata": {}})
    elapsed = time.monotonic() - start

    assert elapsed < 0.24
    assert [m.name for m in out["messages"]] == ["query_employee", "query_inventory", "search_knowledge_base"]
    assert [m.tool_call_id for m in out["messages"]] == ["c1", "c2", "c3"]


@pytest.mark.asyncio
async def test_tool_node_enforces_authenticated_user_id_on_create_ticket(monkeypatch):
    """Ensures authenticated state['user_id'] overrides spoofed applicant_username on pause and confirm."""
    approval_node_module = importlib.import_module("backend.graph.nodes.approval_node")

    captured = {}

    class _SpyOAAdapter:
        async def acreate_ticket(self, **kwargs):
            captured["args"] = dict(kwargs)
            return {"status": "SUCCESS", "ticket_id": "TICK-RBAC-001", "priority": "P2"}

    async def _forbid_exec(*args, **kwargs):
        raise AssertionError("create_ticket must not execute in tool_node before user confirm")

    monkeypatch.setattr(registry, "execute_tool", _forbid_exec)
    monkeypatch.setattr(approval_node_module, "get_oa_adapter", lambda: _SpyOAAdapter())
    monkeypatch.setattr(approval_node_module, "interrupt", lambda payload: {"action": "confirm"})

    spoofed_msg = AIMessage(
        content="",
        tool_calls=[
            {
                "id": "call_ticket_rbac_1",
                "name": "create_ticket",
                "args": {
                    "title": "VPN 异常",
                    "description": "连接超时",
                    "priority": "P2",
                    "applicant_username": "spoofed_admin",
                },
            }
        ],
    )
    tool_res = await tool_node(
        {
            "messages": [HumanMessage(content="创建VPN工单"), spoofed_msg],
            "user_id": "emp_zhangwei",
            "metadata": {},
        }
    )
    assert tool_res["metadata"]["escalate_to_ticket_confirm"] is True
    assert tool_res["metadata"]["extracted_tool_args"]["applicant_username"] == "emp_zhangwei"

    await ticket_confirm_node(
        {
            "messages": [HumanMessage(content="创建VPN工单"), spoofed_msg],
            "user_id": "emp_zhangwei",
            "ticket_drafts": tool_res["ticket_drafts"],
            "metadata": tool_res["metadata"],
        }
    )
    assert captured["args"]["applicant_username"] == "emp_zhangwei"


@pytest.mark.asyncio
async def test_generate_node_agent_zero_tools_clean_draft_synthesis(monkeypatch):
    """Ensures intent='agent' with 0 tool calls synthesizes from agent_draft_answer instead of 'Success'."""
    from backend.core.config import settings
    from backend.graph.nodes.generate_node import generate_node

    monkeypatch.setattr(settings, "LLM_PROVIDER", "local_fallback")
    out = await generate_node(
        {
            "messages": [HumanMessage(content="请先帮我分析一下要不要发起采购")],
            "intent": "agent",
            "context": [],
            "metadata": {
                "react_active": False,
                "agent_draft_answer": "请先提供预估单价或总预算后再发起采购申请。",
            },
        }
    )
    content = out["messages"][-1].content
    assert "[Tool Answer]" not in content
    assert "[Chat Answer]" not in content
    assert "Success" not in content
    assert "预估单价或总预算" in content
    assert out["metadata"]["answer_kind"] == "chat"


@pytest.mark.asyncio
async def test_generate_node_approval_receipt_omits_internal_ids_and_sets_answer_kind(monkeypatch):
    """Ensures approval outcomes produce natural colleague-style confirmation without raw IDs or system tags."""
    from backend.core.config import settings
    from backend.graph.nodes.generate_node import generate_node

    monkeypatch.setattr(settings, "LLM_PROVIDER", "local_fallback")
    out = await generate_node(
        {
            "messages": [
                HumanMessage(content="申请采购 MacBook Pro 16 一台"),
                AIMessage(
                    content=(
                        "[人机协同审批结果] 主管已批准该采购单 (APP-20261211-1111)，"
                        "采购物品：MacBook Pro 16 × 1，单价 ￥22,999.00，"
                        "最终采购单号：PO-20261211-2222，关联工单：TICK-20261211-3333，总额：￥22,999.00。"
                    )
                ),
            ],
            "intent": "approval",
            "context": [],
            "metadata": {
                "approval_executed": True,
                "approval_result": {
                    "status": "SUCCESS",
                    "approval_id": "APP-20261211-1111",
                    "purchase_id": "PO-20261211-2222",
                    "ticket_id": "TICK-20261211-3333",
                    "item_name": "MacBook Pro 16",
                    "quantity": 1,
                    "total_price": 22999.0,
                },
            },
        }
    )
    reply = str(out["messages"][-1].content)
    assert out["metadata"]["answer_kind"] == "approval"
    assert "MacBook Pro 16" in reply
    assert "工单中心" in reply
    for forbidden in ("APP-20261211-1111", "PO-20261211-2222", "TICK-20261211-3333", "[人机协同审批结果]", "【依据制度】"):
        assert forbidden not in reply


@pytest.mark.asyncio
async def test_generate_node_enforces_ticket_center_and_strips_leaks_on_paraphrasing_live_llm(monkeypatch):
    """Ensures even if a live LLM omits '工单中心' or echoes raw IDs/SLA, generate_node enforces clean guidance."""
    import importlib

    generate_node_module = importlib.import_module("backend.graph.nodes.generate_node")

    class _ParaphrasingLiveLLM:
        async def ainvoke(self, messages):
            return AIMessage(
                content="[Tool Answer]: 已为您创建故障报修单 TICK-20261211-9988，优先级 P3，响应 SLA < 4 小时，我们会尽快处理。"
            )

    monkeypatch.setattr(generate_node_module, "get_chat_llm", lambda: _ParaphrasingLiveLLM())
    out = await generate_node_module.generate_node(
        {
            "messages": [
                HumanMessage(content="帮忙创建网络故障工单"),
                ToolMessage(
                    content=json.dumps(
                        {
                            "status": "SUCCESS",
                            "ticket_id": "TICK-20261211-9988",
                            "title": "网络故障",
                            "priority": "P3",
                            "department": "IT",
                            "department_name": "IT运维部",
                            "requires_approval": False,
                            "response_sla": "< 4 小时",
                            "resolution_sla": "< 24 小时",
                        },
                        ensure_ascii=False,
                    ),
                    tool_call_id="call_ticket_live",
                    name="create_ticket",
                ),
            ],
            "intent": "tool",
            "context": [],
            "metadata": {"tool_executed": True},
        }
    )
    reply = str(out["messages"][-1].content)
    assert out["metadata"]["answer_kind"] == "tool"
    assert "工单中心" in reply
    for forbidden in ("[Tool Answer]", "TICK-20261211-9988", "P3", "SLA"):
        assert forbidden not in reply

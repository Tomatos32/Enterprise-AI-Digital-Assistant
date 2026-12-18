"""Comprehensive Unit & Integration Tests for Issue-0062 Hybrid Semantic Slot Extraction Engine.

Covers:
  1. Shared Chinese/Arabic numeric, quantity, unit-price, and total-price parsing.
  2. All 6 business tools + approval semantic slot extraction without fake defaults.
  3. Policy Strategy 5.1 Option A: automatic HR email resolution (unique, not found, ambiguous).
  4. Policy Strategy 5.2 Option A: strict prohibition on auto-filling ERP catalog prices
     (both deterministic and LLM anti-hallucination guard).
  5. Zero DB writes & zero interrupt() when required slots are missing.
  6. Multi-turn missing-slot completion loop (in-memory metadata & WebSocket pure-message reload)
     with dynamic 5,000 RMB threshold re-routing (<= 5,000 tool vs > 5,000 approval) and
     acyclic tool -> approval escalation guard.
  7. Lightweight non-thinking LLM timeout fallback, safe merge, and chat_ws stream isolation.
"""

from __future__ import annotations

import inspect
from typing import Any, Dict, List
from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.adapters.mock_impl as mock_impl_module
import backend.api.v1.chat_ws as chat_ws_module
import backend.db.session as db_session_module
from backend.core.config import settings
from backend.db.session import Base
from backend.graph.nodes.approval_node import approval_node
from backend.graph.nodes.generate_node import generate_node
from backend.graph.nodes.router_node import router_node
from backend.graph.nodes.tool_node import tool_node
from backend.graph.state import AgentState
from backend.graph.workflow import build_graph, route_after_tool
from pathlib import Path
from backend.models.approval import Approval
from backend.models.inventory import Inventory
from backend.models.purchase import Purchase
from backend.models.ticket import Ticket
from backend.models.user import User
from backend.tools import slot_extractor
from backend.tools.slot_extractor import (
    detect_pending_clarification_context,
    extract_purchase_quantity_and_prices,
    extract_slots_for_tool,
    merge_purchase_amounts_across_turns,
    parse_chinese_number,
    parse_purchase_amount,
)

# Isolated in-memory SQLite database for zero side-effect verification
_TEST_ENGINE = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
_TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=_TEST_ENGINE)


@pytest.fixture(autouse=True)
def isolated_db_and_offline_llm(monkeypatch):
    """Creates clean SQLite tables and disables live network LLM calls by default."""
    Base.metadata.create_all(bind=_TEST_ENGINE)
    monkeypatch.setattr(db_session_module, "SessionLocal", _TestingSessionLocal)
    monkeypatch.setattr(mock_impl_module, "SessionLocal", _TestingSessionLocal)
    # Deterministic offline test mode (individual LLM tests override this explicitly)
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", False)
    db = _TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=_TEST_ENGINE)


# ---------------------------------------------------------------------------
# 1. Shared Numeric & Purchase Quantity/Price Parsing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("三千五", 3500.0),
        ("一万八", 18000.0),
        ("两万五千", 25000.0),
        ("2.5万", 25000.0),
        ("8k", 8000.0),
        ("12,500", 12500.0),
        ("十五", 15.0),
        ("两", 2.0),
    ],
)
def test_parse_chinese_number(token: str, expected: float):
    assert parse_chinese_number(token) == pytest.approx(expected)


def test_extract_purchase_quantity_and_prices_unit_and_total():
    # Quantity + explicit unit price
    r1 = extract_purchase_quantity_and_prices("申请采购 2 台 Dell 显示器，单价 3499 元")
    assert r1["quantity"] == 2
    assert r1["unit_price"] == pytest.approx(3499.0)
    assert r1["total_price"] == pytest.approx(6998.0)

    # Quantity + explicit total price -> derives unit price
    r2 = extract_purchase_quantity_and_prices("买3把人体工学椅共 12000 元")
    assert r2["quantity"] == 3
    assert r2["unit_price"] == pytest.approx(4000.0)
    assert r2["total_price"] == pytest.approx(12000.0)

    # Chinese numeral magnitude
    assert parse_purchase_amount("采购 MacBook Pro 16 一台，预算一万八") == pytest.approx(18000.0)


def test_merge_purchase_amounts_across_turns():
    merged_small = merge_purchase_amounts_across_turns(
        ["帮我采购 2 台显示器", "单价 2000 元"]
    )
    assert merged_small["quantity"] == 2
    assert merged_small["unit_price"] == pytest.approx(2000.0)
    assert merged_small["total_price"] == pytest.approx(4000.0)

    merged_large = merge_purchase_amounts_across_turns(
        ["帮我采购 2 台显示器", "单价 3500 元"]
    )
    assert merged_large["quantity"] == 2
    assert merged_large["unit_price"] == pytest.approx(3500.0)
    assert merged_large["total_price"] == pytest.approx(7000.0)

    merged_total_first = merge_purchase_amounts_across_turns(
        ["预算共 12000 元采购办公椅", "买 3 把"]
    )
    assert merged_total_first["quantity"] == 3
    assert merged_total_first["total_price"] == pytest.approx(12000.0)
    assert merged_total_first["unit_price"] == pytest.approx(4000.0)


# ---------------------------------------------------------------------------
# 2. All 6 Tools Semantic Slot Extraction (Zero Hardcoded Defaults)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_query_employee_slots_complete_and_missing():
    ok = await extract_slots_for_tool(
        "query_employee",
        "帮我查一下研发部李娜的联系方式",
        [HumanMessage(content="帮我查一下研发部李娜的联系方式")],
    )
    assert ok.is_complete
    assert ok.slots["name"] == "李娜"
    assert ok.slots.get("department") == "研发部"

    emp_id_res = await extract_slots_for_tool(
        "query_employee",
        "查询工号 EMP-1001",
        [HumanMessage(content="查询工号 EMP-1001")],
    )
    assert emp_id_res.is_complete
    assert emp_id_res.slots["name"] == "EMP-1001"

    missing = await extract_slots_for_tool(
        "query_employee",
        "帮我查一下员工信息",
        [HumanMessage(content="帮我查一下员工信息")],
    )
    assert not missing.is_complete
    assert "name" in missing.missing_slots
    assert missing.slots.get("name") is None
    assert "姓名" in missing.clarification_question


@pytest.mark.asyncio
async def test_query_inventory_slots_complete_and_missing():
    ok = await extract_slots_for_tool(
        "query_inventory",
        "帮我查一下 ThinkPad X1 Carbon 库存还有几台",
        [HumanMessage(content="帮我查一下 ThinkPad X1 Carbon 库存还有几台")],
    )
    assert ok.is_complete
    assert ok.slots["item_name"] == "ThinkPad X1 Carbon"

    missing = await extract_slots_for_tool(
        "query_inventory",
        "帮我查一下库存",
        [HumanMessage(content="帮我查一下库存")],
    )
    assert not missing.is_complete
    assert "item_name" in missing.missing_slots
    assert "MacBook" not in str(missing.slots)


@pytest.mark.asyncio
async def test_create_ticket_slots_complete_and_missing():
    ok = await extract_slots_for_tool(
        "create_ticket",
        "公司 VPN 无法登录，紧急报修",
        [HumanMessage(content="公司 VPN 无法登录，紧急报修")],
    )
    assert ok.is_complete
    assert "VPN" in ok.slots["title"]
    assert ok.slots["priority"] == "P1"
    assert ok.slots["department"] == "IT"

    missing = await extract_slots_for_tool(
        "create_ticket",
        "帮我建个工单",
        [HumanMessage(content="帮我建个工单")],
    )
    assert not missing.is_complete
    assert "title" in missing.missing_slots
    assert missing.slots.get("title") != "客服支持工单"


@pytest.mark.asyncio
async def test_search_knowledge_base_slots():
    ok = await extract_slots_for_tool(
        "search_knowledge_base",
        "帮我检索差旅住宿报销标准",
        [HumanMessage(content="帮我检索差旅住宿报销标准")],
    )
    assert ok.is_complete
    assert "报销" in ok.slots["query"] or "差旅" in ok.slots["query"]


# ---------------------------------------------------------------------------
# 3. Strategy 5.1 Option A: send_email Automatic HR Email Resolution
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_send_email_option_a_unique_hr_match():
    q = "请给张伟发邮件，主题是系统巡检通知，内容：今晚八点执行例行巡检。"
    res = await extract_slots_for_tool("send_email", q, [HumanMessage(content=q)])
    assert res.is_complete
    assert res.resolved_from_hr is True
    assert res.slots["to_email"] == "zhangwei@company.com"
    assert "巡检" in res.slots["subject"]
    assert "例行巡检" in res.slots["body"]


@pytest.mark.asyncio
async def test_send_email_option_a_hr_not_found_asks_clarification():
    q = "请给陈子涵发邮件，主题是项目同步，内容：请下午三点参会。"
    res = await extract_slots_for_tool("send_email", q, [HumanMessage(content=q)])
    assert not res.is_complete
    assert "to_email" in res.missing_slots
    assert res.resolved_from_hr is False
    assert "陈子涵" in res.clarification_question
    assert "admin@company.com" not in str(res.slots)


@pytest.mark.asyncio
async def test_send_email_option_a_hr_ambiguous_candidates_asks_disambiguation():
    class _AmbiguousHRAdapter:
        def get_employee(self, id_or_name: str, department: str | None = None) -> Dict[str, Any]:
            return {
                "status": "SUCCESS",
                "count": 2,
                "data": [
                    {"name": "张伟", "department": "研发部", "email": "zhangwei.rd@enterprise.com"},
                    {"name": "张伟", "department": "财务部", "email": "zhangwei.fin@enterprise.com"},
                ],
            }

    q = "给张伟发邮件，内容：请确认季度预算表。"
    with patch.object(slot_extractor, "get_hr_adapter", return_value=_AmbiguousHRAdapter()):
        res = await extract_slots_for_tool("send_email", q, [HumanMessage(content=q)])

    assert not res.is_complete
    assert "to_email" in res.missing_slots
    assert len(res.hr_candidates) == 2
    assert "研发部" in res.clarification_question
    assert "财务部" in res.clarification_question


# ---------------------------------------------------------------------------
# 4. Strategy 5.2 Option A: Strict Prohibition on Fabricating Catalog Prices
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_purchase_option_a_never_autofills_catalog_price():
    q = "帮我采购 2 台 MacBook Pro 16"
    res = await extract_slots_for_tool("create_purchase", q, [HumanMessage(content=q)])
    assert not res.is_complete
    assert "unit_price" in res.missing_slots
    assert res.slots.get("item_name") == "MacBook Pro 16"
    assert res.slots.get("quantity") == 2
    assert "unit_price" not in res.slots
    assert "22999" not in res.clarification_question
    assert "不自动套用目录参考价" in res.clarification_question


@pytest.mark.asyncio
async def test_purchase_option_a_blocks_llm_hallucinated_price(monkeypatch):
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True)
    hallucinated_json = '{"item_name": "MacBook Pro 16", "quantity": 2, "unit_price": 22999.0}'
    q = "帮我申请采购两台 MacBook Pro 16"
    with patch.object(
        slot_extractor,
        "_invoke_slot_extractor_llm",
        new=AsyncMock(return_value=hallucinated_json),
    ):
        res = await extract_slots_for_tool("approval", q, [HumanMessage(content=q)])

    assert not res.is_complete
    assert "unit_price" in res.missing_slots
    assert "unit_price" not in res.slots


# ---------------------------------------------------------------------------
# 5. Zero DB Writes & Zero interrupt() When Required Slots Are Missing
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_tool_node_missing_slots_causes_zero_db_writes(isolated_db_and_offline_llm):
    db = isolated_db_and_offline_llm
    state: AgentState = {
        "messages": [HumanMessage(content="帮我建个工单")],
        "metadata": {"tool_hint": "create_ticket"},
    }
    out = await tool_node(state)
    assert out["current_step"] == "slot_clarification_needed"
    assert out["metadata"]["tool_executed"] is False
    assert out["metadata"]["slot_clarification_needed"] is True
    assert out["metadata"]["pending_slot_tool"] == "create_ticket"
    assert db.query(Ticket).count() == 0

    # generate_node passes clarification deterministically without emoji or internal jargon
    gen_out = await generate_node(
        {
            "messages": state["messages"],
            "intent": "tool",
            "metadata": out["metadata"],
            "context": [],
        }
    )
    reply = str(gen_out["messages"][-1].content)
    assert "工单" in reply
    assert "主题" in reply or "描述" in reply


@pytest.mark.asyncio
async def test_approval_node_missing_price_zero_db_writes_and_zero_interrupt(isolated_db_and_offline_llm):
    db = isolated_db_and_offline_llm
    local_graph = build_graph()
    config = {"configurable": {"thread_id": "thread_missing_price_no_interrupt"}}
    initial_state: AgentState = {
        "messages": [HumanMessage(content="帮我提交 MacBook Pro 16 的采购审批")],
        "intent": "approval",
        "metadata": {"thread_id": "thread_missing_price_no_interrupt"},
    }
    final_state = await local_graph.ainvoke(initial_state, config=config)

    # Graph finishes cleanly to END without pausing on interrupt()
    snapshot = local_graph.get_state(config)
    assert snapshot.next == ()
    assert db.query(Approval).count() == 0
    assert db.query(Purchase).count() == 0
    assert final_state["metadata"]["slot_clarification_needed"] is True
    assert "预估单价或总预算" in str(final_state["messages"][-1].content)


# ---------------------------------------------------------------------------
# 6. Multi-Turn Missing-Slot Completion Loop & Dynamic Threshold Re-Routing
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_multi_turn_purchase_clarification_small_executes_tool(isolated_db_and_offline_llm):
    db = isolated_db_and_offline_llm
    # Turn 1: User asks to purchase 2 monitors without price
    turn1_q = "帮我申请采购 2 台 Dell UltraSharp 显示器"
    r1 = await router_node({"messages": [HumanMessage(content=turn1_q)], "metadata": {}})
    assert r1["intent"] == "tool"
    assert r1["metadata"]["tool_hint"] == "create_purchase"

    t1 = await tool_node({"messages": [HumanMessage(content=turn1_q)], "metadata": r1["metadata"]})
    assert t1["current_step"] == "slot_clarification_needed"
    clarification_q = t1["metadata"]["slot_clarification_question"]
    assert db.query(Purchase).count() == 0
    assert db.query(Approval).count() == 0

    # Turn 2: Simulate WebSocket DB reload (pure messages history, NO pending metadata carried)
    turn2_messages = [
        HumanMessage(content=turn1_q),
        AIMessage(content=clarification_q),
        HumanMessage(content="单价 2000 元"),
    ]
    ctx = detect_pending_clarification_context(turn2_messages, {}, current_query="单价 2000 元")
    assert ctx is not None
    assert ctx["pending_tool"] == "create_purchase"

    r2 = await router_node({"messages": turn2_messages, "metadata": {}})
    assert r2["intent"] == "tool"
    assert r2["metadata"]["tool_hint"] == "create_purchase"
    assert r2["metadata"]["routing_method"] == "slot_clarification_resume"
    assert r2["metadata"]["parsed_purchase_amount"] == pytest.approx(4000.0)

    t2 = await tool_node({"messages": turn2_messages, "metadata": r2["metadata"]})
    assert t2["current_step"] == "tool_executed"
    assert t2["metadata"]["tool_executed"] is True
    assert t2["metadata"]["extracted_tool_args"]["item_name"] == "Dell UltraSharp 显示器"
    assert t2["metadata"]["extracted_tool_args"]["quantity"] == 2
    assert t2["metadata"]["extracted_tool_args"]["unit_price"] == pytest.approx(2000.0)
    assert db.query(Purchase).count() == 1
    assert db.query(Approval).count() == 0


@pytest.mark.asyncio
async def test_multi_turn_purchase_clarification_over_5000_reroutes_to_approval_interrupt(
    isolated_db_and_offline_llm,
):
    db = isolated_db_and_offline_llm
    local_graph = build_graph()
    config = {"configurable": {"thread_id": "thread_multiturn_approval_001"}}

    # Turn 1: Missing price -> returns polite clarification
    turn1_q = "帮我申请采购 2 台 Dell UltraSharp 显示器"
    res1 = await local_graph.ainvoke(
        {
            "messages": [HumanMessage(content=turn1_q)],
            "metadata": {"thread_id": "thread_multiturn_approval_001", "display_name": "林悦"},
        },
        config=config,
    )
    clarification_q = str(res1["messages"][-1].content)
    assert "预估单价或总预算" in clarification_q
    assert db.query(Approval).count() == 0

    # Turn 2: Pure messages history reload with unit price 3500 -> total 7000 > 5000 -> interrupt()
    config2 = {"configurable": {"thread_id": "thread_multiturn_approval_002"}}
    turn2_messages = [
        HumanMessage(content=turn1_q),
        AIMessage(content=clarification_q),
        HumanMessage(content="单价 3500 元，研发部日常开发使用"),
    ]
    await local_graph.ainvoke(
        {
            "messages": turn2_messages,
            "metadata": {"thread_id": "thread_multiturn_approval_002", "display_name": "林悦"},
        },
        config=config2,
    )
    snap = local_graph.get_state(config2)
    assert snap.next == ("approval",)
    pending_app = db.query(Approval).filter(Approval.thread_id == "thread_multiturn_approval_002").first()
    assert pending_app is not None
    assert pending_app.status == "PENDING"
    assert pending_app.item_name == "Dell UltraSharp 显示器"
    assert pending_app.quantity == 2
    assert pending_app.unit_price == pytest.approx(3500.0)
    assert pending_app.total_price == pytest.approx(7000.0)

    # Verify interrupt payload carries full authentic fields (quantity, unit_price, applicant, total_price)
    interrupt_payload = snap.tasks[0].interrupts[0].value
    assert interrupt_payload["quantity"] == 2
    assert interrupt_payload["unit_price"] == pytest.approx(3500.0)
    assert interrupt_payload["total_price"] == pytest.approx(7000.0)
    assert interrupt_payload["applicant"] == "林悦"
    assert interrupt_payload["item_name"] == "Dell UltraSharp 显示器"


@pytest.mark.asyncio
async def test_tool_node_escalates_over_5000_purchase_to_approval():
    state: AgentState = {
        "messages": [HumanMessage(content="采购 2 台显示器，单价 3600 元")],
        "metadata": {"tool_hint": "create_purchase"},
    }
    out = await tool_node(state)
    assert out["current_step"] == "escalated_to_approval"
    assert out["metadata"]["tool_executed"] is False
    assert out["metadata"]["escalate_to_approval"] is True
    assert out["metadata"]["purchase_args"]["quantity"] == 2
    assert out["metadata"]["purchase_args"]["unit_price"] == pytest.approx(3600.0)
    assert route_after_tool({"metadata": out["metadata"]}) == "approval"


@pytest.mark.asyncio
async def test_multi_turn_send_email_completion_with_hr_resolution():
    turn1_q = "帮我给张伟发一封邮件"
    t1 = await tool_node(
        {"messages": [HumanMessage(content=turn1_q)], "metadata": {"tool_hint": "send_email"}}
    )
    assert t1["current_step"] == "slot_clarification_needed"
    assert "body" in t1["metadata"]["missing_slots"]
    clarification_q = t1["metadata"]["slot_clarification_question"]
    assert "zhangwei@company.com" in clarification_q

    turn2_messages = [
        HumanMessage(content=turn1_q),
        AIMessage(content=clarification_q),
        HumanMessage(content="主题是巡检提醒，内容是请核对本周机房巡检报告"),
    ]
    r2 = await router_node({"messages": turn2_messages, "metadata": {}})
    assert r2["intent"] == "tool"
    assert r2["metadata"]["tool_hint"] == "send_email"

    t2 = await tool_node({"messages": turn2_messages, "metadata": r2["metadata"]})
    assert t2["current_step"] == "tool_executed"
    assert t2["metadata"]["extracted_tool_args"]["to_email"] == "zhangwei@company.com"
    assert "巡检" in t2["metadata"]["extracted_tool_args"]["body"]


# ---------------------------------------------------------------------------
# 7. LLM Fallback Resilience, Backward Compatibility & WS Stream Isolation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_llm_fallback_timeout_degrades_gracefully_and_valid_json_merges(monkeypatch):
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True)

    # 7A. Timeout / None -> deterministic result preserved cleanly
    with patch.object(slot_extractor, "_invoke_slot_extractor_llm", new=AsyncMock(return_value=None)):
        res_timeout = await extract_slots_for_tool(
            "query_inventory",
            "帮我看看仓库还有什么",
            [HumanMessage(content="帮我看看仓库还有什么")],
        )
        assert not res_timeout.is_complete
        assert res_timeout.extraction_method == "deterministic"

    # 7B. Valid LLM JSON with explicit price cue in user text -> safely merges
    q = "研发组这边新项目立项需要一台定制工作站，报价单写了 9800 块"
    llm_payload = '{"item_name": "定制工作站", "quantity": 1, "unit_price": 9800, "department": "研发部"}'
    with patch.object(slot_extractor, "_invoke_slot_extractor_llm", new=AsyncMock(return_value=llm_payload)):
        res_llm = await extract_slots_for_tool("approval", q, [HumanMessage(content=q)])
        assert res_llm.is_complete
        assert res_llm.extraction_method == "hybrid_llm"
        assert res_llm.slots["item_name"] == "定制工作站"
        assert res_llm.slots["unit_price"] == pytest.approx(9800.0)


@pytest.mark.asyncio
async def test_approval_node_explicit_purchase_args_under_threshold_auto_approves(
    isolated_db_and_offline_llm,
):
    db = isolated_db_and_offline_llm
    out = await approval_node(
        {
            "messages": [HumanMessage(content="提交小额采购")],
            "metadata": {
                "thread_id": "thread_small_explicit",
                "purchase_args": {
                    "item_name": "Logitech MX Master 3S",
                    "quantity": 2,
                    "unit_price": 699.0,
                    "department": "研发部",
                    "reason": "新员工入职配发",
                },
            },
        }
    )
    assert out["current_step"] == "approval_completed"
    assert out["metadata"]["approval_executed"] is True
    assert out["metadata"]["extracted_purchase_args"]["total_price"] == pytest.approx(1398.0)
    assert db.query(Purchase).count() == 1
    assert db.query(Approval).count() == 0


@pytest.mark.asyncio
async def test_tool_node_explicit_ai_tool_calls_preserved():
    ai_msg = AIMessage(
        content="",
        tool_calls=[
            {
                "id": "call_explicit_inv_1",
                "name": "query_inventory",
                "args": {"item_name": "MacBook Pro 16"},
            }
        ],
    )
    out = await tool_node({"messages": [ai_msg], "metadata": {}})
    assert out["current_step"] == "tool_executed"
    assert out["metadata"]["tool_executed"] is True
    assert "MacBook Pro 16" in out["metadata"]["tool_output"]


def test_chat_ws_stream_isolation_guards_internal_slot_extractor():
    ws_source = inspect.getsource(chat_ws_module.process_ws_chat_stream)
    assert '"internal_slot_extractor"' in ws_source
    assert '("router", "retrieve", "tool", "approval")' in ws_source


@pytest.mark.asyncio
async def test_slot_extractor_db_entity_lookup_and_line_budget(isolated_db_and_offline_llm):
    """Tests dynamic SQLAlchemy entity lookup and verifies slot_extractor.py slimmed line budget."""
    db = isolated_db_and_offline_llm
    db.add(
        User(
            employee_id="EMP-9999",
            name="赵敏",
            department="安全合规部",
            title="安全架构师",
            rank="P7",
            email="zhaomin@company.com",
        )
    )
    db.add(
        Inventory(
            item_id="INV-T99",
            item_name="ThinkPad P16 工作站",
            spec="i9/64G",
            unit_price=19999.0,
            stock=5,
            department="IT运维部",
        )
    )
    db.commit()

    emp_res = await extract_slots_for_tool(
        "query_employee",
        "帮我查一下赵敏的联系方式",
        [HumanMessage(content="帮我查一下赵敏的联系方式")],
    )
    assert emp_res.is_complete
    assert emp_res.slots["name"] == "赵敏"

    inv_res = await extract_slots_for_tool(
        "query_inventory",
        "请问仓库里ThinkPad P16 工作站还有库存吗",
        [HumanMessage(content="请问仓库里ThinkPad P16 工作站还有库存吗")],
    )
    assert inv_res.is_complete
    assert inv_res.slots["item_name"] == "ThinkPad P16 工作站"

    lines = Path(slot_extractor.__file__).read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 550


@pytest.mark.asyncio
async def test_apply_leave_single_and_multiturn_slot_extraction(isolated_db_and_offline_llm):
    """Verifies apply_leave extracts real dates/days without fabrication and preserves multi-turn context."""
    # 1. Single-turn with days (no fabricated start_date)
    r1 = await extract_slots_for_tool("apply_leave", "我要请3天年假", [HumanMessage(content="我要请3天年假")])
    assert r1.is_complete is True
    assert r1.slots["leave_type"] == "年假"
    assert r1.slots["days"] == 3.0
    assert "start_date" not in r1.slots

    # 2. Single-turn with single date -> implies days=1.0
    r2 = await extract_slots_for_tool("apply_leave", "明天请年假", [HumanMessage(content="明天请年假")])
    assert r2.is_complete is True
    assert r2.slots["leave_type"] == "年假"
    assert r2.slots["start_date"] == "明天"
    assert r2.slots["days"] == 1.0

    # 3. Single-turn with weekday range -> calculates span=3.0
    r3 = await extract_slots_for_tool("apply_leave", "下周一到周三请年假", [HumanMessage(content="下周一到周三请年假")])
    assert r3.is_complete is True
    assert r3.slots["start_date"] == "下周一"
    assert r3.slots["end_date"] == "周三"
    assert r3.slots["days"] == 3.0

    # 4. Bare request -> clarifies in 1 natural sentence; Turn 2 succeeds without _SWITCH_KWS abort
    r4 = await extract_slots_for_tool("apply_leave", "我想请年假", [HumanMessage(content="我想请年假")])
    assert r4.is_complete is False
    assert r4.slots.get("leave_type") == "年假"
    assert "请问您计划请假几天" in r4.clarification_question

    turns = [
        HumanMessage(content="我想请年假"),
        AIMessage(content=r4.clarification_question),
        HumanMessage(content="下周一请2天"),
    ]
    r5 = await extract_slots_for_tool(
        "apply_leave",
        "下周一请2天",
        turns,
        metadata={"pending_slot_tool": "apply_leave", "pending_slots": {"leave_type": "年假"}},
    )
    assert r5.is_complete is True
    assert r5.merged_from_history is True
    assert r5.slots["leave_type"] == "年假"
    assert r5.slots["days"] == 2.0
    assert r5.slots["start_date"] == "下周一"


# ---------------------------------------------------------------------------
# 8. Issue-0093: Cancel/Pivot, Slot Relevance, Anti-Loop Cap & LLM Arbitrator
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query, expected_kind, expected_pivot",
    [
        ("算了", "pure_cancel", ""),
        ("不用了", "pure_cancel", ""),
        ("取消", "pure_cancel", ""),
        ("先不买了", "pure_cancel", ""),
        ("不用了，谢谢", "pure_cancel", ""),
        ("算了，不申请了", "pure_cancel", ""),
        (
            "算了 我先问问入职UI设计师会分配吗，会的话我下个月就转职了，就无需申请",
            "cancel_and_pivot",
            "我先问问入职UI设计师会分配吗，会的话我下个月就转职了",
        ),
        ("算了不买了，帮我查一下公司年假有几天", "cancel_and_pivot", "帮我查一下公司年假有几天"),
        ("我想请假，先不买数位板了", "cancel_and_pivot", "我想请假"),
        ("取消采购申请流程是什么？", "none", ""),
    ],
)
def test_classify_cancel_intent_coverage(query: str, expected_kind: str, expected_pivot: str):
    from backend.tools.slot_escape import classify_cancel_intent

    res = classify_cancel_intent(query)
    assert res["kind"] == expected_kind
    assert res["pivot_query"] == expected_pivot


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_phrase", ["算了", "不用了", "取消", "先不买了"])
async def test_pure_cancel_clears_pending_and_replies_politely(
    isolated_db_and_offline_llm,
    cancel_phrase: str,
):
    clar_q = "为确保采购申请准确提交并核对审批额度，请补充以下信息：\n\n- **预估单价或总预算**：请明确填写预估单价"
    msgs = [
        HumanMessage(content="我想申请采购一台数位板用于工作"),
        AIMessage(content=clar_q),
        HumanMessage(content=cancel_phrase),
    ]
    r = await router_node(
        {
            "messages": msgs,
            "metadata": {
                "pending_slot_tool": "create_purchase",
                "pending_slots": {"item_name": "数位板"},
                "slot_clarification_attempts": 1,
            },
        }
    )
    assert r["intent"] == "chat"
    assert r["metadata"]["routing_reason"] == "slot_clarification_cancelled"
    assert r["metadata"]["topic_drift_detected"] is True
    assert r["metadata"]["drift_reason"] == "slot_clarification_cancelled"
    assert "pending_slot_tool" not in r["metadata"]
    assert "pending_slots" not in r["metadata"]
    assert "slot_clarification_attempts" not in r["metadata"]

    gen = await generate_node({"messages": msgs, "intent": "chat", "metadata": r["metadata"], "context": []})
    reply = str(gen["messages"][-1].content)
    assert "取消" in reply
    assert "pending_slot_tool" not in reply


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "pending_tool, clar_q, prior_user, valid_reply, expected_intent, expected_tool",
    [
        (
            "create_purchase",
            "为确保采购申请准确提交并核对审批额度，请补充以下信息：",
            "我想申请采购一台数位板用于工作",
            "单价 800 元",
            "tool",
            "create_purchase",
        ),
        (
            "create_purchase",
            "为确保采购申请准确提交并核对审批额度，请补充以下信息：",
            "我想申请采购一台数位板用于工作",
            "大概 1200 块，预算充足",
            "tool",
            "create_purchase",
        ),
        (
            "create_purchase",
            "为确保采购申请准确提交并核对审批额度，请补充以下信息：",
            "帮我采购两台显示器",
            "单价三千元",
            "approval",
            None,
        ),
        (
            "create_purchase",
            "为确保采购申请准确提交并核对审批额度，请补充以下信息：",
            "我想申请采购一台数位板用于工作",
            "800",
            "tool",
            "create_purchase",
        ),
        (
            "apply_leave",
            "请问您计划请假几天或从哪天开始休假？",
            "我想请年假",
            "明天请假一天",
            "tool",
            "apply_leave",
        ),
        (
            "send_email",
            "为确保邮件准确发送，请补充以下信息：",
            "帮我给张伟发一封邮件",
            "主题: 巡检提醒，内容: 请核对报告",
            "tool",
            "send_email",
        ),
    ],
)
async def test_valid_slot_fills_do_not_falsely_escape(
    pending_tool: str,
    clar_q: str,
    prior_user: str,
    valid_reply: str,
    expected_intent: str,
    expected_tool: str | None,
):
    msgs = [HumanMessage(content=prior_user), AIMessage(content=clar_q), HumanMessage(content=valid_reply)]
    r = await router_node({"messages": msgs, "metadata": {"pending_slot_tool": pending_tool}})
    assert r["intent"] == expected_intent
    assert r["metadata"]["routing_method"] == "slot_clarification_resume"
    if expected_tool is not None:
        assert r["metadata"].get("tool_hint") == expected_tool


@pytest.mark.asyncio
async def test_non_thinking_llm_arbitrator_continue_escape_and_fallbacks(monkeypatch):
    import backend.tools.slot_escape as slot_escape_mod

    class _MockAsyncClient:
        def __init__(self) -> None:
            self.closed = False

        async def aclose(self) -> None:
            self.closed = True

    class _MockArbLLM:
        def __init__(self, reply: str, raise_err: Exception | None = None) -> None:
            self.reply = reply
            self.raise_err = raise_err
            self.http_async_client = _MockAsyncClient()
            self.calls: List[Any] = []

        async def ainvoke(self, messages, config=None, **kwargs):
            self.calls.append(config)
            if self.raise_err:
                raise self.raise_err
            return AIMessage(content=self.reply)

    # 1. ROUTER_LLM_ENABLED=False guard: never invokes get_slot_extractor_llm
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True)
    monkeypatch.setattr(
        slot_escape_mod,
        "get_slot_extractor_llm",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("LLM should not be called when ROUTER_LLM_ENABLED=False")),
    )
    res_off = await slot_escape_mod.arbitrate_clarification_vs_escape(
        pending_tool="create_purchase",
        pending_slots={"item_name": "数位板"},
        prior_user_turns=["我想采购数位板"],
        active_query="最近工作好多",
        slot_relevance="no_slot_evidence",
        clar_count=1,
    )
    assert res_off["decision"] == "escape"
    assert res_off["method"] == "local_fallback"

    # 2. Enabled: continue with <think> stripping, callbacks=[], tags, client cleanup
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", True)
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True)
    llm_cont = _MockArbLLM('<think>internal</think>```json\n{"decision":"continue","confidence":0.88,"reason":"still_talking"}\n```')
    monkeypatch.setattr(slot_escape_mod, "get_slot_extractor_llm", lambda **kwargs: llm_cont)
    res_cont = await slot_escape_mod.arbitrate_clarification_vs_escape(
        pending_tool="create_purchase",
        pending_slots={"item_name": "数位板"},
        prior_user_turns=["我想采购数位板"],
        active_query="正在确认报价中",
        slot_relevance="no_slot_evidence",
        clar_count=1,
    )
    assert res_cont["decision"] == "continue"
    assert res_cont["method"] == "llm"
    assert llm_cont.calls[0]["callbacks"] == []
    assert llm_cont.calls[0]["tags"] == ["internal_slot_extractor", "internal_router"]
    assert llm_cont.http_async_client.closed is True

    # 3. Enabled: escape decision
    llm_esc = _MockArbLLM('{"decision":"escape","confidence":0.92,"reason":"topic_change"}')
    monkeypatch.setattr(slot_escape_mod, "get_slot_extractor_llm", lambda **kwargs: llm_esc)
    res_esc = await slot_escape_mod.arbitrate_clarification_vs_escape(
        pending_tool="create_purchase",
        pending_slots={"item_name": "数位板"},
        prior_user_turns=["我想采购数位板"],
        active_query="先聊聊别的项目吧",
        slot_relevance="no_slot_evidence",
        clar_count=1,
    )
    assert res_esc["decision"] == "escape"
    assert res_esc["method"] == "llm"
    assert llm_esc.http_async_client.closed is True

    # 4. Malformed JSON / timeout -> deterministic local_fallback + client closed
    llm_bad = _MockArbLLM("not-valid-json")
    monkeypatch.setattr(slot_escape_mod, "get_slot_extractor_llm", lambda **kwargs: llm_bad)
    res_bad = await slot_escape_mod.arbitrate_clarification_vs_escape(
        pending_tool="send_email",
        pending_slots={"to_email": "zhangwei@company.com"},
        prior_user_turns=["帮我给张伟发邮件"],
        active_query="请明天上午九点到三楼会议室参加季度复盘会议",
        slot_relevance="ambiguous_text",
        clar_count=1,
    )
    assert res_bad["decision"] == "continue"
    assert res_bad["method"] == "local_fallback"
    assert llm_bad.http_async_client.closed is True


@pytest.mark.asyncio
async def test_anti_loop_hard_cap_with_and_without_metadata(monkeypatch):
    import backend.tools.slot_escape as slot_escape_mod
    from backend.tools.registry import registry

    clar_q = "为确保采购申请准确提交并核对审批额度，请补充以下信息：\n\n- **预估单价或总预算**：请明确填写预估单价"
    # Duplicate consecutive AIMessage should count as 1, then second round makes count == 2
    msgs_two_clar = [
        HumanMessage(content="我想申请采购一台数位板"),
        AIMessage(content=clar_q),
        AIMessage(content=clar_q),
        HumanMessage(content="我考虑一下"),
        AIMessage(content=clar_q),
        HumanMessage(content="还是再看看吧"),
    ]
    assert slot_escape_mod.count_consecutive_clarifications(msgs_two_clar, "create_purchase") == 2

    # Hard cap exits at clar_count >= 2 even when metadata is empty (WS reload) and LLM would say continue
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", True)
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True)
    monkeypatch.setattr(
        slot_escape_mod,
        "get_slot_extractor_llm",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Hard loop cap must exit before calling arbitrator LLM")),
    )
    r_cap = await router_node({"messages": msgs_two_clar, "metadata": {}})
    assert r_cap["metadata"]["routing_method"] != "slot_clarification_resume"
    assert r_cap["metadata"]["topic_drift_detected"] is True
    assert r_cap["metadata"]["drift_reason"] == "slot_clarification_loop_cap"
    assert "pending_slot_tool" not in r_cap["metadata"]

    # Also exits via metadata["slot_clarification_attempts"] == 2
    r_meta_cap = await router_node(
        {
            "messages": [HumanMessage(content="我想申请采购一台数位板"), AIMessage(content=clar_q), HumanMessage(content="先想想")],
            "metadata": {"pending_slot_tool": "create_purchase", "slot_clarification_attempts": 2},
        }
    )
    assert r_meta_cap["metadata"]["drift_reason"] == "slot_clarification_loop_cap"
    assert "slot_clarification_attempts" not in r_meta_cap["metadata"]

    # Hard structural guard: slot_extractor.py <= 550 lines and 16 tools alphabetically sorted
    lines = Path(slot_extractor.__file__).read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 550
    tool_names = [t["function"]["name"] for t in registry.get_openai_tools()]
    assert len(tool_names) == 16
    assert tool_names == sorted(tool_names)


@pytest.mark.asyncio
async def test_pending_create_ticket_does_not_trap_send_email_field_label():
    """Field labels belonging to another tool (e.g. '收件人:') MUST NOT trap create_ticket."""
    import backend.tools.slot_escape as slot_escape_mod

    assert slot_escape_mod._has_explicit_field_label_for_tool("create_ticket", "收件人: 张伟，发邮件通知") is False
    msgs = [
        HumanMessage(content="帮我建个工单"),
        AIMessage(content="为确保工单准确派发与处理，请补充以下信息：\n\n- **工单标题与描述**"),
        HumanMessage(content="收件人: 张伟，发邮件通知"),
    ]
    res = await router_node({"messages": msgs, "metadata": {"pending_slot_tool": "create_ticket"}})
    assert res["intent"] == "tool"
    assert res["metadata"].get("tool_hint") == "send_email"
    assert res["metadata"].get("routing_method") != "slot_clarification_resume"
    assert res["metadata"].get("topic_drift_detected") is True
    assert "pending_slot_tool" not in res["metadata"]


# ---------------------------------------------------------------------------
# 9. Issue-0094: Purpose Clause Stripping & Dirty-Field Hybrid LLM Refinement
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_purchase_purpose_clause_stripping_and_noun_preservation(isolated_db_and_offline_llm):
    from backend.tools.domain_extractors import strip_item_purpose_clause

    assert strip_item_purpose_clause("数位板用于工作") == ("数位板", "用于工作")
    assert strip_item_purpose_clause("供暖器") == ("供暖器", None)
    assert strip_item_purpose_clause("显示器") == ("显示器", None)
    assert strip_item_purpose_clause("电源供应器") == ("电源供应器", None)

    r_tab = await extract_slots_for_tool(
        "create_purchase",
        "我想申请采购一台数位板用于工作",
        [HumanMessage(content="我想申请采购一台数位板用于工作")],
    )
    assert r_tab.slots["item_name"] == "数位板"
    assert r_tab.slots["reason"] == "用于工作"
    assert r_tab.is_complete is False
    assert "unit_price" in r_tab.missing_slots

    r_heater = await extract_slots_for_tool(
        "create_purchase",
        "采购一台供暖器用于办公室，单价800元",
        [HumanMessage(content="采购一台供暖器用于办公室，单价800元")],
    )
    assert r_heater.is_complete is True
    assert r_heater.slots["item_name"] == "供暖器"
    assert r_heater.slots["reason"] == "用于办公室"


@pytest.mark.asyncio
async def test_dirty_field_llm_refinement_calendar_anchor_and_price_lock(
    isolated_db_and_offline_llm,
    monkeypatch: pytest.MonkeyPatch,
):
    from datetime import date
    from backend.tools.date_resolver import is_iso_date, resolve_chinese_date_range
    from backend.tools.domain_extractors import detect_slot_refinement_needs, merge_domain_llm_slots

    # 1. Already-resolved ISO dates MUST NOT be flagged dirty; unresolved colloquial cues MUST still be flagged
    assert detect_slot_refinement_needs(
        "apply_leave",
        {"start_date": "2026-12-24", "end_date": "2026-12-25", "days": 2.0},
        ["请下周四五年假"],
    ) == []
    assert detect_slot_refinement_needs(
        "apply_leave",
        {"leave_type": "年假"},
        ["请下周四五年假"],
    ) == ["start_date", "end_date", "days"]
    assert detect_slot_refinement_needs(
        "apply_attendance_correction",
        {"correction_date": "2026-12-16"},
        ["下礼拜三忘打卡"],
    ) == []
    assert detect_slot_refinement_needs(
        "apply_attendance_correction",
        {},
        ["下礼拜三忘打卡"],
    ) == ["correction_date"]
    assert detect_slot_refinement_needs("create_purchase", {"item_name": "数位板用于工作"}, ["采购数位板用于工作"]) == [
        "item_name",
        "reason",
    ]

    # 2. Unresolved dirty date fields still accept valid ISO overrides & revert invalid LLM dates
    valid_override = merge_domain_llm_slots(
        "apply_leave",
        {"leave_type": "年假"},
        {"start_date": "2026-12-24", "end_date": "2026-12-25", "days": 2.0},
        ["请下周四五年假"],
        dirty_fields=["start_date", "end_date", "days"],
        today=date(2026, 12, 19),
    )
    assert valid_override["start_date"] == "2026-12-24"
    assert valid_override["end_date"] == "2026-12-25"
    assert valid_override["days"] == 2.0

    reverted_bad = merge_domain_llm_slots(
        "apply_leave",
        {"leave_type": "年假", "start_date": "下周四", "end_date": "下周五", "days": 2.0},
        {"start_date": "2026-02-30", "end_date": "2026-02-20", "days": 99},
        ["请下周四五年假"],
        dirty_fields=["start_date", "end_date", "days"],
        today=date(2026, 12, 19),
    )
    assert reverted_bad["start_date"] == "下周四"
    assert reverted_bad["end_date"] == "下周五"
    assert reverted_bad["days"] == 2.0

    # 3. Missing non-date field triggers non-thinking LLM with calendar anchor,
    #    while Deterministic Calendar Lock blocks drifted LLM dates & still fills leave_type/reason
    captured_msgs = []

    async def _fake_llm_drifted(msgs, timeout_sec):
        captured_msgs.extend(msgs)
        return '{"leave_type":"年假","reason":"回家探亲","start_date":"2026-12-23","end_date":"2026-12-24","days":14}'

    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True)
    monkeypatch.setattr(slot_extractor, "_invoke_slot_extractor_llm", _fake_llm_drifted)
    exp_rng = resolve_chinese_date_range("请下周四五回家探亲", today=date.today())
    assert exp_rng is not None
    r_leave = await extract_slots_for_tool(
        "apply_leave",
        "请下周四五回家探亲",
        [HumanMessage(content="请下周四五回家探亲")],
    )
    assert r_leave.is_complete is True
    assert r_leave.slots["leave_type"] == "年假"
    assert r_leave.slots["reason"] == "回家探亲"
    assert r_leave.slots["start_date"] == exp_rng.start_date
    assert r_leave.slots["end_date"] == exp_rng.end_date
    assert r_leave.slots["days"] == 2.0
    assert is_iso_date(r_leave.slots["start_date"])
    assert is_iso_date(r_leave.slots["end_date"])
    assert captured_msgs
    assert f"今日真实日历锚点：{date.today().isoformat()}" in str(captured_msgs[0].content)

    # 4. Dirty item_name override works while Strategy 5.2 price lock stays absolute
    async def _fake_llm_item(msgs, timeout_sec):
        return '{"item_name":"数位板","reason":"用于工作","unit_price":2999,"total_price":2999}'

    monkeypatch.setattr(slot_extractor, "_invoke_slot_extractor_llm", _fake_llm_item)
    merged_p = slot_extractor._merge_llm_slots_safely(
        "create_purchase",
        {"item_name": "数位板用于工作", "quantity": 1},
        {"item_name": "数位板", "reason": "用于工作", "unit_price": 2999, "total_price": 2999},
        ["我想申请采购一台数位板用于工作"],
        dirty_fields=["item_name", "reason"],
    )
    assert merged_p["item_name"] == "数位板"
    assert merged_p["reason"] == "用于工作"
    assert "unit_price" not in merged_p and "total_price" not in merged_p

    # Hard structural guard: slot_extractor.py <= 550 lines
    assert len(Path(slot_extractor.__file__).read_text(encoding="utf-8").splitlines()) <= 550


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query, exp_start_20261219, exp_end_20261219, exp_days, drifted_llm_payload",
    [
        (
            "请下周四五年假回家探亲",
            "2026-12-24",
            "2026-12-25",
            2.0,
            {"leave_type": "年假", "start_date": "2026-12-23", "end_date": "2026-12-24", "days": 2.0, "reason": "回家探亲"},
        ),
        (
            "后天起请3天年假",
            "2026-12-21",
            "2026-12-23",
            3.0,
            {"leave_type": "年假", "start_date": "2026-12-22", "end_date": "2026-12-23", "days": 2.0},
        ),
        (
            "下周一起请3天年假",
            "2026-12-21",
            "2026-12-23",
            3.0,
            {"leave_type": "年假", "start_date": "2026-12-24", "end_date": "2027-01-06", "days": 14.0},
        ),
    ],
)
async def test_live_2b_calendar_drift_regression_locked(
    isolated_db_and_offline_llm,
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    exp_start_20261219: str,
    exp_end_20261219: str,
    exp_days: float,
    drifted_llm_payload: dict,
):
    """Regression for Wave 5 qwen3.5:2b live drift: deterministic ISO dates MUST NOT be overwritten by LLM."""
    from datetime import date
    from backend.tools.date_resolver import resolve_chinese_date_range
    from backend.tools.domain_extractors import (
        _extract_leave_slots,
        detect_slot_refinement_needs,
        merge_domain_llm_slots,
    )

    anchor = date(2026, 12, 19)
    det_anchored = _extract_leave_slots([query], today=anchor)
    assert det_anchored["start_date"] == exp_start_20261219
    assert det_anchored["end_date"] == exp_end_20261219
    assert det_anchored["days"] == exp_days
    assert detect_slot_refinement_needs("apply_leave", det_anchored, [query]) == []

    # Even if merge_domain_llm_slots is invoked directly with dirty_fields, ISO dates stay locked
    locked = merge_domain_llm_slots(
        "apply_leave",
        det_anchored,
        drifted_llm_payload,
        [query],
        dirty_fields=["start_date", "end_date", "days"],
        today=anchor,
    )
    assert locked["start_date"] == exp_start_20261219
    assert locked["end_date"] == exp_end_20261219
    assert locked["days"] == exp_days
    if "reason" in drifted_llm_payload:
        assert locked["reason"] == drifted_llm_payload["reason"]

    # End-to-end extract_slots_for_tool must NOT call LLM when leave_type + ISO dates are already resolved
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True)

    async def _fail_if_called(msgs, timeout_sec):
        raise AssertionError(f"LLM must not be invoked to overwrite resolved ISO dates for {query!r}")

    monkeypatch.setattr(slot_extractor, "_invoke_slot_extractor_llm", _fail_if_called)
    exp_today = resolve_chinese_date_range(query, today=date.today())
    assert exp_today is not None
    res = await extract_slots_for_tool("apply_leave", query, [HumanMessage(content=query)])
    assert res.is_complete is True
    assert res.extraction_method == "deterministic"
    assert res.slots["start_date"] == exp_today.start_date
    assert res.slots["end_date"] == exp_today.end_date
    assert res.slots["days"] == exp_days

"""Comprehensive Tests for Issue-0091: 16-Tool KB Coverage, Annual Leave Ticket Loop & Policy Rules."""

from __future__ import annotations

import importlib
import json
import re
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.adapters.mock_impl as mock_impl_module
import backend.core.runtime_config as runtime_config_module
import backend.db.session as db_session_module
import backend.tools.impl.permission_tools as permission_tools_module
import backend.tools.impl.purchase_tools as purchase_tools_module
import backend.tools.impl.reimbursement_tools as reimbursement_tools_module
from backend.core.config import settings
from backend.core.departments import (
    CS_SEVERITY_PRIORITY_MAP,
    TICKET_TYPE_REGISTRY,
    map_cs_severity_to_priority,
)
from backend.core.llm import LocalEnterpriseChatModel
from backend.db.session import Base
from backend.graph.nodes.router_node import router_node
from backend.graph.nodes.tool_node import tool_node
from backend.models.ticket import Ticket
from backend.tools import registry
from backend.tools.registry import DEFAULT_TOOL_ARGS_SCHEMAS, ToolArgumentError

approval_node_module = importlib.import_module("backend.graph.nodes.approval_node")
_EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")


@pytest.fixture(autouse=True)
def isolated_kb_tools_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Provides isolated SQLite DB and offline deterministic config for KB tool tests."""
    cfg_path = tmp_path / "runtime_config.json"
    monkeypatch.setattr(runtime_config_module, "RUNTIME_CONFIG_PATH", cfg_path)
    runtime_config_module.reset_runtime_config(updated_by="issue_0091_test")

    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    Base.metadata.create_all(bind=test_engine)

    monkeypatch.setattr(db_session_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(mock_impl_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(approval_node_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(purchase_tools_module, "SessionLocal", TestingSessionLocal, raising=False)
    monkeypatch.setattr(permission_tools_module, "SessionLocal", TestingSessionLocal, raising=False)
    monkeypatch.setattr(reimbursement_tools_module, "SessionLocal", TestingSessionLocal, raising=False)

    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "local_fallback")

    db = TestingSessionLocal()
    try:
        yield db, TestingSessionLocal
    finally:
        db.close()
        Base.metadata.drop_all(bind=test_engine)
        test_engine.dispose()
        runtime_config_module.reset_runtime_config(updated_by="issue_0091_teardown")


def test_16_tools_registered_strict_schemas_and_zero_emojis():
    """Verifies all 16 tools are registered alphabetically with extra='forbid' and zero emojis."""
    tools = registry.get_openai_tools()
    names = [t["function"]["name"] for t in tools]
    assert len(names) == 16
    assert names == sorted(names)
    assert len(DEFAULT_TOOL_ARGS_SCHEMAS) == 16

    for tool in tools:
        desc = tool["function"]["description"]
        assert not _EMOJI_RE.search(desc), f"Emoji found in {tool['function']['name']} description"

    with pytest.raises(ToolArgumentError):
        registry.validate_and_repair_args(
            "apply_leave",
            {"leave_type": "年假", "days": 3, "unexpected_extra": "boom"},
        )

    assert TICKET_TYPE_REGISTRY["HR_SERVICE"]["requires_approval"] is False
    assert TICKET_TYPE_REGISTRY["LEAVE_REQUEST"]["requires_approval"] is True
    assert TICKET_TYPE_REGISTRY["ATTENDANCE_CORRECTION"]["requires_approval"] is True
    assert CS_SEVERITY_PRIORITY_MAP == {"CRITICAL": "P1", "MAJOR": "P2", "MINOR": "P3"}
    assert map_cs_severity_to_priority("Critical 核心业务阻塞") == "P1"
    assert map_cs_severity_to_priority("Major VIP客户问题") == "P2"
    assert map_cs_severity_to_priority("Minor 一般咨询") == "P3"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query, expected_days, expected_start",
    [
        ("我要请3天年假", 3.0, None),
        ("明天请年假", 1.0, "明天"),
        ("下周一到周三请年假", 3.0, "下周一"),
    ],
)
async def test_annual_leave_single_turn_to_ticket_confirm_and_db_ticket(
    isolated_kb_tools_env,
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    expected_days: float,
    expected_start: str | None,
):
    """End-to-end: annual leave request -> router -> tool_node (0 DB) -> ticket_confirm -> HR LEAVE_REQUEST Ticket."""
    db, TestingSessionLocal = isolated_kb_tools_env

    routed = await router_node({"messages": [HumanMessage(content=query)]})
    assert routed["intent"] == "tool"
    assert routed["metadata"]["tool_hint"] == "apply_leave"

    tool_out = await tool_node(
        {
            "messages": [HumanMessage(content=query)],
            "user_id": "emp_rd",
            "metadata": {**routed["metadata"], "display_name": "李娜", "department": "研发部"},
        }
    )
    assert tool_out["current_step"] == "escalated_to_ticket_confirm"
    assert tool_out["metadata"]["tool_executed"] is False
    assert tool_out["metadata"]["extracted_tool_args"]["days"] == expected_days
    if expected_start:
        assert tool_out["metadata"]["extracted_tool_args"]["start_date"] == expected_start
    else:
        assert "start_date" not in tool_out["metadata"]["extracted_tool_args"]

    draft = tool_out["ticket_drafts"][0]
    assert draft["department"] == "HR"
    assert draft["ticket_type"] == "LEAVE_REQUEST"
    assert draft["requires_approval"] is True
    assert draft["source_tool"] == "apply_leave"
    assert db.query(Ticket).count() == 0

    monkeypatch.setattr(approval_node_module, "interrupt", lambda payload: {"action": "confirm"})
    confirm_out = await approval_node_module.ticket_confirm_node(
        {
            "messages": [HumanMessage(content=query)],
            "user_id": "emp_rd",
            "ticket_drafts": tool_out["ticket_drafts"],
            "metadata": tool_out["metadata"],
        }
    )
    assert confirm_out["current_step"] == "ticket_confirm_completed"
    assert confirm_out["messages"][0].name == "apply_leave"

    with TestingSessionLocal() as verify_db:
        tickets = verify_db.query(Ticket).all()
        assert len(tickets) == 1
        t = tickets[0]
        assert t.department == "HR"
        assert t.ticket_type == "LEAVE_REQUEST"
        assert t.requires_approval is True
        assert t.status == "PENDING_APPROVAL"
        assert t.applicant_username == "emp_rd"


@pytest.mark.asyncio
async def test_annual_leave_multi_turn_clarification_flow(
    isolated_kb_tools_env,
    monkeypatch: pytest.MonkeyPatch,
):
    """Bare '我想请年假' clarifies cleanly; Turn 2 '下周一请2天' proceeds to ticket_confirm_node."""
    _, TestingSessionLocal = isolated_kb_tools_env

    q1 = "我想请年假"
    r1 = await router_node({"messages": [HumanMessage(content=q1)]})
    assert r1["intent"] == "tool"
    assert r1["metadata"]["tool_hint"] == "apply_leave"

    t1 = await tool_node(
        {"messages": [HumanMessage(content=q1)], "user_id": "emp_rd", "metadata": r1["metadata"]}
    )
    assert t1["current_step"] == "slot_clarification_needed"
    assert t1["metadata"]["pending_slot_tool"] == "apply_leave"
    clar_msg = t1["metadata"]["slot_clarification_question"]
    assert not _EMOJI_RE.search(clar_msg)

    q2 = "下周一请2天"
    msgs2 = [HumanMessage(content=q1), AIMessage(content=clar_msg), HumanMessage(content=q2)]
    r2 = await router_node({"messages": msgs2, "metadata": t1["metadata"]})
    assert r2["intent"] == "tool"
    assert r2["metadata"]["tool_hint"] == "apply_leave"
    assert r2["metadata"]["routing_method"] == "slot_clarification_resume"

    t2 = await tool_node({"messages": msgs2, "user_id": "emp_rd", "metadata": r2["metadata"]})
    assert t2["current_step"] == "escalated_to_ticket_confirm"
    assert t2["ticket_drafts"][0]["ticket_type"] == "LEAVE_REQUEST"

    monkeypatch.setattr(approval_node_module, "interrupt", lambda payload: {"action": "confirm"})
    await approval_node_module.ticket_confirm_node(
        {
            "messages": msgs2,
            "user_id": "emp_rd",
            "ticket_drafts": t2["ticket_drafts"],
            "metadata": t2["metadata"],
        }
    )
    with TestingSessionLocal() as verify_db:
        saved = verify_db.query(Ticket).first()
        assert saved is not None
        assert saved.ticket_type == "LEAVE_REQUEST"
        assert saved.status == "PENDING_APPROVAL"


@pytest.mark.asyncio
async def test_leave_policy_variants_and_attendance_and_hr_workflows():
    """Tests seniority tiers, sick/personal leave proof & chains, attendance limits & HR workflows."""
    res_lt1 = await registry.execute_tool("apply_leave", {"leave_type": "年假", "days": 2, "seniority_years": 0.5})
    assert res_lt1["ticket_type"] == "LEAVE_REQUEST"
    assert res_lt1["approval_chain"] == "直属主管"
    assert any("5 天" in n and "3 个工作日" in n for n in res_lt1["policy_notes"])

    res_5_10 = await registry.execute_tool("apply_leave", {"leave_type": "年假", "days": 4, "seniority_years": 7})
    assert "部门经理" in res_5_10["approval_chain"]
    assert any("10 天" in n and "5 个工作日" in n for n in res_5_10["policy_notes"])

    res_ge10 = await registry.execute_tool("apply_leave", {"leave_type": "年假", "days": 6, "seniority_years": 12})
    assert "HRD" in res_ge10["approval_chain"]
    assert any("15 天" in n and "7 个工作日" in n for n in res_ge10["policy_notes"])

    res_pers = await registry.execute_tool("apply_leave", {"leave_type": "事假", "days": 5, "reason": "家事"})
    assert "部门VP" in res_pers["approval_chain"] and "HR负责人" in res_pers["approval_chain"]

    res_sick = await registry.execute_tool("apply_leave", {"leave_type": "病假", "days": 2})
    assert any("二级及以上公立医院" in n and "2 个工作日" in n for n in res_sick["policy_notes"])

    att = await registry.execute_tool(
        "apply_attendance_correction",
        {"correction_date": "2026-12-15", "clock_type": "上班打卡", "reason": "地铁故障迟到", "monthly_count": 4},
    )
    assert att["ticket_type"] == "ATTENDANCE_CORRECTION"
    assert att["requires_approval"] is True
    assert any("超过每月 3 次上限" in n for n in att["policy_notes"])

    for wf in ("leave_cashout", "pip_plan", "promotion_application", "benefit_request"):
        wf_res = await registry.execute_tool(
            "apply_hr_workflow",
            {"workflow_type": wf, "details": f"测试 {wf} 申报详情"},
        )
        assert wf_res["department"] == "HR"
        assert wf_res["ticket_type"] == "HR_SERVICE"
        assert wf_res["requires_approval"] is True


@pytest.mark.asyncio
async def test_it_asset_and_finance_special_policy_enforcement(isolated_kb_tools_env):
    """Verifies IT-02/03 14d cap + DoD wipe and FIN-02/03/04 ratios & >60d hard rejection."""
    db, _ = isolated_kb_tools_env

    # IT-03 borrow <=14d passes; >14d rejected with 0 DB writes
    it_ok = await registry.execute_tool(
        "request_it_asset",
        {"operation": "borrow", "asset_name": "测试机", "reason": "兼容测试", "duration_days": 7},
    )
    assert it_ok["status"] == "SUCCESS"
    assert it_ok["ticket_type"] == "ASSET_LOAN"
    assert any("200 元" in n and "1 天" in n for n in it_ok["policy_notes"])

    it_rej = await registry.execute_tool(
        "request_it_asset",
        {"operation": "borrow", "asset_name": "测试机", "reason": "长期占用", "duration_days": 20},
    )
    assert it_rej["rejected"] is True
    assert it_rej["policy_violation"] == "BORROW_DURATION_EXCEEDED"

    it_ret = await registry.execute_tool(
        "request_it_asset",
        {"operation": "return", "asset_name": "备用机", "reason": "借期结束归还"},
    )
    assert any("DoD 5220.22-M" in n for n in it_ret["policy_notes"])

    # FIN-03 hospitality per-capita & host ratio check
    hosp = await registry.execute_tool(
        "apply_finance_special_request",
        {
            "request_type": "hospitality_pre_approval",
            "amount": 3200.0,
            "reason": "重点客户商务宴请",
            "city_tier": "二类",
            "client_count": 4,
            "host_count": 4,
        },
    )
    assert hosp["department"] == "FINANCE"
    assert hosp["within_standard"] is False
    assert hosp["max_hosts_allowed"] == 3
    assert any("陪餐比例预警" in a for a in hosp["compliance_alerts"])

    # FIN-04 overdue 45d passes with VP+CFO; >60d hard rejected with 0 DB writes & 0 ticket draft
    od_45 = await registry.execute_tool(
        "apply_finance_special_request",
        {"request_type": "overdue_reimbursement", "amount": 900.0, "reason": "项目封闭延迟", "overdue_days": 45},
    )
    assert od_45["status"] == "SUCCESS"
    assert "财务总监双签" in od_45["approval_chain"]

    before_cnt = db.query(Ticket).count()
    od_70_node = await tool_node(
        {
            "messages": [HumanMessage(content="申请超期70天报销，金额500元，因出差遗漏")],
            "metadata": {"tool_hint": "apply_finance_special_request"},
        }
    )
    assert od_70_node["current_step"] == "tool_executed"
    assert od_70_node["metadata"].get("escalate_to_ticket_confirm") is None
    assert od_70_node["metadata"].get("policy_rejected") is True
    payload_70 = json.loads(od_70_node["messages"][0].content)
    assert payload_70["rejected"] is True
    assert "60 天" in payload_70["message"]
    assert "工单" not in payload_70["message"]
    assert db.query(Ticket).count() == before_cnt


@pytest.mark.asyncio
async def test_procurement_security_cs_refund_and_enhanced_existing_tools():
    """Tests PROC-02~07, SEC-01~03, IT-07, CS-02 refund tiers & enhanced existing tools."""
    # Procurement service cross-dept routing
    match_res = await registry.execute_tool(
        "submit_procurement_service",
        {"service_type": "three_way_matching", "subject": "PO-2026-01 付款", "details": "三单核验完成申请付款"},
    )
    assert match_res["department"] == "FINANCE"
    assert match_res["ticket_type"] == "FINANCE_REQUEST"

    int_res = await registry.execute_tool(
        "submit_procurement_service",
        {"service_type": "integrity_report", "subject": "围标线索", "details": "发现供应商关联围标"},
    )
    assert int_res["department"] == "SECURITY"
    assert int_res["ticket_type"] == "SECURITY_REVIEW"
    assert int_res["priority"] == "P1"

    # Security compliance classification & P1 incidents
    sec_top = await registry.execute_tool(
        "submit_security_compliance",
        {
            "compliance_type": "data_export_access",
            "target_asset": "核心财务库",
            "details": "审计导出核查",
            "classification_level": "绝密",
        },
    )
    assert sec_top["priority"] == "P1"
    assert "CEO" in sec_top["approval_chain"] and "MFA" in sec_top["approval_chain"]

    sec_ai = await registry.execute_tool(
        "submit_security_compliance",
        {"compliance_type": "external_ai_review", "target_asset": "公有云大模型", "details": "客服摘要评估"},
    )
    assert any("脱敏" in n for n in sec_ai["policy_notes"])

    sec_oss = await registry.execute_tool(
        "submit_security_compliance",
        {"compliance_type": "opensource_license_review", "target_asset": "libfoo-gpl", "details": "GPL 协议审查"},
    )
    assert any("GPL" in n for n in sec_oss["policy_notes"])

    # CS-02 refund tiers
    r_l1 = await registry.execute_tool(
        "apply_customer_refund",
        {"customer_name": "星辰科技", "amount": 300.0, "reason": "多扣款退回"},
    )
    assert r_l1["refund_tier"] == "L1_DIRECT"
    assert r_l1["requires_approval"] is False

    r_l2 = await registry.execute_tool(
        "apply_customer_refund",
        {"customer_name": "星辰科技", "amount": 3000.0, "reason": "交付延期补偿"},
    )
    assert r_l2["refund_tier"] == "L2_CS_SUPERVISOR"
    assert r_l2["requires_approval"] is True

    r_l3 = await registry.execute_tool(
        "apply_customer_refund",
        {"customer_name": "星辰科技", "amount": 15000.0, "reason": "年度套餐退订"},
    )
    assert r_l3["refund_tier"] == "L3_CS_DIRECTOR"
    assert r_l3["requires_approval"] is True

    r_l4 = await registry.execute_tool(
        "apply_customer_refund",
        {"customer_name": "星辰科技", "amount": 80000.0, "reason": "重大SLA违约赔付"},
    )
    assert r_l4["refund_tier"] == "L4_CEO"
    assert r_l4["requires_approval"] is True
    assert r_l4["priority"] == "P1"

    # Enhanced existing tools
    ztna = await registry.execute_tool(
        "grant_system_permission",
        {"system_name": "ZTNA 零信任网关", "permission_level": "read", "reason": "远程访问内网"},
    )
    assert ztna["is_ztna"] is True
    assert any("12 小时" in n for n in ztna["policy_notes"])

    reimb = await registry.execute_tool(
        "submit_reimbursement",
        {"category": "差旅住宿费", "amount": 550.0, "reason": "北京出差", "city_tier": "一类"},
    )
    assert reimb["city_tier"] == "一类"
    assert any("600 元" in n for n in reimb["policy_notes"])

    po = await registry.execute_tool(
        "create_purchase",
        {"item_name": "显示器", "quantity": 4, "unit_price": 3000.0, "department": "研发部"},
    )
    assert "2 家" in po["quote_requirement"]


@pytest.mark.asyncio
async def test_offline_react_model_routes_leave_action_vs_policy():
    """Verifies LocalEnterpriseChatModel bound ReAct picks apply_leave for leave requests and KB for policy Q&A."""
    bound = LocalEnterpriseChatModel().bind_tools(registry.get_openai_tools())

    action_msg = await bound.ainvoke([HumanMessage(content="我要请3天年假")])
    assert action_msg.tool_calls
    assert action_msg.tool_calls[0]["name"] == "apply_leave"
    assert action_msg.tool_calls[0]["args"]["days"] == 3.0

    policy_msg = await bound.ainvoke([HumanMessage(content="年假有几天？")])
    assert policy_msg.tool_calls
    assert policy_msg.tool_calls[0]["name"] == "search_knowledge_base"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query, expected_intent, expected_tool_hint",
    [
        # 2 Policy Q&A false positives fixed -> retrieve (tool_hint=None)
        ("域账号密码复杂度要求", "retrieve", None),
        ("补打卡每月最多几次", "retrieve", None),
        # 2 Live+Offline action misses fixed -> Tier 1B deterministic tool routing
        ("新员工入职配发电脑", "tool", "request_it_asset"),
        ("导出绝密客户数据审批", "tool", "submit_security_compliance"),
        # 5 Offline action edge cases fixed -> Tier 1B deterministic tool routing
        ("申请安装商业软件", "tool", "create_ticket"),
        ("报销差旅费600元", "tool", "submit_reimbursement"),
        ("到货开箱验收", "tool", "submit_procurement_service"),
        ("举报采购回扣", "tool", "submit_procurement_service"),
        ("客户要求退款3000元", "tool", "apply_customer_refund"),
    ],
)
async def test_fix_cycle_1_9_routing_edge_cases_offline_and_live_guarded(
    isolated_kb_tools_env,
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    expected_intent: str,
    expected_tool_hint: str | None,
):
    """Verifies all 9 Fix Cycle 1 edge cases in BOTH offline mode and live-guarded Tier 1B mode."""
    router_module = importlib.import_module("backend.graph.nodes.router_node")

    # 1. Offline mode (ROUTER_LLM_ENABLED=False)
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", False)
    res_off = await router_node({"messages": [HumanMessage(content=query)]})
    assert res_off["intent"] == expected_intent, (query, res_off)
    assert res_off["metadata"].get("tool_hint") == expected_tool_hint, (query, res_off)
    assert res_off["metadata"]["routing_method"] == "deterministic_guard", (query, res_off)

    # 2. Live mode (ROUTER_LLM_ENABLED=True): Tier 1B must resolve deterministically before Tier 2 LLM
    async def _fail_if_llm_called(*args, **kwargs):
        raise AssertionError(f"Tier 2 LLM should not override Tier 1B deterministic route for {query!r}")

    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", True)
    monkeypatch.setattr(router_module, "_invoke_router_llm", _fail_if_llm_called)
    res_live = await router_node({"messages": [HumanMessage(content=query)]})
    assert res_live["intent"] == expected_intent, (query, res_live)
    assert res_live["metadata"].get("tool_hint") == expected_tool_hint, (query, res_live)
    assert res_live["metadata"]["routing_method"] == "deterministic_guard", (query, res_live)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "policy_query",
    [
        "年假有几天？",
        "病假怎么扣工资",
        "补打卡每月最多几次",
        "域账号密码复杂度要求",
        "新员工入职电脑配发标准是什么",
        "入职配什么电脑",
        "商务招待标准是什么",
        "出差住宿标准是多少",
        "报销超过60天怎么办",
        "绝密数据导出需要谁审批",
        "绝密数据谁能审批",
        "超标住宿由谁审批",
        "客户退款权限怎么分级",
        "P1故障响应SLA是多久",
    ],
)
async def test_12_policy_qa_negative_controls_route_to_retrieve(
    isolated_kb_tools_env,
    policy_query: str,
):
    """All KB policy inquiries (12+ negative controls) MUST route to retrieve with tool_hint=None."""
    res = await router_node({"messages": [HumanMessage(content=policy_query)]})
    assert res["intent"] == "retrieve", (policy_query, res)
    assert res["metadata"].get("tool_hint") is None, (policy_query, res)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "action_query, expected_intent, expected_tool_hint",
    [
        # HR-01 ~ HR-09 + HR_SERVICE
        ("昨天忘打卡帮我补卡", "tool", "apply_attendance_correction"),
        ("我要请3天年假", "tool", "apply_leave"),
        ("申请未休年假折薪", "tool", "apply_hr_workflow"),
        ("明天请病假休息一天", "tool", "apply_leave"),
        ("申请下周一到周三事假", "tool", "apply_leave"),
        ("我想请5天婚假", "tool", "apply_leave"),
        ("提交员工PIP绩效改进备案", "tool", "apply_hr_workflow"),
        ("申报P7职级晋升答辩", "tool", "apply_hr_workflow"),
        ("申请年度员工体检预约", "tool", "apply_hr_workflow"),
        ("帮我开具在职证明", "tool", "create_ticket"),
        # IT-01 ~ IT-07
        ("工位网络断网了，帮我提交报修工单", "tool", "create_ticket"),
        ("新员工入职配发电脑", "tool", "request_it_asset"),
        ("申请笔记本电脑到期换新", "tool", "request_it_asset"),
        ("借一台测试机用5天", "tool", "request_it_asset"),
        ("归还借用的备用机", "tool", "request_it_asset"),
        ("重置域账号密码", "tool", "create_ticket"),
        ("申请开通ZTNA零信任访问权限", "tool", "grant_system_permission"),
        ("申请安装商业软件", "tool", "create_ticket"),
        ("提交公有云外部AI脱敏评估", "tool", "submit_security_compliance"),
        # FIN-01 ~ FIN-04
        ("报销差旅费600元", "tool", "submit_reimbursement"),
        ("申请北京超标住宿特批，超标准25%", "tool", "apply_finance_special_request"),
        ("申请客户商务招待事前审批，预计2000元", "tool", "apply_finance_special_request"),
        ("申请超期45天报销特批，金额900元", "tool", "apply_finance_special_request"),
        # PROC-01 ~ PROC-07
        ("采购3000元显示器", "tool", "create_purchase"),
        ("采购15000元服务器", "approval", None),
        ("提交新供应商准入审核", "tool", "submit_procurement_service"),
        ("提交非标合同法务审查", "tool", "submit_procurement_service"),
        ("到货开箱验收", "tool", "submit_procurement_service"),
        ("申请采购三单匹配财务划款", "tool", "submit_procurement_service"),
        ("提交紧急采购24小时补签", "tool", "submit_procurement_service"),
        ("举报采购回扣", "tool", "submit_procurement_service"),
        # SEC-01 ~ SEC-03 & CS-01 ~ CS-02
        ("导出绝密客户数据审批", "tool", "submit_security_compliance"),
        ("提交开源GPL商用协议审查", "tool", "submit_security_compliance"),
        ("紧急报备代码库密钥泄露", "tool", "submit_security_compliance"),
        ("提交VIP客户售后升级工单", "tool", "create_ticket"),
        ("客户要求退款3000元", "tool", "apply_customer_refund"),
    ],
)
async def test_34_kb_actionable_prompts_offline_routing(
    isolated_kb_tools_env,
    action_query: str,
    expected_intent: str,
    expected_tool_hint: str | None,
):
    """Verifies all 34 KB actionable operations route deterministically in offline mode."""
    res = await router_node({"messages": [HumanMessage(content=action_query)]})
    assert res["intent"] == expected_intent, (action_query, res)
    assert res["metadata"].get("tool_hint") == expected_tool_hint, (action_query, res)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "pending_tool, clar_msg, follow_query, expected_intent, expected_tool_hint",
    [
        (
            "create_purchase",
            "为确保采购申请准确提交并核对审批额度，请补充以下信息：",
            "借一台显示器",
            "tool",
            "request_it_asset",
        ),
        (
            "create_purchase",
            "为确保采购申请准确提交并核对审批额度，请补充以下信息：",
            "我要补卡",
            "tool",
            "apply_attendance_correction",
        ),
        (
            "create_purchase",
            "为确保采购申请准确提交并核对审批额度，请补充以下信息：",
            "算了，我要请3天年假",
            "tool",
            "apply_leave",
        ),
        (
            "apply_leave",
            "请问您计划请假几天或从哪天开始休假？",
            "入职UI设计师会分配吗",
            "retrieve",
            None,
        ),
    ],
)
async def test_kb_actionable_escape_from_clarification_preserves_route_accuracy(
    isolated_kb_tools_env,
    pending_tool: str,
    clar_msg: str,
    follow_query: str,
    expected_intent: str,
    expected_tool_hint: str | None,
):
    """Ensures pending clarifications escape directly to the target KB tool or retrieve route."""
    msgs = [HumanMessage(content="前置发起"), AIMessage(content=clar_msg), HumanMessage(content=follow_query)]
    res = await router_node({"messages": msgs, "metadata": {"pending_slot_tool": pending_tool}})
    assert res["intent"] == expected_intent
    assert res["metadata"].get("tool_hint") == expected_tool_hint
    assert res["metadata"].get("topic_drift_detected") is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query, expected_leave_type, expected_days",
    [
        ("请下周四五年假", "年假", 2.0),
        ("明后两天请病假", "病假", 2.0),
    ],
)
async def test_colloquial_leave_dates_resolve_iso_in_draft_description(
    isolated_kb_tools_env,
    query: str,
    expected_leave_type: str,
    expected_days: float,
):
    """End-to-end colloquial leave queries resolve concrete ISO YYYY-MM-DD dates in slots & ticket draft."""
    from datetime import date
    from backend.tools.date_resolver import is_iso_date, resolve_chinese_date_range

    db, _ = isolated_kb_tools_env
    expected_rng = resolve_chinese_date_range(query, today=date.today())
    assert expected_rng is not None

    routed = await router_node({"messages": [HumanMessage(content=query)]})
    assert routed["intent"] == "tool"
    assert routed["metadata"]["tool_hint"] == "apply_leave"

    tool_out = await tool_node(
        {
            "messages": [HumanMessage(content=query)],
            "user_id": "emp_rd",
            "metadata": {**routed["metadata"], "display_name": "李娜", "department": "研发部"},
        }
    )
    assert tool_out["current_step"] == "escalated_to_ticket_confirm"
    args = tool_out["metadata"]["extracted_tool_args"]
    assert args["leave_type"] == expected_leave_type
    assert args["days"] == expected_days
    assert is_iso_date(args["start_date"])
    assert is_iso_date(args["end_date"])
    assert args["start_date"] == expected_rng.start_date
    assert args["end_date"] == expected_rng.end_date

    draft = tool_out["ticket_drafts"][0]
    assert draft["department"] == "HR"
    assert draft["ticket_type"] == "LEAVE_REQUEST"
    assert expected_rng.start_date in draft["description"]
    assert expected_rng.end_date in draft["description"]
    assert db.query(Ticket).count() == 0


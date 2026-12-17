"""Real-DB Integration & Unit Tests for De-Mocked Permission & Reimbursement Tools + Orphan Removal."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.db.session as db_session_module
import backend.tools.impl.permission_tools as perm_tools_module
import backend.tools.impl.reimbursement_tools as reimb_tools_module
from backend.core.config import settings
from backend.core.context_window import count_text_tokens, trim_tool_output
from backend.db.session import Base
from backend.graph.nodes.router_node import router_node
from backend.graph.nodes.tool_node import tool_node
from backend.models.approval import Approval
from backend.models.ticket import Ticket
from backend.models.user import User
from backend.tools import registry, slot_extractor
from backend.tools.impl import grant_system_permission, submit_reimbursement
from backend.tools.impl.permission_tools import agrant_system_permission
from backend.tools.impl.reimbursement_tools import asubmit_reimbursement
from backend.tools.slot_extractor import extract_slots_for_tool

PROJECT_ROOT = Path(__file__).resolve().parents[3]
router_module = importlib.import_module("backend.graph.nodes.router_node")


@pytest.fixture
def isolated_sqlite_db(monkeypatch: pytest.MonkeyPatch):
    """Provides an isolated in-memory SQLite SessionLocal with FK enforcement enabled."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fk(dbapi_conn: Any, _conn_record: Any) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(db_session_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(perm_tools_module, "SessionLocal", TestingSessionLocal, raising=False)
    monkeypatch.setattr(reimb_tools_module, "SessionLocal", TestingSessionLocal, raising=False)
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", False)

    db = TestingSessionLocal()
    try:
        db.add(
            User(
                employee_id="EMP-1002",
                name="李娜",
                department="研发部",
                title="资深后端架构师",
                rank="P7",
                email="lina@company.com",
                status="Active",
            )
        )
        db.commit()
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)


# ============================================================================
# 1. Orphan Removal Assertions (swarm_router & subgraphs physically removed)
# ============================================================================


def test_orphan_swarm_and_subgraphs_removed():
    """Verifies legacy mock swarm_router, subgraphs package, and swarm test are deleted."""
    assert not (PROJECT_ROOT / "backend" / "graph" / "swarm_router.py").exists()
    assert not (PROJECT_ROOT / "backend" / "graph" / "subgraphs").exists()
    assert not (PROJECT_ROOT / "backend" / "tests" / "unit" / "test_swarm_collaboration.py").exists()

    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("backend.graph.swarm_router")
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("backend.graph.subgraphs")


# ============================================================================
# 2. Real-DB Tool Persistence Tests (grant_system_permission & submit_reimbursement)
# ============================================================================


@pytest.mark.asyncio
async def test_grant_system_permission_persists_real_ticket_and_approval(isolated_sqlite_db):
    """Verifies grant_system_permission writes linked Ticket + Approval rows with defensive User lookup."""
    db = isolated_sqlite_db

    res = grant_system_permission(
        system_name="GitLab",
        permission_level="write",
        reason="新项目后端仓库开发提交需要",
        duration_days=45,
        user_id="EMP-1002",
    )
    assert res["status"] == "SUCCESS"
    assert res["ticket_id"].startswith("TICK-")
    assert res["approval_id"].startswith("APP-")
    assert res["ticket_status"] == "PENDING_APPROVAL"
    assert res["approval_status"] == "PENDING"
    assert res["department"] == "IT"
    assert res["permission_level"] == "write"
    assert res["duration_days"] == 45
    assert res["applicant_name"] == "李娜"

    ticket = db.query(Ticket).filter(Ticket.ticket_id == res["ticket_id"]).first()
    approval = db.query(Approval).filter(Approval.approval_id == res["approval_id"]).first()
    assert ticket is not None and approval is not None
    assert ticket.status == "PENDING_APPROVAL"
    assert ticket.requires_approval is True
    assert ticket.applicant_employee_id == "EMP-1002"
    assert ticket.applicant_name == "李娜"
    assert approval.ticket_id == ticket.ticket_id
    assert approval.status == "PENDING"
    assert approval.purchase_id is None

    # Admin level routes to SECURITY department & SECURITY_REVIEW; unknown user skips FK safely
    admin_res = await agrant_system_permission(
        system_name="AWS 控制台",
        permission_level="管理员",
        reason="生产事故紧急排查",
        duration_days=7,
        user_id="external_guest_99",
    )
    assert admin_res["status"] == "SUCCESS"
    assert admin_res["department"] == "SECURITY"
    assert admin_res["permission_level"] == "admin"
    sec_ticket = db.query(Ticket).filter(Ticket.ticket_id == admin_res["ticket_id"]).first()
    assert sec_ticket is not None
    assert sec_ticket.ticket_type == "SECURITY_REVIEW"
    assert sec_ticket.applicant_employee_id is None
    assert sec_ticket.applicant_username == "external_guest_99"

    with pytest.raises(ValueError):
        grant_system_permission(system_name="VPN", permission_level="super_root", reason="test")
    with pytest.raises(ValueError):
        grant_system_permission(system_name="VPN", permission_level="read", reason="test", duration_days=0)


@pytest.mark.asyncio
async def test_submit_reimbursement_persists_real_ticket_and_approval(isolated_sqlite_db):
    """Verifies submit_reimbursement writes linked Finance Ticket + Approval rows without fabricating amounts."""
    db = isolated_sqlite_db

    res = await asubmit_reimbursement(
        category="差旅交通费",
        amount=680.5,
        reason="拜访上海客户往返打车",
        expense_date="2026-12-01",
        receipt_no="INV-20261201",
        user_id="EMP-1002",
    )
    assert res["status"] == "SUCCESS"
    assert res["ticket_id"].startswith("TICK-")
    assert res["approval_id"].startswith("APP-")
    assert res["department"] == "FINANCE"
    assert res["ticket_type"] == "FINANCE_REQUEST"
    assert res["amount"] == pytest.approx(680.5)
    assert res["high_value_review"] is False

    ticket = db.query(Ticket).filter(Ticket.ticket_id == res["ticket_id"]).first()
    approval = db.query(Approval).filter(Approval.approval_id == res["approval_id"]).first()
    assert ticket is not None and approval is not None
    assert ticket.department == "FINANCE"
    assert ticket.status == "PENDING_APPROVAL"
    assert "INV-20261201" in ticket.description
    assert "2026-12-01" in ticket.description
    assert approval.ticket_id == ticket.ticket_id
    assert approval.total_price == pytest.approx(680.5)
    assert approval.unit_price == pytest.approx(680.5)
    assert approval.status == "PENDING"

    # High-value (>5000 RMB) flags high_value_review and P2 priority
    big_res = submit_reimbursement(
        category="差旅住宿费",
        amount=5600.0,
        reason="长差团队住宿结算",
        user_id="EMP-1002",
    )
    assert big_res["high_value_review"] is True
    big_ticket = db.query(Ticket).filter(Ticket.ticket_id == big_res["ticket_id"]).first()
    assert big_ticket is not None and big_ticket.priority == "P2"

    # Strategy 5.2A: reject invalid / non-positive amounts
    with pytest.raises(ValueError):
        submit_reimbursement(category="差旅交通费", amount=0.0, reason="无效金额")
    with pytest.raises(ValueError):
        submit_reimbursement(category="差旅交通费", amount=-50.0, reason="负数金额")


# ============================================================================
# 3. Router + Slot Extraction + ToolNode End-to-End & Routing Preservation
# ============================================================================


@pytest.mark.asyncio
async def test_permission_and_reimbursement_e2e_routing_and_clarification(isolated_sqlite_db):
    """Tests single-turn, missing-slot clarification (0 DB writes), multi-turn completion & auth injection."""
    db = isolated_sqlite_db

    # 3A. Missing permission slots -> zero DB writes, polite clarification -> Turn 2 completes
    q_perm_1 = "我想申请系统权限"
    r1 = await router_node({"messages": [HumanMessage(content=q_perm_1)], "metadata": {}})
    assert r1["intent"] == "tool"
    assert r1["metadata"]["tool_hint"] == "grant_system_permission"

    t1 = await tool_node({"messages": [HumanMessage(content=q_perm_1)], "user_id": "EMP-1002", "metadata": r1["metadata"]})
    assert t1["current_step"] == "slot_clarification_needed"
    assert db.query(Ticket).count() == 0
    assert db.query(Approval).count() == 0

    turn2_perm = [
        HumanMessage(content=q_perm_1),
        AIMessage(content=t1["metadata"]["slot_clarification_question"]),
        HumanMessage(content="VPN 只读权限，出差远程办公"),
    ]
    r2 = await router_node({"messages": turn2_perm, "metadata": {}})
    assert r2["intent"] == "tool"
    assert r2["metadata"]["tool_hint"] == "grant_system_permission"
    t2 = await tool_node({"messages": turn2_perm, "user_id": "EMP-1002", "metadata": r2["metadata"]})
    assert t2["current_step"] == "tool_executed"
    payload_perm = json.loads(t2["messages"][0].content)
    assert payload_perm["system_name"] == "VPN"
    assert payload_perm["permission_level"] == "read"
    assert db.query(Ticket).count() == 1
    assert db.query(Approval).count() == 1

    # 3B. Missing reimbursement amount -> zero DB writes (Strategy 5.2A) -> Turn 2 completes
    q_reimb_1 = "我要报销差旅交通费"
    rr1 = await router_node({"messages": [HumanMessage(content=q_reimb_1)], "metadata": {}})
    assert rr1["intent"] == "tool"
    assert rr1["metadata"]["tool_hint"] == "submit_reimbursement"

    tr1 = await tool_node({"messages": [HumanMessage(content=q_reimb_1)], "user_id": "EMP-1002", "metadata": rr1["metadata"]})
    assert tr1["current_step"] == "slot_clarification_needed"
    assert "报销金额" in tr1["metadata"]["slot_clarification_question"]
    assert db.query(Ticket).count() == 1

    turn2_reimb = [
        HumanMessage(content=q_reimb_1),
        AIMessage(content=tr1["metadata"]["slot_clarification_question"]),
        HumanMessage(content="金额 680 元，拜访上海客户打车，日期 2026-12-01，发票号 INV-20261201"),
    ]
    rr2 = await router_node({"messages": turn2_reimb, "metadata": {}})
    assert rr2["intent"] == "tool"
    assert rr2["metadata"]["tool_hint"] == "submit_reimbursement"
    tr2 = await tool_node({"messages": turn2_reimb, "user_id": "EMP-1002", "metadata": rr2["metadata"]})
    assert tr2["current_step"] == "tool_executed"
    payload_reimb = json.loads(tr2["messages"][0].content)
    assert payload_reimb["amount"] == pytest.approx(680.0)
    assert payload_reimb["expense_date"] == "2026-12-01"
    assert payload_reimb["receipt_no"] == "INV-20261201"
    assert db.query(Ticket).count() == 2
    assert db.query(Approval).count() == 2

    # 3C. Explicit tool_calls path enforces state['user_id'] over LLM-supplied user_id
    spoofed_call = AIMessage(
        content="",
        tool_calls=[
            {
                "id": "call_perm_rbac",
                "name": "grant_system_permission",
                "args": {
                    "system_name": "Jenkins",
                    "permission_level": "write",
                    "reason": "CI 发布验证",
                    "user_id": "spoofed_admin",
                },
            }
        ],
    )
    rbac_out = await tool_node({"messages": [spoofed_call], "user_id": "EMP-1002", "metadata": {}})
    rbac_payload = json.loads(rbac_out["messages"][0].content)
    assert rbac_payload["applicant_name"] == "李娜"
    assert rbac_payload["applicant_username"] == "EMP-1002"


@pytest.mark.asyncio
async def test_reimbursement_blocks_llm_fabricated_amount(monkeypatch: pytest.MonkeyPatch):
    """Strategy 5.2A: LLM cannot fabricate reimbursement amount when omitted by user."""
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True)
    q = "帮我提交差旅交通费报销，去机场打车"
    with patch.object(
        slot_extractor,
        "_invoke_slot_extractor_llm",
        new=AsyncMock(return_value='{"category":"差旅交通费","amount":500.0,"reason":"去机场打车"}'),
    ):
        res = await extract_slots_for_tool("submit_reimbursement", q, [HumanMessage(content=q)])
    assert res.is_complete is False
    assert "amount" in res.missing_slots
    assert "amount" not in res.slots


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query, expected_intent, expected_tool_hint",
    [
        ("我要申请超标住宿报销特批，昨晚客户接待酒店超出标准200元", "tool", "apply_finance_special_request"),
        ("申请报销特批", "tool", "create_ticket"),
        ("请帮我提交一个安全合规工单：申请导出测试环境客户脱敏数据", "tool", "create_ticket"),
        ("出差住宿报销标准和发票规定是什么？", "retrieve", None),
        ("出差住宿怎么报销？", "retrieve", None),
        ("如何申请VPN权限？", "retrieve", None),
        ("超标住宿怎么批？", "retrieve", None),
    ],
)
async def test_routing_preserves_special_tickets_and_policy_retrieve(
    query: str,
    expected_intent: str,
    expected_tool_hint: str | None,
    monkeypatch: pytest.MonkeyPatch,
):
    """Ensures special approval tickets stay create_ticket and policy questions stay retrieve."""
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", False)
    routed = await router_node({"messages": [HumanMessage(content=query)], "metadata": {}})
    assert routed["intent"] == expected_intent, f"Query '{query}' got {routed}"
    if expected_tool_hint is not None:
        assert routed["metadata"].get("tool_hint") == expected_tool_hint


@pytest.mark.asyncio
async def test_tier2_safety_guard_and_compound_for_new_tools(monkeypatch: pytest.MonkeyPatch):
    """Ensures Tier 2 LLM misfires on policy inquiries degrade to retrieve while compound actions route retrieve+tool."""
    class _FakeLLM:
        def __init__(self, payload: str) -> None:
            self.payload = payload

        async def ainvoke(self, messages: Any, config: Any = None) -> AIMessage:
            return AIMessage(content=self.payload)

    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", True)
    with monkeypatch.context() as mp:
        mp.setattr(
            router_module,
            "get_router_llm",
            lambda timeout_sec=2.5: _FakeLLM(
                '{"intent":"tool","secondary_intent":null,"tool_hint":"submit_reimbursement","confidence":0.95,"reason":"misfire"}'
            ),
        )
        guarded_reimb = await router_node({"messages": [HumanMessage(content="出差住宿怎么报销？")]})
        assert guarded_reimb["intent"] == "retrieve"

        mp.setattr(
            router_module,
            "get_router_llm",
            lambda timeout_sec=2.5: _FakeLLM(
                '{"intent":"tool","secondary_intent":null,"tool_hint":"grant_system_permission","confidence":0.95,"reason":"misfire"}'
            ),
        )
        guarded_perm = await router_node({"messages": [HumanMessage(content="如何申请VPN权限？")]})
        assert guarded_perm["intent"] == "retrieve"

    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", False)
    comp_reimb = await router_node(
        {"messages": [HumanMessage(content="先查一下差旅报销标准，再帮我提交 680 元交通费报销")]}
    )
    assert comp_reimb["intent"] == "retrieve"
    assert comp_reimb["secondary_intent"] == "tool"
    assert comp_reimb["metadata"].get("tool_hint") == "submit_reimbursement"

    comp_perm = await router_node(
        {"messages": [HumanMessage(content="先核对信息安全规定，然后帮我申请 GitLab 只读权限")]}
    )
    assert comp_perm["intent"] == "retrieve"
    assert comp_perm["secondary_intent"] == "tool"
    assert comp_perm["metadata"].get("tool_hint") == "grant_system_permission"


def test_context_window_preserves_new_tool_essential_keys():
    """Verifies trim_tool_output keeps approval_id, ticket_id, system_name, permission_level, amount, category."""
    extra_fields = {f"verbose_note_{i}": "冗余审计明细日志内容说明文本" * 8 for i in range(10)}
    perm_payload = json.dumps(
        {
            "status": "SUCCESS",
            "ticket_id": "TICK-20261206-AA11BB",
            "approval_id": "APP-20261206-AA11BB",
            "approval_status": "PENDING",
            "system_name": "GitLab",
            "permission_level": "write",
            **extra_fields,
        },
        ensure_ascii=False,
    )
    trimmed_perm = json.loads(trim_tool_output(perm_payload, max_tokens=160, tool_name="grant_system_permission"))
    assert count_text_tokens(json.dumps(trimmed_perm, ensure_ascii=False)) <= 160
    assert "verbose_note_0" not in trimmed_perm
    for k in ("ticket_id", "approval_id", "system_name", "permission_level"):
        assert k in trimmed_perm

    reimb_payload = json.dumps(
        {
            "status": "SUCCESS",
            "ticket_id": "TICK-20261206-CC22DD",
            "approval_id": "APP-20261206-CC22DD",
            "approval_status": "PENDING",
            "category": "差旅交通费",
            "amount": 680.0,
            **extra_fields,
        },
        ensure_ascii=False,
    )
    trimmed_reimb = json.loads(trim_tool_output(reimb_payload, max_tokens=160, tool_name="submit_reimbursement"))
    assert count_text_tokens(json.dumps(trimmed_reimb, ensure_ascii=False)) <= 160
    assert "verbose_note_0" not in trimmed_reimb
    for k in ("ticket_id", "approval_id", "category", "amount"):
        assert k in trimmed_reimb
    assert len(registry.get_openai_tools()) == 16
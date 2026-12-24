"""Characterization & Policy Engine Tests for Issue-0104 (Tool Risk Policy)."""

from __future__ import annotations

import importlib
import json
from typing import Any, Dict

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.adapters.mock_impl as mock_impl_module
import backend.db.session as db_session_module
import backend.tools.impl.permission_tools as permission_tools_module
import backend.tools.impl.purchase_tools as purchase_tools_module
import backend.tools.impl.reimbursement_tools as reimbursement_tools_module
from backend.db.session import Base
from backend.models.approval import Approval
from backend.models.ticket import Ticket
from backend.tools.slot_extractor import SlotExtractionResult

tool_node_module = importlib.import_module("backend.graph.nodes.tool_node")


@pytest.fixture(autouse=True)
def isolated_policy_db(monkeypatch: pytest.MonkeyPatch):
    """Provides isolated in-memory SQLite DB and mocks external polisher LLM calls."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    monkeypatch.setattr(db_session_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(mock_impl_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(purchase_tools_module, "SessionLocal", TestingSessionLocal, raising=False)
    monkeypatch.setattr(permission_tools_module, "SessionLocal", TestingSessionLocal, raising=False)
    monkeypatch.setattr(reimbursement_tools_module, "SessionLocal", TestingSessionLocal, raising=False)

    async def _passthrough_polisher(built: Dict[str, Any], **_: Any) -> Dict[str, Any]:
        return built

    monkeypatch.setattr(tool_node_module, "apolish_domain_draft", _passthrough_polisher)

    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def _patch_slot_extraction(monkeypatch: pytest.MonkeyPatch, slots: Dict[str, Any]) -> None:
    async def _fake_extract(tool_name: str, **_: Any) -> SlotExtractionResult:
        return SlotExtractionResult(
            tool_name=tool_name,
            slots=dict(slots),
            missing_slots=[],
            clarification_question="",
            extraction_method="test_stub",
        )

    monkeypatch.setattr(tool_node_module, "extract_slots_for_tool", _fake_extract)


def _ai_call(tool_name: str, args: Dict[str, Any], call_id: str = "call_1") -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": tool_name, "args": args, "id": call_id, "type": "tool_call"}],
    )


_TICKET_DRAFT_CASES = [
    (
        "create_ticket",
        {"title": "Wi-Fi 断线报修", "description": "三楼会议室无法连接企业Wi-Fi", "priority": "P2", "department": "IT"},
    ),
    (
        "apply_leave",
        {"leave_type": "年假", "days": 2, "start_date": "2026-05-10", "reason": "家庭事务"},
    ),
    (
        "apply_attendance_correction",
        {"correction_date": "2026-05-08", "clock_type": "上班打卡", "reason": "早高峰地铁延误忘打卡"},
    ),
    (
        "apply_hr_workflow",
        {"workflow_type": "benefit_request", "details": "预约年度健康体检"},
    ),
    (
        "request_it_asset",
        {"operation": "borrow", "asset_name": "MacBook Pro 测试机", "reason": "联调演示", "duration_days": 5},
    ),
    (
        "apply_finance_special_request",
        {
            "request_type": "hospitality_pre_approval",
            "amount": 1200.0,
            "reason": "重点客户季度复盘商务招待",
            "city_tier": "一类",
            "client_count": 3,
            "host_count": 2,
        },
    ),
    (
        "submit_procurement_service",
        {"service_type": "supplier_vetting", "subject": "新云服务供应商准入", "details": "需资质评审"},
    ),
    (
        "submit_security_compliance",
        {"compliance_type": "opensource_license_review", "target_asset": "faiss-cpu", "details": "商用协议审查"},
    ),
    (
        "apply_customer_refund",
        {"customer_name": "星辰科技有限公司", "amount": 500.0, "reason": "服务中断退款补偿", "compensation_type": "退款"},
    ),
]


# ==============================================================================
# FROZEN CHARACTERIZATION TESTS (Written BEFORE tool_node migration in CP2)
# ==============================================================================


@pytest.mark.asyncio
async def test_char_purchase_boundary_5000_exact_executes_path1() -> None:
    state = {
        "messages": [
            _ai_call(
                "create_purchase",
                {"item_name": "机械键盘", "quantity": 2, "unit_price": 2500.0, "department": "研发部", "reason": "办公外设"},
            )
        ],
        "user_id": "emp_chen",
        "metadata": {"department": "研发部"},
    }
    out = await tool_node_module.tool_node(state)
    assert out["current_step"] == "tool_executed"
    assert not out["metadata"].get("escalate_to_approval")
    assert out["metadata"]["tool_executed"] is True
    payload = json.loads(out["messages"][0].content)
    assert payload.get("status") == "SUCCESS" or "purchase_id" in payload


@pytest.mark.asyncio
async def test_char_purchase_boundary_5000_01_escalates_path1() -> None:
    state = {
        "messages": [
            _ai_call(
                "create_purchase",
                {"item_name": "工作站显卡", "quantity": 1, "unit_price": 5000.01, "department": "研发部", "reason": "推理测试"},
            )
        ],
        "user_id": "emp_chen",
        "metadata": {"department": "研发部"},
    }
    out = await tool_node_module.tool_node(state)
    assert out["current_step"] == "escalated_to_approval"
    assert out["metadata"]["escalate_to_approval"] is True
    assert out["metadata"]["purchase_args"]["unit_price"] == 5000.01
    payload = json.loads(out["messages"][0].content)
    assert payload["status"] == "ESCALATED_TO_APPROVAL"
    assert payload["total_price"] == 5000.01
    assert "超过 ￥5,000 阈值，已转入主管审批流。" in payload["message"]


@pytest.mark.asyncio
async def test_char_purchase_boundary_5000_exact_executes_path2(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_slot_extraction(
        monkeypatch,
        {"item_name": "显示器", "quantity": 2, "unit_price": 2500.0, "department": "设计部", "reason": "双屏办公"},
    )
    state = {
        "messages": [HumanMessage(content="申请采购2台显示器，单价2500元")],
        "user_id": "emp_chen",
        "metadata": {"tool_hint": "create_purchase", "department": "设计部"},
    }
    out = await tool_node_module.tool_node(state)
    assert out["current_step"] == "tool_executed"
    assert not out["metadata"].get("escalate_to_approval")
    assert out["metadata"]["tool_executed"] is True


@pytest.mark.asyncio
async def test_char_purchase_boundary_5000_01_escalates_path2(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_slot_extraction(
        monkeypatch,
        {"item_name": "MacBook", "quantity": 1, "unit_price": 5000.01, "department": "研发部", "reason": "开发机"},
    )
    state = {
        "messages": [HumanMessage(content="申请采购1台MacBook，单价5000.01元")],
        "user_id": "emp_chen",
        "metadata": {"tool_hint": "create_purchase", "department": "研发部"},
    }
    out = await tool_node_module.tool_node(state)
    assert out["current_step"] == "escalated_to_approval"
    assert out["metadata"]["escalate_to_approval"] is True
    assert out["metadata"]["tool_executed"] is False
    assert out["metadata"]["purchase_args"]["unit_price"] == 5000.01


@pytest.mark.asyncio
@pytest.mark.parametrize("flag_key", ["approval_executed", "approved_purchase"])
async def test_char_purchase_already_approved_skips_escalation_path1(flag_key: str) -> None:
    state = {
        "messages": [
            _ai_call(
                "create_purchase",
                {"item_name": "MacBook Pro 16", "quantity": 1, "unit_price": 22999.0, "department": "研发部", "reason": "已审批采购"},
            )
        ],
        "user_id": "emp_chen",
        "metadata": {flag_key: True, "department": "研发部"},
    }
    out = await tool_node_module.tool_node(state)
    assert out["current_step"] == "tool_executed"
    assert not out["metadata"].get("escalate_to_approval")
    assert out["metadata"]["tool_executed"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name,args", _TICKET_DRAFT_CASES)
async def test_char_nine_ticket_draft_tools_confirm_zero_db_writes_path1(
    isolated_policy_db: Any,
    tool_name: str,
    args: Dict[str, Any],
) -> None:
    state = {
        "messages": [_ai_call(tool_name, dict(args))],
        "user_id": "emp_chen",
        "metadata": {"display_name": "陈宇", "department": "研发部"},
    }
    out = await tool_node_module.tool_node(state)
    assert out["current_step"] == "escalated_to_ticket_confirm"
    assert out["metadata"]["escalate_to_ticket_confirm"] is True
    assert out["metadata"]["tool_executed"] is False
    assert len(out["ticket_drafts"]) == 1
    assert isolated_policy_db.query(Ticket).count() == 0
    assert isolated_policy_db.query(Approval).count() == 0


@pytest.mark.asyncio
async def test_char_ticket_draft_confirm_zero_db_writes_path2(
    isolated_policy_db: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_slot_extraction(
        monkeypatch,
        {"leave_type": "年假", "days": 2, "start_date": "2026-05-12", "reason": "家中办事"},
    )
    state = {
        "messages": [HumanMessage(content="请2天年假")],
        "user_id": "emp_chen",
        "metadata": {"tool_hint": "apply_leave", "display_name": "陈宇", "department": "研发部"},
    }
    out = await tool_node_module.tool_node(state)
    assert out["current_step"] == "escalated_to_ticket_confirm"
    assert out["metadata"]["escalate_to_ticket_confirm"] is True
    assert out["metadata"]["tool_executed"] is False
    assert len(out["ticket_drafts"]) == 1
    assert isolated_policy_db.query(Ticket).count() == 0


@pytest.mark.asyncio
async def test_char_policy_rejection_it_asset_over_14_days(
    isolated_policy_db: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    args = {"operation": "borrow", "asset_name": "测试机", "reason": "长期压测", "duration_days": 15}
    out1 = await tool_node_module.tool_node(
        {"messages": [_ai_call("request_it_asset", args)], "user_id": "emp_chen", "metadata": {}}
    )
    p1 = json.loads(out1["messages"][0].content)
    assert out1["metadata"]["policy_rejected"] is True
    assert p1["status"] == "ERROR" and p1["rejected"] is True
    assert p1["policy_violation"] == "BORROW_DURATION_EXCEEDED"
    assert isolated_policy_db.query(Ticket).count() == 0

    _patch_slot_extraction(monkeypatch, args)
    out2 = await tool_node_module.tool_node(
        {
            "messages": [HumanMessage(content="借用测试机15天")],
            "user_id": "emp_chen",
            "metadata": {"tool_hint": "request_it_asset"},
        }
    )
    p2 = json.loads(out2["messages"][0].content)
    assert out2["metadata"]["policy_rejected"] is True
    assert p2["status"] == "ERROR" and p2["rejected"] is True
    assert p2["policy_violation"] == "BORROW_DURATION_EXCEEDED"
    assert isolated_policy_db.query(Ticket).count() == 0


@pytest.mark.asyncio
async def test_char_policy_rejection_finance_overdue_over_60_days(
    isolated_policy_db: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    args = {
        "request_type": "overdue_reimbursement",
        "amount": 800.0,
        "reason": "去年出差漏报销",
        "overdue_days": 61,
    }
    out1 = await tool_node_module.tool_node(
        {"messages": [_ai_call("apply_finance_special_request", args)], "user_id": "emp_chen", "metadata": {}}
    )
    p1 = json.loads(out1["messages"][0].content)
    assert out1["metadata"]["policy_rejected"] is True
    assert p1["status"] == "ERROR" and p1["rejected"] is True
    assert p1["policy_violation"] == "OVERDUE_OVER_60_DAYS"
    assert isolated_policy_db.query(Ticket).count() == 0

    _patch_slot_extraction(monkeypatch, args)
    out2 = await tool_node_module.tool_node(
        {
            "messages": [HumanMessage(content="超期61天报销800元")],
            "user_id": "emp_chen",
            "metadata": {"tool_hint": "apply_finance_special_request"},
        }
    )
    p2 = json.loads(out2["messages"][0].content)
    assert out2["metadata"]["policy_rejected"] is True
    assert p2["status"] == "ERROR" and p2["rejected"] is True
    assert p2["policy_violation"] == "OVERDUE_OVER_60_DAYS"
    assert isolated_policy_db.query(Ticket).count() == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool_name,args",
    [
        ("send_email", {"to_email": "alice@example.com", "subject": "测试通知", "body": "会议时间调整"}),
        ("grant_system_permission", {"system_name": "ERP", "permission_level": "read", "reason": "查账"}),
        ("submit_reimbursement", {"category": "交通费", "amount": 120.5, "reason": "拜访客户打车"}),
    ],
)
async def test_char_direct_tools_not_intercepted_path1(tool_name: str, args: Dict[str, Any]) -> None:
    state = {
        "messages": [_ai_call(tool_name, dict(args))],
        "user_id": "emp_chen",
        "metadata": {"department": "研发部"},
    }
    out = await tool_node_module.tool_node(state)
    assert out["current_step"] == "tool_executed"
    assert not out["metadata"].get("escalate_to_approval")
    assert not out["metadata"].get("escalate_to_ticket_confirm")
    assert out["metadata"]["tool_executed"] is True


@pytest.mark.asyncio
async def test_char_create_ticket_user_id_overrides_spoofed_applicant_username() -> None:
    state = {
        "messages": [
            _ai_call(
                "create_ticket",
                {
                    "title": "申请工牌补办",
                    "description": "工牌消磁",
                    "priority": "P3",
                    "department": "HR",
                    "applicant_username": "spoofed_admin",
                },
            )
        ],
        "user_id": "emp_real",
        "metadata": {"display_name": "真实员工", "department": "市场部"},
    }
    out = await tool_node_module.tool_node(state)
    assert out["current_step"] == "escalated_to_ticket_confirm"
    assert out["metadata"]["extracted_tool_args"]["applicant_username"] == "emp_real"
    assert out["metadata"]["ticket_applicant"]["applicant_username"] == "emp_real"

# ==============================================================================
# CP2 EXTENDED POLICY, RBAC, REGISTRY & RUNTIME CONFIG TESTS
# ==============================================================================


def test_rbac_has_required_role_matrix() -> None:
    from backend.core.rbac import RoleEnum, UserPayload, has_required_role

    admin_user = UserPayload(username="u_admin", role=RoleEnum.ADMIN)
    emp_user = UserPayload(username="u_emp", role=RoleEnum.EMPLOYEE)

    assert has_required_role(None, ()) is True
    assert has_required_role(emp_user, ()) is True
    assert has_required_role(admin_user, ("admin",)) is True
    assert has_required_role(admin_user, (RoleEnum.ADMIN, RoleEnum.MANAGER)) is True
    assert has_required_role(emp_user, ("admin", "manager")) is False
    assert has_required_role({"role": "manager"}, ("manager",)) is True
    assert has_required_role({"role": RoleEnum.ADMIN}, ("admin",)) is True
    assert has_required_role({"role": "employee"}, ("admin",)) is False
    assert has_required_role("manager", ("manager",)) is True
    assert has_required_role("employee", ("admin",)) is False
    assert has_required_role(None, ("employee",)) is False
    assert has_required_role({"role": ""}, ("employee",)) is False


def test_policy_evaluate_unknown_tool_and_operators() -> None:
    from backend.tools.policy import ApprovalPolicy, evaluate
    from backend.tools.registry import ToolRegistry

    # Unknown tool
    unk = evaluate("does_not_exist_tool", {}, {"role": "admin"})
    assert unk.allow is False
    assert unk.needs_approval is False
    assert unk.needs_confirm is False

    # Isolated ToolRegistry validation & defensive tuple copies
    local_reg = ToolRegistry()
    with pytest.raises(ValueError):
        local_reg.register(lambda: "ok", name="bad_risk", risk_level="super_high")

    roles_list = ["admin", "manager"]
    ex_list = ["示例一", "示例二"]
    local_reg.register(lambda: "ok", name="safe_tool", risk_level="write", required_roles=roles_list, domain="hr", examples=ex_list)
    roles_list.append("employee")
    ex_list.append("被篡改")
    meta = local_reg.get_tool_meta("safe_tool")
    assert meta is not None
    assert meta["required_roles"] == ("admin", "manager")
    assert meta["examples"] == ("示例一", "示例二")
    assert meta["risk_level"] == "write"
    assert meta["domain"] == "hr"
    assert local_reg.get_tool_meta("missing") is None

    # Test operators, route="confirm", role denial, invalid op, NaN using temp registration on global registry
    from backend.tools.registry import registry

    temp_name = "_tmp_policy_test_tool"
    cases = [
        (">", 100.0, 100.0, False),
        (">", 100.0, 100.01, True),
        (">=", 100.0, 100.0, True),
        ("<", 100.0, 99.9, True),
        ("<=", 100.0, 100.0, True),
        ("==", 100.0, 100.0, True),
        ("!=", 100.0, 101.0, True),
    ]
    try:
        for op, threshold, val, expected_hit in cases:
            registry.register(
                lambda amount=0.0: {"status": "SUCCESS", "amount": amount},
                name=temp_name,
                risk_level="write",
                required_roles=("manager", "admin"),
                approval_policy=ApprovalPolicy(field="amount", op=op, threshold=threshold, route="approval"),
            )
            denied = evaluate(temp_name, {"amount": val}, {"role": "employee"})
            assert denied.allow is False

            dec = evaluate(temp_name, {"amount": val}, {"role": "manager"})
            assert dec.allow is True
            assert dec.needs_approval is expected_hit
            assert dec.needs_confirm is False

        # route="confirm"
        registry.register(
            lambda amount=0.0: {"status": "SUCCESS"},
            name=temp_name,
            risk_level="write",
            approval_policy=ApprovalPolicy(field="amount", op=">=", threshold=50.0, route="confirm"),
        )
        conf = evaluate(temp_name, {"amount": 50.0}, {"role": "employee"})
        assert conf.allow is True and conf.needs_confirm is True and conf.needs_approval is False
        skipped = evaluate(temp_name, {"amount": 50.0}, {"role": "employee"}, already_approved=True)
        assert skipped.allow is True and skipped.needs_confirm is False and skipped.needs_approval is False

        # Fail-closed on NaN and unsupported operator
        nan_dec = evaluate(temp_name, {"amount": float("nan")}, {"role": "admin"})
        assert nan_dec.allow is False

        registry.register(
            lambda amount=0.0: {"status": "SUCCESS"},
            name=temp_name,
            risk_level="write",
            approval_policy=ApprovalPolicy(field="amount", op="INVALID_OP", threshold=10.0),
        )
        bad_op = evaluate(temp_name, {"amount": 20.0}, {"role": "admin"})
        assert bad_op.allow is False
    finally:
        registry._tools.pop(temp_name, None)


@pytest.mark.asyncio
async def test_tool_node_role_denial_both_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.tools.registry import registry

    temp_name = "_tmp_admin_only_tool"
    side_effects: list[int] = []

    def _admin_fn(reason: str = "ok") -> Dict[str, Any]:
        side_effects.append(1)
        return {"status": "SUCCESS", "reason": reason}

    try:
        registry.register(_admin_fn, name=temp_name, risk_level="destructive", required_roles=("admin",))

        # Path 1: denied for employee
        out1 = await tool_node_module.tool_node(
            {
                "messages": [_ai_call(temp_name, {"reason": "test"})],
                "user_id": "emp_1",
                "metadata": {"user_role": "employee"},
            }
        )
        p1 = json.loads(out1["messages"][0].content)
        assert p1["status"] == "ERROR" and p1["denied"] is True
        assert out1["metadata"]["tool_executed"] is False
        assert side_effects == []

        # Path 2: denied for employee
        monkeypatch.setattr(tool_node_module, "_resolve_target_tool", lambda q, h: temp_name)
        _patch_slot_extraction(monkeypatch, {"reason": "test"})
        out2 = await tool_node_module.tool_node(
            {
                "messages": [HumanMessage(content="执行高危工具")],
                "user_id": "emp_1",
                "metadata": {"user_role": "employee"},
            }
        )
        p2 = json.loads(out2["messages"][0].content)
        assert p2["status"] == "ERROR" and p2["denied"] is True
        assert out2["metadata"]["tool_executed"] is False
        assert side_effects == []
    finally:
        registry._tools.pop(temp_name, None)


def test_runtime_config_tool_retrieval_sync_and_clamp(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.core.runtime_config as rc
    from backend.core.config import settings

    monkeypatch.setattr(rc, "RUNTIME_CONFIG_PATH", tmp_path / "rc.json")
    rc.reset_runtime_config(updated_by="test")
    try:
        assert rc.get_runtime_config().tool_retrieval_enabled is False
        assert rc.get_runtime_config().tool_retrieval_k == 6
        assert rc.get_runtime_config().tool_retrieval_min_tools == 12

        rc.update_runtime_config(
            {"tool_retrieval_enabled": True, "tool_retrieval_k": 5, "tool_retrieval_min_tools": 10},
            updated_by="test",
        )
        assert settings.TOOL_RETRIEVAL_ENABLED is True
        assert settings.TOOL_RETRIEVAL_K == 5
        assert settings.TOOL_RETRIEVAL_MIN_TOOLS == 10

        monkeypatch.setattr(settings, "TOOL_RETRIEVAL_K", 999)
        monkeypatch.setattr(settings, "TOOL_RETRIEVAL_MIN_TOOLS", 0)
        cfg = rc.get_runtime_config()
        assert cfg.tool_retrieval_k == 20
        assert cfg.tool_retrieval_min_tools == 1
    finally:
        rc.reset_runtime_config(updated_by="test_cleanup")
"""Unit & Integration Tests for 6-Department Closed-Loop Tickets, RBAC & Cognitive Routing."""

import importlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.adapters.mock_impl as mock_impl_module
import backend.db.session as db_session_module
from backend.core.departments import (
    TICKET_SLA_DURATIONS,
    TICKET_SLA_METRICS,
    build_initial_workflow_logs,
    compute_ticket_sla_fields,
    extract_latest_transfer_at,
    format_utc_iso,
    get_ticket_sla_durations,
    resolve_ticket_transfer_fields,
    validate_department_code,
    validate_priority_code,
    validate_ticket_type_code,
)
from backend.db.session import Base, get_db
from backend.graph.nodes.router_node import router_node
from backend.graph.nodes.tool_node import tool_node
from backend.graph.state import AgentState
from backend.main import app
from backend.models.approval import Approval
from backend.models.ticket import Ticket
from backend.tools.impl.ticket_tools import _TICKET_CLARIFICATION_QUESTION
from backend.tools.slot_extractor import extract_slots_for_tool


TEST_DATABASE_URL = "sqlite:///:memory:"
test_engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def isolated_db(monkeypatch: pytest.MonkeyPatch):
    Base.metadata.create_all(bind=test_engine)
    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(db_session_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(mock_impl_module, "SessionLocal", TestingSessionLocal)
    yield
    Base.metadata.drop_all(bind=test_engine)
    app.dependency_overrides.clear()


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _auth_header(client: TestClient, username: str) -> dict:
    resp = client.post("/api/v1/auth/switch-role", json={"username": username})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['data']['access_token']}"}


def test_alembic_baseline_upgrade_downgrade_idempotent(tmp_path: Path):
    """Verifies Alembic baseline migration upgrades, downgrades, and re-upgrades cleanly with full columns/FKs/indexes."""
    db_file = tmp_path / "alembic_closed_loop.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = Path(__file__).resolve().parents[3]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")

    verify_engine = create_engine(db_url)
    try:
        inspector = inspect(verify_engine)
        table_names = set(inspector.get_table_names())
        assert {
            "users",
            "inventories",
            "tickets",
            "purchases",
            "approvals",
            "chat_sessions",
            "chat_messages",
            "feedback_records",
            "alembic_version",
        }.issubset(table_names)

        ticket_cols = {c["name"] for c in inspector.get_columns("tickets")}
        approval_cols = {c["name"] for c in inspector.get_columns("approvals")}
        assert {
            "ticket_type",
            "requires_approval",
            "applicant_employee_id",
            "applicant_username",
            "applicant_name",
            "assignee_username",
            "reviewer_username",
            "workflow_logs",
            "approved_at",
            "resolved_at",
            "closed_at",
            "updated_at",
        }.issubset(ticket_cols)
        assert {
            "purchase_id",
            "ticket_id",
            "applicant_username",
            "applicant_name",
            "approver_username",
            "approver_name",
            "comment",
        }.issubset(approval_cols)

        ticket_fks = {fk["name"] for fk in inspector.get_foreign_keys("tickets")}
        approval_fks = {fk["name"] for fk in inspector.get_foreign_keys("approvals")}
        assert "fk_tickets_applicant_employee_id" in ticket_fks
        assert {"fk_approvals_purchase_id", "fk_approvals_ticket_id"}.issubset(approval_fks)

        ticket_indexes = {ix["name"] for ix in inspector.get_indexes("tickets")}
        approval_indexes = {ix["name"] for ix in inspector.get_indexes("approvals")}
        assert {
            "ix_tickets_department_status",
            "ix_tickets_applicant_status",
            "ix_tickets_priority_status_created",
            "ix_tickets_created_at",
        }.issubset(ticket_indexes)
        assert {
            "ix_approvals_department_status",
            "ix_approvals_applicant_status",
            "ix_approvals_status_created_at",
        }.issubset(approval_indexes)
    finally:
        verify_engine.dispose()


def test_asset_loan_full_closed_loop_with_reopen_and_rbac(client: TestClient):
    """Tests PENDING_APPROVAL -> APPROVED -> IN_PROGRESS -> RESOLVED -> REOPENED -> IN_PROGRESS -> RESOLVED -> CLOSED."""
    emp_rd_headers = _auth_header(client, "emp_rd")
    emp_headers = _auth_header(client, "employee")
    mgr_it_headers = _auth_header(client, "mgr_it")
    mgr_hr_headers = _auth_header(client, "mgr_hr")

    # 1. emp_rd creates an ASSET_LOAN ticket -> starts in PENDING_APPROVAL
    create_resp = client.post(
        "/api/v1/tickets",
        json={
            "title": "申请借用 MacBook Pro 备用机",
            "description": "出差联调客户现场演示3天",
            "department": "IT",
            "ticket_type": "ASSET_LOAN",
            "priority": "P2",
        },
        headers=emp_rd_headers,
    )
    assert create_resp.status_code == 200
    t = create_resp.json()["data"]
    ticket_id = t["ticket_id"]
    assert t["status"] == "PENDING_APPROVAL"
    assert t["requires_approval"] is True
    assert t["department"] == "IT"
    assert t["applicant_username"] == "emp_rd"
    assert t["applicant_name"] == "李娜"
    assert t["allowed_actions"] == ["cancel", "transfer"]
    assert len(t["workflow_logs"]) == 1
    assert t["workflow_logs"][0]["action"] == "create"

    # 2. Employee & Cross-department manager blocked (403)
    assert client.get(f"/api/v1/tickets/{ticket_id}", headers=emp_headers).status_code == 403
    assert client.get(f"/api/v1/tickets/{ticket_id}", headers=mgr_hr_headers).status_code == 403
    assert client.post(
        f"/api/v1/tickets/{ticket_id}/action",
        json={"action": "approve", "comment": "越权自批"},
        headers=emp_rd_headers,
    ).status_code == 403
    assert client.post(
        f"/api/v1/tickets/{ticket_id}/action",
        json={"action": "approve", "comment": "跨部门越权"},
        headers=mgr_hr_headers,
    ).status_code == 403

    # 3. IT Manager approves -> start -> resolve
    app_resp = client.post(
        f"/api/v1/tickets/{ticket_id}/action",
        json={"action": "approve", "comment": "同意借用3天，请登记资产编号"},
        headers=mgr_it_headers,
    )
    assert app_resp.status_code == 200
    assert app_resp.json()["current_status"] == "APPROVED"
    assert app_resp.json()["data"]["reviewer_name"] == "张伟"

    start_resp = client.post(
        f"/api/v1/tickets/{ticket_id}/action",
        json={"action": "start", "comment": "已准备备用机并完成装机"},
        headers=mgr_it_headers,
    )
    assert start_resp.status_code == 200
    assert start_resp.json()["current_status"] == "IN_PROGRESS"
    assert start_resp.json()["data"]["assignee_username"] == "mgr_it"

    res_resp = client.post(
        f"/api/v1/tickets/{ticket_id}/action",
        json={"action": "resolve", "comment": "已交付备用机SN-8821"},
        headers=mgr_it_headers,
    )
    assert res_resp.status_code == 200
    assert res_resp.json()["current_status"] == "RESOLVED"

    # 4. Originator can reopen -> IT resolves again -> Originator closes
    reopen_resp = client.post(
        f"/api/v1/tickets/{ticket_id}/action",
        json={"action": "reopen", "comment": "电源适配器缺失，需补充"},
        headers=emp_rd_headers,
    )
    assert reopen_resp.status_code == 200
    assert reopen_resp.json()["current_status"] == "REOPENED"

    res_resp_2 = client.post(
        f"/api/v1/tickets/{ticket_id}/action",
        json={"action": "resolve", "comment": "已补发原装电源适配器"},
        headers=mgr_it_headers,
    )
    assert res_resp_2.status_code == 200
    assert res_resp_2.json()["current_status"] == "RESOLVED"

    close_resp = client.post(
        f"/api/v1/tickets/{ticket_id}/action",
        json={"action": "close", "comment": "设备及电源验收正常"},
        headers=emp_rd_headers,
    )
    assert close_resp.status_code == 200
    closed_data = close_resp.json()["data"]
    assert closed_data["status"] == "CLOSED"
    assert closed_data["approved_at"] is not None
    assert closed_data["started_at"] is not None
    assert closed_data["resolved_at"] is not None
    assert closed_data["closed_at"] is not None
    assert len(closed_data["workflow_logs"]) == 7


def test_invalid_transitions_reject_and_admin_cross_dept_override(client: TestClient):
    """Tests invalid transition 400 errors, rejection terminal state, admin override & stats scoping."""
    emp_headers = _auth_header(client, "employee")
    mgr_fin_headers = _auth_header(client, "mgr_finance")
    mgr_it_headers = _auth_header(client, "mgr_it")
    admin_headers = _auth_header(client, "admin")

    # 1. Finance ticket starts in PENDING_APPROVAL and is rejected
    fin_resp = client.post(
        "/api/v1/tickets",
        json={
            "title": "超标住宿报销特批",
            "description": "客户接待酒店超出标准200元",
            "department": "FINANCE",
            "ticket_type": "FINANCE_REQUEST",
            "priority": "P3",
        },
        headers=emp_headers,
    )
    assert fin_resp.status_code == 200
    fin_id = fin_resp.json()["data"]["ticket_id"]

    # Invalid transition: cannot close directly from PENDING_APPROVAL
    bad_close = client.post(
        f"/api/v1/tickets/{fin_id}/action",
        json={"action": "close"},
        headers=emp_headers,
    )
    assert bad_close.status_code == 400

    # Finance manager rejects -> REJECTED (terminal)
    rej_resp = client.post(
        f"/api/v1/tickets/{fin_id}/action",
        json={"action": "reject", "comment": "缺少超标说明附件"},
        headers=mgr_fin_headers,
    )
    assert rej_resp.status_code == 200
    assert rej_resp.json()["current_status"] == "REJECTED"
    assert rej_resp.json()["data"]["allowed_actions"] == []

    # Invalid transition on terminal state -> 400
    bad_start = client.post(
        f"/api/v1/tickets/{fin_id}/action",
        json={"action": "start"},
        headers=mgr_fin_headers,
    )
    assert bad_start.status_code == 400

    # 2. Repair ticket across CS department handled by Admin override
    cs_resp = client.post(
        "/api/v1/tickets",
        json={
            "title": "VIP客户交付延期安抚升级",
            "description": "客户反馈交付延迟需客服部介入",
            "department": "CS",
            "ticket_type": "CS_SUPPORT",
            "priority": "P1",
        },
        headers=emp_headers,
    )
    assert cs_resp.status_code == 200
    cs_id = cs_resp.json()["data"]["ticket_id"]
    assert cs_resp.json()["data"]["status"] == "OPEN"

    # Admin can resolve any department's ticket
    admin_resolve = client.post(
        f"/api/v1/tickets/{cs_id}/action",
        json={"action": "resolve", "comment": "管理员协同客服完成处置"},
        headers=admin_headers,
    )
    assert admin_resolve.status_code == 200
    assert admin_resolve.json()["current_status"] == "RESOLVED"

    # Employee scope=all still only sees own 2 tickets; IT manager sees 0
    emp_list = client.get("/api/v1/tickets?scope=all", headers=emp_headers).json()
    assert emp_list["total"] == 2
    it_stats = client.get("/api/v1/tickets/stats", headers=mgr_it_headers).json()["data"]
    assert it_stats["total"] == 0
    admin_stats = client.get("/api/v1/tickets/stats", headers=admin_headers).json()["data"]
    assert admin_stats["total"] == 2
    assert admin_stats["rejected"] == 1
    assert admin_stats["resolved"] == 1
    assert admin_stats["active_count"] == 0

    # Monitoring SLA counts REJECTED as closed
    mon_resp = client.get("/api/v1/admin/monitoring/overview", headers=admin_headers)
    assert mon_resp.status_code == 200
    sla = mon_resp.json()["data"]["business"]["sla"]
    assert sla["closed_tickets"] == 2
    assert sla["open_tickets"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query, expected_tool_hint, expected_dept, expected_type, expected_approval",
    [
        ("帮我申请借用一台IT备用机，出差用3天", "request_it_asset", "IT", "ASSET_LOAN", True),
        ("公司电脑一直蓝屏无法开机，帮我创建IT报修工单", "create_ticket", "IT", "REPAIR", False),
        ("请帮我提交一个行政人事工单，需要开具在职证明并补打卡", "create_ticket", "HR", "HR_SERVICE", False),
        ("我要申请超标住宿报销特批，昨晚客户接待酒店超出标准200元", "apply_finance_special_request", "FINANCE", "FINANCE_REQUEST", True),
        ("请帮我提交一个安全合规工单：申请导出测试环境客户脱敏数据", "create_ticket", "SECURITY", "SECURITY_REVIEW", True),
        ("有个VIP客户反馈系统交付延迟要求赔偿，提交客户售后升级工单", "create_ticket", "CS", "CS_SUPPORT", False),
        ("新采购的一批显示器已到货，申请采购管理部组织到货验收并登记入库", "submit_procurement_service", "PROCUREMENT", "PROCUREMENT_SERVICE", True),
    ],
)
async def test_six_department_routing_and_slot_extraction(
    query: str,
    expected_tool_hint: str,
    expected_dept: str,
    expected_type: str,
    expected_approval: bool,
):
    """Verifies operational 6-department routing and slot/draft classification."""
    from backend.tools.domain_extractors import TICKET_DRAFT_TOOL_BUILDERS

    routed = await router_node({"messages": [HumanMessage(content=query)]})
    assert routed["intent"] == "tool", f"Query '{query}' got {routed}"
    assert routed["metadata"].get("tool_hint") == expected_tool_hint

    slots_res = await extract_slots_for_tool(expected_tool_hint, query, [HumanMessage(content=query)])
    assert slots_res.is_complete
    if expected_tool_hint == "create_ticket":
        assert slots_res.slots["department"] == expected_dept
        assert slots_res.slots["ticket_type"] == expected_type
        assert slots_res.slots["requires_approval"] is expected_approval
    else:
        built = TICKET_DRAFT_TOOL_BUILDERS[expected_tool_hint](**slots_res.slots)
        assert built["rejected"] is False
        draft = built["draft"]
        assert draft["department"] == expected_dept
        assert draft["ticket_type"] == expected_type
        assert draft["requires_approval"] is expected_approval


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "policy_query",
    [
        "备用机能借几天？",
        "超标住宿怎么批？",
        "我出差需要临时借用备用机，期限是多久？",
        "请问安全合规工单怎么审批？",
        "在职证明怎么办理？",
        "采购验收和固定资产入库制度是什么？",
    ],
)
async def test_policy_inquiries_remain_retrieve_under_not_is_policy_guard(policy_query: str):
    """Ensures policy questions never misroute into create_ticket operational execution."""
    routed = await router_node({"messages": [HumanMessage(content=policy_query)]})
    assert routed["intent"] == "retrieve", f"Policy query '{policy_query}' misrouted: {routed}"


@pytest.mark.asyncio
async def test_chat_tool_node_ticket_persists_with_applicant_for_ticket_center(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """Tests Chat AI tool_node intercepts create_ticket (0 DB writes) and persists after confirm."""
    approval_node_module = importlib.import_module("backend.graph.nodes.approval_node")
    query = "帮我申请借用一台IT备用机，出差用3天"
    state: AgentState = {
        "messages": [HumanMessage(content=query)],
        "user_id": "emp_rd",
        "metadata": {
            "tool_hint": "create_ticket",
            "display_name": "李娜",
            "department": "研发部",
        },
    }
    out = await tool_node(state)
    assert out["current_step"] == "escalated_to_ticket_confirm"
    assert out["metadata"]["escalate_to_ticket_confirm"] is True
    assert out["metadata"]["tool_executed"] is False

    db = TestingSessionLocal()
    try:
        assert db.query(Ticket).count() == 0
    finally:
        db.close()

    monkeypatch.setattr(approval_node_module, "interrupt", lambda payload: {"action": "confirm"})
    confirm_out = await approval_node_module.ticket_confirm_node(
        {
            "messages": state["messages"],
            "user_id": "emp_rd",
            "ticket_drafts": out["ticket_drafts"],
            "metadata": out["metadata"],
        }
    )
    assert confirm_out["metadata"]["tool_executed"] is True

    db = TestingSessionLocal()
    try:
        tickets = db.query(Ticket).all()
        assert len(tickets) == 1
        t = tickets[0]
        assert t.department == "IT"
        assert t.ticket_type == "ASSET_LOAN"
        assert t.requires_approval is True
        assert t.status == "PENDING_APPROVAL"
        assert t.applicant_username == "emp_rd"
        assert t.applicant_name == "李娜"
    finally:
        db.close()

    emp_rd_headers = _auth_header(client, "emp_rd")
    mgr_it_headers = _auth_header(client, "mgr_it")
    mgr_hr_headers = _auth_header(client, "mgr_hr")

    rd_resp = client.get("/api/v1/tickets", headers=emp_rd_headers).json()
    assert rd_resp["total"] == 1
    assert rd_resp["data"][0]["ticket_type"] == "ASSET_LOAN"
    assert rd_resp["data"][0]["status"] == "PENDING_APPROVAL"

    it_resp = client.get("/api/v1/tickets", headers=mgr_it_headers).json()
    assert it_resp["total"] == 1
    assert "approve" in it_resp["data"][0]["allowed_actions"]

    hr_resp = client.get("/api/v1/tickets", headers=mgr_hr_headers).json()
    assert hr_resp["total"] == 0


@pytest.mark.asyncio
async def test_authenticated_user_id_overrides_spoofed_metadata_applicant_username(
    monkeypatch: pytest.MonkeyPatch,
):
    """Prevents WS clients from spoofing metadata.applicant_username over authenticated state.user_id."""
    approval_node_module = importlib.import_module("backend.graph.nodes.approval_node")
    ticket_query = "帮我申请借用一台IT备用机，出差用3天"
    spoofed_ticket_state: AgentState = {
        "messages": [HumanMessage(content=ticket_query)],
        "user_id": "emp_rd",
        "metadata": {
            "tool_hint": "create_ticket",
            "applicant_username": "admin",
            "display_name": "李娜",
            "department": "研发部",
        },
    }
    out = await tool_node(spoofed_ticket_state)
    assert out["current_step"] == "escalated_to_ticket_confirm"
    assert out["metadata"]["extracted_tool_args"]["applicant_username"] == "emp_rd"

    monkeypatch.setattr(approval_node_module, "interrupt", lambda payload: {"action": "confirm"})
    confirm_out = await approval_node_module.ticket_confirm_node(
        {
            "messages": spoofed_ticket_state["messages"],
            "user_id": "emp_rd",
            "ticket_drafts": out["ticket_drafts"],
            "metadata": out["metadata"],
        }
    )
    assert confirm_out["metadata"]["tool_executed"] is True

    monkeypatch.setattr(approval_node_module, "interrupt", lambda payload: {"action": "reject"})
    spoofed_approval_state: AgentState = {
        "messages": [HumanMessage(content="申请采购 1 台工作站，单价 12000 元")],
        "user_id": "emp_rd",
        "metadata": {
            "thread_id": "thread_spoof_check",
            "applicant_username": "admin",
            "display_name": "李娜",
            "department": "研发部",
            "purchase_args": {
                "item_name": "工作站",
                "quantity": 1,
                "unit_price": 12000.0,
                "department": "研发部",
                "reason": "研发测试",
            },
        },
    }
    app_out = await approval_node_module.approval_node(spoofed_approval_state)
    assert app_out["metadata"]["approval_executed"] is True

    db = TestingSessionLocal()
    try:
        tickets = db.query(Ticket).all()
        assert len(tickets) == 1
        assert tickets[0].applicant_username == "emp_rd"
        approvals = db.query(Approval).all()
        assert len(approvals) == 1
        assert approvals[0].applicant_username == "emp_rd"
    finally:
        db.close()


_UTC_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _parse_utc_z(iso_str: str) -> datetime:
    assert _UTC_ISO_RE.match(iso_str), f"Expected UTC ISO Z format, got: {iso_str}"
    return datetime.strptime(iso_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "priority, expected_response, expected_resolve",
    [
        ("P0", 300, 1800),
        ("P1", 900, 7200),
        ("P2", 3600, 28800),
        ("P3", 14400, 86400),
        ("P4", 28800, 172800),
        ("p1", 900, 7200),
        ("UNKNOWN", 14400, 86400),
        (None, 14400, 86400),
        ("", 14400, 86400),
    ],
)
def test_sla_durations_and_priority_fallback(
    priority: str | None,
    expected_response: int,
    expected_resolve: int,
):
    """Verifies P0-P4 exact SLA second durations and P3 fallback without altering TICKET_SLA_METRICS."""
    assert set(TICKET_SLA_METRICS.keys()) == {"P0", "P1", "P2", "P3", "P4"}
    assert set(TICKET_SLA_DURATIONS.keys()) == {"P0", "P1", "P2", "P3", "P4"}
    durations = get_ticket_sla_durations(priority)
    assert durations == {"response": expected_response, "resolve": expected_resolve}
    # Mutating returned dict must not affect module-level registry
    durations["response"] = -1
    assert get_ticket_sla_durations(priority)["response"] == expected_response


def test_format_utc_iso_naive_and_aware_zero_skew():
    """Ensures naive datetimes are treated as UTC (zero +8h skew) and aware +08:00 normalizes to UTC Z."""
    assert format_utc_iso(None) is None

    naive_utc = datetime(2026, 12, 13, 8, 0, 0)
    assert format_utc_iso(naive_utc) == "2026-12-13T08:00:00Z"

    tz_plus_8 = timezone(timedelta(hours=8))
    aware_beijing = datetime(2026, 12, 13, 16, 0, 0, tzinfo=tz_plus_8)
    assert format_utc_iso(aware_beijing) == "2026-12-13T08:00:00Z"


@pytest.mark.parametrize(
    "status",
    ["PENDING_APPROVAL", "OPEN", "APPROVED", "SUBMITTED", "ASSIGNED", "PENDING_CONFIRM"],
)
def test_compute_ticket_sla_fields_response_stage_and_overdue_boundary(status: str):
    """Covers response-stage statuses and exact deadline vs +1s overdue boundary."""
    created_naive_utc = datetime(2026, 12, 13, 8, 0, 0)
    at_deadline = datetime(2026, 12, 13, 12, 0, 0)
    past_deadline = datetime(2026, 12, 13, 12, 0, 1)

    on_time = compute_ticket_sla_fields(
        priority="P3",
        status=status,
        created_at=created_naive_utc,
        started_at=None,
        now_utc=at_deadline,
    )
    assert on_time == {
        "sla_response_deadline": "2026-12-13T12:00:00Z",
        "sla_resolve_deadline": "2026-12-14T08:00:00Z",
        "sla_server_now": "2026-12-13T12:00:00Z",
        "sla_total_seconds": 14400,
        "sla_response_total_seconds": 14400,
        "sla_resolve_total_seconds": 86400,
        "sla_stage": "response",
        "sla_is_overdue": False,
    }

    overdue = compute_ticket_sla_fields(
        priority="P3",
        status=status,
        created_at=created_naive_utc,
        started_at=None,
        now_utc=past_deadline,
    )
    assert overdue["sla_stage"] == "response"
    assert overdue["sla_is_overdue"] is True


@pytest.mark.parametrize("status", ["IN_PROGRESS", "REOPENED"])
def test_compute_ticket_sla_fields_resolve_stage_uses_started_at(status: str):
    """Covers resolve-stage statuses using started_at baseline and overdue boundaries."""
    created_naive_utc = datetime(2026, 12, 13, 8, 0, 0)
    tz_plus_8 = timezone(timedelta(hours=8))
    # 16:30+08:00 == 08:30Z; P0 resolve = 1800s -> 09:00:00Z
    started_beijing = datetime(2026, 12, 13, 16, 30, 0, tzinfo=tz_plus_8)

    at_deadline = compute_ticket_sla_fields(
        priority="P0",
        status=status,
        created_at=created_naive_utc,
        started_at=started_beijing,
        now_utc=datetime(2026, 12, 13, 9, 0, 0, tzinfo=timezone.utc),
    )
    assert at_deadline == {
        "sla_response_deadline": "2026-12-13T08:05:00Z",
        "sla_resolve_deadline": "2026-12-13T09:00:00Z",
        "sla_server_now": "2026-12-13T09:00:00Z",
        "sla_total_seconds": 1800,
        "sla_response_total_seconds": 300,
        "sla_resolve_total_seconds": 1800,
        "sla_stage": "resolve",
        "sla_is_overdue": False,
    }

    overdue = compute_ticket_sla_fields(
        priority="P0",
        status=status,
        created_at=created_naive_utc,
        started_at=started_beijing,
        now_utc=datetime(2026, 12, 13, 9, 0, 1, tzinfo=timezone.utc),
    )
    assert overdue["sla_stage"] == "resolve"
    assert overdue["sla_is_overdue"] is True

    fallback_created = compute_ticket_sla_fields(
        priority="P0",
        status=status,
        created_at=created_naive_utc,
        started_at=None,
        now_utc=datetime(2026, 12, 13, 8, 30, 1),
    )
    assert fallback_created["sla_resolve_deadline"] == "2026-12-13T08:30:00Z"
    assert fallback_created["sla_is_overdue"] is True


def test_compute_ticket_sla_fields_completed_and_cancelled_stages():
    """Covers terminal completed/rejected/cancelled stages with sla_is_overdue always False."""
    created = datetime(2026, 12, 13, 8, 0, 0)
    started = datetime(2026, 12, 13, 8, 10, 0)
    far_future = datetime(2026, 12, 20, 0, 0, 0)

    rejected_unstarted = compute_ticket_sla_fields("P1", "REJECTED", created, None, now_utc=far_future)
    assert rejected_unstarted["sla_stage"] == "completed"
    assert rejected_unstarted["sla_is_overdue"] is False
    assert rejected_unstarted["sla_total_seconds"] == 900

    rejected_started = compute_ticket_sla_fields("P1", "REJECTED", created, started, now_utc=far_future)
    assert rejected_started["sla_stage"] == "completed"
    assert rejected_started["sla_is_overdue"] is False
    assert rejected_started["sla_total_seconds"] == 7200

    for st in ("RESOLVED", "CLOSED", "DONE", "COMPLETED"):
        done_no_start = compute_ticket_sla_fields("P2", st, created, None, now_utc=far_future)
        assert done_no_start["sla_stage"] == "completed"
        assert done_no_start["sla_is_overdue"] is False
        assert done_no_start["sla_total_seconds"] == 28800

    cancelled_unstarted = compute_ticket_sla_fields("P4", "CANCELLED", created, None, now_utc=far_future)
    assert cancelled_unstarted["sla_stage"] == "cancelled"
    assert cancelled_unstarted["sla_is_overdue"] is False
    assert cancelled_unstarted["sla_total_seconds"] == 28800

    cancelled_started = compute_ticket_sla_fields("P4", "CANCELLED", created, started, now_utc=far_future)
    assert cancelled_started["sla_stage"] == "cancelled"
    assert cancelled_started["sla_is_overdue"] is False
    assert cancelled_started["sla_total_seconds"] == 172800


def test_ticket_api_and_mock_adapter_expose_sla_utc_contract(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """End-to-end API & MockOAAdapter SLA contract verification across create/list/detail/action."""
    emp_headers = _auth_header(client, "employee")
    mgr_it_headers = _auth_header(client, "mgr_it")

    # 1. Create P0 REPAIR ticket (requires_approval=False -> OPEN)
    create_resp = client.post(
        "/api/v1/tickets",
        json={
            "title": "核心网关异常中断",
            "description": "办公区外网出口丢包严重",
            "department": "IT",
            "ticket_type": "REPAIR",
            "priority": "P0",
        },
        headers=emp_headers,
    )
    assert create_resp.status_code == 200
    t_data = create_resp.json()["data"]
    ticket_id = t_data["ticket_id"]

    assert t_data["sla_stage"] == "response"
    assert t_data["sla_total_seconds"] == 300
    assert t_data["sla_response_total_seconds"] == 300
    assert t_data["sla_resolve_total_seconds"] == 1800
    assert t_data["sla_is_overdue"] is False
    resp_dl = _parse_utc_z(t_data["sla_response_deadline"])
    res_dl = _parse_utc_z(t_data["sla_resolve_deadline"])
    _parse_utc_z(t_data["sla_server_now"])
    assert (res_dl - resp_dl).total_seconds() == 1500

    # 2. Force known naive UTC created_at in DB and verify GET list/detail have zero +8h skew
    fixed_created = datetime(2026, 12, 13, 8, 0, 0)
    db = TestingSessionLocal()
    try:
        db_ticket = db.query(Ticket).filter(Ticket.ticket_id == ticket_id).first()
        assert db_ticket is not None
        db_ticket.created_at = fixed_created
        db.commit()
    finally:
        db.close()

    detail_resp = client.get(f"/api/v1/tickets/{ticket_id}", headers=emp_headers)
    assert detail_resp.status_code == 200
    detail_data = detail_resp.json()["data"]
    assert detail_data["created_at"] == "2026-12-13 08:00:00"
    assert detail_data["sla_response_deadline"] == "2026-12-13T08:05:00Z"
    assert detail_data["sla_resolve_deadline"] == "2026-12-13T08:30:00Z"
    assert detail_data["sla_stage"] == "response"

    list_resp = client.get("/api/v1/tickets", headers=emp_headers)
    assert list_resp.status_code == 200
    assert list_resp.json()["data"][0]["sla_response_deadline"] == "2026-12-13T08:05:00Z"

    # 3. Transition start -> resolve -> close -> verify stage progression
    start_resp = client.post(
        f"/api/v1/tickets/{ticket_id}/action",
        json={"action": "start", "comment": "紧急排查中"},
        headers=mgr_it_headers,
    )
    assert start_resp.status_code == 200
    started_data = start_resp.json()["data"]
    assert started_data["sla_stage"] == "resolve"
    assert started_data["sla_total_seconds"] == 1800
    started_at_utc = datetime.strptime(started_data["started_at"], "%Y-%m-%d %H:%M:%S").replace(
        tzinfo=timezone.utc
    )
    assert _parse_utc_z(started_data["sla_resolve_deadline"]) == started_at_utc + timedelta(seconds=1800)

    resolve_resp = client.post(
        f"/api/v1/tickets/{ticket_id}/action",
        json={"action": "resolve", "comment": "链路已恢复"},
        headers=mgr_it_headers,
    )
    assert resolve_resp.status_code == 200
    assert resolve_resp.json()["data"]["sla_stage"] == "completed"
    assert resolve_resp.json()["data"]["sla_is_overdue"] is False

    # 4. Cancelled ticket check
    cancel_create = client.post(
        "/api/v1/tickets",
        json={
            "title": "待取消工单",
            "description": "重复提单需取消",
            "department": "IT",
            "ticket_type": "REPAIR",
            "priority": "P2",
        },
        headers=emp_headers,
    ).json()["data"]
    cancel_resp = client.post(
        f"/api/v1/tickets/{cancel_create['ticket_id']}/action",
        json={"action": "cancel", "comment": "用户取消"},
        headers=emp_headers,
    )
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["data"]["sla_stage"] == "cancelled"
    assert cancel_resp.json()["data"]["sla_is_overdue"] is False
    assert cancel_resp.json()["data"]["sla_total_seconds"] == 3600

    # 5. MockOAAdapter.create_ticket DB & fallback paths preserve existing keys and emit SLA contract
    adapter = mock_impl_module.MockOAAdapter()
    adapter_res = adapter.create_ticket(
        title="适配器直建工单",
        description="验证WS/确认链路SLA字段",
        priority="P1",
        department="IT",
        ticket_type="REPAIR",
        applicant_username="employee",
    )
    assert adapter_res["status"] == "SUCCESS"
    assert adapter_res["ticket_status"] == "OPEN"
    assert adapter_res["response_sla"] == "< 15 分钟"
    assert adapter_res["sla_stage"] == "response"
    assert adapter_res["sla_total_seconds"] == 900
    assert adapter_res["sla_response_total_seconds"] == 900
    assert adapter_res["sla_resolve_total_seconds"] == 7200
    assert adapter_res["sla_is_overdue"] is False
    _parse_utc_z(adapter_res["sla_response_deadline"])
    _parse_utc_z(adapter_res["sla_resolve_deadline"])
    _parse_utc_z(adapter_res["sla_server_now"])

    # Fallback path when DB session raises
    def _boom_session():
        raise RuntimeError("simulated db outage")

    monkeypatch.setattr(mock_impl_module, "SessionLocal", _boom_session)
    fallback_res = adapter.create_ticket(
        title="降级路径工单",
        description="DB异常时降级返回",
        priority="P4",
        department="IT",
        ticket_type="REPAIR",
    )
    assert fallback_res["status"] == "SUCCESS"
    assert fallback_res["ticket_status"] == "OPEN"
    assert fallback_res["sla_stage"] == "response"
    assert fallback_res["sla_total_seconds"] == 28800
    assert fallback_res["sla_response_total_seconds"] == 28800
    assert fallback_res["sla_resolve_total_seconds"] == 172800
    _parse_utc_z(fallback_res["sla_response_deadline"])
    _parse_utc_z(fallback_res["sla_resolve_deadline"])
    _parse_utc_z(fallback_res["sla_server_now"])


def test_ticket_initial_logs_and_clarification_dejargon(client: TestClient):
    """Verifies initial workflow logs and clarification prompt use natural wording with zero '归口'."""
    logs = json.loads(
        build_initial_workflow_logs(
            initial_status="PENDING_APPROVAL",
            department_code="IT",
            ticket_type="ASSET_LOAN",
            actor_username="emp_rd",
            actor_name="李娜",
            actor_role="employee",
        )
    )
    assert len(logs) == 1
    assert logs[0]["comment"] == "提交设备借用工单，分配至IT运维部"
    assert "归口" not in logs[0]["comment"]

    emp_rd_headers = _auth_header(client, "emp_rd")
    create_resp = client.post(
        "/api/v1/tickets",
        json={
            "title": "申请借用测试投影仪",
            "description": "周五客户技术交流演示使用半天",
            "department": "IT",
            "ticket_type": "ASSET_LOAN",
            "priority": "P3",
        },
        headers=emp_rd_headers,
    )
    assert create_resp.status_code == 200
    created_data = create_resp.json()["data"]
    assert created_data["workflow_logs"][0]["comment"] == "提交设备借用工单，分配至IT运维部"
    assert "归口" not in created_data["workflow_logs"][0]["comment"]

    assert "归口" not in _TICKET_CLARIFICATION_QUESTION
    assert "自动分配至对应部门" in _TICKET_CLARIFICATION_QUESTION
    assert "为确保工单准确派发与处理，请补充以下信息：" in _TICKET_CLARIFICATION_QUESTION
    for kw in ("工单", "主题", "描述"):
        assert kw in _TICKET_CLARIFICATION_QUESTION


def test_ticket_action_403_permission_message_dejargon(client: TestClient):
    """Verifies 403 permission error message removes '部门归口' jargon."""
    emp_rd_headers = _auth_header(client, "emp_rd")
    mgr_hr_headers = _auth_header(client, "mgr_hr")

    create_resp = client.post(
        "/api/v1/tickets",
        json={
            "title": "IT 权限开通申请",
            "description": "需要开通代码仓库只读权限",
            "department": "IT",
            "ticket_type": "ASSET_LOAN",
            "priority": "P2",
        },
        headers=emp_rd_headers,
    )
    assert create_resp.status_code == 200
    ticket_id = create_resp.json()["data"]["ticket_id"]

    cross_mgr_resp = client.post(
        f"/api/v1/tickets/{ticket_id}/action",
        json={"action": "approve"},
        headers=mgr_hr_headers,
    )
    assert cross_mgr_resp.status_code == 403
    msg = cross_mgr_resp.json()["message"]
    assert "归口" not in msg
    assert "所属部门与角色权限" in msg

    self_approve_resp = client.post(
        f"/api/v1/tickets/{ticket_id}/action",
        json={"action": "approve"},
        headers=emp_rd_headers,
    )
    assert self_approve_resp.status_code == 403
    assert "归口" not in self_approve_resp.json()["message"]


def test_ticket_cancel_reject_close_actor_attribution_and_default_comments(client: TestClient):
    """Verifies cancel/reject/close default comments and actor metadata match the real acting user."""
    emp_rd_headers = _auth_header(client, "emp_rd")
    mgr_it_headers = _auth_header(client, "mgr_it")
    admin_headers = _auth_header(client, "admin")

    def _create_it_ticket(title: str, headers: dict, ticket_type: str = "ASSET_LOAN") -> str:
        resp = client.post(
            "/api/v1/tickets",
            json={
                "title": title,
                "description": f"{title}详情说明",
                "department": "IT",
                "ticket_type": ticket_type,
                "priority": "P2",
            },
            headers=headers,
        )
        assert resp.status_code == 200
        return resp.json()["data"]["ticket_id"]

    # 1. Employee self-cancel
    t_emp_cancel = _create_it_ticket("员工自助撤回测试", emp_rd_headers)
    res_emp_cancel = client.post(
        f"/api/v1/tickets/{t_emp_cancel}/action",
        json={"action": "cancel", "comment": ""},
        headers=emp_rd_headers,
    )
    assert res_emp_cancel.status_code == 200
    emp_log = res_emp_cancel.json()["data"]["workflow_logs"][-1]
    assert emp_log["actor_username"] == "emp_rd"
    assert emp_log["actor_name"] == "李娜"
    assert emp_log["actor_role"] == "employee"
    assert emp_log["comment"] == "由申请人 李娜 自助撤回工单"

    # 2. Manager cancels employee ticket (must NOT attribute to applicant)
    t_mgr_cancel = _create_it_ticket("主管取消员工工单测试", emp_rd_headers)
    res_mgr_cancel = client.post(
        f"/api/v1/tickets/{t_mgr_cancel}/action",
        json={"action": "cancel", "comment": ""},
        headers=mgr_it_headers,
    )
    assert res_mgr_cancel.status_code == 200
    mgr_log = res_mgr_cancel.json()["data"]["workflow_logs"][-1]
    assert mgr_log["actor_username"] == "mgr_it"
    assert mgr_log["actor_name"] == "张伟"
    assert mgr_log["actor_role"] == "manager"
    assert mgr_log["comment"] == "由部门主管 张伟 取消工单"
    assert "申请人" not in mgr_log["comment"]

    # 3. Manager cancels own ticket -> attributed as applicant
    t_mgr_self = _create_it_ticket("主管撤回本人提交工单", mgr_it_headers)
    res_mgr_self = client.post(
        f"/api/v1/tickets/{t_mgr_self}/action",
        json={"action": "cancel"},
        headers=mgr_it_headers,
    )
    assert res_mgr_self.status_code == 200
    mgr_self_log = res_mgr_self.json()["data"]["workflow_logs"][-1]
    assert mgr_self_log["actor_username"] == "mgr_it"
    assert mgr_self_log["actor_name"] == "张伟"
    assert mgr_self_log["actor_role"] == "manager"
    assert mgr_self_log["comment"] == "由申请人 张伟 撤回工单"

    # 4. Admin cancels employee ticket (must NOT attribute to applicant)
    t_adm_cancel = _create_it_ticket("管理员取消员工工单测试", emp_rd_headers)
    res_adm_cancel = client.post(
        f"/api/v1/tickets/{t_adm_cancel}/action",
        json={"action": "cancel"},
        headers=admin_headers,
    )
    assert res_adm_cancel.status_code == 200
    adm_log = res_adm_cancel.json()["data"]["workflow_logs"][-1]
    assert adm_log["actor_username"] == "admin"
    assert adm_log["actor_name"] == "周明辉"
    assert adm_log["actor_role"] == "admin"
    assert adm_log["comment"] == "由系统管理员 周明辉 取消工单"
    assert "申请人" not in adm_log["comment"]

    # 5. Headless (current_user is None) cancel fallback
    t_headless_cancel = _create_it_ticket("无头取消测试", emp_rd_headers)
    res_headless_cancel = client.post(
        f"/api/v1/tickets/{t_headless_cancel}/action",
        json={"action": "cancel"},
    )
    assert res_headless_cancel.status_code == 200
    headless_log = res_headless_cancel.json()["data"]["workflow_logs"][-1]
    assert headless_log["actor_username"] == "system"
    assert headless_log["actor_name"] == "系统管理员"
    assert headless_log["actor_role"] == "admin"
    assert headless_log["comment"] == "由系统管理员取消工单"

    # 6. Reject by manager / admin / headless / explicit comment
    t_mgr_reject = _create_it_ticket("主管驳回测试", emp_rd_headers)
    res_mgr_reject = client.post(
        f"/api/v1/tickets/{t_mgr_reject}/action",
        json={"action": "reject", "comment": ""},
        headers=mgr_it_headers,
    )
    assert res_mgr_reject.status_code == 200
    mgr_rej_data = res_mgr_reject.json()["data"]
    assert mgr_rej_data["review_comment"] == "由部门主管 张伟 驳回申请"
    assert mgr_rej_data["workflow_logs"][-1]["actor_name"] == "张伟"
    assert mgr_rej_data["workflow_logs"][-1]["actor_role"] == "manager"
    assert mgr_rej_data["workflow_logs"][-1]["comment"] == "由部门主管 张伟 驳回申请"

    t_adm_reject = _create_it_ticket("管理员驳回测试", emp_rd_headers)
    res_adm_reject = client.post(
        f"/api/v1/tickets/{t_adm_reject}/action",
        json={"action": "reject"},
        headers=admin_headers,
    )
    assert res_adm_reject.status_code == 200
    adm_rej_data = res_adm_reject.json()["data"]
    assert adm_rej_data["review_comment"] == "由系统管理员 周明辉 驳回申请"
    assert adm_rej_data["workflow_logs"][-1]["actor_name"] == "周明辉"
    assert adm_rej_data["workflow_logs"][-1]["actor_role"] == "admin"
    assert adm_rej_data["workflow_logs"][-1]["comment"] == "由系统管理员 周明辉 驳回申请"

    t_headless_reject = _create_it_ticket("无头驳回测试", emp_rd_headers)
    res_headless_reject = client.post(
        f"/api/v1/tickets/{t_headless_reject}/action",
        json={"action": "reject"},
    )
    assert res_headless_reject.status_code == 200
    assert res_headless_reject.json()["data"]["review_comment"] == "审核已驳回"
    assert res_headless_reject.json()["data"]["workflow_logs"][-1]["comment"] == "审核已驳回"

    t_custom_reject = _create_it_ticket("自定义驳回意见测试", emp_rd_headers)
    res_custom_reject = client.post(
        f"/api/v1/tickets/{t_custom_reject}/action",
        json={"action": "reject", "comment": "库存暂无备用机"},
        headers=mgr_it_headers,
    )
    assert res_custom_reject.status_code == 200
    assert res_custom_reject.json()["data"]["review_comment"] == "库存暂无备用机"
    assert res_custom_reject.json()["data"]["workflow_logs"][-1]["comment"] == "库存暂无备用机"

    # 7. Close distinguishes self-applicant vs manager/admin
    for closer_headers, expected_close_comment in [
        (emp_rd_headers, "申请人确认并关闭工单"),
        (mgr_it_headers, "由部门主管 张伟 确认并关闭工单"),
        (admin_headers, "由系统管理员 周明辉 确认并关闭工单"),
    ]:
        t_close = _create_it_ticket("关闭主体测试", emp_rd_headers, ticket_type="REPAIR")
        assert (
            client.post(
                f"/api/v1/tickets/{t_close}/action",
                json={"action": "resolve"},
                headers=mgr_it_headers,
            ).status_code
            == 200
        )
        res_close = client.post(
            f"/api/v1/tickets/{t_close}/action",
            json={"action": "close"},
            headers=closer_headers,
        )
        assert res_close.status_code == 200
        assert res_close.json()["data"]["workflow_logs"][-1]["comment"] == expected_close_comment


def test_serialize_ticket_and_sla_backward_compatibility(client: TestClient):
    """Ensures _serialize_ticket and compute_ticket_sla_fields preserve all legacy & SLA contract keys."""
    emp_rd_headers = _auth_header(client, "emp_rd")
    create_resp = client.post(
        "/api/v1/tickets",
        json={
            "title": "兼容性校验报修工单",
            "description": "验证序列化字段向后兼容",
            "department": "IT",
            "ticket_type": "REPAIR",
            "priority": "P1",
        },
        headers=emp_rd_headers,
    )
    assert create_resp.status_code == 200
    created = create_resp.json()["data"]
    detail = client.get(f"/api/v1/tickets/{created['ticket_id']}", headers=emp_rd_headers).json()["data"]

    expected_keys = {
        "ticket_id",
        "title",
        "description",
        "ticket_type",
        "ticket_type_label",
        "requires_approval",
        "priority",
        "department",
        "department_name",
        "status",
        "status_label",
        "applicant_username",
        "applicant_name",
        "applicant_department",
        "assignee_username",
        "assignee_name",
        "reviewer_username",
        "reviewer_name",
        "review_comment",
        "resolution_note",
        "response_sla",
        "resolution_sla",
        "action_taken",
        "workflow_logs",
        "allowed_actions",
        "approved_at",
        "started_at",
        "resolved_at",
        "closed_at",
        "created_at",
        "updated_at",
        "sla_response_deadline",
        "sla_resolve_deadline",
        "sla_server_now",
        "sla_total_seconds",
        "sla_response_total_seconds",
        "sla_resolve_total_seconds",
        "sla_stage",
        "sla_is_overdue",
    }
    assert expected_keys.issubset(created.keys())
    assert expected_keys.issubset(detail.keys())
    assert detail["response_sla"] == TICKET_SLA_METRICS["P1"]["response_sla"]
    assert detail["resolution_sla"] == TICKET_SLA_METRICS["P1"]["resolution_sla"]
    assert detail["action_taken"] == TICKET_SLA_METRICS["P1"]["action"]
    assert detail["sla_stage"] == "response"
    assert detail["sla_total_seconds"] == 900
    assert detail["sla_response_total_seconds"] == 900
    assert detail["sla_resolve_total_seconds"] == 7200
    assert detail["sla_is_overdue"] is False

    sla_calc = compute_ticket_sla_fields(
        priority="P1",
        status="OPEN",
        created_at=datetime(2026, 12, 14, 0, 0, 0),
        started_at=None,
        now_utc=datetime(2026, 12, 14, 0, 5, 0),
    )
    assert sla_calc["sla_stage"] == "response"
    assert sla_calc["sla_total_seconds"] == 900
    assert sla_calc["sla_is_overdue"] is False


def test_transfer_validators_extract_anchor_and_resolve_fields():
    """Unit tests for strict validators, extract_latest_transfer_at, resolve_ticket_transfer_fields, and sla_anchor_at."""
    assert validate_department_code("it") == "IT"
    assert validate_department_code("行政人事部") == "HR"
    assert validate_ticket_type_code("repair") == "REPAIR"
    assert validate_priority_code("p1") == "P1"

    for bad_dept in (None, "", "   ", "UNKNOWN_DEPT", "IT部门测试"):
        with pytest.raises(ValueError, match="受理部门"):
            validate_department_code(bad_dept)

    for bad_type in (None, "", "   ", "UNKNOWN_TYPE"):
        with pytest.raises(ValueError, match="工单类型"):
            validate_ticket_type_code(bad_type)

    for bad_prio in (None, "", "   ", "P9", "HIGH"):
        with pytest.raises(ValueError, match="工单优先级"):
            validate_priority_code(bad_prio)

    # extract_latest_transfer_at supports None, invalid JSON, list[dict], and reverse scan
    assert extract_latest_transfer_at(None) is None
    assert extract_latest_transfer_at("") is None
    assert extract_latest_transfer_at("not-json") is None
    assert extract_latest_transfer_at([{"action": "create", "timestamp": "2026-12-10 08:00:00"}]) is None

    logs_payload = [
        {"action": "create", "timestamp": "2026-12-10 08:00:00"},
        {"action": "transfer", "timestamp": "2026-12-12 09:30:00"},
        {"action": "start", "timestamp": "2026-12-12 10:00:00"},
        {"action": "transfer", "timestamp": "2026-12-15 05:40:00", "timestamp_utc": "2026-12-15T05:40:00Z"},
    ]
    extracted_from_list = extract_latest_transfer_at(logs_payload)
    extracted_from_json = extract_latest_transfer_at(json.dumps(logs_payload, ensure_ascii=False))
    expected_anchor = datetime(2026, 12, 15, 5, 40, 0, tzinfo=timezone.utc)
    assert extracted_from_list == expected_anchor
    assert extracted_from_json == expected_anchor

    # resolve_ticket_transfer_fields: type change auto-syncs default department and recomputes approval
    loan_to_repair = resolve_ticket_transfer_fields(
        current_ticket_type="ASSET_LOAN",
        current_department="IT",
        current_priority="P2",
        target_ticket_type="repair",
    )
    assert loan_to_repair["to_type"] == "REPAIR"
    assert loan_to_repair["to_department"] == "IT"
    assert loan_to_repair["to_priority"] == "P2"
    assert loan_to_repair["requires_approval"] is False
    assert loan_to_repair["next_status"] == "OPEN"

    repair_to_hr = resolve_ticket_transfer_fields(
        current_ticket_type="REPAIR",
        current_department="IT",
        current_priority="P3",
        target_ticket_type="HR_SERVICE",
    )
    assert repair_to_hr["to_department"] == "HR"
    assert repair_to_hr["requires_approval"] is False
    assert repair_to_hr["next_status"] == "OPEN"

    repair_to_proc_p1 = resolve_ticket_transfer_fields(
        current_ticket_type="REPAIR",
        current_department="IT",
        current_priority="P3",
        target_ticket_type="PROCUREMENT_SERVICE",
        target_priority="p1",
    )
    assert repair_to_proc_p1["to_department"] == "PROCUREMENT"
    assert repair_to_proc_p1["to_priority"] == "P1"
    assert repair_to_proc_p1["requires_approval"] is True
    assert repair_to_proc_p1["next_status"] == "PENDING_APPROVAL"
    assert repair_to_proc_p1["response_sla"] == TICKET_SLA_METRICS["P1"]["response_sla"]
    assert repair_to_proc_p1["resolution_sla"] == TICKET_SLA_METRICS["P1"]["resolution_sla"]

    # Department-only override keeps current ticket type
    dept_only = resolve_ticket_transfer_fields(
        current_ticket_type="GENERAL",
        current_department="IT",
        current_priority="P3",
        target_department="财务部",
    )
    assert dept_only["to_type"] == "GENERAL"
    assert dept_only["to_department"] == "FINANCE"

    # Substantive change guard rejects identical type & department even if priority changed
    with pytest.raises(ValueError, match="至少需变更一项"):
        resolve_ticket_transfer_fields(
            current_ticket_type="REPAIR",
            current_department="IT",
            current_priority="P3",
            target_ticket_type="REPAIR",
            target_department="IT",
            target_priority="P0",
        )

    # compute_ticket_sla_fields resets countdown from sla_anchor_at when older created_at exists
    old_created = datetime(2026, 12, 10, 0, 0, 0)
    transfer_at = datetime(2026, 12, 15, 5, 40, 0, tzinfo=timezone.utc)
    after_transfer = compute_ticket_sla_fields(
        priority="P2",
        status="OPEN",
        created_at=old_created,
        started_at=None,
        now_utc=datetime(2026, 12, 15, 5, 45, 0, tzinfo=timezone.utc),
        sla_anchor_at=transfer_at,
    )
    assert after_transfer == {
        "sla_response_deadline": "2026-12-15T06:40:00Z",
        "sla_resolve_deadline": "2026-12-15T13:40:00Z",
        "sla_server_now": "2026-12-15T05:45:00Z",
        "sla_total_seconds": 3600,
        "sla_response_total_seconds": 3600,
        "sla_resolve_total_seconds": 28800,
        "sla_stage": "response",
        "sla_is_overdue": False,
    }

    # Once started after transfer, resolve stage anchors on started_at
    started_after = compute_ticket_sla_fields(
        priority="P2",
        status="IN_PROGRESS",
        created_at=old_created,
        started_at=datetime(2026, 12, 15, 6, 0, 0, tzinfo=timezone.utc),
        now_utc=datetime(2026, 12, 15, 13, 50, 0, tzinfo=timezone.utc),
        sla_anchor_at=transfer_at,
    )
    assert started_after["sla_stage"] == "resolve"
    assert started_after["sla_resolve_deadline"] == "2026-12-15T14:00:00Z"
    assert started_after["sla_is_overdue"] is False


def test_ticket_transfer_all_statuses_and_stale_cleanup(client: TestClient):
    """Covers transfer across all 5 non-terminal statuses, 4 terminal 400 rejections, stale cleanup, and approval toggling."""
    emp_rd_headers = _auth_header(client, "emp_rd")
    mgr_it_headers = _auth_header(client, "mgr_it")
    mgr_proc_headers = _auth_header(client, "manager")
    admin_headers = _auth_header(client, "admin")

    def _create(ticket_type: str, department: str, priority: str = "P2") -> dict:
        resp = client.post(
            "/api/v1/tickets",
            json={
                "title": f"转单测试-{ticket_type}",
                "description": "验证跨类型跨部门转单闭环",
                "department": department,
                "ticket_type": ticket_type,
                "priority": priority,
            },
            headers=emp_rd_headers,
        )
        assert resp.status_code == 200
        return resp.json()["data"]

    # 1. PENDING_APPROVAL -> transfer ASSET_LOAN to REPAIR (no approval -> OPEN)
    t_pa = _create("ASSET_LOAN", "IT")
    resp_pa = client.post(
        f"/api/v1/tickets/{t_pa['ticket_id']}/action",
        json={
            "action": "transfer",
            "target_ticket_type": "REPAIR",
            "target_department": "IT",
            "comment": "备用机暂无库存，转为设备故障报修处理",
        },
        headers=mgr_it_headers,
    )
    assert resp_pa.status_code == 200
    body_pa = resp_pa.json()
    assert body_pa["previous_status"] == "PENDING_APPROVAL"
    assert body_pa["current_status"] == "OPEN"
    d_pa = body_pa["data"]
    assert d_pa["ticket_id"] == t_pa["ticket_id"]
    assert d_pa["ticket_type"] == "REPAIR"
    assert d_pa["ticket_type_label"] == "故障报修"
    assert d_pa["requires_approval"] is False
    assert d_pa["status"] == "OPEN"
    assert d_pa["status_label"] == "待受理"
    assert d_pa["last_transferred_at"] is not None
    _parse_utc_z(d_pa["last_transferred_at"])
    assert len(d_pa["workflow_logs"]) == 2
    t_log = d_pa["workflow_logs"][-1]
    assert t_log["action"] == "transfer"
    assert t_log["from_type"] == "ASSET_LOAN"
    assert t_log["to_type"] == "REPAIR"
    assert t_log["from_type_label"] == "设备借用"
    assert t_log["to_type_label"] == "故障报修"
    assert t_log["from_department"] == "IT"
    assert t_log["to_department"] == "IT"
    assert t_log["from_department_name"] == "IT运维部"
    assert t_log["to_department_name"] == "IT运维部"
    assert t_log["from_priority"] == "P2"
    assert t_log["to_priority"] == "P2"
    assert t_log["actor_username"] == "mgr_it"
    assert t_log["actor_name"] == "张伟"
    assert t_log["actor_role"] == "manager"
    assert t_log["reason"] == "备用机暂无库存，转为设备故障报修处理"
    assert t_log["comment"] == "由IT运维部（设备借用）转移至IT运维部（故障报修）：备用机暂无库存，转为设备故障报修处理"
    _parse_utc_z(t_log["timestamp_utc"])
    for forbidden in ("归口", "SLA", "manager", "admin", "employee"):
        assert forbidden not in t_log["comment"]

    # 2. OPEN -> transfer REPAIR to PROCUREMENT_SERVICE (requires approval -> PENDING_APPROVAL, auto dept PROCUREMENT, priority P1)
    t_open = _create("REPAIR", "IT", priority="P3")
    resp_open = client.post(
        f"/api/v1/tickets/{t_open['ticket_id']}/action",
        json={
            "action": "transfer",
            "target_ticket_type": "PROCUREMENT_SERVICE",
            "target_priority": "P1",
            "comment": "确认需采购新硬件配件，转交采购管理部审核",
        },
        headers=mgr_it_headers,
    )
    assert resp_open.status_code == 200
    d_open = resp_open.json()["data"]
    assert d_open["status"] == "PENDING_APPROVAL"
    assert d_open["requires_approval"] is True
    assert d_open["department"] == "PROCUREMENT"
    assert d_open["department_name"] == "采购管理部"
    assert d_open["priority"] == "P1"
    assert d_open["response_sla"] == TICKET_SLA_METRICS["P1"]["response_sla"]
    assert d_open["resolution_sla"] == TICKET_SLA_METRICS["P1"]["resolution_sla"]
    assert d_open["action_taken"] == TICKET_SLA_METRICS["P1"]["action"]
    # IT manager no longer sees the ticket in department scope; PROCUREMENT manager does
    it_dept_list = client.get("/api/v1/tickets?scope=department", headers=mgr_it_headers).json()["data"]
    assert all(item["ticket_id"] != t_open["ticket_id"] for item in it_dept_list)
    proc_dept_list = client.get("/api/v1/tickets?scope=department", headers=mgr_proc_headers).json()["data"]
    assert any(item["ticket_id"] == t_open["ticket_id"] for item in proc_dept_list)

    # 3. APPROVED -> transfer clears reviewer_* and approved_at
    t_app = _create("ASSET_LOAN", "IT")
    assert (
        client.post(
            f"/api/v1/tickets/{t_app['ticket_id']}/action",
            json={"action": "approve", "comment": "初审通过"},
            headers=mgr_it_headers,
        ).status_code
        == 200
    )
    resp_app = client.post(
        f"/api/v1/tickets/{t_app['ticket_id']}/action",
        json={"action": "transfer", "target_ticket_type": "REPAIR", "comment": "核查需转故障维修"},
        headers=mgr_it_headers,
    )
    assert resp_app.status_code == 200
    d_app = resp_app.json()["data"]
    assert d_app["status"] == "OPEN"
    assert d_app["reviewer_username"] is None
    assert d_app["reviewer_name"] is None
    assert d_app["review_comment"] is None
    assert d_app["approved_at"] is None
    assert len(d_app["workflow_logs"]) == 3

    # 4. IN_PROGRESS -> transfer clears assignee_* and started_at
    t_prog = _create("ASSET_LOAN", "IT")
    assert (
        client.post(
            f"/api/v1/tickets/{t_prog['ticket_id']}/action",
            json={"action": "approve"},
            headers=mgr_it_headers,
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/tickets/{t_prog['ticket_id']}/action",
            json={"action": "start", "assignee_username": "employee"},
            headers=mgr_it_headers,
        ).status_code
        == 200
    )
    resp_prog = client.post(
        f"/api/v1/tickets/{t_prog['ticket_id']}/action",
        json={"action": "transfer", "target_ticket_type": "SECURITY_REVIEW", "comment": "涉及安全权限评估"},
        headers=mgr_it_headers,
    )
    assert resp_prog.status_code == 200
    d_prog = resp_prog.json()["data"]
    assert d_prog["status"] == "PENDING_APPROVAL"
    assert d_prog["department"] == "SECURITY"
    assert d_prog["assignee_username"] is None
    assert d_prog["assignee_name"] is None
    assert d_prog["reviewer_username"] is None
    assert d_prog["approved_at"] is None
    assert d_prog["started_at"] is None

    # 5. REOPENED -> transfer clears resolution_note and resolved_at
    t_reopen = _create("REPAIR", "IT")
    assert (
        client.post(
            f"/api/v1/tickets/{t_reopen['ticket_id']}/action",
            json={"action": "resolve", "comment": "初次处理完成"},
            headers=mgr_it_headers,
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/tickets/{t_reopen['ticket_id']}/action",
            json={"action": "reopen", "comment": "需跨部门核验"},
            headers=emp_rd_headers,
        ).status_code
        == 200
    )
    resp_reopen = client.post(
        f"/api/v1/tickets/{t_reopen['ticket_id']}/action",
        json={"action": "transfer", "target_ticket_type": "HR_SERVICE", "comment": "实际属行政人事范畴"},
        headers=mgr_it_headers,
    )
    assert resp_reopen.status_code == 200
    d_reopen = resp_reopen.json()["data"]
    assert d_reopen["status"] == "OPEN"
    assert d_reopen["department"] == "HR"
    assert d_reopen["resolution_note"] is None
    assert d_reopen["resolved_at"] is None
    assert d_reopen["assignee_username"] is None

    # 6. Terminal statuses (RESOLVED, CLOSED, CANCELLED, REJECTED) must block transfer with 400
    t_res = _create("REPAIR", "IT")
    assert client.post(f"/api/v1/tickets/{t_res['ticket_id']}/action", json={"action": "resolve"}, headers=mgr_it_headers).status_code == 200
    res_detail = client.get(f"/api/v1/tickets/{t_res['ticket_id']}", headers=admin_headers).json()["data"]
    assert "transfer" not in res_detail["allowed_actions"]
    assert (
        client.post(
            f"/api/v1/tickets/{t_res['ticket_id']}/action",
            json={"action": "transfer", "target_department": "HR", "comment": "终态转单"},
            headers=admin_headers,
        ).status_code
        == 400
    )

    assert client.post(f"/api/v1/tickets/{t_res['ticket_id']}/action", json={"action": "close"}, headers=emp_rd_headers).status_code == 200
    assert (
        client.post(
            f"/api/v1/tickets/{t_res['ticket_id']}/action",
            json={"action": "transfer", "target_department": "HR"},
            headers=admin_headers,
        ).status_code
        == 400
    )

    t_cancel = _create("REPAIR", "IT")
    assert client.post(f"/api/v1/tickets/{t_cancel['ticket_id']}/action", json={"action": "cancel"}, headers=emp_rd_headers).status_code == 200
    assert (
        client.post(
            f"/api/v1/tickets/{t_cancel['ticket_id']}/action",
            json={"action": "transfer", "target_department": "HR"},
            headers=admin_headers,
        ).status_code
        == 400
    )

    t_reject = _create("ASSET_LOAN", "IT")
    assert client.post(f"/api/v1/tickets/{t_reject['ticket_id']}/action", json={"action": "reject"}, headers=mgr_it_headers).status_code == 200
    assert (
        client.post(
            f"/api/v1/tickets/{t_reject['ticket_id']}/action",
            json={"action": "transfer", "target_ticket_type": "REPAIR"},
            headers=admin_headers,
        ).status_code
        == 400
    )


def test_ticket_transfer_zero_migration_sla_reset_and_validation_errors(client: TestClient):
    """Verifies old ticket transfer resets SLA countdown from transfer time without altering created_at, and 400 guards."""
    emp_rd_headers = _auth_header(client, "emp_rd")
    mgr_it_headers = _auth_header(client, "mgr_it")
    mgr_hr_headers = _auth_header(client, "mgr_hr")

    create_resp = client.post(
        "/api/v1/tickets",
        json={
            "title": "历史遗留借用工单",
            "description": "三天前提交，现转报修",
            "department": "IT",
            "ticket_type": "ASSET_LOAN",
            "priority": "P2",
        },
        headers=emp_rd_headers,
    )
    assert create_resp.status_code == 200
    ticket_id = create_resp.json()["data"]["ticket_id"]

    # Backdate created_at by 3 days so the ticket is overdue before transfer
    old_created = (datetime.utcnow() - timedelta(days=3)).replace(microsecond=0)
    db = TestingSessionLocal()
    try:
        db_ticket = db.query(Ticket).filter(Ticket.ticket_id == ticket_id).first()
        assert db_ticket is not None
        db_ticket.created_at = old_created
        db.commit()
    finally:
        db.close()

    pre_detail = client.get(f"/api/v1/tickets/{ticket_id}", headers=mgr_it_headers).json()["data"]
    assert pre_detail["sla_is_overdue"] is True
    assert pre_detail["last_transferred_at"] is None

    # Invalid codes & no-op guard return 400
    for bad_payload in [
        {"action": "transfer", "target_ticket_type": "INVALID_TYPE"},
        {"action": "transfer", "target_department": "INVALID_DEPT"},
        {"action": "transfer", "target_priority": "P9"},
        {"action": "transfer", "target_ticket_type": "ASSET_LOAN", "target_department": "IT"},
        {"action": "transfer", "target_priority": "P0"},
        {"action": "transfer"},
    ]:
        bad_resp = client.post(f"/api/v1/tickets/{ticket_id}/action", json=bad_payload, headers=mgr_it_headers)
        assert bad_resp.status_code == 400
        err_msg = bad_resp.json().get("detail") or bad_resp.json().get("message") or ""
        assert "归口" not in err_msg
        assert "SLA" not in err_msg

    # Transfer to HR_SERVICE (P2 -> 1h response / 8h resolve)
    tr_resp = client.post(
        f"/api/v1/tickets/{ticket_id}/action",
        json={"action": "transfer", "target_ticket_type": "HR_SERVICE", "comment": "转为行政后勤协助"},
        headers=mgr_it_headers,
    )
    assert tr_resp.status_code == 200
    tr_data = tr_resp.json()["data"]
    assert tr_data["created_at"] == old_created.strftime("%Y-%m-%d %H:%M:%S")
    assert tr_data["sla_stage"] == "response"
    assert tr_data["sla_is_overdue"] is False
    transfer_dt = _parse_utc_z(tr_data["last_transferred_at"])
    resp_dl = _parse_utc_z(tr_data["sla_response_deadline"])
    res_dl = _parse_utc_z(tr_data["sla_resolve_deadline"])
    assert resp_dl == transfer_dt + timedelta(seconds=3600)
    assert res_dl == transfer_dt + timedelta(seconds=28800)

    # Start processing in target department switches SLA stage to resolve anchored on started_at
    start_resp = client.post(
        f"/api/v1/tickets/{ticket_id}/action",
        json={"action": "start", "comment": "行政人事已接手"},
        headers=mgr_hr_headers,
    )
    assert start_resp.status_code == 200
    started_data = start_resp.json()["data"]
    assert started_data["sla_stage"] == "resolve"
    assert started_data["sla_is_overdue"] is False
    started_at_dt = datetime.strptime(started_data["started_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    assert _parse_utc_z(started_data["sla_resolve_deadline"]) == started_at_dt + timedelta(seconds=28800)


def test_ticket_transfer_rbac_matrix_and_headless_compat(client: TestClient):
    """Verifies RBAC matrix: current dept manager, admin, assignee, applicant allowed; unrelated manager/other employee 403; headless compat."""
    emp_rd_headers = _auth_header(client, "emp_rd")
    emp_other_headers = _auth_header(client, "employee")
    mgr_it_headers = _auth_header(client, "mgr_it")
    mgr_hr_headers = _auth_header(client, "mgr_hr")
    admin_headers = _auth_header(client, "admin")

    def _create_it_repair(title: str) -> str:
        resp = client.post(
            "/api/v1/tickets",
            json={
                "title": title,
                "description": f"{title}详情",
                "department": "IT",
                "ticket_type": "REPAIR",
                "priority": "P2",
            },
            headers=emp_rd_headers,
        )
        assert resp.status_code == 200
        return resp.json()["data"]["ticket_id"]

    # 1. Unrelated dept manager & non-applicant/non-assignee employee -> 403
    tid_1 = _create_it_repair("权限矩阵工单1")
    for bad_headers in (mgr_hr_headers, emp_other_headers):
        forbidden_resp = client.post(
            f"/api/v1/tickets/{tid_1}/action",
            json={"action": "transfer", "target_department": "HR", "comment": "越权转单"},
            headers=bad_headers,
        )
        assert forbidden_resp.status_code == 403
        msg = forbidden_resp.json()["message"]
        for bad_word in ("归口", "SLA", "manager", "admin", "employee"):
            assert bad_word not in msg

    # 2. Applicant (emp_rd) can transfer own active ticket
    app_tr = client.post(
        f"/api/v1/tickets/{tid_1}/action",
        json={"action": "transfer", "target_department": "CS", "target_ticket_type": "CS_SUPPORT"},
        headers=emp_rd_headers,
    )
    assert app_tr.status_code == 200
    assert "申请人 李娜 发起转移" in app_tr.json()["data"]["workflow_logs"][-1]["comment"]

    # 3. Assigned handler (employee) can view and transfer assigned ticket, then loses access once reassigned
    tid_2 = _create_it_repair("指派处理人转单工单")
    assert (
        client.post(
            f"/api/v1/tickets/{tid_2}/action",
            json={"action": "start", "assignee_username": "employee"},
            headers=mgr_it_headers,
        ).status_code
        == 200
    )
    emp_list = client.get("/api/v1/tickets", headers=emp_other_headers).json()["data"]
    assert any(item["ticket_id"] == tid_2 and "transfer" in item["allowed_actions"] for item in emp_list)
    assignee_tr = client.post(
        f"/api/v1/tickets/{tid_2}/action",
        json={"action": "transfer", "target_ticket_type": "HR_SERVICE", "comment": "需人事核实"},
        headers=emp_other_headers,
    )
    assert assignee_tr.status_code == 200
    assert assignee_tr.json()["data"]["assignee_username"] is None
    assignee_log = assignee_tr.json()["data"]["workflow_logs"][-1]
    assert assignee_log["actor_username"] == "employee"
    assert assignee_log["actor_name"] == "林小晴"
    assert assignee_log["reason"] == "需人事核实"
    assert assignee_log["comment"] == "由IT运维部（故障报修）转移至行政人事部（行政人事）：需人事核实"
    assert client.get(f"/api/v1/tickets/{tid_2}", headers=emp_other_headers).status_code == 403

    # Also verify assignee default comment when comment is omitted
    assert (
        client.post(
            f"/api/v1/tickets/{tid_2}/action",
            json={"action": "start", "assignee_username": "employee"},
            headers=mgr_hr_headers,
        ).status_code
        == 200
    )
    assignee_default_tr = client.post(
        f"/api/v1/tickets/{tid_2}/action",
        json={"action": "transfer", "target_ticket_type": "CS_SUPPORT"},
        headers=emp_other_headers,
    )
    assert assignee_default_tr.status_code == 200
    assert "当前处理人 林小晴 发起转移" in assignee_default_tr.json()["data"]["workflow_logs"][-1]["comment"]

    # 4. Admin override transfer across any department
    adm_tr = client.post(
        f"/api/v1/tickets/{tid_2}/action",
        json={"action": "transfer", "target_ticket_type": "FINANCE_REQUEST"},
        headers=admin_headers,
    )
    assert adm_tr.status_code == 200
    assert adm_tr.json()["data"]["department"] == "FINANCE"
    assert "系统管理员 周明辉 发起转移" in adm_tr.json()["data"]["workflow_logs"][-1]["comment"]

    # 5. Headless compatibility (user is None)
    tid_3 = _create_it_repair("无头转单兼容测试")
    headless_tr = client.post(
        f"/api/v1/tickets/{tid_3}/action",
        json={"action": "transfer", "target_ticket_type": "GENERAL", "target_department": "CS"},
    )
    assert headless_tr.status_code == 200
    h_log = headless_tr.json()["data"]["workflow_logs"][-1]
    assert h_log["actor_username"] == "system"
    assert h_log["actor_name"] == "系统管理员"
    assert h_log["actor_role"] == "admin"
    for bad_word in ("归口", "SLA", "manager", "admin", "employee"):
        assert bad_word not in h_log["comment"]

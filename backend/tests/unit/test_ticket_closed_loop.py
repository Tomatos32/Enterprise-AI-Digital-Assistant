"""Unit & Integration Tests for 6-Department Closed-Loop Tickets, RBAC & Cognitive Routing."""

import importlib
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
    compute_ticket_sla_fields,
    format_utc_iso,
    get_ticket_sla_durations,
)
from backend.db.session import Base, get_db
from backend.graph.nodes.router_node import router_node
from backend.graph.nodes.tool_node import tool_node
from backend.graph.state import AgentState
from backend.main import app
from backend.models.approval import Approval
from backend.models.ticket import Ticket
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
    assert t["allowed_actions"] == ["cancel"]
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
    "query, expected_dept, expected_type, expected_approval",
    [
        ("帮我申请借用一台IT备用机，出差用3天", "IT", "ASSET_LOAN", True),
        ("公司电脑一直蓝屏无法开机，帮我创建IT报修工单", "IT", "REPAIR", False),
        ("请帮我提交一个行政人事工单，需要开具在职证明并补打卡", "HR", "HR_SERVICE", False),
        ("我要申请超标住宿报销特批，昨晚客户接待酒店超出标准200元", "FINANCE", "FINANCE_REQUEST", True),
        ("请帮我提交一个安全合规工单：申请导出测试环境客户脱敏数据", "SECURITY", "SECURITY_REVIEW", True),
        ("有个VIP客户反馈系统交付延迟要求赔偿，提交客户售后升级工单", "CS", "CS_SUPPORT", False),
        ("新采购的一批显示器已到货，申请采购管理部组织到货验收并登记入库", "PROCUREMENT", "PROCUREMENT_SERVICE", True),
    ],
)
async def test_six_department_routing_and_slot_extraction(
    query: str,
    expected_dept: str,
    expected_type: str,
    expected_approval: bool,
):
    """Verifies operational 6-department routing to create_ticket and slot classification."""
    routed = await router_node({"messages": [HumanMessage(content=query)]})
    assert routed["intent"] == "tool", f"Query '{query}' got {routed}"
    assert routed["metadata"].get("tool_hint") == "create_ticket"

    slots_res = await extract_slots_for_tool("create_ticket", query, [HumanMessage(content=query)])
    assert slots_res.is_complete
    assert slots_res.slots["department"] == expected_dept
    assert slots_res.slots["ticket_type"] == expected_type
    assert slots_res.slots["requires_approval"] is expected_approval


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

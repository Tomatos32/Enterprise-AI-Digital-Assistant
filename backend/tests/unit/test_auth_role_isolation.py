"""Unit Tests for Issue-0056: JWT Auth, Role Switching, Chat & Approval RBAC Isolation."""

from datetime import datetime
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.api.v1.auth as auth_api_module
import backend.api.v1.approval as approval_api_module
import backend.api.v1.chat_ws as chat_ws_module
import backend.api.v1.workflow as workflow_api_module
from backend.db.session import Base, get_db
from backend.main import app
from backend.models.approval import Approval
from backend.models.chat import ChatMessage, ChatSession


TEST_DATABASE_URL = "sqlite:///:memory:"
test_engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


def override_get_db():
    """Yields isolated in-memory SQLite session for tests."""
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def isolated_db_and_overrides(monkeypatch):
    """Creates clean SQLite tables and cleanly restores dependency overrides after each test."""
    Base.metadata.create_all(bind=test_engine)
    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(chat_ws_module, "SessionLocal", TestingSessionLocal)
    workflow_api_module.MOCK_WECOM_MESSAGES.clear()
    yield
    Base.metadata.drop_all(bind=test_engine)
    app.dependency_overrides.clear()


@pytest.fixture
def client():
    return TestClient(app)


def _auth_header_for(client: TestClient, role_or_username: str) -> dict:
    resp = client.post("/api/v1/auth/switch-role", json={"username": role_or_username})
    assert resp.status_code == 200
    token = resp.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}", "_token": token}


def test_login_and_identities_metadata_have_no_secrets(client):
    """Tests standardized login fields and 9-account non-sensitive demo identity listing."""
    login_resp = client.post("/api/v1/auth/login", json={"username": "manager", "password": "manager123"})
    assert login_resp.status_code == 200
    login_data = login_resp.json()["data"]
    assert login_data["username"] == "manager"
    assert login_data["display_name"] == "陈志远"
    assert login_data["role"] == "manager"
    assert login_data["role_label"] == "部门主管"
    assert login_data["department"] == "采购管理部"
    assert login_data["department_code"] == "PROCUREMENT"
    assert "access_token" in login_data

    identities_resp = client.get("/api/v1/auth/identities")
    assert identities_resp.status_code == 200
    identities = identities_resp.json()["data"]
    assert len(identities) == 9
    usernames = {item["username"] for item in identities}
    assert usernames == {
        "employee",
        "emp_rd",
        "mgr_it",
        "mgr_hr",
        "manager",
        "mgr_finance",
        "mgr_security",
        "mgr_cs",
        "admin",
    }
    roles = {item["role"] for item in identities}
    assert roles == {"employee", "manager", "admin"}
    for item in identities:
        assert "password" not in item
        assert "hashed_password" not in item
        assert item["display_name"]
        assert item["department"]
        assert item["department_code"]
        assert item["role_label"]

    # Switching by role="manager" preserves canonical "manager" identity (陈志远)
    role_switch_resp = client.post("/api/v1/auth/switch-role", json={"role": "manager"})
    assert role_switch_resp.status_code == 200
    assert role_switch_resp.json()["data"]["username"] == "manager"
    assert role_switch_resp.json()["data"]["department_code"] == "PROCUREMENT"

    # Switching by explicit username resolves specific department manager
    it_switch_resp = client.post("/api/v1/auth/switch-role", json={"username": "mgr_it"})
    assert it_switch_resp.status_code == 200
    assert it_switch_resp.json()["data"]["display_name"] == "张伟"
    assert it_switch_resp.json()["data"]["department_code"] == "IT"


def test_switch_role_blocked_in_production_without_mock(client, monkeypatch):
    """Tests demo role switching is blocked in production mode when mock systems are disabled."""
    monkeypatch.setattr(auth_api_module.settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(auth_api_module.settings, "USE_MOCK_SYSTEMS", False)

    resp_list = client.get("/api/v1/auth/identities")
    assert resp_list.status_code == 403

    resp_switch = client.post("/api/v1/auth/switch-role", json={"role": "admin"})
    assert resp_switch.status_code == 403


def test_chat_session_isolation_by_bearer_token(client):
    """Tests per-user session ownership enforcement when Bearer token is provided."""
    emp_auth = _auth_header_for(client, "employee")
    mgr_auth = _auth_header_for(client, "manager")
    emp_headers = {"Authorization": emp_auth["Authorization"]}
    mgr_headers = {"Authorization": mgr_auth["Authorization"]}

    # Employee creates a session (even if passing spoofed user_id, token identity wins)
    create_resp = client.post(
        "/api/v1/chat/sessions",
        json={"title": "员工个人制度咨询", "user_id": "manager"},
        headers=emp_headers,
    )
    assert create_resp.status_code == 200
    emp_session = create_resp.json()
    assert emp_session["user_id"] == "employee"
    emp_sid = emp_session["session_id"]

    # Manager creates a session
    mgr_create = client.post(
        "/api/v1/chat/sessions",
        json={"title": "主管预算复核", "user_id": "manager"},
        headers=mgr_headers,
    )
    assert mgr_create.status_code == 200
    mgr_sid = mgr_create.json()["session_id"]

    # Listing sessions isolates strictly by authenticated user even with spoofed query param
    emp_list = client.get("/api/v1/chat/sessions?user_id=manager", headers=emp_headers)
    assert emp_list.status_code == 200
    emp_ids = {s["session_id"] for s in emp_list.json()}
    assert emp_sid in emp_ids
    assert mgr_sid not in emp_ids

    # Cross-user access / rename / delete / abort -> 403 PermissionDenied
    assert client.get(f"/api/v1/chat/sessions/{mgr_sid}/messages", headers=emp_headers).status_code == 403
    assert client.put(
        f"/api/v1/chat/sessions/{mgr_sid}/title",
        json={"title": "越权篡改"},
        headers=emp_headers,
    ).status_code == 403
    assert client.delete(f"/api/v1/chat/sessions/{mgr_sid}", headers=emp_headers).status_code == 403
    assert client.post("/api/v1/chat/abort", json={"thread_id": mgr_sid}, headers=emp_headers).status_code == 403

    # Owner can still read and rename their own session
    assert client.get(f"/api/v1/chat/sessions/{emp_sid}/messages", headers=emp_headers).status_code == 200


def test_websocket_token_validation_and_cross_user_isolation(client):
    """Tests WebSocket ?token= validation and cross-user session write blocking."""
    with client.websocket_connect("/api/v1/ws/chat/ws_bad_tok?token=invalid.jwt.token") as ws:
        err_frame = ws.receive_json()
        assert err_frame["type"] == "error"
        assert err_frame["status"] == 401

    # Seed a manager-owned session
    db = TestingSessionLocal()
    try:
        db.add(ChatSession(session_id="sess_mgr_private", user_id="manager", title="主管私有会话"))
        db.add(ChatMessage(session_id="sess_mgr_private", role="user", content="预算讨论"))
        db.commit()
    finally:
        db.close()

    emp_auth = _auth_header_for(client, "employee")
    emp_token = emp_auth["_token"]

    with client.websocket_connect(f"/api/v1/ws/chat/ws_emp?token={emp_token}") as ws:
        ws.send_json({
            "message": "尝试写入主管私有会话",
            "thread_id": "thread_iso_001",
            "session_id": "sess_mgr_private",
            "user_id": "manager",
        })
        frame = ws.receive_json()
        assert frame["type"] == "error"
        assert frame["status"] == 403


def test_approval_rbac_and_dynamic_approver_attribution(client, monkeypatch):
    """Tests employee blocking on approval APIs and dynamic approver signature for manager."""
    # Seed a pending approval
    db = TestingSessionLocal()
    try:
        db.add(
            Approval(
                approval_id="APP-TEST-5601",
                thread_id="thread_app_5601",
                item_name="高性能工作站",
                quantity=1,
                unit_price=18000.0,
                total_price=18000.0,
                department="人力资源部",
                reason="业务数据分析",
                status="PENDING",
                created_at=datetime.utcnow(),
            )
        )
        db.commit()
    finally:
        db.close()

    async def fake_graph_ainvoke(*args, **kwargs):
        return {"status": "Resumed"}

    monkeypatch.setattr(approval_api_module.graph, "ainvoke", fake_graph_ainvoke)

    emp_headers = {"Authorization": _auth_header_for(client, "employee")["Authorization"]}
    mgr_headers = {"Authorization": _auth_header_for(client, "manager")["Authorization"]}

    # Employee is blocked from viewing pending approvals, listing all, or acting
    assert client.get("/api/v1/approval/pending", headers=emp_headers).status_code == 403
    assert client.get("/api/v1/approval/list", headers=emp_headers).status_code == 403
    assert client.post(
        "/api/v1/approval/action",
        json={"approval_id": "APP-TEST-5601", "action": "approve", "comment": "越权审批"},
        headers=emp_headers,
    ).status_code == 403

    # Manager can view list & approve with dynamic attribution
    list_resp = client.get("/api/v1/approval/list", headers=mgr_headers)
    assert list_resp.status_code == 200
    assert list_resp.json()["count"] == 1

    act_resp = client.post(
        "/api/v1/approval/action",
        json={"approval_id": "APP-TEST-5601", "action": "approve", "comment": "同意采购"},
        headers=mgr_headers,
    )
    assert act_resp.status_code == 200
    body = act_resp.json()
    assert body["status"] == "SUCCESS"
    assert body["db_status"] == "APPROVED"
    assert "陈志远" in body["approver"]
    assert "采购管理部" in body["approver"]

    assert len(workflow_api_module.MOCK_WECOM_MESSAGES) == 1
    wecom_content = workflow_api_module.MOCK_WECOM_MESSAGES[0]["card"]["markdown"]["content"]
    assert "陈志远" in wecom_content
    assert "系统主管" not in wecom_content

    # Admin can inspect approval queue and admin-only route; manager cannot access admin-only route
    adm_headers = {"Authorization": _auth_header_for(client, "admin")["Authorization"]}
    assert client.get("/api/v1/approval/pending", headers=adm_headers).status_code == 200
    assert client.get("/api/v1/auth/admin-only", headers=adm_headers).status_code == 200
    assert client.get("/api/v1/auth/admin-only", headers=mgr_headers).status_code == 403


def test_headless_backward_compatibility_without_bearer_token(client):
    """Preserves unauthenticated headless compatibility for legacy tests and scripts."""
    create_resp = client.post("/api/v1/chat/sessions", json={"title": "无头兼容会话", "user_id": "u_legacy"})
    assert create_resp.status_code == 200
    assert create_resp.json()["user_id"] == "u_legacy"

    list_resp = client.get("/api/v1/chat/sessions?user_id=u_legacy")
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1

    pending_resp = client.get("/api/v1/approval/pending")
    assert pending_resp.status_code == 200
    assert pending_resp.json()["status"] == "SUCCESS"


def test_personal_approval_tracking_and_approver_metadata(client, monkeypatch):
    """Tests GET /api/v1/approval/mine isolation and approver attribution persistence."""
    db = TestingSessionLocal()
    try:
        db.add_all(
            [
                Approval(
                    approval_id="APP-MINE-01",
                    thread_id="thread_mine_01",
                    item_name="MacBook Pro 16",
                    quantity=1,
                    unit_price=18000.0,
                    total_price=18000.0,
                    department="研发部",
                    reason="核心开发工作站",
                    status="PENDING",
                    applicant_username="emp_rd",
                    applicant_name="李娜",
                    created_at=datetime.utcnow(),
                ),
                Approval(
                    approval_id="APP-OTHER-02",
                    thread_id="thread_other_02",
                    item_name="人体工学椅",
                    quantity=2,
                    unit_price=4000.0,
                    total_price=8000.0,
                    department="人力资源部",
                    reason="办公座椅更新",
                    status="PENDING",
                    applicant_username="employee",
                    applicant_name="林小晴",
                    created_at=datetime.utcnow(),
                ),
            ]
        )
        db.commit()
    finally:
        db.close()

    async def fake_graph_ainvoke(*args, **kwargs):
        return {"status": "Resumed"}

    monkeypatch.setattr(approval_api_module.graph, "ainvoke", fake_graph_ainvoke)

    # Unauthenticated /approval/mine requires JWT -> 401
    assert client.get("/api/v1/approval/mine").status_code == 401

    emp_rd_headers = {"Authorization": _auth_header_for(client, "emp_rd")["Authorization"]}
    emp_headers = {"Authorization": _auth_header_for(client, "employee")["Authorization"]}
    mgr_headers = {"Authorization": _auth_header_for(client, "manager")["Authorization"]}

    # emp_rd still receives 403 on /pending, /list, /action
    assert client.get("/api/v1/approval/pending", headers=emp_rd_headers).status_code == 403
    assert client.get("/api/v1/approval/list", headers=emp_rd_headers).status_code == 403
    assert client.post(
        "/api/v1/approval/action",
        json={"approval_id": "APP-MINE-01", "action": "approve"},
        headers=emp_rd_headers,
    ).status_code == 403

    # /mine isolates strictly to current user's own submissions
    rd_mine = client.get("/api/v1/approval/mine", headers=emp_rd_headers)
    assert rd_mine.status_code == 200
    assert rd_mine.json()["count"] == 1
    assert rd_mine.json()["data"][0]["approval_id"] == "APP-MINE-01"

    emp_mine = client.get("/api/v1/approval/mine", headers=emp_headers)
    assert emp_mine.status_code == 200
    assert emp_mine.json()["count"] == 1
    assert emp_mine.json()["data"][0]["approval_id"] == "APP-OTHER-02"

    # Manager approves APP-MINE-01 with comment -> persisted for originator tracking
    act_resp = client.post(
        "/api/v1/approval/action",
        json={"approval_id": "APP-MINE-01", "action": "approve", "comment": "同意研发工作站采购"},
        headers=mgr_headers,
    )
    assert act_resp.status_code == 200

    rd_mine_after = client.get("/api/v1/approval/mine", headers=emp_rd_headers).json()["data"][0]
    assert rd_mine_after["status"] == "APPROVED"
    assert rd_mine_after["approver_username"] == "manager"
    assert rd_mine_after["approver_name"] == "陈志远"
    assert rd_mine_after["comment"] == "同意研发工作站采购"


def test_users_db_backed_auth_no_mock_users_db_and_emp1003_guard(client):
    """Verifies MOCK_USERS_DB removal, DB-backed auth/seed idempotency, and EMP-1003 login block."""
    import backend.adapters.mock_impl as mock_impl_module
    import backend.api.v1.tickets as tickets_api_module
    import backend.core.rbac as rbac_module
    from backend.core.rbac import resolve_user_from_token
    from backend.core.security import create_access_token
    from backend.models.user import User

    for mod in (rbac_module, auth_api_module, tickets_api_module, mock_impl_module):
        assert not hasattr(mod, "MOCK_USERS_DB"), f"MOCK_USERS_DB must be removed from {mod.__name__}"

    # Unseeded DB auto-seeds idempotently on /identities
    resp = client.get("/api/v1/auth/identities")
    assert resp.status_code == 200
    assert "hashed_password" not in resp.text

    with TestingSessionLocal() as db:
        assert db.query(User).count() == 10
        emp_1003 = db.query(User).filter(User.employee_id == "EMP-1003").first()
        assert emp_1003 is not None
        assert emp_1003.username is None
        assert emp_1003.hashed_password is None

        # Minimal JWT claims enrich cleanly from DB users table
        minimal_tok = create_access_token({"sub": "mgr_it", "role": "manager"})
        resolved = resolve_user_from_token(minimal_tok, db=db)
        assert resolved.display_name == "张伟"
        assert resolved.department == "IT运维部"
        assert resolved.department_code == "IT"
        assert resolved.role_label == "IT运维主管"

    # Directory-only / empty username cannot login
    assert client.post("/api/v1/auth/login", json={"username": "", "password": ""}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"username": "EMP-1003", "password": "emp123"}).status_code == 401



"""Unit & Integration Tests for Real DB Saga Orchestrator, LIFO Compensation & Approval Flows."""

from datetime import datetime
import importlib
import json
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.adapters.mock_impl as mock_impl_module
import backend.api.v1.approval as approval_api_module
import backend.core.saga_orchestrator as saga_module
from backend.core.saga_orchestrator import (
    ApprovalRejectedError,
    InsufficientStockError,
    SagaExecutionError,
    SagaOrchestrator,
    SagaStatus,
    compensate_rejected_approval,
    erp_cancel_purchase_step,
    erp_create_purchase_step,
    erp_deduct_inventory_step,
    erp_restore_inventory_step,
    execute_procurement_saga,
    oa_cancel_procurement_ticket_step,
    oa_create_procurement_ticket_step,
)
import backend.db.session as db_session_module
from backend.db.seed import seed_initial_data
from backend.db.session import Base, get_db
from backend.graph.checkpointer import SQLAlchemyCheckpointSaver
from backend.graph.state import AgentState
from backend.graph.workflow import build_graph
from backend.main import app
from backend.models.approval import Approval
from backend.models.inventory import Inventory
from backend.models.purchase import Purchase
from backend.models.ticket import Ticket
from backend.tools.impl import create_purchase

approval_node_module = importlib.import_module("backend.graph.nodes.approval_node")

TEST_DATABASE_URL = "sqlite:///:memory:"
test_engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


@event.listens_for(test_engine, "connect")
def _set_sqlite_fk(dbapi_conn, _conn_record):
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def isolated_saga_db(monkeypatch: pytest.MonkeyPatch):
    """Provides clean FK-enforced SQLite DB with seeded users/inventory per test."""
    orig_overrides = dict(app.dependency_overrides)
    Base.metadata.create_all(bind=test_engine)
    monkeypatch.setattr(db_session_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(saga_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(approval_node_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(approval_api_module, "SessionLocal", TestingSessionLocal, raising=False)
    monkeypatch.setattr(mock_impl_module, "SessionLocal", TestingSessionLocal)
    app.dependency_overrides[get_db] = override_get_db

    with TestingSessionLocal() as db:
        seed_initial_data(db)

    yield TestingSessionLocal

    app.dependency_overrides.clear()
    app.dependency_overrides.update(orig_overrides)
    Base.metadata.drop_all(bind=test_engine)


def _seed_pending_approval(
    SessionFactory,
    *,
    approval_id: str = "APP-SAGA-001",
    thread_id: str = "thr_saga_001",
    item_name: str = "MacBook Pro 16",
    quantity: int = 2,
    unit_price: float = 22999.0,
    department: str = "研发部",
    applicant_username: str = "emp_rd",
) -> None:
    with SessionFactory() as db:
        db.add(
            Approval(
                approval_id=approval_id,
                thread_id=thread_id,
                item_name=item_name,
                quantity=quantity,
                unit_price=unit_price,
                total_price=round(quantity * unit_price, 2),
                department=department,
                reason="研发设备采购",
                status="PENDING",
                applicant_username=applicant_username,
                applicant_name="李娜",
                created_at=datetime.utcnow(),
            )
        )
        db.commit()


def test_saga_module_has_no_mock_enterprise_symbols():
    """Verifies legacy mock globals and functions are removed from saga_orchestrator."""
    removed_symbols = (
        "EnterpriseSystemState",
        "mock_enterprise_systems",
        "erp_lock_inventory",
        "erp_unlock_inventory",
        "finance_deduct_budget",
        "finance_refund_budget",
        "oa_create_ticket",
        "oa_cancel_ticket",
    )
    for sym in removed_symbols:
        assert not hasattr(saga_module, sym), f"Legacy mock symbol {sym} must be removed"

    for required in (
        SagaOrchestrator,
        SagaStatus,
        SagaExecutionError,
        ApprovalRejectedError,
        InsufficientStockError,
        execute_procurement_saga,
        compensate_rejected_approval,
    ):
        assert required is not None


@pytest.mark.asyncio
async def test_procurement_saga_forward_commit_real_db(isolated_saga_db):
    """Verifies forward Saga atomically deducts stock, creates Ticket & Purchase, and links Approval."""
    _seed_pending_approval(isolated_saga_db, approval_id="APP-FWD-001", item_name="MacBook Pro 16", quantity=2)

    res = await execute_procurement_saga(
        approval_id="APP-FWD-001",
        item_name="MacBook Pro 16",
        quantity=2,
        unit_price=22999.0,
        department="研发部",
        reason="核心开发笔记本",
        applicant_username="emp_rd",
        applicant_name="李娜",
        approver_username="manager",
        approver_name="陈志远",
        approval_comment="批准采购",
    )

    assert res["status"] == "SUCCESS"
    assert res["saga_status"] == SagaStatus.SUCCESS.value
    assert res["stock_deducted"] is True
    assert res["item_id"] == "DEV-001"
    assert res["purchase_id"].startswith("PO-")
    assert res["ticket_id"].startswith("TICK-")

    with isolated_saga_db() as db:
        inv = db.query(Inventory).filter(Inventory.item_id == "DEV-001").first()
        assert inv is not None and inv.stock == 10

        ticket = db.query(Ticket).filter(Ticket.ticket_id == res["ticket_id"]).first()
        assert ticket is not None
        assert ticket.status == "APPROVED"
        assert ticket.ticket_type == "PROCUREMENT_SERVICE"
        assert ticket.department == "PROCUREMENT"
        assert ticket.applicant_employee_id == "EMP-1002"
        logs = json.loads(ticket.workflow_logs or "[]")
        assert [entry["action"] for entry in logs] == ["create", "approve"]

        po = db.query(Purchase).filter(Purchase.purchase_id == res["purchase_id"]).first()
        assert po is not None
        assert po.item_id == "DEV-001"
        assert po.ticket_id == ticket.ticket_id
        assert po.approval_status == "APPROVED_BY_SUPERVISOR"

        app_obj = db.query(Approval).filter(Approval.approval_id == "APP-FWD-001").first()
        assert app_obj is not None
        assert app_obj.status == "APPROVED"
        assert app_obj.purchase_id == po.purchase_id
        assert app_obj.ticket_id == ticket.ticket_id


@pytest.mark.asyncio
async def test_procurement_saga_catalog_absent_item_succeeds(isolated_saga_db):
    """Items not present in inventories catalog (e.g. 工作站) skip stock ops without crashing."""
    _seed_pending_approval(
        isolated_saga_db,
        approval_id="APP-ABSENT-001",
        item_name="工作站",
        quantity=1,
        unit_price=18000.0,
    )

    res = await execute_procurement_saga(
        approval_id="APP-ABSENT-001",
        item_name="工作站",
        quantity=1,
        unit_price=18000.0,
        department="研发部",
        reason="算法训练工作站",
        applicant_username="emp_rd",
    )

    assert res["status"] == "SUCCESS"
    assert res["item_id"] is None
    assert res["stock_deducted"] is False

    with isolated_saga_db() as db:
        po = db.query(Purchase).filter(Purchase.purchase_id == res["purchase_id"]).first()
        assert po is not None
        assert po.item_id is None
        assert po.ticket_id == res["ticket_id"]
        app_obj = db.query(Approval).filter(Approval.approval_id == "APP-ABSENT-001").first()
        assert app_obj is not None
        assert app_obj.status == "APPROVED"
        assert app_obj.purchase_id == po.purchase_id
        assert app_obj.ticket_id == res["ticket_id"]


@pytest.mark.asyncio
async def test_procurement_saga_insufficient_stock_fails_cleanly(isolated_saga_db):
    """Insufficient stock fails Step 1 cleanly with zero partial writes and Approval=FAILED."""
    with isolated_saga_db() as db:
        inv = db.query(Inventory).filter(Inventory.item_id == "DEV-001").first()
        assert inv is not None
        inv.stock = 1
        db.commit()

    _seed_pending_approval(
        isolated_saga_db,
        approval_id="APP-SHORT-001",
        item_name="MacBook Pro 16",
        quantity=3,
        unit_price=22999.0,
    )

    with pytest.raises(SagaExecutionError) as exc_info:
        await execute_procurement_saga(
            approval_id="APP-SHORT-001",
            item_name="MacBook Pro 16",
            quantity=3,
            unit_price=22999.0,
            department="研发部",
            applicant_username="emp_rd",
        )

    assert isinstance(exc_info.value.original_error, InsufficientStockError)

    with isolated_saga_db() as db:
        inv = db.query(Inventory).filter(Inventory.item_id == "DEV-001").first()
        assert inv is not None and inv.stock == 1
        assert db.query(Ticket).count() == 0
        assert db.query(Purchase).count() == 0
        app_obj = db.query(Approval).filter(Approval.approval_id == "APP-SHORT-001").first()
        assert app_obj is not None
        assert app_obj.status == "FAILED"


@pytest.mark.asyncio
async def test_procurement_saga_injected_failure_lifo_compensates(
    isolated_saga_db,
    monkeypatch: pytest.MonkeyPatch,
):
    """Failure at Step 3 cancels Step 2 Ticket and restores Step 1 stock in strict LIFO order."""
    _seed_pending_approval(
        isolated_saga_db,
        approval_id="APP-FAIL-001",
        item_name="MacBook Pro 16",
        quantity=3,
        unit_price=22999.0,
    )

    compensation_order = []
    orig_cancel_ticket = oa_cancel_procurement_ticket_step
    orig_restore_inv = erp_restore_inventory_step

    def spy_cancel_ticket(ctx):
        compensation_order.append("oa_cancel_ticket")
        return orig_cancel_ticket(ctx)

    def spy_restore_inv(ctx):
        compensation_order.append("erp_restore_inventory")
        return orig_restore_inv(ctx)

    def failing_create_purchase(_ctx):
        raise TimeoutError("Simulated ERP database timeout")

    monkeypatch.setattr(saga_module, "oa_cancel_procurement_ticket_step", spy_cancel_ticket)
    monkeypatch.setattr(saga_module, "erp_restore_inventory_step", spy_restore_inv)
    monkeypatch.setattr(saga_module, "erp_create_purchase_step", failing_create_purchase)

    with pytest.raises(SagaExecutionError) as exc_info:
        await execute_procurement_saga(
            approval_id="APP-FAIL-001",
            item_name="MacBook Pro 16",
            quantity=3,
            unit_price=22999.0,
            department="研发部",
            applicant_username="emp_rd",
        )

    assert isinstance(exc_info.value.original_error, TimeoutError)
    assert compensation_order == ["oa_cancel_ticket", "erp_restore_inventory"]

    with isolated_saga_db() as db:
        inv = db.query(Inventory).filter(Inventory.item_id == "DEV-001").first()
        assert inv is not None and inv.stock == 12
        tickets = db.query(Ticket).all()
        assert len(tickets) == 1
        assert tickets[0].status == "CANCELLED"
        logs = json.loads(tickets[0].workflow_logs or "[]")
        assert logs[-1]["action"] == "cancel"
        assert db.query(Purchase).count() == 0
        app_obj = db.query(Approval).filter(Approval.approval_id == "APP-FAIL-001").first()
        assert app_obj is not None
        assert app_obj.status == "FAILED"
        assert app_obj.purchase_id is None


@pytest.mark.asyncio
async def test_saga_four_step_rollback_and_idempotent_compensation(isolated_saga_db):
    """Verifies LIFO rollback across all 3 DB steps and strict compensation idempotency."""
    _seed_pending_approval(
        isolated_saga_db,
        approval_id="APP-IDEMP-001",
        item_name="ThinkPad X1 Carbon",
        quantity=2,
        unit_price=14999.0,
    )

    saga = SagaOrchestrator(saga_id="saga_four_step_lifo")
    order = []

    def step4_reject(_ctx):
        raise ApprovalRejectedError("Budget freeze denied by compliance")

    saga.add_step(
        "erp_deduct",
        erp_deduct_inventory_step,
        lambda c: (order.append("restore_inv"), erp_restore_inventory_step(c))[1],
    )
    saga.add_step(
        "oa_ticket",
        oa_create_procurement_ticket_step,
        lambda c: (order.append("cancel_ticket"), oa_cancel_procurement_ticket_step(c))[1],
    )
    saga.add_step(
        "erp_purchase",
        erp_create_purchase_step,
        lambda c: (order.append("cancel_purchase"), erp_cancel_purchase_step(c))[1],
    )
    saga.add_step("compliance_gate", step4_reject, lambda _c: None)

    ctx = {
        "approval_id": "APP-IDEMP-001",
        "item_name": "ThinkPad X1 Carbon",
        "quantity": 2,
        "unit_price": 14999.0,
        "total_price": 29998.0,
        "department": "研发部",
        "applicant_username": "emp_rd",
    }

    with pytest.raises(SagaExecutionError) as exc_info:
        await saga.execute(ctx)

    assert isinstance(exc_info.value.original_error, ApprovalRejectedError)
    assert saga.status == SagaStatus.COMPENSATED
    assert order == ["cancel_purchase", "cancel_ticket", "restore_inv"]

    with isolated_saga_db() as db:
        inv = db.query(Inventory).filter(Inventory.item_id == "DEV-004").first()
        assert inv is not None and inv.stock == 15
        po = db.query(Purchase).first()
        assert po is not None and po.approval_status == "CANCELLED"
        ticket = db.query(Ticket).first()
        assert ticket is not None and ticket.status == "CANCELLED"

        # Repeated step-level compensations are idempotent
        assert oa_cancel_procurement_ticket_step({"ticket_id": ticket.ticket_id}).get("already_cancelled") is True
        assert erp_cancel_purchase_step({"purchase_id": po.purchase_id}).get("already_cancelled") is True

    # Repeated compensate_rejected_approval must never double-restore stock
    first_comp = compensate_rejected_approval(approval_id="APP-IDEMP-001", reason="测试驳回")
    second_comp = compensate_rejected_approval(approval_id="APP-IDEMP-001", reason="重复驳回")
    assert first_comp["status"] == "REJECTED"
    assert first_comp["compensated"] is False  # Already cancelled above
    assert second_comp["compensated"] is False
    with isolated_saga_db() as db:
        inv = db.query(Inventory).filter(Inventory.item_id == "DEV-004").first()
        assert inv is not None and inv.stock == 15


def test_small_purchase_decrements_stock_and_rejects_shortage(isolated_saga_db):
    """<=5000 CNY create_purchase atomically decrements stock, links item_id, and rejects shortages."""
    ok = create_purchase(
        item_name="Logitech MX Master 3S",
        quantity=5,
        unit_price=699.0,
        department="研发部",
        reason="研发外设补充",
    )
    assert ok["status"] == "SUCCESS"
    assert ok["approval_status"] == "AUTO_APPROVED"
    assert ok["item_id"] == "DEV-005"

    with isolated_saga_db() as db:
        inv = db.query(Inventory).filter(Inventory.item_id == "DEV-005").first()
        assert inv is not None and inv.stock == 40
        po = db.query(Purchase).filter(Purchase.purchase_id == ok["purchase_id"]).first()
        assert po is not None and po.item_id == "DEV-005"

    short = create_purchase(
        item_name="Logitech MX Master 3S",
        quantity=999,
        unit_price=1.0,
        department="研发部",
        reason="超量测试",
    )
    assert short["status"] == "ERROR"
    with isolated_saga_db() as db:
        inv = db.query(Inventory).filter(Inventory.item_id == "DEV-005").first()
        assert inv is not None and inv.stock == 40
        assert db.query(Purchase).count() == 1


@pytest.mark.asyncio
async def test_api_approval_approve_reject_and_shortage_end_to_end(
    isolated_saga_db,
    monkeypatch: pytest.MonkeyPatch,
):
    """Tests interrupt -> no Ticket before resume -> approve Saga / reject / shortage via API."""
    test_graph = build_graph(checkpointer=SQLAlchemyCheckpointSaver(redis_cache_enabled=False))
    monkeypatch.setattr(approval_api_module, "graph", test_graph)
    client = TestClient(app)

    mgr_token = client.post("/api/v1/auth/switch-role", json={"username": "manager"}).json()["data"]["access_token"]
    emp_token = client.post("/api/v1/auth/switch-role", json={"username": "emp_rd"}).json()["data"]["access_token"]
    mgr_headers = {"Authorization": f"Bearer {mgr_token}"}
    emp_headers = {"Authorization": f"Bearer {emp_token}"}

    # 1. Approve flow (>5000 CNY): no Ticket/Purchase before interrupt resume
    thr_ok = "thr_e2e_ok_001"
    state_ok: AgentState = {
        "messages": [HumanMessage(content="申请采购 2 台 MacBook Pro 16，单价 22999 元")],
        "user_id": "emp_rd",
        "intent": "approval",
        "metadata": {
            "thread_id": thr_ok,
            "display_name": "李娜",
            "purchase_args": {
                "item_name": "MacBook Pro 16",
                "quantity": 2,
                "unit_price": 22999.0,
                "department": "研发部",
                "reason": "研发团队扩容",
            },
        },
    }
    await test_graph.ainvoke(state_ok, config={"configurable": {"thread_id": thr_ok}})

    with isolated_saga_db() as db:
        app_ok = db.query(Approval).filter(Approval.thread_id == thr_ok).first()
        assert app_ok is not None and app_ok.status == "PENDING"
        assert db.query(Ticket).count() == 0
        assert db.query(Purchase).count() == 0
        aid_ok = app_ok.approval_id

    resp_ok = client.post(
        "/api/v1/approval/action",
        json={"approval_id": aid_ok, "action": "approve", "comment": "同意采购"},
        headers=mgr_headers,
    )
    assert resp_ok.status_code == 200
    body_ok = resp_ok.json()
    assert body_ok["status"] == "SUCCESS"
    assert body_ok["db_status"] == "APPROVED"
    assert body_ok["purchase_id"].startswith("PO-")
    assert body_ok["ticket_id"].startswith("TICK-")

    mine_ok = client.get("/api/v1/approval/mine", headers=emp_headers).json()["data"][0]
    assert mine_ok["purchase_id"] == body_ok["purchase_id"]
    assert mine_ok["ticket_id"] == body_ok["ticket_id"]

    with isolated_saga_db() as db:
        inv = db.query(Inventory).filter(Inventory.item_id == "DEV-001").first()
        assert inv is not None and inv.stock == 10

    # 2. Reject flow: Approval=REJECTED, zero Ticket/Purchase created, stock untouched
    thr_rej = "thr_e2e_rej_001"
    state_rej: AgentState = {
        "messages": [HumanMessage(content="申请采购 1 台 MacBook Pro 16，单价 22999 元")],
        "user_id": "emp_rd",
        "intent": "approval",
        "metadata": {
            "thread_id": thr_rej,
            "display_name": "李娜",
            "purchase_args": {
                "item_name": "MacBook Pro 16",
                "quantity": 1,
                "unit_price": 22999.0,
                "department": "研发部",
                "reason": "预算待定",
            },
        },
    }
    await test_graph.ainvoke(state_rej, config={"configurable": {"thread_id": thr_rej}})
    with isolated_saga_db() as db:
        aid_rej = db.query(Approval).filter(Approval.thread_id == thr_rej).first().approval_id

    resp_rej = client.post(
        "/api/v1/approval/action",
        json={"approval_id": aid_rej, "action": "reject", "comment": "暂缓采购"},
        headers=mgr_headers,
    )
    assert resp_rej.status_code == 200
    assert resp_rej.json()["db_status"] == "REJECTED"
    assert resp_rej.json()["purchase_id"] is None
    assert resp_rej.json()["ticket_id"] is None
    with isolated_saga_db() as db:
        assert db.query(Ticket).count() == 1
        assert db.query(Purchase).count() == 1
        inv = db.query(Inventory).filter(Inventory.item_id == "DEV-001").first()
        assert inv is not None and inv.stock == 10

    # 3. Stock shortage between interrupt and approve -> Saga fails & Approval=FAILED
    thr_short = "thr_e2e_short_001"
    state_short: AgentState = {
        "messages": [HumanMessage(content="申请采购 20 台 MacBook Pro 16，单价 22999 元")],
        "user_id": "emp_rd",
        "intent": "approval",
        "metadata": {
            "thread_id": thr_short,
            "display_name": "李娜",
            "purchase_args": {
                "item_name": "MacBook Pro 16",
                "quantity": 20,
                "unit_price": 22999.0,
                "department": "研发部",
                "reason": "批量采购",
            },
        },
    }
    await test_graph.ainvoke(state_short, config={"configurable": {"thread_id": thr_short}})
    with isolated_saga_db() as db:
        aid_short = db.query(Approval).filter(Approval.thread_id == thr_short).first().approval_id

    resp_short = client.post(
        "/api/v1/approval/action",
        json={"approval_id": aid_short, "action": "approve", "comment": "尝试批准"},
        headers=mgr_headers,
    )
    assert resp_short.status_code == 200
    assert resp_short.json()["status"] == "FAILED"
    assert resp_short.json()["db_status"] == "FAILED"
    with isolated_saga_db() as db:
        inv = db.query(Inventory).filter(Inventory.item_id == "DEV-001").first()
        assert inv is not None and inv.stock == 10
        assert db.query(Approval).filter(Approval.approval_id == aid_short).first().status == "FAILED"

    # 4. Pre-linked Approval rejected via API triggers compensation idempotently
    with isolated_saga_db() as db:
        inv = db.query(Inventory).filter(Inventory.item_id == "DEV-001").first()
        assert inv is not None
        inv.stock = 8
        db.add(
            Ticket(
                ticket_id="TICK-PRE-001",
                title="预关联采购单",
                description="测试预关联驳回补偿",
                ticket_type="PROCUREMENT_SERVICE",
                requires_approval=True,
                priority="P2",
                department="PROCUREMENT",
                status="PENDING_APPROVAL",
                applicant_username="emp_rd",
            )
        )
        db.flush()
        db.add(
            Purchase(
                purchase_id="PO-PRE-001",
                item_id="DEV-001",
                ticket_id="TICK-PRE-001",
                applicant_username="emp_rd",
                item_name="MacBook Pro 16",
                quantity=2,
                unit_price=22999.0,
                total_price=45998.0,
                department="研发部",
                approval_status="PENDING_SUPERVISOR_APPROVAL",
            )
        )
        db.flush()
        db.add(
            Approval(
                approval_id="APP-PRE-001",
                thread_id="thr_prelinked_rej",
                purchase_id="PO-PRE-001",
                ticket_id="TICK-PRE-001",
                item_name="MacBook Pro 16",
                quantity=2,
                unit_price=22999.0,
                total_price=45998.0,
                department="研发部",
                status="PENDING",
                applicant_username="emp_rd",
            )
        )
        db.commit()

    resp_pre = client.post(
        "/api/v1/approval/action",
        json={"approval_id": "APP-PRE-001", "action": "reject", "comment": "驳回并补偿预关联单据"},
        headers=mgr_headers,
    )
    assert resp_pre.status_code == 200
    assert resp_pre.json()["db_status"] == "REJECTED"
    with isolated_saga_db() as db:
        inv = db.query(Inventory).filter(Inventory.item_id == "DEV-001").first()
        assert inv is not None and inv.stock == 10
        assert db.query(Purchase).filter(Purchase.purchase_id == "PO-PRE-001").first().approval_status == "CANCELLED"
        assert db.query(Ticket).filter(Ticket.ticket_id == "TICK-PRE-001").first().status == "CANCELLED"
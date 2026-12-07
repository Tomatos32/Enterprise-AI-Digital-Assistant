"""Saga Orchestrator for Distributed Long Transactions and Multi-System Rollback.

Provides Orchestrator-based Saga coordination for enterprise multi-system writes
(ERP inventory/purchases, OA tickets, HITL approvals) on MySQL 8.4 / SQLAlchemy,
supporting LIFO reverse compensation, failure isolation, and idempotent rollback.
"""

import asyncio
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
import inspect
import json
import logging
import random
import sys
from typing import Any, Callable, ContextManager, Dict, Generator, List, Optional
import uuid

from sqlalchemy.orm import Session

from backend.core.departments import TICKET_SLA_METRICS
import backend.db.session as db_session
from backend.models.approval import Approval
from backend.models.inventory import Inventory
from backend.models.purchase import Purchase
from backend.models.ticket import Ticket
from backend.models.user import User

logger = logging.getLogger(__name__)
_ORIGINAL_SESSION_LOCAL = db_session.SessionLocal
SessionLocal = _ORIGINAL_SESSION_LOCAL


class SagaStatus(str, Enum):
    """Saga execution status lifecycle."""
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    COMPENSATING = "COMPENSATING"
    COMPENSATED = "COMPENSATED"
    FAILED = "FAILED"


class SagaExecutionError(Exception):
    """Exception raised when a Saga step fails."""
    def __init__(self, step_name: str, original_error: Exception):
        super().__init__(f"Step '{step_name}' failed: {original_error}")
        self.step_name = step_name
        self.original_error = original_error


class ApprovalRejectedError(Exception):
    """Raised when an approval checkpoint is explicitly rejected."""
    def __init__(self, reason: str = "Human approval rejected"):
        super().__init__(reason)
        self.reason = reason


class InsufficientStockError(Exception):
    """Raised when inventory stock is insufficient for atomic deduction."""
    def __init__(self, item_name: str, requested: int, available: int):
        super().__init__(f"库存不足：'{item_name}' 请求数量 {requested}，当前可用库存 {available}")
        self.item_name = item_name
        self.requested = requested
        self.available = available


@dataclass
class ActionStep:
    """Represents an atomic step in a Saga workflow with compensation."""
    name: str
    execute_fn: Callable[..., Any]
    compensate_fn: Callable[..., Any]
    description: str = ""


@dataclass
class StepRecord:
    """Execution record for auditing and compensation."""
    step_name: str
    status: str  # "SUCCESS", "FAILED", "COMPENSATED", "COMPENSATION_FAILED"
    input_context: Dict[str, Any]
    output_result: Optional[Any] = None
    error_message: Optional[str] = None
    executed_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    compensated_at: Optional[str] = None


class SagaOrchestrator:
    """Orchestrator-based Saga coordinator with reverse LIFO compensation."""

    def __init__(self, saga_id: Optional[str] = None):
        self.saga_id: str = saga_id or f"saga_{uuid.uuid4().hex[:12]}"
        self.steps: List[ActionStep] = []
        self.status: SagaStatus = SagaStatus.PENDING
        self.execution_stack: List[StepRecord] = []
        self.compensated_stack: List[StepRecord] = []
        self.context: Dict[str, Any] = {}
        self.error: Optional[Exception] = None

    def add_step(
        self,
        name: str,
        execute_fn: Callable[..., Any],
        compensate_fn: Callable[..., Any],
        description: str = "",
    ) -> "SagaOrchestrator":
        """Register a forward step and its corresponding compensation action."""
        step = ActionStep(
            name=name,
            execute_fn=execute_fn,
            compensate_fn=compensate_fn,
            description=description,
        )
        self.steps.append(step)
        return self

    async def _invoke_callable(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Helper to invoke either synchronous or asynchronous callables."""
        if inspect.iscoroutinefunction(func):
            return await func(*args, **kwargs)
        return func(*args, **kwargs)

    async def execute(self, initial_context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Execute all registered steps sequentially.

        If any step fails, automatically trigger LIFO reverse compensation
        for all successfully completed steps.
        """
        self.context = dict(initial_context or {})
        self.status = SagaStatus.RUNNING
        self.execution_stack.clear()
        self.compensated_stack.clear()
        self.error = None

        logger.info("[Saga:%s] Starting execution with %d steps", self.saga_id, len(self.steps))

        for step in self.steps:
            step_record = StepRecord(
                step_name=step.name,
                status="RUNNING",
                input_context=dict(self.context),
            )
            try:
                logger.info("[Saga:%s] Executing step '%s'", self.saga_id, step.name)
                result = await self._invoke_callable(step.execute_fn, self.context)

                # Update context if step returned a dictionary
                if isinstance(result, dict):
                    self.context.update(result)

                step_record.status = "SUCCESS"
                step_record.output_result = result
                self.execution_stack.append(step_record)
                logger.info("[Saga:%s] Step '%s' succeeded", self.saga_id, step.name)

            except Exception as exc:
                step_record.status = "FAILED"
                step_record.error_message = str(exc)
                self.error = exc
                logger.error(
                    "[Saga:%s] Step '%s' encountered failure: %s. Initiating compensation...",
                    self.saga_id,
                    step.name,
                    exc,
                )
                await self._compensate()
                raise SagaExecutionError(step.name, exc) from exc

        self.status = SagaStatus.SUCCESS
        logger.info("[Saga:%s] Completed all steps successfully", self.saga_id)
        return self.context

    async def _compensate(self) -> None:
        """Trigger LIFO reverse compensation for all completed steps."""
        self.status = SagaStatus.COMPENSATING
        logger.warning(
            "[Saga:%s] Compensating %d executed steps in reverse order (LIFO)",
            self.saga_id,
            len(self.execution_stack),
        )

        step_map = {step.name: step for step in self.steps}

        # Pop from top of stack in reverse order
        while self.execution_stack:
            record = self.execution_stack.pop()
            step_def = step_map.get(record.step_name)

            if not step_def:
                logger.error("[Saga:%s] Missing step definition for '%s'", self.saga_id, record.step_name)
                continue

            try:
                logger.info("[Saga:%s] Rolling back step '%s'", self.saga_id, record.step_name)
                # Pass both the context and output result of the step to ensure idempotent compensation
                comp_context = dict(self.context)
                if isinstance(record.output_result, dict):
                    comp_context.update(record.output_result)

                await self._invoke_callable(step_def.compensate_fn, comp_context)
                record.status = "COMPENSATED"
                record.compensated_at = datetime.utcnow().isoformat()
                self.compensated_stack.append(record)
                logger.info("[Saga:%s] Step '%s' rollback succeeded", self.saga_id, record.step_name)

            except Exception as comp_err:
                record.status = "COMPENSATION_FAILED"
                record.error_message = f"Compensation error: {comp_err}"
                self.compensated_stack.append(record)
                self.status = SagaStatus.FAILED
                logger.critical(
                    "[Saga:%s] Critical: Step '%s' compensation failed: %s",
                    self.saga_id,
                    record.step_name,
                    comp_err,
                )
                return

        self.status = SagaStatus.COMPENSATED
        logger.info("[Saga:%s] All steps compensated successfully", self.saga_id)


# =====================================================================
# Real Database Saga Steps & Idempotent Compensation (ERP / OA / Approval)
# =====================================================================


def _resolve_session_factory(session_factory: Any = None) -> Any:
    """Honors explicit session_factory or module-level / db.session SessionLocal monkeypatches."""
    if session_factory is not None:
        return session_factory
    local_cls = getattr(sys.modules[__name__], "SessionLocal", None)
    if local_cls is not None and local_cls is not _ORIGINAL_SESSION_LOCAL:
        return local_cls
    return db_session.SessionLocal


@contextmanager
def _use_db(
    db: Optional[Session] = None,
    session_factory: Any = None,
) -> Generator[Session, None, None]:
    """Yields caller session under StaticPool lock or opens a scoped session."""
    if db is not None:
        lock_cm: ContextManager[Any] = db_session.get_static_pool_lock(db.get_bind()) or nullcontext()
        with lock_cm:
            yield db
        return

    factory = _resolve_session_factory(session_factory)
    with db_session.session_scope(factory) as session:
        yield session


def find_matching_inventory(db: Session, item_name: str) -> Optional[Inventory]:
    """Matches an inventory catalog item by exact name/id or substring without crashing."""
    clean = (item_name or "").strip()
    if not clean:
        return None
    exact = (
        db.query(Inventory)
        .filter((Inventory.item_name == clean) | (Inventory.item_id == clean))
        .first()
    )
    if exact is not None:
        return exact
    if len(clean) >= 2:
        return (
            db.query(Inventory)
            .filter(Inventory.item_name.ilike(f"%{clean}%"))
            .order_by(Inventory.id.asc())
            .first()
        )
    return None


def _generate_unique_id(db: Session, model_cls: Any, col_attr: Any, prefix: str) -> str:
    """Generates a collision-free business identifier prefixed with date."""
    today_str = datetime.now().strftime("%Y%m%d")
    for _ in range(10):
        candidate = f"{prefix}-{today_str}-{random.randint(1000, 9999)}"
        if db.query(model_cls.id).filter(col_attr == candidate).first() is None:
            return candidate
    return f"{prefix}-{today_str}-{uuid.uuid4().hex[:6].upper()}"


def _append_ticket_cancel_log(
    ticket: Ticket,
    actor_username: str,
    actor_name: str,
    reason: str,
    now_utc: datetime,
) -> None:
    """Appends a standardized cancel entry onto Ticket.workflow_logs."""
    logs: List[Dict[str, Any]] = []
    if ticket.workflow_logs:
        try:
            parsed = json.loads(ticket.workflow_logs)
            if isinstance(parsed, list):
                logs = parsed
        except (TypeError, ValueError):
            logs = []

    prev_status = str(ticket.status or "APPROVED").upper()
    logs.append(
        {
            "action": "cancel",
            "from_status": prev_status,
            "to_status": "CANCELLED",
            "actor_username": actor_username or "system",
            "actor_name": actor_name or "系统Saga补偿",
            "actor_role": "system",
            "comment": reason,
            "timestamp": now_utc.strftime("%Y-%m-%d %H:%M:%S"),
        }
    )
    ticket.status = "CANCELLED"
    ticket.workflow_logs = json.dumps(logs, ensure_ascii=False)
    ticket.updated_at = now_utc


def erp_deduct_inventory_step(context: Dict[str, Any]) -> Dict[str, Any]:
    """Forward Step 1: Atomically checks and deducts inventory stock if item is cataloged."""
    item_name = str(context.get("item_name") or "").strip()
    quantity = int(context.get("quantity") or 1)
    if quantity <= 0:
        raise ValueError(f"采购数量必须大于 0，当前为 {quantity}")

    with _use_db(db=context.get("_db"), session_factory=context.get("_session_factory")) as db:
        inv = find_matching_inventory(db, item_name)
        if inv is None:
            logger.info("[Saga:ERP] Item '%s' not in inventory catalog; skipping stock deduction.", item_name)
            return {
                "item_id": None,
                "stock_deducted": False,
                "deducted_qty": 0,
                "catalog_absent": True,
            }

        updated = (
            db.query(Inventory)
            .filter(Inventory.item_id == inv.item_id, Inventory.stock >= quantity)
            .update(
                {Inventory.stock: Inventory.stock - quantity},
                synchronize_session=False,
            )
        )
        if updated == 0:
            db.rollback()
            available = int(
                db.query(Inventory.stock).filter(Inventory.item_id == inv.item_id).scalar() or 0
            )
            raise InsufficientStockError(inv.item_name, quantity, available)

        db.flush()
        db.refresh(inv)
        if inv.stock <= 0:
            inv.status = "Out of Stock"
        db.commit()
        logger.info(
            "[Saga:ERP] Deducted stock: item_id=%s, qty=%d, remaining=%d",
            inv.item_id,
            quantity,
            inv.stock,
        )
        return {
            "item_id": inv.item_id,
            "stock_deducted": True,
            "deducted_qty": quantity,
            "catalog_absent": False,
        }


def erp_restore_inventory_step(context: Dict[str, Any]) -> Dict[str, Any]:
    """Compensating Step 1: Idempotently restores deducted inventory stock."""
    if not context.get("stock_deducted") or not context.get("item_id"):
        return {"stock_restored": False, "skipped": True}
    if context.get("_stock_restored"):
        return {"item_id": context.get("item_id"), "stock_restored": True, "already_restored": True}

    item_id = str(context["item_id"])
    qty = int(context.get("deducted_qty") or context.get("quantity") or 0)
    if qty <= 0:
        return {"stock_restored": False, "skipped": True}

    with _use_db(db=context.get("_db"), session_factory=context.get("_session_factory")) as db:
        inv = db.query(Inventory).filter(Inventory.item_id == item_id).first()
        if inv is None:
            return {"item_id": item_id, "stock_restored": False, "skipped": True}

        db.query(Inventory).filter(Inventory.item_id == item_id).update(
            {
                Inventory.stock: Inventory.stock + qty,
                Inventory.status: "In Stock",
            },
            synchronize_session=False,
        )
        db.commit()
        context["_stock_restored"] = True
        logger.info("[Saga:ERP] Restored inventory stock: item_id=%s, qty=%d", item_id, qty)
        return {"item_id": item_id, "stock_restored": True, "restored_qty": qty}


def oa_create_procurement_ticket_step(context: Dict[str, Any]) -> Dict[str, Any]:
    """Forward Step 2: Persists linked procurement fulfillment Ticket and workflow_logs."""
    item_name = str(context.get("item_name") or "采购物品")
    quantity = int(context.get("quantity") or 1)
    unit_price = float(context.get("unit_price") or 0.0)
    total_price = round(float(context.get("total_price") or (quantity * unit_price)), 2)
    department = str(context.get("department") or "未指定部门")
    reason = str(context.get("reason") or "办公设备采购")
    approval_id = str(context.get("approval_id") or "")
    applicant_username = context.get("applicant_username")
    applicant_name = context.get("applicant_name")
    approver_username = context.get("approver_username") or "system"
    approver_name = context.get("approver_name") or "部门主管"
    approval_comment = context.get("approval_comment") or f"审批单 {approval_id} 已批准，准予采购履行"

    now_utc = datetime.utcnow()
    now_str = now_utc.strftime("%Y-%m-%d %H:%M:%S")
    sla = TICKET_SLA_METRICS["P2"]

    with _use_db(db=context.get("_db"), session_factory=context.get("_session_factory")) as db:
        applicant_user = (
            db.query(User).filter(User.username == applicant_username).first()
            if applicant_username
            else None
        )
        applicant_emp_id = applicant_user.employee_id if applicant_user else None
        resolved_app_name = str(
            applicant_name or (applicant_user.name if applicant_user else None) or applicant_username or "企业员工"
        )
        resolved_app_dept = str(
            (applicant_user.department if applicant_user else None) or department
        )
        applicant_role = str((applicant_user.role if applicant_user and applicant_user.role else None) or "employee")

        ticket_id = _generate_unique_id(db, Ticket, Ticket.ticket_id, "TICK")
        logs = [
            {
                "action": "create",
                "from_status": None,
                "to_status": "PENDING_APPROVAL",
                "actor_username": applicant_username or "system",
                "actor_name": resolved_app_name,
                "actor_role": applicant_role,
                "comment": f"发起采购审批工单：{item_name} × {quantity}（总额 ￥{total_price:,.2f}）",
                "timestamp": now_str,
            },
            {
                "action": "approve",
                "from_status": "PENDING_APPROVAL",
                "to_status": "APPROVED",
                "actor_username": approver_username,
                "actor_name": approver_name,
                "actor_role": "manager",
                "comment": approval_comment,
                "timestamp": now_str,
            },
        ]

        ticket_obj = Ticket(
            ticket_id=ticket_id,
            title=f"采购申请：{item_name} × {quantity}",
            description=(
                f"采购物品：{item_name}，数量：{quantity}，单价：￥{unit_price:,.2f}，"
                f"总额：￥{total_price:,.2f}，申请部门：{department}，事由：{reason}"
                + (f"（关联审批单：{approval_id}）" if approval_id else "")
            ),
            ticket_type="PROCUREMENT_SERVICE",
            requires_approval=True,
            priority="P2",
            department="PROCUREMENT",
            status="APPROVED",
            applicant_employee_id=applicant_emp_id,
            applicant_username=applicant_username,
            applicant_name=resolved_app_name,
            applicant_department=resolved_app_dept,
            reviewer_username=approver_username,
            reviewer_name=approver_name,
            review_comment=approval_comment,
            workflow_logs=json.dumps(logs, ensure_ascii=False),
            response_sla=sla["response_sla"],
            resolution_sla=sla["resolution_sla"],
            action_taken=sla["action"],
            approved_at=now_utc,
            created_at=now_utc,
            updated_at=now_utc,
        )
        db.add(ticket_obj)
        db.commit()
        logger.info("[Saga:OA] Created linked procurement ticket %s for approval %s", ticket_id, approval_id)
        return {"ticket_id": ticket_id, "ticket_status": "APPROVED"}


def oa_cancel_procurement_ticket_step(context: Dict[str, Any]) -> Dict[str, Any]:
    """Compensating Step 2: Idempotently cancels linked Ticket and appends workflow_logs."""
    ticket_id = context.get("ticket_id")
    if not ticket_id:
        return {"ticket_status": "NOT_FOUND_OR_SKIPPED"}

    with _use_db(db=context.get("_db"), session_factory=context.get("_session_factory")) as db:
        ticket = db.query(Ticket).filter(Ticket.ticket_id == ticket_id).first()
        if ticket is None:
            return {"ticket_id": ticket_id, "ticket_status": "NOT_FOUND_OR_SKIPPED"}
        if str(ticket.status or "").upper() == "CANCELLED":
            return {"ticket_id": ticket_id, "ticket_status": "CANCELLED", "already_cancelled": True}

        _append_ticket_cancel_log(
            ticket=ticket,
            actor_username=str(context.get("approver_username") or "system"),
            actor_name=str(context.get("approver_name") or "系统Saga补偿"),
            reason=str(context.get("cancel_reason") or "采购事务逆向补偿，自动取消关联采购工单"),
            now_utc=datetime.utcnow(),
        )
        db.commit()
        logger.info("[Saga:OA] Cancelled linked ticket %s during compensation", ticket_id)
        return {"ticket_id": ticket_id, "ticket_status": "CANCELLED"}


def erp_create_purchase_step(context: Dict[str, Any]) -> Dict[str, Any]:
    """Forward Step 3: Persists Purchase record and links Approval.purchase_id/ticket_id."""
    item_name = str(context.get("item_name") or "采购物品")
    quantity = int(context.get("quantity") or 1)
    unit_price = float(context.get("unit_price") or 0.0)
    total_price = round(float(context.get("total_price") or (quantity * unit_price)), 2)
    department = str(context.get("department") or "未指定部门")
    reason = str(context.get("reason") or "办公设备采购")
    approval_id = str(context.get("approval_id") or "")
    item_id = context.get("item_id")
    ticket_id = context.get("ticket_id")
    applicant_username = context.get("applicant_username")
    approver_username = context.get("approver_username")
    approver_name = context.get("approver_name")
    approval_comment = context.get("approval_comment")
    now_utc = datetime.utcnow()

    with _use_db(db=context.get("_db"), session_factory=context.get("_session_factory")) as db:
        purchase_id = _generate_unique_id(db, Purchase, Purchase.purchase_id, "PO")
        po_obj = Purchase(
            purchase_id=purchase_id,
            item_id=item_id,
            ticket_id=ticket_id,
            applicant_username=applicant_username,
            item_name=item_name,
            quantity=quantity,
            unit_price=unit_price,
            total_price=total_price,
            department=department,
            reason=reason,
            approval_status="APPROVED_BY_SUPERVISOR",
            approval_node="部门主管审批",
            action_note=f"审批单 {approval_id} 通过并完成 Saga 事务落库" if approval_id else "Saga 审批通过落库",
            created_at=now_utc,
        )
        db.add(po_obj)
        db.flush()

        if approval_id:
            app_obj = db.query(Approval).filter(Approval.approval_id == approval_id).first()
            if app_obj is not None:
                app_obj.purchase_id = purchase_id
                app_obj.ticket_id = ticket_id
                app_obj.status = "APPROVED"
                if approver_username and not app_obj.approver_username:
                    app_obj.approver_username = approver_username
                if approver_name and not app_obj.approver_name:
                    app_obj.approver_name = approver_name
                if approval_comment and not app_obj.comment:
                    app_obj.comment = approval_comment
                app_obj.updated_at = now_utc

        db.commit()
        logger.info(
            "[Saga:ERP] Persisted purchase %s (item_id=%s, ticket_id=%s) linked to approval %s",
            purchase_id,
            item_id,
            ticket_id,
            approval_id,
        )
        return {
            "purchase_id": purchase_id,
            "approval_status": "APPROVED_BY_SUPERVISOR",
            "approval_linked": bool(approval_id),
        }


def erp_cancel_purchase_step(context: Dict[str, Any]) -> Dict[str, Any]:
    """Compensating Step 3: Idempotently cancels created Purchase order."""
    purchase_id = context.get("purchase_id")
    if not purchase_id:
        return {"purchase_status": "NOT_FOUND_OR_SKIPPED"}

    with _use_db(db=context.get("_db"), session_factory=context.get("_session_factory")) as db:
        po = db.query(Purchase).filter(Purchase.purchase_id == purchase_id).first()
        if po is None:
            return {"purchase_id": purchase_id, "purchase_status": "NOT_FOUND_OR_SKIPPED"}
        if po.approval_status == "CANCELLED":
            return {"purchase_id": purchase_id, "purchase_status": "CANCELLED", "already_cancelled": True}

        po.approval_status = "CANCELLED"
        po.action_note = str(context.get("cancel_reason") or "Saga 逆向补偿已作废")[:200]
        approval_id = context.get("approval_id")
        if approval_id:
            app_obj = db.query(Approval).filter(Approval.approval_id == approval_id).first()
            if app_obj is not None and app_obj.status == "APPROVED":
                app_obj.status = "FAILED"
                app_obj.updated_at = datetime.utcnow()
        db.commit()
        logger.info("[Saga:ERP] Cancelled purchase %s during compensation", purchase_id)
        return {"purchase_id": purchase_id, "purchase_status": "CANCELLED"}


def _wrap_saga_callable(func: Callable[[Dict[str, Any]], Any], has_explicit_db: bool) -> Callable[[Dict[str, Any]], Any]:
    """Offloads sync DB steps via asyncio.to_thread when managing scoped sessions."""
    if inspect.iscoroutinefunction(func) or has_explicit_db:
        return func

    async def _async_runner(ctx: Dict[str, Any]) -> Any:
        return await asyncio.to_thread(func, ctx)

    return _async_runner


def _mark_approval_failed(
    approval_id: str,
    err: Exception,
    db: Optional[Session] = None,
    session_factory: Any = None,
) -> None:
    if not approval_id:
        return
    with _use_db(db=db, session_factory=session_factory) as session:
        app_obj = session.query(Approval).filter(Approval.approval_id == approval_id).first()
        if app_obj is not None:
            app_obj.status = "FAILED"
            note = f"Saga回滚: {err}"
            merged = f"{app_obj.comment} | {note}" if app_obj.comment else note
            app_obj.comment = merged[:500]
            app_obj.updated_at = datetime.utcnow()
            session.commit()


async def execute_procurement_saga(
    *,
    approval_id: str,
    item_name: str,
    quantity: int,
    unit_price: float,
    department: str,
    reason: str = "办公设备采购",
    applicant_username: Optional[str] = None,
    applicant_name: Optional[str] = None,
    approver_username: Optional[str] = None,
    approver_name: Optional[str] = None,
    approval_comment: Optional[str] = None,
    db: Optional[Session] = None,
    session_factory: Any = None,
) -> Dict[str, Any]:
    """Executes high-value (>5000 CNY) procurement Saga with atomic stock, Ticket & Purchase."""
    mod = sys.modules[__name__]
    step_deduct = getattr(mod, "erp_deduct_inventory_step")
    comp_restore = getattr(mod, "erp_restore_inventory_step")
    step_ticket = getattr(mod, "oa_create_procurement_ticket_step")
    comp_ticket = getattr(mod, "oa_cancel_procurement_ticket_step")
    step_purchase = getattr(mod, "erp_create_purchase_step")
    comp_purchase = getattr(mod, "erp_cancel_purchase_step")

    has_db = db is not None
    saga = SagaOrchestrator(saga_id=f"saga_{approval_id or uuid.uuid4().hex[:8]}")
    saga.add_step(
        "erp_deduct_inventory",
        _wrap_saga_callable(step_deduct, has_db),
        _wrap_saga_callable(comp_restore, has_db),
        description="Atomic inventory stock deduction",
    )
    saga.add_step(
        "oa_create_ticket",
        _wrap_saga_callable(step_ticket, has_db),
        _wrap_saga_callable(comp_ticket, has_db),
        description="Create linked procurement ticket",
    )
    saga.add_step(
        "erp_create_purchase",
        _wrap_saga_callable(step_purchase, has_db),
        _wrap_saga_callable(comp_purchase, has_db),
        description="Create Purchase order and link Approval FKs",
    )

    total_price = round(int(quantity) * float(unit_price), 2)
    initial_context: Dict[str, Any] = {
        "approval_id": approval_id,
        "item_name": item_name,
        "quantity": int(quantity),
        "unit_price": float(unit_price),
        "total_price": total_price,
        "department": department,
        "reason": reason,
        "applicant_username": applicant_username,
        "applicant_name": applicant_name,
        "approver_username": approver_username,
        "approver_name": approver_name,
        "approval_comment": approval_comment,
        "_db": db,
        "_session_factory": session_factory,
    }

    try:
        result = await saga.execute(initial_context)
    except SagaExecutionError as exc:
        if has_db:
            _mark_approval_failed(approval_id, exc, db=db, session_factory=session_factory)
        else:
            await asyncio.to_thread(_mark_approval_failed, approval_id, exc, None, session_factory)
        raise

    return {
        "status": "SUCCESS",
        "saga_id": saga.saga_id,
        "saga_status": saga.status.value,
        "approval_id": approval_id,
        "purchase_id": result.get("purchase_id"),
        "ticket_id": result.get("ticket_id"),
        "item_id": result.get("item_id"),
        "stock_deducted": bool(result.get("stock_deducted")),
        "approval_status": "APPROVED_BY_SUPERVISOR",
        "total_price": total_price,
    }


def compensate_rejected_approval(
    *,
    approval_id: str,
    reason: Optional[str] = None,
    approver_username: Optional[str] = None,
    approver_name: Optional[str] = None,
    db: Optional[Session] = None,
    session_factory: Any = None,
) -> Dict[str, Any]:
    """Marks approval REJECTED and idempotently compensates any linked Purchase/Ticket/Inventory."""
    now_utc = datetime.utcnow()
    cancel_reason = (reason or "审批驳回，触发关联业务单据逆向补偿").strip()

    with _use_db(db=db, session_factory=session_factory) as session:
        app_obj = session.query(Approval).filter(Approval.approval_id == approval_id).first()
        if app_obj is None:
            return {"status": "NOT_FOUND", "approval_id": approval_id, "compensated": False}

        compensated = False
        stock_restored = False
        purchase_cancelled = False
        ticket_cancelled = False

        if app_obj.purchase_id:
            po = session.query(Purchase).filter(Purchase.purchase_id == app_obj.purchase_id).first()
            if po is not None and po.approval_status != "CANCELLED":
                if po.item_id:
                    session.query(Inventory).filter(Inventory.item_id == po.item_id).update(
                        {
                            Inventory.stock: Inventory.stock + po.quantity,
                            Inventory.status: "In Stock",
                        },
                        synchronize_session=False,
                    )
                    stock_restored = True
                po.approval_status = "CANCELLED"
                po.action_note = cancel_reason[:200]
                purchase_cancelled = True
                compensated = True

        if app_obj.ticket_id:
            ticket = session.query(Ticket).filter(Ticket.ticket_id == app_obj.ticket_id).first()
            if ticket is not None and str(ticket.status or "").upper() != "CANCELLED":
                _append_ticket_cancel_log(
                    ticket=ticket,
                    actor_username=approver_username or app_obj.approver_username or "system",
                    actor_name=approver_name or app_obj.approver_name or "部门主管",
                    reason=cancel_reason,
                    now_utc=now_utc,
                )
                ticket_cancelled = True
                compensated = True

        app_obj.status = "REJECTED"
        if approver_username and not app_obj.approver_username:
            app_obj.approver_username = approver_username
        if approver_name and not app_obj.approver_name:
            app_obj.approver_name = approver_name
        if reason and not app_obj.comment:
            app_obj.comment = cancel_reason[:500]
        app_obj.updated_at = now_utc
        session.commit()

        return {
            "status": "REJECTED",
            "approval_id": approval_id,
            "compensated": compensated,
            "stock_restored": stock_restored,
            "purchase_cancelled": purchase_cancelled,
            "ticket_cancelled": ticket_cancelled,
        }

"""Mock Implementation for Enterprise System Adapters."""

import asyncio
import random
import sys
import time
from datetime import datetime
from typing import Optional, Dict, Any, List
import uuid

from sqlalchemy import text

from backend.adapters.base import (
    BaseHRAdapter,
    BaseERPAdapter,
    BaseOAAdapter,
    AdapterHealthStatus,
)
from backend.core.departments import (
    TICKET_STATUS_LABELS,
    build_initial_workflow_logs,
    compute_ticket_sla_fields,
    get_department_name,
    get_ticket_type_meta,
    resolve_ticket_creation_fields,
)
from backend.core.saga_orchestrator import find_matching_inventory
import backend.db.session as db_session
from backend.models.user import User
from backend.models.inventory import Inventory
from backend.models.ticket import Ticket
from backend.models.purchase import Purchase
from backend.db.seed import seed_demo_users, seed_initial_data

_ORIGINAL_SESSION_LOCAL = db_session.SessionLocal
SessionLocal = _ORIGINAL_SESSION_LOCAL


def _resolve_session_factory() -> Any:
    """Honors module-level or db.session SessionLocal monkeypatches."""
    local_cls = getattr(sys.modules[__name__], "SessionLocal", None)
    if local_cls is not None and local_cls is not _ORIGINAL_SESSION_LOCAL:
        return local_cls
    return db_session.SessionLocal


def _probe_mock_db_health(service_name: str, endpoint: str) -> AdapterHealthStatus:
    """Probes underlying database connectivity with SELECT 1 and records real latency_ms."""
    start_time = time.perf_counter()
    try:
        with db_session.session_scope(_resolve_session_factory()) as db:
            db.execute(text("SELECT 1"))
        latency_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        return AdapterHealthStatus(
            service_name=service_name,
            adapter_type="MOCK",
            status="UP",
            latency_ms=latency_ms,
            endpoint=endpoint,
            message=f"Mock {service_name} DB probe OK (SELECT 1)",
        )
    except Exception as exc:
        latency_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        return AdapterHealthStatus(
            service_name=service_name,
            adapter_type="MOCK",
            status="DOWN",
            latency_ms=latency_ms,
            endpoint=endpoint,
            message=f"Mock {service_name} DB probe failed: {exc}",
        )

# In-memory fallbacks
MOCK_EMPLOYEES_DATA: List[Dict[str, Any]] = [
    {
        "employee_id": "EMP-1001",
        "name": "张伟",
        "department": "IT运维部",
        "title": "资深运维工程师",
        "rank": "P6",
        "email": "zhangwei@company.com",
        "status": "Active",
        "join_date": "2022-03-15"
    },
    {
        "employee_id": "EMP-1002",
        "name": "李娜",
        "department": "研发部",
        "title": "资深后端架构师",
        "rank": "P7",
        "email": "lina@company.com",
        "status": "Active",
        "join_date": "2021-06-10"
    }
]

MOCK_INVENTORY_DATA: List[Dict[str, Any]] = [
    {
        "item_id": "DEV-001",
        "item_name": "MacBook Pro 16",
        "spec": "M3 Max / 36G / 1TB",
        "unit_price": 22999.0,
        "stock": 12,
        "department": "IT运维部",
        "status": "In Stock"
    },
    {
        "item_id": "DEV-002",
        "item_name": "Dell UltraSharp 显示器",
        "spec": "27英寸 4K U2723QE",
        "unit_price": 3499.0,
        "stock": 28,
        "department": "行政后勤部",
        "status": "In Stock"
    },
    {
        "item_id": "DEV-003",
        "item_name": "Herman Miller 办公椅",
        "spec": "Aeron 人体工学椅",
        "unit_price": 9800.0,
        "stock": 8,
        "department": "行政后勤部",
        "status": "In Stock"
    },
    {
        "item_id": "DEV-004",
        "item_name": "ThinkPad X1 Carbon",
        "spec": "i7-1370P / 32G / 1TB",
        "unit_price": 14999.0,
        "stock": 15,
        "department": "IT运维部",
        "status": "In Stock"
    },
    {
        "item_id": "DEV-005",
        "item_name": "Logitech MX Master 3S",
        "spec": "无线蓝牙鼠标 8000DPI",
        "unit_price": 699.0,
        "stock": 45,
        "department": "行政后勤部",
        "status": "In Stock"
    }
]

SLA_METRICS = {
    "P0": {"response_sla": "< 5 分钟", "resolution_sla": "< 30 分钟", "action": "触发 PagerDuty 电话告警与 CTO 通报"},
    "P1": {"response_sla": "< 15 分钟", "resolution_sla": "< 2 小时", "action": "发送 P1 紧急邮件通报运维经理"},
    "P2": {"response_sla": "< 1 小时", "resolution_sla": "< 8 小时", "action": "分配至值班工程师工单池"},
    "P3": {"response_sla": "< 4 小时", "resolution_sla": "< 24 小时", "action": "标准工单队列处理"},
    "P4": {"response_sla": "< 8 小时", "resolution_sla": "< 48 小时", "action": "日常工单队列处理"}
}


class MockHRAdapter(BaseHRAdapter):
    """Mock HR Adapter interacting with local DB or fallback in-memory records."""

    def get_employee(self, id_or_name: str, department: Optional[str] = None) -> Dict[str, Any]:
        try:
            with db_session.session_scope(_resolve_session_factory()) as db:
                seed_initial_data(db)
                query = db.query(User).filter(
                    (User.employee_id == id_or_name) | (User.name.like(f"%{id_or_name}%"))
                )
                if department:
                    query = query.filter(User.department.like(f"%{department}%"))
                users = query.all()
                if users:
                    return {
                        "status": "SUCCESS",
                        "count": len(users),
                        "data": [
                            {
                                "employee_id": u.employee_id,
                                "name": u.name,
                                "department": u.department,
                                "title": u.title,
                                "rank": u.rank,
                                "email": u.email,
                                "status": u.status,
                                "join_date": u.join_date
                            }
                            for u in users
                        ]
                    }
        except Exception:
            pass

        # Memory Fallback
        matched = [
            e for e in MOCK_EMPLOYEES_DATA
            if id_or_name in e["name"] or id_or_name == e["employee_id"]
        ]
        if department:
            matched = [e for e in matched if department in e["department"]]
        return {
            "status": "SUCCESS" if matched else "NOT_FOUND",
            "count": len(matched),
            "data": matched
        }

    def list_employees(self, department: Optional[str] = None) -> Dict[str, Any]:
        try:
            with db_session.session_scope(_resolve_session_factory()) as db:
                seed_initial_data(db)
                query = db.query(User)
                if department:
                    query = query.filter(User.department.like(f"%{department}%"))
                users = query.all()
                return {
                    "status": "SUCCESS",
                    "count": len(users),
                    "data": [
                        {
                            "employee_id": u.employee_id,
                            "name": u.name,
                            "department": u.department,
                            "title": u.title,
                            "rank": u.rank,
                            "email": u.email,
                            "status": u.status
                        }
                        for u in users
                    ]
                }
        except Exception:
            return {"status": "SUCCESS", "count": len(MOCK_EMPLOYEES_DATA), "data": MOCK_EMPLOYEES_DATA}

    async def ping(self) -> AdapterHealthStatus:
        return await asyncio.to_thread(self.ping_sync)

    def ping_sync(self) -> AdapterHealthStatus:
        return _probe_mock_db_health("HR", "local://mock/hr")


class MockERPAdapter(BaseERPAdapter):
    """Mock ERP Adapter for inventory lookup and purchase order persistence."""

    def get_inventory(self, item_name: Optional[str] = None, category: Optional[str] = None) -> Dict[str, Any]:
        try:
            with db_session.session_scope(_resolve_session_factory()) as db:
                seed_initial_data(db)
                query = db.query(Inventory)
                if item_name:
                    query = query.filter(
                        (Inventory.item_name.like(f"%{item_name}%")) | (Inventory.spec.like(f"%{item_name}%"))
                    )
                if category:
                    query = query.filter(Inventory.department.like(f"%{category}%"))
                items = query.all()
                if items:
                    return {
                        "status": "SUCCESS",
                        "count": len(items),
                        "data": [
                            {
                                "item_id": i.item_id,
                                "item_name": i.item_name,
                                "spec": i.spec,
                                "unit_price": i.unit_price,
                                "stock": i.stock,
                                "department": i.department,
                                "status": i.status
                            }
                            for i in items
                        ]
                    }
        except Exception:
            pass

        # Memory Fallback
        matched = [
            i for i in MOCK_INVENTORY_DATA
            if not item_name or item_name in i["item_name"] or item_name in i.get("spec", "")
        ]
        if category:
            matched = [i for i in matched if category in i.get("department", "")]
        return {
            "status": "SUCCESS" if matched else "NOT_FOUND",
            "count": len(matched),
            "data": matched
        }

    def create_purchase(
        self,
        item_name: str,
        quantity: int,
        unit_price: float,
        department: str,
        reason: str = "办公采购",
        *,
        ticket_id: Optional[str] = None,
        applicant_username: Optional[str] = None,
    ) -> Dict[str, Any]:
        if quantity <= 0:
            return {"status": "ERROR", "message": "采购数量必须大于 0"}
        if unit_price <= 0:
            return {"status": "ERROR", "message": "预估单价必须大于 0"}

        total_price = round(quantity * unit_price, 2)
        today_str = datetime.now().strftime("%Y%m%d")
        purchase_id = f"PO-{today_str}-{random.randint(1000, 9999)}"

        if total_price <= 5000:
            approval_status = "AUTO_APPROVED"
            approval_node = "系统自动通过"
            action_note = "Agent 直接调用 create_purchase() 提交 ERP"
            quote_requirement = "免比价，部门直接发起自动核准"
            policy_notes = ["单笔 <= 5,000 元免比价自动审批，纳入部门月度采购台账备案。"]
        elif 5000 < total_price <= 50000:
            approval_status = "PENDING_SUPERVISOR_APPROVAL"
            approval_node = "部门主管审批"
            action_note = "Agent 触发 Interrupt 状态等待主管确认 (Human-in-the-loop)"
            quote_requirement = "至少 2 家合格供应商比价"
            policy_notes = ["5,000-50,000 元须经部门主管审批，并附至少 2 家合格供应商报价单比价。"]
        elif 50000 < total_price <= 200000:
            approval_status = "PENDING_EXECUTIVE_APPROVAL"
            approval_node = "主管 + 财务总监 + 采购总监联签"
            action_note = "触发多重会签流程，校验部门季度预算"
            quote_requirement = "至少 3 家供应商三方比价 + 季度预算核验"
            policy_notes = ["50,000-200,000 元须部门主管、财务总监与采购总监联签，提供 3 家以上三方比价单并核验季度预算。"]
        else:
            approval_status = "PENDING_BOARD_APPROVAL"
            approval_node = "主管 + 财务总监 + 法务 VP + CEO + 董事会决议"
            action_note = "强制启动招投标 (RFP)，评审委员会审查"
            quote_requirement = "正式招投标(RFP) + 不少于5人评审团 + 法务审查"
            policy_notes = ["超过 200,000 元强制启动正式招投标(RFP)，须不少于 5 人评审委员会、法务VP、财务总监及CEO/董事会审批。"]

        try:
            with db_session.session_scope(_resolve_session_factory()) as db:
                for _ in range(10):
                    if db.query(Purchase.id).filter(Purchase.purchase_id == purchase_id).first() is None:
                        break
                    purchase_id = f"PO-{today_str}-{random.randint(1000, 9999)}"
                else:
                    purchase_id = f"PO-{today_str}-{uuid.uuid4().hex[:6].upper()}"

                inv = find_matching_inventory(db, item_name)
                matched_item_id = inv.item_id if inv is not None else None

                if approval_status == "AUTO_APPROVED" and inv is not None:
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
                        return {
                            "status": "ERROR",
                            "message": f"库存不足：'{inv.item_name}' 当前可用库存 {available} 件，无法满足采购数量 {quantity} 件",
                        }
                    db.flush()
                    db.refresh(inv)
                    if inv.stock <= 0:
                        inv.status = "Out of Stock"

                po_obj = Purchase(
                    purchase_id=purchase_id,
                    item_id=matched_item_id,
                    ticket_id=ticket_id,
                    applicant_username=applicant_username,
                    item_name=item_name,
                    quantity=quantity,
                    unit_price=unit_price,
                    total_price=total_price,
                    department=department,
                    reason=reason,
                    approval_status=approval_status,
                    approval_node=approval_node,
                    action_note=action_note,
                    created_at=datetime.utcnow(),
                )
                db.add(po_obj)
                db.commit()
                db.refresh(po_obj)
                return {
                    "status": "SUCCESS",
                    "purchase_id": po_obj.purchase_id,
                    "item_id": po_obj.item_id,
                    "ticket_id": po_obj.ticket_id,
                    "item_name": po_obj.item_name,
                    "quantity": po_obj.quantity,
                    "unit_price": po_obj.unit_price,
                    "total_price": po_obj.total_price,
                    "department": po_obj.department,
                    "reason": po_obj.reason,
                    "approval_status": po_obj.approval_status,
                    "approval_node": po_obj.approval_node,
                    "action_note": po_obj.action_note,
                    "quote_requirement": quote_requirement,
                    "policy_notes": policy_notes,
                    "created_at": po_obj.created_at.strftime("%Y-%m-%d %H:%M:%S"),
                }
        except Exception:
            pass

        return {
            "status": "SUCCESS",
            "purchase_id": purchase_id,
            "item_id": None,
            "item_name": item_name,
            "quantity": quantity,
            "unit_price": unit_price,
            "total_price": total_price,
            "department": department,
            "reason": reason,
            "approval_status": approval_status,
            "approval_node": approval_node,
            "action_note": action_note,
            "quote_requirement": quote_requirement,
            "policy_notes": policy_notes,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }

    async def ping(self) -> AdapterHealthStatus:
        return await asyncio.to_thread(self.ping_sync)

    def ping_sync(self) -> AdapterHealthStatus:
        return _probe_mock_db_health("ERP", "local://mock/erp")


class MockOAAdapter(BaseOAAdapter):
    """Mock OA Adapter for tickets and notification dispatch."""

    def create_ticket(
        self,
        title: str,
        description: str,
        priority: str = "P3",
        department: str = "IT",
        ticket_type: str = "GENERAL",
        requires_approval: Optional[bool] = None,
        applicant_username: Optional[str] = None,
        applicant_name: Optional[str] = None,
        applicant_department: Optional[str] = None,
    ) -> Dict[str, Any]:
        p_code, dept_code, t_type, req_app, initial_status, sla = resolve_ticket_creation_fields(
            priority=priority,
            department=department,
            ticket_type=ticket_type,
            requires_approval=requires_approval,
        )

        clean_username = str(applicant_username or "").strip()
        if clean_username == "u_ws_default" or not clean_username:
            clean_username = ""

        clean_name = str(applicant_name or "").strip() or None
        clean_dept = str(applicant_department or "").strip() or None
        actor_role = "employee"
        applicant_emp_id: Optional[str] = None

        ticket_num = random.randint(1000, 9999)
        today_str = datetime.now().strftime("%Y%m%d")
        ticket_id = f"TICK-{today_str}-{ticket_num}"
        now_utc = datetime.utcnow()
        type_meta = get_ticket_type_meta(t_type)
        dept_name = get_department_name(dept_code)

        try:
            with db_session.session_scope(_resolve_session_factory()) as db:
                if clean_username:
                    db_user = db.query(User).filter(User.username == clean_username).first()
                    if db_user is None:
                        seed_demo_users(db)
                        db_user = db.query(User).filter(User.username == clean_username).first()
                    if db_user is not None:
                        applicant_emp_id = db_user.employee_id
                        if not clean_name:
                            clean_name = str(db_user.name or "").strip() or None
                        if not clean_dept:
                            clean_dept = str(db_user.department or "").strip() or None
                        if db_user.role:
                            actor_role = str(db_user.role)

                workflow_logs = build_initial_workflow_logs(
                    initial_status=initial_status,
                    department_code=dept_code,
                    ticket_type=t_type,
                    actor_username=clean_username or "system",
                    actor_name=clean_name or "企业员工",
                    actor_role=actor_role,
                    created_at=now_utc,
                )

                t_obj = Ticket(
                    ticket_id=ticket_id,
                    title=title,
                    description=description,
                    ticket_type=t_type,
                    requires_approval=req_app,
                    priority=p_code,
                    department=dept_code,
                    status=initial_status,
                    applicant_employee_id=applicant_emp_id,
                    applicant_username=clean_username or None,
                    applicant_name=clean_name,
                    applicant_department=clean_dept,
                    workflow_logs=workflow_logs,
                    response_sla=sla["response_sla"],
                    resolution_sla=sla["resolution_sla"],
                    action_taken=sla["action"],
                    created_at=now_utc,
                    updated_at=now_utc,
                )
                db.add(t_obj)
                db.commit()
                db.refresh(t_obj)
                return {
                    "status": "SUCCESS",
                    "ticket_id": t_obj.ticket_id,
                    "title": t_obj.title,
                    "description": t_obj.description,
                    "ticket_type": t_obj.ticket_type,
                    "ticket_type_label": type_meta["label"],
                    "requires_approval": bool(t_obj.requires_approval),
                    "priority": t_obj.priority,
                    "department": t_obj.department,
                    "department_name": dept_name,
                    "ticket_status": t_obj.status,
                    "status_label": TICKET_STATUS_LABELS.get(t_obj.status, t_obj.status),
                    "applicant_username": t_obj.applicant_username,
                    "applicant_name": t_obj.applicant_name,
                    "response_sla": t_obj.response_sla,
                    "resolution_sla": t_obj.resolution_sla,
                    "action_taken": t_obj.action_taken,
                    "created_at": t_obj.created_at.strftime("%Y-%m-%d %H:%M:%S"),
                    **compute_ticket_sla_fields(
                        priority=t_obj.priority,
                        status=t_obj.status,
                        created_at=t_obj.created_at,
                        started_at=getattr(t_obj, "started_at", None),
                    ),
                }
        except Exception:
            pass

        workflow_logs = build_initial_workflow_logs(
            initial_status=initial_status,
            department_code=dept_code,
            ticket_type=t_type,
            actor_username=clean_username or "system",
            actor_name=clean_name or "企业员工",
            actor_role=actor_role,
            created_at=now_utc,
        )

        return {
            "status": "SUCCESS",
            "ticket_id": ticket_id,
            "title": title,
            "description": description,
            "ticket_type": t_type,
            "ticket_type_label": type_meta["label"],
            "requires_approval": req_app,
            "priority": p_code,
            "department": dept_code,
            "department_name": dept_name,
            "ticket_status": initial_status,
            "status_label": TICKET_STATUS_LABELS.get(initial_status, initial_status),
            "applicant_username": clean_username or None,
            "applicant_name": clean_name,
            "response_sla": sla["response_sla"],
            "resolution_sla": sla["resolution_sla"],
            "action_taken": sla["action"],
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            **compute_ticket_sla_fields(
                priority=p_code,
                status=initial_status,
                created_at=now_utc,
                started_at=None,
            ),
        }

    def send_email(self, to_email: str, subject: str, body: str) -> Dict[str, Any]:
        if "@" not in to_email:
            return {"status": "ERROR", "message": f"无效的邮箱地址格式: '{to_email}'"}

        msg_num = random.randint(100000, 999999)
        message_id = f"MSG-EML-{msg_num}"
        return {
            "status": "SUCCESS",
            "message_id": message_id,
            "to_email": to_email,
            "subject": subject,
            "sent_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "service_provider": "Mock Mail Relay",
            "note": "测试环境模拟邮件投递成功"
        }

    async def ping(self) -> AdapterHealthStatus:
        return await asyncio.to_thread(self.ping_sync)

    def ping_sync(self) -> AdapterHealthStatus:
        return _probe_mock_db_health("OA", "local://mock/oa")

"""Approval Management & Human-in-the-Loop Control REST API Router."""

import asyncio
from contextlib import nullcontext
from datetime import datetime
import json
from typing import ContextManager, Dict, Any, List, Optional, Tuple
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from langgraph.types import Command
from backend.core.departments import format_utc_iso
from backend.core.exceptions import PermissionDeniedError
from backend.core.rbac import RoleEnum, UserPayload, get_current_user, get_optional_current_user
from backend.core.saga_orchestrator import compensate_rejected_approval
from backend.db.session import get_db, get_static_pool_lock
from backend.models.approval import Approval
from backend.models.ticket import Ticket
from backend.graph.workflow import graph
from backend.api.v1.workflow import dispatch_webhook_async

router = APIRouter()


def _assert_approver_role(current_user: Optional[UserPayload]) -> None:
    """Enforces manager/admin permission when request carries an authenticated identity."""
    if current_user is not None and current_user.role not in (RoleEnum.MANAGER, RoleEnum.ADMIN):
        raise PermissionDeniedError("当前身份无权访问或处理审批单据，仅部门主管或系统管理员可执行审批操作")


def _format_approver_signature(current_user: Optional[UserPayload]) -> str:
    """Builds dynamic approver attribution string from authenticated identity."""
    if current_user is None:
        return "系统主管"
    display = current_user.display_name or current_user.username
    role_text = current_user.role_label or current_user.role.value
    return f"{display} ({current_user.department} · {role_text})"


class ApprovalActionRequest(BaseModel):
    approval_id: str = Field(..., description="审批单唯一编号 (如 APP-20260804-1001)")
    action: str = Field(..., description="决策操作: approve 或 reject")
    comment: Optional[str] = Field("主管审核意见", description="可选审批批注说明")


def _load_and_update_approval_decision(
    db: Session,
    approval_id: str,
    act: str,
    current_user: Optional[UserPayload],
    comment: Optional[str],
) -> Tuple[str, Optional[Approval]]:
    """Loads approval row and atomically updates status off the async event loop."""
    pool_lock: ContextManager[Any] = get_static_pool_lock(db.get_bind()) or nullcontext()
    with pool_lock:
        app_obj = db.query(Approval).filter(Approval.approval_id == approval_id).first()
        if not app_obj:
            return "NOT_FOUND", None
        if app_obj.status != "PENDING":
            return "ALREADY_PROCESSED", app_obj

        app_obj.status = "APPROVED" if act == "approve" else "REJECTED"
        app_obj.approver_username = current_user.username if current_user else "system"
        app_obj.approver_name = (
            (current_user.display_name or current_user.username) if current_user else "系统主管"
        )
        app_obj.comment = (comment or "").strip() or ("主管审核通过" if act == "approve" else "主管审核驳回")
        db.commit()
        db.refresh(app_obj)
        return "UPDATED", app_obj


def _reload_approval(db: Session, approval_id: str) -> Optional[Approval]:
    """Reloads latest Approval state (status, purchase_id, ticket_id) after graph resume."""
    pool_lock: ContextManager[Any] = get_static_pool_lock(db.get_bind()) or nullcontext()
    with pool_lock:
        db.expire_all()
        return db.query(Approval).filter(Approval.approval_id == approval_id).first()


def _sync_linked_non_purchase_ticket(
    db: Session,
    app_obj: Approval,
    act: str,
    current_user: Optional[UserPayload],
) -> Optional[str]:
    """Synchronizes linked Ticket status and workflow_logs for perm_/reimb_ non-purchase approvals."""
    ticket_id = str(getattr(app_obj, "ticket_id", None) or "").strip()
    if not ticket_id:
        return None
    pool_lock: ContextManager[Any] = get_static_pool_lock(db.get_bind()) or nullcontext()
    with pool_lock:
        ticket = db.query(Ticket).filter(Ticket.ticket_id == ticket_id).first()
        if ticket is None:
            return None

        prev_status = str(ticket.status or "PENDING_APPROVAL").upper()
        next_status = "APPROVED" if act == "approve" else "REJECTED"
        now_utc = datetime.utcnow()
        actor_username = current_user.username if current_user else (app_obj.approver_username or "system")
        actor_name = (
            (current_user.display_name or current_user.username)
            if current_user
            else (app_obj.approver_name or "部门主管")
        )
        actor_role = current_user.role.value if current_user else "manager"

        logs: List[Dict[str, Any]] = []
        raw_logs = getattr(ticket, "workflow_logs", None)
        if raw_logs:
            try:
                parsed = json.loads(raw_logs)
                if isinstance(parsed, list):
                    logs = parsed
            except (TypeError, ValueError):
                logs = []
        logs.append(
            {
                "action": act,
                "from_status": prev_status,
                "to_status": next_status,
                "actor_username": actor_username,
                "actor_name": actor_name,
                "actor_role": actor_role,
                "comment": app_obj.comment or ("审批通过" if act == "approve" else "审核已驳回"),
                "timestamp": now_utc.strftime("%Y-%m-%d %H:%M:%S"),
                "timestamp_utc": format_utc_iso(now_utc),
            }
        )

        ticket.status = next_status
        ticket.reviewer_username = actor_username
        ticket.reviewer_name = actor_name
        ticket.review_comment = app_obj.comment
        if act == "approve":
            ticket.approved_at = now_utc
        ticket.workflow_logs = json.dumps(logs, ensure_ascii=False)
        ticket.updated_at = now_utc
        db.commit()
        db.refresh(ticket)
        return next_status


@router.post("/action")
async def process_approval_action(
    req: ApprovalActionRequest,
    db: Session = Depends(get_db),
    current_user: Optional[UserPayload] = Depends(get_optional_current_user),
) -> Dict[str, Any]:
    """
    Approval Action API: Processes supervisor decision (approve/reject),
    updates Approval DB record, and calls graph.ainvoke(Command(resume=...)) to resume LangGraph.
    """
    _assert_approver_role(current_user)

    act = req.action.lower()
    if act not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="action 参数必须为 'approve' 或 'reject'")

    outcome, app_obj = await asyncio.to_thread(
        _load_and_update_approval_decision,
        db,
        req.approval_id,
        act,
        current_user,
        req.comment,
    )
    if outcome == "NOT_FOUND" or app_obj is None:
        raise HTTPException(status_code=404, detail=f"未找到编号为 '{req.approval_id}' 的审批记录")

    if outcome == "ALREADY_PROCESSED":
        return {
            "status": "ALREADY_PROCESSED",
            "approval_id": app_obj.approval_id,
            "purchase_id": getattr(app_obj, "purchase_id", None),
            "ticket_id": getattr(app_obj, "ticket_id", None),
            "current_status": app_obj.status,
            "message": f"该审批单已处于 '{app_obj.status}' 状态，无需重复处理"
        }

    approver_signature = _format_approver_signature(current_user)
    is_non_purchase_ticket_approval = (
        getattr(app_obj, "purchase_id", None) is None
        and str(getattr(app_obj, "thread_id", "") or "").startswith(("perm_", "reimb_"))
    )

    graph_res: Optional[Dict[str, Any]] = None
    synced_ticket_status: Optional[str] = None
    if is_non_purchase_ticket_approval:
        synced_ticket_status = await asyncio.to_thread(
            _sync_linked_non_purchase_ticket,
            db,
            app_obj,
            act,
            current_user,
        )
    else:
        # 2. Resume LangGraph Execution via Command(resume=...) from persisted thread checkpoint
        config = {"configurable": {"thread_id": app_obj.thread_id}}
        resume_payload = {
            "action": act,
            "approval_id": app_obj.approval_id,
            "approver_username": app_obj.approver_username,
            "approver_name": app_obj.approver_name,
            "comment": app_obj.comment,
        }
        try:
            if hasattr(graph, "aget_state"):
                await graph.aget_state(config)
            elif hasattr(graph, "get_state"):
                await asyncio.to_thread(graph.get_state, config)
            graph_res = await graph.ainvoke(Command(resume=resume_payload), config=config)
        except Exception as e:
            graph_res = {"error": str(e)}

        if act == "reject":
            await asyncio.to_thread(
                compensate_rejected_approval,
                approval_id=app_obj.approval_id,
                reason=app_obj.comment,
                approver_username=app_obj.approver_username,
                approver_name=app_obj.approver_name,
                db=db,
            )

    reloaded = await asyncio.to_thread(_reload_approval, db, req.approval_id)
    if reloaded is not None:
        app_obj = reloaded

    # 3. Asynchronously Trigger Webhook & Enterprise WeChat (WeCom) Notification
    event_type = "approval.approved" if act == "approve" else "approval.rejected"
    webhook_payload = {
        "approval_id": app_obj.approval_id,
        "thread_id": app_obj.thread_id,
        "purchase_id": getattr(app_obj, "purchase_id", None),
        "ticket_id": getattr(app_obj, "ticket_id", None),
        "item_name": app_obj.item_name,
        "quantity": app_obj.quantity,
        "unit_price": app_obj.unit_price,
        "total_price": app_obj.total_price,
        "department": app_obj.department,
        "reason": app_obj.reason,
        "action": act,
        "db_status": app_obj.status,
        "approver": approver_signature,
    }
    try:
        await dispatch_webhook_async(
            event_type=event_type,
            data=webhook_payload,
            notify_wecom=True
        )
    except Exception:
        pass

    return {
        "status": "FAILED" if app_obj.status == "FAILED" else "SUCCESS",
        "approval_id": app_obj.approval_id,
        "thread_id": app_obj.thread_id,
        "purchase_id": getattr(app_obj, "purchase_id", None),
        "ticket_id": getattr(app_obj, "ticket_id", None),
        "action": act,
        "approver": approver_signature,
        "db_status": app_obj.status,
        "ticket_status": synced_ticket_status,
        "graph_output": (
            f"Linked ticket {app_obj.ticket_id} synced to {synced_ticket_status}"
            if is_non_purchase_ticket_approval and synced_ticket_status
            else (
                str(graph_res.get("messages", [])[-1].content)
                if graph_res and "messages" in graph_res
                else "Resumed"
            )
        ),
    }


def _serialize_approval(a: Approval) -> Dict[str, Any]:
    """Serializes Approval ORM row into standardized JSON dict."""
    created_str = a.created_at.strftime("%Y-%m-%d %H:%M:%S")
    updated_dt = getattr(a, "updated_at", None) or a.created_at
    updated_str = updated_dt.strftime("%Y-%m-%d %H:%M:%S")
    return {
        "approval_id": a.approval_id,
        "thread_id": a.thread_id,
        "purchase_id": getattr(a, "purchase_id", None),
        "ticket_id": getattr(a, "ticket_id", None),
        "item_name": a.item_name,
        "quantity": a.quantity,
        "unit_price": a.unit_price,
        "total_price": a.total_price,
        "department": a.department,
        "reason": a.reason,
        "status": a.status,
        "applicant_username": getattr(a, "applicant_username", None),
        "applicant_name": getattr(a, "applicant_name", None),
        "approver_username": getattr(a, "approver_username", None),
        "approver_name": getattr(a, "approver_name", None),
        "comment": getattr(a, "comment", None),
        "created_at": created_str,
        "updated_at": updated_str,
    }


@router.get("/mine")
def list_my_approvals(
    db: Session = Depends(get_db),
    current_user: UserPayload = Depends(get_current_user),
) -> Dict[str, Any]:
    """Lists approval requests submitted by the currently authenticated user."""
    items = (
        db.query(Approval)
        .filter(Approval.applicant_username == current_user.username)
        .order_by(Approval.created_at.desc())
        .all()
    )
    data = [_serialize_approval(a) for a in items]
    return {
        "status": "SUCCESS",
        "count": len(data),
        "data": data,
    }


@router.get("/pending")
def list_pending_approvals(
    db: Session = Depends(get_db),
    current_user: Optional[UserPayload] = Depends(get_optional_current_user),
) -> Dict[str, Any]:
    """Lists all pending human-in-the-loop approvals."""
    _assert_approver_role(current_user)
    pending_items = db.query(Approval).filter(Approval.status == "PENDING").order_by(Approval.created_at.desc()).all()
    data = [_serialize_approval(a) for a in pending_items]
    return {
        "status": "SUCCESS",
        "count": len(data),
        "data": data
    }


@router.get("/list")
def list_all_approvals(
    db: Session = Depends(get_db),
    current_user: Optional[UserPayload] = Depends(get_optional_current_user),
) -> Dict[str, Any]:
    """Lists all approval records (pending, approved, rejected) for authorized approvers."""
    _assert_approver_role(current_user)
    items = db.query(Approval).order_by(Approval.created_at.desc()).all()
    data = [_serialize_approval(a) for a in items]
    return {
        "status": "SUCCESS",
        "count": len(data),
        "data": data,
    }

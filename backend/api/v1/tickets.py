"""Closed-Loop Multi-Department Service Ticket REST API Router."""

import asyncio
from contextlib import nullcontext
import json
import random
from datetime import datetime
from typing import Any, ContextManager, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query
from langgraph.types import Command
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.api.v1.chat_ws import notify_ticket_created_realtime
from backend.api.v1.workflow import dispatch_webhook_async
from backend.core.context_window import strip_internal_answer_tags, strip_tool_receipt_noise
from backend.core.departments import (
    CANONICAL_DEPARTMENTS,
    DEPARTMENT_ALIASES,
    TICKET_SLA_METRICS,
    TICKET_STATUS_LABELS,
    TICKET_TYPE_REGISTRY,
    build_initial_workflow_logs,
    compute_ticket_sla_fields,
    default_requires_approval,
    extract_latest_transfer_at,
    format_utc_iso,
    get_department_name,
    get_ticket_type_meta,
    list_departments_meta,
    list_ticket_types_meta,
    normalize_department_code,
    normalize_ticket_type,
    resolve_ticket_creation_fields,
    resolve_ticket_transfer_fields,
)
from backend.core.exceptions import PermissionDeniedError
from backend.core.guardrails import sanitize_text
from backend.core.rbac import RoleEnum, UserPayload, get_current_user, get_optional_current_user
from backend.db.seed import seed_demo_users
from backend.db.session import get_db, get_static_pool_lock
from backend.graph.workflow import graph
from backend.models.chat import ChatMessage, ChatSession
from backend.models.ticket import Ticket
from backend.models.user import User
from backend.tools.ticket_polisher import apolish_ticket_text

router = APIRouter()

VALID_TICKET_ACTIONS = {"approve", "reject", "start", "resolve", "close", "reopen", "cancel", "transfer"}
MANAGER_ONLY_ACTIONS = {"approve", "reject", "start", "resolve"}
PARTICIPANT_ACTIONS = {"close", "reopen", "cancel"}

TRANSITION_TABLE: Dict[str, Dict[str, str]] = {
    "PENDING_APPROVAL": {"approve": "APPROVED", "reject": "REJECTED", "cancel": "CANCELLED", "transfer": "OPEN"},
    "OPEN": {"start": "IN_PROGRESS", "resolve": "RESOLVED", "cancel": "CANCELLED", "transfer": "OPEN"},
    "APPROVED": {"start": "IN_PROGRESS", "resolve": "RESOLVED", "cancel": "CANCELLED", "transfer": "OPEN"},
    "IN_PROGRESS": {"resolve": "RESOLVED", "cancel": "CANCELLED", "transfer": "OPEN"},
    "REOPENED": {"start": "IN_PROGRESS", "resolve": "RESOLVED", "cancel": "CANCELLED", "transfer": "OPEN"},
    "RESOLVED": {"close": "CLOSED", "reopen": "REOPENED", "cancel": "CANCELLED"},
    "CLOSED": {"reopen": "REOPENED"},
    "REJECTED": {},
    "CANCELLED": {},
}

ACTIVE_TICKET_STATUSES = {"PENDING_APPROVAL", "OPEN", "APPROVED", "IN_PROGRESS", "REOPENED"}


class TicketCreatePayload(BaseModel):
    title: str = Field(..., min_length=1, max_length=200, description="工单标题")
    description: str = Field(..., min_length=1, description="工单详情描述")
    department: str = Field("IT", description="受理部门代码或名称")
    ticket_type: str = Field("GENERAL", description="工单类型")
    priority: str = Field("P3", description="工单优先级 (P0-P4)")
    requires_approval: Optional[bool] = Field(None, description="是否需要审批流转")


class TicketActionPayload(BaseModel):
    action: str = Field(..., description="流转动作: approve|reject|start|resolve|close|reopen|cancel|transfer")
    comment: str = Field("", description="处理意见、验收备注或转移原因")
    assignee_username: Optional[str] = Field(None, description="指定处理人账号")
    target_ticket_type: Optional[str] = Field(None, description="转单目标工单类型")
    target_department: Optional[str] = Field(None, description="转单目标受理部门")
    target_priority: Optional[str] = Field(None, description="转单目标优先级 (P0-P4)")


class TicketDraftEditItem(BaseModel):
    draft_id: Optional[str] = None
    title: str = ""
    description: str = ""
    department: str = "IT"
    ticket_type: str = "GENERAL"
    priority: str = "P3"
    requires_approval: Optional[bool] = None


class TicketConfirmPayload(BaseModel):
    thread_id: str = ""
    action: str = ""
    drafts: Optional[List[TicketDraftEditItem]] = None
    comment: Optional[str] = ""


class TicketPolishRequest(BaseModel):
    mode: str = Field(..., description="润色模式: ticket_draft | new_ticket | transfer_reason")
    title: str = Field("", max_length=200)
    description: str = Field("", max_length=2000)
    reason: str = Field("", max_length=1000)
    department: str = Field("", max_length=32)
    ticket_type: str = Field("", max_length=40)
    priority: str = Field("", max_length=8)
    target_department: str = Field("", max_length=32)
    target_ticket_type: str = Field("", max_length=40)
    raw_context: str = Field("", max_length=1000)


class TicketPolishResponse(BaseModel):
    status: str = "SUCCESS"
    mode: str
    title: str = ""
    description: str = ""
    reason: str = ""
    polish_source: str = "local_fallback"
    changed: bool = False
    locked_facts_preserved: bool = True


def _format_dt(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _user_dept_code(user: UserPayload) -> str:
    return normalize_department_code(user.department_code or user.department)


def _is_dept_manager_for_ticket(user: Optional[UserPayload], ticket: Ticket) -> bool:
    if user is None:
        return True
    if user.role == RoleEnum.ADMIN:
        return True
    if user.role == RoleEnum.MANAGER:
        return _user_dept_code(user) == normalize_department_code(ticket.department)
    return False


def _is_applicant_for_ticket(user: Optional[UserPayload], ticket: Ticket) -> bool:
    if user is None:
        return True
    return bool(ticket.applicant_username and ticket.applicant_username == user.username)


def _is_assignee_for_ticket(user: Optional[UserPayload], ticket: Ticket) -> bool:
    if user is None:
        return True
    return bool(ticket.assignee_username and ticket.assignee_username == user.username)


def _can_view_ticket(user: Optional[UserPayload], ticket: Ticket) -> bool:
    if user is None:
        return True
    if user.role == RoleEnum.ADMIN:
        return True
    if user.role == RoleEnum.MANAGER:
        return (
            _is_dept_manager_for_ticket(user, ticket)
            or _is_assignee_for_ticket(user, ticket)
            or _is_applicant_for_ticket(user, ticket)
        )
    return _is_applicant_for_ticket(user, ticket) or _is_assignee_for_ticket(user, ticket)


def _can_perform_action(user: Optional[UserPayload], ticket: Ticket, action: str) -> bool:
    if user is None:
        return True
    if user.role == RoleEnum.ADMIN:
        return True
    if action == "transfer":
        return (
            _is_dept_manager_for_ticket(user, ticket)
            or _is_assignee_for_ticket(user, ticket)
            or _is_applicant_for_ticket(user, ticket)
        )
    if action in MANAGER_ONLY_ACTIONS:
        return _is_dept_manager_for_ticket(user, ticket)
    if action in PARTICIPANT_ACTIONS:
        return _is_dept_manager_for_ticket(user, ticket) or _is_applicant_for_ticket(user, ticket)
    return False


def _compute_allowed_actions(user: Optional[UserPayload], ticket: Ticket) -> List[str]:
    status_upper = str(ticket.status or "OPEN").upper()
    possible = list(TRANSITION_TABLE.get(status_upper, {}).keys())
    return [act for act in possible if _can_perform_action(user, ticket, act)]


def _parse_workflow_logs(ticket: Ticket) -> List[Dict[str, Any]]:
    raw = getattr(ticket, "workflow_logs", None)
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return parsed
        except (TypeError, ValueError):
            pass

    created_str = _format_dt(ticket.created_at) or datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    status_upper = str(ticket.status or "OPEN").upper()
    return [
        {
            "action": "create",
            "from_status": None,
            "to_status": status_upper,
            "actor_username": ticket.applicant_username or "system",
            "actor_name": ticket.applicant_name or "企业员工",
            "actor_role": "employee",
            "comment": "工单已创建",
            "timestamp": created_str,
        }
    ]


def _serialize_ticket(ticket: Ticket, current_user: Optional[UserPayload] = None) -> Dict[str, Any]:
    dept_code = normalize_department_code(ticket.department)
    t_type = normalize_ticket_type(getattr(ticket, "ticket_type", None), department=dept_code)
    type_meta = get_ticket_type_meta(t_type)
    status_upper = str(ticket.status or "OPEN").upper()
    priority_upper = str(ticket.priority or "P3").upper()
    req_approval_raw = getattr(ticket, "requires_approval", None)
    req_approval = bool(req_approval_raw) if req_approval_raw is not None else default_requires_approval(t_type)
    created_str = _format_dt(ticket.created_at) or datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    updated_str = _format_dt(getattr(ticket, "updated_at", None)) or created_str
    parsed_logs = _parse_workflow_logs(ticket)
    latest_transfer_at = extract_latest_transfer_at(parsed_logs)
    sla_fields = compute_ticket_sla_fields(
        priority=priority_upper,
        status=status_upper,
        created_at=getattr(ticket, "created_at", None),
        started_at=getattr(ticket, "started_at", None),
        sla_anchor_at=latest_transfer_at,
    )

    return {
        "ticket_id": ticket.ticket_id,
        "title": ticket.title,
        "description": ticket.description,
        "ticket_type": t_type,
        "ticket_type_label": type_meta["label"],
        "requires_approval": req_approval,
        "priority": priority_upper,
        "department": dept_code,
        "department_name": get_department_name(dept_code),
        "status": status_upper,
        "status_label": TICKET_STATUS_LABELS.get(status_upper, status_upper),
        "applicant_username": ticket.applicant_username,
        "applicant_name": ticket.applicant_name,
        "applicant_department": ticket.applicant_department,
        "assignee_username": ticket.assignee_username,
        "assignee_name": ticket.assignee_name,
        "reviewer_username": ticket.reviewer_username,
        "reviewer_name": ticket.reviewer_name,
        "review_comment": ticket.review_comment,
        "resolution_note": ticket.resolution_note,
        "response_sla": ticket.response_sla or "< 4 小时",
        "resolution_sla": ticket.resolution_sla or "< 24 小时",
        "action_taken": ticket.action_taken or "标准工单队列处理",
        "workflow_logs": parsed_logs,
        "allowed_actions": _compute_allowed_actions(current_user, ticket),
        "approved_at": _format_dt(getattr(ticket, "approved_at", None)),
        "started_at": _format_dt(getattr(ticket, "started_at", None)),
        "resolved_at": _format_dt(getattr(ticket, "resolved_at", None)),
        "closed_at": _format_dt(getattr(ticket, "closed_at", None)),
        "last_transferred_at": format_utc_iso(latest_transfer_at),
        "created_at": created_str,
        "updated_at": updated_str,
        **sla_fields,
    }


def _filter_tickets_by_scope(
    tickets: List[Ticket],
    current_user: Optional[UserPayload],
    scope: str,
) -> List[Ticket]:
    norm_scope = (scope or "auto").strip().lower()
    if norm_scope not in ("auto", "mine", "department", "all"):
        norm_scope = "auto"

    if current_user is None:
        return tickets

    if current_user.role == RoleEnum.EMPLOYEE:
        if norm_scope == "mine":
            return [t for t in tickets if _is_applicant_for_ticket(current_user, t)]
        return [
            t
            for t in tickets
            if _is_applicant_for_ticket(current_user, t) or _is_assignee_for_ticket(current_user, t)
        ]

    if current_user.role == RoleEnum.MANAGER:
        if norm_scope == "mine":
            return [t for t in tickets if _is_applicant_for_ticket(current_user, t)]
        if norm_scope == "department":
            return [t for t in tickets if _is_dept_manager_for_ticket(current_user, t)]
        return [
            t
            for t in tickets
            if _is_dept_manager_for_ticket(current_user, t)
            or _is_assignee_for_ticket(current_user, t)
            or _is_applicant_for_ticket(current_user, t)
        ]

    # ADMIN role
    if norm_scope == "mine":
        return [t for t in tickets if _is_applicant_for_ticket(current_user, t)]
    if norm_scope == "department":
        admin_dept = _user_dept_code(current_user)
        return [t for t in tickets if normalize_department_code(t.department) == admin_dept]
    return tickets


def _resolve_user_by_username(db: Session, username: str) -> Optional[User]:
    clean = username.strip()
    if not clean:
        return None
    user = db.query(User).filter(User.username == clean).first()
    if user is None:
        seed_demo_users(db)
        user = db.query(User).filter(User.username == clean).first()
    return user


def _assign_ticket_handler(
    db: Session,
    ticket: Ticket,
    requested_assignee: Optional[str],
    actor_username: str,
    actor_name: str,
) -> None:
    if requested_assignee and requested_assignee.strip():
        assignee_key = requested_assignee.strip()
        assignee_user = _resolve_user_by_username(db, assignee_key)
        ticket.assignee_username = assignee_key
        ticket.assignee_name = str((assignee_user.name if assignee_user else None) or assignee_key)
    elif not ticket.assignee_username:
        ticket.assignee_username = actor_username
        ticket.assignee_name = actor_name


def _generate_unique_ticket_id(db: Session) -> str:
    today_str = datetime.now().strftime("%Y%m%d")
    for _ in range(10):
        candidate = f"TICK-{today_str}-{random.randint(1000, 9999)}"
        if db.query(Ticket.id).filter(Ticket.ticket_id == candidate).first() is None:
            return candidate
    return f"TICK-{today_str}-{random.randint(10000, 99999)}"


@router.get("")
def list_tickets(
    scope: str = Query("auto", description="视图范围: auto|mine|department|all"),
    status: Optional[str] = Query(None, description="状态筛选"),
    department: Optional[str] = Query(None, description="部门代码或名称筛选"),
    ticket_type: Optional[str] = Query(None, description="工单类型筛选"),
    priority: Optional[str] = Query(None, description="优先级筛选 (P0-P4)"),
    q: Optional[str] = Query(None, description="关键词搜索"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: Optional[UserPayload] = Depends(get_optional_current_user),
) -> Dict[str, Any]:
    """Lists service tickets scoped strictly by RBAC role and department."""
    all_rows = db.query(Ticket).order_by(Ticket.created_at.desc(), Ticket.id.desc()).all()
    scoped = _filter_tickets_by_scope(all_rows, current_user, scope)

    if status:
        allowed_statuses = {s.strip().upper() for s in status.split(",") if s.strip()}
        if allowed_statuses:
            scoped = [t for t in scoped if str(t.status or "OPEN").upper() in allowed_statuses]

    if department:
        target_dept = normalize_department_code(department)
        scoped = [t for t in scoped if normalize_department_code(t.department) == target_dept]

    if ticket_type:
        target_type = ticket_type.strip().upper()
        scoped = [
            t
            for t in scoped
            if normalize_ticket_type(getattr(t, "ticket_type", None), department=t.department) == target_type
        ]

    if priority:
        target_p = priority.strip().upper()
        scoped = [t for t in scoped if str(t.priority or "P3").upper() == target_p]

    if q and q.strip():
        kw = q.strip().lower()
        scoped = [
            t
            for t in scoped
            if kw in str(t.ticket_id or "").lower()
            or kw in str(t.title or "").lower()
            or kw in str(t.description or "").lower()
            or kw in str(t.applicant_name or "").lower()
            or kw in str(t.applicant_username or "").lower()
        ]

    total = len(scoped)
    page = scoped[offset : offset + limit]
    serialized = [_serialize_ticket(t, current_user) for t in page]

    return {
        "status": "SUCCESS",
        "count": len(serialized),
        "total": total,
        "data": serialized,
        "departments": list_departments_meta(),
        "ticket_types": list_ticket_types_meta(),
    }


@router.get("/stats")
def get_ticket_stats(
    scope: str = Query("auto", description="统计范围: auto|mine|department|all"),
    db: Session = Depends(get_db),
    current_user: Optional[UserPayload] = Depends(get_optional_current_user),
) -> Dict[str, Any]:
    """Returns scoped ticket counts grouped by lifecycle status and canonical department."""
    all_rows = db.query(Ticket).order_by(Ticket.created_at.desc(), Ticket.id.desc()).all()
    scoped = _filter_tickets_by_scope(all_rows, current_user, scope)

    counts: Dict[str, int] = {
        "PENDING_APPROVAL": 0,
        "OPEN": 0,
        "APPROVED": 0,
        "IN_PROGRESS": 0,
        "REOPENED": 0,
        "RESOLVED": 0,
        "CLOSED": 0,
        "REJECTED": 0,
        "CANCELLED": 0,
    }
    by_department: Dict[str, int] = {code: 0 for code in CANONICAL_DEPARTMENTS}

    for t in scoped:
        st = str(t.status or "OPEN").upper()
        if st in counts:
            counts[st] += 1
        elif st in ("DONE", "COMPLETED"):
            counts["CLOSED"] += 1
        dept_code = normalize_department_code(t.department)
        if dept_code in by_department:
            by_department[dept_code] += 1

    active_count = sum(counts[s] for s in ACTIVE_TICKET_STATUSES)

    return {
        "status": "SUCCESS",
        "data": {
            "total": len(scoped),
            "pending_approval": counts["PENDING_APPROVAL"],
            "open": counts["OPEN"],
            "approved": counts["APPROVED"],
            "in_progress": counts["IN_PROGRESS"],
            "reopened": counts["REOPENED"],
            "resolved": counts["RESOLVED"],
            "closed": counts["CLOSED"],
            "rejected": counts["REJECTED"],
            "cancelled": counts["CANCELLED"],
            "active_count": active_count,
            "by_department": by_department,
        },
    }


def _validate_confirm_payload(req: TicketConfirmPayload) -> Tuple[str, str, Optional[List[Dict[str, Any]]]]:
    thread_id = (req.thread_id or "").strip()
    if not thread_id:
        raise HTTPException(status_code=400, detail="thread_id 不能为空")
    act = (req.action or "").strip().lower()
    if act not in ("confirm", "edit", "cancel"):
        raise HTTPException(status_code=400, detail=f"不支持的确认动作 '{req.action}'，仅支持 confirm / edit / cancel")
    if act == "cancel":
        return thread_id, act, None

    if req.drafts is None:
        if act == "edit":
            raise HTTPException(status_code=400, detail="edit 操作必须提供修改后的 drafts 列表")
        return thread_id, act, None

    if act == "edit" and len(req.drafts) == 0:
        raise HTTPException(status_code=400, detail="编辑确认时至少需要保留一张有效工单草稿")

    validated_drafts: List[Dict[str, Any]] = []
    for idx, d in enumerate(req.drafts, 1):
        title = (d.title or "").strip()
        desc = (d.description or "").strip()
        if not title or len(title) > 200:
            raise HTTPException(status_code=400, detail=f"第 {idx} 张工单草稿标题不能为空且不得超过 200 字")
        if not desc:
            raise HTTPException(status_code=400, detail=f"第 {idx} 张工单草稿详细描述不能为空")

        dept_raw = (d.department or "").strip()
        if (
            dept_raw.upper() not in CANONICAL_DEPARTMENTS
            and dept_raw not in DEPARTMENT_ALIASES
            and dept_raw.upper() not in DEPARTMENT_ALIASES
        ):
            raise HTTPException(status_code=400, detail=f"无效的受理部门 '{d.department}'")
        dept_code = normalize_department_code(dept_raw)

        type_raw = (d.ticket_type or "").strip().upper()
        if type_raw not in TICKET_TYPE_REGISTRY:
            raise HTTPException(status_code=400, detail=f"无效的工单类型 '{d.ticket_type}'")

        prio_raw = (d.priority or "").strip().upper()
        if prio_raw not in TICKET_SLA_METRICS:
            raise HTTPException(status_code=400, detail=f"无效的工单优先级 '{d.priority}'")

        req_app = bool(d.requires_approval) if d.requires_approval is not None else default_requires_approval(type_raw)
        validated_drafts.append(
            {
                "draft_id": (d.draft_id or f"draft_{idx}").strip() or f"draft_{idx}",
                "title": title,
                "description": desc,
                "department": dept_code,
                "ticket_type": type_raw,
                "priority": prio_raw,
                "requires_approval": req_app,
            }
        )
    return thread_id, act, validated_drafts


def _load_chat_session_owner(db: Session, session_id: str) -> Optional[str]:
    pool_lock: ContextManager[Any] = get_static_pool_lock(db.get_bind()) or nullcontext()
    with pool_lock:
        sess = (
            db.query(ChatSession)
            .filter(ChatSession.session_id == session_id, ChatSession.is_deleted == False)  # noqa: E712
            .first()
        )
        return str(sess.user_id) if sess is not None else None


def _persist_confirm_chat_message(db: Session, session_id: str, user_id: str, message: str) -> None:
    if not session_id or not message:
        return
    pool_lock: ContextManager[Any] = get_static_pool_lock(db.get_bind()) or nullcontext()
    with pool_lock:
        sess = (
            db.query(ChatSession)
            .filter(ChatSession.session_id == session_id, ChatSession.is_deleted == False)  # noqa: E712
            .first()
        )
        now_utc = datetime.utcnow()
        if sess is None:
            sess = ChatSession(
                session_id=session_id,
                user_id=user_id,
                title="工单确认协同",
                created_at=now_utc,
                updated_at=now_utc,
            )
            db.add(sess)
            db.flush()
        else:
            sess.updated_at = now_utc
        db.add(
            ChatMessage(
                session_id=session_id,
                role="assistant",
                content=message,
                created_at=now_utc,
            )
        )
        db.commit()


@router.post("/confirm")
async def confirm_ticket_drafts(
    req: TicketConfirmPayload,
    db: Session = Depends(get_db),
    current_user: UserPayload = Depends(get_current_user),
) -> Dict[str, Any]:
    """Resumes LangGraph `ticket_confirm` interrupt to confirm, edit, or cancel ticket drafts."""
    thread_id, act, validated_drafts = _validate_confirm_payload(req)
    config = {"configurable": {"thread_id": thread_id}}

    state_snapshot = (
        await graph.aget_state(config)
        if hasattr(graph, "aget_state")
        else await asyncio.to_thread(graph.get_state, config)
    )
    if state_snapshot is None or not getattr(state_snapshot, "values", None):
        raise HTTPException(status_code=404, detail=f"未找到会话线程 '{thread_id}' 的待确认工单草稿")
    if getattr(state_snapshot, "next", None) != ("ticket_confirm",):
        raise HTTPException(status_code=400, detail=f"会话线程 '{thread_id}' 当前不处于工单确认阶段")

    values = state_snapshot.values or {}
    snap_uid = str(values.get("user_id") or "").strip()
    raw_snap_meta = values.get("metadata")
    snap_meta: Dict[str, Any] = raw_snap_meta if isinstance(raw_snap_meta, dict) else {}
    eff_session_id = str(values.get("session_id") or snap_meta.get("session_id") or thread_id).strip()

    if current_user.role != RoleEnum.ADMIN:
        if snap_uid and snap_uid != "u_ws_default" and snap_uid != current_user.username:
            raise PermissionDeniedError("当前身份无权确认或取消其他用户的工单草稿")
        db_owner = await asyncio.to_thread(_load_chat_session_owner, db, eff_session_id)
        if db_owner and db_owner != "u_ws_default" and db_owner != current_user.username:
            raise PermissionDeniedError("当前身份无权确认或取消其他用户的工单草稿")

    resume_payload: Dict[str, Any] = {
        "action": act,
        "comment": (req.comment or "").strip(),
        "_auth_user": {
            "username": current_user.username,
            "display_name": current_user.display_name,
            "department": current_user.department,
        },
    }
    if validated_drafts is not None:
        resume_payload["drafts"] = validated_drafts

    graph_res = await graph.ainvoke(Command(resume=resume_payload), config=config)
    raw_res_meta = graph_res.get("metadata") if isinstance(graph_res, dict) else None
    res_meta: Dict[str, Any] = raw_res_meta if isinstance(raw_res_meta, dict) else {}
    raw_confirm_res = res_meta.get("ticket_confirm_result")
    confirm_res: Dict[str, Any] = raw_confirm_res if isinstance(raw_confirm_res, dict) else {}
    created_tickets = list(confirm_res.get("tickets") or [])

    res_messages = (graph_res or {}).get("messages") if isinstance(graph_res, dict) else []
    raw_reply = str(res_messages[-1].content) if res_messages else ""
    clean_message = strip_tool_receipt_noise(
        strip_internal_answer_tags(sanitize_text(raw_reply)),
        include_sla_priority=True,
    )
    if not clean_message:
        clean_message = (
            "好的，已为您取消本次工单草稿，未创建任何工单记录。"
            if act == "cancel"
            else "已为您提交工单申请，您可以在「工单中心」随时查看进展。"
        )
    if act != "cancel" and "工单中心" not in clean_message:
        base = clean_message.rstrip()
        if base and base[-1] not in "。！？.!?":
            base += "。"
        clean_message = f"{base}您可以在「工单中心」随时查看最新进度。"

    await asyncio.to_thread(_persist_confirm_chat_message, db, eff_session_id, current_user.username, clean_message)

    realtime_notified = False
    if act != "cancel" and created_tickets:
        realtime_notified = await notify_ticket_created_realtime(
            thread_id=thread_id,
            session_id=eff_session_id,
            tickets=created_tickets,
            message=clean_message,
            user_id=current_user.username,
        )
        try:
            await dispatch_webhook_async(
                event_type="ticket.created",
                data={
                    "thread_id": thread_id,
                    "session_id": eff_session_id,
                    "count": len(created_tickets),
                    "tickets": created_tickets,
                    "applicant_username": current_user.username,
                },
                notify_wecom=True,
            )
        except Exception:
            pass

    return {
        "status": "SUCCESS",
        "action": act,
        "thread_id": thread_id,
        "message": clean_message,
        "count": len(created_tickets),
        "tickets": created_tickets,
        "realtime_notified": realtime_notified,
    }


@router.post("/polish", response_model=TicketPolishResponse)
async def polish_ticket_content(
    req: TicketPolishRequest,
    current_user: UserPayload = Depends(get_current_user),
) -> TicketPolishResponse:
    """On-demand non-thinking LLM text polishing for ticket drafts, new tickets, and transfer reasons."""
    _ = current_user
    clean_mode = str(req.mode or "").strip()
    if clean_mode not in ("ticket_draft", "new_ticket", "transfer_reason"):
        raise HTTPException(status_code=400, detail="不支持的润色模式，仅允许 ticket_draft、new_ticket 或 transfer_reason")
    if clean_mode == "transfer_reason":
        if not (req.reason.strip() or req.description.strip()):
            raise HTTPException(status_code=400, detail="请先填写转单原因后再发起润色整理")
    else:
        if not (req.title.strip() or req.description.strip()):
            raise HTTPException(status_code=400, detail="请先填写工单标题或描述后再发起润色整理")

    result = await apolish_ticket_text(
        mode=clean_mode,
        title=req.title,
        description=req.description,
        reason=req.reason,
        department=req.department,
        ticket_type=req.ticket_type,
        priority=req.priority,
        target_department=req.target_department,
        target_ticket_type=req.target_ticket_type,
        raw_context=req.raw_context,
    )
    return TicketPolishResponse(**result)


@router.get("/{ticket_id}")
def get_ticket_detail(
    ticket_id: str,
    db: Session = Depends(get_db),
    current_user: Optional[UserPayload] = Depends(get_optional_current_user),
) -> Dict[str, Any]:
    """Retrieves a single ticket with visibility enforcement."""
    ticket = db.query(Ticket).filter(Ticket.ticket_id == ticket_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail=f"未找到工单 '{ticket_id}'")
    if not _can_view_ticket(current_user, ticket):
        raise PermissionDeniedError("当前身份无权查看该工单详情")

    return {"status": "SUCCESS", "data": _serialize_ticket(ticket, current_user)}


@router.post("")
def create_ticket_api(
    req: TicketCreatePayload,
    db: Session = Depends(get_db),
    current_user: Optional[UserPayload] = Depends(get_optional_current_user),
) -> Dict[str, Any]:
    """Creates a new closed-loop service ticket bound to the authenticated applicant."""
    clean_title = req.title.strip()
    clean_desc = req.description.strip()
    if not clean_title or not clean_desc:
        raise HTTPException(status_code=400, detail="工单标题和详细描述不能为空")

    p_code, dept_code, t_type, req_app, initial_status, sla = resolve_ticket_creation_fields(
        priority=req.priority,
        department=req.department,
        ticket_type=req.ticket_type,
        requires_approval=req.requires_approval,
    )

    now_utc = datetime.utcnow()
    ticket_id = _generate_unique_ticket_id(db)

    if current_user is not None:
        applicant_username: Optional[str] = current_user.username
        applicant_user = _resolve_user_by_username(db, current_user.username)
        applicant_employee_id: Optional[str] = applicant_user.employee_id if applicant_user else None
        applicant_name: Optional[str] = current_user.display_name or (
            applicant_user.name if applicant_user else current_user.username
        )
        applicant_dept: Optional[str] = current_user.department or (
            applicant_user.department if applicant_user else None
        )
        actor_role = current_user.role.value
    else:
        applicant_employee_id = None
        applicant_username = None
        applicant_name = "系统提交"
        applicant_dept = None
        actor_role = "system"

    workflow_logs = build_initial_workflow_logs(
        initial_status=initial_status,
        department_code=dept_code,
        ticket_type=t_type,
        actor_username=applicant_username or "system",
        actor_name=applicant_name,
        actor_role=actor_role,
        created_at=now_utc,
    )

    t_obj = Ticket(
        ticket_id=ticket_id,
        title=clean_title,
        description=clean_desc,
        ticket_type=t_type,
        requires_approval=req_app,
        priority=p_code,
        department=dept_code,
        status=initial_status,
        applicant_employee_id=applicant_employee_id,
        applicant_username=applicant_username,
        applicant_name=applicant_name,
        applicant_department=applicant_dept,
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

    return {"status": "SUCCESS", "data": _serialize_ticket(t_obj, current_user)}


def _resolve_action_default_comment(
    action: str,
    current_user: Optional[UserPayload],
    actor_name: str,
    actor_role: str,
    is_self_applicant: bool,
    transfer_fields: Optional[Dict[str, Any]] = None,
) -> str:
    """Builds natural-language default workflow comment attributed to the real actor."""
    if action == "approve":
        return "审批通过"
    if action == "reject":
        if current_user is None:
            return "审核已驳回"
        if actor_role == "manager":
            return f"由部门主管 {actor_name} 驳回申请"
        if actor_role == "admin":
            return f"由系统管理员 {actor_name} 驳回申请"
        return "审核已驳回"
    if action == "start":
        return "开始受理处置"
    if action == "resolve":
        return "处理完成，待确认关闭"
    if action == "close":
        if current_user is None:
            return "由系统管理员确认并关闭工单"
        if is_self_applicant:
            return "申请人确认并关闭工单"
        role_label = "部门主管" if actor_role == "manager" else "系统管理员"
        return f"由{role_label} {actor_name} 确认并关闭工单"
    if action == "reopen":
        return "退回重开处置"
    if action == "cancel":
        if current_user is None:
            return "由系统管理员取消工单"
        if is_self_applicant and actor_role == "employee":
            return f"由申请人 {actor_name} 自助撤回工单"
        if is_self_applicant:
            return f"由申请人 {actor_name} 撤回工单"
        if actor_role == "manager":
            return f"由部门主管 {actor_name} 取消工单"
        return f"由系统管理员 {actor_name} 取消工单"
    if action == "transfer":
        route = (
            f"由{transfer_fields['from_department_name']}（{transfer_fields['from_type_label']}）"
            f"转移至{transfer_fields['to_department_name']}（{transfer_fields['to_type_label']}）"
            if transfer_fields
            else "工单已转移至新受理流程"
        )
        if current_user is None:
            return f"{route}，由系统管理员发起转移"
        if is_self_applicant:
            return f"{route}，由申请人 {actor_name} 发起转移"
        if actor_role == "manager":
            return f"{route}，由部门主管 {actor_name} 发起转移"
        if actor_role == "admin":
            return f"{route}，由系统管理员 {actor_name} 发起转移"
        return f"{route}，由当前处理人 {actor_name} 发起转移"
    return action


@router.post("/{ticket_id}/action")
def perform_ticket_action(
    ticket_id: str,
    req: TicketActionPayload,
    db: Session = Depends(get_db),
    current_user: Optional[UserPayload] = Depends(get_optional_current_user),
) -> Dict[str, Any]:
    """Executes a closed-loop state transition on a ticket with strict department & role RBAC."""
    action = req.action.strip().lower()
    if action not in VALID_TICKET_ACTIONS:
        raise HTTPException(status_code=400, detail=f"不支持的工单动作 '{req.action}'")

    ticket = db.query(Ticket).filter(Ticket.ticket_id == ticket_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail=f"未找到工单 '{ticket_id}'")

    if not _can_perform_action(current_user, ticket, action):
        raise PermissionDeniedError("当前身份无权对该工单执行此操作，请确认所属部门与角色权限")

    prev_status = str(ticket.status or "OPEN").upper()
    next_status = TRANSITION_TABLE.get(prev_status, {}).get(action)
    if not next_status:
        raise HTTPException(
            status_code=400,
            detail=f"工单当前处于 '{prev_status}' 状态，无法执行 '{action}' 操作",
        )

    transfer_fields: Optional[Dict[str, Any]] = None
    if action == "transfer":
        try:
            transfer_fields = resolve_ticket_transfer_fields(
                current_ticket_type=getattr(ticket, "ticket_type", None),
                current_department=ticket.department,
                current_priority=ticket.priority,
                target_ticket_type=req.target_ticket_type,
                target_department=req.target_department,
                target_priority=req.target_priority,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        next_status = str(transfer_fields["next_status"])

    now_utc = datetime.utcnow()
    comment = (req.comment or "").strip()
    actor_username = current_user.username if current_user else "system"
    actor_name = (current_user.display_name or current_user.username) if current_user else "系统管理员"
    actor_role = current_user.role.value if current_user else "admin"
    is_self_applicant = bool(
        current_user and ticket.applicant_username and ticket.applicant_username == current_user.username
    )
    default_comment = _resolve_action_default_comment(
        action=action,
        current_user=current_user,
        actor_name=actor_name,
        actor_role=actor_role,
        is_self_applicant=is_self_applicant,
        transfer_fields=transfer_fields,
    )

    if action == "approve":
        ticket.reviewer_username = actor_username
        ticket.reviewer_name = actor_name
        ticket.review_comment = comment or "审批通过，准予流转处理"
        ticket.approved_at = now_utc
    elif action == "reject":
        ticket.reviewer_username = actor_username
        ticket.reviewer_name = actor_name
        ticket.review_comment = comment or default_comment
    elif action == "start":
        _assign_ticket_handler(db, ticket, req.assignee_username, actor_username, actor_name)
        ticket.started_at = now_utc
    elif action == "resolve":
        _assign_ticket_handler(db, ticket, req.assignee_username, actor_username, actor_name)
        ticket.resolution_note = comment or ticket.resolution_note or "问题已处理完成，请申请人确认关闭"
        ticket.resolved_at = now_utc
    elif action == "close":
        ticket.closed_at = now_utc
    elif action == "reopen":
        ticket.closed_at = None
    elif action == "transfer" and transfer_fields is not None:
        ticket.ticket_type = str(transfer_fields["to_type"])
        ticket.department = str(transfer_fields["to_department"])
        ticket.priority = str(transfer_fields["to_priority"])
        ticket.requires_approval = bool(transfer_fields["requires_approval"])
        ticket.response_sla = str(transfer_fields["response_sla"])
        ticket.resolution_sla = str(transfer_fields["resolution_sla"])
        ticket.action_taken = str(transfer_fields["action_taken"])
        ticket.assignee_username = None
        ticket.assignee_name = None
        ticket.reviewer_username = None
        ticket.reviewer_name = None
        ticket.review_comment = None
        ticket.resolution_note = None
        ticket.approved_at = None
        ticket.started_at = None
        ticket.resolved_at = None
        ticket.closed_at = None

    logs = _parse_workflow_logs(ticket)
    log_entry: Dict[str, Any] = {
        "action": action,
        "from_status": prev_status,
        "to_status": next_status,
        "actor_username": actor_username,
        "actor_name": actor_name,
        "actor_role": actor_role,
        "comment": comment or default_comment,
        "timestamp": now_utc.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if transfer_fields is not None:
        route_prefix = (
            f"由{transfer_fields['from_department_name']}（{transfer_fields['from_type_label']}）"
            f"转移至{transfer_fields['to_department_name']}（{transfer_fields['to_type_label']}）"
        )
        log_entry.update(
            {
                "from_type": transfer_fields["from_type"],
                "to_type": transfer_fields["to_type"],
                "from_type_label": transfer_fields["from_type_label"],
                "to_type_label": transfer_fields["to_type_label"],
                "from_department": transfer_fields["from_department"],
                "to_department": transfer_fields["to_department"],
                "from_department_name": transfer_fields["from_department_name"],
                "to_department_name": transfer_fields["to_department_name"],
                "from_priority": transfer_fields["from_priority"],
                "to_priority": transfer_fields["to_priority"],
                "reason": comment or "流程调整转交处理",
                "comment": f"{route_prefix}：{comment}" if comment else default_comment,
                "timestamp_utc": format_utc_iso(now_utc),
            }
        )
    logs.append(log_entry)

    ticket.status = next_status
    ticket.workflow_logs = json.dumps(logs, ensure_ascii=False)
    ticket.updated_at = now_utc

    db.commit()
    db.refresh(ticket)

    return {
        "status": "SUCCESS",
        "ticket_id": ticket.ticket_id,
        "action": action,
        "previous_status": prev_status,
        "current_status": next_status,
        "data": _serialize_ticket(ticket, current_user),
    }

"""System Permission Request Tool Implementation with Real DB Ticket & Approval Persistence."""

from __future__ import annotations

import asyncio
from datetime import datetime
import sys
from typing import Any, Dict, Optional, Tuple
import uuid

from sqlalchemy.orm import Session

from backend.core.departments import (
    TICKET_STATUS_LABELS,
    build_initial_workflow_logs,
    get_department_name,
    get_ticket_type_meta,
    resolve_ticket_creation_fields,
)
import backend.db.session as db_session
from backend.models.approval import Approval
from backend.models.ticket import Ticket
from backend.models.user import User
from backend.tools.registry import register_tool

_PERMISSION_LEVEL_ALIASES: Dict[str, str] = {
    "read": "read",
    "readonly": "read",
    "ro": "read",
    "只读": "read",
    "查看": "read",
    "write": "write",
    "rw": "write",
    "readwrite": "write",
    "读写": "write",
    "编辑": "write",
    "修改": "write",
    "admin": "admin",
    "administrator": "admin",
    "管理员": "admin",
    "管理": "admin",
}


def normalize_permission_level(permission_level: str) -> str:
    """Normalizes permission level string to canonical read/write/admin."""
    raw = str(permission_level or "").strip().lower()
    norm = _PERMISSION_LEVEL_ALIASES.get(raw)
    if norm is None:
        raise ValueError("permission_level 必须为 read、write 或 admin 之一")
    return norm


def resolve_applicant_from_db(
    db: Session,
    user_id: Optional[str],
) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str], str]:
    """Defensively resolves User identity by username (if present) or employee_id."""
    clean_uid = str(user_id or "").strip()
    if not clean_uid or clean_uid == "u_ws_default":
        return None, None, None, None, "employee"

    user_obj: Optional[User] = None
    username_col = getattr(User, "username", None)
    if username_col is not None:
        user_obj = (
            db.query(User)
            .filter((username_col == clean_uid) | (User.employee_id == clean_uid))
            .first()
        )
    else:
        user_obj = db.query(User).filter(User.employee_id == clean_uid).first()

    if user_obj is not None:
        u_username = str(getattr(user_obj, "username", None) or clean_uid)
        u_role = str(getattr(user_obj, "role", None) or "employee")
        return u_username, user_obj.employee_id, user_obj.name, user_obj.department, u_role

    return clean_uid, None, None, None, "employee"


def persist_ticket_with_approval(
    db: Session,
    *,
    title: str,
    description: str,
    priority: str,
    department: str,
    ticket_type: str,
    approval_item_name: str,
    approval_reason: str,
    unit_price: float,
    total_price: float,
    thread_prefix: str,
    user_id: Optional[str],
) -> Tuple[Ticket, Approval, str, Optional[str], Optional[str]]:
    """Persists linked Ticket(PENDING_APPROVAL) and Approval(PENDING) rows atomically."""
    app_username, app_emp_id, app_name, app_dept, actor_role = resolve_applicant_from_db(db, user_id)
    p_code, dept_code, t_type, _, initial_status, sla = resolve_ticket_creation_fields(
        priority=priority,
        department=department,
        ticket_type=ticket_type,
        requires_approval=True,
    )

    now_utc = datetime.utcnow()
    today_str = now_utc.strftime("%Y%m%d")
    suffix = uuid.uuid4().hex[:6].upper()
    ticket_id = f"TICK-{today_str}-{suffix}"
    approval_id = f"APP-{today_str}-{suffix}"
    thread_id = f"{thread_prefix}_{approval_id.lower()}"

    workflow_logs = build_initial_workflow_logs(
        initial_status=initial_status,
        department_code=dept_code,
        ticket_type=t_type,
        actor_username=app_username or "system",
        actor_name=app_name or "企业员工",
        actor_role=actor_role,
        created_at=now_utc,
    )

    ticket_obj = Ticket(
        ticket_id=ticket_id,
        title=title[:200],
        description=description,
        ticket_type=t_type,
        requires_approval=True,
        priority=p_code,
        department=dept_code,
        status=initial_status,
        applicant_employee_id=app_emp_id,
        applicant_username=app_username,
        applicant_name=app_name,
        applicant_department=app_dept,
        workflow_logs=workflow_logs,
        response_sla=sla["response_sla"],
        resolution_sla=sla["resolution_sla"],
        action_taken=sla["action"],
        created_at=now_utc,
        updated_at=now_utc,
    )
    db.add(ticket_obj)
    db.flush()

    approval_obj = Approval(
        approval_id=approval_id,
        thread_id=thread_id,
        purchase_id=None,
        ticket_id=ticket_obj.ticket_id,
        item_name=approval_item_name[:100],
        quantity=1,
        unit_price=unit_price,
        total_price=total_price,
        department=get_department_name(dept_code),
        reason=approval_reason[:200],
        status="PENDING",
        applicant_username=app_username,
        applicant_name=app_name,
        created_at=now_utc,
        updated_at=now_utc,
    )
    db.add(approval_obj)
    db.commit()
    db.refresh(ticket_obj)
    db.refresh(approval_obj)
    return ticket_obj, approval_obj, dept_code, app_username, app_name


async def agrant_system_permission(
    system_name: str,
    permission_level: str,
    reason: str,
    duration_days: int = 30,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Asynchronously submits a system permission request persisted in Ticket and Approval tables."""
    return await asyncio.to_thread(
        grant_system_permission,
        system_name=system_name,
        permission_level=permission_level,
        reason=reason,
        duration_days=duration_days,
        user_id=user_id,
    )


@register_tool(
    name="grant_system_permission",
    description="提交企业内部系统访问权限申请（如 VPN、ZTNA 零信任、GitLab、云控制台、数据库等），写入真实工单与待审批记录",
    parameters={
        "type": "object",
        "properties": {
            "system_name": {"type": "string", "description": "目标系统名称 (例如: VPN, ZTNA, GitLab, AWS 控制台)"},
            "permission_level": {"type": "string", "description": "权限等级 (read / write / admin)"},
            "reason": {"type": "string", "description": "申请该系统权限的业务事由说明"},
            "duration_days": {"type": "integer", "description": "权限有效期天数 (1-365 天，默认 30 天)"},
            "user_id": {"type": "string", "description": "可选申请人账号或工号"},
        },
        "required": ["system_name", "permission_level", "reason"],
    },
    async_func=agrant_system_permission,
    risk_level="destructive",
    required_roles=(),
    domain="security",
    examples=(
        "申请开通GitLab代码仓库的read权限，有效期30天，用于代码审计",
        "帮我申请ERP财务系统的只读查询权限，14天，季度对账需要",
        "我要进Jira项目看板改任务状态，帮我开个编辑权限用60天",
        "开通ZTNA零信任访问，read权限，30天，远程运维",
        "申请开通Confluence知识库写权限，15天，更新架构文档",
    ),
)
def grant_system_permission(
    system_name: str,
    permission_level: str,
    reason: str,
    duration_days: int = 30,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Submits a system permission request and persists real Ticket + Approval records."""
    clean_sys = str(system_name or "").strip()
    clean_reason = str(reason or "").strip()
    if not clean_sys:
        raise ValueError("system_name 不能为空")
    if not clean_reason:
        raise ValueError("reason 不能为空")
    lvl = normalize_permission_level(permission_level)
    try:
        clean_days = int(duration_days)
    except (TypeError, ValueError) as exc:
        raise ValueError("duration_days 必须为正整数") from exc
    if clean_days < 1 or clean_days > 365:
        raise ValueError("duration_days 必须在 1 至 365 天之间")

    dept_input = "SECURITY" if lvl == "admin" else "IT"
    ticket_type_input = "SECURITY_REVIEW" if lvl == "admin" else "GENERAL"
    priority_input = "P2" if lvl == "admin" else "P3"

    low_sys = clean_sys.lower()
    is_ztna = any(k in low_sys for k in ("vpn", "ztna", "零信任", "zero trust"))
    policy_notes = []
    if is_ztna:
        policy_notes.append("遵循零信任(ZTNA)最小权限原则，单次会话最长 12 小时须重新认证并强制启用 MFA，严禁转借账号。")
    if lvl == "admin":
        policy_notes.append("管理员高危权限须安全主管与部门主管审批，操作全程留存审计日志。")
    if not policy_notes:
        policy_notes.append("权限开通遵循最小必要原则，到期自动回收。")

    desc_text = (
        f"申请系统：{clean_sys}；权限等级：{lvl}；"
        f"有效期：{clean_days} 天；申请事由：{clean_reason}；"
        f"合规提示：{' '.join(policy_notes)}"
    )

    session_cls = getattr(sys.modules[__name__], "SessionLocal", None) or db_session.SessionLocal
    with db_session.session_scope(session_cls) as db:
        ticket_obj, approval_obj, dept_code, app_username, app_name = persist_ticket_with_approval(
            db,
            title=f"系统权限申请：{clean_sys} ({lvl})",
            description=desc_text,
            priority=priority_input,
            department=dept_input,
            ticket_type=ticket_type_input,
            approval_item_name=f"系统权限:{clean_sys}({lvl},{clean_days}天)",
            approval_reason=clean_reason,
            unit_price=0.0,
            total_price=0.0,
            thread_prefix="perm",
            user_id=user_id,
        )

    return {
        "status": "SUCCESS",
        "ticket_id": ticket_obj.ticket_id,
        "approval_id": approval_obj.approval_id,
        "title": ticket_obj.title,
        "description": ticket_obj.description,
        "ticket_status": ticket_obj.status,
        "status_label": TICKET_STATUS_LABELS.get(ticket_obj.status, ticket_obj.status),
        "approval_status": approval_obj.status,
        "system_name": clean_sys,
        "permission_level": lvl,
        "duration_days": clean_days,
        "reason": clean_reason,
        "is_ztna": is_ztna,
        "policy_notes": policy_notes,
        "department": dept_code,
        "department_name": get_department_name(dept_code),
        "ticket_type": ticket_obj.ticket_type,
        "ticket_type_label": get_ticket_type_meta(ticket_obj.ticket_type)["label"],
        "requires_approval": True,
        "applicant_username": app_username,
        "applicant_name": app_name,
        "response_sla": ticket_obj.response_sla,
        "resolution_sla": ticket_obj.resolution_sla,
        "created_at": ticket_obj.created_at.strftime("%Y-%m-%d %H:%M:%S"),
        "message": (
            f"已提交 {clean_sys}（{lvl} 权限，有效期 {clean_days} 天）申请，"
            f"关联工单 {ticket_obj.ticket_id} 与审批单 {approval_obj.approval_id} 已创建，等待主管审批。"
        ),
    }
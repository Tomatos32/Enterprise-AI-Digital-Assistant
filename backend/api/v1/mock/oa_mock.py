"""OA Enterprise System Mock REST API Router."""

import random
from datetime import datetime
from typing import Optional, Dict, Any
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from backend.core.departments import (
    TICKET_SLA_METRICS,
    TICKET_STATUS_LABELS,
    build_initial_workflow_logs,
    get_department_name,
    get_ticket_type_meta,
    resolve_ticket_creation_fields,
)
from backend.db.session import get_db
from backend.models.ticket import Ticket

router = APIRouter()

SLA_METRICS = TICKET_SLA_METRICS


class TicketCreateRequest(BaseModel):
    title: str = Field(..., description="工单标题")
    description: str = Field(..., description="故障或需求描述")
    priority: Optional[str] = Field("P3", description="工单优先级 (P0-P4)")
    department: Optional[str] = Field("IT", description="受理部门")
    ticket_type: Optional[str] = Field("GENERAL", description="工单类型")
    requires_approval: Optional[bool] = Field(None, description="是否需要主管审批")
    applicant_username: Optional[str] = Field(None, description="申请人账号")
    applicant_name: Optional[str] = Field(None, description="申请人姓名")
    applicant_department: Optional[str] = Field(None, description="申请人所属部门")


class EmailSendRequest(BaseModel):
    to_email: str = Field(..., description="收件人邮箱")
    subject: str = Field(..., description="邮件主题")
    body: str = Field(..., description="邮件正文")


@router.post("/tickets")
def create_oa_ticket(
    req: TicketCreateRequest,
    db: Session = Depends(get_db)
) -> Dict[str, Any]:
    """
    Mock OA API: Submit an OA service ticket and persist to Ticket table.
    """
    p_code, dept_code, t_type, req_app, initial_status, sla = resolve_ticket_creation_fields(
        priority=req.priority,
        department=req.department,
        ticket_type=req.ticket_type,
        requires_approval=req.requires_approval,
    )

    ticket_num = random.randint(1000, 9999)
    today_str = datetime.now().strftime("%Y%m%d")
    ticket_id = f"TICK-{today_str}-{ticket_num}"
    now_utc = datetime.utcnow()

    workflow_logs = build_initial_workflow_logs(
        initial_status=initial_status,
        department_code=dept_code,
        ticket_type=t_type,
        actor_username=req.applicant_username or "system",
        actor_name=req.applicant_name or "企业员工",
        actor_role="employee",
        created_at=now_utc,
    )

    t_obj = Ticket(
        ticket_id=ticket_id,
        title=req.title,
        description=req.description,
        ticket_type=t_type,
        requires_approval=req_app,
        priority=p_code,
        department=dept_code,
        status=initial_status,
        applicant_username=req.applicant_username,
        applicant_name=req.applicant_name,
        applicant_department=req.applicant_department,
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
        "ticket_type_label": get_ticket_type_meta(t_obj.ticket_type)["label"],
        "requires_approval": bool(t_obj.requires_approval),
        "priority": t_obj.priority,
        "department": t_obj.department,
        "department_name": get_department_name(t_obj.department),
        "ticket_status": t_obj.status,
        "status_label": TICKET_STATUS_LABELS.get(t_obj.status, t_obj.status),
        "applicant_username": t_obj.applicant_username,
        "applicant_name": t_obj.applicant_name,
        "response_sla": t_obj.response_sla,
        "resolution_sla": t_obj.resolution_sla,
        "action_taken": t_obj.action_taken,
        "created_at": t_obj.created_at.strftime("%Y-%m-%d %H:%M:%S")
    }


@router.post("/email")
def send_oa_email(
    req: EmailSendRequest
) -> Dict[str, Any]:
    """
    Mock OA API: Send simulated email notification.
    """
    if "@" not in req.to_email:
        return {
            "status": "ERROR",
            "message": f"无效的邮箱地址格式: '{req.to_email}'"
        }

    msg_num = random.randint(100000, 999999)
    message_id = f"MSG-EML-{msg_num}"

    return {
        "status": "SENT",
        "message_id": message_id,
        "to_email": req.to_email,
        "subject": req.subject,
        "body_preview": req.body[:100] + ("..." if len(req.body) > 100 else ""),
        "sent_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }

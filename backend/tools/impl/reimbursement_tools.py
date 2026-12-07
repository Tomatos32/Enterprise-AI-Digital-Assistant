"""Reimbursement Submission Tool Implementation with Real DB Ticket & Approval Persistence."""

from __future__ import annotations

import asyncio
import math
import sys
from typing import Any, Dict, Optional

from backend.core.departments import (
    TICKET_STATUS_LABELS,
    get_department_name,
    get_ticket_type_meta,
)
import backend.db.session as db_session
from backend.tools.impl.permission_tools import persist_ticket_with_approval
from backend.tools.registry import register_tool


async def asubmit_reimbursement(
    category: str,
    amount: float,
    reason: str,
    expense_date: Optional[str] = None,
    receipt_no: Optional[str] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Asynchronously submits a reimbursement claim persisted in Ticket and Approval tables."""
    return await asyncio.to_thread(
        submit_reimbursement,
        category=category,
        amount=amount,
        reason=reason,
        expense_date=expense_date,
        receipt_no=receipt_no,
        user_id=user_id,
    )


@register_tool(
    name="submit_reimbursement",
    description="提交员工费用报销申请（差旅交通、住宿、餐饮补贴、办公采购等），写入真实财务工单与待审批记录",
    parameters={
        "type": "object",
        "properties": {
            "category": {"type": "string", "description": "报销费用类别 (例如: 差旅交通费, 差旅住宿费, 餐饮补贴)"},
            "amount": {"type": "number", "description": "报销总金额 (单位: 元 RMB，必须大于 0)"},
            "reason": {"type": "string", "description": "报销业务事由说明"},
            "expense_date": {"type": "string", "description": "可选费用发生日期 (例如: 2026-12-01)"},
            "receipt_no": {"type": "string", "description": "可选发票或票据编号"},
            "user_id": {"type": "string", "description": "可选申请人账号或工号"},
        },
        "required": ["category", "amount", "reason"],
    },
    async_func=asubmit_reimbursement,
)
def submit_reimbursement(
    category: str,
    amount: float,
    reason: str,
    expense_date: Optional[str] = None,
    receipt_no: Optional[str] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Submits a reimbursement claim and persists real Ticket + Approval records without fabricating amounts."""
    clean_category = str(category or "").strip()
    clean_reason = str(reason or "").strip()
    if not clean_category:
        raise ValueError("category 不能为空")
    if not clean_reason:
        raise ValueError("reason 不能为空")
    try:
        parsed_amount = float(amount)
    except (TypeError, ValueError) as exc:
        raise ValueError("amount 必须为大于 0 的有效金额") from exc
    if not math.isfinite(parsed_amount) or parsed_amount <= 0:
        raise ValueError("amount 必须大于 0")
    clean_amount = round(parsed_amount, 2)

    clean_date = str(expense_date).strip() if expense_date and str(expense_date).strip() else None
    clean_receipt = str(receipt_no).strip() if receipt_no and str(receipt_no).strip() else None

    desc_parts = [
        f"报销类别：{clean_category}",
        f"报销金额：￥{clean_amount:,.2f}",
        f"报销事由：{clean_reason}",
    ]
    if clean_date:
        desc_parts.append(f"费用日期：{clean_date}")
    if clean_receipt:
        desc_parts.append(f"发票/票据号：{clean_receipt}")

    session_cls = getattr(sys.modules[__name__], "SessionLocal", None) or db_session.SessionLocal
    with db_session.session_scope(session_cls) as db:
        ticket_obj, approval_obj, dept_code, app_username, app_name = persist_ticket_with_approval(
            db,
            title=f"费用报销申请：{clean_category} (￥{clean_amount:,.2f})",
            description="；".join(desc_parts),
            priority="P2" if clean_amount > 5000.0 else "P3",
            department="FINANCE",
            ticket_type="FINANCE_REQUEST",
            approval_item_name=f"费用报销:{clean_category}",
            approval_reason=clean_reason,
            unit_price=clean_amount,
            total_price=clean_amount,
            thread_prefix="reimb",
            user_id=user_id,
        )

    return {
        "status": "SUCCESS",
        "ticket_id": ticket_obj.ticket_id,
        "approval_id": approval_obj.approval_id,
        "ticket_status": ticket_obj.status,
        "status_label": TICKET_STATUS_LABELS.get(ticket_obj.status, ticket_obj.status),
        "approval_status": approval_obj.status,
        "category": clean_category,
        "amount": clean_amount,
        "reason": clean_reason,
        "expense_date": clean_date,
        "receipt_no": clean_receipt,
        "department": dept_code,
        "department_name": get_department_name(dept_code),
        "ticket_type": ticket_obj.ticket_type,
        "ticket_type_label": get_ticket_type_meta(ticket_obj.ticket_type)["label"],
        "requires_approval": True,
        "high_value_review": clean_amount > 5000.0,
        "applicant_username": app_username,
        "applicant_name": app_name,
        "response_sla": ticket_obj.response_sla,
        "resolution_sla": ticket_obj.resolution_sla,
        "created_at": ticket_obj.created_at.strftime("%Y-%m-%d %H:%M:%S"),
        "message": (
            f"已提交 {clean_category} 报销申请（金额 ￥{clean_amount:,.2f}），"
            f"关联工单 {ticket_obj.ticket_id} 与审批单 {approval_obj.approval_id} 已创建，等待财务主管审批。"
        ),
    }
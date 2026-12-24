"""Reimbursement Submission Tool Implementation with Real DB Ticket & Approval Persistence."""

from __future__ import annotations

import asyncio
from datetime import datetime
import math
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

from backend.core.departments import (
    TICKET_STATUS_LABELS,
    get_department_name,
    get_ticket_type_meta,
)
import backend.db.session as db_session
from backend.tools.impl.permission_tools import persist_ticket_with_approval
from backend.tools.registry import register_tool


_CITY_TIER_ALIASES: Dict[str, str] = {
    "一类": "一类",
    "一线": "一类",
    "二类": "二类",
    "二线": "二类",
    "三类": "三类",
    "三线": "三类",
}
_CITY_TIER_CAPS: Dict[str, str] = {
    "一类": "一类/一线城市上限：住宿 600 元/晚，餐补 150 元/天，市内交通 150 元/天",
    "二类": "二类/二线城市上限：住宿 450 元/晚，餐补 120 元/天，市内交通 150 元/天",
    "三类": "三类/三线城市上限：住宿 350 元/晚，餐补 100 元/天，市内交通 150 元/天",
}


def _normalize_city_tier(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    cleaned = str(raw).strip()
    return next((v for k, v in _CITY_TIER_ALIASES.items() if k in cleaned), None)


def _compute_reimbursement_policy_notes(
    category: str,
    amount: float,
    expense_date: Optional[str],
    city_tier: Optional[str],
) -> Tuple[Optional[str], List[str]]:
    norm_tier = _normalize_city_tier(city_tier)
    notes: List[str] = []
    if norm_tier and norm_tier in _CITY_TIER_CAPS:
        notes.append(_CITY_TIER_CAPS[norm_tier])
    else:
        notes.append("差旅标准参考：住宿一/二/三类上限 600/450/350 元/晚，餐补 150/120/100 元/天，市内打车上限 150 元/天。")
    notes.append("常规报销须在费用发生后 15 个工作日内提交；超期 30-60 天须部门VP与财务总监双签，超 60 天原则不予受理。")

    if expense_date:
        m = re.search(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})", expense_date)
        if m:
            try:
                exp_dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
                age_days = (datetime.now().date() - exp_dt).days
                if age_days > 60:
                    notes.append(f"超期预警：费用日期距今已 {age_days} 天（超过 60 天不予受理红线），请核实或改走财务特批复核。")
                elif age_days > 30:
                    notes.append(f"超期提醒：费用日期距今已 {age_days} 天（30-60 天区间），须附书面延迟说明并经部门VP与财务总监双签。")
            except ValueError:
                pass
    return norm_tier, notes


async def asubmit_reimbursement(
    category: str,
    amount: float,
    reason: str,
    expense_date: Optional[str] = None,
    receipt_no: Optional[str] = None,
    city_tier: Optional[str] = None,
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
        city_tier=city_tier,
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
            "city_tier": {"type": "string", "description": "可选出差城市等级 (一类/二类/三类)"},
            "user_id": {"type": "string", "description": "可选申请人账号或工号"},
        },
        "required": ["category", "amount", "reason"],
    },
    async_func=asubmit_reimbursement,
    risk_level="write",
    required_roles=(),
    domain="finance",
    examples=(
        "帮我报销昨天出差高铁票600元，类别差旅交通，一类城市拜访客户",
        "提交餐饮报销380元，发票号齐全，团队项目上线加班餐",
        "我昨天打车见客户花了120元，帮我提交费用报销",
        "帮我报销差旅大巴费450元，票据齐全，客户现场实施",
        "买了几本技术书花了240元，帮我走学习资料报销",
    ),
)
def submit_reimbursement(
    category: str,
    amount: float,
    reason: str,
    expense_date: Optional[str] = None,
    receipt_no: Optional[str] = None,
    city_tier: Optional[str] = None,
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
    norm_tier, policy_notes = _compute_reimbursement_policy_notes(
        clean_category, clean_amount, clean_date, city_tier
    )

    desc_parts = [
        f"报销类别：{clean_category}",
        f"报销金额：￥{clean_amount:,.2f}",
        f"报销事由：{clean_reason}",
    ]
    if norm_tier:
        desc_parts.append(f"城市等级：{norm_tier}")
    if clean_date:
        desc_parts.append(f"费用日期：{clean_date}")
    if clean_receipt:
        desc_parts.append(f"发票/票据号：{clean_receipt}")
    desc_parts.append(f"合规提示：{' '.join(policy_notes)}")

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
        "title": ticket_obj.title,
        "description": ticket_obj.description,
        "ticket_status": ticket_obj.status,
        "status_label": TICKET_STATUS_LABELS.get(ticket_obj.status, ticket_obj.status),
        "approval_status": approval_obj.status,
        "category": clean_category,
        "amount": clean_amount,
        "reason": clean_reason,
        "expense_date": clean_date,
        "receipt_no": clean_receipt,
        "city_tier": norm_tier,
        "policy_notes": policy_notes,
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
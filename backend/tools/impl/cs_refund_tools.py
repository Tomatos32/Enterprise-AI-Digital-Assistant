"""Customer Service Refund & Compensation Tiered Authorization Tool (CS-02)."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from backend.adapters.factory import get_oa_adapter
from backend.tools.impl.ticket_tools import normalize_ticket_draft
from backend.tools.registry import register_tool
from backend.tools.ticket_polisher import apolish_domain_draft, format_structured_domain_description

_COMPENSATION_ALIASES: Dict[str, str] = {
    "退款": "退款",
    "原路退款": "退款",
    "refund": "退款",
    "代金券": "代金券",
    "优惠券": "代金券",
    "voucher": "代金券",
    "现金赔偿": "现金赔偿",
    "赔偿": "现金赔偿",
    "赔付": "现金赔偿",
    "compensation": "现金赔偿",
}


def evaluate_cs_refund_tier(amount: float) -> Dict[str, Any]:
    """Evaluates 06_CS tiered authorization thresholds for customer refunds & compensation."""
    if amount <= 500.0:
        return {
            "refund_tier": "L1_DIRECT",
            "requires_approval": False,
            "priority": "P3",
            "approval_chain": "L1 一线客服直接受理（<=500元免审批）",
            "policy_note": "单笔 <= 500 元由一线客服直接处理赔付，无需升级主管审批。",
        }
    if amount <= 5000.0:
        return {
            "refund_tier": "L2_CS_SUPERVISOR",
            "requires_approval": True,
            "priority": "P2",
            "approval_chain": "L2 客服主管审批（500-5,000元）",
            "policy_note": "单笔 500 至 5,000 元须提交客服主管审核批准后执行。",
        }
    if amount <= 50000.0:
        return {
            "refund_tier": "L3_CS_DIRECTOR",
            "requires_approval": True,
            "priority": "P2",
            "approval_chain": "L3 客服总监审批（5,000-50,000元）",
            "policy_note": "单笔 5,000 至 50,000 元须提交客服总监审批并附客户沟通核实记录。",
        }
    return {
        "refund_tier": "L4_CEO",
        "requires_approval": True,
        "priority": "P1",
        "approval_chain": "CEO 最高权限特批（>50,000元）",
        "policy_note": "单笔超过 50,000 元属于重大客户赔付，自动升级 P1 并须报 CEO 审批特批。",
    }


def build_customer_refund_draft(
    *,
    customer_name: str,
    amount: float,
    reason: str,
    order_no: Optional[str] = None,
    compensation_type: str = "退款",
) -> Dict[str, Any]:
    """Builds a pure zero-DB CS_SUPPORT draft preserving tiered requires_approval."""
    clean_cust = str(customer_name or "").strip()
    clean_reason = str(reason or "").strip()
    if not clean_cust:
        raise ValueError("customer_name 不能为空")
    if not clean_reason:
        raise ValueError("reason 不能为空")
    parsed_amt = float(amount)
    if not math.isfinite(parsed_amt) or parsed_amt <= 0:
        raise ValueError("amount 必须为大于 0 的有限数值")
    clean_amt = round(parsed_amt, 2)

    raw_comp = str(compensation_type or "退款").strip()
    norm_comp = _COMPENSATION_ALIASES.get(raw_comp.lower()) or _COMPENSATION_ALIASES.get(raw_comp)
    if not norm_comp:
        raise ValueError("compensation_type 必须为 退款 / 代金券 / 现金赔偿 之一")

    tier = evaluate_cs_refund_tier(clean_amt)
    title = f"客户{norm_comp}申请：{clean_cust}（￥{clean_amt:,.2f}）"[:60]
    sections: List[Tuple[str, str]] = [
        ("客户名称", clean_cust),
        ("补偿方式", norm_comp),
        ("申请金额", f"￥{clean_amt:,.2f}"),
    ]
    if order_no and str(order_no).strip():
        sections.append(("关联订单号", str(order_no).strip()))
    sections.append(("申请事由", clean_reason))
    sections.append(("授权级别", tier["approval_chain"]))
    sections.append(("制度规范", tier["policy_note"]))
    description = format_structured_domain_description(sections, prose_lead=f"提交{title}")

    draft = normalize_ticket_draft(
        {
            "title": title,
            "description": description,
            "department": "CS",
            "ticket_type": "CS_SUPPORT",
            "priority": tier["priority"],
            "requires_approval": tier["requires_approval"],
            "source_tool": "apply_customer_refund",
        },
        draft_index=1,
    )
    return {
        "rejected": False,
        "draft": draft,
        "customer_name": clean_cust,
        "amount": clean_amt,
        "compensation_type": norm_comp,
        "refund_tier": tier["refund_tier"],
        "requires_approval": tier["requires_approval"],
        "approval_chain": tier["approval_chain"],
        "policy_notes": [tier["policy_note"]],
    }


async def aapply_customer_refund(
    customer_name: str,
    amount: float,
    reason: str,
    order_no: Optional[str] = None,
    compensation_type: str = "退款",
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Asynchronously submits a tiered customer refund/compensation ticket through OA Adapter."""
    built = build_customer_refund_draft(
        customer_name=customer_name,
        amount=amount,
        reason=reason,
        order_no=order_no,
        compensation_type=compensation_type,
    )
    built = await apolish_domain_draft(
        built,
        source_tool="apply_customer_refund",
        raw_user_text=str(reason or ""),
    )
    draft = built["draft"]
    res = await get_oa_adapter().acreate_ticket(
        title=draft["title"],
        description=draft["description"],
        priority=draft["priority"],
        department=draft["department"],
        ticket_type=draft["ticket_type"],
        requires_approval=draft["requires_approval"],
        applicant_username=user_id,
    )
    for k in (
        "customer_name",
        "amount",
        "compensation_type",
        "refund_tier",
        "approval_chain",
        "policy_notes",
    ):
        res[k] = built[k]
    return res


@register_tool(
    name="apply_customer_refund",
    description="提交客户退款与经济赔偿申请，按 <=500(L1直赔)/500-5000(L2主管)/5000-50000(L3总监)/>50000(CEO) 分级授权自动匹配审批门禁",
    async_func=aapply_customer_refund,
    risk_level="destructive",
    required_roles=(),
    domain="cs",
    examples=(
        "帮客户星辰科技申请退款3000元，订单交付延迟",
        "给蓝海集团办个代金券补偿800元，因为客服响应慢",
        "客户华盛贸易要求退款1500元，发错货了请帮我提单",
        "退款申请，盛大电子，1200元，接口故障补偿",
        "客户远航物流因为系统宕机要求现金赔偿2500元，帮我提申请",
    ),
)
def apply_customer_refund(
    customer_name: str,
    amount: float,
    reason: str,
    order_no: Optional[str] = None,
    compensation_type: str = "退款",
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Submits a tiered customer refund/compensation ticket through OA Adapter."""
    built = build_customer_refund_draft(
        customer_name=customer_name,
        amount=amount,
        reason=reason,
        order_no=order_no,
        compensation_type=compensation_type,
    )
    draft = built["draft"]
    res = get_oa_adapter().create_ticket(
        title=draft["title"],
        description=draft["description"],
        priority=draft["priority"],
        department=draft["department"],
        ticket_type=draft["ticket_type"],
        requires_approval=draft["requires_approval"],
        applicant_username=user_id,
    )
    for k in (
        "customer_name",
        "amount",
        "compensation_type",
        "refund_tier",
        "approval_chain",
        "policy_notes",
    ):
        res[k] = built[k]
    return res

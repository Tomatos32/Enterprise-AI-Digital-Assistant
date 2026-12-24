"""Finance Special Request Tool: Hospitality Pre-Approval, Over-Standard Hotel & Overdue Claims."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from backend.adapters.factory import get_oa_adapter
from backend.tools.impl.ticket_tools import normalize_ticket_draft
from backend.tools.registry import register_tool
from backend.tools.ticket_polisher import apolish_domain_draft, format_structured_domain_description

_REQ_TYPE_ALIASES: Dict[str, str] = {
    "hospitality_pre_approval": "hospitality_pre_approval",
    "商务招待": "hospitality_pre_approval",
    "招待事前申请": "hospitality_pre_approval",
    "over_standard_hotel": "over_standard_hotel",
    "超标住宿": "over_standard_hotel",
    "超标住宿特批": "over_standard_hotel",
    "overdue_reimbursement": "overdue_reimbursement",
    "超期报销": "overdue_reimbursement",
    "逾期报销": "overdue_reimbursement",
}

_CITY_TIER_ALIASES: Dict[str, str] = {
    "一类": "一类",
    "一线": "一类",
    "二类": "二类",
    "二线": "二类",
    "三类": "三类",
    "三线": "三类",
}


def _norm_city_tier(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    s = str(raw).strip()
    return next((v for k, v in _CITY_TIER_ALIASES.items() if k in s), None)


def build_finance_special_draft(
    *,
    request_type: str,
    amount: float,
    reason: str,
    city_tier: Optional[str] = None,
    client_count: Optional[int] = None,
    host_count: Optional[int] = None,
    overdue_days: Optional[int] = None,
) -> Dict[str, Any]:
    """Builds a pure zero-DB FINANCE_REQUEST draft or hard-rejects >60d overdue claims."""
    raw_rt = str(request_type or "").strip()
    norm_rt = _REQ_TYPE_ALIASES.get(raw_rt.lower()) or _REQ_TYPE_ALIASES.get(raw_rt)
    if not norm_rt:
        raise ValueError("request_type 必须为 hospitality_pre_approval/over_standard_hotel/overdue_reimbursement 之一")

    clean_reason = str(reason or "").strip()
    if not clean_reason:
        raise ValueError("reason 不能为空")

    if norm_rt == "overdue_reimbursement" and overdue_days is not None and int(overdue_days) > 60:
        od = int(overdue_days)
        return {
            "rejected": True,
            "policy_violation": "OVERDUE_OVER_60_DAYS",
            "request_type": norm_rt,
            "overdue_days": od,
            "policy_notes": [
                "费用发生超过 60 天不予受理（30-60 天须部门VP与财务总监双签特批）。"
            ],
            "message": (
                f"抱歉，根据《差旅费用与财务报销标准》规定，费用发生超过 60 天的超期报销（当前已超期 {od} 天）"
                "原则上不予受理，本次未提交任何审批或报销单据。"
            ),
        }

    parsed_amt = float(amount)
    if not math.isfinite(parsed_amt) or parsed_amt <= 0:
        raise ValueError("amount 必须为大于 0 的有限数值")
    clean_amt = round(parsed_amt, 2)

    norm_tier = _norm_city_tier(city_tier)
    notes: List[str] = []
    compliance_alerts: List[str] = []
    approval_chain = "部门主管 + 财务主管审批"
    priority = "P3"
    within_standard = True
    per_capita: Optional[float] = None
    per_capita_limit: Optional[float] = None
    max_hosts_allowed: Optional[int] = None

    if norm_rt == "hospitality_pre_approval":
        per_capita_limit = 400.0 if norm_tier == "一类" else (250.0 if norm_tier in ("二类", "三类") else 400.0)
        notes.append("商务招待人均标准：一类城市 <= 400 元/人，二/三类城市 <= 250 元/人。")
        notes.append("陪餐人数规范：客户 <= 5 人时我方陪餐 <= 3 人；客户 > 5 人时我方陪餐 <= 客户人数的 50%。")

        if client_count is not None and int(client_count) > 0:
            c_cnt = int(client_count)
            max_hosts_allowed = 3 if c_cnt <= 5 else int(c_cnt * 0.5)
            h_cnt = int(host_count) if host_count is not None else 0
            if host_count is not None and h_cnt > max_hosts_allowed:
                within_standard = False
                compliance_alerts.append(
                    f"陪餐比例预警：客户 {c_cnt} 人对应我方陪餐上限 {max_hosts_allowed} 人，当前申报 {h_cnt} 人。"
                )
            total_diners = c_cnt + h_cnt
            if total_diners > 0:
                per_capita = round(clean_amt / total_diners, 2)
                if per_capita > per_capita_limit:
                    within_standard = False
                    compliance_alerts.append(
                        f"人均超标预警：人均 ￥{per_capita:,.2f} 超过当前城市上限 ￥{per_capita_limit:,.0f}/人。"
                    )
        if not within_standard:
            approval_chain = "部门VP + 财务总监特批（超标/超比例复核）"
            priority = "P2"
        else:
            approval_chain = "部门主管 + 财务事前备案"
        title = f"商务招待事前申请（￥{clean_amt:,.2f}）"
    elif norm_rt == "over_standard_hotel":
        approval_chain = "部门VP审批 + 财务部备案"
        priority = "P2"
        notes.append(
            "住宿基准上限：一线 600 元/晚、二线 450 元/晚、三线 350 元/晚；旺季/特殊情况超出标准 20% 以上须部门VP审批并报财务备案。"
        )
        title = f"超标住宿特批申请（￥{clean_amt:,.2f}）"
    else:
        od_val = int(overdue_days) if overdue_days is not None else None
        if od_val is not None and 30 < od_val <= 60:
            approval_chain = "部门VP + 财务总监双签"
            priority = "P2"
            notes.append(
                f"当前超期 {od_val} 天（30-60 天区间），须附书面延迟说明并经部门VP与财务总监双签批准（>60 天不予受理）。"
            )
        else:
            approval_chain = "财务主管 + 部门VP（超30天须VP与财务总监双签）"
            notes.append("常规报销须在 15 个工作日内提交；超期 30-60 天须部门VP与财务总监双签，超过 60 天不予受理。")
        title = f"超期报销特批申请（￥{clean_amt:,.2f}）"

    sections: List[Tuple[str, str]] = [("申请金额", f"￥{clean_amt:,.2f}"), ("申请事由", clean_reason)]
    if norm_tier:
        sections.append(("城市等级", norm_tier))
    if client_count is not None:
        sections.append(("客户人数", f"{int(client_count)} 人"))
    if host_count is not None:
        sections.append(("我方陪餐", f"{int(host_count)} 人"))
    if per_capita is not None:
        sections.append(("测算人均", f"￥{per_capita:,.2f}/人"))
    if overdue_days is not None:
        sections.append(("超期天数", f"{int(overdue_days)} 天"))
    if compliance_alerts:
        sections.append(("合规预警", " ".join(compliance_alerts)))
    sections.append(("审批链路", approval_chain))
    sections.append(("制度规范", " ".join(notes)))
    description = format_structured_domain_description(sections, prose_lead=f"提交{title}")

    draft = normalize_ticket_draft(
        {
            "title": title,
            "description": description,
            "department": "FINANCE",
            "ticket_type": "FINANCE_REQUEST",
            "priority": priority,
            "requires_approval": True,
            "source_tool": "apply_finance_special_request",
        },
        draft_index=1,
    )
    return {
        "rejected": False,
        "draft": draft,
        "request_type": norm_rt,
        "amount": clean_amt,
        "city_tier": norm_tier,
        "within_standard": within_standard,
        "per_capita": per_capita,
        "per_capita_limit": per_capita_limit,
        "max_hosts_allowed": max_hosts_allowed,
        "compliance_alerts": compliance_alerts,
        "approval_chain": approval_chain,
        "policy_notes": notes,
    }


async def aapply_finance_special_request(
    request_type: str,
    amount: float,
    reason: str,
    city_tier: Optional[str] = None,
    client_count: Optional[int] = None,
    host_count: Optional[int] = None,
    overdue_days: Optional[int] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Asynchronously executes finance special approval request through OA Adapter."""
    built = build_finance_special_draft(
        request_type=request_type,
        amount=amount,
        reason=reason,
        city_tier=city_tier,
        client_count=client_count,
        host_count=host_count,
        overdue_days=overdue_days,
    )
    if built.get("rejected"):
        return {
            "status": "REJECTED",
            "rejected": True,
            "policy_violation": built["policy_violation"],
            "request_type": built["request_type"],
            "overdue_days": built["overdue_days"],
            "policy_notes": built["policy_notes"],
            "message": built["message"],
        }
    built = await apolish_domain_draft(
        built,
        source_tool="apply_finance_special_request",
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
        "request_type",
        "amount",
        "city_tier",
        "within_standard",
        "per_capita",
        "per_capita_limit",
        "max_hosts_allowed",
        "compliance_alerts",
        "approval_chain",
        "policy_notes",
    ):
        res[k] = built[k]
    return res


@register_tool(
    name="apply_finance_special_request",
    description="提交财务专项特批申请（商务招待事前申请、超标住宿特批、超期报销特批说明），自动校验人均标准、陪餐比例与 60 天红线",
    async_func=aapply_finance_special_request,
    risk_level="write",
    required_roles=(),
    domain="finance",
    examples=(
        "提交商务招待事前申请3200元，二类城市接待4位重点客户我方3人陪餐",
        "申请超标住宿特批1100元，一类城市峰会期间周边酒店涨价",
        "这个报销单超期45天了才想起来，1800元，帮我走个超期特批",
        "超标住宿特批，三类城市，680元，展会无平价房",
        "上个月出差打车票忘了交，超期35天了，帮我申报逾期报销920元",
    ),
)
def apply_finance_special_request(
    request_type: str,
    amount: float,
    reason: str,
    city_tier: Optional[str] = None,
    client_count: Optional[int] = None,
    host_count: Optional[int] = None,
    overdue_days: Optional[int] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Executes finance special approval request through OA Adapter."""
    built = build_finance_special_draft(
        request_type=request_type,
        amount=amount,
        reason=reason,
        city_tier=city_tier,
        client_count=client_count,
        host_count=host_count,
        overdue_days=overdue_days,
    )
    if built.get("rejected"):
        return {
            "status": "REJECTED",
            "rejected": True,
            "policy_violation": built["policy_violation"],
            "request_type": built["request_type"],
            "overdue_days": built["overdue_days"],
            "policy_notes": built["policy_notes"],
            "message": built["message"],
        }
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
        "request_type",
        "amount",
        "city_tier",
        "within_standard",
        "per_capita",
        "per_capita_limit",
        "max_hosts_allowed",
        "compliance_alerts",
        "approval_chain",
        "policy_notes",
    ):
        res[k] = built[k]
    return res

"""Procurement Service Workflows: Supplier Vetting, Contract Review, Acceptance, 3-Way Match, Emergency & Integrity."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from backend.adapters.factory import get_oa_adapter
from backend.tools.impl.ticket_tools import normalize_ticket_draft
from backend.tools.registry import register_tool
from backend.tools.ticket_polisher import apolish_domain_draft, format_structured_domain_description

_PROC_ALIASES: Dict[str, str] = {
    "supplier_vetting": "supplier_vetting",
    "供应商准入": "supplier_vetting",
    "contract_review": "contract_review",
    "非标合同审查": "contract_review",
    "合同审查": "contract_review",
    "goods_acceptance": "goods_acceptance",
    "到货验收": "goods_acceptance",
    "资产入库": "goods_acceptance",
    "three_way_matching": "three_way_matching",
    "三方对账": "three_way_matching",
    "三单匹配": "three_way_matching",
    "emergency_retroactive": "emergency_retroactive",
    "紧急采购补签": "emergency_retroactive",
    "integrity_report": "integrity_report",
    "廉洁举报": "integrity_report",
    "采购廉洁举报": "integrity_report",
}

_PROC_META: Dict[str, Dict[str, Any]] = {
    "supplier_vetting": {
        "label": "供应商准入审查",
        "department": "PROCUREMENT",
        "ticket_type": "PROCUREMENT_SERVICE",
        "priority": "P3",
        "approval_chain": "采购管理部 + 法务合规审查",
        "checklist": "准入硬性核验：注册资本 >= 200 万元、成立满 2 年、ISO9001/ISO27001 资质及《反商业贿赂承诺书》。",
    },
    "contract_review": {
        "label": "非标合同法务审查",
        "department": "PROCUREMENT",
        "ticket_type": "PROCUREMENT_SERVICE",
        "priority": "P2",
        "approval_chain": "采购管理部 + 法务合规部审查",
        "checklist": "非标合同审查要点：须至少提前 5 个工作日提交；违约金 >= 总额 20%、首付款 <= 30%、质保尾款 >= 10%，并明确知识产权归属我司。",
    },
    "goods_acceptance": {
        "label": "到货验收与固定资产入库",
        "department": "PROCUREMENT",
        "ticket_type": "PROCUREMENT_SERVICE",
        "priority": "P3",
        "approval_chain": "采购管理部 + 资产管理员验收",
        "checklist": "到货验收规范：到货后 2 个工作日内完成实物与 SN 序列号核验；单价 > 2000 元固定资产须登记台账并粘贴 QR 资产标签。",
    },
    "three_way_matching": {
        "label": "财务三方对账划款",
        "department": "FINANCE",
        "ticket_type": "FINANCE_REQUEST",
        "priority": "P3",
        "approval_chain": "财务部三单核验 + 财务主管审批",
        "checklist": "三单匹配核验：须齐备采购订单(PO)、到货验收单与增值税专用发票，核对无误后按默认账期 Net 30 个工作日安排划款。",
    },
    "emergency_retroactive": {
        "label": "紧急采购24小时补签备案",
        "department": "PROCUREMENT",
        "ticket_type": "PROCUREMENT_SERVICE",
        "priority": "P1",
        "approval_chain": "部门VP 24小时补签 + 采购备案",
        "checklist": "P0/P1 紧急采购特事特办：须在先行处置后 24 小时内补齐说明、比价依据并完成部门VP补签及采购部备案。",
    },
    "integrity_report": {
        "label": "采购廉洁与违规举报",
        "department": "SECURITY",
        "ticket_type": "SECURITY_REVIEW",
        "priority": "P1",
        "approval_chain": "信息安全与内审合规部保密直通处置",
        "checklist": "内审合规保密核查：重点核查围标串标、利益输送与商业贿赂，一经查实立即列入供应商黑名单并依法追责。",
    },
}


def build_procurement_service_draft(
    *,
    service_type: str,
    subject: str,
    details: str,
    po_number: Optional[str] = None,
    supplier_name: Optional[str] = None,
    amount: Optional[float] = None,
) -> Dict[str, Any]:
    """Builds a pure zero-DB procurement/finance/security service ticket draft."""
    raw_st = str(service_type or "").strip()
    norm_st = _PROC_ALIASES.get(raw_st.lower()) or _PROC_ALIASES.get(raw_st)
    if not norm_st or norm_st not in _PROC_META:
        raise ValueError("service_type 不合法")
    clean_subj = str(subject or "").strip()
    clean_details = str(details or "").strip()
    if not clean_subj or not clean_details:
        raise ValueError("subject 和 details 不能为空")

    meta = _PROC_META[norm_st]
    title = f"{meta['label']}：{clean_subj}"[:60]
    sections: List[Tuple[str, str]] = [("服务类别", meta["label"]), ("申请详情", clean_details)]
    if po_number and str(po_number).strip():
        sections.append(("关联PO单号", str(po_number).strip()))
    if supplier_name and str(supplier_name).strip():
        sections.append(("供应商", str(supplier_name).strip()))
    if amount is not None:
        sections.append(("涉及金额", f"￥{float(amount):,.2f}"))
    sections.append(("审批链路", meta["approval_chain"]))
    sections.append(("合规核验清单", meta["checklist"]))
    description = format_structured_domain_description(sections, prose_lead=f"提交{title}")

    draft = normalize_ticket_draft(
        {
            "title": title,
            "description": description,
            "department": meta["department"],
            "ticket_type": meta["ticket_type"],
            "priority": meta["priority"],
            "requires_approval": True,
            "source_tool": "submit_procurement_service",
        },
        draft_index=1,
    )
    return {
        "rejected": False,
        "draft": draft,
        "service_type": norm_st,
        "approval_chain": meta["approval_chain"],
        "policy_notes": [meta["checklist"]],
    }


async def asubmit_procurement_service(
    service_type: str,
    subject: str,
    details: str,
    po_number: Optional[str] = None,
    supplier_name: Optional[str] = None,
    amount: Optional[float] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Asynchronously executes procurement service workflow through OA Adapter."""
    built = build_procurement_service_draft(
        service_type=service_type,
        subject=subject,
        details=details,
        po_number=po_number,
        supplier_name=supplier_name,
        amount=amount,
    )
    built = await apolish_domain_draft(
        built,
        source_tool="submit_procurement_service",
        raw_user_text=str(details or ""),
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
    res["service_type"] = built["service_type"]
    res["approval_chain"] = built["approval_chain"]
    res["policy_notes"] = built["policy_notes"]
    return res


@register_tool(
    name="submit_procurement_service",
    description="提交采购全流程服务申请（供应商准入、非标合同法务审查、到货验收资产入库、财务三方对账划款、紧急采购24h补签、采购廉洁举报）",
    async_func=asubmit_procurement_service,
    risk_level="write",
    required_roles=(),
    domain="procurement",
    examples=(
        "提交新供应商华创云科技的准入审核申请，已附营业执照与资质文件",
        "帮我发起采购订单的三方对账核验，金额12000元",
        "这批显示器货送到前台了，帮我提个到货验收单入库",
        "提一个紧急采购补签流程，昨晚机房UPS坏了应急买了电池4500元",
        "我要匿名反映采购评审里疑似有围标情况，走廉洁举报通道",
    ),
)
def submit_procurement_service(
    service_type: str,
    subject: str,
    details: str,
    po_number: Optional[str] = None,
    supplier_name: Optional[str] = None,
    amount: Optional[float] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Executes procurement service workflow through OA Adapter."""
    built = build_procurement_service_draft(
        service_type=service_type,
        subject=subject,
        details=details,
        po_number=po_number,
        supplier_name=supplier_name,
        amount=amount,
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
    res["service_type"] = built["service_type"]
    res["approval_chain"] = built["approval_chain"]
    res["policy_notes"] = built["policy_notes"]
    return res

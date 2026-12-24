"""Security & Compliance Workflows: Classified Data Access, External AI, Open-Source & Incident/Leak Reporting."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from backend.adapters.factory import get_oa_adapter
from backend.tools.impl.ticket_tools import normalize_ticket_draft
from backend.tools.registry import register_tool
from backend.tools.ticket_polisher import apolish_domain_draft, format_structured_domain_description

_SEC_ALIASES: Dict[str, str] = {
    "data_export_access": "data_export_access",
    "数据导出": "data_export_access",
    "数据访问": "data_export_access",
    "external_ai_review": "external_ai_review",
    "外部ai评估": "external_ai_review",
    "外部ai使用": "external_ai_review",
    "security_incident": "security_incident",
    "安全事件": "security_incident",
    "opensource_license_review": "opensource_license_review",
    "开源协议审查": "opensource_license_review",
    "secret_leak_report": "secret_leak_report",
    "密钥泄露报备": "secret_leak_report",
}

_CLASS_LEVELS = ("绝密", "机密", "内部", "公开")


def _norm_classification(raw: Optional[str], text: str) -> str:
    combined = f"{raw or ''} {text or ''}"
    for lvl in _CLASS_LEVELS:
        if lvl in combined:
            return lvl
    return "内部"


def build_security_compliance_draft(
    *,
    compliance_type: str,
    target_asset: str,
    details: str,
    classification_level: Optional[str] = None,
) -> Dict[str, Any]:
    """Builds a pure zero-DB SECURITY_REVIEW ticket draft with 05_SECURITY & IT-07 rules."""
    raw_ct = str(compliance_type or "").strip()
    norm_ct = _SEC_ALIASES.get(raw_ct.lower()) or _SEC_ALIASES.get(raw_ct)
    if not norm_ct:
        raise ValueError("compliance_type 不合法")
    clean_asset = str(target_asset or "").strip()
    clean_details = str(details or "").strip()
    if not clean_asset or not clean_details:
        raise ValueError("target_asset 和 details 不能为空")

    eff_class = _norm_classification(classification_level, f"{clean_asset} {clean_details}")
    notes: List[str] = []

    if norm_ct == "data_export_access":
        if eff_class == "绝密":
            approval_chain = "CEO + 信息安全主管双签 + 强制MFA认证"
            priority = "P1"
            notes.append("绝密级数据访问/导出须经 CEO 与信息安全主管联合审批并强制启用 MFA，全程水印审计严禁明文外发。")
        elif eff_class == "机密":
            approval_chain = "部门经理 + 信息安全主管双签"
            priority = "P2"
            notes.append("机密级数据访问/导出须经部门经理与信息安全主管审批，导出结果须加密脱敏并设定有效期。")
        else:
            approval_chain = "信息安全主管审核"
            priority = "P3"
            notes.append("内部/公开数据导出须遵循最小必要原则并留存脱敏核验日志。")
        title = f"{eff_class}数据访问/导出申请：{clean_asset}"[:60]
    elif norm_ct == "external_ai_review":
        approval_chain = "信息安全主管 + 部门主管"
        priority = "P2"
        notes.append(
            "外部公有云 AI 使用合规核验：严禁直接输入客户 PII 个人信息、内部源码及密钥凭据；须先通过内部脱敏工具过滤后使用。"
        )
        title = f"外部 AI 使用与脱敏评估：{clean_asset}"[:60]
    elif norm_ct == "opensource_license_review":
        approval_chain = "信息安全主管 + 法务合规审查"
        priority = "P2"
        notes.append(
            "开源协议合规审查（IT-07）：严禁将 GPL / AGPL 等传染性开源协议代码直接引入商业闭源系统；MIT/Apache-2.0/BSD 组件须登记备案。"
        )
        title = f"开源协议合规审查：{clean_asset}"[:60]
    elif norm_ct == "secret_leak_report":
        approval_chain = "信息安全应急响应组 + 安全主管 (P1)"
        priority = "P1"
        notes.append(
            "密钥泄露紧急处置：立即吊销并轮换泄露凭据，执行 Git 历史 TruffleHog 扫描清理并核查异常调用审计日志。"
        )
        title = f"密钥泄露紧急报备：{clean_asset}"[:60]
    else:
        approval_chain = "信息安全应急响应组 + 安全主管 (P1)"
        priority = "P1"
        notes.append(
            "安全事件紧急响应：立即隔离受影响主机与账号并保留取证日志，30 分钟内启动安全溯源与影响面排查。"
        )
        title = f"安全事件/漏洞报备：{clean_asset}"[:60]

    sections: List[Tuple[str, str]] = [
        ("合规类别", norm_ct),
        ("目标资产", clean_asset),
        ("数据密级", eff_class),
        ("申请说明", clean_details),
        ("审批链路", approval_chain),
        ("安全合规要求", " ".join(notes)),
    ]
    description = format_structured_domain_description(sections, prose_lead=f"提交{title}")
    draft = normalize_ticket_draft(
        {
            "title": title,
            "description": description,
            "department": "SECURITY",
            "ticket_type": "SECURITY_REVIEW",
            "priority": priority,
            "requires_approval": True,
            "source_tool": "submit_security_compliance",
        },
        draft_index=1,
    )
    return {
        "rejected": False,
        "draft": draft,
        "compliance_type": norm_ct,
        "classification_level": eff_class,
        "approval_chain": approval_chain,
        "policy_notes": notes,
    }


async def asubmit_security_compliance(
    compliance_type: str,
    target_asset: str,
    details: str,
    classification_level: Optional[str] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Asynchronously submits a security compliance ticket through OA Adapter."""
    built = build_security_compliance_draft(
        compliance_type=compliance_type,
        target_asset=target_asset,
        details=details,
        classification_level=classification_level,
    )
    built = await apolish_domain_draft(
        built,
        source_tool="submit_security_compliance",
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
    res["compliance_type"] = built["compliance_type"]
    res["classification_level"] = built["classification_level"]
    res["approval_chain"] = built["approval_chain"]
    res["policy_notes"] = built["policy_notes"]
    return res


@register_tool(
    name="submit_security_compliance",
    description="提交信息安全与合规审批（绝密/机密数据访问导出、外部AI使用脱敏评估、GPL/AGPL开源协议审查、安全事件与密钥泄露P1报备）",
    async_func=asubmit_security_compliance,
    risk_level="write",
    required_roles=(),
    domain="security",
    examples=(
        "提交开源协议审查申请，目标组件redis客户端，检查MIT兼容性",
        "报备一则安全事件，研发测试网关发现异常暴破扫描流量",
        "不小心把测试库密钥提交到代码仓库了，紧急报备安全事件",
        "提交数据导出审查，目标核心报表库，季度审计核查",
        "刚才收到一封可疑钓鱼邮件要求输账号，帮我上报安全事件",
    ),
)
def submit_security_compliance(
    compliance_type: str,
    target_asset: str,
    details: str,
    classification_level: Optional[str] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Submits a security compliance ticket through OA Adapter."""
    built = build_security_compliance_draft(
        compliance_type=compliance_type,
        target_asset=target_asset,
        details=details,
        classification_level=classification_level,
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
    res["compliance_type"] = built["compliance_type"]
    res["classification_level"] = built["classification_level"]
    res["approval_chain"] = built["approval_chain"]
    res["policy_notes"] = built["policy_notes"]
    return res

"""IT Asset Lifecycle Tool: Onboarding Provision, Refresh, Borrow, Renew & Data-Wipe Return."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from backend.adapters.factory import get_oa_adapter
from backend.tools.impl.ticket_tools import normalize_ticket_draft
from backend.tools.registry import register_tool
from backend.tools.ticket_polisher import apolish_domain_draft, format_structured_domain_description

_OP_ALIASES: Dict[str, str] = {
    "borrow": "borrow",
    "借用": "borrow",
    "临时借用": "borrow",
    "renew": "renew",
    "续借": "renew",
    "return": "return",
    "归还": "return",
    "退还": "return",
    "onboarding_provision": "onboarding_provision",
    "入职配发": "onboarding_provision",
    "新员工配发": "onboarding_provision",
    "refresh": "refresh",
    "到期换新": "refresh",
    "换新": "refresh",
}

_OP_LABELS: Dict[str, str] = {
    "borrow": "临时设备借用",
    "renew": "设备续借申请",
    "return": "设备归还与数据擦除验收",
    "onboarding_provision": "新员工入职设备配发",
    "refresh": "资产到期换新申请",
}

_ROLE_STANDARDS: Dict[str, str] = {
    "研发": "MacBook Pro 16寸 (32G/1T) 或 ThinkPad P16 工作站，换新周期 3 年",
    "UI": "Mac Studio / MacBook Pro 16寸 + Pro Display XDR 校色显示器，换新周期 3 年",
    "商务": "MacBook Air 15寸 或 ThinkPad X1 Carbon 轻薄办公本，换新周期 3-4 年",
    "实习生": "ThinkPad T14 标准办公本（4 年周期或按实习期临时配发）",
}


def _match_role_standard(role_category: Optional[str]) -> str:
    if not role_category:
        return "按岗位配发标准（研发/UI 高配工作站 3 年换新；商务轻薄本 3-4 年换新；实习生 ThinkPad T14）"
    raw = str(role_category).strip()
    low = raw.lower()
    if any(k in low for k in ("ui", "ux", "设计")):
        return _ROLE_STANDARDS["UI"]
    if any(k in low for k in ("研发", "开发", "后端", "前端", "算法", "测试", "工程")):
        return _ROLE_STANDARDS["研发"]
    if any(k in low for k in ("实习", "intern")):
        return _ROLE_STANDARDS["实习生"]
    if any(k in low for k in ("商务", "销售", "市场", "运营", "产品")):
        return _ROLE_STANDARDS["商务"]
    return f"{raw} 岗位标准办公配置（3-4 年换新周期）"


def build_it_asset_draft(
    *,
    operation: str,
    asset_name: str,
    reason: str,
    duration_days: Optional[int] = None,
    role_category: Optional[str] = None,
) -> Dict[str, Any]:
    """Builds a pure zero-DB ASSET_LOAN ticket draft or returns a 14-day cap rejection."""
    raw_op = str(operation or "").strip()
    norm_op = _OP_ALIASES.get(raw_op.lower()) or _OP_ALIASES.get(raw_op)
    if not norm_op:
        raise ValueError("operation 必须为 borrow/renew/return/onboarding_provision/refresh 之一")

    clean_asset = str(asset_name or "").strip()
    clean_reason = str(reason or "").strip()
    if not clean_asset:
        raise ValueError("asset_name 不能为空")
    if not clean_reason:
        raise ValueError("reason 不能为空")

    if norm_op in ("borrow", "renew") and duration_days is not None and int(duration_days) > 14:
        return {
            "rejected": True,
            "policy_violation": "BORROW_DURATION_EXCEEDED",
            "operation": norm_op,
            "duration_days": int(duration_days),
            "policy_notes": [
                "临时设备借用与续借单次最长不超过 14 天；超期未还将冻结账号权限并收取 200 元/天管理费。"
            ],
            "message": (
                f"抱歉，根据《IT运维与资产借用指南》，临时设备{('借用' if norm_op == 'borrow' else '续借')}"
                f"单次期限上限为 14 天（当前申请 {int(duration_days)} 天超出上限）。"
                "请将天数调整至 14 天以内，或如确需长期使用请改提部门资产采购申请。"
            ),
        }

    notes: List[str] = []
    if norm_op in ("borrow", "renew"):
        notes.append(
            "临时借用/续借单次上限 14 天；如需续借须在到期前 1 天提前提交；"
            "超期未还将冻结企业办公账号权限并按 200 元/天收取超期管理费。"
        )
    elif norm_op == "return":
        notes.append(
            "设备归还验收须配合 IT 运维部执行 DoD 5220.22-M 标准数据擦除，核验序列号(SN)与外观完好后解除资产绑定。"
        )
    else:
        notes.append(f"岗位配发/换新标准：{_match_role_standard(role_category)}。")

    op_label = _OP_LABELS[norm_op]
    days_part = f"（{int(duration_days)}天）" if (duration_days is not None and norm_op in ("borrow", "renew")) else ""
    title = f"{op_label}：{clean_asset}{days_part}"[:60]

    sections: List[Tuple[str, str]] = [("操作类型", op_label), ("目标设备", clean_asset)]
    if duration_days is not None:
        sections.append(("借用/续借天数", f"{int(duration_days)} 天"))
    if role_category and str(role_category).strip():
        sections.append(("岗位类别", str(role_category).strip()))
    sections.append(("申请事由", clean_reason))
    sections.append(("审批链路", "IT 运维主管审批"))
    sections.append(("制度合规提示", " ".join(notes)))
    description = format_structured_domain_description(
        sections,
        prose_lead=f"申请办理{op_label}，涉及设备：{clean_asset}",
    )

    draft = normalize_ticket_draft(
        {
            "title": title,
            "description": description,
            "department": "IT",
            "ticket_type": "ASSET_LOAN",
            "priority": "P2" if norm_op == "onboarding_provision" else "P3",
            "requires_approval": True,
            "source_tool": "request_it_asset",
        },
        draft_index=1,
    )
    return {
        "rejected": False,
        "draft": draft,
        "operation": norm_op,
        "asset_name": clean_asset,
        "duration_days": int(duration_days) if duration_days is not None else None,
        "role_category": role_category,
        "approval_chain": "IT 运维主管审批",
        "policy_notes": notes,
    }


async def arequest_it_asset(
    operation: str,
    asset_name: str,
    reason: str,
    duration_days: Optional[int] = None,
    role_category: Optional[str] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Asynchronously executes IT asset request through OA Adapter."""
    built = build_it_asset_draft(
        operation=operation,
        asset_name=asset_name,
        reason=reason,
        duration_days=duration_days,
        role_category=role_category,
    )
    if built.get("rejected"):
        return {
            "status": "REJECTED",
            "rejected": True,
            "policy_violation": built["policy_violation"],
            "operation": built["operation"],
            "duration_days": built["duration_days"],
            "policy_notes": built["policy_notes"],
            "message": built["message"],
        }
    built = await apolish_domain_draft(
        built,
        source_tool="request_it_asset",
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
    res["operation"] = built["operation"]
    res["asset_name"] = built["asset_name"]
    res["duration_days"] = built["duration_days"]
    res["approval_chain"] = built["approval_chain"]
    res["policy_notes"] = built["policy_notes"]
    return res


@register_tool(
    name="request_it_asset",
    description="提交 IT 资产借用、续借（<=14天）、归还（DoD 5220.22-M 数据擦除）、入职设备配发与到期换新申请",
    async_func=arequest_it_asset,
    risk_level="write",
    required_roles=(),
    domain="it",
    examples=(
        "我要临时借用一台MacBook测试机，借用7天，用于兼容性验证",
        "申请到期换新我的ThinkPad办公本，服役满四年性能卡顿",
        "出差要用个便携显示器，帮我跟IT借一台用5天",
        "申请续借手上的iPad测试机10天，回归测试还没跑完",
        "这个备用路由器测试用完了，帮我走个归还资产登记",
    ),
)
def request_it_asset(
    operation: str,
    asset_name: str,
    reason: str,
    duration_days: Optional[int] = None,
    role_category: Optional[str] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Executes IT asset request through OA Adapter."""
    built = build_it_asset_draft(
        operation=operation,
        asset_name=asset_name,
        reason=reason,
        duration_days=duration_days,
        role_category=role_category,
    )
    if built.get("rejected"):
        return {
            "status": "REJECTED",
            "rejected": True,
            "policy_violation": built["policy_violation"],
            "operation": built["operation"],
            "duration_days": built["duration_days"],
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
    res["operation"] = built["operation"]
    res["asset_name"] = built["asset_name"]
    res["duration_days"] = built["duration_days"]
    res["approval_chain"] = built["approval_chain"]
    res["policy_notes"] = built["policy_notes"]
    return res

"""HR Actionable Workflow Tools: Leave, Attendance Correction & HR Special Workflows."""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from backend.adapters.factory import get_oa_adapter
from backend.tools.date_resolver import resolve_chinese_date_range, resolve_date_span_endpoints
from backend.tools.impl.ticket_tools import normalize_ticket_draft
from backend.tools.registry import register_tool
from backend.tools.ticket_polisher import apolish_domain_draft, format_structured_domain_description

_LEAVE_TYPE_ALIASES: Dict[str, str] = {
    "年假": "年假",
    "带薪年假": "年假",
    "年休假": "年假",
    "annual": "年假",
    "病假": "病假",
    "全薪病假": "病假",
    "sick": "病假",
    "事假": "事假",
    "personal": "事假",
    "婚假": "婚假",
    "晚婚假": "婚假",
    "marriage": "婚假",
    "产假": "产假",
    "maternity": "产假",
    "陪产假": "陪产假",
    "护理假": "陪产假",
    "paternity": "陪产假",
    "育儿假": "育儿假",
    "parental": "育儿假",
    "调休": "调休",
    "倒休": "调休",
    "comp_off": "调休",
}

_CLOCK_TYPE_ALIASES: Dict[str, str] = {
    "上班打卡": "上班打卡",
    "上班": "上班打卡",
    "补上班卡": "上班打卡",
    "签到": "上班打卡",
    "下班打卡": "下班打卡",
    "下班": "下班打卡",
    "补下班卡": "下班打卡",
    "签退": "下班打卡",
    "全天补卡": "全天补卡",
    "全天": "全天补卡",
}

_HR_WORKFLOW_META: Dict[str, Dict[str, str]] = {
    "leave_cashout": {
        "title": "未休年假折薪特批申请",
        "label": "未休年假折薪特批",
        "approval_chain": "部门VP + HR负责人特批",
        "policy": "因部门业务确需无法安排休假时可申请未休年假折薪，按日薪 300% 核算，须部门VP与HR负责人特批。",
    },
    "pip_plan": {
        "title": "PIP 绩效改进计划备案",
        "label": "PIP 绩效改进备案",
        "approval_chain": "直属主管 + HRBP备案",
        "policy": "绩效评定 D 级须在 5 个工作日内制定 90 天 PIP 改进方案并提交 HRBP 备案，第 45 天进行中期跟进评估。",
    },
    "promotion_application": {
        "title": "双通道职级晋升答辩申报",
        "label": "职级晋升答辩申报",
        "approval_chain": "部门主管 + 5人评审专家团(>=4票)",
        "policy": "双通道覆盖专业序列 P4-P9 与管理序列 M1-M5，每年 6 月、12 月集中答辩评审，须 5 人评审团 >=4 票通过。",
    },
    "benefit_request": {
        "title": "员工福利及团建划拨申请",
        "label": "员工福利申请",
        "approval_chain": "HR共享中心 + 部门主管",
        "policy": "年度体检额度 P4-P6 为 1200 元、P7+ 为 2500 元（直系亲属享 5 折优惠）；部门团建费标准为 300 元/人/月。",
    },
}

_HR_WORKFLOW_ALIASES: Dict[str, str] = {
    "leave_cashout": "leave_cashout",
    "年假折薪": "leave_cashout",
    "未休年假折薪": "leave_cashout",
    "pip_plan": "pip_plan",
    "pip": "pip_plan",
    "绩效改进": "pip_plan",
    "promotion_application": "promotion_application",
    "晋升申报": "promotion_application",
    "职级晋升": "promotion_application",
    "benefit_request": "benefit_request",
    "员工福利": "benefit_request",
    "福利申请": "benefit_request",
    "体检预约": "benefit_request",
    "团建费": "benefit_request",
}


def _fmt_days(days: float) -> str:
    if float(days).is_integer():
        return str(int(days))
    return f"{days:.1f}"


def _evaluate_leave_policy(
    leave_type: str,
    days: float,
    seniority_years: Optional[float],
) -> Dict[str, Any]:
    notes: List[str] = []
    approval_chain = "直属主管"
    priority = "P3"

    if leave_type == "年假":
        if seniority_years is not None:
            if seniority_years < 1:
                notes.append("司龄 <1 年年假基准额度 5 天，须提前 3 个工作日申请。")
                approval_chain = "直属主管"
            elif seniority_years < 5:
                notes.append("司龄 1-5 年年假基准额度 7 天，须提前 3 个工作日申请。")
                approval_chain = "直属主管"
            elif seniority_years < 10:
                notes.append("司龄 5-10 年年假基准额度 10 天，须提前 5 个工作日申请。")
                approval_chain = "直属主管 + 部门经理"
            else:
                notes.append("司龄 >=10 年年假基准额度 15 天，须提前 7 个工作日申请。")
                approval_chain = "直属主管 + 部门经理 + HRD"
        else:
            notes.append(
                "年假额度与提前申请标准：<1年 5天(提前3工作日)、1-5年 7天(提前3工作日)、"
                "5-10年 10天(提前5工作日)、>=10年 15天(提前7工作日)。"
            )
            approval_chain = (
                "直属主管 + 部门经理 + HRD"
                if days > 5
                else "直属主管（按司龄/连续天数流转部门经理或HRD）"
            )
        if days > 5:
            notes.append("单次连续请年假超过 5 天须提前 1 周以上申请并由部门经理及 HR 复核。")
            priority = "P2"
    elif leave_type == "病假":
        approval_chain = "直属主管 + HR核验医疗证明"
        notes.append(
            "员工每年享 5 天全薪病假；复工后 2 个工作日内须补交二级及以上公立医院诊断证明及挂号缴费单，否则按事假扣薪处理。"
        )
    elif leave_type == "事假":
        if days > 3:
            approval_chain = "直属主管 + 部门VP + HR负责人"
            priority = "P2"
        else:
            approval_chain = "直属主管"
        notes.append("事假为无薪假期，须先用完可用年假与调休；3 天以内直属主管审批，超过 3 天须部门VP及HR负责人审批。")
    elif leave_type == "婚假":
        approval_chain = "直属主管 + HR核验结婚证"
        notes.append("晚婚享 10 天带薪婚假，须提前 14 天提交申请并上传结婚证原件扫描件核验。")
    elif leave_type == "产假":
        approval_chain = "直属主管 + 部门经理 + HRD"
        priority = "P2"
        notes.append("产假按国家及地方规定合计 158 天，须提前 14 天申请并附医院预产期或生育证明。")
    elif leave_type == "陪产假":
        approval_chain = "直属主管 + HR"
        notes.append("配偶生育期间享 15 天带薪陪产假，须附出生医学证明或住院证明核销。")
    elif leave_type == "育儿假":
        approval_chain = "直属主管 + HR"
        notes.append("子女 3 周岁以内每年享 10 天育儿假，须提前 3 个工作日提交并附出生证明。")
    else:
        approval_chain = "直属主管"
        notes.append("调休优先抵扣历史加班调休余额，须提前 1 个工作日申请并经直属主管审批。")

    return {
        "approval_chain": approval_chain,
        "priority": priority,
        "policy_notes": notes,
    }


def build_leave_ticket_draft(
    *,
    leave_type: str,
    days: Optional[float] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    reason: Optional[str] = None,
    seniority_years: Optional[float] = None,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """Builds a pure zero-DB LEAVE_REQUEST ticket draft with 01_HR policy rules."""
    raw_lt = str(leave_type or "").strip()
    norm_lt = _LEAVE_TYPE_ALIASES.get(raw_lt.lower()) or _LEAVE_TYPE_ALIASES.get(raw_lt)
    if not norm_lt:
        raise ValueError("leave_type 必须为年假/病假/事假/婚假/产假/陪产假/育儿假/调休之一")

    clean_start = str(start_date).strip() if start_date and str(start_date).strip() else None
    clean_end = str(end_date).strip() if end_date and str(end_date).strip() else None
    if days is None:
        if clean_start:
            eff_days = 1.0
        else:
            raise ValueError("请至少提供请假天数(days)或开始日期(start_date)")
    else:
        eff_days = round(float(days), 2)
        if eff_days <= 0:
            raise ValueError("days 必须大于 0")

    policy = _evaluate_leave_policy(norm_lt, eff_days, seniority_years)
    days_str = _fmt_days(eff_days)
    resolved = (
        resolve_date_span_endpoints(clean_start, clean_end, days=eff_days, today=today, prefer_past=False)
        if clean_start
        else None
    )
    title = f"{norm_lt}申请（{days_str}天）"
    lead = f"申请{norm_lt}，共 {days_str} 天"
    sections: List[Tuple[str, str]] = [("假期类型", norm_lt), ("申请天数", f"{days_str} 天")]
    if resolved is not None:
        sections.append(("请假时段", resolved.format_display()))
    elif clean_start and clean_end:
        sections.append(("请假时段", f"{clean_start} 至 {clean_end}"))
    elif clean_start:
        sections.append(("开始日期", clean_start))
    if reason and str(reason).strip():
        sections.append(("请假事由", str(reason).strip()))
    if seniority_years is not None:
        sections.append(("申报司龄", f"{seniority_years:g} 年"))
    sections.append(("审批链路", policy["approval_chain"]))
    sections.append(("制度合规提示", " ".join(policy["policy_notes"])))
    description = format_structured_domain_description(sections, prose_lead=lead)

    draft = normalize_ticket_draft(
        {
            "title": title,
            "description": description,
            "department": "HR",
            "ticket_type": "LEAVE_REQUEST",
            "priority": policy["priority"],
            "requires_approval": True,
            "source_tool": "apply_leave",
        },
        draft_index=1,
    )
    out: Dict[str, Any] = {
        "rejected": False,
        "draft": draft,
        "leave_type": norm_lt,
        "days": eff_days,
        "start_date": clean_start,
        "end_date": clean_end,
        "approval_chain": policy["approval_chain"],
        "policy_notes": policy["policy_notes"],
    }
    if resolved is not None:
        out["resolved_start_date"] = resolved.start_date
        out["resolved_end_date"] = resolved.end_date
    return out


async def aapply_leave(
    leave_type: str,
    days: Optional[float] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    reason: Optional[str] = None,
    seniority_years: Optional[float] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Asynchronously submits a leave request ticket through OA Adapter."""
    built = build_leave_ticket_draft(
        leave_type=leave_type,
        days=days,
        start_date=start_date,
        end_date=end_date,
        reason=reason,
        seniority_years=seniority_years,
    )
    built = await apolish_domain_draft(
        built,
        source_tool="apply_leave",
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
    res["leave_type"] = built["leave_type"]
    res["days"] = built["days"]
    res["start_date"] = built["start_date"]
    res["end_date"] = built["end_date"]
    res["approval_chain"] = built["approval_chain"]
    res["policy_notes"] = built["policy_notes"]
    return res


@register_tool(
    name="apply_leave",
    description="提交员工请休假申请（年假/病假/事假/婚假/产假/陪产假/育儿假/调休），按工龄与天数校验提前期和审批链并创建 HR 审批工单",
    async_func=aapply_leave,
    risk_level="write",
    required_roles=(),
    domain="hr",
    examples=(
        "请下周四五年假回家探亲",
        "后天起请3天年假",
        "明后两天感觉发烧了我想请个病假在家歇会儿",
        "明天上午调休半天，家里有事",
        "下周一想请两天年假回老家办证，帮我提交年假申请",
    ),
)
def apply_leave(
    leave_type: str,
    days: Optional[float] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    reason: Optional[str] = None,
    seniority_years: Optional[float] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Submits a leave request ticket through OA Adapter."""
    built = build_leave_ticket_draft(
        leave_type=leave_type,
        days=days,
        start_date=start_date,
        end_date=end_date,
        reason=reason,
        seniority_years=seniority_years,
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
    res["leave_type"] = built["leave_type"]
    res["days"] = built["days"]
    res["start_date"] = built["start_date"]
    res["end_date"] = built["end_date"]
    res["approval_chain"] = built["approval_chain"]
    res["policy_notes"] = built["policy_notes"]
    return res


def build_attendance_correction_draft(
    *,
    correction_date: str,
    clock_type: str,
    reason: str,
    monthly_count: Optional[int] = None,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """Builds a pure zero-DB ATTENDANCE_CORRECTION ticket draft with HR-01 rules."""
    clean_date = str(correction_date or "").strip()
    clean_reason = str(reason or "").strip()
    if not clean_date:
        raise ValueError("correction_date 不能为空")
    if not clean_reason:
        raise ValueError("reason 不能为空")
    norm_clock = _CLOCK_TYPE_ALIASES.get(str(clock_type or "").strip())
    if not norm_clock:
        raise ValueError("clock_type 必须为 上班打卡 / 下班打卡 / 全天补卡 之一")

    notes = [
        "考勤补打卡须在异常发生后 3 个工作日内提交，每人每月上限 3 次，须直属主管审批。"
    ]
    if monthly_count is not None and monthly_count > 3:
        notes.append(
            f"超限提示：申报本月第 {monthly_count} 次补卡（已超过每月 3 次上限），须附充分证明并由 HRBP 复核。"
        )

    resolved_dt = resolve_chinese_date_range(clean_date, today=today, prefer_past=True)
    date_display = resolved_dt.format_single_display() if resolved_dt is not None else clean_date
    title = f"考勤补卡申请（{resolved_dt.start_date if resolved_dt else clean_date} {norm_clock}）"[:60]
    sections: List[Tuple[str, str]] = [
        ("补卡日期", date_display),
        ("补卡时段", norm_clock),
        ("补卡原因", clean_reason),
        ("审批链路", "直属主管审批"),
        ("制度合规提示", " ".join(notes)),
    ]
    description = format_structured_domain_description(
        sections,
        prose_lead=f"申请办理 {date_display} 的{norm_clock}考勤补卡",
    )
    draft = normalize_ticket_draft(
        {
            "title": title,
            "description": description,
            "department": "HR",
            "ticket_type": "ATTENDANCE_CORRECTION",
            "priority": "P2" if (monthly_count is not None and monthly_count > 3) else "P3",
            "requires_approval": True,
            "source_tool": "apply_attendance_correction",
        },
        draft_index=1,
    )
    out: Dict[str, Any] = {
        "rejected": False,
        "draft": draft,
        "correction_date": clean_date,
        "clock_type": norm_clock,
        "approval_chain": "直属主管审批",
        "policy_notes": notes,
    }
    if resolved_dt is not None:
        out["resolved_correction_date"] = resolved_dt.start_date
    return out


async def aapply_attendance_correction(
    correction_date: str,
    clock_type: str,
    reason: str,
    monthly_count: Optional[int] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Asynchronously submits an attendance correction ticket through OA Adapter."""
    built = build_attendance_correction_draft(
        correction_date=correction_date,
        clock_type=clock_type,
        reason=reason,
        monthly_count=monthly_count,
    )
    built = await apolish_domain_draft(
        built,
        source_tool="apply_attendance_correction",
        raw_user_text=clean_reason if (clean_reason := str(reason or "")) else "",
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
    res["correction_date"] = built["correction_date"]
    res["clock_type"] = built["clock_type"]
    res["approval_chain"] = built["approval_chain"]
    res["policy_notes"] = built["policy_notes"]
    return res


@register_tool(
    name="apply_attendance_correction",
    description="提交考勤漏打卡补卡申请（3工作日内提交、每月上限3次、直属主管审批）",
    async_func=aapply_attendance_correction,
    risk_level="write",
    required_roles=(),
    domain="hr",
    examples=(
        "帮我提交昨天上班打卡的补卡申请，原因地铁故障",
        "周五忘打卡需要补上班卡，那天公交晚点了",
        "昨晚走太急下班忘记按指纹了帮我补个卡",
        "补卡，前天全天，外出拜访客户",
        "昨天上午忘记打卡了，麻烦帮我提交补卡申请",
    ),
)
def apply_attendance_correction(
    correction_date: str,
    clock_type: str,
    reason: str,
    monthly_count: Optional[int] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Submits an attendance correction ticket through OA Adapter."""
    built = build_attendance_correction_draft(
        correction_date=correction_date,
        clock_type=clock_type,
        reason=reason,
        monthly_count=monthly_count,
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
    res["correction_date"] = built["correction_date"]
    res["clock_type"] = built["clock_type"]
    res["approval_chain"] = built["approval_chain"]
    res["policy_notes"] = built["policy_notes"]
    return res


def build_hr_workflow_draft(
    *,
    workflow_type: str,
    details: str,
    target_period: Optional[str] = None,
    extra_info: Optional[str] = None,
) -> Dict[str, Any]:
    """Builds a pure zero-DB HR_SERVICE approval ticket draft for HR-03/07/08/09."""
    raw_wf = str(workflow_type or "").strip()
    norm_wf = _HR_WORKFLOW_ALIASES.get(raw_wf.lower()) or _HR_WORKFLOW_ALIASES.get(raw_wf)
    if not norm_wf or norm_wf not in _HR_WORKFLOW_META:
        raise ValueError("workflow_type 必须为 leave_cashout/pip_plan/promotion_application/benefit_request 之一")
    clean_details = str(details or "").strip()
    if not clean_details:
        raise ValueError("details 不能为空")

    meta = _HR_WORKFLOW_META[norm_wf]
    sections: List[Tuple[str, str]] = [("业务类型", meta["label"]), ("申报内容", clean_details)]
    if target_period and str(target_period).strip():
        sections.append(("目标周期/窗口", str(target_period).strip()))
    if extra_info and str(extra_info).strip():
        sections.append(("补充信息", str(extra_info).strip()))
    sections.append(("审批链路", meta["approval_chain"]))
    sections.append(("制度规范", meta["policy"]))
    description = format_structured_domain_description(
        sections,
        prose_lead=f"提交{meta['label']}申请",
    )

    draft = normalize_ticket_draft(
        {
            "title": meta["title"],
            "description": description,
            "department": "HR",
            "ticket_type": "HR_SERVICE",
            "priority": "P2" if norm_wf in ("leave_cashout", "pip_plan") else "P3",
            "requires_approval": True,
            "source_tool": "apply_hr_workflow",
        },
        draft_index=1,
    )
    return {
        "rejected": False,
        "draft": draft,
        "workflow_type": norm_wf,
        "approval_chain": meta["approval_chain"],
        "policy_notes": [meta["policy"]],
    }


async def aapply_hr_workflow(
    workflow_type: str,
    details: str,
    target_period: Optional[str] = None,
    extra_info: Optional[str] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Asynchronously submits HR special workflow ticket through OA Adapter."""
    built = build_hr_workflow_draft(
        workflow_type=workflow_type,
        details=details,
        target_period=target_period,
        extra_info=extra_info,
    )
    built = await apolish_domain_draft(
        built,
        source_tool="apply_hr_workflow",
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
    res["workflow_type"] = built["workflow_type"]
    res["approval_chain"] = built["approval_chain"]
    res["policy_notes"] = built["policy_notes"]
    return res


@register_tool(
    name="apply_hr_workflow",
    description="提交人事专项流程审批申请（未休年假300%折薪特批、PIP 90天绩效改进备案、双通道晋升答辩申报、体检/家属5折/团建费福利申请）",
    async_func=aapply_hr_workflow,
    risk_level="write",
    required_roles=(),
    domain="hr",
    examples=(
        "帮我发起2026年12月未休年假3天折薪流程申报",
        "申请提交2027年Q1的职级晋升申报流程，说明研发骨干成果",
        "年底了还有2天年假没休想折成工资发给我，帮我走下HR流程",
        "HR流程，员工福利申请，年度体检预约",
        "想给团队申一下季度团建费福利，帮我把员工福利申请建起来",
    ),
)
def apply_hr_workflow(
    workflow_type: str,
    details: str,
    target_period: Optional[str] = None,
    extra_info: Optional[str] = None,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Submits HR special workflow ticket through OA Adapter."""
    built = build_hr_workflow_draft(
        workflow_type=workflow_type,
        details=details,
        target_period=target_period,
        extra_info=extra_info,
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
    res["workflow_type"] = built["workflow_type"]
    res["approval_chain"] = built["approval_chain"]
    res["policy_notes"] = built["policy_notes"]
    return res

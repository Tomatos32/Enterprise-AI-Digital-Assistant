"""Domain Slot Extractors, Validators, Clarification Markers & Ticket Draft Builders for 8 Actionable Tools."""

from __future__ import annotations

from datetime import date
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from backend.tools.date_resolver import (
    detect_colloquial_date_cue,
    is_iso_date,
    resolve_chinese_date_range,
    resolve_date_span_endpoints,
)
from backend.tools.impl.cs_refund_tools import build_customer_refund_draft
from backend.tools.impl.finance_special_tools import build_finance_special_draft
from backend.tools.impl.hr_tools import (
    build_attendance_correction_draft,
    build_hr_workflow_draft,
    build_leave_ticket_draft,
)
from backend.tools.impl.it_asset_tools import build_it_asset_draft
from backend.tools.impl.procurement_service_tools import build_procurement_service_draft
from backend.tools.impl.security_compliance_tools import build_security_compliance_draft

DOMAIN_TOOLS: Tuple[str, ...] = (
    "apply_leave",
    "apply_attendance_correction",
    "apply_hr_workflow",
    "request_it_asset",
    "apply_finance_special_request",
    "submit_procurement_service",
    "submit_security_compliance",
    "apply_customer_refund",
)

TICKET_DRAFT_TOOLS: Tuple[str, ...] = ("create_ticket", *DOMAIN_TOOLS)

TICKET_DRAFT_TOOL_BUILDERS: Dict[str, Callable[..., Dict[str, Any]]] = {
    "apply_leave": build_leave_ticket_draft,
    "apply_attendance_correction": build_attendance_correction_draft,
    "apply_hr_workflow": build_hr_workflow_draft,
    "request_it_asset": build_it_asset_draft,
    "apply_finance_special_request": build_finance_special_draft,
    "submit_procurement_service": build_procurement_service_draft,
    "submit_security_compliance": build_security_compliance_draft,
    "apply_customer_refund": build_customer_refund_draft,
}

DOMAIN_CLARIFICATION_MARKERS: Dict[str, Tuple[str, ...]] = {
    "apply_leave": ("请问您计划请假几天或从哪天开始休假？",),
    "apply_attendance_correction": ("为确保考勤补卡申请准确提交，请补充以下信息：",),
    "apply_hr_workflow": ("为确保该项人事申请准确提交，请补充以下信息：",),
    "request_it_asset": ("为确保设备借用或配发申请准确办理，请补充以下信息：",),
    "apply_finance_special_request": ("为确保财务专项特批申请准确提交，请补充以下信息：",),
    "submit_procurement_service": ("为确保采购与合同协同申请准确受理，请补充以下信息：",),
    "submit_security_compliance": ("为确保信息安全与合规申请准确审核，请补充以下信息：",),
    "apply_customer_refund": ("为确保客户退款与赔偿申请准确受理，请补充以下信息：",),
}

_DOMAIN_SWITCH_CUES: Dict[str, Tuple[str, ...]] = {
    "apply_leave": ("请假", "休假", "请年假", "请病假", "请事假", "请婚假", "请产假"),
    "apply_attendance_correction": ("补卡", "补打卡", "考勤补卡", "考勤修正", "漏打卡"),
    "apply_hr_workflow": ("年假折薪", "未休年假折", "绩效改进", "晋升答辩", "职级晋升", "体检预约", "团建经费"),
    "request_it_asset": ("借用", "租借", "借一台", "借显示器", "借备用机", "借测试机", "入职配发", "到期换新"),
    "apply_finance_special_request": ("商务招待", "超标住宿", "住宿特批", "超期报销", "逾期报销", "财务特批"),
    "submit_procurement_service": ("供应商准入", "非标合同", "合同审查", "到货验收", "三方对账", "紧急采购补签", "廉洁举报"),
    "submit_security_compliance": ("外部ai", "开源协议审查", "密钥泄露", "绝密数据导出", "安全事件报备"),
    "apply_customer_refund": ("申请退款", "办理退款", "客户退款", "客户赔付", "客户赔偿", "退款补偿"),
}
_BASE_CROSS_CUES: Tuple[str, ...] = (
    "申请采购", "发起审批", "发邮件", "发封邮件", "创建工单", "提个工单",
    "查库存", "查员工", "申请权限", "提交报销", "检索知识库",
)
DOMAIN_CROSS_SWITCH: Dict[str, Tuple[str, ...]] = {
    t: (*_BASE_CROSS_CUES, *(cue for ot, cues in _DOMAIN_SWITCH_CUES.items() if ot != t for cue in cues))
    for t in DOMAIN_TOOLS
}

DOMAIN_LLM_SCHEMAS: Dict[str, str] = {
    "apply_leave": '{"leave_type":string|null,"days":number|null,"start_date":string|null,"end_date":string|null,"reason":string|null,"seniority_years":number|null}',
    "apply_attendance_correction": '{"correction_date":string|null,"clock_type":"上班打卡"|"下班打卡"|"全天补卡"|null,"reason":string|null}',
    "apply_hr_workflow": '{"workflow_type":"leave_cashout"|"pip_plan"|"promotion_application"|"benefit_request"|null,"details":string|null,"target_period":string|null}',
    "request_it_asset": '{"operation":"borrow"|"renew"|"return"|"onboarding_provision"|"refresh"|null,"asset_name":string|null,"reason":string|null,"duration_days":int|null,"role_category":string|null}',
    "apply_finance_special_request": '{"request_type":"hospitality_pre_approval"|"over_standard_hotel"|"overdue_reimbursement"|null,"amount":number|null,"reason":string|null,"city_tier":string|null,"client_count":int|null,"host_count":int|null,"overdue_days":int|null}',
    "submit_procurement_service": '{"service_type":string|null,"subject":string|null,"details":string|null,"po_number":string|null,"supplier_name":string|null,"amount":number|null}',
    "submit_security_compliance": '{"compliance_type":string|null,"target_asset":string|null,"details":string|null,"classification_level":string|null}',
    "apply_customer_refund": '{"customer_name":string|null,"amount":number|null,"reason":string|null,"order_no":string|null,"compensation_type":string|null}',
}

_WEEKDAY_IDX = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
_DATE_TOKEN_PAT = (
    r"(?:\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?"
    r"|\d{1,2}月\d{1,2}[日号]?"
    r"|今天|明天|后天|大后天"
    r"|下周[一二三四五六日天]|本周[一二三四五六日天]|周[一二三四五六日天])"
)
_RANGE_RE = re.compile(rf"({_DATE_TOKEN_PAT})\s*(?:到|至|-|~|—)\s*({_DATE_TOKEN_PAT})")
_SINGLE_DATE_RE = re.compile(
    r"(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?|\d{1,2}月\d{1,2}[日号]?|今天|明天|后天|大后天|下周[一二三四五六日天]|本周[一二三四五六日天]|周[一二三四五六日天])"
)
_MULTI_PURPOSE_CONN_RE = re.compile(r"^(.+?)\s*(用于|用来|用作|为了|以便|作为|因为)\s*(.+)$")
_SINGLE_PURPOSE_CONN_RE = re.compile(r"^(.+?)\s*(给|供)\s*(.+)$")
_NOUN_SUPPLY_SUFFIX_RE = re.compile(r"^(?:应|暖|水|电|氧|热|气|油|纸|料|货|能|求|需|墨|粉|网|光|风|声|信|号|器|机|泵|站|台|箱|管|线|阀)")
_PURPOSE_REASON_RE = re.compile(
    r"(?:理由|原因|事由|用途)\s*(?:为|是|:|：)?\s*([^，,。；;\n]{2,60})"
    r"|((?:用于|用来|用作|为了|以便|作为|因为)[^，,。；;\n]{2,60})"
)
_ITEM_NOISE_TAIL_RE = re.compile(r"(?:用于|用来|用作|为了|以便|作为|因为)")
_ITEM_AMBIG_SINGLE_RE = re.compile(
    r"(?:给|供)(?!应|暖|水|电|氧|热|气|油|纸|料|货|能|求|需|墨|粉|网|光|风|声|信|号|器|机|泵|站|台|箱|管|线|阀).{2,}"
)


def strip_item_purpose_clause(raw_item: str) -> Tuple[str, Optional[str]]:
    """Splits trailing purpose clauses (e.g. '数位板用于工作' -> ('数位板', '用于工作')) without mangling nouns."""
    text = str(raw_item or "").strip()
    if not text:
        return "", None
    for pat, is_single in ((_MULTI_PURPOSE_CONN_RE, False), (_SINGLE_PURPOSE_CONN_RE, True)):
        if m := pat.match(text):
            left, conn, right = m.group(1).strip(), m.group(2), m.group(3).strip(" ，,。；;！？!?")
            if len(left) >= 2 and len(right) >= 2:
                if is_single and _NOUN_SUPPLY_SUFFIX_RE.match(right):
                    continue
                return left, f"{conn}{right}"
    return text, None


def extract_purpose_reason(text: str) -> Optional[str]:
    """Extracts explicit reason text while preserving purpose connectors such as '用于工作'."""
    if not text:
        return None
    if m := _PURPOSE_REASON_RE.search(text):
        val = (m.group(1) or m.group(2) or "").strip()
        return val if len(val) >= 2 else None
    return None


def _is_item_value_dirty(val: Any) -> bool:
    s = str(val or "").strip()
    if not s:
        return False
    if len(s) > 14:
        return True
    if _ITEM_NOISE_TAIL_RE.search(s) or _ITEM_AMBIG_SINGLE_RE.search(s):
        return True
    return strip_item_purpose_clause(s)[1] is not None


def detect_slot_refinement_needs(
    tool_name: str,
    det_slots: Dict[str, Any],
    turns: Sequence[str],
) -> List[str]:
    """Returns dirty/colloquial slot keys that warrant non-thinking LLM refinement even if regex is complete."""
    combined = "\n".join(t for t in turns if t)
    if tool_name == "apply_leave":
        if not detect_colloquial_date_cue(combined):
            return []
        s_val = det_slots.get("start_date")
        e_val = det_slots.get("end_date")
        d_val = det_slots.get("days")
        valid_days: Optional[float] = (
            float(d_val) if isinstance(d_val, (int, float)) and 0 < float(d_val) <= 365 else None
        )
        if valid_days is not None and is_iso_date(s_val) and (e_val is None or is_iso_date(e_val)):
            return []
        if (
            valid_days is not None
            and s_val
            and resolve_date_span_endpoints(
                str(s_val),
                str(e_val) if e_val else None,
                days=valid_days,
                prefer_past=False,
            )
            is not None
        ):
            return []
        return ["start_date", "end_date", "days"]
    if tool_name == "apply_attendance_correction":
        if not detect_colloquial_date_cue(combined):
            return []
        c_val = str(det_slots.get("correction_date") or "").strip()
        if is_iso_date(c_val):
            return []
        if c_val and resolve_chinese_date_range(c_val, prefer_past=True) is not None:
            return []
        return ["correction_date"]
    if tool_name in ("create_purchase", "approval"):
        return ["item_name", "reason"] if _is_item_value_dirty(det_slots.get("item_name")) else []
    if tool_name == "query_inventory":
        return ["item_name"] if _is_item_value_dirty(det_slots.get("item_name")) else []
    if tool_name == "request_it_asset":
        return ["asset_name", "reason"] if _is_item_value_dirty(det_slots.get("asset_name")) else []
    return []


def _cn_num(token: str) -> Optional[float]:
    from backend.tools.slot_extractor import parse_chinese_number
    return parse_chinese_number(token)


def _extract_prices(text: str, *, allow_bare: bool = False) -> Dict[str, Any]:
    from backend.tools.slot_extractor import extract_purchase_quantity_and_prices
    return extract_purchase_quantity_and_prices(text, allow_bare_price=allow_bare)


def _fmt_clar(hdr: str, known: List[str], lines: List[str], tail: str) -> str:
    joined_known = "，".join(known)
    return f"{hdr}{f'{chr(10)}{chr(10)}当前已识别信息：{joined_known}。' if joined_known else ''}\n\n{chr(10).join(lines)}\n\n{tail}"


def _calc_date_span_days(start_tok: str, end_tok: str, *, today: Optional[date] = None) -> Optional[float]:
    resolved = resolve_chinese_date_range(f"{start_tok}至{end_tok}", today=today, prefer_past=False)
    if resolved is not None:
        return resolved.days
    m1 = re.search(r"周([一二三四五六日天])$", start_tok)
    m2 = re.search(r"周([一二三四五六日天])$", end_tok)
    if m1 and m2:
        i1, i2 = _WEEKDAY_IDX[m1.group(1)], _WEEKDAY_IDX[m2.group(1)]
        diff = i2 - i1 if i2 >= i1 else (7 - i1 + i2)
        return float(diff + 1)
    return None


def _extract_leave_slots(
    turns: Sequence[str],
    *,
    is_followup: bool = False,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    combined = "\n".join(t for t in turns if t)
    leave_types = ("陪产假", "育儿假", "年假", "病假", "事假", "婚假", "产假", "调休")
    leave_type = next((lt for t in reversed(turns) for lt in leave_types if lt in t), None)
    if not leave_type and "带薪休假" in combined:
        leave_type = "年假"

    days: Optional[float] = None
    for t in reversed(turns):
        if m := re.search(r"(\d+|[一二两三四五六七八九十]+)\s*(?:个?工作)?天半", t):
            base_v = _cn_num(m.group(1))
            if base_v is not None and base_v >= 0:
                days = round(base_v + 0.5, 2)
                break
        if m := re.search(r"(\d+(?:\.\d+)?|[一二两三四五六七八九十]+)\s*(?:个?工作)?天", t):
            val = _cn_num(m.group(1))
            if val is not None and val > 0:
                days = round(float(val), 2)
                break
        if "半天" in t:
            days = 0.5
            break
        if is_followup and re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*", t):
            val = float(t.strip())
            if 0 < val <= 365:
                days = round(val, 2)
                break

    start_date: Optional[str] = None
    end_date: Optional[str] = None
    for t in reversed(turns):
        resolved = resolve_chinese_date_range(t, today=today, prefer_past=False)
        if resolved is not None and resolved.is_colloquial:
            start_date = resolved.start_date
            end_date = resolved.end_date if resolved.end_date != resolved.start_date or resolved.calendar_days > 1 else None
            if days is None:
                days = resolved.days
            break
        if rm := _RANGE_RE.search(t):
            if resolved is None and re.search(r"\d{1,2}月\d{1,2}", rm.group(0)):
                break
            start_date, end_date = rm.group(1), rm.group(2)
            if days is None:
                days = resolved.days if resolved else (_calc_date_span_days(start_date, end_date, today=today) or 1.0)
            break
        if dm := _SINGLE_DATE_RE.search(t):
            if resolved is None and re.search(r"\d{1,2}月\d{1,2}", dm.group(1)):
                break
            start_date = dm.group(1)
            if days is None and resolved is not None and resolved.half_day:
                days = 0.5
            break
        if resolved is not None:
            start_date = resolved.start_date
            if resolved.end_date != resolved.start_date:
                end_date = resolved.end_date
            if days is None:
                days = resolved.days
            break

    if days is None and start_date:
        days = 1.0

    sen_m = re.search(r"(?:司龄|工龄|入职(?:满)?)\s*(\d+(?:\.\d+)?)\s*年", combined)
    seniority = float(sen_m.group(1)) if sen_m else None

    rsn_m = re.search(r"(?:事由|原因|理由|因为)\s*(?:为|是|:|：)?\s*([^，,。；;\n]{2,120})", combined)
    reason = rsn_m.group(1).strip() if rsn_m else None

    return {
        k: v
        for k, v in (
            ("leave_type", leave_type),
            ("days", days),
            ("start_date", start_date),
            ("end_date", end_date),
            ("reason", reason),
            ("seniority_years", seniority),
        )
        if v is not None
    }


def _extract_attendance_slots(
    turns: Sequence[str],
    *,
    is_followup: bool = False,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    combined = "\n".join(t for t in turns if t)
    corr_date: Optional[str] = None
    for t in reversed(turns):
        resolved = resolve_chinese_date_range(t, today=today, prefer_past=True)
        if m := re.search(
            r"(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?|\d{1,2}月\d{1,2}[日号]?|昨天|前天|今天|上周[一二三四五六日天]|本周[一二三四五六日天]|周[一二三四五六日天])",
            t,
        ):
            if resolved is None and re.search(r"\d{1,2}月\d{1,2}", m.group(1)):
                break
            corr_date = m.group(1)
            break
        if resolved is not None:
            corr_date = resolved.start_date
            break

    clock_type: Optional[str] = None
    low = combined.lower()
    if any(k in low for k in ("全天补卡", "全天", "上下班")):
        clock_type = "全天补卡"
    elif any(k in low for k in ("下班", "签退", "晚卡", "晚上")):
        clock_type = "下班打卡"
    elif any(k in low for k in ("上班", "签到", "早卡", "早上", "上午")):
        clock_type = "上班打卡"

    mc_m = re.search(r"(?:本月|这个月)[^，,。\n]{0,8}第?\s*(\d+)\s*次", combined)
    monthly_count = int(mc_m.group(1)) if mc_m else None

    rsn_m = re.search(r"(?:原因|事由|理由|因为)\s*(?:为|是|:|：)?\s*([^，,。；;\n]{2,120})", combined)
    reason = rsn_m.group(1).strip() if rsn_m else None
    if not reason:
        last_turn = turns[-1].strip() if turns else ""
        cleaned = re.sub(
            r"^(?:请问|请|帮我|麻烦|我要|我想|需要|申请|办理|提交|登记|补打卡|补卡|考勤补卡|考勤修正)+",
            "",
            last_turn,
        ).strip(" ，,。：:！？!?")
        if is_followup and len(cleaned) >= 2:
            reason = cleaned
        elif any(k in combined for k in ("忘打卡", "忘记打卡", "漏打卡", "漏打", "出差", "拜访", "故障", "没打上")):
            reason = re.sub(r"^(?:请问|请|帮我|麻烦|我要|我想|申请|办理|提交)+", "", combined.replace("\n", "；")).strip(" ，,。：:")[:120]

    return {
        k: v
        for k, v in (
            ("correction_date", corr_date),
            ("clock_type", clock_type),
            ("reason", reason),
            ("monthly_count", monthly_count),
        )
        if v is not None
    }


def _extract_hr_workflow_slots(turns: Sequence[str], *, is_followup: bool = False) -> Dict[str, Any]:
    combined = "\n".join(t for t in turns if t)
    low = combined.lower()
    wf_type: Optional[str] = None
    if any(k in low for k in ("年假折薪", "未休年假", "折算工资", "折薪", "300%")):
        wf_type = "leave_cashout"
    elif any(k in low for k in ("pip", "绩效改进", "绩效辅导", "d级")):
        wf_type = "pip_plan"
    elif any(k in low for k in ("晋升", "职级", "答辩")):
        wf_type = "promotion_application"
    elif any(k in low for k in ("福利", "体检", "团建", "家属5折", "家属五折")):
        wf_type = "benefit_request"

    per_m = re.search(r"(20\d{2}年?(?:\d{1,2}月)?|今年|本年度|下月|本月|6月|12月|Q[1-4])", combined)
    target_period = per_m.group(1) if per_m else None

    stripped = re.sub(
        r"^(?:请问|请|帮我|麻烦|我要|我想|需要|申请|办理|提交|发起|申报|备案|预约|划拨)+",
        "",
        combined.replace("\n", "；").strip(),
    ).strip(" ，,。：:！？!?")
    bare_stubs = {"福利", "体检", "团建", "晋升", "pip", "年假折薪", "折薪", "人事流程", "福利申请"}
    details = stripped if (len(stripped) >= 4 and stripped.lower() not in bare_stubs) else None

    return {
        k: v
        for k, v in (("workflow_type", wf_type), ("details", details), ("target_period", target_period))
        if v is not None
    }


_KNOWN_IT_ASSETS = (
    "MacBook Pro 16", "MacBook Pro 14", "MacBook Pro", "MacBook Air", "MacBook",
    "ThinkPad P16", "ThinkPad X1 Carbon", "ThinkPad X1", "ThinkPad T14", "ThinkPad",
    "Mac Studio", "测试机", "备用机", "备用显示器", "显示器", "笔记本电脑", "笔记本",
    "办公电脑", "电脑", "iPad", "投影仪", "扩展坞", "绘图板",
)


def _extract_it_asset_slots(turns: Sequence[str], *, is_followup: bool = False) -> Dict[str, Any]:
    combined = "\n".join(t for t in turns if t)
    low = combined.lower()
    op: Optional[str] = None
    if any(k in low for k in ("归还", "退还", "还回", "还设备", "数据擦除")):
        op = "return"
    elif any(k in low for k in ("续借", "延长借用", "延期")):
        op = "renew"
    elif any(k in low for k in ("入职配发", "新员工配发", "配发设备", "入职设备")):
        op = "onboarding_provision"
    elif any(k in low for k in ("到期换新", "换新", "以旧换新")):
        op = "refresh"
    elif any(k in low for k in ("借用", "租借", "外借", "借一台", "借个", "借")):
        op = "borrow"

    asset_name = next((a for t in reversed(turns) for a in _KNOWN_IT_ASSETS if a.lower() in t.lower()), None)
    if not asset_name and is_followup and len(turns) > 1:
        cand, _ = strip_item_purpose_clause(turns[-1].strip(" ，,。：:！？!?"))
        if 2 <= len(cand) <= 30 and not re.fullmatch(r"\d+\s*天?", cand):
            asset_name = cand

    days: Optional[int] = None
    if dm := re.search(r"(\d+|[一二两三四五六七八九十]+)\s*天", combined):
        dv = _cn_num(dm.group(1))
        if dv is not None and dv > 0:
            days = int(round(dv))

    role_cat: Optional[str] = None
    if any(k in low for k in ("ui", "ux", "设计")):
        role_cat = "UI"
    elif any(k in low for k in ("研发", "开发", "后端", "前端", "算法", "工程")):
        role_cat = "研发"
    elif any(k in low for k in ("实习", "intern")):
        role_cat = "实习生"
    elif any(k in low for k in ("商务", "销售", "市场", "运营", "产品")):
        role_cat = "商务"

    rsn_m = re.search(r"(?:事由|原因|理由|用于|因为)\s*(?:为|是|:|：)?\s*([^，,。；;\n]{2,120})", combined)
    if rsn_m:
        reason = rsn_m.group(1).strip()
    elif op and asset_name:
        cleaned = re.sub(r"^(?:请问|请|帮我|麻烦|我要|我想|申请|提交|办理)+", "", combined.replace("\n", "；")).strip(" ，,。")
        reason = cleaned[:160] if len(cleaned) >= 4 else f"日常办公{asset_name}业务需要"
    else:
        reason = None

    return {
        k: v
        for k, v in (
            ("operation", op),
            ("asset_name", asset_name),
            ("duration_days", days),
            ("role_category", role_cat),
            ("reason", reason),
        )
        if v is not None
    }


def _extract_finance_special_slots(turns: Sequence[str], *, is_followup: bool = False) -> Dict[str, Any]:
    combined = "\n".join(t for t in turns if t)
    low = combined.lower()
    req_type: Optional[str] = None
    if any(k in low for k in ("商务招待", "客户招待", "招待事前", "业务招待")):
        req_type = "hospitality_pre_approval"
    elif any(k in low for k in ("超标住宿", "住宿超标", "酒店超标", "超标准住宿", "住宿特批")):
        req_type = "over_standard_hotel"
    elif any(k in low for k in ("超期报销", "逾期报销", "超时报销", "天前", "超期")):
        req_type = "overdue_reimbursement"

    tier: Optional[str] = None
    if any(k in low for k in ("一类", "一线", "北京", "上海", "深圳", "广州")):
        tier = "一类"
    elif any(k in low for k in ("二类", "二线", "杭州", "成都", "武汉", "南京", "苏州", "西安")):
        tier = "二类"
    elif any(k in low for k in ("三类", "三线")):
        tier = "三类"

    c_m = re.search(r"(?:客户|客人)\s*(\d+)\s*人|(\d+)\s*(?:位|名)?客户", combined)
    client_count = int(c_m.group(1) or c_m.group(2)) if c_m else None
    h_m = re.search(r"(?:我方|陪餐|内部)\s*(\d+)\s*人", combined)
    host_count = int(h_m.group(1)) if h_m else None
    od_m = re.search(r"(?:超期|逾期)\s*(\d+)\s*天|(\d+)\s*天前", combined)
    overdue_days = int(od_m.group(1) or od_m.group(2)) if od_m else None

    stripped_amt_src = re.sub(r"\d+\s*(?:人|位|名|天|%|折)", " ", combined)
    amts: List[float] = []
    for idx, t in enumerate(turns):
        tc = re.sub(r"\d+\s*(?:人|位|名|天|%|折)", " ", t or "")
        p = _extract_prices(tc, allow_bare=(idx > 0 or is_followup))
        val = p.get("total_price")
        if isinstance(val, (int, float)) and float(val) > 0:
            amts.append(round(float(val), 2))
    amount = amts[-1] if amts else None
    if amount is None and (am := re.search(r"(?:金额|预算|费用|超出标准?|超标)\s*(?:为|是|:|：)?\s*[￥¥]?\s*(\d+(?:\.\d{1,2})?)", stripped_amt_src)):
        amount = round(float(am.group(1)), 2)

    rsn_m = re.search(r"(?:事由|原因|理由|说明)\s*(?:为|是|:|：)?\s*([^，,。；;\n]{2,150})", combined)
    cleaned = re.sub(r"^(?:请问|请|帮我|麻烦|我要|我想|申请|提交|办理)+", "", combined.replace("\n", "；")).strip(" ，,。")
    reason = rsn_m.group(1).strip() if rsn_m else (cleaned[:180] if len(cleaned) >= 4 else None)

    return {
        k: v
        for k, v in (
            ("request_type", req_type),
            ("amount", amount),
            ("reason", reason),
            ("city_tier", tier),
            ("client_count", client_count),
            ("host_count", host_count),
            ("overdue_days", overdue_days),
        )
        if v is not None
    }


def _extract_procurement_service_slots(turns: Sequence[str], *, is_followup: bool = False) -> Dict[str, Any]:
    combined = "\n".join(t for t in turns if t)
    low = combined.lower()
    st_map = (
        ("integrity_report", ("廉洁举报", "腐败举报", "围标", "串标", "回扣举报", "采购举报")),
        ("emergency_retroactive", ("紧急采购补签", "24小时补签", "紧急补签", "紧急采购备案")),
        ("three_way_matching", ("三方对账", "三单匹配", "采购划款", "采购付款", "对账划款")),
        ("contract_review", ("非标合同", "合同审查", "合同法务", "法务审查")),
        ("goods_acceptance", ("到货验收", "采购验收", "资产入库", "固定资产入库")),
        ("supplier_vetting", ("供应商准入", "新供应商入库", "供应商入库")),
    )
    service_type = next((st for st, kws in st_map if any(k in low for k in kws)), None)

    po_m = re.search(r"\b(PO-[A-Za-z0-9-]+)\b", combined, re.I)
    po_number = po_m.group(1).upper() if po_m else None
    sup_m = re.search(r"(?:供应商|厂商|乙方)\s*(?:名称)?\s*(?:为|是|:|：)?\s*([A-Za-z0-9一-龥_-]{2,30})", combined)
    supplier = sup_m.group(1).strip() if sup_m and sup_m.group(1).strip() not in ("准入", "入库", "审查") else None
    amt_val = _extract_prices(combined, allow_bare=is_followup).get("total_price")

    cleaned = re.sub(r"^(?:请问|请|帮我|麻烦|我要|我想|申请|提交|发起|办理|组织)+", "", combined.replace("\n", "；")).strip(" ，,。：:")
    bare_stubs = {"验收", "合同", "准入", "对账", "举报"}
    details = cleaned[:300] if len(cleaned) >= 4 and cleaned not in bare_stubs else None
    subject = (supplier or cleaned[:28]) if details else None

    return {
        k: v
        for k, v in (
            ("service_type", service_type),
            ("subject", subject),
            ("details", details),
            ("po_number", po_number),
            ("supplier_name", supplier),
            ("amount", round(float(amt_val), 2) if isinstance(amt_val, (int, float)) else None),
        )
        if v is not None
    }


def _extract_security_compliance_slots(turns: Sequence[str], *, is_followup: bool = False) -> Dict[str, Any]:
    combined = "\n".join(t for t in turns if t)
    low = combined.lower()
    ct: Optional[str] = None
    if any(k in low for k in ("外部ai", "公有云ai", "外部大模型", "脱敏评估", "ai使用")):
        ct = "external_ai_review"
    elif any(k in low for k in ("开源协议", "开源代码", "gpl", "agpl", "开源审查", "开源商用")):
        ct = "opensource_license_review"
    elif any(k in low for k in ("密钥泄露", "key泄露", "token泄露", "凭据泄露", "trufflehog")):
        ct = "secret_leak_report"
    elif any(k in low for k in ("安全事件", "漏洞", "入侵", "攻击", "钓鱼")):
        ct = "security_incident"
    elif any(k in low for k in ("数据导出", "数据访问", "绝密", "机密", "脱敏数据")):
        ct = "data_export_access"

    cls_lvl = next((lvl for lvl in ("绝密", "机密", "内部", "公开") if lvl in combined), None)
    cleaned = re.sub(r"^(?:请问|请|帮我|麻烦|我要|我想|申请|提交|发起|办理|报备)+", "", combined.replace("\n", "；")).strip(" ，,。：:")
    bare_stubs = {"安全", "合规", "报备", "审查"}
    details = cleaned[:300] if len(cleaned) >= 4 and cleaned not in bare_stubs else None

    target_m = re.search(r"(?:目标|系统|数据集|组件|仓库|模型|导出)\s*(?:为|是|:|：)?\s*([A-Za-z0-9一-龥._-]{2,36})", combined)
    target_asset = target_m.group(1).strip() if target_m else None
    if not target_asset and details:
        default_targets = {
            "external_ai_review": "外部公有云 AI 服务",
            "opensource_license_review": "开源第三方组件",
            "secret_leak_report": "代码/配置密钥凭据",
            "security_incident": "受影响业务系统",
            "data_export_access": "企业业务数据集",
        }
        target_asset = default_targets.get(ct or "", cleaned[:24])

    return {
        k: v
        for k, v in (
            ("compliance_type", ct),
            ("target_asset", target_asset),
            ("details", details),
            ("classification_level", cls_lvl),
        )
        if v is not None
    }


def _extract_customer_refund_slots(turns: Sequence[str], *, is_followup: bool = False) -> Dict[str, Any]:
    combined = "\n".join(t for t in turns if t)
    ord_m = re.search(r"(?:订单号?|单号)\s*(?:为|是|:|：|#)?\s*([A-Za-z0-9_-]{4,40})", combined)
    order_no = ord_m.group(1).strip() if ord_m else None

    comp_type = "代金券" if any(k in combined for k in ("代金券", "优惠券")) else (
        "现金赔偿" if any(k in combined for k in ("赔偿", "赔付")) else "退款"
    )

    cust_stops = {"客户", "退款", "赔付", "赔偿", "补偿", "申请", "办理", "这个", "那个"}
    customer_name: Optional[str] = None
    for pat in (
        r"(?:客户|买家|公司|企业|商户)\s*(?:名称|姓名)?\s*(?:为|是|:|：)\s*([A-Za-z0-9一-龥_-]{2,28})",
        r"(?:给|向|为)\s*([A-Za-z0-9一-龥_-]{2,24}?)(?:客户|公司)?\s*(?:办理|申请|发放)?(?:退款|赔付|赔偿|补偿|代金券)",
    ):
        if m := re.search(pat, combined):
            cand = m.group(1).strip(" ，,。：:的")
            if cand and cand not in cust_stops and not re.fullmatch(r"\d+(?:\.\d+)?元?", cand):
                customer_name = cand
                break
    if not customer_name and is_followup and len(turns) > 1:
        cand = turns[-1].strip(" ，,。：:")
        if 2 <= len(cand) <= 24 and cand not in cust_stops and not re.search(r"\d+\s*元", cand):
            customer_name = cand

    amts: List[float] = []
    for idx, t in enumerate(turns):
        tc = re.sub(r"(?:订单号?|单号)\s*(?:为|是|:|：|#)?\s*[A-Za-z0-9_-]{4,40}", " ", t or "")
        p = _extract_prices(tc, allow_bare=(idx > 0 or is_followup))
        val = p.get("total_price")
        if isinstance(val, (int, float)) and float(val) > 0:
            amts.append(round(float(val), 2))
    amount = amts[-1] if amts else None

    rsn_m = re.search(r"(?:事由|原因|理由|因为|因)\s*(?:为|是|:|：)?\s*([^，,。；;\n]{2,150})", combined)
    reason = rsn_m.group(1).strip() if rsn_m else None
    if not reason and customer_name and amount is not None:
        stripped = re.sub(
            r"(?:请问|请|帮我|麻烦|我要|我想|给|向|为|客户|办理|申请|退款|赔付|赔偿|补偿|代金券|\d+(?:\.\d+)?\s*元)+",
            " ",
            combined.replace(customer_name, " "),
        ).strip(" ，,。：:；;\n")
        if len(stripped) >= 3:
            reason = stripped[:150]

    return {
        k: v
        for k, v in (
            ("customer_name", customer_name),
            ("amount", amount),
            ("reason", reason),
            ("order_no", order_no),
            ("compensation_type", comp_type),
        )
        if v is not None
    }


_DOMAIN_EXTRACTORS: Dict[str, Callable[..., Dict[str, Any]]] = {
    "apply_leave": _extract_leave_slots,
    "apply_attendance_correction": _extract_attendance_slots,
    "apply_hr_workflow": _extract_hr_workflow_slots,
    "request_it_asset": _extract_it_asset_slots,
    "apply_finance_special_request": _extract_finance_special_slots,
    "submit_procurement_service": _extract_procurement_service_slots,
    "submit_security_compliance": _extract_security_compliance_slots,
    "apply_customer_refund": _extract_customer_refund_slots,
}


def extract_domain_tool_slots(
    tool_name: str,
    turns: Sequence[str],
    metadata: Dict[str, Any],
    *,
    is_followup: bool = False,
) -> Dict[str, Any]:
    fn = _DOMAIN_EXTRACTORS.get(tool_name)
    return fn(turns, is_followup=is_followup) if fn else {}


def merge_domain_llm_slots(
    tool_name: str,
    det: Dict[str, Any],
    llm_p: Dict[str, Any],
    turns: Sequence[str],
    *,
    dirty_fields: Optional[Sequence[str]] = None,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    merged = dict(det)
    combined = "\n".join(turns)
    dirty_set = set(dirty_fields or ())
    prefer_past = tool_name == "apply_attendance_correction"
    # Deterministic Calendar Lock: never let LLM overwrite already-resolved ISO calendar dates.
    locked_date_keys: set[str] = set()
    if tool_name == "apply_leave":
        ds, de, dd = det.get("start_date"), det.get("end_date"), det.get("days")
        has_det_valid_days = isinstance(dd, (int, float)) and 0 < float(dd) <= 365
        if (is_iso_date(ds) and is_iso_date(de)) or (is_iso_date(ds) and de is None and has_det_valid_days):
            locked_date_keys.update({"start_date", "end_date", "days"})
    elif tool_name == "apply_attendance_correction" and is_iso_date(det.get("correction_date")):
        locked_date_keys.add("correction_date")
    for k, v in llm_p.items():
        if k in locked_date_keys:
            continue
        if k in merged and merged[k] is not None and k not in dirty_set:
            continue
        if v is None:
            continue
        if k in ("days", "amount", "seniority_years"):
            try:
                num = float(v)
                if num > 0 and (k != "days" or num <= 365) and (k != "amount" or (k not in dirty_set and re.search(r"\d", combined))):
                    merged[k] = round(num, 2)
            except (TypeError, ValueError):
                pass
        elif k in ("duration_days", "client_count", "host_count", "overdue_days"):
            try:
                iv = int(v)
                if iv > 0 and re.search(r"\d", combined):
                    merged[k] = iv
            except (TypeError, ValueError):
                pass
        elif k in ("start_date", "end_date", "correction_date") and k in dirty_set:
            sv = str(v).strip()
            if is_iso_date(sv):
                merged[k] = sv
            else:
                res_d = resolve_chinese_date_range(sv, today=today, prefer_past=prefer_past)
                if res_d is not None:
                    merged[k] = res_d.start_date
        elif k == "asset_name" and k in dirty_set:
            sv = str(v).strip()
            if 2 <= len(sv) <= 30 and not _is_item_value_dirty(sv) and sv.lower() in combined.lower():
                merged[k] = sv
        else:
            sv = str(v).strip()
            if sv and (k != "customer_name" or sv in combined):
                if k == "reason" and k in dirty_set and (len(sv) < 2 or sv in ("硬件升级需求", "办公设备采购")):
                    continue
                merged[k] = sv[:300]

    # Deterministic calendar re-verification for dirty leave date/day overrides (when not locked)
    if tool_name == "apply_leave" and not locked_date_keys and dirty_set.intersection({"start_date", "end_date", "days"}):
        s_val = merged.get("start_date")
        e_val = merged.get("end_date")
        dt1: Optional[date] = None
        dt2: Optional[date] = None
        if s_val:
            if is_iso_date(s_val):
                dt1 = date.fromisoformat(str(s_val))
            elif (r_s := resolve_chinese_date_range(str(s_val), today=today)) is not None:
                dt1 = date.fromisoformat(r_s.start_date)
        if e_val:
            if is_iso_date(e_val):
                dt2 = date.fromisoformat(str(e_val))
            elif (r_e := resolve_chinese_date_range(str(e_val), today=today)) is not None:
                dt2 = date.fromisoformat(r_e.start_date)
        if (s_val and dt1 is None) or (e_val and dt2 is None) or (dt1 is not None and dt2 is not None and dt2 < dt1):
            for dk in ("start_date", "end_date", "days"):
                if dk in det:
                    merged[dk] = det[dk]
                else:
                    merged.pop(dk, None)
        elif dt1 is not None and dt2 is not None:
            expected_days = float((dt2 - dt1).days + 1)
            cur_days = merged.get("days")
            if not isinstance(cur_days, (int, float)) or (
                float(cur_days) != expected_days and not (dt1 == dt2 and float(cur_days) == 0.5)
            ):
                merged["days"] = expected_days
    return merged


def validate_domain_tool_slots(
    tool_name: str,
    raw_slots: Dict[str, Any],
    metadata: Dict[str, Any],
) -> Tuple[Dict[str, Any], List[str], str]:
    slots = dict(raw_slots)
    if tool_name == "apply_leave":
        lt = str(slots.get("leave_type") or "").strip()
        days_v = slots.get("days")
        s_date = str(slots.get("start_date") or "").strip()
        has_duration = (isinstance(days_v, (int, float)) and float(days_v) > 0) or bool(s_date)
        if lt and has_duration:
            eff_days = round(float(days_v), 2) if isinstance(days_v, (int, float)) and float(days_v) > 0 else 1.0
            clean: Dict[str, Any] = {"leave_type": lt, "days": eff_days}
            for opt in ("start_date", "end_date", "reason", "seniority_years"):
                if slots.get(opt) is not None:
                    clean[opt] = slots[opt]
            return clean, [], ""
        missing = ([] if lt else ["leave_type"]) + ([] if has_duration else ["days"])
        if lt and not has_duration:
            clar = f"请问您计划请假几天或从哪天开始休假？已识别假期类型：{lt}，补充具体天数或日期（如「3天」或「下周一请2天」）后我将立即为您生成请假工单草稿。"
        else:
            clar = "请问您计划请假几天或从哪天开始休假？请说明假期类型（如年假、病假、事假、调休等）及具体天数或日期（如「请3天年假」），我将立即为您生成请假工单草稿。"
        return {k: v for k, v in slots.items() if v is not None}, missing, clar

    if tool_name == "apply_attendance_correction":
        cd = str(slots.get("correction_date") or "").strip()
        ct = str(slots.get("clock_type") or "").strip()
        rsn = str(slots.get("reason") or "").strip()
        missing = [k for k, ok in (("correction_date", bool(cd)), ("clock_type", bool(ct)), ("reason", len(rsn) >= 2)) if not ok]
        if not missing:
            clean_att: Dict[str, Any] = {"correction_date": cd, "clock_type": ct, "reason": rsn}
            if slots.get("monthly_count") is not None:
                clean_att["monthly_count"] = int(slots["monthly_count"])
            return clean_att, [], ""
        known = ([f"补卡日期：{cd}"] if cd else []) + ([f"补卡时段：{ct}"] if ct else [])
        req = (["- **补卡日期**：请说明漏打卡的具体日期（如「昨天」或「12月15日」）"] if "correction_date" in missing else []) + (["- **补卡时段**：请明确是上班打卡、下班打卡还是全天补卡"] if "clock_type" in missing else []) + (["- **补卡原因**：请简要说明未打卡原因"] if "reason" in missing else [])
        return slots, missing, _fmt_clar("为确保考勤补卡申请准确提交，请补充以下信息：", known, req, "补充后我将立即为您生成考勤补卡工单草稿。")

    if tool_name == "apply_hr_workflow":
        wt = str(slots.get("workflow_type") or "").strip()
        det = str(slots.get("details") or "").strip()
        missing = [k for k, ok in (("workflow_type", bool(wt)), ("details", len(det) >= 4)) if not ok]
        if not missing:
            clean_hr: Dict[str, Any] = {"workflow_type": wt, "details": det}
            for opt in ("target_period", "extra_info"):
                if slots.get(opt):
                    clean_hr[opt] = slots[opt]
            return clean_hr, [], ""
        req = (["- **人事流程类别**：请说明办理未休年假折薪、PIP备案、职级晋升申报还是员工福利/团建申请"] if "workflow_type" in missing else []) + (["- **详细申请说明**：请补充具体申请内容（如天数、周期、人数或申报事项）"] if "details" in missing else [])
        return slots, missing, _fmt_clar("为确保该项人事申请准确提交，请补充以下信息：", [], req, "补充后我将立即为您生成审批工单草稿。")

    if tool_name == "request_it_asset":
        op = str(slots.get("operation") or "").strip()
        asset = str(slots.get("asset_name") or "").strip()
        rsn = str(slots.get("reason") or "").strip()
        missing = [k for k, ok in (("operation", bool(op)), ("asset_name", len(asset) >= 2), ("reason", len(rsn) >= 2)) if not ok]
        if not missing:
            clean_it: Dict[str, Any] = {"operation": op, "asset_name": asset, "reason": rsn}
            for opt in ("duration_days", "role_category"):
                if slots.get(opt) is not None:
                    clean_it[opt] = slots[opt]
            return clean_it, [], ""
        known = ([f"操作类型：{op}"] if op else []) + ([f"目标设备：{asset}"] if asset else [])
        req = (["- **办理类型**：请说明是临时借用、续借、归还数据擦除、入职配发还是到期换新"] if "operation" in missing else []) + (["- **设备名称或型号**：请说明具体设备（如 MacBook Pro、测试机、备用机、显示器等）"] if "asset_name" in missing else []) + (["- **申请事由**：请简要说明用途或借用天数"] if "reason" in missing else [])
        return slots, missing, _fmt_clar("为确保设备借用或配发申请准确办理，请补充以下信息：", known, req, "补充后我将立即为您生成资产工单草稿。")

    if tool_name == "apply_finance_special_request":
        rt = str(slots.get("request_type") or "").strip()
        od = slots.get("overdue_days")
        if rt == "overdue_reimbursement" and isinstance(od, (int, float)) and int(od) > 60:
            return {
                "request_type": rt,
                "amount": float(slots.get("amount") or 1.0),
                "reason": str(slots.get("reason") or f"超期{int(od)}天报销申请"),
                "overdue_days": int(od),
            }, [], ""
        amt = slots.get("amount")
        rsn = str(slots.get("reason") or "").strip()
        missing = [k for k, ok in (("request_type", bool(rt)), ("amount", isinstance(amt, (int, float)) and float(amt) > 0), ("reason", len(rsn) >= 2)) if not ok]
        if not missing and amt is not None:
            clean_fin: Dict[str, Any] = {"request_type": rt, "amount": round(float(amt), 2), "reason": rsn}
            for opt in ("city_tier", "client_count", "host_count", "overdue_days"):
                if slots.get(opt) is not None:
                    clean_fin[opt] = slots[opt]
            return clean_fin, [], ""
        known = ([f"特批类型：{rt}"] if rt else []) + ([f"金额：￥{float(amt):,.2f}"] if isinstance(amt, (int, float)) and float(amt) > 0 else [])
        req = (["- **特批类型**：请说明是商务招待事前申请、超标住宿特批还是超期报销特批"] if "request_type" in missing else []) + (["- **申请金额**：请明确填写预算或报销金额（系统不自动编造金额）"] if "amount" in missing else []) + (["- **申请事由**：请说明城市等级、客户人数/陪餐人数或超标/超期原因"] if "reason" in missing else [])
        return slots, missing, _fmt_clar("为确保财务专项特批申请准确提交，请补充以下信息：", known, req, "补充后我将立即为您核验制度标准并生成工单草稿。")

    if tool_name == "submit_procurement_service":
        st = str(slots.get("service_type") or "").strip()
        subj = str(slots.get("subject") or "").strip()
        det = str(slots.get("details") or "").strip()
        missing = [k for k, ok in (("service_type", bool(st)), ("details", len(det) >= 4)) if not ok]
        if not missing:
            clean_proc: Dict[str, Any] = {"service_type": st, "subject": subj or det[:28], "details": det}
            for opt in ("po_number", "supplier_name", "amount"):
                if slots.get(opt) is not None:
                    clean_proc[opt] = slots[opt]
            return clean_proc, [], ""
        req = (["- **采购协同类别**：请说明是供应商准入、非标合同审查、到货验收、三方对账划款、紧急采购补签还是廉洁举报"] if "service_type" in missing else []) + (["- **详细事项**：请补充供应商名称、合同/PO编号或具体核验说明"] if "details" in missing else [])
        return slots, missing, _fmt_clar("为确保采购与合同协同申请准确受理，请补充以下信息：", [], req, "补充后我将立即为您生成采购协同工单草稿。")

    if tool_name == "submit_security_compliance":
        ct = str(slots.get("compliance_type") or "").strip()
        ta = str(slots.get("target_asset") or "").strip()
        det = str(slots.get("details") or "").strip()
        missing = [k for k, ok in (("compliance_type", bool(ct)), ("target_asset", len(ta) >= 2), ("details", len(det) >= 4)) if not ok]
        if not missing:
            clean_sec: Dict[str, Any] = {"compliance_type": ct, "target_asset": ta, "details": det}
            if slots.get("classification_level"):
                clean_sec["classification_level"] = slots["classification_level"]
            return clean_sec, [], ""
        req = (["- **合规类型**：请说明是数据访问导出、外部AI使用评估、开源协议审查还是安全事件/密钥泄露报备"] if "compliance_type" in missing else []) + (["- **目标系统/资产及详情**：请补充涉及的系统、数据密级或具体场景说明"] if ("target_asset" in missing or "details" in missing) else [])
        return slots, missing, _fmt_clar("为确保信息安全与合规申请准确审核，请补充以下信息：", [], req, "补充后我将立即为您生成安全合规工单草稿。")

    cust = str(slots.get("customer_name") or "").strip()
    amt = slots.get("amount")
    rsn = str(slots.get("reason") or "").strip()
    missing = [k for k, ok in (("customer_name", len(cust) >= 2), ("amount", isinstance(amt, (int, float)) and float(amt) > 0), ("reason", len(rsn) >= 2)) if not ok]
    if not missing and amt is not None:
        clean_cs: Dict[str, Any] = {"customer_name": cust, "amount": round(float(amt), 2), "reason": rsn, "compensation_type": str(slots.get("compensation_type") or "退款")}
        if slots.get("order_no"):
            clean_cs["order_no"] = slots["order_no"]
        return clean_cs, [], ""
    known = ([f"客户名称：{cust}"] if cust else []) + ([f"退款/赔付金额：￥{float(amt):,.2f}"] if isinstance(amt, (int, float)) and float(amt) > 0 else [])
    req = (["- **客户名称**：请提供客户或企业名称（系统不自动编造客户信息）"] if "customer_name" in missing else []) + (["- **退款/赔付金额**：请明确填写申请金额"] if "amount" in missing else []) + (["- **申请事由**：请简要说明退款或赔偿原因"] if "reason" in missing else [])
    return slots, missing, _fmt_clar("为确保客户退款与赔偿申请准确受理，请补充以下信息：", known, req, "补充后我将立即为您匹配授权等级并生成工单草稿。")


def should_preserve_clarification_for_tool(pending_tool: str, active_query: str) -> bool:
    """Preserves domain clarification only when active_query supplies real domain slots (not chitchat/policy)."""
    qc = re.sub(r"[\s,，。！？!?.~～]+", "", active_query or "").lower()
    if not qc or pending_tool != "apply_leave":
        return False
    policy_or_chat_markers = (
        "有几天", "多少天", "规定", "制度", "怎么算", "扣工资", "条件", "标准",
        "分配吗", "配发吗", "给不给", "发不发", "算不算", "扣不扣", "给假吗", "算旷工吗",
        "你好", "您好", "你是谁", "介绍一下", "自我介绍", "谢谢", "感谢", "再见", "拜拜",
        "算了", "不用了", "取消", "放弃", "帮我翻译", "写一段代码",
    )
    if any(m in qc for m in policy_or_chat_markers):
        return False
    extracted = _extract_leave_slots([active_query], is_followup=True)
    if any(extracted.get(k) is not None for k in ("leave_type", "days", "start_date", "end_date")):
        return True
    return bool(
        re.search(
            r"(?:下周|本周|周[一二三四五六日天]|周[一二三四五六日天][一二三四五六日]|明天|后天|大后天|明后|今天明天|今明|后天起|明天起|下周起|\d+\s*(?:个?工作)?天|[一二两三四五六七八九十半]+天|\d{1,2}月\d{1,2})",
            active_query or "",
        )
    )

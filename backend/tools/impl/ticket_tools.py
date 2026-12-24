"""Service Ticket Creation Tool Implementation, Multi-Turn Distiller & HITL Payload Builders."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from backend.adapters.factory import get_oa_adapter
from backend.core.config import settings
from backend.core.context_window import filter_history_for_turn
from backend.core.departments import (
    CANONICAL_DEPARTMENTS,
    TICKET_SLA_METRICS,
    TICKET_TYPE_REGISTRY,
    default_requires_approval,
    get_department_name,
    get_ticket_type_meta,
    list_departments_meta,
    list_ticket_types_meta,
    map_cs_severity_to_priority,
    resolve_ticket_creation_fields,
)
from backend.core.http_pool import close_if_not_pooled
from backend.core.llm import get_slot_extractor_llm
from backend.core.resilience import async_retry_with_backoff
from backend.tools.date_resolver import format_today_calendar_anchor
from backend.tools.registry import register_tool

logger = logging.getLogger(__name__)

TICKET_EDITABLE_FIELDS: List[str] = ["title", "description", "department", "ticket_type", "priority"]
TICKET_PRIORITY_OPTIONS: List[str] = ["P0", "P1", "P2", "P3", "P4"]

_TICKET_CLARIFICATION_QUESTION = (
    "为确保工单准确派发与处理，请补充以下信息：\n\n"
    "- **问题主题与详细描述**：请简要说明具体故障现象、设备借用需求或业务办理事项\n"
    "- **紧急程度与受理部门**（可选，如 P1 紧急 / P2 重要 / P3 一般，支持 IT、行政人事、采购、财务、安全、客服六大部门，未说明时将按内容自动分配至对应部门）\n\n"
    "回复后我将立即为您生成工单草稿供确认。"
)

_TICKET_DEPT_CUES: Dict[str, Tuple[Tuple[str, int], ...]] = {
    "SECURITY": (
        ("信息安全与合规部", 3), ("信息安全", 2), ("安全合规", 2), ("安全审查", 2),
        ("数据导出", 2), ("脱敏", 2), ("高危权限", 2), ("开源商用", 2),
        ("安全漏洞", 2), ("弱口令", 2), ("安全报备", 2), ("密钥泄露", 2),
        ("trufflehog", 2), ("外部ai", 2), ("公有云ai", 2), ("gpl", 2), ("agpl", 2),
    ),
    "FINANCE": (
        ("财务部", 3), ("财务特批", 2), ("报销特批", 2), ("超标住宿", 2),
        ("超标报销", 2), ("住宿超标", 2), ("费用特批", 2), ("差旅特批", 2),
        ("商务招待", 2), ("超期报销", 2), ("逾期报销", 2),
        ("预算调整", 2), ("报销", 1), ("超标", 1), ("发票", 1), ("财务", 1),
    ),
    "PROCUREMENT": (
        ("采购管理部", 3), ("到货验收", 2), ("采购验收", 2), ("资产入库", 2),
        ("固定资产入库", 2), ("供应商准入", 2), ("非标合同", 2), ("三方对账", 2),
        ("三单匹配", 2), ("紧急采购", 2), ("廉洁举报", 2), ("验收", 1), ("采购", 1),
    ),
    "CS": (
        ("客户服务部", 3), ("售后升级", 2), ("客户售后", 2), ("客户投诉", 2),
        ("客诉", 2), ("退款补偿", 2), ("vip客户", 2), ("critical", 2),
        ("major", 2), ("minor", 2), ("服务降级", 2), ("赔偿", 1), ("客服", 1),
    ),
    "HR": (
        ("行政人事部", 3), ("人力资源部", 3), ("在职证明", 2), ("收入证明", 2),
        ("离职证明", 2), ("补打卡", 2), ("补卡", 2), ("考勤修正", 2),
        ("请假", 2), ("休假", 2), ("年假", 2), ("病假", 2), ("事假", 2),
        ("婚假", 2), ("产假", 2), ("陪产假", 2), ("育儿假", 2), ("调休", 2),
        ("晋升", 2), ("体检", 2), ("团建", 2), ("pip", 2),
        ("工牌补办", 2), ("补办工牌", 2), ("工牌", 2), ("人事工单", 2), ("行政工单", 2),
        ("门禁", 1), ("考勤", 1),
    ),
    "IT": (
        ("it运维部", 3), ("备用机", 2), ("设备借用", 2), ("故障报修", 2),
        ("密码重置", 2), ("重置密码", 2), ("域账号", 2), ("mfa", 2),
        ("动态令牌", 2), ("软件安装", 2), ("安装授权", 2), ("正版软件", 2),
        ("网络", 1), ("vpn", 1), ("电脑", 1), ("wifi", 1), ("wi-fi", 1),
        ("蓝屏", 1), ("闪退", 1), ("卡顿", 1), ("很卡", 1), ("掉线", 1), ("it", 1),
    ),
}

_PRIORITY_RULES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("P0", ("全网瘫痪", "生产宕机", "全面中断", "核心崩溃", "灾难")),
    ("P1", ("紧急", "加急", "宕机", "瘫痪", "崩溃", "断网", "连不上", "无法登录", "核心网络", "502", "500")),
    ("P2", (
        "故障", "异常", "打不开", "报错", "卡顿", "很卡", "网络卡", "网速慢",
        "掉线", "丢包", "延迟", "无线网", "wifi", "wi-fi", "蓝屏", "坏了", "闪退", "死机", "排查",
    )),
    ("P4", ("咨询", "建议")),
)

_REPAIR_CUES = (
    "报修", "报障", "故障", "蓝屏", "黑屏", "死机", "闪退", "卡顿",
    "很卡", "掉线", "断网", "连不上", "报错", "无法登录", "延迟", "修复", "维修", "修理",
)
_LOAN_CUES = ("借用", "租借", "外借", "借一台", "借个", "备用机")
_DEPT_DEFAULT_TICKET: Dict[str, str] = {
    "FINANCE": "FINANCE_REQUEST",
    "SECURITY": "SECURITY_REVIEW",
    "PROCUREMENT": "PROCUREMENT_SERVICE",
    "HR": "HR_SERVICE",
    "CS": "CS_SUPPORT",
    "IT": "GENERAL",
}
_BARE_TICKET_STRINGS = {
    "工单", "报修", "报备", "报障", "反馈", "上报", "登记",
    "问题", "求助", "处理一下", "故障", "找it", "联系it", "建工单", "提工单", "服务单",
}
_CONTEXT_DEVICES: Tuple[Tuple[str, str], ...] = (
    ("macbook pro 16", "MacBook Pro 16"),
    ("macbook pro 14", "MacBook Pro 14"),
    ("macbook pro", "MacBook Pro"),
    ("macbook air", "MacBook Air"),
    ("macbook", "MacBook"),
    ("thinkpad x1 carbon", "ThinkPad X1 Carbon"),
    ("thinkpad", "ThinkPad"),
    ("备用显示器", "备用显示器"),
    ("显示器", "显示器"),
    ("屏幕", "显示器"),
    ("笔记本电脑", "笔记本电脑"),
    ("笔记本", "笔记本电脑"),
    ("台式机", "台式电脑"),
    ("办公电脑", "办公电脑"),
    ("电脑", "电脑"),
    ("备用机", "IT 备用机"),
    ("测试机", "测试机"),
    ("扩展坞", "扩展坞"),
    ("机械键盘", "机械键盘"),
    ("无线鼠标", "无线鼠标"),
    ("键盘", "键盘"),
    ("鼠标", "鼠标"),
    ("耳机", "耳机"),
    ("打印机", "打印机"),
    ("办公椅", "办公椅"),
)
_ELLIPTICAL_LOAN_RE = re.compile(r"(?:借用|租借|外借|借)\s*(?:一?台|一?个|一?件|它|这个|那个)")
_ACTION_VERB_RE = re.compile(
    r"(?:申请|借用|借一台|借个|租借|修复|维修|修理|报修|报障|报备|开具|补办|补打卡|补卡|开通|验收|入库|导出|审查|投诉|升级|办理|特批|处理|排查|(?:^|[\s+＋，,])修)"
)
_DETAIL_PREFIX_RE = re.compile(r"^(?:出差|昨晚|昨天|今天|刚才|因为|由于|用于|原因是|情况是|大概|大约|需要用|超出|预算)")
_COMPOUND_SPLIT_RE = re.compile(
    r"\s*(?:[+＋;；\n]+|(?:[，,、]\s*)?(?:并且|而且|另外|同时|顺便|顺带|还有|还要|还需|外加|然后再|再帮我|以及)\s*|(?:^|[，,\s])\d+[.、)）]\s*)\s*"
)
_THINK_RE = re.compile(r"<think>.*?</think>", flags=re.S | re.I)
_PROPER_ENTITY_RE = re.compile(r"(?:UI/UX|UI工程师|UX工程师|[A-Za-z][A-Za-z0-9+/_-]{1,}(?:\s+[A-Za-z0-9+/_-]{1,})*)")


def _supports_config_kwarg(fn: Any) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return True
    return "config" in sig.parameters or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )


def _strip_ticket_boilerplate(text: str) -> str:
    c = re.sub(
        r"^(?:请帮我|麻烦帮我|帮忙|帮我|请|麻烦|我要|我想|需要|给我|赶紧|立刻|马上)+",
        "",
        re.sub(r"^/ticket\b\s*", "", (text or "").strip(), flags=re.I),
    ).strip()
    c = re.sub(
        r"^(?:创建|新建|提交|发起|提个|提一个|开个|开一个|拉个|拉一个|建个|建一个|报一个|申请|登记|提)"
        r"\s*(?:一个|一份|个|张)?\s*"
        r"(?:IT|HR|运维|人事|行政|财务|安全|合规|客服|客户售后升级|客户售后|售后升级|售后|采购|设备|借用|报修|故障|服务|支持|特批|验收)?\s*"
        r"(?:工单|报修单|借用单|特批单|报修|ticket)\s*",
        "",
        c,
        flags=re.I,
    ).strip()
    c = re.sub(
        r"[，,、\s]*(?:(?:请|麻烦|帮我|帮忙|给\s*IT|找\s*IT|联系\s*IT|联系运维|提个工单|建个工单)\s*"
        r"(?:报备|报修|报障|反馈|上报|登记|处理|排查|看)?|(?:报备|报障|反馈|上报|登记))(?:一下|下|吧|呢|啊|哦)*[。！？!?\s]*$",
        "",
        re.sub(r"^(?:报备|反馈|上报|登记)(?:一下|下|吧|呢|啊|哦)*", "", c).strip(),
        flags=re.I,
    )
    return re.sub(r"^(?:一下|下|吧|呢|啊|哦)+$", "", c.strip(" ，,：:。!！\t\n")).strip()


def _infer_department(text: str) -> str:
    low = (text or "").lower()
    scores = {d: sum(w for kw, w in cues if kw in low) for d, cues in _TICKET_DEPT_CUES.items()}
    if any(scores.values()):
        return max(("SECURITY", "FINANCE", "PROCUREMENT", "CS", "HR", "IT"), key=lambda d: scores[d])
    return "IT"


def _infer_priority(text: str) -> str:
    raw = text or ""
    low = raw.lower()
    if pm := re.search(r"\b(P[0-4])\b", raw, re.I):
        return pm.group(1).upper()
    if any(k in low for k in ("critical", "major", "minor")):
        return map_cs_severity_to_priority(raw, default="P3")
    matched = next((p for p, cues in _PRIORITY_RULES if any(k in low for k in cues)), None)
    if matched:
        return matched
    if _infer_department(raw) == "CS" and any(k in low for k in ("vip", "交付延迟", "客诉", "客户投诉")):
        return map_cs_severity_to_priority(raw, default="P2")
    return "P3"


def _infer_ticket_type_and_approval(text: str, dept: str) -> Tuple[str, bool]:
    low = (text or "").lower()
    has_loan = any(k in low for k in _LOAN_CUES) or bool(re.search(r"借\s*(?:显示器|电脑|笔记本|备用机|设备|一台)", low))
    has_repair = any(r in low for r in _REPAIR_CUES) or bool(
        re.search(r"(?:^|[\s+＋，,])修(?:一下|下|理|复|好|网络|电脑|工位|设备)", low)
    )
    if has_loan and (not has_repair or any(k in low for k in ("借用", "租借", "借一台", "借显示器", "备用机"))):
        return "ASSET_LOAN", True
    if dept == "IT" and has_repair:
        return "REPAIR", False
    if dept == "HR":
        is_explicit_general_hr = any(
            k in low for k in ("在职证明", "收入证明", "离职证明", "工牌", "行政人事工单", "人事工单")
        )
        if not is_explicit_general_hr:
            if any(k in low for k in ("请假", "休假", "年假", "病假", "事假", "婚假", "产假", "陪产假", "育儿假", "调休")):
                return "LEAVE_REQUEST", True
            if any(k in low for k in ("补打卡", "补卡", "考勤修正", "漏打卡")):
                return "ATTENDANCE_CORRECTION", True
    tt = _DEPT_DEFAULT_TICKET.get(dept, "GENERAL")
    return tt, default_requires_approval(tt)


def _is_bare_clause(text: str) -> bool:
    core = _strip_ticket_boilerplate(text)
    if len(core) < 2:
        return True
    return core.lower() in _BARE_TICKET_STRINGS


def _split_compound_ticket_clauses(query: str) -> List[str]:
    """Splits multi-intent ticket requests into independent clauses while keeping single requests intact."""
    raw = (query or "").strip()
    if not raw:
        return []
    explicit_single = bool(
        re.search(r"(?:创建|新建|提交|发起|开|拉|建)一个[^，,。；;]{0,12}(?:工单|报修单|借用单)", raw)
    )
    parts = [p.strip(" ，,。；;！？!?\t\n") for p in _COMPOUND_SPLIT_RE.split(raw) if p and p.strip()]
    if len(parts) <= 1 and any(sep in raw for sep in ("，", ",")):
        comma_parts = [p.strip(" ，,。；;！？!?\t\n") for p in re.split(r"[，,]+", raw) if p and p.strip()]
        if len(comma_parts) >= 2:
            parts = comma_parts

    valid_clauses: List[str] = []
    for part in parts:
        core = _strip_ticket_boilerplate(part)
        if not core or core.lower() in _BARE_TICKET_STRINGS or len(core) < 2:
            continue
        if (
            valid_clauses
            and _DETAIL_PREFIX_RE.match(core)
            and not _ACTION_VERB_RE.search(core)
        ):
            valid_clauses[-1] = f"{valid_clauses[-1]}，{core}"
            continue
        valid_clauses.append(part)

    if len(valid_clauses) <= 1:
        return valid_clauses if valid_clauses else ([raw] if not _is_bare_clause(raw) else [])

    if explicit_single:
        depts_types = {
            (d := _infer_department(c), _infer_ticket_type_and_approval(c, d)[0])
            for c in valid_clauses
        }
        if len(depts_types) == 1:
            return ["；".join(valid_clauses)]

    merged: List[str] = [valid_clauses[0]]
    has_strong_sep = bool(_COMPOUND_SPLIT_RE.search(raw))
    for seg in valid_clauses[1:]:
        prev = merged[-1]
        d_prev = _infer_department(prev)
        t_prev, _ = _infer_ticket_type_and_approval(prev, d_prev)
        d_cur = _infer_department(seg)
        t_cur, _ = _infer_ticket_type_and_approval(seg, d_cur)
        diff_kind = (d_prev, t_prev) != (d_cur, t_cur)
        both_independent = bool(_ACTION_VERB_RE.search(prev) and _ACTION_VERB_RE.search(seg))
        if (has_strong_sep and (diff_kind or both_independent or "+" in raw or "＋" in raw or ";" in raw or "；" in raw)) or (
            diff_kind and both_independent
        ):
            merged.append(seg)
        else:
            merged[-1] = f"{prev}，{seg}"
    return merged


def _extract_filtered_context_info(
    messages: Sequence[BaseMessage],
    metadata: Optional[Dict[str, Any]],
    query: str,
) -> Tuple[List[str], Optional[str], Optional[str], set[str]]:
    """Filters pre-drift / hypothetical history and extracts safe device/issue anchors & pruned entities."""
    msg_list = list(messages or [])
    last_human_idx = -1
    for idx in range(len(msg_list) - 1, -1, -1):
        if isinstance(msg_list[idx], HumanMessage):
            last_human_idx = idx
            break
    prior_msgs = msg_list[:last_human_idx] if last_human_idx >= 0 else []
    meta = dict(metadata or {})
    filtered_prior, _ = filter_history_for_turn(
        prior_msgs,
        intent="tool",
        secondary_intent=str(meta.get("secondary_intent") or ""),
        metadata=meta,
        conversation_summary="",
        current_query=query,
    )

    kept_text = "\n".join(str(getattr(m, "content", "") or "") for m in filtered_prior) + "\n" + (query or "")
    kept_lower = kept_text.lower()
    dropped_entities: set[str] = set()
    if len(filtered_prior) < len(prior_msgs):
        kept_ids = {id(m) for m in filtered_prior}
        for m in prior_msgs:
            if id(m) in kept_ids:
                continue
            txt = str(getattr(m, "content", "") or "")
            for ent in _PROPER_ENTITY_RE.findall(txt):
                ent_clean = ent.strip()
                if len(ent_clean) >= 2 and ent_clean.lower() not in kept_lower:
                    dropped_entities.add(ent_clean)
            for kw in ("标准配置矩阵", "设计师", "工程师", "新员工入职", "绘图板", "颜色校准仪"):
                if kw in txt and kw not in kept_text:
                    dropped_entities.add(kw)

    recent_user_turns: List[str] = []
    for m in filtered_prior:
        if isinstance(m, HumanMessage):
            c = str(getattr(m, "content", "") or "").strip()
            if c:
                recent_user_turns.append(c)
    recent_user_turns = recent_user_turns[-3:]

    context_device: Optional[str] = None
    context_issue: Optional[str] = None
    for ut in reversed(recent_user_turns):
        ut_low = ut.lower()
        for pat, label in _CONTEXT_DEVICES:
            if pat in ut_low:
                context_device = label
                break
        if any(c in ut_low for c in _REPAIR_CUES) or any(w in ut_low for w in ("坏了", "故障", "用不了", "损坏")):
            cleaned_issue = _strip_ticket_boilerplate(ut)
            if cleaned_issue:
                context_issue = cleaned_issue
        if context_device or context_issue:
            break

    return recent_user_turns, context_device, context_issue, dropped_entities


def _find_explicit_device(text: str) -> Optional[str]:
    low = (text or "").lower()
    for pat, label in _CONTEXT_DEVICES:
        if pat in low:
            return label
    return None


def _synthesize_semantic_title_and_desc(
    clause: str,
    dept: str,
    ticket_type: str,
    context_device: Optional[str],
    context_issue: Optional[str],
) -> Tuple[str, str]:
    core = _strip_ticket_boilerplate(clause)
    core = re.sub(r"^(?:并且|而且|另外|同时|顺便|还有|以及)\s*", "", core).strip()
    core = re.sub(r"^(?:申请|需要|帮忙|请|帮我)\s*", "", core).strip() or core
    explicit_dev = _find_explicit_device(core)

    if ticket_type == "ASSET_LOAN":
        target_dev = explicit_dev or context_device or "备用设备"
        if target_dev in ("显示器", "笔记本电脑", "办公电脑", "电脑", "键盘", "鼠标", "扩展坞", "耳机"):
            asset_label = f"备用{target_dev}"
        else:
            asset_label = target_dev
        title = f"{asset_label}借用申请"[:32]
        if context_issue and not explicit_dev:
            desc = f"背景原因：{context_issue}。处理诉求：申请临时借用一台{asset_label}以保障日常办公，请相关部门审批安排。"
        else:
            detail_tail = ""
            if "出差" in clause or "天" in clause:
                detail_tail = f"（{core}）" if len(core) <= 40 else ""
            desc = f"申请借用{asset_label}{detail_tail}，请目标部门主管审批并协助安排设备领用。"
        return title, desc

    if ticket_type == "REPAIR":
        clean_subj = re.sub(r"^(?:修复|维修|修理|报修|排查|修)\s*(?:一下|下)?\s*", "", core).strip()
        clean_subj = re.sub(r"^(?:我的|我|公司的|公司)\s*", "", clean_subj).strip() or core
        if "工位" in clean_subj and "网络" in clean_subj:
            title = "工位网络故障报修"
        elif "vpn" in clean_subj.lower():
            title = "公司 VPN 连接异常报修"[:32]
        elif "wifi" in clean_subj.lower() or "wi-fi" in clean_subj.lower():
            title = "办公 Wi-Fi 网络故障报修"[:32]
        elif "网络" in clean_subj:
            title = "办公网络卡顿异常报修"[:32]
        elif clean_subj.endswith(("报修", "故障", "异常", "问题")):
            title = clean_subj[:32]
        else:
            title = f"{clean_subj[:26]}故障报修"[:32]
        desc = f"故障现象：{core}，已影响正常办公。处理诉求：请{get_department_name(dept)}安排技术人员尽快排查并修复。"
        return title, desc

    if ticket_type == "HR_SERVICE":
        title = (core if len(core) <= 28 else f"{core[:26]}申请")[:32]
        if not any(k in title for k in ("申请", "办理", "证明", "补办", "补打卡", "开通")):
            title = f"{title[:28]}办理"
        desc = f"行政人事服务诉求：{core}。请{get_department_name(dept)}协助核实并办理。"
        return title, desc

    if ticket_type == "FINANCE_REQUEST":
        title = (core[:28] if len(core) <= 28 else f"{core[:25]}特批")[:32]
        desc = f"财务特批事项：{core}。请{get_department_name(dept)}结合费用标准进行专项审核。"
        return title, desc

    if ticket_type == "SECURITY_REVIEW":
        title = (core[:28] if len(core) <= 28 else f"{core[:25]}安全审查")[:32]
        desc = f"信息安全合规诉求：{core}。请{get_department_name(dept)}进行安全合规评估与审批。"
        return title, desc

    if ticket_type == "CS_SUPPORT":
        title = (core[:28] if len(core) <= 28 else f"{core[:25]}售后协同")[:32]
        desc = f"客户售后升级诉求：{core}。请{get_department_name(dept)}及时跟进并妥善处置。"
        return title, desc

    if ticket_type == "PROCUREMENT_SERVICE":
        title = (core[:28] if len(core) <= 28 else f"{core[:25]}采购验收")[:32]
        desc = f"采购协同事项：{core}。请{get_department_name(dept)}按流程组织审批与验收登记。"
        return title, desc

    first = re.split(r"[。！？!?\n；;，,]+", core)[0].strip()
    title = re.sub(r"^(?:申请|反馈|反映|报告|说明|情况是|问题是|标题[:：]?|主题[:：]?)", "", first).strip() or first
    title = title[:32]
    desc = f"业务办理诉求：{core}。请{get_department_name(dept)}协助受理跟进。"
    return title, desc


def normalize_ticket_draft(
    raw_draft: Dict[str, Any],
    draft_index: int = 1,
    default_department: str = "IT",
) -> Dict[str, Any]:
    """Normalizes any raw ticket draft dictionary against canonical departments.py metadata & SLA."""
    raw_dept = str(raw_draft.get("department") or default_department or "IT").strip()
    raw_type = str(raw_draft.get("ticket_type") or "").strip()
    raw_prio = str(raw_draft.get("priority") or "P3").strip()
    raw_req = raw_draft.get("requires_approval")
    req_override = bool(raw_req) if isinstance(raw_req, bool) else None

    p_code, dept_code, t_type, req_app, _, sla = resolve_ticket_creation_fields(
        priority=raw_prio,
        department=raw_dept,
        ticket_type=raw_type or None,
        requires_approval=req_override,
    )
    type_meta = get_ticket_type_meta(t_type)
    dept_name = get_department_name(dept_code)
    draft_id = str(raw_draft.get("draft_id") or f"draft_{draft_index}").strip() or f"draft_{draft_index}"
    title = str(raw_draft.get("title") or "").strip()[:200]
    description = str(raw_draft.get("description") or "").strip()

    result_draft: Dict[str, Any] = {
        "draft_id": draft_id,
        "title": title,
        "description": description,
        "department": dept_code,
        "department_name": dept_name,
        "ticket_type": t_type,
        "ticket_type_label": str(type_meta["label"]),
        "priority": p_code,
        "requires_approval": bool(req_app),
        "response_sla": str(sla["response_sla"]),
        "resolution_sla": str(sla["resolution_sla"]),
        "sla_action": str(sla["action"]),
        "sla": {
            "response_sla": str(sla["response_sla"]),
            "resolution_sla": str(sla["resolution_sla"]),
            "action": str(sla["action"]),
        },
    }
    raw_source_tool = str(raw_draft.get("source_tool") or "").strip()
    if raw_source_tool:
        result_draft["source_tool"] = raw_source_tool
    return result_draft


def build_ticket_draft_confirm_payload(
    drafts: Sequence[Dict[str, Any]],
    thread_id: str = "",
    session_id: str = "",
) -> Dict[str, Any]:
    """Builds the locked WebSocket `ticket_draft_confirm` HITL confirmation payload."""
    normalized_drafts = [
        normalize_ticket_draft(d, draft_index=idx)
        for idx, d in enumerate(drafts, 1)
    ]
    return {
        "type": "ticket_draft_confirm",
        "thread_id": str(thread_id or ""),
        "session_id": str(session_id or ""),
        "drafts": normalized_drafts,
        "editable_fields": list(TICKET_EDITABLE_FIELDS),
        "sla_metadata": {k: dict(v) for k, v in TICKET_SLA_METRICS.items()},
        "department_options": [
            {"code": str(d["code"]), "name": str(d["name"])}
            for d in list_departments_meta()
        ],
        "ticket_type_options": [
            {
                "code": str(t["code"]),
                "label": str(t["label"]),
                "requires_approval": bool(t["requires_approval"]),
            }
            for t in list_ticket_types_meta()
        ],
        "priority_options": list(TICKET_PRIORITY_OPTIONS),
    }


def distill_ticket_drafts_deterministic(
    *,
    query: str,
    messages: Sequence[BaseMessage] = (),
    metadata: Optional[Dict[str, Any]] = None,
    turns: Optional[Sequence[str]] = None,
    is_followup: bool = False,
) -> Dict[str, Any]:
    """Deterministically distills single or compound multi-turn ticket drafts with zero hallucination."""
    _, context_device, context_issue, dropped_entities = _extract_filtered_context_info(
        messages, metadata, query
    )
    active_turns = [t.strip() for t in (turns or [query]) if t and t.strip()]
    effective_query = (query or (active_turns[-1] if active_turns else "")).strip()

    # Combine meaningful non-bare clarification turns when user clarified across turns
    non_bare_turns = [t for t in active_turns if not _is_bare_clause(t)]
    if not non_bare_turns:
        return {
            "drafts": [],
            "is_complete": False,
            "missing_slots": ["title", "description"],
            "clarification_question": _TICKET_CLARIFICATION_QUESTION,
            "extraction_method": "local_fallback",
            "merged_from_history": bool(is_followup),
            "dropped_entities": dropped_entities,
        }

    source_text = effective_query if not _is_bare_clause(effective_query) else "；".join(non_bare_turns)
    clauses = _split_compound_ticket_clauses(source_text)
    if not clauses:
        return {
            "drafts": [],
            "is_complete": False,
            "missing_slots": ["title", "description"],
            "clarification_question": _TICKET_CLARIFICATION_QUESTION,
            "extraction_method": "local_fallback",
            "merged_from_history": bool(is_followup),
            "dropped_entities": dropped_entities,
        }

    drafts: List[Dict[str, Any]] = []
    used_context = False
    for idx, clause in enumerate(clauses, 1):
        dept = _infer_department(clause)
        t_type, req_app = _infer_ticket_type_and_approval(clause, dept)
        prio = _infer_priority(clause)
        is_elliptical_loan = bool(
            t_type == "ASSET_LOAN"
            and _ELLIPTICAL_LOAN_RE.search(clause)
            and _find_explicit_device(clause) is None
        )
        if is_elliptical_loan and not context_device and len(clauses) == 1:
            return {
                "drafts": [],
                "is_complete": False,
                "missing_slots": ["title", "description"],
                "clarification_question": _TICKET_CLARIFICATION_QUESTION,
                "extraction_method": "local_fallback",
                "merged_from_history": bool(is_followup),
                "dropped_entities": dropped_entities,
            }
        if is_elliptical_loan and context_device:
            used_context = True
            if prio == "P3" and context_issue and any(k in context_issue for k in ("坏了", "故障", "报错", "打不开")):
                prio = "P2"

        title, desc = _synthesize_semantic_title_and_desc(
            clause,
            dept,
            t_type,
            context_device if is_elliptical_loan else None,
            context_issue if is_elliptical_loan else None,
        )
        drafts.append(
            normalize_ticket_draft(
                {
                    "draft_id": f"draft_{idx}",
                    "title": title,
                    "description": desc,
                    "department": dept,
                    "ticket_type": t_type,
                    "priority": prio,
                    "requires_approval": req_app,
                },
                draft_index=idx,
            )
        )

    return {
        "drafts": drafts,
        "is_complete": True,
        "missing_slots": [],
        "clarification_question": "",
        "extraction_method": "local_fallback",
        "merged_from_history": bool(is_followup or used_context),
        "dropped_entities": dropped_entities,
    }


async def _invoke_ticket_draft_llm(
    prompt_messages: List[BaseMessage],
    timeout_sec: float,
) -> Optional[str]:
    """Invokes lightweight non-thinking LLM with strict timeout, callbacks=[], and pool cleanup."""
    llm = get_slot_extractor_llm(timeout_sec=timeout_sec, max_tokens=600)
    if llm is None:
        return None
    async_client = getattr(llm, "http_async_client", None)
    try:
        invoke_fn = llm.ainvoke

        async def _call() -> Any:
            if _supports_config_kwarg(invoke_fn):
                return await invoke_fn(
                    prompt_messages,
                    config={"callbacks": [], "tags": ["internal_slot_extractor", "internal_ticket_draft"]},
                )
            return await invoke_fn(prompt_messages)

        resp = await asyncio.wait_for(
            async_retry_with_backoff(_call, semaphore_name="llm"),
            timeout=timeout_sec,
        )
        raw_c = getattr(resp, "content", resp)
        return raw_c if isinstance(raw_c, str) else str(raw_c)
    except Exception as exc:
        logger.debug("[TicketDistiller] LLM call failed, falling back to local_fallback: %s", exc)
        return None
    finally:
        await close_if_not_pooled(async_client)


def _contains_dropped_entity(text: str, dropped_entities: set[str]) -> bool:
    if not text or not dropped_entities:
        return False
    low = text.lower()
    return any(ent.lower() in low for ent in dropped_entities if ent)


async def adistill_ticket_drafts(
    *,
    query: str,
    messages: Sequence[BaseMessage] = (),
    metadata: Optional[Dict[str, Any]] = None,
    turns: Optional[Sequence[str]] = None,
    is_followup: bool = False,
) -> Dict[str, Any]:
    """Distills multi-turn ticket drafts using non-thinking LLM with deterministic local_fallback."""
    det_res = distill_ticket_drafts_deterministic(
        query=query,
        messages=messages,
        metadata=metadata,
        turns=turns,
        is_followup=is_followup,
    )
    if not det_res["is_complete"]:
        return det_res

    if not getattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True):
        return det_res

    recent_turns, context_device, context_issue, dropped_entities = _extract_filtered_context_info(
        messages, metadata, query
    )
    timeout_sec = max(0.05, float(getattr(settings, "SLOT_EXTRACTOR_LLM_TIMEOUT", 2.5)))
    depts_str = "/".join(CANONICAL_DEPARTMENTS.keys())
    types_str = "/".join(TICKET_TYPE_REGISTRY.keys())
    context_lines = [f"近轮参考：{t}" for t in recent_turns]
    if context_device:
        context_lines.append(f"近期提及设备：{context_device}")
    if context_issue:
        context_lines.append(f"近期问题描述：{context_issue}")
    context_lines.append(f"当前用户诉求：{query}")

    sys_prompt = (
        "你是企业工单草稿提炼器。请结合近几轮上下文，将用户诉求提炼为 1 张或多张语义完整的工单草稿"
        "（若包含多个不同事项如借设备+修网络，请拆分为多条；单一诉求保持 1 条）。\n"
        f"今日真实日历锚点：{format_today_calendar_anchor()}。\n"
        "部门与类型对照：\n"
        "- IT: ASSET_LOAN(设备/备用机借用), REPAIR(故障报修/断网/蓝屏/密码重置/软件授权), GENERAL(常规IT支持)\n"
        "- HR: LEAVE_REQUEST(年假/病假/事假等请休假), ATTENDANCE_CORRECTION(考勤补打卡), HR_SERVICE(在职证明/工牌/门禁)\n"
        "- FINANCE: FINANCE_REQUEST(差旅超标/费用/预算特批)\n"
        "- SECURITY: SECURITY_REVIEW(数据导出/高危权限/安全合规审查)\n"
        "- PROCUREMENT: PROCUREMENT_SERVICE(到货验收/资产入库/供应商准入)\n"
        "- CS: CS_SUPPORT(客户投诉/VIP交付延迟/售后升级/赔偿)\n"
        "要求：\n"
        "1. 标题(title)简明完整（4-20字），严禁截断为“借用一台”或照搬无意义口语；\n"
        "2. 描述(description)结构化、自然清晰；\n"
        f"3. department 仅限 {depts_str}；ticket_type 仅限 {types_str}；priority 仅限 P0/P1/P2/P3/P4；\n"
        "4. 严禁引入未在当前上下文出现过的设备型号、岗位名称或虚假参数；\n"
        '5. 仅输出合法 JSON：{"drafts":[{"title":"<标题>","description":"<结构化描述>","department":"<部门代码>","ticket_type":"<工单类型代码>","priority":"<P0-P4>"}]}'
    )
    prompt_msgs = [
        SystemMessage(content=sys_prompt),
        HumanMessage(content="\n".join(context_lines)),
    ]
    raw_llm = await _invoke_ticket_draft_llm(prompt_msgs, timeout_sec=timeout_sec)
    if not raw_llm:
        return det_res

    cleaned = re.sub(
        r"^```(?:json)?\s*|\s*```$",
        "",
        _THINK_RE.sub("", raw_llm).strip(),
        flags=re.I,
    )
    parsed_list: Optional[List[Dict[str, Any]]] = None
    try:
        s_obj, e_obj = cleaned.find("{"), cleaned.rfind("}")
        s_arr, e_arr = cleaned.find("["), cleaned.rfind("]")
        if s_obj != -1 and e_obj > s_obj and (s_arr == -1 or s_obj < s_arr):
            obj = json.loads(cleaned[s_obj : e_obj + 1])
            if isinstance(obj, dict) and isinstance(obj.get("drafts"), list):
                parsed_list = [x for x in obj["drafts"] if isinstance(x, dict)]
        elif s_arr != -1 and e_arr > s_arr:
            arr = json.loads(cleaned[s_arr : e_arr + 1])
            if isinstance(arr, list):
                parsed_list = [x for x in arr if isinstance(x, dict)]
    except (json.JSONDecodeError, ValueError):
        parsed_list = None

    if not parsed_list:
        return det_res

    # Preserve compound split count when deterministic splitter already detected >=2 distinct requests
    if len(det_res["drafts"]) > 1 and len(parsed_list) < len(det_res["drafts"]):
        return det_res

    validated_drafts: List[Dict[str, Any]] = []
    combined_ctx_low = "\n".join([*recent_turns, query]).lower()
    has_any_dept_cue = any(
        kw in combined_ctx_low
        for cues in _TICKET_DEPT_CUES.values()
        for kw, _ in cues
    )
    has_any_loan_cue = any(k in combined_ctx_low for k in _LOAN_CUES) or bool(
        re.search(r"借\s*(?:显示器|电脑|笔记本|备用机|设备|一台)", combined_ctx_low)
    )
    det_drafts = list(det_res["drafts"])

    for idx, item in enumerate(parsed_list, 1):
        title = str(item.get("title") or "").strip()
        desc = str(item.get("description") or "").strip()
        if (
            len(title) < 2
            or len(desc) < 4
            or title in ("客服支持工单", "工单", "问题", "报修", "借用一台")
            or _contains_dropped_entity(f"{title}\n{desc}", dropped_entities)
        ):
            return det_res

        merged_item = dict(item)
        if idx - 1 < len(det_drafts) and len(parsed_list) == len(det_drafts):
            det_d = det_drafts[idx - 1]
            if has_any_dept_cue or det_d["department"] != "IT":
                merged_item["department"] = det_d["department"]
            if det_d["ticket_type"] != "GENERAL":
                merged_item["ticket_type"] = det_d["ticket_type"]
                merged_item["requires_approval"] = det_d["requires_approval"]
            if det_d["priority"] != "P3":
                merged_item["priority"] = det_d["priority"]
        elif str(merged_item.get("ticket_type") or "").strip().upper() == "ASSET_LOAN" and not has_any_loan_cue:
            merged_item.pop("ticket_type", None)

        validated_drafts.append(normalize_ticket_draft(merged_item, draft_index=idx))

    if not validated_drafts:
        return det_res

    return {
        "drafts": validated_drafts,
        "is_complete": True,
        "missing_slots": [],
        "clarification_question": "",
        "extraction_method": "hybrid_llm",
        "merged_from_history": det_res["merged_from_history"],
        "dropped_entities": dropped_entities,
    }


async def acreate_ticket(
    title: str,
    description: str,
    priority: str = "P3",
    department: str = "IT",
    ticket_type: str = "GENERAL",
    requires_approval: Optional[bool] = None,
    applicant_username: Optional[str] = None,
    applicant_name: Optional[str] = None,
    applicant_department: Optional[str] = None,
) -> Dict[str, Any]:
    """Asynchronously creates a new service ticket via Unified OA Adapter."""
    adapter = get_oa_adapter()
    return await adapter.acreate_ticket(
        title=title,
        description=description,
        priority=priority,
        department=department,
        ticket_type=ticket_type,
        requires_approval=requires_approval,
        applicant_username=applicant_username,
        applicant_name=applicant_name,
        applicant_department=applicant_department,
    )


@register_tool(
    name="create_ticket",
    description="提交企业服务与协同工单（支持 IT 运维报修/设备借用、行政人事、采购验收、财务特批、安全合规、客户售后六大部门），并返回工单编号、流转状态及 SLA 服务响应承诺",
    parameters={
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "工单简短标题 (例如: 核心网络瘫痪, 备用机借用申请)"},
            "description": {"type": "string", "description": "工单详细故障、借用或业务需求描述"},
            "priority": {"type": "string", "description": "故障等级 (P0 灾难, P1 紧急, P2 重要, P3 一般, P4 咨询), 默认为 P3"},
            "department": {"type": "string", "description": "受理部门 (IT/HR/PROCUREMENT/FINANCE/SECURITY/CS), 默认为 IT"},
            "ticket_type": {"type": "string", "description": "工单类型 (ASSET_LOAN/REPAIR/HR_SERVICE/FINANCE_REQUEST/SECURITY_REVIEW/CS_SUPPORT/PROCUREMENT_SERVICE/GENERAL)"},
            "requires_approval": {"type": "boolean", "description": "是否需部门主管审批流转"},
            "applicant_username": {"type": "string", "description": "申请人账号"},
            "applicant_name": {"type": "string", "description": "申请人姓名"},
            "applicant_department": {"type": "string", "description": "申请人所属部门"},
        },
        "required": ["title", "description"]
    },
    async_func=acreate_ticket,
    risk_level="write",
    required_roles=(),
    domain="it",
    examples=(
        "帮我创建一个IT报修工单，3楼西区空调漏水滴到工位，优先级P2",
        "提交工单报修办公室会议室投影仪无法连接HDMI信号",
        "工位网络老是断线，帮我提个报修单让IT来看看",
        "建工单，打印机卡纸，302办公区，P3",
        "帮我建个工单，茶水间饮水机漏电，优先级P1",
    ),
)
def create_ticket(
    title: str,
    description: str,
    priority: str = "P3",
    department: str = "IT",
    ticket_type: str = "GENERAL",
    requires_approval: Optional[bool] = None,
    applicant_username: Optional[str] = None,
    applicant_name: Optional[str] = None,
    applicant_department: Optional[str] = None,
) -> Dict[str, Any]:
    """Creates a new service ticket via Unified OA Adapter."""
    adapter = get_oa_adapter()
    return adapter.create_ticket(
        title=title,
        description=description,
        priority=priority,
        department=department,
        ticket_type=ticket_type,
        requires_approval=requires_approval,
        applicant_username=applicant_username,
        applicant_name=applicant_name,
        applicant_department=applicant_department,
    )

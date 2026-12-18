"""Multi-turn clarification escape, cancel-and-pivot parsing, 16-tool cross-intent routing,
slot relevance gating, loop-cap protection, and low-latency non-thinking LLM binary arbitration.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from backend.core.config import settings
from backend.core.http_pool import close_if_not_pooled
from backend.core.llm import get_slot_extractor_llm
from backend.core.resilience import async_retry_with_backoff
from backend.tools.domain_extractors import (
    DOMAIN_CLARIFICATION_MARKERS,
    DOMAIN_CROSS_SWITCH,
    DOMAIN_TOOLS,
    extract_domain_tool_slots,
    should_preserve_clarification_for_tool,
)

logger = logging.getLogger(__name__)

_CLARIFICATION_MARKERS: Dict[str, Tuple[str, ...]] = {
    **{
        "create_purchase": (
            "为确保采购申请准确提交并核对审批额度，请补充以下信息：",
            "为确保采购审批单准确提交，请补充以下信息：",
        ),
        "approval": (
            "为确保采购申请准确提交并核对审批额度，请补充以下信息：",
            "为确保采购审批单准确提交，请补充以下信息：",
        ),
        "send_email": (
            "为确保邮件准确发送，请补充以下信息：",
            "企业通讯录中存在多位名为",
            "未在企业通讯录中查询到名为",
        ),
        "create_ticket": ("为确保工单准确派发与处理，请补充以下信息：",),
        "query_employee": ("为准确查询员工档案信息，请补充以下信息：",),
        "query_inventory": ("为准确查询设备与物料库存，请补充以下信息：",),
        "search_knowledge_base": ("为准确检索企业规章制度，请补充以下信息：",),
        "grant_system_permission": ("为确保系统权限申请准确提交并进入审批流程，请补充以下信息：",),
        "submit_reimbursement": ("为确保报销申请准确提交并进入财务审批，请补充以下信息：",),
    },
    **DOMAIN_CLARIFICATION_MARKERS,
}

SLOT_CLARIFICATION_MARKERS: Tuple[str, ...] = tuple(
    dict.fromkeys(marker for markers in _CLARIFICATION_MARKERS.values() for marker in markers)
)

_CANCEL_WORDS = {
    "取消", "算了", "不用了", "先不办了", "先不买了", "不买了", "不申请了",
    "无需申请", "不用申请了", "不需要申请了", "先不申请了", "暂不申请",
    "不发了", "不提了", "不请了", "不报销了", "不补了", "不要了", "不需要了",
    "不办了", "先算了", "放弃", "放弃申请", "取消申请", "退出", "cancel",
}

_SWITCH_KWS = (
    "怎么报销", "报销标准", "住宿标准", "差旅标准", "年假有几天", "年假几天",
    "年假规定", "年假制度", "年假怎么算", "请假规定", "请假制度", "请假怎么算",
    "借用期限", "规章制度", "管理规定", "你是谁", "你好", "您好", "谢谢", "再见",
    "介绍一下", "自我介绍", "你能做什么", "帮我翻译", "写一段代码",
    "会分配吗", "会配发吗", "会配备吗", "配发吗", "分配吗", "配备吗",
    "给不给配", "配不配", "发不发", "有配吗", "算不算", "扣不扣",
    "报不报", "给报吗", "能报吗", "要审批吗", "需要审批吗", "给假吗", "算旷工吗", "用交押金吗",
)

_CROSS_SWITCH: Dict[str, Tuple[str, ...]] = {
    **{
        "create_purchase": ("发邮件", "发封邮件", "创建工单", "提个工单", "查库存", "查员工", "申请权限", "提交报销", "请假", "补卡", "申请退款"),
        "approval": ("发邮件", "发封邮件", "创建工单", "提个工单", "查库存", "查员工", "申请权限", "提交报销", "请假", "补卡", "申请退款"),
        "send_email": ("申请采购", "发起审批", "创建工单", "提个工单", "查库存", "申请权限", "提交报销", "请假", "补卡"),
        "create_ticket": ("申请采购", "发起审批", "发邮件", "发封邮件", "提交报销", "请假", "补卡"),
        "query_employee": ("申请采购", "发起审批", "发邮件", "创建工单", "请假", "补卡"),
        "query_inventory": ("申请采购", "发起审批", "发邮件", "创建工单", "请假", "补卡"),
        "grant_system_permission": ("申请采购", "发起审批", "发邮件", "创建工单", "查库存", "提交报销", "请假", "补卡"),
        "submit_reimbursement": ("申请采购", "发起审批", "发邮件", "创建工单", "查库存", "申请权限", "请假", "补卡"),
    },
    **DOMAIN_CROSS_SWITCH,
}

_ACK_TAIL_WORDS = frozenset({
    "谢谢", "谢谢你", "多谢", "多谢了", "感谢", "好的", "好", "嗯", "收到",
    "明白", "行", "再见", "拜拜", "bye", "没事", "没事了", "ok", "okay", "thanks", "thankyou",
})

_CANCEL_POLICY_GUARD_RE = re.compile(
    r"(?:怎么|如何|能否|可否|可以|允许|需要什么|什么流程|规定|制度|条件).*?(?:取消|放弃|不申请)"
)

_LEADING_CANCEL_RE = re.compile(
    r"^(?:好吧|嗯|行吧|那就|那|就|我)?\s*(?:先|暂时|暂)?(?:都)?"
    r"(?:算了|不用了|不要了|不需要了|不买了|不买.{0,6}了|不办了|不申请了|先不申请了"
    r"|无需申请|不用申请了?|不需要申请了?|暂不申请|不发了|不提了|不请了|不报销了|不补了"
    r"|取消申请|取消|放弃申请|放弃|退出|cancel)"
    r"(?:吧|了|啊|呀|哈|谢谢|多谢|感谢|好的)*"
    r"(?=[，,、；;！!。\s]|$|不(?:买|办|申请|用|发|提|请|报销|补)|取消|放弃|无需)"
    r"[，,、；;！!。\s]*",
    re.IGNORECASE,
)

_BARE_CANCEL_TAIL_RE = re.compile(
    r"^(?:好吧|嗯|行吧|那就|那|就|我)?\s*(?:先|暂时|暂)?"
    r"(?:算了|不用|不要|不需要|不买|不办|不申请|无需申请|不用申请|不需要申请|暂不申请|不发|不提|不请|不报销|不补|取消|放弃|退出|cancel)"
    r"(?:吧|了|啊|呀|谢谢|多谢|感谢|好的)*[。！？!?\s]*$",
    re.IGNORECASE,
)

_TRAILING_CANCEL_RE = re.compile(
    r"(?:[，,、；;\s]+(?:那个|这个|前面那个|之前的)?(?:申请|采购|流程)?(?:也|就|那|都)?(?:先|暂)?"
    r"(?:无需申请|不用申请了?|不需要申请了?|不申请了?|不买了?|不买.{0,6}了|不办了?|不用了?|算了|取消申请|放弃申请|暂不申请)"
    r"(?:吧|了|啊|呀)*)+[。！？!?\s]*$",
    re.IGNORECASE,
)

_COLLOQUIAL_POLICY_INQUIRY_RE = re.compile(
    r"(?:会|能|可以|要|需要|给|有)?(?:分配|配发|配备|配|发|报销|审批|算|扣|给假|批假|押金)(?:吗|呢|么)"
    r"|(?:给不给|配不配|发不发|算不算|扣不扣|报不报|给不给报|批不批|要不?要审批|能不?能报|有没?有配)"
)

_CHITCHAT_EXACT = frozenset({
    "你好", "您好", "hi", "hello", "hey", "早上好", "中午好", "下午好", "晚上好",
    "在吗", "在不在", "哈喽", "嗨", "早安", "晚安", "谢谢", "感谢", "多谢", "好的",
    "收到", "明白", "ok", "okay", "thanks", "再见", "拜拜", "bye", "嗯",
    "你是谁", "介绍一下你自己", "介绍一下自己", "自我介绍", "你能做什么", "你的名字", "功能介绍",
})

_FREE_TEXT_SLOT_TOOLS = frozenset({
    "send_email",
    "create_ticket",
    "search_knowledge_base",
    "apply_hr_workflow",
    "submit_procurement_service",
    "submit_security_compliance",
    "grant_system_permission",
    "submit_reimbursement",
    "apply_attendance_correction",
    "apply_finance_special_request",
})

_TOOL_LABEL_GUARDS: Dict[str, Tuple[str, ...]] = {
    "send_email": ("主题", "标题", "题目", "内容", "正文", "邮件内容", "收件人", "@", "{{EMAIL_"),
    "create_ticket": ("标题", "主题", "描述", "内容", "故障详情", "说明"),
    "search_knowledge_base": ("关键词", "检索主题", "查询内容"),
    "apply_hr_workflow": ("详细说明", "申请说明", "事由", "详情"),
    "submit_procurement_service": ("详细事项", "详情", "供应商", "po-", "合同"),
    "submit_security_compliance": ("目标系统", "目标资产", "详情", "说明"),
    "grant_system_permission": ("目标系统", "权限等级", "事由", "原因", "理由", "用途"),
    "submit_reimbursement": ("报销类别", "类别", "金额", "事由", "原因", "理由", "发票号", "票号"),
}

_SPECIAL_LABEL_TOKENS = frozenset({"@", "{{EMAIL_", "po-"})

_TOOL_LABEL_REGEXES: Dict[str, re.Pattern[str]] = {
    tool: re.compile(
        r"(?:"
        + "|".join(re.escape(lbl) for lbl in labels if lbl not in _SPECIAL_LABEL_TOKENS)
        + r")\s*(?:[:：=]|是|为)"
    )
    for tool, labels in _TOOL_LABEL_GUARDS.items()
    if any(lbl not in _SPECIAL_LABEL_TOKENS for lbl in labels)
}

_ALL_16_TOOL_ESCAPE_RULES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("apply_attendance_correction", ("补卡", "补打卡", "考勤补卡", "考勤修正", "忘打卡", "忘记打卡", "漏打卡")),
    ("apply_customer_refund", ("申请退款", "办理退款", "客户退款", "客户赔付", "客户赔偿", "退款补偿", "赔付客户", "赔偿客户", "客户要求退款", "代金券赔偿")),
    ("apply_finance_special_request", ("商务招待", "客户招待", "招待事前", "超标住宿", "住宿超标", "酒店超标", "超标准住宿", "超期报销", "逾期报销", "住宿特批", "财务特批")),
    ("apply_hr_workflow", ("年假折薪", "未休年假折", "折算工资", "300%折薪", "绩效改进", "晋升答辩", "职级晋升", "晋升申报", "申请晋升", "申报晋升", "体检预约", "员工体检", "家属体检", "团建费", "团建经费", "团建划拨", "福利申请")),
    ("apply_leave", ("请假", "休假", "请年假", "请病假", "请事假", "请婚假", "请产假", "请陪产假", "请育儿假", "请调休")),
    ("create_purchase", ("申请采购", "帮我采购", "我要采购", "我想采购", "需要采购", "申购", "下单采购", "提交采购", "发起采购", "帮我买", "我要买", "我想买", "申请购买", "帮我购买", "我要购买", "发起审批", "提交审批", "申请大额", "大额采购", "审批单")),
    ("create_ticket", ("创建工单", "新建工单", "提工单", "提个工单", "提一个工单", "开个工单", "建个工单", "拉个工单", "拉个单子", "报修", "报障", "重置密码", "密码重置", "绑定mfa", "mfa绑定", "安装商业软件", "正版软件", "在职证明", "收入证明", "离职证明", "工牌补办", "门禁开通", "人事工单", "行政工单", "售后升级")),
    ("grant_system_permission", ("申请权限", "开通权限", "授予权限", "授权权限", "申请系统权限", "开通系统权限", "申请访问权限", "开通访问权限", "申请vpn", "开通vpn", "申请ztna", "开通ztna", "gitlab权限", "aws权限", "堡垒机权限")),
    ("query_employee", ("查员工", "查询员工", "查一下员工", "查同事", "找同事", "联系方式是多少", "邮箱是多少", "电话是多少", "工号是多少")),
    ("query_inventory", ("查库存", "查询库存", "查一下库存", "看看库存", "库存余量", "仓库余量", "还有多少库存", "有没有现货")),
    ("request_it_asset", ("借用", "租借", "外借", "续借", "归还设备", "退还设备", "还设备", "借一台", "借个", "借电脑", "借笔记本", "借显示器", "借备用机", "借测试机", "入职配发设备", "配发设备", "设备配发", "到期换新", "设备换新", "电脑换新")),
    ("search_knowledge_base", ("检索知识库", "搜索知识库", "查知识库", "搜制度库")),
    ("send_email", ("发邮件", "发封邮件", "发个邮件", "发一封邮件", "发送邮件", "写封邮件", "邮件通知")),
    ("submit_procurement_service", ("供应商准入", "新供应商入库", "非标合同", "合同审查", "合同法务", "到货验收", "开箱验收", "采购验收", "资产入库", "固定资产入库", "三方对账", "三单匹配", "采购划款", "采购付款", "紧急采购补签", "24小时补签", "廉洁举报", "采购举报", "围标", "串标")),
    ("submit_reimbursement", ("提交报销", "申请报销", "帮我报销", "我要报销", "我想报销", "办理报销", "登记报销", "报销差旅", "报销费用", "费用报销", "差旅报销", "交通报销", "住宿报销", "餐饮报销")),
    ("submit_security_compliance", ("外部ai", "公有云ai", "外部大模型", "脱敏评估", "开源协议审查", "开源商用", "gpl审查", "agpl", "密钥泄露", "key泄露", "token泄露", "绝密数据导出", "机密数据导出", "导出绝密", "安全事件报备", "安全漏洞报备", "安全审查", "安全报备")),
)


def _same_tool(a: Optional[str], b: Optional[str]) -> bool:
    return bool(a) and (a == b or {a, b} == {"create_purchase", "approval"})


def _id_clar_tool(txt: str) -> Optional[str]:
    return next((t for t, ms in _CLARIFICATION_MARKERS.items() if txt and any(m in txt for m in ms)), None)


def _has_explicit_field_label_for_tool(pending_tool: str, active_query: str) -> bool:
    q = (active_query or "").strip()
    if not q:
        return False
    if pending_tool == "send_email" and ("@" in q or "{{EMAIL_" in q):
        return True
    labels = _TOOL_LABEL_GUARDS.get(pending_tool, ())
    if not labels:
        return False
    if (pat := _TOOL_LABEL_REGEXES.get(pending_tool)) is not None and pat.search(q):
        return True
    q_low = q.lower()
    return any(tok in q_low for tok in labels if tok in _SPECIAL_LABEL_TOKENS)


def classify_cancel_intent(query: str) -> Dict[str, str]:
    """Classifies pure cancellation vs cancel-and-pivot clauses and extracts clean pivot_query."""
    raw = (query or "").strip()
    if not raw:
        return {"kind": "none", "pivot_query": ""}
    if _CANCEL_POLICY_GUARD_RE.search(raw) and not _LEADING_CANCEL_RE.match(raw):
        return {"kind": "none", "pivot_query": ""}
    if _BARE_CANCEL_TAIL_RE.match(raw):
        return {"kind": "pure_cancel", "pivot_query": ""}

    matched_cancel = False
    cur = raw
    for _ in range(4):
        m = _LEADING_CANCEL_RE.match(cur)
        if not m:
            break
        matched_cancel = True
        cur = cur[m.end():].strip(" ，,、；;！!。\t\n")
        if not cur:
            break

    if cur:
        tm = _TRAILING_CANCEL_RE.search(cur)
        if tm:
            matched_cancel = True
            cur = cur[:tm.start()].strip(" ，,、；;！!。\t\n")

    if not matched_cancel:
        return {"kind": "none", "pivot_query": ""}

    clean_rem = re.sub(r"[\s,，。！？!?.~～、；;]+", "", cur).lower()
    if not clean_rem or len(clean_rem) < 2 or clean_rem in _ACK_TAIL_WORDS or _BARE_CANCEL_TAIL_RE.match(cur):
        return {"kind": "pure_cancel", "pivot_query": ""}
    return {"kind": "cancel_and_pivot", "pivot_query": cur}


def detect_cross_tool_intent(active_query: str, pending_tool: str) -> Optional[str]:
    """Detects whether active_query explicitly invokes a different tool among all 16 tools."""
    if not active_query or _has_explicit_field_label_for_tool(pending_tool, active_query):
        return None
    q_low = active_query.strip().lower()
    qc = re.sub(r"[\s,，。！？!?.~～]+", "", q_low)
    if not qc:
        return None
    for target_tool, cues in _ALL_16_TOOL_ESCAPE_RULES:
        if _same_tool(target_tool, pending_tool):
            continue
        if target_tool == "submit_reimbursement" and any(x in q_low for x in ("特批", "超标", "超期", "逾期")):
            continue
        if any(cue in q_low or cue in qc for cue in cues):
            return target_tool
    if (
        not _same_tool("apply_leave", pending_tool)
        and not any(x in q_low for x in ("折薪", "折算", "未休年假"))
        and re.search(r"(?:请|休)\s*(?:\d+|[一二两三四五六七八九十半]+)?\s*(?:天)?(?:年假|病假|事假|婚假|产假|陪产假|育儿假|调休|假)", q_low)
    ):
        return "apply_leave"
    if not _same_tool("query_inventory", pending_tool) and "库存" in q_low and any(v in q_low for v in ("查", "看", "余量", "多少", "还有", "有没有")):
        return "query_inventory"
    if not _same_tool("query_employee", pending_tool) and re.search(r"查(?:询|一下|下)?.*?(?:员工|同事|邮箱|电话|工号|部门|联系方式)", q_low):
        return "query_employee"
    if (
        not _same_tool("request_it_asset", pending_tool)
        and not any(s in q_low for s in ("采购", "购买", "申购", "买", "库存"))
        and re.search(r"(?:借|归还|退还|续借|配发|换新).*(?:电脑|笔记本|显示器|备用机|测试机|设备|macbook|thinkpad|ipad)", q_low)
    ):
        return "request_it_asset"
    for kw in _CROSS_SWITCH.get(pending_tool, ()):
        if kw in qc:
            return "cross_switch"
    return None


def _is_builtin_chitchat_or_policy(pending_tool: str, active_query: str) -> bool:
    q = (active_query or "").strip()
    q_low = q.lower()
    qc = re.sub(r"[\s,，。！？!?.~～]+", "", q_low)
    if not qc:
        return False
    is_chitchat = qc in _CHITCHAT_EXACT or any(
        w in qc for w in ("你是谁", "介绍一下自己", "介绍一下你自己", "自我介绍", "你能做什么", "帮我翻译", "写一段代码")
    )
    is_policy = any(k in qc for k in _SWITCH_KWS) or bool(_COLLOQUIAL_POLICY_INQUIRY_RE.search(q_low))
    if not is_chitchat and not is_policy:
        return False
    if should_preserve_clarification_for_tool(pending_tool, q):
        return False
    if pending_tool in ("create_purchase", "approval"):
        from backend.tools.slot_extractor import parse_purchase_amount
        if parse_purchase_amount(q) is not None:
            return False
    if pending_tool == "send_email" and ("@" in q or "{{EMAIL_" in q):
        return False
    return True


def count_consecutive_clarifications(
    messages: Sequence[BaseMessage],
    pending_tool: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> int:
    """Counts consecutive clarification prompts for pending_tool across history and metadata."""
    meta = metadata or {}
    meta_attempts = 0
    raw_attempts = meta.get("slot_clarification_attempts")
    if isinstance(raw_attempts, (int, float)) and not isinstance(raw_attempts, bool):
        meta_attempts = max(0, int(raw_attempts))

    prior = list(messages[:-1]) if messages else []
    msg_count = 0
    idx = len(prior) - 1
    while idx >= 0:
        saw_matching_ai = False
        while idx >= 0 and isinstance(prior[idx], AIMessage):
            txt = str(getattr(prior[idx], "content", "") or "")
            if _same_tool(_id_clar_tool(txt), pending_tool):
                saw_matching_ai = True
                idx -= 1
            else:
                break
        if not saw_matching_ai:
            break
        msg_count += 1
        saw_human = False
        while idx >= 0 and isinstance(prior[idx], HumanMessage):
            saw_human = True
            idx -= 1
        if not saw_human:
            break
    return max(msg_count, meta_attempts)


def inspect_pending_clarification_sync(
    messages: Sequence[BaseMessage],
    metadata: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Extracts raw pending_tool, pending_slots, prior_user_turns, and clarification_count."""
    meta = metadata or {}
    prior = list(messages[:-1]) if messages else []
    pending_tool: Optional[str] = None
    pending_slots: Dict[str, Any] = {}
    idx = -1
    for i in range(len(prior) - 1, -1, -1):
        if isinstance(prior[i], AIMessage):
            idx = i
            pending_tool = _id_clar_tool(str(getattr(prior[i], "content", "")))
            break
        if isinstance(prior[i], HumanMessage):
            break
    mt = str(meta.get("pending_slot_tool") or "").strip()
    if mt and (pending_tool is None or _same_tool(mt, pending_tool)):
        pending_tool = mt
        if isinstance(meta.get("pending_slots"), dict):
            pending_slots = dict(meta["pending_slots"])
    if not pending_tool:
        return None

    prior_turns: List[str] = []
    scan_idx = idx
    while scan_idx >= 0:
        msg = prior[scan_idx]
        if isinstance(msg, AIMessage) and _same_tool(_id_clar_tool(str(getattr(msg, "content", ""))), pending_tool):
            scan_idx -= 1
        elif isinstance(msg, HumanMessage) and (txt := str(getattr(msg, "content", "")).strip()):
            if not prior_turns or prior_turns[-1] != txt:
                prior_turns.append(txt)
            scan_idx -= 1
            if not (
                scan_idx >= 0
                and isinstance(prior[scan_idx], AIMessage)
                and _same_tool(_id_clar_tool(str(getattr(prior[scan_idx], "content", ""))), pending_tool)
            ):
                break
        else:
            break

    clar_count = max(1, count_consecutive_clarifications(messages, pending_tool, meta))
    return {
        "pending_tool": pending_tool,
        "pending_slots": pending_slots,
        "prior_user_turns": prior_turns[::-1],
        "clarification_count": clar_count,
    }


def _looks_like_question(text: str) -> bool:
    t = (text or "").strip().lower()
    if not t:
        return False
    if t.endswith(("?", "？", "吗", "呢", "么")):
        return True
    return any(q in t for q in ("怎么", "如何", "什么", "哪些", "为什么", "多少", "几天", "谁能", "谁来", "规定", "制度"))


def evaluate_slot_relevance(
    pending_tool: str,
    active_query: str,
    prior_turns: Sequence[str],
    metadata: Optional[Dict[str, Any]] = None,
    clar_count: int = 1,
) -> str:
    """Checks if active_query supplies concrete missing slots vs ambiguous free text vs no slot evidence."""
    q = (active_query or "").strip()
    if not q:
        return "no_slot_evidence"
    meta = dict(metadata or {})

    from backend.tools.slot_extractor import (
        _extract_email_slots,
        _extract_employee_slots,
        _extract_inventory_slots,
        _extract_permission_slots,
        _extract_purchase_slots,
        _extract_reimbursement_slots,
        _is_valid_item,
        extract_purchase_quantity_and_prices,
    )

    if pending_tool in ("create_purchase", "approval"):
        pa = extract_purchase_quantity_and_prices(q, allow_bare_price=True)
        if pa.get("unit_price") is not None or pa.get("total_price") is not None:
            return "concrete_slot_match"
        det_before = _extract_purchase_slots(prior_turns, meta)
        det_after = _extract_purchase_slots([*prior_turns, q], meta)
        if not det_before.get("item_name") and (det_after.get("item_name") or (_is_valid_item(q) and not _looks_like_question(q))):
            return "concrete_slot_match"
        if pa.get("quantity") is not None and clar_count < 2:
            return "concrete_slot_match"
        return "no_slot_evidence"

    if pending_tool == "apply_leave":
        if should_preserve_clarification_for_tool("apply_leave", q):
            return "concrete_slot_match"
        return "no_slot_evidence"

    if pending_tool == "send_email":
        if _has_explicit_field_label_for_tool("send_email", q):
            return "concrete_slot_match"
        det_before = _extract_email_slots(prior_turns, is_followup=False)
        det_after = _extract_email_slots([*prior_turns, q], is_followup=True)
        if not det_before.get("to_email") and not det_before.get("_recipient_name") and (det_after.get("to_email") or det_after.get("_recipient_name")):
            return "concrete_slot_match"
        if (det_before.get("to_email") or det_before.get("_recipient_name")) and len(q) >= 3 and not _looks_like_question(q):
            return "ambiguous_text"
        return "no_slot_evidence"

    if pending_tool == "query_employee":
        det_before = _extract_employee_slots(prior_turns, is_followup=False)
        det_after = _extract_employee_slots([*prior_turns, q], is_followup=True)
        if not det_before.get("name") and det_after.get("name") and not _looks_like_question(q):
            return "concrete_slot_match"
        return "no_slot_evidence"

    if pending_tool == "query_inventory":
        det_before = _extract_inventory_slots(prior_turns, is_followup=False)
        det_after = _extract_inventory_slots([*prior_turns, q], is_followup=True)
        if not det_before.get("item_name") and det_after.get("item_name") and not _looks_like_question(q):
            return "concrete_slot_match"
        return "no_slot_evidence"

    if pending_tool == "grant_system_permission":
        if _has_explicit_field_label_for_tool(pending_tool, q):
            return "concrete_slot_match"
        det_before = _extract_permission_slots(prior_turns, is_followup=False)
        det_after = _extract_permission_slots([*prior_turns, q], is_followup=False)
        if any(det_after.get(k) and not det_before.get(k) for k in ("system_name", "permission_level", "duration_days")):
            return "concrete_slot_match"
        return "ambiguous_text" if (len(q) >= 3 and not _looks_like_question(q)) else "no_slot_evidence"

    if pending_tool == "submit_reimbursement":
        if _has_explicit_field_label_for_tool(pending_tool, q):
            return "concrete_slot_match"
        pa = extract_purchase_quantity_and_prices(q, allow_bare_price=True)
        if pa.get("total_price") is not None:
            return "concrete_slot_match"
        det_before = _extract_reimbursement_slots(prior_turns, is_followup=False)
        det_after = _extract_reimbursement_slots([*prior_turns, q], is_followup=False)
        if any(det_after.get(k) and not det_before.get(k) for k in ("category", "amount", "expense_date", "receipt_no")):
            return "concrete_slot_match"
        return "ambiguous_text" if (len(q) >= 3 and not _looks_like_question(q)) else "no_slot_evidence"

    if pending_tool in ("create_ticket", "search_knowledge_base"):
        if _has_explicit_field_label_for_tool(pending_tool, q):
            return "concrete_slot_match"
        return "ambiguous_text" if (len(q) >= 3 and not _looks_like_question(q)) else "no_slot_evidence"

    if pending_tool in DOMAIN_TOOLS:
        if _has_explicit_field_label_for_tool(pending_tool, q):
            return "concrete_slot_match"
        det_before = extract_domain_tool_slots(pending_tool, prior_turns, meta, is_followup=False)
        det_after = extract_domain_tool_slots(pending_tool, [*prior_turns, q], meta, is_followup=False)
        structured_keys: Dict[str, Tuple[str, ...]] = {
            "apply_attendance_correction": ("correction_date", "clock_type", "monthly_count"),
            "apply_hr_workflow": ("workflow_type", "target_period"),
            "request_it_asset": ("operation", "asset_name", "duration_days", "role_category"),
            "apply_finance_special_request": ("request_type", "amount", "city_tier", "client_count", "host_count", "overdue_days"),
            "submit_procurement_service": ("service_type", "po_number", "supplier_name", "amount"),
            "submit_security_compliance": ("compliance_type", "target_asset", "classification_level"),
            "apply_customer_refund": ("customer_name", "amount", "order_no"),
        }
        for key in structured_keys.get(pending_tool, ()):
            if det_after.get(key) and not det_before.get(key):
                return "concrete_slot_match"
        if pending_tool in ("apply_finance_special_request", "apply_customer_refund", "submit_procurement_service"):
            pa = extract_purchase_quantity_and_prices(q, allow_bare_price=True)
            if pa.get("total_price") is not None:
                return "concrete_slot_match"
        if pending_tool == "apply_customer_refund" and not det_before.get("customer_name"):
            det_fu = extract_domain_tool_slots(pending_tool, [*prior_turns, q], meta, is_followup=True)
            if det_fu.get("customer_name") and not _looks_like_question(q):
                return "concrete_slot_match"
        if pending_tool == "request_it_asset" and not det_before.get("asset_name"):
            det_fu = extract_domain_tool_slots(pending_tool, [*prior_turns, q], meta, is_followup=True)
            if det_fu.get("asset_name") and not _looks_like_question(q):
                return "concrete_slot_match"
        if pending_tool in _FREE_TEXT_SLOT_TOOLS and len(q) >= 3 and not _looks_like_question(q):
            return "ambiguous_text"
        return "no_slot_evidence"

    return "no_slot_evidence"


def _local_arbitration_fallback(
    pending_tool: str,
    active_query: str,
    slot_relevance: str,
    clar_count: int,
) -> Dict[str, Any]:
    if clar_count >= 2 and slot_relevance != "concrete_slot_match":
        return {"decision": "escape", "confidence": 0.95, "reason": "loop_cap_fallback", "method": "local_fallback"}
    if slot_relevance == "concrete_slot_match":
        return {"decision": "continue", "confidence": 0.95, "reason": "concrete_slot_match", "method": "local_fallback"}
    if slot_relevance == "ambiguous_text" and pending_tool in _FREE_TEXT_SLOT_TOOLS and clar_count == 1 and not _looks_like_question(active_query):
        return {"decision": "continue", "confidence": 0.72, "reason": "ambiguous_free_text_first_clar", "method": "local_fallback"}
    return {"decision": "escape", "confidence": 0.85, "reason": "no_slot_evidence_escape", "method": "local_fallback"}


async def arbitrate_clarification_vs_escape(
    *,
    pending_tool: str,
    pending_slots: Dict[str, Any],
    prior_user_turns: Sequence[str],
    active_query: str,
    slot_relevance: str,
    clar_count: int,
) -> Dict[str, Any]:
    """Low-latency non-thinking LLM binary arbitrator (continue vs escape) with deterministic fallback."""
    fallback = _local_arbitration_fallback(pending_tool, active_query, slot_relevance, clar_count)
    if not getattr(settings, "ROUTER_LLM_ENABLED", True) or not getattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True):
        return fallback

    eff_timeout = min(2.5, max(0.05, float(getattr(settings, "SLOT_EXTRACTOR_LLM_TIMEOUT", 2.5))))
    llm = get_slot_extractor_llm(timeout_sec=eff_timeout, max_tokens=120)
    if llm is None:
        return fallback

    sys_prompt = (
        "你是企业助手的多轮槽位仲裁器。助手上一轮正在追问工具缺失参数，请判断用户当前输入是"
        '"continue"（真实补充缺失参数或继续当前业务办理）还是"escape"（取消、拒绝、寒暄闲聊、询问规章制度、或切换其他话题）。'
        '仅输出合法 JSON：{"decision":"continue"|"escape","confidence":0.9,"reason":"简短原因"}。'
    )
    user_ctx = (
        f"挂起工具：{pending_tool}\n"
        f"已收集参数：{json.dumps(pending_slots, ensure_ascii=False)}\n"
        f"前序输入：{list(prior_user_turns)[-2:]}\n"
        f"当前输入：{active_query}"
    )
    msgs = [SystemMessage(content=sys_prompt), HumanMessage(content=user_ctx)]
    async_client = getattr(llm, "http_async_client", None)
    try:
        resp = await asyncio.wait_for(
            async_retry_with_backoff(
                lambda: llm.ainvoke(
                    msgs,
                    config={"callbacks": [], "tags": ["internal_slot_extractor", "internal_router"]},
                ),
                semaphore_name="llm",
            ),
            timeout=eff_timeout,
        )
        raw = getattr(resp, "content", resp)
        raw_str = raw if isinstance(raw, str) else str(raw)
        cleaned = re.sub(r"<think>.*?</think>", "", raw_str, flags=re.S | re.I).strip()
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.I).strip()
        s, e = cleaned.find("{"), cleaned.rfind("}")
        if s == -1 or e <= s:
            return fallback
        parsed = json.loads(cleaned[s : e + 1])
        if not isinstance(parsed, dict):
            return fallback
        decision = str(parsed.get("decision") or "").strip().lower()
        if decision not in ("continue", "escape"):
            return fallback
        try:
            conf = float(parsed.get("confidence", 0.8))
        except (TypeError, ValueError):
            conf = 0.8
        if conf < 0.5:
            return fallback
        return {
            "decision": decision,
            "confidence": max(0.0, min(1.0, conf)),
            "reason": str(parsed.get("reason") or "llm_arbitrated")[:100],
            "method": "llm",
        }
    except Exception:
        return fallback
    finally:
        await close_if_not_pooled(async_client)


def detect_pending_clarification_context(
    messages: Sequence[BaseMessage],
    metadata: Optional[Dict[str, Any]] = None,
    current_query: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Detects active missing-slot clarification context unless escaped, cancelled, or loop-capped."""
    inspected = inspect_pending_clarification_sync(messages, metadata)
    if not inspected:
        return None
    pending_tool = str(inspected["pending_tool"])
    clar_count = int(inspected["clarification_count"])
    active_q = current_query if current_query is not None else (
        str(getattr(messages[-1], "content", "")).strip() if messages else ""
    )
    if not active_q.strip() or active_q.strip().startswith("/"):
        return None
    if clar_count >= 3:
        return None

    cancel_info = classify_cancel_intent(active_q)
    if cancel_info["kind"] != "none":
        return None
    if _is_builtin_chitchat_or_policy(pending_tool, active_q):
        return None
    if detect_cross_tool_intent(active_q, pending_tool) is not None:
        return None

    relevance = evaluate_slot_relevance(
        pending_tool,
        active_q,
        inspected["prior_user_turns"],
        metadata=metadata,
        clar_count=clar_count,
    )
    if clar_count >= 2 and relevance != "concrete_slot_match":
        return None
    return inspected


async def aresolve_clarification_or_escape(
    *,
    messages: Sequence[BaseMessage],
    metadata: Optional[Dict[str, Any]],
    current_query: str,
    detect_tool_fn: Optional[Callable[[str, str], Tuple[bool, Optional[str], bool]]] = None,
    detect_approval_fn: Optional[Callable[[str, str, Optional[float]], Tuple[bool, bool]]] = None,
    detect_purchase_fn: Optional[Callable[[str], bool]] = None,
    is_policy_fn: Optional[Callable[[str], bool]] = None,
    is_chitchat_fn: Optional[Callable[[str], bool]] = None,
    is_general_chat_fn: Optional[Callable[[str], bool]] = None,
    is_symptom_fn: Optional[Callable[[str], bool]] = None,
    parse_amount_fn: Optional[Callable[[str], Optional[float]]] = None,
) -> Dict[str, Any]:
    """Full Tier 1A-bis resolver: cancel/pivot, chitchat/policy, 16-tool escape, slot gate, loop cap, and LLM arbitration."""
    inspected = inspect_pending_clarification_sync(messages, metadata)
    if not inspected:
        return {"status": "none", "effective_query": current_query, "drift_reason": "", "escape_reason": ""}

    pending_tool = str(inspected["pending_tool"])
    pending_slots = dict(inspected["pending_slots"])
    prior_turns = list(inspected["prior_user_turns"])
    clar_count = int(inspected["clarification_count"])

    base_payload: Dict[str, Any] = {
        "pending_tool": pending_tool,
        "pending_slots": pending_slots,
        "prior_user_turns": prior_turns,
        "clarification_count": clar_count,
        "effective_query": current_query,
        "drift_reason": "",
        "escape_reason": "",
    }

    cancel_info = classify_cancel_intent(current_query)
    if cancel_info["kind"] == "pure_cancel":
        return {**base_payload, "status": "pure_cancel", "drift_reason": "slot_clarification_cancelled", "escape_reason": "pure_cancel"}
    if cancel_info["kind"] == "cancel_and_pivot":
        return {
            **base_payload,
            "status": "escape",
            "effective_query": cancel_info["pivot_query"],
            "drift_reason": "slot_clarification_escape",
            "escape_reason": "cancel_and_pivot",
        }

    q = (current_query or "").strip()
    q_low = q.lower()
    if not q or q.startswith("/"):
        return {**base_payload, "status": "escape", "drift_reason": "slot_clarification_escape", "escape_reason": "slash_or_empty"}

    if clar_count >= 3:
        return {**base_payload, "status": "escape", "drift_reason": "slot_clarification_loop_cap", "escape_reason": "loop_cap_hard"}

    if _has_explicit_field_label_for_tool(pending_tool, q):
        return {**base_payload, "status": "resume"}

    parsed_amt = parse_amount_fn(q) if parse_amount_fn else None
    preserves_domain = should_preserve_clarification_for_tool(pending_tool, q)
    has_purchase_amt = pending_tool in ("create_purchase", "approval") and parsed_amt is not None

    is_chat = (
        (bool(is_chitchat_fn(q)) if is_chitchat_fn else False)
        or (bool(is_general_chat_fn(q_low)) if is_general_chat_fn else False)
    )
    if is_chat and not preserves_domain and not has_purchase_amt:
        return {**base_payload, "status": "escape", "drift_reason": "slot_clarification_escape", "escape_reason": "pure_chitchat"}

    is_pol = bool(is_policy_fn(q_low)) if is_policy_fn else False
    if (is_pol or _is_builtin_chitchat_or_policy(pending_tool, q)) and not preserves_domain and not has_purchase_amt:
        return {**base_payload, "status": "escape", "drift_reason": "slot_clarification_escape", "escape_reason": "policy_or_chitchat"}

    if detect_tool_fn is not None:
        matched, det_tool, _ = detect_tool_fn(q_low, q)
        if matched and det_tool and not _same_tool(det_tool, pending_tool):
            return {**base_payload, "status": "escape", "drift_reason": "slot_clarification_escape", "escape_reason": f"cross_tool_{det_tool}"}
    if detect_approval_fn is not None:
        app_matched, _ = detect_approval_fn(q_low, q, parsed_amt)
        if app_matched and not _same_tool("approval", pending_tool):
            return {**base_payload, "status": "escape", "drift_reason": "slot_clarification_escape", "escape_reason": "cross_tool_approval"}
    if detect_purchase_fn is not None and detect_purchase_fn(q_low) and not _same_tool("create_purchase", pending_tool):
        return {**base_payload, "status": "escape", "drift_reason": "slot_clarification_escape", "escape_reason": "cross_tool_create_purchase"}
    if (fallback_cross := detect_cross_tool_intent(q, pending_tool)) is not None:
        return {**base_payload, "status": "escape", "drift_reason": "slot_clarification_escape", "escape_reason": f"cross_tool_{fallback_cross}"}

    if is_symptom_fn is not None and is_symptom_fn(q_low) and pending_tool not in ("create_ticket", "request_it_asset"):
        return {**base_payload, "status": "escape", "drift_reason": "slot_clarification_escape", "escape_reason": "symptom_only_fault"}

    relevance = evaluate_slot_relevance(pending_tool, q, prior_turns, metadata=metadata, clar_count=clar_count)
    if relevance == "concrete_slot_match":
        return {**base_payload, "status": "resume"}
    if clar_count >= 2:
        return {**base_payload, "status": "escape", "drift_reason": "slot_clarification_loop_cap", "escape_reason": "loop_cap_repeat"}

    arb = await arbitrate_clarification_vs_escape(
        pending_tool=pending_tool,
        pending_slots=pending_slots,
        prior_user_turns=prior_turns,
        active_query=q,
        slot_relevance=relevance,
        clar_count=clar_count,
    )
    if arb["decision"] == "continue":
        return {**base_payload, "status": "resume"}
    return {
        **base_payload,
        "status": "escape",
        "drift_reason": "slot_clarification_escape",
        "escape_reason": f"arb_{arb['method']}_{arb['reason']}",
    }


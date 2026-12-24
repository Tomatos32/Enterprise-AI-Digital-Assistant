"""Hybrid Cognitive Intent Router Node for LangGraph State Machine.

Implements a 3-tier multi-turn context-aware routing engine:
  - Tier 0: Explicit state/metadata overrides and structured AIMessage tool_calls
  - Tier 1: Deterministic 0ms guardrails (/slash commands, @data_source directives,
            pure chitchat, unambiguous SOP inquiries, operational actions & compound plans)
  - Tier 2: Lightweight non-thinking LLM contextual classifier consuming up to 6 turns
            of conversation history with strict timeout, callback isolation & safety guards
  - Tier 3: Enhanced multi-turn deterministic contextual fallback engine (offline / timeout)
"""

import asyncio
import json
import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from backend.core.config import settings
from backend.core.http_pool import close_if_not_pooled
from backend.core.llm import get_router_llm
from backend.core.metrics import record_routing_event
from backend.core.resilience import async_retry_with_backoff
from backend.core.telemetry_store import enqueue_hard_case
from backend.graph.routing.semantic_router import (
    DEFAULT_CLARIFY_OPTIONS,
    SemanticDecision,
    aroute_semantic,
    is_clarify_route_message,
)
from backend.graph.state import AgentState
from backend.tools.slot_escape import aresolve_clarification_or_escape, inspect_pending_clarification_sync
from backend.tools.slot_extractor import (
    APPROVAL_THRESHOLD_RMB,
    merge_purchase_amounts_across_turns,
    parse_purchase_amount,
)

logger = logging.getLogger(__name__)

VALID_INTENTS = ("retrieve", "tool", "approval", "agent", "chat")
TIER0_OVERRIDE_INTENTS = (*VALID_INTENTS, "generate")
VALID_SECONDARY_INTENTS = ("", "tool", "approval", "agent")
VALID_TOOL_HINTS = (
    "query_employee",
    "query_inventory",
    "create_ticket",
    "create_purchase",
    "send_email",
    "search_knowledge_base",
    "grant_system_permission",
    "submit_reimbursement",
    "apply_leave",
    "apply_attendance_correction",
    "apply_hr_workflow",
    "request_it_asset",
    "apply_finance_special_request",
    "submit_procurement_service",
    "submit_security_compliance",
    "apply_customer_refund",
)

MAX_CONTEXT_TURNS = 6
MAX_CONTEXT_MESSAGES = MAX_CONTEXT_TURNS * 2

# ---------------------------------------------------------------------------
# Tier 1B Rule Slimming Registry & Protected Path Immunity
# ---------------------------------------------------------------------------

PROTECTED_RULE_NAMES: frozenset[str] = frozenset(
    {
        "input_guard",
        "tier0_override",
        "slash_command",
        "data_source_directive",
        "slot_clarification",
        "approval_threshold_veto",
        "approval_intent",
    }
)

AUDITABLE_TIER1B_RULES: tuple[str, ...] = (
    "pure_chitchat",
    "general_chat_utility",
    "compound_intent",
    "multi_tool_agent",
    "tool_generic_cmd",
    "tool_compound_ticket",
    "tool_apply_leave",
    "tool_attendance_correction",
    "tool_hr_workflow",
    "tool_request_it_asset",
    "tool_finance_special",
    "tool_procurement_service",
    "tool_security_compliance",
    "tool_customer_refund",
    "tool_create_ticket",
    "tool_send_email",
    "tool_query_employee",
    "tool_query_inventory",
    "tool_grant_permission",
    "tool_submit_reimbursement",
    "purchase_without_amount",
    "symptom_only_fault",
    "elliptical_borrow",
    "explicit_policy_inquiry",
)
_AUDITABLE_RULE_SET: frozenset[str] = frozenset(AUDITABLE_TIER1B_RULES)
_WARNED_DISABLED_RULES: set[str] = set()


def parse_disabled_rules(raw_value: Optional[str] = None) -> frozenset[str]:
    """Parse ``ROUTER_RULES_DISABLED`` CSV while strictly shielding protected rules."""
    text = (
        str(getattr(settings, "ROUTER_RULES_DISABLED", "") or "")
        if raw_value is None
        else str(raw_value or "")
    )
    if not text.strip():
        return frozenset()
    active: set[str] = set()
    for part in text.split(","):
        name = part.strip()
        if not name:
            continue
        if name in PROTECTED_RULE_NAMES:
            if name not in _WARNED_DISABLED_RULES:
                _WARNED_DISABLED_RULES.add(name)
                logger.warning(
                    "[RouterNode] Refused to disable protected rule %r in ROUTER_RULES_DISABLED.",
                    name,
                )
            continue
        if name not in _AUDITABLE_RULE_SET:
            if name not in _WARNED_DISABLED_RULES:
                _WARNED_DISABLED_RULES.add(name)
                logger.warning(
                    "[RouterNode] Ignored unknown rule name %r in ROUTER_RULES_DISABLED.",
                    name,
                )
            continue
        active.add(name)
    return frozenset(active)


def _canonical_route_label(intent: Optional[str], tool_hint: Optional[str]) -> Optional[str]:
    clean_intent = str(intent or "").strip()
    if not clean_intent:
        return None
    if clean_intent == "tool" and tool_hint:
        return f"tool:{str(tool_hint).strip()}"
    return clean_intent

# ---------------------------------------------------------------------------
# Lexical & Domain Dictionaries
# ---------------------------------------------------------------------------

GREETING_WORDS = {
    "你好", "您好", "hi", "hello", "hey", "早上好", "中午好", "下午好", "晚上好",
    "在吗", "在不在", "哈喽", "嗨", "您好啊", "你好呀", "早安", "晚安",
    "很高兴见到你", "认识你很高兴", "初次见面", "幸会", "辛苦了", "请多关照",
}

ACK_WORDS = {
    "谢谢", "感谢", "多谢", "好的", "收到", "明白", "行", "可以的",
    "ok", "okay", "thanks", "thankyou", "再见", "拜拜", "bye", "嗯", "好的谢谢",
    "明白了", "了解了", "多谢了", "谢谢你", "感谢解答",
}

IDENTITY_WORDS = {
    "你是谁", "介绍一下你自己", "介绍一下自己", "自我介绍", "你能做什么",
    "帮助", "help", "功能介绍", "你的名字", "你会做什么", "你可以帮我做什么",
}

GENERAL_CHAT_UTILITY_PATTERNS = (
    "翻译成", "翻译一下", "帮我翻译", "英译中", "中译英",
    "润色一下", "帮我润色", "改写这段", "总结下面这段", "帮我总结这段",
    "写一首诗", "讲个笑话", "讲一个笑话", "讲个故事", "陪我聊聊", "聊两句",
    "随便聊", "今天天气", "心情不错", "起个名字",
    "写一个快速排序", "写一段代码", "用python写", "用java写", "用js写",
    "算法题", "leetcode",
)

# Policy / SOP inquiry markers (asking about rules rather than executing actions)
SOP_STRONG_NOUNS = (
    "sop", "图文版", "规章", "制度", "规定", "政策", "手册", "细则", "指南",
    "条款", "规范", "红线", "权限矩阵", "管理办法", "门禁", "合规", "上限", "限额",
)

POLICY_INQUIRY_PHRASES = (
    "怎么审批", "如何审批", "怎么批", "如何批", "怎么审", "谁批", "谁审批", "谁能审批", "由谁审批", "谁可以审批",
    "审批流程", "审批标准", "审批权限", "谁来审批", "需要谁审批", "需要谁签字", "需要谁批", "要谁批", "走什么流程", "什么流程",
    "怎么申请", "如何申请", "怎么报销", "如何报销", "怎么办理", "如何办理",
    "怎么报修", "如何报修", "怎么报障", "如何报障", "怎么维修", "如何维修", "怎么修", "如何修",
    "怎么借", "期限是多久", "最长多久", "能借几天", "最多几天", "有几天", "能请几天", "可以请几天",
    "年假天数", "年假多少天", "病假多少天", "婚假多少天", "产假多少天", "陪产假多少天", "育儿假多少天",
    "有年假吗", "有病假吗", "提前几天", "提前多久", "年假规定", "请假规定", "病假规定", "年假标准",
    "扣钱吗", "怎么算", "怎么扣", "扣工资", "怎么处罚", "会怎样", "怎么办", "怎么分级",
    "折薪标准", "折算比例", "陪餐比例", "陪餐标准", "几家比价", "比价要求", "准入门槛",
    "违约金比例", "付款比例", "擦除标准", "脱敏要求", "开源禁令", "哪些开源协议",
    "退款权限", "赔偿权限", "权限规定", "权限分级", "分级授权", "晋升条件", "体检额度", "团建费标准",
    "复杂度", "复杂度要求", "密码要求", "密码规则", "密码策略", "密码长度",
    "最多几次", "每月最多", "几次", "上限几次", "多少次",
    "超期怎么算", "超过60天", "超期报销规定", "响应sla", "sla是多久", "sla标准", "响应时间", "解决时间",
    "需要押金吗", "要押金吗", "可以报销吗", "能报多少", "多少钱上限",
    "住宿标准", "差旅标准", "报销标准", "招待标准", "赔偿标准", "有何规定", "有什么规定", "有哪些规定",
    "标准配置", "配发标准", "配备什么", "分配什么", "配什么", "发什么",
    "领什么", "领哪些", "什么标准", "什么配置", "是什么标准",
    "会分配吗", "会配发吗", "会配备吗", "配发吗", "分配吗", "配备吗",
    "给不给配", "配不配", "发不发", "有配吗", "有发吗", "需要配吗", "有配发吗",
    "算不算", "扣不扣", "报不报", "给报吗", "能报吗", "要审批吗", "需要审批吗", "给假吗", "算旷工吗", "用交押金吗",
    "是否允许", "是否可以", "能否", "可否", "能不能", "可以吗",
    "查询制度", "查制度", "检索制度", "制度标准", "最新标准",
)

# Operational action verbs (intent to perform an operation vs read policy)
ACTION_SUBMIT_VERBS = (
    "提交", "发起", "申请", "申购", "下单", "帮我买", "我要买", "需要采购",
    "购买", "采购", "走审批", "提个审批", "发起审批", "提交审批",
)

TICKET_EXPLICIT_PHRASES = (
    "创建工单", "新建工单", "提工单", "提个工单", "提一个工单", "提一个报修",
    "提交工单", "开个工单", "建个工单", "拉个工单", "拉个单子", "报修", "报障",
    "create_ticket", "加急开通",
)

_TICKET_WITH_MODIFIER_RE = re.compile(
    r"(?:创建|新建|提交|发起|提个|提一个|开个|开一个|拉个|拉一个|建个|建一个|申请|登记)"
    r"\s*(?:一个|一份|个|张)?\s*[一-龥A-Za-z0-9]{0,12}(?:工单|报修单|借用单|特批单)",
    re.IGNORECASE,
)

_POLICY_QUESTION_CUES = (
    "怎么", "如何", "什么", "哪些", "哪几", "多久", "几天", "多少", "几次", "最多几次", "每月最多", "上限几次", "多少次",
    "谁来", "谁能", "由谁", "谁可以", "谁审批", "谁能审批", "由谁审批", "谁可以审批", "需要谁", "要谁",
    "是否", "能否", "可否", "能不能", "可以吗", "能借吗",
    "会分配吗", "会配发吗", "配发吗", "分配吗", "给不给配", "发不发", "有配吗", "算不算", "扣不扣", "报不报", "能报吗", "要审批吗", "需要审批吗", "给假吗", "算旷工吗",
    "扣款", "扣钱", "押金", "规定", "制度", "规范", "条例", "细则",
    "条款", "标准是", "有什么", "有何", "复杂度", "复杂度要求", "密码要求", "密码规则", "密码策略", "密码长度", "？", "?",
)

_COLLOQUIAL_POLICY_INQUIRY_RE = re.compile(
    r"(?:会|能|可以|要|需要|给|有)?(?:分配|配发|配备|报销|审批|给假|批假|押金)(?:吗|呢|么)"
    r"|(?:给不给|配不配|发不发|算不算|扣不扣|报不报|给不给报|批不批|要不?要审批|能不?能报|有没?有配)"
)


def _has_policy_question_cue(q_lower: str) -> bool:
    return any(cue in q_lower for cue in _POLICY_QUESTION_CUES)

INCIDENT_SYMPTOM_WORDS = (
    "蓝屏", "宕机", "打满", "断网", "连不上", "崩溃", "挂了", "坏了",
    "开不了机", "无法登录", "卡死", "cpu打满", "故障排查", "网络中断", "黑屏",
    "很卡", "卡顿", "网络卡", "网速慢", "网络慢", "掉线", "丢包", "延迟",
    "wifi", "wi-fi", "无线网", "上不了网", "连不上网", "打不开", "死机",
    "闪退", "报错", "无信号", "网络异常", "内网异常",
)

INCIDENT_ACTION_CUES = (
    "帮我", "处理", "排查", "修", "报备", "报修", "报障", "反馈",
    "上报", "登记", "工单", "加急", "赶紧", "联系运维", "解决",
    "看下", "找it", "联系it", "检查一下", "帮忙处理",
)

_EXPLICIT_REPORT_CUES = (
    "报备", "报修", "报障", "上报", "登记", "反馈", "工单",
    "找it", "联系it", "联系运维", "检查一下", "帮忙处理",
    "帮我", "排查", "解决", "修",
)

_PURE_SYMPTOM_WORDS = (
    "坏了", "蓝屏", "黑屏", "花屏", "闪烁", "死机", "闪退", "卡死", "卡顿", "很卡",
    "网络卡", "网速慢", "网络慢", "断网", "掉线", "丢包", "延迟", "连不上", "连不上网",
    "上不了网", "打不开", "开不了机", "无法登录", "无信号", "报错", "宕机", "打满",
    "cpu打满", "网络中断", "网络异常", "内网异常", "失灵", "没反应", "用不了",
)

_REPAIR_ACTION_VERBS = (
    "修复", "维修", "修理", "检修", "借用", "租借", "外借", "借一台", "借个", "借机", "借一下",
    "采购", "购买", "申购", "下单", "帮我买", "我要买", "我想买",
    "提交", "发起", "申请", "创建", "新建", "开个", "拉个", "提个", "提一个",
    "发邮件", "发送邮件",
)

_HYPOTHETICAL_ROLE_FRAMING_WORDS = (
    "如果我入职", "假如我入职", "假设我入职", "要是入职", "如果入职",
    "如果我成为", "如果成为", "假如成为", "假设成为", "如果转岗", "入职了",
)

EMAIL_ACTION_PHRASES = (
    "发邮件", "发送邮件", "发封邮件", "发个邮件", "发一封邮件", "写封邮件",
    "邮件通知", "发邮件通知", "转发给", "send_email",
)

APPROVAL_EXPLICIT_PHRASES = (
    "发起审批", "人机协同", "大额采购", "会签", "需主管审批",
    "提交审批", "申请大额", "审批单", "提交大额采购", "走大额审批",
)

INVENTORY_ITEM_WORDS = (
    "macbook", "thinkpad", "显示器", "电脑", "笔记本", "备用机", "键盘",
    "鼠标", "办公椅", "服务器", "备件", "耳机", "扩展坞", "ipad", "打印机",
)

INVENTORY_STOCK_PHRASES = (
    "库存", "inventory", "余量", "现货", "备货", "还有几台", "还有多少",
    "剩几台", "剩多少", "有没有货", "有货吗", "可以领", "能领几台", "可领用",
    "仓库", "库里", "还有吗", "剩几个", "还有几个",
)

EMPLOYEE_CONTACT_ATTRS = (
    "电话", "手机", "手机号", "联系方式", "邮箱", "email", "工号",
    "职级", "岗位", "所属部门", "哪个部门", "分机", "是谁", "信息",
)

# Common Chinese surnames for natural person-name recognition (e.g. "张伟的电话")
_COMMON_SURNAMES = (
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜"
    "戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳酆鲍史唐"
    "费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄"
    "穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁杜"
    "阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍"
)
_PERSON_NAME_ATTR_RE = re.compile(
    rf"(?:[{_COMMON_SURNAMES}][一-龥]{{1,2}}|\{{\{{PERSON_[a-zA-Z0-9_]+\}}\}})"
    r"(?:的|在|是|老师|同事|经理|主管|总)?(?:电话|手机|手机号|联系方式|邮箱|email|工号|职级|岗位|部门|哪个部门|分机|信息)",
    re.IGNORECASE,
)

# Non-person domain nouns that happen to start with a common surname character
_NON_PERSON_PREFIXES = (
    "高管", "高铁", "高配", "高危", "高温", "高度",
    "常驻", "常规", "常见", "日常",
    "明文", "明细", "明确", "明年", "明天",
    "平安", "平台", "平均", "平日",
    "金蝶", "金额", "金融",
    "华东", "华南", "华北", "华为",
    "市场", "市值",
    "方法", "方案", "方式",
    "白云", "白名单",
    "主机", "主管", "主题", "主动",
    "财务", "财产",
    "人员", "人事", "人力", "人机",
    "公司", "公积", "公开", "办公",
    "安全", "安装", "安排",
    "费用", "费率",
    "标准", "保密", "报销",
    "客户", "客服",
    "开发", "开源", "开机",
    "系统", "硬件", "软件", "网络", "数据", "设备", "资产", "文档", "制度", "流程",
)

ENTERPRISE_KNOWLEDGE_KEYWORDS = (
    # SOP & Guidelines
    "sop", "图文版", "规定", "文档", "政策", "手册", "规章", "指南", "制度", "流程",
    "标准", "规范", "细则", "条款", "合规", "管理办法", "门禁",
    # IT & Workstation & Asset SLA (03_IT)
    "备用机", "借用", "借机", "归还", "外借", "电脑", "笔记本", "macbook", "thinkpad",
    "显示器", "外设", "资产", "设备", "折旧", "换新", "硬件", "配置", "标配", "配发",
    "分配", "配备", "办公硬件", "硬件设备", "岗位", "角色", "新员工", "vpn", "ztna",
    "密码", "mfa", "权限", "开源协议", "开源代码", "商用", "密钥", "服务器", "集群",
    "故障", "sla", "p0", "p1", "p2", "p3", "p4", "响应时间", "解决时间", "押金",
    # Procurement & Purchasing (02_PROCUREMENT)
    "采购", "供应商", "询价", "招标", "验收", "领用", "固定资产", "审批", "签字",
    # HR, Attendance & Welfare (01_HR)
    "人事", "考勤", "打卡", "补卡", "请假", "年假", "事假", "病假", "产假", "育儿假", "婚假", "丧假",
    "迟到", "早退", "旷工", "加班", "调休", "社保", "公积金", "薪酬", "工资", "调薪",
    "绩效", "年终奖", "离职", "交接", "试用期", "转正", "福利", "招聘", "录用", "入职", "实习生",
    "在职证明", "收入证明", "离职证明", "工牌",
    # Finance & Travel (04_FINANCE)
    "财务", "报销", "出差", "差旅", "住宿", "酒店", "机票", "高铁", "交通补贴", "餐补",
    "借款", "发票", "税号", "预算", "额度", "单价", "超额", "一线城市", "二线城市", "三线城市",
    # Security & Compliance (05_SECURITY)
    "安全", "保密", "泄密", "数据安全", "知识产权", "禁令", "脱敏", "审计", "红线",
    # CS (06_CS)
    "售后", "投诉", "退换货", "回访", "客户服务", "工单分级",
)

AUDIT_READ_ONLY_KEYWORDS = (
    "查看", "检查", "列出", "待审", "待审批", "列表", "进度", "面板", "状态",
    "有哪些", "审批中心", "待办", "看看", "查一下", "查询",
)

COMPOUND_CONNECTORS = ("并且", "并", "然后", "再", "顺便", "同时", "接着")

FOLLOW_UP_MARKERS = (
    "那", "呢", "如果", "要是", "超过", "不满", "逾期", "再", "顺便",
    "他", "她", "它", "这个", "那个", "上述", "前述", "此项", "该",
    "二线", "三线", "产假", "病假", "事假", "押金", "发票", "总监", "签字",
    "提交一个", "提一个", "发起吧", "申请吧", "下单吧", "报修吧", "还有吗", "还有别的",
)

# ---------------------------------------------------------------------------
# Pure Guard & Helper Functions
# (Chinese/Arabic numeral & purchase amount parser shared from backend.tools.slot_extractor)
# ---------------------------------------------------------------------------


def _is_pure_chitchat(query: str) -> bool:
    """Detects whether user query is purely a conversational greeting, acknowledgement, or identity question."""
    cleaned = re.sub(r"[^\w一-鿿]", "", query.lower()).strip()
    if not cleaned:
        return True
    if cleaned in GREETING_WORDS or cleaned in ACK_WORDS or cleaned in IDENTITY_WORDS:
        return True

    remainder = cleaned
    for g in sorted(GREETING_WORDS, key=len, reverse=True):
        if remainder.startswith(g):
            remainder = remainder[len(g):].strip()
    if not remainder or remainder in GREETING_WORDS or remainder in ACK_WORDS or remainder in IDENTITY_WORDS:
        return True

    if any(
        id_word in cleaned
        for id_word in ("你是谁", "介绍一下自己", "介绍一下你自己", "自我介绍", "你能做什么", "你的名字", "功能介绍", "你可以帮我做什么")
    ):
        if not any(
            domain_w in cleaned
            for domain_w in ("制度", "规章", "报销", "借用", "出差", "采购", "工单", "配置", "标准", "库存", "员工")
        ):
            return True
    return False


def _is_general_chat_utility(q_lower: str) -> bool:
    """Detects general language/coding/chitchat utility prompts unrelated to enterprise SOPs or tools."""
    if not any(pat in q_lower for pat in GENERAL_CHAT_UTILITY_PATTERNS):
        return False
    # If the user explicitly asks to translate/summarize an enterprise SOP or submit a tool action, do not intercept
    if any(kw in q_lower for kw in ("制度", "规章", "sop", "报销标准", "审批流程", "创建工单", "发邮件", "查库存")):
        return False
    return True


_STOCK_QUERY_GUARD_WORDS = (
    "库存", "余量", "现货", "备货", "仓库", "库里",
    "还有几台", "剩几台", "还有多少", "剩多少", "有没有货", "有货吗",
)


def _is_policy_inquiry(q_lower: str) -> bool:
    """Distinguishes asking about company policies/rules from requesting operational execution."""
    has_sop_noun = any(w in q_lower for w in SOP_STRONG_NOUNS)
    has_inquiry_phrase = any(w in q_lower for w in POLICY_INQUIRY_PHRASES)
    if has_sop_noun or has_inquiry_phrase:
        return True
    # Question form about approval / SLA / leave / reimbursement rules
    if ("审批" in q_lower or "sla" in q_lower or "工单" in q_lower) and any(
        q_w in q_lower for q_w in ("怎么", "如何", "谁来", "谁能", "由谁", "谁可以", "需要谁", "多久", "多少", "什么条件", "什么标准", "是什么")
    ):
        return True
    # Colloquial question/entitlement policy forms (e.g. "会分配吗", "配发吗", "给不给配") guarded against explicit actions
    if (
        _COLLOQUIAL_POLICY_INQUIRY_RE.search(q_lower)
        and not any(s in q_lower for s in _STOCK_QUERY_GUARD_WORDS)
        and not _has_explicit_action_submission(q_lower)
        and not any(v in q_lower for v in ("帮我请", "给我办", "帮我办", "帮我补", "帮我报", "帮我发"))
    ):
        return True
    # Colloquial onboarding / role / rank entitlement & equipment allocation policy questions
    if (
        any(r in q_lower for r in ("入职", "新员工", "新人", "岗位", "角色", "职级", "试用期"))
        and any(q in q_lower for q in ("什么", "哪些", "啥", "怎么", "多少", "标准", "标配", "配置", "矩阵", "？", "?"))
        and not any(s in q_lower for s in _STOCK_QUERY_GUARD_WORDS)
    ):
        return True
    return False


def _is_symptom_only_hardware_fault(q_lower: str) -> bool:
    """Detects pure personal hardware/network fault statements without action, policy, borrow, or stock cues."""
    if not q_lower:
        return False
    if not any(sym in q_lower for sym in _PURE_SYMPTOM_WORDS):
        return False
    if _is_policy_inquiry(q_lower) or _has_policy_question_cue(q_lower):
        return False
    if any(act in q_lower for act in INCIDENT_ACTION_CUES):
        return False
    if any(verb in q_lower for verb in _REPAIR_ACTION_VERBS):
        return False
    if any(stk in q_lower for stk in (*_STOCK_QUERY_GUARD_WORDS, *INVENTORY_STOCK_PHRASES)):
        return False
    if any(kw in q_lower for kw in SOP_STRONG_NOUNS):
        return False
    return True


def _is_elliptical_borrow_request(q_lower: str, history: List[Tuple[str, str]]) -> bool:
    """Detects elliptical device borrow requests (e.g. '我想借用一台') after a recent device/fault turn."""
    if not history or _is_policy_inquiry(q_lower) or _has_policy_question_cue(q_lower):
        return False
    if q_lower.strip().endswith(("吗", "呢", "么")):
        return False
    if any(s in q_lower for s in (*_STOCK_QUERY_GUARD_WORDS, "采购", "购买", "申购", "买", "报销", "请假")):
        return False
    has_borrow_phrase = any(
        b in q_lower for b in ("借用一台", "借一台", "借用个", "借个", "借用一下", "租借一台", "外借一台")
    ) or (
        any(b in q_lower for b in ("借用", "租借", "外借"))
        and any(v in q_lower for v in ("我想", "我要", "帮我", "申请", "麻烦", "需要"))
        and not any(n in q_lower for n in ("期限", "多久", "几天", "押金", "规范", "制度", "流程"))
    )
    if not has_borrow_phrase:
        return False
    recent_lower = "\n".join(text.lower() for _, text in history[-4:])
    return any(
        w in recent_lower
        for w in (*INVENTORY_ITEM_WORDS, *_PURE_SYMPTOM_WORDS, "故障", "报修", "设备")
    )


def _has_explicit_action_submission(q_lower: str) -> bool:
    """Checks whether the user is asking to execute/submit an approval or operational action."""
    if any(p in q_lower for p in APPROVAL_EXPLICIT_PHRASES):
        return True
    if any(p in q_lower for p in TICKET_EXPLICIT_PHRASES):
        return True
    if any(p in q_lower for p in EMAIL_ACTION_PHRASES):
        return True
    if any(v in q_lower for v in ("提交", "发起", "下单", "申购", "帮我买", "我要买", "帮我采购", "申请采购", "申请购买")):
        return True
    return False


def _parse_slash_command(query: str, metadata: Dict[str, Any]) -> Tuple[Optional[str], str]:
    """Parses leading slash command (/kb, /audit, /help, /ticket, /search) and returns (cmd, clean_query)."""
    stripped = query.strip()
    meta_cmd = str(metadata.get("slash_command") or "").strip().lower().lstrip("/")

    match = re.match(r"^/([a-zA-Z]+)(?:\s+(.*))?$", stripped, flags=re.DOTALL)
    if match:
        cmd = match.group(1).lower()
        rest = (match.group(2) or "").strip()
        return cmd, rest

    if meta_cmd in ("kb", "audit", "help", "ticket", "search", "rag"):
        return meta_cmd, stripped

    return None, stripped


def _extract_data_source(query: str, metadata: Dict[str, Any]) -> Tuple[Optional[str], str]:
    """Resolves @data_source from metadata or inline '@...' tag and returns (source_key, clean_query)."""
    source_id = str(metadata.get("data_source_id") or "").strip().lower()
    source_name = str(metadata.get("data_source") or metadata.get("attached_source") or "").strip()
    cleaned_query = query.strip()

    # Also detect inline @Source prefix when typed directly without clicking popover
    if not source_id and not source_name:
        inline_match = re.match(
            r"^@(全量企业规章制度库|MySQL\s*业务台账|ERP\s*采购与供应链|HR制度库|财务报销标准|IT运维规范|采购管理办法|[\w一-鿿.-]+)(?:\s+(.*))?$",
            cleaned_query,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if inline_match:
            source_name = inline_match.group(1).strip()
            cleaned_query = (inline_match.group(2) or "").strip() or cleaned_query

    combined = f"{source_id} {source_name}".lower().strip()
    if not combined:
        return None, cleaned_query

    if "db_mysql" in combined or "mysql" in combined or "业务台账" in combined:
        return "db_mysql", cleaned_query
    if "erp_sap" in combined or "erp" in combined or "sap" in combined or "供应链" in combined:
        return "erp_sap", cleaned_query
    if (
        "kb_all" in combined
        or "规章制度" in combined
        or "制度库" in combined
        or "知识库" in combined
        or any(ext in combined for ext in (".md", ".pdf", ".xlsx", ".csv", ".txt", ".docx"))
        or any(tag in combined for tag in ("hr", "财务", "it运维", "采购管理", "安全"))
    ):
        return "kb_all", cleaned_query

    # Unknown custom attached source defaults to knowledge retrieval
    return "kb_all", cleaned_query


def _detect_tool_intent(
    q_lower: str,
    query: str,
    *,
    disabled_rules: Optional[frozenset[str]] = None,
) -> Tuple[bool, Optional[str], bool]:
    """Detects operational tool intent and returns (matched, tool_hint, high_confidence)."""
    disabled = disabled_rules or frozenset()
    is_policy = _is_policy_inquiry(q_lower)

    # 1. Explicit generic tool call command
    if "tool_generic_cmd" not in disabled and any(
        kw in q_lower for kw in ("调用工具", "执行工具", "execute_tool")
    ):
        return True, None, True

    # 1.5. Compound IT / multi-department ticket requests (e.g. "借用一台并申请修复工位网络")
    is_compound_ticket = (
        "tool_compound_ticket" not in disabled
        and not is_policy
        and not _has_policy_question_cue(q_lower)
        and any(c in q_lower for c in ("并且", "而且", "另外", "同时", "+", "＋", ";", "；"))
        and any(r in q_lower for r in ("修复", "维修", "报修", "报障", "掉线", "蓝屏", "黑屏", "工牌", "在职证明"))
    )
    if is_compound_ticket:
        return True, "create_ticket", True

    # 2. Domain-specific actionable workflow tools & 6-department ticket routing
    has_action_verb = any(
        v in q_lower
        for v in (
            "申请", "帮我", "我要", "我想", "提交", "发起", "登记", "办理", "补办",
            "补签", "开具", "安排", "组织", "升级", "创建", "新建", "提个", "报备",
            "重置", "绑定", "安装", "借", "还", "续借", "退", "举报", "评估", "审查",
            "预约", "备案", "申报", "划拨", "赔付", "赔偿", "退款", "请", "休",
        )
    )
    if not is_policy and not _has_policy_question_cue(q_lower):
        # 2A-1. apply_leave (HR-02/04/05/06)
        if "tool_apply_leave" not in disabled and "apply_leave" in q_lower:
            return True, "apply_leave", True
        _leave_nouns = ("年假", "病假", "事假", "婚假", "产假", "陪产假", "育儿假", "调休")
        _is_leave_cashout = any(k in q_lower for k in ("折薪", "折算工资", "未休年假折", "300%"))
        _is_general_hr_ticket = any(k in q_lower for k in ("行政人事工单", "人事工单", "在职证明", "收入证明", "离职证明", "工牌"))
        if (
            "tool_apply_leave" not in disabled
            and not _is_leave_cashout
            and not _is_general_hr_ticket
        ):
            has_leave_action = (
                "请假" in q_lower
                or "休假" in q_lower
                or bool(
                    re.search(
                        r"(?:请|休|申请|休个|请个|来个)\s*(?:\d+(?:\.\d+)?|[一二两三四五六七八九十半]+)?\s*(?:个?工作)?(?:天|日)?\s*(?:的)?(?:年假|病假|事假|婚假|产假|陪产假|育儿假|调休)",
                        q_lower,
                    )
                )
                or (
                    any(n in q_lower for n in _leave_nouns)
                    and any(
                        v in q_lower
                        for v in ("我要", "我想", "帮我", "申请", "提交", "发起", "明天", "后天", "今天", "下周", "本周", "周")
                    )
                    and not any(x in q_lower for x in ("请问", "请教", "有吗", "有没有", "算了"))
                )
            )
            if has_leave_action:
                return True, "apply_leave", True

        # 2A-2. apply_attendance_correction (HR-01)
        if "tool_attendance_correction" not in disabled:
            if "apply_attendance_correction" in q_lower:
                return True, "apply_attendance_correction", True
            if (
                any(k in q_lower for k in ("补打卡", "补卡", "考勤补卡", "考勤修正", "漏打卡"))
                and not _is_general_hr_ticket
            ):
                return True, "apply_attendance_correction", True

        # 2A-3. apply_hr_workflow (HR-03/07/08/09)
        if "tool_hr_workflow" not in disabled:
            if "apply_hr_workflow" in q_lower:
                return True, "apply_hr_workflow", True
            if has_action_verb and any(
                k in q_lower
                for k in (
                    "年假折薪", "未休年假折", "折算工资", "300%折薪",
                    "pip", "绩效改进", "晋升答辩", "职级晋升", "晋升申报", "申请晋升", "申报晋升",
                    "体检预约", "员工体检", "家属体检", "团建费", "团建经费", "团建划拨", "福利申请",
                )
            ):
                return True, "apply_hr_workflow", True

        # 2A-4. request_it_asset (IT-02/03)
        if "tool_request_it_asset" not in disabled and "request_it_asset" in q_lower:
            return True, "request_it_asset", True
        _has_it_asset_noun = any(
            d in q_lower
            for d in ("备用机", "测试机", "电脑", "笔记本", "macbook", "thinkpad", "ipad", "显示器", "设备", "投影仪", "绘图板")
        )
        if (
            "tool_request_it_asset" not in disabled
            and _has_it_asset_noun
            and any(b in q_lower for b in ("借用", "租借", "外借", "续借", "归还", "退还", "借一台", "借个", "借"))
            and not any(s in q_lower for s in (*_STOCK_QUERY_GUARD_WORDS, "采购", "购买", "申购", "买"))
        ):
            return True, "request_it_asset", True
        if (
            "tool_request_it_asset" not in disabled
            and not any(s in q_lower for s in (*_STOCK_QUERY_GUARD_WORDS, "看看", "购置", "购买", "采购", "买"))
            and "工单" not in q_lower
            and (
                (
                    ("入职配发" in q_lower or "新员工配发" in q_lower or ("入职" in q_lower and "配发" in q_lower))
                    and _has_it_asset_noun
                )
                or (
                    has_action_verb
                    and any(
                        k in q_lower
                        for k in ("入职配发", "新员工配发", "配发设备", "设备配发", "到期换新", "设备换新", "电脑换新")
                    )
                )
            )
        ):
            return True, "request_it_asset", True

        # 2A-5. apply_finance_special_request (FIN-02/03/04)
        if "tool_finance_special" not in disabled:
            if "apply_finance_special_request" in q_lower:
                return True, "apply_finance_special_request", True
            if (
                any(
                    k in q_lower
                    for k in ("商务招待", "客户招待", "招待事前", "超标住宿", "住宿超标", "酒店超标", "超标准住宿", "超期报销", "逾期报销", "住宿特批")
                )
                or (any(o in q_lower for o in ("超期", "逾期")) and "报销" in q_lower)
            ) and (has_action_verb or any(w in q_lower for w in ("特批", "超出", "天前", "超期", "逾期", "预算", "元"))) and "工单" not in q_lower:
                return True, "apply_finance_special_request", True

        # 2A-6. submit_procurement_service (PROC-02~07)
        if "tool_procurement_service" not in disabled:
            if "submit_procurement_service" in q_lower:
                return True, "submit_procurement_service", True
            if (
                (
                    any(
                        k in q_lower
                        for k in (
                            "供应商准入", "新供应商入库", "非标合同", "合同审查", "合同法务",
                            "到货验收", "开箱验收", "采购验收", "资产入库", "固定资产入库",
                            "三方对账", "三单匹配", "采购划款", "采购付款",
                            "紧急采购补签", "24小时补签", "廉洁举报", "采购举报", "围标", "串标",
                        )
                    )
                    or ("到货" in q_lower and "验收" in q_lower)
                    or (
                        "举报" in q_lower
                        and any(k in q_lower for k in ("回扣", "贪腐", "贿赂", "廉洁", "违规", "围标", "串标", "采购"))
                    )
                )
                and (has_action_verb or any(w in q_lower for w in ("审查", "验收", "入库", "准入", "举报", "补签", "划款", "对账")))
                and "工单" not in q_lower
            ):
                return True, "submit_procurement_service", True

        # 2A-7. submit_security_compliance (SEC-01/02/03, IT-07)
        if "tool_security_compliance" not in disabled and "submit_security_compliance" in q_lower:
            return True, "submit_security_compliance", True
        _has_sec_topic = any(
            k in q_lower
            for k in (
                "外部ai", "公有云ai", "外部大模型", "脱敏评估", "ai使用许可",
                "开源协议审查", "开源商用", "gpl审查", "agpl",
                "密钥泄露", "key泄露", "token泄露", "绝密数据", "机密数据",
                "数据导出", "脱敏数据", "安全事件报备", "安全漏洞报备", "安全审查", "安全报备",
            )
        ) or (
            any(d in q_lower for d in ("导出", "外发", "下载"))
            and any(s in q_lower for s in ("绝密", "机密", "脱敏", "客户数据", "内部数据", "敏感数据"))
        ) or (
            any(o in q_lower for o in ("开源", "gpl", "agpl"))
            and any(w in q_lower for w in ("协议", "商用", "审查", "评估"))
        )
        if (
            "tool_security_compliance" not in disabled
            and _has_sec_topic
            and (has_action_verb or any(w in q_lower for w in ("评估", "审查", "报备", "导出", "泄露", "申请", "审批")))
            and "工单" not in q_lower
        ):
            return True, "submit_security_compliance", True

        # 2A-8. apply_customer_refund (CS-02)
        if "tool_customer_refund" not in disabled and "apply_customer_refund" in q_lower:
            return True, "apply_customer_refund", True
        _has_refund_phrase = any(
            k in q_lower
            for k in ("客户退款", "客户赔付", "客户赔偿", "退款补偿", "办理退款", "申请退款", "赔付客户", "赔偿客户", "客户补偿", "代金券赔偿")
        ) or (
            any(c in q_lower for c in ("客户", "客诉", "订单"))
            and any(r in q_lower for r in ("退款", "赔付", "赔偿", "补偿"))
        )
        if (
            "tool_customer_refund" not in disabled
            and _has_refund_phrase
            and (has_action_verb or "要求" in q_lower or bool(re.search(r"\d+(?:\.\d+)?\s*(?:元|块)", q_lower)))
            and "工单" not in q_lower
        ):
            return True, "apply_customer_refund", True

    # 2B. Ticket creation / incident reporting / general 6-department service & IT-04/06/CS-01 requests
    if "tool_create_ticket" not in disabled:
        if any(kw in q_lower for kw in TICKET_EXPLICIT_PHRASES):
            if not (is_policy and not any(v in q_lower for v in ("帮我", "请", "创建", "新建", "提交", "提个", "提一个", "开个", "拉个", "报修"))):
                if not _has_policy_question_cue(q_lower):
                    return True, "create_ticket", True

    if "tool_create_ticket" not in disabled and _TICKET_WITH_MODIFIER_RE.search(q_lower) and not _has_policy_question_cue(q_lower):
        if any(v in q_lower for v in ("帮我", "我要", "我想", "请", "申请", "提交", "发起", "创建", "新建", "提个", "提一个", "开个", "拉个", "建个", "登记")):
            return True, "create_ticket", True

    if "tool_create_ticket" not in disabled and not is_policy and not _has_policy_question_cue(q_lower):
        # 2B-1. IT-04 password reset / MFA & IT-06 software install license -> create_ticket
        if any(
            k in q_lower
            for k in ("密码重置", "重置密码", "重置域账号", "域账号密码", "mfa绑定", "绑定mfa", "动态令牌", "软件安装", "安装授权", "正版软件")
        ) or (
            ("安装" in q_lower and "软件" in q_lower)
            and (has_action_verb or any(w in q_lower for w in ("商业", "正版", "办公", "需要", "装个")))
        ):
            return True, "create_ticket", True

        # 2B-2. HR Service (HR_SERVICE -> HR, e.g. 在职证明/工牌/门禁)
        if has_action_verb and any(
            k in q_lower
            for k in ("在职证明", "收入证明", "离职证明", "工牌补办", "门禁开通", "人事工单", "行政工单")
        ):
            return True, "create_ticket", True

        # 2B-3. Finance Special fallback (generic budget/payment)
        if has_action_verb and any(
            k in q_lower
            for k in ("报销特批", "超标报销", "费用特批", "财务特批", "差旅特批", "预算调整", "专项付款")
        ):
            return True, "create_ticket", True

        # 2B-4. Security Review fallback
        if has_action_verb and any(
            k in q_lower
            for k in ("安全漏洞", "弱口令", "高危权限")
        ):
            return True, "create_ticket", True

        # 2B-5. Customer Service Escalation (CS_SUPPORT -> CS)
        if has_action_verb and any(
            k in q_lower
            for k in ("客诉", "客户投诉", "售后升级", "客户售后", "vip客户")
        ):
            return True, "create_ticket", True

        # 2B-6. Explicit IT hardware / workstation / network repair action
        if (
            any(v in q_lower for v in ("修复", "维修", "修理", "检修"))
            and any(
                t in q_lower
                for t in (
                    "网络", "工位", "设备", "显示器", "电脑", "笔记本", "办公",
                    "硬件", "线路", "接口", "电源", "wifi", "wi-fi", "内网", "网口",
                )
            )
            and not any(s in q_lower for s in (*_STOCK_QUERY_GUARD_WORDS, "采购", "购买", "申购", "买"))
        ):
            return True, "create_ticket", True

    if "tool_create_ticket" not in disabled and not is_policy and not _has_policy_question_cue(q_lower) and any(sym in q_lower for sym in INCIDENT_SYMPTOM_WORDS):
        if any(act in q_lower for act in INCIDENT_ACTION_CUES):
            high_conf = any(cue in q_lower for cue in _EXPLICIT_REPORT_CUES)
            return True, "create_ticket", high_conf

    if "tool_create_ticket" not in disabled and not is_policy and not any(
        pol_w in q_lower for pol_w in ("出差", "请假", "年假", "病假", "婚假", "产假", "离职", "加班", "报销", "采购")
    ):
        if re.match(
            r"^(?:请|麻烦|帮我|我要|我想)?(?:报备|报修|报障|反馈|上报)(?:一下|下|问题|情况|故障)?[。！？!?]*$",
            q_lower.strip(),
        ):
            return True, "create_ticket", True

    # 3. Email sending
    if "tool_send_email" not in disabled:
        if any(kw in q_lower for kw in EMAIL_ACTION_PHRASES):
            if not (is_policy and "规范" in q_lower):
                return True, "send_email", True
        if not is_policy and re.search(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", query) and any(
            w in q_lower for w in ("发", "转发", "通知", "抄送", "邮件")
        ):
            return True, "send_email", True

    # 4. Employee query (explicit or natural person + contact/profile attribute)
    if "tool_query_employee" not in disabled:
        has_emp_word = any(w in q_lower for w in ("员工", "employee", "同事"))
        has_emp_attr = any(attr in q_lower for attr in EMPLOYEE_CONTACT_ATTRS)
        if has_emp_word and (has_emp_attr or any(v in q_lower for v in ("查", "找", "看看"))):
            if not is_policy:
                return True, "query_employee", True

        if not is_policy:
            person_match = _PERSON_NAME_ATTR_RE.search(query)
            if person_match:
                matched_text = person_match.group(0)
                if not any(matched_text.startswith(np) for np in _NON_PERSON_PREFIXES):
                    return True, "query_employee", False

    # 5. Inventory lookup (explicit or natural item + stock availability)
    if "tool_query_inventory" not in disabled:
        has_stock_word = any(w in q_lower for w in ("库存", "inventory", "余量", "现货", "备货"))
        if has_stock_word and not is_policy:
            return True, "query_inventory", True

        has_item = any(item in q_lower for item in INVENTORY_ITEM_WORDS)
        has_avail = any(p in q_lower for p in INVENTORY_STOCK_PHRASES)
        if has_item and has_avail and not is_policy:
            # Exclude pure borrowing duration/rule questions ("借用备用机期限是多久")
            if not any(w in q_lower for w in ("借用", "借机", "期限", "多久", "几天", "归还")):
                return True, "query_inventory", False

    # 6. System permission grant (grant_system_permission)
    if "tool_grant_permission" not in disabled and "grant_system_permission" in q_lower:
        return True, "grant_system_permission", True
    if "tool_grant_permission" not in disabled and not is_policy and not _has_policy_question_cue(q_lower):
        has_perm_verb = any(
            v in q_lower for v in ("申请", "帮我", "我要", "我想", "提交", "发起", "开通", "授予", "授权", "配置", "给")
        )
        has_perm_noun = any(
            k in q_lower
            for k in (
                "系统权限",
                "访问权限",
                "账号权限",
                "只读权限",
                "读写权限",
                "管理员权限",
                "操作权限",
                "代码权限",
                "仓库权限",
                "数据库权限",
                "vpn权限",
                "ztna权限",
                "零信任权限",
                "ztna",
                "零信任",
                "gitlab权限",
                "权限",
            )
        )
        is_ticket_or_door = any(x in q_lower for x in ("门禁", "高危权限", "安全审查", "工单", "权限矩阵", "权限规定", "权限制度", "退款权限", "赔偿权限", "权限分级"))
        if has_perm_verb and has_perm_noun and not is_ticket_or_door:
            return True, "grant_system_permission", True

    # 7. Employee reimbursement submission (submit_reimbursement)
    if "tool_submit_reimbursement" not in disabled and "submit_reimbursement" in q_lower:
        return True, "submit_reimbursement", True
    if "tool_submit_reimbursement" not in disabled and not is_policy and not _has_policy_question_cue(q_lower):
        is_special_ticket = any(x in q_lower for x in ("特批", "超标", "超期", "逾期", "商务招待", "工单", "报销标准", "怎么报销", "如何报销"))
        has_reimb_phrase = any(
            k in q_lower
            for k in (
                "提交报销",
                "申请报销",
                "帮我报销",
                "我要报销",
                "我想报销",
                "办理报销",
                "登记报销",
                "报销申请",
                "报销单",
                "费用报销",
                "差旅报销",
                "交通报销",
                "住宿报销",
                "餐饮报销",
            )
        )
        has_reimb_action = "报销" in q_lower and (
            any(v in q_lower for v in ("提交", "申请", "帮我", "我要", "我想", "办理", "登记"))
            or bool(
                re.search(
                    r"(?:报销[^，,。；;\n?!！？]{0,16}[￥¥]?\d+(?:\.\d+)?(?:\s*(?:元|块|rmb))?|\d+(?:\.\d+)?\s*(?:元|块).*报销)",
                    q_lower,
                )
            )
        )
        if (has_reimb_phrase or has_reimb_action) and not is_special_ticket:
            return True, "submit_reimbursement", True

    return False, None, False


def _detect_approval_intent(q_lower: str, query: str, amount: Optional[float]) -> Tuple[bool, bool]:
    """Detects high-value purchase or explicit approval submission. Returns (matched, high_confidence)."""
    is_policy = _is_policy_inquiry(q_lower)

    # Explicit approval trigger phrases (e.g. "发起审批", "提交大额采购", "申请大额设备采购")
    if any(kw in q_lower for kw in APPROVAL_EXPLICIT_PHRASES):
        if is_policy and not any(v in q_lower for v in ("申请", "提交", "发起", "走审批", "帮我")):
            return False, False
        return True, True

    # Dynamic amount-based purchase approval (> 5,000 RMB) when requesting action (not policy inquiry)
    has_purchase_action = any(
        w in q_lower for w in ("采购", "购买", "申购", "帮我买", "我要买", "买一台", "买两台", "买几台", "下单")
    ) or bool(re.search(r"买\s*(?:\d+|[一二两三四五六七八九十]+)\s*(?:台|个|件|套|把|张|部)", q_lower))

    if has_purchase_action and not is_policy:
        if amount is not None and amount > APPROVAL_THRESHOLD_RMB:
            return True, True
        if any(w in q_lower for w in ("大额", "超额")):
            return True, True

    return False, False


def _detect_purchase_without_amount(q_lower: str) -> bool:
    """Detects explicit procurement submission requests that omit price/budget."""
    if _is_policy_inquiry(q_lower):
        return False
    explicit_phrases = (
        "申请采购",
        "帮我采购",
        "我要采购",
        "我想采购",
        "需要采购",
        "申购",
        "下单采购",
        "提交采购",
        "发起采购",
        "帮我买",
        "我要买",
        "我想买",
        "申请购买",
        "帮我购买",
        "我要购买",
    )
    if any(p in q_lower for p in explicit_phrases):
        return True
    if re.search(r"(?:采购|购买|买)\s*(?:\d+|[一二两三四五六七八九十]+)\s*(?:台|个|件|套|把|张|部|批|只|箱)", q_lower):
        return True
    return False


def _detect_multi_tool_agent_intent(q_lower: str, query: str) -> bool:
    """Detects composite multi-tool queries that require bounded ReAct planning."""
    if _is_policy_inquiry(q_lower) and not _has_explicit_action_submission(q_lower):
        return False

    has_emp_cue = any(w in q_lower for w in ("员工", "employee", "同事")) and (
        any(attr in q_lower for attr in EMPLOYEE_CONTACT_ATTRS)
        or bool(re.search(r"(?:查(?:询|一下|下)?|找(?:一下|下)?)\s*(?:员工|同事)", q_lower))
    )
    if not has_emp_cue:
        person_match = _PERSON_NAME_ATTR_RE.search(query)
        if person_match and not any(person_match.group(0).startswith(np) for np in _NON_PERSON_PREFIXES):
            has_emp_cue = True

    has_inv_cue = any(w in q_lower for w in ("库存", "inventory", "余量", "现货", "备货")) or (
        any(item in q_lower for item in INVENTORY_ITEM_WORDS)
        and any(p in q_lower for p in INVENTORY_STOCK_PHRASES)
        and not any(w in q_lower for w in ("借用", "借机", "期限", "多久", "几天", "归还"))
    )

    has_ticket_word = any(kw in q_lower for kw in TICKET_EXPLICIT_PHRASES) or "工单" in q_lower
    # Preserve fast-path single ticket+notification requests like "帮忙创建工单，提交硬件申请发邮件通知"
    if has_ticket_word and not (has_emp_cue or has_inv_cue):
        return False

    has_email_cue = any(kw in q_lower for kw in EMAIL_ACTION_PHRASES) or bool(
        re.search(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", query)
        and any(w in q_lower for w in ("发", "转发", "通知", "抄送", "邮件"))
    )
    has_purchase_cue = any(w in q_lower for w in ("采购", "购买", "申购", "下单")) and (
        any(item in q_lower for item in INVENTORY_ITEM_WORDS)
        or parse_purchase_amount(query) is not None
    )

    return sum(bool(x) for x in (has_emp_cue, has_inv_cue, has_email_cue, has_ticket_word, has_purchase_cue)) >= 2


def _detect_compound_intent(q_lower: str, query: str, amount: Optional[float]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Detects compound two-step requests: policy check (retrieve) + action (tool or approval).

    Example: "请帮我核对研发部 MacBook Pro 采购申请的最新制度标准，并提交审批。"
             "先查一下IT运维部备用机借用标准，再帮我查一下MacBook库存"
    Returns (primary_intent, secondary_intent, tool_hint) or (None, None, None).
    """
    has_connector = any(c in q_lower for c in COMPOUND_CONNECTORS)
    if not has_connector:
        return None, None, None

    has_policy_part = any(
        w in q_lower
        for w in ("制度", "规章", "规范", "政策", "sop", "细则", "条款", "核对", "sla")
    ) or ("标准" in q_lower and "超出标准" not in q_lower and "超标准" not in q_lower)
    if not has_policy_part:
        return None, None, None

    # Compound: retrieve -> approval
    has_approval_second = any(
        p in q_lower
        for p in ("提交审批", "发起审批", "并审批", "申请审批", "走审批", "提交大额", "并提交申请")
    ) or (
        amount is not None
        and amount > APPROVAL_THRESHOLD_RMB
        and any(v in q_lower for v in ("提交", "发起", "申请采购", "下单"))
    )
    if has_approval_second:
        return "retrieve", "approval", None

    # Compound: retrieve -> tool
    tool_matched, tool_hint, _ = _detect_tool_intent(q_lower, query)
    # Also check explicit second-clause tool verbs even if first clause triggered _is_policy_inquiry
    if not tool_matched:
        for conn in COMPOUND_CONNECTORS:
            if conn in q_lower:
                tail_raw = query.split(conn, 1)[-1].strip()
                if tail_raw:
                    t_m, t_h, _ = _detect_tool_intent(tail_raw.lower(), tail_raw)
                    if t_m and t_h:
                        tool_matched, tool_hint = True, t_h
                        break
    if not tool_matched:
        if any(kw in q_lower for kw in TICKET_EXPLICIT_PHRASES):
            tool_matched, tool_hint = True, "create_ticket"
        elif any(kw in q_lower for kw in EMAIL_ACTION_PHRASES):
            tool_matched, tool_hint = True, "send_email"
        elif any(kw in q_lower for kw in ("查库存", "查一下库存", "查下库存", "查询库存", "看看库存")) or (
            any(item in q_lower for item in INVENTORY_ITEM_WORDS) and "库存" in q_lower
        ):
            tool_matched, tool_hint = True, "query_inventory"
        elif any(kw in q_lower for kw in ("查员工", "查一下他的", "联系方式")):
            tool_matched, tool_hint = True, "query_employee"
        elif (
            any(kw in q_lower for kw in ("提交报销", "申请报销", "帮我报销", "submit_reimbursement"))
            or bool(re.search(r"(?:提交|申请|办理|登记)[^，,。；;\n]{0,20}报销", q_lower))
        ) and not any(x in q_lower for x in ("特批", "超标", "工单", "怎么报销", "如何报销")):
            tool_matched, tool_hint = True, "submit_reimbursement"
        elif (
            any(kw in q_lower for kw in ("申请权限", "开通权限", "申请系统权限", "开通系统权限", "grant_system_permission"))
            or bool(re.search(r"(?:申请|开通).*权限", q_lower))
        ) and not any(x in q_lower for x in ("高危权限", "门禁", "工单")):
            tool_matched, tool_hint = True, "grant_system_permission"

    if tool_matched and tool_hint:
        return "retrieve", "tool", tool_hint

    return None, None, None


# ---------------------------------------------------------------------------
# Multi-Turn Context Extraction & Deterministic Continuation (Last 6 Turns)
# ---------------------------------------------------------------------------


def _extract_recent_history(messages: Sequence[BaseMessage], max_turns: int = MAX_CONTEXT_TURNS) -> List[Tuple[str, str]]:
    """Extracts up to max_turns*2 recent prior messages (excluding current turn) as (role, text)."""
    if len(messages) <= 1:
        return []

    prior = list(messages[:-1])
    deduped: List[Tuple[str, str]] = []
    for msg in prior:
        if isinstance(msg, HumanMessage):
            role = "user"
        elif isinstance(msg, AIMessage):
            role = "assistant"
        else:
            continue
        text = str(getattr(msg, "content", "")).strip()
        if not text:
            continue
        # Deduplicate consecutive identical entries (e.g., MemorySaver + DB reload overlap)
        if deduped and deduped[-1] == (role, text[:220]):
            continue
        deduped.append((role, text[:220]))

    return deduped[-(max_turns * 2):]


def _infer_multi_turn_intent(
    query: str,
    q_lower: str,
    history: List[Tuple[str, str]],
) -> Tuple[Optional[str], Optional[str], str]:
    """Resolves elliptical / anaphoric follow-ups using the recent 6-turn conversation window.

    Returns (intent, tool_hint, reason) or (None, None, "").
    """
    if not history:
        return None, None, ""

    is_short_or_followup = len(query) <= 32 or any(m in q_lower for m in FOLLOW_UP_MARKERS)
    if not is_short_or_followup:
        return None, None, ""

    recent_text = "\n".join(text for _, text in history[-6:])
    recent_lower = recent_text.lower()

    # 1. Follow-up intent shift to Approval ("那帮我提交一个吧" / "那就申请吧" / "提交审批吧")
    if any(
        p in q_lower
        for p in ("提交一个", "提一个吧", "提交吧", "帮我提交", "那就申请", "帮我申请", "发起审批", "提交审批", "下单吧")
    ):
        # If prior context was about incident/ticket/repair -> shift to create_ticket tool
        if any(w in recent_lower for w in ("工单", "报修", "故障", "sla", "蓝屏", "宕机", "运维")) and not any(
            w in recent_lower for w in ("采购", "购买", "macbook", "审批单", "大额")
        ):
            return "tool", "create_ticket", "multi_turn_shift_to_ticket"

        # If prior context discussed purchase/equipment/approval -> shift to approval (or small purchase tool)
        if any(w in recent_lower for w in ("采购", "购买", "审批", "macbook", "电脑", "笔记本", "服务器", "显示器", "预算")):
            prior_amount = parse_purchase_amount(recent_text)
            if prior_amount is not None and prior_amount <= APPROVAL_THRESHOLD_RMB and "审批" not in q_lower:
                return "tool", "create_purchase", "multi_turn_shift_to_small_purchase"
            return "approval", None, "multi_turn_shift_to_approval"

    # 1.5. Elliptical borrow following a recent device/fault turn ("我想借用一台")
    if _is_elliptical_borrow_request(q_lower, history):
        return "tool", "create_ticket", "elliptical_borrow_ticket"

    # 2. Follow-up employee pronoun query ("再查一下他的邮箱", "他电话多少", "她的部门呢")
    if any(p in q_lower for p in ("他", "她", "这位", "这个人")) and any(
        attr in q_lower for attr in EMPLOYEE_CONTACT_ATTRS
    ):
        if (
            any(w in recent_lower for w in ("员工", "职级", "岗位", "部门", "联系方式", "邮箱", "电话"))
            or _PERSON_NAME_ATTR_RE.search(recent_text) is not None
        ):
            return "tool", "query_employee", "multi_turn_employee_coref"

    # 3. Follow-up inventory check ("那显示器呢", "ThinkPad还有吗", "再查一下余量")
    if any(w in recent_lower for w in ("库存", "余量", "还有几台", "现货", "query_inventory")):
        if any(item in q_lower for item in INVENTORY_ITEM_WORDS) or any(
            p in q_lower for p in ("呢", "还有吗", "剩多少", "库存", "余量")
        ):
            if not _is_policy_inquiry(q_lower):
                return "tool", "query_inventory", "multi_turn_inventory_followup"

    # 4. Follow-up RAG policy continuation ("如果超过这个天数呢", "那产假呢", "二线城市呢", "需要押金吗")
    prior_was_policy = (
        "[rag answer]" in recent_lower
        or "依据制度" in recent_lower
        or any(kw in recent_lower for kw in ENTERPRISE_KNOWLEDGE_KEYWORDS)
    )
    if prior_was_policy:
        is_question_continuation = (
            q_lower.endswith(("?", "？", "呢", "吗"))
            or any(
                m in q_lower
                for m in (
                    "超过", "不满", "逾期", "如果", "要是", "那", "需要", "怎么", "如何",
                    "多少", "几天", "多久", "二线", "三线", "一线", "押金", "发票", "签字",
                    "处罚", "还有", "别的", "规定", "标准", "限额", "条件",
                )
            )
        )
        if is_question_continuation and not _is_general_chat_utility(q_lower):
            return "retrieve", None, "multi_turn_policy_continuation"

    return None, None, ""


# ---------------------------------------------------------------------------
# Tier 2: Lightweight Non-Thinking LLM Contextual Classifier
# ---------------------------------------------------------------------------

_ROUTER_SYSTEM_PROMPT = """你是企业级 AI 助手的意图路由器。请根据最近对话历史和当前用户输入，输出唯一合法的 JSON 对象（禁止输出任何解释或 Markdown 之外的内容）。

可选主意图 (intent):
- "retrieve": 查询企业规章制度、SOP流程、审批权限规定、报销/差旅/休假/考勤/借用/安全/SLA标准、入职各岗位/角色设备配发标准、制度追问（如"采购超过5万需要谁审批？"、"年假有几天？"、"病假怎么扣工资？"、"商务招待标准是什么？"、"退款权限规定是什么？"）。
- "tool": 执行实时业务查询或操作——查具体员工信息(query_employee)、查仓库实时库存(query_inventory)、请休假(apply_leave，如请年假/病假/事假/婚假/产假/调休)、考勤补卡(apply_attendance_correction)、人事专项流程(apply_hr_workflow，年假折薪/PIP/晋升/福利)、IT设备借用/续借/归还/入职配发/换新(request_it_asset)、财务特批(apply_finance_special_request，商务招待/超标住宿/超期报销)、采购服务(submit_procurement_service，供应商准入/非标合同/验收/三方对账/紧急补签/廉洁举报)、安全合规(submit_security_compliance，绝密机密数据导出/外部AI脱敏/开源审查/密钥泄露/安全事件)、客户退款赔偿(apply_customer_refund)、创建通用工单(create_ticket，IT报修/密码重置/软件授权/在职证明/VIP客诉)、申请VPN/ZTNA/系统权限(grant_system_permission)、日常报销(submit_reimbursement)、发送邮件(send_email)、<=5000元采购(create_purchase)。
- "approval": 发起或提交大额采购审批（总金额>5000元）或明确要求发起人机协同审批申请（如"帮我买2台3500元显示器"、"那帮我提交一个吧"承接前文采购）。注意：仅询问审批规定/流程属于 "retrieve"，不是 "approval"。
- "agent": 多工具串联/并行复合任务（例如"先查张伟邮箱再查MacBook库存"、"先查员工邮箱再给他发邮件通知"等涉及2个及以上不同业务工具协同）。单一工具查询或单个工单提交仍设 "tool"。
- "chat": 寒暄问候、闲聊、翻译、文本润色/摘要、编程问答等与企业制度和业务操作无关的通用对话，以及仅陈述个人设备/网络故障现象而尚未请求报修、借用或查库存的表述（如"刚好我今天的显示器坏了"）。

可选次级意图 (secondary_intent):
- 仅当用户在同一句话明确要求"先查制度/核对标准，再执行工具或提交审批"时，设 intent="retrieve"，secondary_intent="tool"、"approval" 或 "agent"；否则为 null。

tool_hint 约束:
- 当 intent 为 "tool" 时，必须输出具体的 tool_hint（仅限 query_employee / query_inventory / create_ticket / send_email / create_purchase / search_knowledge_base / grant_system_permission / submit_reimbursement / apply_leave / apply_attendance_correction / apply_hr_workflow / request_it_asset / apply_finance_special_request / submit_procurement_service / submit_security_compliance / apply_customer_refund），禁止返回 null；仅当 intent 不为 "tool" 且无工具关联时设 tool_hint 为 null。

输出严格 JSON 格式:
{"intent":"retrieve|tool|approval|agent|chat","secondary_intent":null,"tool_hint":null,"confidence":0.9,"reason":"简短理由"}"""


def _build_llm_router_messages(
    query: str,
    history: List[Tuple[str, str]],
    data_source: Optional[str] = None,
    semantic_top3_labels: Optional[Sequence[str]] = None,
) -> List[BaseMessage]:
    """Constructs compact prompt messages with catalog context and up to 6 turns of history."""
    lines: List[str] = []
    try:
        from backend.rag.kb_catalog import get_kb_catalog_prompt

        catalog_prompt = get_kb_catalog_prompt(max_tokens=300)
        if catalog_prompt:
            lines.append("【当前知识库目录摘要】")
            lines.append(catalog_prompt)
    except Exception as exc:
        logger.debug("[RouterNode] KB catalog prompt unavailable: %s", exc)

    if history:
        lines.append("【最近对话上下文】")
        for role, text in history[-MAX_CONTEXT_MESSAGES:]:
            role_label = "用户" if role == "user" else "助手"
            lines.append(f"{role_label}: {text}")
    if data_source:
        lines.append(f"【关联数据源】: {data_source}")
    if semantic_top3_labels:
        clean_candidates = [str(label).strip() for label in semantic_top3_labels if str(label).strip()][:3]
        if clean_candidates:
            lines.append(f"【语义候选参考】: {' / '.join(clean_candidates)}")
    lines.append(f"【当前用户输入】: {query}")

    return [
        SystemMessage(content=_ROUTER_SYSTEM_PROMPT),
        HumanMessage(content="\n".join(lines)),
    ]


def _parse_llm_router_json(raw_text: str) -> Optional[Dict[str, Any]]:
    """Robustly extracts and validates JSON classification payload from LLM text."""
    if not raw_text or not isinstance(raw_text, str):
        return None

    # Strip <think>...</think> blocks if any reasoning model ignores think=False
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL | re.IGNORECASE).strip()
    # Strip markdown code fences
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        json_candidate = fence_match.group(1)
    else:
        brace_match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if not brace_match:
            return None
        json_candidate = brace_match.group(0)

    try:
        parsed = json.loads(json_candidate)
    except json.JSONDecodeError:
        return None

    if not isinstance(parsed, dict):
        return None

    intent = str(parsed.get("intent") or "").strip().lower()
    if intent not in VALID_INTENTS:
        return None

    raw_secondary = parsed.get("secondary_intent")
    secondary_intent = ""
    if raw_secondary is not None:
        sec_str = str(raw_secondary).strip().lower()
        if sec_str in ("tool", "approval", "agent") and intent == "retrieve":
            secondary_intent = sec_str

    raw_tool_hint = parsed.get("tool_hint")
    tool_hint: Optional[str] = None
    if raw_tool_hint is not None:
        th = str(raw_tool_hint).strip()
        if th in VALID_TOOL_HINTS:
            tool_hint = th

    try:
        confidence = float(parsed.get("confidence", 0.75))
    except (TypeError, ValueError):
        confidence = 0.75
    confidence = max(0.0, min(1.0, confidence))

    reason = str(parsed.get("reason") or "llm_classified").strip()[:120]

    return {
        "intent": intent,
        "secondary_intent": secondary_intent,
        "tool_hint": tool_hint,
        "confidence": confidence,
        "reason": reason,
    }


async def _invoke_router_llm(
    prompt_messages: List[BaseMessage],
    timeout_sec: float,
) -> Optional[str]:
    """Invokes the lightweight non-thinking router LLM with strict timeout and callback isolation."""
    router_llm = get_router_llm(timeout_sec=timeout_sec)
    if router_llm is None:
        return None

    async_client = getattr(router_llm, "http_async_client", None)
    try:
        # Pass empty callbacks so LangGraph astream_events never streams router JSON tokens to WS
        response = await asyncio.wait_for(
            async_retry_with_backoff(
                lambda: router_llm.ainvoke(
                    prompt_messages,
                    config={"callbacks": [], "tags": ["internal_router"]},
                ),
                semaphore_name="llm",
            ),
            timeout=timeout_sec,
        )
        content = response.content if hasattr(response, "content") else response
        return content if isinstance(content, str) else str(content)
    except asyncio.TimeoutError:
        logger.warning("[RouterNode] Lightweight LLM classifier timed out after %.2fs; falling back to rules.", timeout_sec)
        return None
    except Exception as exc:
        logger.debug("[RouterNode] Lightweight LLM classifier unavailable (%s); falling back to rules.", exc)
        return None
    finally:
        await close_if_not_pooled(async_client)


async def _classify_with_llm_outcome(
    query: str,
    q_lower: str,
    history: List[Tuple[str, str]],
    data_source: Optional[str] = None,
    semantic_top3_labels: Optional[Sequence[str]] = None,
) -> Tuple[Optional[Dict[str, Any]], str]:
    """Executes Tier 2 LLM classification and returns ``(parsed_or_none, status)``.

    Status is one of: ``"ok"``, ``"unavailable"``, ``"parse_error"``,
    ``"low_confidence"``, ``"below_accept_threshold"``.
    """
    if not getattr(settings, "ROUTER_LLM_ENABLED", True):
        return None, "unavailable"

    timeout_sec = max(0.05, float(getattr(settings, "ROUTER_LLM_TIMEOUT", 5.0)))
    prompt_messages = _build_llm_router_messages(
        query=query,
        history=history,
        data_source=data_source,
        semantic_top3_labels=semantic_top3_labels,
    )
    raw_output = await _invoke_router_llm(prompt_messages, timeout_sec=timeout_sec)
    if not raw_output:
        return None, "unavailable"

    parsed = _parse_llm_router_json(raw_output)
    if not parsed:
        return None, "parse_error"

    clarify_threshold = float(getattr(settings, "ROUTER_CLARIFY_CONFIDENCE_THRESHOLD", 0.5))
    confidence = float(parsed["confidence"])
    if confidence < clarify_threshold:
        return parsed, "low_confidence"
    if confidence < 0.55:
        return None, "below_accept_threshold"

    # Safety Guard: Prevent LLM from misfiring 'retrieve'/'tool' on pure personal hardware/network fault statements
    if _is_symptom_only_hardware_fault(q_lower) and parsed["intent"] != "chat":
        logger.info("[RouterNode] Safety guard overrode LLM '%s' -> 'chat' for symptom-only hardware fault.", parsed["intent"])
        parsed["intent"] = "chat"
        parsed["secondary_intent"] = ""
        parsed["tool_hint"] = None
        parsed["reason"] = "safety_guard_symptom_only_fault"
        return parsed, "ok"

    # Safety Guard: Prevent LLM from misfiring 'approval' (DB write + interrupt) on pure policy questions
    asks_who_or_how_to_approve = any(
        p in q_lower
        for p in ("怎么审批", "如何审批", "审批流程", "需要谁审批", "谁来审批", "需要谁签字", "走什么流程", "什么标准")
    )
    explicit_submit_now = any(
        p in q_lower for p in ("发起审批", "提交审批", "帮我提交", "提交大额", "立刻下单", "马上提交")
    )
    if parsed["intent"] == "approval" and (
        (_is_policy_inquiry(q_lower) and not _has_explicit_action_submission(q_lower))
        or (asks_who_or_how_to_approve and not explicit_submit_now)
    ):
        logger.info("[RouterNode] Safety guard overrode LLM 'approval' -> 'retrieve' for policy inquiry.")
        parsed["intent"] = "retrieve"
        parsed["secondary_intent"] = ""
        parsed["reason"] = "safety_guard_policy_over_approval"

    # Safety Guard: Prevent LLM from misfiring inventory/employee/ticket lookup on general policy inquiries
    if (
        parsed["intent"] == "tool"
        and parsed.get("tool_hint") in ("query_inventory", "query_employee", None)
        and _is_policy_inquiry(q_lower)
        and not _has_explicit_action_submission(q_lower)
        and not any(s in q_lower for s in _STOCK_QUERY_GUARD_WORDS)
        and not any(c in q_lower for c in ("电话", "手机", "手机号", "邮箱", "email", "工号", "联系方式"))
    ):
        logger.info("[RouterNode] Safety guard overrode LLM 'tool' -> 'retrieve' for policy inquiry.")
        parsed["intent"] = "retrieve"
        parsed["secondary_intent"] = ""
        parsed["tool_hint"] = None
        parsed["reason"] = "safety_guard_policy_over_tool"
    elif (
        parsed["intent"] == "tool"
        and parsed.get("tool_hint") in (
            "create_ticket",
            "grant_system_permission",
            "submit_reimbursement",
            "apply_leave",
            "apply_attendance_correction",
            "apply_hr_workflow",
            "request_it_asset",
            "apply_finance_special_request",
            "submit_procurement_service",
            "submit_security_compliance",
            "apply_customer_refund",
        )
        and (_is_policy_inquiry(q_lower) or _has_policy_question_cue(q_lower))
        and (
            _has_policy_question_cue(q_lower)
            or not _has_explicit_action_submission(q_lower)
        )
    ):
        logger.info("[RouterNode] Safety guard overrode LLM 'create_ticket' -> 'retrieve' for policy inquiry.")
        parsed["intent"] = "retrieve"
        parsed["secondary_intent"] = ""
        parsed["tool_hint"] = None
        parsed["reason"] = "safety_guard_policy_over_ticket"
    elif (
        parsed["intent"] == "agent"
        and _is_policy_inquiry(q_lower)
        and not _has_explicit_action_submission(q_lower)
    ):
        logger.info("[RouterNode] Safety guard overrode LLM 'agent' -> 'retrieve' for policy inquiry.")
        parsed["intent"] = "retrieve"
        parsed["secondary_intent"] = ""
        parsed["tool_hint"] = None
        parsed["reason"] = "safety_guard_policy_over_agent"
    elif (
        parsed["intent"] == "chat"
        and _is_policy_inquiry(q_lower)
        and any(kw in q_lower for kw in ENTERPRISE_KNOWLEDGE_KEYWORDS)
        and not _is_general_chat_utility(q_lower)
    ):
        logger.info("[RouterNode] Safety guard overrode LLM 'chat' -> 'retrieve' for enterprise policy inquiry.")
        parsed["intent"] = "retrieve"
        parsed["secondary_intent"] = ""
        parsed["tool_hint"] = None
        parsed["reason"] = "safety_guard_policy_over_chat"

    # Deterministic tool_hint backfill if Tier 2 LLM emitted intent="tool" with null tool_hint
    if parsed["intent"] == "tool" and not parsed.get("tool_hint"):
        matched, inferred_hint, _ = _detect_tool_intent(q_lower, query)
        if matched and inferred_hint:
            parsed["tool_hint"] = inferred_hint
        elif any(sym in q_lower for sym in INCIDENT_SYMPTOM_WORDS) or any(
            k in q_lower for k in ("报备", "报修", "报障", "工单", "故障", "反馈", "上报")
        ):
            parsed["tool_hint"] = "create_ticket"

    return parsed, "ok"


async def _classify_with_llm(
    query: str,
    q_lower: str,
    history: List[Tuple[str, str]],
    data_source: Optional[str] = None,
    semantic_top3_labels: Optional[Sequence[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Backward-compatible wrapper returning parsed decision only when status is ``'ok'``."""
    parsed, status = await _classify_with_llm_outcome(
        query=query,
        q_lower=q_lower,
        history=history,
        data_source=data_source,
        semantic_top3_labels=semantic_top3_labels,
    )
    return parsed if status == "ok" else None


# ---------------------------------------------------------------------------
# Tier 3: Enhanced Multi-Turn Deterministic Fallback Engine
# ---------------------------------------------------------------------------


def _classify_deterministic_fallback(
    query: str,
    q_lower: str,
    history: List[Tuple[str, str]],
    amount: Optional[float],
) -> Tuple[str, str, Optional[str], float, str]:
    """Offline / timeout fallback classifier with full multi-turn, amount & domain disambiguation.

    Returns (intent, secondary_intent, tool_hint, confidence, reason).
    """
    # 1. General chat utility (translation, polishing, coding, small talk)
    if _is_general_chat_utility(q_lower):
        return "chat", "", None, 0.90, "general_chat_utility"

    # 2. Compound intent (retrieve + approval / tool)
    comp_primary, comp_secondary, comp_tool = _detect_compound_intent(q_lower, query, amount)
    if comp_primary and comp_secondary:
        return comp_primary, comp_secondary, comp_tool, 0.90, f"compound_{comp_primary}_{comp_secondary}"

    # 2.5 Composite multi-tool ReAct agent intent
    if _detect_multi_tool_agent_intent(q_lower, query):
        return "agent", "", None, 0.88, "composite_multi_tool_agent"

    # 3. Multi-turn follow-up resolution (inheritance or intent shift across 6 turns)
    mt_intent, mt_tool, mt_reason = _infer_multi_turn_intent(query, q_lower, history)
    if mt_intent:
        return mt_intent, "", mt_tool, 0.84, mt_reason

    # 4. Natural tool execution (employee, inventory, ticket, email)
    tool_matched, tool_hint, _ = _detect_tool_intent(q_lower, query)
    if tool_matched:
        return "tool", "", tool_hint, 0.85, f"natural_tool_{tool_hint or 'generic'}"

    # 5. Dynamic purchase amount & approval vs small purchase
    approval_matched, _ = _detect_approval_intent(q_lower, query, amount)
    if approval_matched:
        return "approval", "", None, 0.88, "dynamic_amount_or_approval"

    if (
        amount is not None
        and 0 < amount <= APPROVAL_THRESHOLD_RMB
        and not _is_policy_inquiry(q_lower)
        and any(w in q_lower for w in ("采购", "购买", "申购", "买", "下单"))
    ):
        return "tool", "", "create_purchase", 0.84, "small_purchase_auto_tool"

    if amount is None and _detect_purchase_without_amount(q_lower):
        return "tool", "", "create_purchase", 0.84, "purchase_missing_amount_slot_clarification"

    # 6. Symptom-only hardware/network fault statement -> empathetic chat without auto retrieval/inventory
    if _is_symptom_only_hardware_fault(q_lower):
        return "chat", "", None, 0.90, "symptom_only_fault_chat"

    # 7. Enterprise policy & knowledge retrieval
    if _is_policy_inquiry(q_lower) or any(kw in q_lower for kw in ENTERPRISE_KNOWLEDGE_KEYWORDS):
        return "retrieve", "", None, 0.82, "enterprise_domain_knowledge"

    # 8. Default for non-enterprise conversational queries: chat (removed blind len >= 4 -> retrieve)
    return "chat", "", None, 0.70, "default_general_chat"


# ---------------------------------------------------------------------------
# Main LangGraph Router Node Entrypoint
# ---------------------------------------------------------------------------


_ROUTING_METHOD_TIER_MAP: Dict[str, str] = {
    "explicit_state_intent": "tier_0_override",
    "metadata_override": "tier_0_override",
    "metadata_react_mode": "tier_0_override",
    "explicit_tool_calls": "tier_0_override",
    "empty_query_guard": "tier_0_override",
    "slash_command": "tier_1_directive",
    "data_source_directive": "tier_1_directive",
    "slot_clarification_resume": "tier_1_guard",
    "deterministic_guard": "tier_1_guard",
    "semantic_router": "tier_1_5_semantic",
    "llm_contextual": "tier_2_llm",
    "llm_clarify_route": "tier_2_llm",
    "fallback_contextual_rules": "tier_3_fallback",
}


def _was_previous_turn_clarify_route(
    messages: Sequence[BaseMessage],
    metadata: Dict[str, Any],
) -> bool:
    """Checks whether the immediately preceding turn emitted a clarify_route prompt."""
    if bool(metadata.get("clarify_route")):
        return True
    if len(messages) <= 1:
        return False
    for msg in reversed(messages[:-1]):
        if isinstance(msg, AIMessage):
            return is_clarify_route_message(getattr(msg, "content", ""))
        if isinstance(msg, HumanMessage):
            break
    return False


def _infer_routing_tier(routing_method: str) -> str:
    """Maps a routing_method string to its canonical cognitive tier identifier."""
    return _ROUTING_METHOD_TIER_MAP.get(routing_method, "tier_1_guard")


def _classify_router_sub_scenario(text_lower: str) -> Optional[str]:
    """Lightweight sub-scenario classifier within IT/enterprise policies for drift detection."""
    if not text_lower:
        return None
    if any(k in text_lower for k in ("sla", "故障分级", "响应时间", "解决时间", "恢复时间")) or re.search(
        r"(?<![a-z0-9])p[0-4](?![a-z0-9])", text_lower
    ):
        return "sla_matrix"
    if any(k in text_lower for k in ("备用机", "借用", "借机", "借一台", "借个", "外借", "续借", "归还", "临时设备", "押金", "超期", "数据擦除")):
        return "device_borrowing"
    if any(k in text_lower for k in ("vpn", "ztna", "零信任", "mfa", "多因素", "域账号", "密码", "开源协议", "gpl", "agpl", "密钥", "trufflehog")):
        return "access_security"
    if any(
        k in text_lower
        for k in (
            "入职设备", "标准配置", "配发", "配备", "分配设备", "设备分配", "发什么设备",
            "领什么设备", "标配", "新员工", "入职", "ui工程师", "ux工程师", "研发工程师",
            "开发机", "换新周期",
        )
    ):
        return "onboarding_matrix"
    if any(s in text_lower for s in _PURE_SYMPTOM_WORDS) or any(
        v in text_lower for v in ("修复", "维修", "修理", "检修", "报修", "报障", "工位网络")
    ):
        return "hardware_fault_repair"
    return None


def _detect_turn_topic_drift(
    query: str,
    q_lower: str,
    history: List[Tuple[str, str]],
    intent: str,
    secondary_intent: str,
    tool_hint: Optional[str],
) -> Tuple[bool, str]:
    """Detects turn-level intent/scenario drift relative to recent history (internal metadata only)."""
    if not history:
        return False, ""

    prior_user_texts = [text for role, text in history[-6:] if role == "user"]
    if not prior_user_texts:
        return False, ""

    prior_combined_lower = "\n".join(text.lower() for _, text in history[-6:])
    prior_was_hypothetical = any(
        any(h in u.lower() for h in _HYPOTHETICAL_ROLE_FRAMING_WORDS)
        for u in prior_user_texts
    )
    prior_was_policy = (
        prior_was_hypothetical
        or any(_is_policy_inquiry(u.lower()) for u in prior_user_texts)
        or "[rag answer]" in prior_combined_lower
        or "依据制度" in prior_combined_lower
        or any(
            w in prior_combined_lower
            for w in ("标准配置", "配发标准", "审批矩阵", "报销标准", "差旅标准", "借用期限", "sla")
        )
    )

    # 1. Policy/hypothetical consultation -> personal hardware/network fault
    is_personal_fault = _is_symptom_only_hardware_fault(q_lower) or (
        any(sym in q_lower for sym in _PURE_SYMPTOM_WORDS)
        and not _is_policy_inquiry(q_lower)
        and not _has_policy_question_cue(q_lower)
    )
    if prior_was_policy and is_personal_fault:
        return True, "policy_to_personal_fault"

    # 2. Policy/hypothetical consultation -> standalone operational action (non-compound)
    if prior_was_policy and intent in ("tool", "approval", "agent") and not secondary_intent:
        is_short_elliptical_submit = len(query.strip()) <= 12 and any(
            p in q_lower
            for p in ("提交一个", "提一个吧", "提交吧", "帮我提交", "那就申请", "帮我申请", "发起审批", "提交审批", "下单吧")
        )
        if prior_was_hypothetical or not is_short_elliptical_submit:
            return True, "policy_to_operational_action"

    # 3. Scenario drift across retrieve / chat turns
    if intent in ("retrieve", "chat"):
        onboarding_role_cues = (
            "入职", "新员工", "新人", "岗位", "角色", "职级", "工程师", "设计师",
            "标准配置", "配发", "配备", "分配", "开发机", "标配",
        )
        if prior_was_hypothetical and not any(c in q_lower for c in onboarding_role_cues):
            return True, "scenario_drift"

        last_user_lower = prior_user_texts[-1].lower()
        prev_sub = _classify_router_sub_scenario(last_user_lower)
        curr_sub = _classify_router_sub_scenario(q_lower)
        is_anaphoric_followup = (
            any(p in query for p in ("它", "这个", "那个", "该", "上述", "前述", "他", "她"))
            or len(query.strip()) <= 10
            or q_lower.startswith(("那", "那么", "如果超过", "要是超过", "还有"))
        )
        if prev_sub and curr_sub and prev_sub != curr_sub and not is_anaphoric_followup:
            return True, "scenario_drift"

        # Cross-domain non-followup shift
        domain_buckets = (
            ("HR", ("年假", "病假", "产假", "婚假", "事假", "考勤", "打卡", "绩效", "试用期", "离职")),
            ("FINANCE", ("报销", "差旅", "住宿", "发票", "纳税人识别号", "税号", "餐补", "打车")),
            ("PROCUREMENT", ("采购", "供应商", "比价", "招标", "合同", "验收")),
            ("SECURITY", ("保密", "密级", "绝密", "机密", "脱敏", "公有云大模型")),
            ("CS", ("客服", "客诉", "退款", "赔偿", "赔付", "售后")),
            ("IT", ("备用机", "vpn", "ztna", "mfa", "sla", "故障", "显示器", "电脑", "入职设备")),
        )
        prev_doms = {d for d, kws in domain_buckets if any(k in last_user_lower for k in kws)}
        curr_doms = {d for d, kws in domain_buckets if any(k in q_lower for k in kws)}
        if prev_doms and curr_doms and not prev_doms.intersection(curr_doms) and not is_anaphoric_followup:
            return True, "scenario_drift"

    return False, ""


def _build_route_result(
    intent: str,
    metadata: Dict[str, Any],
    *,
    secondary_intent: str = "",
    routing_method: str,
    confidence: float,
    reason: str,
    tool_hint: Optional[str] = None,
    normalized_query: Optional[str] = None,
    slash_command: Optional[str] = None,
    data_source_resolved: Optional[str] = None,
    parsed_amount: Optional[float] = None,
    preserve_pending_slots: bool = False,
    preserve_context: bool = False,
    topic_drift_detected: bool = False,
    drift_reason: str = "",
    symptom_only_fault: bool = False,
    tier: Optional[str] = None,
    fallback_triggered: bool = False,
    conversation_summary: Optional[str] = None,
    semantic_top3: Optional[List[str]] = None,
    semantic_shadow: Optional[Dict[str, Any]] = None,
    semantic_decision: Optional[Dict[str, Any]] = None,
    clarify_route: bool = False,
    clarify_candidates: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Constructs standardized AgentState update returned by router_node."""
    updated_meta = dict(metadata)
    pending_escape_drift = str(updated_meta.pop("_slot_escape_drift_reason", "") or "").strip()
    # Clear per-turn execution flags and stale retrieval/drift telemetry so reused LangGraph threads stay isolated
    for stale_key in (
        "tool_executed",
        "tool_output",
        "approval_executed",
        "approval_result",
        "slot_clarification_needed",
        "slot_clarification_question",
        "missing_slots",
        "escalate_to_approval",
        "escalate_to_ticket_confirm",
        "ticket_drafts",
        "ticket_confirm_call_ids",
        "ticket_confirm_cancelled",
        "ticket_confirm_result",
        "ticket_confirm_expired",
        "ticket_confirm_request_id",
        "ticket_applicant",
        "react_active",
        "react_halted",
        "halt_reason",
        "agent_draft_answer",
        "circuit_breaker_tripped",
        "validation_exhausted",
        "_retrieval_pass_1_done",
        "retrieval_retried",
        "rewritten_query",
        "sub_queries",
        "detected_domains",
        "domain_weights",
        "rewrite_method",
        "short_query_bypass",
        "coreference_resolved",
        "anchor_topic",
        "hyde_enabled",
        "hyde_method",
        "hyde_domain",
        "hyde_cache_hit",
        "hyde_latency_ms",
        "hyde_unified_pass",
        "extracted_tool_args",
        "extracted_purchase_args",
        "answer_kind",
        "topic_drift_detected",
        "drift_reason",
        "symptom_only_fault",
        "semantic_top3",
        "semantic_shadow",
        "semantic_decision",
        "clarify_route",
        "clarify_candidates",
        "_hard_case_events",
    ):
        updated_meta.pop(stale_key, None)
    for dynamic_key in [k for k in updated_meta.keys() if str(k).startswith("ticket_confirm_")]:
        updated_meta.pop(dynamic_key, None)
    if not preserve_pending_slots:
        updated_meta.pop("pending_slot_tool", None)
        updated_meta.pop("pending_slots", None)
        updated_meta.pop("slot_clarification_attempts", None)
    if pending_escape_drift and not preserve_pending_slots and not drift_reason:
        topic_drift_detected = True
        drift_reason = pending_escape_drift
    updated_meta["routing_method"] = routing_method
    updated_meta["routing_confidence"] = round(confidence, 3)
    updated_meta["routing_reason"] = reason
    updated_meta["topic_drift_detected"] = bool(topic_drift_detected)
    if drift_reason:
        updated_meta["drift_reason"] = drift_reason
    updated_meta["symptom_only_fault"] = bool(symptom_only_fault)
    if secondary_intent:
        updated_meta["secondary_intent"] = secondary_intent
    else:
        updated_meta.pop("secondary_intent", None)

    if tool_hint:
        updated_meta["tool_hint"] = tool_hint
    else:
        updated_meta.pop("tool_hint", None)

    if normalized_query is not None:
        updated_meta["normalized_query"] = normalized_query
    if slash_command:
        updated_meta["slash_command"] = slash_command
    else:
        updated_meta.pop("slash_command", None)
    if data_source_resolved:
        updated_meta["resolved_data_source"] = data_source_resolved
    else:
        updated_meta.pop("resolved_data_source", None)
    if parsed_amount is not None:
        updated_meta["parsed_purchase_amount"] = parsed_amount
    else:
        updated_meta.pop("parsed_purchase_amount", None)

    if semantic_top3:
        updated_meta["semantic_top3"] = list(semantic_top3)
    if semantic_shadow is not None:
        updated_meta["semantic_shadow"] = dict(semantic_shadow)
    if semantic_decision is not None:
        updated_meta["semantic_decision"] = dict(semantic_decision)
    if clarify_route:
        updated_meta["clarify_route"] = True
        if clarify_candidates:
            updated_meta["clarify_candidates"] = list(clarify_candidates)

    resolved_tier = tier or _infer_routing_tier(routing_method)
    try:
        record_routing_event(
            intent=intent,
            tier=resolved_tier,
            routing_method=routing_method,
            confidence=confidence,
            secondary_intent=secondary_intent,
            fallback_triggered=fallback_triggered,
        )
    except Exception as exc:
        logger.debug("[RouterNode] Cognitive telemetry hook skipped: %s", exc)

    out: Dict[str, Any] = {
        "intent": intent,
        "secondary_intent": secondary_intent,
        "metadata": updated_meta,
        "current_step": "routed",
        "agent_steps": 0,
        "token_budget_used": 0,
        "tool_call_hashes": [],
        "tool_retry_count": 0,
        "retrieval_retry_count": 0,
        "ticket_drafts": [],
    }
    if not preserve_context:
        out["context"] = []
    if conversation_summary:
        out["conversation_summary"] = conversation_summary
    return out


async def router_node(state: AgentState) -> Dict[str, Any]:
    """Hybrid Cognitive Intent Router Node for LangGraph State Machine.

    Routes execution to 'retrieve', 'tool', 'approval', or 'chat' (with optional
    compound 'secondary_intent' of 'tool' or 'approval' after 'retrieve').
    """
    result = await _router_node_core(state)
    existing_summary = str(state.get("conversation_summary") or "").strip()
    if existing_summary:
        result.setdefault("conversation_summary", existing_summary)
    return result


async def _router_node_core(state: AgentState) -> Dict[str, Any]:
    """Core routing implementation with per-turn drift annotation and stale context reset."""
    route_out = await _router_node_dispatch(state)
    messages = list(state.get("messages", []))
    raw_query = str(getattr(messages[-1], "content", "")).strip() if messages else ""
    out_meta = dict(route_out.get("metadata") or {})
    routing_method = str(out_meta.get("routing_method") or "")
    eff_query = str(out_meta.get("normalized_query") or raw_query).strip()
    eff_q_lower = eff_query.lower()

    raw_hard_cases = out_meta.pop("_hard_case_events", None)
    pending_hard_cases: List[Dict[str, Any]] = (
        list(raw_hard_cases) if isinstance(raw_hard_cases, list) else []
    )

    if routing_method not in ("explicit_state_intent", "metadata_override", "slot_clarification_resume", "empty_query_guard"):
        history = _extract_recent_history(messages, max_turns=MAX_CONTEXT_TURNS)
        is_symptom = bool(out_meta.get("symptom_only_fault")) or (
            route_out.get("intent") == "chat" and _is_symptom_only_hardware_fault(eff_q_lower)
        )
        preserved_clar_drift = str(out_meta.get("drift_reason") or "").strip()
        if preserved_clar_drift in (
            "slot_clarification_escape",
            "slot_clarification_cancelled",
            "slot_clarification_loop_cap",
        ):
            drifted, d_reason = True, preserved_clar_drift
        elif routing_method in ("slash_command", "data_source_directive") and inspect_pending_clarification_sync(
            messages, state.get("metadata")
        ) is not None:
            drifted, d_reason = True, "slot_clarification_escape"
        else:
            drifted, d_reason = _detect_turn_topic_drift(
                eff_query,
                eff_q_lower,
                history,
                str(route_out.get("intent") or "chat"),
                str(route_out.get("secondary_intent") or ""),
                out_meta.get("tool_hint"),
            )
        out_meta["symptom_only_fault"] = is_symptom
        out_meta["topic_drift_detected"] = bool(drifted)
        if d_reason:
            out_meta["drift_reason"] = d_reason
        else:
            out_meta.pop("drift_reason", None)
        if d_reason in ("slot_clarification_escape", "slot_clarification_cancelled"):
            pending_hard_cases.append(
                {
                    "query": eff_query or raw_query,
                    "signal_type": "slot_clarification_escape_or_cancelled",
                    "predicted_label": _canonical_route_label(
                        str(route_out.get("intent") or ""),
                        out_meta.get("tool_hint"),
                    ),
                    "predicted_method": routing_method,
                    "confidence": out_meta.get("routing_confidence"),
                }
            )
        route_out["metadata"] = out_meta
    elif "_hard_case_events" in out_meta:
        route_out["metadata"] = out_meta

    if pending_hard_cases:
        in_meta = state.get("metadata") or {}
        sess_id = str(in_meta.get("session_id") or out_meta.get("session_id") or "").strip() or None
        msg_id = str(in_meta.get("message_id") or out_meta.get("message_id") or "").strip() or None
        for ev in pending_hard_cases:
            try:
                enqueue_hard_case(
                    query=str(ev.get("query") or eff_query or raw_query),
                    signal_type=str(ev.get("signal_type") or ""),
                    predicted_label=ev.get("predicted_label"),
                    predicted_method=ev.get("predicted_method"),
                    confidence=ev.get("confidence"),
                    session_id=sess_id,
                    message_id=msg_id,
                )
            except Exception as exc:
                logger.debug("[RouterNode] Hard-case enqueue skipped cleanly: %s", exc)
    return route_out


async def _router_node_dispatch(state: AgentState) -> Dict[str, Any]:
    """Dispatches routing decision across Tier 0/1/2/3 without drift post-processing."""
    metadata: Dict[str, Any] = dict(state.get("metadata") or {})

    # ------------------------------------------------------------------
    # Tier 0: Explicit Overrides & Structured AIMessage tool_calls
    # ------------------------------------------------------------------
    current_step = str(state.get("current_step") or "").strip().lower()
    explicit_intent = str(state.get("intent") or "").strip().lower()
    if explicit_intent in TIER0_OVERRIDE_INTENTS and current_step != "completed":
        return _build_route_result(
            explicit_intent,
            metadata,
            secondary_intent=str(state.get("secondary_intent") or ""),
            routing_method="explicit_state_intent",
            confidence=1.0,
            reason="state_intent_override",
            preserve_context=(explicit_intent == "generate"),
        )

    override_intent = str(metadata.get("override_intent") or "").strip().lower()
    if override_intent in TIER0_OVERRIDE_INTENTS:
        return _build_route_result(
            override_intent,
            metadata,
            secondary_intent=str(metadata.get("override_secondary_intent") or ""),
            routing_method="metadata_override",
            confidence=1.0,
            reason="metadata_override_intent",
            preserve_context=(override_intent == "generate"),
        )

    if metadata.get("react_mode") is True:
        return _build_route_result(
            "agent",
            metadata,
            routing_method="metadata_react_mode",
            confidence=1.0,
            reason="explicit_react_mode",
        )

    messages = list(state.get("messages", []))
    if messages:
        last_msg = messages[-1]
        tool_calls = getattr(last_msg, "tool_calls", None)
        if tool_calls:
            return _build_route_result(
                "tool",
                metadata,
                routing_method="explicit_tool_calls",
                confidence=1.0,
                reason="ai_message_tool_calls",
            )
        raw_query = str(getattr(last_msg, "content", "")).strip()
    else:
        raw_query = ""

    if not raw_query:
        return _build_route_result(
            "chat",
            metadata,
            routing_method="empty_query_guard",
            confidence=1.0,
            reason="empty_input",
        )

    history = _extract_recent_history(messages, max_turns=MAX_CONTEXT_TURNS)

    # ------------------------------------------------------------------
    # Tier 1A: Deterministic /Slash Commands & @DataSource Directives (0ms)
    # ------------------------------------------------------------------
    slash_cmd, after_slash = _parse_slash_command(raw_query, metadata)
    if slash_cmd:
        clean_q = after_slash or raw_query
        clean_lower = clean_q.lower()
        amount = parse_purchase_amount(clean_q)

        if slash_cmd == "help":
            return _build_route_result(
                "chat",
                metadata,
                routing_method="slash_command",
                confidence=1.0,
                reason="slash_help",
                normalized_query=clean_q,
                slash_command="help",
            )

        if slash_cmd in ("kb", "search", "rag"):
            comp_p, comp_s, comp_t = _detect_compound_intent(clean_lower, clean_q, amount)
            return _build_route_result(
                "retrieve",
                metadata,
                secondary_intent=comp_s or "",
                routing_method="slash_command",
                confidence=1.0,
                reason="slash_kb",
                tool_hint=comp_t,
                normalized_query=after_slash or clean_q,
                slash_command="kb",
                parsed_amount=amount,
            )

        if slash_cmd == "ticket":
            return _build_route_result(
                "tool",
                metadata,
                routing_method="slash_command",
                confidence=1.0,
                reason="slash_ticket",
                tool_hint="create_ticket",
                normalized_query=after_slash or clean_q,
                slash_command="ticket",
            )

        if slash_cmd == "audit":
            # Distinguish read-only pending approval inspection vs initiating a new approval request
            has_submit_cue = (
                (amount is not None and amount > 0)
                or any(w in clean_lower for w in ("采购", "购买", "申请", "提交", "发起", "大额", "macbook", "服务器"))
            )
            is_read_only = (not after_slash) or (
                any(w in clean_lower for w in AUDIT_READ_ONLY_KEYWORDS) and not has_submit_cue
            )
            if is_read_only:
                return _build_route_result(
                    "chat",
                    metadata,
                    routing_method="slash_command",
                    confidence=1.0,
                    reason="slash_audit_status",
                    normalized_query=after_slash or "查看待审批单据状态",
                    slash_command="audit_status",
                )
            return _build_route_result(
                "approval",
                metadata,
                routing_method="slash_command",
                confidence=1.0,
                reason="slash_audit_submit",
                normalized_query=after_slash or clean_q,
                slash_command="audit_submit",
                parsed_amount=amount,
            )

    # Check @data_source directive from PromptBar metadata or inline @ tag
    resolved_source, query = _extract_data_source(raw_query, metadata)
    q_lower = query.lower()
    amount = parse_purchase_amount(query)

    if resolved_source == "db_mysql":
        comp_p, comp_s, comp_t = _detect_compound_intent(q_lower, query, amount)
        if comp_p and comp_s:
            return _build_route_result(
                comp_p,
                metadata,
                secondary_intent=comp_s,
                routing_method="data_source_directive",
                confidence=0.98,
                reason="data_source_mysql_compound",
                tool_hint=comp_t,
                normalized_query=query,
                data_source_resolved="db_mysql",
                parsed_amount=amount,
            )
        _, detected_hint, _ = _detect_tool_intent(q_lower, query)
        if not detected_hint:
            if any(w in q_lower for w in ("员工", "同事", "部门", "职级", "电话", "邮箱", "联系方式")):
                detected_hint = "query_employee"
            elif any(w in q_lower for w in ("工单", "故障", "报修", "报备", "反馈", "掉线", "卡顿", "很卡", "借用", "特批", "验收", "客诉")):
                detected_hint = "create_ticket"
            else:
                detected_hint = "query_inventory"
        return _build_route_result(
            "tool",
            metadata,
            routing_method="data_source_directive",
            confidence=0.98,
            reason="data_source_db_mysql",
            tool_hint=detected_hint,
            normalized_query=query,
            data_source_resolved="db_mysql",
            parsed_amount=amount,
        )

    if resolved_source == "erp_sap":
        if _is_policy_inquiry(q_lower) and not _has_explicit_action_submission(q_lower):
            return _build_route_result(
                "retrieve",
                metadata,
                routing_method="data_source_directive",
                confidence=0.95,
                reason="data_source_erp_policy_inquiry",
                normalized_query=query,
                data_source_resolved="erp_sap",
                parsed_amount=amount,
            )
        comp_p, comp_s, comp_t = _detect_compound_intent(q_lower, query, amount)
        if comp_p and comp_s:
            return _build_route_result(
                comp_p,
                metadata,
                secondary_intent=comp_s,
                routing_method="data_source_directive",
                confidence=0.98,
                reason="data_source_erp_compound",
                tool_hint=comp_t,
                normalized_query=query,
                data_source_resolved="erp_sap",
                parsed_amount=amount,
            )
        app_matched, _ = _detect_approval_intent(q_lower, query, amount)
        if app_matched:
            return _build_route_result(
                "approval",
                metadata,
                routing_method="data_source_directive",
                confidence=0.98,
                reason="data_source_erp_approval",
                normalized_query=query,
                data_source_resolved="erp_sap",
                parsed_amount=amount,
            )
        erp_tool_hint = (
            "create_purchase"
            if (_detect_purchase_without_amount(q_lower) or (any(w in q_lower for w in ("采购", "下单", "申购")) and amount is not None))
            else "query_inventory"
        )
        return _build_route_result(
            "tool",
            metadata,
            routing_method="data_source_directive",
            confidence=0.96,
            reason="data_source_erp_tool",
            tool_hint=erp_tool_hint,
            normalized_query=query,
            data_source_resolved="erp_sap",
            parsed_amount=amount,
        )

    if resolved_source == "kb_all":
        comp_p, comp_s, comp_t = _detect_compound_intent(q_lower, query, amount)
        return _build_route_result(
            "retrieve",
            metadata,
            secondary_intent=comp_s or "",
            routing_method="data_source_directive",
            confidence=0.98,
            reason="data_source_kb_all",
            tool_hint=comp_t,
            normalized_query=query,
            data_source_resolved="kb_all",
            parsed_amount=amount,
        )

    # ------------------------------------------------------------------
    # Tier 1A-bis: Active Multi-Turn Missing-Slot Clarification Continuation / Escape
    # ------------------------------------------------------------------
    clar_res = await aresolve_clarification_or_escape(
        messages=messages,
        metadata=metadata,
        current_query=query,
        detect_tool_fn=_detect_tool_intent,
        detect_approval_fn=_detect_approval_intent,
        detect_purchase_fn=_detect_purchase_without_amount,
        is_policy_fn=_is_policy_inquiry,
        is_chitchat_fn=_is_pure_chitchat,
        is_general_chat_fn=_is_general_chat_utility,
        is_symptom_fn=_is_symptom_only_hardware_fault,
        parse_amount_fn=parse_purchase_amount,
    )
    clar_status = str(clar_res.get("status") or "none")
    if clar_status == "pure_cancel":
        return _build_route_result(
            "chat",
            metadata,
            routing_method="deterministic_guard",
            confidence=0.98,
            reason="slot_clarification_cancelled",
            normalized_query=query,
            preserve_pending_slots=False,
            topic_drift_detected=True,
            drift_reason="slot_clarification_cancelled",
        )
    if clar_status == "escape":
        query = str(clar_res.get("effective_query") or query).strip() or query
        q_lower = query.lower()
        amount = parse_purchase_amount(query)
        for stale_clar_key in (
            "pending_slot_tool",
            "pending_slots",
            "slot_clarification_attempts",
            "slot_clarification_needed",
            "slot_clarification_question",
            "missing_slots",
        ):
            metadata.pop(stale_clar_key, None)
        metadata["_slot_escape_drift_reason"] = str(
            clar_res.get("drift_reason") or "slot_clarification_escape"
        )
    elif clar_status == "resume":
        pending_tool = str(clar_res["pending_tool"])
        prior_turns = list(clar_res.get("prior_user_turns") or [])
        if pending_tool in ("create_purchase", "approval"):
            merged_amounts = merge_purchase_amounts_across_turns(prior_turns + [query])
            merged_total = merged_amounts.get("total_price")
            if isinstance(merged_total, (int, float)) and merged_total > APPROVAL_THRESHOLD_RMB:
                return _build_route_result(
                    "approval",
                    metadata,
                    routing_method="slot_clarification_resume",
                    confidence=0.97,
                    reason="slot_clarification_purchase_over_threshold",
                    normalized_query=query,
                    parsed_amount=float(merged_total),
                    preserve_pending_slots=True,
                )
            return _build_route_result(
                "tool",
                metadata,
                routing_method="slot_clarification_resume",
                confidence=0.97,
                reason="slot_clarification_purchase_continue",
                tool_hint="create_purchase",
                normalized_query=query,
                parsed_amount=float(merged_total) if isinstance(merged_total, (int, float)) else None,
                preserve_pending_slots=True,
            )
        return _build_route_result(
            "tool",
            metadata,
            routing_method="slot_clarification_resume",
            confidence=0.97,
            reason=f"slot_clarification_continue_{pending_tool}",
            tool_hint=pending_tool,
            normalized_query=query,
            parsed_amount=amount,
            preserve_pending_slots=True,
        )

    # ------------------------------------------------------------------
    # Tier 1B: Fast Deterministic Guardrails for Unambiguous Cases (0ms)
    # ------------------------------------------------------------------
    disabled_rules = parse_disabled_rules()

    if "pure_chitchat" not in disabled_rules and _is_pure_chitchat(query):
        return _build_route_result(
            "chat",
            metadata,
            routing_method="deterministic_guard",
            confidence=0.99,
            reason="pure_chitchat_guard",
            normalized_query=query,
        )

    if "general_chat_utility" not in disabled_rules and _is_general_chat_utility(q_lower):
        return _build_route_result(
            "chat",
            metadata,
            routing_method="deterministic_guard",
            confidence=0.95,
            reason="general_chat_utility",
            normalized_query=query,
        )

    # Compound explicit two-step intent (e.g. "核对采购制度标准，并提交审批")
    if "compound_intent" not in disabled_rules:
        comp_primary, comp_secondary, comp_tool = _detect_compound_intent(q_lower, query, amount)
        if comp_primary and comp_secondary:
            return _build_route_result(
                comp_primary,
                metadata,
                secondary_intent=comp_secondary,
                routing_method="deterministic_guard",
                confidence=0.95,
                reason=f"compound_{comp_primary}_{comp_secondary}",
                tool_hint=comp_tool,
                normalized_query=query,
                parsed_amount=amount,
            )

    # Composite multi-tool ReAct agent requests (e.g. "先查一下张伟的邮箱，再查一下MacBook库存")
    if "multi_tool_agent" not in disabled_rules and _detect_multi_tool_agent_intent(q_lower, query):
        return _build_route_result(
            "agent",
            metadata,
            routing_method="deterministic_guard",
            confidence=0.95,
            reason="composite_multi_tool_agent",
            normalized_query=query,
            parsed_amount=amount,
        )

    # High-confidence explicit tool commands (e.g. "创建工单", "发邮件", "查询员工张伟")
    tool_matched, tool_hint, tool_high_conf = _detect_tool_intent(
        q_lower,
        query,
        disabled_rules=disabled_rules,
    )
    if tool_matched and tool_high_conf:
        return _build_route_result(
            "tool",
            metadata,
            routing_method="deterministic_guard",
            confidence=0.96,
            reason=f"explicit_tool_{tool_hint or 'generic'}",
            tool_hint=tool_hint,
            normalized_query=query,
            parsed_amount=amount,
        )

    # High-confidence explicit high-value purchase approval (> 5,000 RMB or explicit approval trigger)
    # Protected: approval_intent & approval_threshold_veto cannot be disabled.
    approval_matched, approval_high_conf = _detect_approval_intent(q_lower, query, amount)
    if approval_matched and approval_high_conf:
        return _build_route_result(
            "approval",
            metadata,
            routing_method="deterministic_guard",
            confidence=0.96,
            reason="explicit_or_high_value_approval",
            normalized_query=query,
            parsed_amount=amount,
        )

    # Explicit purchase request without price/budget -> route to create_purchase for polite slot clarification
    if "purchase_without_amount" not in disabled_rules and amount is None and _detect_purchase_without_amount(q_lower):
        return _build_route_result(
            "tool",
            metadata,
            routing_method="deterministic_guard",
            confidence=0.94,
            reason="explicit_purchase_without_amount",
            tool_hint="create_purchase",
            normalized_query=query,
        )

    # Symptom-only personal hardware/network fault -> empathetic chat (no auto retrieve/inventory)
    if "symptom_only_fault" not in disabled_rules and _is_symptom_only_hardware_fault(q_lower):
        return _build_route_result(
            "chat",
            metadata,
            routing_method="deterministic_guard",
            confidence=0.93,
            reason="symptom_only_fault_chat",
            normalized_query=query,
            symptom_only_fault=True,
        )

    # Elliptical borrow request following a recent device/fault turn -> create_ticket
    if "elliptical_borrow" not in disabled_rules and _is_elliptical_borrow_request(q_lower, history):
        return _build_route_result(
            "tool",
            metadata,
            routing_method="deterministic_guard",
            confidence=0.92,
            reason="elliptical_borrow_ticket",
            tool_hint="create_ticket",
            normalized_query=query,
        )

    llm_enabled = bool(getattr(settings, "ROUTER_LLM_ENABLED", True))

    # High-confidence unambiguous SOP / enterprise policy inquiry (0ms deterministic shortcut)
    if (
        "explicit_policy_inquiry" not in disabled_rules
        and _is_policy_inquiry(q_lower)
        and not _has_explicit_action_submission(q_lower)
    ):
        if any(kw in q_lower for kw in ENTERPRISE_KNOWLEDGE_KEYWORDS):
            return _build_route_result(
                "retrieve",
                metadata,
                routing_method="deterministic_guard",
                confidence=0.95,
                reason="explicit_policy_inquiry",
                normalized_query=query,
                parsed_amount=amount,
            )

    # ------------------------------------------------------------------
    # Tier 1.5: Optional Semantic Embedding Router (Shadow / Active)
    # ------------------------------------------------------------------
    prev_was_clarify = _was_previous_turn_clarify_route(messages, metadata)
    sem_decision: Optional[SemanticDecision] = None
    semantic_shadow_payload: Optional[Dict[str, Any]] = None
    semantic_decision_payload: Optional[Dict[str, Any]] = None
    semantic_top3_zh: Optional[List[str]] = None
    llm_semantic_top3_hint: Optional[List[str]] = None
    hard_case_events: List[Dict[str, Any]] = []

    if bool(getattr(settings, "SEMANTIC_ROUTER_ENABLED", False)):
        sem_decision = await aroute_semantic(query)
        shadow_mode = bool(getattr(settings, "SEMANTIC_ROUTER_SHADOW", True))
        if sem_decision is not None:
            if sem_decision.status in ("ambiguous", "miss"):
                hard_case_events.append(
                    {
                        "query": query,
                        "signal_type": "semantic_ambiguous_or_miss",
                        "predicted_label": sem_decision.label,
                        "predicted_method": f"semantic_{sem_decision.scorer}",
                        "confidence": sem_decision.calibrated_confidence,
                    }
                )
            if shadow_mode:
                # Shadow mode records telemetry only and never alters routing or LLM input.
                semantic_shadow_payload = sem_decision.to_shadow_dict()
            else:
                semantic_decision_payload = sem_decision.to_shadow_dict()
                semantic_top3_zh = list(sem_decision.top3_zh_labels)
                if sem_decision.status == "hit" and sem_decision.intent:
                    hit_intent = sem_decision.intent
                    hit_tool_hint = sem_decision.tool_hint
                    if _is_symptom_only_hardware_fault(q_lower) and hit_intent != "chat":
                        logger.info(
                            "[RouterNode] Tier 1.5 semantic hit '%s' skipped for symptom-only hardware fault.",
                            sem_decision.label,
                        )
                    elif hit_intent in ("tool", "approval", "agent") and (
                        _is_policy_inquiry(q_lower) and not _has_explicit_action_submission(q_lower)
                    ):
                        logger.info(
                            "[RouterNode] Tier 1.5 semantic hit '%s' skipped for policy inquiry.",
                            sem_decision.label,
                        )
                    elif hit_intent == "approval" and amount is not None and 0 < amount <= APPROVAL_THRESHOLD_RMB:
                        logger.info(
                            "[RouterNode] Tier 1.5 semantic hit '%s' skipped for small purchase amount (%.2f <= %.2f).",
                            sem_decision.label,
                            amount,
                            APPROVAL_THRESHOLD_RMB,
                        )
                    elif (
                        hit_intent == "tool"
                        and hit_tool_hint == "create_purchase"
                        and amount is not None
                        and amount > APPROVAL_THRESHOLD_RMB
                    ):
                        logger.info(
                            "[RouterNode] Tier 1.5 semantic hit '%s' skipped for high-value purchase amount (%.2f > %.2f).",
                            sem_decision.label,
                            amount,
                            APPROVAL_THRESHOLD_RMB,
                        )
                    elif hit_intent == "tool" and hit_tool_hint not in VALID_TOOL_HINTS:
                        logger.warning(
                            "[RouterNode] Tier 1.5 semantic hit '%s' has invalid tool_hint=%r; falling through to Tier 2.",
                            sem_decision.label,
                            hit_tool_hint,
                        )
                    else:
                        return _build_route_result(
                            hit_intent,
                            metadata,
                            routing_method="semantic_router",
                            confidence=sem_decision.calibrated_confidence,
                            reason=(
                                f"Tier 1.5 semantic router hit "
                                f"({sem_decision.label}, s1={sem_decision.s1:.3f}, margin={sem_decision.margin:.3f})"
                            ),
                            tool_hint=hit_tool_hint if hit_intent == "tool" else None,
                            normalized_query=query,
                            parsed_amount=amount,
                            tier="tier_1_5_semantic",
                            fallback_triggered=False,
                            semantic_top3=semantic_top3_zh,
                            semantic_decision=semantic_decision_payload,
                        )
                elif sem_decision.status == "ambiguous":
                    llm_semantic_top3_hint = semantic_top3_zh

    # ------------------------------------------------------------------
    # Tier 2: Lightweight Non-Thinking LLM Contextual Classifier (6 turns)
    # ------------------------------------------------------------------
    llm_decision, llm_status = await _classify_with_llm_outcome(
        query=query,
        q_lower=q_lower,
        history=history,
        data_source=resolved_source,
        semantic_top3_labels=llm_semantic_top3_hint,
    )
    if llm_status == "ok" and llm_decision is not None:
        llm_canon = _canonical_route_label(
            llm_decision["intent"],
            llm_decision["tool_hint"],
        )
        if (
            sem_decision is not None
            and sem_decision.head_label
            and llm_canon is not None
            and llm_canon != sem_decision.head_label
        ):
            hard_case_events.append(
                {
                    "query": query,
                    "signal_type": "llm_head_disagreement",
                    "predicted_label": llm_canon,
                    "predicted_method": "llm_contextual",
                    "confidence": llm_decision["confidence"],
                }
            )
        llm_res = _build_route_result(
            llm_decision["intent"],
            metadata,
            secondary_intent=llm_decision["secondary_intent"],
            routing_method="llm_contextual",
            confidence=llm_decision["confidence"],
            reason=llm_decision["reason"],
            tool_hint=llm_decision["tool_hint"],
            normalized_query=query,
            parsed_amount=amount,
            tier="tier_2_llm",
            fallback_triggered=False,
            semantic_top3=semantic_top3_zh,
            semantic_shadow=semantic_shadow_payload,
            semantic_decision=semantic_decision_payload,
        )
        if hard_case_events:
            llm_res["metadata"]["_hard_case_events"] = hard_case_events
        return llm_res

    if (
        llm_status in ("parse_error", "low_confidence")
        and bool(getattr(settings, "ROUTER_CLARIFY_ENABLED", False))
        and not prev_was_clarify
    ):
        if sem_decision is not None and sem_decision.top3_zh_labels and semantic_shadow_payload is None:
            clarify_candidates = list(sem_decision.top3_zh_labels[:2])
        else:
            clarify_candidates = list(DEFAULT_CLARIFY_OPTIONS)
        clarify_conf = float(llm_decision["confidence"]) if llm_decision is not None else 0.0
        clarify_res = _build_route_result(
            "chat",
            metadata,
            routing_method="llm_clarify_route",
            confidence=clarify_conf,
            reason=f"Tier 2 low-confidence/parse-error clarification ({llm_status})",
            normalized_query=query,
            parsed_amount=amount,
            tier="tier_2_llm",
            fallback_triggered=False,
            semantic_top3=semantic_top3_zh,
            semantic_shadow=semantic_shadow_payload,
            semantic_decision=semantic_decision_payload,
            clarify_route=True,
            clarify_candidates=clarify_candidates,
        )
        if hard_case_events:
            clarify_res["metadata"]["_hard_case_events"] = hard_case_events
        return clarify_res

    # ------------------------------------------------------------------
    # Tier 3: Enhanced Multi-Turn Deterministic Contextual Fallback
    # ------------------------------------------------------------------
    fb_intent, fb_secondary, fb_tool, fb_conf, fb_reason = _classify_deterministic_fallback(
        query=query,
        q_lower=q_lower,
        history=history,
        amount=amount,
    )
    fb_res = _build_route_result(
        fb_intent,
        metadata,
        secondary_intent=fb_secondary,
        routing_method="fallback_contextual_rules",
        confidence=fb_conf,
        reason=fb_reason,
        tool_hint=fb_tool,
        normalized_query=query,
        parsed_amount=amount,
        tier="tier_3_fallback",
        fallback_triggered=llm_enabled,
        semantic_top3=semantic_top3_zh,
        semantic_shadow=semantic_shadow_payload,
        semantic_decision=semantic_decision_payload,
    )
    if hard_case_events:
        fb_res["metadata"]["_hard_case_events"] = hard_case_events
    return fb_res

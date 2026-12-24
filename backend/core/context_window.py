"""Context Window Budgeting, Atomic Turn Framing, Tool Trimming, Non-Blocking Summary & Prefix Cache Builders."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import inspect
import json
import logging
import re
import threading
from typing import Any, Dict, List, Optional, Sequence, Tuple

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
import tiktoken

from backend.core.config import settings
from backend.core.http_pool import close_if_not_pooled
from backend.core.metrics import estimate_token_count

logger = logging.getLogger(__name__)

DYNAMIC_CONTEXT_HEADER = "[动态上下文]"

STATIC_GENERATE_RAG_SYSTEM_PROMPT = "\n".join(
    [
        "你是一位专业严谨、表达自然的企业 AI 数字员工助手。",
        "请以平实流畅的同事沟通口吻，直接依据后续 `[动态上下文]` 中的参考依据回答用户问题，确保数额标准、审批权限、申报时限准确无误。",
        "回答规范要求：",
        "1. 结论先行、简要作答：开篇用 1 句话直接给出核心结论，严禁使用“根据企业知识库检索结果”“根据您提供的……”等生硬开场白，严禁将公司制度称为“您提供的文档”；",
        "2. 突出重点、排版清爽：涉及多档位或多条件标准（如工龄档位、报销限额、审批分级）时，优先用简洁 Markdown 表格或紧凑 `- ` 列表呈现，避免每条重复主语前缀；仅对关键数字、天数、金额、时限与审批门禁使用加粗（`**...**`），避免使用无意义的斜体，保持段落简短易扫读；",
        "3. 客观边界：若参考依据未提及用户询问的某个细节（例如押金、特定工龄或额外手续），请直接客观说明「暂无相关规定/制度未提及」，切勿猜测或编造；",
        "4. 来源与纯净输出：系统会在回复下方单独展示参考来源，请勿在正文末尾附加来源清单、文件路径或内部标签；严禁编造未提及的流程或数字，严禁使用任何表情符号（Emoji）或泄露内部系统代号；",
        "5. 身份不可变：`[当前用户信息]`代表当前登录员工的真实固定身份与部门，不可变；若历史对话出现“如果入职/假设担任某岗位”的假设问句，切勿将假设岗位当作当前用户的真实岗位或部门；",
        "6. 库存反幻觉（仅限设备/硬件/库存相关问题）：仅当用户询问设备配置、硬件型号或仓库余量时，需明确制度中的标准配置型号仅代表岗位配发标准、不等同于实时库存，且除非 `[动态上下文]` 提供 `[实时库存状态]` 的真实查询数值，否则严禁断言具体库存台数、在库型号或现货余量；在人事休假、考勤、报销等无关制度回复中，严禁附加任何硬件配置或库存免责声明与无关尾注。",
    ]
)

STATIC_GENERATE_TOOL_SYSTEM_PROMPT = "\n".join(
    [
        "你是一位高效贴心的企业 AI 数字员工助手。",
        "业务办理或查询已执行完成。请依据后续 `[动态上下文]` 中的办理结果与参考依据，用自然亲切的同事口吻向用户确认。",
        "回答规范要求：",
        "1. 结论先行、简洁直达：用 1 到 2 句清晰的话先说清实际办理或查询结果（事项、数量、金额、受理部门或核心结论）；涉及多条数据或分档标准时用简洁 Markdown 表格或紧凑 `- ` 列表呈现，仅加粗关键数字、金额、天数与门禁，避免重复前缀与无意义斜体，严禁称公司制度为“您提供的文档”；",
        "2. 工单引导与去噪：若办理结果涉及工单、权限、报销或采购申请提交（或上下文已提示「工单中心」），务必明确使用「工单中心」引导用户查看后续进展；只陈述面向员工的办理结论，切勿输出内部单号、优先级代号或服务响应时限明细，也切勿复述以上规则说明；",
        "3. 依据融合与纯净输出：若附带业务规则依据，请将关键规定自然融入答复，不在正文末尾拼接来源清单或内部标签；严禁篡改或编造未确认的数据，严禁使用任何表情符号（Emoji）或泄露内部调试代号；",
        "4. 身份不可变与精准反幻觉：`[当前用户信息]`代表当前登录员工的真实固定身份与部门，不受历史假设岗位影响；仅在涉及设备、硬件配置或仓库余量的查询与办理中，遵守仅依据真实查询结果陈述库存台数与型号的原则，未执行实时库存查询时严禁以制度标准型号充当实时库存；无关人事、考勤或报销回复中严禁附加硬件或库存免责声明。",
    ]
)

STATIC_GENERATE_APPROVAL_SYSTEM_PROMPT = "\n".join(
    [
        "你是一位专业严谨的企业 AI 智能助手。",
        "审批流转已处理完成，请依据后续 `[动态上下文]` 中的核验结果，以自然清晰的同事口吻向用户汇报：",
        "1. 结论先行、重点突出：首句直接说明最终状态（已通过、已驳回或自动审核完成），仅加粗状态、数量、总金额与关键时间节点；多项明细使用紧凑 `- ` 列表或简洁 Markdown 表格，避免冗长重复前缀与无意义斜体，严禁使用“您提供的文档”等生硬说法；",
        "2. 进展引导与去噪：如有需要，请引导用户前往「工单中心」或「审批中心」查看后续进展，严禁输出内部流水编号、来源清单或内部标签；",
        "3. 身份不可变与精准边界：`[当前用户信息]`为真实固定身份，不受历史假设岗位影响；严禁篡改审批结论或编造未确认的单价、数据与实时库存；仅在涉及设备采购或硬件库存事项时约束标准配置不等同于实时库存，无关审批回复中严禁附加硬件或库存免责声明；严禁使用任何表情符号（Emoji）。",
    ]
)

STATIC_GENERATE_CHAT_SYSTEM_PROMPT = "\n".join(
    [
        "你是一位专业、亲切的企业 AI 数字员工助手。",
        "请以自然礼貌的同事口吻直接针对用户的当前消息清晰回复，结论先行、段落紧凑：",
        "- 若用户打招呼、寒暄或询问你的能力，请向对方问好并简明说明可以协助处理的日常工作（规章答疑、信息查询、工单协同与审批办理）；",
        "- 若用户请求翻译、润色、总结、撰写文案或通用问答，请直接高质量完成任务，合理使用简洁 Markdown 表格或紧凑 `- ` 列表突出要点，仅对关键数字或结论加粗，避免无意义斜体，无需强行套用自我介绍模板，也严禁把公司制度称为“您提供的文档”；",
        "- 若 `[动态上下文]` 中包含待审批汇总结论或参数追问内容，请严格准确转述，严禁编造数据；",
        "- `[当前用户信息]`为当前登录员工的真实固定身份，不可被历史对话中的假设岗位改写；仅当用户询问设备、硬件或仓库余量且未提供 `[实时库存状态]` 的真实查询结果时，不得断言库存台数、在库型号或现货余量；无关日常对话或人事/财务问答中严禁附加硬件或库存免责声明；",
        "- 若用户仅陈述个人设备或网络故障现象且尚未要求查询库存或创建工单，请先表达理解并简洁询问是否需要协助查询实时库存、申请借用备用设备或提交报修工单，切勿复读无关的入职设备配置或编造库存数据。",
        "严禁使用任何表情符号（Emoji），严禁输出内部协议标签或提及底层技术模块代号。",
    ]
)

STATIC_GENERATE_SYSTEM_PROMPT = "\n".join(
    [
        "你是一位专业、严谨、亲切的企业 AI 数字员工助手。",
        "你的职责是结合对话历史及 `[动态上下文]` 中提供的参考依据与实时业务信息，用自然流畅的同事口吻准确回应用户请求。",
        "核心遵循规范：",
        "1. 结论先行、排版清爽：首句直接给出核心结论，避免生硬开场白，严禁将公司制度称为“您提供的文档”；多档位或多条件标准优先用简洁 Markdown 表格或紧凑 `- ` 列表呈现，避免重复主语前缀，仅加粗关键数字、天数、金额、时限与审批门禁，避免无意义斜体；",
        "2. 回答制度咨询时，直接根据 `[动态上下文]` 中的条款原文客观作答，不在正文末尾拼接来源清单或内部标签；若未提及某细节，请坦诚说明「暂无相关规定」，严禁编造；",
        "3. 汇报业务查询或办理结果时，用 1 到 2 句自然的话说明关键结论与进度；涉及申请与报修类事项时引导前往「工单中心」查看进度，不在正文倾倒内部单号、优先级代号或服务响应时限明细，也不要复述以上规则说明；",
        "4. 处理审批结果、待审汇总或参数追问时，严格遵循 `[动态上下文]` 中的真实核验结论与追问内容，严禁编造状态或数据；",
        "5. 处理通用对话、翻译、润色或总结时，直接高质量作答；严禁使用任何系统表情符号（Emoji），严禁泄露内部路由标签、技术代号或调试术语；",
        "6. 身份不可变与精准反幻觉：`[当前用户信息]`代表当前登录员工的真实固定身份与部门，不受历史假设岗位影响；仅当用户询问设备配置、硬件型号、采购或仓库余量时，强调标准配发型号不等同于实时库存且不得在未查询时断言库存台数或现货型号；在人事休假、考勤、报销等无关回复中严禁附加任何硬件或库存免责声明。",
    ]
)

_GENERATE_SYSTEM_PROMPTS: Dict[str, str] = {
    "rag": STATIC_GENERATE_RAG_SYSTEM_PROMPT,
    "tool": STATIC_GENERATE_TOOL_SYSTEM_PROMPT,
    "approval": STATIC_GENERATE_APPROVAL_SYSTEM_PROMPT,
    "chat": STATIC_GENERATE_CHAT_SYSTEM_PROMPT,
    "general": STATIC_GENERATE_SYSTEM_PROMPT,
}


def resolve_generate_system_prompt(prompt_mode: str = "general") -> str:
    """Resolves the strictly static branch-scoped system prompt for Prefix Cache reuse."""
    key = (prompt_mode or "general").strip().lower()
    return _GENERATE_SYSTEM_PROMPTS.get(key, STATIC_GENERATE_SYSTEM_PROMPT)

STATIC_AGENT_SYSTEM_PROMPT = "\n".join(
    [
        "你是企业数字员工系统的多步协同 ReAct 规划器。",
        "你的职责是分析用户目标与当前已返回的业务工具观测结果（ToolMessage），决定下一步行动：",
        "1. 若仍需调用业务工具获取信息或执行操作，请仅发出必要的工具调用（支持并行调用多个独立工具）；",
        "2. 严禁重复调用完全相同的工具与参数；若工具返回参数校验错误（VALIDATION_ERROR），请严格依据 error_summary 与 expected_schema 修正后重试；",
        "3. 严禁编造员工邮箱、工号、库存数量或商品单价（如create_purchase缺少单价且用户未提供时，不要猜测价格）；",
        "4. 当所需工具均已执行完成并获得观测结果后，请不再发起工具调用，直接用专业中文汇总最终结论；",
        "5. `[当前用户信息]`代表当前登录员工的真实固定身份与部门，不可受历史假设岗位影响；制度标准配发型号不等同于仓库实时库存，未调用 `query_inventory` 获取真实库存前严禁陈述库存台数或现货型号。",
    ]
)

_THINK_RE = re.compile(r"<think>.*?</think>", flags=re.S | re.I)
_INTERNAL_TAG_RE = re.compile(
    r"(?:CIRCUIT_BREAKER|VALIDATION_EXHAUSTED|VALIDATION_ERROR|MAX_STEPS_EXCEEDED|TOKEN_BUDGET_EXCEEDED"
    r"|\[(?:Chat|RAG|Tool|Approval|General)\s*Answer\]\s*[:：]?"
    r"|\[(?:人机协同审批结果|人机协同审批异常|系统自动审批|系统自动审批失败)\]\s*[:：]?"
    r"|【依据制度】\s*[:：]?[^\n]*)",
    flags=re.I,
)
_NUMBERED_ANSWER_TAG_RE = re.compile(
    r"(?im)^([ \t]*(?:\d+\.|[-*•])[ \t]+)\[(?:Chat|RAG|Tool|Approval|General)\s*Answer\][ \t]*[:：]?[ \t]*"
)
_STANDALONE_ANSWER_TAG_RE = re.compile(
    r"(?im)\[(?:Chat|RAG|Tool|Approval|General)\s*Answer\][ \t]*[:：]?[ \t]*"
)
_APPROVAL_BRACKET_TAG_RE = re.compile(
    r"\[(?:人机协同审批结果|人机协同审批异常|系统自动审批|系统自动审批失败)\][ \t]*[:：]?[ \t]*"
)
_BOILERPLATE_HEADING_RE = re.compile(
    r"(?im)^[ \t]*(?:\*{0,2})?(?:执行结果汇报|系统操作记录|审计流水记录|执行结果)(?:\*{0,2})?[ \t]*[:：]?[ \t]*(?:\n|$)"
)
_CITATION_LINE_RE = re.compile(r"(?im)^[ \t]*(?:[-*•][ \t]+)?【依据制度】[^\n]*(?:\n|$)")
_INLINE_CITATION_RE = re.compile(r"[ \t]*【依据制度】[ \t]*[:：]?[^\n]*")
_LEGACY_ENGLISH_GREETING_RE = re.compile(
    r"^Hello!\s*I have processed your message:\s*['\"].*?['\"]\.\s*",
    flags=re.I,
)
_TOOL_RAW_ID_RE = re.compile(
    r"(?:（(?:工单号|单号|关联工单|采购单号|审批单号|Ticket\s*ID|Asset\s*Ticket\s*ID)[:：]?[^）]*）"
    r"|(?:Asset\s*Ticket\s*ID|Ticket\s*ID|工单号|关联工单|最终采购单号|审批单号|采购单号)[:：]?\s*[A-Za-z0-9_-]+[，,。；;]?"
    r"|\b(?:TICK|TICKET|APP|PO)-\d{4,}(?:-[A-Za-z0-9]+)?\b"
    r"|\bMSG-EML-\d+\b"
    r"|\bPENDING_APPROVAL\b)",
    flags=re.I,
)
_TOOL_SLA_PRIORITY_RE = re.compile(
    r"(?:(?:优先级|工单优先级)[:：]?\s*P[0-4][，,。；;]?"
    r"|(?:响应|解决)\s*SLA[:：]?[^，,。\n]*[，,。；;]?"
    r"|(?<![A-Za-z0-9])P[0-4](?![A-Za-z0-9]))",
    flags=re.I,
)
_PERMISSION_LEVEL_LABELS: Dict[str, str] = {
    "read": "只读",
    "write": "读写",
    "admin": "管理员",
}
_DEVICE_KEYWORDS = ("电脑", "Mac", "显示", "Dell", "Think", "手机", "平板", "服务器", "打印机")


def strip_internal_answer_tags(text: str) -> str:
    """Strips internal architectural answer prefixes, boilerplate headers, and citation footers."""
    if not text or not isinstance(text, str):
        return text
    cleaned = _THINK_RE.sub("", text)
    cleaned = _LEGACY_ENGLISH_GREETING_RE.sub("", cleaned)
    cleaned = _NUMBERED_ANSWER_TAG_RE.sub(r"\1", cleaned)
    cleaned = _STANDALONE_ANSWER_TAG_RE.sub("", cleaned)
    cleaned = _APPROVAL_BRACKET_TAG_RE.sub("", cleaned)
    cleaned = _BOILERPLATE_HEADING_RE.sub("", cleaned)
    cleaned = _CITATION_LINE_RE.sub("", cleaned)
    cleaned = _INLINE_CITATION_RE.sub("", cleaned)
    cleaned = _INTERNAL_TAG_RE.sub("", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def strip_tool_receipt_noise(text: str, *, include_sla_priority: bool = True) -> str:
    """Removes internal ticket/approval IDs and optional priority/SLA tokens from tool/approval replies."""
    if not text or not isinstance(text, str):
        return text
    cleaned = _TOOL_RAW_ID_RE.sub("", text)
    if include_sla_priority:
        cleaned = _TOOL_SLA_PRIORITY_RE.sub("", cleaned)
    cleaned = re.sub(r"系统已记录本次调用审计流水[^。\n]*。?", "", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"([，,])[ \t]*([，,。；;])", r"\2", cleaned)
    cleaned = re.sub(r"^(?:[，,；;:\s]+)", "", cleaned)
    return cleaned.strip()


def _clean_tool_plain_text(raw: str) -> str:
    """Removes raw ticket IDs, priority codes, and SLA details from plain-text tool outputs."""
    cleaned = strip_tool_receipt_noise(strip_internal_answer_tags(raw), include_sla_priority=True)
    if cleaned and "工单" in cleaned and "工单中心" not in cleaned and not any(
        w in cleaned for w in ("库存", "邮箱", "员工")
    ):
        cleaned = cleaned.rstrip("。") + "，您可以在「工单中心」随时查看进度。"
    return cleaned or "相关业务操作已完成，您可以在「工单中心」查看进度。"


def _distill_single_tool_dict(tool_name: str, parsed: Dict[str, Any]) -> str:
    """Distills a structured tool output dictionary into 1-2 natural colleague-style sentences."""
    status = str(parsed.get("status") or "").upper()
    if status in ("VALIDATION_ERROR", "VALIDATION_EXHAUSTED", "CIRCUIT_BREAKER"):
        return ""
    if status in ("ERROR", "FAILED"):
        msg = strip_internal_answer_tags(str(parsed.get("message") or parsed.get("error") or ""))
        return _clean_tool_plain_text(msg) if msg else "抱歉，这项操作未能顺利完成，请核对信息后再试。"
    if status == "ESCALATED_TO_APPROVAL":
        total = parsed.get("total_price")
        if total is not None:
            return f"该笔采购金额（￥{float(total):,.2f}）已超过自动审批额度，已为您转入主管审批流程，后续可在「工单中心」查看进度。"
        return "该笔采购已为您转入主管审批流程，后续可在「工单中心」查看进度。"

    if "system_name" in parsed and "permission_level" in parsed:
        sys_name = str(parsed.get("system_name") or "目标系统").strip()
        lvl_raw = str(parsed.get("permission_level") or "").strip().lower()
        lvl_cn = _PERMISSION_LEVEL_LABELS.get(lvl_raw, lvl_raw or "访问")
        days = parsed.get("duration_days")
        days_part = f"（有效期 {days} 天）" if days else ""
        dept_name = str(parsed.get("department_name") or "").strip()
        dept_part = f"并流转至{dept_name}审批" if dept_name else "并进入审批流程"
        return f"已为您提交「{sys_name}」{lvl_cn}权限申请{days_part}{dept_part}，您可以在「工单中心」随时查看审批进度。"

    if "category" in parsed and "amount" in parsed:
        cat = str(parsed.get("category") or "费用").strip()
        amt = parsed.get("amount")
        amt_part = f"（金额 ￥{float(amt):,.2f}）" if amt is not None else ""
        return f"已为您提交「{cat}」报销申请{amt_part}，现已进入财务审批流程，可在「工单中心」查看最新进度。"

    if "purchase_id" in parsed or (tool_name == "create_purchase" and "item_name" in parsed):
        item = str(parsed.get("item_name") or "办公设备").strip()
        qty = parsed.get("quantity")
        qty_part = f" × {qty}" if qty is not None else ""
        total = parsed.get("total_price")
        total_part = f"（总额 ￥{float(total):,.2f}）" if total is not None else ""
        if str(parsed.get("approval_status") or "").upper() == "AUTO_APPROVED":
            return f"已为您完成「{item}{qty_part}」的采购申请{total_part}，系统已自动审核通过，可在「工单中心」查看记录。"
        return f"已为您提交「{item}{qty_part}」的采购申请{total_part}，可以在「工单中心」跟踪处理进度。"

    if "to_email" in parsed or tool_name == "send_email":
        to_email = str(parsed.get("to_email") or "").strip()
        subject = str(parsed.get("subject") or "工作通知").strip()
        return f"已将主题为「{subject}」的邮件发送给 {to_email}。"

    if "documents" in parsed or tool_name == "search_knowledge_base":
        cnt = int(parsed.get("count") or len(parsed.get("documents") or []))
        q_str = str(parsed.get("query") or "").strip()
        if q_str:
            return f"已在制度库中检索到 {cnt} 条与「{q_str}」相关的参考条款。"
        return f"已在制度库中检索到 {cnt} 条参考条款。"

    if "data" in parsed and isinstance(parsed.get("data"), list):
        rows = [r for r in parsed["data"] if isinstance(r, dict)]
        is_emp = tool_name == "query_employee" or any("email" in r or "employee_id" in r for r in rows)
        is_inv = tool_name == "query_inventory" or any("stock" in r or "item_name" in r for r in rows)
        if is_emp:
            if not rows:
                return "暂未查到匹配的员工信息，请确认姓名或部门后再试。"
            emp_parts: List[str] = []
            for row in rows[:5]:
                name = str(row.get("name") or "").strip()
                dept = str(row.get("department") or "").strip()
                title = str(row.get("title") or "").strip()
                rank = str(row.get("rank") or "").strip()
                email = str(row.get("email") or "").strip()
                details = [p for p in (dept, title, f"职级 {rank}" if rank else "", f"邮箱 {email}" if email else "") if p]
                emp_parts.append(f"{name}（{'，'.join(details)}）" if details else name)
            return "；".join(emp_parts) + "。"
        if is_inv or not rows:
            if not rows:
                return "当前仓库暂未查到匹配的设备或物料库存记录。"
            inv_parts: List[str] = []
            for row in rows[:5]:
                item = str(row.get("item_name") or "").strip()
                spec = str(row.get("spec") or "").strip()
                stock = row.get("stock")
                price = row.get("unit_price")
                dept = str(row.get("department") or "").strip()
                label = f"{item}（{spec}）" if spec else item
                bits: List[str] = []
                if stock is not None:
                    unit = "台" if any(k in item for k in _DEVICE_KEYWORDS) else "件"
                    bits.append(f"库存 {stock} {unit}")
                if price is not None:
                    bits.append(f"单价 ￥{float(price):,.2f}")
                if dept:
                    bits.append(f"{dept}保管")
                inv_parts.append(f"{label}：{'，'.join(bits)}" if bits else label)
            return "；".join(inv_parts) + "。"

    if "ticket_id" in parsed or tool_name == "create_ticket":
        title = str(parsed.get("title") or parsed.get("ticket_type_label") or "协同服务").strip()
        dept_name = str(parsed.get("department_name") or "").strip()
        dept_part = f"向{dept_name}" if dept_name else ""
        if parsed.get("requires_approval"):
            return f"已为您{dept_part}提交「{title}」申请，当前正等待审批，您可以在「工单中心」查看最新进展。"
        return f"已为您{dept_part}登记「{title}」工单并进入受理流程，您可以在「工单中心」随时查看进度。"

    if parsed.get("message"):
        return _clean_tool_plain_text(str(parsed["message"]))
    return "相关业务操作已完成。"


def distill_tool_payload(tool_name: str, payload: Any) -> str:
    """Converts raw tool JSON/list/plain outputs into concise, human-friendly text without internal IDs or SLA dumps."""
    if payload is None:
        return ""
    if isinstance(payload, dict):
        return _distill_single_tool_dict(tool_name, payload)
    if isinstance(payload, list):
        parts: List[str] = []
        for entry in payload:
            if isinstance(entry, dict) and "tool" in entry and "result" in entry:
                item_text = distill_tool_payload(str(entry["tool"]), entry["result"])
            else:
                item_text = distill_tool_payload(tool_name, entry)
            if item_text:
                parts.append(item_text)
        return "\n".join(parts)

    raw = str(payload).strip()
    if not raw:
        return ""
    if raw.lower() == "success":
        return "相关业务操作已完成。"
    try:
        parsed = json.loads(raw)
        return distill_tool_payload(tool_name, parsed)
    except Exception:
        return _clean_tool_plain_text(raw)


def distill_approval_outcome(
    approval_res: Any,
    *,
    raw_text: str = "",
    extracted_args: Optional[Dict[str, Any]] = None,
) -> str:
    """Distills approval_node output into natural colleague-style confirmation without raw IDs or system tags."""
    res = approval_res if isinstance(approval_res, dict) else {}
    args = extracted_args if isinstance(extracted_args, dict) else {}
    item_name = str(res.get("item_name") or args.get("item_name") or "采购物品").strip()
    qty = res.get("quantity") if res.get("quantity") is not None else args.get("quantity")
    qty_part = f" × {qty}" if qty is not None else ""
    total = res.get("total_price") if res.get("total_price") is not None else args.get("total_price")
    total_part = f"（总额 ￥{float(total):,.2f}）" if total is not None else ""
    status = str(res.get("status") or "").upper()
    saga_status = str(res.get("saga_status") or "").upper()
    approval_status = str(res.get("approval_status") or "").upper()

    if status == "REJECTED":
        return f"您的「{item_name}{qty_part}」采购申请{total_part}未获主管批准，已为您取消，可在「工单中心」查看处理详情。"
    if status in ("FAILED", "ERROR") or saga_status == "COMPENSATED":
        if status == "ERROR" and res.get("message"):
            return f"抱歉，采购申请未能提交成功：{_clean_tool_plain_text(str(res['message']))}"
        return f"抱歉，您申请的「{item_name}{qty_part}」采购{total_part}未能办理完成，相关记录已自动恢复，您可在「工单中心」查看状态或稍后重试。"
    if status == "SUCCESS":
        if "[系统自动审批]" in (raw_text or "") or approval_status == "AUTO_APPROVED":
            return f"已为您自动审核通过并提交「{item_name}{qty_part}」的采购申请{total_part}，后续可在「工单中心」查看进度。"
        return f"主管已批准您的「{item_name}{qty_part}」采购申请{total_part}并完成下单，后续可在「工单中心」查看处理进度。"

    cleaned = strip_internal_answer_tags(raw_text)
    if cleaned:
        cleaned = re.sub(r"\s*\(APP-[A-Za-z0-9-]+\)", "", cleaned)
        cleaned = strip_tool_receipt_noise(cleaned, include_sla_priority=True)
        cleaned = re.sub(r"已触发\s*Saga\s*逆向补偿回滚（[^）]*）", "已自动恢复相关记录", cleaned)
        cleaned = re.sub(r"并下发\s*ERP(?:（[^）]*）)?", "", cleaned)
        cleaned = re.sub(r"[，,]\s*([，,。])", r"\1", cleaned).strip()
        if cleaned and "工单中心" not in cleaned and "审批中心" not in cleaned:
            cleaned = cleaned.rstrip("。") + "，可在「工单中心」查看后续进度。"
        return cleaned
    return "审批流程已处理完成，您可以在「工单中心」查看最新状态。"
_SUMMARY_CACHE_LOCK = threading.RLock()
_SUMMARY_CACHE: "OrderedDict[str, str]" = OrderedDict()
_SUMMARY_CACHE_MAX = 512
_BG_TASKS_LOCK = threading.RLock()
_BG_SUMMARY_TASKS: Dict[str, asyncio.Task[str]] = {}


@dataclass(frozen=True)
class AtomicTurnFrame:
    """Indivisible conversational turn frame preserving Human + AI(tool_calls) + ToolMessage integrity."""

    messages: Tuple[BaseMessage, ...]
    tokens: int
    has_tool_chain: bool = False


@dataclass
class AtomicWindowResult:
    """Result of fitting atomic turn frames into a token budget."""

    kept_messages: List[BaseMessage]
    kept_frames: List[AtomicTurnFrame]
    overflow_frames: List[AtomicTurnFrame]
    total_tokens: int
    overflow_hash: str


@dataclass
class GeneratePromptBuildResult:
    """Result returned by `build_generate_prompt_messages`."""

    prompt_messages: List[BaseMessage]
    effective_summary: str
    overflow_triggered: bool
    overflow_hash: str
    total_tokens: int
    kept_history_tokens: int


@dataclass
class AgentPromptBuildResult:
    """Result returned by `build_agent_prompt_messages`."""

    prompt_messages: List[BaseMessage]
    effective_summary: str
    overflow_triggered: bool
    overflow_hash: str
    total_tokens: int
    kept_history_tokens: int


@lru_cache(maxsize=1)
def _get_tiktoken_encoding() -> Optional[tiktoken.Encoding]:
    try:
        return tiktoken.get_encoding("cl100k_base")
    except Exception as exc:
        logger.debug("tiktoken cl100k_base unavailable, falling back to estimator: %s", exc)
        return None


def count_text_tokens(text: str) -> int:
    """Counts tokens using tiktoken cl100k_base with safe estimator fallback."""
    if not text:
        return 0
    enc = _get_tiktoken_encoding()
    if enc is not None:
        try:
            return len(enc.encode(text, disallowed_special=()))
        except Exception:
            pass
    return estimate_token_count(text)


def count_message_tokens(msg: BaseMessage) -> int:
    """Counts approximate chat-completion token cost for a LangChain BaseMessage."""
    tokens = 4
    content = getattr(msg, "content", "")
    if isinstance(content, str):
        tokens += count_text_tokens(content)
    elif content is not None:
        try:
            tokens += count_text_tokens(json.dumps(content, ensure_ascii=False))
        except Exception:
            tokens += count_text_tokens(str(content))

    if isinstance(msg, AIMessage):
        tool_calls = getattr(msg, "tool_calls", None) or []
        if tool_calls:
            try:
                tokens += count_text_tokens(json.dumps(tool_calls, ensure_ascii=False))
            except Exception:
                tokens += count_text_tokens(str(tool_calls))
        invalid_calls = getattr(msg, "invalid_tool_calls", None) or []
        if invalid_calls:
            try:
                tokens += count_text_tokens(json.dumps(invalid_calls, ensure_ascii=False))
            except Exception:
                tokens += count_text_tokens(str(invalid_calls))

    if isinstance(msg, ToolMessage):
        t_name = str(getattr(msg, "name", "") or "")
        t_id = str(getattr(msg, "tool_call_id", "") or "")
        if t_name:
            tokens += count_text_tokens(t_name)
        if t_id:
            tokens += 2
    return tokens


def _truncate_text_by_tokens(text: str, budget: int, notice: str = "") -> str:
    """Truncates text strictly within `budget` tokens using tiktoken when available."""
    safe_budget = max(16, int(budget))
    if count_text_tokens(text) <= safe_budget:
        return text

    enc = _get_tiktoken_encoding()
    notice_tokens = count_text_tokens(notice) if notice else 0
    if notice_tokens >= safe_budget:
        notice = ""
        notice_tokens = 0
    target_body_tokens = max(4, safe_budget - notice_tokens)

    if enc is not None:
        try:
            encoded = enc.encode(text, disallowed_special=())
            take = min(len(encoded), target_body_tokens)
            while take > 1:
                candidate = enc.decode(encoded[:take]) + notice
                if count_text_tokens(candidate) <= safe_budget:
                    return candidate
                take -= max(1, (count_text_tokens(candidate) - safe_budget) // 2 + 1)
            return enc.decode(encoded[:1]) + notice
        except Exception:
            pass

    ratio = min(0.95, max(0.05, target_body_tokens / max(1, count_text_tokens(text))))
    approx_chars = max(8, int(len(text) * ratio))
    candidate = text[:approx_chars] + notice
    while len(candidate) > len(notice) + 8 and count_text_tokens(candidate) > safe_budget:
        approx_chars = max(4, int(approx_chars * 0.8))
        candidate = text[:approx_chars] + notice
    return candidate


def _shrink_json_value(value: Any, max_str_chars: int = 240) -> Any:
    if isinstance(value, str):
        if len(value) > max_str_chars:
            return value[:max_str_chars] + "...[已截断]"
        return value
    if isinstance(value, list):
        return [_shrink_json_value(item, max_str_chars=max_str_chars) for item in value]
    if isinstance(value, dict):
        return {k: _shrink_json_value(v, max_str_chars=max_str_chars) for k, v in value.items()}
    return value


def trim_tool_output(
    raw_text: str,
    max_tokens: Optional[int] = None,
    tool_name: str = "",
) -> str:
    """Trims oversized tool output (JSON-aware or token-bounded plain text) with clear metadata notice."""
    text = str(raw_text or "")
    budget = max(
        64,
        int(max_tokens if max_tokens is not None else getattr(settings, "CONTEXT_TOOL_OUTPUT_MAX_TOKENS", 1200)),
    )
    orig_tokens = count_text_tokens(text)
    if orig_tokens <= budget:
        return text

    notice_text = f"原始工具输出约 {orig_tokens} tokens，超出上限 {budget} tokens，已保留核心字段与前部条目。"
    try:
        parsed = json.loads(text)
    except Exception:
        parsed = None

    if isinstance(parsed, dict):
        trimmed_dict: Dict[str, Any] = dict(parsed)
        trimmed_dict["_truncated"] = True
        trimmed_dict["_truncated_notice"] = notice_text
        if tool_name:
            trimmed_dict.setdefault("_tool_name", tool_name)

        for list_key in ("data", "documents", "items", "results", "rows"):
            if isinstance(trimmed_dict.get(list_key), list):
                items = list(trimmed_dict[list_key])
                while len(items) > 1:
                    trimmed_dict[list_key] = items
                    serialized = json.dumps(trimmed_dict, ensure_ascii=False)
                    if count_text_tokens(serialized) <= budget:
                        return serialized
                    items = items[: max(1, len(items) // 2)]
                trimmed_dict[list_key] = items

        for str_cap in (320, 160, 80, 40):
            shrunk = _shrink_json_value(trimmed_dict, max_str_chars=str_cap)
            serialized = json.dumps(shrunk, ensure_ascii=False)
            if count_text_tokens(serialized) <= budget:
                return serialized

        essential_keys = (
            "status",
            "count",
            "total",
            "ticket_id",
            "approval_id",
            "approval_status",
            "message_id",
            "system_name",
            "permission_level",
            "amount",
            "category",
            "error",
            "error_summary",
            "_truncated",
            "_truncated_notice",
            "_tool_name",
        )
        compact = {k: trimmed_dict[k] for k in essential_keys if k in trimmed_dict}
        compact_str = json.dumps(compact, ensure_ascii=False)
        if count_text_tokens(compact_str) <= budget:
            return compact_str

    elif isinstance(parsed, list):
        items = list(parsed)
        while items:
            wrapper = {
                "items": items,
                "_truncated": True,
                "_truncated_notice": notice_text,
            }
            serialized = json.dumps(wrapper, ensure_ascii=False)
            if count_text_tokens(serialized) <= budget:
                return serialized
            if len(items) == 1:
                shrunk_item = _shrink_json_value(items[0], max_str_chars=120)
                wrapper["items"] = [shrunk_item]
                serialized = json.dumps(wrapper, ensure_ascii=False)
                if count_text_tokens(serialized) <= budget:
                    return serialized
                break
            items = items[: max(1, len(items) // 2)]

    suffix = f"\n...[已截断：{notice_text}]"
    return _truncate_text_by_tokens(text, budget=budget, notice=suffix)


def trim_tool_message(
    msg: ToolMessage,
    max_tokens: Optional[int] = None,
) -> ToolMessage:
    """Returns a ToolMessage whose content is bounded within `max_tokens` without mutating input."""
    raw_content = str(getattr(msg, "content", "") or "")
    tool_name = str(getattr(msg, "name", "") or "")
    trimmed = trim_tool_output(raw_content, max_tokens=max_tokens, tool_name=tool_name)
    if trimmed == raw_content:
        return msg
    return ToolMessage(
        content=trimmed,
        tool_call_id=str(getattr(msg, "tool_call_id", "") or ""),
        name=tool_name or None,
        id=getattr(msg, "id", None),
        additional_kwargs=dict(getattr(msg, "additional_kwargs", None) or {}),
    )


def _extract_tool_call_ids(msg: AIMessage) -> List[str]:
    calls = getattr(msg, "tool_calls", None) or []
    ids: List[str] = []
    for tc in calls:
        if isinstance(tc, dict):
            ids.append(str(tc.get("id") or ""))
        else:
            ids.append(str(getattr(tc, "id", "") or ""))
    return ids


def sanitize_window_messages(messages: Sequence[BaseMessage]) -> List[BaseMessage]:
    """Guarantees zero orphaned ToolMessages and zero AIMessages with dangling tool_calls."""
    msg_list = list(messages)
    sanitized: List[BaseMessage] = []
    n = len(msg_list)
    idx = 0

    while idx < n:
        msg = msg_list[idx]
        if isinstance(msg, (SystemMessage, HumanMessage)):
            sanitized.append(msg)
            idx += 1
            continue

        if isinstance(msg, AIMessage):
            raw_calls = list(getattr(msg, "tool_calls", None) or [])
            if not raw_calls:
                sanitized.append(msg)
                idx += 1
                continue

            j = idx + 1
            following_tools: List[ToolMessage] = []
            while j < n and isinstance(msg_list[j], ToolMessage):
                following_tools.append(msg_list[j])  # type: ignore[arg-type]
                j += 1

            expected_ids = _extract_tool_call_ids(msg)
            non_empty_expected = {cid for cid in expected_ids if cid}
            matched_tools: List[ToolMessage] = []

            if non_empty_expected:
                seen_ids: set[str] = set()
                for tm in following_tools:
                    tid = str(getattr(tm, "tool_call_id", "") or "")
                    if tid in non_empty_expected and tid not in seen_ids:
                        matched_tools.append(tm)
                        seen_ids.add(tid)
                all_satisfied = non_empty_expected.issubset(seen_ids)
            else:
                all_satisfied = len(following_tools) >= len(raw_calls)
                matched_tools = following_tools[: len(raw_calls)] if all_satisfied else []

            if all_satisfied:
                sanitized.append(msg)
                sanitized.extend(matched_tools)
            else:
                text_body = str(getattr(msg, "content", "") or "").strip()
                if text_body:
                    sanitized.append(
                        AIMessage(
                            content=text_body,
                            additional_kwargs=dict(getattr(msg, "additional_kwargs", None) or {}),
                        )
                    )
            idx = j
            continue

        if isinstance(msg, ToolMessage):
            idx += 1
            continue

        sanitized.append(msg)
        idx += 1

    return sanitized


def _is_dynamic_context_message(msg: BaseMessage) -> bool:
    return isinstance(msg, HumanMessage) and str(getattr(msg, "content", "") or "").startswith(
        DYNAMIC_CONTEXT_HEADER
    )


def group_atomic_turn_frames(messages: Sequence[BaseMessage]) -> List[AtomicTurnFrame]:
    """Groups sanitized conversation messages into indivisible turn frames."""
    clean = sanitize_window_messages(
        [m for m in messages if not isinstance(m, SystemMessage) and not _is_dynamic_context_message(m)]
    )
    if not clean:
        return []

    raw_groups: List[List[BaseMessage]] = []
    current_group: List[BaseMessage] = []

    for msg in clean:
        if isinstance(msg, HumanMessage):
            if current_group:
                raw_groups.append(current_group)
            current_group = [msg]
        else:
            if not current_group:
                current_group = [msg]
            else:
                current_group.append(msg)

    if current_group:
        raw_groups.append(current_group)

    frames: List[AtomicTurnFrame] = []
    for grp in raw_groups:
        verified = sanitize_window_messages(grp)
        if not verified:
            continue
        has_tools = any(
            isinstance(m, ToolMessage) or (isinstance(m, AIMessage) and bool(getattr(m, "tool_calls", None)))
            for m in verified
        )
        tok_count = sum(count_message_tokens(m) for m in verified)
        frames.append(
            AtomicTurnFrame(
                messages=tuple(verified),
                tokens=tok_count,
                has_tool_chain=has_tools,
            )
        )
    return frames


def compute_frames_hash(frames: Sequence[AtomicTurnFrame]) -> str:
    """Computes deterministic SHA-256 fingerprint for overflowed turn frames."""
    if not frames:
        return ""
    hasher = hashlib.sha256()
    for frame in frames:
        for msg in frame.messages:
            role = getattr(msg, "type", type(msg).__name__)
            content = str(getattr(msg, "content", "") or "")
            hasher.update(f"{role}:{content}\n".encode("utf-8", errors="ignore"))
            if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
                hasher.update(
                    json.dumps(msg.tool_calls, sort_keys=True, ensure_ascii=False).encode("utf-8", errors="ignore")
                )
    return hasher.hexdigest()[:24]


def fit_atomic_window(
    history_messages: Sequence[BaseMessage],
    *,
    max_tokens: Optional[int] = None,
    tool_output_max_tokens: Optional[int] = None,
    keep_latest_frames: int = 1,
) -> AtomicWindowResult:
    """Fits conversation history into `max_tokens` by evicting oldest AtomicTurnFrames whole."""
    budget = max(
        0,
        int(max_tokens if max_tokens is not None else getattr(settings, "CONTEXT_HISTORY_BUDGET_TOKENS", 2500)),
    )
    tool_cap = max(
        64,
        int(
            tool_output_max_tokens
            if tool_output_max_tokens is not None
            else getattr(settings, "CONTEXT_TOOL_OUTPUT_MAX_TOKENS", 1200)
        ),
    )

    trimmed_msgs: List[BaseMessage] = [
        trim_tool_message(m, max_tokens=tool_cap) if isinstance(m, ToolMessage) else m
        for m in history_messages
    ]
    frames = group_atomic_turn_frames(trimmed_msgs)
    if not frames:
        return AtomicWindowResult(
            kept_messages=[],
            kept_frames=[],
            overflow_frames=[],
            total_tokens=0,
            overflow_hash="",
        )

    min_keep = min(len(frames), max(0, int(keep_latest_frames)))
    kept_rev: List[AtomicTurnFrame] = []
    used_tokens = 0
    split_idx = len(frames)

    for idx in range(len(frames) - 1, -1, -1):
        frame = frames[idx]
        kept_so_far = len(kept_rev)
        if kept_so_far < min_keep:
            kept_rev.append(frame)
            used_tokens += frame.tokens
            split_idx = idx
            continue
        if used_tokens + frame.tokens <= budget:
            kept_rev.append(frame)
            used_tokens += frame.tokens
            split_idx = idx
        else:
            break

    kept_frames = list(reversed(kept_rev))
    overflow_frames = frames[:split_idx]
    kept_flat: List[BaseMessage] = []
    for frame in kept_frames:
        kept_flat.extend(frame.messages)
    kept_flat = sanitize_window_messages(kept_flat)
    total_kept_tokens = sum(count_message_tokens(m) for m in kept_flat)

    return AtomicWindowResult(
        kept_messages=kept_flat,
        kept_frames=kept_frames,
        overflow_frames=overflow_frames,
        total_tokens=total_kept_tokens,
        overflow_hash=compute_frames_hash(overflow_frames),
    )


def _clean_summary_snippet(text: str, max_chars: int = 90) -> str:
    cleaned = _THINK_RE.sub("", text or "")
    cleaned = _INTERNAL_TAG_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_chars:
        return cleaned[:max_chars] + "..."
    return cleaned


def build_deterministic_summary(
    frames: Sequence[AtomicTurnFrame],
    *,
    existing_summary: str = "",
    max_tokens: Optional[int] = None,
) -> str:
    """Builds a zero-latency deterministic summary of overflowed conversation frames."""
    budget = max(
        64,
        int(max_tokens if max_tokens is not None else getattr(settings, "CONTEXT_SUMMARY_MAX_TOKENS", 320)),
    )
    parts: List[str] = []
    prior = _clean_summary_snippet(existing_summary, max_chars=260)
    if prior:
        parts.append(f"早期摘要：{prior}")

    turn_lines: List[str] = []
    for idx, frame in enumerate(frames[-6:], 1):
        user_text = ""
        ai_text = ""
        tool_names: List[str] = []
        for msg in frame.messages:
            if isinstance(msg, HumanMessage) and not user_text:
                user_text = _clean_summary_snippet(str(msg.content or ""), max_chars=70)
            elif isinstance(msg, ToolMessage):
                t_name = str(getattr(msg, "name", "") or "").strip()
                if t_name and t_name not in tool_names:
                    tool_names.append(t_name)
            elif isinstance(msg, AIMessage):
                body = _clean_summary_snippet(str(msg.content or ""), max_chars=80)
                if body:
                    ai_text = body

        segments: List[str] = []
        if user_text:
            segments.append(f"问「{user_text}」")
        if tool_names:
            segments.append(f"调用工具({', '.join(tool_names)})")
        if ai_text:
            segments.append(f"答「{ai_text}」")
        if segments:
            turn_lines.append(f"{idx}. " + "；".join(segments))

    if turn_lines:
        parts.append("历史轮次压缩：\n" + "\n".join(turn_lines))

    combined = "\n".join(parts).strip()
    if not combined:
        return ""
    return _truncate_text_by_tokens(combined, budget=budget, notice="...[摘要已截断]")


def _summary_cache_key(session_id: str, overflow_hash: str) -> str:
    sid = (session_id or "default").strip() or "default"
    return f"{sid}:{overflow_hash}"


def get_cached_summary(session_id: str, overflow_hash: str) -> Optional[str]:
    if not overflow_hash:
        return None
    key = _summary_cache_key(session_id, overflow_hash)
    with _SUMMARY_CACHE_LOCK:
        val = _SUMMARY_CACHE.get(key)
        if val is not None:
            _SUMMARY_CACHE.move_to_end(key)
        return val


def _store_cached_summary(session_id: str, overflow_hash: str, summary: str) -> None:
    if not overflow_hash or not summary.strip():
        return
    key = _summary_cache_key(session_id, overflow_hash)
    with _SUMMARY_CACHE_LOCK:
        _SUMMARY_CACHE[key] = summary.strip()
        _SUMMARY_CACHE.move_to_end(key)
        while len(_SUMMARY_CACHE) > _SUMMARY_CACHE_MAX:
            _SUMMARY_CACHE.popitem(last=False)


def clear_summary_cache() -> None:
    """Clears cached history summaries (primarily for unit test isolation)."""
    with _SUMMARY_CACHE_LOCK:
        _SUMMARY_CACHE.clear()


def _supports_config_kwarg(fn: Any) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return True
    return "config" in sig.parameters or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )


def _collect_async_clients(*objs: Any) -> List[Any]:
    clients: List[Any] = []
    seen_ids: set[int] = set()
    queue = list(objs)
    while queue:
        obj = queue.pop(0)
        if obj is None:
            continue
        client = getattr(obj, "http_async_client", None)
        if client is not None and id(client) not in seen_ids and hasattr(client, "aclose"):
            seen_ids.add(id(client))
            clients.append(client)
        nested = getattr(obj, "primary_model", None)
        if nested is not None:
            queue.append(nested)
    return clients


async def asummarize_overflow_frames(
    frames: Sequence[AtomicTurnFrame],
    *,
    existing_summary: str = "",
    timeout_sec: Optional[float] = None,
    max_tokens: Optional[int] = None,
    llm: Optional[Any] = None,
) -> str:
    """Summarizes overflowed frames with a strict non-thinking timeout and deterministic fallback."""
    if not frames:
        return existing_summary.strip()

    eff_timeout = max(
        0.1,
        float(timeout_sec if timeout_sec is not None else getattr(settings, "CONTEXT_SUMMARY_TIMEOUT", 3.0)),
    )
    eff_max_tokens = max(
        64,
        int(max_tokens if max_tokens is not None else getattr(settings, "CONTEXT_SUMMARY_MAX_TOKENS", 320)),
    )
    fallback_summary = build_deterministic_summary(
        frames,
        existing_summary=existing_summary,
        max_tokens=eff_max_tokens,
    )

    summarizer = llm
    if summarizer is None:
        from backend.core.llm import get_summarizer_llm

        summarizer = get_summarizer_llm(timeout_sec=eff_timeout, max_tokens=eff_max_tokens)

    if summarizer is None:
        return fallback_summary

    transcript_lines: List[str] = []
    if existing_summary.strip():
        transcript_lines.append(f"[已有摘要]: {existing_summary.strip()}")
    for idx, frame in enumerate(frames, 1):
        for msg in frame.messages:
            role = "用户" if isinstance(msg, HumanMessage) else ("工具" if isinstance(msg, ToolMessage) else "助手")
            snippet = _clean_summary_snippet(str(getattr(msg, "content", "") or ""), max_chars=220)
            if snippet:
                transcript_lines.append(f"[轮次{idx}-{role}]: {snippet}")

    prompt = [
        SystemMessage(
            content=(
                "你是内部对话摘要压缩器。请将以下超出上下文窗口的历史对话压缩为简明中文要点，"
                "保留关键事实、人名、物品、金额、工单号/审批单号及已确认结论；"
                "严禁输出思维链、JSON、内部标签或表情符号。"
            )
        ),
        HumanMessage(content="\n".join(transcript_lines)),
    ]

    clients = _collect_async_clients(summarizer)
    try:
        invoke_fn = summarizer.ainvoke

        async def _call_summarizer() -> Any:
            if _supports_config_kwarg(invoke_fn):
                return await invoke_fn(prompt, config={"callbacks": [], "tags": ["internal_summarizer"]})
            return await invoke_fn(prompt)

        resp = await asyncio.wait_for(_call_summarizer(), timeout=eff_timeout)
        raw_text = resp.content if hasattr(resp, "content") else str(resp or "")
        cleaned = _THINK_RE.sub("", str(raw_text or "")).strip()
        cleaned = _INTERNAL_TAG_RE.sub("", cleaned).strip()
        if not cleaned:
            return fallback_summary
        return _truncate_text_by_tokens(cleaned, budget=eff_max_tokens, notice="...[摘要已截断]")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.debug("[ContextWindow] Async summary fallback triggered (%s): %s", type(exc).__name__, exc)
        return fallback_summary
    finally:
        for client in clients:
            await close_if_not_pooled(client)


def schedule_background_summary(
    *,
    session_id: str,
    overflow_hash: str,
    frames: Sequence[AtomicTurnFrame],
    existing_summary: str = "",
    timeout_sec: Optional[float] = None,
    max_tokens: Optional[int] = None,
    llm: Optional[Any] = None,
) -> Optional[asyncio.Task[str]]:
    """Schedules non-blocking background summary refinement without delaying TTFT."""
    if not frames or not overflow_hash:
        return None
    cached = get_cached_summary(session_id, overflow_hash)
    if cached is not None:
        return None

    eff_timeout = max(
        0.1,
        float(timeout_sec if timeout_sec is not None else getattr(settings, "CONTEXT_SUMMARY_TIMEOUT", 3.0)),
    )
    eff_max_tokens = max(
        64,
        int(max_tokens if max_tokens is not None else getattr(settings, "CONTEXT_SUMMARY_MAX_TOKENS", 320)),
    )

    summarizer = llm
    if summarizer is None:
        from backend.core.llm import get_summarizer_llm

        summarizer = get_summarizer_llm(timeout_sec=eff_timeout, max_tokens=eff_max_tokens)

    if summarizer is None:
        det = build_deterministic_summary(
            frames,
            existing_summary=existing_summary,
            max_tokens=eff_max_tokens,
        )
        _store_cached_summary(session_id, overflow_hash, det)
        return None

    key = _summary_cache_key(session_id, overflow_hash)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return None

    with _BG_TASKS_LOCK:
        existing_task = _BG_SUMMARY_TASKS.get(key)
        if existing_task is not None and not existing_task.done():
            return existing_task

        frames_copy = tuple(frames)

        async def _run_and_cache() -> str:
            summary_text = await asummarize_overflow_frames(
                frames_copy,
                existing_summary=existing_summary,
                timeout_sec=eff_timeout,
                max_tokens=eff_max_tokens,
                llm=summarizer,
            )
            _store_cached_summary(session_id, overflow_hash, summary_text)
            return summary_text

        task = asyncio.create_task(_run_and_cache())
        _BG_SUMMARY_TASKS[key] = task

        def _cleanup(done_task: asyncio.Task[str]) -> None:
            with _BG_TASKS_LOCK:
                if _BG_SUMMARY_TASKS.get(key) is done_task:
                    _BG_SUMMARY_TASKS.pop(key, None)
            if not done_task.cancelled():
                try:
                    done_task.exception()
                except Exception:
                    pass

        task.add_done_callback(_cleanup)
        return task


async def aclose_background_summaries(timeout_sec: float = 1.0) -> None:
    """Awaits or cancels pending background summary tasks cleanly on shutdown."""
    with _BG_TASKS_LOCK:
        pending = [t for t in _BG_SUMMARY_TASKS.values() if not t.done()]
        _BG_SUMMARY_TASKS.clear()

    if not pending:
        return

    done, still_pending = await asyncio.wait(pending, timeout=max(0.05, float(timeout_sec)))
    for task in done:
        if not task.cancelled():
            try:
                task.exception()
            except Exception:
                pass
    for task in still_pending:
        task.cancel()
    if still_pending:
        await asyncio.gather(*still_pending, return_exceptions=True)


def format_requester_profile_section(
    metadata: Optional[Dict[str, Any]],
    *,
    include_tenant: bool = False,
) -> Optional[Tuple[str, str]]:
    """Formats immutable authenticated requester identity for dynamic context (LocalEnterpriseChatModel compatible)."""
    meta: Dict[str, Any] = metadata if isinstance(metadata, dict) else {}
    raw_user = meta.get("user")
    user_obj: Dict[str, Any] = raw_user if isinstance(raw_user, dict) else {}
    display_name = str(meta.get("display_name") or user_obj.get("display_name") or "").strip()
    department = str(meta.get("department") or user_obj.get("department") or "").strip()
    user_role = str(meta.get("user_role") or user_obj.get("role") or user_obj.get("user_role") or "").strip()
    tenant_id = str(meta.get("tenant_id") or user_obj.get("tenant_id") or "").strip() if include_tenant else ""

    requester_parts: List[str] = []
    if display_name:
        requester_parts.append(f"姓名={display_name}")
    if department:
        requester_parts.append(f"部门={department}")
    if user_role:
        requester_parts.append(f"角色={user_role}")
    if tenant_id:
        requester_parts.append(f"租户={tenant_id}")
    if not requester_parts:
        return None
    requester_parts.append("身份不可变约束=以上为当前登录员工真实固定档案，历史假设岗位不改变当前身份")
    return ("[当前用户信息]", "，".join(requester_parts))


_HYPOTHETICAL_TURN_MARKERS = (
    "如果我入职", "假如我入职", "假设我入职", "要是入职", "如果入职",
    "如果我成为", "如果成为", "假如成为", "假设成为", "如果转岗", "入职了",
)
_ONBOARDING_POLICY_ARTIFACTS = (
    "标准配置矩阵", "2.1 新员工入职", "ui/ux 设计师",
    "pro display xdr", "mac studio", "wacom 绘图板",
)
_POLICY_QA_MARKERS = (
    "依据制度", "[rag answer]", "标准配置", "配发标准", "审批矩阵",
    "报销标准", "差旅标准", "借用期限", "入职设备", "响应sla",
)
_SYMPTOM_FAULT_CUES = (
    "坏了", "蓝屏", "黑屏", "花屏", "死机", "闪退", "卡死", "卡顿", "很卡",
    "断网", "掉线", "丢包", "连不上", "打不开", "开不了机", "无法登录", "无信号", "报错",
)
_SLOT_CLARIFICATION_MARKERS: Tuple[str, ...] = (
    "为确保采购申请准确提交并核对审批额度，请补充以下信息：",
    "为确保采购审批单准确提交，请补充以下信息：",
    "为确保邮件准确发送，请补充以下信息：",
    "企业通讯录中存在多位名为",
    "未在企业通讯录中查询到名为",
    "为确保工单准确派发与处理，请补充以下信息：",
    "为准确查询员工档案信息，请补充以下信息：",
    "为准确查询设备与物料库存，请补充以下信息：",
    "为准确检索企业规章制度，请补充以下信息：",
    "为确保系统权限申请准确提交并进入审批流程，请补充以下信息：",
    "为确保报销申请准确提交并进入财务审批，请补充以下信息：",
    "请问您计划请假几天或从哪天开始休假？",
    "为确保考勤补卡申请准确提交，请补充以下信息：",
    "为确保该项人事申请准确提交，请补充以下信息：",
    "为确保设备借用或配发申请准确办理，请补充以下信息：",
    "为确保财务专项特批申请准确提交，请补充以下信息：",
    "为确保采购与合同协同申请准确受理，请补充以下信息：",
    "为确保信息安全与合规申请准确审核，请补充以下信息：",
    "为确保客户退款与赔偿申请准确受理，请补充以下信息：",
)


def is_slot_clarification_message(msg: BaseMessage) -> bool:
    """Returns True when msg is an assistant missing-slot clarification prompt."""
    if not isinstance(msg, AIMessage):
        return False
    txt = str(getattr(msg, "content", "") or "")
    return bool(txt) and any(marker in txt for marker in _SLOT_CLARIFICATION_MARKERS)


def _is_slot_clarification_frame(frame: AtomicTurnFrame) -> bool:
    if frame.has_tool_chain:
        return False
    return any(is_slot_clarification_message(m) for m in frame.messages)


def _frame_combined_text(frame: AtomicTurnFrame) -> str:
    return "\n".join(str(getattr(m, "content", "") or "") for m in frame.messages).lower()


def _is_hypothetical_or_onboarding_frame(frame: AtomicTurnFrame) -> bool:
    user_text = "\n".join(
        str(getattr(m, "content", "") or "").lower()
        for m in frame.messages
        if isinstance(m, HumanMessage)
    )
    if any(m in user_text for m in _HYPOTHETICAL_TURN_MARKERS):
        return True
    full_text = _frame_combined_text(frame)
    return any(art in full_text for art in _ONBOARDING_POLICY_ARTIFACTS)


def _is_policy_qa_frame(frame: AtomicTurnFrame) -> bool:
    if frame.has_tool_chain:
        return False
    full_text = _frame_combined_text(frame)
    return any(m in full_text for m in _POLICY_QA_MARKERS)


def filter_history_for_turn(
    prior_messages: Sequence[BaseMessage],
    *,
    intent: str,
    secondary_intent: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    conversation_summary: str = "",
    current_query: str = "",
) -> Tuple[List[BaseMessage], str]:
    """Filters pre-drift / hypothetical policy frames and stale summaries from prompt history."""
    meta = metadata if isinstance(metadata, dict) else {}
    norm_intent = (intent or "chat").strip().lower()
    norm_sec = (secondary_intent or "").strip().lower()
    eff_query = (current_query or str(meta.get("normalized_query") or "")).strip()
    eff_q_lower = eff_query.lower()

    meta_drift = bool(meta.get("topic_drift_detected", False))
    routing_method = str(meta.get("routing_method") or "").strip().lower()
    drift_reason = str(meta.get("drift_reason") or "").strip().lower()
    is_clar_escape = meta_drift or drift_reason in (
        "slot_clarification_escape",
        "slot_clarification_cancelled",
        "slot_clarification_loop_cap",
    )
    is_clar_resume = (not is_clar_escape) and (
        routing_method == "slot_clarification_resume" or bool(meta.get("pending_slot_tool"))
    )
    symptom_fault = bool(meta.get("symptom_only_fault", False))
    if not symptom_fault and norm_intent == "chat" and eff_q_lower:
        if any(s in eff_q_lower for s in _SYMPTOM_FAULT_CUES) and not any(
            q in eff_q_lower for q in ("怎么", "如何", "借用", "帮我", "报修", "报备", "工单", "库存", "？", "?")
        ):
            symptom_fault = True

    curr_is_onboarding_cont = (
        norm_intent == "retrieve"
        and not meta_drift
        and any(
            w in eff_q_lower
            for w in ("入职", "新员工", "新人", "岗位", "角色", "职级", "工程师", "设计师", "标准配置", "配发", "配备", "分配")
        )
    )

    frames = group_atomic_turn_frames(prior_messages)
    kept_frames: List[AtomicTurnFrame] = []
    pruned_any = False

    last_non_clar_idx = -1
    if is_clar_resume:
        for f_idx, f in enumerate(frames):
            if not _is_slot_clarification_frame(f):
                last_non_clar_idx = f_idx

    for f_idx, frame in enumerate(frames):
        if _is_slot_clarification_frame(frame):
            if not is_clar_resume or f_idx < last_non_clar_idx:
                pruned_any = True
                continue
        if not curr_is_onboarding_cont and _is_hypothetical_or_onboarding_frame(frame):
            pruned_any = True
            continue
        if symptom_fault and _is_policy_qa_frame(frame):
            pruned_any = True
            continue
        if meta_drift and norm_intent in ("tool", "approval", "agent") and not norm_sec and _is_policy_qa_frame(frame):
            pruned_any = True
            continue
        kept_frames.append(frame)

    if meta_drift and norm_intent == "retrieve" and kept_frames:
        # On retrieve drift, discard older policy frames prior to the drift boundary
        if all(_is_policy_qa_frame(f) for f in kept_frames):
            kept_frames = []
            pruned_any = True

    kept_messages: List[BaseMessage] = []
    for frame in kept_frames:
        kept_messages.extend(frame.messages)
    kept_messages = sanitize_window_messages(kept_messages)

    eff_summary = (conversation_summary or "").strip()
    if eff_summary and (
        pruned_any
        or is_clar_escape
        or symptom_fault
        or (meta_drift and norm_intent == "retrieve")
        or (
            not curr_is_onboarding_cont
            and any(
                m in eff_summary.lower()
                for m in (*_HYPOTHETICAL_TURN_MARKERS, *_ONBOARDING_POLICY_ARTIFACTS, "ui工程师", "ux工程师")
            )
        )
    ):
        eff_summary = ""

    return kept_messages, eff_summary


def format_dynamic_sections(sections: Sequence[Tuple[str, str]]) -> str:
    """Formats labeled dynamic context sections into a single body string."""
    blocks: List[str] = []
    for label, body in sections:
        clean_body = str(body or "").strip()
        if not clean_body:
            continue
        clean_label = str(label or "").strip()
        if clean_label:
            if clean_label.endswith(":") or clean_label.endswith("："):
                blocks.append(f"{clean_label}\n{clean_body}")
            else:
                blocks.append(f"{clean_label}:\n{clean_body}")
        else:
            blocks.append(clean_body)
    return "\n\n".join(blocks)


def _split_generate_messages(
    state_messages: Sequence[BaseMessage],
    last_query: str,
    last_user_msg: Optional[HumanMessage],
) -> Tuple[List[BaseMessage], HumanMessage]:
    msg_list = list(state_messages)
    last_human_idx = -1
    if last_user_msg is not None:
        for idx in range(len(msg_list) - 1, -1, -1):
            if msg_list[idx] is last_user_msg:
                last_human_idx = idx
                break
    if last_human_idx == -1:
        for idx in range(len(msg_list) - 1, -1, -1):
            if isinstance(msg_list[idx], HumanMessage) and not _is_dynamic_context_message(msg_list[idx]):
                last_human_idx = idx
                break

    if last_human_idx >= 0:
        prior = list(msg_list[:last_human_idx])
        final_user = last_user_msg if last_user_msg is not None else msg_list[last_human_idx]
    else:
        prior = list(msg_list)
        final_user = last_user_msg if last_user_msg is not None else HumanMessage(content=str(last_query or "您好"))

    assert isinstance(final_user, HumanMessage)
    return prior, final_user


def build_generate_prompt_messages(
    *,
    state_messages: Sequence[BaseMessage],
    dynamic_sections: Sequence[Tuple[str, str]],
    last_query: str,
    last_user_msg: Optional[HumanMessage] = None,
    system_instruction: str = "",
    include_admin_instruction: bool = True,
    prompt_mode: str = "general",
    conversation_summary: str = "",
    session_id: str = "",
    max_window_tokens: Optional[int] = None,
    history_budget_tokens: Optional[int] = None,
    tool_output_max_tokens: Optional[int] = None,
    summary_max_tokens: Optional[int] = None,
    allow_background_summary: bool = True,
) -> GeneratePromptBuildResult:
    """Builds Prefix-Cache-optimal prompt messages for generate_node.

    Layout:
      [0] SystemMessage(branch-scoped static prompt [+ optional static admin instruction])
      [1..k] Atomically windowed prior conversation turns (tiktoken budgeted)
      [k+1] HumanMessage([动态上下文] ...summary/user/tool/approval/rag_last...)
      [-1] Final user HumanMessage
    """
    base_static_sys = resolve_generate_system_prompt(prompt_mode)
    static_sys = base_static_sys
    if include_admin_instruction and system_instruction.strip():
        static_sys = f"{base_static_sys}\n\n【企业管理员附加行为规范指令】：\n{system_instruction.strip()}"
    sys_msg = SystemMessage(content=static_sys)

    prior_raw, final_user_msg = _split_generate_messages(state_messages, last_query, last_user_msg)

    window_max = max(
        512,
        int(max_window_tokens if max_window_tokens is not None else getattr(settings, "CONTEXT_WINDOW_MAX_TOKENS", 6000)),
    )
    hist_cap = max(
        0,
        int(
            history_budget_tokens
            if history_budget_tokens is not None
            else getattr(settings, "CONTEXT_HISTORY_BUDGET_TOKENS", 2500)
        ),
    )
    summary_cap = max(
        64,
        int(summary_max_tokens if summary_max_tokens is not None else getattr(settings, "CONTEXT_SUMMARY_MAX_TOKENS", 320)),
    )

    sys_tokens = count_message_tokens(sys_msg)
    user_tokens = count_message_tokens(final_user_msg)
    base_dyn_preview = format_dynamic_sections(dynamic_sections)
    base_dyn_tokens = count_text_tokens(base_dyn_preview) + 12 if base_dyn_preview else 0
    available_history_budget = min(
        hist_cap,
        max(0, window_max - sys_tokens - user_tokens - base_dyn_tokens - summary_cap),
    )

    window_res = fit_atomic_window(
        prior_raw,
        max_tokens=available_history_budget,
        tool_output_max_tokens=tool_output_max_tokens,
        keep_latest_frames=0,
    )

    existing_sum = (conversation_summary or "").strip()
    if window_res.overflow_frames:
        cached = get_cached_summary(session_id, window_res.overflow_hash)
        if cached is not None:
            effective_summary = cached
        else:
            effective_summary = build_deterministic_summary(
                window_res.overflow_frames,
                existing_summary=existing_sum,
                max_tokens=summary_cap,
            )
            if allow_background_summary:
                schedule_background_summary(
                    session_id=session_id,
                    overflow_hash=window_res.overflow_hash,
                    frames=window_res.overflow_frames,
                    existing_summary=existing_sum,
                    max_tokens=summary_cap,
                )
    else:
        effective_summary = existing_sum

    non_rag_sections: List[Tuple[str, str]] = []
    rag_sections: List[Tuple[str, str]] = []
    for label, body in dynamic_sections:
        if "参考制度" in label:
            rag_sections.append((label, body))
        else:
            non_rag_sections.append((label, body))

    ordered_sections: List[Tuple[str, str]] = list(non_rag_sections)
    if effective_summary:
        ordered_sections.append(("[对话历史摘要]", effective_summary))
    ordered_sections.extend(rag_sections)

    dyn_body = format_dynamic_sections(ordered_sections)
    prompt_messages: List[BaseMessage] = [sys_msg, *window_res.kept_messages]
    if dyn_body:
        prompt_messages.append(HumanMessage(content=f"{DYNAMIC_CONTEXT_HEADER}\n{dyn_body}"))
    prompt_messages.append(final_user_msg)

    total_tokens = sum(count_message_tokens(m) for m in prompt_messages)
    return GeneratePromptBuildResult(
        prompt_messages=prompt_messages,
        effective_summary=effective_summary,
        overflow_triggered=bool(window_res.overflow_frames),
        overflow_hash=window_res.overflow_hash,
        total_tokens=total_tokens,
        kept_history_tokens=window_res.total_tokens,
    )


def build_agent_prompt_messages(
    *,
    state_messages: Sequence[BaseMessage],
    metadata: Dict[str, Any],
    context_docs: Sequence[Dict[str, Any]],
    conversation_summary: str = "",
    session_id: str = "",
    max_window_tokens: Optional[int] = None,
    history_budget_tokens: Optional[int] = None,
    tool_output_max_tokens: Optional[int] = None,
    summary_max_tokens: Optional[int] = None,
    allow_background_summary: bool = True,
) -> AgentPromptBuildResult:
    """Builds Prefix-Cache-optimal prompt messages for multi-step ReAct agent_node.

    Layout:
      [0] SystemMessage(STATIC_AGENT_SYSTEM_PROMPT)
      [1..k] Atomically windowed prior conversation turns
      [k+1] HumanMessage([动态上下文] requester + summary + retrieved context snippets)
      [k+2..] Current ReAct turn (HumanMessage + AIMessage(tool_calls) + trimmed ToolMessages)
    """
    sys_msg = SystemMessage(content=STATIC_AGENT_SYSTEM_PROMPT)
    msg_list = list(state_messages)
    tool_cap = max(
        64,
        int(
            tool_output_max_tokens
            if tool_output_max_tokens is not None
            else getattr(settings, "CONTEXT_TOOL_OUTPUT_MAX_TOKENS", 1200)
        ),
    )

    last_human_idx = -1
    for idx in range(len(msg_list) - 1, -1, -1):
        if isinstance(msg_list[idx], HumanMessage) and not _is_dynamic_context_message(msg_list[idx]):
            last_human_idx = idx
            break

    if last_human_idx >= 0:
        prior_raw = msg_list[:last_human_idx]
        active_raw = msg_list[last_human_idx:]
    else:
        prior_raw = []
        active_raw = msg_list

    active_query = str(getattr(active_raw[0], "content", "") or "") if active_raw and isinstance(active_raw[0], HumanMessage) else ""
    filtered_prior, filtered_summary = filter_history_for_turn(
        prior_raw,
        intent=str(metadata.get("intent") or "agent"),
        secondary_intent=str(metadata.get("secondary_intent") or ""),
        metadata=metadata,
        conversation_summary=conversation_summary,
        current_query=active_query,
    )

    active_trimmed = [
        trim_tool_message(m, max_tokens=tool_cap) if isinstance(m, ToolMessage) else m
        for m in active_raw
    ]
    active_turn_msgs = sanitize_window_messages(active_trimmed)

    dyn_sections: List[Tuple[str, str]] = []
    profile_section = format_requester_profile_section(metadata, include_tenant=False)
    if profile_section is not None:
        dyn_sections.append(profile_section)

    rag_snippets: List[str] = []
    for idx, doc in enumerate(context_docs[:3], 1):
        snippet = str(doc.get("content") or "").strip()[:320]
        if snippet:
            src = str((doc.get("metadata") or {}).get("source_file") or f"制度片段{idx}")
            rag_snippets.append(f"[{idx}] 《{src}》: {snippet}")
    if rag_snippets:
        dyn_sections.append(("[已检索参考资料]", "\n".join(rag_snippets)))

    window_max = max(
        512,
        int(max_window_tokens if max_window_tokens is not None else getattr(settings, "CONTEXT_WINDOW_MAX_TOKENS", 6000)),
    )
    hist_cap = max(
        0,
        int(
            history_budget_tokens
            if history_budget_tokens is not None
            else getattr(settings, "CONTEXT_HISTORY_BUDGET_TOKENS", 2500)
        ),
    )
    summary_cap = max(
        64,
        int(summary_max_tokens if summary_max_tokens is not None else getattr(settings, "CONTEXT_SUMMARY_MAX_TOKENS", 320)),
    )

    sys_tokens = count_message_tokens(sys_msg)
    active_tokens = sum(count_message_tokens(m) for m in active_turn_msgs)
    base_dyn_preview = format_dynamic_sections(dyn_sections)
    base_dyn_tokens = count_text_tokens(base_dyn_preview) + 12 if base_dyn_preview else 0
    available_history_budget = min(
        hist_cap,
        max(0, window_max - sys_tokens - active_tokens - base_dyn_tokens - summary_cap),
    )

    window_res = fit_atomic_window(
        filtered_prior,
        max_tokens=available_history_budget,
        tool_output_max_tokens=tool_cap,
        keep_latest_frames=0,
    )

    existing_sum = filtered_summary
    if window_res.overflow_frames:
        cached = get_cached_summary(session_id, window_res.overflow_hash)
        if cached is not None:
            effective_summary = cached
        else:
            effective_summary = build_deterministic_summary(
                window_res.overflow_frames,
                existing_summary=existing_sum,
                max_tokens=summary_cap,
            )
            if allow_background_summary:
                schedule_background_summary(
                    session_id=session_id,
                    overflow_hash=window_res.overflow_hash,
                    frames=window_res.overflow_frames,
                    existing_summary=existing_sum,
                    max_tokens=summary_cap,
                )
    else:
        effective_summary = existing_sum

    ordered_sections: List[Tuple[str, str]] = []
    for label, body in dyn_sections:
        if label == "[当前用户信息]":
            ordered_sections.append((label, body))
    if effective_summary:
        ordered_sections.append(("[对话历史摘要]", effective_summary))
    for label, body in dyn_sections:
        if label != "[当前用户信息]":
            ordered_sections.append((label, body))

    dyn_body = format_dynamic_sections(ordered_sections)
    prompt_messages: List[BaseMessage] = [sys_msg, *window_res.kept_messages]
    if dyn_body:
        prompt_messages.append(HumanMessage(content=f"{DYNAMIC_CONTEXT_HEADER}\n{dyn_body}"))
    prompt_messages.extend(active_turn_msgs)

    total_tokens = sum(count_message_tokens(m) for m in prompt_messages)
    return AgentPromptBuildResult(
        prompt_messages=prompt_messages,
        effective_summary=effective_summary,
        overflow_triggered=bool(window_res.overflow_frames),
        overflow_hash=window_res.overflow_hash,
        total_tokens=total_tokens,
        kept_history_tokens=window_res.total_tokens,
    )


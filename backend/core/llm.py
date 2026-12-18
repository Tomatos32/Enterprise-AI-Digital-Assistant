"""Unified Large Language Model (LLM) Factory & OpenAI-Compatible Interface.

Supports:
1. DeepSeek (deepseek-chat / deepseek-reasoner)
2. 通义千问 Qwen / DashScope OpenAI compatible endpoint
3. SiliconFlow 硅基流动
4. Local vLLM / Ollama OpenAI compatible servers
5. Intelligent LocalEnterpriseChatModel fallback for zero-dependency offline runs
"""

import asyncio
from contextlib import suppress
import hashlib
import json
import logging
import re
import threading
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Sequence, Set, Tuple, Type, Union
import httpx

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    InvalidToolCall,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field, SecretStr

from backend.core.config import settings
from backend.core.context_window import (
    distill_approval_outcome,
    distill_tool_payload,
    strip_internal_answer_tags,
)
from backend.core.http_pool import get_async_http_client, get_async_http_client_or_ephemeral
from backend.core.resilience import acquire_subsystem_semaphore, async_retry_with_backoff

logger = logging.getLogger(__name__)


def _normalize_openai_tools(
    tools: Sequence[Union[Dict[str, Any], Type[BaseModel], Callable[..., Any], BaseTool]],
) -> List[Dict[str, Any]]:
    """Converts heterogeneous tool definitions into deterministically sorted OpenAI function schemas."""
    normalized: List[Dict[str, Any]] = []
    for item in tools:
        if isinstance(item, dict):
            if item.get("type") == "function" and isinstance(item.get("function"), dict):
                normalized.append(dict(item))
            elif "name" in item:
                normalized.append({
                    "type": "function",
                    "function": {
                        "name": str(item["name"]),
                        "description": str(item.get("description") or ""),
                        "parameters": item.get("parameters") or {"type": "object", "properties": {}},
                    },
                })
            else:
                normalized.append(convert_to_openai_tool(item))
        else:
            normalized.append(convert_to_openai_tool(item))
    normalized.sort(
        key=lambda tool_def: str(
            (tool_def.get("function") or {}).get("name") or tool_def.get("name") or ""
        )
    )
    return normalized


def _safe_nonneg_int(val: Any) -> int:
    if val is None or isinstance(val, bool):
        return 0
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 0


def _extract_cached_from_usage_dict(usage_dict: Dict[str, Any]) -> int:
    details = usage_dict.get("prompt_tokens_details") or usage_dict.get("input_tokens_details") or {}
    if isinstance(details, dict) and details.get("cached_tokens") is not None:
        return _safe_nonneg_int(details.get("cached_tokens"))
    if usage_dict.get("prompt_cache_hit_tokens") is not None:
        return _safe_nonneg_int(usage_dict.get("prompt_cache_hit_tokens"))
    if usage_dict.get("cached_tokens") is not None:
        return _safe_nonneg_int(usage_dict.get("cached_tokens"))
    return 0


def extract_token_usage(resp_or_chunk: Any) -> Dict[str, int]:
    """Extracts input_tokens, output_tokens, and cached_tokens across OpenAI, LangChain, DeepSeek & Ollama."""
    if resp_or_chunk is None:
        return {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0}

    in_tok = 0
    out_tok = 0
    cached_tok = 0

    usage_meta = (
        resp_or_chunk.get("usage_metadata")
        if isinstance(resp_or_chunk, dict)
        else getattr(resp_or_chunk, "usage_metadata", None)
    )
    if isinstance(usage_meta, dict):
        in_tok = max(in_tok, _safe_nonneg_int(usage_meta.get("input_tokens") or usage_meta.get("prompt_tokens")))
        out_tok = max(out_tok, _safe_nonneg_int(usage_meta.get("output_tokens") or usage_meta.get("completion_tokens")))
        in_details = usage_meta.get("input_token_details") or usage_meta.get("input_tokens_details") or {}
        if isinstance(in_details, dict):
            cached_tok = max(
                cached_tok,
                _safe_nonneg_int(in_details.get("cache_read") or in_details.get("cached_tokens")),
            )
        cached_tok = max(cached_tok, _safe_nonneg_int(usage_meta.get("cached_tokens")))

    resp_meta = (
        resp_or_chunk.get("response_metadata")
        if isinstance(resp_or_chunk, dict)
        else getattr(resp_or_chunk, "response_metadata", None)
    )
    if isinstance(resp_meta, dict):
        for ukey in ("token_usage", "usage"):
            u = resp_meta.get(ukey)
            if isinstance(u, dict):
                in_tok = max(in_tok, _safe_nonneg_int(u.get("prompt_tokens") or u.get("input_tokens")))
                out_tok = max(out_tok, _safe_nonneg_int(u.get("completion_tokens") or u.get("output_tokens")))
                cached_tok = max(cached_tok, _extract_cached_from_usage_dict(u))
        in_tok = max(in_tok, _safe_nonneg_int(resp_meta.get("prompt_eval_count")))
        out_tok = max(out_tok, _safe_nonneg_int(resp_meta.get("eval_count")))
        cached_tok = max(cached_tok, _extract_cached_from_usage_dict(resp_meta))

    if isinstance(resp_or_chunk, dict):
        nested_chunk = resp_or_chunk.get("chunk")
        nested_usage = nested_chunk.get("usage") if isinstance(nested_chunk, dict) else None
        for u in (resp_or_chunk.get("usage"), resp_or_chunk.get("token_usage"), nested_usage):
            if isinstance(u, dict):
                in_tok = max(in_tok, _safe_nonneg_int(u.get("prompt_tokens") or u.get("input_tokens")))
                out_tok = max(out_tok, _safe_nonneg_int(u.get("completion_tokens") or u.get("output_tokens")))
                cached_tok = max(cached_tok, _extract_cached_from_usage_dict(u))

        in_tok = max(
            in_tok,
            _safe_nonneg_int(
                resp_or_chunk.get("prompt_tokens")
                or resp_or_chunk.get("input_tokens")
                or resp_or_chunk.get("prompt_eval_count")
            ),
        )
        out_tok = max(
            out_tok,
            _safe_nonneg_int(
                resp_or_chunk.get("completion_tokens")
                or resp_or_chunk.get("output_tokens")
                or resp_or_chunk.get("eval_count")
            ),
        )
        cached_tok = max(cached_tok, _extract_cached_from_usage_dict(resp_or_chunk))

    return {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cached_tokens": cached_tok,
    }


def _parse_ollama_tool_calls(
    raw_calls: Any,
) -> Tuple[List[ToolCall], List[InvalidToolCall]]:
    """Parses Ollama message.tool_calls into LangChain valid tool_calls and invalid_tool_calls."""
    valid_calls: List[ToolCall] = []
    invalid_calls: List[InvalidToolCall] = []
    if not isinstance(raw_calls, list):
        return valid_calls, invalid_calls

    for idx, call in enumerate(raw_calls):
        if not isinstance(call, dict):
            continue
        raw_fn = call.get("function")
        fn: Dict[str, Any] = raw_fn if isinstance(raw_fn, dict) else call
        name = str(fn.get("name") or call.get("name") or "").strip()
        if not name:
            continue
        call_id = str(call.get("id") or f"call_{name}_{idx}")
        raw_args = fn.get("arguments", {})

        if isinstance(raw_args, dict):
            valid_calls.append(ToolCall(id=call_id, name=name, args=raw_args, type="tool_call"))
        elif isinstance(raw_args, str):
            stripped = raw_args.strip()
            if not stripped:
                valid_calls.append(ToolCall(id=call_id, name=name, args={}, type="tool_call"))
                continue
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, dict):
                    valid_calls.append(ToolCall(id=call_id, name=name, args=parsed, type="tool_call"))
                else:
                    invalid_calls.append(
                        InvalidToolCall(
                            id=call_id,
                            name=name,
                            args=raw_args,
                            error="Tool arguments JSON is not an object",
                            type="invalid_tool_call",
                        )
                    )
            except Exception as exc:
                invalid_calls.append(
                    InvalidToolCall(
                        id=call_id,
                        name=name,
                        args=raw_args,
                        error=str(exc),
                        type="invalid_tool_call",
                    )
                )
    return valid_calls, invalid_calls


class LocalEnterpriseChatModel(BaseChatModel):
    """High-Fidelity Offline Enterprise Assistant Chat Model.

    Inherits from LangChain BaseChatModel to ensure 100% compliance with LangGraph
    StateGraph node execution and event streaming (`on_chat_model_stream`).
    Synthesizes rich domain answers based on RAG context, tool execution, and prompt rules.
    """

    model_name: str = "local-enterprise-agent-v1"
    temperature: float = 0.2
    max_tokens: int = 4096
    streaming: bool = True
    bound_tools: Optional[List[Dict[str, Any]]] = None
    tool_choice: Optional[Any] = None

    @property
    def _llm_type(self) -> str:
        return "local_enterprise_chat"

    def bind_tools(
        self,
        tools: Sequence[Union[Dict[str, Any], Type[BaseModel], Callable[..., Any], BaseTool]],
        *,
        tool_choice: Optional[str] = None,
        **kwargs: Any,
    ) -> "LocalEnterpriseChatModel":
        """Returns a copy of LocalEnterpriseChatModel with normalized tools bound."""
        return self.model_copy(
            update={
                "bound_tools": _normalize_openai_tools(tools),
                "tool_choice": tool_choice,
            }
        )

    def _synthesize_bound_react_message(self, messages: List[BaseMessage]) -> AIMessage:
        """Deterministic offline ReAct planner for bound-tool multi-step execution."""
        last_human_idx = -1
        query = ""
        for idx, msg in enumerate(messages):
            if isinstance(msg, HumanMessage) or getattr(msg, "type", "") == "human":
                last_human_idx = idx
                query = str(msg.content)

        turn_tool_msgs: List[ToolMessage] = [
            m for m in messages[last_human_idx + 1 :] if isinstance(m, ToolMessage)
        ]
        bound_names = {
            str(t.get("function", {}).get("name") or "")
            for t in (self.bound_tools or [])
            if isinstance(t, dict) and isinstance(t.get("function"), dict)
        }

        # Halt cleanly if circuit breaker or validation exhaustion occurred
        for tm in turn_tool_msgs:
            txt = str(tm.content)
            if "CIRCUIT_BREAKER" in txt or "VALIDATION_EXHAUSTED" in txt:
                return AIMessage(
                    content=self._summarize_turn_tool_messages(turn_tool_msgs),
                    tool_calls=[],
                    response_metadata={"model_name": self.model_name, "local_fallback": True},
                )

        executed_ok = {
            str(getattr(tm, "name", "") or "")
            for tm in turn_tool_msgs
            if "VALIDATION_ERROR" not in str(tm.content)
        }

        q_lower = query.lower()
        planned_calls: List[ToolCall] = []

        if not turn_tool_msgs:
            # Round 1: schedule independent lookups / actions requested in query
            if "query_employee" in bound_names and any(
                k in q_lower for k in ("员工", "同事", "邮箱", "电话", "联系方式", "工号", "职级", "发邮件", "邮件通知")
            ):
                emp_match = re.search(
                    r"(?:给|向|查(?:询|一下|下)?|找(?:一下|下)?)\s*(?:[一-龥A-Za-z]{2,6}部(?:的)?)?\s*(?:员工|同事)?\s*(EMP-\d+|[一-龥]{2,4})",
                    query,
                )
                emp_name = emp_match.group(1).strip() if emp_match else ""
                if not emp_name:
                    m2 = re.search(r"([一-龥]{2,4})(?:的)?(?:邮箱|电话|联系方式|工号|职级|部门)", query)
                    emp_name = m2.group(1).strip() if m2 else ""
                if emp_name:
                    planned_calls.append(
                        ToolCall(
                            id="call_local_query_employee_1",
                            name="query_employee",
                            args={"name": emp_name},
                            type="tool_call",
                        )
                    )

            if "query_inventory" in bound_names and any(
                k in q_lower for k in ("库存", "inventory", "余量", "现货", "备货")
            ):
                item_name = ""
                for candidate in ("MacBook Pro 16", "MacBook Pro", "MacBook", "ThinkPad X1 Carbon", "ThinkPad", "显示器", "办公椅", "无线鼠标"):
                    if candidate.lower() in q_lower:
                        item_name = candidate
                        break
                if not item_name:
                    im = re.search(r"([A-Za-z0-9一-龥 ._-]{2,20}?)(?:的)?(?:库存|余量|现货)", query)
                    if im:
                        item_name = im.group(1).strip()
                if item_name:
                    planned_calls.append(
                        ToolCall(
                            id="call_local_query_inventory_1",
                            name="query_inventory",
                            args={"item_name": item_name},
                            type="tool_call",
                        )
                    )

            is_leave_policy_q = any(
                k in q_lower for k in ("几天", "多少天", "怎么算", "怎么扣", "扣工资", "规定", "制度", "条件", "标准", "？", "?")
            )
            is_leave_action = (
                "apply_leave" in bound_names
                and not is_leave_policy_q
                and (
                    any(k in q_lower for k in ("请假", "休假"))
                    or (
                        any(k in q_lower for k in ("年假", "病假", "事假", "婚假", "产假", "陪产假", "育儿假", "调休"))
                        and any(v in q_lower for v in ("请", "休", "申请"))
                        and not any(x in q_lower for x in ("请问", "请教", "折薪"))
                    )
                )
            )
            if is_leave_action:
                lt_match = next(
                    (lt for lt in ("陪产假", "育儿假", "年假", "病假", "事假", "婚假", "产假", "调休") if lt in query),
                    "年假",
                )
                d_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:个?工作)?天", query)
                sd_match = re.search(r"(今天|明天|后天|下周[一二三四五六日天]|本周[一二三四五六日天]|\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?|\d{1,2}月\d{1,2}[日号]?)", query)
                leave_args: Dict[str, Any] = {"leave_type": lt_match}
                if d_match:
                    leave_args["days"] = float(d_match.group(1))
                if sd_match:
                    leave_args["start_date"] = sd_match.group(1)
                if "days" in leave_args or "start_date" in leave_args:
                    planned_calls.append(
                        ToolCall(
                            id="call_local_apply_leave_1",
                            name="apply_leave",
                            args=leave_args,
                            type="tool_call",
                        )
                    )
                else:
                    return AIMessage(
                        content=f"请问您计划请假几天或从哪天开始休假？已识别假期类型：{lt_match}，补充具体天数或日期（如「3天」或「下周一请2天」）后我将立即为您生成请假工单草稿。",
                        tool_calls=[],
                        response_metadata={"model_name": self.model_name, "local_fallback": True},
                    )

            if "search_knowledge_base" in bound_names and not is_leave_action and (
                any(k in q_lower for k in ("制度", "规章", "规范", "政策", "sop", "细则", "标准", "借用期限"))
                or ("年假" in q_lower and is_leave_policy_q)
            ):
                planned_calls.append(
                    ToolCall(
                        id="call_local_search_kb_1",
                        name="search_knowledge_base",
                        args={"query": query, "top_k": 3},
                        type="tool_call",
                    )
                )

            if "create_ticket" in bound_names and any(
                k in q_lower for k in ("工单", "报修", "报障", "故障", "蓝屏", "掉线", "闪退")
            ):
                planned_calls.append(
                    ToolCall(
                        id="call_local_create_ticket_1",
                        name="create_ticket",
                        args={
                            "title": query[:28],
                            "description": query,
                            "priority": "P1" if any(k in q_lower for k in ("紧急", "宕机", "断网", "崩溃")) else "P3",
                            "department": "IT",
                        },
                        type="tool_call",
                    )
                )

            if "send_email" in bound_names and any(k in q_lower for k in ("发邮件", "发送邮件", "邮件通知", "发封邮件")):
                email_m = re.search(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", query)
                if email_m:
                    planned_calls.append(
                        ToolCall(
                            id="call_local_send_email_1",
                            name="send_email",
                            args={
                                "to_email": email_m.group(0),
                                "subject": "业务协同通知",
                                "body": query,
                            },
                            type="tool_call",
                        )
                    )

            if planned_calls:
                return AIMessage(
                    content="",
                    tool_calls=planned_calls,
                    response_metadata={"model_name": self.model_name, "local_fallback": True},
                )

        # Round 2+: chain send_email after employee lookup if email was requested
        if (
            "send_email" in bound_names
            and "send_email" not in executed_ok
            and any(k in q_lower for k in ("发邮件", "发送邮件", "邮件通知", "发封邮件", "通知他", "通知她"))
        ):
            resolved_email = None
            for tm in turn_tool_msgs:
                if getattr(tm, "name", "") == "query_employee":
                    em = re.search(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", str(tm.content))
                    if em:
                        resolved_email = em.group(0)
                        break
            if resolved_email:
                return AIMessage(
                    content="",
                    tool_calls=[
                        ToolCall(
                            id="call_local_send_email_2",
                            name="send_email",
                            args={
                                "to_email": resolved_email,
                                "subject": "业务协同通知",
                                "body": query,
                            },
                            type="tool_call",
                        )
                    ],
                    response_metadata={"model_name": self.model_name, "local_fallback": True},
                )

        if turn_tool_msgs:
            return AIMessage(
                content=self._summarize_turn_tool_messages(turn_tool_msgs),
                tool_calls=[],
                response_metadata={"model_name": self.model_name, "local_fallback": True},
            )

        return AIMessage(
            content=self._synthesize_response(messages),
            tool_calls=[],
            response_metadata={"model_name": self.model_name, "local_fallback": True},
        )

    @staticmethod
    def _summarize_turn_tool_messages(tool_msgs: List[ToolMessage]) -> str:
        """Formats clean user-facing summary from ReAct tool observations."""
        parts: List[str] = []
        for idx, tm in enumerate(tool_msgs, 1):
            t_name = str(getattr(tm, "name", None) or f"step_{idx}")
            distilled = distill_tool_payload(t_name, getattr(tm, "content", ""))
            if distilled:
                parts.append(distilled)
        if not parts:
            return "已为您完成相关业务核查与处理。"
        if len(parts) == 1:
            return parts[0]
        return "已为您核查并处理以下事项：\n" + "\n".join(f"- {p}" for p in parts)

    def _synthesize_response(self, messages: List[BaseMessage]) -> str:
        """Synthesizes structured enterprise response based on static system rules and dynamic context."""
        query = ""
        system_text = ""
        dynamic_context_parts: List[str] = []

        for msg in messages:
            if isinstance(msg, SystemMessage):
                system_text += str(msg.content) + "\n"
            elif msg.type == "human":
                content_str = str(msg.content)
                if content_str.startswith("[动态上下文]"):
                    dynamic_context_parts.append(content_str)
                else:
                    query = content_str

        # Strip appended admin policy footer so fallback context/tool regex extraction stays pure
        clean_system_text = re.split(r"\n+【企业管理员附加行为规范指令】：", system_text, maxsplit=1)[0]
        if dynamic_context_parts:
            clean_system_text = "\n".join(dynamic_context_parts)

        # 0. Check for explicit slash commands (/help, /audit read-only summary)
        if "[Slash Command: /help]" in clean_system_text:
            return (
                "您好！我是您的企业智能助手，可以协助您高效处理以下日常业务：\n\n"
                "1. **企业规章与制度解读**：查询考勤休假、差旅报销标准、办公设备借用、信息安全及客户服务规范；\n"
                "2. **业务数据实时查询**：查询同事部门/职级/联系方式，核对办公设备与物料实时库存；\n"
                "3. **工单报修与协同通知**：快速提交 IT 运维/故障报修工单、发送业务通知邮件；\n"
                "4. **采购申请与人机协同审批**：根据金额标准自动审核小额采购或发起大额采购主管审批。\n\n"
                "**快捷交互提示**：\n"
                "- 输入 `@` 可指定参考数据源（规章制度库、业务台账或采购供应链）；\n"
                "- 输入 `/kb` 精准检索制度条款，输入 `/audit` 发起审批或查看待审进度，输入 `/help` 随时呼出本指引。"
            )

        if "[Slash Command: /audit_status]" in clean_system_text:
            match = re.search(
                r"\[Audit Summary\]:\s*(.*?)(?:\n+\[(?:当前用户信息|对话历史摘要|当前日期)\]|$)",
                clean_system_text,
                re.DOTALL,
            )
            audit_summary = match.group(1).strip() if match else "当前暂无待处理审批单据。"
            return f"{audit_summary}"

        # 0.4. Check for semantic slot clarification prompt (zero-hallucination deterministic pass-through)
        if "[Slot Clarification Needed]" in clean_system_text:
            match = re.search(
                r"\[Clarification Question\]:\s*(.*?)(?:\n+\[(?:当前用户信息|对话历史摘要|当前日期)\]|【参考制度依据】|$)",
                clean_system_text,
                re.DOTALL,
            )
            if match and match.group(1).strip():
                return match.group(1).strip()
            return "您好，为确保业务准确办理，请补充必要的业务参数信息。"

        if "[Slot Clarification Cancelled]" in clean_system_text:
            match = re.search(
                r"\[Slot Clarification Cancelled\]:\s*(.*?)(?:\n+\[(?:当前用户信息|对话历史摘要|当前日期)\]|【参考制度依据】|$)",
                clean_system_text,
                re.DOTALL,
            )
            if match and match.group(1).strip():
                return match.group(1).strip()
            return "好的，已为您取消当前申请流程。如果后续有其他需要协助的事项，请随时告诉我。"

        # 0.5. Check for approval execution outcome (including compound retrieve -> approval)
        if "[Approval Execution Result]" in clean_system_text:
            match = re.search(
                r"\[Approval Execution Result\]:\s*(.*?)(?:\n+\[(?:当前用户信息|对话历史摘要|当前日期)\]|$)",
                clean_system_text,
                re.DOTALL,
            )
            approval_res = match.group(1).strip() if match else "审批流程已处理完成。"
            approval_res = approval_res.split("【参考制度依据】", 1)[0].strip()
            return distill_approval_outcome({}, raw_text=approval_res)

        # 0.8. Check for self-correction / low confidence flag
        if "[Self-Correction: Low Confidence / No Direct Match]" in clean_system_text:
            return (
                f"暂未在知识库中检索到与「{query}」直接相关的制度条款，建议按对应业务向以下部门核实：\n"
                "- 人事与行政事项：咨询 HR 共享服务中心；\n"
                "- 财务与预算付款事项：联系财务部核实；\n"
                "- 新增业务场景：可联系对应制度归口部门确认。"
            )

        # 1. Check for tool execution status (supports compound RAG + Tool grounding)
        if "[Tool Execution Result]" in clean_system_text:
            tool_section = clean_system_text.split("[Tool Execution Result]:", 1)[1]
            tool_section = re.split(
                r"(?:【参考制度依据】|\n+\[(?:当前用户信息|对话历史摘要|当前日期|Agent Draft Synthesis)\])",
                tool_section,
                maxsplit=1,
            )[0].strip()
            return distill_tool_payload("tool", tool_section) or "相关业务操作已完成，您可以在「工单中心」查看进度。"

        # 2. Check for RAG context in system or dynamic context message
        if "【参考制度依据】：" in clean_system_text or "【参考制度依据】:" in clean_system_text or (
            dynamic_context_parts and "【参考制度依据】" in clean_system_text
        ):
            match = re.search(
                r"【参考制度依据】：\s*(.*?)(?:\n+\[(?:当前用户信息|对话历史摘要|当前日期)\]|$)",
                clean_system_text,
                re.DOTALL,
            )
            if match and match.group(1).strip():
                raw_context = match.group(1).strip()
                doc_lines = []
                for line in raw_context.splitlines():
                    line_s = line.strip()
                    if not line_s:
                        continue
                    if "【参考制度" in line_s and "《" in line_s:
                        continue
                    if not line_s.startswith("#") and not line_s.startswith("---"):
                        doc_lines.append(line_s)

                if doc_lines:
                    return "\n".join(doc_lines[:8])

            return f"关于「{query}」，企业已有既定制度标准与执行规范，请按对应内控流程办理。"

        if "[Partial Progress Summary]:" in clean_system_text:
            match = re.search(
                r"\[Partial Progress Summary\]:\s*(.*?)(?:\n+\[(?:当前用户信息|对话历史摘要|当前日期)\]|【参考制度依据】|$)",
                clean_system_text,
                re.DOTALL,
            )
            if match and match.group(1).strip():
                return distill_tool_payload("tool", match.group(1).strip()) or strip_internal_answer_tags(match.group(1).strip())

        if "[Agent Draft Synthesis]:" in clean_system_text:
            match = re.search(
                r"\[Agent Draft Synthesis\]:\s*(.*?)(?:\n+\[(?:当前用户信息|对话历史摘要|当前日期)\]|$)",
                clean_system_text,
                re.DOTALL,
            )
            if match and match.group(1).strip():
                return strip_internal_answer_tags(match.group(1).strip())

        # 3. 普通对话 (Chat Intent)
        return (
            "您好！我是企业 AI 数字员工助手。\n\n"
            "我可以协助您：\n"
            "- 检索并解读企业各项规章制度（财务报销标准、采购权限门禁、考勤休假规定等）；\n"
            "- 处理行政与IT运维工单、发起人机协同审批流；\n"
            "- 对接工作流平台与协同系统。\n\n"
            "请问有什么我可以帮您的吗？"
        )

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> ChatResult:
        if self.bound_tools:
            message = self._synthesize_bound_react_message(messages)
            return ChatResult(generations=[ChatGeneration(message=message)])
        content = self._synthesize_response(messages)
        message = AIMessage(
            content=content,
            response_metadata={"model_name": self.model_name, "local_fallback": True},
        )
        return ChatResult(generations=[ChatGeneration(message=message)])

    async def _agenerate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[AsyncCallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> ChatResult:
        if self.bound_tools:
            message = self._synthesize_bound_react_message(messages)
            return ChatResult(generations=[ChatGeneration(message=message)])
        content = self._synthesize_response(messages)
        message = AIMessage(
            content=content,
            response_metadata={"model_name": self.model_name, "local_fallback": True},
        )
        return ChatResult(generations=[ChatGeneration(message=message)])

    async def _astream(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[AsyncCallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        """Asynchronously streams response token by token to trigger on_chat_model_stream."""
        if self.bound_tools:
            bound_msg = self._synthesize_bound_react_message(messages)
            content = str(bound_msg.content or "")
            if bound_msg.tool_calls or not content:
                yield ChatGenerationChunk(
                    message=AIMessageChunk(
                        content=content,
                        tool_calls=bound_msg.tool_calls,
                    )
                )
                return
        else:
            content = self._synthesize_response(messages)

        # Natural token segmentation (split by characters, punctuation, and markdown delimiters)
        tokens = re.findall(r"\n\n|\n|[，。、：；！？]|\*\*.*?\*\*|\w+|[一-龥]|\s+|[^\w\s]", content)
        if not tokens:
            tokens = [content]

        for token in tokens:
            chunk = ChatGenerationChunk(message=AIMessageChunk(content=token))
            if run_manager:
                await run_manager.on_llm_new_token(token, chunk=chunk)
            yield chunk
            # Micro-delay to simulate realistic neural token streaming
            await asyncio.sleep(0.005)


class EnterpriseChatOpenAI(ChatOpenAI):
    """Enterprise ChatOpenAI extension capturing reasoning streams and cached_tokens telemetry.

    Ensures models emitting reasoning tokens (e.g. Ollama Qwen3.5/2.5 'reasoning' or
    DeepSeek 'reasoning_content') and KV prefix cached token details (OpenAI
    `prompt_tokens_details.cached_tokens`, DeepSeek `prompt_cache_hit_tokens`) are
    preserved rather than dropped by standard LangChain parsers.
    """

    def _create_chat_result(
        self,
        response: Any,
        generation_info: Optional[dict] = None,
    ) -> ChatResult:
        result = super()._create_chat_result(response=response, generation_info=generation_info)
        response_dict = (
            response
            if isinstance(response, dict)
            else (response.model_dump() if hasattr(response, "model_dump") else {})
        )
        parsed_usage = extract_token_usage(response_dict)
        if parsed_usage["input_tokens"] > 0 or parsed_usage["output_tokens"] > 0 or parsed_usage["cached_tokens"] > 0:
            for gen in result.generations:
                msg = getattr(gen, "message", None)
                if isinstance(msg, AIMessage):
                    meta = dict(getattr(msg, "usage_metadata", None) or {})
                    in_tok = int(meta.get("input_tokens") or parsed_usage["input_tokens"])
                    out_tok = int(meta.get("output_tokens") or parsed_usage["output_tokens"])
                    in_details = dict(meta.get("input_token_details") or {})
                    if parsed_usage["cached_tokens"] > 0 and "cache_read" not in in_details:
                        in_details["cache_read"] = parsed_usage["cached_tokens"]
                    meta["input_tokens"] = in_tok
                    meta["output_tokens"] = out_tok
                    meta["total_tokens"] = int(meta.get("total_tokens") or (in_tok + out_tok))
                    if in_details:
                        meta["input_token_details"] = in_details
                    msg.usage_metadata = meta  # type: ignore[assignment]
        return result

    def _convert_chunk_to_generation_chunk(
        self,
        chunk: dict,
        default_chunk_class: type,
        base_generation_info: Optional[dict],
    ) -> Optional[ChatGenerationChunk]:
        gen_chunk = super()._convert_chunk_to_generation_chunk(
            chunk=chunk,
            default_chunk_class=default_chunk_class,
            base_generation_info=base_generation_info,
        )
        if gen_chunk and gen_chunk.message:
            choices = chunk.get("choices", []) or chunk.get("chunk", {}).get("choices", [])
            if choices and choices[0].get("delta"):
                delta = choices[0]["delta"]
                reasoning = delta.get("reasoning") or delta.get("reasoning_content")
                if reasoning:
                    gen_chunk.message.additional_kwargs["reasoning_content"] = reasoning
            parsed_usage = extract_token_usage(chunk)
            if parsed_usage["cached_tokens"] > 0 or parsed_usage["input_tokens"] > 0 or parsed_usage["output_tokens"] > 0:
                meta = dict(getattr(gen_chunk.message, "usage_metadata", None) or {})
                in_tok = int(meta.get("input_tokens") or parsed_usage["input_tokens"])
                out_tok = int(meta.get("output_tokens") or parsed_usage["output_tokens"])
                in_details = dict(meta.get("input_token_details") or {})
                if parsed_usage["cached_tokens"] > 0 and "cache_read" not in in_details:
                    in_details["cache_read"] = parsed_usage["cached_tokens"]
                meta["input_tokens"] = in_tok
                meta["output_tokens"] = out_tok
                meta["total_tokens"] = int(meta.get("total_tokens") or (in_tok + out_tok))
                if in_details:
                    meta["input_token_details"] = in_details
                if isinstance(gen_chunk.message, (AIMessage, AIMessageChunk)):
                    setattr(gen_chunk.message, "usage_metadata", meta)
        return gen_chunk


class NativeOllamaChatModel(BaseChatModel):
    """High-Performance Native Ollama Chat Model supporting non-blocking think mode and tool calling."""

    model_name: str = "qwen3.5:2b"
    base_url: str = "http://127.0.0.1:11434"
    think: bool = False
    temperature: float = 0.1
    max_tokens: int = 4096
    streaming: bool = True
    request_timeout: float = 60.0
    bound_tools: Optional[List[Dict[str, Any]]] = None
    tool_choice: Optional[Any] = None

    @property
    def _llm_type(self) -> str:
        return "native_ollama_chat"

    def bind_tools(
        self,
        tools: Sequence[Union[Dict[str, Any], Type[BaseModel], Callable[..., Any], BaseTool]],
        *,
        tool_choice: Optional[str] = None,
        **kwargs: Any,
    ) -> "NativeOllamaChatModel":
        """Returns a copy of NativeOllamaChatModel with OpenAI/Ollama tool schemas bound."""
        return self.model_copy(
            update={
                "bound_tools": _normalize_openai_tools(tools),
                "tool_choice": tool_choice,
            }
        )

    def _build_timeout(self) -> httpx.Timeout:
        t = max(0.5, float(self.request_timeout))
        return httpx.Timeout(connect=min(5.0, t), read=t, write=min(10.0, t), pool=min(5.0, t))

    def _convert_messages(self, messages: List[BaseMessage]) -> List[Dict[str, Any]]:
        converted: List[Dict[str, Any]] = []
        for m in messages:
            if isinstance(m, SystemMessage):
                converted.append({"role": "system", "content": str(m.content)})
            elif isinstance(m, ToolMessage) or getattr(m, "type", "") == "tool":
                entry: Dict[str, Any] = {"role": "tool", "content": str(m.content)}
                if getattr(m, "name", None):
                    entry["tool_name"] = str(m.name)
                converted.append(entry)
            elif isinstance(m, AIMessage):
                ai_entry: Dict[str, Any] = {"role": "assistant", "content": str(m.content or "")}
                raw_calls = getattr(m, "tool_calls", None) or []
                if raw_calls:
                    ai_entry["tool_calls"] = [
                        {
                            "id": str(tc.get("id") or f"call_{idx}"),
                            "type": "function",
                            "function": {
                                "name": str(tc.get("name") or ""),
                                "arguments": tc.get("args") if isinstance(tc.get("args"), dict) else {},
                            },
                        }
                        for idx, tc in enumerate(raw_calls)
                        if isinstance(tc, dict) and tc.get("name")
                    ]
                converted.append(ai_entry)
            else:
                converted.append({"role": "user", "content": str(m.content)})
        return converted

    def _build_payload(
        self,
        messages: List[BaseMessage],
        *,
        stream: bool,
        kwargs: Dict[str, Any],
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": self.model_name,
            "messages": self._convert_messages(messages),
            "stream": stream,
            "think": self.think,
            "options": {"temperature": self.temperature, "num_predict": self.max_tokens},
        }
        active_tools = kwargs.get("tools") or self.bound_tools
        if active_tools:
            payload["tools"] = _normalize_openai_tools(active_tools)
        return payload

    @staticmethod
    def _build_ai_message_from_data(data: Dict[str, Any]) -> AIMessage:
        msg_obj = data.get("message") or {}
        content = str(msg_obj.get("content") or "")
        valid_calls, invalid_calls = _parse_ollama_tool_calls(msg_obj.get("tool_calls"))
        usage = extract_token_usage(data)
        usage_meta: Optional[Dict[str, Any]] = None
        if usage["input_tokens"] > 0 or usage["output_tokens"] > 0 or usage["cached_tokens"] > 0:
            usage_meta = {
                "input_tokens": usage["input_tokens"],
                "output_tokens": usage["output_tokens"],
                "total_tokens": usage["input_tokens"] + usage["output_tokens"],
            }
            if usage["cached_tokens"] > 0:
                usage_meta["input_token_details"] = {"cache_read": usage["cached_tokens"]}
        resp_meta: Dict[str, Any] = {}
        if data.get("model"):
            resp_meta["model_name"] = str(data["model"])
        if usage["cached_tokens"] > 0:
            resp_meta["cached_tokens"] = usage["cached_tokens"]
        return AIMessage(
            content=content,
            tool_calls=valid_calls,
            invalid_tool_calls=invalid_calls,
            usage_metadata=usage_meta,  # type: ignore[arg-type]
            response_metadata=resp_meta,
        )

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> ChatResult:
        payload = self._build_payload(messages, stream=False, kwargs=kwargs)
        with httpx.Client(trust_env=False, timeout=self._build_timeout()) as client:
            res = client.post(f"{self.base_url}/api/chat", json=payload)
            res.raise_for_status()
            data = res.json()
            return ChatResult(generations=[ChatGeneration(message=self._build_ai_message_from_data(data))])

    async def _agenerate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[AsyncCallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> ChatResult:
        payload = self._build_payload(messages, stream=False, kwargs=kwargs)
        client = get_async_http_client(trust_env=False, timeout=self._build_timeout())

        async def _post_chat() -> Dict[str, Any]:
            res = await client.post(f"{self.base_url}/api/chat", json=payload)
            res.raise_for_status()
            return res.json()

        data = await async_retry_with_backoff(_post_chat, semaphore_name="llm")
        return ChatResult(generations=[ChatGeneration(message=self._build_ai_message_from_data(data))])

    async def _astream(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[AsyncCallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        payload = self._build_payload(messages, stream=True, kwargs=kwargs)
        client = get_async_http_client(trust_env=False, timeout=self._build_timeout())
        async with acquire_subsystem_semaphore("llm"):
            async with client.stream("POST", f"{self.base_url}/api/chat", json=payload) as response:
                response.raise_for_status()
                yielded_payload = False
                async for line in response.aiter_lines():
                    if line:
                        chunk_data = json.loads(line)
                        msg_chunk = chunk_data.get("message", {})
                        content = msg_chunk.get("content", "")
                        thinking = chunk_data.get("thinking", "")
                        additional_kwargs: Dict[str, Any] = {}
                        if thinking:
                            additional_kwargs["reasoning_content"] = thinking
                        valid_calls, invalid_calls = _parse_ollama_tool_calls(msg_chunk.get("tool_calls"))
                        chunk_usage = extract_token_usage(chunk_data) if chunk_data.get("done") else {
                            "input_tokens": 0,
                            "output_tokens": 0,
                            "cached_tokens": 0,
                        }
                        usage_meta: Optional[Dict[str, Any]] = None
                        if (
                            chunk_usage["input_tokens"] > 0
                            or chunk_usage["output_tokens"] > 0
                            or chunk_usage["cached_tokens"] > 0
                        ):
                            usage_meta = {
                                "input_tokens": chunk_usage["input_tokens"],
                                "output_tokens": chunk_usage["output_tokens"],
                                "total_tokens": chunk_usage["input_tokens"] + chunk_usage["output_tokens"],
                            }
                            if chunk_usage["cached_tokens"] > 0:
                                usage_meta["input_token_details"] = {"cache_read": chunk_usage["cached_tokens"]}
                        has_payload = bool(content or thinking or valid_calls or invalid_calls)
                        if has_payload:
                            yielded_payload = True
                        if has_payload or (usage_meta is not None and yielded_payload):
                            yield ChatGenerationChunk(
                                message=AIMessageChunk(
                                    content=content,
                                    additional_kwargs=additional_kwargs,
                                    tool_calls=valid_calls,
                                    invalid_tool_calls=invalid_calls,
                                    usage_metadata=usage_meta,  # type: ignore[arg-type]
                                )
                            )


_POLITE_FILLER_RE = re.compile(
    r"(?:^|\s)(?:请问|麻烦|帮我|请帮我|您好|你好|想问下|咨询一下|查一下|请问一下)|[？?。！!，,、：:\"'“”‘’\s]+|(?:吗|呢|呀|吧)$",
    flags=re.I,
)
_CACHE_LOCK = threading.RLock()
_GLOBAL_SEMANTIC_CACHE: Optional["SemanticPromptCache"] = None
_SEMANTIC_CACHE_TASKS_LOCK = threading.Lock()
_PENDING_SEMANTIC_CACHE_TASKS: Set[asyncio.Task[Any]] = set()


async def aclose_semantic_cache_tasks(timeout_sec: float = 1.0) -> None:
    """Awaits or cancels pending background SemanticPromptCache write tasks on shutdown."""
    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        running_loop = None

    with _SEMANTIC_CACHE_TASKS_LOCK:
        all_tasks = list(_PENDING_SEMANTIC_CACHE_TASKS)
        _PENDING_SEMANTIC_CACHE_TASKS.clear()

    pending: List[asyncio.Task[Any]] = []
    for t in all_tasks:
        if t.done():
            if not t.cancelled():
                with suppress(Exception):
                    t.exception()
            continue
        if running_loop is None or t.get_loop() is running_loop:
            pending.append(t)

    if not pending:
        return

    done, still_pending = await asyncio.wait(pending, timeout=max(0.05, float(timeout_sec)))
    for task in done:
        if not task.cancelled():
            with suppress(Exception):
                task.exception()
    for task in still_pending:
        task.cancel()
    if still_pending:
        await asyncio.gather(*still_pending, return_exceptions=True)


def _normalize_cache_query(text: str) -> str:
    cleaned = _POLITE_FILLER_RE.sub("", (text or "").strip().lower())
    return cleaned.strip()


def _query_similarity_score(q1: str, q2: str) -> float:
    n1 = _normalize_cache_query(q1)
    n2 = _normalize_cache_query(q2)
    if not n1 or not n2:
        return 0.0
    if n1 == n2:
        return 1.0

    def _ngrams(s: str) -> set[str]:
        if len(s) < 2:
            return {s}
        return {s[i : i + 2] for i in range(len(s) - 1)}

    bg1 = _ngrams(n1)
    bg2 = _ngrams(n2)
    dice = (2.0 * len(bg1 & bg2)) / max(1, len(bg1) + len(bg2))

    toks1 = set(re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]", n1))
    toks2 = set(re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]", n2))
    jaccard = len(toks1 & toks2) / max(1, len(toks1 | toks2))
    return round(max(dice, jaccard * 0.95), 4)


class SemanticPromptCache:
    """Redis-backed exact + lightweight semantic prompt cache with RBAC, model, and context isolation."""

    def __init__(
        self,
        redis_client: Optional[Any] = None,
        ttl_seconds: Optional[int] = None,
        semantic_threshold: Optional[float] = None,
        enabled: Optional[bool] = None,
        max_bucket_entries: int = 12,
    ) -> None:
        self._redis_client = redis_client
        self._explicit_redis = redis_client is not None
        self.ttl_seconds = max(
            1,
            int(ttl_seconds if ttl_seconds is not None else getattr(settings, "LLM_CACHE_TTL_SECONDS", 3600)),
        )
        self.semantic_threshold = max(
            0.5,
            min(
                1.0,
                float(
                    semantic_threshold
                    if semantic_threshold is not None
                    else getattr(settings, "LLM_CACHE_SEMANTIC_THRESHOLD", 0.88)
                ),
            ),
        )
        self.enabled = bool(
            enabled if enabled is not None else getattr(settings, "LLM_CACHE_ENABLED", True)
        )
        self.max_bucket_entries = max(1, int(max_bucket_entries))
        self._pending_writes: Dict[str, asyncio.Task[bool]] = {}

    async def _get_redis(self) -> Optional[Any]:
        if self._redis_client is not None:
            return self._redis_client
        try:
            from backend.core.redis import get_optional_redis_client

            return await get_optional_redis_client()
        except Exception as exc:
            logger.debug("[SemanticPromptCache] Redis client unavailable: %s", exc)
            return None

    @staticmethod
    def build_cache_keys(
        messages: Sequence[BaseMessage],
        *,
        model_name: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, str]:
        sys_parts: List[str] = []
        dyn_parts: List[str] = []
        hist_parts: List[str] = []
        user_queries: List[str] = []

        for msg in messages:
            content = str(getattr(msg, "content", "") or "")
            if isinstance(msg, SystemMessage):
                sys_parts.append(content)
            elif isinstance(msg, HumanMessage) and content.startswith("[动态上下文]"):
                dyn_parts.append(content)
            elif isinstance(msg, HumanMessage):
                user_queries.append(content)
                hist_parts.append(f"human:{content}")
            else:
                role = getattr(msg, "type", type(msg).__name__)
                hist_parts.append(f"{role}:{content}")

        query_text = user_queries[-1] if user_queries else ""
        prior_hist = hist_parts[:-1] if user_queries and hist_parts else hist_parts

        meta = metadata or {}
        tenant = str(meta.get("tenant_id") or "default").strip()
        role = str(meta.get("user_role") or "employee").strip().lower()
        dept = str(meta.get("department") or "general").strip()
        rbac_hash = hashlib.sha256(f"{tenant}:{role}:{dept}".encode("utf-8")).hexdigest()[:16]

        sys_hash = hashlib.sha256("\n".join(sys_parts).encode("utf-8")).hexdigest()[:16]
        ctx_hash = hashlib.sha256("\n".join(dyn_parts).encode("utf-8")).hexdigest()[:16]
        hist_hash = hashlib.sha256("\n".join(prior_hist).encode("utf-8")).hexdigest()[:16]
        norm_query = _normalize_cache_query(query_text) or query_text.strip().lower()
        q_hash = hashlib.sha256(query_text.strip().encode("utf-8")).hexdigest()[:24]
        safe_model = re.sub(r"[^a-zA-Z0-9._:-]+", "_", model_name or "default")

        bucket_key = f"llm_semcache:bucket:{safe_model}:{rbac_hash}:{sys_hash}:{ctx_hash}:{hist_hash}"
        exact_key = f"llm_semcache:exact:{safe_model}:{rbac_hash}:{sys_hash}:{ctx_hash}:{hist_hash}:{q_hash}"
        return {
            "exact_key": exact_key,
            "bucket_key": bucket_key,
            "query_text": query_text,
            "normalized_query": norm_query,
        }

    async def aget(
        self,
        messages: Sequence[BaseMessage],
        *,
        model_name: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        if not self.enabled:
            return None

        keys = self.build_cache_keys(messages, model_name=model_name, metadata=metadata)
        query_text = keys["query_text"]
        if not query_text.strip():
            return None

        pending_task = self._pending_writes.get(keys["bucket_key"])
        if pending_task is not None and not pending_task.done():
            try:
                running_loop = asyncio.get_running_loop()
            except RuntimeError:
                running_loop = None
            if running_loop is not None and pending_task.get_loop() is running_loop:
                if self._explicit_redis:
                    with suppress(Exception):
                        await asyncio.shield(pending_task)
                else:
                    with suppress(Exception):
                        await asyncio.wait_for(asyncio.shield(pending_task), timeout=0.05)

        redis = await self._get_redis()
        if redis is None:
            return None

        from backend.core.metrics import record_cache_hit, record_cache_miss

        try:
            raw_exact = await redis.get(keys["exact_key"])
            if raw_exact:
                if isinstance(raw_exact, bytes):
                    raw_exact = raw_exact.decode("utf-8")
                parsed = json.loads(raw_exact)
                if isinstance(parsed, dict) and parsed.get("content"):
                    record_cache_hit()
                    parsed.setdefault("cache_type", "exact")
                    return parsed

            raw_bucket = await redis.get(keys["bucket_key"])
            if raw_bucket:
                if isinstance(raw_bucket, bytes):
                    raw_bucket = raw_bucket.decode("utf-8")
                bucket = json.loads(raw_bucket)
                if isinstance(bucket, list):
                    best_entry: Optional[Dict[str, Any]] = None
                    best_score = 0.0
                    for entry in bucket:
                        if not isinstance(entry, dict) or not entry.get("content"):
                            continue
                        cand_q = str(entry.get("query") or "")
                        score = _query_similarity_score(query_text, cand_q)
                        if score >= self.semantic_threshold and score > best_score:
                            best_score = score
                            best_entry = entry
                    if best_entry is not None:
                        record_cache_hit()
                        return {
                            "content": best_entry["content"],
                            "model_used": best_entry.get("model_used", model_name),
                            "cache_type": "semantic",
                            "similarity": best_score,
                        }
        except Exception as exc:
            if not self._explicit_redis:
                from backend.core.redis import mark_redis_unavailable

                mark_redis_unavailable(str(exc))
            logger.debug("[SemanticPromptCache] Read degraded cleanly: %s", exc)
            return None

        record_cache_miss()
        return None

    async def aset(
        self,
        messages: Sequence[BaseMessage],
        *,
        content: str,
        model_name: str,
        metadata: Optional[Dict[str, Any]] = None,
        ttl_seconds: Optional[int] = None,
    ) -> bool:
        if not self.enabled or not (content or "").strip():
            return False
        redis = await self._get_redis()
        if redis is None:
            return False

        keys = self.build_cache_keys(messages, model_name=model_name, metadata=metadata)
        query_text = keys["query_text"]
        if not query_text.strip():
            return False

        ttl = max(1, int(ttl_seconds if ttl_seconds is not None else self.ttl_seconds))
        payload = {
            "content": content,
            "model_used": model_name,
            "query": query_text,
            "normalized_query": keys["normalized_query"],
        }
        try:
            await redis.set(keys["exact_key"], json.dumps(payload, ensure_ascii=False), ex=ttl)
            bucket: List[Dict[str, Any]] = []
            raw_bucket = await redis.get(keys["bucket_key"])
            if raw_bucket:
                if isinstance(raw_bucket, bytes):
                    raw_bucket = raw_bucket.decode("utf-8")
                loaded = json.loads(raw_bucket)
                if isinstance(loaded, list):
                    bucket = [
                        item
                        for item in loaded
                        if isinstance(item, dict) and item.get("normalized_query") != keys["normalized_query"]
                    ]
            bucket.append(payload)
            bucket = bucket[-self.max_bucket_entries :]
            await redis.set(keys["bucket_key"], json.dumps(bucket, ensure_ascii=False), ex=ttl)
            return True
        except Exception as exc:
            if not self._explicit_redis:
                from backend.core.redis import mark_redis_unavailable

                mark_redis_unavailable(str(exc))
            logger.debug("[SemanticPromptCache] Write degraded cleanly: %s", exc)
            return False

    def schedule_aset(
        self,
        messages: Sequence[BaseMessage],
        *,
        content: str,
        model_name: str,
        metadata: Optional[Dict[str, Any]] = None,
        ttl_seconds: Optional[int] = None,
    ) -> Optional[asyncio.Task[bool]]:
        """Offloads cache persistence to a tracked background task so streaming tail never stalls."""
        if not self.enabled or not (content or "").strip():
            return None
        if not self._explicit_redis:
            from backend.core.redis import is_redis_circuit_open

            if is_redis_circuit_open():
                return None

        keys = self.build_cache_keys(messages, model_name=model_name, metadata=metadata)
        if not keys["query_text"].strip():
            return None
        bucket_key = keys["bucket_key"]

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return None

        task: asyncio.Task[bool] = loop.create_task(
            self.aset(
                messages,
                content=content,
                model_name=model_name,
                metadata=metadata,
                ttl_seconds=ttl_seconds,
            )
        )
        with _SEMANTIC_CACHE_TASKS_LOCK:
            self._pending_writes[bucket_key] = task
            _PENDING_SEMANTIC_CACHE_TASKS.add(task)

        def _cleanup(done_task: asyncio.Task[bool]) -> None:
            with _SEMANTIC_CACHE_TASKS_LOCK:
                if self._pending_writes.get(bucket_key) is done_task:
                    self._pending_writes.pop(bucket_key, None)
                _PENDING_SEMANTIC_CACHE_TASKS.discard(done_task)
            if not done_task.cancelled():
                with suppress(Exception):
                    done_task.exception()

        task.add_done_callback(_cleanup)
        return task


def get_semantic_prompt_cache() -> SemanticPromptCache:
    """Returns process-wide SemanticPromptCache singleton."""
    global _GLOBAL_SEMANTIC_CACHE
    with _CACHE_LOCK:
        if _GLOBAL_SEMANTIC_CACHE is None:
            _GLOBAL_SEMANTIC_CACHE = SemanticPromptCache()
        return _GLOBAL_SEMANTIC_CACHE


def reset_semantic_prompt_cache() -> None:
    """Resets global SemanticPromptCache singleton (for test isolation)."""
    global _GLOBAL_SEMANTIC_CACHE
    with _CACHE_LOCK:
        _GLOBAL_SEMANTIC_CACHE = None


class ResilientChatModel(BaseChatModel):
    """Resilient Chat Model with SemanticPromptCache and automatic multi-tier fallback.

    Attempts SemanticPromptCache lookup first (when un-tooled and cache-eligible),
    then primary/secondary remote LLMs, and finally seamlessly self-heals by invoking
    LocalEnterpriseChatModel to guarantee zero service disruption.
    """

    primary_model: Optional[BaseChatModel] = None
    secondary_models: List[BaseChatModel] = Field(default_factory=list)
    fallback_model: LocalEnterpriseChatModel = Field(default_factory=LocalEnterpriseChatModel)
    bound_tools: Optional[List[Dict[str, Any]]] = None
    tool_choice: Optional[Any] = None
    prompt_cache: Optional[Any] = Field(default=None, exclude=True)
    cache_enabled: Optional[bool] = None

    @property
    def _llm_type(self) -> str:
        return "resilient_chat_model"

    def bind_tools(
        self,
        tools: Sequence[Union[Dict[str, Any], Type[BaseModel], Callable[..., Any], BaseTool]],
        *,
        tool_choice: Optional[str] = None,
        **kwargs: Any,
    ) -> "ResilientChatModel":
        """Returns a copy with bound tool schemas while keeping primary_model as a BaseChatModel."""
        return self.model_copy(
            update={
                "bound_tools": _normalize_openai_tools(tools),
                "tool_choice": tool_choice,
            }
        )

    def _effective_model(self, model: Optional[BaseChatModel], kwargs: Dict[str, Any]) -> Any:
        if model is None:
            return None
        active_tools = kwargs.get("tools") or self.bound_tools
        if active_tools and hasattr(model, "bind_tools"):
            return model.bind_tools(_normalize_openai_tools(active_tools), tool_choice=self.tool_choice)
        return model

    def _effective_primary(self, kwargs: Dict[str, Any]) -> Any:
        return self._effective_model(self.primary_model, kwargs)

    def _candidate_remote_models(self, kwargs: Dict[str, Any]) -> List[Any]:
        candidates: List[Any] = []
        if self.primary_model is not None:
            candidates.append(self._effective_model(self.primary_model, kwargs))
        for sec in self.secondary_models:
            if sec is not None:
                candidates.append(self._effective_model(sec, kwargs))
        return candidates

    def _effective_fallback(self, kwargs: Dict[str, Any]) -> LocalEnterpriseChatModel:
        active_tools = kwargs.get("tools") or self.bound_tools
        if active_tools:
            return self.fallback_model.bind_tools(_normalize_openai_tools(active_tools), tool_choice=self.tool_choice)
        return self.fallback_model

    def _resolve_cache_model_name(self) -> str:
        if self.primary_model is not None:
            name = getattr(self.primary_model, "model_name", None) or getattr(self.primary_model, "model", None)
            if name:
                return str(name)
        return str(getattr(settings, "LLM_MODEL", "default") or "default")

    def _resolve_prompt_cache(self, kwargs: Dict[str, Any]) -> Optional[SemanticPromptCache]:
        if kwargs.get("tools") or self.bound_tools:
            return None
        if kwargs.get("cache_bypass") is True or kwargs.get("use_cache") is False:
            return None
        cache_meta = kwargs.get("cache_metadata")
        if isinstance(cache_meta, dict) and (cache_meta.get("mutating") or cache_meta.get("skip_cache")):
            return None
        if self.prompt_cache is not None:
            return self.prompt_cache if self.prompt_cache.enabled else None
        if self.cache_enabled is False:
            return None

        from backend.db.session import is_testing_mode

        if is_testing_mode() and kwargs.get("use_cache") is not True and self.cache_enabled is not True:
            return None
        if not getattr(settings, "LLM_CACHE_ENABLED", True):
            return None
        return get_semantic_prompt_cache()

    @staticmethod
    def _strip_internal_kwargs(kwargs: Dict[str, Any]) -> Dict[str, Any]:
        excluded = {"tools", "cache_bypass", "use_cache", "cache_metadata"}
        return {k: v for k, v in kwargs.items() if k not in excluded}

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> ChatResult:
        invoke_kwargs = self._strip_internal_kwargs(kwargs)
        for idx, candidate in enumerate(self._candidate_remote_models(kwargs)):
            try:
                msg = candidate.invoke(messages, stop=stop, **invoke_kwargs)
                return ChatResult(generations=[ChatGeneration(message=msg)])
            except Exception as exc:
                label = "Primary" if idx == 0 else f"Secondary[{idx}]"
                logger.warning(
                    "[LLM] %s ChatModel _generate failed: %s. Trying next failover target.",
                    label,
                    exc,
                )
        from backend.core.metrics import estimate_token_count, record_llm_tokens

        fallback_res = self._effective_fallback(kwargs)._generate(messages, stop=stop, run_manager=run_manager, **invoke_kwargs)
        fb_text = str(fallback_res.generations[0].message.content) if fallback_res.generations else ""
        record_llm_tokens("local-enterprise-agent-v1", "output", max(1, estimate_token_count(fb_text)))
        return fallback_res

    async def _agenerate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[AsyncCallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> ChatResult:
        cache = self._resolve_prompt_cache(kwargs)
        cache_meta = kwargs.get("cache_metadata") if isinstance(kwargs.get("cache_metadata"), dict) else None
        cache_model = self._resolve_cache_model_name()
        if cache is not None:
            cached = await cache.aget(messages, model_name=cache_model, metadata=cache_meta)
            if cached is not None:
                cached_msg = AIMessage(
                    content=str(cached.get("content") or ""),
                    response_metadata={
                        "cached": True,
                        "cache_type": cached.get("cache_type", "exact"),
                        "model_name": cached.get("model_used", cache_model),
                    },
                )
                return ChatResult(generations=[ChatGeneration(message=cached_msg)])

        invoke_kwargs = self._strip_internal_kwargs(kwargs)
        for idx, candidate in enumerate(self._candidate_remote_models(kwargs)):
            try:
                async def _invoke_candidate(cand: Any = candidate) -> Any:
                    return await cand.ainvoke(messages, stop=stop, **invoke_kwargs)

                msg = await async_retry_with_backoff(
                    _invoke_candidate,
                    semaphore_name="llm",
                )
                if cache is not None and not getattr(msg, "tool_calls", None):
                    msg_text = str(getattr(msg, "content", "") or "")
                    if msg_text.strip():
                        await cache.aset(
                            messages,
                            content=msg_text,
                            model_name=cache_model,
                            metadata=cache_meta,
                        )
                return ChatResult(generations=[ChatGeneration(message=msg)])
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                label = "Primary" if idx == 0 else f"Secondary[{idx}]"
                logger.warning(
                    "[LLM] %s ChatModel _agenerate failed: %s. Trying next failover target.",
                    label,
                    exc,
                )
        from backend.core.metrics import estimate_token_count, record_llm_tokens

        fallback_res = await self._effective_fallback(kwargs)._agenerate(messages, stop=stop, run_manager=run_manager, **invoke_kwargs)
        fb_text = str(fallback_res.generations[0].message.content) if fallback_res.generations else ""
        record_llm_tokens("local-enterprise-agent-v1", "output", max(1, estimate_token_count(fb_text)))
        return fallback_res

    async def _astream(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[AsyncCallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        cache = self._resolve_prompt_cache(kwargs)
        cache_meta = kwargs.get("cache_metadata") if isinstance(kwargs.get("cache_metadata"), dict) else None
        cache_model = self._resolve_cache_model_name()
        if cache is not None:
            cached = await cache.aget(messages, model_name=cache_model, metadata=cache_meta)
            if cached is not None:
                cached_text = str(cached.get("content") or "")
                chunk = ChatGenerationChunk(
                    message=AIMessageChunk(
                        content=cached_text,
                        response_metadata={
                            "cached": True,
                            "cache_type": cached.get("cache_type", "exact"),
                            "model_name": cached.get("model_used", cache_model),
                        },
                    )
                )
                if run_manager and cached_text:
                    await run_manager.on_llm_new_token(cached_text, chunk=chunk)
                yield chunk
                return

        invoke_kwargs = self._strip_internal_kwargs(kwargs)
        for idx, candidate in enumerate(self._candidate_remote_models(kwargs)):
            try:
                streamed = False
                streamed_parts: List[str] = []
                saw_tool_chunks = False
                async with acquire_subsystem_semaphore("llm"):
                    async for msg_chunk in candidate.astream(messages, stop=stop, **invoke_kwargs):
                        has_content = bool(msg_chunk and hasattr(msg_chunk, "content") and msg_chunk.content)
                        has_reasoning = bool(
                            msg_chunk and hasattr(msg_chunk, "additional_kwargs") and (
                                msg_chunk.additional_kwargs.get("reasoning_content") or msg_chunk.additional_kwargs.get("reasoning")
                            )
                        )
                        has_tool_chunks = bool(
                            msg_chunk and (
                                getattr(msg_chunk, "tool_calls", None)
                                or getattr(msg_chunk, "tool_call_chunks", None)
                            )
                        )
                        has_usage = bool(msg_chunk and getattr(msg_chunk, "usage_metadata", None))
                        if has_tool_chunks:
                            saw_tool_chunks = True
                        if has_content:
                            streamed_parts.append(str(msg_chunk.content))
                        if has_content or has_tool_chunks:
                            streamed = True
                            yield ChatGenerationChunk(message=msg_chunk)
                        elif has_reasoning:
                            yield ChatGenerationChunk(message=msg_chunk)
                        elif has_usage and streamed:
                            yield ChatGenerationChunk(message=msg_chunk)
                if streamed:
                    if cache is not None and not saw_tool_chunks:
                        full_text = "".join(streamed_parts)
                        if full_text.strip():
                            if hasattr(cache, "schedule_aset"):
                                cache.schedule_aset(
                                    messages,
                                    content=full_text,
                                    model_name=cache_model,
                                    metadata=cache_meta,
                                )
                            else:
                                await cache.aset(
                                    messages,
                                    content=full_text,
                                    model_name=cache_model,
                                    metadata=cache_meta,
                                )
                    return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                label = "Primary" if idx == 0 else f"Secondary[{idx}]"
                logger.warning(
                    "[LLM] %s ChatModel _astream failed: %s. Trying next failover target.",
                    label,
                    exc,
                )

        async for gen_chunk in self._effective_fallback(kwargs)._astream(messages, stop=stop, run_manager=run_manager, **invoke_kwargs):
            yield gen_chunk


def _supports_enable_thinking_toggle(
    provider: Optional[str],
    base_url: Optional[str],
) -> bool:
    """Returns True for OpenAI-compatible channels accepting extra_body={'enable_thinking': False}."""
    prov = (provider or "").strip().lower()
    base = (base_url or "").strip().lower()
    if prov == "local_fallback":
        return False
    if "api.openai.com" in base or "api.deepseek.com" in base:
        return False
    if prov == "openai" and not base:
        return False
    if prov == "deepseek" and not base:
        return False
    if prov == "ollama":
        return "/v1" in base
    if prov in ("vllm", "siliconflow", "dashscope", "qwen", "openai_compatible"):
        return True
    return bool(base)


def _resolve_provider_base(provider: str, base: Optional[str]) -> Optional[str]:
    resolved = base.strip().rstrip("/") if isinstance(base, str) and base.strip() else None
    if provider == "deepseek" and not resolved:
        resolved = "https://api.deepseek.com/v1"
    elif provider == "ollama" and not resolved:
        resolved = "http://127.0.0.1:11434/v1"
    elif provider == "vllm" and not resolved:
        resolved = "http://127.0.0.1:8000/v1"
    if resolved and "localhost" in resolved:
        resolved = resolved.replace("localhost", "127.0.0.1")
    return resolved


def _build_secondary_chat_models(
    *,
    temperature: float,
    max_tokens: int,
    streaming: bool,
    thinking: bool,
    request_timeout: Optional[float] = None,
) -> List[BaseChatModel]:
    """Builds optional secondary failover remote ChatModels when configured in Settings."""
    sec_provider = (getattr(settings, "LLM_SECONDARY_PROVIDER", None) or "").strip().lower()
    sec_base = _resolve_provider_base(sec_provider, getattr(settings, "LLM_SECONDARY_API_BASE", None))
    sec_key = getattr(settings, "LLM_SECONDARY_API_KEY", None)
    sec_model = (getattr(settings, "LLM_SECONDARY_MODEL", None) or "").strip()
    if not (sec_provider or sec_base or sec_key):
        return []
    if sec_provider == "local_fallback":
        return []

    model_name = sec_model or settings.LLM_MODEL
    timeout_read = max(0.5, float(request_timeout if request_timeout is not None else 120.0))
    try:
        if sec_provider == "ollama":
            native_base = sec_base.replace("/v1", "").rstrip("/") if sec_base else "http://127.0.0.1:11434"
            return [
                NativeOllamaChatModel(
                    model_name=model_name,
                    base_url=native_base,
                    think=thinking,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    streaming=streaming,
                    request_timeout=timeout_read,
                )
            ]
        is_local = any(h in (sec_base or "") for h in ["127.0.0.1", "localhost", "0.0.0.0"])
        timeout_cfg = httpx.Timeout(
            connect=min(5.0, timeout_read),
            read=timeout_read,
            write=min(10.0, timeout_read),
            pool=min(5.0, timeout_read),
        )
        async_client = get_async_http_client_or_ephemeral(trust_env=not is_local, timeout=timeout_cfg)
        sync_client = httpx.Client(trust_env=not is_local, timeout=timeout_cfg)
        sec_extra: Dict[str, Any] = {}
        if not thinking and _supports_enable_thinking_toggle(sec_provider, sec_base):
            sec_extra["extra_body"] = {"enable_thinking": False}
        return [
            EnterpriseChatOpenAI(
                model=model_name,
                api_key=SecretStr(sec_key or "ollama"),
                base_url=sec_base,
                temperature=temperature,
                max_completion_tokens=max_tokens,
                streaming=streaming,
                max_retries=0,
                http_async_client=async_client,
                http_client=sync_client,
                **sec_extra,
            )
        ]
    except Exception as exc:
        logger.debug("[LLM] Secondary failover model skipped (%s)", exc)
        return []


def get_chat_llm(
    model: Optional[str] = None,
    temperature: Optional[float] = None,
    stream: Optional[bool] = None,
    api_key: Optional[str] = None,
    api_base: Optional[str] = None,
    provider: Optional[str] = None,
    max_tokens: Optional[int] = None,
    thinking: Optional[bool] = None,
) -> BaseChatModel:
    """Factory function providing configured LangChain BaseChatModel instance.

    Priority:
    1. If runtime/explicit provider is 'local_fallback': returns LocalEnterpriseChatModel.
    2. If explicit API key, API base, or remote/local provider is set (DeepSeek, OpenAI, vLLM, Ollama):
       Returns `ResilientChatModel` wrapping `NativeOllamaChatModel` or `EnterpriseChatOpenAI` with automatic fallback.
    3. Fallback:
       Returns high-fidelity `LocalEnterpriseChatModel` for self-contained, zero-cost,
       100% offline development and unit tests.
    """
    from backend.core.runtime_config import get_runtime_config

    runtime_cfg = get_runtime_config()

    effective_provider = provider or runtime_cfg.llm_provider
    effective_key = api_key if api_key is not None else settings.LLM_API_KEY
    effective_base = api_base if api_base is not None else runtime_cfg.llm_api_base
    effective_model = model or runtime_cfg.llm_model
    effective_temp = temperature if temperature is not None else runtime_cfg.llm_temperature
    effective_max_tokens = max_tokens if max_tokens is not None else runtime_cfg.llm_max_tokens
    effective_thinking = thinking if thinking is not None else runtime_cfg.llm_thinking
    effective_stream = stream if stream is not None else settings.LLM_STREAM

    if effective_provider == "local_fallback":
        logger.info("[LLM] Initializing LocalEnterpriseChatModel (Admin Forced Offline Mode)")
        return LocalEnterpriseChatModel(
            model_name="local-enterprise-agent-v1",
            temperature=effective_temp,
            max_tokens=effective_max_tokens,
            streaming=effective_stream,
        )

    # Provider preset mappings
    if effective_provider == "deepseek" and not effective_base:
        effective_base = "https://api.deepseek.com/v1"
    elif effective_provider == "ollama" and not effective_base:
        effective_base = "http://127.0.0.1:11434/v1"
    elif effective_provider == "vllm" and not effective_base:
        effective_base = "http://127.0.0.1:8000/v1"

    # Normalize localhost to 127.0.0.1 for robust Windows local loopback
    if effective_base and "localhost" in effective_base:
        effective_base = effective_base.replace("localhost", "127.0.0.1")

    # Only instantiate remote ChatOpenAI if explicit settings/parameters are configured
    if effective_key or effective_base or effective_provider in ["openai", "deepseek", "vllm", "ollama"]:
        try:
            if effective_provider == "ollama":
                native_base = effective_base.replace("/v1", "").rstrip("/") if effective_base else "http://127.0.0.1:11434"
                logger.info(
                    "[LLM] Initializing ResilientChatModel with NativeOllamaChatModel (model=%s, think=%s, max_tokens=%s, base=%s)",
                    effective_model,
                    effective_thinking,
                    effective_max_tokens,
                    native_base,
                )
                ollama_model = NativeOllamaChatModel(
                    model_name=effective_model,
                    base_url=native_base,
                    think=effective_thinking,
                    temperature=effective_temp,
                    max_tokens=effective_max_tokens,
                    streaming=effective_stream,
                )
                secondary_models = _build_secondary_chat_models(
                    temperature=effective_temp,
                    max_tokens=effective_max_tokens,
                    streaming=effective_stream,
                    thinking=effective_thinking,
                )
                return ResilientChatModel(
                    primary_model=ollama_model,
                    secondary_models=secondary_models,
                    fallback_model=LocalEnterpriseChatModel(
                        model_name="local-enterprise-agent-v1",
                        temperature=effective_temp,
                        max_tokens=effective_max_tokens,
                        streaming=effective_stream,
                    ),
                )

            logger.info(
                "[LLM] Initializing ResilientChatModel with primary ChatOpenAI (model=%s, max_tokens=%s, base_url=%s)",
                effective_model,
                effective_max_tokens,
                effective_base,
            )
            # Disable system proxy inheritance for local loopback to avoid 502 Bad Gateway from local proxy tools (e.g. Clash/V2Ray)
            is_local = any(h in (effective_base or "") for h in ["127.0.0.1", "localhost", "0.0.0.0"])
            chat_timeout = httpx.Timeout(connect=10.0, read=120.0, write=10.0, pool=10.0)
            custom_async_client = get_async_http_client_or_ephemeral(
                trust_env=not is_local,
                timeout=chat_timeout,
            )
            custom_sync_client = httpx.Client(
                trust_env=not is_local,
                timeout=chat_timeout,
            )

            chat_extra: Dict[str, Any] = {}
            if not effective_thinking and _supports_enable_thinking_toggle(effective_provider, effective_base):
                chat_extra["extra_body"] = {"enable_thinking": False}

            chat_openai = EnterpriseChatOpenAI(
                model=effective_model,
                api_key=SecretStr(effective_key or "ollama"),
                base_url=effective_base,
                temperature=effective_temp,
                max_completion_tokens=effective_max_tokens,
                streaming=effective_stream,
                stream_usage=effective_stream,
                max_retries=0,
                http_async_client=custom_async_client,
                http_client=custom_sync_client,
                **chat_extra,
            )
            secondary_models = _build_secondary_chat_models(
                temperature=effective_temp,
                max_tokens=effective_max_tokens,
                streaming=effective_stream,
                thinking=effective_thinking,
            )
            return ResilientChatModel(
                primary_model=chat_openai,
                secondary_models=secondary_models,
                fallback_model=LocalEnterpriseChatModel(
                    model_name="local-enterprise-agent-v1",
                    temperature=effective_temp,
                    max_tokens=effective_max_tokens,
                    streaming=effective_stream,
                ),
            )
        except Exception as exc:
            logger.warning("[LLM] Failed to configure ChatOpenAI: %s. Using LocalEnterpriseChatModel.", exc)

    # Local fallback
    logger.info("[LLM] Initializing LocalEnterpriseChatModel (Zero-Cost Offline Streaming)")
    return LocalEnterpriseChatModel(
        model_name="local-enterprise-agent-v1",
        temperature=effective_temp,
        max_tokens=effective_max_tokens,
        streaming=effective_stream,
    )


def _build_lightweight_non_thinking_llm(
    timeout_sec: float = 2.5,
    max_tokens: int = 200,
    purpose: str = "router",
) -> Optional[BaseChatModel]:
    """Builds a fast, non-thinking, non-streaming LLM client for internal cognitive tasks.

    Returns None when running in offline/local_fallback mode so internal classifiers/rewriters
    fall back immediately to their deterministic engines with zero latency.
    """
    from backend.core.runtime_config import get_runtime_config

    runtime_cfg = get_runtime_config()
    effective_provider = runtime_cfg.llm_provider
    if effective_provider == "local_fallback":
        return None

    effective_key = settings.LLM_API_KEY
    effective_base = runtime_cfg.llm_api_base
    effective_model = runtime_cfg.llm_model

    if effective_provider == "deepseek" and not effective_base:
        effective_base = "https://api.deepseek.com/v1"
    elif effective_provider == "ollama" and not effective_base:
        effective_base = "http://127.0.0.1:11434/v1"
    elif effective_provider == "vllm" and not effective_base:
        effective_base = "http://127.0.0.1:8000/v1"

    if effective_base and "localhost" in effective_base:
        effective_base = effective_base.replace("localhost", "127.0.0.1")

    has_live_backend = bool(
        effective_key
        or effective_base
        or effective_provider in ("openai", "deepseek", "vllm", "ollama")
    )
    if not has_live_backend:
        return None

    bounded_timeout = max(0.5, float(timeout_sec))
    bounded_tokens = max(64, int(max_tokens))
    try:
        if effective_provider == "ollama":
            native_base = (
                effective_base.replace("/v1", "").rstrip("/")
                if effective_base
                else "http://127.0.0.1:11434"
            )
            return NativeOllamaChatModel(
                model_name=effective_model,
                base_url=native_base,
                think=False,
                temperature=0.0,
                max_tokens=bounded_tokens,
                streaming=False,
                request_timeout=bounded_timeout,
            )

        is_local = any(h in (effective_base or "") for h in ["127.0.0.1", "localhost", "0.0.0.0"])
        custom_async_client = get_async_http_client_or_ephemeral(
            trust_env=not is_local,
            timeout=httpx.Timeout(
                connect=min(1.0, bounded_timeout),
                read=bounded_timeout,
                write=min(5.0, bounded_timeout),
                pool=min(2.0, bounded_timeout),
            ),
        )
        light_extra: Dict[str, Any] = {}
        if _supports_enable_thinking_toggle(effective_provider, effective_base):
            light_extra["extra_body"] = {"enable_thinking": False}
        return ChatOpenAI(
            model=effective_model,
            api_key=SecretStr(effective_key or "ollama"),
            base_url=effective_base,
            temperature=0.0,
            max_completion_tokens=bounded_tokens,
            streaming=False,
            max_retries=0,
            http_async_client=custom_async_client,
            **light_extra,
        )
    except Exception as exc:
        logger.debug("[LLM] Unable to instantiate lightweight %s LLM: %s", purpose, exc)
        return None


def get_router_llm(timeout_sec: float = 2.5) -> Optional[BaseChatModel]:
    """Returns a fast, non-thinking, non-streaming LLM client for intent classification."""
    return _build_lightweight_non_thinking_llm(
        timeout_sec=timeout_sec,
        max_tokens=200,
        purpose="router",
    )


def get_rewriter_llm(timeout_sec: float = 2.5, max_tokens: int = 320) -> Optional[BaseChatModel]:
    """Returns a fast, non-thinking, non-streaming LLM client for contextual query rewriting."""
    return _build_lightweight_non_thinking_llm(
        timeout_sec=timeout_sec,
        max_tokens=max_tokens,
        purpose="query_rewriter",
    )


def get_slot_extractor_llm(timeout_sec: float = 2.5, max_tokens: int = 360) -> Optional[BaseChatModel]:
    """Returns a fast, non-thinking, non-streaming LLM client for semantic slot extraction."""
    return _build_lightweight_non_thinking_llm(
        timeout_sec=timeout_sec,
        max_tokens=max_tokens,
        purpose="slot_extractor",
    )


def get_hyde_llm(timeout_sec: float = 2.5, max_tokens: int = 220) -> Optional[BaseChatModel]:
    """Returns a fast, non-thinking, non-streaming LLM client for internal HyDE generation."""
    return _build_lightweight_non_thinking_llm(
        timeout_sec=timeout_sec,
        max_tokens=max_tokens,
        purpose="hyde",
    )


def get_eval_judge_llm(timeout_sec: float = 10.0, max_tokens: int = 512) -> Optional[BaseChatModel]:
    """Returns a fast, non-thinking, non-streaming LLM client for 0/1 evaluation claim judging."""
    return _build_lightweight_non_thinking_llm(
        timeout_sec=timeout_sec,
        max_tokens=max_tokens,
        purpose="eval_judge",
    )


def get_summarizer_llm(
    timeout_sec: Optional[float] = None,
    max_tokens: Optional[int] = None,
) -> Optional[BaseChatModel]:
    """Returns a fast, non-thinking, non-streaming LLM client for internal context summarization."""
    eff_timeout = max(
        0.5,
        float(timeout_sec if timeout_sec is not None else getattr(settings, "CONTEXT_SUMMARY_TIMEOUT", 3.0)),
    )
    eff_max_tokens = max(
        64,
        int(max_tokens if max_tokens is not None else getattr(settings, "CONTEXT_SUMMARY_MAX_TOKENS", 320)),
    )
    return _build_lightweight_non_thinking_llm(
        timeout_sec=eff_timeout,
        max_tokens=eff_max_tokens,
        purpose="summarizer",
    )


def get_agent_llm(
    timeout_sec: Optional[float] = None,
    max_tokens: int = 1024,
) -> BaseChatModel:
    """Returns a non-thinking, non-streaming BaseChatModel for ReAct tool planning with offline fallback."""
    from backend.core.runtime_config import get_runtime_config

    runtime_cfg = get_runtime_config()
    effective_provider = runtime_cfg.llm_provider
    effective_timeout = max(
        0.5,
        float(timeout_sec if timeout_sec is not None else getattr(settings, "AGENT_LLM_TIMEOUT", 15.0)),
    )
    bounded_tokens = max(128, int(max_tokens))

    fallback = LocalEnterpriseChatModel(
        model_name="local-enterprise-agent-v1",
        temperature=0.0,
        max_tokens=bounded_tokens,
        streaming=False,
    )
    if effective_provider == "local_fallback":
        return fallback

    effective_key = settings.LLM_API_KEY
    effective_base = runtime_cfg.llm_api_base
    effective_model = runtime_cfg.llm_model

    if effective_provider == "deepseek" and not effective_base:
        effective_base = "https://api.deepseek.com/v1"
    elif effective_provider == "ollama" and not effective_base:
        effective_base = "http://127.0.0.1:11434/v1"
    elif effective_provider == "vllm" and not effective_base:
        effective_base = "http://127.0.0.1:8000/v1"

    if effective_base and "localhost" in effective_base:
        effective_base = effective_base.replace("localhost", "127.0.0.1")

    has_live_backend = bool(
        effective_key
        or effective_base
        or effective_provider in ("openai", "deepseek", "vllm", "ollama")
    )
    if not has_live_backend:
        return fallback

    try:
        if effective_provider == "ollama":
            native_base = (
                effective_base.replace("/v1", "").rstrip("/")
                if effective_base
                else "http://127.0.0.1:11434"
            )
            primary_ollama = NativeOllamaChatModel(
                model_name=effective_model,
                base_url=native_base,
                think=False,
                temperature=0.0,
                max_tokens=bounded_tokens,
                streaming=False,
                request_timeout=effective_timeout,
            )
            secondary_models = _build_secondary_chat_models(
                temperature=0.0,
                max_tokens=bounded_tokens,
                streaming=False,
                thinking=False,
                request_timeout=effective_timeout,
            )
            return ResilientChatModel(
                primary_model=primary_ollama,
                secondary_models=secondary_models,
                fallback_model=fallback,
            )

        is_local = any(h in (effective_base or "") for h in ["127.0.0.1", "localhost", "0.0.0.0"])
        custom_async_client = get_async_http_client_or_ephemeral(
            trust_env=not is_local,
            timeout=httpx.Timeout(
                connect=min(2.0, effective_timeout),
                read=effective_timeout,
                write=min(10.0, effective_timeout),
                pool=min(5.0, effective_timeout),
            ),
        )
        agent_extra: Dict[str, Any] = {}
        if _supports_enable_thinking_toggle(effective_provider, effective_base):
            agent_extra["extra_body"] = {"enable_thinking": False}
        primary_openai = EnterpriseChatOpenAI(
            model=effective_model,
            api_key=SecretStr(effective_key or "ollama"),
            base_url=effective_base,
            temperature=0.0,
            max_completion_tokens=bounded_tokens,
            streaming=False,
            max_retries=0,
            http_async_client=custom_async_client,
            **agent_extra,
        )
        secondary_models = _build_secondary_chat_models(
            temperature=0.0,
            max_tokens=bounded_tokens,
            streaming=False,
            thinking=False,
            request_timeout=effective_timeout,
        )
        return ResilientChatModel(
            primary_model=primary_openai,
            secondary_models=secondary_models,
            fallback_model=fallback,
        )
    except Exception as exc:
        logger.debug("[LLM] Unable to build primary agent LLM (%s); using offline fallback.", exc)
        return fallback


def get_llm_info() -> Dict[str, Any]:
    """Returns diagnostics and configuration telemetry for the LLM subsystem."""
    from backend.core.runtime_config import get_runtime_config, resolve_active_engine_name

    cfg = get_runtime_config()
    has_key = bool(settings.LLM_API_KEY and settings.LLM_API_KEY.strip())
    active_engine = resolve_active_engine_name(cfg)

    return {
        "provider": cfg.llm_provider,
        "model": cfg.llm_model,
        "api_base": cfg.llm_api_base or "built-in-local",
        "has_api_key": has_key,
        "thinking": cfg.llm_thinking,
        "temperature": cfg.llm_temperature,
        "max_tokens": cfg.llm_max_tokens,
        "streaming": settings.LLM_STREAM,
        "active_engine": active_engine,
    }

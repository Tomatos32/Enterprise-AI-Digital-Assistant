"""Bounded Multi-Step ReAct Planner Node with Tool Binding & Token Budgets."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
from typing import Any, Dict, List

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

from backend.core.config import settings
from backend.core.llm import get_agent_llm
from backend.core.metrics import estimate_token_count, record_llm_tokens
from backend.core.runtime_config import get_runtime_config, resolve_active_engine_name
from backend.graph.state import AgentState
from backend.tools.registry import registry

logger = logging.getLogger(__name__)
_THINK_RE = re.compile(r"<think>.*?</think>", flags=re.S | re.I)


def _strip_thinking(text: str) -> str:
    return _THINK_RE.sub("", text or "").strip()


def _supports_config_kwarg(fn: Any) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return True
    return "config" in sig.parameters or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )


def _close_async_clients_sync_collect(*objs: Any) -> List[Any]:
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
        for attr in ("primary_model", "bound"):
            nested = getattr(obj, attr, None)
            if nested is not None:
                queue.append(nested)
    return clients


def _current_turn_messages(messages: List[BaseMessage]) -> List[BaseMessage]:
    last_human_idx = -1
    for idx in range(len(messages) - 1, -1, -1):
        if isinstance(messages[idx], HumanMessage):
            last_human_idx = idx
            break
    if last_human_idx == -1:
        return list(messages[-4:])
    history_slice = [
        m
        for m in messages[max(0, last_human_idx - 4) : last_human_idx]
        if isinstance(m, (HumanMessage, AIMessage)) and not getattr(m, "tool_calls", None)
    ]
    return history_slice + list(messages[last_human_idx:])


def _summarize_partial_outputs(messages: List[BaseMessage]) -> str:
    last_human_idx = -1
    for idx in range(len(messages) - 1, -1, -1):
        if isinstance(messages[idx], HumanMessage):
            last_human_idx = idx
            break
    turn_msgs = messages[last_human_idx + 1 :] if last_human_idx >= 0 else messages
    summaries: List[str] = []
    for m in turn_msgs:
        if not isinstance(m, ToolMessage):
            continue
        tool_name = str(getattr(m, "name", "") or "tool")
        raw = str(getattr(m, "content", "") or "").strip()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except Exception:
            summaries.append(f"{tool_name}: {raw[:200]}")
            continue
        if isinstance(parsed, dict) and str(parsed.get("status", "")).upper() in (
            "VALIDATION_ERROR",
            "VALIDATION_EXHAUSTED",
            "CIRCUIT_BREAKER",
        ):
            continue
        summaries.append(f"{tool_name}: {json.dumps(parsed, ensure_ascii=False)[:320]}")
    if summaries:
        return "已完成部分协同查询与处理，当前已获取结果如下：\n" + "\n".join(f"- {s}" for s in summaries)
    return "当前多步协同任务已达到执行步数或预算上限，请补充更明确的参数或拆分指令后重试。"


def _build_agent_prompt_messages(state: AgentState, metadata: Dict[str, Any]) -> List[BaseMessage]:
    lines = [
        "你是企业数字员工系统的多步协同 ReAct 规划器。",
        "你的职责是分析用户目标与当前已返回的业务工具观测结果（ToolMessage），决定下一步行动：",
        "1. 若仍需调用业务工具获取信息或执行操作，请仅发出必要的工具调用（支持并行调用多个独立工具）；",
        "2. 严禁重复调用完全相同的工具与参数；若工具返回参数校验错误（VALIDATION_ERROR），请严格依据 error_summary 与 expected_schema 修正后重试；",
        "3. 严禁编造员工邮箱、工号、库存数量或商品单价（如create_purchase缺少单价且用户未提供时，不要猜测价格）；",
        "4. 当所需工具均已执行完成并获得观测结果后，请不再发起工具调用，直接用专业中文汇总最终结论。",
    ]
    requester_parts: List[str] = []
    if metadata.get("display_name"):
        requester_parts.append(f"姓名={metadata['display_name']}")
    if metadata.get("department"):
        requester_parts.append(f"部门={metadata['department']}")
    if metadata.get("user_role"):
        requester_parts.append(f"角色={metadata['user_role']}")
    if requester_parts:
        lines.append("当前发起人上下文：" + "，".join(requester_parts))

    context_docs = state.get("context") or []
    if context_docs:
        snippets: List[str] = []
        for idx, doc in enumerate(context_docs[:3], 1):
            snippet = str(doc.get("content") or "").strip()[:320]
            if snippet:
                src = str((doc.get("metadata") or {}).get("source_file") or f"制度片段{idx}")
                snippets.append(f"[{idx}] 《{src}》: {snippet}")
        if snippets:
            lines.append("已检索参考资料：\n" + "\n".join(snippets))

    messages = list(state.get("messages") or [])
    return [SystemMessage(content="\n".join(lines)), *_current_turn_messages(messages)]


async def agent_node(state: AgentState) -> Dict[str, Any]:
    """Bounded ReAct planner node enforcing step/token budgets and isolated LLM tool binding."""
    metadata = dict(state.get("metadata") or {})
    messages = list(state.get("messages") or [])
    agent_steps = int(state.get("agent_steps") or 0)
    token_budget_used = int(state.get("token_budget_used") or 0)

    raw_max_steps = metadata.get("max_steps")
    raw_max_budget = metadata.get("max_token_budget")
    raw_timeout = metadata.get("agent_llm_timeout")
    max_steps = max(1, int(raw_max_steps if raw_max_steps is not None else getattr(settings, "AGENT_MAX_STEPS", 6)))
    max_token_budget = max(
        10, int(raw_max_budget if raw_max_budget is not None else getattr(settings, "AGENT_MAX_TOKEN_BUDGET", 12000))
    )
    timeout_sec = max(
        0.5, float(raw_timeout if raw_timeout is not None else getattr(settings, "AGENT_LLM_TIMEOUT", 15.0))
    )

    if metadata.get("react_halted"):
        metadata["react_active"] = False
        metadata.setdefault("agent_draft_answer", _summarize_partial_outputs(messages))
        return {"metadata": metadata, "current_step": "agent_completed"}

    if agent_steps >= max_steps:
        metadata["react_active"] = False
        metadata["react_halted"] = True
        metadata["halt_reason"] = "MAX_STEPS_EXCEEDED"
        metadata["agent_draft_answer"] = _summarize_partial_outputs(messages)
        logger.info("[AgentNode] Halting ReAct loop: agent_steps=%s >= max_steps=%s", agent_steps, max_steps)
        return {"metadata": metadata, "current_step": "agent_completed"}

    if token_budget_used >= max_token_budget:
        metadata["react_active"] = False
        metadata["react_halted"] = True
        metadata["halt_reason"] = "TOKEN_BUDGET_EXCEEDED"
        metadata["agent_draft_answer"] = _summarize_partial_outputs(messages)
        logger.info(
            "[AgentNode] Halting ReAct loop: token_budget_used=%s >= max_token_budget=%s",
            token_budget_used,
            max_token_budget,
        )
        return {"metadata": metadata, "current_step": "agent_completed"}

    prompt_messages = _build_agent_prompt_messages(state, metadata)
    llm = get_agent_llm(timeout_sec=timeout_sec, max_tokens=1024)
    openai_tools = registry.get_openai_tools()
    bound_llm = llm.bind_tools(openai_tools) if hasattr(llm, "bind_tools") else llm

    response_obj: Any = None
    clients_to_close = _close_async_clients_sync_collect(llm, bound_llm)
    try:
        invoke_fn = bound_llm.ainvoke
        if _supports_config_kwarg(invoke_fn):
            coro = invoke_fn(prompt_messages, config={"callbacks": [], "tags": ["internal_agent"]})
        else:
            coro = invoke_fn(prompt_messages)
        response_obj = await asyncio.wait_for(coro, timeout=timeout_sec)
    except Exception as exc:
        logger.warning("[AgentNode] ReAct planner invocation failed (%s): %s", type(exc).__name__, exc)
        metadata["react_active"] = False
        metadata["react_halted"] = True
        metadata["halt_reason"] = f"AGENT_LLM_ERROR:{type(exc).__name__}"
        metadata["agent_draft_answer"] = _summarize_partial_outputs(messages)
        return {
            "agent_steps": agent_steps + 1,
            "metadata": metadata,
            "current_step": "agent_completed",
        }
    finally:
        for client in clients_to_close:
            try:
                await client.aclose()
            except Exception:
                pass

    raw_content = getattr(response_obj, "content", "")
    clean_content = _strip_thinking(raw_content if isinstance(raw_content, str) else str(raw_content or ""))
    tool_calls = list(getattr(response_obj, "tool_calls", None) or [])
    invalid_tool_calls = list(getattr(response_obj, "invalid_tool_calls", None) or [])

    usage = getattr(response_obj, "usage_metadata", None)
    in_tok = int(usage.get("input_tokens") or 0) if isinstance(usage, dict) else 0
    out_tok = int(usage.get("output_tokens") or 0) if isinstance(usage, dict) else 0
    if in_tok <= 0:
        in_tok = estimate_token_count("\n".join(str(getattr(m, "content", "")) for m in prompt_messages))
    if out_tok <= 0:
        tool_text = json.dumps(tool_calls or invalid_tool_calls, ensure_ascii=False) if (tool_calls or invalid_tool_calls) else ""
        out_tok = estimate_token_count(f"{clean_content} {tool_text}".strip())

    runtime_cfg = get_runtime_config()
    metric_model = (
        "local-enterprise-agent-v1"
        if runtime_cfg.llm_provider == "local_fallback"
        else (runtime_cfg.llm_model or resolve_active_engine_name(runtime_cfg))
    )
    try:
        record_llm_tokens(metric_model, "input", in_tok)
        record_llm_tokens(metric_model, "output", out_tok)
    except Exception:
        pass

    new_steps = agent_steps + 1
    new_budget = token_budget_used + in_tok + out_tok

    if tool_calls or invalid_tool_calls:
        metadata["react_active"] = True
        ai_msg = AIMessage(
            content=clean_content,
            tool_calls=tool_calls,
            invalid_tool_calls=invalid_tool_calls,
        )
        return {
            "messages": [ai_msg],
            "agent_steps": new_steps,
            "token_budget_used": new_budget,
            "metadata": metadata,
            "current_step": "agent_planned",
        }

    metadata["react_active"] = False
    if clean_content:
        metadata["agent_draft_answer"] = clean_content
    return {
        "agent_steps": new_steps,
        "token_budget_used": new_budget,
        "metadata": metadata,
        "current_step": "agent_completed",
    }
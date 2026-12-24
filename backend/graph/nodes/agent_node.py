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
from backend.core.context_window import (
    AgentPromptBuildResult,
    build_agent_prompt_messages,
    count_text_tokens,
    filter_history_for_turn,
    sanitize_window_messages,
    trim_tool_output,
)
from backend.core.http_pool import close_if_not_pooled
from backend.core.llm import extract_token_usage, get_agent_llm
from backend.core.metrics import estimate_token_count, record_llm_cached_tokens, record_llm_tokens
from backend.core.resilience import async_retry_with_backoff
from backend.core.runtime_config import get_runtime_config, resolve_active_engine_name
from backend.graph.state import AgentState
from backend.tools.registry import registry
from backend.tools.tool_index import aretrieve_tools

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
            summaries.append(f"{tool_name}: {trim_tool_output(raw, max_tokens=200, tool_name=tool_name)}")
            continue
        if isinstance(parsed, dict) and str(parsed.get("status", "")).upper() in (
            "VALIDATION_ERROR",
            "VALIDATION_EXHAUSTED",
            "CIRCUIT_BREAKER",
        ):
            continue
        summaries.append(
            f"{tool_name}: {trim_tool_output(json.dumps(parsed, ensure_ascii=False), max_tokens=240, tool_name=tool_name)}"
        )
    if summaries:
        return "已完成部分协同查询与处理，当前已获取结果如下：\n" + "\n".join(f"- {s}" for s in summaries)
    return "当前多步协同任务已达到执行步数或预算上限，请补充更明确的参数或拆分指令后重试。"


def _build_agent_prompt_result(state: AgentState, metadata: Dict[str, Any]) -> AgentPromptBuildResult:
    messages = list(state.get("messages") or [])
    intent = str(state.get("intent") or "").strip().lower()
    secondary_intent = str(state.get("secondary_intent") or metadata.get("secondary_intent") or "").strip().lower()

    last_human_idx = -1
    for idx in range(len(messages) - 1, -1, -1):
        if isinstance(messages[idx], HumanMessage):
            last_human_idx = idx
            break
    prior_msgs = messages[:last_human_idx] if last_human_idx >= 0 else []
    active_msgs = messages[last_human_idx:] if last_human_idx >= 0 else messages
    active_query = (
        str(getattr(active_msgs[0], "content", "") or "")
        if active_msgs and isinstance(active_msgs[0], HumanMessage)
        else ""
    )

    raw_summary = str(state.get("conversation_summary") or "")
    filtered_prior, filtered_summary = filter_history_for_turn(
        prior_msgs,
        intent=intent or "agent",
        secondary_intent=secondary_intent,
        metadata=metadata,
        conversation_summary=raw_summary,
        current_query=active_query,
    )
    normalized_prior = sanitize_window_messages(
        [
            m
            for m in prior_msgs
            if not isinstance(m, SystemMessage)
            and not str(getattr(m, "content", "") or "").startswith("[动态上下文]")
        ]
    )
    prior_was_pruned = len(filtered_prior) < len(normalized_prior)
    effective_drift = bool(metadata.get("topic_drift_detected")) or prior_was_pruned

    kb_tool_ran = any(
        isinstance(m, ToolMessage) and str(getattr(m, "name", "") or "") == "search_knowledge_base"
        for m in active_msgs
    )
    is_compound_retrieve = (secondary_intent == "agent") or bool(metadata.get("_retrieval_pass_1_done"))

    raw_context = list(state.get("context") or [])
    if intent == "agent" and not (is_compound_retrieve or kb_tool_ran):
        effective_context: List[Dict[str, Any]] = []
    elif effective_drift and not (bool(metadata.get("_retrieval_pass_1_done")) or kb_tool_ran):
        effective_context = []
    else:
        effective_context = raw_context

    filtered_messages = [*filtered_prior, *active_msgs] if last_human_idx >= 0 else messages
    agent_meta = dict(metadata)
    for stale_flag in (
        "escalate_to_ticket_confirm",
        "ticket_confirm_cancelled",
        "ticket_confirm_result",
        "ticket_drafts",
        "slot_clarification_needed",
    ):
        agent_meta.pop(stale_flag, None)
    agent_meta["intent"] = intent or "agent"
    if secondary_intent:
        agent_meta["secondary_intent"] = secondary_intent

    return build_agent_prompt_messages(
        state_messages=filtered_messages,
        metadata=agent_meta,
        context_docs=effective_context,
        conversation_summary=filtered_summary,
        session_id=str(state.get("session_id") or ""),
    )


def _build_agent_prompt_messages(state: AgentState, metadata: Dict[str, Any]) -> List[BaseMessage]:
    return _build_agent_prompt_result(state, metadata).prompt_messages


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

    if metadata.get("escalate_to_ticket_confirm"):
        metadata["react_active"] = False
        return {"metadata": metadata, "current_step": "escalated_to_ticket_confirm"}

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

    prompt_build = _build_agent_prompt_result(state, metadata)
    prompt_messages = prompt_build.prompt_messages

    human_turns = [str(getattr(m, "content", "") or "") for m in messages if isinstance(m, HumanMessage)]
    active_user_query = human_turns[-1] if human_turns else ""
    prev_user_turn = human_turns[-2] if len(human_turns) >= 2 else ""
    tool_domain = str(metadata.get("tool_domain") or metadata.get("domain") or "").strip()
    tool_hint = str(metadata.get("tool_hint") or "").strip()
    called_tools_list: List[str] = []
    seen_called: set[str] = set()
    for msg in messages:
        if isinstance(msg, ToolMessage):
            t_name = str(getattr(msg, "name", "") or "").strip()
            if t_name and t_name not in seen_called:
                seen_called.add(t_name)
                called_tools_list.append(t_name)
        elif isinstance(msg, AIMessage):
            for tc in list(getattr(msg, "tool_calls", None) or []):
                t_name = str((tc or {}).get("name") or "").strip() if isinstance(tc, dict) else ""
                if t_name and t_name not in seen_called:
                    seen_called.add(t_name)
                    called_tools_list.append(t_name)

    retrieval = await aretrieve_tools(
        active_user_query,
        prev_user_turn=prev_user_turn,
        domain=tool_domain,
        tool_hint=tool_hint,
        called_tools=called_tools_list,
    )
    metadata["retrieved_tool_names"] = list(retrieval.tool_names)
    metadata["tool_retrieval_mode"] = retrieval.mode
    metadata["tool_retrieval_domain"] = retrieval.domain
    metadata["tool_retrieval_count"] = len(retrieval.tool_names)

    llm = get_agent_llm(timeout_sec=timeout_sec, max_tokens=1024)
    openai_tools = registry.get_openai_tools(names=retrieval.tool_names)
    bound_llm = llm.bind_tools(openai_tools) if hasattr(llm, "bind_tools") else llm

    response_obj: Any = None
    clients_to_close = _close_async_clients_sync_collect(llm, bound_llm)
    try:
        invoke_fn = bound_llm.ainvoke

        async def _call_agent_llm() -> Any:
            if _supports_config_kwarg(invoke_fn):
                return await invoke_fn(prompt_messages, config={"callbacks": [], "tags": ["internal_agent"]})
            return await invoke_fn(prompt_messages)

        response_obj = await asyncio.wait_for(
            async_retry_with_backoff(_call_agent_llm, semaphore_name="llm"),
            timeout=timeout_sec,
        )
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
            await close_if_not_pooled(client)

    raw_content = getattr(response_obj, "content", "")
    clean_content = _strip_thinking(raw_content if isinstance(raw_content, str) else str(raw_content or ""))
    tool_calls = list(getattr(response_obj, "tool_calls", None) or [])
    invalid_tool_calls = list(getattr(response_obj, "invalid_tool_calls", None) or [])

    usage = extract_token_usage(response_obj)
    in_tok = usage["input_tokens"]
    out_tok = usage["output_tokens"]
    cached_tok = usage["cached_tokens"]
    if in_tok <= 0:
        prompt_text = "\n".join(str(getattr(m, "content", "")) for m in prompt_messages)
        in_tok = count_text_tokens(prompt_text) or estimate_token_count(prompt_text)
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
        record_llm_cached_tokens(metric_model, cached_tok)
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
        planned_out: Dict[str, Any] = {
            "messages": [ai_msg],
            "agent_steps": new_steps,
            "token_budget_used": new_budget,
            "metadata": metadata,
            "current_step": "agent_planned",
        }
        if prompt_build.effective_summary:
            planned_out["conversation_summary"] = prompt_build.effective_summary
        return planned_out

    metadata["react_active"] = False
    if clean_content:
        metadata["agent_draft_answer"] = clean_content
    done_out: Dict[str, Any] = {
        "agent_steps": new_steps,
        "token_budget_used": new_budget,
        "metadata": metadata,
        "current_step": "agent_completed",
    }
    if prompt_build.effective_summary:
        done_out["conversation_summary"] = prompt_build.effective_summary
    return done_out
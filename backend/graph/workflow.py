"""LangGraph StateGraph Workflow Construction & Persistent Checkpointer Integration."""

from typing import Any, Dict, List, Optional

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import StateGraph, END

from backend.core.config import settings
from backend.core.runtime_config import get_runtime_config
from backend.core.telemetry import (
    EnterpriseTraceCallbackHandler,
    get_current_trace_id,
)
from backend.graph.checkpointer import get_checkpointer
from backend.graph.state import AgentState
from backend.graph.nodes import (
    router_node,
    retrieve_node,
    agent_node,
    tool_node,
    approval_node,
    ticket_confirm_node,
    generate_node,
)
from backend.graph.nodes.generate_node import (
    _is_low_confidence_context,
    resolve_effective_min_score,
)


def route_intent(state: AgentState) -> str:
    """Conditional edge routing from router_node to retrieve, tool, approval, agent, or generate."""
    intent = state.get("intent", "chat")
    if intent == "retrieve":
        return "retrieve"
    if intent == "tool":
        return "tool"
    if intent == "approval":
        return "approval"
    if intent == "agent":
        return "agent"
    return "generate"


def route_after_retrieve(state: AgentState) -> str:
    """Conditional post-retrieval edge supporting bounded max-1 broadened re-retrieval and compound transitions."""
    retrieval_retry_count = int(state.get("retrieval_retry_count") or 0)
    max_retries = max(0, int(getattr(settings, "RETRIEVAL_MAX_RETRIES", 1)))
    context = state.get("context") or []
    min_score = resolve_effective_min_score(get_runtime_config())

    if retrieval_retry_count < max_retries and _is_low_confidence_context(context, min_score=min_score):
        return "retrieve"

    secondary = state.get("secondary_intent", "")
    if secondary == "tool":
        return "tool"
    if secondary == "approval":
        return "approval"
    if secondary == "agent":
        return "agent"
    return "generate"


def route_after_agent(state: AgentState) -> str:
    """Conditional post-agent edge routing tool plans to tool_node or finalized/halted runs to generate."""
    metadata = state.get("metadata") or {}
    if metadata.get("escalate_to_approval"):
        return "approval"
    if metadata.get("escalate_to_ticket_confirm"):
        return "ticket_confirm"
    if metadata.get("react_halted") or not metadata.get("react_active"):
        return "generate"
    messages = state.get("messages") or []
    last_msg = messages[-1] if messages else None
    if getattr(last_msg, "tool_calls", None) or getattr(last_msg, "invalid_tool_calls", None):
        return "tool"
    return "generate"


def route_after_tool(state: AgentState) -> str:
    """Conditional post-tool edge handling >5,000 RMB approval escalation, ticket confirm HITL & ReAct continuation."""
    metadata = state.get("metadata") or {}
    if metadata.get("escalate_to_approval"):
        return "approval"
    if metadata.get("escalate_to_ticket_confirm"):
        return "ticket_confirm"
    if metadata.get("react_halted"):
        return "generate"
    if state.get("intent") == "agent" or metadata.get("react_active"):
        return "agent"
    return "generate"


def build_graph(checkpointer: Optional[BaseCheckpointSaver[Any]] = None):
    """
    Constructs and compiles the bounded cyclic StateGraph for Enterprise AI Agent.
    Topology:
      START -> router -> (retrieve | tool | approval | agent | generate)
      retrieve -> (retrieve [<=1 retry] | tool | approval | agent | generate)
      agent -> (tool | approval | ticket_confirm | generate)
      tool -> (approval | ticket_confirm | agent | generate)
      approval -> generate -> END
      ticket_confirm -> generate -> END
    """
    builder = StateGraph(AgentState)

    # 1. Add Nodes
    builder.add_node("router", router_node)
    builder.add_node("retrieve", retrieve_node)
    builder.add_node("agent", agent_node)
    builder.add_node("tool", tool_node)
    builder.add_node("approval", approval_node)
    builder.add_node("ticket_confirm", ticket_confirm_node)
    builder.add_node("generate", generate_node)

    # 2. Set Entry Point and Conditional Edges
    builder.set_entry_point("router")

    builder.add_conditional_edges(
        "router",
        route_intent,
        {
            "retrieve": "retrieve",
            "tool": "tool",
            "approval": "approval",
            "agent": "agent",
            "generate": "generate",
        },
    )

    builder.add_conditional_edges(
        "retrieve",
        route_after_retrieve,
        {
            "retrieve": "retrieve",
            "tool": "tool",
            "approval": "approval",
            "agent": "agent",
            "generate": "generate",
        },
    )

    builder.add_conditional_edges(
        "agent",
        route_after_agent,
        {
            "tool": "tool",
            "approval": "approval",
            "ticket_confirm": "ticket_confirm",
            "generate": "generate",
        },
    )

    builder.add_conditional_edges(
        "tool",
        route_after_tool,
        {
            "approval": "approval",
            "ticket_confirm": "ticket_confirm",
            "agent": "agent",
            "generate": "generate",
        },
    )

    # 3. Direct Edges
    builder.add_edge("approval", "generate")
    builder.add_edge("ticket_confirm", "generate")
    builder.add_edge("generate", END)

    # 4. Add Persistent Checkpointer for Human-In-The-Loop & Cross-Restart Thread Persistence
    resolved_checkpointer = checkpointer if checkpointer is not None else get_checkpointer()
    compiled_graph = builder.compile(checkpointer=resolved_checkpointer)

    return compiled_graph


def create_trace_callback_handler(
    *,
    trace_id: Optional[str] = None,
    session_id: Optional[str] = None,
    thread_id: Optional[str] = None,
    user_id: Optional[str] = None,
    user_query: str = "",
) -> EnterpriseTraceCallbackHandler:
    """Creates a per-turn EnterpriseTraceCallbackHandler bridging LangGraph events to OTel & Langfuse."""
    return EnterpriseTraceCallbackHandler(
        trace_id=trace_id or get_current_trace_id(),
        session_id=session_id,
        thread_id=thread_id,
        user_id=user_id,
        user_query=user_query,
    )


def build_trace_run_config(
    thread_id: str,
    *,
    trace_id: Optional[str] = None,
    session_id: Optional[str] = None,
    user_id: Optional[str] = None,
    user_query: str = "",
    callbacks: Optional[List[Any]] = None,
    metadata: Optional[Dict[str, Any]] = None,
    attach_handler: bool = True,
) -> Dict[str, Any]:
    """Builds LangGraph RunnableConfig with unified trace_id metadata and white-box callback handler."""
    resolved_trace_id = trace_id or get_current_trace_id()
    cfg_callbacks: List[Any] = list(callbacks or [])
    if attach_handler:
        cfg_callbacks.append(
            create_trace_callback_handler(
                trace_id=resolved_trace_id,
                session_id=session_id,
                thread_id=thread_id,
                user_id=user_id,
                user_query=user_query,
            )
        )
    cfg_meta = dict(metadata or {})
    cfg_meta["trace_id"] = resolved_trace_id
    if session_id:
        cfg_meta["session_id"] = session_id
    if user_id:
        cfg_meta["user_id"] = user_id

    return {
        "configurable": {"thread_id": thread_id},
        "callbacks": cfg_callbacks,
        "metadata": cfg_meta,
    }


# Export default graph instance for LangGraph CLI & FastAPI integration
graph = build_graph()

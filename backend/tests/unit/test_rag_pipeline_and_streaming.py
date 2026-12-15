"""Unit and Integration Tests for Real RAG Pipeline, LLM Factory,

Self-Correction Reflection, and Token Streaming.
"""

import pytest
from langchain_core.messages import HumanMessage

from backend.core.llm import LocalEnterpriseChatModel, get_chat_llm, get_llm_info
from backend.graph.nodes.generate_node import generate_node
from backend.graph.state import AgentState
from backend.graph.workflow import graph


def test_llm_factory_and_telemetry():
    """Validates LLM factory configuration and telemetry reporting."""
    info = get_llm_info()
    assert "provider" in info
    assert "model" in info
    assert "streaming" in info
    assert "active_engine" in info

    llm = get_chat_llm()
    assert llm is not None
    assert hasattr(llm, "ainvoke")
    assert hasattr(llm, "astream")


@pytest.mark.asyncio
async def test_local_enterprise_chat_model_domains():
    """Validates domain-specific knowledge synthesis in LocalEnterpriseChatModel."""
    llm = LocalEnterpriseChatModel()

    # 1. Travel expense query
    travel_res = await llm.ainvoke(
        [
            HumanMessage(
                content="请问一线城市出差差旅住宿标准与餐饮补贴是多少？参考制度：01_FINANCE_TRAVEL_POLICY.md"
            )
        ]
    )
    assert any(kw in travel_res.content for kw in ["差旅", "住宿", "规章", "企业", "数字员工"])
    assert "[RAG Answer]" not in travel_res.content

    # 2. General chat query
    chat_res = await llm.ainvoke([HumanMessage(content="你好，请问你可以帮我做什么？")])
    assert "数字员工" in chat_res.content or "企业" in chat_res.content


@pytest.mark.asyncio
async def test_generate_node_with_rag_context():
    """Validates generate_node synthesizes grounded answers with citations when context is present."""
    sample_context = [
        {
            "content": (
                "3. 采购金额与审批权限矩阵：\n"
                "采购金额在 50,000 元以上的重大采购，须由部门总监审核后报 CFO 与分管 VP 联合审批。"
            ),
            "metadata": {
                "filename": "03_FINANCE_PROCUREMENT_LIMITS.md",
                "source": "03_FINANCE_PROCUREMENT_LIMITS.md",
                "section_header": "采购审批矩阵",
                "rerank_score": 0.85,
            },
        }
    ]

    state: AgentState = {
        "messages": [HumanMessage(content="重大采购金额超过50000元需要谁来审批？")],
        "user_id": "u_test_rag",
        "session_id": "s_test_rag",
        "intent": "retrieve",
        "context": sample_context,
        "metadata": {},
    }

    result = await generate_node(state)
    assert "messages" in result
    assert result["current_step"] == "completed"
    assert result["metadata"]["answer_kind"] == "rag"
    answer = result["messages"][0].content
    assert "[RAG Answer]" not in answer
    assert "【依据制度】" not in answer
    assert "50,000" in answer or "50000" in answer or "采购" in answer


@pytest.mark.asyncio
async def test_generate_node_self_correction_on_empty_context():
    """Validates generate_node triggers Self-Correction reflection when context is missing."""
    state: AgentState = {
        "messages": [HumanMessage(content="请问火星基地的飞船燃油补给标准是多少？")],
        "user_id": "u_test_reflect",
        "session_id": "s_test_reflect",
        "intent": "retrieve",
        "context": [],  # No relevant context found
        "metadata": {},
    }

    result = await generate_node(state)
    answer = result["messages"][0].content
    assert "[RAG Answer]" not in answer
    assert "【依据制度】" not in answer
    assert result["metadata"]["answer_kind"] == "refusal"
    # Must contain self-correction refusal or advice
    assert any(
        kw in answer
        for kw in ["未在知识库中检索到", "暂无直接命中", "暂未", "建议", "合规"]
    )


@pytest.mark.asyncio
async def test_generate_node_tool_and_chat_branches():
    """Validates generate_node handling for tool output and chat branches."""
    # Tool execution branch
    tool_state: AgentState = {
        "messages": [HumanMessage(content="申请加急开通VPN权限")],
        "user_id": "u_tool",
        "session_id": "s_tool",
        "intent": "tool",
        "metadata": {"tool_executed": True, "tool_output": "工单 TICKET-8899 已成功创建并推送到运维工单池"},
    }
    tool_res = await generate_node(tool_state)
    tool_ans = tool_res["messages"][0].content
    assert "[Tool Answer]" not in tool_ans
    assert "【依据制度】" not in tool_ans
    assert "执行结果汇报" not in tool_ans
    assert "系统操作记录" not in tool_ans
    assert "TICKET-8899" not in tool_ans
    assert "工单中心" in tool_ans
    assert tool_res["metadata"]["answer_kind"] == "tool"

    # Conversational branch
    chat_state: AgentState = {
        "messages": [HumanMessage(content="早安，今天天气不错")],
        "user_id": "u_chat",
        "session_id": "s_chat",
        "intent": "chat",
        "metadata": {},
    }
    chat_res = await generate_node(chat_state)
    chat_ans = chat_res["messages"][0].content
    assert "[Chat Answer]" not in chat_ans
    assert chat_res["metadata"]["answer_kind"] == "chat"
    assert any(kw in chat_ans for kw in ["您好", "企业", "数字员工", "助手", "天气"])


@pytest.mark.asyncio
async def test_astream_events_token_streaming():
    """Validates that LangGraph astream_events successfully triggers on_chat_model_stream

    with realistic token chunks for real-time WebSocket pushing.
    """
    initial_state: AgentState = {
        "messages": [HumanMessage(content="查询考勤迟到宽限与病假规定")],
        "user_id": "u_stream_test",
        "session_id": "s_stream_test",
        "current_step": "init",
        "metadata": {},
    }
    config = {"configurable": {"thread_id": "thread_stream_verification"}}

    streamed_tokens = []
    has_chat_model_event = False

    async for event in graph.astream_events(initial_state, config=config, version="v2"):
        kind = event.get("event")
        if kind == "on_chat_model_stream":
            has_chat_model_event = True
            chunk = event.get("data", {}).get("chunk")
            c = getattr(chunk, "content", "") if chunk else ""
            r = getattr(chunk, "additional_kwargs", {}).get("reasoning_content") if chunk else ""
            if c:
                streamed_tokens.append(c)
            elif r:
                streamed_tokens.append(r)

    assert has_chat_model_event is True
    assert len(streamed_tokens) > 0
    full_streamed_text = "".join(streamed_tokens)
    assert "[RAG Answer]" not in full_streamed_text
    assert "考勤" in full_streamed_text or "迟到" in full_streamed_text


def test_streaming_tag_filter_and_on_demand_sanitizer_zero_stall_and_zero_leak():
    """Verifies combined StreamingAnswerTagFilter + on-demand StreamingSanitizer streams Chinese cleanly without PII/tag leaks."""
    from backend.api.v1.chat_ws import StreamingAnswerTagFilter
    from backend.core.guardrails import StreamingSanitizer

    tag_filter = StreamingAnswerTagFilter()
    sanitizer = StreamingSanitizer(window_size=32)

    chunks = [
        "[",
        "RAG ",
        "Answer]: ",
        "根据规定，",
        "一线城市",
        "住宿上限",
        "为600元，",
        "联系138",
        "1234",
        "5678",
        "。",
        "\n【依据制度】：《04.md》",
    ]
    emitted: list[str] = []
    for ch in chunks:
        filtered = tag_filter.feed(ch)
        if filtered:
            safe = sanitizer.process_chunk(filtered)
            if safe:
                emitted.append(safe)
                assert "13812345678" not in safe

    # Ordinary Chinese chunk "一线城市" emits immediately inside the loop with zero stall
    assert "一线城市" in emitted

    rem = tag_filter.flush()
    if rem:
        extra = sanitizer.process_chunk(rem)
        if extra:
            emitted.append(extra)
    tail = sanitizer.flush()
    if tail:
        emitted.append(tail)

    final_stream = "".join(emitted)
    assert "[RAG Answer]" not in final_stream
    assert "【依据制度】" not in final_stream
    assert "13812345678" not in final_stream
    assert "138****5678" in final_stream
    assert "一线城市住宿上限为600元" in final_stream

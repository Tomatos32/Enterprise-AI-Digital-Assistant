"""Unit Tests for Issue-0074: Prefix Cache Layout, Atomic Windowing, Tool Trimming & Non-Blocking Summary."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
import importlib
import json
from pathlib import Path
import time
from typing import Any, Dict, List, Optional
import pytest
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from backend.core.config import settings
from backend.core.context_window import (
    DYNAMIC_CONTEXT_HEADER,
    STATIC_AGENT_SYSTEM_PROMPT,
    STATIC_GENERATE_APPROVAL_SYSTEM_PROMPT,
    STATIC_GENERATE_CHAT_SYSTEM_PROMPT,
    STATIC_GENERATE_RAG_SYSTEM_PROMPT,
    STATIC_GENERATE_SYSTEM_PROMPT,
    STATIC_GENERATE_TOOL_SYSTEM_PROMPT,
    aclose_background_summaries,
    asummarize_overflow_frames,
    build_deterministic_summary,
    clear_summary_cache,
    count_text_tokens,
    fit_atomic_window,
    group_atomic_turn_frames,
    sanitize_window_messages,
    trim_tool_message,
    trim_tool_output,
)
from backend.core.llm import (
    EnterpriseChatOpenAI,
    NativeOllamaChatModel,
    _normalize_openai_tools,
    extract_token_usage,
    get_summarizer_llm,
)
from backend.core.metrics import llm_cached_tokens_total
import backend.core.runtime_config as runtime_config_module
from backend.core.runtime_config import update_runtime_config
from backend.graph.nodes.router_node import router_node
from backend.tools.registry import ToolRegistry

generate_node_module = importlib.import_module("backend.graph.nodes.generate_node")
agent_node_module = importlib.import_module("backend.graph.nodes.agent_node")


@pytest.fixture(autouse=True)
def _clean_summary_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[None]:
    temp_cfg_file = tmp_path / "runtime_config.json"
    monkeypatch.setattr(runtime_config_module, "RUNTIME_CONFIG_PATH", temp_cfg_file)
    runtime_config_module.reset_runtime_config(updated_by="context_window_test_setup")
    clear_summary_cache()
    yield
    clear_summary_cache()
    runtime_config_module.reset_runtime_config(updated_by="context_window_test_teardown")


@pytest.mark.asyncio
async def test_generate_and_agent_prefix_cache_byte_identity_across_users_and_turns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Static SystemMessage[0] stays byte-identical across users, timestamps, RAG docs, and turns."""
    update_runtime_config({"system_prompt_instruction": "", "llm_provider": "auto"}, updated_by="ctx_test")

    captured_gen: List[List[BaseMessage]] = []

    class _CapturingGenLLM:
        async def ainvoke(self, messages: Any) -> AIMessage:
            captured_gen.append(list(messages))
            return AIMessage(
                content="[RAG Answer]: 依据制度规定，一线城市住宿上限为600元/晚。",
                usage_metadata={
                    "input_tokens": 120,
                    "output_tokens": 25,
                    "total_tokens": 145,
                    "input_token_details": {"cache_read": 90},
                },
            )

    monkeypatch.setattr(generate_node_module, "get_chat_llm", lambda: _CapturingGenLLM())

    # User A (employee) with RAG context A
    await generate_node_module.generate_node(
        {
            "messages": [HumanMessage(content="出差住宿标准是多少？")],
            "user_id": "emp_a",
            "session_id": "sess_a",
            "intent": "retrieve",
            "context": [
                {
                    "content": "一线城市出差住宿上限 600 元/晚。",
                    "metadata": {"source_file": "04_FINANCE_TRAVEL.md", "rerank_score": 0.91},
                }
            ],
            "metadata": {"display_name": "张三", "department": "研发部", "user_role": "employee"},
        }
    )

    # User B (manager) with multi-turn history + different RAG context B
    await generate_node_module.generate_node(
        {
            "messages": [
                HumanMessage(content="你好"),
                AIMessage(content="您好，请问有什么可以帮您？"),
                HumanMessage(content="大额采购谁审批？"),
            ],
            "user_id": "mgr_b",
            "session_id": "sess_b",
            "intent": "retrieve",
            "context": [
                {
                    "content": "采购金额超过5万元须由CFO审批。",
                    "metadata": {"source_file": "02_PROCUREMENT.md", "rerank_score": 0.89},
                }
            ],
            "metadata": {"display_name": "李主管", "department": "财务部", "user_role": "manager"},
        }
    )

    assert len(captured_gen) == 2
    sys_a = captured_gen[0][0]
    sys_b = captured_gen[1][0]
    assert isinstance(sys_a, SystemMessage) and isinstance(sys_b, SystemMessage)
    assert sys_a.content == STATIC_GENERATE_RAG_SYSTEM_PROMPT
    assert sys_a.content == sys_b.content  # Exact byte identity across different users/contexts
    for forbidden in ("张三", "李主管", "04_FINANCE_TRAVEL.md", "02_PROCUREMENT.md", "[Tool Answer]", "工单", "工具"):
        assert forbidden not in str(sys_a.content)
    for prompt_const in (
        STATIC_GENERATE_RAG_SYSTEM_PROMPT,
        STATIC_GENERATE_TOOL_SYSTEM_PROMPT,
        STATIC_GENERATE_APPROVAL_SYSTEM_PROMPT,
        STATIC_GENERATE_CHAT_SYSTEM_PROMPT,
        STATIC_GENERATE_SYSTEM_PROMPT,
    ):
        for leaked_tag in ("[RAG Answer]", "[Tool Answer]", "[Chat Answer]", "【依据制度】", "执行结果汇报", "系统操作记录"):
            assert leaked_tag not in prompt_const
    assert STATIC_GENERATE_SYSTEM_PROMPT != STATIC_GENERATE_RAG_SYSTEM_PROMPT
    assert STATIC_GENERATE_CHAT_SYSTEM_PROMPT != STATIC_GENERATE_TOOL_SYSTEM_PROMPT
    assert "[Tool Answer]" not in STATIC_GENERATE_APPROVAL_SYSTEM_PROMPT

    # Dynamic context sits strictly after static SystemMessage & history, and before final user query
    assert str(captured_gen[0][1].content).startswith(DYNAMIC_CONTEXT_HEADER)
    assert "04_FINANCE_TRAVEL.md" in str(captured_gen[0][1].content)
    assert captured_gen[0][-1].content == "出差住宿标准是多少？"

    assert str(captured_gen[1][-2].content).startswith(DYNAMIC_CONTEXT_HEADER)
    assert "李主管" in str(captured_gen[1][-2].content)
    assert captured_gen[1][-1].content == "大额采购谁审批？"

    # Tool branch uses strictly static STATIC_GENERATE_TOOL_SYSTEM_PROMPT byte-identically across users
    await generate_node_module.generate_node(
        {
            "messages": [HumanMessage(content="创建VPN报障工单")],
            "user_id": "emp_t1",
            "session_id": "sess_t1",
            "intent": "tool",
            "context": [],
            "metadata": {
                "display_name": "赵六",
                "department": "研发部",
                "user_role": "employee",
                "tool_executed": True,
                "tool_output": "工单 TICK-1001 创建成功",
            },
        }
    )
    await generate_node_module.generate_node(
        {
            "messages": [HumanMessage(content="查询MacBook库存")],
            "user_id": "emp_t2",
            "session_id": "sess_t2",
            "intent": "tool",
            "context": [],
            "metadata": {
                "display_name": "孙七",
                "department": "行政部",
                "user_role": "manager",
                "tool_executed": True,
                "tool_output": "MacBook Pro 库存 15 台",
            },
        }
    )
    assert len(captured_gen) == 4
    assert captured_gen[2][0].content == STATIC_GENERATE_TOOL_SYSTEM_PROMPT
    assert captured_gen[3][0].content == STATIC_GENERATE_TOOL_SYSTEM_PROMPT
    assert "赵六" not in str(captured_gen[2][0].content)
    assert "TICK-1001" not in str(captured_gen[2][0].content)

    # ReAct agent_node static prefix + prefix stability across Step 1 -> Step 2
    captured_agent: List[List[BaseMessage]] = []

    class _CapturingAgentLLM:
        def bind_tools(self, tools: Any, **kwargs: Any) -> "_CapturingAgentLLM":
            return self

        async def ainvoke(self, messages: Any, config: Any = None) -> AIMessage:
            captured_agent.append(list(messages))
            return AIMessage(
                content="已完成查询",
                usage_metadata={
                    "input_tokens": 100,
                    "output_tokens": 20,
                    "total_tokens": 120,
                    "input_token_details": {"cache_read": 80},
                },
            )

    monkeypatch.setattr(agent_node_module, "get_agent_llm", lambda **kwargs: _CapturingAgentLLM())

    turn_q = HumanMessage(content="查张伟邮箱和MacBook库存")
    await agent_node_module.agent_node(
        {
            "messages": [turn_q],
            "user_id": "u_ag1",
            "session_id": "s_ag1",
            "metadata": {"display_name": "王五", "department": "IT运维部", "user_role": "employee"},
            "context": [{"content": "备用机借用不超过14天", "metadata": {"source_file": "03_IT.md"}}],
        }
    )
    await agent_node_module.agent_node(
        {
            "messages": [
                turn_q,
                AIMessage(content="", tool_calls=[{"id": "c1", "name": "query_employee", "args": {"name": "张伟"}}]),
                ToolMessage(content='{"status":"SUCCESS"}', tool_call_id="c1", name="query_employee"),
            ],
            "user_id": "u_ag1",
            "session_id": "s_ag1",
            "metadata": {"display_name": "王五", "department": "IT运维部", "user_role": "employee"},
            "context": [{"content": "备用机借用不超过14天", "metadata": {"source_file": "03_IT.md"}}],
        }
    )

    assert len(captured_agent) == 2
    assert captured_agent[0][0].content == STATIC_AGENT_SYSTEM_PROMPT
    assert captured_agent[1][0].content == STATIC_AGENT_SYSTEM_PROMPT
    assert "王五" not in str(captured_agent[0][0].content)
    # Entire Step 1 message prefix [System, DynamicCtx, Human] is preserved at the head of Step 2!
    step1_serialized = [(type(m).__name__, m.content) for m in captured_agent[0]]
    step2_prefix = [(type(m).__name__, m.content) for m in captured_agent[1][: len(captured_agent[0])]]
    assert step1_serialized == step2_prefix


def test_tool_registry_and_normalize_tools_deterministic_order() -> None:
    """Verifies ToolRegistry.get_openai_tools() and _normalize_openai_tools() sort deterministically by name."""
    reg = ToolRegistry()

    def _zebra(x: str) -> Dict[str, Any]:
        return {"x": x}

    def _alpha(y: str) -> Dict[str, Any]:
        return {"y": y}

    def _middle(z: str) -> Dict[str, Any]:
        return {"z": z}

    reg.register(_zebra, name="z_tool", description="z")
    reg.register(_alpha, name="a_tool", description="a")
    reg.register(_middle, name="m_tool", description="m")

    names_1 = [t["function"]["name"] for t in reg.get_openai_tools()]
    assert names_1 == ["a_tool", "m_tool", "z_tool"]

    raw_unordered = [
        {"type": "function", "function": {"name": "z_tool", "description": "z", "parameters": {"type": "object"}}},
        {"name": "a_tool", "description": "a", "parameters": {"type": "object"}},
        {"type": "function", "function": {"name": "m_tool", "description": "m", "parameters": {"type": "object"}}},
    ]
    normalized_a = _normalize_openai_tools(raw_unordered)
    normalized_b = _normalize_openai_tools(list(reversed(raw_unordered)))
    assert [t["function"]["name"] for t in normalized_a] == ["a_tool", "m_tool", "z_tool"]
    assert json.dumps(normalized_a, sort_keys=True) == json.dumps(normalized_b, sort_keys=True)


def test_extract_token_usage_across_providers_and_wrappers() -> None:
    """Extracts cached_tokens across OpenAI, LangChain, DeepSeek, Ollama, EnterpriseChatOpenAI & NativeOllama."""
    # 1. OpenAI prompt_tokens_details
    u_oai = extract_token_usage(
        {"usage": {"prompt_tokens": 500, "completion_tokens": 80, "prompt_tokens_details": {"cached_tokens": 384}}}
    )
    assert u_oai == {"input_tokens": 500, "output_tokens": 80, "cached_tokens": 384}

    # 2. DeepSeek prompt_cache_hit_tokens
    u_ds = extract_token_usage(
        AIMessage(
            content="ok",
            response_metadata={
                "token_usage": {
                    "prompt_tokens": 420,
                    "completion_tokens": 60,
                    "prompt_cache_hit_tokens": 320,
                }
            },
        )
    )
    assert u_ds == {"input_tokens": 420, "output_tokens": 60, "cached_tokens": 320}

    # 3. LangChain usage_metadata cache_read
    u_lc = extract_token_usage(
        AIMessage(
            content="ok",
            usage_metadata={
                "input_tokens": 300,
                "output_tokens": 50,
                "total_tokens": 350,
                "input_token_details": {"cache_read": 256},
            },
        )
    )
    assert u_lc == {"input_tokens": 300, "output_tokens": 50, "cached_tokens": 256}

    # 4. NativeOllamaChatModel response parsing
    ollama_model = NativeOllamaChatModel(model_name="qwen3.5:2b")
    ollama_msg = ollama_model._build_ai_message_from_data(
        {
            "model": "qwen3.5:2b",
            "message": {"content": "回答完成"},
            "prompt_eval_count": 210,
            "eval_count": 45,
            "prompt_cache_hit_tokens": 128,
        }
    )
    assert extract_token_usage(ollama_msg) == {"input_tokens": 210, "output_tokens": 45, "cached_tokens": 128}

    # 5. EnterpriseChatOpenAI._create_chat_result preserves DeepSeek prompt_cache_hit_tokens
    ent_model = EnterpriseChatOpenAI(model="deepseek-chat", api_key="test-key")  # type: ignore[arg-type]
    chat_res = ent_model._create_chat_result(
        {
            "choices": [{"message": {"role": "assistant", "content": "您好"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 600, "completion_tokens": 30, "prompt_cache_hit_tokens": 512},
        }
    )
    ent_msg = chat_res.generations[0].message
    assert extract_token_usage(ent_msg) == {"input_tokens": 600, "output_tokens": 30, "cached_tokens": 512}


@pytest.mark.asyncio
async def test_nodes_emit_prometheus_cached_tokens_counter(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both generate_node and agent_node emit llm_cached_tokens_total{model} from LLM responses."""
    update_runtime_config({"llm_provider": "openai", "llm_model": "deepseek-chat"}, updated_by="metrics_test")
    base_cached = llm_cached_tokens_total.labels(model="deepseek-chat")._value.get()

    class _CachedGenLLM:
        async def ainvoke(self, messages: Any) -> AIMessage:
            return AIMessage(
                content="[Chat Answer]: 您好",
                usage_metadata={
                    "input_tokens": 300,
                    "output_tokens": 20,
                    "total_tokens": 320,
                    "input_token_details": {"cache_read": 240},
                },
            )

    monkeypatch.setattr(generate_node_module, "get_chat_llm", lambda: _CachedGenLLM())
    await generate_node_module.generate_node(
        {"messages": [HumanMessage(content="你好")], "intent": "chat", "context": [], "metadata": {}}
    )
    assert llm_cached_tokens_total.labels(model="deepseek-chat")._value.get() == base_cached + 240

    class _CachedAgentLLM:
        def bind_tools(self, tools: Any, **kwargs: Any) -> "_CachedAgentLLM":
            return self

        async def ainvoke(self, messages: Any, config: Any = None) -> AIMessage:
            return AIMessage(
                content="完成",
                response_metadata={
                    "token_usage": {"prompt_tokens": 250, "completion_tokens": 15, "prompt_cache_hit_tokens": 160}
                },
            )

    monkeypatch.setattr(agent_node_module, "get_agent_llm", lambda **kwargs: _CachedAgentLLM())
    await agent_node_module.agent_node({"messages": [HumanMessage(content="协同")], "metadata": {}, "context": []})
    assert llm_cached_tokens_total.labels(model="deepseek-chat")._value.get() == base_cached + 400


def test_atomic_turn_frame_window_and_sanitization() -> None:
    """Atomic frames evict all-or-nothing under tiktoken budget with zero orphaned ToolMessages."""
    frame_1 = [
        HumanMessage(content="第一轮：帮我查张伟联系方式 " + ("补充细节 " * 30)),
        AIMessage(content="", tool_calls=[{"id": "call_1", "name": "query_employee", "args": {"name": "张伟"}}]),
        ToolMessage(content='{"status":"SUCCESS","email":"zhangwei@company.com"}', tool_call_id="call_1", name="query_employee"),
        AIMessage(content="第一轮结果：张伟邮箱为 zhangwei@company.com"),
    ]
    frame_2 = [
        HumanMessage(content="第二轮：查一下MacBook库存"),
        AIMessage(content="", tool_calls=[{"id": "call_2", "name": "query_inventory", "args": {"item_name": "MacBook"}}]),
        ToolMessage(content='{"status":"SUCCESS","stock":12}', tool_call_id="call_2", name="query_inventory"),
        AIMessage(content="第二轮结果：MacBook 库存 12 台"),
    ]

    all_frames = group_atomic_turn_frames(frame_1 + frame_2)
    assert len(all_frames) == 2
    assert all_frames[0].has_tool_chain is True
    assert all_frames[1].has_tool_chain is True

    # Budget fits frame_2 cleanly, forces eviction of frame_1 as a complete atomic unit
    budget_for_frame2_only = all_frames[1].tokens + 5
    win = fit_atomic_window(frame_1 + frame_2, max_tokens=budget_for_frame2_only, keep_latest_frames=1)
    assert len(win.kept_frames) == 1
    assert len(win.overflow_frames) == 1
    assert win.kept_messages[0].content == "第二轮：查一下MacBook库存"
    assert not any("call_1" in str(getattr(m, "tool_call_id", "")) for m in win.kept_messages)
    assert any(isinstance(m, ToolMessage) and m.tool_call_id == "call_2" for m in win.kept_messages)

    # Sanitizer strips orphaned ToolMessages and incomplete AIMessage(tool_calls)
    corrupted = [
        ToolMessage(content="orphan_start", tool_call_id="missing_0", name="query_employee"),
        HumanMessage(content="Q1"),
        AIMessage(content="半截调用", tool_calls=[{"id": "dangling_1", "name": "query_inventory", "args": {}}]),
        HumanMessage(content="Q2"),
        AIMessage(content="", tool_calls=[{"id": "valid_1", "name": "query_inventory", "args": {}}]),
        ToolMessage(content='{"stock":5}', tool_call_id="valid_1", name="query_inventory"),
        ToolMessage(content="orphan_extra", tool_call_id="wrong_id", name="query_inventory"),
    ]
    clean = sanitize_window_messages(corrupted)
    assert not any(isinstance(m, ToolMessage) and m.tool_call_id in ("missing_0", "wrong_id") for m in clean)
    dangling_ai = [m for m in clean if isinstance(m, AIMessage) and m.content == "半截调用"]
    assert len(dangling_ai) == 1 and not dangling_ai[0].tool_calls
    assert any(isinstance(m, ToolMessage) and m.tool_call_id == "valid_1" for m in clean)


def test_tool_output_structured_and_text_trimming() -> None:
    """Oversized JSON and plain text tool outputs are trimmed strictly within token budget with metadata."""
    huge_json = json.dumps(
        {
            "status": "SUCCESS",
            "count": 50,
            "data": [{"id": i, "desc": "制度条目说明内容" * 25} for i in range(50)],
        },
        ensure_ascii=False,
    )
    trimmed_json = trim_tool_output(huge_json, max_tokens=220, tool_name="query_inventory")
    assert count_text_tokens(trimmed_json) <= 220
    parsed = json.loads(trimmed_json)
    assert parsed["status"] == "SUCCESS"
    assert parsed["_truncated"] is True
    assert "原始工具输出" in parsed["_truncated_notice"]

    huge_text = "这是一段超长的纯文本工具日志输出。" * 200
    tm = ToolMessage(content=huge_text, tool_call_id="call_big", name="search_knowledge_base")
    trimmed_tm = trim_tool_message(tm, max_tokens=160)
    assert count_text_tokens(str(trimmed_tm.content)) <= 160
    assert "已截断" in str(trimmed_tm.content)
    assert trimmed_tm.tool_call_id == "call_big"
    assert trimmed_tm.name == "search_knowledge_base"


@pytest.mark.asyncio
async def test_non_blocking_async_summarizer_fallback_client_cleanup_and_ws_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies non-thinking summarizer constraints, fallback on timeout, non-blocking TTFT, and WS isolation."""
    # 1. get_summarizer_llm enforces think=False & streaming=False (and None in local_fallback)
    update_runtime_config({"llm_provider": "local_fallback"}, updated_by="sum_test")
    assert get_summarizer_llm() is None

    update_runtime_config(
        {"llm_provider": "ollama", "llm_model": "qwen3.5:2b", "llm_thinking": True},
        updated_by="sum_test",
    )
    sum_llm = get_summarizer_llm(timeout_sec=1.5, max_tokens=200)
    assert isinstance(sum_llm, NativeOllamaChatModel)
    assert sum_llm.think is False
    assert sum_llm.streaming is False

    # 2. Timeout falls back deterministically & closes ephemeral http_async_client
    frames = group_atomic_turn_frames(
        [
            HumanMessage(content="之前帮我查询了张伟的邮箱"),
            AIMessage(content="张伟的邮箱是 zhangwei@company.com"),
        ]
    )

    class _FakeAsyncClient:
        def __init__(self) -> None:
            self.closed = False

        async def aclose(self) -> None:
            self.closed = True

    class _SlowTimeoutSummarizer(BaseChatModel):
        http_async_client: Any = None
        captured_config: Optional[Dict[str, Any]] = None

        @property
        def _llm_type(self) -> str:
            return "slow_summarizer"

        def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="sync"))])

        async def _agenerate(
            self,
            messages: List[BaseMessage],
            stop: Optional[List[str]] = None,
            run_manager: Optional[AsyncCallbackManagerForLLMRun] = None,
            **kwargs: Any,
        ) -> ChatResult:
            await asyncio.sleep(1.0)
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="too late"))])

        async def ainvoke(self, input: Any, config: Any = None, **kwargs: Any) -> AIMessage:
            self.captured_config = config
            await asyncio.sleep(1.0)
            return AIMessage(content="too late")

    fake_client = _FakeAsyncClient()
    slow_llm = _SlowTimeoutSummarizer(http_async_client=fake_client)
    det_only = build_deterministic_summary(frames, max_tokens=160)
    assert "张伟" in det_only
    summary_fb = await asummarize_overflow_frames(frames, timeout_sec=0.1, max_tokens=200, llm=slow_llm)
    assert slow_llm.captured_config == {"callbacks": [], "tags": ["internal_summarizer"]}
    assert fake_client.closed is True
    assert "张伟" in summary_fb

    # 3. generate_node NEVER blocks TTFT on slow background summarizer & persists/uses summary
    monkeypatch.setattr(settings, "CONTEXT_HISTORY_BUDGET_TOKENS", 30)

    class _SlowRefiningSummarizer:
        def __init__(self) -> None:
            self.calls = 0

        async def ainvoke(self, messages: Any, config: Any = None) -> AIMessage:
            self.calls += 1
            assert config == {"callbacks": [], "tags": ["internal_summarizer"]}
            await asyncio.sleep(0.15)
            return AIMessage(content="精炼摘要：用户已确认采购MacBook Pro 1台。")

    refiner = _SlowRefiningSummarizer()
    monkeypatch.setattr("backend.core.llm.get_summarizer_llm", lambda **kwargs: refiner)

    captured_prompts_overflow: List[List[BaseMessage]] = []

    class _FastChatLLM:
        async def ainvoke(self, messages: Any) -> AIMessage:
            captured_prompts_overflow.append(list(messages))
            return AIMessage(content="[Chat Answer]: 好的，继续为您办理。")

    monkeypatch.setattr(generate_node_module, "get_chat_llm", lambda: _FastChatLLM())

    long_history = [
        HumanMessage(content="第1轮：我想采购MacBook Pro 1台，单价22999元，请先核对审批规范 " + ("说明" * 20)),
        AIMessage(content="好的，金额超过5000元需主管审批 " + ("详情" * 20)),
        HumanMessage(content="第2轮：请继续推进"),
    ]

    t0 = time.monotonic()
    res_turn2 = await generate_node_module.generate_node(
        {
            "messages": long_history,
            "user_id": "u_sum",
            "session_id": "sess_sum_nonblock",
            "intent": "chat",
            "context": [],
            "metadata": {},
        }
    )
    elapsed_ms = (time.monotonic() - t0) * 1000
    assert elapsed_ms < 120  # Must NOT block waiting on 150ms summarizer!
    assert res_turn2.get("conversation_summary")
    assert "MacBook" in res_turn2["conversation_summary"]

    # Wait for background refinement to finish and verify Turn 3 hits refined summary in 0ms
    await asyncio.sleep(0.25)
    assert refiner.calls == 1
    res_turn3 = await generate_node_module.generate_node(
        {
            "messages": long_history,
            "user_id": "u_sum",
            "session_id": "sess_sum_nonblock",
            "intent": "chat",
            "context": [],
            "metadata": {},
            "conversation_summary": res_turn2["conversation_summary"],
        }
    )
    assert "精炼摘要" in res_turn3["conversation_summary"]
    assert "精炼摘要" in "\n".join(str(m.content) for m in captured_prompts_overflow[-1][1:-1])

    # 4. router_node preserves conversation_summary across turns
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", False)
    routed = await router_node(
        {
            "messages": [HumanMessage(content="你好")],
            "conversation_summary": res_turn3["conversation_summary"],
            "metadata": {},
        }
    )
    assert routed["conversation_summary"] == res_turn3["conversation_summary"]

    # 5. WS filter & graph.astream_events zero-leak verification for internal_summarizer
    from backend.api.v1.chat_ws import process_ws_chat_stream
    from backend.graph.workflow import graph
    import inspect as _inspect

    ws_src = _inspect.getsource(process_ws_chat_stream)
    assert '"internal_summarizer" in event_tags' in ws_src

    class _StreamingChatFake(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "streaming_fake"

        def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="[Chat Answer]: 好的，继续为您服务。"))])

        async def _agenerate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="[Chat Answer]: 好的，继续为您服务。"))])

    monkeypatch.setattr(generate_node_module, "get_chat_llm", lambda: _StreamingChatFake())
    streamed_visible: List[str] = []
    async for ev in graph.astream_events(
        {
            "messages": long_history,
            "user_id": "u_ws_iso",
            "session_id": "sess_ws_iso",
            "metadata": {"override_intent": "chat"},
        },
        config={"configurable": {"thread_id": "thread_ws_iso_0074"}},
        version="v2",
    ):
        if ev.get("event") == "on_chat_model_stream":
            ev_tags = ev.get("tags") or []
            ev_meta = ev.get("metadata") or {}
            if ev_meta.get("langgraph_node") in ("router", "retrieve", "tool", "approval", "agent") or "internal_summarizer" in ev_tags:
                continue
            chunk = ev.get("data", {}).get("chunk")
            if chunk and getattr(chunk, "content", ""):
                streamed_visible.append(str(chunk.content))
    rendered = "".join(streamed_visible)
    assert "精炼摘要" not in rendered
    assert "内部对话摘要压缩器" not in rendered
    await aclose_background_summaries()


def test_strip_internal_answer_tags_and_tool_receipt_distillation() -> None:
    """Verifies shared tag stripping and concise zero-jargon tool/approval distillation."""
    from backend.core.context_window import (
        distill_approval_outcome,
        distill_tool_payload,
        strip_internal_answer_tags,
    )

    assert strip_internal_answer_tags("[RAG Answer]: 一线城市住宿上限为 600 元/晚。\n\n【依据制度】：《04.md》") == (
        "一线城市住宿上限为 600 元/晚。"
    )
    assert strip_internal_answer_tags("2. [Tool Answer]: 已提交申请。\n- 【依据制度】：《02.md》") == "2. 已提交申请。"
    assert strip_internal_answer_tags("**执行结果**：\n[人机协同审批结果] 已通过。") == "已通过。"
    assert strip_internal_answer_tags("报销金额 [100元] 已到账。") == "报销金额 [100元] 已到账。"

    ticket_text = distill_tool_payload(
        "create_ticket",
        {
            "status": "SUCCESS",
            "ticket_id": "TICK-20261211-9001",
            "title": "办公网络卡顿",
            "priority": "P3",
            "department": "IT",
            "department_name": "IT运维部",
            "ticket_status": "PENDING_APPROVAL",
            "requires_approval": False,
            "response_sla": "< 4 小时",
            "resolution_sla": "< 24 小时",
        },
    )
    assert "工单中心" in ticket_text
    for bad in ("TICK-20261211-9001", "Ticket ID", "Asset Ticket ID", "P3", "SLA", "PENDING_APPROVAL"):
        assert bad not in ticket_text

    app_text = distill_approval_outcome(
        {
            "status": "SUCCESS",
            "approval_id": "APP-20261211-1001",
            "purchase_id": "PO-20261211-1001",
            "ticket_id": "TICK-20261211-1001",
            "item_name": "MacBook Pro 16",
            "quantity": 1,
            "total_price": 22999.0,
        },
        raw_text="[人机协同审批结果] 主管已批准",
    )
    assert "MacBook Pro 16" in app_text
    assert "工单中心" in app_text
    assert "APP-20261211-1001" not in app_text
    assert "TICK-20261211-1001" not in app_text
    assert "[人机协同审批结果]" not in app_text


def test_issue_0097_prompt_conciseness_and_disclaimer_scoping() -> None:
    """Verifies Issue-0097 static prompt conciseness, formatting, negation-aware doc phrasing, and disclaimer scoping."""
    import re

    emoji_re = re.compile(
        "["
        "\U0001f300-\U0001faff"
        "\U00002600-\U000027bf"
        "\U0001f1e6-\U0001f1ff"
        "\U0000fe0f"
        "]"
    )
    all_prompts = {
        "rag": STATIC_GENERATE_RAG_SYSTEM_PROMPT,
        "tool": STATIC_GENERATE_TOOL_SYSTEM_PROMPT,
        "approval": STATIC_GENERATE_APPROVAL_SYSTEM_PROMPT,
        "chat": STATIC_GENERATE_CHAT_SYSTEM_PROMPT,
        "general": STATIC_GENERATE_SYSTEM_PROMPT,
    }
    assert len(set(all_prompts.values())) == 5

    for name, prompt_text in all_prompts.items():
        assert prompt_text.strip(), f"{name} prompt must not be empty"
        assert not emoji_re.search(prompt_text), f"{name} prompt must not contain system emojis"
        for leaked_tag in ("[RAG Answer]", "[Tool Answer]", "[Chat Answer]", "【依据制度】", "执行结果汇报", "系统操作记录"):
            assert leaked_tag not in prompt_text, f"{name} leaked {leaked_tag}"
        assert "结论先行" in prompt_text, f"{name} missing conclusion-first rule"
        assert "Markdown 表格" in prompt_text and "- " in prompt_text, f"{name} missing table/bullet formatting rule"
        assert "加粗" in prompt_text and "斜体" in prompt_text, f"{name} missing bold/italic restraint rule"
        assert "真实固定身份" in prompt_text, f"{name} missing immutable identity rule"
        assert "实时库存" in prompt_text, f"{name} missing live inventory rule"
        assert "严禁附加" in prompt_text and "免责声明" in prompt_text, f"{name} missing disclaimer scoping rule"

        # Negation-aware check: every occurrence of "您提供的文档" must live inside a prohibition clause
        assert "您提供的文档" in prompt_text, f"{name} should explicitly prohibit '您提供的文档'"
        for line in prompt_text.splitlines():
            if "您提供的文档" in line:
                assert any(neg in line for neg in ("严禁", "禁止", "切勿", "不要")), (
                    f"{name} mentions '您提供的文档' outside a prohibition: {line}"
                )

    for forbidden in ("张三", "李主管", "04_FINANCE_TRAVEL.md", "02_PROCUREMENT.md", "[Tool Answer]", "工单", "工具"):
        assert forbidden not in STATIC_GENERATE_RAG_SYSTEM_PROMPT
    assert "暂无相关规定" in STATIC_GENERATE_RAG_SYSTEM_PROMPT
    assert "实时库存" in STATIC_GENERATE_RAG_SYSTEM_PROMPT
    assert "真实固定身份" in STATIC_GENERATE_RAG_SYSTEM_PROMPT

    for name in ("tool", "approval", "general"):
        assert "工单中心" in all_prompts[name], f"{name} prompt lost 工单中心 guidance"


@pytest.mark.asyncio
async def test_issue_0097_generate_node_scopes_inventory_guard_section(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies [实时库存状态] is omitted on HR/finance/chat turns and retained on IT/fault/approval turns."""
    update_runtime_config({"system_prompt_instruction": "", "llm_provider": "auto"}, updated_by="issue_0097_test")

    captured: List[List[BaseMessage]] = []

    class _SpyLLM:
        async def ainvoke(self, messages: Any) -> AIMessage:
            captured.append(list(messages))
            return AIMessage(content="好的，已为您说明相关标准。")

    monkeypatch.setattr(generate_node_module, "get_chat_llm", lambda: _SpyLLM())

    def _dyn_text(msgs: List[BaseMessage]) -> str:
        return "\n".join(str(m.content) for m in msgs if not isinstance(m, SystemMessage))

    # 1. HR paid annual leave query -> omits [实时库存状态] and 标准配发型号 from [动态上下文]
    await generate_node_module.generate_node(
        {
            "messages": [HumanMessage(content="带薪年假有几天？")],
            "user_id": "emp_hr",
            "session_id": "sess_hr",
            "intent": "retrieve",
            "context": [
                {
                    "content": "员工累计工作已满1年不满10年的，年休假5天；已满10年不满20年的，年休假10天。",
                    "metadata": {"source_file": "01_HR_POLICY.md", "rerank_score": 0.92},
                }
            ],
            "metadata": {"display_name": "林小晴", "department": "行政部", "user_role": "employee"},
        }
    )
    hr_prompt = _dyn_text(captured[-1])
    assert "[实时库存状态]" not in hr_prompt
    assert "标准配发型号" not in hr_prompt

    # 2. Travel reimbursement query -> omits [实时库存状态] and 标准配发型号 from [动态上下文]
    await generate_node_module.generate_node(
        {
            "messages": [HumanMessage(content="出差住宿报销标准是多少？")],
            "user_id": "emp_fin",
            "session_id": "sess_fin",
            "intent": "retrieve",
            "context": [
                {
                    "content": "一线城市出差住宿上限 600 元/晚，二线城市 450 元/晚。",
                    "metadata": {"source_file": "04_FINANCE_TRAVEL.md", "rerank_score": 0.91},
                }
            ],
            "metadata": {"display_name": "林小晴", "department": "财务部", "user_role": "employee"},
        }
    )
    fin_prompt = _dyn_text(captured[-1])
    assert "[实时库存状态]" not in fin_prompt
    assert "标准配发型号" not in fin_prompt

    # 3. General chat turn even with stale IT context lingering in state -> omits [实时库存状态]
    await generate_node_module.generate_node(
        {
            "messages": [HumanMessage(content="你好，请简单介绍你能帮我做什么")],
            "user_id": "emp_chat",
            "session_id": "sess_chat",
            "intent": "chat",
            "context": [
                {
                    "content": "UI工程师标准配发 Mac Studio 与 Pro Display XDR。",
                    "metadata": {"source_file": "03_IT_SOP.md", "rerank_score": 0.90},
                }
            ],
            "metadata": {"display_name": "林小晴", "department": "产品设计部", "user_role": "employee"},
        }
    )
    chat_prompt = _dyn_text(captured[-1])
    assert "[实时库存状态]" not in chat_prompt

    # 4. IT onboarding device config query -> retains [实时库存状态] in [动态上下文]
    await generate_node_module.generate_node(
        {
            "messages": [HumanMessage(content="我如果入职了研发工程师会配发什么笔记本？")],
            "user_id": "emp_it",
            "session_id": "sess_it",
            "intent": "retrieve",
            "context": [
                {
                    "content": "研发工程师标准配发 MacBook Pro 14 英寸。",
                    "metadata": {"source_file": "03_IT_SOP.md", "rerank_score": 0.93},
                }
            ],
            "metadata": {"display_name": "林小晴", "department": "产品设计部", "user_role": "employee"},
        }
    )
    it_prompt = _dyn_text(captured[-1])
    assert "[实时库存状态]" in it_prompt

    # 5. Symptom-only fault turn -> retains [实时库存状态] in [动态上下文]
    await generate_node_module.generate_node(
        {
            "messages": [HumanMessage(content="刚好我今天的显示器坏了")],
            "user_id": "emp_fault",
            "session_id": "sess_fault",
            "intent": "chat",
            "context": [],
            "metadata": {"display_name": "林小晴", "department": "产品设计部", "user_role": "employee"},
        }
    )
    fault_prompt = _dyn_text(captured[-1])
    assert "[实时库存状态]" in fault_prompt

    # 6. Compound retrieve -> tool with query_inventory executed -> omits [实时库存状态]
    await generate_node_module.generate_node(
        {
            "messages": [
                HumanMessage(content="先查备用机借用标准，再查MacBook库存"),
                ToolMessage(content='{"status":"SUCCESS","data":[]}', tool_call_id="inv_97", name="query_inventory"),
            ],
            "user_id": "emp_inv",
            "session_id": "sess_inv",
            "intent": "retrieve",
            "secondary_intent": "tool",
            "context": [
                {
                    "content": "备用机标准配发型号为 ThinkPad X1。",
                    "metadata": {"source_file": "03_IT_SOP.md", "rerank_score": 0.90},
                }
            ],
            "metadata": {"_retrieval_pass_1_done": True, "tool_executed": True, "tool_hint": "query_inventory"},
        }
    )
    inv_prompt = _dyn_text(captured[-1])
    assert "[实时库存状态]" not in inv_prompt

    # 7. Pure helper edge cases
    assert generate_node_module._needs_inventory_guard("申请批准", [], {}, intent="approval") is True
    assert generate_node_module._needs_inventory_guard(
        "年假怎么申请",
        [{"content": "员工通过办公网络提交年假申请。", "metadata": {"source_file": "01_HR_POLICY.md"}}],
        {},
        intent="retrieve",
    ) is False
    assert generate_node_module._needs_inventory_guard(
        "入职发什么",
        [{"content": "标准配发型号为 MacBook Pro。", "metadata": {"source_file": "03_IT_SOP.md"}}],
        {},
        intent="retrieve",
    ) is True

    # 8. Issue-0069 hard refusal still bypasses get_chat_llm() and omits [实时库存状态]
    llm_called = False

    def _forbidden_llm() -> Any:
        nonlocal llm_called
        llm_called = True
        raise AssertionError("get_chat_llm() must NOT be called on low-confidence hard refusal")

    monkeypatch.setattr(generate_node_module, "get_chat_llm", _forbidden_llm)
    refusal_res = await generate_node_module.generate_node(
        {
            "messages": [HumanMessage(content="公司火星班车几点发车？")],
            "user_id": "emp_ref",
            "session_id": "sess_ref",
            "intent": "retrieve",
            "context": [
                {
                    "content": "无关内容",
                    "metadata": {"source_file": "01_HR_POLICY.md", "rerank_score": 0.02},
                }
            ],
            "metadata": {"display_name": "林小晴", "department": "行政部", "user_role": "employee"},
        }
    )
    assert llm_called is False
    assert refusal_res.get("metadata", {}).get("answer_kind") == "refusal"
    assert "暂未在知识库中检索到" in str(refusal_res["messages"][0].content)



"""Unit Tests for Consolidated SemanticPromptCache & ResilientChatModel Integration."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any, Dict, List, Optional
import pytest
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult

from backend.core.llm import (
    ResilientChatModel,
    SemanticPromptCache,
    get_semantic_prompt_cache,
    reset_semantic_prompt_cache,
)
from backend.core.metrics import prompt_cache_hits_total, prompt_cache_misses_total


class _MockAsyncRedis:
    """In-memory Async Redis Mock supporting TTL simulation and offline fault injection."""

    def __init__(self, fail_mode: bool = False) -> None:
        self.store: Dict[str, tuple[str, Optional[int]]] = {}
        self.fail_mode = fail_mode
        self.now_tick = 0

    def advance_time(self, seconds: int) -> None:
        self.now_tick += seconds

    async def get(self, key: str) -> Optional[str]:
        if self.fail_mode:
            raise ConnectionError("Redis offline")
        item = self.store.get(key)
        if item is None:
            return None
        val, expires_at = item
        if expires_at is not None and self.now_tick >= expires_at:
            self.store.pop(key, None)
            return None
        return val

    async def set(self, key: str, value: str, ex: Optional[int] = None) -> bool:
        if self.fail_mode:
            raise ConnectionError("Redis offline")
        expires_at = (self.now_tick + ex) if ex is not None else None
        self.store[key] = (value, expires_at)
        return True


class _StubRemoteChatModel(BaseChatModel):
    model_name: str = "deepseek-chat"
    calls: int = 0
    stream_calls: int = 0
    fail_always: bool = False
    reply_prefix: str = "REMOTE"

    @property
    def _llm_type(self) -> str:
        return "stub_remote_chat"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "_StubRemoteChatModel":
        return self

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.calls += 1
        if self.fail_always:
            raise ConnectionError("Primary down")
        q = str(messages[-1].content) if messages else ""
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=f"{self.reply_prefix}:{q}"))])

    async def _agenerate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[AsyncCallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.calls += 1
        if self.fail_always:
            raise ConnectionError("Primary down")
        q = str(messages[-1].content) if messages else ""
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=f"{self.reply_prefix}:{q}"))])

    async def _astream(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[AsyncCallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ):
        self.stream_calls += 1
        if self.fail_always:
            raise ConnectionError("Primary stream down")
        q = str(messages[-1].content) if messages else ""
        for part in (f"{self.reply_prefix}:", q):
            yield ChatGenerationChunk(message=AIMessageChunk(content=part))


@pytest.fixture(autouse=True)
def _reset_cache_singleton() -> Iterator[None]:
    reset_semantic_prompt_cache()
    yield
    reset_semantic_prompt_cache()


@pytest.mark.asyncio
async def test_semantic_cache_exact_and_semantic_hit_with_metrics() -> None:
    """Verifies exact SHA-256 and lightweight semantic matches update Prometheus hit/miss counters."""
    redis = _MockAsyncRedis()
    cache = SemanticPromptCache(redis_client=redis, ttl_seconds=60, semantic_threshold=0.88, enabled=True)
    primary = _StubRemoteChatModel(model_name="deepseek-chat")
    llm = ResilientChatModel(primary_model=primary, prompt_cache=cache)

    base_hits = prompt_cache_hits_total._value.get()
    base_misses = prompt_cache_misses_total._value.get()

    sys_msg = SystemMessage(content="静态系统提示词")
    ctx_msg = HumanMessage(content="[动态上下文]\n【参考制度依据】：差旅住宿一线城市上限600元")

    # 1. Initial call -> Cache Miss
    res1 = await llm.ainvoke([sys_msg, ctx_msg, HumanMessage(content="差旅住宿报销上限是多少钱？")])
    assert res1.content == "REMOTE:差旅住宿报销上限是多少钱？"
    assert not res1.response_metadata.get("cached")
    assert primary.calls == 1
    assert prompt_cache_misses_total._value.get() == base_misses + 1

    # 2. Exact repeat -> Exact Cache Hit (no remote invocation)
    res2 = await llm.ainvoke([sys_msg, ctx_msg, HumanMessage(content="差旅住宿报销上限是多少钱？")])
    assert res2.content == res1.content
    assert res2.response_metadata.get("cached") is True
    assert res2.response_metadata.get("cache_type") == "exact"
    assert primary.calls == 1
    assert prompt_cache_hits_total._value.get() == base_hits + 1

    # 3. Paraphrased / polite prefix variant -> Semantic Cache Hit
    res3 = await llm.ainvoke([sys_msg, ctx_msg, HumanMessage(content="请问差旅住宿报销上限是多少")])
    assert res3.content == res1.content
    assert res3.response_metadata.get("cached") is True
    assert res3.response_metadata.get("cache_type") == "semantic"
    assert primary.calls == 1
    assert prompt_cache_hits_total._value.get() == base_hits + 2

    # 4. Distinct topic in same context -> Miss (below threshold)
    res4 = await llm.ainvoke([sys_msg, ctx_msg, HumanMessage(content="餐饮补贴报销上限是多少")])
    assert res4.content == "REMOTE:餐饮补贴报销上限是多少"
    assert not res4.response_metadata.get("cached")
    assert primary.calls == 2
    assert prompt_cache_misses_total._value.get() == base_misses + 2


@pytest.mark.asyncio
async def test_semantic_cache_streaming_and_ttl_expiry() -> None:
    """Verifies ResilientChatModel._astream hits cache and respects TTL expiration."""
    redis = _MockAsyncRedis()
    cache = SemanticPromptCache(redis_client=redis, ttl_seconds=30, enabled=True)
    primary = _StubRemoteChatModel(model_name="qwen-plus")
    llm = ResilientChatModel(primary_model=primary, prompt_cache=cache)

    msgs = [SystemMessage(content="SYS"), HumanMessage(content="年假规定是什么？")]

    chunks_miss: List[str] = []
    async for ch in llm.astream(msgs):
        if ch.content:
            chunks_miss.append(str(ch.content))
    assert "".join(chunks_miss) == "REMOTE:年假规定是什么？"
    assert primary.stream_calls == 1

    chunks_hit: List[str] = []
    async for ch in llm.astream(msgs):
        if ch.content:
            chunks_hit.append(str(ch.content))
    assert "".join(chunks_hit) == "REMOTE:年假规定是什么？"
    assert primary.stream_calls == 1

    # Advance past TTL -> expires cleanly and calls remote stream again
    redis.advance_time(31)
    chunks_expired: List[str] = []
    async for ch in llm.astream(msgs):
        if ch.content:
            chunks_expired.append(str(ch.content))
    assert "".join(chunks_expired) == "REMOTE:年假规定是什么？"
    assert primary.stream_calls == 2


@pytest.mark.asyncio
async def test_semantic_cache_isolation_rbac_context_model_and_history() -> None:
    """Ensures cache keys isolate RBAC scope, model_name, dynamic context, and prior history."""
    redis = _MockAsyncRedis()
    cache = SemanticPromptCache(redis_client=redis, enabled=True)
    primary_a = _StubRemoteChatModel(model_name="model-a", reply_prefix="A")
    primary_b = _StubRemoteChatModel(model_name="model-b", reply_prefix="B")
    llm_a = ResilientChatModel(primary_model=primary_a, prompt_cache=cache)
    llm_b = ResilientChatModel(primary_model=primary_b, prompt_cache=cache)

    sys_msg = SystemMessage(content="SYS")
    base_msgs = [sys_msg, HumanMessage(content="报销标准是什么？")]

    # Populate for employee in tenant_1 on model-a
    r1 = await llm_a.ainvoke(base_msgs, cache_metadata={"tenant_id": "t1", "user_role": "employee", "department": "IT"})
    assert r1.content == "A:报销标准是什么？"
    assert primary_a.calls == 1

    # Different role -> must NOT hit employee cache
    r_mgr = await llm_a.ainvoke(base_msgs, cache_metadata={"tenant_id": "t1", "user_role": "manager", "department": "IT"})
    assert not r_mgr.response_metadata.get("cached")
    assert primary_a.calls == 2

    # Different model -> must NOT hit model-a cache
    r_model_b = await llm_b.ainvoke(base_msgs, cache_metadata={"tenant_id": "t1", "user_role": "employee", "department": "IT"})
    assert r_model_b.content == "B:报销标准是什么？"
    assert primary_b.calls == 1

    # Different dynamic context -> must NOT hit previous context
    diff_ctx_msgs = [sys_msg, HumanMessage(content="[动态上下文]\n新制度"), HumanMessage(content="报销标准是什么？")]
    r_ctx = await llm_a.ainvoke(diff_ctx_msgs, cache_metadata={"tenant_id": "t1", "user_role": "employee", "department": "IT"})
    assert not r_ctx.response_metadata.get("cached")
    assert primary_a.calls == 3

    # Different prior history -> must NOT hit single-turn cache
    hist_msgs = [sys_msg, HumanMessage(content="上一轮问题"), AIMessage(content="上一轮回答"), HumanMessage(content="报销标准是什么？")]
    r_hist = await llm_a.ainvoke(hist_msgs, cache_metadata={"tenant_id": "t1", "user_role": "employee", "department": "IT"})
    assert not r_hist.response_metadata.get("cached")
    assert primary_a.calls == 4


@pytest.mark.asyncio
async def test_semantic_cache_bypasses_tools_flags_and_redis_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensures bound_tools, cache_bypass, and Redis failures degrade gracefully without breaking LLM calls."""
    redis = _MockAsyncRedis()
    cache = SemanticPromptCache(redis_client=redis, enabled=True)
    primary = _StubRemoteChatModel(model_name="deepseek-chat")
    llm = ResilientChatModel(primary_model=primary, prompt_cache=cache)

    # 1. bound_tools bypasses cache completely (neither increments calls via cache nor cache hit/miss counters)
    hits_before = prompt_cache_hits_total._value.get()
    misses_before = prompt_cache_misses_total._value.get()
    bound_llm = llm.bind_tools([{"type": "function", "function": {"name": "query_inventory", "parameters": {"type": "object"}}}])
    await bound_llm.ainvoke([HumanMessage(content="查库存")])
    await bound_llm.ainvoke([HumanMessage(content="查库存")])
    assert primary.calls == 2
    assert prompt_cache_hits_total._value.get() == hits_before
    assert prompt_cache_misses_total._value.get() == misses_before

    # 2. Explicit cache_bypass / use_cache=False bypasses cache
    await llm.ainvoke([HumanMessage(content="临时绕过缓存")], cache_bypass=True)
    await llm.ainvoke([HumanMessage(content="临时绕过缓存")], use_cache=False)
    assert primary.calls == 4

    # 3. Redis offline does NOT break generation
    redis.fail_mode = True
    res_offline = await llm.ainvoke([HumanMessage(content="Redis宕机测试")])
    assert res_offline.content == "REMOTE:Redis宕机测试"
    assert primary.calls == 5

    # 4. In testing mode without explicit prompt_cache or use_cache=True, global singleton is skipped
    async def _unexpected_redis() -> Any:
        raise AssertionError("Global Redis should not be called in testing mode without opt-in")

    monkeypatch.setattr("backend.core.redis.get_redis_client", _unexpected_redis)
    uninjected = ResilientChatModel(primary_model=primary)
    res_test_mode = await uninjected.ainvoke([HumanMessage(content="测试隔离")])
    assert res_test_mode.content == "REMOTE:测试隔离"
    assert get_semantic_prompt_cache() is not None


@pytest.mark.asyncio
async def test_resilient_chat_model_failover_does_not_cache_transient_fallback() -> None:
    """When primary fails and falls back to LocalEnterpriseChatModel, fallback output is not cached."""
    redis = _MockAsyncRedis()
    cache = SemanticPromptCache(redis_client=redis, enabled=True)
    failing_primary = _StubRemoteChatModel(model_name="deepseek-chat", fail_always=True)
    llm = ResilientChatModel(primary_model=failing_primary, prompt_cache=cache)

    res1 = await llm.ainvoke([HumanMessage(content="你好")])
    assert "数字员工" in str(res1.content) or "企业" in str(res1.content)
    assert len(redis.store) == 0

    # When primary recovers, next call executes primary rather than serving stale fallback
    failing_primary.fail_always = False
    res2 = await llm.ainvoke([HumanMessage(content="你好")])
    assert res2.content == "REMOTE:你好"
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_resilient_astream_fails_over_on_usage_only_or_empty_stream() -> None:
    """Usage-only or reasoning-only streams without content/tool_calls must fall back to LocalEnterpriseChatModel."""

    class _UsageOnlyPrimary(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "usage_only_primary"

        def _generate(self, messages: List[BaseMessage], stop: Any = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=""))])

        async def _astream(
            self,
            messages: List[BaseMessage],
            stop: Optional[List[str]] = None,
            run_manager: Optional[AsyncCallbackManagerForLLMRun] = None,
            **kwargs: Any,
        ):
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    usage_metadata={"input_tokens": 12, "output_tokens": 0, "total_tokens": 12},
                )
            )

    llm = ResilientChatModel(primary_model=_UsageOnlyPrimary())
    streamed_text = []
    async for ch in llm.astream([HumanMessage(content="你好")]):
        if ch.content:
            streamed_text.append(str(ch.content))
    rendered = "".join(streamed_text)
    assert "数字员工" in rendered or "企业" in rendered


@pytest.mark.asyncio
async def test_redis_localhost_normalization_timeouts_and_circuit_breaker(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifies localhost->127.0.0.1 normalization, 0.5s/0.8s pool timeouts, and 30s circuit-breaker lifecycle."""
    import time
    import backend.core.redis as redis_mod

    redis_mod.reset_redis_circuit_breaker()
    await redis_mod.aclose_redis_pool()

    try:
        assert redis_mod.parse_sentinel_hosts("localhost:26379, localhost") == [
            ("127.0.0.1", 26379),
            ("127.0.0.1", 26379),
        ]

        from types import SimpleNamespace

        monkeypatch.setattr(
            redis_mod,
            "settings",
            SimpleNamespace(REDIS_HOST="localhost", REDIS_PORT=6379, REDIS_DB=0, REDIS_USE_SENTINEL=False),
        )
        client = await redis_mod.get_redis_client()
        assert redis_mod.redis_pool is not None
        assert redis_mod.redis_pool.connection_kwargs["host"] == "127.0.0.1"
        assert redis_mod.redis_pool.connection_kwargs["socket_connect_timeout"] == 0.5
        assert redis_mod.redis_pool.connection_kwargs["socket_timeout"] == 0.8
        assert client is not None

        await redis_mod.aclose_redis_pool()
        assert redis_mod.redis_pool is None

        # Simulate failing ping -> opens 30s circuit breaker -> skips subsequent probes until cooldown expires
        ping_calls = 0
        fail_ping = True

        class _MockHealthRedis:
            async def ping(self) -> bool:
                nonlocal ping_calls
                ping_calls += 1
                if fail_ping:
                    raise ConnectionError("Connection refused")
                return True

        async def _fake_get_client():
            return _MockHealthRedis()

        monkeypatch.setattr(redis_mod, "get_redis_client", _fake_get_client)

        assert await redis_mod.check_redis_health() is False
        assert ping_calls == 1
        assert redis_mod.is_redis_circuit_open() is True
        assert await redis_mod.get_optional_redis_client() is None

        # While circuit open, check_redis_health returns False immediately without calling ping()
        assert await redis_mod.check_redis_health() is False
        assert ping_calls == 1

        # Expire cooldown -> auto-probes and closes circuit upon recovery
        fail_ping = False
        monkeypatch.setattr(redis_mod, "_redis_circuit_open_until", time.monotonic() - 1.0)
        assert await redis_mod.check_redis_health() is True
        assert ping_calls == 2
        assert redis_mod.is_redis_circuit_open() is False
    finally:
        redis_mod.reset_redis_circuit_breaker()
        await redis_mod.aclose_redis_pool()


@pytest.mark.asyncio
async def test_semantic_cache_schedule_aset_nonblocking_and_circuit_breaker(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifies ResilientChatModel._astream offloads cache write via schedule_aset and honors circuit breaker."""
    import time
    import backend.core.redis as redis_mod
    from backend.core.llm import aclose_semantic_cache_tasks

    class _SlowWriteRedis(_MockAsyncRedis):
        async def set(self, key: str, value: str, ex: Optional[int] = None) -> bool:
            await asyncio.sleep(0.25)
            return await super().set(key, value, ex=ex)

    slow_redis = _SlowWriteRedis()
    cache = SemanticPromptCache(redis_client=slow_redis, ttl_seconds=60, enabled=True)
    primary = _StubRemoteChatModel(model_name="qwen-plus")
    llm = ResilientChatModel(primary_model=primary, prompt_cache=cache)
    msgs = [SystemMessage(content="SYS"), HumanMessage(content="出差住宿限额是多少？")]

    try:
        t0 = time.perf_counter()
        streamed = [str(ch.content) async for ch in llm.astream(msgs) if ch.content]
        elapsed = time.perf_counter() - t0
        assert "".join(streamed) == "REMOTE:出差住宿限额是多少？"
        assert elapsed < 0.15  # Streaming tail did NOT block on 0.25s Redis write

        # Rapid sequential read joins pending write cleanly and gets exact hit
        hit = await cache.aget(msgs, model_name="qwen-plus")
        assert hit is not None
        assert hit["cache_type"] == "exact"
        assert hit["content"] == "REMOTE:出差住宿限额是多少？"

        await aclose_semantic_cache_tasks(timeout_sec=1.0)

        # Shared-Redis cache skips get_redis_client when circuit breaker is open
        async def _unexpected_redis() -> Any:
            raise AssertionError("get_redis_client should not be called while Redis circuit is open")

        monkeypatch.setattr(redis_mod, "get_redis_client", _unexpected_redis)
        redis_mod.mark_redis_unavailable("test_cb", cooldown_seconds=30.0)
        shared_cache = SemanticPromptCache(enabled=True)
        assert await shared_cache.aget(msgs, model_name="qwen-plus") is None
        assert shared_cache.schedule_aset(msgs, content="ans", model_name="qwen-plus") is None
    finally:
        redis_mod.reset_redis_circuit_breaker()
        await aclose_semantic_cache_tasks(timeout_sec=0.5)


def test_non_thinking_extra_body_channel_compatibility_matrix(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifies extra_body={'enable_thinking': False} applies only to compatible OpenAI-style endpoints."""
    from types import SimpleNamespace
    import backend.core.llm as llm_mod
    import backend.core.runtime_config as rc_mod

    assert llm_mod._supports_enable_thinking_toggle("openai", "https://api.siliconflow.cn/v1") is True
    assert llm_mod._supports_enable_thinking_toggle("auto", "https://dashscope.aliyuncs.com/compatible-mode/v1") is True
    assert llm_mod._supports_enable_thinking_toggle("vllm", "http://127.0.0.1:8000/v1") is True
    assert llm_mod._supports_enable_thinking_toggle("auto", "http://127.0.0.1:11434/v1") is True
    assert llm_mod._supports_enable_thinking_toggle("openai", "https://custom-proxy.corp.local/v1") is True
    assert llm_mod._supports_enable_thinking_toggle("openai", None) is False
    assert llm_mod._supports_enable_thinking_toggle("openai", "https://api.openai.com/v1") is False
    assert llm_mod._supports_enable_thinking_toggle("deepseek", None) is False
    assert llm_mod._supports_enable_thinking_toggle("deepseek", "https://api.deepseek.com/v1") is False
    assert llm_mod._supports_enable_thinking_toggle("ollama", None) is False
    assert llm_mod._supports_enable_thinking_toggle("local_fallback", None) is False

    monkeypatch.setattr(llm_mod.settings, "LLM_API_KEY", "test-key")
    monkeypatch.setattr(llm_mod.settings, "LLM_SECONDARY_PROVIDER", None)
    monkeypatch.setattr(llm_mod.settings, "LLM_SECONDARY_API_BASE", None)
    monkeypatch.setattr(llm_mod.settings, "LLM_SECONDARY_API_KEY", None)

    def _set_runtime(provider: str, base: Optional[str], model: str = "Qwen/Qwen3-8B", thinking: bool = False):
        cfg = SimpleNamespace(
            llm_provider=provider,
            llm_api_base=base,
            llm_model=model,
            llm_temperature=0.2,
            llm_max_tokens=1024,
            llm_thinking=thinking,
        )
        monkeypatch.setattr(rc_mod, "get_runtime_config", lambda: cfg)

    # 1. SiliconFlow -> extra_body={'enable_thinking': False} on internal, chat(thinking=False), and agent LLM
    _set_runtime("openai", "https://api.siliconflow.cn/v1")
    light_sf = llm_mod._build_lightweight_non_thinking_llm()
    assert light_sf is not None
    assert light_sf.streaming is False
    assert getattr(light_sf, "extra_body", None) == {"enable_thinking": False}

    chat_sf_off = llm_mod.get_chat_llm(thinking=False)
    assert getattr(chat_sf_off.primary_model, "extra_body", None) == {"enable_thinking": False}  # type: ignore[attr-defined]
    chat_sf_on = llm_mod.get_chat_llm(thinking=True)
    assert getattr(chat_sf_on.primary_model, "extra_body", None) is None  # type: ignore[attr-defined]

    agent_sf = llm_mod.get_agent_llm()
    assert getattr(agent_sf.primary_model, "extra_body", None) == {"enable_thinking": False}  # type: ignore[attr-defined]
    assert getattr(agent_sf.primary_model, "streaming", None) is False  # type: ignore[attr-defined]

    # 2. Official OpenAI & DeepSeek -> extra_body stays unset (None)
    _set_runtime("openai", "https://api.openai.com/v1", model="gpt-4o-mini")
    light_oai = llm_mod._build_lightweight_non_thinking_llm()
    assert light_oai is not None and getattr(light_oai, "extra_body", None) is None

    _set_runtime("deepseek", "https://api.deepseek.com/v1", model="deepseek-chat")
    light_ds = llm_mod._build_lightweight_non_thinking_llm()
    assert light_ds is not None and getattr(light_ds, "extra_body", None) is None

    # 3. Native Ollama -> NativeOllamaChatModel with think=False, streaming=False
    _set_runtime("ollama", None, model="qwen3:4b")
    light_ol = llm_mod._build_lightweight_non_thinking_llm()
    assert isinstance(light_ol, llm_mod.NativeOllamaChatModel)
    assert light_ol.think is False
    assert light_ol.streaming is False

    # 4. Secondary model (vLLM) with thinking=False -> extra_body={'enable_thinking': False}
    monkeypatch.setattr(llm_mod.settings, "LLM_SECONDARY_PROVIDER", "vllm")
    monkeypatch.setattr(llm_mod.settings, "LLM_SECONDARY_API_BASE", "http://127.0.0.1:8000/v1")
    monkeypatch.setattr(llm_mod.settings, "LLM_SECONDARY_API_KEY", "vllm-key")
    sec_models = llm_mod._build_secondary_chat_models(
        temperature=0.0, max_tokens=512, streaming=False, thinking=False
    )
    assert len(sec_models) == 1
    assert getattr(sec_models[0], "extra_body", None) == {"enable_thinking": False}

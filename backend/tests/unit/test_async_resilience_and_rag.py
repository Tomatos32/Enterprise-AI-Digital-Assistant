"""Unit tests for HTTP pool lifecycle, semaphore/jittered backoff, Qdrant async/sync lock handoff,
parallel HybridRetriever.aretrieve, short-query bypass guardrails, and non-blocking adapters/tools.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from langchain_core.documents import Document
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from backend.adapters.production_impl import (
    ProductionERPAdapter,
    ProductionHRAdapter,
    ProductionOAAdapter,
)
from backend.core.config import settings
from backend.core.http_pool import (
    aclose_all_http_clients,
    close_if_not_pooled,
    get_async_http_client,
    get_async_http_client_or_ephemeral,
    is_pooled_http_client,
)
from backend.core.llm import (
    LocalEnterpriseChatModel,
    ResilientChatModel,
    get_agent_llm,
    get_router_llm,
)
from backend.core.metrics import clear_cognitive_telemetry, get_cognitive_telemetry_snapshot
from backend.core.resilience import (
    async_retry_with_backoff,
    get_async_semaphore,
)
from backend.rag.kb_catalog import refresh_kb_catalog
from backend.rag.query_rewriter import QueryRewriter
import backend.rag.retriever as retriever_module
from backend.rag.retriever import HybridRetriever
from backend.rag.vector_store import (
    aclose_qdrant_client,
    asearch_similar_documents,
    get_async_qdrant_client,
    get_qdrant_client,
    reset_qdrant_client,
    upsert_documents,
)
from backend.tools.registry import ToolRegistry


@pytest.mark.asyncio
async def test_http_pool_reuse_loop_isolation_and_mock_closure() -> None:
    """Verifies loop-scoped pooled clients stay open across calls while mock clients close."""
    await aclose_all_http_clients()

    c1 = get_async_http_client(trust_env=False, timeout=5.0)
    c2 = get_async_http_client(trust_env=False, timeout=5.0)
    assert c1 is c2
    assert is_pooled_http_client(c1) is True
    assert not c1.is_closed

    # Pooled client must NOT be closed by close_if_not_pooled()
    await close_if_not_pooled(c1)
    assert not c1.is_closed

    # Ephemeral/fake clients MUST be closed by close_if_not_pooled()
    class _FakeClient:
        def __init__(self) -> None:
            self.closed = False

        async def aclose(self) -> None:
            self.closed = True

    fake = _FakeClient()
    assert is_pooled_http_client(fake) is False
    await close_if_not_pooled(fake)
    assert fake.closed is True

    # Separate event loop on its own thread gets a distinct client
    def _run_in_other_loop() -> tuple[httpx.AsyncClient, bool]:
        async def _inner() -> tuple[httpx.AsyncClient, bool]:
            client_other = get_async_http_client(trust_env=False, timeout=5.0)
            pooled_flag = is_pooled_http_client(client_other)
            await client_other.aclose()
            return client_other, pooled_flag

        return asyncio.run(_inner())

    c3, c3_pooled = await asyncio.to_thread(_run_in_other_loop)
    assert c3 is not c1
    assert c3_pooled is True

    closed_count = await aclose_all_http_clients()
    assert closed_count >= 1
    assert c1.is_closed


def test_http_pool_sync_ephemeral_fallback() -> None:
    """Calling get_async_http_client_or_ephemeral outside a running loop returns an unpooled client."""
    ephemeral = get_async_http_client_or_ephemeral(trust_env=False, timeout=3.0)
    assert isinstance(ephemeral, httpx.AsyncClient)
    assert is_pooled_http_client(ephemeral) is False
    asyncio.run(ephemeral.aclose())


@pytest.mark.asyncio
async def test_resilience_semaphore_bounds_and_429_jittered_backoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies loop-scoped semaphore concurrency bounds and Retry-After / jittered backoff."""
    sem = get_async_semaphore("llm", limit=2)
    assert sem is get_async_semaphore("llm", limit=2)

    active = 0
    peak = 0

    async def _bounded_worker() -> int:
        nonlocal active, peak
        async with get_async_semaphore("llm", limit=2):
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.03)
            active -= 1
            return 1

    res = await asyncio.gather(*(_bounded_worker() for _ in range(6)))
    assert sum(res) == 6
    assert peak == 2

    # Test 429 Retry-After + 503 recovery
    attempts = 0
    sleep_delays: List[float] = []
    orig_sleep = asyncio.sleep

    async def _recording_sleep(delay: float) -> None:
        sleep_delays.append(delay)
        await orig_sleep(0.001)

    monkeypatch.setattr(asyncio, "sleep", _recording_sleep)

    req = httpx.Request("POST", "https://mock.llm.local/v1/chat")
    resp_429 = httpx.Response(429, request=req, headers={"Retry-After": "0.15"})
    resp_503 = httpx.Response(503, request=req)

    async def _flaky_call() -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.HTTPStatusError("rate limited", request=req, response=resp_429)
        if attempts == 2:
            raise httpx.HTTPStatusError("upstream busy", request=req, response=resp_503)
        return "ok"

    out = await async_retry_with_backoff(
        _flaky_call,
        max_attempts=3,
        base_delay=0.05,
        max_delay=1.0,
        semaphore_name="llm",
    )
    assert out == "ok"
    assert attempts == 3
    assert len(sleep_delays) == 2
    assert sleep_delays[0] >= 0.15

    # Non-retryable 400 must fail immediately on attempt 1
    bad_attempts = 0
    resp_400 = httpx.Response(400, request=req)

    async def _bad_call() -> str:
        nonlocal bad_attempts
        bad_attempts += 1
        raise httpx.HTTPStatusError("bad request", request=req, response=resp_400)

    with pytest.raises(httpx.HTTPStatusError):
        await async_retry_with_backoff(_bad_call, max_attempts=3, base_delay=0.01)
    assert bad_attempts == 1


@pytest.mark.asyncio
async def test_resilient_chat_model_secondary_failover_and_local_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies multi-provider failover (Primary -> Secondary -> LocalEnterpriseChatModel) and thinking=False."""

    class _StubProviderModel(BaseChatModel):
        tag: str = "stub"
        fail_always: bool = False
        calls: int = 0

        @property
        def _llm_type(self) -> str:
            return f"stub_{self.tag}"

        def _generate(
            self,
            messages: List[BaseMessage],
            stop: Any = None,
            run_manager: Any = None,
            **kwargs: Any,
        ) -> ChatResult:
            self.calls += 1
            if self.fail_always:
                raise httpx.ConnectError("down")
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=f"from:{self.tag}"))])

        async def _agenerate(
            self,
            messages: List[BaseMessage],
            stop: Any = None,
            run_manager: Any = None,
            **kwargs: Any,
        ) -> ChatResult:
            self.calls += 1
            if self.fail_always:
                raise httpx.ConnectError("down")
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=f"from:{self.tag}"))])

    monkeypatch.setattr(settings, "HTTP_RETRY_MAX_ATTEMPTS", 1)
    p = _StubProviderModel(tag="primary", fail_always=True)
    s = _StubProviderModel(tag="secondary", fail_always=False)
    resilient = ResilientChatModel(
        primary_model=p,
        secondary_models=[s],
        fallback_model=LocalEnterpriseChatModel(streaming=False),
    )
    msg = await resilient.ainvoke([HumanMessage(content="你好")])
    assert msg.content == "from:secondary"
    assert p.calls == 1
    assert s.calls == 1

    # When both primary and secondary fail, falls back cleanly to LocalEnterpriseChatModel
    s.fail_always = True
    msg_fb = await resilient.ainvoke([HumanMessage(content="你好")])
    assert "数字员工" in msg_fb.content or "企业" in msg_fb.content

    # Internal router & agent LLMs enforce thinking=False
    monkeypatch.setattr(settings, "LLM_PROVIDER", "ollama")
    monkeypatch.setattr(settings, "LLM_THINKING", True)
    router_llm = get_router_llm(timeout_sec=1.5)
    assert router_llm is not None
    assert getattr(router_llm, "think", None) is False
    agent_llm = get_agent_llm(timeout_sec=2.0)
    assert isinstance(agent_llm, ResilientChatModel)
    assert getattr(agent_llm.primary_model, "think", None) is False


@pytest.mark.asyncio
async def test_qdrant_async_sync_local_storage_lock_handoff(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies exclusive .lock handoff between sync QdrantClient and AsyncQdrantClient on local_storage."""
    qdrant_dir = tmp_path / "qdrant_handoff"
    col_name = "handoff_test_col"
    monkeypatch.setattr(settings, "QDRANT_HOST", "127.0.0.1")
    monkeypatch.setattr(settings, "QDRANT_PORT", 1)  # Force unreachable remote -> local_storage
    monkeypatch.setattr(settings, "QDRANT_STORAGE_PATH", str(qdrant_dir))
    monkeypatch.setattr(settings, "QDRANT_COLLECTION", col_name)

    reset_qdrant_client()
    try:
        # 1. Open sync QdrantClient holding local_storage .lock and upsert a document
        sync_client = get_qdrant_client()
        count = upsert_documents(
            docs=[
                Document(
                    page_content="员工差旅报销须在归来后15个工作日内完成提交。",
                    metadata={"category": "FINANCE", "filename": "04_FINANCE.md"},
                )
            ],
            collection_name=col_name,
            client=sync_client,
        )
        assert count == 1

        # 2. Switch to AsyncQdrantClient on the same disk path without portalocker collision
        async_client = await get_async_qdrant_client()
        assert async_client is not None
        hits = await asearch_similar_documents(
            query="差旅报销时限",
            top_k=1,
            collection_name=col_name,
            client=async_client,
        )
        assert len(hits) == 1
        assert "15个工作日" in hits[0].page_content

        # 3. Hand .lock cleanly back to sync QdrantClient
        sync_client_2 = get_qdrant_client()
        assert sync_client_2.count(collection_name=col_name).count == 1
    finally:
        await aclose_qdrant_client()
        reset_qdrant_client()


@pytest.mark.asyncio
async def test_hybrid_retriever_aretrieve_parallel_recall_and_ablation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies aretrieve executes Dense || BM25 || HyDE concurrently and preserves Issue-0071 ablation flags."""
    dense_doc = Document(
        page_content="一线城市住宿标准上限550元/晚。",
        metadata={"filename": "04_FINANCE.md", "category": "FINANCE", "chunk_id": "c_dense"},
    )
    bm25_doc = Document(
        page_content="二线城市住宿标准上限380元/晚。",
        metadata={"filename": "04_FINANCE.md", "category": "FINANCE", "chunk_id": "c_bm25"},
    )

    async def _slow_async_dense(**kwargs: Any) -> List[Document]:
        await asyncio.sleep(0.08)
        return [dense_doc]

    def _slow_bm25_search(**kwargs: Any) -> List[Document]:
        time.sleep(0.08)
        return [bm25_doc]

    async def _slow_hyde_gen() -> str:
        await asyncio.sleep(0.08)
        return "差旅住宿标准与一二线城市报销限额制度"

    class _DummyReranker:
        def rerank(self, query: str, docs: List[Document], top_k: int = 5, **kwargs: Any) -> List[Document]:
            return docs[:top_k]

    monkeypatch.setattr(retriever_module, "asearch_similar_documents", _slow_async_dense)
    monkeypatch.setattr(retriever_module, "Reranker", _DummyReranker)

    bare = HybridRetriever.__new__(HybridRetriever)
    bare.include_uploaded_data = False
    bare.bm25_retriever = type("DummyBM25", (), {"search": staticmethod(_slow_bm25_search)})()
    bare.sample_docs = [dense_doc, bm25_doc]

    t0 = time.perf_counter()
    results = await bare.aretrieve(
        query="出差住宿标准",
        top_k=4,
        use_bm25=True,
        use_rerank=True,
        use_hyde=True,
        hyde_generator_fn=_slow_hyde_gen,
    )
    elapsed = time.perf_counter() - t0
    assert len(results) == 2
    # Sequential would take >= 0.32s (dense + bm25 + hyde + aux); parallel gather stays well below 0.28s
    assert elapsed < 0.28

    # Issue-0071 ablation: use_bm25=False skips BM25
    no_bm25 = await bare.aretrieve(
        query="出差住宿标准",
        top_k=4,
        use_bm25=False,
        use_rerank=False,
        use_hyde=False,
    )
    assert len(no_bm25) == 1
    assert no_bm25[0].metadata["chunk_id"] == "c_dense"


@pytest.mark.asyncio
async def test_short_query_bypass_boundaries_vs_multiturn_and_custom_domains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies safe short-query LLM bypass vs multi-turn, anaphora, conditional, and custom domains."""
    clear_cognitive_telemetry()
    refresh_kb_catalog(
        raw_docs=[
            Document(
                page_content="# 量子算力集群配额规范\n\n超过16卡须提交首席科学家审批。",
                metadata={"filename": "quantum.md", "category": "IT", "source_type": "uploaded"},
            )
        ]
    )

    llm_calls: List[str] = []

    class _FakeLLM:
        http_async_client = None

        async def ainvoke(self, messages: List[BaseMessage], config: Any = None) -> AIMessage:
            llm_calls.append(str(messages[-1].content))
            return AIMessage(
                content=(
                    '{"standalone_query": "LLM改写结果", "sub_queries": ["LLM改写结果"], '
                    '"domains": ["IT"], "entities": [], "coreference_resolved": false}'
                )
            )

    monkeypatch.setattr(settings, "QUERY_REWRITER_LLM_ENABLED", True)
    monkeypatch.setattr(settings, "QUERY_REWRITE_SHORT_BYPASS_ENABLED", True)
    monkeypatch.setattr(settings, "QUERY_REWRITE_SHORT_MAX_CHARS", 18)
    monkeypatch.setattr("backend.rag.query_rewriter.get_rewriter_llm", lambda **kw: _FakeLLM())

    rw = QueryRewriter()

    # 1. Clear short single-turn built-in domain query -> bypasses LLM
    res_short = await rw.arewrite("年假有几天？", skip_llm_on_clear_short=True)
    assert res_short.short_query_bypass is True
    assert res_short.rewrite_method == "deterministic"
    assert len(llm_calls) == 0

    # 2. Multi-turn follow-up -> MUST call LLM
    res_multi = await rw.arewrite(
        "年假有几天？",
        history=[HumanMessage(content="我是今年刚转正的员工")],
        skip_llm_on_clear_short=True,
    )
    assert res_multi.short_query_bypass is False
    assert res_multi.rewrite_method == "llm"
    assert len(llm_calls) == 1

    # 3. Anaphora / pronoun -> MUST call LLM
    res_pronoun = await rw.arewrite("它要多久归还", skip_llm_on_clear_short=True)
    assert res_pronoun.short_query_bypass is False
    assert len(llm_calls) == 2

    # 4. Conditional framing -> MUST call LLM
    res_cond = await rw.arewrite("如果年假超了呢", skip_llm_on_clear_short=True)
    assert res_cond.short_query_bypass is False
    assert len(llm_calls) == 3

    # 5. Unseen/custom domain (no built-in keyword weight >= 2.0) -> MUST call LLM
    res_custom = await rw.arewrite("量子算力配额怎么申请", skip_llm_on_clear_short=True)
    assert res_custom.short_query_bypass is False
    assert len(llm_calls) == 4

    snap = get_cognitive_telemetry_snapshot(limit=10)
    assert snap["rewriting"]["llm_rewrite_count"] == 4
    assert snap["rewriting"]["deterministic_count"] == 1
    assert snap["rewriting"]["recent_samples"][-1]["rewrite_method"] == "short_query_bypass"


@pytest.mark.asyncio
async def test_production_adapters_async_retry_and_nonblocking_tool_registry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies async Production*Adapters avoid time.sleep and ToolRegistry runs tools concurrently."""
    monkeypatch.setattr(settings, "HTTP_RETRY_BASE_DELAY", 0.005)
    monkeypatch.setattr(settings, "HTTP_RETRY_MAX_DELAY", 0.02)

    req = httpx.Request("GET", "https://hr.internal/open-apis/contact/v3/users/emp_1")
    resp_503 = httpx.Response(503, request=req)
    resp_200 = httpx.Response(200, request=req, json={"status": "SUCCESS", "data": [{"name": "张伟"}]})

    fake_client = MagicMock()
    fake_client.request = AsyncMock(
        side_effect=[
            httpx.HTTPStatusError("503", request=req, response=resp_503),
            resp_200,
        ]
    )

    with (
        patch("backend.adapters.production_impl.get_async_http_client", return_value=fake_client),
        patch("time.sleep", side_effect=AssertionError("Async path must NEVER call blocking time.sleep")),
    ):
        hr = ProductionHRAdapter(base_url="https://hr.internal", max_retries=2)
        res = await hr.aget_employee("emp_1")
        assert res["status"] == "SUCCESS"
        assert fake_client.request.await_count == 2

    # Timeout exhaustion degrades cleanly
    timeout_client = MagicMock()
    timeout_client.request = AsyncMock(side_effect=httpx.TimeoutException("timed out"))
    with patch("backend.adapters.production_impl.get_async_http_client", return_value=timeout_client):
        erp = ProductionERPAdapter(base_url="https://erp.internal", max_retries=2)
        erp_res = await erp.aget_inventory("MacBook")
        assert erp_res["status"] == "DEGRADED"
        assert erp_res["code"] == 504

        oa = ProductionOAAdapter(base_url="https://oa.internal", max_retries=2)
        oa_res = await oa.acreate_ticket("Title", "Desc")
        assert oa_res["status"] == "DEGRADED"
        assert oa_res["code"] == 504

    # ToolRegistry runs blocking sync tools via asyncio.to_thread concurrently + supports async_func
    local_reg = ToolRegistry()

    @local_reg.register(name="slow_sync_tool", description="Blocking sync tool")
    def _slow_sync(x: int) -> Dict[str, Any]:
        time.sleep(0.12)
        return {"status": "SUCCESS", "x": x}

    async def _native_async(x: int) -> Dict[str, Any]:
        await asyncio.sleep(0.02)
        return {"status": "SUCCESS", "async_x": x}

    @local_reg.register(name="hybrid_async_tool", description="Has async_func", async_func=_native_async)
    def _sync_stub(x: int) -> Dict[str, Any]:
        raise AssertionError("async_func must take priority over sync stub")

    t0 = time.perf_counter()
    results = await asyncio.gather(
        local_reg.execute_tool("slow_sync_tool", {"x": 1}),
        local_reg.execute_tool("slow_sync_tool", {"x": 2}),
        local_reg.execute_tool("slow_sync_tool", {"x": 3}),
        local_reg.execute_tool("hybrid_async_tool", {"x": 9}),
    )
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.28
    assert results[0]["x"] == 1
    assert results[3]["async_x"] == 9

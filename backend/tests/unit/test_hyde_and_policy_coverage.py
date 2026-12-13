"""Comprehensive Unit & Integration Tests for Issue-0064:
HyDE Architecture, Markdown Heading/Breadcrumb Splitter, QueryRewriter Guard,
Zero-Leakage Retrieval Isolation, Fuzzy Incident Routing, and 6-Domain Policy Coverage.

Strictly uses isolated QdrantClient(":memory:") and in-memory SQLite so
backend/data/qdrant_storage and production DB files are never modified.
"""

import asyncio
import importlib
from pathlib import Path
from typing import Any, List

import pytest
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from qdrant_client import QdrantClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.adapters.mock_impl as mock_impl_module
import backend.db.session as db_session_module
from backend.core.config import settings
from backend.core.metrics import (
    clear_cognitive_telemetry,
    get_cognitive_telemetry_snapshot,
)
from backend.db.session import Base
from backend.graph.nodes.generate_node import generate_node
from backend.graph.nodes.retrieve_node import retrieve_node
from backend.graph.nodes.router_node import router_node
from backend.graph.nodes.tool_node import _resolve_target_tool, tool_node
from backend.graph.state import AgentState
from backend.models.ticket import Ticket
from backend.rag.hyde import HyDEGenerator, HyDEResult, get_hyde_generator
from backend.rag.query_rewriter import QueryRewriter
from backend.rag.retriever import HybridRetriever, Reranker, reciprocal_rank_fusion
from backend.rag.splitter import split_documents, split_text
from backend.rag.vector_store import blend_embeddings, search_similar_documents
from backend.tools.slot_extractor import extract_slots_for_tool

hyde_module = importlib.import_module("backend.rag.hyde")
retrieve_node_module = importlib.import_module("backend.graph.nodes.retrieve_node")
retriever_module = importlib.import_module("backend.rag.retriever")
vector_store_module = importlib.import_module("backend.rag.vector_store")
router_module = importlib.import_module("backend.graph.nodes.router_node")


class _FakeAsyncClient:
    def __init__(self) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


class _FakeHydeLLM:
    def __init__(self, response_text: str, delay: float = 0.0, should_fail: bool = False) -> None:
        self._response_text = response_text
        self._delay = delay
        self._should_fail = should_fail
        self.http_async_client = _FakeAsyncClient()
        self.calls: List[Any] = []

    async def ainvoke(self, messages: List[BaseMessage], config: Any = None, **kwargs: Any) -> AIMessage:
        self.calls.append({"messages": messages, "config": config})
        if self._delay > 0:
            await asyncio.sleep(self._delay)
        if self._should_fail:
            raise RuntimeError("Simulated upstream HyDE LLM failure")
        return AIMessage(content=self._response_text)


@pytest.fixture(autouse=True)
def reset_hyde_and_telemetry(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "HYDE_ENABLED", True)
    monkeypatch.setattr(settings, "HYDE_LLM_TIMEOUT", 2.5)
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "QUERY_REWRITER_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "local_fallback")
    get_hyde_generator().clear_cache()
    clear_cognitive_telemetry()
    yield
    get_hyde_generator().clear_cache()
    clear_cognitive_telemetry()


@pytest.fixture
def isolated_kb_retriever(monkeypatch: pytest.MonkeyPatch):
    """Builds an isolated in-memory QdrantClient + HybridRetriever over docs/sample_kb."""
    mem_client = QdrantClient(":memory:")
    monkeypatch.setattr(vector_store_module, "get_qdrant_client", lambda **kwargs: mem_client)
    monkeypatch.setattr(retriever_module, "get_qdrant_client", lambda **kwargs: mem_client)

    product_root = Path(__file__).resolve().parent.parent.parent.parent
    sample_kb_dir = product_root / "docs" / "sample_kb"
    retriever = HybridRetriever(
        sample_kb_dir=sample_kb_dir,
        sync_to_qdrant=True,
        include_uploaded_data=False,
    )
    monkeypatch.setattr(retrieve_node_module, "get_hybrid_retriever", lambda **kwargs: retriever)
    return retriever, mem_client


@pytest.fixture
def isolated_sqlite_db(monkeypatch: pytest.MonkeyPatch):
    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    Base.metadata.create_all(bind=test_engine)
    monkeypatch.setattr(db_session_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(mock_impl_module, "SessionLocal", TestingSessionLocal)
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=test_engine)


# ---------------------------------------------------------------------------
# 1. HyDEGenerator Unit Tests (LLM, Tag Isolation, Timeout, Cache, 6 Domains)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_hyde_generator_llm_tags_think_strip_and_aclose(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_llm = _FakeHydeLLM(
        "<think>internal reasoning must be stripped</think>\n"
        "新员工入职设备标准配置矩阵规定：UI/UX设计师标准配置电脑为MacBook Pro及专业广色域显示器。"
    )
    monkeypatch.setattr(hyde_module, "get_hyde_llm", lambda timeout_sec=2.5, max_tokens=220: fake_llm)

    gen = HyDEGenerator(max_cache_size=4)
    res1 = await gen.agenerate("如果我成为UX工程师，公司会给我配备什么设备", primary_domain="IT")

    assert isinstance(res1, HyDEResult)
    assert res1.method == "llm"
    assert res1.domain == "IT"
    assert res1.cache_hit is False
    assert res1.fallback_triggered is False
    assert "<think>" not in res1.hyde_document
    assert "internal reasoning" not in res1.hyde_document
    assert "MacBook Pro" in res1.hyde_document
    assert fake_llm.http_async_client.closed is True
    assert fake_llm.calls[0]["config"] == {"callbacks": [], "tags": ["internal_hyde"]}

    # Second call hits bounded LRU cache without invoking LLM again
    res2 = await gen.agenerate("如果我成为UX工程师，公司会给我配备什么设备", primary_domain="IT")
    assert res2.cache_hit is True
    assert res2.hyde_document == res1.hyde_document
    assert len(fake_llm.calls) == 1

    snap = get_cognitive_telemetry_snapshot()["hyde"]
    assert snap["total_generations"] == 2
    assert snap["llm_count"] == 2
    assert snap["cache_hit_count"] == 1
    assert snap["cache_hit_rate_percent"] == 50.0


@pytest.mark.asyncio
async def test_hyde_generator_timeout_fallback_disabled_and_lru_eviction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "HYDE_LLM_TIMEOUT", 0.2)
    slow_llm = _FakeHydeLLM("不会及时返回", delay=0.35)
    monkeypatch.setattr(hyde_module, "get_hyde_llm", lambda timeout_sec=2.5, max_tokens=220: slow_llm)

    gen = HyDEGenerator(max_cache_size=2)
    fb_res = await gen.agenerate("差旅住宿报销标准是什么？", primary_domain="FINANCE")
    assert fb_res.method == "deterministic"
    assert fb_res.fallback_triggered is True
    assert fb_res.domain == "FINANCE"
    assert "差旅" in fb_res.hyde_document
    assert slow_llm.http_async_client.closed is True

    # Disabled toggle skips HyDE generation completely without calling LLM
    monkeypatch.setattr(settings, "HYDE_ENABLED", False)
    dis_res = await gen.agenerate("差旅住宿报销标准是什么？", primary_domain="FINANCE")
    assert dis_res.method == "disabled"
    assert dis_res.hyde_document == ""
    assert dis_res.cache_hit is False
    assert len(slow_llm.calls) == 1

    # Bounded LRU eviction check (max_cache_size=2)
    monkeypatch.setattr(settings, "HYDE_ENABLED", True)
    gen.clear_cache()
    gen.generate("问题一", primary_domain="HR")
    gen.generate("问题二", primary_domain="CS")
    gen.generate("问题三", primary_domain="SECURITY")
    miss_after_evict = gen.generate("问题一", primary_domain="HR")
    assert miss_after_evict.cache_hit is False


@pytest.mark.parametrize(
    "domain, query, expected_terms",
    [
        ("IT", "UX工程师入职配什么电脑", ("标准配置", "设备")),
        ("PROCUREMENT", "六万采购找谁审批", ("审批", "供应商")),
        ("HR", "工龄一年有几天年假", ("年休假", "考勤")),
        ("FINANCE", "一线城市出差住酒店标准", ("一类", "差旅")),
        ("SECURITY", "能不能把客户信息发给ChatGPT", ("数据安全", "大模型")),
        ("CS", "Critical客服工单多久响应", ("Critical", "SLA")),
        ("GENERAL", "跨部门协作需要遵循什么规章", ("标准操作规程", "审批")),
    ],
)
def test_hyde_six_domain_and_general_offline_synthesis(
    domain: str,
    query: str,
    expected_terms: tuple[str, ...],
) -> None:
    gen = HyDEGenerator()
    res = gen.generate(query, primary_domain=domain)
    assert res.method == "deterministic"
    assert res.domain == domain
    assert res.fallback_triggered is False
    assert any(term in res.hyde_document for term in expected_terms)


# ---------------------------------------------------------------------------
# 2. Vector Blending, Weighted RRF, Reranker & Splitter Structural Tests
# ---------------------------------------------------------------------------


def test_blend_embeddings_and_qdrant_memory_hyde_search() -> None:
    v_q = [3.0, 4.0, 0.0]
    v_h = [0.0, 0.0, 5.0]
    blended = blend_embeddings(v_q, v_h, alpha=0.55)
    norm = sum(x * x for x in blended) ** 0.5
    assert abs(norm - 1.0) < 1e-6

    # Alpha=1.0 equals normalized query vector
    only_q = blend_embeddings(v_q, v_h, alpha=1.0)
    assert abs(only_q[0] - 0.6) < 1e-6 and abs(only_q[1] - 0.8) < 1e-6

    # Opposite unit vectors producing zero norm safely fall back to normalized v_q
    opposite_fb = blend_embeddings([1.0, 0.0], [-1.0, 0.0], alpha=0.5)
    assert abs(opposite_fb[0] - 1.0) < 1e-6 and abs(opposite_fb[1]) < 1e-6

    # Search with hyde_query on isolated QdrantClient(":memory:")
    mem = QdrantClient(":memory:")
    docs = [
        Document(page_content="UI/UX 设计师新员工入职标准配置 MacBook Pro 16 与 4K 专业显示器", metadata={"category": "IT"}),
        Document(page_content="员工年度健康体检与商业医疗险福利规范", metadata={"category": "HR"}),
    ]
    vector_store_module.upsert_documents(docs, collection_name="test_hyde_blend_col", client=mem)
    hits = search_similar_documents(
        query="如果我成为UX工程师，公司会给我配备什么设备",
        top_k=1,
        collection_name="test_hyde_blend_col",
        client=mem,
        hyde_query="新员工入职设备标准配置矩阵 UI/UX设计师 MacBook Pro 显示器",
        hyde_alpha=0.55,
    )
    assert len(hits) == 1
    assert "UI/UX" in hits[0].page_content


def test_weighted_rrf_and_hyde_reranker() -> None:
    d1 = Document(page_content="普通文档 A", metadata={"source": "a.md", "chunk_index": 0})
    d2 = Document(page_content="目标文档 B：UI/UX 设计师标准配置 MacBook Pro", metadata={"source": "b.md", "chunk_index": 0})

    fused = reciprocal_rank_fusion([[d1], [d2]], k=60, weights=[1.0, 0.5])
    assert fused[0].page_content == "普通文档 A"
    assert fused[0].metadata["rrf_score"] > fused[1].metadata["rrf_score"]

    reranker = Reranker()
    reranked = reranker.rerank(
        query="入职配备什么硬件",
        docs=[d1, d2],
        top_k=2,
        hyde_text="UI/UX 设计师标准配置电脑 MacBook Pro",
    )
    assert reranked[0].page_content == d2.page_content


def test_splitter_preserves_markdown_headings_and_table_breadcrumbs() -> None:
    md_doc = Document(
        page_content=(
            "# 03_IT_信息安全与系统权限规范\n\n"
            "## 1. 账号与权限总则\n"
            "所有员工入职当天自动开通企业邮箱与统一身份认证账号。\n\n"
            "## 2. 办公硬件设备全生命周期领用与归还 SOP\n"
            "公司根据岗位职责差异提供标准化办公硬件与专业外设。\n\n"
            "### 2.1 新员工入职设备标准配置矩阵\n"
            "| 岗位类别 | 标准配置电脑 | 辅助硬件配发 | 审批周期 |\n"
            "| :--- | :--- | :--- | :--- |\n"
            "| 研发工程师 | MacBook Pro 14\" 或 ThinkPad P1 | 27英寸 2K 双屏支架 | 1个工作日 |\n"
            "| UI/UX 设计师 | MacBook Pro 16\" (M3 Pro, 36GB RAM) | 4K 专业广色域显示器 + 数位板 | 2个工作日 |\n"
            "| 产品与运营 | MacBook Air 15\" 或 ThinkPad X1 Carbon | 无线键鼠套装 | 1个工作日 |\n"
        ),
        metadata={"source": "03_IT_test.md", "category": "IT"},
    )

    raw_chunks = split_text(md_doc.page_content, chunk_size=240, chunk_overlap=25)
    assert any(ch.startswith("### 2.1 新员工入职设备标准配置矩阵") for ch in raw_chunks)

    chunks = split_documents([md_doc], chunk_size=240, chunk_overlap=25)
    assert len(chunks) >= 3
    for c in chunks:
        assert c.metadata["char_count"] == len(c.page_content)
        # Heading markers must stay attached to the section they introduce, never dangling at chunk tail
        assert not c.page_content.endswith("##")
        assert not c.page_content.endswith("###")

    ux_chunks = [c for c in chunks if "UI/UX 设计师" in c.page_content]
    assert len(ux_chunks) >= 1
    assert any(
        "2.1 新员工入职设备标准配置矩阵" in c.page_content
        or "2.1 新员工入职设备标准配置矩阵" in str(c.metadata.get("section_path", ""))
        for c in ux_chunks
    )
    assert all("岗位类别" in c.page_content for c in ux_chunks)


# ---------------------------------------------------------------------------
# 3. End-to-End Failure Case 1 & Zero-Leakage Invariant
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_failure_case_1_ux_equipment_end_to_end_and_zero_hyde_leakage(
    isolated_kb_retriever,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query = "如果我成为UX工程师，公司会给我配备什么设备"

    # 1. QueryRewriter routes to IT without bare conditional premise splitting
    rewriter = QueryRewriter()
    rw = await rewriter.arewrite(query)
    assert "IT" in rw.domains
    assert rw.domain_weights.get("IT", 0.0) == 1.0
    assert "如果我成为UX工程师" not in rw.sub_queries

    # 2. Router routes to retrieve
    routed = await router_node({"messages": [HumanMessage(content=query)]})
    assert routed["intent"] == "retrieve"

    # 3. RetrieveNode calls HyDE ephemerally and NEVER leaks sentinel hyde_document into state["context"]
    sentinel_marker = "HYDE_SENTINEL_DO_NOT_LEAK_INTO_CONTEXT"
    monkeypatch.setattr(
        hyde_module,
        "get_hyde_generator",
        lambda: type(
            "_SentinelHyde",
            (),
            {
                "agenerate": staticmethod(
                    lambda **kwargs: asyncio.sleep(
                        0,
                        result=HyDEResult(
                            original_query=query,
                            hyde_document=f"{sentinel_marker} 新员工入职设备标准配置矩阵 UI/UX设计师 MacBook Pro 显示器",
                            method="deterministic",
                            domain="IT",
                            cache_hit=False,
                            latency_ms=0.5,
                        ),
                    )
                )
            },
        )(),
    )

    state: AgentState = {
        "messages": [HumanMessage(content=query)],
        "user_id": "emp_ux",
        "session_id": "sess_ux_1",
        "metadata": {},
    }
    retrieved = await retrieve_node(state)
    context_items = retrieved["context"]
    assert len(context_items) >= 1
    combined_ctx = "\n".join(str(item.get("content", "")) for item in context_items)
    assert sentinel_marker not in combined_ctx
    assert "UI/UX" in combined_ctx
    assert "MacBook Pro" in combined_ctx
    assert retrieved["metadata"]["hyde_domain"] == "IT"
    assert retrieved["metadata"]["hyde_enabled"] is True

    # 4. GenerateNode synthesizes grounded answer from real KB chunks only
    gen_res = await generate_node(
        {
            "messages": [HumanMessage(content=query)],
            "intent": "retrieve",
            "context": context_items,
            "metadata": retrieved["metadata"],
        }
    )
    answer_text = gen_res["messages"][-1].content
    assert sentinel_marker not in answer_text
    assert "MacBook Pro" in answer_text or "UI/UX" in answer_text


# ---------------------------------------------------------------------------
# 4. Automated KB-Wide Paraphrased Policy Coverage Across All 6 Domains
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query, expected_domain, expected_any_terms",
    [
        # IT (03_IT)
        ("如果我成为UX工程师，公司会给我配备什么设备", "IT", ("UI/UX", "MacBook Pro")),
        ("出差想借一台备用笔记本电脑最多能借几天，超期不还会扣钱吗", "IT", ("14", "超期")),
        ("远程连内网VPN每次登录有效期有多久，要怎么申请开通", "IT", ("VPN", "ZTNA", "12")),
        ("我们团队写代码能直接引入GPL或者AGPL协议的开源组件吗", "IT", ("GPL", "AGPL")),
        # HR (01_HR)
        ("我在公司工作满一年了，今年有多少天带薪年假", "HR", ("年假", "年休假", "5")),
        ("突然感冒请两天带薪病假需要去医院开诊断证明吗", "HR", ("病假", "证明")),
        ("上班偶尔迟到几分钟算违纪扣工资吗，每月有豁免次数吗", "HR", ("弹性", "打卡", "迟到")),
        ("公司职级晋升一年有几次评审答辩窗口", "HR", ("6月", "12月", "晋升")),
        # FINANCE (04_FINANCE)
        ("普通员工去北京上海出差住酒店每晚报销上限是多少钱", "FINANCE", ("一类城市", "住宿", "550")),
        ("晚上加班到九点以后打网约车回家能报销吗", "FINANCE", ("打车", "150", "20:30")),
        ("开发票报销时必须填写的税号和抬头规范怎么要求", "FINANCE", ("发票", "纳税人识别号", "税号")),
        ("出差回来忘交单据超过一个月还能正常走报销吗", "FINANCE", ("15", "30", "报销")),
        # PROCUREMENT (02_PROCUREMENT)
        ("要买一批六万块钱的办公硬件得找哪几位领导批准", "PROCUREMENT", ("50,000", "50000", "CFO", "VP")),
        ("引入新供应商入库需要对方提供哪些资质证书和报告", "PROCUREMENT", ("ISO9001", "营业执照", "审计")),
        ("采购合同里关于预付款比例和违约金有什么硬性要求", "PROCUREMENT", ("30%", "20%", "首付款", "违约金")),
        # SECURITY (05_SECURITY)
        ("能把客户手机号和公司合同直接发给外部ChatGPT润色吗", "SECURITY", ("公有云", "LLM", "脱敏", "PII")),
        ("公司的数据密级分哪几档，绝密和机密文件怎么加密存储", "SECURITY", ("绝密", "机密", "AES-256")),
        ("内部AI助手执行高危操作时的审计日志要保存几年", "SECURITY", ("审计日志", "3年", "3 年")),
        # CS (06_CS)
        ("客户反馈遇到最高级别的Critical故障客服多久必须首次响应", "CS", ("Critical", "SLA")),
        ("一线客服给客户赔付代金券或退款最多能自己审批多少钱", "CS", ("500", "L1", "退款", "赔偿")),
    ],
)
@pytest.mark.asyncio
async def test_kb_wide_six_domain_paraphrased_policy_recall(
    isolated_kb_retriever,
    query: str,
    expected_domain: str,
    expected_any_terms: tuple[str, ...],
) -> None:
    retriever, _ = isolated_kb_retriever
    rewriter = QueryRewriter()
    rw = await rewriter.arewrite(query)
    hyde_res = await get_hyde_generator().agenerate(
        query=rw.standalone_query or query,
        primary_domain=rw.primary_domain,
        domains=rw.domains,
        sub_queries=rw.sub_queries,
    )

    docs = retriever.retrieve(
        query=rw.standalone_query or query,
        top_k=4,
        min_score=0.12,
        sub_queries=rw.sub_queries,
        primary_domain=rw.primary_domain,
        domains=rw.domains,
        domain_weights=rw.domain_weights,
        hyde_document=hyde_res.hyde_document or None,
    )
    assert len(docs) >= 1, f"No docs retrieved for '{query}'"
    categories = [str(d.metadata.get("category", "")).upper() for d in docs]
    assert expected_domain in categories, f"Expected domain {expected_domain} for '{query}', got {categories}"

    combined = "\n".join(d.page_content for d in docs if str(d.metadata.get("category", "")).upper() == expected_domain)
    assert any(term in combined for term in expected_any_terms), (
        f"Expected any of {expected_any_terms} in {expected_domain} docs for '{query}'"
    )


# ---------------------------------------------------------------------------
# 5. End-to-End Failure Case 2: Fuzzy IT Incident Routing & Ticket Creation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    [
        "我的网络很卡，帮我报备",
        "wifi一直掉线帮我反馈一下",
        "公司电脑老是闪退找IT登记下",
    ],
)
async def test_fuzzy_incident_routing_and_ticket_creation_e2e(
    isolated_sqlite_db,
    monkeypatch: pytest.MonkeyPatch,
    query: str,
) -> None:
    import importlib

    approval_node_module = importlib.import_module("backend.graph.nodes.approval_node")
    routed = await router_node({"messages": [HumanMessage(content=query)]})
    assert routed["intent"] == "tool"
    assert routed["metadata"].get("tool_hint") == "create_ticket"

    tool_res = await tool_node(
        {
            "messages": [HumanMessage(content=query)],
            "intent": "tool",
            "metadata": routed["metadata"],
        }
    )
    assert tool_res["metadata"].get("escalate_to_ticket_confirm") is True
    assert tool_res["metadata"].get("tool_executed") is False
    assert tool_res["metadata"].get("slot_clarification_needed") is not True
    assert isolated_sqlite_db.query(Ticket).count() == 0

    monkeypatch.setattr(approval_node_module, "interrupt", lambda payload: {"action": "confirm"})
    confirm_res = await approval_node_module.ticket_confirm_node(
        {
            "messages": [HumanMessage(content=query)],
            "ticket_drafts": tool_res["ticket_drafts"],
            "metadata": tool_res["metadata"],
        }
    )
    assert confirm_res["metadata"].get("tool_executed") is True
    tickets = isolated_sqlite_db.query(Ticket).all()
    assert len(tickets) == 1
    assert tickets[0].department == "IT"
    assert tickets[0].priority == "P2"

    gen_res = await generate_node(
        {
            "messages": [HumanMessage(content=query), *confirm_res["messages"]],
            "intent": "tool",
            "context": [],
            "metadata": confirm_res["metadata"],
        }
    )
    assert tickets[0].ticket_id.startswith("TICK-")
    assert tickets[0].ticket_id in str(confirm_res["messages"][0].content)
    final_reply = gen_res["messages"][-1].content
    assert tickets[0].ticket_id not in final_reply
    for forbidden in ("Ticket ID", "Asset Ticket ID", "P2", "P3", "SLA", "[Tool Answer]", "执行结果汇报", "系统操作记录"):
        assert forbidden not in final_reply
    assert "工单中心" in final_reply
    assert gen_res["metadata"]["answer_kind"] == "tool"


@pytest.mark.asyncio
async def test_bare_report_triggers_clarification_and_sla_policy_stays_retrieve(
    isolated_sqlite_db,
) -> None:
    # 1. Bare reporting cue -> create_ticket -> asks clarification without creating DB ticket
    bare_query = "帮我报备"
    routed_bare = await router_node({"messages": [HumanMessage(content=bare_query)]})
    assert routed_bare["intent"] == "tool"
    assert routed_bare["metadata"].get("tool_hint") == "create_ticket"

    slot_res = await extract_slots_for_tool("create_ticket", bare_query, [HumanMessage(content=bare_query)])
    assert slot_res.is_complete is False
    assert "title" in slot_res.missing_slots

    tool_res = await tool_node(
        {
            "messages": [HumanMessage(content=bare_query)],
            "intent": "tool",
            "metadata": routed_bare["metadata"],
        }
    )
    assert tool_res["metadata"].get("slot_clarification_needed") is True
    assert isolated_sqlite_db.query(Ticket).count() == 0

    # 2. _resolve_target_tool safety checks
    assert _resolve_target_tool("我的网络很卡，帮我报备", "") == "create_ticket"
    assert _resolve_target_tool("查一下MacBook库存还有几台", "") == "query_inventory"
    assert _resolve_target_tool("未知模糊问题", "") == "search_knowledge_base"

    # 3. SLA policy question MUST remain retrieve
    sla_routed = await router_node({"messages": [HumanMessage(content="IT故障工单P0和P1的SLA响应标准是多久？")]})
    assert sla_routed["intent"] == "retrieve"

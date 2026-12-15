"""Unit & Integration Tests for Issue-0066:
Catalog Visibility (H1/H2/H3, zero H1 duplication, <=380 token budget),
Colloquial Query Rewriting & Catalog Alignment, Router Disambiguation,
Bigram/Heading-Aware BM25 & Reranker, and End-to-End Top-3 Recall.

Strictly isolated using QdrantClient(":memory:") and tmp_path; never touches
persistent backend/data/qdrant_storage or production runtime files.
"""

import importlib
from pathlib import Path
from typing import Any, List

import pytest
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from qdrant_client import QdrantClient

import backend.rag.retriever as retriever_module
import backend.rag.vector_store as vector_store_module
from backend.core.config import settings
from backend.core.metrics import clear_cognitive_telemetry, estimate_token_count
from backend.graph.nodes.router_node import router_node
from backend.rag.hyde import HyDEGenerator, get_hyde_generator
from backend.rag.kb_catalog import (
    _clean_label,
    get_kb_catalog_manager,
    get_kb_catalog_prompt,
    refresh_kb_catalog,
    reset_kb_catalog,
)
from backend.rag.query_rewriter import QueryRewriter
from backend.rag.retriever import BM25Retriever, HybridRetriever, Reranker, tokenize_text

retrieve_node_module = importlib.import_module("backend.graph.nodes.retrieve_node")
router_node_module = importlib.import_module("backend.graph.nodes.router_node")


class _FakeAsyncClient:
    def __init__(self) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


class _FakeRouterLLM:
    def __init__(self, response_text: str) -> None:
        self._response_text = response_text
        self.http_async_client = _FakeAsyncClient()

    async def ainvoke(self, messages: List[BaseMessage], config: Any = None, **kwargs: Any) -> AIMessage:
        return AIMessage(content=self._response_text)


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Isolates KB catalog, HyDE cache, telemetry, and offline deterministic LLM toggles."""
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "QUERY_REWRITER_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "HYDE_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "local_fallback")
    reset_kb_catalog()
    clear_cognitive_telemetry()
    get_hyde_generator().clear_cache()
    yield
    reset_kb_catalog()
    clear_cognitive_telemetry()
    get_hyde_generator().clear_cache()


@pytest.fixture
def isolated_sample_kb_retriever(monkeypatch: pytest.MonkeyPatch) -> HybridRetriever:
    """Builds an isolated HybridRetriever over docs/sample_kb using QdrantClient(':memory:')."""
    mem_qdrant = QdrantClient(":memory:")
    monkeypatch.setattr(vector_store_module, "get_qdrant_client", lambda *a, **kw: mem_qdrant)
    monkeypatch.setattr(retriever_module, "get_qdrant_client", lambda *a, **kw: mem_qdrant)

    project_root = Path(__file__).resolve().parent.parent.parent.parent
    sample_kb_dir = project_root / "docs" / "sample_kb"
    retriever = HybridRetriever(
        sample_kb_dir=sample_kb_dir,
        sync_to_qdrant=True,
        include_uploaded_data=False,
        sync_catalog=True,
    )
    monkeypatch.setattr(retriever_module, "_global_hybrid_retriever", retriever)
    monkeypatch.setattr(retrieve_node_module, "get_hybrid_retriever", lambda **kwargs: retriever)
    return retriever


def test_kb_catalog_h3_visibility_zero_h1_duplication_and_token_budget() -> None:
    """Verifies H1/H2/H3 extraction, zero H1 duplication, acronym preservation, and <=380 token cap."""
    # Concise acronyms must remain while redundant long English translations are stripped
    assert _clean_label("IT 运维与资产借用指南 (Enterprise IT Operations & Asset SLA)") == "IT 运维与资产借用指南"
    assert _clean_label("3. 零信任网络访问 (ZTNA)、VPN 与账号安全合规") == "3. 零信任网络访问 (ZTNA)、VPN 与账号安全合规"
    assert _clean_label("4. 职级体系与双通道晋升 (P/M Dual Ladder)") == "4. 职级体系与双通道晋升 (P/M)"
    assert _clean_label("2. 大模型 (LLM) 与 AI 数字员工合规使用防线") == "2. 大模型 (LLM) 与 AI 数字员工合规使用防线"
    assert _clean_label("1. IT 故障分级与服务响应 SLA 矩阵") == "1. IT 故障分级与服务响应 SLA 矩阵"

    project_root = Path(__file__).resolve().parent.parent.parent.parent
    sample_kb_dir = project_root / "docs" / "sample_kb"
    empty_uploads = project_root / "backend" / "tests" / "__nonexistent_uploads_dir__"
    refresh_kb_catalog(sample_kb_dir=sample_kb_dir, uploaded_data_dir=empty_uploads)

    entries = get_kb_catalog_manager().get_entries(lazy_load=False)
    it_entries = [e for e in entries if e.filename == "03_IT_运维与资产借用指南.md"]
    assert len(it_entries) == 1
    it_entry = it_entries[0]

    # H1 title must never duplicate into headings
    assert it_entry.title not in it_entry.headings
    assert all(not h.startswith(it_entry.title) for h in it_entry.headings)
    # H3 section 2.1 must be extracted
    assert any("2.1 新员工入职设备标准配置矩阵" in h for h in it_entry.headings)

    prompt = get_kb_catalog_prompt(max_tokens=380)
    assert estimate_token_count(prompt) <= 380
    assert "新员工入职设备标准配置矩阵" in prompt


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    [
        "我想知道我入职公司的各个角色，会给我分配什么设备",
        "新来的同事一般会发什么办公硬件",
        "刚加入团队不同岗位能领哪些电脑",
        "新人报到后按岗位给配什么电脑和显示器",
        "入职以后研发和设计岗位标准配置有哪些东西",
        "请问一下不同角色刚来公司都会配发什么硬件设备",
    ],
)
async def test_colloquial_onboarding_equipment_recall_top3(
    query: str,
    isolated_sample_kb_retriever: HybridRetriever,
) -> None:
    """Reproducer + >=4 de-keyworded variants route to retrieve, align IT, and recall section 2.1 in Top-3."""
    route_res = await router_node({"messages": [HumanMessage(content=query)]})
    assert route_res["intent"] == "retrieve", f"Expected retrieve for '{query}', got {route_res}"
    assert route_res["metadata"].get("tool_hint") != "query_inventory"

    rewriter = QueryRewriter()
    rw = rewriter.rewrite(query)
    assert rw.primary_domain == "IT", f"Expected primary_domain='IT' for '{query}', got {rw.domains}"
    assert "IT" in rw.domains
    # Premise + main request must not split into an isolated HR bait sub-query like "我想知道我入职公司的各个角色"
    assert not any(sq.endswith("的各个角色") for sq in rw.sub_queries), f"Unexpected split bait in {rw.sub_queries}"

    hyde_res = HyDEGenerator().generate(
        rw.standalone_query,
        primary_domain=rw.primary_domain,
        domains=rw.domains,
        sub_queries=rw.sub_queries,
    )
    assert hyde_res.domain == "IT"
    assert "标准配置" in hyde_res.hyde_document

    docs = isolated_sample_kb_retriever.retrieve(
        query=rw.standalone_query,
        top_k=3,
        sub_queries=rw.sub_queries,
        primary_domain=rw.primary_domain,
        domains=rw.domains,
        domain_weights=rw.domain_weights,
        hyde_document=hyde_res.hyde_document,
    )
    assert len(docs) >= 1
    top3_files = [str(d.metadata.get("filename", "")) for d in docs[:3]]
    top3_headers = [str(d.metadata.get("section_header", "")) for d in docs[:3]]
    assert "03_IT_运维与资产借用指南.md" in top3_files, f"Missed 03_IT in Top-3 for '{query}': {top3_files}"
    assert any("2.1 新员工入职设备标准配置矩阵" in h for h in top3_headers), (
        f"Missed section 2.1 in Top-3 for '{query}': {top3_headers}"
    )


@pytest.mark.asyncio
async def test_router_tier2_safety_guard_blocks_inventory_misrouting_on_policy_inquiry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies 0ms Tier 1B shortcut for known policy inquiries and Tier 2 safety guard for unseen-catalog queries."""
    fake_llm = _FakeRouterLLM(
        '{"intent":"tool","secondary_intent":null,"tool_hint":"query_inventory","confidence":0.91,"reason":"equipment"}'
    )
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", True)
    monkeypatch.setattr(router_node_module, "get_router_llm", lambda timeout_sec=5.0: fake_llm)

    # Known domain policy inquiry routes via 0ms deterministic guard without invoking Tier 2 LLM
    fast_res = await router_node({"messages": [HumanMessage(content="刚加入团队不同岗位能领哪些电脑")]})
    assert fast_res["intent"] == "retrieve"
    assert fast_res["metadata"].get("routing_method") == "deterministic_guard"
    assert fast_res["metadata"].get("tool_hint") is None
    assert fake_llm.http_async_client.closed is False

    # Unseen-catalog policy inquiry hits Tier 2 LLM; safety guard forces retrieve and closes ephemeral client
    res = await router_node({"messages": [HumanMessage(content="刚加入这个项目组能领哪些实验仪器？")]})
    assert res["intent"] == "retrieve"
    assert res["metadata"].get("routing_reason") == "safety_guard_policy_over_tool"
    assert res["metadata"].get("tool_hint") is None
    assert fake_llm.http_async_client.closed is True


def test_anti_regression_procurement_hr_and_it_borrowing(
    isolated_sample_kb_retriever: HybridRetriever,
) -> None:
    """Ensures IT equipment improvements do not hijack PROCUREMENT, HR promotion, or IT borrowing precision."""
    rewriter = QueryRewriter()
    hyde_gen = HyDEGenerator()

    # 1. PROCUREMENT anti-regression
    q_proc = "采购一批办公设备超过5万需要谁审批"
    rw_proc = rewriter.rewrite(q_proc)
    assert rw_proc.primary_domain == "PROCUREMENT"
    docs_proc = isolated_sample_kb_retriever.retrieve(
        query=rw_proc.standalone_query,
        top_k=3,
        sub_queries=rw_proc.sub_queries,
        primary_domain=rw_proc.primary_domain,
        domains=rw_proc.domains,
        domain_weights=rw_proc.domain_weights,
        hyde_document=hyde_gen.generate(rw_proc.standalone_query, primary_domain=rw_proc.primary_domain).hyde_document,
    )
    assert any("02_PROCUREMENT" in str(d.metadata.get("filename", "")) for d in docs_proc[:3])

    # 2. HR promotion anti-regression
    q_hr = "公司的职级体系和P/M双通道晋升机制是什么"
    rw_hr = rewriter.rewrite(q_hr)
    assert rw_hr.primary_domain == "HR"
    docs_hr = isolated_sample_kb_retriever.retrieve(
        query=rw_hr.standalone_query,
        top_k=3,
        sub_queries=rw_hr.sub_queries,
        primary_domain=rw_hr.primary_domain,
        domains=rw_hr.domains,
        domain_weights=rw_hr.domain_weights,
        hyde_document=hyde_gen.generate(rw_hr.standalone_query, primary_domain=rw_hr.primary_domain).hyde_document,
    )
    assert any("01_HR" in str(d.metadata.get("filename", "")) for d in docs_hr[:3])
    assert any("职级体系" in str(d.metadata.get("section_header", "")) for d in docs_hr[:3])

    # 3. IT borrowing anti-regression (no FINANCE contamination)
    q_borrow = "出差借备用机最长几天"
    rw_borrow = rewriter.rewrite(q_borrow)
    assert rw_borrow.domains == ["IT"]
    assert "FINANCE" not in rw_borrow.domains
    hyde_borrow = hyde_gen.generate(rw_borrow.standalone_query, primary_domain=rw_borrow.primary_domain)
    assert "借用" in hyde_borrow.hyde_document
    docs_borrow = isolated_sample_kb_retriever.retrieve(
        query=rw_borrow.standalone_query,
        top_k=3,
        sub_queries=rw_borrow.sub_queries,
        primary_domain=rw_borrow.primary_domain,
        domains=rw_borrow.domains,
        domain_weights=rw_borrow.domain_weights,
        hyde_document=hyde_borrow.hyde_document,
    )
    assert any("03_IT" in str(d.metadata.get("filename", "")) for d in docs_borrow[:3])
    assert any("2.2 临时设备借用" in str(d.metadata.get("section_header", "")) for d in docs_borrow[:3])
    assert not any("04_FINANCE" in str(d.metadata.get("filename", "")) for d in docs_borrow)


def test_bm25_and_reranker_heading_metadata_and_tokenize_compatibility() -> None:
    """Preserves tokenize_text() exact contract while verifying heading/bigram matching in BM25 & Reranker."""
    tokens = tokenize_text("采购60000元设备需要CFO审批")
    assert tokens == ["采", "购", "60000", "元", "设", "备", "需", "要", "cfo", "审", "批"]

    docs = [
        Document(
            page_content="员工自入职之日起享受带薪年休假，司龄满一年按比例折算。",
            metadata={"filename": "hr.md", "section_header": "2.1 带薪年休假计提矩阵"},
        ),
        Document(
            page_content="差旅住宿费按一类城市 550 元/晚、二类城市 400 元/晚标准据实报销。",
            metadata={"filename": "finance.md", "section_header": "1. 差旅住宿报销标准"},
        ),
        Document(
            page_content="| 岗位类别 | 电脑 | 外接显示器 |\n| 研发工程师 | MacBook Pro | Dell 4K |",
            metadata={
                "filename": "it.md",
                "title": "IT 运维与资产借用指南",
                "section_path": "2. 办公硬件设备 > 2.1 新员工入职设备标准配置矩阵",
                "section_header": "2.1 新员工入职设备标准配置矩阵",
            },
        ),
    ]
    bm25 = BM25Retriever(docs)
    hits = bm25.search("我入职会分配什么设备", top_k=2)
    assert len(hits) >= 1
    assert hits[0].metadata["filename"] == "it.md"

    reranked = Reranker().rerank("我入职会分配什么设备", docs, top_k=2)
    assert reranked[0].metadata["filename"] == "it.md"

"""Isolated Tests for Parent-Child Splitting, Table-Header Retention, Child Reranking + Parent Hydration,

Qdrant chunking_version Auto-Rebuild, Disk<->BM25<->Qdrant Parity, and Grounding/Citations (Issue-0070 CP-5).
"""

import importlib
from pathlib import Path
from typing import Any, Dict, List

import docx
import pytest
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, HumanMessage
from qdrant_client import QdrantClient
from qdrant_client.http.models import PointStruct

import backend.rag.retriever as retriever_module
import backend.rag.vector_store as vector_store_module
from backend.api.v1.chat_ws import build_traceable_sources
from backend.core.config import settings
from backend.graph.nodes.generate_node import generate_node
from backend.rag.embeddings import BaseEmbeddingEngine, reset_embedding_engine
from backend.rag.retriever import HybridRetriever, Reranker, coalesce_parent_chunks
from backend.rag.splitter import (
    CHUNKING_VERSION,
    DEFAULT_CHILD_CHUNK_TOKENS,
    DEFAULT_PARENT_CHUNK_TOKENS,
    count_tokens,
    split_documents,
)
from backend.rag.vector_store import (
    delete_documents_by_filename,
    ensure_collection_aligned,
    get_qdrant_info,
    init_qdrant_collection,
    upsert_documents,
)

generate_node_module = importlib.import_module("backend.graph.nodes.generate_node")


class _FastStubEngine(BaseEmbeddingEngine):
    """Deterministic 16-dim embedding engine for isolated Qdrant mechanics tests."""

    def __init__(self, dim: int = 16) -> None:
        self._dim = dim

    @property
    def provider_name(self) -> str:
        return "local_semantic"

    @property
    def model_name(self) -> str:
        return f"stub-pc-{self._dim}"

    @property
    def default_dimension(self) -> int:
        return self._dim

    def embed_text(self, text: str, dim: int | None = None) -> List[float]:
        target = dim or self._dim
        base = [0.0] * target
        for idx, ch in enumerate(text or "x"):
            base[idx % target] += ((ord(ch) % 19) + 1) / 20.0
        norm = sum(v * v for v in base) ** 0.5 or 1.0
        return [v / norm for v in base]

    def embed_batch(self, texts: List[str], dim: int | None = None) -> List[List[float]]:
        return [self.embed_text(t, dim=dim) for t in texts]


def _install_stub_vector_env(monkeypatch: pytest.MonkeyPatch, mem_client: QdrantClient, dim: int = 16) -> _FastStubEngine:
    eng = _FastStubEngine(dim=dim)
    monkeypatch.setattr(vector_store_module, "get_qdrant_client", lambda *a, **kw: mem_client)
    monkeypatch.setattr(retriever_module, "get_qdrant_client", lambda *a, **kw: mem_client)
    monkeypatch.setattr(vector_store_module, "get_embedding_engine", lambda: eng)
    monkeypatch.setattr(vector_store_module, "get_active_embedding_dimension", lambda: dim)
    monkeypatch.setattr(vector_store_module, "get_embeddings_batch", lambda texts, dim=None: eng.embed_batch(texts, dim))
    monkeypatch.setattr(vector_store_module, "get_embedding", lambda text, dim=None: eng.embed_text(text, dim))
    return eng


def test_parent_child_token_budgets_and_metadata_contract() -> None:
    """Validates ~256-token Child / ~1024-token Parent splitting and metadata linkage."""
    sections = []
    for s_idx in range(1, 5):
        para = (
            f"第{s_idx}章规定：所有员工在申请跨部门协作资源与采购权限时，"
            "应当提前三个工作日在企业协同平台提交书面工单，并附部门负责人审批记录。"
        ) * 18
        sections.append(f"## {s_idx}. 章节条款 {s_idx}\n{para}")

    doc = Document(
        page_content="# 企业合规总则\n\n" + "\n\n".join(sections),
        metadata={"filename": "compliance_master.md", "category": "SECURITY"},
    )
    children = split_documents([doc])
    parent_ids = {c.metadata["parent_id"] for c in children}

    assert len(parent_ids) >= 2
    assert len(children) >= len(parent_ids) * 2
    for c in children:
        assert c.metadata["chunking_version"] == CHUNKING_VERSION
        assert c.metadata["parent_token_count"] <= DEFAULT_PARENT_CHUNK_TOKENS + 64
        assert c.metadata["child_token_count"] <= DEFAULT_CHILD_CHUNK_TOKENS + 32
        assert c.metadata["token_count"] == c.metadata["child_token_count"]
        assert c.metadata["char_count"] == len(c.page_content)
        assert c.metadata["parent_id"].startswith("compliance_master.md::parent_")
        assert c.metadata["parent_content"]
        assert count_tokens(c.metadata["parent_content"]) == c.metadata["parent_token_count"]
        assert c.metadata["chunk_id"].startswith("compliance_master.md#chunk_")
        assert "section_path" in c.metadata


def test_oversized_markdown_and_html_tables_repeat_headers() -> None:
    """Large >30-row Markdown & HTML tables split cleanly at row boundaries repeating headers."""
    md_header = "| 资产编号 | 部门 | 设备型号 | 审批阈值 |\n| :--- | :--- | :--- | :--- |"
    md_rows = [
        f"| AST-{i:03d} | 研发部 | ThinkPad-X1-Gen{i % 5} | 单价 {12000 + i * 100} 元需总监审批 |"
        for i in range(1, 75)
    ]
    md_doc = Document(
        page_content="# IT 资产台账\n\n## 标准设备清单\n" + md_header + "\n" + "\n".join(md_rows),
        metadata={"filename": "assets_matrix.md", "category": "IT"},
    )
    md_children = split_documents([md_doc])
    assert len({c.metadata["parent_id"] for c in md_children}) >= 2
    assert len(md_children) >= 6
    for ch in md_children:
        assert "| 资产编号 | 部门 | 设备型号 | 审批阈值 |" in ch.page_content
        assert "| :--- | :--- | :--- | :--- |" in ch.page_content
        for line in ch.page_content.splitlines():
            if line.strip().startswith("| AST-"):
                assert line.strip().endswith("|")

    html_trs = "\n".join(
        f"<tr><td>FIN-{i:03d}</td><td>差旅住宿标准说明城市等级 {i}</td><td>{400 + i} 元</td></tr>"
        for i in range(1, 60)
    )
    html_doc = Document(
        page_content=(
            "# 财务报销附表\n\n"
            "<table><thead><tr><th>编号</th><th>项目说明</th><th>上限</th></tr></thead>"
            f"<tbody>{html_trs}</tbody></table>"
        ),
        metadata={"filename": "finance_html.md", "category": "FINANCE"},
    )
    html_children = split_documents([html_doc])
    assert len(html_children) >= 4
    for ch in html_children:
        assert "<thead><tr><th>编号</th><th>项目说明</th><th>上限</th></tr></thead>" in ch.page_content
        assert "</table>" in ch.page_content


def test_coalesce_parent_chunks_and_retriever_hydration(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Sibling Children collapse to 1 Parent retaining max(rerank_score), winning chunk_id, and parent_content."""
    parent_text = (
        "# 差旅住宿报销规范\n\n"
        "一类城市住宿费上限为 550 元/晚。\n"
        "二类城市住宿费上限为 420 元/晚。\n"
        "三类城市住宿费上限为 320 元/晚。"
    )
    child_a = Document(
        page_content="一类城市住宿费上限为 550 元/晚。",
        metadata={
            "parent_id": "fin.md::parent_0_abcd1234",
            "parent_content": parent_text,
            "source_file": "fin.md",
            "section_path": "差旅住宿报销规范",
            "chunk_id": "fin.md#chunk_0_aaaa1111",
            "point_id": "pt-child-0",
            "rerank_score": 0.61,
            "score": 0.55,
            "category": "FINANCE",
        },
    )
    child_b = Document(
        page_content="三类城市住宿费上限为 320 元/晚。",
        metadata={
            "parent_id": "fin.md::parent_0_abcd1234",
            "parent_content": parent_text,
            "source_file": "fin.md",
            "section_path": "差旅住宿报销规范 > 三类城市",
            "chunk_id": "fin.md#chunk_2_bbbb2222",
            "point_id": "pt-child-2",
            "rerank_score": 0.93,
            "score": 0.72,
            "category": "FINANCE",
        },
    )
    other_parent = Document(
        page_content="加班打车报销标准：20:30 后打车上限 150 元。",
        metadata={
            "parent_id": "fin.md::parent_1_efgh5678",
            "parent_content": "## 夜间打车\n加班打车报销标准：20:30 后打车上限 150 元。",
            "source_file": "fin.md",
            "section_path": "夜间打车",
            "chunk_id": "fin.md#chunk_5_cccc3333",
            "point_id": "pt-child-5",
            "rerank_score": 0.74,
            "score": 0.60,
            "category": "FINANCE",
        },
    )

    coalesced = coalesce_parent_chunks([child_a, child_b, other_parent], top_k=3)
    assert len(coalesced) == 2
    assert coalesced[0].page_content == parent_text
    assert coalesced[0].metadata["rerank_score"] == pytest.approx(0.93)
    assert coalesced[0].metadata["chunk_id"] == "fin.md#chunk_2_bbbb2222"
    assert coalesced[0].metadata["section_path"] == "差旅住宿报销规范 > 三类城市"
    assert coalesced[0].metadata["matched_child_content"] == "三类城市住宿费上限为 320 元/晚。"
    assert coalesced[1].metadata["chunk_id"] == "fin.md#chunk_5_cccc3333"

    # End-to-end HybridRetriever.retrieve() uses lexical_fallback reranker deterministically
    kb_dir = tmp_path / "kb"
    kb_dir.mkdir(parents=True)
    (kb_dir / "04_FINANCE_TRAVEL.md").write_text(
        "# 差旅政策\n\n"
        + ("一类城市住宿上限 550 元/晚，必须开具公司抬头增值税发票。" * 15)
        + "\n\n"
        + ("超期超过 30 天未提交报销需财务总监和分管 VP 特批。" * 15),
        encoding="utf-8",
    )
    mem_client = QdrantClient(":memory:")
    _install_stub_vector_env(monkeypatch, mem_client, dim=16)
    monkeypatch.setattr(Reranker, "_resolve_options", lambda self: {
        "provider": "lexical_fallback",
        "model_name": "lexical-overlap-fallback",
        "api_base": None,
        "api_key": None,
        "max_chunks_per_doc": 4,
        "overlap_tokens": 80,
        "local_device": "cpu",
        "local_fp16": False,
        "timeout": 5.0,
    })

    retriever = HybridRetriever(
        sample_kb_dir=kb_dir,
        sync_to_qdrant=True,
        include_uploaded_data=False,
        sync_catalog=False,
    )
    hits = retriever.retrieve("一类城市住宿上限 550 元", top_k=2, min_score=0.05)
    assert len(hits) >= 1
    assert "550 元" in hits[0].page_content
    assert "matched_child_content" in hits[0].metadata


def test_chunking_version_rebuild_overwrite_cleanup_and_disk_bm25_sync(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verifies stale 500-char rebuild, overwrite cleanup, and cross-process upload/delete parity."""
    kb_dir = tmp_path / "kb"
    data_dir = tmp_path / "uploaded"
    kb_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)
    (kb_dir / "01_HR_BASE.md").write_text(
        "# 员工休假制度\n\n工作满一年享有 5 天带薪年假。",
        encoding="utf-8",
    )

    mem_client = QdrantClient(":memory:")
    eng = _install_stub_vector_env(monkeypatch, mem_client, dim=16)
    try:
        # 1. Seed stale 500-char Qdrant point (same embedding_fingerprint, missing chunking_version)
        init_qdrant_collection(collection_name=settings.QDRANT_COLLECTION, vector_size=16, client=mem_client)
        mem_client.upsert(
            collection_name=settings.QDRANT_COLLECTION,
            points=[
                PointStruct(
                    id="00000000-0000-0000-0000-000000000099",
                    vector=eng.embed_text("legacy 500 char"),
                    payload={
                        "page_content": "legacy 500 char chunk",
                        "embedding_fingerprint": eng.fingerprint,
                        "source_file": "01_HR_BASE.md",
                    },
                )
            ],
        )

        # Ad-hoc alignment WITHOUT expected_chunking_version keeps legacy collection intact
        keep_info = ensure_collection_aligned(collection_name=settings.QDRANT_COLLECTION, client=mem_client)
        assert keep_info["rebuilt"] is False

        # HybridRetriever passes expected_chunking_version=CHUNKING_VERSION -> auto-rebuilds cleanly
        retriever = HybridRetriever(
            sample_kb_dir=kb_dir,
            uploaded_data_dir=data_dir,
            sync_to_qdrant=True,
            include_uploaded_data=True,
            sync_catalog=False,
        )
        q_info = get_qdrant_info(client=mem_client)
        assert q_info["chunking_version"] == CHUNKING_VERSION
        assert q_info["points_count"] == len(retriever.sample_docs)

        # 2. Simulate cross-process Celery upload of a new .docx file + upsert to Qdrant
        docx_path = data_dir / "new_security_memo.docx"
        d = docx.Document()
        d.add_heading("Zero Trust Policy", level=1)
        d.add_paragraph("Hardware security token YubiKey-5 is mandatory for production SSH.")
        d.save(str(docx_path))

        from backend.rag.loader import load_uploaded_data_documents

        up_raw = load_uploaded_data_documents(data_dir)
        up_chunks = split_documents(up_raw)
        upsert_documents(up_chunks, collection_name=settings.QDRANT_COLLECTION, client=mem_client)

        monkeypatch.setattr(Reranker, "_resolve_options", lambda self: {
            "provider": "lexical_fallback",
            "model_name": "lexical-overlap-fallback",
            "api_base": None,
            "api_key": None,
            "max_chunks_per_doc": 4,
            "overlap_tokens": 80,
            "local_device": "cpu",
            "local_fp16": False,
            "timeout": 5.0,
        })
        hits = retriever.retrieve("YubiKey-5 production SSH", top_k=3, min_score=0.05)
        assert any(h.metadata.get("source_file") == "new_security_memo.docx" for h in hits)

        # 3. Overwriting/deleting filename removes old Qdrant points cleanly without ghost chunks
        deleted_pts = delete_documents_by_filename(
            "new_security_memo.docx",
            collection_name=settings.QDRANT_COLLECTION,
            client=mem_client,
        )
        assert deleted_pts >= 1
        docx_path.unlink()
        retriever.sync_uploaded_data_if_changed()
        assert mem_client.count(collection_name=settings.QDRANT_COLLECTION).count == len(retriever.sample_docs)
    finally:
        reset_embedding_engine()


@pytest.mark.asyncio
async def test_parent_hydrated_generate_node_refusal_and_traceable_citations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies hard refusal, confident Parent-hydrated grounding, and {source_file}::{section_path}::{chunk_id} citations."""
    llm_calls = 0

    class _FakeLLM:
        async def ainvoke(self, messages: Any) -> AIMessage:
            nonlocal llm_calls
            llm_calls += 1
            return AIMessage(content="[RAG Answer]: 依据《02_PROCUREMENT.md》，超 50000 元需 CFO 与 VP 联合审批。")

    monkeypatch.setattr(generate_node_module, "get_chat_llm", lambda: _FakeLLM())

    # 1. Low-confidence Parent-hydrated chunk triggers hard refusal without calling LLM
    low_ctx = [
        {
            "content": "# 员工考勤制度\n\n" + ("无关考勤细节描述 " * 40),
            "metadata": {
                "source_file": "01_HR.md",
                "section_path": "考勤总则",
                "chunk_id": "01_HR.md#chunk_0_11112222",
                "parent_id": "01_HR.md::parent_0_aaaa",
                "matched_child_content": "无关考勤细节描述",
                "rerank_score": 0.05,
                "bm25_score": 3.5,
            },
        }
    ]
    refused = await generate_node(
        {
            "messages": [HumanMessage(content="外星飞船维修怎么报销？")],
            "user_id": "u1",
            "session_id": "s1",
            "intent": "retrieve",
            "context": low_ctx,
            "metadata": {},
        }
    )
    assert llm_calls == 0
    assert "[RAG Answer]" not in refused["messages"][0].content
    assert "【依据制度】" not in refused["messages"][0].content
    assert "暂未在知识库中检索到" in refused["messages"][0].content
    assert refused["metadata"]["answer_kind"] == "refusal"

    # 2. High-confidence Parent-hydrated chunk grounds LLM and builds traceable Child-snippet citations
    parent_body = "# 采购审批 SOP\n\n## 权限矩阵\n50000 元以上重大采购必须由 CFO 与分管 VP 联合会签审批。"
    child_hit = "50000 元以上重大采购必须由 CFO 与分管 VP 联合会签审批。"
    high_ctx: List[Dict[str, Any]] = [
        {
            "content": parent_body,
            "metadata": {
                "source_file": "02_PROCUREMENT.md",
                "section_path": "采购审批 SOP > 权限矩阵",
                "chunk_id": "02_PROCUREMENT.md#chunk_3_deadbeef",
                "point_id": "uuid-pt-3",
                "parent_id": "02_PROCUREMENT.md::parent_0_beef",
                "matched_child_content": child_hit,
                "category": "PROCUREMENT",
                "score": 0.78,
                "rerank_score": 0.91,
            },
        }
    ]
    grounded = await generate_node(
        {
            "messages": [HumanMessage(content="超过50000元采购谁审批？")],
            "user_id": "u1",
            "session_id": "s1",
            "intent": "retrieve",
            "context": high_ctx,
            "metadata": {},
        }
    )
    assert llm_calls == 1
    assert "[RAG Answer]" not in grounded["messages"][0].content
    assert "CFO" in grounded["messages"][0].content
    assert grounded["metadata"]["answer_kind"] == "rag"

    sources = build_traceable_sources(high_ctx, limit=5)
    assert len(sources) == 1
    src = sources[0]
    assert src["doc_id"] == "02_PROCUREMENT.md::采购审批 SOP > 权限矩阵::02_PROCUREMENT.md#chunk_3_deadbeef"
    assert src["snippet"] == child_hit[:180]
    assert src["rerank_score"] == pytest.approx(0.91)


def test_hybrid_retriever_new_instance_without_init_safety(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guards HybridRetriever.__new__(HybridRetriever) instances constructed without __init__."""
    captured_top_k: List[int] = []

    class _DummyReranker:
        def rerank(self, query: str, docs: List[Document], top_k: int = 5, **kwargs: Any) -> List[Document]:
            captured_top_k.append(top_k)
            return docs[:top_k]

    flat_docs = [
        Document(page_content=f"标准制度条款 {i}", metadata={"filename": f"doc_{i}.md", "category": "IT"})
        for i in range(4)
    ]
    monkeypatch.setattr(retriever_module, "search_similar_documents", lambda **kwargs: flat_docs)
    monkeypatch.setattr(retriever_module, "Reranker", _DummyReranker)

    bare = HybridRetriever.__new__(HybridRetriever)
    bare.bm25_retriever = type("DummyBM25", (), {"search": lambda self, **kwargs: []})()
    bare.sample_docs = flat_docs

    assert bare.sync_uploaded_data_if_changed() is False
    res = bare.retrieve("标准制度", top_k=3)
    assert len(res) == 3
    assert captured_top_k[-1] == 3

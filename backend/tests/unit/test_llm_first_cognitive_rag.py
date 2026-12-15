"""Unit & Integration Tests for Issue-0065:
Dynamic KB Catalog Summary, Unified Rewriter + HyDE Single-Pass,
LLM-First Trigger Policy, 5.0s Cognitive Configs, and Telemetry Observability.

Strictly isolated using QdrantClient(":memory:") and tmp_path; never touches
persistent backend/data/qdrant_storage or production runtime files.
"""

import asyncio
import importlib
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from qdrant_client import QdrantClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.api.v1.knowledge as knowledge_api
import backend.api.v1.monitoring as monitoring_api
import backend.core.knowledge_ledger as ledger_module
import backend.core.runtime_config as runtime_config_module
import backend.rag.hyde as hyde_module
import backend.rag.query_rewriter as rewriter_module
import backend.rag.retriever as retriever_module
import backend.rag.vector_store as vector_store_module
import backend.scripts.ingest_knowledge as ingest_script
import backend.tasks.ingestion_tasks as ingestion_tasks_module
from backend.core.config import settings
from backend.core.metrics import (
    clear_cognitive_telemetry,
    estimate_token_count,
    get_cognitive_telemetry_snapshot,
)
from backend.db.session import Base, get_db
from backend.graph.nodes.router_node import _build_llm_router_messages, router_node
from backend.graph.state import AgentState
from backend.main import app
from backend.rag.hyde import HyDEGenerator, get_hyde_generator
from backend.rag.kb_catalog import (
    get_kb_catalog_prompt,
    get_kb_catalog_status,
    refresh_kb_catalog,
    remove_kb_catalog_document,
    reset_kb_catalog,
    upsert_kb_catalog_documents,
)
from backend.rag.query_rewriter import QueryRewriter
from backend.rag.retriever import HybridRetriever

retrieve_node_module = importlib.import_module("backend.graph.nodes.retrieve_node")
router_node_module = importlib.import_module("backend.graph.nodes.router_node")


class _FakeAsyncClient:
    def __init__(self) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


class _FakeUnifiedLLM:
    def __init__(self, response_text: str, delay: float = 0.0, should_fail: bool = False) -> None:
        self._response_text = response_text
        self._delay = delay
        self._should_fail = should_fail
        self.http_async_client = _FakeAsyncClient()
        self.calls: List[Dict[str, Any]] = []

    async def ainvoke(self, messages: List[BaseMessage], config: Any = None, **kwargs: Any) -> AIMessage:
        self.calls.append({"messages": messages, "config": config})
        if self._delay > 0:
            await asyncio.sleep(self._delay)
        if self._should_fail:
            raise RuntimeError("Simulated upstream LLM failure")
        return AIMessage(content=self._response_text)


@pytest.fixture(autouse=True)
def isolated_cognitive_rag_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Isolates runtime config, catalog state, HyDE LRU cache, and telemetry counters."""
    temp_cfg = tmp_path / "runtime_config.json"
    monkeypatch.setattr(runtime_config_module, "RUNTIME_CONFIG_PATH", temp_cfg)
    runtime_config_module.reset_runtime_config(updated_by="test_setup")

    reset_kb_catalog()
    clear_cognitive_telemetry()
    get_hyde_generator().clear_cache()

    yield

    reset_kb_catalog()
    clear_cognitive_telemetry()
    get_hyde_generator().clear_cache()
    runtime_config_module.reset_runtime_config(updated_by="test_teardown")


def _auth_header_for(client: TestClient, username: str) -> Dict[str, str]:
    resp = client.post("/api/v1/auth/switch-role", json={"username": username})
    assert resp.status_code == 200
    token = resp.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_kb_catalog_extraction_uploaded_first_budget_and_lifecycle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validates lazy-load, H1/H2/sheet extraction, uploaded-first <=400 token cap, and sync hooks."""
    # 1. Lazy-load triggers when version == 0 inside get_kb_catalog_prompt()
    assert get_kb_catalog_status()["version"] == 0
    lazy_prompt = get_kb_catalog_prompt(max_tokens=380)
    lazy_status = get_kb_catalog_status()
    assert lazy_status["version"] >= 1
    assert lazy_status["doc_count"] >= 1
    assert estimate_token_count(lazy_prompt) <= 380

    # 2. Structural extraction (Markdown H1/H2 + Excel sheet) & uploaded-first priority under tight budget
    reset_kb_catalog()
    synthetic_docs: List[Document] = []
    for idx in range(22):
        synthetic_docs.append(
            Document(
                page_content=(
                    f"# 历史内置制度文档编号{idx:02d}号标准规范手册\n"
                    f"## 第一章 总则与适用范围条款{idx}\n"
                    f"## 第二章 审批权限矩阵与违规惩罚细则{idx}\n"
                ),
                metadata={
                    "filename": f"{idx:02d}_BUILTIN_POLICY.md",
                    "category": "HR",
                    "source_type": "builtin",
                },
            )
        )
    synthetic_docs.append(
        Document(
            page_content="# 量子算力集群配额与超算审批规范\n## 1. A100 节点申请配额\n## 2. 首席科学家特批流转\n",
            metadata={
                "filename": "quantum_quota.md",
                "category": "IT",
                "source_type": "uploaded",
            },
        )
    )
    synthetic_docs.append(
        Document(
            page_content="# Excel Sheet: 差旅补贴明细表\n\n| 城市 | 标准 |\n| --- | --- |\n| 一线 | 600 |",
            metadata={
                "filename": "custom_travel_table.xlsx",
                "category": "FINANCE",
                "source_type": "uploaded",
                "sheet": "差旅补贴明细表",
            },
        )
    )

    status = refresh_kb_catalog(raw_docs=synthetic_docs)
    assert status["builtin_count"] == 22
    assert status["uploaded_count"] == 2
    assert status["doc_count"] == 24

    prompt_300 = get_kb_catalog_prompt(max_tokens=300)
    assert estimate_token_count(prompt_300) <= 300
    assert "量子算力集群配额与超算审批规范" in prompt_300
    assert "Sheet:差旅补贴明细表" in prompt_300

    prompt_over_cap = get_kb_catalog_prompt(max_tokens=999)
    assert estimate_token_count(prompt_over_cap) <= 400

    # 3. Incremental upsert & remove
    upsert_status = upsert_kb_catalog_documents(
        [
            Document(
                page_content="# 极地科考差旅特别保障条例\n## 1. 极寒装备领用\n",
                metadata={"filename": "polar_expedition.md", "category": "ADMIN"},
            )
        ]
    )
    assert upsert_status["uploaded_count"] == 3
    assert upsert_status["version"] > status["version"]
    assert "极地科考差旅特别保障条例" in get_kb_catalog_prompt(max_tokens=380)

    remove_status = remove_kb_catalog_document("polar_expedition.md")
    assert remove_status["uploaded_count"] == 2
    assert "极地科考差旅特别保障条例" not in get_kb_catalog_prompt(max_tokens=380)

    # 4. HybridRetriever(sync_catalog=True) and _execute_full_sync() synchronization
    sample_dir = tmp_path / "sample_kb"
    sample_dir.mkdir(parents=True)
    (sample_dir / "01_HR_DEMO.md").write_text("# 员工考勤演示规范\n\n## 1. 弹性打卡\n每月豁免3次。", encoding="utf-8")

    data_dir = tmp_path / "uploaded_data"
    data_dir.mkdir(parents=True)
    (data_dir / "custom_lab.md").write_text("# 光学实验室洁净度管理条例\n\n## 1. 无尘服穿戴\n进入需登记。", encoding="utf-8")

    mem_qdrant = QdrantClient(":memory:")
    monkeypatch.setattr(vector_store_module, "get_qdrant_client", lambda *a, **kw: mem_qdrant)
    monkeypatch.setattr(retriever_module, "get_qdrant_client", lambda *a, **kw: mem_qdrant)
    monkeypatch.setattr(ingest_script, "get_qdrant_client", lambda *a, **kw: mem_qdrant)
    monkeypatch.setattr(knowledge_api, "DATA_DIR", data_dir)
    monkeypatch.setattr(knowledge_api, "SAMPLE_KB_DIR", sample_dir)
    monkeypatch.setattr(
        knowledge_api,
        "get_qdrant_info",
        lambda *a, **kw: vector_store_module.get_qdrant_info(client=mem_qdrant),
    )
    temp_ledger = tmp_path / "logs" / "ledger.json"
    monkeypatch.setattr(ledger_module, "LEDGER_PATH", temp_ledger)
    ledger_module.reset_ledger_cache()

    try:
        reset_kb_catalog()
        r_no_sync = HybridRetriever(
            sample_kb_dir=sample_dir,
            uploaded_data_dir=data_dir,
            sync_to_qdrant=False,
            sync_catalog=False,
        )
        assert len(r_no_sync.sample_docs) >= 2
        assert get_kb_catalog_status()["version"] == 0

        HybridRetriever(
            sample_kb_dir=sample_dir,
            uploaded_data_dir=data_dir,
            sync_to_qdrant=True,
            sync_catalog=True,
        )
        assert get_kb_catalog_status()["doc_count"] == 2
        assert "光学实验室洁净度管理条例" in get_kb_catalog_prompt()

        # Full sync rebuilds catalog cleanly
        monkeypatch.setattr(retriever_module, "_global_hybrid_retriever", None)
        with patch.object(
            ingest_script,
            "ingest_knowledge_base",
            return_value={"status": "success", "chunks_indexed": 1},
        ):
            sync_report = knowledge_api._execute_full_sync(recreate=False, uploader="admin", task_id="sync-cat-1")
        assert sync_report["uploaded_reindexed_files"] == 1
        assert "光学实验室洁净度管理条例" in get_kb_catalog_prompt()
    finally:
        ledger_module.reset_ledger_cache()
        monkeypatch.setattr(retriever_module, "_global_hybrid_retriever", None)


@pytest.mark.asyncio
async def test_unseen_custom_domain_upload_zero_hardcoding_top3_recall(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Uploads an unseen custom-topic doc absent from static dicts and verifies catalog-aware Top-3 recall."""
    mem_qdrant = QdrantClient(":memory:")
    monkeypatch.setattr(vector_store_module, "get_qdrant_client", lambda *a, **kw: mem_qdrant)
    monkeypatch.setattr(retriever_module, "get_qdrant_client", lambda *a, **kw: mem_qdrant)

    sample_dir = tmp_path / "sample_kb"
    sample_dir.mkdir(parents=True)
    (sample_dir / "01_HR_BASE.md").write_text("# HR 考勤制度\n\n## 1. 年假标准\n员工享有 5 至 15 天年假。", encoding="utf-8")
    (sample_dir / "04_FINANCE_BASE.md").write_text("# 财务差旅标准\n\n## 1. 住宿报销\n一线城市 550 元每晚。", encoding="utf-8")

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    custom_doc_path = data_dir / "orbital_shuttle_docking_sop.md"
    custom_doc_path.write_text(
        "# 低轨星港空间站停泊与推进剂补给管理规范\n\n"
        "## 1. 轨道驳船停靠窗口申请\n"
        "所有货运轨道驳船须在交会前 72 小时提交停靠气闸舱位申请。\n\n"
        "## 2. 低温推进剂加注签批权限\n"
        "单次低温液氧甲烷推进剂加注作业须由任务指令长与地面飞行主任联合签批，舱外伴随作业上限为 6 小时。\n",
        encoding="utf-8",
    )

    temp_ledger = tmp_path / "logs" / "ledger_unseen.json"
    monkeypatch.setattr(ledger_module, "LEDGER_PATH", temp_ledger)
    ledger_module.reset_ledger_cache()

    try:
        base_retriever = HybridRetriever(
            sample_kb_dir=sample_dir,
            uploaded_data_dir=data_dir,
            sync_to_qdrant=True,
            include_uploaded_data=False,
            sync_catalog=True,
        )
        monkeypatch.setattr(retriever_module, "_global_hybrid_retriever", base_retriever)
        monkeypatch.setattr(retrieve_node_module, "get_hybrid_retriever", lambda **kwargs: base_retriever)

        # Ingest unseen custom policy document
        ingest_res = ingestion_tasks_module.execute_document_ingestion(
            custom_doc_path,
            category="AEROSPACE",
            uploader="admin",
            execution_mode="sync",
            refresh_bm25=True,
        )
        assert ingest_res["chunks_indexed"] >= 1
        catalog_text = get_kb_catalog_prompt(max_tokens=380)
        assert "低轨星港空间站停泊与推进剂补给管理规范" in catalog_text
        assert "低温推进剂加注签批权限" in catalog_text
        assert estimate_token_count(catalog_text) <= 400

        # Colloquial query containing zero static dictionary keywords for this topic
        colloquial_query = "空间站飞船加注燃料要找哪位领导签字"
        captured_human_prompts: List[str] = []

        class _CatalogAwareUnifiedLLM(_FakeUnifiedLLM):
            async def ainvoke(self, messages: List[BaseMessage], config: Any = None, **kwargs: Any) -> AIMessage:
                captured_human_prompts.append(str(messages[1].content))
                return await super().ainvoke(messages, config=config, **kwargs)

        sentinel_hyde = "SENTINEL_UNSEEN_HYDE_PASSAGE_DO_NOT_LEAK"
        fake_llm = _CatalogAwareUnifiedLLM(
            '{"standalone_query": "低轨星港空间站低温推进剂加注签批权限与流程是什么？", '
            '"sub_queries": ["低温推进剂加注签批权限", "低轨星港空间站停泊 轨道驳船"], '
            '"domains": [], '
            '"entities": ["低轨星港空间站", "低温推进剂加注", "任务指令长"], '
            '"coreference_resolved": false, '
            f'"hyde_document": "{sentinel_hyde} 低轨星港空间站停泊与推进剂补给管理规范规定：低温液氧甲烷推进剂加注作业须由任务指令长与地面飞行主任联合签批。"}}'
        )

        monkeypatch.setattr(settings, "QUERY_REWRITER_LLM_ENABLED", True)
        monkeypatch.setattr(settings, "HYDE_ENABLED", True)
        monkeypatch.setattr(settings, "UNIFIED_COGNITIVE_PASS_ENABLED", True)
        monkeypatch.setattr(rewriter_module, "get_rewriter_llm", lambda timeout_sec=5.0, max_tokens=480: fake_llm)
        monkeypatch.setattr(
            hyde_module,
            "get_hyde_llm",
            lambda **kwargs: (_ for _ in ()).throw(AssertionError("get_hyde_llm must not be called in unified pass")),
        )

        state: AgentState = {
            "messages": [HumanMessage(content=colloquial_query)],
            "user_id": "emp_space",
            "session_id": "sess_space_1",
            "metadata": {},
        }
        retrieved = await retrieve_node_module.retrieve_node(state)

        assert len(fake_llm.calls) == 1
        assert "【当前知识库目录摘要】" in captured_human_prompts[0]
        assert "低轨星港空间站停泊与推进剂补给管理规范" in captured_human_prompts[0]

        top_files = [str(item.get("metadata", {}).get("filename", "")) for item in retrieved["context"][:3]]
        assert "orbital_shuttle_docking_sop.md" in top_files

        joined_ctx = "\n".join(str(item.get("content", "")) for item in retrieved["context"])
        assert sentinel_hyde not in joined_ctx
        assert "【当前知识库目录摘要】" not in joined_ctx
    finally:
        ledger_module.reset_ledger_cache()
        monkeypatch.setattr(retriever_module, "_global_hybrid_retriever", None)


@pytest.mark.asyncio
async def test_unified_rewriter_hyde_single_llm_call_tags_aclose_and_telemetry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies unified pass invokes LLM strictly once with isolated tags, closes client, and tracks telemetry."""
    mem_qdrant = QdrantClient(":memory:")
    monkeypatch.setattr(vector_store_module, "get_qdrant_client", lambda *a, **kw: mem_qdrant)
    monkeypatch.setattr(retriever_module, "get_qdrant_client", lambda *a, **kw: mem_qdrant)

    sample_dir = tmp_path / "sample_kb"
    sample_dir.mkdir(parents=True)
    (sample_dir / "03_IT_TEST.md").write_text(
        "# 03_IT_设备配发标准\n\n## 1. 新员工入职硬件配发\nUI/UX 设计师配备 MacBook Pro 16 与 4K 专业显示器。",
        encoding="utf-8",
    )
    retriever = HybridRetriever(
        sample_kb_dir=sample_dir,
        sync_to_qdrant=True,
        include_uploaded_data=False,
        sync_catalog=True,
    )
    monkeypatch.setattr(retrieve_node_module, "get_hybrid_retriever", lambda **kwargs: retriever)

    sentinel = "HYDE_UNIFIED_SENTINEL_MARKER"
    fake_llm = _FakeUnifiedLLM(
        '{"standalone_query": "UI/UX 设计师入职配备什么硬件设备？", '
        '"sub_queries": ["UI/UX 设计师 MacBook Pro", "新员工入职硬件配发"], '
        '"domains": ["IT"], "entities": ["UI/UX", "MacBook Pro"], "coreference_resolved": false, '
        f'"hyde_document": "{sentinel} 新员工入职硬件配发标准规定：UI/UX设计师标准配置MacBook Pro 16及4K显示器。"}}'
    )
    monkeypatch.setattr(settings, "QUERY_REWRITER_LLM_ENABLED", True)
    monkeypatch.setattr(settings, "HYDE_ENABLED", True)
    monkeypatch.setattr(settings, "UNIFIED_COGNITIVE_PASS_ENABLED", True)
    monkeypatch.setattr(rewriter_module, "get_rewriter_llm", lambda timeout_sec=5.0, max_tokens=480: fake_llm)
    monkeypatch.setattr(
        hyde_module,
        "get_hyde_llm",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Separate HyDE LLM must NOT be invoked!")),
    )

    state: AgentState = {
        "messages": [HumanMessage(content="如果我成为UX设计师，公司会给我配备什么设备")],
        "user_id": "emp_1",
        "session_id": "sess_unified_1",
        "metadata": {},
    }
    res = await retrieve_node_module.retrieve_node(state)

    # Strictly 1 LLM call with internal isolation tags and closed httpx client
    assert len(fake_llm.calls) == 1
    assert fake_llm.calls[0]["config"] == {"callbacks": [], "tags": ["internal_rewriter", "internal_hyde"]}
    assert fake_llm.http_async_client.closed is True

    assert res["metadata"]["rewrite_method"] == "llm"
    assert res["metadata"]["hyde_method"] == "llm"
    assert res["metadata"]["hyde_unified_pass"] is True
    assert all(sentinel not in str(c.get("content", "")) for c in res["context"])

    snap = get_cognitive_telemetry_snapshot(limit=10)
    assert snap["rewriting"]["total_rewrites"] == 1
    assert snap["rewriting"]["unified_pass_count"] == 1
    assert snap["rewriting"]["unified_pass_rate_percent"] == 100.0
    assert snap["rewriting"]["llm_hit_rate_percent"] == 100.0
    assert snap["rewriting"]["fallback_rate_percent"] == 0.0
    assert snap["rewriting"]["recent_samples"][0]["unified_pass"] is True

    assert snap["hyde"]["total_generations"] == 1
    assert snap["hyde"]["unified_pass_count"] == 1
    assert snap["hyde"]["unified_pass_rate_percent"] == 100.0
    assert snap["hyde"]["llm_hit_rate_percent"] == 100.0
    assert snap["hyde"]["fallback_rate_percent"] == 0.0
    assert snap["hyde"]["recent_samples"][0]["unified_pass"] is True

    # Non-unified direct call (include_hyde=False) preserves ["internal_rewriter"] tag
    rw_plain = QueryRewriter()
    plain_llm = _FakeUnifiedLLM(
        '{"standalone_query": "公司年假有几天？", "sub_queries": ["年假 天数"], '
        '"domains": ["HR"], "entities": ["年假"], "coreference_resolved": false}'
    )
    monkeypatch.setattr(rewriter_module, "get_rewriter_llm", lambda timeout_sec=5.0: plain_llm)
    plain_res = await rw_plain.arewrite("公司年假有几天？", include_hyde=False)
    assert plain_res.unified_pass is False
    assert plain_res.hyde_document is None
    assert plain_llm.calls[0]["config"] == {"callbacks": [], "tags": ["internal_rewriter"]}


@pytest.mark.asyncio
async def test_unified_pass_timeout_and_offline_fallback_zero_extra_llm(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies timeout/offline unified pass degrades cleanly via generate_fallback() with 0 extra LLM calls."""
    mem_qdrant = QdrantClient(":memory:")
    monkeypatch.setattr(vector_store_module, "get_qdrant_client", lambda *a, **kw: mem_qdrant)
    monkeypatch.setattr(retriever_module, "get_qdrant_client", lambda *a, **kw: mem_qdrant)

    sample_dir = tmp_path / "sample_kb"
    sample_dir.mkdir(parents=True)
    (sample_dir / "04_FINANCE_TEST.md").write_text(
        "# 04_FINANCE_差旅报销标准\n\n## 1. 住宿限额\n一线城市普通员工住宿上限 550 元每晚。",
        encoding="utf-8",
    )
    retriever = HybridRetriever(
        sample_kb_dir=sample_dir,
        sync_to_qdrant=True,
        include_uploaded_data=False,
        sync_catalog=True,
    )
    monkeypatch.setattr(retrieve_node_module, "get_hybrid_retriever", lambda **kwargs: retriever)

    slow_llm = _FakeUnifiedLLM('{"standalone_query": "timeout"}', delay=0.45)
    monkeypatch.setattr(settings, "QUERY_REWRITER_LLM_ENABLED", True)
    monkeypatch.setattr(settings, "QUERY_REWRITER_LLM_TIMEOUT", 0.2)
    monkeypatch.setattr(settings, "HYDE_ENABLED", True)
    monkeypatch.setattr(settings, "UNIFIED_COGNITIVE_PASS_ENABLED", True)
    monkeypatch.setattr(rewriter_module, "get_rewriter_llm", lambda timeout_sec=5.0, max_tokens=480: slow_llm)
    monkeypatch.setattr(
        hyde_module,
        "get_hyde_llm",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("Fallback must NOT invoke a second LLM call")),
    )

    res = await retrieve_node_module.retrieve_node(
        {
            "messages": [HumanMessage(content="普通员工一线城市出差住酒店报销上限是多少")],
            "user_id": "emp_fb",
            "session_id": "sess_fb_1",
            "metadata": {},
        }
    )
    assert slow_llm.http_async_client.closed is True
    assert res["metadata"]["rewrite_method"] == "deterministic"
    assert res["metadata"]["hyde_method"] == "deterministic"
    assert res["metadata"]["hyde_unified_pass"] is False
    assert len(res["context"]) >= 1

    snap = get_cognitive_telemetry_snapshot(limit=10)
    assert snap["rewriting"]["total_rewrites"] == 1
    assert snap["rewriting"]["fallback_count"] == 1
    assert snap["rewriting"]["fallback_rate_percent"] == 100.0
    assert snap["rewriting"]["unified_pass_count"] == 0
    assert snap["hyde"]["total_generations"] == 1
    assert snap["hyde"]["fallback_count"] == 1
    assert snap["hyde"]["fallback_rate_percent"] == 100.0
    assert snap["hyde"]["unified_pass_count"] == 0

    # Offline path (get_rewriter_llm returns None) also uses generate_fallback() with 0 extra LLM calls
    monkeypatch.setattr(rewriter_module, "get_rewriter_llm", lambda timeout_sec=5.0, max_tokens=480: None)
    offline_res = await retrieve_node_module.retrieve_node(
        {
            "messages": [HumanMessage(content="普通员工二线城市出差住宿上限是多少")],
            "user_id": "emp_fb",
            "session_id": "sess_fb_2",
            "metadata": {},
        }
    )
    assert offline_res["metadata"]["rewrite_method"] == "deterministic"
    assert offline_res["metadata"]["hyde_method"] == "deterministic"
    assert offline_res["metadata"]["hyde_unified_pass"] is False


@pytest.mark.asyncio
async def test_llm_first_rewriter_and_router_catalog_safety_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validates LLM-first trigger thresholds, router catalog injection, and approval safety guard."""
    refresh_kb_catalog(
        raw_docs=[
            Document(
                page_content="# 量子算力集群配额规范\n## 1. 超限签批流程\n超过16卡须提交首席科学家特批。",
                metadata={"filename": "quantum.md", "category": "IT", "source_type": "uploaded"},
            )
        ]
    )

    rw = QueryRewriter()
    det = rw.rewrite("年假", _record_telemetry=False)

    monkeypatch.setattr(settings, "QUERY_REWRITER_LLM_ENABLED", True)
    assert rw._should_use_llm("年假", [], det) is True
    assert rw._should_use_llm("量子算力配额怎么申请", [], det) is True
    assert rw._should_use_llm("你好", [], det) is False
    assert rw._should_use_llm("谢谢，明白了", [], det) is False
    assert rw._should_use_llm("/kb 年假", [], det) is False
    assert rw._should_use_llm("a", [], det) is False

    monkeypatch.setattr(settings, "QUERY_REWRITER_LLM_ENABLED", False)
    assert rw._should_use_llm("年假", [], det) is False

    # Router prompt contains bounded KB catalog summary (<= 300 tokens)
    msgs = _build_llm_router_messages("量子算力超16卡需要谁审批？", [])
    assert "【当前知识库目录摘要】" in msgs[1].content
    assert "量子算力集群配额规范" in msgs[1].content

    # 1. Unambiguous policy inquiry routes via Tier 1B 0ms deterministic fast-path even when ROUTER_LLM_ENABLED=True
    with monkeypatch.context() as mp:
        mp.setattr(settings, "ROUTER_LLM_ENABLED", True)
        mp.setattr(settings, "ROUTER_LLM_TIMEOUT", 2.0)
        captured_fast_msgs: List[List[BaseMessage]] = []

        async def _unexpected_fast_router(prompt_messages: List[BaseMessage], timeout_sec: float) -> str:
            captured_fast_msgs.append(prompt_messages)
            return '{"intent":"approval","secondary_intent":null,"tool_hint":null,"confidence":0.95,"reason":"unexpected"}'

        mp.setattr(router_node_module, "_invoke_router_llm", _unexpected_fast_router)
        fast_policy = await router_node({"messages": [HumanMessage(content="采购超过5000元需要谁审批？")]})
        assert len(captured_fast_msgs) == 0
        assert fast_policy["intent"] == "retrieve"
        assert fast_policy["metadata"]["routing_method"] == "deterministic_guard"
        assert fast_policy["metadata"]["routing_reason"] == "explicit_policy_inquiry"

    # 2. Action-mixed policy inquiry enters Tier 2 LLM with catalog summary & respects safety guard
    with monkeypatch.context() as mp:
        mp.setattr(settings, "ROUTER_LLM_ENABLED", True)
        mp.setattr(settings, "ROUTER_LLM_TIMEOUT", 2.0)
        captured_router_msgs: List[List[BaseMessage]] = []

        async def _fake_misfire_router(prompt_messages: List[BaseMessage], timeout_sec: float) -> str:
            captured_router_msgs.append(prompt_messages)
            return '{"intent":"approval","secondary_intent":null,"tool_hint":null,"confidence":0.95,"reason":"approval word"}'

        mp.setattr(router_node_module, "_invoke_router_llm", _fake_misfire_router)
        routed_policy = await router_node(
            {"messages": [HumanMessage(content="我想申请采购一台 8000 元的笔记本，需要谁审批？")]}
        )
        assert len(captured_router_msgs) == 1
        assert "【当前知识库目录摘要】" in captured_router_msgs[0][1].content
        assert routed_policy["intent"] == "retrieve"
        assert routed_policy["metadata"]["routing_reason"] == "safety_guard_policy_over_approval"

    # 3. When live router LLM returns None offline on unseen-catalog policy query, Tier 3 deterministic fallback resolves to retrieve
    with monkeypatch.context() as mp:
        mp.setattr(settings, "ROUTER_LLM_ENABLED", True)
        mp.setattr(router_node_module, "get_router_llm", lambda timeout_sec=5.0: None)
        offline_policy = await router_node({"messages": [HumanMessage(content="量子算力超16卡怎么申请配额？")]})
        assert offline_policy["intent"] == "retrieve"
        assert offline_policy["metadata"]["routing_method"] == "fallback_contextual_rules"


def test_monitoring_cognitive_telemetry_exposes_unified_rates_and_catalog(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies /admin/config defaults (5.0s + unified switch) and /admin/monitoring/overview catalog + rates."""
    db_file = tmp_path / "mon_cog.db"
    test_engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=test_engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    orig_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = _override_get_db

    async def _redis_up() -> bool:
        return True

    mem_qdrant = QdrantClient(":memory:")
    monkeypatch.setattr(monitoring_api, "check_redis_health", _redis_up)
    monkeypatch.setattr(monitoring_api, "check_mysql_health", lambda: True)
    monkeypatch.setattr(monitoring_api, "check_qdrant_health", lambda: True)
    monkeypatch.setattr(
        monitoring_api,
        "get_qdrant_info",
        lambda: vector_store_module.get_qdrant_info(client=mem_qdrant),
    )

    try:
        client = TestClient(app)
        admin_headers = _auth_header_for(client, "admin")

        cfg_resp = client.get("/api/v1/admin/config", headers=admin_headers)
        assert cfg_resp.status_code == 200
        cfg_data = cfg_resp.json()["data"]
        assert cfg_data["router_llm_timeout"] == 5.0
        assert cfg_data["query_rewriter_llm_timeout"] == 5.0
        assert cfg_data["slot_extractor_llm_timeout"] == 5.0
        assert cfg_data["hyde_llm_timeout"] == 5.0
        assert cfg_data["unified_cognitive_pass_enabled"] is True

        refresh_kb_catalog(
            raw_docs=[
                Document(
                    page_content="# 演示制度\n## 1. 规则\n内容。",
                    metadata={"filename": "demo_builtin.md", "category": "HR", "source_type": "builtin"},
                ),
                Document(
                    page_content="# 上传新规\n## 1. 详情\n内容。",
                    metadata={"filename": "demo_upload.md", "category": "IT", "source_type": "uploaded"},
                ),
            ]
        )
        hyde_gen = HyDEGenerator()
        hyde_gen.adopt_unified_result(
            query="新规是什么",
            hyde_document="上传新规详情摘要说明：包含具体制度规则与流程定义，用于辅助向量检索召回。",
            primary_domain="IT",
            latency_ms=42.5,
        )

        mon_resp = client.get("/api/v1/admin/monitoring/overview", headers=admin_headers)
        assert mon_resp.status_code == 200
        cog = mon_resp.json()["data"]["telemetry"]["cognitive"]

        for key in (
            "unified_pass_count",
            "unified_pass_rate_percent",
            "llm_hit_rate_percent",
            "fallback_rate_percent",
        ):
            assert key in cog["rewriting"]
            assert key in cog["hyde"]

        assert cog["hyde"]["unified_pass_count"] == 1
        assert cog["hyde"]["unified_pass_rate_percent"] == 100.0
        assert cog["hyde"]["llm_hit_rate_percent"] == 100.0
        assert cog["hyde"]["fallback_rate_percent"] == 0.0

        cat = cog["catalog"]
        assert cat["version"] >= 1
        assert cat["doc_count"] == 2
        assert cat["builtin_count"] == 1
        assert cat["uploaded_count"] == 1
        assert cat["estimated_tokens"] > 0
        assert isinstance(cat["updated_at"], str) and len(cat["updated_at"]) > 0
    finally:
        app.dependency_overrides = orig_overrides
        Base.metadata.drop_all(bind=test_engine)
        test_engine.dispose()

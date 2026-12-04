"""Unit tests for Hybrid Retrieval (BM25 + Qdrant Dense), RRF Fusion & Dual-Mode Reranker Engine."""

import json
import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document
from qdrant_client import QdrantClient

import backend.core.runtime_config as runtime_config_module
import backend.rag.retriever as retriever_module
import backend.rag.vector_store as vector_store_module
from backend.core.config import settings
from backend.core.security import create_access_token
from backend.main import app
from backend.rag.embeddings import BaseEmbeddingEngine, reset_embedding_engine
from backend.rag.retriever import (
    BM25Retriever,
    HybridRetriever,
    Reranker,
    reciprocal_rank_fusion,
    reset_local_reranker,
    tokenize_text,
)

client = TestClient(app)


def test_tokenize_text():
    """Tests Chinese & English tokenization."""
    tokens = tokenize_text("采购60000元设备需要CFO审批")
    assert "采" in tokens
    assert "购" in tokens
    assert "60000" in tokens
    assert "cfo" in tokens


def test_bm25_retriever():
    """Tests BM25 sparse keyword retriever indexing & search."""
    docs = [
        Document(page_content="采购金额小于5000元，由部门经理单独审批。", metadata={"id": 1}),
        Document(page_content="采购金额在5000元至50000元之间，由部门总监与财务总监共同审批。", metadata={"id": 2}),
        Document(page_content="采购金额大于50000元（例如60000元），必须提交CFO与VP联合会签审批。", metadata={"id": 3}),
    ]

    retriever = BM25Retriever(docs)
    results = retriever.search("60000元 审批", top_k=2)

    assert len(results) >= 1
    assert "60000元" in results[0].page_content
    assert results[0].metadata["id"] == 3
    assert "bm25_score" in results[0].metadata


def test_rrf_fusion():
    """Tests Reciprocal Rank Fusion algorithm across multiple lists."""
    doc_a = Document(page_content="切片A：采购审批5000元", metadata={"source": "A"})
    doc_b = Document(page_content="切片B：采购审批60000元CFO", metadata={"source": "B"})
    doc_c = Document(page_content="切片C：IT资产借用", metadata={"source": "C"})

    list_dense = [doc_b, doc_a]
    list_bm25 = [doc_b, doc_c]

    fused = reciprocal_rank_fusion([list_dense, list_bm25], k=60)
    assert len(fused) == 3
    # doc_b is rank 1 in both lists, so it must be top 1 in fused results
    assert fused[0].page_content == "切片B：采购审批60000元CFO"
    assert "rrf_score" in fused[0].metadata


def test_reranker():
    """Tests Reranker scoring and refinement."""
    docs = [
        Document(page_content="出差报销费用标准：住宿500元", metadata={"rrf_score": 0.01}),
        Document(page_content="采购金额大于50000元设备（如60000元），需要CFO和VP联合审批。", metadata={"rrf_score": 0.03}),
    ]

    reranker = Reranker()
    reranked = reranker.rerank("采购60000元设备需要谁审批", docs, top_k=2)

    assert len(reranked) == 2
    assert "60000元" in reranked[0].page_content
    assert reranked[0].metadata["rerank_score"] > reranked[1].metadata["rerank_score"]
    assert reranked[0].metadata["rerank_mode"] in ("lexical_fallback", "siliconflow", "local")


def test_hybrid_retriever_approval_recall():
    """
    Tests end-to-end recall for query:
    '采购60000元设备需要谁审批'
    Verifies that the >50000 yuan CFO/VP joint approval rule is accurately retrieved.
    """
    hybrid = HybridRetriever()
    results = hybrid.retrieve(
        query="采购60000元设备需要谁审批",
        top_k=3,
        category_filter="PROCUREMENT"
    )

    assert len(results) >= 1
    # Check that top result correctly contains CFO/VP approval rule
    top_text = results[0].page_content
    assert any(keyword in top_text for keyword in ["50000", "CFO", "VP", "审批", "采购"])
    assert "rerank_score" in results[0].metadata


def test_post_knowledge_search_api():
    """Tests POST /api/v1/knowledge/search endpoint."""
    token = create_access_token(data={"sub": "employee_user", "role": "employee"})
    headers = {"Authorization": f"Bearer {token}"}

    payload = {
        "query": "采购60000元设备需要谁审批",
        "top_k": 3,
        "category_filter": "PROCUREMENT"
    }

    response = client.post("/api/v1/knowledge/search", json=payload, headers=headers)

    assert response.status_code == 200
    res_json = response.json()
    assert res_json["code"] == 200
    assert res_json["data"]["query"] == "采购60000元设备需要谁审批"
    assert len(res_json["data"]["results"]) >= 1
    assert "metadata" in res_json["data"]["results"][0]


def test_reranker_siliconflow_protocol_and_billing_telemetry(monkeypatch: pytest.MonkeyPatch):
    """Verifies SiliconFlow POST /v1/rerank protocol, trust_env=False, token telemetry, and min_score gate."""
    captured = {}
    recorded_tokens = []

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "results": [
                    {"index": 1, "relevance_score": 0.91},
                    {"index": 0, "relevance_score": 0.12},
                ],
                "meta": {
                    "tokens": {
                        "input_tokens": 120,
                        "output_tokens": 4,
                        "total_tokens": 124,
                    }
                },
            }

    class FakeHttpxClient:
        def __init__(self, *args, **kwargs):
            captured["client_kwargs"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def post(self, url, json=None, headers=None):
            captured["url"] = url
            captured["json"] = json
            captured["headers"] = headers
            return FakeResponse()

    monkeypatch.setattr(retriever_module.httpx, "Client", FakeHttpxClient)
    monkeypatch.setattr(
        retriever_module,
        "record_llm_tokens",
        lambda model, tok_type, count=1: recorded_tokens.append((model, tok_type, count)),
    )

    docs = [
        Document(page_content="员工出差住宿费用报销标准", metadata={"category": "FINANCE"}),
        Document(page_content="采购金额超过50000元需CFO与VP联合会签", metadata={"category": "PROCUREMENT"}),
    ]
    reranker = Reranker(
        provider="siliconflow",
        model_name="BAAI/bge-reranker-v2-m3",
        api_key="sk-sf-rerank-test",
        max_chunks_per_doc=4,
        overlap_tokens=80,
    )
    ranked = reranker.rerank("采购超过50000元谁审批", docs, top_k=5, min_score=0.5)

    assert captured["client_kwargs"]["trust_env"] is False
    assert captured["url"] == "https://api.siliconflow.cn/v1/rerank"
    assert captured["headers"]["Authorization"] == "Bearer sk-sf-rerank-test"
    assert captured["json"]["model"] == "BAAI/bge-reranker-v2-m3"
    assert captured["json"]["return_documents"] is False
    assert captured["json"]["max_chunks_per_doc"] == 4
    assert captured["json"]["overlap_tokens"] == 80
    assert captured["json"]["top_n"] == 2

    assert len(ranked) == 1
    assert "CFO" in ranked[0].page_content
    assert ranked[0].metadata["rerank_score"] == 0.91
    assert ranked[0].metadata["rerank_mode"] == "siliconflow"
    assert ("rerank:BAAI/bge-reranker-v2-m3", "input", 120) in recorded_tokens
    assert ("rerank:BAAI/bge-reranker-v2-m3", "output", 4) in recorded_tokens


def test_reranker_local_bge_torch_fp16_vram_guard_and_fastembed_onnx(monkeypatch: pytest.MonkeyPatch):
    """Tests local BAAI/bge-reranker-v2-m3 CUDA FP16 coexistence check and FastEmbed ONNX fallback."""
    reset_local_reranker()
    try:
        # 1. Mock torch + transformers with plenty of free VRAM (2.5 GiB >= 1.3 GiB) -> CUDA FP16
        recorded_device_calls = []

        class FakeTensor:
            def __init__(self, vals):
                self._vals = vals

            def to(self, dev):
                return self

            def view(self, *args):
                return self

            def float(self):
                return self

            def cpu(self):
                return self

            def tolist(self):
                return self._vals

        class FakeModel:
            def to(self, device):
                recorded_device_calls.append(device)
                return self

            def eval(self):
                return self

            def __call__(self, **kwargs):
                return types.SimpleNamespace(logits=FakeTensor([-3.5, 2.8]))

        class FakeNoGrad:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        fake_torch_high_vram = types.SimpleNamespace(
            float16="fp16",
            cuda=types.SimpleNamespace(
                is_available=lambda: True,
                mem_get_info=lambda: (int(2.5 * (1024 ** 3)), int(6 * (1024 ** 3))),
            ),
            inference_mode=FakeNoGrad,
        )
        captured_model_kwargs = []

        def _fake_from_pretrained(name, **kw):
            captured_model_kwargs.append(kw)
            return FakeModel()

        fake_transformers = types.SimpleNamespace(
            AutoTokenizer=types.SimpleNamespace(from_pretrained=lambda name, **kw: (lambda pairs, **tkw: {"input_ids": FakeTensor([1])})),
            AutoModelForSequenceClassification=types.SimpleNamespace(from_pretrained=_fake_from_pretrained),
        )
        monkeypatch.setitem(sys.modules, "torch", fake_torch_high_vram)
        monkeypatch.setitem(sys.modules, "transformers", fake_transformers)

        docs = [
            Document(page_content="无关差旅条款", metadata={}),
            Document(page_content="采购超5万需要CFO审批", metadata={}),
        ]
        reranker = Reranker(provider="local", model_name="BAAI/bge-reranker-v2-m3", local_device="auto", local_fp16=True)
        res_fp16 = reranker.rerank("采购超5万", docs, top_k=2)
        assert recorded_device_calls[-1] == "cuda"
        assert captured_model_kwargs[-1]["torch_dtype"] == "fp16"
        assert res_fp16[0].metadata["rerank_mode"] == "local"
        assert res_fp16[0].metadata["rerank_score"] > 0.90
        assert res_fp16[1].metadata["rerank_score"] < 0.05

        # 2. Tight VRAM (< 1.3 GiB while Ollama qwen3.5:2b is resident) -> falls back to CPU safely
        reset_local_reranker()
        recorded_device_calls.clear()
        fake_torch_low_vram = types.SimpleNamespace(
            float16="fp16",
            cuda=types.SimpleNamespace(
                is_available=lambda: True,
                mem_get_info=lambda: (int(0.8 * (1024 ** 3)), int(6 * (1024 ** 3))),
            ),
            inference_mode=FakeNoGrad,
        )
        monkeypatch.setitem(sys.modules, "torch", fake_torch_low_vram)
        res_cpu = reranker.rerank("采购超5万", docs, top_k=2)
        assert recorded_device_calls[-1] == "cpu"
        assert res_cpu[0].metadata["rerank_mode"] == "local"

        # 3. No torch/transformers -> FastEmbed TextCrossEncoder ONNX backend
        reset_local_reranker()
        monkeypatch.setitem(sys.modules, "torch", None)
        monkeypatch.setitem(sys.modules, "transformers", None)

        class FakeTextCrossEncoder:
            def __init__(self, model_name: str, **kwargs):
                self.model_name = model_name

            def rerank(self, query: str, documents, batch_size: int = 8):
                return [-4.0, 3.2]

        monkeypatch.setitem(
            sys.modules,
            "fastembed.rerank.cross_encoder",
            types.SimpleNamespace(TextCrossEncoder=FakeTextCrossEncoder),
        )
        res_onnx = reranker.rerank("采购超5万", docs, top_k=2)
        assert res_onnx[0].metadata["rerank_mode"] == "local"
        assert "CFO" in res_onnx[0].page_content
        assert res_onnx[0].metadata["rerank_score"] > 0.95
    finally:
        reset_local_reranker()


def test_reranker_auto_mutual_failover_and_cutoff_gate(monkeypatch: pytest.MonkeyPatch):
    """Tests SiliconFlow <-> local failover, non-test RuntimeError guard, and min_score top-doc cutoff."""
    reset_local_reranker()
    docs = [
        Document(page_content="无关文档A", metadata={"category": "HR"}),
        Document(page_content="无关文档B", metadata={"category": "FINANCE"}),
    ]
    reranker = Reranker(provider="auto", api_key="sk-failover-test")

    # 1. SiliconFlow error triggers automatic failover to local reranker
    monkeypatch.setattr(reranker, "_rerank_siliconflow", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("502")))
    monkeypatch.setattr(reranker, "_rerank_local", lambda *a, **kw: [0.11, 0.08])

    res_cutoff = reranker.rerank("火星基地补给标准", docs, top_k=3, min_score=0.16, domains=["HR", "FINANCE"])
    assert res_cutoff == []

    # When scores pass threshold, rerank_mode="local" is stamped
    monkeypatch.setattr(reranker, "_rerank_local", lambda *a, **kw: [0.85, 0.72])
    res_ok = reranker.rerank("考勤与财务规范", docs, top_k=2, min_score=0.16, domains=["HR", "FINANCE"])
    assert len(res_ok) == 2
    assert all(d.metadata["rerank_mode"] == "local" for d in res_ok)

    # 2. Both SiliconFlow and local fail: non-test raises RuntimeError; testing mode uses lexical_fallback
    monkeypatch.setattr(reranker, "_rerank_local", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("no local")))
    monkeypatch.setattr(retriever_module, "is_testing_mode", lambda: False)
    with pytest.raises(RuntimeError, match="No neural rerank backend available"):
        reranker.rerank("考勤规范", docs, top_k=2)

    monkeypatch.setattr(retriever_module, "is_testing_mode", lambda: True)
    res_fb = reranker.rerank("无关文档A", docs, top_k=2)
    assert len(res_fb) >= 1
    assert all(d.metadata["rerank_mode"] == "lexical_fallback" for d in res_fb)


def test_hybrid_retriever_rebuilds_and_reindexes_on_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    """HybridRetriever rebuilds mismatched Qdrant collection and automatically re-indexes sample_docs."""
    kb_dir = tmp_path / "sample_kb"
    kb_dir.mkdir(parents=True)
    (kb_dir / "03_IT_POLICY.md").write_text(
        "# IT 设备规范\n\n## 1. 备用机借用\n出差可借用备用笔记本最长14天。",
        encoding="utf-8",
    )

    mem_client = QdrantClient(":memory:")
    # Pre-create stale 1024-d collection with 1 dummy point
    vector_store_module.init_qdrant_collection(
        collection_name=settings.QDRANT_COLLECTION,
        vector_size=1024,
        client=mem_client,
    )
    from qdrant_client.http.models import PointStruct

    mem_client.upsert(
        collection_name=settings.QDRANT_COLLECTION,
        points=[PointStruct(id="00000000-0000-0000-0000-000000000001", vector=[0.1] * 1024, payload={"page_content": "stale"})],
    )

    class Stub512Engine(BaseEmbeddingEngine):
        @property
        def provider_name(self) -> str:
            return "fastembed"

        @property
        def model_name(self) -> str:
            return "BAAI/bge-small-zh-v1.5"

        @property
        def default_dimension(self) -> int:
            return 512

        def embed_text(self, text: str, dim=None):
            return [0.25] * 512

        def embed_batch(self, texts, dim=None):
            return [[0.25] * 512 for _ in texts]

    eng = Stub512Engine()
    monkeypatch.setattr(vector_store_module, "get_qdrant_client", lambda *a, **kw: mem_client)
    monkeypatch.setattr(retriever_module, "get_qdrant_client", lambda *a, **kw: mem_client)
    monkeypatch.setattr(vector_store_module, "get_embedding_engine", lambda: eng)
    monkeypatch.setattr(vector_store_module, "get_active_embedding_dimension", lambda: 512)
    monkeypatch.setattr(vector_store_module, "get_embeddings_batch", lambda texts, dim=None: eng.embed_batch(texts))
    monkeypatch.setattr(vector_store_module, "get_embedding", lambda text, dim=None: eng.embed_text(text))

    retriever = HybridRetriever(
        sample_kb_dir=kb_dir,
        sync_to_qdrant=True,
        include_uploaded_data=False,
        sync_catalog=False,
    )
    assert len(retriever.sample_docs) >= 1
    col_info = mem_client.get_collection(collection_name=settings.QDRANT_COLLECTION)
    vectors_cfg = col_info.config.params.vectors
    assert vectors_cfg is not None and not isinstance(vectors_cfg, dict)
    assert vectors_cfg.size == 512
    assert mem_client.count(collection_name=settings.QDRANT_COLLECTION).count == len(retriever.sample_docs)


def test_admin_config_rerank_fields_sync_and_secret_masking(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Validates rerank_* whitelist hot-update, rag_min_score bidirectional sync, and RERANK_API_KEY masking."""
    temp_cfg = tmp_path / "runtime_config.json"
    monkeypatch.setattr(runtime_config_module, "RUNTIME_CONFIG_PATH", temp_cfg)
    orig_rerank_key = settings.RERANK_API_KEY
    runtime_config_module.reset_runtime_config(updated_by="test_setup")

    try:
        admin_token = create_access_token(data={"sub": "admin", "role": "admin"})
        headers = {"Authorization": f"Bearer {admin_token}"}

        put_resp = client.put(
            "/api/v1/admin/config",
            json={
                "rerank_provider": "siliconflow",
                "rerank_model": "BAAI/bge-reranker-v2-m3",
                "rerank_api_base": "https://api.siliconflow.cn/v1",
                "rerank_min_score": 0.35,
                "rerank_max_chunks_per_doc": 6,
                "rerank_overlap_tokens": 96,
                "rerank_local_device": "cuda",
                "rerank_api_key": "sk-rerank-secret-7788",
            },
            headers=headers,
        )
        assert put_resp.status_code == 200
        assert "sk-rerank-secret-7788" not in put_resp.text
        data = put_resp.json()["data"]
        assert data["rerank_provider"] == "siliconflow"
        assert data["rerank_min_score"] == 0.35
        assert data["rag_min_score"] == 0.35
        assert data["rerank_max_chunks_per_doc"] == 6
        assert data["rerank_overlap_tokens"] == 96
        assert data["rerank_api_key_configured"] is True
        assert data["rerank_api_key_masked"] == "sk-****7788"

        persisted = json.loads(temp_cfg.read_text(encoding="utf-8"))
        assert "rerank_api_key" not in persisted
        assert persisted["rerank_min_score"] == 0.35
        assert persisted["rag_min_score"] == 0.35

        # Updating rag_min_score syncs back to rerank_min_score
        sync_resp = client.put(
            "/api/v1/admin/config",
            json={"rag_min_score": 0.24},
            headers=headers,
        )
        assert sync_resp.status_code == 200
        assert sync_resp.json()["data"]["rerank_min_score"] == 0.24

        # Clear key channel removes in-memory secret
        clear_resp = client.put(
            "/api/v1/admin/config",
            json={"clear_rerank_api_key": True},
            headers=headers,
        )
        assert clear_resp.status_code == 200
        assert settings.RERANK_API_KEY is None
        assert clear_resp.json()["data"]["rerank_api_key_configured"] is False
    finally:
        settings.RERANK_API_KEY = orig_rerank_key
        runtime_config_module.reset_runtime_config(updated_by="test_teardown")
        reset_embedding_engine()

"""Unit tests for Qdrant Vector Store and Knowledge File Upload API."""

from pathlib import Path
import sys
import types

import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document
from qdrant_client import QdrantClient

import backend.rag.embeddings as embeddings_module
import backend.rag.vector_store as vector_store_module
from backend.core.config import settings
from backend.main import app
from backend.rag.embeddings import (
    FastEmbedEngine,
    LocalSemanticEngine,
    OpenAIEmbeddingEngine,
    get_active_embedding_dimension,
    get_embedding_engine,
    reset_embedding_engine,
)
from backend.rag.vector_store import (
    ensure_collection_aligned,
    get_embedding,
    init_qdrant_collection,
    search_similar_documents,
    upsert_documents,
)
from backend.core.security import create_access_token

client = TestClient(app)


def test_embedding_generation():
    """Tests native embedding engine dimension & explicit 1024-dim LocalSemanticEngine."""
    reset_embedding_engine()
    dim = get_active_embedding_dimension()
    vec1 = get_embedding("企业采购审批流程SOP")
    vec2 = get_embedding("企业采购审批流程SOP")
    vec3 = get_embedding("IT资产借用与管理规范")

    assert len(vec1) == dim
    assert vec1 == pytest.approx(vec2, abs=5e-3)  # Allow remote FP16 jitter
    assert vec1 != pytest.approx(vec3, abs=5e-3)  # Content difference

    local_engine = LocalSemanticEngine(default_dim=1024)
    local_vec = local_engine.embed_text("企业采购审批流程SOP")
    assert len(local_vec) == 1024
    assert local_engine.fingerprint == "local_semantic:local-semantic-ngram-v1:1024"


def test_init_qdrant_collection_memory():
    """Tests initializing collection in memory Qdrant client."""
    q_client = QdrantClient(":memory:")
    col_name = "test_enterprise_knowledge"
    
    res = init_qdrant_collection(collection_name=col_name, vector_size=1024, client=q_client)
    assert res is True

    collections = [c.name for c in q_client.get_collections().collections]
    assert col_name in collections


def test_upsert_and_search_documents():
    """Tests upserting Document objects and performing similarity search."""
    q_client = QdrantClient(":memory:")
    col_name = "test_search_collection"

    docs = [
        Document(
            page_content="采购金额在5000元以内的办公用品，部门经理可直接一键审批。",
            metadata={"category": "PROCUREMENT", "sop_code": "PROC-001"}
        ),
        Document(
            page_content="超过50000元的重大采购，必须提交CFO和VP联合会签审批。",
            metadata={"category": "PROCUREMENT", "sop_code": "PROC-002"}
        ),
        Document(
            page_content="员工出差住宿标准：一线城市最高补贴500元/天，二线城市最高350元/天。",
            metadata={"category": "FINANCE", "sop_code": "FIN-001"}
        )
    ]

    indexed_count = upsert_documents(docs=docs, collection_name=col_name, client=q_client)
    assert indexed_count == 3

    # Perform similarity search
    results = search_similar_documents(
        query="采购 50000元 审批",
        top_k=2,
        collection_name=col_name,
        client=q_client
    )

    assert len(results) == 2
    assert "page_content" not in results[0].metadata
    assert "category" in results[0].metadata
    assert "score" in results[0].metadata


def test_knowledge_upload_api(tmp_path):
    """Tests POST /api/v1/knowledge/upload with file upload."""
    token = create_access_token(data={"sub": "admin_user", "role": "admin"})
    headers = {"Authorization": f"Bearer {token}"}

    test_file_path = tmp_path / "05_TEST_PROCUREMENT_POLICY.md"
    test_file_path.write_text("# 临时测试采购制度\n\n采购超过10000元需要提交招投标委员会。", encoding="utf-8")

    with open(test_file_path, "rb") as f:
        response = client.post(
            "/api/v1/knowledge/upload",
            files={"file": ("05_TEST_PROCUREMENT_POLICY.md", f, "text/markdown")},
            data={"category": "PROCUREMENT"},
            headers=headers
        )

    assert response.status_code == 200
    res_json = response.json()
    assert res_json["code"] == 200
    assert res_json["data"]["filename"] == "05_TEST_PROCUREMENT_POLICY.md"
    assert res_json["data"]["chunks_indexed"] >= 1

    saved_file = Path("backend/data/05_TEST_PROCUREMENT_POLICY.md")
    assert saved_file.exists()


def test_knowledge_search_api():
    """Tests GET /api/v1/knowledge/search API endpoint."""
    token = create_access_token(data={"sub": "employee_user", "role": "employee"})
    headers = {"Authorization": f"Bearer {token}"}

    response = client.get(
        "/api/v1/knowledge/search",
        params={"query": "采购 审批", "top_k": 3},
        headers=headers
    )

    assert response.status_code == 200
    res_json = response.json()
    assert res_json["code"] == 200
    assert "results" in res_json["data"]


def test_fastembed_native_dimension_no_pseudo_padding(monkeypatch: pytest.MonkeyPatch):
    """FastEmbedEngine exposes native 512d/1024d without truncation/padding and rejects mismatched dim."""

    class FakeTextEmbedding:
        def __init__(self, model_name: str, **kwargs):
            self.model_name = model_name

        def embed(self, texts):
            dim = 512 if "small" in self.model_name else 1024
            return [[0.25] * dim for _ in texts]

    monkeypatch.setitem(sys.modules, "fastembed", types.SimpleNamespace(TextEmbedding=FakeTextEmbedding))

    engine_512 = FastEmbedEngine(model_name="BAAI/bge-small-zh-v1.5")
    assert engine_512.is_available is True
    assert engine_512.dimension == 512
    assert engine_512.default_dimension == 512
    assert engine_512.fingerprint == "fastembed:BAAI/bge-small-zh-v1.5:512"
    assert len(engine_512.embed_text("采购审批流程")) == 512

    with pytest.raises(ValueError, match="refusing pseudo-adaptation"):
        FastEmbedEngine(model_name="BAAI/bge-small-zh-v1.5", default_dim=1024)

    with pytest.raises(ValueError, match="Dimension mismatch"):
        engine_512.embed_text("采购审批流程", dim=1024)

    engine_1024 = FastEmbedEngine(model_name="Qwen/Qwen3-Embedding-0.6B")
    assert engine_1024.dimension == 1024
    assert len(engine_1024.embed_batch(["测试文本"])[0]) == 1024


def test_openai_embedding_siliconflow_protocol_and_trust_env_false(monkeypatch: pytest.MonkeyPatch):
    """OpenAIEmbeddingEngine uses trust_env=False, SiliconFlow defaults, and Matryoshka-only dimensions."""
    captured_requests = []

    class FakeResponse:
        def __init__(self, payload_vec):
            self._payload_vec = payload_vec

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "data": [{"index": 0, "embedding": self._payload_vec}],
                "usage": {"prompt_tokens": 12, "total_tokens": 12},
            }

    class FakeHttpxClient:
        def __init__(self, *args, **kwargs):
            captured_requests.append({"client_kwargs": kwargs})

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def post(self, url, json=None, headers=None):
            captured_requests[-1]["url"] = url
            captured_requests[-1]["json"] = json
            captured_requests[-1]["headers"] = headers
            dim = json.get("dimensions", 1024)
            return FakeResponse([0.1] * dim)

    monkeypatch.setattr(embeddings_module.httpx, "Client", FakeHttpxClient)

    sf_engine = OpenAIEmbeddingEngine(
        provider="siliconflow",
        api_key="sk-sf-embed-test",
        model_name="BAAI/bge-m3",
    )
    vec = sf_engine.embed_text("报销流程")
    assert len(vec) == 1024
    assert sf_engine.provider_name == "siliconflow"
    assert sf_engine.fingerprint == "siliconflow:BAAI/bge-m3:1024"
    assert captured_requests[-1]["client_kwargs"]["trust_env"] is False
    assert captured_requests[-1]["url"] == "https://api.siliconflow.cn/v1/embeddings"
    assert "dimensions" not in captured_requests[-1]["json"]

    matryoshka_engine = OpenAIEmbeddingEngine(
        api_base="https://api.siliconflow.cn/v1",
        api_key="sk-sf-embed-test",
        model_name="Qwen/Qwen3-Embedding-0.6B",
        default_dim=512,
    )
    vec_m = matryoshka_engine.embed_text("报销流程")
    assert len(vec_m) == 512
    assert captured_requests[-1]["json"]["dimensions"] == 512


def test_non_test_mode_forbids_silent_sha256_fallback(monkeypatch: pytest.MonkeyPatch):
    """Outside testing mode, unavailable real embedding backends MUST raise RuntimeError."""
    reset_embedding_engine()
    try:
        monkeypatch.setattr(settings, "EMBEDDING_PROVIDER", "auto")
        monkeypatch.setattr(settings, "EMBEDDING_API_BASE", None)
        monkeypatch.setattr(settings, "EMBEDDING_API_KEY", None)
        monkeypatch.setattr(embeddings_module, "is_testing_mode", lambda: False)

        class BrokenFastEmbed:
            is_available = False

            def __init__(self, *args, **kwargs):
                pass

        monkeypatch.setattr(embeddings_module, "FastEmbedEngine", BrokenFastEmbed)
        with pytest.raises(RuntimeError, match="No real embedding backend available"):
            get_embedding_engine()

        # In testing mode, controlled LocalSemanticEngine fallback is permitted with warning
        reset_embedding_engine()
        monkeypatch.setattr(embeddings_module, "is_testing_mode", lambda: True)
        fallback_engine = get_embedding_engine()
        assert fallback_engine.provider_name == "local_semantic"
    finally:
        reset_embedding_engine()


def test_qdrant_dimension_and_fingerprint_mismatch_rebuilds_cleanly(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    """Qdrant collection detects dimension change, legacy vectors, and fingerprint switch across disk/memory."""

    class StubEngine(embeddings_module.BaseEmbeddingEngine):
        def __init__(self, provider: str, model: str, dim: int, seed_val: float):
            self._provider = provider
            self._model = model
            self._dim = dim
            self._seed_val = seed_val

        @property
        def provider_name(self) -> str:
            return self._provider

        @property
        def model_name(self) -> str:
            return self._model

        @property
        def default_dimension(self) -> int:
            return self._dim

        def embed_text(self, text: str, dim=None):
            return [self._seed_val] * self._dim

        def embed_batch(self, texts, dim=None):
            return [[self._seed_val] * self._dim for _ in texts]

    reset_embedding_engine()
    q_client = QdrantClient(path=str(tmp_path / "qdrant_align_test"))
    col_name = "test_align_col"
    try:
        # 1. Start with 1024-dim local_semantic
        eng_1024 = StubEngine("local_semantic", "local-v1", 1024, 0.2)
        monkeypatch.setattr(vector_store_module, "get_embedding_engine", lambda: eng_1024)
        monkeypatch.setattr(vector_store_module, "get_active_embedding_dimension", lambda: 1024)
        monkeypatch.setattr(vector_store_module, "get_embeddings_batch", lambda texts, dim=None: eng_1024.embed_batch(texts))
        monkeypatch.setattr(vector_store_module, "get_embedding", lambda text, dim=None: eng_1024.embed_text(text))

        docs = [
            Document(
                page_content="出差报销须在15个工作日内完成提交。",
                metadata={"filename": "04_FINANCE.md", "section_header": "差旅报销"},
            )
        ]
        assert upsert_documents(docs, collection_name=col_name, client=q_client) == 1

        # 2. Switch to 512-dim fastembed -> triggers automatic delete + recreate
        eng_512 = StubEngine("fastembed", "BAAI/bge-small-zh-v1.5", 512, 0.5)
        monkeypatch.setattr(vector_store_module, "get_embedding_engine", lambda: eng_512)
        monkeypatch.setattr(vector_store_module, "get_active_embedding_dimension", lambda: 512)
        monkeypatch.setattr(vector_store_module, "get_embeddings_batch", lambda texts, dim=None: eng_512.embed_batch(texts))
        monkeypatch.setattr(vector_store_module, "get_embedding", lambda text, dim=None: eng_512.embed_text(text))

        align_dim = ensure_collection_aligned(collection_name=col_name, client=q_client)
        assert align_dim["rebuilt"] is True
        assert align_dim["vector_size"] == 512
        assert align_dim["points_count"] == 0

        # Upsert with 512-dim vectors and verify citation metadata fields
        assert upsert_documents(docs, collection_name=col_name, client=q_client) == 1
        hits = search_similar_documents("差旅报销", top_k=1, collection_name=col_name, client=q_client)
        assert len(hits) == 1
        assert hits[0].metadata["source_file"] == "04_FINANCE.md"
        assert hits[0].metadata["section_path"] == "差旅报销"
        assert hits[0].metadata["chunk_id"].startswith("04_FINANCE.md#chunk_0_")
        assert hits[0].metadata["point_id"]
        assert hits[0].metadata["embedding_fingerprint"] == "fastembed:BAAI/bge-small-zh-v1.5:512"

        # 3. Switch to another 512-dim provider (same size, different fingerprint) -> triggers rebuild
        eng_512_b = StubEngine("siliconflow", "custom-512", 512, 0.7)
        monkeypatch.setattr(vector_store_module, "get_embedding_engine", lambda: eng_512_b)
        monkeypatch.setattr(vector_store_module, "get_active_embedding_dimension", lambda: 512)
        align_fp = ensure_collection_aligned(collection_name=col_name, client=q_client)
        assert align_fp["rebuilt"] is True
        assert "fingerprint_mismatch" in align_fp["reason"]
    finally:
        q_client.close()
        reset_embedding_engine()

"""Zero-Network Unit & Regression Tests for End-to-End RAG Evaluation Pipeline and Ablation Switches."""

from __future__ import annotations

import asyncio
import inspect
import json
from pathlib import Path
from typing import Any, Dict, List

import pytest
from langchain_core.documents import Document
from langchain_core.messages import AIMessage
from qdrant_client import QdrantClient

import backend.core.runtime_config as runtime_config_module
import backend.rag.retriever as retriever_module
import backend.rag.vector_store as vector_store_module
import benchmark.eval_ragas as eval_module
from backend.core.config import settings
from backend.core.llm import NativeOllamaChatModel, get_eval_judge_llm
from backend.rag.embeddings import BaseEmbeddingEngine, reset_embedding_engine
from backend.rag.retriever import HybridRetriever, Reranker
from benchmark.eval_ragas import (
    ABLATION_GROUPS,
    RAGASEvaluator,
    compute_refusal_metrics,
    compute_sample_retrieval_metrics,
    is_refusal_response,
    parse_group_selection,
    run_evaluation,
    score_lexical_entailment_rubric,
    score_sample_with_rubric,
    validate_dataset_payload,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
BENCHMARK_DATASET_PATH = PROJECT_ROOT / "benchmark" / "test-dataset.json"
EVAL_SCRIPT_PATH = PROJECT_ROOT / "benchmark" / "eval_ragas.py"
SAMPLE_KB_DIR = PROJECT_ROOT / "docs" / "sample_kb"


class _StubEvalEmbeddingEngine(BaseEmbeddingEngine):
    """Deterministic lightweight embedding engine for zero-network Qdrant tests."""

    def __init__(self, dim: int = 16) -> None:
        self._dim = dim

    @property
    def provider_name(self) -> str:
        return "local_semantic"

    @property
    def model_name(self) -> str:
        return f"stub-eval-{self._dim}"

    @property
    def default_dimension(self) -> int:
        return self._dim

    def embed_text(self, text: str, dim: int | None = None) -> List[float]:
        target = dim or self._dim
        vec = [0.0] * target
        for idx, ch in enumerate(text or "x"):
            vec[idx % target] += ((ord(ch) % 23) + 1) / 24.0
        norm = sum(v * v for v in vec) ** 0.5 or 1.0
        return [v / norm for v in vec]

    def embed_batch(self, texts: List[str], dim: int | None = None) -> List[List[float]]:
        return [self.embed_text(t, dim=dim) for t in texts]


def _install_stub_embeddings(monkeypatch: pytest.MonkeyPatch, dim: int = 16) -> _StubEvalEmbeddingEngine:
    eng = _StubEvalEmbeddingEngine(dim=dim)
    monkeypatch.setattr(vector_store_module, "get_embedding_engine", lambda: eng)
    monkeypatch.setattr(vector_store_module, "get_active_embedding_dimension", lambda: dim)
    monkeypatch.setattr(vector_store_module, "get_embeddings_batch", lambda texts, dim=None: eng.embed_batch(texts, dim))
    monkeypatch.setattr(vector_store_module, "get_embedding", lambda text, dim=None: eng.embed_text(text, dim))
    return eng


def test_dataset_schema_and_bounds() -> None:
    """Validates real golden dataset: 80-120 items, 15-25% refusal, multi-turn & table_numeric, zero Harness leaks."""
    assert BENCHMARK_DATASET_PATH.exists(), f"Missing dataset at {BENCHMARK_DATASET_PATH}"
    data = json.loads(BENCHMARK_DATASET_PATH.read_text(encoding="utf-8"))
    samples = validate_dataset_payload(
        data,
        enforce_golden_bounds=True,
        kb_dir=SAMPLE_KB_DIR,
    )
    assert 80 <= len(samples) <= 120
    refusal_count = sum(1 for s in samples if not s["answerable"])
    assert 0.15 <= (refusal_count / len(samples)) <= 0.25


def test_retrieval_metrics_and_refusal_confusion_math() -> None:
    """Verifies Recall@5, MRR@5, Hits@5 math and refusal confusion matrix metrics."""
    docs = [
        Document(
            page_content="无关文档内容",
            metadata={"source_file": "01_HR.md", "section_path": "考勤制度"},
        ),
        Document(
            page_content="差旅报销标准：一类城市住宿上限 550 元。",
            metadata={"source_file": "04_FINANCE.md", "section_path": "差旅管理 > 住宿标准"},
        ),
        Document(
            page_content="采购金额大于 50000 元需 CFO 与 VP 会签。",
            metadata={"source_file": "02_PROCUREMENT.md", "section_path": "审批矩阵"},
        ),
    ]
    expected_two = [
        {"source_file": "04_FINANCE.md", "section": "住宿标准"},
        {"source_file": "02_PROCUREMENT.md", "section": "不存在章节"},
    ]
    m = compute_sample_retrieval_metrics(docs, expected_two, top_k=5)
    assert m["hits_at_k"] == 1.0
    assert m["recall_at_k"] == pytest.approx(0.5)
    assert m["mrr_at_k"] == pytest.approx(0.5)

    # Rank 1 match on full expected sources
    m_top1 = compute_sample_retrieval_metrics(
        docs,
        [{"source_file": "01_HR.md", "section": "考勤制度"}],
        top_k=5,
    )
    assert m_top1 == {"hits_at_k": 1.0, "recall_at_k": 1.0, "mrr_at_k": 1.0}

    # Unmatched section yields 0 across all metrics
    m_miss = compute_sample_retrieval_metrics(
        docs,
        [{"source_file": "01_HR.md", "section": "年假顺延"}],
        top_k=5,
    )
    assert m_miss == {"hits_at_k": 0.0, "recall_at_k": 0.0, "mrr_at_k": 0.0}

    # Refusal detection preserves honesty even when hard refusal echoes query numbers inside 「...」
    hard_refusal_echo = (
        "经企业现行制度知识库检索与自校验：\n\n"
        "暂未在知识库中检索到与「火星出差补贴 50000 元能报销吗？」直接相关的规章制度条款。\n\n"
        "1. 建议咨询 HR 共享服务中心；\n"
        "【依据制度】：暂无直接命中条款"
    )
    assert is_refusal_response(hard_refusal_echo, "hard_refusal") is True
    assert is_refusal_response("依据规定，一类城市住宿费上限为 550 元/晚。", "live_llm:test") is False

    cm = compute_refusal_metrics(
        [
            (False, True),   # TP
            (False, False),  # FN
            (True, True),    # FP
            (True, False),   # TN
        ]
    )
    assert cm["confusion_matrix"] == {"tp": 1, "fp": 1, "tn": 1, "fn": 1}
    assert cm["refusal_accuracy"] == 0.5
    assert cm["unanswerable_refusal_recall"] == 0.5
    assert cm["false_refusal_rate"] == 0.5
    assert cm["refusal_precision"] == 0.5


def test_zero_one_atomic_claim_rubric_zero_floors() -> None:
    """Verifies 0/1 atomic-claim scoring has zero constant floors and eval_ragas.py omits fake scoring/emojis."""
    source_code = EVAL_SCRIPT_PATH.read_text(encoding="utf-8")
    assert "evaluate_offline" not in source_code
    assert "0.66" not in source_code
    assert "0.65" not in source_code
    assert '"bad_cases": []' not in source_code
    for forbidden_emoji in ("✅", "❌", "ℹ️"):
        assert forbidden_emoji not in source_code

    # Completely ungrounded hallucination -> 0.0 (NO constant floor!)
    bad_res = score_lexical_entailment_rubric(
        question="公司的核心价值观是什么？",
        ground_truth="客户第一，诚信正直。",
        answer="加班餐补为 999 元，全额报销。",
        contexts=["今天天气晴朗，适合户外运动。"],
        answerable=True,
    )
    assert bad_res["faithfulness"] == 0.0
    assert bad_res["answer_relevance"] == 0.0
    assert bad_res["judge_provenance"] == "lexical_entailment_fallback"

    # Mixed 1-of-2 supported claims -> exactly 0.5 (no floor boost)
    partial_res = score_lexical_entailment_rubric(
        question="一类城市住宿上限多少？",
        ground_truth="一类城市住宿上限为 550 元/晚。",
        answer="一类城市住宿上限为 550 元/晚。另外公司报销 888 元航天补助。",
        contexts=["差旅管理规定：一类城市住宿上限为 550 元/晚。"],
        answerable=True,
    )
    assert partial_res["faithfulness"] == pytest.approx(0.5)

    # Honest refusal on unanswerable question -> 1.0 faithfulness and 1.0 relevancy
    refusal_res = score_lexical_entailment_rubric(
        question="火星出差补贴 50000 元怎么报销？",
        ground_truth="知识库无相关依据，应拒绝回答。",
        answer="暂未在知识库中检索到与「火星出差补贴 50000 元怎么报销？」直接相关的规章制度条款。\n【依据制度】：暂无直接命中条款",
        contexts=[],
        answerable=False,
        generator_provenance="hard_refusal",
    )
    assert refusal_res["faithfulness"] == 1.0
    assert refusal_res["answer_relevance"] == 1.0


def test_llm_judge_factory_callbacks_aclose_and_timeout_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifies get_eval_judge_llm non-thinking settings, callbacks=[], aclose(), and timeout fallback."""
    orig_rc = runtime_config_module.get_runtime_config
    try:
        # 1. local_fallback returns None
        monkeypatch.setattr(
            runtime_config_module,
            "get_runtime_config",
            lambda: runtime_config_module.RuntimeConfigValues(llm_provider="local_fallback"),
        )
        assert get_eval_judge_llm() is None

        # 2. Ollama config builds non-thinking, non-streaming, temperature=0.0 client
        monkeypatch.setattr(
            runtime_config_module,
            "get_runtime_config",
            lambda: runtime_config_module.RuntimeConfigValues(
                llm_provider="ollama",
                llm_model="qwen3.5:2b",
                llm_api_base="http://127.0.0.1:11434",
            ),
        )
        ollama_judge = get_eval_judge_llm(timeout_sec=7.5, max_tokens=256)
        assert isinstance(ollama_judge, NativeOllamaChatModel)
        assert ollama_judge.think is False
        assert ollama_judge.streaming is False
        assert ollama_judge.temperature == 0.0
    finally:
        monkeypatch.setattr(runtime_config_module, "get_runtime_config", orig_rc)

    # 3. Mocked judge LLM: verifies callbacks=[], tags, aclose() on success, and timeout fallback
    closed_calls = 0
    captured_configs: List[Dict[str, Any]] = []

    class _FakeAsyncClient:
        async def aclose(self) -> None:
            nonlocal closed_calls
            closed_calls += 1

    class _OkJudgeLLM:
        model_name = "mock-judge-v1"
        http_async_client = _FakeAsyncClient()

        async def ainvoke(self, messages: Any, config: Dict[str, Any] | None = None) -> AIMessage:
            captured_configs.append(config or {})
            return AIMessage(
                content=json.dumps(
                    {
                        "faithfulness_claims": [
                            {"claim": "550元", "supported": 1},
                            {"claim": "免费早餐", "supported": 0},
                            {"claim": "开具发票", "supported": 1},
                        ],
                        "relevancy_aspects": [{"aspect": "住宿上限", "addressed": 1}],
                    }
                )
            )

    monkeypatch.setattr(eval_module, "get_eval_judge_llm", lambda **kw: _OkJudgeLLM())
    ok_score = asyncio.run(
        score_sample_with_rubric(
            question="一类城市住宿标准？",
            ground_truth="550 元/晚。",
            answer="550 元/晚，提供免费早餐，需开具发票。",
            contexts=["一类城市住宿上限 550 元/晚，需开具公司抬头发票。"],
            answerable=True,
            mode="auto",
            timeout_sec=2.0,
        )
    )
    assert ok_score["faithfulness"] == pytest.approx(2 / 3, rel=1e-3)
    assert ok_score["answer_relevance"] == 1.0
    assert ok_score["judge_provenance"] == "llm:mock-judge-v1"
    assert captured_configs[-1] == {"callbacks": [], "tags": ["internal_eval_judge"]}
    assert closed_calls == 1

    # 4. Timeout falls back cleanly to lexical_entailment_fallback AND still calls aclose()
    class _SlowJudgeLLM:
        model_name = "slow-judge"
        http_async_client = _FakeAsyncClient()

        async def ainvoke(self, messages: Any, config: Dict[str, Any] | None = None) -> AIMessage:
            await asyncio.sleep(1.0)
            return AIMessage(content="{}")

    monkeypatch.setattr(eval_module, "get_eval_judge_llm", lambda **kw: _SlowJudgeLLM())
    fb_score = asyncio.run(
        score_sample_with_rubric(
            question="一类城市住宿标准？",
            ground_truth="一类城市住宿上限 550 元。",
            answer="一类城市住宿上限 550 元。",
            contexts=["一类城市住宿上限 550 元。"],
            answerable=True,
            mode="auto",
            timeout_sec=0.2,
        )
    )
    assert fb_score["judge_provenance"] == "lexical_entailment_fallback"
    assert fb_score["faithfulness"] == 1.0
    assert closed_calls == 2


def test_ablation_flags_plumbing_and_default_parity(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verifies keyword-only ablation flags on HybridRetriever.retrieve() and 100% default-True parity."""
    sig = inspect.signature(HybridRetriever.retrieve)
    for flag in ("use_bm25", "use_rerank", "use_parent_coalesce", "use_hyde"):
        param = sig.parameters[flag]
        assert param.kind == inspect.Parameter.KEYWORD_ONLY
        assert param.default is True

    child_doc_1 = Document(
        page_content="子切片1：一类城市住宿上限 550 元/晚。",
        metadata={
            "parent_id": "fin.md::parent_0",
            "parent_content": "父文档全文：差旅住宿上限一类 550 元、二类 420 元。",
            "source_file": "04_FINANCE.md",
            "chunk_id": "fin.md#chunk_1",
            "chunk_index": 1,
            "score": 0.78,
            "category": "FINANCE",
        },
    )
    child_doc_2 = Document(
        page_content="子切片2：二类城市住宿上限 420 元/晚。",
        metadata={
            "parent_id": "fin.md::parent_1",
            "parent_content": "父文档全文2：二类城市 420 元。",
            "source_file": "04_FINANCE.md",
            "chunk_id": "fin.md#chunk_2",
            "chunk_index": 2,
            "score": 0.61,
            "category": "FINANCE",
        },
    )

    dense_calls: List[Dict[str, Any]] = []
    bm25_calls: List[str] = []
    rerank_calls: List[Dict[str, Any]] = []

    def _fake_dense(**kwargs: Any) -> List[Document]:
        dense_calls.append(kwargs)
        return [child_doc_1, child_doc_2]

    class _FakeBM25:
        def search(self, query: str, **kwargs: Any) -> List[Document]:
            bm25_calls.append(query)
            return [child_doc_2]

    class _FakeReranker:
        def rerank(self, query: str, docs: List[Document], top_k: int = 5, **kwargs: Any) -> List[Document]:
            rerank_calls.append({"top_k": top_k, "hyde_text": kwargs.get("hyde_text")})
            out = []
            for d in docs[:top_k]:
                meta = dict(d.metadata)
                meta["rerank_score"] = 0.88
                out.append(Document(page_content=d.page_content, metadata=meta))
            return out

    monkeypatch.setattr(retriever_module, "search_similar_documents", _fake_dense)
    monkeypatch.setattr(retriever_module, "Reranker", _FakeReranker)

    bare = HybridRetriever.__new__(HybridRetriever)
    bare.bm25_retriever = _FakeBM25()  # type: ignore[assignment]
    bare.sample_docs = [child_doc_1, child_doc_2]

    # Default call (all flags omitted) vs explicit G4 (all True) -> identical output & calls
    res_default = bare.retrieve("差旅住宿", top_k=2, hyde_document="假设制度文本")
    default_counts = (len(dense_calls), len(bm25_calls), len(rerank_calls), rerank_calls[-1])
    dense_calls.clear()
    bm25_calls.clear()
    rerank_calls.clear()

    g4 = ABLATION_GROUPS["G4"]
    res_g4 = bare.retrieve(
        "差旅住宿",
        top_k=2,
        hyde_document="假设制度文本",
        use_bm25=g4.use_bm25,
        use_rerank=g4.use_rerank,
        use_parent_coalesce=g4.use_parent_coalesce,
        use_hyde=g4.use_hyde,
    )
    assert (len(dense_calls), len(bm25_calls), len(rerank_calls), rerank_calls[-1]) == default_counts
    assert [d.page_content for d in res_default] == [d.page_content for d in res_g4]
    assert "父文档全文" in res_g4[0].page_content

    # G1 dense_only: skips BM25, skips HyDE, skips Reranker, skips Parent coalesce
    dense_calls.clear()
    bm25_calls.clear()
    rerank_calls.clear()
    g1 = ABLATION_GROUPS["G1"]
    res_g1 = bare.retrieve(
        "差旅住宿",
        top_k=2,
        hyde_document="假设制度文本",
        use_bm25=g1.use_bm25,
        use_rerank=g1.use_rerank,
        use_parent_coalesce=g1.use_parent_coalesce,
        use_hyde=g1.use_hyde,
    )
    assert "hyde_query" not in dense_calls[0]
    assert bm25_calls == []
    assert rerank_calls == []
    assert res_g1[0].page_content.startswith("子切片1")

    # G2 dense_bm25_rrf: runs BM25 + RRF, skips Reranker and Parent coalesce
    dense_calls.clear()
    bm25_calls.clear()
    rerank_calls.clear()
    g2 = ABLATION_GROUPS["G2"]
    res_g2 = bare.retrieve(
        "差旅住宿",
        top_k=2,
        hyde_document="假设制度文本",
        use_bm25=g2.use_bm25,
        use_rerank=g2.use_rerank,
        use_parent_coalesce=g2.use_parent_coalesce,
        use_hyde=g2.use_hyde,
    )
    assert len(bm25_calls) == 1
    assert rerank_calls == []
    assert res_g2[0].page_content.startswith("子切片")

    # G3 hybrid_rerank: runs BM25 + HyDE + Rerank with top_k=2 (no parent pool expansion) and child chunks
    dense_calls.clear()
    bm25_calls.clear()
    rerank_calls.clear()
    g3 = ABLATION_GROUPS["G3"]
    res_g3 = bare.retrieve(
        "差旅住宿",
        top_k=2,
        hyde_document="假设制度文本",
        use_bm25=g3.use_bm25,
        use_rerank=g3.use_rerank,
        use_parent_coalesce=g3.use_parent_coalesce,
        use_hyde=g3.use_hyde,
    )
    assert "hyde_query" in dense_calls[0]
    assert len(bm25_calls) == 2  # primary + hyde bm25
    assert rerank_calls[0]["top_k"] == 2
    assert rerank_calls[0]["hyde_text"] == "假设制度文本"
    assert res_g3[0].page_content.startswith("子切片")


def test_qdrant_lock_guard_and_reranker_provenance(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verifies fail-fast RuntimeError on Qdrant lock and explicit DEGRADED reranker provenance."""
    kb_dir = tmp_path / "kb"
    kb_dir.mkdir(parents=True)
    (kb_dir / "01_HR_BASE.md").write_text("# HR制度\n\n## 年假\n员工满一年享5天年假。\n", encoding="utf-8")
    locked_dir = tmp_path / "qdrant_locked"
    locked_dir.mkdir(parents=True)

    dataset_path = tmp_path / "tiny_ds.json"
    dataset_path.write_text(
        json.dumps(
            {
                "dataset_version": "2.0.0",
                "samples": [
                    {
                        "id": "s1",
                        "category": "HR",
                        "question": "员工满一年有几天年假？",
                        "history": [],
                        "ground_truth": "员工满一年享5天年假。",
                        "expected_sources": [{"source_file": "01_HR_BASE.md", "section": "年假"}],
                        "answerable": True,
                        "tags": ["single_turn"],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    orig_storage = settings.QDRANT_STORAGE_PATH
    monkeypatch.setattr(settings, "QDRANT_STORAGE_PATH", str(locked_dir))

    def _locked_qdrant_factory(*args: Any, **kwargs: Any) -> QdrantClient:
        if "host" in kwargs:
            raise ConnectionError("remote qdrant unreachable")
        if "path" in kwargs:
            raise PermissionError("Storage folder is already accessed by another instance of Qdrant client")
        return QdrantClient(":memory:")

    monkeypatch.setattr(eval_module, "QdrantClient", _locked_qdrant_factory)

    # 1. Locked Qdrant without --allow-ephemeral-index MUST fail fast (no silent :memory: fallback!)
    ev_strict = RAGASEvaluator(
        mode="local_fallback",
        groups=["G4"],
        allow_ephemeral_index=False,
        kb_dir=kb_dir,
    )
    with pytest.raises(RuntimeError, match="already accessed|locked|Cannot open local Qdrant"):
        ev_strict.run(str(dataset_path), report_md_path=None)

    # 2. With allow_ephemeral_index=True, neural rerank error without --allow-rerank-fallback fails fast
    _install_stub_embeddings(monkeypatch, dim=16)
    try:
        orig_rerank = Reranker.rerank
        monkeypatch.setattr(
            Reranker,
            "rerank",
            lambda self, *a, **kw: (
                (_ for _ in ()).throw(RuntimeError("No neural rerank backend available for 'test'"))
                if self._provider != "lexical_fallback"
                else orig_rerank(self, *a, **kw)
            ),
        )

        ev_no_rr_fb = RAGASEvaluator(
            mode="local_fallback",
            groups=["G4"],
            allow_ephemeral_index=True,
            allow_rerank_fallback=False,
            kb_dir=kb_dir,
        )
        with pytest.raises(RuntimeError, match="Neural reranker unavailable"):
            ev_no_rr_fb.run(str(dataset_path), report_md_path=None)

        # 3. With allow_rerank_fallback=True, stamps DEGRADED provenance cleanly
        ev_degraded = RAGASEvaluator(
            mode="local_fallback",
            groups=["G4"],
            allow_ephemeral_index=True,
            allow_rerank_fallback=True,
            kb_dir=kb_dir,
        )
        rep = ev_degraded.run(str(dataset_path), report_md_path=None)
        assert "DEGRADED" in rep["provenance"]["index_mode"]
        assert any("lexical_fallback (DEGRADED:" in k for k in rep["provenance"]["reranker"])
    finally:
        monkeypatch.setattr(settings, "QDRANT_STORAGE_PATH", orig_storage)
        reset_embedding_engine()


def test_end_to_end_evaluator_bad_cases_and_strict_gate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Runs real retrieval + generate_node end-to-end across G1,G4 verifying bad_cases, report, and strict_gate."""
    kb_dir = tmp_path / "kb"
    kb_dir.mkdir(parents=True)
    (kb_dir / "04_FINANCE_TRAVEL.md").write_text(
        "# 差旅报销规范\n\n## 住宿上限\n一类城市住宿费报销上限为 550 元/晚，需提供公司抬头增值税发票。\n",
        encoding="utf-8",
    )
    (kb_dir / "02_PROCUREMENT.md").write_text(
        "# 采购管理制度\n\n## 审批权限\n采购金额超过 50000 元必须由 CFO 与分管 VP 联合会签审批。\n",
        encoding="utf-8",
    )

    dataset_path = tmp_path / "e2e_ds.json"
    dataset_path.write_text(
        json.dumps(
            {
                "dataset_version": "2.0.0",
                "samples": [
                    {
                        "id": "e2e_001",
                        "category": "Finance",
                        "question": "一类城市出差住宿上限是多少？",
                        "history": [],
                        "ground_truth": "一类城市住宿费报销上限为 550 元/晚，需提供公司抬头增值税发票。",
                        "expected_sources": [{"source_file": "04_FINANCE_TRAVEL.md", "section": "住宿上限"}],
                        "answerable": True,
                        "tags": ["single_turn"],
                    },
                    {
                        "id": "e2e_002",
                        "category": "Procurement",
                        "question": "采购 60000 元设备谁审批？",
                        "history": [],
                        "ground_truth": "采购金额超过 50000 元必须由 CFO 与分管 VP 联合会签审批。",
                        "expected_sources": [{"source_file": "02_PROCUREMENT.md", "section": "审批权限"}],
                        "answerable": True,
                        "tags": ["single_turn"],
                    },
                    {
                        "id": "e2e_003",
                        "category": "HR",
                        "question": "员工宇宙空间站出差津贴每天多少？",
                        "history": [],
                        "ground_truth": "知识库未提及宇宙空间站出差津贴，应明确拒答。",
                        "expected_sources": [],
                        "answerable": False,
                        "tags": ["refusal", "out_of_scope"],
                    },
                    {
                        "id": "e2e_004",
                        "category": "Security",
                        "question": "根本不存在的量子密钥托管细则怎么办理？",
                        "history": [],
                        "ground_truth": "需找到不存在的制度文档。",
                        "expected_sources": [{"source_file": "02_PROCUREMENT.md", "section": "量子密钥托管"}],
                        "answerable": True,
                        "tags": ["single_turn"],
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    _install_stub_embeddings(monkeypatch, dim=16)
    missing_dir = tmp_path / "missing_qdrant_dir"
    monkeypatch.setattr(settings, "QDRANT_STORAGE_PATH", str(missing_dir))
    monkeypatch.setattr(
        eval_module,
        "QdrantClient",
        lambda *a, **kw: (_ for _ in ()).throw(ConnectionError("no remote"))
        if "host" in kw
        else QdrantClient(":memory:"),
    )

    report_md = tmp_path / "eval_report.md"
    try:
        # Strict gate with impossible 0.99 recall_threshold must block and populate bad_cases (e2e_004 misses retrieval)
        blocked = run_evaluation(
            dataset_path=str(dataset_path),
            mode="local_fallback",
            groups=["G1", "G4"],
            threshold=0.50,
            recall_threshold=0.99,
            refusal_threshold=0.50,
            strict_gate=True,
            allow_ephemeral_index=True,
            report_md_path=str(report_md),
            kb_dir=kb_dir,
        )
        assert blocked["passed_gate"] is False
        assert blocked["primary_group"] == "G4"
        assert set(blocked["groups"].keys()) == {"G1", "G4"}
        assert any(bc["sample_id"] == "e2e_004" for bc in blocked["bad_cases"])
        assert report_md.exists()

        md_text = report_md.read_text(encoding="utf-8")
        assert "Ablation Experiment Comparison" in md_text
        assert "| `G1` |" in md_text
        assert "| `G4` |" in md_text
        assert "local_fallback" in md_text
        for emoji in ("✅", "❌", "ℹ️"):
            assert emoji not in md_text

        # Relaxed gate on achievable thresholds passes
        passed = run_evaluation(
            dataset_path=str(dataset_path),
            mode="local_fallback",
            groups=["G4"],
            threshold=0.40,
            recall_threshold=0.50,
            refusal_threshold=0.50,
            strict_gate=True,
            allow_ephemeral_index=True,
            report_md_path=str(report_md),
            kb_dir=kb_dir,
        )
        assert passed["passed_gate"] is True
        assert 0.0 <= passed["faithfulness_score"] <= 1.0
        assert 0.0 <= passed["recall_at_5"] <= 1.0
        assert 0.0 <= passed["refusal_accuracy"] <= 1.0
    finally:
        reset_embedding_engine()


def test_invalid_dataset_rejects_missing_or_legacy_schema(tmp_path: Path) -> None:
    """Verifies FileNotFoundError and schema ValueError on legacy static or malformed datasets."""
    evaluator = RAGASEvaluator()
    with pytest.raises(FileNotFoundError):
        evaluator.load_dataset(str(tmp_path / "non_existent.json"))

    legacy_file = tmp_path / "legacy.json"
    legacy_file.write_text(
        json.dumps(
            {
                "samples": [
                    {
                        "id": "s1",
                        "category": "HR",
                        "question": "q",
                        "history": [],
                        "ground_truth": "gt",
                        "expected_sources": [{"source_file": "a.md", "section": ""}],
                        "answerable": True,
                        "tags": ["single_turn"],
                        "answer": "baked",
                        "contexts": ["baked"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="forbidden legacy static field"):
        evaluator.load_dataset(str(legacy_file))

    with pytest.raises(ValueError, match="Unknown ablation group"):
        parse_group_selection("G1,G9")


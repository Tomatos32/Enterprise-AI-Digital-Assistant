"""Zero-network unit tests for RAG evaluation strict gate and Markdown report generation."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import List

import pytest
from qdrant_client import QdrantClient

import backend.rag.vector_store as vector_store_module
import benchmark.eval_ragas as eval_module
from backend.core.config import settings
from backend.rag.embeddings import BaseEmbeddingEngine, reset_embedding_engine
from backend.rag.retriever import _tokenize_for_matching
from benchmark.eval_ragas import RAGASEvaluator, run_evaluation


class _StubGateEmbeddingEngine(BaseEmbeddingEngine):
    """Deterministic token-hashed embedding engine for zero-network strict gate tests."""

    def __init__(self, dim: int = 64) -> None:
        self._dim = dim

    @property
    def provider_name(self) -> str:
        return "local_semantic"

    @property
    def model_name(self) -> str:
        return f"stub-gate-{self._dim}"

    @property
    def default_dimension(self) -> int:
        return self._dim

    def embed_text(self, text: str, dim: int | None = None) -> List[float]:
        target = dim or self._dim
        vec = [0.0] * target
        tokens = _tokenize_for_matching(text or "") or list(text or "x")
        for tok in tokens:
            digest = hashlib.md5(tok.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:2], "big") % target
            vec[idx] += 1.0
        norm = sum(v * v for v in vec) ** 0.5 or 1.0
        return [v / norm for v in vec]

    def embed_batch(self, texts: List[str], dim: int | None = None) -> List[List[float]]:
        return [self.embed_text(t, dim=dim) for t in texts]


def _setup_zero_network_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Installs stub embeddings, isolated KB files, and in-memory Qdrant isolation."""
    eng = _StubGateEmbeddingEngine(dim=64)
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setattr(settings, "RERANK_API_KEY", "")
    monkeypatch.setattr(vector_store_module, "get_embedding_engine", lambda: eng)
    monkeypatch.setattr(vector_store_module, "get_active_embedding_dimension", lambda: 64)
    monkeypatch.setattr(vector_store_module, "get_embeddings_batch", lambda texts, dim=None: eng.embed_batch(texts, dim))
    monkeypatch.setattr(vector_store_module, "get_embedding", lambda text, dim=None: eng.embed_text(text, dim))

    missing_dir = tmp_path / "missing_qdrant_dir"
    monkeypatch.setattr(settings, "QDRANT_STORAGE_PATH", str(missing_dir))
    monkeypatch.setattr(
        eval_module,
        "QdrantClient",
        lambda *a, **kw: (_ for _ in ()).throw(ConnectionError("no remote"))
        if "host" in kw
        else QdrantClient(":memory:"),
    )

    kb_dir = tmp_path / "kb"
    kb_dir.mkdir(parents=True, exist_ok=True)
    (kb_dir / "01_HR_加班制度.md").write_text(
        "# 加班与休假制度\n\n"
        "## 加班餐补\n"
        "员工工作日晚上加班满 2 小时，可享受每餐 30 元加班餐补，需在 OA 系统提报。\n\n"
        "## 年假顺延\n"
        "员工当年未休完的年假可顺延至次年 3 月 31 日前休完，逾期自动作废。\n",
        encoding="utf-8",
    )
    return kb_dir


@pytest.fixture
def temp_dataset_path(tmp_path: Path) -> str:
    """Creates a v2.0.0 benchmark dataset aligned with isolated KB for strict gate pass testing."""
    dataset = {
        "dataset_version": "2.0.0",
        "samples": [
            {
                "id": "gate_001",
                "category": "HR",
                "question": "公司加班餐补标准是多少？",
                "history": [],
                "ground_truth": "员工工作日晚上加班满 2 小时，可享受每餐 30 元加班餐补，需在 OA 系统提报。",
                "expected_sources": [{"source_file": "01_HR_加班制度.md", "section": "加班餐补"}],
                "answerable": True,
                "tags": ["single_turn", "table_numeric"],
            },
            {
                "id": "gate_002",
                "category": "HR",
                "question": "年假未休完如何处理？",
                "history": [],
                "ground_truth": "员工当年未休完的年假可顺延至次年 3 月 31 日前休完，逾期自动作废。",
                "expected_sources": [{"source_file": "01_HR_加班制度.md", "section": "年假顺延"}],
                "answerable": True,
                "tags": ["single_turn"],
            },
            {
                "id": "gate_003",
                "category": "Out_Of_Scope",
                "question": "星际穿梭燃料费在火星基地如何申报核销？",
                "history": [],
                "ground_truth": "企业知识库未提及火星基地星际穿梭燃料费报销规定，应明确拒答。",
                "expected_sources": [],
                "answerable": False,
                "tags": ["refusal", "out_of_scope"],
            },
        ],
    }
    file_path = tmp_path / "test_eval_dataset.json"
    file_path.write_text(json.dumps(dataset, ensure_ascii=False), encoding="utf-8")
    return str(file_path)


@pytest.fixture
def low_quality_dataset_path(tmp_path: Path) -> str:
    """Creates a v2.0.0 dataset whose expected section is absent from the KB to verify gate blocking."""
    dataset = {
        "dataset_version": "2.0.0",
        "samples": [
            {
                "id": "gate_bad_001",
                "category": "Security",
                "question": "海底光缆量子密钥托管审批流程和金额上限是多少？",
                "history": [],
                "ground_truth": "需遵循量子密钥托管规范审批。",
                "expected_sources": [{"source_file": "01_HR_加班制度.md", "section": "量子密钥托管"}],
                "answerable": True,
                "tags": ["single_turn"],
            }
        ],
    }
    file_path = tmp_path / "low_eval_dataset.json"
    file_path.write_text(json.dumps(dataset, ensure_ascii=False), encoding="utf-8")
    return str(file_path)


def test_eval_ragas_strict_gate_pass(
    monkeypatch: pytest.MonkeyPatch,
    temp_dataset_path: str,
    tmp_path: Path,
) -> None:
    """Test strict gate evaluation passes on well-grounded v2.0.0 dataset without network or emojis."""
    kb_dir = _setup_zero_network_env(monkeypatch, tmp_path)
    report_md = str(tmp_path / "eval_report_pass.md")
    try:
        report = run_evaluation(
            dataset_path=temp_dataset_path,
            mode="local_fallback",
            groups=["G4"],
            threshold=0.90,
            recall_threshold=0.88,
            refusal_threshold=0.80,
            strict_gate=True,
            allow_ephemeral_index=True,
            report_md_path=report_md,
            kb_dir=kb_dir,
        )

        assert report["passed_gate"] is True
        assert report["faithfulness_score"] >= 0.90
        assert report["recall_at_5"] >= 0.88
        assert report["refusal_accuracy"] >= 0.80
        assert os.path.exists(report_md)

        content = Path(report_md).read_text(encoding="utf-8")
        assert "`PASSED`" in content
        assert "Faithfulness" in content
        for emoji in ("✅", "❌", "ℹ️"):
            assert emoji not in content
    finally:
        reset_embedding_engine()


def test_eval_ragas_strict_gate_blocked_on_low_quality(
    monkeypatch: pytest.MonkeyPatch,
    low_quality_dataset_path: str,
    tmp_path: Path,
) -> None:
    """Test strict gate evaluation blocks (passed_gate=False) and populates bad_cases on retrieval miss."""
    kb_dir = _setup_zero_network_env(monkeypatch, tmp_path)
    report_md = str(tmp_path / "eval_report_fail.md")
    try:
        evaluator = RAGASEvaluator(
            threshold=0.90,
            recall_threshold=0.88,
            refusal_threshold=0.80,
            mode="local_fallback",
            groups=["G4"],
            strict_gate=True,
            allow_ephemeral_index=True,
            kb_dir=kb_dir,
        )
        report = evaluator.run(low_quality_dataset_path, report_md)

        assert report["passed_gate"] is False
        assert len(report["bad_cases"]) > 0
        assert os.path.exists(report_md)

        content = Path(report_md).read_text(encoding="utf-8")
        assert "`BLOCKED`" in content
        assert "Bad Cases Analysis" in content
        for emoji in ("✅", "❌", "ℹ️"):
            assert emoji not in content
    finally:
        reset_embedding_engine()


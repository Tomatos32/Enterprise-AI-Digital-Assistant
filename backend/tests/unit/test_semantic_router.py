"""Unit & integration tests for Issue-0100 Tier 1.5 semantic routing, calibration, and clarify_route."""

from __future__ import annotations

import hashlib
import importlib
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Sequence, cast
import unicodedata

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

import backend.core.runtime_config as runtime_config_mod
from backend.api.v1.chat_ws import _INTERNAL_WS_METADATA_KEYS, strip_internal_ws_metadata
from backend.core.config import settings
from backend.core.context_window import (
    STATIC_GENERATE_CHAT_SYSTEM_PROMPT,
    resolve_generate_system_prompt,
)
from backend.core.metrics import (
    _TIER_LABELS,
    clear_cognitive_telemetry,
    get_cognitive_telemetry_snapshot,
)
from backend.graph.nodes.generate_node import generate_node
from backend.graph.nodes.router_node import router_node
from backend.graph.state import AgentState
from backend.graph.routing.calibration import (
    DevCalibrationExample,
    assert_no_test_leakage,
    build_confidence_buckets,
    calibrate_thresholds_on_dev,
    compute_ece,
    lookup_calibrated_confidence,
)
from backend.graph.routing.embedding_index import (
    EmbeddingIndex,
    abuild_or_get_embedding_index,
    clear_embedding_index_cache,
)
from backend.graph.routing.semantic_router import (
    CLARIFY_ROUTE_MARKER,
    DEFAULT_CLARIFY_OPTIONS,
    EXEMPLARS_PATH,
    LABEL_METADATA,
    SemanticDecision,
    aroute_semantic,
    build_clarify_route_reply,
    compute_exemplars_sha256,
    is_clarify_route_message,
    reset_semantic_router_cache,
)
from backend.rag import embeddings as embeddings_mod
from backend.tools.domain_extractors import _extract_attendance_slots
from benchmark.agent_eval.schema import normalize_utterance
from scripts import agent_eval_gate

router_module = importlib.import_module("backend.graph.nodes.router_node")

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DATASET_PATH = _REPO_ROOT / "benchmark" / "agent-eval-dataset.json"
_INTERNAL_KEYS = frozenset(
    {
        "semantic_top3",
        "semantic_shadow",
        "semantic_decision",
        "clarify_route",
        "clarify_candidates",
    }
)
_EMOJI_RE = re.compile(r"[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0000FE0F\U0000200D]")
_FORBIDDEN_ENGLISH_TOKENS = (
    "retrieve",
    "approval",
    "agent",
    "chat",
    "tool",
    "apply_leave",
    "create_ticket",
    "create_purchase",
    "send_email",
    "query_employee",
    "query_inventory",
    "submit_reimbursement",
    "grant_system_permission",
    "request_it_asset",
)


def _has_emoji(text: str) -> bool:
    if _EMOJI_RE.search(text):
        return True
    return any(unicodedata.category(ch) == "So" for ch in text)


class _FakeAsyncClient:
    def __init__(self) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


class _FakeRouterLLM:
    def __init__(self, response_text: str) -> None:
        self._response_text = response_text
        self.http_async_client = _FakeAsyncClient()
        self.calls: List[Dict[str, Any]] = []

    async def ainvoke(
        self,
        messages: List[BaseMessage],
        config: Any = None,
        **kwargs: Any,
    ) -> AIMessage:
        self.calls.append({"messages": messages, "config": config})
        return AIMessage(content=self._response_text)


@pytest.fixture(autouse=True)
def _isolate_semantic_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_ENABLED", False)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_SHADOW", True)
    monkeypatch.setattr(settings, "ROUTER_CLARIFY_ENABLED", False)
    monkeypatch.setattr(settings, "ROUTER_CLARIFY_CONFIDENCE_THRESHOLD", 0.5)
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "local_fallback")
    clear_cognitive_telemetry()
    reset_semantic_router_cache()
    embeddings_mod.reset_embedding_engine()
    yield
    clear_cognitive_telemetry()
    reset_semantic_router_cache()
    embeddings_mod.reset_embedding_engine()


def _write_synthetic_artifacts(
    tmp_path: Path,
    *,
    tau_hi: float = 0.80,
    tau_lo: float = 0.40,
    delta: float = 0.10,
    provider: str = "mock_emb",
    model: str = "mock-v1",
    dim: int = 3,
    sha_override: Optional[str] = None,
) -> tuple[Path, Path, str]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    exemplars = {
        "tool:apply_leave": ["我想请假一天", "申请年假三天", "下周调休两天"],
        "retrieve": ["报销制度是什么", "年假规定怎么算", "差旅住宿标准"],
    }
    ex_path = tmp_path / "exemplars.json"
    ex_path.write_text(json.dumps(exemplars, ensure_ascii=False), encoding="utf-8")
    ex_sha = compute_exemplars_sha256(ex_path)

    fp = f"{provider}:{model}:{dim}"
    thresholds = {
        "schema_version": "1.0.0",
        "exemplars_sha256": sha_override or ex_sha,
        "active_profile": fp,
        "profiles": {
            fp: {
                "embedding_engine": provider,
                "embedding_model": model,
                "embedding_dim": dim,
                "engine_fingerprint": fp,
                "exemplars_sha256": sha_override or ex_sha,
                "tau_hi": tau_hi,
                "tau_lo": tau_lo,
                "delta": delta,
                "confidence_buckets": [
                    {
                        "min_score": 0.0,
                        "max_score": 0.5,
                        "count": 10,
                        "correct": 4,
                        "precision": 0.4,
                        "calibrated_confidence": 0.4,
                    },
                    {
                        "min_score": 0.5,
                        "max_score": 0.8,
                        "count": 10,
                        "correct": 8,
                        "precision": 0.8,
                        "calibrated_confidence": 0.8,
                    },
                    {
                        "min_score": 0.8,
                        "max_score": 1.0,
                        "count": 10,
                        "correct": 9,
                        "precision": 0.9,
                        "calibrated_confidence": 0.9,
                    },
                ],
            }
        },
    }
    th_path = tmp_path / "thresholds.json"
    th_path.write_text(json.dumps(thresholds, ensure_ascii=False), encoding="utf-8")
    return ex_path, th_path, fp


def _install_mock_embeddings(
    monkeypatch: pytest.MonkeyPatch,
    *,
    vec_map: Dict[str, List[float]],
    query_vec: List[float],
    provider: str = "mock_emb",
    model: str = "mock-v1",
    dim: int = 3,
) -> Dict[str, int]:
    counters = {"batch": 0, "single": 0}
    fp = f"{provider}:{model}:{dim}"

    monkeypatch.setattr(
        embeddings_mod,
        "get_embedding_engine_info",
        lambda: {"provider": provider, "model": model, "dimension": dim, "fingerprint": fp},
    )

    async def _fake_batch(texts: List[str], dim_arg: Optional[int] = None) -> List[List[float]]:
        counters["batch"] += 1
        return [list(vec_map[t]) for t in texts]

    async def _fake_single(text: str, dim_arg: Optional[int] = None) -> List[float]:
        counters["single"] += 1
        return list(query_vec)

    monkeypatch.setattr(embeddings_mod, "aget_embeddings_batch", _fake_batch)
    monkeypatch.setattr(embeddings_mod, "aget_embedding", _fake_single)
    return counters

# ---------------------------------------------------------------------------
# 1. Top-3 mean scoring & margin + LOO
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_embedding_index_top3_mean_margin_and_loo(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    items = [
        ("alpha", "a1"),
        ("alpha", "a2"),
        ("alpha", "a3"),
        ("alpha", "a_outlier"),
        ("beta", "b1"),
        ("beta", "b2"),
        ("beta", "b3"),
    ]
    matrix = [
        [1.0, 0.0, 0.0],
        [0.9, 0.4358899, 0.0],
        [0.8, 0.6, 0.0],
        [0.0, 0.0, 1.0],
        [0.6, 0.8, 0.0],
        [0.5, 0.8660254, 0.0],
        [0.4, 0.9165151, 0.0],
    ]
    index = EmbeddingIndex(
        cache_key=("sha", 3, "mock"),
        engine_fingerprint="mock:v1:3",
        items=items,
        matrix=matrix,
    )
    scores = index.score_labels_top_mean([1.0, 0.0, 0.0], per_label_k=3, top_labels=2)
    assert [s.label for s in scores] == ["alpha", "beta"]
    assert scores[0].score == pytest.approx((1.0 + 0.9 + 0.8) / 3.0, abs=1e-5)
    assert scores[1].score == pytest.approx((0.6 + 0.5 + 0.4) / 3.0, abs=1e-5)

    loo_scores = index.score_labels_top_mean(
        [1.0, 0.0, 0.0],
        per_label_k=3,
        top_labels=2,
        exclude_normalized_text="a1",
    )
    assert loo_scores[0].label == "alpha"
    assert loo_scores[0].score == pytest.approx((0.9 + 0.8 + 0.0) / 3.0, abs=1e-5)

    ex_path, th_path, _ = _write_synthetic_artifacts(tmp_path, tau_hi=0.80, tau_lo=0.40, delta=0.10)
    vec_map = {
        "我想请假一天": [1.0, 0.0, 0.0],
        "申请年假三天": [0.9, 0.4358899, 0.0],
        "下周调休两天": [0.8, 0.6, 0.0],
        "报销制度是什么": [0.6, 0.8, 0.0],
        "年假规定怎么算": [0.5, 0.8660254, 0.0],
        "差旅住宿标准": [0.4, 0.9165151, 0.0],
    }
    _install_mock_embeddings(monkeypatch, vec_map=vec_map, query_vec=[1.0, 0.0, 0.0])
    decision = await aroute_semantic("请假", exemplars_path=ex_path, thresholds_path=th_path)
    assert decision is not None
    assert decision.s1 == pytest.approx(0.9, abs=1e-5)
    assert decision.s2 == pytest.approx(0.5, abs=1e-5)
    assert decision.margin == pytest.approx(0.4, abs=1e-5)
    assert decision.intent == "tool"
    assert decision.tool_hint == "apply_leave"


# ---------------------------------------------------------------------------
# 2. Three-band classification & SemanticDecision properties
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query_vec, expected_status",
    [
        ([1.0, 0.0, 0.0], "hit"),
        ([0.55, 0.0, 0.8351647], "ambiguous"),
        ([0.75, 0.6614378, 0.0], "ambiguous"),
        ([0.0, 0.0, 1.0], "miss"),
    ],
)
async def test_three_band_classification_and_decision_properties(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    query_vec: List[float],
    expected_status: str,
) -> None:
    ex_path, th_path, fp = _write_synthetic_artifacts(tmp_path, tau_hi=0.70, tau_lo=0.40, delta=0.15)
    vec_map = {
        "我想请假一天": [1.0, 0.0, 0.0],
        "申请年假三天": [1.0, 0.0, 0.0],
        "下周调休两天": [1.0, 0.0, 0.0],
        "报销制度是什么": [0.0, 1.0, 0.0],
        "年假规定怎么算": [0.0, 1.0, 0.0],
        "差旅住宿标准": [0.0, 1.0, 0.0],
    }
    _install_mock_embeddings(monkeypatch, vec_map=vec_map, query_vec=query_vec)

    decision = await aroute_semantic("测试查询", exemplars_path=ex_path, thresholds_path=th_path)
    assert decision is not None
    assert decision.status == expected_status
    assert decision.band == decision.status
    assert decision.score == decision.s1
    assert decision.candidates == decision.top3_labels
    assert decision.engine_fingerprint == fp

    shadow = decision.to_shadow_dict()
    encoded = json.dumps(shadow, ensure_ascii=False)
    assert json.loads(encoded)["status"] == expected_status
    assert set(shadow.keys()) == {
        "status",
        "label",
        "intent",
        "tool_hint",
        "s1",
        "s2",
        "margin",
        "calibrated_confidence",
        "top3_labels",
        "top3_zh_labels",
        "engine_fingerprint",
        "latency_ms",
    }


# ---------------------------------------------------------------------------
# 3. Cache key invalidation & profile mismatch
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cache_key_invalidation_and_profile_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    clear_embedding_index_cache()
    state: Dict[str, Any] = {"provider": "prov_a", "model": "model-1", "dim": 3}

    monkeypatch.setattr(
        embeddings_mod,
        "get_embedding_engine_info",
        lambda: {
            "provider": state["provider"],
            "model": state["model"],
            "dimension": state["dim"],
            "fingerprint": f"{state['provider']}:{state['model']}:{state['dim']}",
        },
    )

    calls = 0

    async def _fake_batch(texts: List[str], dim_arg: Optional[int] = None) -> List[List[float]]:
        nonlocal calls
        calls += 1
        d = int(state["dim"])
        return [[1.0] + [0.0] * (d - 1) for _ in texts]

    monkeypatch.setattr(embeddings_mod, "aget_embeddings_batch", _fake_batch)

    exemplars = {"chat": ["你好", "早上好"]}
    idx1 = await abuild_or_get_embedding_index(exemplars, content_sha256="sha_1")
    idx1_cached = await abuild_or_get_embedding_index(exemplars, content_sha256="sha_1")
    assert idx1 is not None and idx1 is idx1_cached
    assert calls == 1

    idx2 = await abuild_or_get_embedding_index(exemplars, content_sha256="sha_2")
    assert idx2 is not None and idx2 is not idx1
    assert idx2.cache_key == ("sha_2", 3, "prov_a")
    assert calls == 2

    state["dim"] = 4
    idx3 = await abuild_or_get_embedding_index(exemplars, content_sha256="sha_2")
    assert idx3 is not None and idx3 is not idx2
    assert idx3.cache_key == ("sha_2", 4, "prov_a")
    assert calls == 3

    state["provider"] = "prov_b"
    idx4 = await abuild_or_get_embedding_index(exemplars, content_sha256="sha_2")
    assert idx4 is not None and idx4 is not idx3
    assert idx4.cache_key == ("sha_2", 4, "prov_b")
    assert calls == 4

    vec_map = {
        "我想请假一天": [1.0, 0.0, 0.0],
        "申请年假三天": [1.0, 0.0, 0.0],
        "下周调休两天": [1.0, 0.0, 0.0],
        "报销制度是什么": [0.0, 1.0, 0.0],
        "年假规定怎么算": [0.0, 1.0, 0.0],
        "差旅住宿标准": [0.0, 1.0, 0.0],
    }
    _install_mock_embeddings(monkeypatch, vec_map=vec_map, query_vec=[1.0, 0.0, 0.0])

    ex_bad_sha, th_bad_sha, _ = _write_synthetic_artifacts(tmp_path / "sha", sha_override="0" * 64)
    assert await aroute_semantic("请假", exemplars_path=ex_bad_sha, thresholds_path=th_bad_sha) is None

    ex_dim, th_dim, _ = _write_synthetic_artifacts(tmp_path / "dim", dim=8)
    assert await aroute_semantic("请假", exemplars_path=ex_dim, thresholds_path=th_dim) is None

    ex_eng, th_eng, _ = _write_synthetic_artifacts(tmp_path / "eng", provider="other_engine")
    assert await aroute_semantic("请假", exemplars_path=ex_eng, thresholds_path=th_eng) is None

# ---------------------------------------------------------------------------
# 4. Zero test-set leakage & exemplars hygiene
# ---------------------------------------------------------------------------


def test_exemplars_zero_test_leakage_and_hygiene() -> None:
    exemplars = json.loads(EXEMPLARS_PATH.read_text(encoding="utf-8"))
    assert isinstance(exemplars, dict)
    assert len(exemplars) == 20
    assert set(exemplars.keys()) == set(LABEL_METADATA.keys())

    for label, utterances in exemplars.items():
        assert isinstance(utterances, list)
        assert len(utterances) >= 12, f"{label} has only {len(utterances)} exemplars"
        for idx, text in enumerate(utterances):
            assert isinstance(text, str) and text.strip(), f"Empty exemplar at {label}[{idx}]"
            assert not _has_emoji(text), f"Emoji detected at {label}[{idx}]: {text!r}"

    dataset = json.loads(_DATASET_PATH.read_text(encoding="utf-8"))
    test_raw: set[str] = set()
    test_norm: set[str] = set()
    seen_sets: set[str] = set()
    for sample in dataset["samples"]:
        if sample.get("split") != "test":
            continue
        seen_sets.add(str(sample.get("set") or ""))
        for turn in sample.get("turns", []):
            user_text = turn.get("user")
            if isinstance(user_text, str) and user_text.strip():
                test_raw.add(user_text.strip())
                test_norm.add(normalize_utterance(user_text))

    assert {"routing", "multi_turn", "trajectory", "cross_session"}.issubset(seen_sets)

    for label, utterances in exemplars.items():
        for idx, text in enumerate(utterances):
            assert text.strip() not in test_raw, f"Raw test leak at {label}[{idx}]: {text!r}"
            assert normalize_utterance(text) not in test_norm, (
                f"Normalized test leak at {label}[{idx}]: {text!r}"
            )

    assert_no_test_leakage(exemplars, _DATASET_PATH)
    sample_test_utterance = next(iter(test_raw))
    with pytest.raises(ValueError, match="leakage"):
        assert_no_test_leakage({"chat": [f"  {sample_test_utterance}！  "]}, _DATASET_PATH)


# ---------------------------------------------------------------------------
# 5. Embedding service unavailability / exception fail-open
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_embedding_failure_fails_open_without_raising(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    ex_path, th_path, _ = _write_synthetic_artifacts(tmp_path)

    def _boom_info() -> Dict[str, Any]:
        raise RuntimeError("embedding engine offline")

    monkeypatch.setattr(embeddings_mod, "get_embedding_engine_info", _boom_info)
    assert await aroute_semantic("请假", exemplars_path=ex_path, thresholds_path=th_path) is None

    reset_semantic_router_cache()
    monkeypatch.setattr(
        embeddings_mod,
        "get_embedding_engine_info",
        lambda: {"provider": "mock_emb", "model": "mock-v1", "dimension": 3, "fingerprint": "mock_emb:mock-v1:3"},
    )

    async def _boom_batch(texts: List[str], dim_arg: Optional[int] = None) -> List[List[float]]:
        raise TimeoutError("batch embed timeout")

    monkeypatch.setattr(embeddings_mod, "aget_embeddings_batch", _boom_batch)
    assert await aroute_semantic("请假", exemplars_path=ex_path, thresholds_path=th_path) is None

    reset_semantic_router_cache()
    vec_map = {
        "我想请假一天": [1.0, 0.0, 0.0],
        "申请年假三天": [1.0, 0.0, 0.0],
        "下周调休两天": [1.0, 0.0, 0.0],
        "报销制度是什么": [0.0, 1.0, 0.0],
        "年假规定怎么算": [0.0, 1.0, 0.0],
        "差旅住宿标准": [0.0, 1.0, 0.0],
    }

    async def _ok_batch(texts: List[str], dim_arg: Optional[int] = None) -> List[List[float]]:
        return [list(vec_map[t]) for t in texts]

    async def _boom_single(text: str, dim_arg: Optional[int] = None) -> List[float]:
        raise ConnectionError("network down")

    monkeypatch.setattr(embeddings_mod, "aget_embeddings_batch", _ok_batch)
    monkeypatch.setattr(embeddings_mod, "aget_embedding", _boom_single)
    assert await aroute_semantic("请假", exemplars_path=ex_path, thresholds_path=th_path) is None

    async def _bad_vec(text: str, dim_arg: Optional[int] = None) -> List[float]:
        return [float("nan"), 0.0, 0.0]

    monkeypatch.setattr(embeddings_mod, "aget_embedding", _bad_vec)
    assert await aroute_semantic("请假", exemplars_path=ex_path, thresholds_path=th_path) is None

    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_ENABLED", True)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_SHADOW", False)
    res = await router_node({"messages": [HumanMessage(content="随便聊点轻松的话题吧")]})
    assert res["intent"] in {"chat", "retrieve", "tool", "approval", "agent"}
    assert res["metadata"].get("routing_method") != "semantic_router"


# ---------------------------------------------------------------------------
# 6. Confidence bucket calibration & ECE
# ---------------------------------------------------------------------------


def test_confidence_bucket_calibration_and_ece() -> None:
    scores = [0.2] * 10 + [0.6] * 10 + [0.95] * 10
    correct = ([True] * 2 + [False] * 8) + ([True] * 6 + [False] * 4) + ([True] * 10)

    buckets = build_confidence_buckets(scores, correct, n_bins=5)
    assert lookup_calibrated_confidence(0.2, buckets) == pytest.approx(0.2, abs=1e-6)
    assert lookup_calibrated_confidence(0.6, buckets) == pytest.approx(0.6, abs=1e-6)
    assert lookup_calibrated_confidence(0.95, buckets) == pytest.approx(1.0, abs=1e-6)
    assert lookup_calibrated_confidence(0.45, buckets) in {0.2, 0.6}
    assert lookup_calibrated_confidence(0.5, [], fallback=0.42) == pytest.approx(0.42, abs=1e-6)

    const_ece = compute_ece([0.90] * len(correct), correct, n_bins=10)
    cal_confs = [lookup_calibrated_confidence(s, buckets) for s in scores]
    cal_ece = compute_ece(cal_confs, correct, n_bins=10)
    assert cal_ece < const_ece
    assert cal_ece == pytest.approx(0.0, abs=1e-6)

    items = [("tool:apply_leave", f"请假{i}") for i in range(3)] + [
        ("retrieve", f"制度{i}") for i in range(3)
    ]
    matrix = [[1.0, 0.0], [0.98, 0.199], [0.96, 0.28], [0.0, 1.0], [0.199, 0.98], [0.28, 0.96]]
    index = EmbeddingIndex(
        cache_key=("sha", 2, "mock"),
        engine_fingerprint="mock:v1:2",
        items=items,
        matrix=matrix,
    )
    dev_examples = [
        DevCalibrationExample(f"d{i}", f"样本{i}", f"样本{i}", "tool", "apply_leave", "tool:apply_leave")
        for i in range(5)
    ] + [
        DevCalibrationExample(f"r{i}", f"制度问{i}", f"制度问{i}", "retrieve", None, "retrieve")
        for i in range(5)
    ]
    qvecs = [[1.0, 0.0]] * 5 + [[0.0, 1.0]] * 5
    profile = calibrate_thresholds_on_dev(
        index,
        dev_examples,
        qvecs,
        label_metadata=LABEL_METADATA,
        min_precision=0.98,
        min_hits=5,
    )
    assert profile["confidence_buckets"]
    metrics = profile["calibration_metrics"]
    assert metrics["hit_count"] == 10
    assert metrics["ece_calibrated"] <= metrics["ece_constant"]

# ---------------------------------------------------------------------------
# 7. router_node Tier 1.5 integration: priority lock, shadow, active, stale keys
# ---------------------------------------------------------------------------


def _make_fake_decision(
    *,
    status: str = "hit",
    label: str = "tool:apply_leave",
    intent: str = "tool",
    tool_hint: Optional[str] = "apply_leave",
    s1: float = 0.88,
    s2: float = 0.42,
    conf: float = 0.91,
    top3_labels: Sequence[str] = ("tool:apply_leave", "retrieve", "chat"),
    top3_zh: Sequence[str] = ("提交请假与休假申请", "查询企业制度与规章", "日常对话与通用咨询"),
) -> SemanticDecision:
    return SemanticDecision(
        status=status,  # type: ignore[arg-type]
        label=label,
        intent=intent,
        tool_hint=tool_hint,
        s1=s1,
        s2=s2,
        margin=s1 - s2,
        calibrated_confidence=conf,
        top3_labels=tuple(top3_labels),
        top3_zh_labels=tuple(top3_zh),
        engine_fingerprint="mock_emb:mock-v1:3",
        latency_ms=1.25,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "state",
    [
        {"messages": [HumanMessage(content="任意问题")], "metadata": {"override_intent": "chat"}},
        {"messages": [HumanMessage(content="/kb 差旅报销标准")]},
        {"messages": [HumanMessage(content="@hr_policy 年假规定")]},
        {
            "messages": [
                HumanMessage(content="我想请假"),
                AIMessage(content="请问您计划请假几天或从哪天开始休假？"),
                HumanMessage(content="明天休一天"),
            ],
            "metadata": {"pending_slot_tool": "apply_leave"},
        },
        {"messages": [HumanMessage(content="帮我申请采购 3 台显示器，单价 2000 元")]},
        {"messages": [HumanMessage(content="超过5000元的采购审批需要谁签字？")]},
    ],
)
async def test_router_tier_1_5_priority_lock(
    monkeypatch: pytest.MonkeyPatch,
    state: Dict[str, Any],
) -> None:
    called = False

    async def _should_not_be_called(query: str, **kwargs: Any) -> SemanticDecision:
        nonlocal called
        called = True
        return _make_fake_decision()

    monkeypatch.setattr(router_module, "aroute_semantic", _should_not_be_called)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_ENABLED", True)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_SHADOW", False)

    res = await router_node(cast(AgentState, state))
    assert called is False
    assert res["metadata"].get("routing_method") != "semantic_router"


@pytest.mark.asyncio
async def test_router_shadow_mode_zero_behavior_diff(monkeypatch: pytest.MonkeyPatch) -> None:
    ambiguous_query = "这件事回头怎么推进比较合适"
    fake_dec = _make_fake_decision(
        status="hit",
        label="tool:apply_leave",
        intent="tool",
        tool_hint="apply_leave",
        conf=0.93,
    )

    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_ENABLED", False)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_SHADOW", True)
    clear_cognitive_telemetry()
    off_res = await router_node({"messages": [HumanMessage(content=ambiguous_query)]})
    off_tier_map = {item["tier"]: item["count"] for item in get_cognitive_telemetry_snapshot()["routing"]["by_tier"]}

    async def _fake_route(query: str, **kwargs: Any) -> SemanticDecision:
        return fake_dec

    monkeypatch.setattr(router_module, "aroute_semantic", _fake_route)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_ENABLED", True)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_SHADOW", True)
    clear_cognitive_telemetry()
    shadow_res = await router_node({"messages": [HumanMessage(content=ambiguous_query)]})
    shadow_tier_map = {item["tier"]: item["count"] for item in get_cognitive_telemetry_snapshot()["routing"]["by_tier"]}

    assert shadow_res["intent"] == off_res["intent"]
    assert shadow_res["metadata"].get("tool_hint") == off_res["metadata"].get("tool_hint")
    assert shadow_tier_map == off_tier_map
    assert shadow_res["metadata"].get("routing_method") == off_res["metadata"].get("routing_method")
    assert shadow_res["metadata"].get("routing_confidence") == off_res["metadata"].get(
        "routing_confidence"
    )
    assert shadow_res["metadata"].get("semantic_shadow") == fake_dec.to_shadow_dict()
    assert "semantic_decision" not in shadow_res["metadata"]

    fake_llm = _FakeRouterLLM(
        '{"intent":"chat","secondary_intent":null,"tool_hint":null,"confidence":0.85,"reason":"ok"}'
    )
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", True)
    monkeypatch.setattr(router_module, "get_router_llm", lambda **kw: fake_llm)
    await router_node({"messages": [HumanMessage(content=ambiguous_query)]})
    assert fake_llm.calls
    human_msg = fake_llm.calls[0]["messages"][1]
    assert "【语义候选参考】" not in str(human_msg.content)


@pytest.mark.asyncio
async def test_router_active_hit_and_ambiguous_prompt_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ambiguous_query = "这件事回头怎么推进比较合适"
    hit_dec = _make_fake_decision(
        status="hit",
        label="tool:apply_leave",
        intent="tool",
        tool_hint="apply_leave",
        conf=0.87,
    )

    async def _return_hit(query: str, **kwargs: Any) -> SemanticDecision:
        return hit_dec

    monkeypatch.setattr(router_module, "aroute_semantic", _return_hit)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_ENABLED", True)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_SHADOW", False)

    clear_cognitive_telemetry()
    hit_res = await router_node({"messages": [HumanMessage(content=ambiguous_query)]})
    hit_tiers = {item["tier"]: item["count"] for item in get_cognitive_telemetry_snapshot()["routing"]["by_tier"]}
    assert hit_res["intent"] == "tool"
    assert hit_res["metadata"]["tool_hint"] == "apply_leave"
    assert hit_tiers.get("tier_1_5_semantic") == 1
    assert hit_res["metadata"]["routing_method"] == "semantic_router"
    assert hit_res["metadata"]["routing_confidence"] == pytest.approx(0.87, abs=1e-6)
    assert hit_res["metadata"]["semantic_top3"] == list(hit_dec.top3_zh_labels)
    assert hit_res["metadata"]["semantic_decision"] == hit_dec.to_shadow_dict()

    sys_prompt_before = hashlib.sha256(
        router_module._ROUTER_SYSTEM_PROMPT.encode("utf-8")
    ).hexdigest()
    amb_dec = _make_fake_decision(
        status="ambiguous",
        label="retrieve",
        intent="retrieve",
        tool_hint=None,
        s1=0.58,
        s2=0.55,
        conf=0.72,
    )

    async def _return_amb(query: str, **kwargs: Any) -> SemanticDecision:
        return amb_dec

    fake_llm = _FakeRouterLLM(
        '{"intent":"retrieve","secondary_intent":null,"tool_hint":null,"confidence":0.82,"reason":"ok"}'
    )
    monkeypatch.setattr(router_module, "aroute_semantic", _return_amb)
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", True)
    monkeypatch.setattr(router_module, "get_router_llm", lambda **kw: fake_llm)

    amb_res = await router_node({"messages": [HumanMessage(content=ambiguous_query)]})
    assert amb_res["intent"] == "retrieve"
    assert amb_res["metadata"]["routing_method"] == "llm_contextual"
    assert fake_llm.calls
    sys_msg, human_msg = fake_llm.calls[0]["messages"]
    assert hashlib.sha256(str(sys_msg.content).encode("utf-8")).hexdigest() == sys_prompt_before
    assert "【语义候选参考】" not in str(sys_msg.content)
    assert "【语义候选参考】" in str(human_msg.content)
    assert "提交请假与休假申请" in str(human_msg.content)


@pytest.mark.asyncio
async def test_router_tier_1_5_purchase_amount_vetoes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tier 1.5 must respect the 5000 RMB threshold in both directions."""
    # (a) Sub-5000 purchase must veto Tier 1.5 'approval' hit -> falls through to create_purchase
    approval_hit = _make_fake_decision(
        status="hit",
        label="approval",
        intent="approval",
        tool_hint=None,
        s1=0.362,
        s2=0.282,
        conf=0.98,
    )

    async def _return_approval(query: str, **kwargs: Any) -> SemanticDecision:
        return approval_hit

    monkeypatch.setattr(router_module, "aroute_semantic", _return_approval)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_ENABLED", True)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_SHADOW", False)

    small_res = await router_node(
        {"messages": [HumanMessage(content="帮我申请采购 2 台显示器，单价 1800 元")]}
    )
    assert small_res["intent"] == "tool"
    assert small_res["metadata"].get("tool_hint") == "create_purchase"
    assert small_res["metadata"].get("routing_method") != "semantic_router"

    # (b) Belt-and-suspenders: Tier 1.5 'tool:create_purchase' hit must be vetoed when amount > 5000
    purchase_hit = _make_fake_decision(
        status="hit",
        label="tool:create_purchase",
        intent="tool",
        tool_hint="create_purchase",
        s1=0.88,
        s2=0.40,
        conf=0.99,
    )

    async def _return_purchase(query: str, **kwargs: Any) -> SemanticDecision:
        return purchase_hit

    monkeypatch.setattr(router_module, "aroute_semantic", _return_purchase)
    monkeypatch.setattr(router_module, "_detect_approval_intent", lambda *args, **kwargs: (False, False))

    large_res = await router_node(
        {"messages": [HumanMessage(content="帮我申请采购 3 台显示器，单价 2000 元")]}
    )
    assert large_res["metadata"].get("routing_method") != "semantic_router"
    assert large_res["metadata"].get("tool_hint") != "create_purchase"


@pytest.mark.asyncio
async def test_hit_confidence_buckets_vs_all_buckets_and_fallback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """hit uses hit_confidence_buckets; non-hit and missing hit_buckets fall back to confidence_buckets."""
    ex_path, th_path, fp = _write_synthetic_artifacts(tmp_path, tau_hi=0.70, tau_lo=0.40, delta=0.15)
    th_data = json.loads(th_path.read_text(encoding="utf-8"))
    th_data["profiles"][fp]["confidence_buckets"] = [
        {
            "min_score": 0.0,
            "max_score": 0.7,
            "count": 10,
            "correct": 5,
            "precision": 0.5,
            "calibrated_confidence": 0.51,
        },
        {
            "min_score": 0.7,
            "max_score": 1.0,
            "count": 10,
            "correct": 7,
            "precision": 0.7,
            "calibrated_confidence": 0.73,
        },
    ]
    th_data["profiles"][fp]["hit_confidence_buckets"] = [
        {
            "min_score": 0.7,
            "max_score": 1.0,
            "count": 10,
            "correct": 10,
            "precision": 1.0,
            "calibrated_confidence": 0.985,
        },
    ]
    th_path.write_text(json.dumps(th_data, ensure_ascii=False), encoding="utf-8")

    vec_map = {
        "我想请假一天": [1.0, 0.0, 0.0],
        "申请年假三天": [1.0, 0.0, 0.0],
        "下周调休两天": [1.0, 0.0, 0.0],
        "报销制度是什么": [0.0, 1.0, 0.0],
        "年假规定怎么算": [0.0, 1.0, 0.0],
        "差旅住宿标准": [0.0, 1.0, 0.0],
    }

    # (a) status == "hit" -> uses hit_confidence_buckets (0.985)
    _install_mock_embeddings(monkeypatch, vec_map=vec_map, query_vec=[1.0, 0.0, 0.0])
    hit_dec = await aroute_semantic("请假", exemplars_path=ex_path, thresholds_path=th_path)
    assert hit_dec is not None and hit_dec.status == "hit"
    assert hit_dec.calibrated_confidence == pytest.approx(0.985, abs=1e-6)

    # (b) status == "ambiguous" with high s1=0.75 (small margin) -> uses confidence_buckets (0.73)
    _install_mock_embeddings(monkeypatch, vec_map=vec_map, query_vec=[0.75, 0.6614378, 0.0])
    amb_dec = await aroute_semantic("请假", exemplars_path=ex_path, thresholds_path=th_path)
    assert amb_dec is not None and amb_dec.status == "ambiguous"
    assert amb_dec.calibrated_confidence == pytest.approx(0.73, abs=1e-6)

    # (c) hit_confidence_buckets omitted -> hit falls back to confidence_buckets (0.73)
    th_no_hit = tmp_path / "thresholds_no_hit.json"
    del th_data["profiles"][fp]["hit_confidence_buckets"]
    th_no_hit.write_text(json.dumps(th_data, ensure_ascii=False), encoding="utf-8")
    _install_mock_embeddings(monkeypatch, vec_map=vec_map, query_vec=[1.0, 0.0, 0.0])
    fallback_dec = await aroute_semantic("请假", exemplars_path=ex_path, thresholds_path=th_no_hit)
    assert fallback_dec is not None and fallback_dec.status == "hit"
    assert fallback_dec.calibrated_confidence == pytest.approx(0.73, abs=1e-6)


@pytest.mark.asyncio
async def test_router_clears_stale_internal_metadata() -> None:
    stale_meta = {
        "semantic_top3": ["旧候选"],
        "semantic_shadow": {"status": "hit"},
        "semantic_decision": {"status": "hit"},
        "clarify_route": True,
        "clarify_candidates": ["旧选项"],
    }
    res = await router_node(
        {
            "messages": [HumanMessage(content="你好")],
            "metadata": stale_meta,
        }
    )
    for key in _INTERNAL_KEYS:
        assert key not in res["metadata"], f"Stale key leaked: {key}"

# ---------------------------------------------------------------------------
# 8. Clarification exit & consecutive hard cap (max 1) + generate_node reply
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw_llm_output",
    [
        '{"intent":"retrieve","secondary_intent":null,"tool_hint":null,"confidence":0.35,"reason":"unsure"}',
        "NOT VALID JSON {{{",
    ],
)
async def test_clarify_route_triggers_and_enforces_consecutive_cap(
    monkeypatch: pytest.MonkeyPatch,
    raw_llm_output: str,
) -> None:
    query = "这个事怎么弄一下比较好"
    fake_llm = _FakeRouterLLM(raw_llm_output)
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", True)
    monkeypatch.setattr(settings, "ROUTER_CLARIFY_ENABLED", True)
    monkeypatch.setattr(router_module, "get_router_llm", lambda **kw: fake_llm)

    clear_cognitive_telemetry()
    first = await router_node({"messages": [HumanMessage(content=query)]})
    first_snap = get_cognitive_telemetry_snapshot(limit=5)["routing"]
    first_tiers = {item["tier"]: item["count"] for item in first_snap["by_tier"]}
    assert first["intent"] == "chat"
    assert first["metadata"]["routing_method"] == "llm_clarify_route"
    assert first_tiers.get("tier_2_llm") == 1
    assert first["metadata"]["clarify_route"] is True
    assert first_snap["llm_fallback_count"] == 0
    assert first_snap["recent_decisions"][0]["fallback_triggered"] is False
    cands = first["metadata"].get("clarify_candidates")
    assert isinstance(cands, list) and 1 <= len(cands) <= 2

    second_meta = await router_node(
        {
            "messages": [HumanMessage(content=query)],
            "metadata": {"clarify_route": True},
        }
    )
    assert second_meta["metadata"]["routing_method"] != "llm_clarify_route"
    assert "clarify_route" not in second_meta["metadata"]

    second_msg = await router_node(
        {
            "messages": [
                HumanMessage(content="上一轮模糊提问"),
                AIMessage(content=f"{CLARIFY_ROUTE_MARKER}您是想查询企业制度与规章，还是提交报修或运维工单？"),
                HumanMessage(content=query),
            ]
        }
    )
    assert second_msg["metadata"]["routing_method"] != "llm_clarify_route"
    assert "clarify_route" not in second_msg["metadata"]


@pytest.mark.asyncio
async def test_generate_node_clarify_reply_clean_chinese_and_static_prompts() -> None:
    before_chat_prompt = STATIC_GENERATE_CHAT_SYSTEM_PROMPT
    raw_reply = build_clarify_route_reply(["retrieve", "tool:apply_leave", "bad_ascii", "提醒🎉"])
    assert raw_reply.startswith(CLARIFY_ROUTE_MARKER)
    assert is_clarify_route_message(raw_reply)
    assert "查询企业制度与规章" in raw_reply
    assert "提交请假与休假申请" in raw_reply
    assert not _has_emoji(raw_reply)
    for token in _FORBIDDEN_ENGLISH_TOKENS:
        assert token not in raw_reply.lower()

    fallback_reply = build_clarify_route_reply(["unknown_tag", "create_ticket", "🎉"])
    for opt in DEFAULT_CLARIFY_OPTIONS:
        assert opt in fallback_reply

    out = await generate_node(
        {
            "messages": [HumanMessage(content="这个怎么弄")],
            "intent": "chat",
            "context": [],
            "metadata": {
                "clarify_route": True,
                "clarify_candidates": ["retrieve", "tool:apply_leave", "approval", "create_ticket"],
            },
        }
    )
    answer = str(out["messages"][0].content)
    assert answer.startswith(CLARIFY_ROUTE_MARKER)
    assert "查询企业制度与规章" in answer
    assert "提交请假与休假申请" in answer
    assert not _has_emoji(answer)
    for token in _FORBIDDEN_ENGLISH_TOKENS:
        assert token not in answer.lower()
    assert resolve_generate_system_prompt("chat") == before_chat_prompt


# ---------------------------------------------------------------------------
# 9. WebSocket internal metadata zero-leakage & metrics tier label
# ---------------------------------------------------------------------------


def test_ws_internal_metadata_zero_leakage_and_metrics_label() -> None:
    assert _INTERNAL_KEYS.issubset(_INTERNAL_WS_METADATA_KEYS)

    dirty_meta = {
        "answer_kind": "chat",
        "thread_id": "t-123",
        "semantic_top3": ["查询企业制度与规章"],
        "semantic_shadow": {"status": "hit", "s1": 0.91},
        "semantic_decision": {"status": "ambiguous"},
        "clarify_route": True,
        "clarify_candidates": ["查询企业制度与规章"],
    }
    cleaned = strip_internal_ws_metadata(dirty_meta)
    assert cleaned == {"answer_kind": "chat", "thread_id": "t-123"}

    complete_payload = {
        "type": "complete",
        "thread_id": "t-123",
        "session_id": "s-1",
        "request_id": "r-1",
        "final_answer": "您好，请问具体想了解哪方面？",
        "current_step": "completed",
        "message_id": "m-1",
        "answer_kind": cleaned.get("answer_kind"),
    }
    raw_json = json.dumps(complete_payload, ensure_ascii=False)
    for key in _INTERNAL_KEYS:
        assert key not in raw_json

    assert ("tier_1_5_semantic", "语义向量路由") in _TIER_LABELS


# ---------------------------------------------------------------------------
# 10. runtime_config 5-point sync round-trip
# ---------------------------------------------------------------------------


def test_runtime_config_five_point_sync_round_trip(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    target_keys = ("semantic_router_enabled", "semantic_router_shadow", "router_clarify_enabled")
    for key in target_keys:
        assert key in runtime_config_mod.WHITELIST_KEYS
        assert key in runtime_config_mod._BASELINE
        assert key in runtime_config_mod.RuntimeConfigValues.model_fields

    monkeypatch.setattr(runtime_config_mod, "RUNTIME_CONFIG_PATH", tmp_path / "runtime_config.json")
    orig_enabled = settings.SEMANTIC_ROUTER_ENABLED
    orig_shadow = settings.SEMANTIC_ROUTER_SHADOW
    orig_clarify = settings.ROUTER_CLARIFY_ENABLED
    orig_updated_at = runtime_config_mod._META.updated_at
    orig_updated_by = runtime_config_mod._META.updated_by

    try:
        updated = runtime_config_mod.update_runtime_config(
            {
                "semantic_router_enabled": True,
                "semantic_router_shadow": False,
                "router_clarify_enabled": True,
            },
            updated_by="pytest",
        )
        assert updated.semantic_router_enabled is True
        assert updated.semantic_router_shadow is False
        assert updated.router_clarify_enabled is True
        assert settings.SEMANTIC_ROUTER_ENABLED is True
        assert settings.SEMANTIC_ROUTER_SHADOW is False
        assert settings.ROUTER_CLARIFY_ENABLED is True

        fetched = runtime_config_mod.get_runtime_config()
        assert fetched.semantic_router_enabled is True
        assert fetched.semantic_router_shadow is False
        assert fetched.router_clarify_enabled is True

        restored = runtime_config_mod.reset_runtime_config(updated_by="pytest")
        assert restored.semantic_router_enabled is False
        assert restored.semantic_router_shadow is True
        assert restored.router_clarify_enabled is False
    finally:
        settings.SEMANTIC_ROUTER_ENABLED = orig_enabled
        settings.SEMANTIC_ROUTER_SHADOW = orig_shadow
        settings.ROUTER_CLARIFY_ENABLED = orig_clarify
        runtime_config_mod._META.updated_at = orig_updated_at
        runtime_config_mod._META.updated_by = orig_updated_by


# ---------------------------------------------------------------------------
# 11. mt-sim-005 regression: empty turns in _extract_attendance_slots
# ---------------------------------------------------------------------------


def test_mt_sim_005_empty_turns_attendance_slots_no_index_error() -> None:
    res_initial = _extract_attendance_slots([], is_followup=False)
    res_followup = _extract_attendance_slots([], is_followup=True)
    assert isinstance(res_initial, dict)
    assert isinstance(res_followup, dict)


# ---------------------------------------------------------------------------
# 12. agent_eval_gate.py --shadow-compare pass & fail
# ---------------------------------------------------------------------------


def test_agent_eval_gate_shadow_compare_pass_and_fail(tmp_path: Path) -> None:
    base = {
        "dataset_sha256": "abc123",
        "overall": {"accuracy": 0.70},
    }
    off_results = {
        "dataset_sha256": "abc123",
        "overall": {"accuracy": 0.70},
        "turn_routes": {
            "s1#0": {
                "intent": "retrieve",
                "tool_hint": None,
                "tier": "tier_1_guard",
                "routing_method": "deterministic_guard",
                "blocked": False,
            },
            "s2#0": {
                "intent": "tool",
                "tool_hint": "apply_leave",
                "tier": "tier_3_fallback",
                "routing_method": "fallback_contextual_rules",
                "blocked": False,
            },
        },
    }
    shadow_ok = json.loads(json.dumps(off_results))
    shadow_bad = json.loads(json.dumps(off_results))
    shadow_bad["turn_routes"]["s2#0"]["tier"] = "tier_1_5_semantic"
    shadow_bad["turn_routes"]["s2#0"]["routing_method"] = "semantic_router"

    base_path = tmp_path / "base.json"
    off_path = tmp_path / "off.json"
    ok_path = tmp_path / "shadow_ok.json"
    bad_path = tmp_path / "shadow_bad.json"
    base_path.write_text(json.dumps(base), encoding="utf-8")
    off_path.write_text(json.dumps(off_results), encoding="utf-8")
    ok_path.write_text(json.dumps(shadow_ok), encoding="utf-8")
    bad_path.write_text(json.dumps(shadow_bad), encoding="utf-8")

    pass_rc = agent_eval_gate.main(
        [
            "--baseline",
            str(base_path),
            "--results",
            str(ok_path),
            "--shadow-compare",
            str(off_path),
            "--json-out",
            str(tmp_path / "pass_report.json"),
        ]
    )
    assert pass_rc == 0
    pass_report = json.loads((tmp_path / "pass_report.json").read_text(encoding="utf-8"))
    assert pass_report["passed"] is True
    assert any(c["metric"] == "shadow_zero_diff" and c["passed"] for c in pass_report["checks"])

    fail_rc = agent_eval_gate.main(
        [
            "--baseline",
            str(base_path),
            "--results",
            str(bad_path),
            "--shadow-compare",
            str(off_path),
            "--json-out",
            str(tmp_path / "fail_report.json"),
        ]
    )
    assert fail_rc == 1
    fail_report = json.loads((tmp_path / "fail_report.json").read_text(encoding="utf-8"))
    assert fail_report["passed"] is False
    assert any(c["metric"] == "shadow_zero_diff" and not c["passed"] for c in fail_report["checks"])

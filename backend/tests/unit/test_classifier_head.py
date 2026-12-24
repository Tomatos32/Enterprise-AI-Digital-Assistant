"""Unit tests for pure-numpy ClassifierHead, pluggable semantic scorer, and 3x consensus distiller."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pytest

from backend.api.v1.chat_ws import _INTERNAL_WS_METADATA_KEYS, strip_internal_ws_metadata
from backend.core.config import settings
import backend.core.runtime_config as runtime_config_mod
from backend.graph.routing.classifier_head import (
    HEADS_ROOT_DIR,
    apply_temperature_softmax,
    clear_classifier_head_cache,
    load_classifier_head,
    save_classifier_head,
    slugify_engine_fingerprint,
)
from backend.graph.routing.semantic_router import (
    LABEL_METADATA,
    aroute_semantic,
    reset_semantic_router_cache,
)
from backend.rag import embeddings as embeddings_mod
from scripts.route_distill.label_with_llm import label_records_with_consensus
from scripts.route_distill.train_head import fit_temperature_scaling


def _make_engine_info(
    provider: str = "fake",
    model: str = "unit-model",
    dim: int = 4,
) -> dict[str, Any]:
    return {
        "provider": provider,
        "model": model,
        "dimension": dim,
        "fingerprint": f"{provider}:{model}:{dim}",
    }


def _write_dummy_head(
    base_dir: Path,
    *,
    version: str = "v1",
    engine: str = "fake",
    model: str = "unit-model",
    dim: int = 4,
    labels: Optional[list[str]] = None,
    eligible: bool = True,
    temperature: float = 1.0,
    model_type: str = "linear_softmax",
    dominant_idx: int = 0,
    flat: bool = False,
) -> Path:
    lbls = labels or ["chat", "retrieve", "tool:create_ticket"]
    fp = f"{engine}:{model}:{dim}"
    out_dir = base_dir if flat else (base_dir / slugify_engine_fingerprint(fp) / version)
    num_c = len(lbls)
    mean: np.ndarray = np.zeros((dim,), dtype=np.float32)
    if model_type == "linear_softmax":
        w: np.ndarray = np.zeros((dim, num_c), dtype=np.float32)
        b: np.ndarray = np.full((num_c,), -2.0, dtype=np.float32)
        b[dominant_idx] = 4.0
        weights = {"mean": mean, "W": w, "b": b}
    else:
        w1: np.ndarray = np.eye(dim, 4, dtype=np.float32)
        b1: np.ndarray = np.zeros((4,), dtype=np.float32)
        w2: np.ndarray = np.zeros((4, num_c), dtype=np.float32)
        b2: np.ndarray = np.full((num_c,), -2.0, dtype=np.float32)
        b2[dominant_idx] = 4.0
        weights = {"mean": mean, "W1": w1, "b1": b1, "W2": w2, "b2": b2}

    meta = {
        "head_version": version,
        "model_type": model_type,
        "labels": lbls,
        "embedding_engine": engine,
        "embedding_model": model,
        "embedding_dim": dim,
        "engine_fingerprint": fp,
        "temperature": temperature,
        "head_tau_hi": 0.55,
        "head_tau_lo": 0.25,
        "head_margin_delta": 0.10,
        "confidence_buckets": [],
        "eligible_to_replace_knn": eligible,
    }
    save_classifier_head(out_dir, meta=meta, weights=weights)
    return out_dir


def test_slugify_engine_fingerprint_dual_engine() -> None:
    assert (
        slugify_engine_fingerprint("local_semantic:local-semantic-ngram-v1:1024")
        == "local_semantic_local-semantic-ngram-v1_1024"
    )
    assert (
        slugify_engine_fingerprint("siliconflow:BAAI/bge-m3:1024")
        == "siliconflow_BAAI-bge-m3_1024"
    )


def test_save_load_validation_and_mismatch_rejections(tmp_path: Path) -> None:
    clear_classifier_head_cache()
    info = _make_engine_info()
    _write_dummy_head(tmp_path, version="v1", model_type="linear_softmax", dominant_idx=1)

    head = load_classifier_head("v1", info, base_dir=tmp_path, label_metadata=LABEL_METADATA)
    assert head is not None
    pred = head.predict([1.0, 0.0, 0.0, 0.0])
    assert pred is not None
    assert pred.label == "retrieve"
    assert pred.intent == "retrieve"
    assert pred.probability > 0.9
    assert pytest.approx(sum(pred.probs_by_label.values()), abs=1e-6) == 1.0

    # Engine/model/dim mismatch must return None (safe kNN fallback).
    assert load_classifier_head("v1", _make_engine_info(provider="other"), base_dir=tmp_path) is None
    assert load_classifier_head("v1", _make_engine_info(model="other-model"), base_dir=tmp_path) is None
    assert load_classifier_head("v1", _make_engine_info(dim=8), base_dir=tmp_path) is None

    # Path traversal rejected.
    assert load_classifier_head("../v1", info, base_dir=tmp_path) is None

    # Unpromoted head rejected unless allow_unpromoted=True.
    _write_dummy_head(tmp_path, version="v2", eligible=False)
    assert load_classifier_head("v2", info, base_dir=tmp_path) is None
    assert load_classifier_head("v2", info, base_dir=tmp_path, allow_unpromoted=True) is not None

    # Flat directory layout works for isolated unit tests.
    flat_dir = tmp_path / "flat"
    _write_dummy_head(flat_dir, version="v1", model_type="mlp", flat=True, dominant_idx=2)
    mlp_head = load_classifier_head("v1", info, base_dir=flat_dir, label_metadata=LABEL_METADATA)
    assert mlp_head is not None
    mlp_pred = mlp_head.predict([0.5, 0.5, 0.0, 0.0])
    assert mlp_pred is not None
    assert mlp_pred.label == "tool:create_ticket"
    assert mlp_pred.tool_hint == "create_ticket"


def test_rejects_non_finite_and_bad_temperature_and_pickle_npz(tmp_path: Path) -> None:
    clear_classifier_head_cache()
    info = _make_engine_info()
    bad_temp_dir = tmp_path / "bad_temp"
    _write_dummy_head(bad_temp_dir, version="v1", temperature=0.0, flat=True)
    assert load_classifier_head("v1", info, base_dir=bad_temp_dir) is None

    bad_nan_dir = tmp_path / "bad_nan"
    _write_dummy_head(bad_nan_dir, version="v1", flat=True)
    np.savez(
        bad_nan_dir / "head_v1.npz",
        mean=np.zeros((4,), dtype=np.float32),
        W=np.full((4, 3), np.nan, dtype=np.float32),
        b=np.zeros((3,), dtype=np.float32),
    )
    assert load_classifier_head("v1", info, base_dir=bad_nan_dir) is None

    pickle_dir = tmp_path / "pickle_npz"
    _write_dummy_head(pickle_dir, version="v1", flat=True)
    np.savez(
        pickle_dir / "head_v1.npz",
        mean=np.array([{"evil": 1}], dtype=object),
        W=np.zeros((4, 3), dtype=np.float32),
        b=np.zeros((3,), dtype=np.float32),
    )
    assert load_classifier_head("v1", info, base_dir=pickle_dir) is None


def test_temperature_scaling_monotonicity_and_nll_non_increase() -> None:
    rng = np.random.default_rng(7)
    logits = rng.normal(0.0, 2.5, size=(60, 4))
    y_true = np.argmax(logits, axis=1)
    # Over-sharpened / miscalibrated scale test.
    temp, nll_before, nll_after = fit_temperature_scaling(logits * 0.25, y_true)
    assert 0.05 <= temp <= 20.0
    assert nll_after <= nll_before + 1e-12

    probs_cool = apply_temperature_softmax(np.array([3.0, 1.0, 0.0]), 0.5)
    probs_warm = apply_temperature_softmax(np.array([3.0, 1.0, 0.0]), 2.0)
    assert float(probs_cool[0]) > float(probs_warm[0])


@pytest.mark.asyncio
async def test_aroute_semantic_single_embed_blend_switch_rollback_and_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reset_semantic_router_cache()
    info = _make_engine_info(provider="fake", model="unit-model", dim=4)
    _write_dummy_head(tmp_path, version="v1", dominant_idx=0)  # chat
    _write_dummy_head(tmp_path, version="v2", dominant_idx=1)  # retrieve

    ex_path = tmp_path / "exemplars.json"
    ex_path.write_text(
        json.dumps(
            {
                "chat": ["你好"],
                "retrieve": ["报销制度是什么"],
                "tool:create_ticket": ["帮我创建报修工单"],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    import hashlib

    ex_sha = hashlib.sha256(ex_path.read_bytes()).hexdigest()
    th_path = tmp_path / "thresholds.json"
    th_path.write_text(
        json.dumps(
            {
                "profiles": {
                    info["fingerprint"]: {
                        "exemplars_sha256": ex_sha,
                        "embedding_engine": "fake",
                        "embedding_dim": 4,
                        "tau_hi": 0.80,
                        "tau_lo": 0.30,
                        "delta": 0.10,
                        "confidence_buckets": [],
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    embed_calls = 0

    def _fake_vec(text: str) -> list[float]:
        if "报销" in text:
            return [0.0, 1.0, 0.0, 0.0]
        if "工单" in text:
            return [0.0, 0.0, 1.0, 0.0]
        return [1.0, 0.0, 0.0, 0.0]

    async def _fake_aget_embedding(text: str) -> list[float]:
        nonlocal embed_calls
        embed_calls += 1
        return _fake_vec(text)

    async def _fake_aget_batch(texts: list[str]) -> list[list[float]]:
        return [_fake_vec(t) for t in texts]

    monkeypatch.setattr(embeddings_mod, "get_embedding_engine_info", lambda: info)
    monkeypatch.setattr(embeddings_mod, "aget_embedding", _fake_aget_embedding)
    monkeypatch.setattr(embeddings_mod, "aget_embeddings_batch", _fake_aget_batch)

    # 1. Version "" -> kNN mode (Issue-0100 behavior, zero head fields in shadow dict)
    dec_knn = await aroute_semantic(
        "帮我创建报修工单",
        exemplars_path=ex_path,
        thresholds_path=th_path,
        scorer="knn",
        head_version="",
        heads_dir=tmp_path,
    )
    assert dec_knn is not None
    assert dec_knn.scorer == "knn"
    assert dec_knn.label == "tool:create_ticket"
    assert dec_knn.head_version == ""
    assert "scorer" not in dec_knn.to_shadow_dict()
    assert embed_calls == 1

    # 2. Switch to v1 (head scorer) -> reuses single embed call per query
    embed_calls = 0
    dec_v1 = await aroute_semantic(
        "帮我创建报修工单",
        exemplars_path=ex_path,
        thresholds_path=th_path,
        scorer="head",
        head_version="v1",
        heads_dir=tmp_path,
    )
    assert dec_v1 is not None
    assert dec_v1.scorer == "head"
    assert dec_v1.head_version == "v1"
    assert dec_v1.label == "chat"
    assert dec_v1.to_shadow_dict()["head_version"] == "v1"
    assert embed_calls == 1

    # 3. Switch to v2 -> immediately picks retrieve
    dec_v2 = await aroute_semantic(
        "帮我创建报修工单",
        exemplars_path=ex_path,
        thresholds_path=th_path,
        scorer="head",
        head_version="v2",
        heads_dir=tmp_path,
    )
    assert dec_v2 is not None
    assert dec_v2.head_version == "v2"
    assert dec_v2.label == "retrieve"

    # 4. Blend mode executes kNN + head with single query embed call
    embed_calls = 0
    dec_blend = await aroute_semantic(
        "报销制度是什么",
        exemplars_path=ex_path,
        thresholds_path=th_path,
        scorer="blend",
        head_version="v2",
        heads_dir=tmp_path,
        blend_weight=0.65,
    )
    assert dec_blend is not None
    assert dec_blend.scorer == "blend"
    assert dec_blend.label == "retrieve"
    assert embed_calls == 1

    # 5. Rollback to "" -> back to kNN immediately
    dec_rb = await aroute_semantic(
        "帮我创建报修工单",
        exemplars_path=ex_path,
        thresholds_path=th_path,
        scorer="head",
        head_version="",
        heads_dir=tmp_path,
    )
    assert dec_rb is not None
    assert dec_rb.scorer == "knn"
    assert dec_rb.label == "tool:create_ticket"


def test_real_local_semantic_v1_artifact_is_valid_and_promoted() -> None:
    clear_classifier_head_cache()
    info = {
        "provider": "local_semantic",
        "model": "local-semantic-ngram-v1",
        "dimension": 1024,
        "fingerprint": "local_semantic:local-semantic-ngram-v1:1024",
    }
    head = load_classifier_head("v1", info, base_dir=HEADS_ROOT_DIR, label_metadata=LABEL_METADATA)
    assert head is not None
    assert head.eligible_to_replace_knn is True
    metrics = head.meta["val_metrics"]
    assert metrics["head_macro_f1"] >= metrics["knn_macro_f1"]
    assert metrics["nll_after_temp"] <= metrics["nll_before_temp"]


def test_runtime_config_sync_and_ws_internal_keys_filtered() -> None:
    orig_path = runtime_config_mod.RUNTIME_CONFIG_PATH
    orig_head_ver = settings.ROUTER_HEAD_VERSION
    orig_rules_dis = settings.ROUTER_RULES_DISABLED
    orig_scorer = settings.ROUTER_SEMANTIC_SCORER
    orig_capture = settings.ROUTER_HARD_CASE_CAPTURE_ENABLED
    try:
        updated = runtime_config_mod.update_runtime_config(
            {
                "router_head_version": "v1",
                "router_rules_disabled": "pure_chitchat",
                "router_semantic_scorer": "blend",
                "router_hard_case_capture_enabled": False,
            }
        )
        assert updated.router_head_version == "v1"
        assert settings.ROUTER_HEAD_VERSION == "v1"
        assert settings.ROUTER_RULES_DISABLED == "pure_chitchat"
        assert settings.ROUTER_SEMANTIC_SCORER == "blend"
        assert settings.ROUTER_HARD_CASE_CAPTURE_ENABLED is False

        with pytest.raises(Exception):
            runtime_config_mod.update_runtime_config({"router_semantic_scorer": "invalid"})
    finally:
        settings.ROUTER_HEAD_VERSION = orig_head_ver
        settings.ROUTER_RULES_DISABLED = orig_rules_dis
        settings.ROUTER_SEMANTIC_SCORER = orig_scorer
        settings.ROUTER_HARD_CASE_CAPTURE_ENABLED = orig_capture
        runtime_config_mod.RUNTIME_CONFIG_PATH = orig_path

    for key in ("semantic_scorer", "head_version", "semantic_head_label"):
        assert key in _INTERNAL_WS_METADATA_KEYS
    cleaned = strip_internal_ws_metadata(
        {
            "answer_kind": "chat",
            "semantic_scorer": "head",
            "head_version": "v1",
            "semantic_head_label": "chat",
        }
    )
    assert cleaned == {"answer_kind": "chat"}


@pytest.mark.asyncio
async def test_label_with_llm_consensus_and_budget_cap() -> None:
    records = [
        {"id": "1", "text": "我想查一下公司年假制度", "source": "dev"},
        {"id": "2", "text": "帮我看看今天的事情", "source": "dev"},
        {"id": "3", "text": "超出预算应该跳过", "source": "dev"},
    ]

    async def _stub(text: str, idx: int, sys_prompt: str) -> Optional[str]:
        del sys_prompt
        if "年假制度" in text:
            return '{"label": "retrieve"}'
        return "chat" if idx < 2 else "retrieve"

    train, review, stats = await label_records_with_consensus(
        records,
        max_llm_calls=6,
        label_fn=_stub,
    )
    assert len(train) == 1
    assert train[0]["label"] == "retrieve"
    assert train[0]["agreement"] == "3/3"
    assert len(review) == 2
    assert stats["review_disagreement"] == 1
    assert stats["review_budget_deferred"] == 1
    assert stats["llm_calls_used"] == 6
"""Pure-numpy classifier head trainer with stratified dev/val split and temperature scaling.

Trains a lightweight linear softmax regression (or optional 1-hidden-layer ReLU MLP)
directly on frozen L2-normalized embeddings from ``exemplars.json`` + ``split == "dev"``
(plus optional extra consensus-labeled JSONL), with STRICT ZERO ``split == "test"``
leakage. Fits scalar temperature ``T`` on the held-out ``val`` split minimizing NLL,
compares validation ``macro-F1`` head-to-head against kNN on the exact same ``val`` rows,
and saves ``head_v{n}.npz`` (``allow_pickle=False``) + ``head_meta.json``.

Usage:
    PYTHONUTF8=1 backend/.venv/Scripts/python.exe scripts/route_distill/train_head.py \
        --embedding-provider local_semantic --version v1 --seed 42
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import logging
import math
from pathlib import Path
import random
import sys
from typing import Any, Mapping, Optional, Sequence

import numpy as np

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.core.config import settings  # noqa: E402
from backend.graph.routing.calibration import (  # noqa: E402
    assert_no_test_leakage,
    build_confidence_buckets,
    compute_ece,
    load_dev_routing_examples,
)
from backend.graph.routing.classifier_head import (  # noqa: E402
    HEADS_ROOT_DIR,
    apply_temperature_softmax,
    save_classifier_head,
    slugify_engine_fingerprint,
)
from backend.graph.routing.embedding_index import (  # noqa: E402
    EmbeddingIndex,
    normalize_text_for_match,
)
from backend.graph.routing.semantic_router import (  # noqa: E402
    EXEMPLARS_PATH,
    LABEL_METADATA,
    compute_exemplars_sha256,
    load_exemplars,
)
from backend.rag import embeddings as embeddings_mod  # noqa: E402

logger = logging.getLogger("route_distill.train")
_DEFAULT_DATASET = _REPO_ROOT / "benchmark" / "agent-eval-dataset.json"
_EMBED_BATCH_SIZE = 32


def _l2_normalize_rows(matrix: np.ndarray) -> np.ndarray:
    arr = np.asarray(matrix, dtype=np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms = np.where(norms > 0.0, norms, 1.0)
    return (arr / norms).astype(np.float32)


def compute_macro_f1(y_true: Sequence[int], y_pred: Sequence[int], num_classes: int) -> float:
    """Compute macro-averaged F1 over classes present in ``y_true``."""
    present = sorted({int(y) for y in y_true})
    if not present:
        return 0.0
    f1_scores: list[float] = []
    for cls in present:
        tp = sum(1 for yt, yp in zip(y_true, y_pred) if yt == cls and yp == cls)
        fp = sum(1 for yt, yp in zip(y_true, y_pred) if yt != cls and yp == cls)
        fn = sum(1 for yt, yp in zip(y_true, y_pred) if yt == cls and yp != cls)
        denom = (2 * tp) + fp + fn
        f1_scores.append((2.0 * tp) / denom if denom > 0 else 0.0)
    del num_classes
    return float(sum(f1_scores) / len(f1_scores))


def compute_nll(probs: np.ndarray, y_true: np.ndarray) -> float:
    """Compute mean negative log-likelihood on integer labels."""
    idx = np.arange(len(y_true))
    selected = np.clip(probs[idx, y_true], 1e-12, 1.0)
    return float(-np.mean(np.log(selected)))


def fit_temperature_scaling(logits: np.ndarray, y_true: np.ndarray) -> tuple[float, float, float]:
    """Fit scalar temperature ``T`` in ``[0.05, 20.0]`` minimizing validation NLL."""
    probs_before = apply_temperature_softmax(logits, 1.0)
    nll_before = compute_nll(probs_before, y_true)
    best_t = 1.0
    best_nll = nll_before

    # Dense deterministic grid including log(T) == 0.0 (T == 1.0) guarantees non-increase.
    for log_t in np.linspace(-3.0, 3.0, 241):
        cand_t = max(0.05, min(20.0, float(math.exp(float(log_t)))))
        cand_probs = apply_temperature_softmax(logits, cand_t)
        cand_nll = compute_nll(cand_probs, y_true)
        if cand_nll < best_nll - 1e-12:
            best_nll = cand_nll
            best_t = cand_t

    return float(best_t), float(nll_before), float(best_nll)


def _compute_class_weights(y_train: np.ndarray, num_classes: int, balanced: bool) -> np.ndarray:
    if not balanced:
        return np.ones(num_classes, dtype=np.float64)
    counts = np.bincount(y_train, minlength=num_classes).astype(np.float64)
    safe_counts = np.where(counts > 0.0, counts, 1.0)
    raw = float(len(y_train)) / (float(num_classes) * safe_counts)
    raw = np.where(counts > 0.0, raw, 0.0)
    active = raw[counts > 0.0]
    mean_w = float(np.mean(active)) if len(active) else 1.0
    return raw / (mean_w if mean_w > 0.0 else 1.0)


def train_linear_softmax(
    x_train_centered: np.ndarray,
    y_train: np.ndarray,
    num_classes: int,
    *,
    l2_reg: float = 0.0001,
    lr: float = 0.1,
    epochs: int = 500,
    class_balanced: bool = True,
    seed: int = 42,
) -> dict[str, np.ndarray]:
    """Train L2-regularized multinomial softmax regression using pure-numpy Adam."""
    rng = np.random.default_rng(seed)
    del rng
    x = np.asarray(x_train_centered, dtype=np.float64)
    y = np.asarray(y_train, dtype=np.int64)
    n_samples, dim = x.shape

    w: np.ndarray = np.zeros((dim, num_classes), dtype=np.float64)
    b: np.ndarray = np.zeros((num_classes,), dtype=np.float64)
    cls_weights = _compute_class_weights(y, num_classes, balanced=class_balanced)
    sample_w = cls_weights[y]
    w_sum = float(np.sum(sample_w)) or float(n_samples)

    y_onehot = np.zeros((n_samples, num_classes), dtype=np.float64)
    y_onehot[np.arange(n_samples), y] = 1.0

    m_w = np.zeros_like(w)
    v_w = np.zeros_like(w)
    m_b = np.zeros_like(b)
    v_b = np.zeros_like(b)
    beta1, beta2, eps = 0.9, 0.999, 1e-8

    for step in range(1, max(1, epochs) + 1):
        logits = x @ w + b
        probs = apply_temperature_softmax(logits, 1.0)
        diff = ((probs - y_onehot) * sample_w[:, None]) / w_sum
        grad_w = x.T @ diff + float(l2_reg) * w
        grad_b = np.sum(diff, axis=0)

        m_w = beta1 * m_w + (1.0 - beta1) * grad_w
        v_w = beta2 * v_w + (1.0 - beta2) * (grad_w * grad_w)
        m_b = beta1 * m_b + (1.0 - beta1) * grad_b
        v_b = beta2 * v_b + (1.0 - beta2) * (grad_b * grad_b)

        m_w_hat = m_w / (1.0 - beta1**step)
        v_w_hat = v_w / (1.0 - beta2**step)
        m_b_hat = m_b / (1.0 - beta1**step)
        v_b_hat = v_b / (1.0 - beta2**step)

        w -= lr * m_w_hat / (np.sqrt(v_w_hat) + eps)
        b -= lr * m_b_hat / (np.sqrt(v_b_hat) + eps)

    return {"W": w.astype(np.float32), "b": b.astype(np.float32)}


def train_mlp_head(
    x_train_centered: np.ndarray,
    y_train: np.ndarray,
    num_classes: int,
    *,
    hidden_dim: int = 64,
    l2_reg: float = 0.01,
    lr: float = 0.02,
    epochs: int = 260,
    class_balanced: bool = True,
    seed: int = 42,
) -> dict[str, np.ndarray]:
    """Train a lightweight 1-hidden-layer ReLU MLP classifier using pure-numpy Adam."""
    rng = np.random.default_rng(seed)
    x = np.asarray(x_train_centered, dtype=np.float64)
    y = np.asarray(y_train, dtype=np.int64)
    n_samples, dim = x.shape
    h_dim = max(8, int(hidden_dim))

    w1: np.ndarray = rng.normal(0.0, math.sqrt(2.0 / max(1, dim)), size=(dim, h_dim))
    b1: np.ndarray = np.zeros((h_dim,), dtype=np.float64)
    w2: np.ndarray = rng.normal(0.0, math.sqrt(2.0 / max(1, h_dim)), size=(h_dim, num_classes))
    b2: np.ndarray = np.zeros((num_classes,), dtype=np.float64)

    cls_weights = _compute_class_weights(y, num_classes, balanced=class_balanced)
    sample_w = cls_weights[y]
    w_sum = float(np.sum(sample_w)) or float(n_samples)

    y_onehot = np.zeros((n_samples, num_classes), dtype=np.float64)
    y_onehot[np.arange(n_samples), y] = 1.0

    params = [w1, b1, w2, b2]
    m = [np.zeros_like(p) for p in params]
    v = [np.zeros_like(p) for p in params]
    beta1, beta2, eps = 0.9, 0.999, 1e-8

    for step in range(1, max(1, epochs) + 1):
        z1 = x @ params[0] + params[1]
        a1 = np.maximum(0.0, z1)
        logits = a1 @ params[2] + params[3]
        probs = apply_temperature_softmax(logits, 1.0)
        diff = ((probs - y_onehot) * sample_w[:, None]) / w_sum

        grad_w2 = a1.T @ diff + float(l2_reg) * params[2]
        grad_b2 = np.sum(diff, axis=0)
        grad_a1 = diff @ params[2].T
        grad_z1 = grad_a1 * (z1 > 0.0)
        grad_w1 = x.T @ grad_z1 + float(l2_reg) * params[0]
        grad_b1 = np.sum(grad_z1, axis=0)

        for idx, grad in enumerate((grad_w1, grad_b1, grad_w2, grad_b2)):
            m[idx] = beta1 * m[idx] + (1.0 - beta1) * grad
            v[idx] = beta2 * v[idx] + (1.0 - beta2) * (grad * grad)
            m_hat = m[idx] / (1.0 - beta1**step)
            v_hat = v[idx] / (1.0 - beta2**step)
            params[idx] -= lr * m_hat / (np.sqrt(v_hat) + eps)

    return {
        "W1": params[0].astype(np.float32),
        "b1": params[1].astype(np.float32),
        "W2": params[2].astype(np.float32),
        "b2": params[3].astype(np.float32),
    }


def _forward_logits(x_centered: np.ndarray, weights: Mapping[str, np.ndarray], model_type: str) -> np.ndarray:
    if model_type == "linear_softmax":
        return (x_centered @ weights["W"] + weights["b"]).astype(np.float64)
    hidden = np.maximum(0.0, x_centered @ weights["W1"] + weights["b1"])
    return (hidden @ weights["W2"] + weights["b2"]).astype(np.float64)


def stratified_split_dev(
    items: Sequence[tuple[str, str]],
    *,
    val_ratio: float = 0.25,
    seed: int = 42,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Deterministically split ``(label, text)`` dev items into ``(dev_train, val)``."""
    rng = random.Random(seed)
    by_label: dict[str, list[str]] = {}
    for label, text in items:
        by_label.setdefault(label, []).append(text)

    train_rows: list[tuple[str, str]] = []
    val_rows: list[tuple[str, str]] = []
    ratio = max(0.05, min(0.5, float(val_ratio)))

    for label in sorted(by_label.keys()):
        texts = list(by_label[label])
        rng.shuffle(texts)
        if len(texts) <= 1:
            train_rows.extend((label, t) for t in texts)
            continue
        val_count = max(1, min(len(texts) - 1, int(round(len(texts) * ratio))))
        for text in texts[:val_count]:
            val_rows.append((label, text))
        for text in texts[val_count:]:
            train_rows.append((label, text))

    return train_rows, val_rows


def _calibrate_head_thresholds(
    val_probs: np.ndarray,
    val_y: np.ndarray,
    *,
    min_precision: float = 0.90,
    min_hits: int = 5,
) -> tuple[float, float, float]:
    order = np.argsort(-val_probs, axis=1)
    p1 = val_probs[np.arange(len(val_y)), order[:, 0]]
    p2 = val_probs[np.arange(len(val_y)), order[:, 1]] if val_probs.shape[1] > 1 else np.zeros_like(p1)
    margin = p1 - p2
    correct = order[:, 0] == val_y

    best_hits = -1
    best_prec = -1.0
    best_tau_hi = 0.85
    best_delta = 0.15

    for tau in np.linspace(0.35, 0.95, 25):
        for delta in (0.05, 0.10, 0.15, 0.20, 0.25):
            mask = (p1 >= tau) & (margin >= delta)
            hits = int(np.sum(mask))
            if hits < min_hits:
                continue
            prec = float(np.sum(correct[mask])) / float(hits)
            if prec + 1e-12 >= min_precision:
                if hits > best_hits or (hits == best_hits and prec > best_prec):
                    best_hits = hits
                    best_prec = prec
                    best_tau_hi = float(round(float(tau), 4))
                    best_delta = float(round(float(delta), 4))

    if best_hits < 0:
        best_tau_hi = 0.85
        best_delta = 0.15
    tau_lo = float(round(max(0.20, min(0.45, best_tau_hi * 0.5)), 4))
    return best_tau_hi, tau_lo, best_delta


async def _embed_texts(texts: Sequence[str], batch_size: int = _EMBED_BATCH_SIZE) -> np.ndarray:
    vectors: list[list[float]] = []
    for start in range(0, len(texts), max(1, batch_size)):
        chunk = list(texts[start : start + batch_size])
        batch_vecs = await embeddings_mod.aget_embeddings_batch(chunk)
        if len(batch_vecs) != len(chunk):
            raise RuntimeError(
                f"Embedding count mismatch: sent={len(chunk)} got={len(batch_vecs)}"
            )
        vectors.extend(batch_vecs)
    return _l2_normalize_rows(np.asarray(vectors, dtype=np.float32))


def _load_extra_jsonl(path: Optional[Path]) -> list[tuple[str, str]]:
    if path is None or not path.is_file():
        return []
    rows: list[tuple[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw:
            continue
        obj = json.loads(raw)
        if not isinstance(obj, Mapping):
            continue
        label = str(obj.get("label") or "").strip()
        text = str(obj.get("text") or obj.get("query_redacted") or "").strip()
        if label in LABEL_METADATA and text:
            rows.append((label, text))
    return rows


def _dataset_hash(rows: Sequence[tuple[str, str]]) -> str:
    payload = "\n".join(f"{label}\t{normalize_text_for_match(text)}" for label, text in sorted(rows))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def train_and_save_head(
    *,
    dataset_path: Path = _DEFAULT_DATASET,
    exemplars_path: Path = EXEMPLARS_PATH,
    extra_jsonl: Optional[Path] = None,
    embedding_provider: str = "auto",
    version: str = "v1",
    model_type: str = "linear_softmax",
    l2_reg: float = 0.0001,
    lr: float = 0.1,
    epochs: int = 500,
    hidden_dim: int = 64,
    val_ratio: float = 0.25,
    seed: int = 42,
    heads_root: Path = HEADS_ROOT_DIR,
    class_balanced: bool = True,
    min_precision: float = 0.90,
) -> dict[str, Any]:
    """Train, calibrate, benchmark vs kNN on ``val``, and save a versioned classifier head."""
    exemplars = load_exemplars(exemplars_path)
    assert_no_test_leakage(exemplars, dataset_path)
    exemplars_sha = compute_exemplars_sha256(exemplars_path)

    dev_examples = load_dev_routing_examples(dataset_path)
    raw_test_samples = json.loads(dataset_path.read_text(encoding="utf-8")).get("samples") or []
    test_norm_set: set[str] = set()
    for sample in raw_test_samples:
        if isinstance(sample, Mapping) and sample.get("split") == "test":
            for turn in sample.get("turns") or []:
                if isinstance(turn, Mapping) and isinstance(turn.get("user"), str):
                    norm_t = normalize_text_for_match(turn["user"])
                    if norm_t:
                        test_norm_set.add(norm_t)

    dev_grouped: dict[str, list[str]] = {}
    dev_items: list[tuple[str, str]] = []
    dropped_dev_test_overlaps = 0
    for ex in dev_examples:
        if ex.expected_label not in LABEL_METADATA:
            continue
        if ex.normalized_query in test_norm_set:
            dropped_dev_test_overlaps += 1
            logger.warning(
                "[TrainHead] Dropped dev example %s overlapping split=='test' turn.",
                ex.sample_id,
            )
            continue
        dev_grouped.setdefault(ex.expected_label, []).append(ex.query)
        dev_items.append((ex.expected_label, ex.query))
    assert_no_test_leakage(dev_grouped, dataset_path)

    extra_rows = _load_extra_jsonl(extra_jsonl)
    if extra_rows:
        extra_grouped: dict[str, list[str]] = {}
        for lbl, txt in extra_rows:
            extra_grouped.setdefault(lbl, []).append(txt)
        assert_no_test_leakage(extra_grouped, dataset_path)

    dev_train_rows, val_rows = stratified_split_dev(dev_items, val_ratio=val_ratio, seed=seed)
    val_norm_set = {normalize_text_for_match(txt) for _, txt in val_rows if normalize_text_for_match(txt)}

    # Combine exemplars + dev_train + extra_jsonl, strictly excluding any val overlap.
    raw_train: list[tuple[str, str]] = []
    for lbl in sorted(exemplars.keys()):
        if lbl in LABEL_METADATA:
            for txt in exemplars[lbl]:
                raw_train.append((lbl, txt))
    raw_train.extend(dev_train_rows)
    raw_train.extend(extra_rows)

    seen_train: set[tuple[str, str]] = set()
    train_rows: list[tuple[str, str]] = []
    removed_val_overlap = 0
    for lbl, txt in raw_train:
        norm = normalize_text_for_match(txt)
        if not norm:
            continue
        if norm in val_norm_set:
            removed_val_overlap += 1
            continue
        key = (lbl, norm)
        if key in seen_train:
            continue
        seen_train.add(key)
        train_rows.append((lbl, txt))

    if not train_rows or not val_rows:
        raise ValueError(f"Insufficient train/val rows: train={len(train_rows)} val={len(val_rows)}")

    labels = sorted(LABEL_METADATA.keys())
    label_to_idx = {lbl: idx for idx, lbl in enumerate(labels)}

    orig_provider = settings.EMBEDDING_PROVIDER
    try:
        if embedding_provider != "auto":
            settings.EMBEDDING_PROVIDER = embedding_provider
        embeddings_mod.reset_embedding_engine()
        engine_info = embeddings_mod.get_embedding_engine_info()
        provider = str(engine_info.get("provider") or "").strip()
        model = str(engine_info.get("model") or "").strip()
        dim = int(engine_info.get("dimension") or 0)
        fingerprint = str(engine_info.get("fingerprint") or "").strip()

        unique_texts: list[str] = []
        text_to_pos: dict[str, int] = {}
        for _, txt in train_rows + val_rows:
            if txt not in text_to_pos:
                text_to_pos[txt] = len(unique_texts)
                unique_texts.append(txt)

        all_vecs = await _embed_texts(unique_texts)
        x_train = np.asarray([all_vecs[text_to_pos[txt]] for _, txt in train_rows], dtype=np.float32)
        y_train = np.asarray([label_to_idx[lbl] for lbl, _ in train_rows], dtype=np.int64)
        x_val = np.asarray([all_vecs[text_to_pos[txt]] for _, txt in val_rows], dtype=np.float32)
        y_val = np.asarray([label_to_idx[lbl] for lbl, _ in val_rows], dtype=np.int64)
    finally:
        settings.EMBEDDING_PROVIDER = orig_provider
        embeddings_mod.reset_embedding_engine()

    mean_vec = np.mean(x_train, axis=0).astype(np.float32)
    x_train_c = x_train - mean_vec
    x_val_c = x_val - mean_vec

    # Build kNN baseline index strictly from the SAME train_rows (no val overlap).
    knn_index = EmbeddingIndex(
        cache_key=(_dataset_hash(train_rows), dim, provider),
        engine_fingerprint=fingerprint,
        items=train_rows,
        matrix=x_train,
    )
    knn_preds: list[int] = []
    for row_idx in range(len(val_rows)):
        scores = knn_index.score_labels_top_mean(
            x_val[row_idx].tolist(),
            per_label_k=3,
            top_labels=1,
        )
        pred_lbl = scores[0].label if scores else labels[0]
        knn_preds.append(label_to_idx.get(pred_lbl, 0))
    knn_macro_f1 = compute_macro_f1(y_val.tolist(), knn_preds, len(labels))
    knn_acc = float(sum(1 for yt, yp in zip(y_val.tolist(), knn_preds) if yt == yp)) / float(len(y_val))

    if model_type == "linear_softmax":
        trained_weights = train_linear_softmax(
            x_train_c,
            y_train,
            len(labels),
            l2_reg=l2_reg,
            lr=lr,
            epochs=epochs,
            class_balanced=class_balanced,
            seed=seed,
        )
    elif model_type == "mlp":
        trained_weights = train_mlp_head(
            x_train_c,
            y_train,
            len(labels),
            hidden_dim=hidden_dim,
            l2_reg=l2_reg,
            lr=min(lr, 0.03),
            epochs=epochs,
            class_balanced=class_balanced,
            seed=seed,
        )
    else:
        raise ValueError(f"Unsupported model_type: {model_type!r}")

    val_logits = _forward_logits(x_val_c, trained_weights, model_type)
    probs_before = apply_temperature_softmax(val_logits, 1.0)
    temperature, nll_before, nll_after = fit_temperature_scaling(val_logits, y_val)
    probs_after = apply_temperature_softmax(val_logits, temperature)

    head_preds = np.argmax(probs_after, axis=1).tolist()
    head_macro_f1 = compute_macro_f1(y_val.tolist(), head_preds, len(labels))
    head_acc = float(sum(1 for yt, yp in zip(y_val.tolist(), head_preds) if yt == yp)) / float(len(y_val))

    correct_flags = [int(yt == yp) for yt, yp in zip(y_val.tolist(), head_preds)]
    top_conf_before = [float(np.max(row)) for row in probs_before]
    top_conf_after = [float(np.max(row)) for row in probs_after]
    ece_before = compute_ece(top_conf_before, correct_flags, n_bins=10)
    ece_after = compute_ece(top_conf_after, correct_flags, n_bins=10)

    head_tau_hi, head_tau_lo, head_margin_delta = _calibrate_head_thresholds(
        probs_after,
        y_val,
        min_precision=min_precision,
    )
    confidence_buckets = build_confidence_buckets(top_conf_after, correct_flags, n_bins=10)
    eligible = bool(head_macro_f1 + 1e-12 >= knn_macro_f1)

    engine_slug = slugify_engine_fingerprint(fingerprint)
    out_dir = Path(heads_root) / engine_slug / version
    weights_to_save = {"mean": mean_vec, **trained_weights}
    meta: dict[str, Any] = {
        "head_version": version,
        "model_type": model_type,
        "labels": labels,
        "embedding_engine": provider,
        "embedding_model": model,
        "embedding_dim": dim,
        "engine_fingerprint": fingerprint,
        "train_dataset_sha256": _dataset_hash(train_rows),
        "exemplars_sha256": exemplars_sha,
        "train_size": len(train_rows),
        "val_size": len(val_rows),
        "removed_val_overlap": removed_val_overlap,
        "dropped_dev_test_overlaps": dropped_dev_test_overlaps,
        "split_policy": f"stratified_dev_val_ratio={val_ratio}_seed={seed}_zero_overlap",
        "temperature": round(temperature, 6),
        "l2_reg": float(l2_reg),
        "epochs": int(epochs),
        "class_balanced": bool(class_balanced),
        "seed": int(seed),
        "head_tau_hi": head_tau_hi,
        "head_tau_lo": head_tau_lo,
        "head_margin_delta": head_margin_delta,
        "confidence_buckets": confidence_buckets,
        "val_metrics": {
            "head_macro_f1": round(head_macro_f1, 6),
            "head_accuracy": round(head_acc, 6),
            "knn_macro_f1": round(knn_macro_f1, 6),
            "knn_accuracy": round(knn_acc, 6),
            "nll_before_temp": round(nll_before, 6),
            "nll_after_temp": round(nll_after, 6),
            "ece_before_temp": round(ece_before, 6),
            "ece_after_temp": round(ece_after, 6),
        },
        "eligible_to_replace_knn": eligible,
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    npz_path, meta_path = save_classifier_head(out_dir, meta=meta, weights=weights_to_save)
    return {
        "npz_path": str(npz_path),
        "meta_path": str(meta_path),
        "engine_fingerprint": fingerprint,
        "engine_slug": engine_slug,
        "train_size": len(train_rows),
        "val_size": len(val_rows),
        "removed_val_overlap": removed_val_overlap,
        "dropped_dev_test_overlaps": dropped_dev_test_overlaps,
        "temperature": round(temperature, 6),
        "val_metrics": meta["val_metrics"],
        "head_tau_hi": head_tau_hi,
        "head_tau_lo": head_tau_lo,
        "head_margin_delta": head_margin_delta,
        "eligible_to_replace_knn": eligible,
    }


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Train pure-numpy classifier head on frozen embeddings (zero test leakage)."
    )
    parser.add_argument("--dataset", type=Path, default=_DEFAULT_DATASET)
    parser.add_argument("--exemplars", type=Path, default=EXEMPLARS_PATH)
    parser.add_argument("--extra-jsonl", type=Path, default=None)
    parser.add_argument(
        "--embedding-provider",
        choices=("auto", "local_semantic", "siliconflow", "fastembed"),
        default="auto",
    )
    parser.add_argument("--version", type=str, default="v1")
    parser.add_argument("--model-type", choices=("linear_softmax", "mlp"), default="linear_softmax")
    parser.add_argument("--l2-reg", type=float, default=0.0001)
    parser.add_argument("--lr", type=float, default=0.1)
    parser.add_argument("--epochs", type=int, default=500)
    parser.add_argument("--hidden-dim", type=int, default=64)
    parser.add_argument("--val-ratio", type=float, default=0.25)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--min-precision", type=float, default=0.90)
    parser.add_argument("--heads-root", type=Path, default=HEADS_ROOT_DIR)
    parser.add_argument(
        "--class-balanced",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    args = _parse_args(argv)
    summary = asyncio.run(
        train_and_save_head(
            dataset_path=args.dataset,
            exemplars_path=args.exemplars,
            extra_jsonl=args.extra_jsonl,
            embedding_provider=args.embedding_provider,
            version=args.version,
            model_type=args.model_type,
            l2_reg=args.l2_reg,
            lr=args.lr,
            epochs=args.epochs,
            hidden_dim=args.hidden_dim,
            val_ratio=args.val_ratio,
            seed=args.seed,
            heads_root=args.heads_root,
            class_balanced=bool(args.class_balanced),
            min_precision=args.min_precision,
        )
    )
    logger.info("Trained head %s", json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
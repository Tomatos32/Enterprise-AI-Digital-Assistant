"""Pure-numpy lightweight classifier head runtime for Tier 1.5 semantic routing.

Loads engine-scoped ``head_v{n}.npz`` (strictly ``allow_pickle=False``) alongside
``head_meta.json``, validates embedding engine/model/dimension/label compatibility
and the ``eligible_to_replace_knn`` promotion gate, and produces temperature-scaled
calibrated class probabilities with zero extra embedding calls.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
import math
from pathlib import Path
import re
import threading
from typing import Any, Mapping, Optional, Sequence

import numpy as np

logger = logging.getLogger(__name__)

HEADS_ROOT_DIR = Path(__file__).resolve().parent / "heads"
SCHEMA_VERSION = "1.0.0"
_DISABLED_VERSIONS = frozenset({"", "off", "none", "disabled"})
_SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SLUG_NON_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_MULTISCORE_RE = re.compile(r"_+")

_HEAD_LOCK = threading.RLock()
_HEAD_CACHE: dict[tuple[str, str, str, str, bool], "ClassifierHead"] = {}
_WARNED_HEAD_KEYS: set[tuple[str, str, str]] = set()


def slugify_engine_fingerprint(fingerprint: str) -> str:
    """Convert an engine fingerprint (``provider:model:dim``) into a safe directory slug."""
    raw = (fingerprint or "").strip()
    if not raw:
        return "unknown"
    parts = raw.split(":")
    normalized_parts = [part.replace("/", "-") for part in parts if part]
    slug = "_".join(normalized_parts)
    slug = _SLUG_NON_SAFE_RE.sub("_", slug)
    slug = _MULTISCORE_RE.sub("_", slug).strip("._-")
    return slug or "unknown"


def _normalize_version(version: Optional[str]) -> str:
    cleaned = (version or "").strip()
    if cleaned.lower() in _DISABLED_VERSIONS:
        return ""
    return cleaned


def _is_safe_version(version: str) -> bool:
    return bool(
        version
        and _SAFE_VERSION_RE.match(version)
        and ".." not in version
        and "/" not in version
        and "\\" not in version
    )


def _compute_file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _warn_once(version: str, fingerprint: str, reason: str, message: str, *args: Any) -> None:
    key = (version, fingerprint, reason)
    with _HEAD_LOCK:
        if key in _WARNED_HEAD_KEYS:
            return
        _WARNED_HEAD_KEYS.add(key)
    logger.warning(message, *args)


def clear_classifier_head_cache() -> None:
    """Clear cached classifier heads and warning deduplication state."""
    with _HEAD_LOCK:
        _HEAD_CACHE.clear()
        _WARNED_HEAD_KEYS.clear()


def apply_temperature_softmax(logits: np.ndarray, temperature: float) -> np.ndarray:
    """Compute numerically stable temperature-scaled softmax probabilities."""
    temp = float(temperature)
    if not math.isfinite(temp) or temp <= 0.0:
        raise ValueError(f"Temperature must be finite and > 0, got {temperature!r}")
    scaled = np.asarray(logits, dtype=np.float64) / temp
    shifted = scaled - np.max(scaled, axis=-1, keepdims=True)
    exps = np.exp(shifted)
    denom = np.sum(exps, axis=-1, keepdims=True)
    return exps / denom


@dataclass(frozen=True)
class HeadPrediction:
    """Single-query prediction produced by a loaded ``ClassifierHead``."""

    label: str
    intent: Optional[str]
    tool_hint: Optional[str]
    probability: float
    top2_prob: float
    margin: float
    probs_by_label: dict[str, float]
    head_version: str
    temperature: float
    model_type: str


class ClassifierHead:
    """Pure-numpy linear softmax or 1-hidden-layer ReLU MLP classifier head."""

    def __init__(
        self,
        *,
        meta: Mapping[str, Any],
        weights: Mapping[str, np.ndarray],
        label_metadata: Optional[Mapping[str, tuple[str, Optional[str], str]]] = None,
    ) -> None:
        self._meta = dict(meta)
        self._head_version = str(meta["head_version"])
        self._model_type = str(meta.get("model_type", "linear_softmax"))
        self._labels: tuple[str, ...] = tuple(str(lbl) for lbl in meta["labels"])
        self._embedding_engine = str(meta["embedding_engine"])
        self._embedding_model = str(meta["embedding_model"])
        self._embedding_dim = int(meta["embedding_dim"])
        self._engine_fingerprint = str(meta["engine_fingerprint"])
        self._temperature = float(meta["temperature"])
        self._eligible = bool(meta.get("eligible_to_replace_knn", False))
        self._head_tau_hi = float(meta.get("head_tau_hi", 0.70))
        self._head_tau_lo = float(meta.get("head_tau_lo", 0.35))
        self._head_margin_delta = float(meta.get("head_margin_delta", 0.15))
        raw_buckets = meta.get("confidence_buckets")
        self._confidence_buckets: list[dict[str, Any]] = (
            [dict(b) for b in raw_buckets if isinstance(b, Mapping)]
            if isinstance(raw_buckets, list)
            else []
        )
        self._label_metadata: dict[str, tuple[str, Optional[str], str]] = (
            dict(label_metadata) if label_metadata is not None else {}
        )

        self._mean = np.asarray(weights["mean"], dtype=np.float32)
        if self._model_type == "linear_softmax":
            self._W: Optional[np.ndarray] = np.asarray(weights["W"], dtype=np.float32)
            self._b: Optional[np.ndarray] = np.asarray(weights["b"], dtype=np.float32)
            self._W1: Optional[np.ndarray] = None
            self._b1: Optional[np.ndarray] = None
            self._W2: Optional[np.ndarray] = None
            self._b2: Optional[np.ndarray] = None
        elif self._model_type == "mlp":
            self._W = None
            self._b = None
            self._W1 = np.asarray(weights["W1"], dtype=np.float32)
            self._b1 = np.asarray(weights["b1"], dtype=np.float32)
            self._W2 = np.asarray(weights["W2"], dtype=np.float32)
            self._b2 = np.asarray(weights["b2"], dtype=np.float32)
        else:
            raise ValueError(f"Unsupported classifier head model_type: {self._model_type!r}")

    @property
    def meta(self) -> dict[str, Any]:
        return dict(self._meta)

    @property
    def head_version(self) -> str:
        return self._head_version

    @property
    def model_type(self) -> str:
        return self._model_type

    @property
    def labels(self) -> tuple[str, ...]:
        return self._labels

    @property
    def embedding_engine(self) -> str:
        return self._embedding_engine

    @property
    def embedding_model(self) -> str:
        return self._embedding_model

    @property
    def embedding_dim(self) -> int:
        return self._embedding_dim

    @property
    def engine_fingerprint(self) -> str:
        return self._engine_fingerprint

    @property
    def temperature(self) -> float:
        return self._temperature

    @property
    def eligible_to_replace_knn(self) -> bool:
        return self._eligible

    @property
    def head_tau_hi(self) -> float:
        return self._head_tau_hi

    @property
    def head_tau_lo(self) -> float:
        return self._head_tau_lo

    @property
    def head_margin_delta(self) -> float:
        return self._head_margin_delta

    @property
    def confidence_buckets(self) -> list[dict[str, Any]]:
        return list(self._confidence_buckets)

    def _compute_logits(self, vec_norm: np.ndarray) -> np.ndarray:
        centered = vec_norm - self._mean
        if self._model_type == "linear_softmax":
            assert self._W is not None and self._b is not None
            return (centered @ self._W + self._b).astype(np.float64)
        assert (
            self._W1 is not None
            and self._b1 is not None
            and self._W2 is not None
            and self._b2 is not None
        )
        hidden = np.maximum(0.0, centered @ self._W1 + self._b1)
        return (hidden @ self._W2 + self._b2).astype(np.float64)

    def predict_batch_probs(self, matrix: np.ndarray) -> np.ndarray:
        """Compute temperature-scaled probabilities for an ``[N, D]`` matrix."""
        arr = np.asarray(matrix, dtype=np.float32)
        if arr.ndim != 2 or arr.shape[1] != self._embedding_dim:
            raise ValueError(
                f"Expected matrix shape [N, {self._embedding_dim}], got {arr.shape!r}"
            )
        if not np.all(np.isfinite(arr)):
            raise ValueError("Input embedding matrix contains non-finite values.")
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        if np.any(norms <= 0.0) or not np.all(np.isfinite(norms)):
            raise ValueError("Input embedding matrix contains zero-norm vectors.")
        normed = arr / norms
        logits = self._compute_logits(normed)
        return apply_temperature_softmax(logits, self._temperature)

    def predict(self, query_vec: Sequence[float]) -> Optional[HeadPrediction]:
        """Predict label and calibrated probabilities for a single query embedding."""
        if query_vec is None or len(query_vec) != self._embedding_dim:
            return None
        try:
            q = np.asarray(query_vec, dtype=np.float32)
        except (TypeError, ValueError):
            return None
        if q.ndim != 1 or q.shape[0] != self._embedding_dim or not np.all(np.isfinite(q)):
            return None
        q_norm = float(np.linalg.norm(q))
        if q_norm <= 0.0 or not math.isfinite(q_norm):
            return None

        logits = self._compute_logits(q / q_norm)
        if not np.all(np.isfinite(logits)):
            return None
        probs = apply_temperature_softmax(logits, self._temperature)
        if not np.all(np.isfinite(probs)):
            return None

        order = np.argsort(-probs, kind="stable")
        top1_idx = int(order[0])
        p1 = float(probs[top1_idx])
        p2 = float(probs[int(order[1])]) if len(order) > 1 else 0.0
        top_label = self._labels[top1_idx]
        meta_entry = self._label_metadata.get(top_label)
        intent = meta_entry[0] if meta_entry is not None else None
        tool_hint = meta_entry[1] if meta_entry is not None else None
        probs_by_label = {
            self._labels[idx]: float(probs[idx]) for idx in range(len(self._labels))
        }
        return HeadPrediction(
            label=top_label,
            intent=intent,
            tool_hint=tool_hint,
            probability=p1,
            top2_prob=p2,
            margin=p1 - p2,
            probs_by_label=probs_by_label,
            head_version=self._head_version,
            temperature=self._temperature,
            model_type=self._model_type,
        )


def _extract_engine_identity(engine_info: Mapping[str, Any]) -> tuple[str, str, int, str]:
    fingerprint = str(engine_info.get("fingerprint") or "").strip()
    provider = str(engine_info.get("provider") or "").strip()
    model = str(engine_info.get("model") or "").strip()
    try:
        dim = int(engine_info.get("dimension") or 0)
    except (TypeError, ValueError):
        dim = 0
    if fingerprint and (not provider or not model or dim <= 0):
        parts = fingerprint.split(":")
        if len(parts) >= 3:
            if not provider:
                provider = parts[0].strip()
            if not model:
                model = ":".join(parts[1:-1]).strip()
            if dim <= 0:
                try:
                    dim = int(parts[-1].strip())
                except ValueError:
                    dim = 0
    return provider, model, dim, fingerprint


def resolve_head_dir(
    version: str,
    engine_fingerprint: str,
    *,
    base_dir: Path | str = HEADS_ROOT_DIR,
) -> Optional[Path]:
    """Resolve the directory holding ``head_meta.json`` and ``head_v{n}.npz``."""
    ver = _normalize_version(version)
    if not _is_safe_version(ver):
        return None
    root = Path(base_dir)
    if not root.exists() or not root.is_dir():
        return None

    # Allow flat directory layout (useful for isolated unit tests with tmp_path).
    flat_meta = root / "head_meta.json"
    if flat_meta.is_file():
        return root

    slug = slugify_engine_fingerprint(engine_fingerprint)
    candidate = (root / slug / ver).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        return None
    if (candidate / "head_meta.json").is_file():
        return candidate
    return None


def _validate_numeric_array(arr: np.ndarray, expected_shape: tuple[int, ...], name: str) -> None:
    if not isinstance(arr, np.ndarray):
        raise ValueError(f"Weight {name!r} is not a numpy array.")
    if arr.dtype.kind not in ("f", "i", "u"):
        raise ValueError(f"Weight {name!r} has non-numeric dtype {arr.dtype!r}.")
    if tuple(arr.shape) != expected_shape:
        raise ValueError(
            f"Weight {name!r} shape mismatch: got {tuple(arr.shape)}, expected {expected_shape}."
        )
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"Weight {name!r} contains non-finite values.")


def _validate_and_load_weights(
    npz_path: Path,
    *,
    model_type: str,
    dim: int,
    num_classes: int,
) -> dict[str, np.ndarray]:
    with np.load(npz_path, allow_pickle=False) as archive:
        keys = set(archive.files)
        if "mean" not in keys:
            raise ValueError("Missing 'mean' array in head artifact.")
        mean = np.asarray(archive["mean"], dtype=np.float32)
        _validate_numeric_array(mean, (dim,), "mean")

        if model_type == "linear_softmax":
            if "W" not in keys or "b" not in keys:
                raise ValueError("Missing 'W' or 'b' array for linear_softmax head.")
            w = np.asarray(archive["W"], dtype=np.float32)
            b = np.asarray(archive["b"], dtype=np.float32)
            _validate_numeric_array(w, (dim, num_classes), "W")
            _validate_numeric_array(b, (num_classes,), "b")
            return {"mean": mean, "W": w, "b": b}

        if model_type == "mlp":
            required = ("W1", "b1", "W2", "b2")
            if any(k not in keys for k in required):
                raise ValueError("Missing MLP weight arrays (W1, b1, W2, b2).")
            w1 = np.asarray(archive["W1"], dtype=np.float32)
            b1 = np.asarray(archive["b1"], dtype=np.float32)
            w2 = np.asarray(archive["W2"], dtype=np.float32)
            b2 = np.asarray(archive["b2"], dtype=np.float32)
            if w1.ndim != 2 or w1.shape[0] != dim or w1.shape[1] <= 0:
                raise ValueError(f"Invalid MLP W1 shape: {w1.shape!r}")
            hidden_dim = int(w1.shape[1])
            _validate_numeric_array(w1, (dim, hidden_dim), "W1")
            _validate_numeric_array(b1, (hidden_dim,), "b1")
            _validate_numeric_array(w2, (hidden_dim, num_classes), "W2")
            _validate_numeric_array(b2, (num_classes,), "b2")
            return {"mean": mean, "W1": w1, "b1": b1, "W2": w2, "b2": b2}

        raise ValueError(f"Unsupported model_type: {model_type!r}")


def _resolve_artifact_filename(meta: Mapping[str, Any], head_version: str) -> str:
    raw = meta.get("artifact_file")
    if isinstance(raw, str) and raw.strip():
        candidate = raw.strip()
        if Path(candidate).name != candidate or ".." in candidate or not candidate.endswith(".npz"):
            raise ValueError(f"Unsafe artifact_file in head_meta.json: {candidate!r}")
        return candidate
    return f"head_{head_version}.npz"


def load_classifier_head(
    version: Optional[str],
    engine_info: Mapping[str, Any],
    *,
    base_dir: Path | str = HEADS_ROOT_DIR,
    allow_unpromoted: bool = False,
    label_metadata: Optional[Mapping[str, tuple[str, Optional[str], str]]] = None,
) -> Optional[ClassifierHead]:
    """Load and strictly validate a classifier head, returning ``None`` on any mismatch."""
    ver = _normalize_version(version)
    if not ver:
        return None

    provider, model, dim, fingerprint = _extract_engine_identity(engine_info)
    if not _is_safe_version(ver):
        _warn_once(
            ver,
            fingerprint,
            "invalid_version",
            "[ClassifierHead] Rejected unsafe head version %r; falling back to kNN.",
            ver,
        )
        return None

    if not provider or not model or dim <= 0 or not fingerprint:
        _warn_once(
            ver,
            fingerprint,
            "invalid_engine",
            "[ClassifierHead] Incomplete embedding engine identity %r; falling back to kNN.",
            dict(engine_info),
        )
        return None

    head_dir = resolve_head_dir(ver, fingerprint, base_dir=base_dir)
    if head_dir is None:
        _warn_once(
            ver,
            fingerprint,
            "missing_dir",
            "[ClassifierHead] Head artifact not found for version=%s fp=%s; falling back to kNN.",
            ver,
            fingerprint,
        )
        return None

    meta_path = head_dir / "head_meta.json"
    try:
        meta_sha = _compute_file_sha256(meta_path)
    except OSError as exc:
        _warn_once(
            ver,
            fingerprint,
            "meta_read_error",
            "[ClassifierHead] Failed reading %s (%s); falling back to kNN.",
            meta_path,
            exc,
        )
        return None

    cache_key = (str(head_dir.resolve()), ver, fingerprint, meta_sha, bool(allow_unpromoted))
    with _HEAD_LOCK:
        cached = _HEAD_CACHE.get(cache_key)
        if cached is not None:
            return cached

    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if not isinstance(meta, Mapping):
            raise ValueError("head_meta.json must be a JSON object.")

        meta_version = str(meta.get("head_version") or "").strip()
        if not meta_version:
            raise ValueError("Missing 'head_version' in head_meta.json.")
        if meta_version != ver:
            raise ValueError(
                f"head_version mismatch: requested={ver!r} artifact={meta_version!r}"
            )

        meta_engine = str(meta.get("embedding_engine") or "").strip()
        meta_model = str(meta.get("embedding_model") or "").strip()
        meta_dim = int(meta.get("embedding_dim") or 0)
        meta_fp = str(meta.get("engine_fingerprint") or "").strip()
        if meta_engine != provider:
            raise ValueError(
                f"embedding_engine mismatch: active={provider!r} artifact={meta_engine!r}"
            )
        if meta_model != model:
            raise ValueError(
                f"embedding_model mismatch: active={model!r} artifact={meta_model!r}"
            )
        if meta_dim != dim:
            raise ValueError(
                f"embedding_dim mismatch: active={dim} artifact={meta_dim}"
            )
        if meta_fp != fingerprint:
            raise ValueError(
                f"engine_fingerprint mismatch: active={fingerprint!r} artifact={meta_fp!r}"
            )

        raw_labels = meta.get("labels")
        if not isinstance(raw_labels, list) or not raw_labels:
            raise ValueError("head_meta.json 'labels' must be a non-empty list.")
        labels = [str(lbl).strip() for lbl in raw_labels]
        if any(not lbl for lbl in labels) or len(set(labels)) != len(labels):
            raise ValueError("head_meta.json 'labels' contains empty or duplicate entries.")
        if label_metadata is not None:
            unknown = [lbl for lbl in labels if lbl not in label_metadata]
            if unknown:
                raise ValueError(f"Unknown label(s) in head_meta.json: {unknown[:5]}")

        temperature = float(meta.get("temperature", 0.0))
        if not math.isfinite(temperature) or temperature <= 0.0:
            raise ValueError(f"Invalid temperature {temperature!r}; must be finite and > 0.")

        for param_name in ("head_tau_hi", "head_tau_lo", "head_margin_delta"):
            if param_name in meta:
                val = float(meta[param_name])
                if not math.isfinite(val):
                    raise ValueError(f"Non-finite {param_name}={val!r}")

        eligible = bool(meta.get("eligible_to_replace_knn", False))
        if not allow_unpromoted and not eligible:
            raise ValueError(
                "Classifier head did not pass promotion gate (eligible_to_replace_knn=False)."
            )

        model_type = str(meta.get("model_type") or "linear_softmax").strip()
        artifact_file = _resolve_artifact_filename(meta, meta_version)
        npz_path = (head_dir / artifact_file).resolve()
        try:
            npz_path.relative_to(head_dir.resolve())
        except ValueError as exc:
            raise ValueError("Artifact path escapes head directory.") from exc
        if not npz_path.is_file():
            raise ValueError(f"Missing weight artifact: {npz_path.name}")

        weights = _validate_and_load_weights(
            npz_path,
            model_type=model_type,
            dim=dim,
            num_classes=len(labels),
        )
        head = ClassifierHead(
            meta=meta,
            weights=weights,
            label_metadata=label_metadata,
        )
    except Exception as exc:
        _warn_once(
            ver,
            fingerprint,
            f"validation_error:{type(exc).__name__}:{exc}",
            "[ClassifierHead] Rejected head version=%s fp=%s (%s); falling back to kNN.",
            ver,
            fingerprint,
            exc,
        )
        return None

    with _HEAD_LOCK:
        _HEAD_CACHE[cache_key] = head
    return head


def save_classifier_head(
    out_dir: Path | str,
    *,
    meta: Mapping[str, Any],
    weights: Mapping[str, np.ndarray],
) -> tuple[Path, Path]:
    """Persist ``head_v{n}.npz`` and ``head_meta.json`` deterministically."""
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    head_version = str(meta["head_version"]).strip()
    if not _is_safe_version(head_version):
        raise ValueError(f"Unsafe head_version: {head_version!r}")

    artifact_name = _resolve_artifact_filename(meta, head_version)
    npz_path = target_dir / artifact_name
    meta_path = target_dir / "head_meta.json"

    arrays_to_save: dict[str, np.ndarray] = {}
    for key in sorted(weights.keys()):
        arr = np.asarray(weights[key], dtype=np.float32)
        if not np.all(np.isfinite(arr)):
            raise ValueError(f"Cannot save non-finite weight array {key!r}.")
        arrays_to_save[key] = arr

    np.savez(npz_path, **arrays_to_save)  # type: ignore[arg-type]

    payload = dict(meta)
    payload["schema_version"] = str(payload.get("schema_version") or SCHEMA_VERSION)
    payload["artifact_file"] = artifact_name
    meta_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return npz_path, meta_path
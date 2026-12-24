"""Reusable in-memory L2-normalized cosine similarity index for semantic routing.

Designed to stay dependency-light (numpy with pure-Python fallback) and decoupled
from Qdrant so downstream features (e.g., Issue-0104 tool retrieval, Issue-0106
model-based guardrails) can reuse the same index abstraction.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import math
import threading
from typing import Any, Mapping, Optional, Sequence
import unicodedata

from backend.rag import embeddings as embeddings_mod

try:
    import numpy as np

    _HAS_NUMPY = True
except ImportError:  # pragma: no cover - fallback when numpy is absent
    np = None  # type: ignore[assignment]
    _HAS_NUMPY = False

logger = logging.getLogger(__name__)

_CACHE_LOCK = threading.RLock()
_INDEX_CACHE: dict[tuple[str, int, str], "EmbeddingIndex"] = {}
_DEFAULT_BATCH_SIZE = 32


def normalize_text_for_match(text: str) -> str:
    """Normalize text via NFKC, lowercase, and stripped whitespace/punctuation.

    Mirrors ``benchmark.agent_eval.schema.normalize_utterance`` without importing
    benchmark code into backend runtime modules.
    """
    nfkc = unicodedata.normalize("NFKC", text or "").lower()
    chars: list[str] = []
    for ch in nfkc:
        cat = unicodedata.category(ch)
        if ch.isspace() or cat[0] in ("P", "Z"):
            continue
        chars.append(ch)
    return "".join(chars)


@dataclass(frozen=True)
class IndexHit:
    """Single exemplar cosine-similarity match."""

    label: str
    score: float
    text: str
    item_index: int


@dataclass(frozen=True)
class LabelScore:
    """Aggregated top-k mean similarity score for a single label."""

    label: str
    score: float
    top_hits: tuple[IndexHit, ...]


def _is_valid_vector(vec: Sequence[float], expected_dim: Optional[int] = None) -> bool:
    if not vec:
        return False
    if expected_dim is not None and len(vec) != expected_dim:
        return False
    for value in vec:
        if not math.isfinite(float(value)):
            return False
    return True


def _l2_normalize_python(vec: Sequence[float]) -> Optional[list[float]]:
    sq_sum = 0.0
    out: list[float] = []
    for raw in vec:
        val = float(raw)
        if not math.isfinite(val):
            return None
        out.append(val)
        sq_sum += val * val
    norm = math.sqrt(sq_sum)
    if norm <= 0.0 or not math.isfinite(norm):
        return None
    return [v / norm for v in out]


class EmbeddingIndex:
    """Thread-safe in-memory L2-normalized cosine similarity index."""

    def __init__(
        self,
        *,
        cache_key: tuple[str, int, str],
        engine_fingerprint: str,
        items: Sequence[tuple[str, str]],
        matrix: Any,
        normalized_texts: Optional[Sequence[str]] = None,
    ) -> None:
        item_list = [(str(label), str(text)) for label, text in items]
        if not item_list:
            raise ValueError("EmbeddingIndex requires at least one item.")

        self._cache_key = (str(cache_key[0]), int(cache_key[1]), str(cache_key[2]))
        self._engine_fingerprint = str(engine_fingerprint)
        self._items: tuple[tuple[str, str], ...] = tuple(item_list)

        if normalized_texts is not None:
            if len(normalized_texts) != len(item_list):
                raise ValueError("normalized_texts length must match items length.")
            self._normalized_texts = tuple(str(t) for t in normalized_texts)
        else:
            self._normalized_texts = tuple(normalize_text_for_match(t) for _, t in item_list)

        if _HAS_NUMPY:
            arr = np.asarray(matrix, dtype=np.float32)
            if arr.ndim != 2 or arr.shape[0] != len(item_list) or arr.shape[1] == 0:
                raise ValueError(f"Invalid embedding matrix shape: {arr.shape!r}")
            if not np.all(np.isfinite(arr)):
                raise ValueError("Embedding matrix contains non-finite values.")
            norms = np.linalg.norm(arr, axis=1, keepdims=True)
            if np.any(norms <= 0.0) or not np.all(np.isfinite(norms)):
                raise ValueError("Embedding matrix contains zero-norm or invalid vectors.")
            self._matrix_np: Any = arr / norms
            self._matrix_py: Optional[list[list[float]]] = None
            self._dimension = int(self._matrix_np.shape[1])
        else:  # pragma: no cover - pure-Python fallback
            py_rows: list[list[float]] = []
            dim = -1
            for row in matrix:
                normed = _l2_normalize_python(row)
                if normed is None:
                    raise ValueError("Embedding matrix contains invalid or zero-norm vectors.")
                if dim < 0:
                    dim = len(normed)
                elif len(normed) != dim:
                    raise ValueError("Embedding matrix rows have inconsistent dimensions.")
                py_rows.append(normed)
            if len(py_rows) != len(item_list) or dim <= 0:
                raise ValueError("Invalid embedding matrix dimensions.")
            self._matrix_np = None
            self._matrix_py = py_rows
            self._dimension = dim

        label_indices: dict[str, list[int]] = {}
        for idx, (label, _) in enumerate(self._items):
            label_indices.setdefault(label, []).append(idx)
        self._label_indices: dict[str, tuple[int, ...]] = {
            label: tuple(indices) for label, indices in sorted(label_indices.items())
        }

    @property
    def cache_key(self) -> tuple[str, int, str]:
        """Cache key tuple ``(content_sha256, embedding_dim, provider_name)``."""
        return self._cache_key

    @property
    def engine_fingerprint(self) -> str:
        """Full engine identity ``provider:model:dim``."""
        return self._engine_fingerprint

    @property
    def dimension(self) -> int:
        return self._dimension

    @property
    def size(self) -> int:
        return len(self._items)

    @property
    def labels(self) -> tuple[str, ...]:
        return tuple(self._label_indices.keys())

    def _compute_similarities(self, query_vec: Sequence[float]) -> Optional[list[float]]:
        if not _is_valid_vector(query_vec, expected_dim=self._dimension):
            logger.warning(
                "[EmbeddingIndex] Invalid query vector (len=%s, expected=%s).",
                len(query_vec) if query_vec is not None else 0,
                self._dimension,
            )
            return None

        if _HAS_NUMPY and self._matrix_np is not None:
            q = np.asarray(query_vec, dtype=np.float32)
            if not np.all(np.isfinite(q)):
                logger.warning("[EmbeddingIndex] Query vector contains non-finite values.")
                return None
            q_norm = float(np.linalg.norm(q))
            if q_norm <= 0.0 or not math.isfinite(q_norm):
                logger.warning("[EmbeddingIndex] Query vector has zero or invalid norm.")
                return None
            sims = self._matrix_np @ (q / q_norm)
            if not np.all(np.isfinite(sims)):
                logger.warning("[EmbeddingIndex] Computed similarities contain non-finite values.")
                return None
            return [float(x) for x in sims.tolist()]

        normed_q = _l2_normalize_python(query_vec)
        if normed_q is None or self._matrix_py is None:
            return None
        return [float(sum(a * b for a, b in zip(row, normed_q))) for row in self._matrix_py]

    def search_topk(self, query_vec: Sequence[float], k: int = 10) -> list[IndexHit]:
        """Return the top-k individual exemplar hits ordered by descending cosine score."""
        if k <= 0:
            return []
        sims = self._compute_similarities(query_vec)
        if sims is None:
            return []

        ranked = sorted(
            (
                (sims[idx], self._items[idx][0], self._items[idx][1], idx)
                for idx in range(len(self._items))
            ),
            key=lambda row: (-row[0], row[1], row[3]),
        )
        return [
            IndexHit(label=label, score=score, text=text, item_index=idx)
            for score, label, text, idx in ranked[:k]
        ]

    def score_labels_top_mean(
        self,
        query_vec: Sequence[float],
        *,
        per_label_k: int = 3,
        top_labels: int = 5,
        exclude_normalized_text: Optional[str] = None,
    ) -> list[LabelScore]:
        """Score each label by the mean cosine similarity of its top-k exemplars.

        When ``exclude_normalized_text`` is provided, matching exemplars are skipped
        (Leave-One-Out support for calibration).
        """
        sims = self._compute_similarities(query_vec)
        if sims is None:
            return []

        excluded_norm = (
            normalize_text_for_match(exclude_normalized_text)
            if exclude_normalized_text
            else None
        )
        k_eff = max(1, int(per_label_k))
        label_scores: list[LabelScore] = []

        for label, indices in self._label_indices.items():
            candidates: list[IndexHit] = []
            for idx in indices:
                if excluded_norm and self._normalized_texts[idx] == excluded_norm:
                    continue
                item_label, item_text = self._items[idx]
                candidates.append(
                    IndexHit(label=item_label, score=sims[idx], text=item_text, item_index=idx)
                )
            if not candidates:
                continue
            candidates.sort(key=lambda hit: (-hit.score, hit.item_index))
            top_hits = tuple(candidates[:k_eff])
            mean_score = sum(hit.score for hit in top_hits) / len(top_hits)
            label_scores.append(
                LabelScore(label=label, score=float(mean_score), top_hits=top_hits)
            )

        label_scores.sort(key=lambda entry: (-entry.score, entry.label))
        if top_labels <= 0:
            return label_scores
        return label_scores[:top_labels]


def clear_embedding_index_cache() -> None:
    """Clear all cached in-memory embedding indexes."""
    with _CACHE_LOCK:
        _INDEX_CACHE.clear()


async def abuild_or_get_embedding_index(
    label_texts: Mapping[str, Sequence[str]],
    *,
    content_sha256: str,
    force_rebuild: bool = False,
    batch_size: int = _DEFAULT_BATCH_SIZE,
) -> Optional[EmbeddingIndex]:
    """Return a cached or freshly built ``EmbeddingIndex``, failing open with ``None``."""
    try:
        engine_info = embeddings_mod.get_embedding_engine_info()
        provider = str(engine_info.get("provider") or "").strip()
        engine_dim = int(engine_info.get("dimension") or 0)
        engine_fp = str(engine_info.get("fingerprint") or "").strip()
    except Exception as exc:
        logger.warning("[EmbeddingIndex] Embedding engine unavailable: %s", exc)
        return None

    if not provider or engine_dim <= 0 or not engine_fp:
        logger.warning(
            "[EmbeddingIndex] Incomplete engine metadata: provider=%r dim=%r fp=%r",
            provider,
            engine_dim,
            engine_fp,
        )
        return None

    cache_key = (str(content_sha256), engine_dim, provider)
    if not force_rebuild:
        with _CACHE_LOCK:
            cached = _INDEX_CACHE.get(cache_key)
            if cached is not None and cached.engine_fingerprint == engine_fp:
                return cached

    items: list[tuple[str, str]] = []
    texts: list[str] = []
    for label in sorted(label_texts.keys()):
        for raw_text in label_texts[label]:
            cleaned = str(raw_text).strip()
            if not cleaned:
                continue
            items.append((str(label), cleaned))
            texts.append(cleaned)

    if not items:
        logger.warning("[EmbeddingIndex] No exemplar texts provided for index build.")
        return None

    chunk_size = max(1, int(batch_size))
    vectors: list[list[float]] = []
    try:
        for start in range(0, len(texts), chunk_size):
            batch = texts[start : start + chunk_size]
            batch_vecs = await embeddings_mod.aget_embeddings_batch(batch)
            if len(batch_vecs) != len(batch):
                logger.warning(
                    "[EmbeddingIndex] Batch vector count mismatch: expected=%d got=%d",
                    len(batch),
                    len(batch_vecs),
                )
                return None
            vectors.extend(batch_vecs)
    except Exception as exc:
        logger.warning("[EmbeddingIndex] Failed to embed exemplars: %s", exc)
        return None

    first_dim = len(vectors[0]) if vectors and vectors[0] else 0
    if first_dim <= 0:
        logger.warning("[EmbeddingIndex] Embedding backend returned empty vectors.")
        return None
    if first_dim != engine_dim:
        logger.warning(
            "[EmbeddingIndex] Vector dimension mismatch: engine_dim=%d actual_dim=%d",
            engine_dim,
            first_dim,
        )
        return None
    for idx, vec in enumerate(vectors):
        if not _is_valid_vector(vec, expected_dim=first_dim):
            logger.warning(
                "[EmbeddingIndex] Invalid vector at exemplar index=%d (len=%d).",
                idx,
                len(vec),
            )
            return None

    try:
        index = EmbeddingIndex(
            cache_key=cache_key,
            engine_fingerprint=engine_fp,
            items=items,
            matrix=vectors,
        )
    except ValueError as exc:
        logger.warning("[EmbeddingIndex] Failed to construct index: %s", exc)
        return None

    with _CACHE_LOCK:
        _INDEX_CACHE[cache_key] = index

    logger.info(
        "[EmbeddingIndex] Built index fp=%s items=%d labels=%d dim=%d sha=%s",
        engine_fp,
        index.size,
        len(index.labels),
        index.dimension,
        str(content_sha256)[:12],
    )
    return index
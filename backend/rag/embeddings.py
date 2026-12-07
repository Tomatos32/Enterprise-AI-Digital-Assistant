"""Unified Embedding Engine Architecture with Real Neural Backends.

Supported Backends:
1. FastEmbed: Local ONNX-based ultra-fast embeddings (e.g., BAAI/bge-small-zh-v1.5 [512d], Qwen/Qwen3-Embedding-0.6B [1024d]).
2. OpenAI-Compatible / SiliconFlow API: SiliconFlow, OpenAI, DashScope, or local vLLM / Ollama (trust_env=False).
3. Local Semantic Engine: Explicit/test-only zero-dependency N-Gram TF-IDF projection engine (NEVER silent production fallback).
"""

from abc import ABC, abstractmethod
import asyncio
import hashlib
import inspect
import logging
import math
import re
import threading
from typing import Any, Dict, List, Optional, Tuple
import httpx

from backend.core.config import settings
from backend.core.http_pool import get_async_http_client
from backend.core.metrics import record_llm_tokens
from backend.core.resilience import acquire_subsystem_semaphore, async_retry_with_backoff
from backend.db.session import is_testing_mode

logger = logging.getLogger(__name__)

_ENGINE_LOCK = threading.RLock()
_global_embedding_engine: Optional["BaseEmbeddingEngine"] = None

_SILICONFLOW_DEFAULT_BASE = "https://api.siliconflow.cn/v1"

MODEL_NATIVE_DIMENSIONS: Dict[str, int] = {
    "BAAI/bge-small-zh-v1.5": 512,
    "BAAI/bge-small-en-v1.5": 384,
    "BAAI/bge-small-en": 384,
    "BAAI/bge-base-zh-v1.5": 768,
    "BAAI/bge-base-en-v1.5": 768,
    "BAAI/bge-base-en": 768,
    "BAAI/bge-large-zh-v1.5": 1024,
    "BAAI/bge-large-en-v1.5": 1024,
    "BAAI/bge-large-zh": 1024,
    "BAAI/bge-m3": 1024,
    "Pro/BAAI/bge-m3": 1024,
    "Qwen/Qwen3-Embedding-8B": 4096,
    "Qwen/Qwen3-Embedding-4B": 2560,
    "Qwen/Qwen3-Embedding-0.6B": 1024,
    "Qwen/Qwen3-Embedding-0.6B-Q": 1024,
    "intfloat/multilingual-e5-large": 1024,
    "jinaai/jina-embeddings-v2-base-zh": 768,
    "text-embedding-3-small": 1536,
    "text-embedding-3-large": 3072,
    "text-embedding-ada-002": 1536,
    "nomic-embed-text": 768,
}


def _lookup_native_dimension(model_name: str) -> Optional[int]:
    if model_name in MODEL_NATIVE_DIMENSIONS:
        return MODEL_NATIVE_DIMENSIONS[model_name]
    lowered = model_name.strip().lower()
    for known, dim in MODEL_NATIVE_DIMENSIONS.items():
        if known.lower() == lowered:
            return dim
    return None


class BaseEmbeddingEngine(ABC):
    """Abstract Base Class for Embedding Providers."""

    @abstractmethod
    def embed_text(self, text: str, dim: Optional[int] = None) -> List[float]:
        """Embeds a single query or passage string."""
        pass

    @abstractmethod
    def embed_batch(self, texts: List[str], dim: Optional[int] = None) -> List[List[float]]:
        """Embeds a batch of passage strings."""
        pass

    async def aembed_text(self, text: str, dim: Optional[int] = None) -> List[float]:
        """Asynchronously embeds a single query or passage string."""
        return await asyncio.to_thread(self.embed_text, text, dim=dim)

    async def aembed_batch(self, texts: List[str], dim: Optional[int] = None) -> List[List[float]]:
        """Asynchronously embeds a batch of passage strings."""
        return await asyncio.to_thread(self.embed_batch, texts, dim=dim)

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Returns the provider name."""
        pass

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Returns the model name."""
        pass

    @property
    @abstractmethod
    def default_dimension(self) -> int:
        """Returns the native embedding vector dimension."""
        pass

    @property
    def dimension(self) -> int:
        """Alias exposing native embedding vector dimension."""
        return self.default_dimension

    @property
    def fingerprint(self) -> str:
        """Deterministic engine identity used to verify Qdrant collection vector compatibility."""
        return f"{self.provider_name}:{self.model_name}:{self.dimension}"


class FastEmbedEngine(BaseEmbeddingEngine):
    """Local ONNX Neural Embedding Engine powered by FastEmbed (native dimension, zero pseudo-padding)."""

    def __init__(
        self,
        model_name: str = "BAAI/bge-small-zh-v1.5",
        default_dim: Optional[int] = None,
        local_files_only: Optional[bool] = None,
    ):
        self._model_name = model_name
        self._requested_dim = int(default_dim) if default_dim is not None else None
        self._local_files_only = local_files_only
        self._model: Any = None
        known_dim = _lookup_native_dimension(self._model_name)
        if self._requested_dim is not None and known_dim is not None and self._requested_dim != known_dim:
            raise ValueError(
                f"FastEmbed model '{self._model_name}' has native dimension {known_dim}; "
                f"refusing pseudo-adaptation to mismatched dimension {self._requested_dim}."
            )
        self._dimension: Optional[int] = known_dim
        self._init_model()

    def _init_model(self) -> None:
        try:
            from fastembed import TextEmbedding  # type: ignore

            init_kwargs: Dict[str, Any] = {"model_name": self._model_name}
            if self._local_files_only is not None:
                try:
                    params = inspect.signature(TextEmbedding.__init__).parameters
                    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
                    if "local_files_only" in params or accepts_var_kw:
                        init_kwargs["local_files_only"] = self._local_files_only
                except (TypeError, ValueError):
                    pass

            self._model = TextEmbedding(**init_kwargs)
            if self._dimension is None:
                probe_vec = next(iter(self._model.embed(["probe"])))
                probe_list = probe_vec.tolist() if hasattr(probe_vec, "tolist") else list(probe_vec)
                self._dimension = len(probe_list)
            if self._requested_dim is not None and self._dimension is not None and self._requested_dim != self._dimension:
                native = self._dimension
                self._model = None
                raise ValueError(
                    f"FastEmbed model '{self._model_name}' has native dimension {native}; "
                    f"refusing pseudo-adaptation to mismatched dimension {self._requested_dim}."
                )
            logger.info(
                "FastEmbed engine initialized with model '%s' (native dim=%s)",
                self._model_name,
                self._dimension,
            )
        except ValueError:
            raise
        except Exception as exc:
            logger.warning("Failed to initialize FastEmbed model '%s': %s", self._model_name, exc)
            self._model = None

    @property
    def is_available(self) -> bool:
        return self._model is not None

    @property
    def provider_name(self) -> str:
        return "fastembed"

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def default_dimension(self) -> int:
        return int(self._dimension or self._requested_dim or 512)

    def _validate_dim(self, dim: Optional[int]) -> None:
        if dim is not None and self._dimension is not None and int(dim) != int(self._dimension):
            raise ValueError(
                f"Dimension mismatch for FastEmbed '{self._model_name}': "
                f"native={self._dimension}, requested={dim}"
            )

    def embed_text(self, text: str, dim: Optional[int] = None) -> List[float]:
        self._validate_dim(dim)
        if not self.is_available:
            raise RuntimeError("FastEmbed model is not available")
        embeddings = list(self._model.embed([text]))
        raw_vec = embeddings[0].tolist() if hasattr(embeddings[0], "tolist") else list(embeddings[0])
        vec = [float(x) for x in raw_vec]
        if self._dimension is None:
            self._dimension = len(vec)
        self._validate_dim(dim)
        return vec

    def embed_batch(self, texts: List[str], dim: Optional[int] = None) -> List[List[float]]:
        self._validate_dim(dim)
        if not self.is_available:
            raise RuntimeError("FastEmbed model is not available")
        if not texts:
            return []
        raw_embeddings = list(self._model.embed(texts))
        vectors = [
            [float(x) for x in (e.tolist() if hasattr(e, "tolist") else list(e))]
            for e in raw_embeddings
        ]
        if vectors and self._dimension is None:
            self._dimension = len(vectors[0])
        self._validate_dim(dim)
        return vectors

    async def aembed_text(self, text: str, dim: Optional[int] = None) -> List[float]:
        async with acquire_subsystem_semaphore("embedding"):
            return await asyncio.to_thread(self.embed_text, text, dim=dim)

    async def aembed_batch(self, texts: List[str], dim: Optional[int] = None) -> List[List[float]]:
        if not texts:
            return []
        async with acquire_subsystem_semaphore("embedding"):
            return await asyncio.to_thread(self.embed_batch, texts, dim=dim)


class OpenAIEmbeddingEngine(BaseEmbeddingEngine):
    """OpenAI-Compatible & SiliconFlow Embedding API Engine (proxy-isolated via trust_env=False)."""

    def __init__(
        self,
        api_base: Optional[str] = None,
        api_key: Optional[str] = None,
        model_name: str = "BAAI/bge-m3",
        default_dim: Optional[int] = None,
        provider: str = "openai_compatible",
        timeout: Optional[float] = None,
    ):
        resolved_base = (api_base or "").strip()
        if not resolved_base and provider == "siliconflow":
            resolved_base = _SILICONFLOW_DEFAULT_BASE
        if not resolved_base:
            raise ValueError("EMBEDDING_API_BASE is required for OpenAI-compatible embedding engine")
        self._api_base = resolved_base.rstrip("/")
        self._api_key = api_key.strip() if isinstance(api_key, str) and api_key.strip() else None
        self._model_name = model_name.strip() or "BAAI/bge-m3"
        self._explicit_dim = int(default_dim) if default_dim is not None else None
        self._detected_dim: Optional[int] = self._explicit_dim or _lookup_native_dimension(self._model_name)
        self._provider_name = (
            "siliconflow"
            if provider == "siliconflow" or "siliconflow" in self._api_base.lower()
            else "openai_compatible"
        )
        raw_timeout = timeout if timeout is not None else getattr(settings, "EMBEDDING_TIMEOUT", 15.0)
        self._timeout = max(1.0, float(raw_timeout))

    @property
    def provider_name(self) -> str:
        return self._provider_name

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def default_dimension(self) -> int:
        return int(self._detected_dim or self._explicit_dim or 1024)

    @staticmethod
    def _supports_matryoshka_dimensions(model_name: str) -> bool:
        lowered = model_name.strip().lower()
        return lowered.startswith("text-embedding-3") or "qwen3-embedding" in lowered

    def embed_text(self, text: str, dim: Optional[int] = None) -> List[float]:
        results = self.embed_batch([text], dim=dim)
        return results[0]

    def _build_request_spec(
        self, texts: List[str], dim: Optional[int] = None
    ) -> Tuple[str, Dict[str, str], Dict[str, Any], Optional[int], httpx.Timeout]:
        url = (
            self._api_base
            if self._api_base.endswith("/embeddings")
            else f"{self._api_base}/embeddings"
        )
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        payload: Dict[str, Any] = {
            "input": texts,
            "model": self._model_name,
        }
        requested_dim = int(dim) if dim is not None else self._explicit_dim
        if requested_dim is not None and self._supports_matryoshka_dimensions(self._model_name):
            payload["dimensions"] = requested_dim

        timeout_cfg = httpx.Timeout(
            connect=min(5.0, self._timeout),
            read=self._timeout,
            write=min(10.0, self._timeout),
            pool=5.0,
        )
        return url, headers, payload, requested_dim, timeout_cfg

    def _parse_response_vectors(
        self, data: Dict[str, Any], requested_dim: Optional[int]
    ) -> List[List[float]]:
        usage = data.get("usage")
        if isinstance(usage, dict):
            try:
                tok = int(usage.get("prompt_tokens") or usage.get("total_tokens") or 0)
                if tok > 0:
                    record_llm_tokens(f"embedding:{self._model_name}", "input", tok)
            except Exception:
                pass

        items = sorted(data["data"], key=lambda x: x["index"])
        vectors = [[float(v) for v in item["embedding"]] for item in items]
        if vectors and vectors[0]:
            actual_dim = len(vectors[0])
            self._detected_dim = actual_dim
            if requested_dim is not None and actual_dim != requested_dim:
                raise ValueError(
                    f"Embedding API returned {actual_dim}-d vectors for '{self._model_name}', "
                    f"expected {requested_dim}."
                )
        return vectors

    def embed_batch(self, texts: List[str], dim: Optional[int] = None) -> List[List[float]]:
        if not texts:
            return []
        url, headers, payload, requested_dim, timeout_cfg = self._build_request_spec(texts, dim=dim)
        with httpx.Client(trust_env=False, timeout=timeout_cfg) as client:
            resp = client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        return self._parse_response_vectors(data, requested_dim)

    async def aembed_text(self, text: str, dim: Optional[int] = None) -> List[float]:
        results = await self.aembed_batch([text], dim=dim)
        return results[0]

    async def aembed_batch(self, texts: List[str], dim: Optional[int] = None) -> List[List[float]]:
        if not texts:
            return []
        url, headers, payload, requested_dim, timeout_cfg = self._build_request_spec(texts, dim=dim)
        client = get_async_http_client(trust_env=False, timeout=timeout_cfg)

        async def _post_embeddings() -> Dict[str, Any]:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            return resp.json()

        data = await async_retry_with_backoff(_post_embeddings, semaphore_name="embedding")
        return self._parse_response_vectors(data, requested_dim)


class LocalSemanticEngine(BaseEmbeddingEngine):
    """Zero-Dependency Semantic Projection Engine (Testing & Explicit Local Mode Only).

    Produces normalized, dense vectors via character/bigram/trigram TF-IDF projection.
    """

    def __init__(self, default_dim: Optional[int] = 1024):
        self._default_dim = int(default_dim) if default_dim is not None else 1024
        self._model_name = "local-semantic-ngram-v1"

    @property
    def provider_name(self) -> str:
        return "local_semantic"

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def default_dimension(self) -> int:
        return self._default_dim

    def _extract_ngrams(self, text: str) -> List[str]:
        if not text:
            return ["empty"]
        clean = re.sub(r"[^\w\s]", " ", text.lower())
        tokens: List[str] = []

        # 1. Chinese single characters and words
        words = re.findall(r"[一-龥]|[a-zA-Z]+|\d+", clean)
        tokens.extend(words)

        # 2. Chinese contiguous bigrams and trigrams
        cn_chars = re.findall(r"[一-龥]", clean)
        num_cn = len(cn_chars)
        for i in range(num_cn - 1):
            tokens.append(cn_chars[i] + cn_chars[i + 1])
            if i < num_cn - 2:
                tokens.append(cn_chars[i] + cn_chars[i + 1] + cn_chars[i + 2])

        return tokens if tokens else [clean.strip() or "empty"]

    def _get_token_basis_vector(self, token: str, dim: int) -> List[float]:
        # Deterministic 64-bit seed from SHA-256
        h = int(hashlib.sha256(token.encode("utf-8")).hexdigest()[:16], 16)
        vec = [0.0] * dim
        # Project token across 16 pseudo-orthogonal coordinate hashes
        for k in range(16):
            idx = ((h >> (k * 3)) * 7919 + k * 101) % dim
            sign = 1.0 if (h >> k) & 1 else -1.0
            vec[idx] += sign
        return vec

    def embed_text(self, text: str, dim: Optional[int] = None) -> List[float]:
        target_dim = dim or self._default_dim
        tokens = self._extract_ngrams(text)

        vec = [0.0] * target_dim
        freq: Dict[str, int] = {}
        for t in tokens:
            freq[t] = freq.get(t, 0) + 1

        for token, count in freq.items():
            # Bigram and trigram matches receive higher semantic weight
            length_boost = 1.0
            if len(token) == 2:
                length_boost = 1.6
            elif len(token) >= 3:
                length_boost = 2.0

            tf_weight = (1.0 + math.log(count)) * length_boost
            token_vec = self._get_token_basis_vector(token, target_dim)
            for i in range(target_dim):
                vec[i] += tf_weight * token_vec[i]

        # L2 Normalize
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / norm for x in vec]

    def embed_batch(self, texts: List[str], dim: Optional[int] = None) -> List[List[float]]:
        return [self.embed_text(t, dim=dim) for t in texts]

    async def aembed_text(self, text: str, dim: Optional[int] = None) -> List[float]:
        return self.embed_text(text, dim=dim)

    async def aembed_batch(self, texts: List[str], dim: Optional[int] = None) -> List[List[float]]:
        if len(texts) > 8:
            return await asyncio.to_thread(self.embed_batch, texts, dim=dim)
        return self.embed_batch(texts, dim=dim)


def reset_embedding_engine() -> None:
    """Resets the global embedding engine singleton in a thread-safe manner."""
    global _global_embedding_engine
    with _ENGINE_LOCK:
        _global_embedding_engine = None


def get_embedding_engine() -> BaseEmbeddingEngine:
    """Returns the globally configured EmbeddingEngine instance without silent production SHA-256 fallback."""
    global _global_embedding_engine
    with _ENGINE_LOCK:
        if _global_embedding_engine is not None:
            return _global_embedding_engine

        provider = (settings.EMBEDDING_PROVIDER or "auto").strip().lower()
        configured_dim = settings.EMBEDDING_DIMENSION
        model_name = (settings.EMBEDDING_MODEL or "BAAI/bge-small-zh-v1.5").strip()
        api_base = (
            settings.EMBEDDING_API_BASE.strip()
            if settings.EMBEDDING_API_BASE and settings.EMBEDDING_API_BASE.strip()
            else None
        )
        api_key = (
            settings.EMBEDDING_API_KEY.strip()
            if settings.EMBEDDING_API_KEY and settings.EMBEDDING_API_KEY.strip()
            else None
        )
        timeout = float(getattr(settings, "EMBEDDING_TIMEOUT", 15.0))

        if provider in ("openai", "openai_compatible", "siliconflow"):
            resolved_base = api_base or (_SILICONFLOW_DEFAULT_BASE if provider == "siliconflow" else None)
            if not resolved_base:
                raise RuntimeError(
                    f"Embedding provider '{provider}' requires EMBEDDING_API_BASE to be configured."
                )
            if provider in ("openai", "siliconflow") and not api_key:
                raise RuntimeError(
                    f"Embedding provider '{provider}' requires EMBEDDING_API_KEY to be configured."
                )
            _global_embedding_engine = OpenAIEmbeddingEngine(
                api_base=resolved_base,
                api_key=api_key,
                model_name=model_name,
                default_dim=configured_dim,
                provider=provider,
                timeout=timeout,
            )
            return _global_embedding_engine

        if provider == "fastembed":
            fast_engine = FastEmbedEngine(model_name=model_name, default_dim=configured_dim)
            if not fast_engine.is_available:
                raise RuntimeError(
                    f"FastEmbed embedding provider requested for '{model_name}', "
                    "but ONNX model initialization failed."
                )
            _global_embedding_engine = fast_engine
            return _global_embedding_engine

        if provider == "local_semantic":
            logger.warning(
                "[Embedding] Explicit 'local_semantic' pseudo-vector engine active; "
                "not recommended for production semantic retrieval."
            )
            _global_embedding_engine = LocalSemanticEngine(default_dim=configured_dim or 1024)
            return _global_embedding_engine

        if provider == "auto":
            is_local_api = bool(
                api_base and any(h in api_base for h in ("127.0.0.1", "localhost", "0.0.0.0"))
            )
            if api_base and (api_key or is_local_api):
                _global_embedding_engine = OpenAIEmbeddingEngine(
                    api_base=api_base,
                    api_key=api_key,
                    model_name=model_name,
                    default_dim=configured_dim,
                    provider="siliconflow" if "siliconflow" in api_base.lower() else "openai_compatible",
                    timeout=timeout,
                )
                return _global_embedding_engine

            fast_engine = FastEmbedEngine(
                model_name=model_name,
                default_dim=configured_dim,
                local_files_only=is_testing_mode(),
            )
            if fast_engine.is_available:
                _global_embedding_engine = fast_engine
                return _global_embedding_engine

            if is_testing_mode():
                logger.warning(
                    "[Embedding] No real embedding backend available under TESTING mode; "
                    "falling back to LocalSemanticEngine."
                )
                _global_embedding_engine = LocalSemanticEngine(default_dim=configured_dim or 1024)
                return _global_embedding_engine

            logger.error(
                "[Embedding] CRITICAL: Neither remote embedding API nor local FastEmbed ONNX model is available "
                "outside testing mode. Refusing silent SHA-256 fallback."
            )
            raise RuntimeError(
                "No real embedding backend available: configure EMBEDDING_API_BASE/EMBEDDING_API_KEY "
                "or ensure FastEmbed ONNX model can be loaded."
            )

        raise RuntimeError(f"Unsupported EMBEDDING_PROVIDER: '{provider}'")


def get_active_embedding_dimension() -> int:
    """Returns the native vector dimension of the active embedding engine."""
    return get_embedding_engine().dimension


def get_embedding(text: str, dim: Optional[int] = None) -> List[float]:
    """Generates an embedding vector for a given text using the active engine."""
    engine = get_embedding_engine()
    return engine.embed_text(text, dim=dim)


def get_embeddings_batch(texts: List[str], dim: Optional[int] = None) -> List[List[float]]:
    """Generates embedding vectors for a batch of texts using the active engine."""
    engine = get_embedding_engine()
    return engine.embed_batch(texts, dim=dim)


async def aget_embedding(text: str, dim: Optional[int] = None) -> List[float]:
    """Asynchronously generates an embedding vector for a given text using the active engine."""
    engine = get_embedding_engine()
    return await engine.aembed_text(text, dim=dim)


async def aget_embeddings_batch(texts: List[str], dim: Optional[int] = None) -> List[List[float]]:
    """Asynchronously generates embedding vectors for a batch of texts using the active engine."""
    engine = get_embedding_engine()
    return await engine.aembed_batch(texts, dim=dim)


def get_embedding_engine_info() -> Dict[str, Any]:
    """Returns runtime telemetry for the active embedding engine."""
    engine = get_embedding_engine()
    return {
        "provider": engine.provider_name,
        "model": engine.model_name,
        "dimension": engine.dimension,
        "fingerprint": engine.fingerprint,
        "status": "ready",
    }

"""Hybrid Retrieval (BM25 + Qdrant Dense Vector) & Soft-Weighted Cross-Domain Reranker Engine with RBAC Security."""

import asyncio
from contextlib import nullcontext
import hashlib
import inspect
import logging
import math
import re
import threading
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Set, Tuple

import httpx
from langchain_core.documents import Document
from rank_bm25 import BM25Okapi

from backend.core.config import settings
from backend.core.http_pool import get_async_http_client
from backend.core.metrics import record_llm_tokens
from backend.core.resilience import acquire_subsystem_semaphore, async_retry_with_backoff
from backend.db.session import is_testing_mode
from backend.rag.kb_catalog import refresh_kb_catalog
from backend.rag.loader import (
    SUPPORTED_KB_SUFFIXES,
    load_sample_kb_documents,
    load_uploaded_data_documents,
)
from backend.rag.splitter import CHUNKING_VERSION, split_documents
from backend.rag.vector_store import (
    asearch_similar_documents,
    ensure_collection_aligned,
    get_qdrant_client,
    reconcile_collection_with_docs,
    search_similar_documents,
    upsert_documents,
)

_ORIG_GET_QDRANT_CLIENT = get_qdrant_client
_ORIG_SEARCH_SIMILAR_DOCUMENTS = search_similar_documents

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_SAMPLE_KB_DIR = _PROJECT_ROOT / "docs" / "sample_kb"
DEFAULT_UPLOADED_DATA_DIR = _PROJECT_ROOT / "backend" / "data"


def tokenize_text(text: str) -> List[str]:
    """Tokenizes Chinese characters, English words, and numbers for BM25 indexing.

    E.g., "采购60000元" -> ["采", "购", "60000", "元"]
    """
    if not text:
        return []
    tokens = re.findall(r"[一-龥]|[a-zA-Z]+|\d+", text.lower())
    return tokens if tokens else [text.lower()]


_CONVERSATIONAL_FILLER_RE = re.compile(
    r"(?:请问一下|请问|你好|您好|我想知道|想知道|我想问下|想问一下|我想问|想了解一下|想了解|"
    r"可以告诉我|能告诉我|告诉我|帮我查一下|帮我查查|查一下|查询一下|"
    r"什么|哪些|啥|各个|各种|一般|通常|会给|给我|的话)"
)
_CJK_PARTICLE_STOPWORDS = frozenset("的了吗呢啊吧嘛呀么我你您他她把被在")


def _tokenize_for_matching(text: str, filter_stopwords: bool = True) -> List[str]:
    """Extracts CJK bigrams, filtered unigrams, and alphanumerics for BM25 & Reranker matching."""
    if not text:
        return []
    cleaned = _CONVERSATIONAL_FILLER_RE.sub(" ", text.lower()) if filter_stopwords else text.lower()
    tokens: List[str] = []
    for part in re.findall(r"[一-龥]+|[a-z]+|\d+", cleaned):
        if "一" <= part[0] <= "龥":
            if len(part) >= 2:
                for idx in range(len(part) - 1):
                    tokens.append(part[idx : idx + 2])
            for ch in part:
                if not filter_stopwords or ch not in _CJK_PARTICLE_STOPWORDS:
                    tokens.append(ch)
        else:
            tokens.append(part)
    return tokens if tokens else tokenize_text(text)


def _doc_indexable_text(doc: Document) -> str:
    """Combines title/section heading metadata with chunk content for structural-aware matching."""
    meta = getattr(doc, "metadata", None) or {}
    content = str(getattr(doc, "page_content", "") or "")
    prefix_parts: List[str] = []
    for field in ("title", "section_path", "section_header"):
        val = str(meta.get(field) or "").strip()
        if val and val not in content and val not in prefix_parts:
            prefix_parts.append(val)
    if prefix_parts:
        return f"{' '.join(prefix_parts)}\n{content}"
    return content


def _compute_token_overlap(query_tokens: Set[str], doc_tokens: Set[str]) -> float:
    """Computes blended query coverage (75%) + Jaccard similarity (25%) between token sets."""
    if not query_tokens or not doc_tokens:
        return 0.0
    overlap = len(query_tokens.intersection(doc_tokens))
    query_coverage = overlap / len(query_tokens)
    jaccard_sim = overlap / len(query_tokens.union(doc_tokens))
    return 0.75 * query_coverage + 0.25 * jaccard_sim


def _get_uploaded_category_overrides() -> Dict[str, str]:
    """Safely fetches admin-assigned category overrides from the persistent knowledge ledger."""
    try:
        from backend.core.knowledge_ledger import get_uploaded_documents_map

        doc_map = get_uploaded_documents_map()
        overrides: Dict[str, str] = {}
        for filename, entry in doc_map.items():
            cat = entry.get("category")
            if isinstance(cat, str) and cat.strip():
                overrides[filename] = cat.strip().upper()
        return overrides
    except Exception as exc:
        logger.debug("Unable to read uploaded document category overrides: %s", exc)
        return {}


class BM25Retriever:
    """Sparse Keyword Retriever backed by rank_bm25 BM25Okapi with RBAC filter support."""

    def __init__(self, docs: Optional[List[Document]] = None):
        self.docs: List[Document] = docs or []
        self.bm25: Optional[BM25Okapi] = None
        if self.docs:
            self.build_index(self.docs)

    def build_index(self, docs: List[Document]):
        """Builds BM25 inverted index from documents."""
        self.docs = docs
        corpus = [_tokenize_for_matching(_doc_indexable_text(doc)) for doc in docs]
        self.bm25 = BM25Okapi(corpus)

    def search(
        self,
        query: str,
        top_k: int = 20,
        tenant_id: Optional[str] = None,
        user_department: Optional[str] = None,
        clearance_level: Optional[int] = None,
    ) -> List[Document]:
        """Searches BM25 index and returns top_k matching documents with scores

        enforcing RBAC and multi-tenancy filters.
        """
        if not self.bm25 or not self.docs:
            return []

        query_tokens = _tokenize_for_matching(query)
        if not query_tokens:
            return []

        scores = self.bm25.get_scores(query_tokens)

        # Zip documents with scores and sort descending
        doc_scores = list(zip(self.docs, scores))
        doc_scores.sort(key=lambda x: x[1], reverse=True)

        results: List[Document] = []
        for doc, score in doc_scores:
            if score <= 0:
                continue

            meta = doc.metadata.copy()

            # RBAC in-memory filtering for BM25
            if tenant_id is not None:
                doc_tenant = meta.get("tenant_id", "default")
                if doc_tenant != tenant_id:
                    continue

            if user_department is not None:
                allowed_depts = meta.get("allowed_departments", ["ALL"])
                if "ALL" not in allowed_depts and user_department not in allowed_depts:
                    continue

            if clearance_level is not None:
                doc_clearance = meta.get("security_clearance_level", 1)
                if doc_clearance > clearance_level:
                    continue

            meta["bm25_score"] = float(score)
            results.append(Document(page_content=doc.page_content, metadata=meta))
            if len(results) >= top_k:
                break

        return results


def reciprocal_rank_fusion(
    results_list: List[List[Document]],
    k: int = 60,
    weights: Optional[Sequence[float]] = None,
) -> List[Document]:
    r"""Weighted Reciprocal Rank Fusion (RRF) algorithm to combine multiple ranked retrieval lists.

    RRF_Score(d) = \sum_{m \in M} w_m / (k + r_m(d))
    """
    rrf_scores: Dict[str, float] = {}
    doc_map: Dict[str, Document] = {}

    for list_idx, results in enumerate(results_list):
        list_weight = (
            float(weights[list_idx])
            if weights is not None and list_idx < len(weights)
            else 1.0
        )
        if list_weight <= 0.0:
            continue
        for rank, doc in enumerate(results):
            meta = doc.metadata or {}
            raw_src = meta.get("source") or meta.get("filename") or ""
            norm_name = Path(raw_src).name if raw_src else "doc"
            chunk_idx = meta.get("chunk_index", 0)
            content_clean = doc.page_content.strip()
            content_hash = hashlib.md5(content_clean.encode("utf-8")).hexdigest()
            # Normalize doc_id so identical chunks from relative/absolute paths merge seamlessly
            doc_id = f"{norm_name}__chunk_{chunk_idx}__{content_hash}"
            if doc_id not in doc_map:
                doc_map[doc_id] = doc
            else:
                # Preserve highest dense similarity score across sub-queries if present
                existing_dense = float(doc_map[doc_id].metadata.get("score", 0.0) or 0.0)
                new_dense = float(meta.get("score", 0.0) or 0.0)
                if new_dense > existing_dense:
                    merged_meta = doc_map[doc_id].metadata.copy()
                    merged_meta["score"] = new_dense
                    doc_map[doc_id] = Document(page_content=doc_map[doc_id].page_content, metadata=merged_meta)

            score = list_weight / (k + (rank + 1))
            rrf_scores[doc_id] = rrf_scores.get(doc_id, 0.0) + score

    # Sort merged documents by RRF score descending
    sorted_doc_ids = sorted(rrf_scores.keys(), key=lambda x: rrf_scores[x], reverse=True)

    fused_docs: List[Document] = []
    for doc_id in sorted_doc_ids:
        doc = doc_map[doc_id]
        meta = doc.metadata.copy()
        meta["rrf_score"] = float(rrf_scores[doc_id])
        fused_docs.append(Document(page_content=doc.page_content, metadata=meta))

    return fused_docs


_SILICONFLOW_DEFAULT_BASE = "https://api.siliconflow.cn/v1"
_MIN_FREE_VRAM_BYTES = int(1.3 * (1024 ** 3))  # Reserve headroom for Ollama qwen3.5:2b inside 6GB VRAM

_LOCAL_RERANKER_LOCK = threading.RLock()
_LOCAL_RERANKER_CACHE: Dict[Tuple[str, str, bool], "_LocalBGEReranker"] = {}


def _sigmoid(x: float) -> float:
    """Maps raw cross-encoder logits deterministically into [0.0, 1.0]."""
    clamped = max(-60.0, min(60.0, float(x)))
    return 1.0 / (1.0 + math.exp(-clamped))


class _LocalBGEReranker:
    """Thread-safe local cross-encoder wrapper supporting CUDA FP16/CPU Torch and FastEmbed ONNX."""

    def __init__(
        self,
        model_name: str = "BAAI/bge-reranker-v2-m3",
        device_pref: str = "auto",
        fp16_pref: bool = True,
        local_files_only: bool = False,
    ):
        self.model_name = model_name
        self.device_pref = (device_pref or "auto").strip().lower()
        self.fp16_pref = bool(fp16_pref)
        self.local_files_only = bool(local_files_only)
        self.backend = "uninitialized"
        self.device = "cpu"
        self._torch: Any = None
        self._tokenizer: Any = None
        self._torch_model: Any = None
        self._fastembed_encoder: Any = None
        self._load_backend()

    def _load_backend(self) -> None:
        torch_exc: Optional[Exception] = None
        # 1. Prefer PyTorch + Transformers when installed (supports CUDA FP16 coexistence check)
        try:
            import torch  # type: ignore
            from transformers import AutoModelForSequenceClassification, AutoTokenizer  # type: ignore

            device = "cpu"
            use_fp16 = False
            if self.device_pref in ("auto", "cuda") and torch.cuda.is_available():
                can_use_cuda = True
                try:
                    free_bytes, _total_bytes = torch.cuda.mem_get_info()
                    if int(free_bytes) < _MIN_FREE_VRAM_BYTES:
                        can_use_cuda = False
                        logger.warning(
                            "[LocalReranker] Free CUDA VRAM (%.2f GiB) < 1.30 GiB threshold; "
                            "falling back to CPU to preserve Ollama VRAM.",
                            free_bytes / (1024 ** 3),
                        )
                except Exception:
                    pass
                if can_use_cuda:
                    device = "cuda"
                    use_fp16 = self.fp16_pref

            tokenizer = AutoTokenizer.from_pretrained(
                self.model_name,
                local_files_only=self.local_files_only,
            )
            model_kwargs: Dict[str, Any] = {"local_files_only": self.local_files_only}
            if device == "cuda" and use_fp16:
                model_kwargs["torch_dtype"] = torch.float16
            model = AutoModelForSequenceClassification.from_pretrained(self.model_name, **model_kwargs)
            model.to(device)
            model.eval()

            self._torch = torch
            self._tokenizer = tokenizer
            self._torch_model = model
            self.device = device
            self.backend = "torch_fp16" if (device == "cuda" and use_fp16) else f"torch_{device}"
            logger.info(
                "[LocalReranker] Loaded '%s' via %s (device=%s)",
                self.model_name,
                self.backend,
                self.device,
            )
            return
        except Exception as exc:
            torch_exc = exc

        # 2. Lightweight FastEmbed ONNX Cross-Encoder backend (zero PyTorch dependency)
        try:
            from fastembed.rerank.cross_encoder import TextCrossEncoder  # type: ignore

            init_kwargs: Dict[str, Any] = {"model_name": self.model_name}
            try:
                sig = inspect.signature(TextCrossEncoder.__init__).parameters
                accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.values())
                if "cuda" in sig or accepts_var_kw:
                    if self.device_pref == "cpu":
                        init_kwargs["cuda"] = False
                    elif self.device_pref == "cuda":
                        init_kwargs["cuda"] = True
                    elif is_testing_mode():
                        init_kwargs["cuda"] = False
                if self.local_files_only and ("local_files_only" in sig or accepts_var_kw):
                    init_kwargs["local_files_only"] = True
            except (TypeError, ValueError):
                pass

            self._fastembed_encoder = TextCrossEncoder(**init_kwargs)
            self.device = "cpu" if self.device_pref == "cpu" else "onnx"
            self.backend = "fastembed_onnx"
            logger.info(
                "[LocalReranker] Loaded '%s' via FastEmbed ONNX TextCrossEncoder",
                self.model_name,
            )
            return
        except Exception as onnx_exc:
            raise RuntimeError(
                f"Failed to load local cross-encoder '{self.model_name}' "
                f"(torch={torch_exc}; onnx={onnx_exc})"
            ) from onnx_exc

    def score_pairs(self, query: str, doc_texts: List[str], batch_size: int = 8) -> List[float]:
        if not doc_texts:
            return []
        if self._torch_model is not None and self._tokenizer is not None and self._torch is not None:
            scores: List[float] = []
            torch = self._torch
            for idx in range(0, len(doc_texts), batch_size):
                batch_docs = doc_texts[idx : idx + batch_size]
                pairs = [[query, d_txt] for d_txt in batch_docs]
                inputs = self._tokenizer(
                    pairs,
                    padding=True,
                    truncation=True,
                    max_length=512,
                    return_tensors="pt",
                )
                if hasattr(inputs, "to"):
                    inputs = inputs.to(self.device)
                elif isinstance(inputs, dict):
                    inputs = {
                        k: (v.to(self.device) if hasattr(v, "to") else v)
                        for k, v in inputs.items()
                    }
                with torch.inference_mode():
                    outputs = self._torch_model(**inputs)
                    logits_tensor = getattr(outputs, "logits", outputs)
                    raw_logits = logits_tensor.view(-1).float().cpu().tolist()
                if isinstance(raw_logits, (int, float)):
                    raw_logits = [float(raw_logits)]
                scores.extend(_sigmoid(val) for val in raw_logits)
            return scores

        if self._fastembed_encoder is not None:
            raw_scores = list(
                self._fastembed_encoder.rerank(
                    query=query,
                    documents=doc_texts,
                    batch_size=batch_size,
                )
            )
            return [_sigmoid(val) for val in raw_scores]

        raise RuntimeError("Local cross-encoder backend is not initialized")


def _get_local_bge_reranker(
    model_name: str,
    device_pref: str = "auto",
    fp16_pref: bool = True,
    local_files_only: bool = False,
) -> _LocalBGEReranker:
    cache_key = (model_name.strip(), (device_pref or "auto").strip().lower(), bool(fp16_pref))
    with _LOCAL_RERANKER_LOCK:
        cached = _LOCAL_RERANKER_CACHE.get(cache_key)
        if cached is not None:
            return cached
        instance = _LocalBGEReranker(
            model_name=model_name,
            device_pref=device_pref,
            fp16_pref=fp16_pref,
            local_files_only=local_files_only,
        )
        _LOCAL_RERANKER_CACHE[cache_key] = instance
        return instance


def reset_local_reranker() -> None:
    """Clears cached local cross-encoder reranker singletons (useful in tests)."""
    with _LOCAL_RERANKER_LOCK:
        _LOCAL_RERANKER_CACHE.clear()


_CN_DIGIT_MAP = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_CN_WAN_RE = re.compile(r"([一二两三四五六七八九十]+)\s*万(?:\s*([一二两三四五六七八九])千)?\s*(?:块钱|元|块)?")


def _parse_cn_under_hundred(token: str) -> Optional[int]:
    if not token:
        return None
    if token == "十":
        return 10
    if "十" in token:
        left, _, right = token.partition("十")
        tens = _CN_DIGIT_MAP.get(left, 1) if left else 1
        ones = _CN_DIGIT_MAP.get(right, 0) if right else 0
        return tens * 10 + ones
    if len(token) == 1 and token in _CN_DIGIT_MAP:
        return _CN_DIGIT_MAP[token]
    return None


def _normalize_colloquial_query(query: str) -> str:
    """Faithfully annotates spoken Chinese numbers/durations/actions with formal equivalents for reranking."""
    text = str(query or "").strip()
    if not text:
        return text

    def _replace_wan(match: re.Match[str]) -> str:
        wan_part = _parse_cn_under_hundred(match.group(1))
        if wan_part is None:
            return match.group(0)
        qian_part = _CN_DIGIT_MAP.get(match.group(2) or "", 0)
        amount = wan_part * 10000 + qian_part * 1000
        return f"{match.group(0)}({amount}元)"

    annotated = _CN_WAN_RE.sub(_replace_wan, text)
    annotated = re.sub(r"一个月(?!\s*\(30天\))", "一个月(30天)", annotated)
    annotated = re.sub(r"半个月(?!\s*\(15天\))", "半个月(15天)", annotated)
    annotated = re.sub(r"一线城市(?!\s*\(一类城市\))", "一线城市(一类城市)", annotated)
    annotated = re.sub(r"二线城市(?!\s*\(二类城市\))", "二线城市(二类城市)", annotated)
    annotated = re.sub(r"三线城市(?!\s*\(三类城市\))", "三线城市(三类城市)", annotated)
    if ("忘交" in annotated or "晚交" in annotated) and "超期" not in annotated:
        annotated = annotated.replace("忘交", "忘交(超期提交)").replace("晚交", "晚交(超期提交)")
    if ("买一批" in annotated or "要买" in annotated) and "采购" not in annotated:
        annotated = annotated.replace("买一批", "采购一批").replace("要买", "要采购")
    if "批准" in annotated and "审批" not in annotated:
        annotated = annotated.replace("批准", "批准(审批)")
    return annotated


_MULTI_CLAUSE_SPLIT_RE = re.compile(r"(?:\s*[，,；;]\s*|\s*并(?:且)?\s*|\s*以及\s*|\s*同时\s*)")


def _split_compound_clauses(query: str, domains: Optional[Sequence[str]]) -> List[str]:
    """Splits a multi-domain compound query into its own constituent clauses (no synthetic terms)."""
    if not domains or len(domains) < 2:
        return []
    parts = [p.strip() for p in _MULTI_CLAUSE_SPLIT_RE.split(query) if len(p.strip()) >= 4]
    if len(parts) < 2:
        return []
    return parts[:3]


class Reranker:
    """Dual-Mode Semantic Reranker (SiliconFlow /v1/rerank + Local BAAI/bge-reranker-v2-m3 CUDA FP16/ONNX)
    with soft multi-domain weighting, mutual failover, and explicit lexical_fallback for testing.
    """

    def __init__(
        self,
        provider: Optional[str] = None,
        model_name: Optional[str] = None,
        api_base: Optional[str] = None,
        api_key: Optional[str] = None,
        max_chunks_per_doc: Optional[int] = None,
        overlap_tokens: Optional[int] = None,
        local_device: Optional[str] = None,
        local_fp16: Optional[bool] = None,
        timeout: Optional[float] = None,
    ):
        self._provider = provider
        self._model_name = model_name
        self._api_base = api_base
        self._api_key = api_key
        self._max_chunks_per_doc = max_chunks_per_doc
        self._overlap_tokens = overlap_tokens
        self._local_device = local_device
        self._local_fp16 = local_fp16
        self._timeout = timeout

    def _resolve_options(self) -> Dict[str, Any]:
        from backend.core.runtime_config import get_runtime_config

        cfg = get_runtime_config()
        raw_provider = self._provider if self._provider is not None else cfg.rerank_provider
        provider = (raw_provider or "auto").strip().lower()
        model_name = (self._model_name if self._model_name is not None else cfg.rerank_model) or "BAAI/bge-reranker-v2-m3"
        api_base = self._api_base if self._api_base is not None else cfg.rerank_api_base
        if isinstance(api_base, str):
            api_base = api_base.strip().rstrip("/") or None
        raw_key = self._api_key if self._api_key is not None else getattr(settings, "RERANK_API_KEY", None)
        api_key = raw_key.strip() if isinstance(raw_key, str) and raw_key.strip() else None

        max_chunks = (
            self._max_chunks_per_doc
            if self._max_chunks_per_doc is not None
            else cfg.rerank_max_chunks_per_doc
        )
        overlap_tokens = (
            self._overlap_tokens
            if self._overlap_tokens is not None
            else cfg.rerank_overlap_tokens
        )
        local_device = (
            self._local_device if self._local_device is not None else cfg.rerank_local_device
        ) or "auto"
        local_fp16 = (
            self._local_fp16
            if self._local_fp16 is not None
            else bool(getattr(settings, "RERANK_LOCAL_FP16", True))
        )
        timeout_val = (
            self._timeout
            if self._timeout is not None
            else float(getattr(settings, "RERANK_TIMEOUT", 10.0))
        )
        return {
            "provider": provider,
            "model_name": model_name.strip(),
            "api_base": api_base,
            "api_key": api_key,
            "max_chunks_per_doc": max(1, int(max_chunks)),
            "overlap_tokens": max(0, int(overlap_tokens)),
            "local_device": str(local_device).strip().lower(),
            "local_fp16": bool(local_fp16),
            "timeout": max(0.5, float(timeout_val)),
        }

    def _build_siliconflow_request(
        self,
        query: str,
        doc_texts: List[str],
        opts: Dict[str, Any],
    ) -> Tuple[str, Dict[str, str], Dict[str, Any], httpx.Timeout]:
        api_key = opts.get("api_key")
        if not api_key:
            raise RuntimeError("RERANK_API_KEY is required for SiliconFlow reranker")

        base = (opts.get("api_base") or _SILICONFLOW_DEFAULT_BASE).rstrip("/")
        url = base if base.endswith("/rerank") else f"{base}/rerank"
        model_name = opts["model_name"]

        payload = {
            "model": model_name,
            "query": query,
            "documents": doc_texts,
            "top_n": len(doc_texts),
            "return_documents": False,
            "max_chunks_per_doc": opts["max_chunks_per_doc"],
            "overlap_tokens": opts["overlap_tokens"],
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }
        timeout_sec = float(opts["timeout"])
        timeout_cfg = httpx.Timeout(
            connect=min(5.0, timeout_sec),
            read=timeout_sec,
            write=min(10.0, timeout_sec),
            pool=5.0,
        )
        return url, headers, payload, timeout_cfg

    def _parse_siliconflow_response(
        self,
        data: Dict[str, Any],
        doc_texts: List[str],
        opts: Dict[str, Any],
    ) -> List[float]:
        model_name = opts["model_name"]
        results = data.get("results")
        if not isinstance(results, list):
            raise ValueError("SiliconFlow rerank response missing 'results' list")

        scores = [0.0] * len(doc_texts)
        for item in results:
            if not isinstance(item, dict):
                continue
            idx = item.get("index")
            if isinstance(idx, int) and 0 <= idx < len(doc_texts):
                raw_score = float(item.get("relevance_score", 0.0) or 0.0)
                scores[idx] = max(0.0, min(1.0, raw_score))

        # Record SiliconFlow billing / token consumption telemetry
        meta_info = data.get("meta")
        meta_dict: Dict[str, Any] = meta_info if isinstance(meta_info, dict) else {}
        raw_tokens = meta_dict.get("tokens")
        tokens_info: Dict[str, Any] = raw_tokens if isinstance(raw_tokens, dict) else {}
        if not tokens_info and isinstance(data.get("usage"), dict):
            tokens_info = data["usage"]
        input_tokens = int(tokens_info.get("input_tokens") or tokens_info.get("prompt_tokens") or 0)
        output_tokens = int(tokens_info.get("output_tokens") or tokens_info.get("completion_tokens") or 0)
        total_tokens = int(tokens_info.get("total_tokens") or (input_tokens + output_tokens))
        metric_model = f"rerank:{model_name}"
        try:
            if input_tokens > 0:
                record_llm_tokens(metric_model, "input", input_tokens)
            if output_tokens > 0:
                record_llm_tokens(metric_model, "output", output_tokens)
            if input_tokens == 0 and output_tokens == 0 and total_tokens > 0:
                record_llm_tokens(metric_model, "input", total_tokens)
        except Exception:
            pass
        logger.info(
            "[Reranker:siliconflow] model=%s docs=%d input_tokens=%d output_tokens=%d total_tokens=%d",
            model_name,
            len(doc_texts),
            input_tokens,
            output_tokens,
            total_tokens,
        )
        return scores

    def _rerank_siliconflow(
        self,
        query: str,
        doc_texts: List[str],
        opts: Dict[str, Any],
    ) -> List[float]:
        url, headers, payload, timeout_cfg = self._build_siliconflow_request(query, doc_texts, opts)
        with httpx.Client(trust_env=False, timeout=timeout_cfg) as client:
            resp = client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        return self._parse_siliconflow_response(data, doc_texts, opts)

    async def _arerank_siliconflow(
        self,
        query: str,
        doc_texts: List[str],
        opts: Dict[str, Any],
    ) -> List[float]:
        url, headers, payload, timeout_cfg = self._build_siliconflow_request(query, doc_texts, opts)
        client = get_async_http_client(trust_env=False, timeout=timeout_cfg)

        async def _post_rerank() -> Dict[str, Any]:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            return resp.json()

        data = await async_retry_with_backoff(_post_rerank, semaphore_name="rerank")
        return self._parse_siliconflow_response(data, doc_texts, opts)

    def _rerank_local(
        self,
        query: str,
        doc_texts: List[str],
        opts: Dict[str, Any],
        local_files_only: bool = False,
    ) -> List[float]:
        reranker = _get_local_bge_reranker(
            model_name=opts["model_name"],
            device_pref=opts["local_device"],
            fp16_pref=opts["local_fp16"],
            local_files_only=local_files_only,
        )
        return reranker.score_pairs(query=query, doc_texts=doc_texts, batch_size=8)

    async def _arerank_local(
        self,
        query: str,
        doc_texts: List[str],
        opts: Dict[str, Any],
        local_files_only: bool = False,
    ) -> List[float]:
        async with acquire_subsystem_semaphore("rerank"):
            return await asyncio.to_thread(
                self._rerank_local,
                query,
                doc_texts,
                opts,
                local_files_only=local_files_only,
            )

    def _score_lexical_fallback(
        self,
        query: str,
        docs: List[Document],
        sub_queries: Optional[List[str]] = None,
        hyde_text: Optional[str] = None,
    ) -> List[float]:
        query_tokens = set(_tokenize_for_matching(query))
        hyde_tokens = set(_tokenize_for_matching(hyde_text)) if hyde_text and hyde_text.strip() else set()
        sub_token_sets: List[Set[str]] = []
        if sub_queries and len(sub_queries) > 1:
            for sq in sub_queries:
                toks = set(_tokenize_for_matching(sq))
                if toks:
                    sub_token_sets.append(toks)

        scores: List[float] = []
        for doc in docs:
            doc_tokens = set(_tokenize_for_matching(_doc_indexable_text(doc)))
            full_overlap = _compute_token_overlap(query_tokens, doc_tokens)
            if sub_token_sets:
                best_sub_overlap = max(_compute_token_overlap(sq_toks, doc_tokens) for sq_toks in sub_token_sets)
                semantic_overlap = max(full_overlap, 0.90 * best_sub_overlap)
            else:
                semantic_overlap = full_overlap

            if hyde_tokens:
                hyde_overlap = _compute_token_overlap(hyde_tokens, doc_tokens)
                semantic_overlap = max(
                    semantic_overlap,
                    0.85 * semantic_overlap + 0.15 * hyde_overlap,
                    0.45 * hyde_overlap,
                )

            rrf_score = float(doc.metadata.get("rrf_score", 0.0) or 0.0)
            dense_score = float(doc.metadata.get("score", 0.0) or 0.0)
            scores.append(0.5 * semantic_overlap + 0.3 * rrf_score + 0.2 * dense_score)
        return scores

    def _resolve_domain_weights(
        self,
        primary_domain: Optional[str],
        domains: Optional[Sequence[str]],
        domain_weights: Optional[Dict[str, float]],
    ) -> Dict[str, float]:
        """Normalizes inferred target domains into a soft weight map in [0.0, 1.0]."""
        if domain_weights:
            cleaned = {
                str(k).strip().upper(): max(0.0, min(1.0, float(v)))
                for k, v in domain_weights.items()
                if str(k).strip()
            }
            if cleaned:
                return cleaned
        if domains:
            weights: Dict[str, float] = {}
            for idx, dom in enumerate(domains):
                d_up = str(dom).strip().upper()
                if d_up and d_up not in weights:
                    weights[d_up] = round(max(0.50, 1.0 - idx * 0.12), 4)
            if weights:
                return weights
        if primary_domain and str(primary_domain).strip():
            return {str(primary_domain).strip().upper(): 1.0}
        return {}

    def rerank(
        self,
        query: str,
        docs: List[Document],
        top_k: int = 5,
        min_score: Optional[float] = None,
        relative_threshold: Optional[float] = None,
        primary_domain: Optional[str] = None,
        domains: Optional[List[str]] = None,
        domain_weights: Optional[Dict[str, float]] = None,
        sub_queries: Optional[List[str]] = None,
        hyde_text: Optional[str] = None,
    ) -> List[Document]:
        """Calculates cross-semantic relevance scores with dual-mode neural reranking, soft domain weights, and cutoff gates."""
        if not docs:
            return []

        opts = self._resolve_options()
        provider = opts["provider"]
        doc_texts = [_doc_indexable_text(doc) for doc in docs]
        rerank_query = _normalize_colloquial_query(query)

        effective_weights = self._resolve_domain_weights(primary_domain, domains, domain_weights)
        is_multi_domain = len(effective_weights) >= 2
        clauses = _split_compound_clauses(rerank_query, list(effective_weights.keys())) if is_multi_domain else []

        def _score_neural_with_clauses(scorer_fn: Any) -> List[float]:
            scores_list = list(scorer_fn(rerank_query))
            for clause in clauses:
                clause_scores = list(scorer_fn(clause))
                scores_list = [max(a, b) for a, b in zip(scores_list, clause_scores)]
            return scores_list

        mode_used = "lexical_fallback"
        base_scores: Optional[List[float]] = None

        if provider == "siliconflow":
            base_scores = _score_neural_with_clauses(
                lambda q_str: self._rerank_siliconflow(q_str, doc_texts, opts)
            )
            mode_used = "siliconflow"
        elif provider == "local":
            base_scores = _score_neural_with_clauses(
                lambda q_str: self._rerank_local(q_str, doc_texts, opts, local_files_only=False)
            )
            mode_used = "local"
        elif provider == "lexical_fallback":
            logger.warning("[Reranker] Explicit 'lexical_fallback' mode active (non-neural heuristic scoring).")
            base_scores = self._score_lexical_fallback(rerank_query, docs, sub_queries=sub_queries, hyde_text=hyde_text)
            mode_used = "lexical_fallback"
        elif provider == "auto":
            has_key = bool(opts.get("api_key"))
            last_err: Optional[Exception] = None
            if is_testing_mode() and not has_key and self._provider is None:
                base_scores = self._score_lexical_fallback(
                    rerank_query, docs, sub_queries=sub_queries, hyde_text=hyde_text
                )
                mode_used = "lexical_fallback"
            elif has_key:
                try:
                    base_scores = _score_neural_with_clauses(
                        lambda q_str: self._rerank_siliconflow(q_str, doc_texts, opts)
                    )
                    mode_used = "siliconflow"
                except Exception as exc:
                    last_err = exc
                    logger.warning(
                        "[Reranker:auto] SiliconFlow rerank failed (%s); failing over to local '%s'.",
                        exc,
                        opts["model_name"],
                    )
                    try:
                        base_scores = _score_neural_with_clauses(
                            lambda q_str: self._rerank_local(
                                q_str,
                                doc_texts,
                                opts,
                                local_files_only=is_testing_mode(),
                            )
                        )
                        mode_used = "local"
                    except Exception as local_exc:
                        last_err = local_exc
            else:
                try:
                    base_scores = _score_neural_with_clauses(
                        lambda q_str: self._rerank_local(
                            q_str,
                            doc_texts,
                            opts,
                            local_files_only=is_testing_mode(),
                        )
                    )
                    mode_used = "local"
                except Exception as local_exc:
                    last_err = local_exc

            if base_scores is None:
                if is_testing_mode():
                    logger.warning(
                        "[Reranker:auto] Neural rerankers unavailable under TESTING mode (%s); "
                        "using lexical_fallback.",
                        last_err,
                    )
                    base_scores = self._score_lexical_fallback(
                        rerank_query, docs, sub_queries=sub_queries, hyde_text=hyde_text
                    )
                    mode_used = "lexical_fallback"
                else:
                    logger.error(
                        "[Reranker:auto] CRITICAL: Both SiliconFlow and local '%s' rerankers unavailable (%s).",
                        opts["model_name"],
                        last_err,
                    )
                    raise RuntimeError(
                        f"No neural rerank backend available for '{opts['model_name']}': {last_err}"
                    )
        else:
            raise ValueError(f"Unsupported RERANK_PROVIDER: '{provider}'")

        scored_docs: List[Document] = []
        for doc, base_score in zip(docs, base_scores):
            # Soft domain weighting (never hard-drops GENERAL or uploaded custom docs)
            doc_cat = str(doc.metadata.get("category", "") or "").upper()
            domain_factor = 1.0
            applied_weight = 1.0
            if effective_weights:
                if doc_cat in effective_weights:
                    applied_weight = effective_weights[doc_cat]
                    domain_factor = 1.0 + 0.18 * applied_weight
                elif doc_cat in ("", "GENERAL"):
                    applied_weight = 1.0
                    domain_factor = 1.0
                else:
                    applied_weight = 0.0
                    domain_factor = 0.80 if is_multi_domain else 0.72

            combined_score = float(base_score) * domain_factor
            if mode_used in ("siliconflow", "local"):
                combined_score = min(1.0, max(0.0, combined_score))

            meta = doc.metadata.copy()
            meta["rerank_score"] = round(float(combined_score), 4)
            meta["domain_weight"] = round(float(applied_weight), 4)
            meta["rerank_mode"] = mode_used
            meta["rerank_model"] = (
                opts["model_name"] if mode_used != "lexical_fallback" else "lexical-overlap-fallback"
            )
            scored_docs.append(Document(page_content=doc.page_content, metadata=meta))

        scored_docs.sort(key=lambda x: x.metadata["rerank_score"], reverse=True)

        if not scored_docs:
            return []

        top_score = scored_docs[0].metadata["rerank_score"]
        if min_score is not None and top_score < min_score:
            return []

        # If no cutoff parameters provided, return top_k candidates directly
        if min_score is None and relative_threshold is None and not effective_weights:
            return scored_docs[:top_k]
        top_cat = str(scored_docs[0].metadata.get("category", "") or "").upper()
        single_target_domain = (
            next(iter(effective_weights.keys()))
            if len(effective_weights) == 1
            else (top_cat if not effective_weights else "")
        )

        # Multi-domain diversity selection: ensure each matched domain with an eligible hit gets representation
        if is_multi_domain and top_k >= 2:
            selected: List[Document] = []
            selected_ids: Set[int] = set()
            relaxed_rel = min(relative_threshold, 0.42) if relative_threshold is not None else None

            # Pass 1: Reserve top eligible candidate per target domain
            for target_dom in effective_weights.keys():
                for idx, doc in enumerate(scored_docs):
                    if idx in selected_ids:
                        continue
                    cat = str(doc.metadata.get("category", "") or "").upper()
                    score = doc.metadata["rerank_score"]
                    if cat != target_dom:
                        continue
                    if min_score is not None and score < min_score:
                        continue
                    if relaxed_rel is not None and score < top_score * relaxed_rel:
                        continue
                    selected.append(doc)
                    selected_ids.add(idx)
                    break
                if len(selected) >= top_k:
                    break

            # Pass 2: Always guarantee the global #1 hit is included
            if 0 not in selected_ids:
                selected.insert(0, scored_docs[0])
                selected_ids.add(0)

            # Pass 3: Fill remaining slots by descending rerank score under quality gates
            for idx, doc in enumerate(scored_docs):
                if len(selected) >= top_k:
                    break
                if idx in selected_ids:
                    continue
                score = doc.metadata["rerank_score"]
                cat = str(doc.metadata.get("category", "") or "").upper()
                if min_score is not None and score < min_score:
                    continue
                is_target_cat = cat in effective_weights or cat in ("", "GENERAL")
                rel_gate = relaxed_rel if is_target_cat else relative_threshold
                if rel_gate is not None and score < top_score * rel_gate:
                    continue
                if not is_target_cat and score < 0.28:
                    continue
                selected.append(doc)
                selected_ids.add(idx)

            selected.sort(key=lambda x: x.metadata["rerank_score"], reverse=True)
            return selected[:top_k]

        # Single-domain or domain-agnostic dynamic truncation
        filtered_docs: List[Document] = [scored_docs[0]]
        for doc in scored_docs[1:]:
            if len(filtered_docs) >= top_k:
                break
            score = doc.metadata["rerank_score"]
            cat = str(doc.metadata.get("category", "") or "").upper()

            # 1. Floor cutoff
            if min_score is not None and score < min_score:
                continue

            # 2. Relative dropoff cutoff
            if relative_threshold is not None and score < top_score * relative_threshold:
                continue

            # 3. Single-domain cross-domain noise cutoff (never hard-drops GENERAL/uploaded docs)
            if (
                single_target_domain
                and cat
                and cat != "GENERAL"
                and cat != single_target_domain
                and score < max(0.28, top_score * 0.80)
            ):
                continue

            filtered_docs.append(doc)

        return filtered_docs

    def _finalize_scored_docs(
        self,
        docs: List[Document],
        base_scores: List[float],
        *,
        mode_used: str,
        opts: Dict[str, Any],
        top_k: int,
        min_score: Optional[float],
        relative_threshold: Optional[float],
        effective_weights: Dict[str, float],
        is_multi_domain: bool,
    ) -> List[Document]:
        scored_docs: List[Document] = []
        for doc, base_score in zip(docs, base_scores):
            doc_cat = str(doc.metadata.get("category", "") or "").upper()
            domain_factor = 1.0
            applied_weight = 1.0
            if effective_weights:
                if doc_cat in effective_weights:
                    applied_weight = effective_weights[doc_cat]
                    domain_factor = 1.0 + 0.18 * applied_weight
                elif doc_cat in ("", "GENERAL"):
                    applied_weight = 1.0
                    domain_factor = 1.0
                else:
                    applied_weight = 0.0
                    domain_factor = 0.80 if is_multi_domain else 0.72

            combined_score = float(base_score) * domain_factor
            if mode_used in ("siliconflow", "local"):
                combined_score = min(1.0, max(0.0, combined_score))

            meta = doc.metadata.copy()
            meta["rerank_score"] = round(float(combined_score), 4)
            meta["domain_weight"] = round(float(applied_weight), 4)
            meta["rerank_mode"] = mode_used
            meta["rerank_model"] = (
                opts["model_name"] if mode_used != "lexical_fallback" else "lexical-overlap-fallback"
            )
            scored_docs.append(Document(page_content=doc.page_content, metadata=meta))

        scored_docs.sort(key=lambda x: x.metadata["rerank_score"], reverse=True)
        if not scored_docs:
            return []

        top_score = scored_docs[0].metadata["rerank_score"]
        if min_score is not None and top_score < min_score:
            return []
        if min_score is None and relative_threshold is None and not effective_weights:
            return scored_docs[:top_k]

        top_cat = str(scored_docs[0].metadata.get("category", "") or "").upper()
        single_target_domain = (
            next(iter(effective_weights.keys()))
            if len(effective_weights) == 1
            else (top_cat if not effective_weights else "")
        )

        if is_multi_domain and top_k >= 2:
            selected: List[Document] = []
            selected_ids: Set[int] = set()
            relaxed_rel = min(relative_threshold, 0.42) if relative_threshold is not None else None

            for target_dom in effective_weights.keys():
                for idx, doc in enumerate(scored_docs):
                    if idx in selected_ids:
                        continue
                    cat = str(doc.metadata.get("category", "") or "").upper()
                    score = doc.metadata["rerank_score"]
                    if cat != target_dom:
                        continue
                    if min_score is not None and score < min_score:
                        continue
                    if relaxed_rel is not None and score < top_score * relaxed_rel:
                        continue
                    selected.append(doc)
                    selected_ids.add(idx)
                    break
                if len(selected) >= top_k:
                    break

            if 0 not in selected_ids:
                selected.insert(0, scored_docs[0])
                selected_ids.add(0)

            for idx, doc in enumerate(scored_docs):
                if len(selected) >= top_k:
                    break
                if idx in selected_ids:
                    continue
                score = doc.metadata["rerank_score"]
                cat = str(doc.metadata.get("category", "") or "").upper()
                if min_score is not None and score < min_score:
                    continue
                is_target_cat = cat in effective_weights or cat in ("", "GENERAL")
                rel_gate = relaxed_rel if is_target_cat else relative_threshold
                if rel_gate is not None and score < top_score * rel_gate:
                    continue
                if not is_target_cat and score < 0.28:
                    continue
                selected.append(doc)
                selected_ids.add(idx)

            selected.sort(key=lambda x: x.metadata["rerank_score"], reverse=True)
            return selected[:top_k]

        filtered_docs: List[Document] = [scored_docs[0]]
        for doc in scored_docs[1:]:
            if len(filtered_docs) >= top_k:
                break
            score = doc.metadata["rerank_score"]
            cat = str(doc.metadata.get("category", "") or "").upper()
            if min_score is not None and score < min_score:
                continue
            if relative_threshold is not None and score < top_score * relative_threshold:
                continue
            if (
                single_target_domain
                and cat
                and cat != "GENERAL"
                and cat != single_target_domain
                and score < max(0.28, top_score * 0.80)
            ):
                continue
            filtered_docs.append(doc)

        return filtered_docs

    async def arerank(
        self,
        query: str,
        docs: List[Document],
        top_k: int = 5,
        min_score: Optional[float] = None,
        relative_threshold: Optional[float] = None,
        primary_domain: Optional[str] = None,
        domains: Optional[List[str]] = None,
        domain_weights: Optional[Dict[str, float]] = None,
        sub_queries: Optional[List[str]] = None,
        hyde_text: Optional[str] = None,
    ) -> List[Document]:
        """Async non-blocking cross-semantic reranking with pooled HTTP client, semaphore & backoff."""
        if not docs:
            return []

        opts = self._resolve_options()
        provider = opts["provider"]
        doc_texts = [_doc_indexable_text(doc) for doc in docs]
        rerank_query = _normalize_colloquial_query(query)
        effective_weights = self._resolve_domain_weights(primary_domain, domains, domain_weights)
        is_multi_domain = len(effective_weights) >= 2
        clauses = _split_compound_clauses(rerank_query, list(effective_weights.keys())) if is_multi_domain else []

        async def _score_neural_with_clauses_async(
            scorer_fn: Callable[[str], Awaitable[List[float]]],
        ) -> List[float]:
            all_queries = [rerank_query, *clauses]
            results = await asyncio.gather(*(scorer_fn(q_str) for q_str in all_queries))
            merged = list(results[0])
            for clause_scores in results[1:]:
                merged = [max(a, b) for a, b in zip(merged, clause_scores)]
            return merged

        mode_used = "lexical_fallback"
        base_scores: Optional[List[float]] = None

        if provider == "siliconflow":
            base_scores = await _score_neural_with_clauses_async(
                lambda q_str: self._arerank_siliconflow(q_str, doc_texts, opts)
            )
            mode_used = "siliconflow"
        elif provider == "local":
            base_scores = await _score_neural_with_clauses_async(
                lambda q_str: self._arerank_local(q_str, doc_texts, opts, local_files_only=False)
            )
            mode_used = "local"
        elif provider == "lexical_fallback":
            base_scores = self._score_lexical_fallback(rerank_query, docs, sub_queries=sub_queries, hyde_text=hyde_text)
            mode_used = "lexical_fallback"
        elif provider == "auto":
            has_key = bool(opts.get("api_key"))
            last_err: Optional[Exception] = None
            if is_testing_mode() and not has_key and self._provider is None:
                base_scores = self._score_lexical_fallback(
                    rerank_query, docs, sub_queries=sub_queries, hyde_text=hyde_text
                )
                mode_used = "lexical_fallback"
            elif has_key:
                try:
                    base_scores = await _score_neural_with_clauses_async(
                        lambda q_str: self._arerank_siliconflow(q_str, doc_texts, opts)
                    )
                    mode_used = "siliconflow"
                except Exception as exc:
                    last_err = exc
                    logger.warning(
                        "[Reranker:auto] SiliconFlow arerank failed (%s); failing over to local '%s'.",
                        exc,
                        opts["model_name"],
                    )
                    try:
                        base_scores = await _score_neural_with_clauses_async(
                            lambda q_str: self._arerank_local(
                                q_str, doc_texts, opts, local_files_only=is_testing_mode()
                            )
                        )
                        mode_used = "local"
                    except Exception as local_exc:
                        last_err = local_exc
            else:
                try:
                    base_scores = await _score_neural_with_clauses_async(
                        lambda q_str: self._arerank_local(
                            q_str, doc_texts, opts, local_files_only=is_testing_mode()
                        )
                    )
                    mode_used = "local"
                except Exception as local_exc:
                    last_err = local_exc

            if base_scores is None:
                if is_testing_mode():
                    base_scores = self._score_lexical_fallback(
                        rerank_query, docs, sub_queries=sub_queries, hyde_text=hyde_text
                    )
                    mode_used = "lexical_fallback"
                else:
                    raise RuntimeError(
                        f"No neural rerank backend available for '{opts['model_name']}': {last_err}"
                    )
        else:
            raise ValueError(f"Unsupported RERANK_PROVIDER: '{provider}'")

        return self._finalize_scored_docs(
            docs=docs,
            base_scores=base_scores,
            mode_used=mode_used,
            opts=opts,
            top_k=top_k,
            min_score=min_score,
            relative_threshold=relative_threshold,
            effective_weights=effective_weights,
            is_multi_domain=is_multi_domain,
        )


def _ensure_chunk_citation_metadata(docs: List[Document]) -> List[Document]:
    """Ensures every Document chunk carries normalized source_file, section_path, and chunk_id."""
    for doc in docs:
        meta = doc.metadata
        src_val = meta.get("source_file") or meta.get("filename") or meta.get("source") or ""
        source_file = Path(str(src_val)).name if str(src_val).strip() else "unknown_doc"
        meta["source_file"] = source_file or "unknown_doc"
        if not meta.get("section_path") and meta.get("section_header"):
            meta["section_path"] = str(meta["section_header"])
        if not meta.get("chunk_id"):
            c_idx = meta.get("chunk_index", 0)
            c_hash = hashlib.md5(doc.page_content.encode("utf-8")).hexdigest()[:8]
            meta["chunk_id"] = f"{meta['source_file']}#chunk_{c_idx}_{c_hash}"
    return docs


def coalesce_parent_chunks(
    docs: List[Document],
    top_k: Optional[int] = None,
) -> List[Document]:
    """Deduplicates Child hits by parent_id and hydrates page_content with parent_content.

    Retains the highest-scoring Child's citation identifiers (chunk_id, section_path,
    source_file, point_id, matched_child_content) and max(rerank_score, score).
    """
    if not docs:
        return []

    grouped: Dict[str, Document] = {}
    order: List[str] = []

    for idx, doc in enumerate(docs):
        meta = dict(doc.metadata) if doc.metadata else {}
        parent_id = str(meta.get("parent_id") or "").strip()
        group_key = parent_id if parent_id else f"__standalone_{idx}"

        child_content = str(doc.page_content or "")
        parent_content = str(meta.get("parent_content") or "").strip()
        hydrated_content = parent_content if parent_content else child_content

        if group_key not in grouped:
            if parent_id:
                meta["matched_child_content"] = child_content
            grouped[group_key] = Document(page_content=hydrated_content, metadata=meta)
            order.append(group_key)
            continue

        existing = grouped[group_key]
        ex_meta = existing.metadata

        cur_rerank = meta.get("rerank_score")
        ex_rerank = ex_meta.get("rerank_score")
        cur_r_val = float(cur_rerank) if cur_rerank is not None else float("-inf")
        ex_r_val = float(ex_rerank) if ex_rerank is not None else float("-inf")

        cur_score = meta.get("score")
        ex_score = ex_meta.get("score")
        cur_s_val = float(cur_score) if cur_score is not None else float("-inf")
        ex_s_val = float(ex_score) if ex_score is not None else float("-inf")

        if cur_r_val > ex_r_val or (cur_r_val == ex_r_val and cur_s_val > ex_s_val):
            winner_meta = meta.copy()
            if parent_id:
                winner_meta["matched_child_content"] = child_content
            if ex_r_val > cur_r_val and ex_rerank is not None:
                winner_meta["rerank_score"] = ex_rerank
            if ex_s_val > cur_s_val and ex_score is not None:
                winner_meta["score"] = ex_score
            grouped[group_key] = Document(page_content=hydrated_content, metadata=winner_meta)
        else:
            if cur_r_val > ex_r_val and cur_rerank is not None:
                ex_meta["rerank_score"] = cur_rerank
            if cur_s_val > ex_s_val and cur_score is not None:
                ex_meta["score"] = cur_score

    coalesced = [grouped[k] for k in order]
    if any("rerank_score" in d.metadata for d in coalesced):
        coalesced.sort(
            key=lambda d: float(d.metadata.get("rerank_score", float("-inf"))),
            reverse=True,
        )
    if top_k is not None:
        return coalesced[: max(0, top_k)]
    return coalesced


class HybridRetriever:
    """Main Hybrid Retriever orchestrator combining:

    1. Startup synchronization of built-in docs/sample_kb + admin-uploaded backend/data/ into BM25
    2. Sparse BM25 Keyword Search (with RBAC)
    3. Dense Qdrant Vector Search (with RBAC Payload Filter)
    4. RRF Fusion
    5. Explicit Category Filter (only when caller explicitly specifies category_filter)
    6. Soft-Weighted Cross-Domain Reranker Refinement on Child chunks + Parent Hydration
    """

    def __init__(
        self,
        sample_kb_dir: Optional[Path] = None,
        uploaded_data_dir: Optional[Path] = None,
        sync_to_qdrant: bool = True,
        include_uploaded_data: bool = True,
        sync_catalog: bool = True,
    ):
        self._sync_lock = threading.RLock()
        self.sample_kb_dir = sample_kb_dir if sample_kb_dir is not None else DEFAULT_SAMPLE_KB_DIR
        self.uploaded_data_dir = (
            uploaded_data_dir if uploaded_data_dir is not None else DEFAULT_UPLOADED_DATA_DIR
        )
        self.sync_to_qdrant = sync_to_qdrant
        self.include_uploaded_data = include_uploaded_data
        self.sync_catalog = sync_catalog

        builtin_raw_docs = load_sample_kb_documents(self.sample_kb_dir)
        self._builtin_raw_docs = builtin_raw_docs

        uploaded_raw_docs: List[Document] = []
        if self.include_uploaded_data:
            category_overrides = _get_uploaded_category_overrides()
            uploaded_raw_docs = load_uploaded_data_documents(
                self.uploaded_data_dir,
                category_overrides=category_overrides,
            )

        raw_docs = builtin_raw_docs + uploaded_raw_docs
        if self.sync_catalog:
            try:
                refresh_kb_catalog(raw_docs=raw_docs)
            except Exception as exc:
                logger.warning("[HybridRetriever] Failed to sync KB catalog: %s", exc)

        self._builtin_docs = (
            _ensure_chunk_citation_metadata(split_documents(builtin_raw_docs))
            if builtin_raw_docs
            else []
        )
        uploaded_chunks = (
            _ensure_chunk_citation_metadata(split_documents(uploaded_raw_docs))
            if uploaded_raw_docs
            else []
        )
        self.sample_docs = list(self._builtin_docs) + uploaded_chunks
        self._uploaded_snapshot = (
            self._compute_uploaded_dir_snapshot() if self.include_uploaded_data else ()
        )

        self.bm25_retriever = BM25Retriever(self.sample_docs)

        if uploaded_raw_docs:
            logger.info(
                "[HybridRetriever] Initialized BM25 with %d builtin + %d uploaded raw docs (%d chunks).",
                len(builtin_raw_docs),
                len(uploaded_raw_docs),
                len(self.sample_docs),
            )

        # Ensure Qdrant collection aligns with active embedding + chunking version and stays 1:1 populated
        if self.sync_to_qdrant and self.sample_docs:
            client = get_qdrant_client()
            align_info = ensure_collection_aligned(
                collection_name=settings.QDRANT_COLLECTION,
                client=client,
                expected_chunking_version=CHUNKING_VERSION,
            )
            points_count = int(align_info.get("points_count", 0) or 0)
            if align_info.get("rebuilt") or points_count == 0:
                upsert_documents(self.sample_docs, client=client)
            else:
                reconcile_collection_with_docs(
                    self.sample_docs,
                    collection_name=settings.QDRANT_COLLECTION,
                    client=client,
                )

    def _compute_uploaded_dir_snapshot(self) -> Tuple[Any, ...]:
        """Captures mtime/size & ledger category signature of top-level uploaded files."""
        uploaded_dir = getattr(self, "uploaded_data_dir", DEFAULT_UPLOADED_DATA_DIR)
        if not uploaded_dir.exists() or not uploaded_dir.is_dir():
            return ()
        file_entries: List[Tuple[str, int, int]] = []
        for path in sorted(uploaded_dir.iterdir()):
            if not path.is_file() or path.name.startswith("."):
                continue
            if path.suffix.lower() not in SUPPORTED_KB_SUFFIXES:
                continue
            try:
                st = path.stat()
                file_entries.append((path.name, int(st.st_mtime_ns), int(st.st_size)))
            except OSError:
                continue
        present_names = {entry[0] for entry in file_entries}
        overrides = tuple(
            sorted(
                (fname, cat)
                for fname, cat in _get_uploaded_category_overrides().items()
                if fname in present_names
            )
        )
        return (tuple(file_entries), overrides)

    def sync_uploaded_data_if_changed(self) -> bool:
        """Detects cross-process Celery uploads/deletes in uploaded_data_dir and refreshes BM25."""
        if not getattr(self, "include_uploaded_data", False):
            return False

        current_snapshot = self._compute_uploaded_dir_snapshot()
        if current_snapshot == getattr(self, "_uploaded_snapshot", ()):
            return False

        sync_lock = getattr(self, "_sync_lock", None) or nullcontext()
        with sync_lock:
            current_snapshot = self._compute_uploaded_dir_snapshot()
            if current_snapshot == getattr(self, "_uploaded_snapshot", ()):
                return False

            uploaded_dir = getattr(self, "uploaded_data_dir", DEFAULT_UPLOADED_DATA_DIR)
            category_overrides = _get_uploaded_category_overrides()
            uploaded_raw_docs = load_uploaded_data_documents(
                uploaded_dir,
                category_overrides=category_overrides,
            )
            uploaded_chunks = (
                _ensure_chunk_citation_metadata(split_documents(uploaded_raw_docs))
                if uploaded_raw_docs
                else []
            )
            builtin_docs = list(getattr(self, "_builtin_docs", []))
            self.sample_docs = builtin_docs + uploaded_chunks
            if self.sample_docs:
                self.bm25_retriever.build_index(self.sample_docs)
            else:
                self.bm25_retriever = BM25Retriever([])
            self._uploaded_snapshot = current_snapshot

            if getattr(self, "sync_catalog", False):
                try:
                    builtin_raw_docs = list(getattr(self, "_builtin_raw_docs", []))
                    refresh_kb_catalog(raw_docs=builtin_raw_docs + uploaded_raw_docs)
                except Exception as exc:
                    logger.warning("[HybridRetriever] Failed to sync KB catalog on reload: %s", exc)

            if getattr(self, "sync_to_qdrant", False) and self.sample_docs:
                try:
                    client = get_qdrant_client()
                    reconcile_collection_with_docs(
                        self.sample_docs,
                        collection_name=settings.QDRANT_COLLECTION,
                        client=client,
                    )
                except Exception as exc:
                    logger.warning("[HybridRetriever] Qdrant reconciliation skipped on reload: %s", exc)

            logger.info(
                "[HybridRetriever] Detected uploaded_data change; refreshed %d total chunks into BM25.",
                len(self.sample_docs),
            )
            return True

    def retrieve(
        self,
        query: str,
        top_k: Optional[int] = None,
        category_filter: Optional[str] = None,
        candidate_k: int = 20,
        tenant_id: Optional[str] = "default",
        user_department: Optional[str] = None,
        clearance_level: Optional[int] = 1,
        sub_queries: Optional[List[str]] = None,
        primary_domain: Optional[str] = None,
        min_score: Optional[float] = None,
        domains: Optional[List[str]] = None,
        domain_weights: Optional[Dict[str, float]] = None,
        hyde_document: Optional[str] = None,
        hyde_alpha: float = 0.55,
        *,
        use_bm25: bool = True,
        use_rerank: bool = True,
        use_parent_coalesce: bool = True,
        use_hyde: bool = True,
    ) -> List[Document]:
        """Performs hybrid retrieval pipeline on Child chunks, then deduplicates and hydrates Parents."""
        from backend.core.runtime_config import get_runtime_config

        if getattr(self, "include_uploaded_data", False):
            self.sync_uploaded_data_if_changed()

        runtime_cfg = get_runtime_config()
        effective_top_k = top_k if top_k is not None else runtime_cfg.rag_top_k
        runtime_min = getattr(runtime_cfg, "rerank_min_score", None)
        if runtime_min is None:
            runtime_min = runtime_cfg.rag_min_score
        effective_min_score = min_score if min_score is not None else float(runtime_min)

        all_dense_results: List[List[Document]] = []
        all_bm25_results: List[List[Document]] = []

        target_queries = list(sub_queries) if sub_queries else [query]
        if query not in target_queries:
            target_queries.insert(0, query)

        # Signature safety for monkeypatched search_similar_documents in unit tests
        search_accepts_hyde = False
        try:
            search_params = inspect.signature(search_similar_documents).parameters
            search_accepts_hyde = "hyde_query" in search_params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in search_params.values()
            )
        except (TypeError, ValueError):
            search_accepts_hyde = False

        clean_hyde = (
            hyde_document.strip()
            if use_hyde and hyde_document and hyde_document.strip()
            else None
        )

        for idx, q in enumerate(target_queries):
            # 1. Dense Vector Search from Qdrant with RBAC Filter (HyDE-blended on primary query)
            dense_kwargs: Dict[str, Any] = {
                "query": q,
                "top_k": candidate_k,
                "tenant_id": tenant_id,
                "user_department": user_department,
                "clearance_level": clearance_level,
            }
            if clean_hyde and idx == 0 and search_accepts_hyde:
                dense_kwargs["hyde_query"] = clean_hyde
                dense_kwargs["hyde_alpha"] = hyde_alpha
            dense = search_similar_documents(**dense_kwargs)
            all_dense_results.append(dense)

            # 2. BM25 Keyword Search with RBAC Filter
            if use_bm25:
                bm25 = self.bm25_retriever.search(
                    query=q,
                    top_k=candidate_k,
                    tenant_id=tenant_id,
                    user_department=user_department,
                    clearance_level=clearance_level,
                )
                all_bm25_results.append(bm25)

        # 3. Weighted RRF Fusion across all candidate lists (+ auxiliary HyDE BM25 channel)
        combined_lists = all_dense_results + all_bm25_results
        list_weights: List[float] = [1.0] * len(combined_lists)
        if clean_hyde and use_bm25:
            hyde_bm25 = self.bm25_retriever.search(
                query=clean_hyde,
                top_k=candidate_k,
                tenant_id=tenant_id,
                user_department=user_department,
                clearance_level=clearance_level,
            )
            if hyde_bm25:
                combined_lists.append(hyde_bm25)
                list_weights.append(0.5)

        fused_results = reciprocal_rank_fusion(combined_lists, k=60, weights=list_weights)

        # 4. Explicit Hard Category Filter ONLY when caller explicitly specifies category_filter
        if category_filter:
            cat_matched = [
                doc for doc in fused_results
                if doc.metadata.get("category", "").upper() == category_filter.upper()
            ]
            if cat_matched:
                fused_results = cat_matched

        # 5. Soft-Weighted Multi-Domain Reranker on Child chunks + Parent Deduplication/Hydration
        has_parent_chunks = any(
            bool(getattr(d, "metadata", {}).get("parent_id")) for d in fused_results
        )
        expand_pool = has_parent_chunks and use_parent_coalesce
        rerank_top_k = (
            max(effective_top_k * 3, effective_top_k + 4)
            if expand_pool
            else effective_top_k
        )
        if use_rerank:
            rerank_pool = (
                fused_results[: max(rerank_top_k + 8, 20)]
                if expand_pool
                else fused_results
            )
            reranker = Reranker()
            rerank_kwargs: Dict[str, Any] = {
                "query": query,
                "docs": rerank_pool,
                "top_k": rerank_top_k,
                "min_score": effective_min_score,
                "relative_threshold": 0.60,
                "primary_domain": category_filter or primary_domain,
            }
            try:
                sig_params = inspect.signature(reranker.rerank).parameters
                accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values())
                if not category_filter and domains and (accepts_var_kw or "domains" in sig_params):
                    rerank_kwargs["domains"] = domains
                if not category_filter and domain_weights and (accepts_var_kw or "domain_weights" in sig_params):
                    rerank_kwargs["domain_weights"] = domain_weights
                if len(target_queries) > 1 and (accepts_var_kw or "sub_queries" in sig_params):
                    rerank_kwargs["sub_queries"] = target_queries
                if clean_hyde and (accepts_var_kw or "hyde_text" in sig_params):
                    rerank_kwargs["hyde_text"] = clean_hyde
            except (TypeError, ValueError):
                pass

            ranked_children = reranker.rerank(**rerank_kwargs)
        else:
            ranked_children = fused_results[:rerank_top_k]

        if use_parent_coalesce:
            return coalesce_parent_chunks(ranked_children, top_k=effective_top_k)
        return ranked_children[:effective_top_k]

    async def aretrieve(
        self,
        query: str,
        top_k: Optional[int] = None,
        category_filter: Optional[str] = None,
        candidate_k: int = 20,
        tenant_id: Optional[str] = "default",
        user_department: Optional[str] = None,
        clearance_level: Optional[int] = 1,
        sub_queries: Optional[List[str]] = None,
        primary_domain: Optional[str] = None,
        min_score: Optional[float] = None,
        domains: Optional[List[str]] = None,
        domain_weights: Optional[Dict[str, float]] = None,
        hyde_document: Optional[str] = None,
        hyde_alpha: float = 0.55,
        *,
        use_bm25: bool = True,
        use_rerank: bool = True,
        use_parent_coalesce: bool = True,
        use_hyde: bool = True,
        hyde_generator_fn: Optional[Callable[[], Awaitable[Optional[str]]]] = None,
    ) -> List[Document]:
        """Async parallel hybrid retrieval (Dense || BM25 || HyDE) -> RRF -> arerank -> Parent Coalescing."""
        from backend.core.runtime_config import get_runtime_config

        if getattr(self, "include_uploaded_data", False):
            await asyncio.to_thread(self.sync_uploaded_data_if_changed)

        runtime_cfg = get_runtime_config()
        effective_top_k = top_k if top_k is not None else runtime_cfg.rag_top_k
        runtime_min = getattr(runtime_cfg, "rerank_min_score", None)
        if runtime_min is None:
            runtime_min = runtime_cfg.rag_min_score
        effective_min_score = min_score if min_score is not None else float(runtime_min)

        target_queries = list(sub_queries) if sub_queries else [query]
        if query not in target_queries:
            target_queries.insert(0, query)

        # Monkeypatch detection for unit test isolation (vector_store/retriever stubs)
        use_sync_patched_search = (
            search_similar_documents is not _ORIG_SEARCH_SIMILAR_DOCUMENTS
            or get_qdrant_client is not _ORIG_GET_QDRANT_CLIENT
        )
        dense_fn = search_similar_documents if use_sync_patched_search else asearch_similar_documents

        search_accepts_hyde = False
        try:
            search_params = inspect.signature(dense_fn).parameters
            search_accepts_hyde = "hyde_query" in search_params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in search_params.values()
            )
        except (TypeError, ValueError):
            search_accepts_hyde = False

        clean_hyde = (
            hyde_document.strip()
            if use_hyde and hyde_document and hyde_document.strip()
            else None
        )

        async def _run_dense(dense_kwargs: Dict[str, Any]) -> List[Document]:
            if use_sync_patched_search:
                return await asyncio.to_thread(search_similar_documents, **dense_kwargs)
            return await asearch_similar_documents(**dense_kwargs)

        dense_tasks: List[Awaitable[List[Document]]] = []
        bm25_tasks: List[Awaitable[List[Document]]] = []
        for idx, q in enumerate(target_queries):
            dense_kwargs: Dict[str, Any] = {
                "query": q,
                "top_k": candidate_k,
                "tenant_id": tenant_id,
                "user_department": user_department,
                "clearance_level": clearance_level,
            }
            if clean_hyde and idx == 0 and search_accepts_hyde:
                dense_kwargs["hyde_query"] = clean_hyde
                dense_kwargs["hyde_alpha"] = hyde_alpha
            dense_tasks.append(_run_dense(dense_kwargs))

            if use_bm25:
                bm25_tasks.append(
                    asyncio.to_thread(
                        self.bm25_retriever.search,
                        query=q,
                        top_k=candidate_k,
                        tenant_id=tenant_id,
                        user_department=user_department,
                        clearance_level=clearance_level,
                    )
                )

        hyde_bm25_task: Optional[Awaitable[List[Document]]] = None
        if clean_hyde and use_bm25:
            hyde_bm25_task = asyncio.to_thread(
                self.bm25_retriever.search,
                query=clean_hyde,
                top_k=candidate_k,
                tenant_id=tenant_id,
                user_department=user_department,
                clearance_level=clearance_level,
            )

        dynamic_hyde_task: Optional[Awaitable[Optional[str]]] = None
        if clean_hyde is None and use_hyde and hyde_generator_fn is not None:
            dynamic_hyde_task = hyde_generator_fn()

        # Execute Dense || BM25 || (optional HyDE) concurrently
        gather_coros: List[Awaitable[Any]] = [*dense_tasks, *bm25_tasks]
        if hyde_bm25_task is not None:
            gather_coros.append(hyde_bm25_task)
        if dynamic_hyde_task is not None:
            gather_coros.append(dynamic_hyde_task)

        gathered = await asyncio.gather(*gather_coros)
        n_dense = len(dense_tasks)
        n_bm25 = len(bm25_tasks)
        all_dense_results: List[List[Document]] = list(gathered[:n_dense])
        all_bm25_results: List[List[Document]] = list(gathered[n_dense : n_dense + n_bm25])
        cursor = n_dense + n_bm25
        hyde_bm25_docs: List[Document] = []
        if hyde_bm25_task is not None:
            hyde_bm25_docs = list(gathered[cursor] or [])
            cursor += 1
        if dynamic_hyde_task is not None:
            generated_hyde = gathered[cursor]
            if isinstance(generated_hyde, str) and generated_hyde.strip():
                clean_hyde = generated_hyde.strip()
                aux_tasks: List[Awaitable[List[Document]]] = []
                if search_accepts_hyde:
                    aux_tasks.append(
                        _run_dense(
                            {
                                "query": query,
                                "top_k": candidate_k,
                                "tenant_id": tenant_id,
                                "user_department": user_department,
                                "clearance_level": clearance_level,
                                "hyde_query": clean_hyde,
                                "hyde_alpha": hyde_alpha,
                            }
                        )
                    )
                if use_bm25:
                    aux_tasks.append(
                        asyncio.to_thread(
                            self.bm25_retriever.search,
                            query=clean_hyde,
                            top_k=candidate_k,
                            tenant_id=tenant_id,
                            user_department=user_department,
                            clearance_level=clearance_level,
                        )
                    )
                if aux_tasks:
                    aux_res = await asyncio.gather(*aux_tasks)
                    aux_idx = 0
                    if search_accepts_hyde:
                        all_dense_results.append(list(aux_res[aux_idx]))
                        aux_idx += 1
                    if use_bm25:
                        hyde_bm25_docs = list(aux_res[aux_idx] or [])

        combined_lists = all_dense_results + all_bm25_results
        list_weights: List[float] = [1.0] * len(combined_lists)
        if hyde_bm25_docs:
            combined_lists.append(hyde_bm25_docs)
            list_weights.append(0.5)

        fused_results = reciprocal_rank_fusion(combined_lists, k=60, weights=list_weights)

        if category_filter:
            cat_matched = [
                doc for doc in fused_results
                if doc.metadata.get("category", "").upper() == category_filter.upper()
            ]
            if cat_matched:
                fused_results = cat_matched

        has_parent_chunks = any(
            bool(getattr(d, "metadata", {}).get("parent_id")) for d in fused_results
        )
        expand_pool = has_parent_chunks and use_parent_coalesce
        rerank_top_k = (
            max(effective_top_k * 3, effective_top_k + 4)
            if expand_pool
            else effective_top_k
        )
        if use_rerank:
            rerank_pool = (
                fused_results[: max(rerank_top_k + 8, 20)]
                if expand_pool
                else fused_results
            )
            reranker = Reranker()
            rerank_fn = reranker.arerank if hasattr(reranker, "arerank") else reranker.rerank
            rerank_kwargs: Dict[str, Any] = {
                "query": query,
                "docs": rerank_pool,
                "top_k": rerank_top_k,
                "min_score": effective_min_score,
                "relative_threshold": 0.60,
                "primary_domain": category_filter or primary_domain,
            }
            try:
                sig_params = inspect.signature(rerank_fn).parameters
                accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values())
                if not category_filter and domains and (accepts_var_kw or "domains" in sig_params):
                    rerank_kwargs["domains"] = domains
                if not category_filter and domain_weights and (accepts_var_kw or "domain_weights" in sig_params):
                    rerank_kwargs["domain_weights"] = domain_weights
                if len(target_queries) > 1 and (accepts_var_kw or "sub_queries" in sig_params):
                    rerank_kwargs["sub_queries"] = target_queries
                if clean_hyde and (accepts_var_kw or "hyde_text" in sig_params):
                    rerank_kwargs["hyde_text"] = clean_hyde
            except (TypeError, ValueError):
                pass

            if hasattr(reranker, "arerank"):
                ranked_children = await reranker.arerank(**rerank_kwargs)
            else:
                ranked_children = await asyncio.to_thread(reranker.rerank, **rerank_kwargs)
        else:
            ranked_children = fused_results[:rerank_top_k]

        if use_parent_coalesce:
            return await asyncio.to_thread(coalesce_parent_chunks, ranked_children, top_k=effective_top_k)
        return ranked_children[:effective_top_k]


_global_hybrid_retriever: Optional[HybridRetriever] = None


def get_hybrid_retriever(
    sample_kb_dir: Optional[Path] = None,
    uploaded_data_dir: Optional[Path] = None,
    force_refresh: bool = False,
) -> HybridRetriever:
    """Returns singleton HybridRetriever to prevent redundant disk I/O, BM25 indexing, and embedding computation."""
    global _global_hybrid_retriever
    if _global_hybrid_retriever is None or force_refresh:
        _global_hybrid_retriever = HybridRetriever(
            sample_kb_dir=sample_kb_dir,
            uploaded_data_dir=uploaded_data_dir,
        )
    return _global_hybrid_retriever

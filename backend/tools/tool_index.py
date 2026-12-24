"""Two-Level Dynamic Tool Retrieval Index (Domain Subset + Embedding Top-K).

Reuses backend.graph.routing.embedding_index without making any LLM calls.
Always returns deterministically sorted tool names for Prefix Cache stability
and fails open to the candidate subset (or all tools) on any embedding error.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
from typing import Dict, List, Optional, Sequence, Tuple

from backend.core.config import settings
from backend.graph.routing.embedding_index import abuild_or_get_embedding_index
from backend.rag import embeddings as embeddings_mod
from backend.tools.registry import registry

logger = logging.getLogger(__name__)

_CACHE_PREFIX = "tool_index_v1"
_KNOWN_DOMAINS = frozenset({"hr", "it", "finance", "procurement", "security", "cs", "common"})


@dataclass(frozen=True)
class ToolRetrievalResult:
    """Output of two-level dynamic tool retrieval."""

    tool_names: Tuple[str, ...]
    mode: str  # "disabled" | "domain" | "embedding" | "fallback_all"
    domain: str
    used_level2: bool
    total_registered: int


def _normalize_domain(domain: str) -> str:
    norm = str(domain or "").strip().lower()
    if norm in _KNOWN_DOMAINS:
        return norm
    return ""


def _build_label_texts(tool_names: Sequence[str]) -> Dict[str, List[str]]:
    """Builds searchable texts (name + description + examples) for each tool."""
    label_texts: Dict[str, List[str]] = {}
    for name in sorted(tool_names):
        meta = registry.get_tool_meta(name)
        if meta is None:
            continue
        texts: List[str] = []
        desc = str(meta.get("description") or "").strip()
        header = f"{name}: {desc}" if desc else name
        texts.append(header)
        for ex in meta.get("examples") or ():
            cleaned = str(ex).strip()
            if cleaned:
                texts.append(cleaned)
        label_texts[name] = texts
    return label_texts


def _compute_cache_sha(label_texts: Dict[str, List[str]]) -> str:
    """Computes a cache key distinct from semantic_router's EmbeddingIndex."""
    payload = json.dumps(
        {"prefix": _CACHE_PREFIX, "tools": label_texts},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _resolve_pinned_tools(
    *,
    tool_hint: str,
    called_tools: Sequence[str],
    all_set: set[str],
) -> set[str]:
    pinned: set[str] = set()
    clean_hint = str(tool_hint or "").strip()
    if clean_hint and clean_hint in all_set:
        pinned.add(clean_hint)
    for raw_name in called_tools or ():
        clean = str(raw_name or "").strip()
        if clean and clean in all_set:
            pinned.add(clean)
    return pinned


async def aretrieve_tools(
    query: str,
    *,
    prev_user_turn: str = "",
    domain: str = "",
    tool_hint: str = "",
    called_tools: Sequence[str] = (),
    k: Optional[int] = None,
    min_tools: Optional[int] = None,
    enabled: Optional[bool] = None,
) -> ToolRetrievalResult:
    """Selects a prefix-cache-stable subset of registered tools for LLM binding."""
    all_tools = registry.list_tool_names()
    total_registered = len(all_tools)
    all_set = set(all_tools)

    eff_enabled = bool(getattr(settings, "TOOL_RETRIEVAL_ENABLED", False)) if enabled is None else bool(enabled)
    eff_k = max(1, int(getattr(settings, "TOOL_RETRIEVAL_K", 6) if k is None else k))
    eff_min_tools = max(
        1,
        int(getattr(settings, "TOOL_RETRIEVAL_MIN_TOOLS", 12) if min_tools is None else min_tools),
    )
    norm_domain = _normalize_domain(domain)

    if not eff_enabled:
        return ToolRetrievalResult(
            tool_names=tuple(all_tools),
            mode="disabled",
            domain=norm_domain,
            used_level2=False,
            total_registered=total_registered,
        )

    pinned = _resolve_pinned_tools(
        tool_hint=tool_hint,
        called_tools=called_tools,
        all_set=all_set,
    )

    # Level 1: fixed domain subset (+ common tools) when domain matches registered tools
    has_domain_subset = False
    if norm_domain:
        domain_tools = [
            name
            for name in all_tools
            if str((registry.get_tool_meta(name) or {}).get("domain") or "").strip().lower() == norm_domain
        ]
        if domain_tools:
            common_tools = [
                name
                for name in all_tools
                if str((registry.get_tool_meta(name) or {}).get("domain") or "").strip().lower() == "common"
            ]
            subset = sorted(set(domain_tools) | set(common_tools))
            has_domain_subset = True
        else:
            subset = list(all_tools)
    else:
        subset = list(all_tools)

    fallback_mode = "domain" if has_domain_subset else "fallback_all"
    fallback_names = tuple(sorted(set(subset) | pinned))

    # Bypass Level 2 when subset already fits within K or registry size is below MIN_TOOLS
    if len(subset) <= eff_k or total_registered < eff_min_tools:
        return ToolRetrievalResult(
            tool_names=fallback_names,
            mode=fallback_mode,
            domain=norm_domain,
            used_level2=False,
            total_registered=total_registered,
        )

    prev_clean = str(prev_user_turn or "").strip()
    query_clean = str(query or "").strip()
    combined_query = f"{prev_clean}\n{query_clean}".strip() if prev_clean else query_clean
    if not combined_query:
        return ToolRetrievalResult(
            tool_names=fallback_names,
            mode=fallback_mode,
            domain=norm_domain,
            used_level2=False,
            total_registered=total_registered,
        )

    try:
        label_texts = _build_label_texts(subset)
        if not label_texts:
            return ToolRetrievalResult(
                tool_names=fallback_names,
                mode=fallback_mode,
                domain=norm_domain,
                used_level2=False,
                total_registered=total_registered,
            )
        content_sha = _compute_cache_sha(label_texts)
        index = await abuild_or_get_embedding_index(
            label_texts,
            content_sha256=content_sha,
        )
        if index is None:
            return ToolRetrievalResult(
                tool_names=fallback_names,
                mode=fallback_mode,
                domain=norm_domain,
                used_level2=False,
                total_registered=total_registered,
            )
        query_vec = await embeddings_mod.aget_embedding(combined_query)
        scores = index.score_labels_top_mean(
            query_vec,
            per_label_k=1,
            top_labels=eff_k,
        )
        if not scores:
            return ToolRetrievalResult(
                tool_names=fallback_names,
                mode=fallback_mode,
                domain=norm_domain,
                used_level2=False,
                total_registered=total_registered,
            )
        selected = tuple(sorted({hit.label for hit in scores} | pinned))
        return ToolRetrievalResult(
            tool_names=selected,
            mode="embedding",
            domain=norm_domain,
            used_level2=True,
            total_registered=total_registered,
        )
    except Exception as exc:
        logger.warning("[ToolIndex] Level-2 retrieval failed (%s); failing open to %s.", exc, fallback_mode)
        return ToolRetrievalResult(
            tool_names=fallback_names,
            mode=fallback_mode,
            domain=norm_domain,
            used_level2=False,
            total_registered=total_registered,
        )
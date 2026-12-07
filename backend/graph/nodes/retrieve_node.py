"""Knowledge Retrieval Node Implementation for LangGraph State Machine.

Integrates dual-path retrieval with hybrid multi-turn query rewriting and dynamic RBAC isolation:
1. Context-Aware Hybrid Query Rewriting (pronoun + implicit ellipsis + multi-domain soft weights).
2. Vector / Hybrid document chunk retrieval (Qdrant & BM25 via HybridRetriever with RBAC security filter).
3. Enterprise Knowledge Graph (Graph RAG) topological multi-hop reasoning consuming standalone rewritten query.
"""

import asyncio
import inspect
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from backend.core.config import settings
from backend.core.graph_rag import default_enterprise_kg
from backend.core.http_pool import close_if_not_pooled
from backend.core.llm import get_rewriter_llm
from backend.core.resilience import async_retry_with_backoff
from backend.core.runtime_config import get_runtime_config
from backend.graph.state import AgentState
from backend.rag.hyde import get_hyde_generator
from backend.rag.query_rewriter import get_query_rewriter
from backend.rag.retriever import get_hybrid_retriever

logger = logging.getLogger(__name__)
_THINK_RE = re.compile(r"<think>.*?</think>", flags=re.S | re.I)
_FILLER_RE = re.compile(r"(?:请问|麻烦|帮我(?:查|找|问)?(?:一下)?|我想知道|怎么|如何|是什么|是多少|有哪些|吗|呢|呀|啊|的|？|\?)+")


def _broaden_query_deterministically(query: str, prev_rewritten: str = "") -> Tuple[str, List[str]]:
    base = _FILLER_RE.sub(" ", prev_rewritten or query).strip()
    tokens = [t.strip() for t in re.split(r"[\s,，。；;、/|]+", base) if len(t.strip()) >= 2]
    if not tokens:
        fallback = (prev_rewritten or query).strip()
        return fallback, [fallback] if fallback else []
    broadened = " ".join(dict.fromkeys(tokens[:6]))
    sub_queries = list(dict.fromkeys([broadened, *tokens[:2]]))[:3]
    return broadened or query, sub_queries


async def _broaden_query_pass2(
    query: str,
    prev_rewritten: str,
    timeout_sec: float = 2.0,
) -> Tuple[str, List[str], str]:
    det_query, det_subs = _broaden_query_deterministically(query, prev_rewritten)
    llm = get_rewriter_llm(timeout_sec=timeout_sec, max_tokens=200)
    if llm is None:
        return det_query, det_subs, "pass2_broaden_deterministic"

    clients: List[Any] = []
    for obj in (llm, getattr(llm, "primary_model", None)):
        c = getattr(obj, "http_async_client", None) if obj is not None else None
        if c is not None and hasattr(c, "aclose") and all(x is not c for x in clients):
            clients.append(c)

    prompt = [
        SystemMessage(
            content=(
                "你是企业制度检索广度扩展改写器。初轮检索置信度不足，请在不偏离用户原意的前提下，"
                "保留核心实体并扩展同义词或上位制度关键词。仅输出合法 JSON："
                '{"standalone_query":"扩展后检索词","sub_queries":["关键词1","关键词2"]}。'
            )
        ),
        HumanMessage(content=f"原始问题：{query}\n初轮检索词：{prev_rewritten or query}"),
    ]
    try:
        resp = await asyncio.wait_for(
            async_retry_with_backoff(
                lambda: llm.ainvoke(prompt, config={"callbacks": [], "tags": ["internal_rewriter"]}),
                semaphore_name="llm",
            ),
            timeout=timeout_sec,
        )
        raw = str(getattr(resp, "content", resp) or "")
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", _THINK_RE.sub("", raw).strip(), flags=re.I)
        s, e = cleaned.find("{"), cleaned.rfind("}")
        if s != -1 and e > s:
            parsed = json.loads(cleaned[s : e + 1])
            if isinstance(parsed, dict) and str(parsed.get("standalone_query") or "").strip():
                sq = str(parsed["standalone_query"]).strip()
                subs = [str(x).strip() for x in (parsed.get("sub_queries") or []) if str(x).strip()][:3]
                return sq, (subs or [sq]), "pass2_broaden_llm"
    except Exception:
        pass
    finally:
        for client in clients:
            await close_if_not_pooled(client)
    return det_query, det_subs, "pass2_broaden_deterministic"


def _attach_graph_rag_context(
    formatted_context: List[Dict[str, Any]],
    graph_query: str,
    fallback_query: str,
    tenant_id: str,
    user_department: Optional[str],
    clearance_level: Any,
) -> None:
    try:
        graph_result = default_enterprise_kg.query_graph_rag(query=graph_query, max_hops=2)
        if graph_result.get("triples_count", 0) == 0 and graph_query != fallback_query:
            graph_result = default_enterprise_kg.query_graph_rag(query=fallback_query, max_hops=2)
        if graph_result.get("triples_count", 0) > 0:
            graph_doc = {
                "content": graph_result.get("formatted_graph_context", ""),
                "metadata": {
                    "source": "enterprise_knowledge_graph",
                    "type": "graph_rag_topological_reasoning",
                    "detected_entities": graph_result.get("detected_entities", []),
                    "triples_count": graph_result.get("triples_count", 0),
                    "multi_hop_chains": graph_result.get("multi_hop_chains", []),
                    "graph_query": graph_result.get("query", graph_query),
                },
            }
            formatted_context.insert(0, graph_doc)
            logger.info(
                "[RetrieveNode] Injected Graph RAG context with %d triples and %d multi-hop paths "
                "(Query='%s', Tenant=%s, Dept=%s, Clearance=%s).",
                graph_result["triples_count"],
                len(graph_result["multi_hop_chains"]),
                graph_result.get("query", graph_query),
                tenant_id,
                user_department,
                clearance_level,
            )
    except Exception as exc:
        logger.warning("[RetrieveNode] Graph RAG reasoning query failed: %s", exc)


async def _execute_hybrid_retrieval(
    retriever: Any,
    retrieve_kwargs: Dict[str, Any],
) -> List[Any]:
    """Invokes HybridRetriever.aretrieve when available, with asyncio.to_thread fallback for mock stubs."""
    has_aretrieve = callable(getattr(retriever, "aretrieve", None))
    target_fn = retriever.aretrieve if has_aretrieve else retriever.retrieve
    filtered_kwargs = dict(retrieve_kwargs)
    try:
        ret_params = inspect.signature(target_fn).parameters
        accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in ret_params.values())
        if not accepts_var_kw:
            filtered_kwargs = {k: v for k, v in filtered_kwargs.items() if k in ret_params}
    except (TypeError, ValueError):
        pass
    if has_aretrieve:
        return await retriever.aretrieve(**filtered_kwargs)
    return await asyncio.to_thread(retriever.retrieve, **filtered_kwargs)


async def retrieve_node(state: AgentState) -> Dict[str, Any]:
    """Retrieval Node executing hybrid multi-turn query rewriting and bounded max-1 broadened re-retrieval."""
    messages: List[BaseMessage] = list(state.get("messages", []))
    raw_query = messages[-1].content if messages else ""
    query = raw_query if isinstance(raw_query, str) else str(raw_query)

    # Extract user RBAC and tenant credentials from state or metadata
    metadata = dict(state.get("metadata", {}) or {})
    normalized = str(metadata.get("normalized_query") or "").strip()
    if normalized:
        query = normalized
    user_info = metadata.get("user") or {}

    tenant_id = user_info.get("tenant_id") or metadata.get("tenant_id") or "default"
    user_department = user_info.get("department") or metadata.get("department")
    clearance_level = user_info.get("clearance_level") or metadata.get("clearance_level", 1)
    data_source = metadata.get("data_source_id") or metadata.get("data_source")

    runtime_cfg = get_runtime_config()
    product_root = Path(__file__).resolve().parent.parent.parent.parent
    sample_kb_dir = product_root / "docs" / "sample_kb"
    retrieval_retry_count = int(state.get("retrieval_retry_count") or 0)

    # Pass 2: Bounded broadened re-retrieval when Pass 1 returned low-confidence context
    if metadata.get("_retrieval_pass_1_done"):
        prev_rewritten = str(metadata.get("rewritten_query") or query)
        timeout_sec = max(0.5, float(getattr(settings, "QUERY_REWRITER_TIMEOUT", 2.5)))
        broadened_q, broadened_subs, method = await _broaden_query_pass2(
            query=query,
            prev_rewritten=prev_rewritten,
            timeout_sec=timeout_sec,
        )
        retriever = await asyncio.to_thread(get_hybrid_retriever, sample_kb_dir=sample_kb_dir)
        detected_domains = list(metadata.get("detected_domains") or [])
        pass2_kwargs: Dict[str, Any] = {
            "query": broadened_q,
            "top_k": runtime_cfg.rag_top_k,
            "min_score": runtime_cfg.rag_min_score,
            "tenant_id": tenant_id,
            "user_department": user_department,
            "clearance_level": clearance_level,
            "sub_queries": broadened_subs,
            "primary_domain": detected_domains[0] if detected_domains else None,
            "domains": detected_domains or None,
            "domain_weights": metadata.get("domain_weights"),
        }
        for flag_key in ("use_bm25", "use_rerank", "use_parent_coalesce", "use_hyde"):
            if flag_key in metadata:
                pass2_kwargs[flag_key] = bool(metadata[flag_key])
        docs = await _execute_hybrid_retrieval(retriever, pass2_kwargs)
        formatted_context: List[Dict[str, Any]] = [
            {"content": doc.page_content, "metadata": doc.metadata}
            for doc in docs
        ]
        await asyncio.to_thread(
            _attach_graph_rag_context,
            formatted_context,
            graph_query=broadened_q or query,
            fallback_query=query,
            tenant_id=tenant_id,
            user_department=user_department,
            clearance_level=clearance_level,
        )
        updated_metadata = {
            **metadata,
            "rewritten_query": broadened_q,
            "sub_queries": broadened_subs,
            "rewrite_method": method,
            "retrieval_retried": True,
        }
        return {
            "context": formatted_context,
            "current_step": "retrieved",
            "retrieval_retry_count": retrieval_retry_count + 1,
            "metadata": updated_metadata,
        }

    want_unified_hyde = bool(
        getattr(runtime_cfg, "query_rewriter_llm_enabled", True)
        and getattr(runtime_cfg, "hyde_enabled", True)
        and getattr(runtime_cfg, "unified_cognitive_pass_enabled", True)
    )

    # 0. Multi-Turn Contextual Query Rewriting (+ optional Single-Pass HyDE)
    history_messages = messages[:-1] if len(messages) > 1 else []
    rewriter = get_query_rewriter()
    arewrite_kwargs: Dict[str, Any] = {
        "query": query,
        "history": history_messages,
        "data_source": str(data_source) if data_source else None,
    }
    try:
        rw_params = inspect.signature(rewriter.arewrite).parameters
        accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in rw_params.values())
        if accepts_var_kw or "include_hyde" in rw_params:
            arewrite_kwargs["include_hyde"] = want_unified_hyde
        if accepts_var_kw or "skip_llm_on_clear_short" in rw_params:
            arewrite_kwargs["skip_llm_on_clear_short"] = bool(
                metadata.get("enable_query_rewrite", True)
            )
    except (TypeError, ValueError):
        pass
    rewritten = await rewriter.arewrite(**arewrite_kwargs)

    # 0.5 Ephemeral HyDE Hypothesis Resolution (Retrieval-only; NEVER injected into state["context"])
    hyde_gen = get_hyde_generator()
    hyde_query = rewritten.standalone_query or query
    hyde_res: Any = None
    hyde_generator_fn: Any = None

    if (
        getattr(rewritten, "unified_pass", False)
        and getattr(rewritten, "hyde_document", None)
        and hasattr(hyde_gen, "adopt_unified_result")
    ):
        hyde_res = hyde_gen.adopt_unified_result(
            query=hyde_query,
            hyde_document=str(rewritten.hyde_document),
            primary_domain=rewritten.primary_domain,
            domains=rewritten.domains,
        )
    elif getattr(rewritten, "short_query_bypass", False) and hasattr(hyde_gen, "generate"):
        hyde_res = hyde_gen.generate(
            query=hyde_query,
            primary_domain=rewritten.primary_domain,
            domains=rewritten.domains,
            sub_queries=rewritten.sub_queries,
        )
    elif (
        want_unified_hyde
        and getattr(rewritten, "llm_fallback_triggered", False)
        and hasattr(hyde_gen, "generate_fallback")
    ):
        hyde_res = hyde_gen.generate_fallback(
            query=hyde_query,
            primary_domain=rewritten.primary_domain,
            domains=rewritten.domains,
            sub_queries=rewritten.sub_queries,
            fallback_triggered=True,
        )
    else:
        # Execute HyDE in parallel with Dense & BM25 inside HybridRetriever.aretrieve()
        async def _parallel_hyde() -> Optional[str]:
            nonlocal hyde_res
            hyde_res = await hyde_gen.agenerate(
                query=hyde_query,
                primary_domain=rewritten.primary_domain,
                domains=rewritten.domains,
                sub_queries=rewritten.sub_queries,
            )
            return getattr(hyde_res, "hyde_document", None)

        hyde_generator_fn = _parallel_hyde

    # 1. Vector / Hybrid Retriever Pass 1 (Async Parallel Dense || BM25 || HyDE)
    retriever = await asyncio.to_thread(get_hybrid_retriever, sample_kb_dir=sample_kb_dir)
    retrieve_kwargs: Dict[str, Any] = {
        "query": rewritten.standalone_query,
        "top_k": runtime_cfg.rag_top_k,
        "min_score": runtime_cfg.rag_min_score,
        "tenant_id": tenant_id,
        "user_department": user_department,
        "clearance_level": clearance_level,
        "sub_queries": rewritten.sub_queries,
        "primary_domain": rewritten.primary_domain,
        "domains": rewritten.domains,
        "domain_weights": rewritten.domain_weights,
    }
    for flag_key in ("use_bm25", "use_rerank", "use_parent_coalesce", "use_hyde"):
        if flag_key in metadata:
            retrieve_kwargs[flag_key] = bool(metadata[flag_key])
    if hyde_res is not None and getattr(hyde_res, "hyde_document", None):
        retrieve_kwargs["hyde_document"] = hyde_res.hyde_document
    elif hyde_generator_fn is not None and callable(getattr(retriever, "aretrieve", None)):
        retrieve_kwargs["hyde_generator_fn"] = hyde_generator_fn
    elif hyde_generator_fn is not None:
        doc_str = await hyde_generator_fn()
        if doc_str:
            retrieve_kwargs["hyde_document"] = doc_str

    docs = await _execute_hybrid_retrieval(retriever, retrieve_kwargs)
    if hyde_res is None:
        hyde_res = await hyde_gen.agenerate(
            query=hyde_query,
            primary_domain=rewritten.primary_domain,
            domains=rewritten.domains,
            sub_queries=rewritten.sub_queries,
        )

    formatted_context = [
        {
            "content": doc.page_content,
            "metadata": doc.metadata,
        }
        for doc in docs
    ]

    # 2. Graph RAG Topological Knowledge Graph Multi-hop Reasoning using rewritten standalone_query
    await asyncio.to_thread(
        _attach_graph_rag_context,
        formatted_context,
        graph_query=rewritten.standalone_query or query,
        fallback_query=query,
        tenant_id=tenant_id,
        user_department=user_department,
        clearance_level=clearance_level,
    )

    # Record server-side rewrite and sanitized HyDE diagnostics without clobbering existing metadata keys
    updated_metadata = {
        **metadata,
        "_retrieval_pass_1_done": True,
        "rewritten_query": rewritten.standalone_query,
        "sub_queries": list(rewritten.sub_queries),
        "detected_domains": list(rewritten.domains),
        "domain_weights": dict(rewritten.domain_weights),
        "rewrite_method": rewritten.rewrite_method,
        "short_query_bypass": bool(getattr(rewritten, "short_query_bypass", False)),
        "coreference_resolved": rewritten.coreference_resolved,
        "anchor_topic": rewritten.anchor_topic,
        "hyde_enabled": bool(runtime_cfg.hyde_enabled),
        "hyde_method": hyde_res.method,
        "hyde_domain": hyde_res.domain,
        "hyde_cache_hit": hyde_res.cache_hit,
        "hyde_latency_ms": hyde_res.latency_ms,
        "hyde_unified_pass": bool(getattr(hyde_res, "unified_pass", False)),
    }

    return {
        "context": formatted_context,
        "current_step": "retrieved",
        "retrieval_retry_count": retrieval_retry_count,
        "metadata": updated_metadata,
    }

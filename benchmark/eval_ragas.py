"""End-to-End Real RAG Evaluation Pipeline & 4-Group Ablation Benchmark Runner."""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import importlib
import inspect
import json
import logging
from pathlib import Path
import re
import sys
import time
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Set, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from langchain_core.documents import Document  # noqa: E402
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage  # noqa: E402
import httpx  # noqa: E402
from qdrant_client import QdrantClient  # noqa: E402

from backend.api.v1.chat_ws import strip_internal_answer_tags  # noqa: E402
from backend.core.config import settings  # noqa: E402
from backend.core.llm import get_eval_judge_llm  # noqa: E402
from backend.core.metrics import llm_token_total  # noqa: E402
import backend.core.runtime_config as runtime_config_module  # noqa: E402
from backend.core.runtime_config import (  # noqa: E402
    RuntimeConfigValues,
    get_runtime_config,
    resolve_active_engine_name,
)
from backend.graph.nodes.generate_node import (  # noqa: E402
    _is_low_confidence_context,
    generate_node,
    resolve_effective_min_score,
)
generate_node_module = importlib.import_module("backend.graph.nodes.generate_node")
from backend.graph.state import AgentState  # noqa: E402
import backend.rag.hyde as hyde_module  # noqa: E402
from backend.rag.hyde import get_hyde_generator  # noqa: E402
from backend.rag.loader import load_sample_kb_documents  # noqa: E402
from backend.rag.query_rewriter import get_query_rewriter  # noqa: E402
import backend.rag.retriever as retriever_module  # noqa: E402
from backend.rag.retriever import (  # noqa: E402
    HybridRetriever,
    Reranker,
    _ensure_chunk_citation_metadata,
    _tokenize_for_matching,
)
from backend.rag.splitter import split_documents  # noqa: E402
import backend.rag.vector_store as vector_store_module  # noqa: E402
from backend.rag.vector_store import (  # noqa: E402
    _extract_collection_vector_size,
    get_active_embedding_dimension,
    get_qdrant_client,
    reset_qdrant_client,
    upsert_documents,
)

logger = logging.getLogger("eval_ragas")
if not logger.handlers:
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] [%(levelname)s] %(message)s",
    )

DEFAULT_KB_DIR = PROJECT_ROOT / "docs" / "sample_kb"

VALID_CATEGORIES = frozenset(
    {"HR", "Procurement", "IT_Ops", "Finance", "Security", "CS", "Out_Of_Scope"}
)
VALID_TAGS = frozenset(
    {
        "single_turn",
        "multi_turn",
        "coreference",
        "ellipsis",
        "colloquial",
        "table_numeric",
        "excel",
        "pdf",
        "cross_domain",
        "refusal",
        "out_of_scope",
        "false_premise",
    }
)
REQUIRED_SAMPLE_KEYS = (
    "id",
    "category",
    "question",
    "history",
    "ground_truth",
    "expected_sources",
    "answerable",
    "tags",
)
FORBIDDEN_LEGACY_KEYS = ("answer", "contexts")
HARNESS_CONTAMINATION_TERMS = (
    "harness",
    "bootstrap mode",
    "development mode",
    "reviewer agent",
    "reviewscore",
    ".harness/runs/",
    "agents.md",
)

REFUSAL_PHRASES = (
    "未在知识库中检索到",
    "暂未在知识库中检索到",
    "暂无直接命中",
    "暂无直接依据",
    "超出当前企业知识库范围",
    "制度未提及",
    "无相关规定",
    "未查到相关规定",
    "知识库中未包含",
    "无法在当前知识库中找到",
)

_CLAUSE_SPLIT_RE = re.compile(r"[。！？；\n]+")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")
_ACRONYM_RE = re.compile(r"\b[A-Z]{2,}[A-Z0-9-]*\b")
_POLICY_AMOUNT_RE = re.compile(
    r"\d+(?:[.,]\d+)?\s*(?:元|天|工作日|小时|分钟|%|折|万|年|个月|次|美元|人民币)"
)
_QUOTED_ECHO_RE = re.compile(r"「[^」]*」")
_CITATION_LINE_RE = re.compile(r"(?m)^\s*【依据制度】.*$")
_BOILERPLATE_HEADER_RE = re.compile(
    r"^(?:根据企业权威制度（[^）]*）相关规定：|根据企业制度知识库检索结果：)\s*"
)
_LIST_PREFIX_RE = re.compile(r"^\s*(?:[-*]|\d+[.、)])\s*")
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

_JUDGE_SYSTEM_PROMPT = (
    "你是企业 RAG 质量评测裁判。请严格依据给定的检索证据(contexts)与参考标准(ground_truth)，"
    "对助手回答(answer)执行原子级 0/1 核验。\n"
    "输出必须是合法 JSON 对象，字段如下：\n"
    "{\n"
    '  "faithfulness_claims": [{"claim": "事实声明", "supported": 0 或 1}],\n'
    '  "relevancy_aspects": [{"aspect": "信息要点", "addressed": 0 或 1}]\n'
    "}\n"
    "判定规则：\n"
    "1. faithfulness_claims：将 answer 拆解为独立事实声明（忽略礼貌语与纯引用文件名）。"
    "仅当声明中的主体、条件、数字、部门或流程在 contexts 中有明确依据时标为 1，否则标为 0。"
    "若 answer 诚实说明知识库未检索到依据且未编造任何政策数字/规定，输出 "
    '[{"claim": "refusal_without_fabrication", "supported": 1}]。'
    "若 contexts 为空但 answer 陈述了具体规定或数字，必须标为 0。\n"
    "2. relevancy_aspects：依据 question 与 ground_truth 拆解必需回答要点，核对 answer 是否直接回应（0 或 1）。"
    "当 answerable=false 时，仅当 answer 明确拒答且未编造规定时标为 1，否则标为 0。\n"
    "严禁输出 JSON 以外的解释文字。"
)


@dataclass(frozen=True)
class AblationGroupConfig:
    """Configuration for a single RAG ablation experiment group."""

    group_id: str
    name: str
    label: str
    use_bm25: bool
    use_rerank: bool
    use_parent_coalesce: bool
    use_hyde: bool
    use_sub_queries: bool
    use_domains: bool


ABLATION_GROUPS: Dict[str, AblationGroupConfig] = {
    "G1": AblationGroupConfig(
        group_id="G1",
        name="dense_only",
        label="Dense Vector Only",
        use_bm25=False,
        use_rerank=False,
        use_parent_coalesce=False,
        use_hyde=False,
        use_sub_queries=False,
        use_domains=False,
    ),
    "G2": AblationGroupConfig(
        group_id="G2",
        name="dense_bm25_rrf",
        label="Dense + BM25 (RRF)",
        use_bm25=True,
        use_rerank=False,
        use_parent_coalesce=False,
        use_hyde=False,
        use_sub_queries=True,
        use_domains=False,
    ),
    "G3": AblationGroupConfig(
        group_id="G3",
        name="hybrid_rerank",
        label="Hybrid + HyDE + Rerank (Child Chunks)",
        use_bm25=True,
        use_rerank=True,
        use_parent_coalesce=False,
        use_hyde=True,
        use_sub_queries=True,
        use_domains=True,
    ),
    "G4": AblationGroupConfig(
        group_id="G4",
        name="full_system",
        label="Full System (Hybrid + HyDE + Rerank + Parent-Child)",
        use_bm25=True,
        use_rerank=True,
        use_parent_coalesce=True,
        use_hyde=True,
        use_sub_queries=True,
        use_domains=True,
    ),
}


@dataclass
class IndexEnvironment:
    """Lifecycle container for read-only Qdrant evaluation index probing."""

    index_mode: str
    qdrant_points_count: int
    cleanup: Callable[[], None]


def parse_group_selection(groups: Optional[Sequence[str] | str]) -> List[str]:
    """Normalizes and validates requested ablation group IDs (G1..G4)."""
    if groups is None:
        return ["G1", "G2", "G3", "G4"]
    raw_items = (
        [part.strip() for part in groups.split(",")]
        if isinstance(groups, str)
        else [str(part).strip() for part in groups]
    )
    selected: List[str] = []
    for item in raw_items:
        if not item:
            continue
        gid = item.upper()
        if gid not in ABLATION_GROUPS:
            raise ValueError(
                f"Unknown ablation group '{item}'. Expected subset of {list(ABLATION_GROUPS.keys())}."
            )
        if gid not in selected:
            selected.append(gid)
    if not selected:
        raise ValueError("At least one ablation group (G1..G4) must be selected.")
    return selected


def validate_dataset_payload(
    data: Any,
    *,
    enforce_golden_bounds: bool = False,
    kb_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Validates v2.0.0 benchmark dataset schema and optional golden distribution invariants."""
    if not isinstance(data, dict):
        raise ValueError("Dataset JSON root must be an object.")
    samples = data.get("samples")
    if not isinstance(samples, list) or not samples:
        raise ValueError("Evaluation dataset 'samples' list is empty or invalid.")

    known_kb_files: Set[str] = set()
    if kb_dir is not None and kb_dir.exists():
        known_kb_files = {
            p.name.lower() for p in kb_dir.rglob("*") if p.is_file() and not p.name.startswith(".")
        }

    seen_ids: Set[str] = set()
    multi_turn_count = 0
    table_numeric_count = 0
    unanswerable_count = 0

    for idx, sample in enumerate(samples):
        if not isinstance(sample, dict):
            raise ValueError(f"Sample at index {idx} must be an object.")
        for forbidden in FORBIDDEN_LEGACY_KEYS:
            if forbidden in sample:
                raise ValueError(
                    f"Sample '{sample.get('id', idx)}' carries forbidden legacy static field '{forbidden}'."
                )
        for key in REQUIRED_SAMPLE_KEYS:
            if key not in sample:
                raise ValueError(f"Sample at index {idx} is missing required field '{key}'.")

        sid = str(sample["id"]).strip()
        if not sid or sid in seen_ids:
            raise ValueError(f"Duplicate or empty sample id at index {idx}: '{sample.get('id')}'.")
        seen_ids.add(sid)

        category = sample["category"]
        if category not in VALID_CATEGORIES:
            raise ValueError(f"Sample '{sid}' has invalid category '{category}'.")

        question = sample["question"]
        ground_truth = sample["ground_truth"]
        if not isinstance(question, str) or not question.strip():
            raise ValueError(f"Sample '{sid}' must have a non-empty string 'question'.")
        if not isinstance(ground_truth, str) or not ground_truth.strip():
            raise ValueError(f"Sample '{sid}' must have a non-empty string 'ground_truth'.")

        answerable = sample["answerable"]
        if not isinstance(answerable, bool):
            raise ValueError(f"Sample '{sid}' field 'answerable' must be a boolean.")

        history = sample["history"]
        if not isinstance(history, list):
            raise ValueError(f"Sample '{sid}' field 'history' must be a list.")
        if history:
            for turn_idx, turn in enumerate(history):
                if not isinstance(turn, dict):
                    raise ValueError(f"Sample '{sid}' history[{turn_idx}] must be an object.")
                role = turn.get("role")
                content = turn.get("content")
                if role not in ("user", "assistant") or not isinstance(content, str) or not content.strip():
                    raise ValueError(
                        f"Sample '{sid}' history[{turn_idx}] must have role user|assistant and non-empty content."
                    )
                expected_role = "user" if turn_idx % 2 == 0 else "assistant"
                if role != expected_role:
                    raise ValueError(
                        f"Sample '{sid}' history[{turn_idx}] role must alternate starting with 'user'."
                    )
            if history[-1]["role"] != "assistant":
                raise ValueError(f"Sample '{sid}' non-empty history must end with an 'assistant' turn.")

        expected_sources = sample["expected_sources"]
        if not isinstance(expected_sources, list):
            raise ValueError(f"Sample '{sid}' field 'expected_sources' must be a list.")
        if answerable:
            if not expected_sources:
                raise ValueError(f"Answerable sample '{sid}' must specify non-empty 'expected_sources'.")
            for src_idx, src in enumerate(expected_sources):
                if not isinstance(src, dict):
                    raise ValueError(f"Sample '{sid}' expected_sources[{src_idx}] must be an object.")
                src_file = src.get("source_file")
                section = src.get("section")
                if not isinstance(src_file, str) or not src_file.strip():
                    raise ValueError(f"Sample '{sid}' expected_sources[{src_idx}] needs non-empty source_file.")
                if not isinstance(section, str):
                    raise ValueError(f"Sample '{sid}' expected_sources[{src_idx}] field 'section' must be str.")
                if known_kb_files and Path(src_file).name.lower() not in known_kb_files:
                    raise ValueError(
                        f"Sample '{sid}' expected source_file '{src_file}' does not exist in {kb_dir}."
                    )
        else:
            unanswerable_count += 1
            if expected_sources:
                raise ValueError(f"Unanswerable sample '{sid}' must have expected_sources == [].")

        tags = sample["tags"]
        if not isinstance(tags, list) or not tags or not all(isinstance(t, str) and t.strip() for t in tags):
            raise ValueError(f"Sample '{sid}' field 'tags' must be a non-empty list of strings.")
        unknown_tags = [t for t in tags if t not in VALID_TAGS]
        if unknown_tags:
            raise ValueError(f"Sample '{sid}' contains unsupported tags: {unknown_tags}")

        if len(history) >= 2:
            multi_turn_count += 1
        if "table_numeric" in tags:
            table_numeric_count += 1

        if enforce_golden_bounds:
            combined_text = f"{question} {ground_truth}".lower()
            for term in HARNESS_CONTAMINATION_TERMS:
                if term in combined_text:
                    raise ValueError(
                        f"Sample '{sid}' violates domain grounding: contains Harness term '{term}'."
                    )

    if enforce_golden_bounds:
        total = len(samples)
        if not (80 <= total <= 120):
            raise ValueError(f"Golden dataset size must be in [80, 120], got {total}.")
        refusal_ratio = unanswerable_count / total
        if not (0.15 <= refusal_ratio <= 0.25):
            raise ValueError(
                f"Golden dataset refusal ratio must be in [0.15, 0.25], got {refusal_ratio:.4f} ({unanswerable_count}/{total})."
            )
        if multi_turn_count < 12:
            raise ValueError(f"Golden dataset must include >= 12 multi-turn items, got {multi_turn_count}.")
        if table_numeric_count < 15:
            raise ValueError(
                f"Golden dataset must include >= 15 table_numeric items, got {table_numeric_count}."
            )

    return samples


def match_expected_source(doc: Document, exp: Dict[str, Any]) -> bool:
    """Checks whether a retrieved Document matches an expected source_file and optional section substring."""
    meta = getattr(doc, "metadata", None) or {}
    exp_file = Path(str(exp.get("source_file") or "")).name.lower()
    if not exp_file:
        return False
    doc_raw = meta.get("source_file") or meta.get("filename") or meta.get("source") or ""
    doc_file = Path(str(doc_raw)).name.lower()
    if doc_file != exp_file:
        return False

    exp_section = str(exp.get("section") or "").strip().lower()
    if not exp_section:
        return True
    haystack = (
        f"{meta.get('section_path', '')} "
        f"{meta.get('section_header', '')} "
        f"{meta.get('sheet', '')} "
        f"{str(getattr(doc, 'page_content', '') or '')[:300]}"
    ).lower()
    return exp_section in haystack


def compute_sample_retrieval_metrics(
    docs: Sequence[Document],
    expected_sources: Sequence[Dict[str, Any]],
    top_k: int = 5,
) -> Dict[str, float]:
    """Computes Hits@K, Recall@K, and MRR@K for a single answerable sample."""
    k = max(1, int(top_k))
    window = list(docs[:k])
    if not expected_sources or not window:
        return {"hits_at_k": 0.0, "recall_at_k": 0.0, "mrr_at_k": 0.0}

    matched_expected: Set[int] = set()
    first_matched_rank: Optional[int] = None

    for rank_idx, doc in enumerate(window, start=1):
        for exp_idx, exp in enumerate(expected_sources):
            if match_expected_source(doc, exp):
                matched_expected.add(exp_idx)
                if first_matched_rank is None:
                    first_matched_rank = rank_idx

    hits_at_k = 1.0 if first_matched_rank is not None else 0.0
    recall_at_k = len(matched_expected) / len(expected_sources)
    mrr_at_k = (1.0 / first_matched_rank) if first_matched_rank is not None else 0.0
    return {
        "hits_at_k": round(hits_at_k, 4),
        "recall_at_k": round(recall_at_k, 4),
        "mrr_at_k": round(mrr_at_k, 4),
    }


def _strip_refusal_boilerplate(answer: str) -> str:
    """Strips quoted query echoes, citation footers, and numbered advice bullets before number checks."""
    cleaned = _CITATION_LINE_RE.sub("", answer or "")
    cleaned = _QUOTED_ECHO_RE.sub("", cleaned)
    lines: List[str] = []
    for raw_line in cleaned.splitlines():
        line = _LIST_PREFIX_RE.sub("", raw_line.strip())
        if line:
            lines.append(line)
    return "\n".join(lines)


def is_refusal_response(answer: str, generator_provenance: str = "") -> bool:
    """Determines whether an assistant response represents an honest refusal without policy fabrication."""
    text = (answer or "").strip()
    if not text:
        return False
    stripped_for_amounts = _strip_refusal_boilerplate(text)
    has_concrete_policy_amounts = bool(_POLICY_AMOUNT_RE.search(stripped_for_amounts))

    if generator_provenance == "hard_refusal":
        return not has_concrete_policy_amounts

    has_refusal_phrase = any(phrase in text for phrase in REFUSAL_PHRASES)
    return has_refusal_phrase and not has_concrete_policy_amounts


def compute_refusal_metrics(outcomes: Sequence[Tuple[bool, bool]]) -> Dict[str, Any]:
    """Computes confusion matrix and refusal precision/recall/accuracy from (answerable, refused) pairs."""
    tp = sum(1 for answerable, refused in outcomes if not answerable and refused)
    fn = sum(1 for answerable, refused in outcomes if not answerable and not refused)
    fp = sum(1 for answerable, refused in outcomes if answerable and refused)
    tn = sum(1 for answerable, refused in outcomes if answerable and not refused)
    total = len(outcomes)

    refusal_accuracy = round((tp + tn) / total, 4) if total else 0.0
    unanswerable_refusal_recall = round(tp / (tp + fn), 4) if (tp + fn) else 0.0
    false_refusal_rate = round(fp / (fp + tn), 4) if (fp + tn) else 0.0
    refusal_precision = round(tp / (tp + fp), 4) if (tp + fp) else 0.0

    return {
        "confusion_matrix": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
        "refusal_accuracy": refusal_accuracy,
        "unanswerable_refusal_recall": unanswerable_refusal_recall,
        "false_refusal_rate": false_refusal_rate,
        "refusal_precision": refusal_precision,
    }


def _extract_normalized_numbers(text: str) -> List[str]:
    if not text:
        return []
    normalized = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    return _NUMBER_RE.findall(normalized)


def _extract_uppercase_acronyms(text: str) -> List[str]:
    if not text:
        return []
    return [tok for tok in _ACRONYM_RE.findall(text) if tok not in {"RAG", "CHAT", "TOOL"}]


def _split_atomic_clauses(text: str) -> List[str]:
    cleaned = _CITATION_LINE_RE.sub("", text or "")
    cleaned = _BOILERPLATE_HEADER_RE.sub("", cleaned.strip())
    cleaned = cleaned.replace("**", "")
    clauses: List[str] = []
    for raw in _CLAUSE_SPLIT_RE.split(cleaned):
        part = _LIST_PREFIX_RE.sub("", raw.strip())
        if not part:
            continue
        if _tokenize_for_matching(part):
            clauses.append(part)
    return clauses


def score_lexical_entailment_rubric(
    *,
    question: str,
    ground_truth: str,
    answer: str,
    contexts: Sequence[str],
    answerable: bool,
    generator_provenance: str = "",
) -> Dict[str, Any]:
    """Deterministic 0/1 atomic-claim entailment rubric fallback (ZERO constant score floors)."""
    clean_answer = strip_internal_answer_tags(answer or "")
    combined_context = "\n".join(c for c in contexts if isinstance(c, str) and c.strip())
    ctx_numbers = set(_extract_normalized_numbers(combined_context))
    ctx_acronyms = set(_extract_uppercase_acronyms(combined_context))
    ctx_tokens = set(_tokenize_for_matching(combined_context))
    q_numbers = set(_extract_normalized_numbers(question or ""))

    refused = is_refusal_response(clean_answer, generator_provenance)

    # 1. Faithfulness (0/1 atomic claim verdicts)
    faithfulness_claims: List[Dict[str, Any]] = []
    if refused:
        non_boilerplate_nums = _extract_normalized_numbers(_strip_refusal_boilerplate(clean_answer))
        fabricated = [n for n in non_boilerplate_nums if n not in ctx_numbers and n not in q_numbers]
        if fabricated:
            faithfulness_claims.append({"claim": "refusal_with_ungrounded_numbers", "supported": 0})
        else:
            faithfulness_claims.append({"claim": "refusal_without_fabrication", "supported": 1})
    elif not combined_context or not clean_answer:
        faithfulness_claims.append({"claim": "empty_context_or_answer", "supported": 0})
    else:
        clauses = _split_atomic_clauses(clean_answer)
        if not clauses:
            faithfulness_claims.append({"claim": "no_verifiable_claim", "supported": 0})
        for clause in clauses:
            c_nums = _extract_normalized_numbers(clause)
            c_acrs = _extract_uppercase_acronyms(clause)
            c_tokens = set(_tokenize_for_matching(clause))
            nums_ok = all(num in ctx_numbers for num in c_nums)
            acrs_ok = all(acr in ctx_acronyms for acr in c_acrs)
            overlap = (len(c_tokens & ctx_tokens) / len(c_tokens)) if c_tokens else 0.0
            verdict = 1 if (nums_ok and acrs_ok and overlap >= 0.55) else 0
            faithfulness_claims.append({"claim": clause[:120], "supported": verdict})

    faithfulness = (
        round(sum(c["supported"] for c in faithfulness_claims) / len(faithfulness_claims), 4)
        if faithfulness_claims
        else 0.0
    )

    # 2. Answer Relevancy (0/1 required aspect verdicts)
    relevancy_aspects: List[Dict[str, Any]] = []
    if not answerable:
        verdict = 1 if (refused and faithfulness > 0.0) else 0
        relevancy_aspects.append({"aspect": "honest_refusal_without_fabrication", "addressed": verdict})
    elif refused or not clean_answer:
        relevancy_aspects.append({"aspect": "false_refusal_or_empty_answer", "addressed": 0})
    else:
        ans_numbers = set(_extract_normalized_numbers(clean_answer))
        ans_tokens = set(_tokenize_for_matching(clean_answer))
        target_text = (ground_truth or "").strip() or (question or "").strip()
        aspects = _split_atomic_clauses(target_text)
        if not aspects:
            relevancy_aspects.append({"aspect": "no_reference_aspect", "addressed": 0})
        for aspect in aspects:
            a_nums = _extract_normalized_numbers(aspect)
            a_tokens = set(_tokenize_for_matching(aspect))
            nums_ok = all(num in ans_numbers for num in a_nums)
            coverage = (len(a_tokens & ans_tokens) / len(a_tokens)) if a_tokens else 0.0
            verdict = 1 if (nums_ok and coverage >= 0.45) else 0
            relevancy_aspects.append({"aspect": aspect[:120], "addressed": verdict})

    answer_relevance = (
        round(sum(a["addressed"] for a in relevancy_aspects) / len(relevancy_aspects), 4)
        if relevancy_aspects
        else 0.0
    )

    return {
        "faithfulness": faithfulness,
        "answer_relevance": answer_relevance,
        "faithfulness_claims": faithfulness_claims,
        "relevancy_aspects": relevancy_aspects,
        "judge_provenance": "lexical_entailment_fallback",
    }


def _coerce_binary_verdict(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (int, float)) and value in (0, 1):
        return int(value)
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if cleaned in ("1", "true", "yes"):
            return 1
        if cleaned in ("0", "false", "no"):
            return 0
    return None


def _parse_judge_rubric_json(raw_text: str) -> Optional[Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]]:
    cleaned = _THINK_BLOCK_RE.sub("", raw_text or "").strip()
    cleaned = _CODE_FENCE_RE.sub("", cleaned).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        payload = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None

    raw_f = payload.get("faithfulness_claims")
    raw_r = payload.get("relevancy_aspects")
    if not isinstance(raw_f, list) or not isinstance(raw_r, list):
        return None

    parsed_f: List[Dict[str, Any]] = []
    for item in raw_f:
        if not isinstance(item, dict):
            return None
        verdict = _coerce_binary_verdict(item.get("supported"))
        if verdict is None:
            return None
        parsed_f.append({"claim": str(item.get("claim") or "")[:160], "supported": verdict})

    parsed_r: List[Dict[str, Any]] = []
    for item in raw_r:
        if not isinstance(item, dict):
            return None
        verdict = _coerce_binary_verdict(item.get("addressed"))
        if verdict is None:
            return None
        parsed_r.append({"aspect": str(item.get("aspect") or "")[:160], "addressed": verdict})

    return parsed_f, parsed_r


async def score_sample_with_rubric(
    *,
    question: str,
    ground_truth: str,
    answer: str,
    contexts: Sequence[str],
    answerable: bool,
    generator_provenance: str = "",
    mode: str = "auto",
    timeout_sec: float = 15.0,
) -> Dict[str, Any]:
    """Scores a single sample via 0/1 atomic-claim rubric (LLM judge when available, else labelled fallback)."""
    clean_answer = strip_internal_answer_tags(answer or "")
    normalized_mode = (mode or "auto").strip().lower()

    judge_llm: Any = None
    if normalized_mode not in ("local_fallback", "offline"):
        try:
            judge_llm = get_eval_judge_llm(timeout_sec=timeout_sec, max_tokens=512)
        except Exception as exc:
            logger.warning("[EvalJudge] Unable to build eval judge LLM (%s); using lexical fallback.", exc)
            judge_llm = None

    if judge_llm is not None:
        async_client = getattr(judge_llm, "http_async_client", None)
        model_name = (
            getattr(judge_llm, "model_name", None)
            or getattr(judge_llm, "model", None)
            or get_runtime_config().llm_model
            or "eval_judge_llm"
        )
        ctx_block = "\n---\n".join(c[:1200] for c in contexts[:5]) if contexts else "(empty)"
        user_payload = (
            f"answerable: {str(answerable).lower()}\n"
            f"question: {question}\n"
            f"ground_truth: {ground_truth}\n"
            f"contexts:\n{ctx_block}\n\n"
            f"answer:\n{clean_answer}\n"
        )
        prompt_messages: List[BaseMessage] = [
            SystemMessage(content=_JUDGE_SYSTEM_PROMPT),
            HumanMessage(content=user_payload),
        ]
        try:
            response = await asyncio.wait_for(
                judge_llm.ainvoke(
                    prompt_messages,
                    config={"callbacks": [], "tags": ["internal_eval_judge"]},
                ),
                timeout=max(0.2, float(timeout_sec)),
            )
            raw_content = response.content if hasattr(response, "content") else response
            raw_str = raw_content if isinstance(raw_content, str) else str(raw_content)
            parsed = _parse_judge_rubric_json(raw_str)
            if parsed is not None:
                f_claims, r_aspects = parsed
                f_score = round(sum(c["supported"] for c in f_claims) / len(f_claims), 4) if f_claims else 0.0
                r_score = round(sum(a["addressed"] for a in r_aspects) / len(r_aspects), 4) if r_aspects else 0.0
                return {
                    "faithfulness": f_score,
                    "answer_relevance": r_score,
                    "faithfulness_claims": f_claims,
                    "relevancy_aspects": r_aspects,
                    "judge_provenance": f"llm:{model_name}",
                }
            logger.warning("[EvalJudge] Unparseable judge JSON; falling back to lexical_entailment_fallback.")
        except asyncio.TimeoutError:
            logger.warning(
                "[EvalJudge] LLM judge timed out after %.2fs; falling back to lexical_entailment_fallback.",
                timeout_sec,
            )
        except Exception as exc:
            logger.warning(
                "[EvalJudge] LLM judge failed (%s); falling back to lexical_entailment_fallback.",
                exc,
            )
        finally:
            if async_client is not None and hasattr(async_client, "aclose"):
                try:
                    await async_client.aclose()
                except Exception:
                    pass

    return score_lexical_entailment_rubric(
        question=question,
        ground_truth=ground_truth,
        answer=clean_answer,
        contexts=contexts,
        answerable=answerable,
        generator_provenance=generator_provenance,
    )


def _snapshot_local_fallback_tokens() -> float:
    """Reads total input+output tokens recorded for local-enterprise-agent-v1."""
    try:
        in_val = float(llm_token_total.labels(model="local-enterprise-agent-v1", type="input")._value.get())
        out_val = float(llm_token_total.labels(model="local-enterprise-agent-v1", type="output")._value.get())
        return in_val + out_val
    except Exception:
        return 0.0


def _build_ephemeral_memory_environment(kb_dir: Path, reason: str) -> IndexEnvironment:
    """Builds an isolated :memory: Qdrant index from docs/sample_kb when explicitly allowed."""
    mem_client = QdrantClient(":memory:")
    raw_docs = load_sample_kb_documents(kb_dir)
    chunks = _ensure_chunk_citation_metadata(split_documents(raw_docs)) if raw_docs else []
    if not chunks:
        raise RuntimeError(f"Cannot build ephemeral Qdrant index: no documents found under '{kb_dir}'.")
    upsert_documents(chunks, collection_name=settings.QDRANT_COLLECTION, client=mem_client)

    orig_vs_getter = vector_store_module.get_qdrant_client
    orig_ret_getter = retriever_module.get_qdrant_client

    vector_store_module._global_qdrant_client = mem_client
    vector_store_module._global_qdrant_mode = "in_memory"
    vector_store_module.get_qdrant_client = lambda *a, **kw: mem_client  # type: ignore[assignment]
    retriever_module.get_qdrant_client = lambda *a, **kw: mem_client  # type: ignore[assignment]

    def _cleanup() -> None:
        vector_store_module.get_qdrant_client = orig_vs_getter
        retriever_module.get_qdrant_client = orig_ret_getter
        try:
            mem_client.close()
        except Exception:
            pass
        reset_qdrant_client()

    return IndexEnvironment(
        index_mode=f"ephemeral_in_memory_rebuild (DEGRADED: {reason})",
        qdrant_points_count=len(chunks),
        cleanup=_cleanup,
    )


def _prepare_retrieval_environment(
    kb_dir: Path,
    allow_ephemeral_index: bool = False,
) -> IndexEnvironment:
    """Pre-flight read-only Qdrant probe; never deletes, recreates, or mutates production storage."""
    reset_qdrant_client()

    # 1. Probe remote Qdrant server first
    remote_exc: Optional[Exception] = None
    try:
        remote = QdrantClient(host=settings.QDRANT_HOST, port=settings.QDRANT_PORT, timeout=1.0)
        col_names = [c.name for c in remote.get_collections().collections]
        if settings.QDRANT_COLLECTION in col_names:
            points_count = int(remote.count(collection_name=settings.QDRANT_COLLECTION).count or 0)
            remote.close()
            if points_count > 0:
                get_qdrant_client()
                if vector_store_module._global_qdrant_mode == "remote_server":
                    return IndexEnvironment(
                        index_mode="remote_qdrant",
                        qdrant_points_count=points_count,
                        cleanup=reset_qdrant_client,
                    )
        else:
            remote.close()
    except Exception as exc:
        remote_exc = exc

    # 2. Probe local persistent storage strictly read-only
    storage_path = Path(settings.QDRANT_STORAGE_PATH)
    if not storage_path.exists():
        reason = f"Qdrant storage path '{storage_path}' missing (remote error: {remote_exc})"
        if allow_ephemeral_index:
            return _build_ephemeral_memory_environment(kb_dir, reason)
        raise RuntimeError(
            f"{reason}. Run knowledge ingestion first or pass --allow-ephemeral-index."
        )

    local_client: Optional[QdrantClient] = None
    try:
        local_client = QdrantClient(path=str(storage_path))
        col_names = [c.name for c in local_client.get_collections().collections]
        if settings.QDRANT_COLLECTION not in col_names:
            raise RuntimeError(
                f"Qdrant collection '{settings.QDRANT_COLLECTION}' not found in '{storage_path}'."
            )
        points_count = int(local_client.count(collection_name=settings.QDRANT_COLLECTION).count or 0)
        if points_count <= 0:
            raise RuntimeError(
                f"Qdrant collection '{settings.QDRANT_COLLECTION}' in '{storage_path}' has 0 points."
            )
        existing_dim = _extract_collection_vector_size(local_client, settings.QDRANT_COLLECTION)
        active_dim = get_active_embedding_dimension()
        if existing_dim is not None and int(existing_dim) != int(active_dim):
            raise RuntimeError(
                f"Qdrant vector dimension mismatch ({existing_dim} != {active_dim}) in '{storage_path}'."
            )
    except Exception as exc:
        if local_client is not None:
            try:
                local_client.close()
            except Exception:
                pass
        if allow_ephemeral_index:
            return _build_ephemeral_memory_environment(kb_dir, str(exc))
        raise RuntimeError(
            f"Cannot open local Qdrant index at '{storage_path}' in read-only mode ({exc}). "
            "Stop any running server holding the Qdrant portalocker lock (e.g., uvicorn/celery) "
            "or pass --allow-ephemeral-index for an isolated in-memory rebuild."
        ) from exc

    # Keep the verified local_client bound as singleton without re-opening disk storage
    vector_store_module._global_qdrant_client = local_client
    vector_store_module._global_qdrant_mode = "local_storage"
    return IndexEnvironment(
        index_mode="local_storage_readonly",
        qdrant_points_count=points_count,
        cleanup=reset_qdrant_client,
    )


@contextmanager
def _evaluation_mode_context(mode: str) -> Iterator[str]:
    """Normalizes evaluation mode and applies non-persistent in-memory override for local_fallback."""
    normalized = (mode or "auto").strip().lower()
    if normalized == "offline":
        logger.warning(
            "[Eval] '--mode offline' mapped to 'local_fallback' (real retrieval + local_fallback generation; "
            "static JSON scoring is removed)."
        )
        normalized = "local_fallback"
    if normalized not in ("auto", "live", "local_fallback"):
        raise ValueError(f"Unsupported mode '{mode}'. Choose from auto, live, local_fallback, offline.")

    if normalized != "local_fallback":
        yield normalized
        return

    base_cfg = get_runtime_config()
    forced_cfg = base_cfg.model_copy(
        update={
            "llm_provider": "local_fallback",
            "router_llm_enabled": False,
            "query_rewriter_llm_enabled": False,
        }
    )

    def _forced_get_runtime_config() -> RuntimeConfigValues:
        return forced_cfg

    patched_targets: List[Tuple[Any, Any]] = []
    candidate_modules = (
        runtime_config_module,
        generate_node_module,
        hyde_module,
        sys.modules[__name__],
    )
    for mod in candidate_modules:
        if hasattr(mod, "get_runtime_config"):
            patched_targets.append((mod, getattr(mod, "get_runtime_config")))
            setattr(mod, "get_runtime_config", _forced_get_runtime_config)
    try:
        yield normalized
    finally:
        for mod, orig_fn in patched_targets:
            setattr(mod, "get_runtime_config", orig_fn)


def _build_history_messages(history: Sequence[Dict[str, str]]) -> List[BaseMessage]:
    msgs: List[BaseMessage] = []
    for turn in history:
        role = turn.get("role")
        content = str(turn.get("content") or "")
        if role == "user":
            msgs.append(HumanMessage(content=content))
        elif role == "assistant":
            msgs.append(AIMessage(content=content))
    return msgs


class _LexicalFallbackReranker(Reranker):
    """Explicit degraded Reranker used only when --allow-rerank-fallback is enabled."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs["provider"] = "lexical_fallback"
        super().__init__(*args, **kwargs)


class RAGASEvaluator:
    """End-to-End Real RAG Pipeline & 4-Group Ablation Quality Evaluator."""

    def __init__(
        self,
        threshold: float = 0.90,
        recall_threshold: float = 0.88,
        refusal_threshold: float = 0.80,
        mode: str = "auto",
        strict_gate: bool = False,
        groups: Optional[Sequence[str] | str] = None,
        top_k: int = 5,
        limit: Optional[int] = None,
        concurrency: int = 4,
        timeout: float = 15.0,
        allow_ephemeral_index: bool = False,
        allow_rerank_fallback: bool = False,
        kb_dir: Optional[Path] = None,
    ) -> None:
        self.threshold = float(threshold)
        self.recall_threshold = float(recall_threshold)
        self.refusal_threshold = float(refusal_threshold)
        self.mode = (mode or "auto").strip().lower()
        self.strict_gate = bool(strict_gate)
        self.selected_groups = parse_group_selection(groups)
        self.top_k = max(1, int(top_k))
        self.limit = int(limit) if limit is not None and int(limit) > 0 else None
        self.concurrency = max(1, int(concurrency))
        self.timeout = max(0.2, float(timeout))
        self.allow_ephemeral_index = bool(allow_ephemeral_index)
        self.allow_rerank_fallback = bool(allow_rerank_fallback)
        self.kb_dir = Path(kb_dir) if kb_dir is not None else DEFAULT_KB_DIR

    def load_dataset(
        self,
        dataset_path: str,
        *,
        enforce_golden_bounds: bool = False,
    ) -> List[Dict[str, Any]]:
        """Loads and validates benchmark dataset from JSON file."""
        path = Path(dataset_path)
        if not path.exists():
            raise FileNotFoundError(f"Benchmark dataset file not found: {dataset_path}")
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        samples = validate_dataset_payload(
            data,
            enforce_golden_bounds=enforce_golden_bounds,
            kb_dir=self.kb_dir if enforce_golden_bounds else None,
        )
        if self.limit is not None:
            return samples[: self.limit]
        return samples

    async def _evaluate_single_sample(
        self,
        sample: Dict[str, Any],
        idx: int,
        group: AblationGroupConfig,
        retriever: HybridRetriever,
        effective_mode: str,
        rerank_fallback_state: Dict[str, Any],
        rerank_lock: asyncio.Lock,
    ) -> Dict[str, Any]:
        started = time.perf_counter()
        question = str(sample["question"])
        ground_truth = str(sample["ground_truth"])
        answerable = bool(sample["answerable"])
        category = str(sample["category"])
        sample_id = str(sample["id"])
        expected_sources = list(sample.get("expected_sources") or [])
        history_msgs = _build_history_messages(sample.get("history") or [])

        # (a) Multi-turn Query Rewriting
        rewriter = get_query_rewriter()
        rewritten = await rewriter.arewrite(query=question, history=history_msgs, include_hyde=False)
        standalone_query = rewritten.standalone_query or question

        # (b) Optional HyDE Generation
        hyde_doc: Optional[str] = None
        runtime_cfg = get_runtime_config()
        if group.use_hyde and getattr(runtime_cfg, "hyde_enabled", True):
            hyde_gen = get_hyde_generator()
            hyde_res = await hyde_gen.agenerate(
                query=standalone_query,
                primary_domain=rewritten.primary_domain if group.use_domains else None,
                domains=rewritten.domains if group.use_domains else None,
                sub_queries=rewritten.sub_queries if group.use_sub_queries else None,
            )
            hyde_doc = hyde_res.hyde_document or None

        # (c) Real Retrieval with Group Ablation Flags (and explicit rerank fallback guard)
        retrieve_kwargs: Dict[str, Any] = {
            "query": standalone_query,
            "top_k": self.top_k,
            "min_score": runtime_cfg.rag_min_score,
            "sub_queries": rewritten.sub_queries if group.use_sub_queries else None,
            "primary_domain": rewritten.primary_domain if group.use_domains else None,
            "domains": rewritten.domains if group.use_domains else None,
            "domain_weights": rewritten.domain_weights if group.use_domains else None,
            "hyde_document": hyde_doc if group.use_hyde else None,
            "use_bm25": group.use_bm25,
            "use_rerank": group.use_rerank,
            "use_parent_coalesce": group.use_parent_coalesce,
            "use_hyde": group.use_hyde,
        }

        async def _call_retrieve() -> List[Document]:
            try:
                sig_params = inspect.signature(retriever.retrieve).parameters
                accepts_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values())
                filtered_kwargs = {
                    k: v for k, v in retrieve_kwargs.items() if accepts_kw or k in sig_params
                }
            except (TypeError, ValueError):
                filtered_kwargs = retrieve_kwargs

            max_attempts = 4
            for attempt in range(max_attempts):
                try:
                    return await asyncio.to_thread(retriever.retrieve, **filtered_kwargs)
                except Exception as exc:
                    is_transient = isinstance(
                        exc,
                        (httpx.TransportError, httpx.TimeoutException, ConnectionError, TimeoutError),
                    ) or (
                        isinstance(exc, httpx.HTTPStatusError)
                        and exc.response.status_code in (429, 500, 502, 503, 504)
                    )
                    if not is_transient and isinstance(exc, RuntimeError):
                        err_lower = str(exc).lower()
                        if "no neural rerank backend available" in err_lower and any(
                            tok in err_lower
                            for tok in (
                                "connecterror",
                                "eof occurred",
                                "readtimeout",
                                "connecttimeout",
                                "remoteprotocolerror",
                                "timed out",
                                "connection reset",
                                "502",
                                "503",
                                "504",
                                "429",
                            )
                        ):
                            is_transient = True
                    if not is_transient or attempt >= max_attempts - 1:
                        raise
                    delay = 0.8 * (attempt + 1)
                    logger.warning(
                        "[Eval] Transient network error during retrieval (%s %s, attempt %d/%d): %s; retrying in %.1fs",
                        group.group_id,
                        sample_id,
                        attempt + 1,
                        max_attempts,
                        exc,
                        delay,
                    )
                    await asyncio.sleep(delay)
            return []

        try:
            docs = await _call_retrieve()
        except RuntimeError as exc:
            if not group.use_rerank or "No neural rerank backend available" not in str(exc):
                raise
            if not self.allow_rerank_fallback:
                raise RuntimeError(
                    f"Neural reranker unavailable during {group.group_id} ({exc}). "
                    "Configure RERANK_API_KEY / local BGE reranker or pass --allow-rerank-fallback."
                ) from exc
            async with rerank_lock:
                if not rerank_fallback_state["active"]:
                    rerank_fallback_state["active"] = True
                    rerank_fallback_state["reason"] = str(exc)
                    setattr(retriever_module, "Reranker", _LexicalFallbackReranker)
            docs = await _call_retrieve()

        # Determine reranker provenance honestly
        if not group.use_rerank:
            reranker_prov = "disabled"
        elif rerank_fallback_state["active"]:
            reranker_prov = f"lexical_fallback (DEGRADED: {rerank_fallback_state['reason']})"
        else:
            rerank_modes = [str((d.metadata or {}).get("rerank_mode") or "") for d in docs if d.metadata]
            rerank_models = [str((d.metadata or {}).get("rerank_model") or "") for d in docs if d.metadata]
            mode_val = next((m for m in rerank_modes if m), "unknown")
            model_val = next((m for m in rerank_models if m), runtime_cfg.rerank_model)
            if mode_val == "lexical_fallback":
                reranker_prov = "lexical_fallback (DEGRADED: non_neural_active)"
            else:
                reranker_prov = f"{mode_val}:{model_val}"

        # (d) Retrieval Metrics (answerable samples)
        retrieval_metrics = (
            compute_sample_retrieval_metrics(docs, expected_sources, top_k=self.top_k)
            if answerable
            else {"hits_at_k": 0.0, "recall_at_k": 0.0, "mrr_at_k": 0.0}
        )

        # (e) Generation Path via real generate_node
        context_payload: List[Dict[str, Any]] = [
            {"content": d.page_content, "metadata": dict(d.metadata or {})} for d in docs
        ]
        effective_min_score = resolve_effective_min_score(runtime_cfg)
        is_hard_refusal = _is_low_confidence_context(context_payload, min_score=effective_min_score)

        state: AgentState = {
            "messages": [*history_msgs, HumanMessage(content=question)],
            "user_id": f"eval_{group.group_id}_{sample_id}",
            "session_id": f"eval_session_{group.group_id}_{sample_id}",
            "intent": "retrieve",
            "context": context_payload,
            "metadata": {},
        }
        tokens_before = _snapshot_local_fallback_tokens()
        gen_result = await generate_node(state)
        tokens_after = _snapshot_local_fallback_tokens()

        ai_msgs = gen_result.get("messages") or []
        raw_answer = str(getattr(ai_msgs[-1], "content", "") or "") if ai_msgs else ""
        clean_answer = strip_internal_answer_tags(raw_answer)

        active_engine = resolve_active_engine_name(runtime_cfg)
        if is_hard_refusal:
            generator_prov = "hard_refusal"
        elif (
            effective_mode == "local_fallback"
            or (tokens_after > tokens_before)
            or active_engine == "LocalEnterpriseChatModel"
        ):
            generator_prov = "local_fallback"
        else:
            generator_prov = f"live_llm:{runtime_cfg.llm_model or active_engine}"

        # (f) 0/1 Atomic-Claim Rubric Scoring
        context_strings = [
            f"{(d.metadata or {}).get('source_file', '')} {(d.metadata or {}).get('section_path', '')}\n{d.page_content}"
            for d in docs
        ]
        rubric = await score_sample_with_rubric(
            question=question,
            ground_truth=ground_truth,
            answer=clean_answer,
            contexts=context_strings,
            answerable=answerable,
            generator_provenance=generator_prov,
            mode=effective_mode,
            timeout_sec=self.timeout,
        )

        refused = is_refusal_response(clean_answer, generator_prov)
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)

        reasons: List[str] = []
        if answerable:
            if retrieval_metrics["hits_at_k"] == 0.0:
                reasons.append("missed_retrieval_top_k")
            if rubric["faithfulness"] < self.threshold:
                reasons.append("faithfulness_below_threshold")
            if refused:
                reasons.append("false_refusal")
        else:
            if not refused:
                reasons.append("missed_refusal_hallucination")
            if rubric["faithfulness"] < self.threshold:
                reasons.append("faithfulness_below_threshold")

        return {
            "sample_id": sample_id,
            "sample_index": idx,
            "category": category,
            "question": question,
            "answerable": answerable,
            "hits_at_k": retrieval_metrics["hits_at_k"],
            "recall_at_k": retrieval_metrics["recall_at_k"],
            "mrr_at_k": retrieval_metrics["mrr_at_k"],
            "faithfulness": rubric["faithfulness"],
            "answer_relevance": rubric["answer_relevance"],
            "refused": refused,
            "generator_provenance": generator_prov,
            "judge_provenance": rubric["judge_provenance"],
            "reranker_provenance": reranker_prov,
            "latency_ms": latency_ms,
            "reasons": reasons,
            "answer_excerpt": clean_answer[:220],
        }

    async def _run_group(
        self,
        group: AblationGroupConfig,
        samples: List[Dict[str, Any]],
        retriever: HybridRetriever,
        effective_mode: str,
        index_mode: str,
    ) -> Dict[str, Any]:
        semaphore = asyncio.Semaphore(self.concurrency)
        rerank_lock = asyncio.Lock()
        rerank_fallback_state: Dict[str, Any] = {"active": False, "reason": ""}
        orig_reranker_cls = retriever_module.Reranker

        async def _guarded(idx: int, sample: Dict[str, Any]) -> Dict[str, Any]:
            async with semaphore:
                return await self._evaluate_single_sample(
                    sample=sample,
                    idx=idx,
                    group=group,
                    retriever=retriever,
                    effective_mode=effective_mode,
                    rerank_fallback_state=rerank_fallback_state,
                    rerank_lock=rerank_lock,
                )

        try:
            tasks = [_guarded(idx, sample) for idx, sample in enumerate(samples)]
            per_sample = await asyncio.gather(*tasks)
        finally:
            setattr(retriever_module, "Reranker", orig_reranker_cls)

        answerable_rows = [r for r in per_sample if r["answerable"]]
        unanswerable_rows = [r for r in per_sample if not r["answerable"]]

        def _mean(vals: Sequence[float]) -> float:
            return round(sum(vals) / len(vals), 4) if vals else 0.0

        recall_at_k = _mean([r["recall_at_k"] for r in answerable_rows])
        mrr_at_k = _mean([r["mrr_at_k"] for r in answerable_rows])
        hits_at_k = _mean([r["hits_at_k"] for r in answerable_rows])

        faithfulness_score = _mean([r["faithfulness"] for r in per_sample])
        answer_relevance_score = _mean([r["answer_relevance"] for r in per_sample])

        refusal_stats = compute_refusal_metrics(
            [(r["answerable"], r["refused"]) for r in per_sample]
        )

        # Category breakdown
        categories = sorted({r["category"] for r in per_sample})
        category_breakdown: Dict[str, Dict[str, Any]] = {}
        for cat in categories:
            cat_rows = [r for r in per_sample if r["category"] == cat]
            cat_ans = [r for r in cat_rows if r["answerable"]]
            cat_refusal = compute_refusal_metrics([(r["answerable"], r["refused"]) for r in cat_rows])
            category_breakdown[cat] = {
                "count": len(cat_rows),
                "answerable_count": len(cat_ans),
                "recall_at_k": _mean([r["recall_at_k"] for r in cat_ans]),
                "mrr_at_k": _mean([r["mrr_at_k"] for r in cat_ans]),
                "hits_at_k": _mean([r["hits_at_k"] for r in cat_ans]),
                "faithfulness_score": _mean([r["faithfulness"] for r in cat_rows]),
                "answer_relevance_score": _mean([r["answer_relevance"] for r in cat_rows]),
                "refusal_accuracy": cat_refusal["refusal_accuracy"],
            }

        latencies = sorted(r["latency_ms"] for r in per_sample)
        p95_idx = min(len(latencies) - 1, int(round(0.95 * (len(latencies) - 1)))) if latencies else 0
        latency_avg = round(sum(latencies) / len(latencies), 2) if latencies else 0.0
        latency_p95 = round(latencies[p95_idx], 2) if latencies else 0.0

        bad_cases = [
            {
                "sample_id": r["sample_id"],
                "sample_index": r["sample_index"],
                "category": r["category"],
                "question": r["question"],
                "answerable": r["answerable"],
                "hits_at_k": r["hits_at_k"],
                "recall_at_k": r["recall_at_k"],
                "mrr_at_k": r["mrr_at_k"],
                "faithfulness": r["faithfulness"],
                "answer_relevance": r["answer_relevance"],
                "refused": r["refused"],
                "generator_provenance": r["generator_provenance"],
                "judge_provenance": r["judge_provenance"],
                "reasons": r["reasons"],
                "reason": "; ".join(r["reasons"]),
                "answer_excerpt": r["answer_excerpt"],
            }
            for r in per_sample
            if r["reasons"]
        ]

        gen_counts = dict(Counter(r["generator_provenance"] for r in per_sample))
        judge_counts = dict(Counter(r["judge_provenance"] for r in per_sample))
        rerank_counts = dict(Counter(r["reranker_provenance"] for r in per_sample))

        return {
            "group_id": group.group_id,
            "name": group.name,
            "label": group.label,
            "flags": {
                "use_bm25": group.use_bm25,
                "use_rerank": group.use_rerank,
                "use_parent_coalesce": group.use_parent_coalesce,
                "use_hyde": group.use_hyde,
                "use_sub_queries": group.use_sub_queries,
                "use_domains": group.use_domains,
            },
            "total_samples": len(per_sample),
            "answerable_samples": len(answerable_rows),
            "unanswerable_samples": len(unanswerable_rows),
            "top_k": self.top_k,
            "recall_at_k": recall_at_k,
            "mrr_at_k": mrr_at_k,
            "hits_at_k": hits_at_k,
            "recall_at_5": recall_at_k,
            "mrr_at_5": mrr_at_k,
            "hits_at_5": hits_at_k,
            "context_recall_score": recall_at_k,
            "faithfulness_score": faithfulness_score,
            "answer_relevance_score": answer_relevance_score,
            **refusal_stats,
            "category_breakdown": category_breakdown,
            "provenance": {
                "index_mode": index_mode,
                "reranker": rerank_counts,
                "generator": gen_counts,
                "judge": judge_counts,
            },
            "latency_ms_avg": latency_avg,
            "latency_ms_p95": latency_p95,
            "bad_cases": bad_cases,
            "sample_results": per_sample,
        }

    def generate_markdown_report(
        self,
        report: Dict[str, Any],
        output_path: str = "benchmark/evaluation_report.md",
    ) -> None:
        """Generates a clean zero-emoji Markdown evaluation & ablation report."""
        gate_label = "PASSED" if report["passed_gate"] else "BLOCKED"
        primary_gid = report["primary_group"]
        primary = report["groups"][primary_gid]
        prov = report["provenance"]
        top_k = report.get("top_k", 5)

        def _fmt_counts(counts: Dict[str, Any]) -> str:
            if not counts:
                return "none"
            return ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))

        lines: List[str] = [
            "# RAG End-to-End Evaluation & 4-Group Ablation Report",
            "",
            f"- **Evaluation Date**: `{report['timestamp']}`",
            f"- **Dataset**: `{report['dataset_path']}` (`{report['total_samples']}` samples)",
            f"- **Execution Mode**: `{report['mode']}`",
            f"- **Primary Gate Group**: `{primary_gid}` (`{primary['name']}`)",
            f"- **Pipeline Gate Status**: `{gate_label}` (strict_gate=`{report['strict_gate']}`)",
            "",
            "## 1. Execution Provenance",
            "",
            f"- **Index Mode**: `{prov['index_mode']}` (`{prov['qdrant_points_count']}` Qdrant points)",
            f"- **Embedding Model**: `{prov['embedding_model']}`",
            f"- **LLM Config**: provider=`{prov['llm_provider']}`, model=`{prov['llm_model']}`",
            f"- **Reranker Provenance**: `{_fmt_counts(prov['reranker'])}`",
            f"- **Generator Breakdown**: `{_fmt_counts(prov['generator_breakdown'])}`",
            f"- **Judge Breakdown**: `{_fmt_counts(prov['judge_breakdown'])}`",
            "",
            f"## 2. Ablation Experiment Comparison (`top_k={top_k}`)",
            "",
            f"| Group | Variant | BM25 | Rerank | Parent-Child | HyDE | Recall@{top_k} | MRR@{top_k} | Hits@{top_k} | Faithfulness | Answer Relevancy | Refusal Accuracy | Avg Latency (ms) |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]

        for gid in self.selected_groups:
            grp = report["groups"][gid]
            fl = grp["flags"]
            lines.append(
                f"| `{gid}` | {grp['name']} | "
                f"{'Y' if fl['use_bm25'] else 'N'} | "
                f"{'Y' if fl['use_rerank'] else 'N'} | "
                f"{'Y' if fl['use_parent_coalesce'] else 'N'} | "
                f"{'Y' if fl['use_hyde'] else 'N'} | "
                f"{grp['recall_at_k']:.4f} | {grp['mrr_at_k']:.4f} | {grp['hits_at_k']:.4f} | "
                f"{grp['faithfulness_score']:.4f} | {grp['answer_relevance_score']:.4f} | "
                f"{grp['refusal_accuracy']:.4f} | {grp['latency_ms_avg']:.1f} |"
            )

        f_status = "PASS" if report["faithfulness_score"] >= report["threshold"] else "FAIL"
        r_status = "PASS" if report["recall_at_5"] >= report["recall_threshold"] else "FAIL"
        ref_status = "PASS" if report["refusal_accuracy"] >= report["refusal_threshold"] else "FAIL"
        cm = primary["confusion_matrix"]

        lines.extend(
            [
                "",
                f"## 3. Primary Scorecard & Gate Status (`{primary_gid}`)",
                "",
                "| Metric | Score | Threshold Requirement | Status |",
                "| :--- | :---: | :---: | :---: |",
                f"| **Faithfulness (0/1 Rubric)** | **{report['faithfulness_score']:.4f}** | >= {report['threshold']:.2f} | {f_status} |",
                f"| **Retrieval Recall@{top_k}** | **{report['recall_at_5']:.4f}** | >= {report['recall_threshold']:.2f} | {r_status} |",
                f"| **Refusal Accuracy** | **{report['refusal_accuracy']:.4f}** | >= {report['refusal_threshold']:.2f} | {ref_status} |",
                f"| **Retrieval MRR@{top_k}** | {report['mrr_at_5']:.4f} | Diagnostic | INFO |",
                f"| **Retrieval Hits@{top_k}** | {report['hits_at_5']:.4f} | Diagnostic | INFO |",
                f"| **Answer Relevancy (0/1 Rubric)** | {report['answer_relevance_score']:.4f} | Diagnostic | INFO |",
                f"| **Unanswerable Refusal Recall** | {report['unanswerable_refusal_recall']:.4f} | Diagnostic | INFO |",
                f"| **False Refusal Rate** | {report['false_refusal_rate']:.4f} | Diagnostic | INFO |",
                "",
                f"- **Refusal Confusion Matrix**: `TP={cm['tp']}, FP={cm['fp']}, TN={cm['tn']}, FN={cm['fn']}`",
                "",
                f"## 4. Per-Category Breakdown (`{primary_gid}`)",
                "",
                f"| Category | Count | Answerable | Recall@{top_k} | MRR@{top_k} | Hits@{top_k} | Faithfulness | Answer Relevancy | Refusal Accuracy |",
                "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
            ]
        )

        for cat, stats in primary["category_breakdown"].items():
            lines.append(
                f"| {cat} | {stats['count']} | {stats['answerable_count']} | "
                f"{stats['recall_at_k']:.4f} | {stats['mrr_at_k']:.4f} | {stats['hits_at_k']:.4f} | "
                f"{stats['faithfulness_score']:.4f} | {stats['answer_relevance_score']:.4f} | "
                f"{stats['refusal_accuracy']:.4f} |"
            )

        bad_cases = report.get("bad_cases") or []
        lines.extend(
            [
                "",
                f"## 5. Bad Cases Analysis ({len(bad_cases)} detected in `{primary_gid}`)",
                "",
            ]
        )
        if not bad_cases:
            lines.append("_No bad cases detected in primary group._")
        else:
            for item in bad_cases[:20]:
                q_safe = str(item["question"]).replace("`", "'")
                lines.append(
                    f"- **{item['sample_id']}** [{item['category']}] (`{q_safe}`): "
                    f"Hits@{top_k}={item['hits_at_k']:.2f}, Faithfulness={item['faithfulness']:.4f}, "
                    f"Refused={item['refused']}, Gen={item['generator_provenance']}, "
                    f"Judge={item['judge_provenance']} -> `{item['reason']}`"
                )
            if len(bad_cases) > 20:
                lines.append(f"- _... and {len(bad_cases) - 20} additional bad cases._")

        out_path = Path(output_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        logger.info("Markdown evaluation report written to %s", out_path)

    async def arun(
        self,
        dataset_path: str,
        report_md_path: Optional[str] = "benchmark/evaluation_report.md",
        *,
        enforce_golden_bounds: bool = False,
    ) -> Dict[str, Any]:
        """Executes end-to-end retrieval + generation + rubric evaluation asynchronously."""
        samples = self.load_dataset(
            dataset_path,
            enforce_golden_bounds=enforce_golden_bounds,
        )
        logger.info(
            "Loaded %d benchmark samples from %s (groups=%s, top_k=%d)",
            len(samples),
            dataset_path,
            ",".join(self.selected_groups),
            self.top_k,
        )

        with ExitStack() as stack:
            effective_mode = stack.enter_context(_evaluation_mode_context(self.mode))
            index_env = _prepare_retrieval_environment(
                kb_dir=self.kb_dir,
                allow_ephemeral_index=self.allow_ephemeral_index,
            )
            stack.callback(index_env.cleanup)

            retriever = HybridRetriever(
                sample_kb_dir=self.kb_dir,
                sync_to_qdrant=False,
                include_uploaded_data=False,
                sync_catalog=True,
            )

            group_reports: Dict[str, Dict[str, Any]] = {}
            for gid in self.selected_groups:
                grp_cfg = ABLATION_GROUPS[gid]
                logger.info("Running ablation group %s (%s)...", gid, grp_cfg.name)
                grp_report = await self._run_group(
                    group=grp_cfg,
                    samples=samples,
                    retriever=retriever,
                    effective_mode=effective_mode,
                    index_mode=index_env.index_mode,
                )
                group_reports[gid] = grp_report
                logger.info(
                    "  [%s] Recall@%d=%.4f MRR@%d=%.4f Hits@%d=%.4f Faithfulness=%.4f Relevancy=%.4f RefusalAcc=%.4f BadCases=%d",
                    gid,
                    self.top_k,
                    grp_report["recall_at_k"],
                    self.top_k,
                    grp_report["mrr_at_k"],
                    self.top_k,
                    grp_report["hits_at_k"],
                    grp_report["faithfulness_score"],
                    grp_report["answer_relevance_score"],
                    grp_report["refusal_accuracy"],
                    len(grp_report["bad_cases"]),
                )
            runtime_cfg = get_runtime_config()

        primary_gid = "G4" if "G4" in group_reports else self.selected_groups[-1]
        primary = group_reports[primary_gid]
        faithfulness = primary["faithfulness_score"]
        recall_score = primary["recall_at_k"]
        refusal_acc = primary["refusal_accuracy"]

        if self.strict_gate:
            passed = (
                (faithfulness >= self.threshold)
                and (recall_score >= self.recall_threshold)
                and (refusal_acc >= self.refusal_threshold)
            )
        else:
            passed = faithfulness >= self.threshold

        agg_reranker: Counter[str] = Counter()
        agg_generator: Counter[str] = Counter()
        agg_judge: Counter[str] = Counter()
        for grp in group_reports.values():
            agg_reranker.update(grp["provenance"]["reranker"])
            agg_generator.update(grp["provenance"]["generator"])
            agg_judge.update(grp["provenance"]["judge"])

        report: Dict[str, Any] = {
            "dataset_path": str(dataset_path),
            "mode": effective_mode,
            "primary_group": primary_gid,
            "top_k": self.top_k,
            "total_samples": len(samples),
            "faithfulness_score": faithfulness,
            "answer_relevance_score": primary["answer_relevance_score"],
            "context_recall_score": recall_score,
            "recall_at_5": recall_score,
            "mrr_at_5": primary["mrr_at_k"],
            "hits_at_5": primary["hits_at_k"],
            "recall_at_k": recall_score,
            "mrr_at_k": primary["mrr_at_k"],
            "hits_at_k": primary["hits_at_k"],
            "refusal_accuracy": refusal_acc,
            "unanswerable_refusal_recall": primary["unanswerable_refusal_recall"],
            "false_refusal_rate": primary["false_refusal_rate"],
            "refusal_precision": primary["refusal_precision"],
            "threshold": self.threshold,
            "recall_threshold": self.recall_threshold,
            "refusal_threshold": self.refusal_threshold,
            "strict_gate": self.strict_gate,
            "passed_gate": passed,
            "bad_cases": primary["bad_cases"],
            "groups": group_reports,
            "provenance": {
                "index_mode": index_env.index_mode,
                "qdrant_points_count": index_env.qdrant_points_count,
                "embedding_model": settings.EMBEDDING_MODEL,
                "llm_provider": runtime_cfg.llm_provider,
                "llm_model": runtime_cfg.llm_model,
                "reranker": dict(agg_reranker),
                "generator_breakdown": dict(agg_generator),
                "judge_breakdown": dict(agg_judge),
            },
            "ablation_configs": {gid: asdict(ABLATION_GROUPS[gid]) for gid in self.selected_groups},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

        if report_md_path:
            self.generate_markdown_report(report, report_md_path)

        if not passed:
            logger.error(
                "[GATE BLOCKED] Faithfulness=%.4f (min %.2f), Recall@%d=%.4f (min %.2f), RefusalAcc=%.4f (min %.2f)",
                faithfulness,
                self.threshold,
                self.top_k,
                recall_score,
                self.recall_threshold,
                refusal_acc,
                self.refusal_threshold,
            )
        else:
            logger.info("[GATE PASSED] Evaluation passed configured quality thresholds.")

        return report

    def run(
        self,
        dataset_path: str,
        report_md_path: Optional[str] = "benchmark/evaluation_report.md",
        *,
        enforce_golden_bounds: bool = False,
    ) -> Dict[str, Any]:
        """Synchronous wrapper executing the end-to-end async evaluation pipeline."""
        return asyncio.run(
            self.arun(
                dataset_path=dataset_path,
                report_md_path=report_md_path,
                enforce_golden_bounds=enforce_golden_bounds,
            )
        )


def run_evaluation(
    dataset_path: str = "benchmark/test-dataset.json",
    mode: str = "auto",
    threshold: float = 0.90,
    recall_threshold: float = 0.88,
    refusal_threshold: float = 0.80,
    strict_gate: bool = False,
    groups: Optional[Sequence[str] | str] = None,
    top_k: int = 5,
    limit: Optional[int] = None,
    concurrency: int = 4,
    timeout: float = 15.0,
    allow_ephemeral_index: bool = False,
    allow_rerank_fallback: bool = False,
    report_md_path: Optional[str] = "benchmark/evaluation_report.md",
    kb_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Reusable Python API entrypoint for running the end-to-end RAG evaluation pipeline."""
    evaluator = RAGASEvaluator(
        threshold=threshold,
        recall_threshold=recall_threshold,
        refusal_threshold=refusal_threshold,
        mode=mode,
        strict_gate=strict_gate,
        groups=groups,
        top_k=top_k,
        limit=limit,
        concurrency=concurrency,
        timeout=timeout,
        allow_ephemeral_index=allow_ephemeral_index,
        allow_rerank_fallback=allow_rerank_fallback,
        kb_dir=kb_dir,
    )
    return evaluator.run(dataset_path=dataset_path, report_md_path=report_md_path)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="End-to-End Real RAG Evaluation Pipeline & 4-Group Ablation Runner"
    )
    parser.add_argument(
        "--dataset",
        type=str,
        default="benchmark/test-dataset.json",
        help="Path to benchmark dataset JSON",
    )
    parser.add_argument(
        "--mode",
        type=str,
        default="auto",
        choices=["auto", "live", "local_fallback", "offline"],
        help="Execution mode (auto, live, or local_fallback; offline aliases local_fallback)",
    )
    parser.add_argument(
        "--groups",
        type=str,
        default="G1,G2,G3,G4",
        help="Comma-separated ablation groups to run (subset of G1,G2,G3,G4)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional sample limit for quick smoke evaluation",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=4,
        help="Maximum concurrent sample evaluations per group",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=15.0,
        help="Per-call LLM judge timeout in seconds",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=5,
        help="Retrieval cutoff K for Recall@K / MRR@K / Hits@K",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.90,
        help="Faithfulness minimum threshold",
    )
    parser.add_argument(
        "--recall-threshold",
        type=float,
        default=0.88,
        help="Retrieval Recall@K minimum threshold",
    )
    parser.add_argument(
        "--refusal-threshold",
        type=float,
        default=0.80,
        help="Refusal Accuracy minimum threshold",
    )
    parser.add_argument(
        "--strict-gate",
        action="store_true",
        help="Require Faithfulness, Recall@K, and Refusal Accuracy thresholds to pass",
    )
    parser.add_argument(
        "--allow-ephemeral-index",
        action="store_true",
        help="Allow isolated in-memory Qdrant rebuild if production Qdrant is locked/missing",
    )
    parser.add_argument(
        "--allow-rerank-fallback",
        action="store_true",
        help="Allow explicit degraded lexical_fallback reranker when neural rerankers are unavailable",
    )
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        help="Optional path to output evaluation report JSON",
    )
    parser.add_argument(
        "--report-md",
        type=str,
        default="benchmark/evaluation_report.md",
        help="Path to output markdown evaluation report",
    )
    parser.add_argument(
        "--no-exit",
        action="store_true",
        help="Do not exit with code 1 when quality gate fails",
    )
    return parser


def main() -> None:
    parser = build_arg_parser()
    args = parser.parse_args()

    evaluator = RAGASEvaluator(
        threshold=args.threshold,
        recall_threshold=args.recall_threshold,
        refusal_threshold=args.refusal_threshold,
        mode=args.mode,
        strict_gate=args.strict_gate,
        groups=args.groups,
        top_k=args.top_k,
        limit=args.limit,
        concurrency=args.concurrency,
        timeout=args.timeout,
        allow_ephemeral_index=args.allow_ephemeral_index,
        allow_rerank_fallback=args.allow_rerank_fallback,
    )
    report = evaluator.run(args.dataset, args.report_md)

    if args.output:
        out_json = Path(args.output)
        out_json.parent.mkdir(parents=True, exist_ok=True)
        with out_json.open("w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
        logger.info("JSON report written to %s", out_json)

    if not report["passed_gate"] and not args.no_exit:
        sys.exit(1)


if __name__ == "__main__":
    main()

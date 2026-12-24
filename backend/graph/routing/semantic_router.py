"""Tier 1.5 semantic intent router, multi-engine threshold profiles, and clarify templates."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
import math
from pathlib import Path
import re
import threading
import time
from typing import Any, Literal, Mapping, Optional, Sequence
import unicodedata

from backend.graph.routing.calibration import lookup_calibrated_confidence
from backend.graph.routing.embedding_index import (
    abuild_or_get_embedding_index,
    clear_embedding_index_cache,
)
from backend.rag import embeddings as embeddings_mod

logger = logging.getLogger(__name__)

EXEMPLARS_PATH = Path(__file__).resolve().parent / "exemplars.json"
THRESHOLDS_PATH = Path(__file__).resolve().parent / "thresholds.json"
CLARIFY_ROUTE_MARKER = "为了更准确地协助您，想先确认一下："
DEFAULT_CLARIFY_OPTIONS: tuple[str, str] = ("查询企业制度与规章", "提交报修或运维工单")

# Exact 20-label contract aligned with router_node.VALID_TOOL_HINTS and schema.TOOL_ALLOWED_ARGS
LABEL_METADATA: dict[str, tuple[str, Optional[str], str]] = {
    "agent": ("agent", None, "多步骤复杂任务处理"),
    "approval": ("approval", None, "发起大额审批申请"),
    "chat": ("chat", None, "日常对话与通用咨询"),
    "retrieve": ("retrieve", None, "查询企业制度与规章"),
    "tool:apply_attendance_correction": ("tool", "apply_attendance_correction", "办理考勤补卡申请"),
    "tool:apply_customer_refund": ("tool", "apply_customer_refund", "办理客户退款与赔付申请"),
    "tool:apply_finance_special_request": (
        "tool",
        "apply_finance_special_request",
        "提交财务特批或发票业务申请",
    ),
    "tool:apply_hr_workflow": ("tool", "apply_hr_workflow", "办理人事证明与专项手续"),
    "tool:apply_leave": ("tool", "apply_leave", "提交请假与休假申请"),
    "tool:create_purchase": ("tool", "create_purchase", "申请小额物品采购"),
    "tool:create_ticket": ("tool", "create_ticket", "提交报修或运维工单"),
    "tool:grant_system_permission": ("tool", "grant_system_permission", "申请系统账号与权限开通"),
    "tool:query_employee": ("tool", "query_employee", "查询同事通讯录与部门信息"),
    "tool:query_inventory": ("tool", "query_inventory", "查询设备与物料实时库存"),
    "tool:request_it_asset": ("tool", "request_it_asset", "申请办公设备与软件资产"),
    "tool:search_knowledge_base": ("tool", "search_knowledge_base", "定向检索内部知识库"),
    "tool:send_email": ("tool", "send_email", "发送业务通知邮件"),
    "tool:submit_procurement_service": (
        "tool",
        "submit_procurement_service",
        "办理供应商与采购配套服务",
    ),
    "tool:submit_reimbursement": ("tool", "submit_reimbursement", "提交费用报销申请"),
    "tool:submit_security_compliance": (
        "tool",
        "submit_security_compliance",
        "提交信息安全与合规申报",
    ),
}

_ASCII_OR_TAG_RE = re.compile(r"[A-Za-z_:]")
_EMOJI_RANGE_RE = re.compile(r"[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0000FE0F\U0000200D]")

_ROUTER_LOCK = threading.RLock()
_EXEMPLARS_CACHE: dict[tuple[str, str], dict[str, list[str]]] = {}
_THRESHOLDS_CACHE: dict[tuple[str, str], dict[str, Any]] = {}
_WARNED_PROFILE_KEYS: set[tuple[str, str]] = set()


@dataclass(frozen=True)
class SemanticDecision:
    """Output decision returned by ``aroute_semantic``."""

    status: Literal["hit", "ambiguous", "miss"]
    label: Optional[str]
    intent: Optional[str]
    tool_hint: Optional[str]
    s1: float
    s2: float
    margin: float
    calibrated_confidence: float
    top3_labels: tuple[str, ...]
    top3_zh_labels: tuple[str, ...]
    engine_fingerprint: str
    latency_ms: float

    @property
    def band(self) -> Literal["hit", "ambiguous", "miss"]:
        return self.status

    @property
    def score(self) -> float:
        return self.s1

    @property
    def candidates(self) -> tuple[str, ...]:
        return self.top3_labels

    def to_shadow_dict(self) -> dict[str, Any]:
        """Serialize decision into an internal JSON-safe shadow telemetry payload."""
        return {
            "status": self.status,
            "label": self.label,
            "intent": self.intent,
            "tool_hint": self.tool_hint,
            "s1": round(float(self.s1), 6),
            "s2": round(float(self.s2), 6),
            "margin": round(float(self.margin), 6),
            "calibrated_confidence": round(float(self.calibrated_confidence), 6),
            "top3_labels": list(self.top3_labels),
            "top3_zh_labels": list(self.top3_zh_labels),
            "engine_fingerprint": self.engine_fingerprint,
            "latency_ms": round(float(self.latency_ms), 3),
        }


def compute_exemplars_sha256(path: Path | str = EXEMPLARS_PATH) -> str:
    """Compute SHA-256 hex digest of an exemplars JSON file."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _compute_file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_exemplars(path: Path | str = EXEMPLARS_PATH) -> dict[str, list[str]]:
    """Load and cache exemplars JSON mapping ``{label: [utterance, ...]}``."""
    resolved = Path(path).resolve()
    sha = _compute_file_sha256(resolved)
    cache_key = (str(resolved), sha)

    with _ROUTER_LOCK:
        cached = _EXEMPLARS_CACHE.get(cache_key)
        if cached is not None:
            return {k: list(v) for k, v in cached.items()}

    raw = json.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise ValueError(f"Exemplars file must be a JSON object: {resolved}")

    cleaned: dict[str, list[str]] = {}
    for label, values in sorted(raw.items()):
        if not isinstance(label, str) or not isinstance(values, list):
            raise ValueError(f"Invalid exemplar entry for label {label!r} in {resolved}")
        entries = [str(item).strip() for item in values if isinstance(item, str) and item.strip()]
        if entries:
            cleaned[label] = entries

    with _ROUTER_LOCK:
        _EXEMPLARS_CACHE[cache_key] = cleaned
    return {k: list(v) for k, v in cleaned.items()}


def _load_thresholds_file(path: Path | str) -> dict[str, Any]:
    resolved = Path(path).resolve()
    sha = _compute_file_sha256(resolved)
    cache_key = (str(resolved), sha)

    with _ROUTER_LOCK:
        cached = _THRESHOLDS_CACHE.get(cache_key)
        if cached is not None:
            return cached

    raw = json.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise ValueError(f"Thresholds file must be a JSON object: {resolved}")
    parsed = dict(raw)

    with _ROUTER_LOCK:
        _THRESHOLDS_CACHE[cache_key] = parsed
    return parsed


def _warn_once(fingerprint: str, reason: str, message: str, *args: Any) -> None:
    key = (fingerprint, reason)
    with _ROUTER_LOCK:
        if key in _WARNED_PROFILE_KEYS:
            return
        _WARNED_PROFILE_KEYS.add(key)
    logger.warning(message, *args)


def _resolve_matching_profile(
    thresholds_data: Mapping[str, Any],
    *,
    engine_info: Mapping[str, Any],
    exemplars_sha256: str,
) -> Optional[Mapping[str, Any]]:
    fingerprint = str(engine_info.get("fingerprint") or "").strip()
    provider = str(engine_info.get("provider") or "").strip()
    dim = int(engine_info.get("dimension") or 0)

    profiles = thresholds_data.get("profiles")
    if not isinstance(profiles, Mapping):
        _warn_once(
            fingerprint,
            "missing_profiles",
            "[SemanticRouter] thresholds.json missing 'profiles' map; failing open for fp=%s",
            fingerprint,
        )
        return None

    profile = profiles.get(fingerprint)
    if not isinstance(profile, Mapping):
        _warn_once(
            fingerprint,
            "missing_profile",
            "[SemanticRouter] No calibrated profile for engine fp=%s; failing open to Tier 2.",
            fingerprint,
        )
        return None

    if str(profile.get("exemplars_sha256") or "") != exemplars_sha256:
        _warn_once(
            fingerprint,
            "sha_mismatch",
            "[SemanticRouter] exemplars_sha256 mismatch for fp=%s (profile stale); failing open.",
            fingerprint,
        )
        return None

    if str(profile.get("embedding_engine") or "") != provider:
        _warn_once(
            fingerprint,
            "engine_mismatch",
            "[SemanticRouter] embedding_engine mismatch for fp=%s; failing open.",
            fingerprint,
        )
        return None

    try:
        profile_dim = int(profile.get("embedding_dim", -1))
        tau_hi = float(profile["tau_hi"])
        tau_lo = float(profile["tau_lo"])
        delta = float(profile["delta"])
    except (KeyError, TypeError, ValueError):
        _warn_once(
            fingerprint,
            "invalid_params",
            "[SemanticRouter] Invalid threshold parameters for fp=%s; failing open.",
            fingerprint,
        )
        return None

    if profile_dim != dim:
        _warn_once(
            fingerprint,
            "dim_mismatch",
            "[SemanticRouter] embedding_dim mismatch for fp=%s (profile=%d active=%d); failing open.",
            fingerprint,
            profile_dim,
            dim,
        )
        return None

    if not (math.isfinite(tau_hi) and math.isfinite(tau_lo) and math.isfinite(delta)):
        _warn_once(
            fingerprint,
            "nonfinite_params",
            "[SemanticRouter] Non-finite thresholds for fp=%s; failing open.",
            fingerprint,
        )
        return None

    return profile


def _contains_disallowed_clarify_chars(text: str) -> bool:
    if _ASCII_OR_TAG_RE.search(text) or _EMOJI_RANGE_RE.search(text):
        return True
    for ch in text:
        if unicodedata.category(ch) == "So":
            return True
    return False


def resolve_label_zh(label: str) -> str:
    """Resolve a label key to a clean Chinese display string, or empty string if unsafe."""
    if not isinstance(label, str):
        return ""
    cleaned = label.strip()
    if not cleaned:
        return ""
    if cleaned in LABEL_METADATA:
        return LABEL_METADATA[cleaned][2]
    if _contains_disallowed_clarify_chars(cleaned):
        return ""
    return cleaned


def build_clarify_route_reply(candidates: Optional[Sequence[str]]) -> str:
    """Render a deterministic Chinese clarification reply with at most 2 safe options."""
    options: list[str] = []
    seen: set[str] = set()

    for raw in candidates or ():
        zh = resolve_label_zh(str(raw))
        if not zh or zh in seen or _contains_disallowed_clarify_chars(zh):
            continue
        seen.add(zh)
        options.append(zh)
        if len(options) >= 2:
            break

    if not options:
        options = list(DEFAULT_CLARIFY_OPTIONS)

    if len(options) == 1:
        return (
            f"{CLARIFY_ROUTE_MARKER}您是想{options[0]}吗？"
            "如果是其他需求，也可以直接告诉我具体想办理的事项。"
        )
    return (
        f"{CLARIFY_ROUTE_MARKER}您是想{options[0]}，还是{options[1]}？"
        "如果都不是，您可以补充一点具体背景，我来继续协助您。"
    )


def is_clarify_route_message(content: Any) -> bool:
    """Return True if an assistant message contains the deterministic clarify-route marker."""
    return isinstance(content, str) and CLARIFY_ROUTE_MARKER in content


def reset_semantic_router_cache() -> None:
    """Clear all semantic router caches, warning deduplication state, and embedding index."""
    with _ROUTER_LOCK:
        _EXEMPLARS_CACHE.clear()
        _THRESHOLDS_CACHE.clear()
        _WARNED_PROFILE_KEYS.clear()
    clear_embedding_index_cache()


async def aroute_semantic(
    query: str,
    *,
    history_hint: str = "",
    exemplars_path: Path | str = EXEMPLARS_PATH,
    thresholds_path: Path | str = THRESHOLDS_PATH,
) -> Optional[SemanticDecision]:
    """Classify a query against cached exemplars using the active embedding engine.

    Fails open by returning ``None`` on missing/mismatched profiles, embedding errors,
    empty queries, or malformed vectors.
    """
    t0 = time.perf_counter()
    cleaned_query = (query or "").strip()
    if not cleaned_query:
        return None

    hint = (history_hint or "").strip()
    embed_input = f"{cleaned_query}\n{hint[:160]}" if hint else cleaned_query

    try:
        ex_path = Path(exemplars_path)
        th_path = Path(thresholds_path)
        if not ex_path.exists() or not th_path.exists():
            logger.warning(
                "[SemanticRouter] Missing routing artifact (exemplars=%s thresholds=%s).",
                ex_path.exists(),
                th_path.exists(),
            )
            return None
        exemplars_sha = compute_exemplars_sha256(ex_path)
        exemplars = load_exemplars(ex_path)
        thresholds_data = _load_thresholds_file(th_path)
    except Exception as exc:
        logger.warning("[SemanticRouter] Failed to load artifacts: %s", exc)
        return None

    try:
        engine_info = embeddings_mod.get_embedding_engine_info()
        fingerprint = str(engine_info.get("fingerprint") or "").strip()
        engine_dim = int(engine_info.get("dimension") or 0)
    except Exception as exc:
        logger.warning("[SemanticRouter] Embedding engine unavailable: %s", exc)
        return None

    if not fingerprint or engine_dim <= 0:
        logger.warning("[SemanticRouter] Invalid embedding engine info: %r", engine_info)
        return None

    profile = _resolve_matching_profile(
        thresholds_data,
        engine_info=engine_info,
        exemplars_sha256=exemplars_sha,
    )
    if profile is None:
        return None

    index = await abuild_or_get_embedding_index(
        exemplars,
        content_sha256=exemplars_sha,
    )
    if index is None:
        return None

    try:
        query_vec = await embeddings_mod.aget_embedding(embed_input)
    except Exception as exc:
        logger.warning("[SemanticRouter] Failed to embed query: %s", exc)
        return None

    if not query_vec or len(query_vec) != index.dimension:
        logger.warning(
            "[SemanticRouter] Invalid query embedding dimension: got=%d expected=%d",
            len(query_vec) if query_vec else 0,
            index.dimension,
        )
        return None

    scores = index.score_labels_top_mean(query_vec, per_label_k=3, top_labels=5)
    if not scores:
        return None

    top1 = scores[0]
    s1 = float(top1.score)
    s2 = float(scores[1].score) if len(scores) > 1 else 0.0
    margin = s1 - s2

    tau_hi = float(profile["tau_hi"])
    tau_lo = float(profile["tau_lo"])
    delta = float(profile["delta"])

    status: Literal["hit", "ambiguous", "miss"]
    if s1 >= tau_hi and margin >= delta:
        status = "hit"
    elif s1 < tau_lo:
        status = "miss"
    else:
        status = "ambiguous"

    meta = LABEL_METADATA.get(top1.label)
    if meta is None:
        logger.warning("[SemanticRouter] Unknown top label %r; demoting hit.", top1.label)
        intent: Optional[str] = None
        tool_hint: Optional[str] = None
        if status == "hit":
            status = "ambiguous"
    else:
        intent, tool_hint, _ = meta

    raw_buckets = profile.get("confidence_buckets")
    all_buckets = raw_buckets if isinstance(raw_buckets, list) else []
    raw_hit_buckets = profile.get("hit_confidence_buckets")
    hit_buckets = raw_hit_buckets if isinstance(raw_hit_buckets, list) else []
    active_buckets = hit_buckets if (status == "hit" and hit_buckets) else all_buckets
    calibrated_conf = lookup_calibrated_confidence(s1, active_buckets, fallback=0.5)

    top3_labels = tuple(item.label for item in scores[:3])
    top3_zh_labels = tuple(
        zh for lbl in top3_labels if (zh := resolve_label_zh(lbl))
    )
    latency_ms = (time.perf_counter() - t0) * 1000.0

    return SemanticDecision(
        status=status,
        label=top1.label,
        intent=intent,
        tool_hint=tool_hint,
        s1=s1,
        s2=s2,
        margin=margin,
        calibrated_confidence=calibrated_conf,
        top3_labels=top3_labels,
        top3_zh_labels=top3_zh_labels,
        engine_fingerprint=fingerprint,
        latency_ms=latency_ms,
    )
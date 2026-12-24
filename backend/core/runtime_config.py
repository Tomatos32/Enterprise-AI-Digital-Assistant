"""Runtime Configuration Manager for Admin-Controlled LLM & LangGraph Node Policies.

Provides thread-safe reading, validated hot-updating, baseline reset,
and JSON persistence for whitelisted runtime parameters while strictly
preventing exposure or tampering of sensitive secrets (LLM_API_KEY, SECRET_KEY).
"""

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import threading
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator

from backend.core.config import settings

logger = logging.getLogger(__name__)

LLMProviderType = Literal["auto", "openai", "deepseek", "vllm", "ollama", "local_fallback"]
RerankProviderType = Literal["auto", "siliconflow", "local", "lexical_fallback"]
RerankDeviceType = Literal["auto", "cuda", "cpu"]
SemanticScorerType = Literal["knn", "head", "blend"]

WHITELIST_KEYS = (
    "llm_provider",
    "llm_model",
    "llm_api_base",
    "llm_thinking",
    "llm_temperature",
    "llm_max_tokens",
    "rag_top_k",
    "rag_min_score",
    "rerank_provider",
    "rerank_model",
    "rerank_api_base",
    "rerank_top_k",
    "rerank_min_score",
    "rerank_max_chunks_per_doc",
    "rerank_overlap_tokens",
    "rerank_local_device",
    "system_prompt_instruction",
    "router_llm_enabled",
    "router_llm_timeout",
    "semantic_router_enabled",
    "semantic_router_shadow",
    "router_clarify_enabled",
    "router_head_version",
    "router_rules_disabled",
    "router_semantic_scorer",
    "router_hard_case_capture_enabled",
    "query_rewriter_llm_enabled",
    "query_rewriter_llm_timeout",
    "slot_extractor_llm_enabled",
    "slot_extractor_llm_timeout",
    "hyde_enabled",
    "hyde_llm_timeout",
    "unified_cognitive_pass_enabled",
    "tool_retrieval_enabled",
    "tool_retrieval_k",
    "tool_retrieval_min_tools",
)

# Persisted under gitignored <repo_root>/logs/ directory regardless of working directory
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
RUNTIME_CONFIG_PATH = _PROJECT_ROOT / "logs" / "runtime_config.json"

_LOCK = threading.RLock()
_ALLOWED_PROVIDERS = ("auto", "openai", "deepseek", "vllm", "ollama", "local_fallback")
_ALLOWED_RERANK_PROVIDERS = ("auto", "siliconflow", "local", "lexical_fallback")
_ALLOWED_RERANK_DEVICES = ("auto", "cuda", "cpu")
_ALLOWED_SEMANTIC_SCORERS = ("knn", "head", "blend")

_INITIAL_MIN_SCORE = max(0.0, min(1.0, float(getattr(settings, "RERANK_MIN_SCORE", 0.16))))

# Capture immutable startup baseline from settings
_BASELINE: Dict[str, Any] = {
    "llm_provider": settings.LLM_PROVIDER if settings.LLM_PROVIDER in _ALLOWED_PROVIDERS else "auto",
    "llm_model": (settings.LLM_MODEL or "deepseek-chat").strip() or "deepseek-chat",
    "llm_api_base": settings.LLM_API_BASE.strip().rstrip("/") if settings.LLM_API_BASE and settings.LLM_API_BASE.strip() else None,
    "llm_thinking": bool(settings.LLM_THINKING),
    "llm_temperature": float(settings.LLM_TEMPERATURE),
    "llm_max_tokens": int(settings.LLM_MAX_TOKENS),
    "rag_top_k": 3,
    "rag_min_score": _INITIAL_MIN_SCORE,
    "rerank_provider": (
        settings.RERANK_PROVIDER
        if getattr(settings, "RERANK_PROVIDER", "auto") in _ALLOWED_RERANK_PROVIDERS
        else "auto"
    ),
    "rerank_model": (getattr(settings, "RERANK_MODEL", None) or "BAAI/bge-reranker-v2-m3").strip() or "BAAI/bge-reranker-v2-m3",
    "rerank_api_base": (
        settings.RERANK_API_BASE.strip().rstrip("/")
        if isinstance(settings.RERANK_API_BASE, str) and settings.RERANK_API_BASE.strip()
        else None
    ),
    "rerank_top_k": max(1, min(20, int(getattr(settings, "RERANK_TOP_K", 5)))),
    "rerank_min_score": _INITIAL_MIN_SCORE,
    "rerank_max_chunks_per_doc": max(1, min(16, int(getattr(settings, "RERANK_MAX_CHUNKS_PER_DOC", 4)))),
    "rerank_overlap_tokens": max(0, min(512, int(getattr(settings, "RERANK_OVERLAP_TOKENS", 80)))),
    "rerank_local_device": (
        settings.RERANK_LOCAL_DEVICE
        if getattr(settings, "RERANK_LOCAL_DEVICE", "auto") in _ALLOWED_RERANK_DEVICES
        else "auto"
    ),
    "system_prompt_instruction": "",
    "router_llm_enabled": bool(getattr(settings, "ROUTER_LLM_ENABLED", True)),
    "router_llm_timeout": float(getattr(settings, "ROUTER_LLM_TIMEOUT", 5.0)),
    "semantic_router_enabled": bool(getattr(settings, "SEMANTIC_ROUTER_ENABLED", False)),
    "semantic_router_shadow": bool(getattr(settings, "SEMANTIC_ROUTER_SHADOW", True)),
    "router_clarify_enabled": bool(getattr(settings, "ROUTER_CLARIFY_ENABLED", False)),
    "router_head_version": str(getattr(settings, "ROUTER_HEAD_VERSION", "") or "").strip(),
    "router_rules_disabled": str(getattr(settings, "ROUTER_RULES_DISABLED", "") or "").strip(),
    "router_semantic_scorer": (
        settings.ROUTER_SEMANTIC_SCORER
        if getattr(settings, "ROUTER_SEMANTIC_SCORER", "knn") in _ALLOWED_SEMANTIC_SCORERS
        else "knn"
    ),
    "router_hard_case_capture_enabled": bool(
        getattr(settings, "ROUTER_HARD_CASE_CAPTURE_ENABLED", True)
    ),
    "query_rewriter_llm_enabled": bool(getattr(settings, "QUERY_REWRITER_LLM_ENABLED", True)),
    "query_rewriter_llm_timeout": float(getattr(settings, "QUERY_REWRITER_LLM_TIMEOUT", 5.0)),
    "slot_extractor_llm_enabled": bool(getattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True)),
    "slot_extractor_llm_timeout": float(getattr(settings, "SLOT_EXTRACTOR_LLM_TIMEOUT", 5.0)),
    "hyde_enabled": bool(getattr(settings, "HYDE_ENABLED", True)),
    "hyde_llm_timeout": float(getattr(settings, "HYDE_LLM_TIMEOUT", 5.0)),
    "unified_cognitive_pass_enabled": bool(getattr(settings, "UNIFIED_COGNITIVE_PASS_ENABLED", True)),
    "tool_retrieval_enabled": bool(getattr(settings, "TOOL_RETRIEVAL_ENABLED", False)),
    "tool_retrieval_k": max(1, min(20, int(getattr(settings, "TOOL_RETRIEVAL_K", 6)))),
    "tool_retrieval_min_tools": max(1, min(100, int(getattr(settings, "TOOL_RETRIEVAL_MIN_TOOLS", 12)))),
}
_BASELINE_API_KEY: Optional[str] = settings.LLM_API_KEY
_BASELINE_RERANK_API_KEY: Optional[str] = getattr(settings, "RERANK_API_KEY", None)


class RuntimeConfigValues(BaseModel):
    """Validated runtime parameter snapshot."""

    llm_provider: LLMProviderType = "auto"
    llm_model: str = Field(default="deepseek-chat", min_length=1, max_length=120)
    llm_api_base: Optional[str] = Field(default=None, max_length=300)
    llm_thinking: bool = False
    llm_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    llm_max_tokens: int = Field(default=4096, ge=128, le=16384)
    rag_top_k: int = Field(default=3, ge=1, le=20)
    rag_min_score: float = Field(default=0.16, ge=0.0, le=1.0, allow_inf_nan=False)
    rerank_provider: RerankProviderType = "auto"
    rerank_model: str = Field(default="BAAI/bge-reranker-v2-m3", min_length=1, max_length=160)
    rerank_api_base: Optional[str] = Field(default=None, max_length=300)
    rerank_top_k: int = Field(default=5, ge=1, le=20)
    rerank_min_score: float = Field(default=0.16, ge=0.0, le=1.0, allow_inf_nan=False)
    rerank_max_chunks_per_doc: int = Field(default=4, ge=1, le=16)
    rerank_overlap_tokens: int = Field(default=80, ge=0, le=512)
    rerank_local_device: RerankDeviceType = "auto"
    system_prompt_instruction: str = Field(default="", max_length=2000)
    router_llm_enabled: bool = True
    router_llm_timeout: float = Field(default=5.0, ge=0.2, le=15.0, allow_inf_nan=False)
    semantic_router_enabled: bool = False
    semantic_router_shadow: bool = True
    router_clarify_enabled: bool = False
    router_head_version: str = Field(default="", max_length=64)
    router_rules_disabled: str = Field(default="", max_length=1000)
    router_semantic_scorer: SemanticScorerType = "knn"
    router_hard_case_capture_enabled: bool = True
    query_rewriter_llm_enabled: bool = True
    query_rewriter_llm_timeout: float = Field(default=5.0, ge=0.2, le=15.0, allow_inf_nan=False)
    slot_extractor_llm_enabled: bool = True
    slot_extractor_llm_timeout: float = Field(default=5.0, ge=0.2, le=15.0, allow_inf_nan=False)
    hyde_enabled: bool = True
    hyde_llm_timeout: float = Field(default=5.0, ge=0.2, le=15.0, allow_inf_nan=False)
    unified_cognitive_pass_enabled: bool = True
    tool_retrieval_enabled: bool = False
    tool_retrieval_k: int = Field(default=6, ge=1, le=20)
    tool_retrieval_min_tools: int = Field(default=12, ge=1, le=100)

    @field_validator("llm_api_base", "rerank_api_base")
    @classmethod
    def validate_api_base(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if not (cleaned.startswith("http://") or cleaned.startswith("https://")):
            raise ValueError("API_BASE 必须以 http:// 或 https:// 开头")
        return cleaned.rstrip("/")

    @field_validator("llm_model", "rerank_model")
    @classmethod
    def validate_model_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("模型名称不能为空")
        return cleaned

    @field_validator("system_prompt_instruction")
    @classmethod
    def normalize_instruction(cls, value: str) -> str:
        return value.strip() if value else ""

    @field_validator("router_head_version", "router_rules_disabled")
    @classmethod
    def normalize_router_strings(cls, value: str) -> str:
        return value.strip() if value else ""


class _RuntimeMeta:
    updated_at: Optional[str] = None
    updated_by: Optional[str] = None
    rag_top_k: int = _BASELINE["rag_top_k"]
    rag_min_score: float = _BASELINE["rag_min_score"]
    system_prompt_instruction: str = _BASELINE["system_prompt_instruction"]


_META = _RuntimeMeta()


def mask_secret(secret: Optional[str]) -> str:
    """Returns a non-reversible masked representation of an API key."""
    if not secret or not secret.strip():
        return "未配置"
    cleaned = secret.strip()
    if len(cleaned) <= 8:
        return "**** (已配置)"
    return f"{cleaned[:3]}****{cleaned[-4:]}"


def _sync_to_settings(cfg: RuntimeConfigValues) -> None:
    """Propagates whitelisted configuration values onto the live Settings singleton."""
    settings.LLM_PROVIDER = cfg.llm_provider
    settings.LLM_MODEL = cfg.llm_model
    settings.LLM_API_BASE = cfg.llm_api_base
    settings.LLM_THINKING = cfg.llm_thinking
    settings.LLM_TEMPERATURE = cfg.llm_temperature
    settings.LLM_MAX_TOKENS = cfg.llm_max_tokens
    settings.RERANK_PROVIDER = cfg.rerank_provider
    settings.RERANK_MODEL = cfg.rerank_model
    settings.RERANK_API_BASE = cfg.rerank_api_base
    settings.RERANK_TOP_K = cfg.rerank_top_k
    settings.RERANK_MIN_SCORE = cfg.rerank_min_score
    settings.RERANK_MAX_CHUNKS_PER_DOC = cfg.rerank_max_chunks_per_doc
    settings.RERANK_OVERLAP_TOKENS = cfg.rerank_overlap_tokens
    settings.RERANK_LOCAL_DEVICE = cfg.rerank_local_device
    settings.ROUTER_LLM_ENABLED = cfg.router_llm_enabled
    settings.ROUTER_LLM_TIMEOUT = cfg.router_llm_timeout
    settings.SEMANTIC_ROUTER_ENABLED = cfg.semantic_router_enabled
    settings.SEMANTIC_ROUTER_SHADOW = cfg.semantic_router_shadow
    settings.ROUTER_CLARIFY_ENABLED = cfg.router_clarify_enabled
    settings.ROUTER_HEAD_VERSION = cfg.router_head_version
    settings.ROUTER_RULES_DISABLED = cfg.router_rules_disabled
    settings.ROUTER_SEMANTIC_SCORER = cfg.router_semantic_scorer
    settings.ROUTER_HARD_CASE_CAPTURE_ENABLED = cfg.router_hard_case_capture_enabled
    settings.QUERY_REWRITER_LLM_ENABLED = cfg.query_rewriter_llm_enabled
    settings.QUERY_REWRITER_LLM_TIMEOUT = cfg.query_rewriter_llm_timeout
    settings.SLOT_EXTRACTOR_LLM_ENABLED = cfg.slot_extractor_llm_enabled
    settings.SLOT_EXTRACTOR_LLM_TIMEOUT = cfg.slot_extractor_llm_timeout
    settings.HYDE_ENABLED = cfg.hyde_enabled
    settings.HYDE_LLM_TIMEOUT = cfg.hyde_llm_timeout
    settings.UNIFIED_COGNITIVE_PASS_ENABLED = cfg.unified_cognitive_pass_enabled
    settings.TOOL_RETRIEVAL_ENABLED = cfg.tool_retrieval_enabled
    settings.TOOL_RETRIEVAL_K = cfg.tool_retrieval_k
    settings.TOOL_RETRIEVAL_MIN_TOOLS = cfg.tool_retrieval_min_tools

    _META.rag_top_k = cfg.rag_top_k
    _META.rag_min_score = cfg.rag_min_score
    _META.system_prompt_instruction = cfg.system_prompt_instruction


def _load_persisted_overrides() -> None:
    """Loads persisted non-secret overrides from disk at module import if present."""
    with _LOCK:
        if not RUNTIME_CONFIG_PATH.exists():
            return
        try:
            raw_text = RUNTIME_CONFIG_PATH.read_text(encoding="utf-8")
            payload = json.loads(raw_text)
            if not isinstance(payload, dict):
                return
            filtered = {k: payload[k] for k in WHITELIST_KEYS if k in payload}
            if not filtered:
                return
            if "rerank_min_score" in filtered and "rag_min_score" not in filtered:
                filtered["rag_min_score"] = filtered["rerank_min_score"]
            elif "rag_min_score" in filtered and "rerank_min_score" not in filtered:
                filtered["rerank_min_score"] = filtered["rag_min_score"]
            merged = {**_BASELINE, **filtered}
            validated = RuntimeConfigValues(**merged)
            _sync_to_settings(validated)
            _META.updated_at = payload.get("updated_at")
            _META.updated_by = payload.get("updated_by")
            logger.info("[RuntimeConfig] Loaded persisted overrides from %s", RUNTIME_CONFIG_PATH)
        except Exception as exc:
            logger.warning("[RuntimeConfig] Failed to load %s (%s). Using baseline defaults.", RUNTIME_CONFIG_PATH, exc)


def _persist_overrides(cfg: RuntimeConfigValues) -> None:
    """Persists non-secret whitelisted overrides to disk cleanly."""
    payload = {
        **cfg.model_dump(),
        "updated_at": _META.updated_at,
        "updated_by": _META.updated_by,
    }
    try:
        RUNTIME_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        RUNTIME_CONFIG_PATH.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError as exc:
        logger.warning("[RuntimeConfig] Disk persistence skipped due to I/O error: %s", exc)


def _clamp_timeout(raw_value: Any, default: float = 5.0) -> float:
    """Clamps externally patched settings timeouts into RuntimeConfigValues [0.2, 15.0] bounds."""
    try:
        val = float(raw_value)
    except (TypeError, ValueError):
        return default
    return max(0.2, min(15.0, val))


def _clamp_int(raw_value: Any, low: int, high: int, default: int) -> int:
    try:
        return max(low, min(high, int(raw_value)))
    except (TypeError, ValueError):
        return default


def _clamp_score(raw_value: Any, default: float = 0.16) -> float:
    try:
        val = float(raw_value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, val))


def get_runtime_config() -> RuntimeConfigValues:
    """Returns current effective runtime configuration synchronized with Settings."""
    with _LOCK:
        provider = settings.LLM_PROVIDER
        if provider not in _ALLOWED_PROVIDERS:
            provider = "auto"
        rerank_provider = getattr(settings, "RERANK_PROVIDER", "auto")
        if rerank_provider not in _ALLOWED_RERANK_PROVIDERS:
            rerank_provider = "auto"
        rerank_device = getattr(settings, "RERANK_LOCAL_DEVICE", "auto")
        if rerank_device not in _ALLOWED_RERANK_DEVICES:
            rerank_device = "auto"
        semantic_scorer = getattr(settings, "ROUTER_SEMANTIC_SCORER", "knn")
        if semantic_scorer not in _ALLOWED_SEMANTIC_SCORERS:
            semantic_scorer = "knn"

        effective_min_score = _clamp_score(
            getattr(settings, "RERANK_MIN_SCORE", _META.rag_min_score),
            default=float(_META.rag_min_score),
        )
        raw_rerank_base = getattr(settings, "RERANK_API_BASE", None)
        clean_rerank_base = (
            raw_rerank_base.strip().rstrip("/")
            if isinstance(raw_rerank_base, str) and raw_rerank_base.strip()
            else None
        )

        return RuntimeConfigValues(
            llm_provider=provider,  # type: ignore[arg-type]
            llm_model=(settings.LLM_MODEL or "").strip() or _BASELINE["llm_model"],
            llm_api_base=settings.LLM_API_BASE,
            llm_thinking=bool(settings.LLM_THINKING),
            llm_temperature=float(settings.LLM_TEMPERATURE),
            llm_max_tokens=int(settings.LLM_MAX_TOKENS),
            rag_top_k=int(_META.rag_top_k),
            rag_min_score=effective_min_score,
            rerank_provider=rerank_provider,  # type: ignore[arg-type]
            rerank_model=(getattr(settings, "RERANK_MODEL", None) or "").strip() or _BASELINE["rerank_model"],
            rerank_api_base=clean_rerank_base,
            rerank_top_k=_clamp_int(getattr(settings, "RERANK_TOP_K", 5), 1, 20, 5),
            rerank_min_score=effective_min_score,
            rerank_max_chunks_per_doc=_clamp_int(getattr(settings, "RERANK_MAX_CHUNKS_PER_DOC", 4), 1, 16, 4),
            rerank_overlap_tokens=_clamp_int(getattr(settings, "RERANK_OVERLAP_TOKENS", 80), 0, 512, 80),
            rerank_local_device=rerank_device,  # type: ignore[arg-type]
            system_prompt_instruction=_META.system_prompt_instruction,
            router_llm_enabled=bool(getattr(settings, "ROUTER_LLM_ENABLED", True)),
            router_llm_timeout=_clamp_timeout(getattr(settings, "ROUTER_LLM_TIMEOUT", 5.0)),
            semantic_router_enabled=bool(getattr(settings, "SEMANTIC_ROUTER_ENABLED", False)),
            semantic_router_shadow=bool(getattr(settings, "SEMANTIC_ROUTER_SHADOW", True)),
            router_clarify_enabled=bool(getattr(settings, "ROUTER_CLARIFY_ENABLED", False)),
            router_head_version=str(getattr(settings, "ROUTER_HEAD_VERSION", "") or "").strip(),
            router_rules_disabled=str(getattr(settings, "ROUTER_RULES_DISABLED", "") or "").strip(),
            router_semantic_scorer=semantic_scorer,  # type: ignore[arg-type]
            router_hard_case_capture_enabled=bool(
                getattr(settings, "ROUTER_HARD_CASE_CAPTURE_ENABLED", True)
            ),
            query_rewriter_llm_enabled=bool(getattr(settings, "QUERY_REWRITER_LLM_ENABLED", True)),
            query_rewriter_llm_timeout=_clamp_timeout(getattr(settings, "QUERY_REWRITER_LLM_TIMEOUT", 5.0)),
            slot_extractor_llm_enabled=bool(getattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True)),
            slot_extractor_llm_timeout=_clamp_timeout(getattr(settings, "SLOT_EXTRACTOR_LLM_TIMEOUT", 5.0)),
            hyde_enabled=bool(getattr(settings, "HYDE_ENABLED", True)),
            hyde_llm_timeout=_clamp_timeout(getattr(settings, "HYDE_LLM_TIMEOUT", 5.0)),
            unified_cognitive_pass_enabled=bool(getattr(settings, "UNIFIED_COGNITIVE_PASS_ENABLED", True)),
            tool_retrieval_enabled=bool(getattr(settings, "TOOL_RETRIEVAL_ENABLED", False)),
            tool_retrieval_k=_clamp_int(getattr(settings, "TOOL_RETRIEVAL_K", 6), 1, 20, 6),
            tool_retrieval_min_tools=_clamp_int(getattr(settings, "TOOL_RETRIEVAL_MIN_TOOLS", 12), 1, 100, 12),
        )


def update_runtime_config(
    updates: Dict[str, Any],
    updated_by: str = "admin",
    llm_api_key: Optional[str] = None,
    clear_api_key: bool = False,
    rerank_api_key: Optional[str] = None,
    clear_rerank_api_key: bool = False,
) -> RuntimeConfigValues:
    """Validates and hot-applies whitelisted runtime configuration updates."""
    with _LOCK:
        current = get_runtime_config().model_dump()
        prev_rag_min = current["rag_min_score"]
        prev_rerank_min = current["rerank_min_score"]

        for key, value in updates.items():
            if key in WHITELIST_KEYS and value is not None:
                current[key] = value
            elif key in ("llm_api_base", "rerank_api_base") and value is None:
                # Allow explicitly clearing api_base back to None
                current[key] = None

        has_rag_update = "rag_min_score" in updates and updates["rag_min_score"] is not None
        has_rerank_update = "rerank_min_score" in updates and updates["rerank_min_score"] is not None
        if has_rag_update and not has_rerank_update:
            current["rerank_min_score"] = current["rag_min_score"]
        elif has_rerank_update and not has_rag_update:
            current["rag_min_score"] = current["rerank_min_score"]
        elif has_rag_update and has_rerank_update:
            if current["rerank_min_score"] != prev_rerank_min and current["rag_min_score"] == prev_rag_min:
                current["rag_min_score"] = current["rerank_min_score"]
            elif current["rag_min_score"] != prev_rag_min and current["rerank_min_score"] == prev_rerank_min:
                current["rerank_min_score"] = current["rag_min_score"]
            else:
                current["rag_min_score"] = current["rerank_min_score"]

        validated = RuntimeConfigValues(**current)
        _sync_to_settings(validated)

        if clear_api_key:
            settings.LLM_API_KEY = None
        elif llm_api_key is not None:
            cleaned_key = llm_api_key.strip()
            if cleaned_key and "****" not in cleaned_key:
                settings.LLM_API_KEY = cleaned_key

        if clear_rerank_api_key:
            settings.RERANK_API_KEY = None
        elif rerank_api_key is not None:
            cleaned_rerank_key = rerank_api_key.strip()
            if cleaned_rerank_key and "****" not in cleaned_rerank_key:
                settings.RERANK_API_KEY = cleaned_rerank_key

        _META.updated_at = datetime.now(timezone.utc).isoformat()
        _META.updated_by = updated_by
        _persist_overrides(validated)
        return validated


def reset_runtime_config(updated_by: str = "admin") -> RuntimeConfigValues:
    """Restores all runtime parameters and API keys back to startup baseline defaults."""
    with _LOCK:
        baseline_cfg = RuntimeConfigValues(**_BASELINE)
        _sync_to_settings(baseline_cfg)
        settings.LLM_API_KEY = _BASELINE_API_KEY
        settings.RERANK_API_KEY = _BASELINE_RERANK_API_KEY
        _META.updated_at = datetime.now(timezone.utc).isoformat()
        _META.updated_by = updated_by
        try:
            if RUNTIME_CONFIG_PATH.exists():
                RUNTIME_CONFIG_PATH.unlink()
        except OSError as exc:
            logger.warning("[RuntimeConfig] Failed to unlink persisted config on reset: %s", exc)
        return baseline_cfg


def get_available_providers() -> List[Dict[str, Any]]:
    """Returns curated provider & model presets for Admin Settings Workbench."""
    return [
        {
            "id": "auto",
            "label": "自动路由",
            "description": "优先远程，否则本地兜底",
            "default_model": "deepseek-chat",
            "default_api_base": "",
            "supports_thinking": False,
        },
        {
            "id": "ollama",
            "label": "Ollama 本地",
            "description": "原生 /api/chat，支持思考切换",
            "default_model": "qwen3.5:2b",
            "default_api_base": "http://127.0.0.1:11434",
            "supports_thinking": True,
        },
        {
            "id": "deepseek",
            "label": "DeepSeek",
            "description": "DeepSeek 官方云端接口",
            "default_model": "deepseek-chat",
            "default_api_base": "https://api.deepseek.com/v1",
            "supports_thinking": True,
        },
        {
            "id": "openai",
            "label": "OpenAI 兼容",
            "description": "标准 /v1 协议端点",
            "default_model": "gpt-4o-mini",
            "default_api_base": "https://api.openai.com/v1",
            "supports_thinking": False,
        },
        {
            "id": "vllm",
            "label": "vLLM 集群",
            "description": "内网 OpenAI 兼容部署",
            "default_model": "Qwen/Qwen2.5-7B-Instruct",
            "default_api_base": "http://127.0.0.1:8000/v1",
            "supports_thinking": False,
        },
        {
            "id": "local_fallback",
            "label": "离线合成",
            "description": "零外部 API，本地确定性生成",
            "default_model": "local-enterprise-agent-v1",
            "default_api_base": "",
            "supports_thinking": False,
        },
    ]


def resolve_active_engine_name(cfg: Optional[RuntimeConfigValues] = None) -> str:
    """Resolves the concrete LLM adapter class name selected for current runtime config."""
    resolved = cfg or get_runtime_config()
    has_api_key = bool(settings.LLM_API_KEY and settings.LLM_API_KEY.strip())
    if resolved.llm_provider == "local_fallback":
        return "LocalEnterpriseChatModel"
    if resolved.llm_provider == "ollama":
        return "NativeOllamaChatModel"
    if has_api_key or resolved.llm_api_base or resolved.llm_provider in ("openai", "deepseek", "vllm"):
        return "ChatOpenAI"
    return "LocalEnterpriseChatModel"


def get_sanitized_admin_config() -> Dict[str, Any]:
    """Builds sanitized configuration payload for Admin API responses.

    NEVER includes plaintext LLM_API_KEY, RERANK_API_KEY, EMBEDDING_API_KEY, or SECRET_KEY.
    """
    with _LOCK:
        cfg = get_runtime_config()
        has_api_key = bool(settings.LLM_API_KEY and settings.LLM_API_KEY.strip())
        rerank_key = getattr(settings, "RERANK_API_KEY", None)
        has_rerank_key = bool(rerank_key and rerank_key.strip())
        embedding_key = getattr(settings, "EMBEDDING_API_KEY", None)
        has_embedding_key = bool(embedding_key and embedding_key.strip())
        has_jwt_secret = bool(settings.SECRET_KEY and settings.SECRET_KEY.strip())
        active_engine = resolve_active_engine_name(cfg)

        return {
            **cfg.model_dump(),
            "api_key_configured": has_api_key,
            "api_key_masked": mask_secret(settings.LLM_API_KEY),
            "rerank_api_key_configured": has_rerank_key,
            "rerank_api_key_masked": mask_secret(rerank_key),
            "embedding_api_key_configured": has_embedding_key,
            "embedding_api_key_masked": mask_secret(embedding_key),
            "jwt_secret_configured": has_jwt_secret,
            "jwt_secret_masked": "****** (HS256 已启用保护)" if has_jwt_secret else "未配置",
            "active_engine": active_engine,
            "updated_at": _META.updated_at,
            "updated_by": _META.updated_by,
            "defaults": dict(_BASELINE),
            "providers": get_available_providers(),
        }


# Load persisted non-secret overrides if present on disk
_load_persisted_overrides()

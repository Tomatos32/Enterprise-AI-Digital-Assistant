"""Context Window Budgeting, Atomic Turn Framing, Tool Trimming, Non-Blocking Summary & Prefix Cache Builders."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import inspect
import json
import logging
import re
import threading
from typing import Any, Dict, List, Optional, Sequence, Tuple

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
import tiktoken

from backend.core.config import settings
from backend.core.http_pool import close_if_not_pooled
from backend.core.metrics import estimate_token_count

logger = logging.getLogger(__name__)

DYNAMIC_CONTEXT_HEADER = "[动态上下文]"

STATIC_GENERATE_RAG_SYSTEM_PROMPT = "\n".join(
    [
        "你是一位专业严谨的企业 AI 数字员工助手。",
        "请直接依据后续 `[动态上下文]` 中提供的参考制度依据回答用户问题，确保数额标准、审批权限、申报时限准确无误。",
        "回答规范要求：",
        "1. 回答首行必须标注以 `[RAG Answer]: ` 开头；",
        "2. 结构清晰，直接列出关键数额、天数与门禁条款，言简意赅；",
        "3. 若制度中未提及用户询问的某个细节（例如未提及押金、特定工龄或额外手续），请直接客观说明「制度未提及/无相关规定」，切勿反复猜测或臆测；",
        "4. 回答末尾标注【依据制度】：文件名与章节；",
        "5. 严禁编造任何未在制度中提及的流程，严禁使用任何表情符号（Emoji）或泄露内部系统代号。",
    ]
)

STATIC_GENERATE_TOOL_SYSTEM_PROMPT = "\n".join(
    [
        "你是一位高效的企业 AI 数字员工助手。",
        "业务系统操作已执行完成。请依据后续 `[动态上下文]` 中的工具执行结果与参考依据准确向用户汇报。",
        "回答规范要求：",
        "1. 回答首行必须标注以 `[Tool Answer]: ` 开头；",
        "2. 原样准确汇报所有执行结果中的工单号、单号、金额、人名与具体数据，严禁篡改或编造；",
        "3. 若附带参考制度依据，先简明列出关键制度标准，再汇报执行结果，并在末尾标注【依据制度】；",
        "4. 严禁使用任何系统表情符号（Emoji）或泄露内部调试代号。",
    ]
)

STATIC_GENERATE_APPROVAL_SYSTEM_PROMPT = "\n".join(
    [
        "你是一位专业严谨的企业 AI 智能助手。",
        "审批流程节点已执行完成，请依据后续 `[动态上下文]` 中的审批核验结果，向用户清晰确认审批状态、单号与后续推进步骤；",
        "若附带参考制度依据，请同步简要引用制度文件名作为合规依据（【依据制度】）；",
        "严禁篡改审批结论或编造未确认的数据，严禁使用表情符号（Emoji）。",
    ]
)

STATIC_GENERATE_CHAT_SYSTEM_PROMPT = "\n".join(
    [
        "你是一位专业、亲切的企业 AI 数字员工助手。",
        "请以专业礼貌的语气（如「您好」）直接针对用户的当前消息自然、准确地回复：",
        "- 若用户打招呼、寒暄或询问你的能力，请向对方问好并简明说明作为企业数字员工助手可协助处理的业务（制度咨询、数据查询、工单协同与审批服务）；",
        "- 若用户请求翻译、润色、总结、撰写文案或通用问答，请直接高质量完成任务，无需强行套用自我介绍模板；",
        "- 若 `[动态上下文]` 中包含待审批汇总结论或参数追问内容，请严格原样清晰转述，严禁编造数据。",
        "严禁使用任何表情符号（Emoji），严禁提及底层技术架构或内部模块代号。",
    ]
)

STATIC_GENERATE_SYSTEM_PROMPT = "\n".join(
    [
        "你是一位专业、严谨、亲切的企业 AI 数字员工助手。",
        "你的职责是结合对话历史及 `[动态上下文]` 中提供的参考制度依据与实时业务信息，准确回应用户请求。",
        "核心遵循规范：",
        "1. 回答制度咨询时，首行标注 `[RAG Answer]: `，严格依据 `[动态上下文]` 中的企业制度检索原文作答，并在末尾标注【依据制度】：文件名与章节；若制度未提及某细节，请客观说明「制度未提及/无相关规定」，严禁编造。",
        "2. 汇报业务工具执行结果时，首行标注 `[Tool Answer]: `，原样准确汇报工单号、单号、金额、人名等关键数据，严禁篡改。",
        "3. 处理审批结果、待审汇总或参数追问时，严格遵循 `[动态上下文]` 中的核验结论与追问内容，严禁编造审批状态或单据数据。",
        "4. 处理通用对话、翻译、润色或总结时，直接高质量作答。",
        "5. 严禁使用任何系统表情符号（Emoji），严禁泄露内部路由标签、技术代号或调试术语。",
    ]
)

_GENERATE_SYSTEM_PROMPTS: Dict[str, str] = {
    "rag": STATIC_GENERATE_RAG_SYSTEM_PROMPT,
    "tool": STATIC_GENERATE_TOOL_SYSTEM_PROMPT,
    "approval": STATIC_GENERATE_APPROVAL_SYSTEM_PROMPT,
    "chat": STATIC_GENERATE_CHAT_SYSTEM_PROMPT,
    "general": STATIC_GENERATE_SYSTEM_PROMPT,
}


def resolve_generate_system_prompt(prompt_mode: str = "general") -> str:
    """Resolves the strictly static branch-scoped system prompt for Prefix Cache reuse."""
    key = (prompt_mode or "general").strip().lower()
    return _GENERATE_SYSTEM_PROMPTS.get(key, STATIC_GENERATE_SYSTEM_PROMPT)

STATIC_AGENT_SYSTEM_PROMPT = "\n".join(
    [
        "你是企业数字员工系统的多步协同 ReAct 规划器。",
        "你的职责是分析用户目标与当前已返回的业务工具观测结果（ToolMessage），决定下一步行动：",
        "1. 若仍需调用业务工具获取信息或执行操作，请仅发出必要的工具调用（支持并行调用多个独立工具）；",
        "2. 严禁重复调用完全相同的工具与参数；若工具返回参数校验错误（VALIDATION_ERROR），请严格依据 error_summary 与 expected_schema 修正后重试；",
        "3. 严禁编造员工邮箱、工号、库存数量或商品单价（如create_purchase缺少单价且用户未提供时，不要猜测价格）；",
        "4. 当所需工具均已执行完成并获得观测结果后，请不再发起工具调用，直接用专业中文汇总最终结论。",
    ]
)

_THINK_RE = re.compile(r"<think>.*?</think>", flags=re.S | re.I)
_INTERNAL_TAG_RE = re.compile(
    r"(?:CIRCUIT_BREAKER|VALIDATION_EXHAUSTED|VALIDATION_ERROR|MAX_STEPS_EXCEEDED|TOKEN_BUDGET_EXCEEDED)",
    flags=re.I,
)
_SUMMARY_CACHE_LOCK = threading.RLock()
_SUMMARY_CACHE: "OrderedDict[str, str]" = OrderedDict()
_SUMMARY_CACHE_MAX = 512
_BG_TASKS_LOCK = threading.RLock()
_BG_SUMMARY_TASKS: Dict[str, asyncio.Task[str]] = {}


@dataclass(frozen=True)
class AtomicTurnFrame:
    """Indivisible conversational turn frame preserving Human + AI(tool_calls) + ToolMessage integrity."""

    messages: Tuple[BaseMessage, ...]
    tokens: int
    has_tool_chain: bool = False


@dataclass
class AtomicWindowResult:
    """Result of fitting atomic turn frames into a token budget."""

    kept_messages: List[BaseMessage]
    kept_frames: List[AtomicTurnFrame]
    overflow_frames: List[AtomicTurnFrame]
    total_tokens: int
    overflow_hash: str


@dataclass
class GeneratePromptBuildResult:
    """Result returned by `build_generate_prompt_messages`."""

    prompt_messages: List[BaseMessage]
    effective_summary: str
    overflow_triggered: bool
    overflow_hash: str
    total_tokens: int
    kept_history_tokens: int


@dataclass
class AgentPromptBuildResult:
    """Result returned by `build_agent_prompt_messages`."""

    prompt_messages: List[BaseMessage]
    effective_summary: str
    overflow_triggered: bool
    overflow_hash: str
    total_tokens: int
    kept_history_tokens: int


@lru_cache(maxsize=1)
def _get_tiktoken_encoding() -> Optional[tiktoken.Encoding]:
    try:
        return tiktoken.get_encoding("cl100k_base")
    except Exception as exc:
        logger.debug("tiktoken cl100k_base unavailable, falling back to estimator: %s", exc)
        return None


def count_text_tokens(text: str) -> int:
    """Counts tokens using tiktoken cl100k_base with safe estimator fallback."""
    if not text:
        return 0
    enc = _get_tiktoken_encoding()
    if enc is not None:
        try:
            return len(enc.encode(text, disallowed_special=()))
        except Exception:
            pass
    return estimate_token_count(text)


def count_message_tokens(msg: BaseMessage) -> int:
    """Counts approximate chat-completion token cost for a LangChain BaseMessage."""
    tokens = 4
    content = getattr(msg, "content", "")
    if isinstance(content, str):
        tokens += count_text_tokens(content)
    elif content is not None:
        try:
            tokens += count_text_tokens(json.dumps(content, ensure_ascii=False))
        except Exception:
            tokens += count_text_tokens(str(content))

    if isinstance(msg, AIMessage):
        tool_calls = getattr(msg, "tool_calls", None) or []
        if tool_calls:
            try:
                tokens += count_text_tokens(json.dumps(tool_calls, ensure_ascii=False))
            except Exception:
                tokens += count_text_tokens(str(tool_calls))
        invalid_calls = getattr(msg, "invalid_tool_calls", None) or []
        if invalid_calls:
            try:
                tokens += count_text_tokens(json.dumps(invalid_calls, ensure_ascii=False))
            except Exception:
                tokens += count_text_tokens(str(invalid_calls))

    if isinstance(msg, ToolMessage):
        t_name = str(getattr(msg, "name", "") or "")
        t_id = str(getattr(msg, "tool_call_id", "") or "")
        if t_name:
            tokens += count_text_tokens(t_name)
        if t_id:
            tokens += 2
    return tokens


def _truncate_text_by_tokens(text: str, budget: int, notice: str = "") -> str:
    """Truncates text strictly within `budget` tokens using tiktoken when available."""
    safe_budget = max(16, int(budget))
    if count_text_tokens(text) <= safe_budget:
        return text

    enc = _get_tiktoken_encoding()
    notice_tokens = count_text_tokens(notice) if notice else 0
    if notice_tokens >= safe_budget:
        notice = ""
        notice_tokens = 0
    target_body_tokens = max(4, safe_budget - notice_tokens)

    if enc is not None:
        try:
            encoded = enc.encode(text, disallowed_special=())
            take = min(len(encoded), target_body_tokens)
            while take > 1:
                candidate = enc.decode(encoded[:take]) + notice
                if count_text_tokens(candidate) <= safe_budget:
                    return candidate
                take -= max(1, (count_text_tokens(candidate) - safe_budget) // 2 + 1)
            return enc.decode(encoded[:1]) + notice
        except Exception:
            pass

    ratio = min(0.95, max(0.05, target_body_tokens / max(1, count_text_tokens(text))))
    approx_chars = max(8, int(len(text) * ratio))
    candidate = text[:approx_chars] + notice
    while len(candidate) > len(notice) + 8 and count_text_tokens(candidate) > safe_budget:
        approx_chars = max(4, int(approx_chars * 0.8))
        candidate = text[:approx_chars] + notice
    return candidate


def _shrink_json_value(value: Any, max_str_chars: int = 240) -> Any:
    if isinstance(value, str):
        if len(value) > max_str_chars:
            return value[:max_str_chars] + "...[已截断]"
        return value
    if isinstance(value, list):
        return [_shrink_json_value(item, max_str_chars=max_str_chars) for item in value]
    if isinstance(value, dict):
        return {k: _shrink_json_value(v, max_str_chars=max_str_chars) for k, v in value.items()}
    return value


def trim_tool_output(
    raw_text: str,
    max_tokens: Optional[int] = None,
    tool_name: str = "",
) -> str:
    """Trims oversized tool output (JSON-aware or token-bounded plain text) with clear metadata notice."""
    text = str(raw_text or "")
    budget = max(
        64,
        int(max_tokens if max_tokens is not None else getattr(settings, "CONTEXT_TOOL_OUTPUT_MAX_TOKENS", 1200)),
    )
    orig_tokens = count_text_tokens(text)
    if orig_tokens <= budget:
        return text

    notice_text = f"原始工具输出约 {orig_tokens} tokens，超出上限 {budget} tokens，已保留核心字段与前部条目。"
    try:
        parsed = json.loads(text)
    except Exception:
        parsed = None

    if isinstance(parsed, dict):
        trimmed_dict: Dict[str, Any] = dict(parsed)
        trimmed_dict["_truncated"] = True
        trimmed_dict["_truncated_notice"] = notice_text
        if tool_name:
            trimmed_dict.setdefault("_tool_name", tool_name)

        for list_key in ("data", "documents", "items", "results", "rows"):
            if isinstance(trimmed_dict.get(list_key), list):
                items = list(trimmed_dict[list_key])
                while len(items) > 1:
                    trimmed_dict[list_key] = items
                    serialized = json.dumps(trimmed_dict, ensure_ascii=False)
                    if count_text_tokens(serialized) <= budget:
                        return serialized
                    items = items[: max(1, len(items) // 2)]
                trimmed_dict[list_key] = items

        for str_cap in (320, 160, 80, 40):
            shrunk = _shrink_json_value(trimmed_dict, max_str_chars=str_cap)
            serialized = json.dumps(shrunk, ensure_ascii=False)
            if count_text_tokens(serialized) <= budget:
                return serialized

        essential_keys = (
            "status",
            "count",
            "total",
            "ticket_id",
            "approval_id",
            "approval_status",
            "message_id",
            "system_name",
            "permission_level",
            "amount",
            "category",
            "error",
            "error_summary",
            "_truncated",
            "_truncated_notice",
            "_tool_name",
        )
        compact = {k: trimmed_dict[k] for k in essential_keys if k in trimmed_dict}
        compact_str = json.dumps(compact, ensure_ascii=False)
        if count_text_tokens(compact_str) <= budget:
            return compact_str

    elif isinstance(parsed, list):
        items = list(parsed)
        while items:
            wrapper = {
                "items": items,
                "_truncated": True,
                "_truncated_notice": notice_text,
            }
            serialized = json.dumps(wrapper, ensure_ascii=False)
            if count_text_tokens(serialized) <= budget:
                return serialized
            if len(items) == 1:
                shrunk_item = _shrink_json_value(items[0], max_str_chars=120)
                wrapper["items"] = [shrunk_item]
                serialized = json.dumps(wrapper, ensure_ascii=False)
                if count_text_tokens(serialized) <= budget:
                    return serialized
                break
            items = items[: max(1, len(items) // 2)]

    suffix = f"\n...[已截断：{notice_text}]"
    return _truncate_text_by_tokens(text, budget=budget, notice=suffix)


def trim_tool_message(
    msg: ToolMessage,
    max_tokens: Optional[int] = None,
) -> ToolMessage:
    """Returns a ToolMessage whose content is bounded within `max_tokens` without mutating input."""
    raw_content = str(getattr(msg, "content", "") or "")
    tool_name = str(getattr(msg, "name", "") or "")
    trimmed = trim_tool_output(raw_content, max_tokens=max_tokens, tool_name=tool_name)
    if trimmed == raw_content:
        return msg
    return ToolMessage(
        content=trimmed,
        tool_call_id=str(getattr(msg, "tool_call_id", "") or ""),
        name=tool_name or None,
        id=getattr(msg, "id", None),
        additional_kwargs=dict(getattr(msg, "additional_kwargs", None) or {}),
    )


def _extract_tool_call_ids(msg: AIMessage) -> List[str]:
    calls = getattr(msg, "tool_calls", None) or []
    ids: List[str] = []
    for tc in calls:
        if isinstance(tc, dict):
            ids.append(str(tc.get("id") or ""))
        else:
            ids.append(str(getattr(tc, "id", "") or ""))
    return ids


def sanitize_window_messages(messages: Sequence[BaseMessage]) -> List[BaseMessage]:
    """Guarantees zero orphaned ToolMessages and zero AIMessages with dangling tool_calls."""
    msg_list = list(messages)
    sanitized: List[BaseMessage] = []
    n = len(msg_list)
    idx = 0

    while idx < n:
        msg = msg_list[idx]
        if isinstance(msg, (SystemMessage, HumanMessage)):
            sanitized.append(msg)
            idx += 1
            continue

        if isinstance(msg, AIMessage):
            raw_calls = list(getattr(msg, "tool_calls", None) or [])
            if not raw_calls:
                sanitized.append(msg)
                idx += 1
                continue

            j = idx + 1
            following_tools: List[ToolMessage] = []
            while j < n and isinstance(msg_list[j], ToolMessage):
                following_tools.append(msg_list[j])  # type: ignore[arg-type]
                j += 1

            expected_ids = _extract_tool_call_ids(msg)
            non_empty_expected = {cid for cid in expected_ids if cid}
            matched_tools: List[ToolMessage] = []

            if non_empty_expected:
                seen_ids: set[str] = set()
                for tm in following_tools:
                    tid = str(getattr(tm, "tool_call_id", "") or "")
                    if tid in non_empty_expected and tid not in seen_ids:
                        matched_tools.append(tm)
                        seen_ids.add(tid)
                all_satisfied = non_empty_expected.issubset(seen_ids)
            else:
                all_satisfied = len(following_tools) >= len(raw_calls)
                matched_tools = following_tools[: len(raw_calls)] if all_satisfied else []

            if all_satisfied:
                sanitized.append(msg)
                sanitized.extend(matched_tools)
            else:
                text_body = str(getattr(msg, "content", "") or "").strip()
                if text_body:
                    sanitized.append(
                        AIMessage(
                            content=text_body,
                            additional_kwargs=dict(getattr(msg, "additional_kwargs", None) or {}),
                        )
                    )
            idx = j
            continue

        if isinstance(msg, ToolMessage):
            idx += 1
            continue

        sanitized.append(msg)
        idx += 1

    return sanitized


def _is_dynamic_context_message(msg: BaseMessage) -> bool:
    return isinstance(msg, HumanMessage) and str(getattr(msg, "content", "") or "").startswith(
        DYNAMIC_CONTEXT_HEADER
    )


def group_atomic_turn_frames(messages: Sequence[BaseMessage]) -> List[AtomicTurnFrame]:
    """Groups sanitized conversation messages into indivisible turn frames."""
    clean = sanitize_window_messages(
        [m for m in messages if not isinstance(m, SystemMessage) and not _is_dynamic_context_message(m)]
    )
    if not clean:
        return []

    raw_groups: List[List[BaseMessage]] = []
    current_group: List[BaseMessage] = []

    for msg in clean:
        if isinstance(msg, HumanMessage):
            if current_group:
                raw_groups.append(current_group)
            current_group = [msg]
        else:
            if not current_group:
                current_group = [msg]
            else:
                current_group.append(msg)

    if current_group:
        raw_groups.append(current_group)

    frames: List[AtomicTurnFrame] = []
    for grp in raw_groups:
        verified = sanitize_window_messages(grp)
        if not verified:
            continue
        has_tools = any(
            isinstance(m, ToolMessage) or (isinstance(m, AIMessage) and bool(getattr(m, "tool_calls", None)))
            for m in verified
        )
        tok_count = sum(count_message_tokens(m) for m in verified)
        frames.append(
            AtomicTurnFrame(
                messages=tuple(verified),
                tokens=tok_count,
                has_tool_chain=has_tools,
            )
        )
    return frames


def compute_frames_hash(frames: Sequence[AtomicTurnFrame]) -> str:
    """Computes deterministic SHA-256 fingerprint for overflowed turn frames."""
    if not frames:
        return ""
    hasher = hashlib.sha256()
    for frame in frames:
        for msg in frame.messages:
            role = getattr(msg, "type", type(msg).__name__)
            content = str(getattr(msg, "content", "") or "")
            hasher.update(f"{role}:{content}\n".encode("utf-8", errors="ignore"))
            if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
                hasher.update(
                    json.dumps(msg.tool_calls, sort_keys=True, ensure_ascii=False).encode("utf-8", errors="ignore")
                )
    return hasher.hexdigest()[:24]


def fit_atomic_window(
    history_messages: Sequence[BaseMessage],
    *,
    max_tokens: Optional[int] = None,
    tool_output_max_tokens: Optional[int] = None,
    keep_latest_frames: int = 1,
) -> AtomicWindowResult:
    """Fits conversation history into `max_tokens` by evicting oldest AtomicTurnFrames whole."""
    budget = max(
        0,
        int(max_tokens if max_tokens is not None else getattr(settings, "CONTEXT_HISTORY_BUDGET_TOKENS", 2500)),
    )
    tool_cap = max(
        64,
        int(
            tool_output_max_tokens
            if tool_output_max_tokens is not None
            else getattr(settings, "CONTEXT_TOOL_OUTPUT_MAX_TOKENS", 1200)
        ),
    )

    trimmed_msgs: List[BaseMessage] = [
        trim_tool_message(m, max_tokens=tool_cap) if isinstance(m, ToolMessage) else m
        for m in history_messages
    ]
    frames = group_atomic_turn_frames(trimmed_msgs)
    if not frames:
        return AtomicWindowResult(
            kept_messages=[],
            kept_frames=[],
            overflow_frames=[],
            total_tokens=0,
            overflow_hash="",
        )

    min_keep = min(len(frames), max(0, int(keep_latest_frames)))
    kept_rev: List[AtomicTurnFrame] = []
    used_tokens = 0
    split_idx = len(frames)

    for idx in range(len(frames) - 1, -1, -1):
        frame = frames[idx]
        kept_so_far = len(kept_rev)
        if kept_so_far < min_keep:
            kept_rev.append(frame)
            used_tokens += frame.tokens
            split_idx = idx
            continue
        if used_tokens + frame.tokens <= budget:
            kept_rev.append(frame)
            used_tokens += frame.tokens
            split_idx = idx
        else:
            break

    kept_frames = list(reversed(kept_rev))
    overflow_frames = frames[:split_idx]
    kept_flat: List[BaseMessage] = []
    for frame in kept_frames:
        kept_flat.extend(frame.messages)
    kept_flat = sanitize_window_messages(kept_flat)
    total_kept_tokens = sum(count_message_tokens(m) for m in kept_flat)

    return AtomicWindowResult(
        kept_messages=kept_flat,
        kept_frames=kept_frames,
        overflow_frames=overflow_frames,
        total_tokens=total_kept_tokens,
        overflow_hash=compute_frames_hash(overflow_frames),
    )


def _clean_summary_snippet(text: str, max_chars: int = 90) -> str:
    cleaned = _THINK_RE.sub("", text or "")
    cleaned = _INTERNAL_TAG_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_chars:
        return cleaned[:max_chars] + "..."
    return cleaned


def build_deterministic_summary(
    frames: Sequence[AtomicTurnFrame],
    *,
    existing_summary: str = "",
    max_tokens: Optional[int] = None,
) -> str:
    """Builds a zero-latency deterministic summary of overflowed conversation frames."""
    budget = max(
        64,
        int(max_tokens if max_tokens is not None else getattr(settings, "CONTEXT_SUMMARY_MAX_TOKENS", 320)),
    )
    parts: List[str] = []
    prior = _clean_summary_snippet(existing_summary, max_chars=260)
    if prior:
        parts.append(f"早期摘要：{prior}")

    turn_lines: List[str] = []
    for idx, frame in enumerate(frames[-6:], 1):
        user_text = ""
        ai_text = ""
        tool_names: List[str] = []
        for msg in frame.messages:
            if isinstance(msg, HumanMessage) and not user_text:
                user_text = _clean_summary_snippet(str(msg.content or ""), max_chars=70)
            elif isinstance(msg, ToolMessage):
                t_name = str(getattr(msg, "name", "") or "").strip()
                if t_name and t_name not in tool_names:
                    tool_names.append(t_name)
            elif isinstance(msg, AIMessage):
                body = _clean_summary_snippet(str(msg.content or ""), max_chars=80)
                if body:
                    ai_text = body

        segments: List[str] = []
        if user_text:
            segments.append(f"问「{user_text}」")
        if tool_names:
            segments.append(f"调用工具({', '.join(tool_names)})")
        if ai_text:
            segments.append(f"答「{ai_text}」")
        if segments:
            turn_lines.append(f"{idx}. " + "；".join(segments))

    if turn_lines:
        parts.append("历史轮次压缩：\n" + "\n".join(turn_lines))

    combined = "\n".join(parts).strip()
    if not combined:
        return ""
    return _truncate_text_by_tokens(combined, budget=budget, notice="...[摘要已截断]")


def _summary_cache_key(session_id: str, overflow_hash: str) -> str:
    sid = (session_id or "default").strip() or "default"
    return f"{sid}:{overflow_hash}"


def get_cached_summary(session_id: str, overflow_hash: str) -> Optional[str]:
    if not overflow_hash:
        return None
    key = _summary_cache_key(session_id, overflow_hash)
    with _SUMMARY_CACHE_LOCK:
        val = _SUMMARY_CACHE.get(key)
        if val is not None:
            _SUMMARY_CACHE.move_to_end(key)
        return val


def _store_cached_summary(session_id: str, overflow_hash: str, summary: str) -> None:
    if not overflow_hash or not summary.strip():
        return
    key = _summary_cache_key(session_id, overflow_hash)
    with _SUMMARY_CACHE_LOCK:
        _SUMMARY_CACHE[key] = summary.strip()
        _SUMMARY_CACHE.move_to_end(key)
        while len(_SUMMARY_CACHE) > _SUMMARY_CACHE_MAX:
            _SUMMARY_CACHE.popitem(last=False)


def clear_summary_cache() -> None:
    """Clears cached history summaries (primarily for unit test isolation)."""
    with _SUMMARY_CACHE_LOCK:
        _SUMMARY_CACHE.clear()


def _supports_config_kwarg(fn: Any) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return True
    return "config" in sig.parameters or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )


def _collect_async_clients(*objs: Any) -> List[Any]:
    clients: List[Any] = []
    seen_ids: set[int] = set()
    queue = list(objs)
    while queue:
        obj = queue.pop(0)
        if obj is None:
            continue
        client = getattr(obj, "http_async_client", None)
        if client is not None and id(client) not in seen_ids and hasattr(client, "aclose"):
            seen_ids.add(id(client))
            clients.append(client)
        nested = getattr(obj, "primary_model", None)
        if nested is not None:
            queue.append(nested)
    return clients


async def asummarize_overflow_frames(
    frames: Sequence[AtomicTurnFrame],
    *,
    existing_summary: str = "",
    timeout_sec: Optional[float] = None,
    max_tokens: Optional[int] = None,
    llm: Optional[Any] = None,
) -> str:
    """Summarizes overflowed frames with a strict non-thinking timeout and deterministic fallback."""
    if not frames:
        return existing_summary.strip()

    eff_timeout = max(
        0.1,
        float(timeout_sec if timeout_sec is not None else getattr(settings, "CONTEXT_SUMMARY_TIMEOUT", 3.0)),
    )
    eff_max_tokens = max(
        64,
        int(max_tokens if max_tokens is not None else getattr(settings, "CONTEXT_SUMMARY_MAX_TOKENS", 320)),
    )
    fallback_summary = build_deterministic_summary(
        frames,
        existing_summary=existing_summary,
        max_tokens=eff_max_tokens,
    )

    summarizer = llm
    if summarizer is None:
        from backend.core.llm import get_summarizer_llm

        summarizer = get_summarizer_llm(timeout_sec=eff_timeout, max_tokens=eff_max_tokens)

    if summarizer is None:
        return fallback_summary

    transcript_lines: List[str] = []
    if existing_summary.strip():
        transcript_lines.append(f"[已有摘要]: {existing_summary.strip()}")
    for idx, frame in enumerate(frames, 1):
        for msg in frame.messages:
            role = "用户" if isinstance(msg, HumanMessage) else ("工具" if isinstance(msg, ToolMessage) else "助手")
            snippet = _clean_summary_snippet(str(getattr(msg, "content", "") or ""), max_chars=220)
            if snippet:
                transcript_lines.append(f"[轮次{idx}-{role}]: {snippet}")

    prompt = [
        SystemMessage(
            content=(
                "你是内部对话摘要压缩器。请将以下超出上下文窗口的历史对话压缩为简明中文要点，"
                "保留关键事实、人名、物品、金额、工单号/审批单号及已确认结论；"
                "严禁输出思维链、JSON、内部标签或表情符号。"
            )
        ),
        HumanMessage(content="\n".join(transcript_lines)),
    ]

    clients = _collect_async_clients(summarizer)
    try:
        invoke_fn = summarizer.ainvoke

        async def _call_summarizer() -> Any:
            if _supports_config_kwarg(invoke_fn):
                return await invoke_fn(prompt, config={"callbacks": [], "tags": ["internal_summarizer"]})
            return await invoke_fn(prompt)

        resp = await asyncio.wait_for(_call_summarizer(), timeout=eff_timeout)
        raw_text = resp.content if hasattr(resp, "content") else str(resp or "")
        cleaned = _THINK_RE.sub("", str(raw_text or "")).strip()
        cleaned = _INTERNAL_TAG_RE.sub("", cleaned).strip()
        if not cleaned:
            return fallback_summary
        return _truncate_text_by_tokens(cleaned, budget=eff_max_tokens, notice="...[摘要已截断]")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.debug("[ContextWindow] Async summary fallback triggered (%s): %s", type(exc).__name__, exc)
        return fallback_summary
    finally:
        for client in clients:
            await close_if_not_pooled(client)


def schedule_background_summary(
    *,
    session_id: str,
    overflow_hash: str,
    frames: Sequence[AtomicTurnFrame],
    existing_summary: str = "",
    timeout_sec: Optional[float] = None,
    max_tokens: Optional[int] = None,
    llm: Optional[Any] = None,
) -> Optional[asyncio.Task[str]]:
    """Schedules non-blocking background summary refinement without delaying TTFT."""
    if not frames or not overflow_hash:
        return None
    cached = get_cached_summary(session_id, overflow_hash)
    if cached is not None:
        return None

    eff_timeout = max(
        0.1,
        float(timeout_sec if timeout_sec is not None else getattr(settings, "CONTEXT_SUMMARY_TIMEOUT", 3.0)),
    )
    eff_max_tokens = max(
        64,
        int(max_tokens if max_tokens is not None else getattr(settings, "CONTEXT_SUMMARY_MAX_TOKENS", 320)),
    )

    summarizer = llm
    if summarizer is None:
        from backend.core.llm import get_summarizer_llm

        summarizer = get_summarizer_llm(timeout_sec=eff_timeout, max_tokens=eff_max_tokens)

    if summarizer is None:
        det = build_deterministic_summary(
            frames,
            existing_summary=existing_summary,
            max_tokens=eff_max_tokens,
        )
        _store_cached_summary(session_id, overflow_hash, det)
        return None

    key = _summary_cache_key(session_id, overflow_hash)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return None

    with _BG_TASKS_LOCK:
        existing_task = _BG_SUMMARY_TASKS.get(key)
        if existing_task is not None and not existing_task.done():
            return existing_task

        frames_copy = tuple(frames)

        async def _run_and_cache() -> str:
            summary_text = await asummarize_overflow_frames(
                frames_copy,
                existing_summary=existing_summary,
                timeout_sec=eff_timeout,
                max_tokens=eff_max_tokens,
                llm=summarizer,
            )
            _store_cached_summary(session_id, overflow_hash, summary_text)
            return summary_text

        task = asyncio.create_task(_run_and_cache())
        _BG_SUMMARY_TASKS[key] = task

        def _cleanup(done_task: asyncio.Task[str]) -> None:
            with _BG_TASKS_LOCK:
                if _BG_SUMMARY_TASKS.get(key) is done_task:
                    _BG_SUMMARY_TASKS.pop(key, None)
            if not done_task.cancelled():
                try:
                    done_task.exception()
                except Exception:
                    pass

        task.add_done_callback(_cleanup)
        return task


async def aclose_background_summaries(timeout_sec: float = 1.0) -> None:
    """Awaits or cancels pending background summary tasks cleanly on shutdown."""
    with _BG_TASKS_LOCK:
        pending = [t for t in _BG_SUMMARY_TASKS.values() if not t.done()]
        _BG_SUMMARY_TASKS.clear()

    if not pending:
        return

    done, still_pending = await asyncio.wait(pending, timeout=max(0.05, float(timeout_sec)))
    for task in done:
        if not task.cancelled():
            try:
                task.exception()
            except Exception:
                pass
    for task in still_pending:
        task.cancel()
    if still_pending:
        await asyncio.gather(*still_pending, return_exceptions=True)


def format_dynamic_sections(sections: Sequence[Tuple[str, str]]) -> str:
    """Formats labeled dynamic context sections into a single body string."""
    blocks: List[str] = []
    for label, body in sections:
        clean_body = str(body or "").strip()
        if not clean_body:
            continue
        clean_label = str(label or "").strip()
        if clean_label:
            if clean_label.endswith(":") or clean_label.endswith("："):
                blocks.append(f"{clean_label}\n{clean_body}")
            else:
                blocks.append(f"{clean_label}:\n{clean_body}")
        else:
            blocks.append(clean_body)
    return "\n\n".join(blocks)


def _split_generate_messages(
    state_messages: Sequence[BaseMessage],
    last_query: str,
    last_user_msg: Optional[HumanMessage],
) -> Tuple[List[BaseMessage], HumanMessage]:
    msg_list = list(state_messages)
    last_human_idx = -1
    if last_user_msg is not None:
        for idx in range(len(msg_list) - 1, -1, -1):
            if msg_list[idx] is last_user_msg:
                last_human_idx = idx
                break
    if last_human_idx == -1:
        for idx in range(len(msg_list) - 1, -1, -1):
            if isinstance(msg_list[idx], HumanMessage) and not _is_dynamic_context_message(msg_list[idx]):
                last_human_idx = idx
                break

    if last_human_idx >= 0:
        prior = list(msg_list[:last_human_idx])
        final_user = last_user_msg if last_user_msg is not None else msg_list[last_human_idx]
    else:
        prior = list(msg_list)
        final_user = last_user_msg if last_user_msg is not None else HumanMessage(content=str(last_query or "您好"))

    assert isinstance(final_user, HumanMessage)
    return prior, final_user


def build_generate_prompt_messages(
    *,
    state_messages: Sequence[BaseMessage],
    dynamic_sections: Sequence[Tuple[str, str]],
    last_query: str,
    last_user_msg: Optional[HumanMessage] = None,
    system_instruction: str = "",
    include_admin_instruction: bool = True,
    prompt_mode: str = "general",
    conversation_summary: str = "",
    session_id: str = "",
    max_window_tokens: Optional[int] = None,
    history_budget_tokens: Optional[int] = None,
    tool_output_max_tokens: Optional[int] = None,
    summary_max_tokens: Optional[int] = None,
    allow_background_summary: bool = True,
) -> GeneratePromptBuildResult:
    """Builds Prefix-Cache-optimal prompt messages for generate_node.

    Layout:
      [0] SystemMessage(branch-scoped static prompt [+ optional static admin instruction])
      [1..k] Atomically windowed prior conversation turns (tiktoken budgeted)
      [k+1] HumanMessage([动态上下文] ...summary/user/tool/approval/rag_last...)
      [-1] Final user HumanMessage
    """
    base_static_sys = resolve_generate_system_prompt(prompt_mode)
    static_sys = base_static_sys
    if include_admin_instruction and system_instruction.strip():
        static_sys = f"{base_static_sys}\n\n【企业管理员附加行为规范指令】：\n{system_instruction.strip()}"
    sys_msg = SystemMessage(content=static_sys)

    prior_raw, final_user_msg = _split_generate_messages(state_messages, last_query, last_user_msg)

    window_max = max(
        512,
        int(max_window_tokens if max_window_tokens is not None else getattr(settings, "CONTEXT_WINDOW_MAX_TOKENS", 6000)),
    )
    hist_cap = max(
        0,
        int(
            history_budget_tokens
            if history_budget_tokens is not None
            else getattr(settings, "CONTEXT_HISTORY_BUDGET_TOKENS", 2500)
        ),
    )
    summary_cap = max(
        64,
        int(summary_max_tokens if summary_max_tokens is not None else getattr(settings, "CONTEXT_SUMMARY_MAX_TOKENS", 320)),
    )

    sys_tokens = count_message_tokens(sys_msg)
    user_tokens = count_message_tokens(final_user_msg)
    base_dyn_preview = format_dynamic_sections(dynamic_sections)
    base_dyn_tokens = count_text_tokens(base_dyn_preview) + 12 if base_dyn_preview else 0
    available_history_budget = min(
        hist_cap,
        max(0, window_max - sys_tokens - user_tokens - base_dyn_tokens - summary_cap),
    )

    window_res = fit_atomic_window(
        prior_raw,
        max_tokens=available_history_budget,
        tool_output_max_tokens=tool_output_max_tokens,
        keep_latest_frames=0,
    )

    existing_sum = (conversation_summary or "").strip()
    if window_res.overflow_frames:
        cached = get_cached_summary(session_id, window_res.overflow_hash)
        if cached is not None:
            effective_summary = cached
        else:
            effective_summary = build_deterministic_summary(
                window_res.overflow_frames,
                existing_summary=existing_sum,
                max_tokens=summary_cap,
            )
            if allow_background_summary:
                schedule_background_summary(
                    session_id=session_id,
                    overflow_hash=window_res.overflow_hash,
                    frames=window_res.overflow_frames,
                    existing_summary=existing_sum,
                    max_tokens=summary_cap,
                )
    else:
        effective_summary = existing_sum

    non_rag_sections: List[Tuple[str, str]] = []
    rag_sections: List[Tuple[str, str]] = []
    for label, body in dynamic_sections:
        if "参考制度" in label:
            rag_sections.append((label, body))
        else:
            non_rag_sections.append((label, body))

    ordered_sections: List[Tuple[str, str]] = list(non_rag_sections)
    if effective_summary:
        ordered_sections.append(("[对话历史摘要]", effective_summary))
    ordered_sections.extend(rag_sections)

    dyn_body = format_dynamic_sections(ordered_sections)
    prompt_messages: List[BaseMessage] = [sys_msg, *window_res.kept_messages]
    if dyn_body:
        prompt_messages.append(HumanMessage(content=f"{DYNAMIC_CONTEXT_HEADER}\n{dyn_body}"))
    prompt_messages.append(final_user_msg)

    total_tokens = sum(count_message_tokens(m) for m in prompt_messages)
    return GeneratePromptBuildResult(
        prompt_messages=prompt_messages,
        effective_summary=effective_summary,
        overflow_triggered=bool(window_res.overflow_frames),
        overflow_hash=window_res.overflow_hash,
        total_tokens=total_tokens,
        kept_history_tokens=window_res.total_tokens,
    )


def build_agent_prompt_messages(
    *,
    state_messages: Sequence[BaseMessage],
    metadata: Dict[str, Any],
    context_docs: Sequence[Dict[str, Any]],
    conversation_summary: str = "",
    session_id: str = "",
    max_window_tokens: Optional[int] = None,
    history_budget_tokens: Optional[int] = None,
    tool_output_max_tokens: Optional[int] = None,
    summary_max_tokens: Optional[int] = None,
    allow_background_summary: bool = True,
) -> AgentPromptBuildResult:
    """Builds Prefix-Cache-optimal prompt messages for multi-step ReAct agent_node.

    Layout:
      [0] SystemMessage(STATIC_AGENT_SYSTEM_PROMPT)
      [1..k] Atomically windowed prior conversation turns
      [k+1] HumanMessage([动态上下文] requester + summary + retrieved context snippets)
      [k+2..] Current ReAct turn (HumanMessage + AIMessage(tool_calls) + trimmed ToolMessages)
    """
    sys_msg = SystemMessage(content=STATIC_AGENT_SYSTEM_PROMPT)
    msg_list = list(state_messages)
    tool_cap = max(
        64,
        int(
            tool_output_max_tokens
            if tool_output_max_tokens is not None
            else getattr(settings, "CONTEXT_TOOL_OUTPUT_MAX_TOKENS", 1200)
        ),
    )

    last_human_idx = -1
    for idx in range(len(msg_list) - 1, -1, -1):
        if isinstance(msg_list[idx], HumanMessage) and not _is_dynamic_context_message(msg_list[idx]):
            last_human_idx = idx
            break

    if last_human_idx >= 0:
        prior_raw = msg_list[:last_human_idx]
        active_raw = msg_list[last_human_idx:]
    else:
        prior_raw = []
        active_raw = msg_list

    active_trimmed = [
        trim_tool_message(m, max_tokens=tool_cap) if isinstance(m, ToolMessage) else m
        for m in active_raw
    ]
    active_turn_msgs = sanitize_window_messages(active_trimmed)

    dyn_sections: List[Tuple[str, str]] = []
    requester_parts: List[str] = []
    if metadata.get("display_name"):
        requester_parts.append(f"姓名={metadata['display_name']}")
    if metadata.get("department"):
        requester_parts.append(f"部门={metadata['department']}")
    if metadata.get("user_role"):
        requester_parts.append(f"角色={metadata['user_role']}")
    if requester_parts:
        dyn_sections.append(("[当前用户信息]", "，".join(requester_parts)))

    rag_snippets: List[str] = []
    for idx, doc in enumerate(context_docs[:3], 1):
        snippet = str(doc.get("content") or "").strip()[:320]
        if snippet:
            src = str((doc.get("metadata") or {}).get("source_file") or f"制度片段{idx}")
            rag_snippets.append(f"[{idx}] 《{src}》: {snippet}")
    if rag_snippets:
        dyn_sections.append(("[已检索参考资料]", "\n".join(rag_snippets)))

    window_max = max(
        512,
        int(max_window_tokens if max_window_tokens is not None else getattr(settings, "CONTEXT_WINDOW_MAX_TOKENS", 6000)),
    )
    hist_cap = max(
        0,
        int(
            history_budget_tokens
            if history_budget_tokens is not None
            else getattr(settings, "CONTEXT_HISTORY_BUDGET_TOKENS", 2500)
        ),
    )
    summary_cap = max(
        64,
        int(summary_max_tokens if summary_max_tokens is not None else getattr(settings, "CONTEXT_SUMMARY_MAX_TOKENS", 320)),
    )

    sys_tokens = count_message_tokens(sys_msg)
    active_tokens = sum(count_message_tokens(m) for m in active_turn_msgs)
    base_dyn_preview = format_dynamic_sections(dyn_sections)
    base_dyn_tokens = count_text_tokens(base_dyn_preview) + 12 if base_dyn_preview else 0
    available_history_budget = min(
        hist_cap,
        max(0, window_max - sys_tokens - active_tokens - base_dyn_tokens - summary_cap),
    )

    window_res = fit_atomic_window(
        prior_raw,
        max_tokens=available_history_budget,
        tool_output_max_tokens=tool_cap,
        keep_latest_frames=0,
    )

    existing_sum = (conversation_summary or "").strip()
    if window_res.overflow_frames:
        cached = get_cached_summary(session_id, window_res.overflow_hash)
        if cached is not None:
            effective_summary = cached
        else:
            effective_summary = build_deterministic_summary(
                window_res.overflow_frames,
                existing_summary=existing_sum,
                max_tokens=summary_cap,
            )
            if allow_background_summary:
                schedule_background_summary(
                    session_id=session_id,
                    overflow_hash=window_res.overflow_hash,
                    frames=window_res.overflow_frames,
                    existing_summary=existing_sum,
                    max_tokens=summary_cap,
                )
    else:
        effective_summary = existing_sum

    ordered_sections: List[Tuple[str, str]] = []
    for label, body in dyn_sections:
        if label == "[当前用户信息]":
            ordered_sections.append((label, body))
    if effective_summary:
        ordered_sections.append(("[对话历史摘要]", effective_summary))
    for label, body in dyn_sections:
        if label != "[当前用户信息]":
            ordered_sections.append((label, body))

    dyn_body = format_dynamic_sections(ordered_sections)
    prompt_messages: List[BaseMessage] = [sys_msg, *window_res.kept_messages]
    if dyn_body:
        prompt_messages.append(HumanMessage(content=f"{DYNAMIC_CONTEXT_HEADER}\n{dyn_body}"))
    prompt_messages.extend(active_turn_msgs)

    total_tokens = sum(count_message_tokens(m) for m in prompt_messages)
    return AgentPromptBuildResult(
        prompt_messages=prompt_messages,
        effective_summary=effective_summary,
        overflow_triggered=bool(window_res.overflow_frames),
        overflow_hash=window_res.overflow_hash,
        total_tokens=total_tokens,
        kept_history_tokens=window_res.total_tokens,
    )


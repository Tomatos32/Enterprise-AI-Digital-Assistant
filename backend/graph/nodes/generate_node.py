"""Response Generation Node with RAG Grounding, Self-Correction & LLM Synthesis."""

import asyncio
from datetime import datetime, timezone
import hashlib
import logging
import math
from typing import Any, Dict, List, Optional, Tuple
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from backend.core.config import settings
from backend.core.context_window import (
    build_generate_prompt_messages,
    count_text_tokens,
    distill_approval_outcome,
    distill_tool_payload,
    filter_history_for_turn,
    format_requester_profile_section,
    strip_internal_answer_tags,
    strip_tool_receipt_noise,
    trim_tool_output,
)
from backend.core.llm import extract_token_usage, get_chat_llm
from backend.core.metrics import estimate_token_count, record_llm_cached_tokens, record_llm_tokens
from backend.core.runtime_config import get_runtime_config, resolve_active_engine_name
from backend.core.telemetry import record_generation_observation
import backend.db.session as db_session
from backend.graph.state import AgentState
from backend.models.approval import Approval

logger = logging.getLogger(__name__)


def _format_context_blocks(context: List[Dict[str, Any]], rag_top_k: int) -> str:
    """Formats deduplicated retrieved policy chunks for LLM grounding."""
    context_blocks: List[str] = []
    seen_fingerprints: set[str] = set()
    max_context_blocks = max(2, min(rag_top_k, 6))
    for doc in context:
        content_snippet = doc.get("content", "").strip()
        if not content_snippet:
            continue
        fp = hashlib.md5(content_snippet[:200].encode("utf-8")).hexdigest()
        if fp in seen_fingerprints:
            continue
        seen_fingerprints.add(fp)

        meta = doc.get("metadata", {})
        fname = (
            meta.get("source_file")
            or meta.get("filename")
            or meta.get("source")
            or f"制度文档_{len(context_blocks) + 1}"
        )
        fname = str(fname).replace("\\", "/").split("/")[-1]
        sec = meta.get("section_path") or meta.get("section_header") or ""
        header_str = f"【参考制度 {len(context_blocks) + 1}】《{fname}》" + (f" - {sec}" if sec else "")
        context_blocks.append(f"{header_str}\n{content_snippet}")
        if len(context_blocks) >= max_context_blocks:
            break
    return "\n\n".join(context_blocks)


def _build_audit_status_summary(metadata: Dict[str, Any]) -> str:
    """Builds an RBAC-aware read-only summary of pending approval workflows for /audit."""
    user_role = str(metadata.get("user_role") or "").strip().lower()
    if user_role not in ("manager", "admin"):
        role_hint = "普通员工" if user_role == "employee" else "未认证访客或非审批角色"
        return (
            f"当前身份为{role_hint}，暂无权限查阅全公司或部门待审批单据队列（仅部门主管或系统管理员可查阅与批复）。\n\n"
            "如需发起新的大额采购审批，您可以直接输入采购物品、数量与预估金额（例如：申请采购 MacBook Pro 1 台，单价 18000 元），"
            "系统将为您自动核对审批标准并流转至主管审核。"
        )

    try:
        with db_session.session_scope(db_session.SessionLocal) as db:
            pending_items = (
                db.query(Approval)
                .filter(Approval.status == "PENDING")
                .order_by(Approval.created_at.desc())
                .limit(5)
                .all()
            )
            total_pending = db.query(Approval).filter(Approval.status == "PENDING").count()
    except Exception as exc:
        logger.warning("[GenerateNode] Failed to query pending approvals for /audit: %s", exc)
        return "审批协同面板已就绪，请前往左侧导航栏「审批中心」查看最新待审批单据。"

    if total_pending == 0:
        return "当前暂无待处理的采购审批单据。您也可以随时前往左侧导航栏「审批中心」查看历史审批记录。"

    lines = [f"当前共有 **{total_pending}** 笔待审批采购单据（展示最新 {len(pending_items)} 笔）："]
    for item in pending_items:
        lines.append(
            f"- 单号 `{item.approval_id}`｜{item.item_name} × {item.quantity}｜总额 ￥{item.total_price:,.2f}｜申请部门：{item.department}"
        )
    lines.append("\n请前往左侧导航栏「审批中心」进行通过或驳回处理。")
    return "\n".join(lines)


def _safe_float(value: Any) -> Optional[float]:
    """Converts a numeric score metadata value to a finite float or None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return parsed


def resolve_effective_min_score(runtime_cfg: Any = None) -> float:
    """Resolves the active confidence floor (preferring rerank_min_score when exposed)."""
    cfg = runtime_cfg if runtime_cfg is not None else get_runtime_config()
    rerank_min = getattr(cfg, "rerank_min_score", None)
    raw_score = rerank_min if rerank_min is not None else getattr(cfg, "rag_min_score", 0.16)
    parsed = _safe_float(raw_score)
    return parsed if parsed is not None else 0.16


def _is_low_confidence_context(context: List[Dict[str, Any]], min_score: float = 0.16) -> bool:
    """Evaluates whether retrieved documents have sufficient relevance confidence

    to ground an answer, enforcing strict score thresholds without content-length bypasses.
    """
    if not context:
        return True

    effective_floor = max(0.01, float(min_score))
    for doc in context:
        if not isinstance(doc, dict):
            continue
        content = str(doc.get("content") or "").strip()
        meta = doc.get("metadata")
        if not isinstance(meta, dict):
            meta = {}

        # 1. Authoritative rerank_score: never allow bm25_score/dense score to override a low rerank_score
        raw_rerank = meta.get("rerank_score")
        if raw_rerank is not None:
            rerank_val = _safe_float(raw_rerank)
            if rerank_val is not None and rerank_val >= effective_floor:
                return False
            continue

        # 2. Dense vector similarity score fallback (when rerank_score is absent)
        raw_dense = meta.get("score")
        if raw_dense is not None:
            dense_val = _safe_float(raw_dense)
            if dense_val is not None and dense_val >= max(0.20, effective_floor):
                return False
            continue

        # 3. Sparse BM25 score fallback ONLY when neither rerank_score nor dense score is present
        raw_bm25 = meta.get("bm25_score")
        if raw_bm25 is not None:
            bm25_val = _safe_float(raw_bm25)
            if bm25_val is not None and bm25_val > 0.0 and content:
                return False

    return True


def _sanitize_internal_text(text: str) -> str:
    return strip_internal_answer_tags(text or "")


def _find_last_user_index(messages: List[BaseMessage]) -> int:
    for idx in range(len(messages) - 1, -1, -1):
        if isinstance(messages[idx], HumanMessage):
            return idx
    return -1


_STATELESS_FAULT_SYMPTOMS = (
    "坏了", "蓝屏", "黑屏", "花屏", "闪烁", "死机", "闪退", "卡死", "卡顿", "很卡",
    "断网", "掉线", "丢包", "连不上", "上不了网", "打不开", "开不了机", "无法登录",
    "无信号", "报错", "失灵", "没反应", "用不了",
)
_STATELESS_FAULT_EXCLUDES = (
    "怎么", "如何", "什么", "哪些", "多久", "几天", "吗", "？", "?",
    "帮我", "报修", "报备", "报障", "反馈", "上报", "登记", "工单",
    "修复", "维修", "修理", "借用", "租借", "外借", "借一台", "借个",
    "库存", "余量", "现货", "备货", "还有几台", "剩几台", "采购", "购买",
)


_INVENTORY_GUARD_KEYWORDS = (
    "库存", "余量", "现货", "备货", "配发", "配置", "型号", "电脑", "笔记本",
    "台式机", "显示器", "屏幕", "设备", "硬件", "备用机", "办公用品", "采购",
    "借用", "领用", "资产", "工位", "网络", "wifi", "wi-fi", "vpn", "报修",
    "键盘", "鼠标", "扩展坞", "打印机", "耳机", "macbook", "thinkpad",
    "iphone", "ipad", "mac studio", "pro display",
)
_INVENTORY_GUARD_CONTEXT_KEYWORDS = (
    "标准配置", "标准配发", "配发", "库存", "余量", "现货", "备货", "型号",
    "电脑", "笔记本", "台式机", "显示器", "屏幕", "设备", "硬件", "备用机",
    "办公用品", "借用", "领用", "报修", "键盘", "鼠标", "扩展坞", "打印机",
    "耳机", "macbook", "thinkpad", "iphone", "ipad", "mac studio", "pro display",
)


def _needs_inventory_guard(
    last_query: str,
    context: List[Dict[str, Any]],
    metadata: Dict[str, Any],
    action_context_text: str = "",
    is_symptom_fault: bool = False,
    intent: str = "",
) -> bool:
    """Returns True only when the active turn involves hardware, devices, inventory, faults, or approvals."""
    if is_symptom_fault or str(intent or "").strip().lower() == "approval":
        return True

    extracted_args = metadata.get("extracted_purchase_args")
    extracted_item = (
        str(extracted_args.get("item_name") or "") if isinstance(extracted_args, dict) else ""
    )
    direct_haystack = " ".join(
        [
            str(last_query or ""),
            str(action_context_text or ""),
            str(metadata.get("tool_hint") or ""),
            extracted_item,
        ]
    ).lower()
    if direct_haystack.strip() and any(kw in direct_haystack for kw in _INVENTORY_GUARD_KEYWORDS):
        return True

    if context:
        ctx_parts: List[str] = []
        for doc in context:
            if not isinstance(doc, dict):
                continue
            ctx_parts.append(str(doc.get("content") or ""))
            doc_meta = doc.get("metadata")
            if isinstance(doc_meta, dict):
                ctx_parts.append(str(doc_meta.get("source_file") or doc_meta.get("filename") or ""))
                ctx_parts.append(str(doc_meta.get("section_path") or doc_meta.get("section_header") or ""))
        ctx_haystack = " ".join(ctx_parts).lower()
        if ctx_haystack.strip() and any(kw in ctx_haystack for kw in _INVENTORY_GUARD_CONTEXT_KEYWORDS):
            return True

    return False


def _looks_like_symptom_only_fault(query: str) -> bool:
    q_l = (query or "").strip().lower()
    if not q_l:
        return False
    return any(s in q_l for s in _STATELESS_FAULT_SYMPTOMS) and not any(
        ex in q_l for ex in _STATELESS_FAULT_EXCLUDES
    )


def _synthesize_symptom_fault_reply(query: str) -> str:
    """Generates an empathetic, anti-hallucination offline reply for symptom-only hardware/network faults."""
    q_l = (query or "").lower()
    target = "设备"
    for item in ("显示器", "屏幕", "笔记本", "电脑", "键盘", "鼠标", "网络", "wifi", "wi-fi", "耳机", "扩展坞", "打印机"):
        if item in q_l:
            target = "Wi-Fi 网络" if item in ("wifi", "wi-fi") else item
            break
    return (
        f"了解到您的{target}当前出现了异常，这确实会影响正常办公。"
        "目前我这边还没有执行实时库存查询，也没有为您自动提交报修或借用工单。\n\n"
        "如果您需要协助，可以直接告诉我您希望优先处理的事项：\n"
        "1. 帮您提交 IT 故障报修工单，安排运维同事排查处理；\n"
        "2. 帮您申请借用临时备用设备，或先帮您查询当前仓库的实时库存余量。"
    )


def _split_turn_context(
    messages: List[BaseMessage],
) -> Tuple[Optional[HumanMessage], List[ToolMessage]]:
    """Finds the last HumanMessage and current-turn ToolMessages."""
    last_human_idx = -1
    for idx in range(len(messages) - 1, -1, -1):
        if isinstance(messages[idx], HumanMessage):
            last_human_idx = idx
            break

    if last_human_idx == -1:
        turn_tools: List[ToolMessage] = [m for m in messages if isinstance(m, ToolMessage)]
        return None, turn_tools

    turn_tools = [m for m in messages[last_human_idx + 1 :] if isinstance(m, ToolMessage)]
    last_human = messages[last_human_idx]
    assert isinstance(last_human, HumanMessage)
    return last_human, turn_tools


def _format_turn_tool_outputs(turn_tools: List[ToolMessage], fallback_output: Any) -> str:
    """Formats executed tool outputs into concise human-friendly business facts without raw IDs or SLA dumps."""
    tool_budget = max(128, int(getattr(settings, "CONTEXT_TOOL_OUTPUT_MAX_TOKENS", 1200)))
    parts: List[str] = []
    for tm in turn_tools:
        t_name = str(getattr(tm, "name", "") or "tool")
        raw = str(getattr(tm, "content", "") or "").strip()
        if not raw:
            continue
        distilled = distill_tool_payload(t_name, raw)
        if not distilled:
            continue
        parts.append(trim_tool_output(distilled, max_tokens=tool_budget, tool_name=t_name))
    if parts:
        return "\n".join(parts)
    if fallback_output is None:
        return "相关业务操作已完成，您可以在「工单中心」查看进度。"
    distilled_fb = distill_tool_payload("tool", fallback_output) or "相关业务操作已完成。"
    return trim_tool_output(distilled_fb, max_tokens=tool_budget)


async def generate_node(state: AgentState) -> Dict[str, Any]:
    """Response Generation Node that synthesizes state messages, retrieved context,

    and tool execution status via Prefix-Cache-optimal layout & atomic context windowing.
    """
    messages: List[BaseMessage] = list(state.get("messages", []))
    last_human_idx = _find_last_user_index(messages)
    last_user_msg, turn_tool_msgs = _split_turn_context(messages)
    prior_msgs = messages[:last_human_idx] if last_human_idx >= 0 else []
    last_query = str(last_user_msg.content) if last_user_msg is not None else (
        str(messages[-1].content) if messages else "您好"
    )
    context = state.get("context", [])
    intent = state.get("intent", "chat")
    metadata = state.get("metadata", {})
    secondary_intent = str(state.get("secondary_intent") or metadata.get("secondary_intent") or "").strip().lower()
    override_intent = str(metadata.get("override_intent") or "").strip().lower()
    is_generate_override = (override_intent == "generate") or (str(intent).strip().lower() == "generate")

    runtime_cfg = get_runtime_config()
    effective_min_score = resolve_effective_min_score(runtime_cfg)
    llm: Any = None
    used_local_deterministic = False
    prompt_mode = "chat"
    answer_kind = "chat"
    action_context_text = ""
    has_rag_grounding = False
    slash_command = str(metadata.get("slash_command") or "").strip().lower()
    is_manager_audit = slash_command == "audit_status"
    has_tool_executed = bool(metadata.get("tool_executed"))
    has_approval_executed = bool(metadata.get("approval_executed"))
    needs_slot_clarification = bool(metadata.get("slot_clarification_needed"))
    is_slot_clarification_cancelled = str(metadata.get("routing_reason") or "").strip() == "slot_clarification_cancelled"
    is_clarify_route = bool(metadata.get("clarify_route"))
    react_halted = bool(metadata.get("react_halted"))
    agent_draft_answer = _sanitize_internal_text(str(metadata.get("agent_draft_answer") or ""))
    has_agent_outcome = (intent == "agent") or bool(agent_draft_answer) or react_halted or len(turn_tool_msgs) > 1
    kb_tool_ran = any(
        str(getattr(tm, "name", "") or "") == "search_knowledge_base" for tm in turn_tool_msgs
    ) or (has_tool_executed and str(metadata.get("tool_hint") or "") == "search_knowledge_base")
    is_compound_retrieve = bool(secondary_intent) or bool(metadata.get("_retrieval_pass_1_done"))
    allow_action_rag_context = is_compound_retrieve or kb_tool_ran or is_generate_override

    raw_tool_out_for_inv = str(metadata.get("tool_output") or "")
    inventory_queried = (
        any(str(getattr(tm, "name", "") or "") == "query_inventory" for tm in turn_tool_msgs)
        or str(metadata.get("tool_hint") or "") == "query_inventory"
        or (
            has_tool_executed
            and not turn_tool_msgs
            and ("库存" in raw_tool_out_for_inv or '"stock"' in raw_tool_out_for_inv)
        )
    )
    is_symptom_fault = bool(metadata.get("symptom_only_fault")) or (
        intent == "chat"
        and not slash_command
        and not needs_slot_clarification
        and not is_clarify_route
        and not has_tool_executed
        and not has_approval_executed
        and _looks_like_symptom_only_fault(last_query)
    )

    dynamic_sections: List[Tuple[str, str]] = []
    profile_section = format_requester_profile_section(metadata, include_tenant=True)
    if profile_section is not None:
        dynamic_sections.append(profile_section)

    # 0. Explicit Deterministic System Slash Commands (/help, /audit read-only status)
    if slash_command == "help":
        from backend.core.llm import LocalEnterpriseChatModel

        llm = LocalEnterpriseChatModel(streaming=True)
        used_local_deterministic = True
        prompt_mode = "chat"
        dynamic_sections.append(("[Slash Command: /help]", "输出标准企业智能助手能力与快捷指令指引。"))

    elif slash_command == "audit_status":
        from backend.core.llm import LocalEnterpriseChatModel

        llm = LocalEnterpriseChatModel(streaming=True)
        used_local_deterministic = True
        prompt_mode = "chat"
        audit_summary = await asyncio.to_thread(_build_audit_status_summary, metadata)
        dynamic_sections.append(("[Slash Command: /audit_status]", "原样汇报真实数据库待审批核验结果"))
        dynamic_sections.append(("[Audit Summary]:", audit_summary))

    # 0.5. Semantic Slot Clarification Branch (deterministic zero-hallucination pass-through)
    elif needs_slot_clarification:
        from backend.core.llm import LocalEnterpriseChatModel

        llm = LocalEnterpriseChatModel(streaming=True)
        used_local_deterministic = True
        prompt_mode = "chat"
        clarification_text = str(
            metadata.get("slot_clarification_question")
            or "您好，为确保业务准确办理，请补充必要的业务参数信息。"
        ).strip()
        dynamic_sections.append(
            ("[Slot Clarification Needed]", "请原样清晰地向用户追问缺失的业务参数，严禁编造数据或使用表情符号。")
        )
        dynamic_sections.append(("[Clarification Question]:", clarification_text))

    elif is_slot_clarification_cancelled:
        from backend.core.llm import LocalEnterpriseChatModel

        llm = LocalEnterpriseChatModel(streaming=True)
        used_local_deterministic = True
        prompt_mode = "chat"
        dynamic_sections.append(
            (
                "[Slot Clarification Cancelled]",
                "好的，已为您取消当前申请流程。如果后续有其他需要协助的事项，例如查询公司制度、提交工单或办理业务，请随时告诉我。",
            )
        )

    elif is_clarify_route:
        from backend.core.llm import LocalEnterpriseChatModel
        from backend.graph.routing.semantic_router import build_clarify_route_reply

        llm = LocalEnterpriseChatModel(streaming=True)
        used_local_deterministic = True
        prompt_mode = "chat"
        answer_kind = "chat"
        raw_candidates = metadata.get("clarify_candidates")
        clarify_candidates = raw_candidates if isinstance(raw_candidates, (list, tuple)) else None
        dynamic_sections.append(
            ("[Agent Draft Synthesis]:", build_clarify_route_reply(clarify_candidates))
        )

    # 1. Approval Execution Branch (standalone or compound retrieve -> approval)
    elif has_approval_executed:
        prompt_mode = "approval"
        answer_kind = "approval"
        approval_res = metadata.get("approval_result", {})
        last_approval_msg = ""
        for m in reversed(messages):
            if isinstance(m, AIMessage) and str(m.content).strip():
                last_approval_msg = str(m.content).strip()
                break
        approval_block = distill_approval_outcome(
            approval_res,
            raw_text=last_approval_msg,
            extracted_args=metadata.get("extracted_purchase_args"),
        )
        action_context_text = approval_block
        dynamic_sections.append(("[Approval Execution Result]:", approval_block))
        if allow_action_rag_context and context and not _is_low_confidence_context(context, min_score=effective_min_score):
            context_text = _format_context_blocks(context, runtime_cfg.rag_top_k)
            if context_text:
                has_rag_grounding = True
                dynamic_sections.append(("【参考制度依据】：", context_text))

    # 2. Tool / Multi-Step ReAct Execution Branch (standalone, compound retrieve -> tool, or agent loop)
    elif has_tool_executed or has_agent_outcome:
        prompt_mode = "tool"
        answer_kind = "tool"
        has_real_tools = has_tool_executed or bool(turn_tool_msgs)
        rag_context_text = ""
        if allow_action_rag_context and context and not _is_low_confidence_context(context, min_score=effective_min_score):
            rag_context_text = _format_context_blocks(context, runtime_cfg.rag_top_k)
            has_rag_grounding = bool(rag_context_text)

        if has_agent_outcome and not has_real_tools and not react_halted:
            prompt_mode = "rag" if rag_context_text else "chat"
            answer_kind = "rag" if rag_context_text else "chat"
            draft_source = agent_draft_answer or str(last_query)
            dynamic_sections.append(("[Agent Draft Synthesis]:", draft_source))
        elif has_agent_outcome and not has_tool_executed and react_halted:
            partial_output = (
                _format_turn_tool_outputs(turn_tool_msgs, metadata.get("tool_output", ""))
                if (turn_tool_msgs or metadata.get("tool_output"))
                else ""
            )
            action_context_text = partial_output or agent_draft_answer
            dynamic_sections.append(
                ("[Partial Progress Summary]:", partial_output or agent_draft_answer or str(last_query))
            )
        else:
            tool_output = _format_turn_tool_outputs(turn_tool_msgs, metadata.get("tool_output"))
            action_context_text = tool_output
            dynamic_sections.append(("[Tool Execution Result]:", tool_output))
            if agent_draft_answer and "{" not in agent_draft_answer and "TICK-" not in agent_draft_answer:
                dynamic_sections.append(("[Agent Draft Synthesis]:", agent_draft_answer))

        if rag_context_text:
            dynamic_sections.append(("【参考制度依据】：", rag_context_text))

    # 3. RAG Knowledge Retrieval Branch
    elif intent == "retrieve":
        is_low_conf = _is_low_confidence_context(context, min_score=effective_min_score)

        if is_low_conf or not context:
            # Engineering-layer hard refusal: force deterministic local streaming synthesis
            # and NEVER invoke external get_chat_llm() on low-confidence retrieval.
            from backend.core.llm import LocalEnterpriseChatModel

            llm = LocalEnterpriseChatModel(streaming=True)
            used_local_deterministic = True
            prompt_mode = "chat"
            answer_kind = "refusal"
            dynamic_sections.append(
                (
                    "[Self-Correction: Low Confidence / No Direct Match]",
                    "经企业规章知识库检索，未发现与用户提问直接匹配的高置信度制度条款。"
                    "请严格遵循合规自反思原则，告知用户暂无直接依据，提供合理的归口部门咨询建议，严禁捏造事实。",
                )
            )
        else:
            prompt_mode = "rag"
            answer_kind = "rag"
            context_text = _format_context_blocks(context, runtime_cfg.rag_top_k)
            dynamic_sections.append(("【参考制度依据】：", context_text))

    elif is_generate_override and context and not _is_low_confidence_context(context, min_score=effective_min_score):
        prompt_mode = "rag"
        answer_kind = "rag"
        context_text = _format_context_blocks(context, runtime_cfg.rag_top_k)
        dynamic_sections.append(("【参考制度依据】：", context_text))

    # 4. Conversational Chat Branch (including symptom-only hardware/network fault guidance)
    effective_guard_context = context if (has_rag_grounding or prompt_mode == "rag") else []
    effective_guard_intent = "approval" if has_approval_executed else intent
    if (
        (not used_local_deterministic)
        and (not inventory_queried)
        and _needs_inventory_guard(
            last_query=last_query,
            context=effective_guard_context,
            metadata=metadata,
            action_context_text=action_context_text,
            is_symptom_fault=is_symptom_fault,
            intent=effective_guard_intent,
        )
    ):
        insert_idx = 1 if profile_section is not None else 0
        dynamic_sections.insert(
            insert_idx,
            (
                "[实时库存状态]",
                "本轮未执行 query_inventory 实时库存查询。严禁编造或推断具体库存台数、现货余量或仓库型号；"
                "制度文档中的标准配发型号仅代表岗位配置标准，不等同于实时库存。",
            ),
        )
    if not used_local_deterministic:
        current_date = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
        dynamic_sections.insert(0, ("[当前日期]", current_date))

    # Resolve chat LLM only for non-deterministic branches
    if llm is None:
        llm = get_chat_llm()

    if is_symptom_fault and not used_local_deterministic and not has_tool_executed and not has_approval_executed:
        from backend.core.llm import LocalEnterpriseChatModel

        dynamic_sections.append(
            (
                "[当前情境：个人设备/网络故障说明]",
                "用户仅陈述了当前个人设备或网络故障，尚未提出借用申请、报修工单或库存查询。"
                "请先温和理解并简洁确认当前故障情况，主动询问是否需要帮您查询实时库存、申请借用备用设备或提交 IT 报修工单；"
                "严禁重复前序假设岗位的标准配置，严禁编造库存型号或台数，严禁使用表情符号。",
            )
        )
        if isinstance(llm, LocalEnterpriseChatModel):
            dynamic_sections.append(("[Agent Draft Synthesis]:", _synthesize_symptom_fault_reply(last_query)))

    extra_instruction = runtime_cfg.system_prompt_instruction.strip()
    raw_summary = str(state.get("conversation_summary") or "")
    filtered_prior, filtered_summary = filter_history_for_turn(
        prior_msgs,
        intent=str(intent),
        secondary_intent=secondary_intent,
        metadata=metadata,
        conversation_summary=raw_summary,
        current_query=last_query,
    )
    filtered_state_messages = (
        [*filtered_prior, last_user_msg]
        if last_user_msg is not None
        else list(messages)
    )
    prompt_build = build_generate_prompt_messages(
        state_messages=filtered_state_messages,
        dynamic_sections=dynamic_sections,
        last_query=last_query,
        last_user_msg=last_user_msg,
        system_instruction=extra_instruction,
        include_admin_instruction=not used_local_deterministic,
        prompt_mode=prompt_mode,
        conversation_summary=filtered_summary,
        session_id=str(state.get("session_id") or ""),
        allow_background_summary=not used_local_deterministic,
    )
    prompt_messages = prompt_build.prompt_messages

    # Invoke LLM (under LangGraph astream_events, this triggers on_chat_model_stream)
    response_obj: Any = None
    used_fallback = False
    try:
        response_obj = await llm.ainvoke(prompt_messages)
        raw_content = response_obj.content if hasattr(response_obj, "content") else response_obj
        answer_text = raw_content if isinstance(raw_content, str) else str(raw_content)
        if not answer_text or not answer_text.strip():
            logger.warning("[GenerateNode] LLM returned empty content. Using domain fallback synthesis.")
            from backend.core.llm import LocalEnterpriseChatModel
            if is_symptom_fault and not has_tool_executed and not has_approval_executed:
                answer_text = _synthesize_symptom_fault_reply(last_query)
            else:
                answer_text = (
                    agent_draft_answer
                    if (has_agent_outcome and not (has_tool_executed or bool(turn_tool_msgs)) and agent_draft_answer)
                    else LocalEnterpriseChatModel()._synthesize_response(prompt_messages)
                )
            used_fallback = True
    except Exception as exc:
        logger.warning(f"[GenerateNode] LLM invocation failed ({exc}). Using direct fallback.")
        from backend.core.llm import LocalEnterpriseChatModel
        if is_symptom_fault and not has_tool_executed and not has_approval_executed:
            answer_text = _synthesize_symptom_fault_reply(last_query)
        else:
            answer_text = (
                agent_draft_answer
                if (has_agent_outcome and not (has_tool_executed or bool(turn_tool_msgs)) and agent_draft_answer)
                else LocalEnterpriseChatModel()._synthesize_response(prompt_messages)
            )
        used_fallback = True

    if (
        has_agent_outcome
        and not (has_tool_executed or bool(turn_tool_msgs))
        and not react_halted
        and agent_draft_answer
        and runtime_cfg.llm_provider == "local_fallback"
    ):
        answer_text = agent_draft_answer

    answer_text = strip_internal_answer_tags(answer_text)
    if answer_kind in ("tool", "approval") and not is_manager_audit:
        answer_text = strip_tool_receipt_noise(answer_text, include_sla_priority=not has_rag_grounding)

    if not answer_text:
        from backend.core.llm import LocalEnterpriseChatModel

        answer_text = strip_internal_answer_tags(
            LocalEnterpriseChatModel()._synthesize_response(prompt_messages)
        )
        used_fallback = True

    if answer_kind in ("tool", "approval") and not is_manager_audit:
        raw_tool_out_str = str(metadata.get("tool_output") or "")
        expects_ticket_center = (
            "工单中心" in action_context_text
            or (
                bool(metadata.get("tool_executed"))
                and any(
                    kw in raw_tool_out_str
                    for kw in ("ticket_id", "TICK-", "TICKET-", "approval_id", "purchase_id", "工单")
                )
            )
            or (
                answer_kind == "approval"
                and not any(kw in answer_text for kw in ("失败", "未能"))
            )
        )
        if expects_ticket_center and "工单中心" not in answer_text:
            base = answer_text.rstrip()
            if base and base[-1] not in "。！？.!?":
                base += "。"
            answer_text = f"{base}您可以在「工单中心」随时查看最新进度。"

    # Emit LLM token consumption & KV prefix cached_tokens telemetry
    parsed_usage = (
        extract_token_usage(response_obj)
        if (response_obj is not None and not used_fallback)
        else {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0}
    )
    input_tokens = parsed_usage["input_tokens"]
    output_tokens = parsed_usage["output_tokens"]
    cached_tokens = 0 if (used_fallback or used_local_deterministic) else parsed_usage["cached_tokens"]
    if input_tokens <= 0:
        prompt_text = "\n".join(str(getattr(m, "content", "")) for m in prompt_messages)
        input_tokens = count_text_tokens(prompt_text) or estimate_token_count(prompt_text)
    if output_tokens <= 0:
        output_tokens = estimate_token_count(answer_text)

    metric_model = (
        "local-enterprise-agent-v1"
        if (used_fallback or used_local_deterministic or runtime_cfg.llm_provider == "local_fallback")
        else (runtime_cfg.llm_model or resolve_active_engine_name(runtime_cfg))
    )
    record_llm_tokens(metric_model, "input", input_tokens)
    record_llm_tokens(metric_model, "output", output_tokens)
    record_llm_cached_tokens(metric_model, cached_tokens)

    resp_meta = getattr(response_obj, "response_metadata", None) if response_obj is not None else None
    prompt_cache_hit = bool(isinstance(resp_meta, dict) and resp_meta.get("cached"))
    cache_hit = prompt_cache_hit or (cached_tokens > 0)
    record_generation_observation(
        model=metric_model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_tokens=cached_tokens,
        cache_hit=cache_hit,
        used_fallback=bool(used_fallback or used_local_deterministic),
        intent=intent,
        trace_id=str(metadata.get("trace_id") or "") or None,
        session_id=str(state.get("session_id") or "") or None,
    )

    out_meta = dict(metadata) if isinstance(metadata, dict) else {}
    out_meta["answer_kind"] = answer_kind
    out_state: Dict[str, Any] = {
        "messages": [AIMessage(content=answer_text)],
        "current_step": "completed",
        "metadata": out_meta,
    }
    if prompt_build.effective_summary:
        out_state["conversation_summary"] = prompt_build.effective_summary
    elif raw_summary and not filtered_summary:
        out_state["conversation_summary"] = ""
    return out_state

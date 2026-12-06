"""Response Generation Node with RAG Grounding, Self-Correction & LLM Synthesis."""

import hashlib
import json
import logging
import math
import re
from typing import Any, Dict, List, Optional, Tuple
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

from backend.core.llm import get_chat_llm
from backend.core.metrics import estimate_token_count, record_llm_tokens
from backend.core.runtime_config import get_runtime_config, resolve_active_engine_name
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
        with db_session.SessionLocal() as db:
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

        # 3. Graph RAG topological reasoning context (when triples are matched with non-empty content)
        if meta.get("type") == "graph_rag_topological_reasoning":
            try:
                triples_count = int(meta.get("triples_count") or 0)
            except (TypeError, ValueError):
                triples_count = 0
            if triples_count > 0 and content:
                return False
            continue

        # 4. Sparse BM25 score fallback ONLY when neither rerank_score nor dense score is present
        raw_bm25 = meta.get("bm25_score")
        if raw_bm25 is not None:
            bm25_val = _safe_float(raw_bm25)
            if bm25_val is not None and bm25_val > 0.0 and content:
                return False

    return True


_INTERNAL_JARGON_RE = re.compile(
    r"(?:CIRCUIT_BREAKER|VALIDATION_EXHAUSTED|VALIDATION_ERROR|MAX_STEPS_EXCEEDED|TOKEN_BUDGET_EXCEEDED|<think>.*?</think>)",
    flags=re.S | re.I,
)


def _sanitize_internal_text(text: str) -> str:
    cleaned = _INTERNAL_JARGON_RE.sub("", text or "").strip()
    return re.sub(r"\n{3,}", "\n\n", cleaned)


def _split_turn_context(
    messages: List[BaseMessage],
) -> Tuple[Optional[HumanMessage], List[BaseMessage], List[ToolMessage]]:
    """Finds last HumanMessage, clean prior conversational history, and current-turn ToolMessages."""
    last_human_idx = -1
    for idx in range(len(messages) - 1, -1, -1):
        if isinstance(messages[idx], HumanMessage):
            last_human_idx = idx
            break

    if last_human_idx == -1:
        history: List[BaseMessage] = [
            m
            for m in messages[-4:]
            if isinstance(m, (HumanMessage, AIMessage)) and not getattr(m, "tool_calls", None)
        ]
        turn_tools: List[ToolMessage] = [m for m in messages if isinstance(m, ToolMessage)]
        return None, history, turn_tools

    raw_prior = messages[max(0, last_human_idx - 6) : last_human_idx]
    clean_history: List[BaseMessage] = [
        m
        for m in raw_prior
        if isinstance(m, (HumanMessage, AIMessage)) and not getattr(m, "tool_calls", None)
    ]
    turn_tools = [m for m in messages[last_human_idx + 1 :] if isinstance(m, ToolMessage)]
    last_human = messages[last_human_idx]
    assert isinstance(last_human, HumanMessage)
    return last_human, clean_history[-4:], turn_tools


def _format_turn_tool_outputs(turn_tools: List[ToolMessage], fallback_output: Any) -> str:
    """Formats clean executed tool outputs for synthesis while stripping internal validation/breaker codes."""
    parts: List[str] = []
    for tm in turn_tools:
        t_name = str(getattr(tm, "name", "") or "tool")
        raw = str(getattr(tm, "content", "") or "").strip()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except Exception:
            parts.append(f"[{t_name}]: {_sanitize_internal_text(raw)}")
            continue
        if isinstance(parsed, dict) and str(parsed.get("status", "")).upper() in (
            "VALIDATION_ERROR",
            "VALIDATION_EXHAUSTED",
            "CIRCUIT_BREAKER",
        ):
            continue
        parts.append(f"[{t_name}]: {json.dumps(parsed, ensure_ascii=False)}")
    if parts:
        return "\n".join(parts)
    if fallback_output is None:
        return "Success"
    raw_fb = json.dumps(fallback_output, ensure_ascii=False) if isinstance(fallback_output, (dict, list)) else str(fallback_output)
    return _sanitize_internal_text(raw_fb) or "已完成协同检查与部分查询。"


async def generate_node(state: AgentState) -> Dict[str, Any]:
    """Response Generation Node that synthesizes state messages, retrieved context,

    and tool execution status via LangChain Chat Model to produce final AI response.
    """
    messages: List[BaseMessage] = list(state.get("messages", []))
    last_user_msg, clean_history, turn_tool_msgs = _split_turn_context(messages)
    last_query = str(last_user_msg.content) if last_user_msg is not None else (
        str(messages[-1].content) if messages else "您好"
    )
    context = state.get("context", [])
    intent = state.get("intent", "chat")
    metadata = state.get("metadata", {})

    runtime_cfg = get_runtime_config()
    effective_min_score = resolve_effective_min_score(runtime_cfg)
    llm: Any = None
    used_local_deterministic = False
    slash_command = str(metadata.get("slash_command") or "").strip().lower()
    has_tool_executed = bool(metadata.get("tool_executed"))
    has_approval_executed = bool(metadata.get("approval_executed"))
    needs_slot_clarification = bool(metadata.get("slot_clarification_needed"))
    react_halted = bool(metadata.get("react_halted"))
    agent_draft_answer = _sanitize_internal_text(str(metadata.get("agent_draft_answer") or ""))
    has_agent_outcome = (intent == "agent") or bool(agent_draft_answer) or react_halted or len(turn_tool_msgs) > 1

    # 0. Explicit Deterministic System Slash Commands (/help, /audit read-only status)
    # Synthesize via deterministic local streaming model so real DB approval rows & exact
    # command guides are NEVER hallucinated or distorted by small LLMs.
    if slash_command == "help":
        from backend.core.llm import LocalEnterpriseChatModel

        llm = LocalEnterpriseChatModel(streaming=True)
        used_local_deterministic = True
        system_prompt = (
            "你是一位专业、亲切的企业 AI 智能助手。\n"
            "[Slash Command: /help]\n"
            "输出标准企业智能助手能力与快捷指令指引。"
        )

    elif slash_command == "audit_status":
        from backend.core.llm import LocalEnterpriseChatModel

        llm = LocalEnterpriseChatModel(streaming=True)
        used_local_deterministic = True
        audit_summary = _build_audit_status_summary(metadata)
        system_prompt = (
            "你是一位严谨的企业 AI 智能助手。\n"
            "[Slash Command: /audit_status]\n"
            "原样汇报真实数据库待审批核验结果：\n\n"
            f"[Audit Summary]:\n{audit_summary}"
        )

    # 0.5. Semantic Slot Clarification Branch (deterministic zero-hallucination pass-through)
    elif needs_slot_clarification:
        from backend.core.llm import LocalEnterpriseChatModel

        llm = LocalEnterpriseChatModel(streaming=True)
        used_local_deterministic = True
        clarification_text = str(
            metadata.get("slot_clarification_question")
            or "您好，为确保业务准确办理，请补充必要的业务参数信息。"
        ).strip()
        system_prompt = (
            "你是一位专业严谨的企业 AI 智能助手。\n"
            "[Slot Clarification Needed]\n"
            "请原样清晰地向用户追问缺失的业务参数，严禁编造数据或使用表情符号：\n\n"
            f"[Clarification Question]:\n{clarification_text}"
        )

    # 1. Approval Execution Branch (standalone or compound retrieve -> approval)
    elif has_approval_executed:
        approval_res = metadata.get("approval_result", {})
        last_approval_msg = ""
        for m in reversed(messages):
            if isinstance(m, AIMessage) and str(m.content).strip():
                last_approval_msg = str(m.content).strip()
                break
        approval_block = last_approval_msg or str(approval_res)
        rag_block = ""
        if context and not _is_low_confidence_context(context, min_score=effective_min_score):
            context_text = _format_context_blocks(context, runtime_cfg.rag_top_k)
            if context_text:
                rag_block = f"\n\n【参考制度依据】：\n{context_text}"
        system_prompt = (
            "你是一位专业严谨的企业 AI 智能助手。\n"
            "审批流程节点已执行完成，请向用户清晰确认审批结果与后续推进步骤；"
            "若附带【参考制度依据】，请同步简要引用制度文件名作为合规依据。\n\n"
            f"[Approval Execution Result]:\n{approval_block}{rag_block}"
        )

    # 2. Tool / Multi-Step ReAct Execution Branch (standalone, compound retrieve -> tool, or agent loop)
    elif has_tool_executed or has_agent_outcome:
        has_real_tools = has_tool_executed or bool(turn_tool_msgs)
        rag_block = ""
        if context and not _is_low_confidence_context(context, min_score=effective_min_score):
            context_text = _format_context_blocks(context, runtime_cfg.rag_top_k)
            if context_text:
                rag_block = f"\n\n【参考制度依据】：\n{context_text}"

        if has_agent_outcome and not has_real_tools and not react_halted:
            # Agent completed directly via draft/conversational synthesis without calling any tools
            draft_source = agent_draft_answer or str(last_query)
            if rag_block:
                system_prompt = (
                    "你是一位专业严谨的企业 AI 数字员工助手。\n"
                    "请结合以下企业规章制度依据与协同草稿，准确、亲切地回答用户问题并在末尾标注【依据制度】。\n\n"
                    f"[Agent Draft Synthesis]:\n{draft_source}{rag_block}"
                )
            else:
                system_prompt = (
                    "你是一位专业、亲切的企业 AI 数字员工助手。\n"
                    "请以专业礼貌的语气直接、准确地向用户回复以下协同总结内容，严禁提及底层技术代号或使用表情符号：\n\n"
                    f"[Agent Draft Synthesis]:\n{draft_source}"
                )
        elif has_agent_outcome and not has_tool_executed and react_halted:
            partial_output = (
                _format_turn_tool_outputs(turn_tool_msgs, metadata.get("tool_output", ""))
                if turn_tool_msgs
                else _sanitize_internal_text(str(metadata.get("tool_output") or ""))
            )
            system_prompt = (
                "你是一位专业严谨的企业 AI 数字员工助手。\n"
                "多步协同流程因参数缺失或安全步数限制已安全收敛，请以亲切专业的中文向用户说明当前已完成的检查状态，"
                "并提示用户补充明确参数后再试。严禁使用任何系统内部英文代号或技术术语。\n\n"
                f"[Partial Progress Summary]:\n{agent_draft_answer or partial_output or str(last_query)}{rag_block}"
            )
        else:
            tool_output = (
                _format_turn_tool_outputs(turn_tool_msgs, metadata.get("tool_output", "Success"))
                if turn_tool_msgs
                else _sanitize_internal_text(str(metadata.get("tool_output", "Success")))
            )
            draft_block = f"\n\n[Agent Draft Synthesis]:\n{agent_draft_answer}" if agent_draft_answer else ""
            if rag_block:
                system_prompt = (
                    "你是一位高效的企业 AI 数字员工助手。\n"
                    "已核对企业规章制度并完成业务系统操作。请在回答首行标注 `[Tool Answer]: `，"
                    "先简明列出关键制度标准，再原样准确汇报所有工具执行结果（严禁改动单号、金额或人名），并在末尾标注【依据制度】。\n\n"
                    f"[Tool Execution Result]:\n{tool_output}{draft_block}{rag_block}"
                )
            else:
                system_prompt = (
                    "你是一位高效的企业 AI 数字员工助手。\n"
                    "业务系统操作已执行完成。请在回答首行标注 `[Tool Answer]: `，"
                    "原样准确向用户汇总汇报以下所有执行结果（必须保留原文中的工单号、单号与具体数据，严禁篡改）与后续步骤。\n\n"
                    f"[Tool Execution Result]:\n{tool_output}{draft_block}"
                )

    # 3. RAG Knowledge Retrieval Branch
    elif intent == "retrieve":
        is_low_conf = _is_low_confidence_context(context, min_score=effective_min_score)

        if is_low_conf or not context:
            # Engineering-layer hard refusal: force deterministic local streaming synthesis
            # and NEVER invoke external get_chat_llm() on low-confidence retrieval.
            from backend.core.llm import LocalEnterpriseChatModel

            llm = LocalEnterpriseChatModel(streaming=True)
            used_local_deterministic = True
            system_prompt = (
                "你是一位严谨的企业 AI 数字员工助手。\n"
                "[Self-Correction: Low Confidence / No Direct Match]\n"
                "经企业规章知识库检索，未发现与用户提问直接匹配的高置信度制度条款。\n"
                "请严格遵循合规自反思原则，告知用户暂无直接依据，提供合理的归口部门咨询建议，严禁捏造事实。"
            )
        else:
            context_text = _format_context_blocks(context, runtime_cfg.rag_top_k)
            system_prompt = (
                "你是一位专业严谨的企业 AI 数字员工助手。\n"
                "请直接依据以下【参考制度依据】回答用户问题，确保数额标准、审批权限、申报时限准确无误。\n"
                "回答规范要求：\n"
                "1. 回答首行必须标注以 `[RAG Answer]: ` 开头；\n"
                "2. 结构清晰，直接列出关键数额与门禁条款，言简意赅；\n"
                "3. 若制度中未提及用户询问的某个细节（例如未提及押金或额外手续），请直接客观说明「制度未提及/无相关规定」，切勿反复查找或臆测；\n"
                "4. 回答末尾标注【依据制度】：文件名与章节；\n"
                "5. 严禁编造任何未在制度中提及的流程。\n\n"
                f"【参考制度依据】：\n{context_text}"
            )

    # 4. Conversational Chat Branch (greetings, translation, polishing, general assistance)
    else:
        system_prompt = (
            "你是一位专业、亲切的企业 AI 数字员工助手。\n"
            "请以专业礼貌的语气（如「您好」）直接针对用户的当前消息自然、准确地回复：\n"
            "- 若用户打招呼、寒暄或询问你的能力，请向对方问好并简明说明作为企业数字员工助手可协助处理的业务（制度咨询、数据查询、工单协同与审批服务）；\n"
            "- 若用户请求翻译、润色、总结、撰写文案或通用问答，请直接高质量完成任务，无需强行套用自我介绍模板。\n"
            "严禁使用任何表情符号（Emoji），严禁提及底层技术架构或内部模块代号。"
        )

    # Inject administrator-configured enterprise behavioral policy instruction if present
    extra_instruction = runtime_cfg.system_prompt_instruction.strip()
    if extra_instruction and not used_local_deterministic:
        system_prompt = f"{system_prompt}\n\n【企业管理员附加行为规范指令】：\n{extra_instruction}"

    # Resolve chat LLM only for non-deterministic branches
    if llm is None:
        llm = get_chat_llm()

    # Build clean conversational prompt messages with last HumanMessage at prompt_messages[-1]
    prompt_messages: List[BaseMessage] = [SystemMessage(content=system_prompt)]
    prompt_messages.extend(clean_history)
    if last_user_msg is not None:
        prompt_messages.append(last_user_msg)
    else:
        prompt_messages.append(HumanMessage(content=str(last_query)))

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
            answer_text = (
                agent_draft_answer
                if (has_agent_outcome and not (has_tool_executed or bool(turn_tool_msgs)) and agent_draft_answer)
                else LocalEnterpriseChatModel()._synthesize_response(prompt_messages)
            )
            used_fallback = True
    except Exception as exc:
        logger.warning(f"[GenerateNode] LLM invocation failed ({exc}). Using direct fallback.")
        from backend.core.llm import LocalEnterpriseChatModel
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

    # Enforce standard answer tag for test compatibility & UI formatting (stripped in chat_ws before delivery)
    has_any_tool = has_tool_executed or bool(turn_tool_msgs)
    has_confident_rag = bool(context and not _is_low_confidence_context(context, min_score=effective_min_score))
    if needs_slot_clarification:
        pass
    elif has_any_tool and not has_approval_executed and "[Tool Answer]" not in answer_text:
        answer_text = f"[Tool Answer]: {answer_text}"
    elif intent == "agent" and not has_any_tool and not has_approval_executed:
        if has_confident_rag and "[RAG Answer]" not in answer_text:
            answer_text = f"[RAG Answer]: {answer_text}"
        elif not has_confident_rag and "[Chat Answer]" not in answer_text and "[RAG Answer]" not in answer_text:
            answer_text = f"[Chat Answer]: {answer_text}"
    elif intent == "retrieve" and not has_approval_executed and "[RAG Answer]" not in answer_text:
        answer_text = f"[RAG Answer]: {answer_text}"
    elif intent == "tool" and "[Tool Answer]" not in answer_text:
        answer_text = f"[Tool Answer]: {answer_text}"
    elif intent == "chat" and not slash_command and not has_approval_executed and "[Chat Answer]" not in answer_text:
        answer_text = f"[Chat Answer]: {answer_text}"

    # Emit LLM token consumption telemetry (prefer real provider usage_metadata when available)
    usage = getattr(response_obj, "usage_metadata", None) if (response_obj is not None and not used_fallback) else None
    input_tokens = int(usage.get("input_tokens") or 0) if isinstance(usage, dict) else 0
    output_tokens = int(usage.get("output_tokens") or 0) if isinstance(usage, dict) else 0
    if input_tokens <= 0:
        prompt_text = "\n".join(str(getattr(m, "content", "")) for m in prompt_messages)
        input_tokens = estimate_token_count(prompt_text)
    if output_tokens <= 0:
        output_tokens = estimate_token_count(answer_text)

    metric_model = (
        "local-enterprise-agent-v1"
        if (used_fallback or used_local_deterministic or runtime_cfg.llm_provider == "local_fallback")
        else (runtime_cfg.llm_model or resolve_active_engine_name(runtime_cfg))
    )
    record_llm_tokens(metric_model, "input", input_tokens)
    record_llm_tokens(metric_model, "output", output_tokens)

    return {
        "messages": [AIMessage(content=answer_text)],
        "current_step": "completed",
    }

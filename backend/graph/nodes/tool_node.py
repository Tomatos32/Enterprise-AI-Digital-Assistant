"""Tool Execution Node Implementation with Hybrid Semantic Slot Extraction."""

import asyncio
import hashlib
import json
import logging
from typing import Any, Dict, List, Tuple

from langchain_core.messages import ToolMessage

from backend.core.config import settings
from backend.graph.state import AgentState
from backend.tools.impl.ticket_tools import normalize_ticket_draft
from backend.tools.registry import ToolArgumentError, registry
from backend.tools.slot_extractor import (
    APPROVAL_THRESHOLD_RMB,
    extract_slots_for_tool,
)

logger = logging.getLogger(__name__)


def _resolve_target_tool(query: str, tool_hint: str) -> str:
    """Resolves canonical target tool name from router tool_hint or lexical fallback."""
    if tool_hint in (
        "create_ticket",
        "create_purchase",
        "send_email",
        "query_employee",
        "query_inventory",
        "search_knowledge_base",
        "grant_system_permission",
        "submit_reimbursement",
    ):
        return tool_hint

    q_lower = query.lower()
    if any(
        k in q_lower
        for k in (
            "工单",
            "ticket",
            "报修",
            "报障",
            "报备",
            "故障",
            "反馈",
            "上报",
            "很卡",
            "卡顿",
            "网络卡",
            "网速慢",
            "网络慢",
            "掉线",
            "丢包",
            "延迟",
            "wifi",
            "wi-fi",
            "无线网",
            "断网",
            "连不上",
            "上不了网",
            "蓝屏",
            "黑屏",
            "死机",
            "闪退",
            "打不开",
            "报错",
            "无信号",
            "设备借用",
            "设备租借",
            "借用备用机",
            "租借备用机",
            "借备用机",
            "借用电脑",
            "借用笔记本",
            "借显示器",
            "修工位",
            "修网络",
            "修电脑",
            "在职证明",
            "收入证明",
            "补打卡",
            "补卡",
            "工牌补办",
            "门禁开通",
            "报销特批",
            "超标住宿",
            "超标报销",
            "住宿超标",
            "费用特批",
            "财务特批",
            "差旅特批",
            "预算调整",
            "安全审查",
            "数据导出",
            "安全漏洞",
            "弱口令",
            "高危权限",
            "开源商用",
            "客诉",
            "客户投诉",
            "售后升级",
            "客户售后",
            "退款补偿",
            "到货验收",
            "采购验收",
            "资产入库",
            "固定资产入库",
            "供应商准入",
        )
    ):
        return "create_ticket"
    if (
        any(k in q_lower for k in ("备用机", "测试机", "笔记本", "macbook", "thinkpad"))
        and any(k in q_lower for k in ("借用", "租借", "外借", "借一台"))
        and not any(k in q_lower for k in ("库存", "inventory", "余量", "现货", "有货"))
    ):
        return "create_ticket"
    if any(k in q_lower for k in ("采购", "purchase", "申购", "下单")):
        return "create_purchase"
    if any(k in q_lower for k in ("邮件", "email", "mail")):
        return "send_email"
    if any(k in q_lower for k in ("员工", "employee", "同事", "工号")):
        return "query_employee"
    if any(
        k in q_lower
        for k in (
            "库存",
            "inventory",
            "余量",
            "现货",
            "备货",
            "有货吗",
            "有没有货",
            "还有几台",
            "剩几台",
            "还有多少",
            "剩多少",
        )
    ):
        return "query_inventory"
    if "grant_system_permission" in q_lower or (
        any(k in q_lower for k in ("权限", "permission"))
        and any(v in q_lower for v in ("申请", "开通", "授予", "授权", "配置", "系统"))
        and not any(x in q_lower for x in ("高危权限", "门禁", "制度", "规定", "工单", "权限矩阵"))
    ):
        return "grant_system_permission"
    if "submit_reimbursement" in q_lower or (
        "报销" in q_lower
        and not any(x in q_lower for x in ("特批", "超标", "标准", "怎么报销", "如何报销", "规定", "制度", "工单", "检索", "规章"))
    ):
        return "submit_reimbursement"
    if any(k in q_lower for k in ("检索", "制度", "规章", "搜索知识", "查文档", "search_knowledge")):
        return "search_knowledge_base"
    return "search_knowledge_base"


def _canonical_call_hash(tool_name: str, args: Dict[str, Any]) -> str:
    payload = json.dumps({"tool": tool_name, "args": args}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.md5(payload.encode("utf-8")).hexdigest()


async def tool_node(state: AgentState) -> Dict[str, Any]:
    """
    Tool Node that intercepts structured tool_calls on AIMessage or extracts real semantic
    slots for routed tool intents without hardcoded fake defaults.

    Behaviors:
      - Structured AIMessage.tool_calls / invalid_tool_calls -> validates/repairs args via
        json-repair + Pydantic Exception Grounding (max retries), enforces MD5 duplicate breaker,
        executes batch concurrently via asyncio.gather, and enforces > 5,000 RMB purchase approval.
      - Missing required slots (Path 2) -> zero DB/tool side-effects, sets slot_clarification_needed.
      - Completed create_purchase with total_price > 5,000 RMB -> escalates to approval_node.
    """
    messages = list(state.get("messages", []))
    last_msg = messages[-1] if messages else None

    new_messages: List[ToolMessage] = []
    metadata = dict(state.get("metadata") or {})
    context_docs: List[Dict[str, Any]] = []
    state_uid = str(state.get("user_id") or "").strip()

    # 1. Explicit OpenAI/LangGraph tool_calls & invalid_tool_calls path (ReAct & legacy callers)
    tool_calls = list(getattr(last_msg, "tool_calls", None) or []) if last_msg else []
    invalid_tool_calls = list(getattr(last_msg, "invalid_tool_calls", None) or []) if last_msg else []
    combined_calls: List[Dict[str, Any]] = tool_calls + invalid_tool_calls

    if combined_calls:
        prior_hashes = [str(h) for h in (state.get("tool_call_hashes") or [])]
        seen_hashes: set[str] = set(prior_hashes)
        new_hashes: List[str] = list(prior_hashes)
        tool_retry_count = int(state.get("tool_retry_count") or 0)
        raw_mr = metadata.get("tool_max_retries")
        max_retries = max(0, int(raw_mr if raw_mr is not None else getattr(settings, "TOOL_MAX_RETRIES", 2)))

        ordered_msgs: List[ToolMessage | None] = [None] * len(combined_calls)
        executable: List[Tuple[int, str, str, Dict[str, Any]]] = []
        pending_ticket_drafts: List[Dict[str, Any]] = []
        ticket_call_ids: List[str] = []
        ticket_applicant_info: Dict[str, Any] = {}
        already_approved = bool(metadata.get("approval_executed") or metadata.get("approved_purchase"))

        for idx, call in enumerate(combined_calls):
            tool_name = str(call.get("name") or "").strip()
            raw_args = call.get("args", {})
            call_id = str(call.get("id") or f"call_{tool_name}_{idx}")

            try:
                canonical_args = registry.validate_and_repair_args(tool_name, raw_args)
            except ToolArgumentError as exc:
                tool_retry_count += 1
                exhausted = tool_retry_count > max_retries
                if exhausted:
                    metadata["validation_exhausted"] = True
                    metadata["react_halted"] = True
                    metadata["react_active"] = False
                    metadata["halt_reason"] = "TOOL_VALIDATION_EXHAUSTED"
                err_payload = {
                    "status": "VALIDATION_EXHAUSTED" if exhausted else "VALIDATION_ERROR",
                    "tool_name": tool_name,
                    "error_summary": exc.error_summary,
                    "expected_schema": exc.expected_schema,
                    "retry_count": tool_retry_count,
                }
                ordered_msgs[idx] = ToolMessage(
                    content=json.dumps(err_payload, ensure_ascii=False),
                    tool_call_id=call_id,
                    name=tool_name,
                )
                continue

            if tool_name == "create_ticket":
                if state_uid and state_uid != "u_ws_default":
                    canonical_args["applicant_username"] = state_uid
                if metadata.get("display_name") and not canonical_args.get("applicant_name"):
                    canonical_args["applicant_name"] = str(metadata["display_name"]).strip()
                if metadata.get("department") and not canonical_args.get("applicant_department"):
                    canonical_args["applicant_department"] = str(metadata["department"]).strip()
            elif tool_name in ("grant_system_permission", "submit_reimbursement"):
                if state_uid and state_uid != "u_ws_default":
                    canonical_args["user_id"] = state_uid

            digest = _canonical_call_hash(tool_name, canonical_args)
            if digest in seen_hashes:
                metadata["circuit_breaker_tripped"] = True
                metadata["react_halted"] = True
                metadata["react_active"] = False
                metadata["halt_reason"] = "DUPLICATE_TOOL_CALL"
                ordered_msgs[idx] = ToolMessage(
                    content=json.dumps(
                        {
                            "status": "CIRCUIT_BREAKER",
                            "tool_name": tool_name,
                            "message": "Duplicate tool invocation detected; halting repeated execution.",
                        },
                        ensure_ascii=False,
                    ),
                    tool_call_id=call_id,
                    name=tool_name,
                )
                continue

            seen_hashes.add(digest)
            new_hashes.append(digest)

            if tool_name == "create_purchase" and not already_approved:
                qty = int(canonical_args.get("quantity") or 1)
                unit_price = float(canonical_args.get("unit_price") or 0.0)
                total_price = round(qty * unit_price, 2)
                if total_price > APPROVAL_THRESHOLD_RMB:
                    metadata["escalate_to_approval"] = True
                    metadata["purchase_args"] = {
                        "item_name": canonical_args["item_name"],
                        "quantity": qty,
                        "unit_price": unit_price,
                        "department": canonical_args.get("department") or metadata.get("department") or "未指定部门",
                        "reason": canonical_args.get("reason") or "办公设备采购",
                    }
                    ordered_msgs[idx] = ToolMessage(
                        content=json.dumps(
                            {
                                "status": "ESCALATED_TO_APPROVAL",
                                "tool_name": tool_name,
                                "total_price": total_price,
                                "message": f"采购总额 ￥{total_price:,.2f} 超过 ￥{APPROVAL_THRESHOLD_RMB:,.0f} 阈值，已转入主管审批流。",
                            },
                            ensure_ascii=False,
                        ),
                        tool_call_id=call_id,
                        name=tool_name,
                    )
                    continue

            if tool_name == "create_ticket":
                draft = normalize_ticket_draft(
                    canonical_args,
                    draft_index=len(pending_ticket_drafts) + 1,
                )
                pending_ticket_drafts.append(draft)
                ticket_call_ids.append(call_id)
                ticket_applicant_info = {
                    k: canonical_args[k]
                    for k in ("applicant_username", "applicant_name", "applicant_department")
                    if canonical_args.get(k)
                }
                metadata["escalate_to_ticket_confirm"] = True
                metadata["extracted_tool_args"] = dict(canonical_args)
                continue

            executable.append((idx, call_id, tool_name, canonical_args))

        if executable:
            metadata["tool_executed"] = True
            raw_results = await asyncio.gather(
                *(registry.execute_tool(t_name, t_args) for _, _, t_name, t_args in executable),
                return_exceptions=True,
            )
            executed_outputs: List[Dict[str, Any]] = []
            last_output_str = ""
            for (orig_idx, call_id, t_name, _), res in zip(executable, raw_results):
                if isinstance(res, Exception):
                    content_str = json.dumps({"status": "ERROR", "message": str(res)}, ensure_ascii=False)
                else:
                    content_str = json.dumps(res, ensure_ascii=False) if isinstance(res, (dict, list)) else str(res)
                    if t_name == "search_knowledge_base" and isinstance(res, dict) and "documents" in res:
                        context_docs.extend(res["documents"])
                last_output_str = content_str
                executed_outputs.append({"tool": t_name, "result": res if not isinstance(res, Exception) else str(res)})
                ordered_msgs[orig_idx] = ToolMessage(content=content_str, tool_call_id=call_id, name=t_name)

            metadata["tool_output"] = (
                last_output_str
                if len(executable) == 1
                else json.dumps(executed_outputs, ensure_ascii=False, default=str)
            )
        elif not metadata.get("tool_executed"):
            metadata["tool_executed"] = False

        new_messages = [m for m in ordered_msgs if m is not None]
        if new_messages and not metadata.get("tool_output"):
            metadata["tool_output"] = str(new_messages[-1].content)

        if pending_ticket_drafts:
            metadata["ticket_drafts"] = pending_ticket_drafts
            metadata["ticket_confirm_call_ids"] = ticket_call_ids
            if ticket_applicant_info:
                metadata["ticket_applicant"] = ticket_applicant_info

        current_step = (
            "escalated_to_approval"
            if metadata.get("escalate_to_approval")
            else ("escalated_to_ticket_confirm" if metadata.get("escalate_to_ticket_confirm") else "tool_executed")
        )
        result_state: Dict[str, Any] = {
            "messages": new_messages,
            "metadata": metadata,
            "tool_call_hashes": new_hashes,
            "tool_retry_count": tool_retry_count,
            "current_step": current_step,
        }
        if pending_ticket_drafts:
            result_state["ticket_drafts"] = pending_ticket_drafts
        if context_docs:
            result_state["context"] = context_docs
        return result_state

    # 2. Semantic Slot Extraction Path (zero fake defaults)
    raw_query = str(getattr(last_msg, "content", "")) if last_msg else ""
    query = str(metadata.get("normalized_query") or raw_query).strip() or raw_query
    tool_hint = str(metadata.get("tool_hint") or "").strip()
    tool_name = _resolve_target_tool(query, tool_hint)

    slot_meta = dict(metadata)
    if state_uid and state_uid != "u_ws_default":
        slot_meta["_authenticated_user_id"] = state_uid

    extraction = await extract_slots_for_tool(
        tool_name=tool_name,
        query=query,
        messages=messages,
        metadata=slot_meta,
    )
    metadata["slot_extraction_method"] = extraction.extraction_method
    metadata["slot_merged_from_history"] = extraction.merged_from_history
    if extraction.resolved_from_hr:
        metadata["slot_resolved_from_hr"] = True

    # 2A. Missing required slots -> zero tool execution, zero DB writes, polite clarification
    if not extraction.is_complete:
        metadata["tool_executed"] = False
        metadata["slot_clarification_needed"] = True
        metadata["slot_clarification_question"] = extraction.clarification_question
        metadata["missing_slots"] = list(extraction.missing_slots)
        metadata["pending_slot_tool"] = tool_name
        metadata["pending_slots"] = dict(extraction.slots)
        metadata.pop("escalate_to_approval", None)
        return {
            "metadata": metadata,
            "current_step": "slot_clarification_needed",
        }

    # Clear pending clarification state once all required slots are complete
    metadata.pop("slot_clarification_needed", None)
    metadata.pop("slot_clarification_question", None)
    metadata.pop("missing_slots", None)
    metadata.pop("pending_slot_tool", None)
    metadata.pop("pending_slots", None)

    # 2B. Dynamic 5,000 RMB approval escalation guard for create_purchase
    if tool_name == "create_purchase":
        qty = int(extraction.slots.get("quantity", 1))
        unit_price = float(extraction.slots.get("unit_price", 0.0))
        total_price = round(qty * unit_price, 2)
        if total_price > APPROVAL_THRESHOLD_RMB:
            metadata["tool_executed"] = False
            metadata["escalate_to_approval"] = True
            metadata["purchase_args"] = {
                "item_name": extraction.slots["item_name"],
                "quantity": qty,
                "unit_price": unit_price,
                "department": extraction.slots.get("department") or metadata.get("department") or "未指定部门",
                "reason": extraction.slots.get("reason") or "办公设备采购",
            }
            logger.info(
                "[ToolNode] Escalating purchase '%s' (total ￥%.2f > ￥%.0f) to approval_node.",
                extraction.slots["item_name"],
                total_price,
                APPROVAL_THRESHOLD_RMB,
            )
            return {
                "metadata": metadata,
                "current_step": "escalated_to_approval",
            }

    # 2C. Execute tool with verified semantic slots only (intercept create_ticket for HITL confirm)
    exec_args = {
        k: v
        for k, v in extraction.slots.items()
        if not k.startswith("_") and k != "total_price" and v is not None
    }
    if tool_name == "create_ticket":
        raw_drafts = extraction.slots.get("_drafts")
        if isinstance(raw_drafts, list) and raw_drafts:
            drafts = [normalize_ticket_draft(d, draft_index=idx) for idx, d in enumerate(raw_drafts, 1)]
        else:
            drafts = [normalize_ticket_draft(exec_args, draft_index=1)]

        applicant_info: Dict[str, str] = {}
        meta_uid = str(metadata.get("applicant_username") or "").strip()
        if state_uid and state_uid != "u_ws_default":
            applicant_info["applicant_username"] = state_uid
            exec_args["applicant_username"] = state_uid
        elif meta_uid and meta_uid != "u_ws_default":
            applicant_info["applicant_username"] = meta_uid
            exec_args["applicant_username"] = meta_uid
        raw_name = str(metadata.get("display_name") or metadata.get("applicant_name") or "").strip()
        if raw_name:
            applicant_info["applicant_name"] = raw_name
            exec_args.setdefault("applicant_name", raw_name)
        raw_dept = str(metadata.get("department") or metadata.get("applicant_department") or "").strip()
        if raw_dept:
            applicant_info["applicant_department"] = raw_dept
            exec_args.setdefault("applicant_department", raw_dept)

        metadata["tool_executed"] = False
        metadata["escalate_to_ticket_confirm"] = True
        metadata["ticket_drafts"] = drafts
        if applicant_info:
            metadata["ticket_applicant"] = applicant_info
        metadata["extracted_tool_args"] = exec_args
        metadata.pop("escalate_to_approval", None)
        return {
            "ticket_drafts": drafts,
            "metadata": metadata,
            "current_step": "escalated_to_ticket_confirm",
        }
    elif tool_name in ("grant_system_permission", "submit_reimbursement"):
        meta_uid = str(metadata.get("applicant_username") or metadata.get("username") or "").strip()
        if state_uid and state_uid != "u_ws_default":
            exec_args["user_id"] = state_uid
        elif meta_uid and meta_uid != "u_ws_default" and "user_id" not in exec_args:
            exec_args["user_id"] = meta_uid
    metadata["tool_executed"] = True
    metadata["extracted_tool_args"] = exec_args
    metadata.pop("escalate_to_approval", None)

    try:
        res = await registry.execute_tool(tool_name, exec_args)
        content_str = json.dumps(res, ensure_ascii=False) if isinstance(res, (dict, list)) else str(res)
        if tool_name == "search_knowledge_base" and isinstance(res, dict) and "documents" in res:
            context_docs.extend(res["documents"])
    except Exception as exc:
        content_str = json.dumps({"status": "ERROR", "message": str(exc)}, ensure_ascii=False)

    new_messages.append(
        ToolMessage(content=content_str, tool_call_id=f"call_{tool_name}_auto", name=tool_name)
    )
    metadata["tool_output"] = content_str

    result_state = {
        "messages": new_messages,
        "metadata": metadata,
        "current_step": "tool_executed",
    }
    if context_docs:
        result_state["context"] = context_docs
    return result_state

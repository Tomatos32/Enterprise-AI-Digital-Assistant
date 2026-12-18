"""Human-in-the-Loop Approval Node with Semantic Slot Validation, Interrupt & Real DB Saga."""

import asyncio
import json
import random
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
import uuid

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.types import interrupt

from backend.adapters.factory import get_oa_adapter
from backend.core.saga_orchestrator import (
    SagaExecutionError,
    compensate_rejected_approval,
    execute_procurement_saga,
)
import backend.db.session as db_session
from backend.graph.state import AgentState
from backend.models.approval import Approval
from backend.tools.impl import create_purchase
from backend.tools.impl.ticket_tools import (
    adistill_ticket_drafts,
    build_ticket_draft_confirm_payload,
    normalize_ticket_draft,
)
from backend.tools.slot_escape import count_consecutive_clarifications
from backend.tools.slot_extractor import (
    APPROVAL_THRESHOLD_RMB,
    extract_slots_for_tool,
)

_ORIGINAL_SESSION_LOCAL = db_session.SessionLocal
SessionLocal = _ORIGINAL_SESSION_LOCAL


def _resolve_session_factory() -> Any:
    """Honors module-level or db.session SessionLocal monkeypatches."""
    local_cls = getattr(sys.modules[__name__], "SessionLocal", None)
    if local_cls is not None and local_cls is not _ORIGINAL_SESSION_LOCAL:
        return local_cls
    return db_session.SessionLocal


def _detect_langgraph_resume() -> Tuple[bool, Optional[str]]:
    """Detects whether LangGraph is re-entering an interrupted node with resume data."""
    try:
        from langgraph._internal._constants import CONFIG_KEY_SCRATCHPAD
        from langgraph.config import get_config

        conf = get_config().get("configurable", {})
        sp = conf.get(CONFIG_KEY_SCRATCHPAD)
        if sp is None:
            return False, None
        resume_vals = list(getattr(sp, "resume", []) or [])
        null_resume = sp.get_null_resume(False) if hasattr(sp, "get_null_resume") else None
        if not resume_vals and null_resume is None:
            return False, None
        hint = resume_vals[0] if resume_vals else null_resume
        hint_id = (
            str(hint["approval_id"])
            if isinstance(hint, dict) and hint.get("approval_id")
            else None
        )
        return True, hint_id
    except Exception:
        return False, None


def _ensure_pending_approval(
    *,
    is_resuming: bool,
    hint_approval_id: Optional[str],
    thread_id: str,
    item_name: str,
    quantity: int,
    unit_price: float,
    total_price: float,
    department: str,
    reason: str,
    applicant_username: Any,
    applicant: str,
) -> str:
    """Creates PENDING approval on initial pass or reuses existing approval_id on resume."""
    session_cls = _resolve_session_factory()
    with db_session.session_scope(session_cls) as db:
        if is_resuming:
            if hint_approval_id:
                existing_hint = (
                    db.query(Approval)
                    .filter(Approval.approval_id == hint_approval_id)
                    .first()
                )
                if existing_hint is not None:
                    return existing_hint.approval_id
            existing = (
                db.query(Approval)
                .filter(Approval.thread_id == thread_id, Approval.purchase_id.is_(None))
                .order_by(Approval.id.desc())
                .first()
            )
            if existing is not None:
                return existing.approval_id

        today_str = datetime.now().strftime("%Y%m%d")
        approval_id = f"APP-{today_str}-{random.randint(1000, 9999)}"
        for _ in range(10):
            if db.query(Approval.id).filter(Approval.approval_id == approval_id).first() is None:
                break
            approval_id = f"APP-{today_str}-{random.randint(1000, 9999)}"
        else:
            approval_id = f"APP-{today_str}-{uuid.uuid4().hex[:6].upper()}"

        app_obj = Approval(
            approval_id=approval_id,
            thread_id=thread_id,
            item_name=item_name,
            quantity=quantity,
            unit_price=unit_price,
            total_price=total_price,
            department=department,
            reason=reason,
            status="PENDING",
            applicant_username=applicant_username,
            applicant_name=applicant,
            created_at=datetime.utcnow(),
        )
        db.add(app_obj)
        db.commit()
        return approval_id


async def approval_node(state: AgentState) -> Dict[str, Any]:
    """
    Human-in-the-loop Approval Node.
    Validates real purchase slots via explicit metadata['purchase_args'] or semantic
    slot extraction (Strategy 5.2 Option A: never fabricates catalog prices or defaults).
      - Missing item_name or positive price -> zero DB writes, zero interrupt(), polite clarification.
      - total_price > 5,000 RMB -> persists PENDING Approval & pauses via LangGraph interrupt().
      - total_price <= 5,000 RMB -> auto-approves & executes create_purchase directly.
    """
    messages = list(state.get("messages", []))
    last_msg = messages[-1] if messages else None
    raw_query = str(getattr(last_msg, "content", "")) if last_msg else ""

    metadata = dict(state.get("metadata") or {})
    query = str(metadata.get("normalized_query") or raw_query).strip() or raw_query
    metadata.pop("escalate_to_approval", None)

    extraction = await extract_slots_for_tool(
        tool_name="approval",
        query=query,
        messages=messages,
        metadata=metadata,
    )
    metadata["slot_extraction_method"] = extraction.extraction_method
    metadata["slot_merged_from_history"] = extraction.merged_from_history

    # Missing required purchase slots -> zero DB writes, zero interrupt()
    if not extraction.is_complete:
        prev_attempts = count_consecutive_clarifications(messages, "approval", metadata)
        metadata["approval_executed"] = False
        metadata["slot_clarification_needed"] = True
        metadata["slot_clarification_question"] = extraction.clarification_question
        metadata["missing_slots"] = list(extraction.missing_slots)
        metadata["pending_slot_tool"] = "approval"
        metadata["pending_slots"] = dict(extraction.slots)
        metadata["slot_clarification_attempts"] = prev_attempts + 1
        return {
            "metadata": metadata,
            "current_step": "slot_clarification_needed",
        }

    # Clear pending clarification flags once complete
    metadata.pop("slot_clarification_needed", None)
    metadata.pop("slot_clarification_question", None)
    metadata.pop("missing_slots", None)
    metadata.pop("pending_slot_tool", None)
    metadata.pop("pending_slots", None)
    metadata.pop("slot_clarification_attempts", None)

    item_name = str(extraction.slots["item_name"])
    quantity = int(extraction.slots.get("quantity", 1))
    unit_price = round(float(extraction.slots["unit_price"]), 2)
    department = str(extraction.slots.get("department") or metadata.get("department") or "未指定部门")
    reason = str(extraction.slots.get("reason") or "办公设备采购")
    state_uid = str(state.get("user_id") or "").strip()
    meta_uid = str(metadata.get("applicant_username") or "").strip()
    raw_user_id = state_uid if (state_uid and state_uid != "u_ws_default") else meta_uid
    applicant_username = raw_user_id if raw_user_id and raw_user_id != "u_ws_default" else None
    applicant = str(metadata.get("display_name") or applicant_username or "当前申请人")
    total_price = round(quantity * unit_price, 2)

    thread_id = str(metadata.get("thread_id") or "thread_default")

    approval_executed = True

    # Threshold Check: If total_price > 5,000 RMB -> Human-in-the-loop Approval required
    if total_price > APPROVAL_THRESHOLD_RMB:
        is_resuming, hint_approval_id = _detect_langgraph_resume()
        approval_id = await asyncio.to_thread(
            _ensure_pending_approval,
            is_resuming=is_resuming,
            hint_approval_id=hint_approval_id,
            thread_id=thread_id,
            item_name=item_name,
            quantity=quantity,
            unit_price=unit_price,
            total_price=total_price,
            department=department,
            reason=reason,
            applicant_username=applicant_username,
            applicant=applicant,
        )

        # 2. Trigger LangGraph Interrupt with full authentic payload (no Ticket/Purchase yet)
        resume_data = interrupt(
            {
                "approval_id": approval_id,
                "thread_id": thread_id,
                "item_name": item_name,
                "quantity": quantity,
                "unit_price": unit_price,
                "total_price": total_price,
                "department": department,
                "applicant": applicant,
                "reason": reason,
                "status": "PENDING",
                "message": f"采购单总额 ￥{total_price:,.2f} 超过 5,000 元阈值，已触发人机协同中断，等待主管审批。",
            }
        )

        # 3. Execution Resumed via Command(resume=...)
        action = "approve"
        approver_username = None
        approver_name = None
        approval_comment = None
        if isinstance(resume_data, dict):
            action = str(resume_data.get("action", "approve")).lower()
            approver_username = resume_data.get("approver_username")
            approver_name = resume_data.get("approver_name")
            approval_comment = resume_data.get("comment")
            if resume_data.get("approval_id"):
                approval_id = str(resume_data["approval_id"])
        elif isinstance(resume_data, str):
            action = resume_data.lower()

        session_factory = _resolve_session_factory()
        if action == "approve":
            try:
                res = await execute_procurement_saga(
                    approval_id=approval_id,
                    item_name=item_name,
                    quantity=quantity,
                    unit_price=unit_price,
                    department=department,
                    reason=reason,
                    applicant_username=applicant_username,
                    applicant_name=applicant,
                    approver_username=approver_username,
                    approver_name=approver_name,
                    approval_comment=approval_comment,
                    session_factory=session_factory,
                )
                ai_text = (
                    f"[人机协同审批结果] 主管已批准该采购单 ({approval_id})，"
                    f"采购物品：{item_name} × {quantity}，单价 ￥{unit_price:,.2f}，"
                    f"最终采购单号：{res.get('purchase_id')}，关联工单：{res.get('ticket_id')}，"
                    f"总额：￥{total_price:,.2f}。"
                )
            except SagaExecutionError as exc:
                approval_executed = False
                metadata["saga_status"] = "COMPENSATED"
                res = {
                    "status": "FAILED",
                    "saga_status": "COMPENSATED",
                    "approval_id": approval_id,
                    "total_price": total_price,
                    "error": str(exc),
                }
                ai_text = (
                    f"[人机协同审批异常] 采购单 ({approval_id}) 执行失败并已触发 Saga 逆向补偿回滚"
                    f"（库存/工单/采购单已安全恢复）：{exc}"
                )
        else:
            comp_res = await asyncio.to_thread(
                compensate_rejected_approval,
                approval_id=approval_id,
                reason=approval_comment or "主管已驳回采购申请",
                approver_username=approver_username,
                approver_name=approver_name,
                session_factory=session_factory,
            )
            res = {
                "status": "REJECTED",
                "approval_id": approval_id,
                "total_price": total_price,
                **comp_res,
            }
            ai_text = (
                f"[人机协同审批结果] 主管已驳回该采购单 ({approval_id})，"
                f"采购物品：{item_name} × {quantity}（总额 ￥{total_price:,.2f}）。"
            )
    else:
        # <= 5000 RMB -> Auto Approved (zero interrupt)
        res = await asyncio.to_thread(
            create_purchase,
            item_name=item_name,
            quantity=quantity,
            unit_price=unit_price,
            department=department,
            reason=reason,
        )
        if res.get("status") == "ERROR":
            approval_executed = False
            ai_text = f"[系统自动审批失败] {res.get('message', '采购订单提交失败')}"
        else:
            ai_text = (
                f"[系统自动审批] 采购物品 {item_name} × {quantity}（单价 ￥{unit_price:,.2f}），"
                f"总金额 ￥{total_price:,.2f} 未超过 5,000 元阈值，系统已自动审核并下发 ERP（单号：{res.get('purchase_id')}）。"
            )

    metadata["approval_result"] = res
    metadata["approval_executed"] = approval_executed
    metadata["extracted_purchase_args"] = {
        "item_name": item_name,
        "quantity": quantity,
        "unit_price": unit_price,
        "total_price": total_price,
        "department": department,
        "applicant": applicant,
        "reason": reason,
    }

    return {
        "messages": [AIMessage(content=ai_text)],
        "metadata": metadata,
        "current_step": "approval_completed",
    }


async def ticket_confirm_node(state: AgentState) -> Dict[str, Any]:
    """
    Human-in-the-Loop Ticket Draft Confirmation Node.
    Pauses via LangGraph interrupt() before any MySQL Ticket writes, emits structured
    `ticket_draft_confirm` payload, and upon Command(resume=...) either cancels cleanly
    (zero DB writes) or creates the confirmed/edited tickets bound to the authenticated user.
    """
    metadata = dict(state.get("metadata") or {})
    messages = list(state.get("messages") or [])
    thread_id = str(metadata.get("thread_id") or "")
    session_id = str(state.get("session_id") or metadata.get("session_id") or "")

    raw_drafts = list(state.get("ticket_drafts") or metadata.get("ticket_drafts") or [])
    if not raw_drafts:
        last_human_q = ""
        for msg in reversed(messages):
            if isinstance(msg, HumanMessage):
                last_human_q = str(getattr(msg, "content", "") or "").strip()
                break
        distilled = await adistill_ticket_drafts(
            query=last_human_q or "工单协同办理",
            messages=messages,
            metadata=metadata,
        )
        raw_drafts = list(distilled.get("drafts") or [])
        if not raw_drafts and last_human_q:
            raw_drafts = [{"title": last_human_q[:32], "description": last_human_q}]

    drafts = [normalize_ticket_draft(d, draft_index=idx) for idx, d in enumerate(raw_drafts, 1)]
    interrupt_payload = build_ticket_draft_confirm_payload(
        drafts=drafts,
        thread_id=thread_id,
        session_id=session_id,
    )

    # Zero DB writes before user confirmation
    resume_data = interrupt(interrupt_payload)

    action = "confirm"
    edited_drafts: Any = None
    comment = ""
    resume_auth_user: Dict[str, Any] = {}
    if isinstance(resume_data, dict):
        action = str(resume_data.get("action") or "confirm").strip().lower()
        edited_drafts = resume_data.get("drafts")
        comment = str(resume_data.get("comment") or "").strip()
        if isinstance(resume_data.get("_auth_user"), dict):
            resume_auth_user = resume_data["_auth_user"]
    elif isinstance(resume_data, str):
        action = resume_data.strip().lower()

    if action == "approve":
        action = "confirm"
    elif action == "reject":
        action = "cancel"

    metadata.pop("escalate_to_ticket_confirm", None)
    call_ids = list(metadata.pop("ticket_confirm_call_ids", None) or [])

    if action == "cancel":
        had_prior_tools = bool(metadata.get("tool_executed"))
        metadata["tool_executed"] = had_prior_tools
        metadata["ticket_confirm_cancelled"] = True
        metadata["ticket_confirm_result"] = {
            "status": "CANCELLED",
            "action": "cancel",
            "count": 0,
            "tickets": [],
            "comment": comment,
        }
        metadata["agent_draft_answer"] = (
            "已为您取消工单提交，未创建任何工单记录。"
            if had_prior_tools
            else "好的，已为您取消本次工单草稿，未创建任何工单记录。如有其他需要随时告诉我。"
        )
        return {
            "ticket_drafts": [],
            "metadata": metadata,
            "current_step": "ticket_confirm_cancelled",
        }

    source_by_id = {d["draft_id"]: d.get("source_tool") for d in drafts if d.get("source_tool")}
    source_by_idx = [d.get("source_tool") for d in drafts]
    target_raw = edited_drafts if (isinstance(edited_drafts, list) and len(edited_drafts) > 0) else drafts
    final_drafts: List[Dict[str, Any]] = []
    for idx, raw_item in enumerate(target_raw, 1):
        norm_d = normalize_ticket_draft(raw_item, draft_index=idx)
        if not norm_d.get("source_tool"):
            inherited_src = source_by_id.get(norm_d["draft_id"]) or (
                source_by_idx[idx - 1] if idx - 1 < len(source_by_idx) else None
            )
            if inherited_src:
                norm_d["source_tool"] = str(inherited_src)
        final_drafts.append(norm_d)

    state_uid = str(state.get("user_id") or "").strip()
    raw_meta_app = metadata.get("ticket_applicant")
    meta_app: Dict[str, Any] = raw_meta_app if isinstance(raw_meta_app, dict) else {}
    meta_uid = str(meta_app.get("applicant_username") or metadata.get("applicant_username") or "").strip()
    auth_uid = str(resume_auth_user.get("username") or "").strip()
    applicant_username = (
        state_uid
        if (state_uid and state_uid != "u_ws_default")
        else (
            meta_uid
            if (meta_uid and meta_uid != "u_ws_default")
            else (auth_uid if (auth_uid and auth_uid != "u_ws_default") else None)
        )
    )
    applicant_name = (
        str(
            meta_app.get("applicant_name")
            or metadata.get("display_name")
            or metadata.get("applicant_name")
            or resume_auth_user.get("display_name")
            or ""
        ).strip()
        or None
    )
    applicant_department = (
        str(
            meta_app.get("applicant_department")
            or metadata.get("department")
            or metadata.get("applicant_department")
            or resume_auth_user.get("department")
            or ""
        ).strip()
        or None
    )

    oa_adapter = get_oa_adapter()
    created_tickets: List[Dict[str, Any]] = []
    created_tool_messages: List[ToolMessage] = []
    for idx, draft in enumerate(final_drafts):
        res = await oa_adapter.acreate_ticket(
            title=draft["title"],
            description=draft["description"],
            priority=draft["priority"],
            department=draft["department"],
            ticket_type=draft["ticket_type"],
            requires_approval=draft["requires_approval"],
            applicant_username=applicant_username,
            applicant_name=applicant_name,
            applicant_department=applicant_department,
        )
        created_tickets.append(res)
        src_tool = str(draft.get("source_tool") or "create_ticket").strip() or "create_ticket"
        call_id = (
            str(call_ids[idx])
            if idx < len(call_ids)
            else f"call_{src_tool}_confirm_{idx + 1}"
        )
        created_tool_messages.append(
            ToolMessage(
                content=json.dumps(res, ensure_ascii=False),
                tool_call_id=call_id,
                name=src_tool,
            )
        )

    canonical_action = "edit" if action == "edit" else "confirm"
    metadata["tool_executed"] = True
    metadata["tool_output"] = (
        json.dumps(created_tickets[0], ensure_ascii=False)
        if len(created_tickets) == 1
        else json.dumps(created_tickets, ensure_ascii=False)
    )
    metadata["ticket_confirm_result"] = {
        "status": "SUCCESS",
        "action": canonical_action,
        "count": len(created_tickets),
        "tickets": created_tickets,
        "comment": comment,
    }
    metadata["ticket_drafts"] = final_drafts
    metadata.pop("ticket_confirm_cancelled", None)
    metadata.pop("agent_draft_answer", None)
    if final_drafts:
        extracted = {
            k: final_drafts[0][k]
            for k in ("title", "description", "priority", "department", "ticket_type", "requires_approval")
        }
        if applicant_username:
            extracted["applicant_username"] = applicant_username
        metadata["extracted_tool_args"] = extracted

    return {
        "messages": created_tool_messages,
        "ticket_drafts": final_drafts,
        "metadata": metadata,
        "current_step": "ticket_confirm_completed",
    }

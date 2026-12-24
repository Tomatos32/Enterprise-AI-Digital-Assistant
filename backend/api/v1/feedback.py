"""Feedback API Router for collecting user thumbs-up/down, auto-enriching redacted context & DPO/Badcase alignment."""

import asyncio
import json
import logging
import re
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.core.telemetry import (
    find_turn_trace,
    redact_sensitive_payload,
    redact_text,
    report_feedback_score_to_langfuse,
)
from backend.core.telemetry_store import write_hard_case_sync
from backend.db.session import get_db
from backend.graph.workflow import graph
from backend.models.chat import ChatMessage, ChatSession
from backend.models.feedback import FeedbackRecord

logger = logging.getLogger(__name__)

router = APIRouter()

_DB_MSG_ID_RE = re.compile(r"^(?:db_msg_)?(\d+)$")


class FeedbackCreateRequest(BaseModel):
    thread_id: str = Field(..., description="Conversation thread identifier")
    message_id: str = Field(..., description="Target message ID for this feedback")
    score: int = Field(..., ge=-1, le=1, description="Rating: 1 for like, -1 for dislike")
    user_correction: Optional[str] = Field(None, description="Optional user correction or revised prompt/answer")
    context_snapshot: Optional[Dict[str, Any]] = Field(None, description="Snapshot of prompt, LLM output, context")


class FeedbackResponse(BaseModel):
    id: int
    status: str
    message: str
    session_id: Optional[str] = None
    trace_id: Optional[str] = None


def _parse_db_message_id(raw_message_id: str) -> Optional[int]:
    m = _DB_MSG_ID_RE.match((raw_message_id or "").strip())
    if not m:
        return None
    try:
        return int(m.group(1))
    except (TypeError, ValueError):
        return None


def _resolve_session_and_context_from_db(
    db: Session,
    *,
    thread_id: str,
    message_id: str,
    snapshot: Dict[str, Any],
    candidate_session_id: Optional[str],
) -> Optional[str]:
    """Populates missing prompt/llm_output/sources from ChatMessage/ChatSession if available."""
    resolved_session = candidate_session_id
    parsed_id = _parse_db_message_id(message_id)
    if parsed_id is not None:
        msg_row = db.query(ChatMessage).filter(ChatMessage.id == parsed_id).first()
        if msg_row is not None:
            resolved_session = resolved_session or msg_row.session_id
            if not snapshot.get("llm_output") and msg_row.content:
                snapshot["llm_output"] = msg_row.content
            if not snapshot.get("sources") and msg_row.sources:
                try:
                    parsed_sources = json.loads(msg_row.sources)
                    if isinstance(parsed_sources, list):
                        snapshot["sources"] = parsed_sources
                except Exception:
                    pass
            if not snapshot.get("prompt"):
                prev_user = (
                    db.query(ChatMessage)
                    .filter(
                        ChatMessage.session_id == msg_row.session_id,
                        ChatMessage.role == "user",
                        ChatMessage.id < msg_row.id,
                    )
                    .order_by(ChatMessage.id.desc())
                    .first()
                )
                if prev_user is not None and prev_user.content:
                    snapshot["prompt"] = prev_user.content

    if not resolved_session and thread_id:
        sess_candidates = [thread_id]
        if thread_id.startswith("ws_thread_"):
            sess_candidates.append(f"s_ws_{thread_id[len('ws_thread_'):]}")
        sess_row = (
            db.query(ChatSession)
            .filter(ChatSession.session_id.in_(sess_candidates))
            .first()
        )
        if sess_row is not None:
            resolved_session = sess_row.session_id

    return resolved_session


async def _enrich_from_graph_state(thread_id: str, snapshot: Dict[str, Any]) -> None:
    """Safely enriches missing prompt/llm_output/contexts from LangGraph checkpointer state."""
    if not thread_id:
        return
    try:
        cfg = {"configurable": {"thread_id": thread_id}}
        if hasattr(graph, "aget_state"):
            state_snap = await asyncio.wait_for(graph.aget_state(cfg), timeout=1.0)
        else:
            state_snap = await asyncio.wait_for(asyncio.to_thread(graph.get_state, cfg), timeout=1.0)
        values = getattr(state_snap, "values", None)
        if not isinstance(values, dict) or not values:
            return

        if not snapshot.get("session_id") and values.get("session_id"):
            snapshot["session_id"] = str(values["session_id"])
        if not snapshot.get("intent") and values.get("intent"):
            snapshot["intent"] = str(values["intent"])

        msgs = values.get("messages") or []
        if not snapshot.get("prompt"):
            for msg in reversed(msgs):
                if isinstance(msg, HumanMessage) and str(msg.content).strip():
                    snapshot["prompt"] = str(msg.content)
                    break
        if not snapshot.get("llm_output"):
            for msg in reversed(msgs):
                if isinstance(msg, AIMessage) and str(msg.content).strip():
                    snapshot["llm_output"] = str(msg.content)
                    break

        ctx_docs = values.get("context") or []
        if isinstance(ctx_docs, list) and ctx_docs:
            if not snapshot.get("contexts"):
                snapshot["contexts"] = [
                    str(doc.get("content") or "")
                    for doc in ctx_docs[:5]
                    if isinstance(doc, dict) and str(doc.get("content") or "").strip()
                ]
            if not snapshot.get("sources"):
                sources_out: List[Dict[str, Any]] = []
                for doc in ctx_docs[:5]:
                    if not isinstance(doc, dict):
                        continue
                    meta = doc.get("metadata") or {}
                    if not isinstance(meta, dict):
                        meta = {}
                    sf = meta.get("source_file") or meta.get("filename") or meta.get("source")
                    if sf:
                        sources_out.append(
                            {
                                "source_file": str(sf).replace("\\", "/").split("/")[-1],
                                "section_path": str(meta.get("section_path") or meta.get("section_header") or ""),
                                "rerank_score": meta.get("rerank_score"),
                                "score": meta.get("score"),
                            }
                        )
                if sources_out:
                    snapshot["sources"] = sources_out
    except Exception as exc:
        logger.debug("[FeedbackAPI] Graph state enrichment skipped cleanly: %s", exc)


@router.post("/feedback", response_model=FeedbackResponse, tags=["Human Feedback & DPO"])
async def submit_feedback(
    request: FeedbackCreateRequest,
    db: Session = Depends(get_db),
) -> FeedbackResponse:
    """Submits user feedback (like/dislike & correction) with auto-enriched, redacted snapshots."""
    if request.score not in (-1, 1):
        raise HTTPException(status_code=400, detail="Score must be either 1 (like) or -1 (dislike).")

    enriched_snapshot: Dict[str, Any] = dict(request.context_snapshot or {})
    raw_session_id = str(enriched_snapshot.get("session_id") or "").strip() or None
    resolved_trace_id = str(enriched_snapshot.get("trace_id") or "").strip() or None

    # 1. Enrich from active/recent TurnTraceSnapshot ring buffer
    turn_trace = find_turn_trace(
        trace_id=resolved_trace_id,
        session_id=raw_session_id,
        thread_id=request.thread_id,
        message_id=request.message_id,
    )
    if turn_trace is not None:
        resolved_trace_id = resolved_trace_id or (str(turn_trace.get("trace_id") or "").strip() or None)
        raw_session_id = raw_session_id or (str(turn_trace.get("session_id") or "").strip() or None)
        if not enriched_snapshot.get("prompt") and turn_trace.get("prompt"):
            enriched_snapshot["prompt"] = turn_trace["prompt"]
        if not enriched_snapshot.get("llm_output") and turn_trace.get("llm_output"):
            enriched_snapshot["llm_output"] = turn_trace["llm_output"]
        if not enriched_snapshot.get("contexts") and turn_trace.get("contexts"):
            enriched_snapshot["contexts"] = list(turn_trace["contexts"])
        if not enriched_snapshot.get("sources") and turn_trace.get("sources"):
            enriched_snapshot["sources"] = list(turn_trace["sources"])
        if not enriched_snapshot.get("rerank_scores") and turn_trace.get("rerank_scores"):
            enriched_snapshot["rerank_scores"] = list(turn_trace["rerank_scores"])
        if enriched_snapshot.get("faithfulness_score") is None and turn_trace.get("faithfulness_score") is not None:
            enriched_snapshot["faithfulness_score"] = turn_trace["faithfulness_score"]
        if not enriched_snapshot.get("alert_tags") and turn_trace.get("alert_tags"):
            enriched_snapshot["alert_tags"] = list(turn_trace["alert_tags"])
        if not enriched_snapshot.get("intent") and turn_trace.get("intent"):
            enriched_snapshot["intent"] = turn_trace["intent"]

    # 2. Enrich from ChatMessage / ChatSession ORM
    raw_session_id = _resolve_session_and_context_from_db(
        db,
        thread_id=request.thread_id,
        message_id=request.message_id,
        snapshot=enriched_snapshot,
        candidate_session_id=raw_session_id,
    )

    # 3. Fallback enrich from LangGraph state if prompt or llm_output still missing
    if not enriched_snapshot.get("prompt") or not enriched_snapshot.get("llm_output"):
        await _enrich_from_graph_state(request.thread_id, enriched_snapshot)
        if not raw_session_id and enriched_snapshot.get("session_id"):
            raw_session_id = str(enriched_snapshot["session_id"]).strip() or None

    if raw_session_id:
        enriched_snapshot["session_id"] = raw_session_id
    if resolved_trace_id:
        enriched_snapshot["trace_id"] = resolved_trace_id

    # Verify foreign-key existence in chat_sessions before populating FeedbackRecord.session_id
    fk_session_id: Optional[str] = None
    if raw_session_id:
        has_session_row = (
            db.query(ChatSession.session_id)
            .filter(ChatSession.session_id == raw_session_id)
            .first()
        )
        if has_session_row is not None:
            fk_session_id = raw_session_id

    clean_correction = (
        redact_text(request.user_correction) if request.user_correction is not None else None
    )
    clean_snapshot = (
        redact_sensitive_payload(enriched_snapshot) if enriched_snapshot else None
    )

    feedback = FeedbackRecord(
        session_id=fk_session_id,
        thread_id=request.thread_id,
        message_id=request.message_id,
        score=request.score,
        user_correction=clean_correction,
        context_snapshot=clean_snapshot,
    )
    db.add(feedback)
    db.commit()
    db.refresh(feedback)
    feedback_id = feedback.id

    if request.score == -1:
        try:
            prompt_text = str(enriched_snapshot.get("prompt") or request.user_correction or "").strip()
            if prompt_text:
                write_hard_case_sync(
                    db,
                    query=prompt_text,
                    signal_type="user_thumbs_down",
                    predicted_label=str(enriched_snapshot.get("intent") or "").strip() or None,
                    predicted_method="user_feedback",
                    confidence=None,
                    session_id=raw_session_id,
                    message_id=request.message_id,
                )
        except Exception as exc:
            try:
                db.rollback()
            except Exception:
                pass
            logger.warning(
                "[Feedback] Hard-case capture failed cleanly (feedback_id=%s): %s",
                feedback_id,
                exc,
            )

    report_feedback_score_to_langfuse(
        trace_id=resolved_trace_id,
        score=request.score,
        comment=clean_correction,
        message_id=request.message_id,
    )

    return FeedbackResponse(
        id=feedback_id,
        status="success",
        message="Feedback successfully recorded for model alignment.",
        session_id=raw_session_id,
        trace_id=resolved_trace_id,
    )

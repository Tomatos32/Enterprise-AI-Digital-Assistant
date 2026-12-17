"""Chat Management, Session Persistence & Three-Layer Abort Control REST API Router."""

import asyncio
import logging
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from backend.core.exceptions import PermissionDeniedError
from backend.core.rbac import UserPayload, get_optional_current_user
from backend.core.task_manager import task_manager
from backend.db.session import get_db
from backend.graph.workflow import graph
from backend.models.chat import ChatMessage, ChatSession

router = APIRouter()
logger = logging.getLogger(__name__)


def _assert_session_owner(session: ChatSession, current_user: Optional[UserPayload]) -> None:
    """Enforces per-user session ownership when request carries an authenticated identity."""
    if current_user is not None and session.user_id != current_user.username:
        raise PermissionDeniedError("无权访问或修改其他用户的对话会话")


# ---------------------------------------------------------
# Pydantic Request / Response Schemas
# ---------------------------------------------------------
class ChatAbortRequest(BaseModel):
    thread_id: str = Field(..., description="会话线程 ID (如 thread_001)")
    request_id: Optional[str] = Field(None, description="可选当前生成请求 ID")


class SessionCreateRequest(BaseModel):
    title: Optional[str] = Field("新对话", description="会话标题")
    user_id: Optional[str] = Field("u_ws_default", description="所属用户 ID")


class SessionTitleUpdateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200, description="新会话标题")


class ChatSessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    session_id: str
    user_id: str
    title: str
    is_deleted: bool
    created_at: datetime
    updated_at: datetime


class ChatMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    session_id: str
    role: str
    content: str
    sources: Optional[str] = None
    thought: Optional[str] = None
    duration_seconds: Optional[float] = None
    thought_steps: Optional[str] = None
    created_at: datetime


# ---------------------------------------------------------
# REST Endpoints
# ---------------------------------------------------------
@router.post("/sessions", response_model=ChatSessionResponse, tags=["Chat Sessions"])
async def create_chat_session(
    req: SessionCreateRequest,
    db: Session = Depends(get_db),
    current_user: Optional[UserPayload] = Depends(get_optional_current_user),
):
    """Creates a new persistent chat session."""
    new_session_id = f"sess_{uuid.uuid4().hex[:12]}"
    effective_user_id = current_user.username if current_user else (req.user_id or "u_ws_default")
    session = ChatSession(
        session_id=new_session_id,
        user_id=effective_user_id,
        title=req.title or "新对话",
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


@router.get("/sessions", response_model=List[ChatSessionResponse], tags=["Chat Sessions"])
async def list_chat_sessions(
    user_id: str = Query("u_ws_default", description="用户 ID 过滤"),
    limit: int = Query(50, ge=1, le=100, description="返回数量"),
    offset: int = Query(0, ge=0, description="偏移量"),
    db: Session = Depends(get_db),
    current_user: Optional[UserPayload] = Depends(get_optional_current_user),
):
    """Lists active (non-deleted) chat sessions for the specified user ordered by last updated."""
    effective_user_id = current_user.username if current_user else user_id
    query = (
        db.query(ChatSession)
        .filter(ChatSession.user_id == effective_user_id, ChatSession.is_deleted == False)  # noqa: E712
        .order_by(ChatSession.updated_at.desc())
        .offset(offset)
        .limit(limit)
    )
    return query.all()


@router.get("/sessions/{session_id}/messages", response_model=List[ChatMessageResponse], tags=["Chat Sessions"])
async def get_session_messages(
    session_id: str,
    db: Session = Depends(get_db),
    current_user: Optional[UserPayload] = Depends(get_optional_current_user),
):
    """Retrieves all chat messages for a specific session ordered by creation time."""
    # Ensure session exists and not deleted
    session = (
        db.query(ChatSession)
        .filter(ChatSession.session_id == session_id, ChatSession.is_deleted == False)  # noqa: E712
        .first()
    )
    if not session:
        raise HTTPException(status_code=404, detail=f"Chat session '{session_id}' not found or has been deleted.")

    _assert_session_owner(session, current_user)

    messages = (
        db.query(ChatMessage)
        .filter(ChatMessage.session_id == session_id)
        .order_by(ChatMessage.created_at.asc())
        .all()
    )
    return messages


@router.put("/sessions/{session_id}/title", response_model=ChatSessionResponse, tags=["Chat Sessions"])
async def update_session_title(
    session_id: str,
    req: SessionTitleUpdateRequest,
    db: Session = Depends(get_db),
    current_user: Optional[UserPayload] = Depends(get_optional_current_user),
):
    """Renames an existing chat session."""
    session = (
        db.query(ChatSession)
        .filter(ChatSession.session_id == session_id, ChatSession.is_deleted == False)  # noqa: E712
        .first()
    )
    if not session:
        raise HTTPException(status_code=404, detail=f"Chat session '{session_id}' not found.")

    _assert_session_owner(session, current_user)

    session.title = req.title.strip()
    session.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(session)
    return session


@router.delete("/sessions/{session_id}", tags=["Chat Sessions"])
async def delete_chat_session(
    session_id: str,
    db: Session = Depends(get_db),
    current_user: Optional[UserPayload] = Depends(get_optional_current_user),
):
    """Soft-deletes a chat session so it no longer appears in active history."""
    session = (
        db.query(ChatSession)
        .filter(ChatSession.session_id == session_id, ChatSession.is_deleted == False)  # noqa: E712
        .first()
    )
    if not session:
        raise HTTPException(status_code=404, detail=f"Chat session '{session_id}' not found.")

    _assert_session_owner(session, current_user)

    session.is_deleted = True
    session.updated_at = datetime.utcnow()
    db.commit()
    return {"status": "SUCCESS", "message": f"Session '{session_id}' successfully deleted."}


async def cleanup_aborted_thread_checkpoint(
    thread_id: str,
    *,
    graph_obj: Any = None,
    extra_metadata: Optional[Dict[str, Any]] = None,
    expected_request_id: Optional[str] = None,
) -> bool:
    """Marks aborted/stale thread checkpoint as CANCELLED and clears pending interrupt next nodes."""
    target_graph = graph_obj or graph
    config = {"configurable": {"thread_id": thread_id}}
    try:
        if hasattr(target_graph, "aget_state"):
            state_snapshot = await target_graph.aget_state(config)
        elif hasattr(target_graph, "get_state"):
            state_snapshot = await asyncio.to_thread(target_graph.get_state, config)
        else:
            return False

        has_values = bool(state_snapshot and getattr(state_snapshot, "values", None))
        has_next = bool(state_snapshot and getattr(state_snapshot, "next", ()))
        if not (has_values or has_next):
            return False

        raw_vals = getattr(state_snapshot, "values", None)
        vals_dict = raw_vals if isinstance(raw_vals, dict) else {}
        raw_meta = vals_dict.get("metadata")
        meta: Dict[str, Any] = dict(raw_meta) if isinstance(raw_meta, dict) else {}

        clean_expected_req = str(expected_request_id or "").strip()
        snap_req = str(meta.get("request_id") or "").strip()
        if clean_expected_req and snap_req and snap_req != clean_expected_req:
            return False

        meta["status"] = "CANCELLED"
        meta["aborted_at"] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        for stale_key in (
            "escalate_to_ticket_confirm",
            "ticket_drafts",
            "ticket_applicant",
            "escalate_to_approval",
            "purchase_args",
        ):
            meta.pop(stale_key, None)
        for key in [k for k in meta.keys() if str(k).startswith("ticket_confirm_")]:
            meta.pop(key, None)
        if extra_metadata:
            meta.update(extra_metadata)

        update_values: Dict[str, Any] = {
            "metadata": meta,
            "ticket_drafts": [],
            "current_step": "cancelled",
        }
        if hasattr(target_graph, "aupdate_state"):
            try:
                await target_graph.aupdate_state(config, update_values, as_node="generate")
            except TypeError:
                await target_graph.aupdate_state(config, update_values)
        elif hasattr(target_graph, "update_state"):
            try:
                await asyncio.to_thread(target_graph.update_state, config, update_values, as_node="generate")
            except TypeError:
                await asyncio.to_thread(target_graph.update_state, config, update_values)
        else:
            return False
        return True
    except Exception as exc:
        logger.debug("[Chat] cleanup_aborted_thread_checkpoint skipped for %s: %s", thread_id, exc)
        return False


@router.post("/abort", tags=["Chat Control"])
async def abort_chat_generation(
    req: ChatAbortRequest,
    db: Session = Depends(get_db),
    current_user: Optional[UserPayload] = Depends(get_optional_current_user),
) -> Dict[str, Any]:
    """Three-Layer AI Abort API:

    1. Cancels active running asyncio Task for thread_id.
    2. Updates LangGraph Checkpointer state metadata to status='CANCELLED' and clears dangling next nodes.
    """
    if current_user is not None:
        session = await asyncio.to_thread(
            lambda: (
                db.query(ChatSession)
                .filter(ChatSession.session_id == req.thread_id, ChatSession.is_deleted == False)  # noqa: E712
                .first()
            )
        )
        if session is not None:
            _assert_session_owner(session, current_user)

    # 1. Cancel active running asyncio Task (Layer 2 Cancellation)
    clean_req_id = str(req.request_id or "").strip() or None
    task_cancelled = await task_manager.aabort_task(req.thread_id, request_id=clean_req_id, timeout=0.5)

    # 2. Update Checkpointer State Metadata with status='CANCELLED' (Layer 3 Checkpoint Cleanup)
    active_req = task_manager.get_request_id(req.thread_id)
    if clean_req_id and active_req and active_req != clean_req_id:
        snapshot_saved = False
    else:
        snapshot_saved = await cleanup_aborted_thread_checkpoint(
            req.thread_id,
            expected_request_id=clean_req_id,
        )

    resp: Dict[str, Any] = {
        "status": "SUCCESS",
        "thread_id": req.thread_id,
        "task_cancelled": task_cancelled,
        "checkpointer_snapshot_saved": snapshot_saved,
        "message": f"会话线程 '{req.thread_id}' 已物理成功中断，更新快照为 CANCELLED",
    }
    if clean_req_id:
        resp["request_id"] = clean_req_id
    return resp

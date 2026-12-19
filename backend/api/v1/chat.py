"""Chat Management, Session Persistence & Three-Layer Abort Control REST API Router."""

import asyncio
from contextlib import nullcontext
import logging
import re
import uuid
from datetime import datetime
from typing import Any, ContextManager, Dict, List, Optional, Tuple, Union
from fastapi import APIRouter, Depends, HTTPException, Query
from langgraph.checkpoint.memory import MemorySaver
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from backend.core.exceptions import PermissionDeniedError
from backend.core.rbac import UserPayload, get_optional_current_user
from backend.core.task_manager import task_manager
from backend.db.session import get_db, get_static_pool_lock, session_scope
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


class ChatRewindRequest(BaseModel):
    message_id: Union[int, str] = Field(..., description="目标用户消息 ID（支持整型或 db_msg_<id>）")
    thread_id: Optional[str] = Field(None, max_length=128, description="可选会话线程 ID，默认等于 session_id")
    new_content: Optional[str] = Field(None, max_length=4000, description="可选编辑后的新问题文本，用于更新首问标题")

    @field_validator("message_id", mode="before")
    @classmethod
    def _prevent_bool_int_coercion(cls, value: Any) -> Any:
        # Prevent Pydantic lax int coercion from turning JSON true/false into 1/0
        if isinstance(value, bool):
            return "true" if value else "false"
        return value


class ChatRewindResponse(BaseModel):
    status: str = "SUCCESS"
    session_id: str
    thread_id: str
    rewound_from_message_id: str
    deleted_count: int
    remaining_count: int
    title: str
    task_cancelled: bool
    checkpoint_cleared: bool


_CHAT_MSG_ID_RE = re.compile(r"(?:db_msg_)?([1-9][0-9]*)")


def parse_chat_message_id(raw_id: Union[int, str]) -> int:
    """Parses a persisted ChatMessage ID from positive int or 'db_msg_<int>' string."""
    if isinstance(raw_id, bool):
        raise HTTPException(status_code=400, detail="Invalid message_id format")
    if isinstance(raw_id, int):
        if raw_id <= 0:
            raise HTTPException(status_code=400, detail="Invalid message_id: must be positive")
        return raw_id
    raw_str = str(raw_id or "").strip()
    match = _CHAT_MSG_ID_RE.fullmatch(raw_str)
    if not match:
        raise HTTPException(status_code=400, detail=f"Invalid message_id format: '{raw_str}'")
    return int(match.group(1))


def _compute_rewound_title(new_content: Optional[str]) -> str:
    """Derives session title from edited first user message or falls back to default."""
    cleaned = (new_content or "").strip()
    return cleaned[:30] if cleaned else "新对话"


def _check_thread_db_owner(
    db: Session,
    *,
    session_id: str,
    session_owner_id: str,
    effective_thread_id: str,
    current_user: Optional[UserPayload] = None,
) -> None:
    """Blocks IDOR via DB ChatSession lookup when caller supplies thread_id != session_id."""
    if effective_thread_id == session_id:
        return

    other_session = (
        db.query(ChatSession)
        .filter(ChatSession.session_id == effective_thread_id)
        .first()
    )
    if other_session is not None:
        if other_session.user_id != session_owner_id:
            raise PermissionDeniedError("无权操作或回滚其他用户的会话线程")
        if current_user is not None and other_session.user_id != current_user.username:
            raise PermissionDeniedError("无权操作或回滚其他用户的会话线程")


def _rewind_validate_phase1(
    db: Session,
    *,
    session_id: str,
    message_id: Union[int, str],
    current_user: Optional[UserPayload] = None,
    thread_id: Optional[str] = None,
) -> Tuple[str, int, str]:
    """Phase 1 (sync DB): validates session, owner, message_id, role=='user', and DB thread owner."""
    session = (
        db.query(ChatSession)
        .filter(ChatSession.session_id == session_id, ChatSession.is_deleted == False)  # noqa: E712
        .first()
    )
    if not session:
        raise HTTPException(status_code=404, detail=f"Chat session '{session_id}' not found.")

    _assert_session_owner(session, current_user)
    session_owner_id = str(session.user_id)

    parsed_msg_id = parse_chat_message_id(message_id)
    target_msg = (
        db.query(ChatMessage)
        .filter(ChatMessage.id == parsed_msg_id, ChatMessage.session_id == session_id)
        .first()
    )
    if not target_msg:
        raise HTTPException(
            status_code=404,
            detail=f"Message 'db_msg_{parsed_msg_id}' not found in session '{session_id}'.",
        )
    if target_msg.role != "user":
        raise HTTPException(
            status_code=400,
            detail="Only user messages can be rewound and edited.",
        )

    effective_thread_id = str(thread_id or "").strip() or session_id
    _check_thread_db_owner(
        db,
        session_id=session_id,
        session_owner_id=session_owner_id,
        effective_thread_id=effective_thread_id,
        current_user=current_user,
    )
    return session_owner_id, parsed_msg_id, effective_thread_id


async def _validate_rewind_checkpoint_ownership(
    *,
    session_id: str,
    session_owner_id: str,
    effective_thread_id: str,
    current_user: Optional[UserPayload] = None,
    graph_obj: Any = None,
) -> None:
    """Phase 2 (async, zero DB lock held): blocks IDOR via checkpoint state when thread_id != session_id."""
    if effective_thread_id == session_id:
        return

    target_graph = graph_obj or graph
    config = {"configurable": {"thread_id": effective_thread_id}}
    state_snapshot: Any = None
    try:
        if hasattr(target_graph, "aget_state"):
            state_snapshot = await target_graph.aget_state(config)
        elif hasattr(target_graph, "get_state"):
            state_snapshot = await asyncio.to_thread(target_graph.get_state, config)
    except Exception as exc:
        logger.debug("[Chat] Thread ownership checkpoint probe skipped for %s: %s", effective_thread_id, exc)
        return

    raw_vals = getattr(state_snapshot, "values", None) if state_snapshot is not None else None
    if not isinstance(raw_vals, dict) or not raw_vals:
        return

    raw_meta = raw_vals.get("metadata")
    meta = raw_meta if isinstance(raw_meta, dict) else {}
    snap_uid = str(raw_vals.get("user_id") or "").strip()
    snap_sid = str(raw_vals.get("session_id") or meta.get("session_id") or "").strip()

    if snap_uid and snap_uid != "u_ws_default":
        if current_user is not None and snap_uid != current_user.username:
            raise PermissionDeniedError("无权操作或回滚其他用户的会话线程")
        if snap_uid != session_owner_id:
            raise PermissionDeniedError("无权操作或回滚其他用户的会话线程")

    if snap_sid and snap_sid != session_id:
        raise PermissionDeniedError("无权操作或回滚其他会话的检查点线程")


def _rewind_truncate_phase3(
    db: Session,
    *,
    session_id: str,
    parsed_msg_id: int,
    current_user: Optional[UserPayload] = None,
    new_content: Optional[str] = None,
) -> Tuple[int, int, str]:
    """Phase 3 (sync DB): re-verifies session/target message, truncates messages, updates title, commits."""
    try:
        session = (
            db.query(ChatSession)
            .filter(ChatSession.session_id == session_id, ChatSession.is_deleted == False)  # noqa: E712
            .first()
        )
        if not session:
            raise HTTPException(status_code=404, detail=f"Chat session '{session_id}' not found.")
        _assert_session_owner(session, current_user)

        target_msg = (
            db.query(ChatMessage)
            .filter(ChatMessage.id == parsed_msg_id, ChatMessage.session_id == session_id)
            .first()
        )
        if not target_msg:
            raise HTTPException(
                status_code=404,
                detail=f"Message 'db_msg_{parsed_msg_id}' not found in session '{session_id}'.",
            )
        if target_msg.role != "user":
            raise HTTPException(
                status_code=400,
                detail="Only user messages can be rewound and edited.",
            )

        earliest_user_msg = (
            db.query(ChatMessage.id)
            .filter(ChatMessage.session_id == session_id, ChatMessage.role == "user")
            .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
            .first()
        )
        is_first_user_rewound = earliest_user_msg is not None and int(earliest_user_msg[0]) == parsed_msg_id

        # Truncate ChatMessage at and after target_msg.id; audit tables have zero FK to chat_messages
        deleted_count = (
            db.query(ChatMessage)
            .filter(ChatMessage.session_id == session_id, ChatMessage.id >= parsed_msg_id)
            .delete(synchronize_session=False)
        )
        remaining_count = (
            db.query(ChatMessage)
            .filter(ChatMessage.session_id == session_id)
            .count()
        )

        if is_first_user_rewound or remaining_count == 0:
            session.title = _compute_rewound_title(new_content)
        session.updated_at = datetime.utcnow()
        new_title = str(session.title)
        db.commit()
        return int(deleted_count), int(remaining_count), new_title
    except Exception:
        db.rollback()
        raise


async def _delete_thread_checkpoint(thread_id: str, *, graph_obj: Any = None) -> bool:
    """Thoroughly clears LangGraph checkpoints for thread_id so resent turns cold-start cleanly."""
    target_graph = graph_obj or graph
    checkpointer = getattr(target_graph, "checkpointer", None)
    if checkpointer is None:
        return False
    try:
        if hasattr(checkpointer, "adelete_thread") and callable(checkpointer.adelete_thread):
            await checkpointer.adelete_thread(thread_id)
            return True
        if hasattr(checkpointer, "delete_thread") and callable(checkpointer.delete_thread):
            await asyncio.to_thread(checkpointer.delete_thread, thread_id)
            return True
        if isinstance(checkpointer, MemorySaver):
            storage = getattr(checkpointer, "storage", None)
            if isinstance(storage, dict):
                storage.pop(thread_id, None)
            writes = getattr(checkpointer, "writes", None)
            if isinstance(writes, dict):
                for wk in [k for k in writes.keys() if isinstance(k, tuple) and k and k[0] == thread_id]:
                    writes.pop(wk, None)
            blobs = getattr(checkpointer, "blobs", None)
            if isinstance(blobs, dict):
                for bk in [k for k in blobs.keys() if isinstance(k, tuple) and k and k[0] == thread_id]:
                    blobs.pop(bk, None)
            return True
        return False
    except Exception as exc:
        logger.warning("[Chat] Failed to delete checkpoint for thread %s: %s", thread_id, exc)
        return False


async def rewind_chat_session(
    db: Optional[Session],
    *,
    session_id: str,
    message_id: Union[int, str],
    current_user: Optional[UserPayload] = None,
    thread_id: Optional[str] = None,
    new_content: Optional[str] = None,
    graph_obj: Any = None,
    skip_request_id: Optional[str] = None,
    session_factory: Any = None,
) -> Dict[str, Any]:
    """4-phase rewind releasing all DB transactions and StaticPool locks before every await boundary.

    Phase 1 (sync DB): validate session, owner, message_id, role=='user', DB thread owner.
    Phase 2 (async, zero DB lock): validate checkpoint ownership (IDOR) and abort active task.
    Phase 3 (sync DB): truncate ChatMessage (preserving audit tables), refresh title, commit.
    Phase 4 (async, zero DB lock): delete LangGraph checkpoints for clean cold start.
    """
    if db is None and session_factory is None:
        raise ValueError("Either db or session_factory must be provided to rewind_chat_session")

    def _run_phase1_factory() -> Tuple[str, int, str]:
        with session_scope(session_factory) as p1_db:
            return _rewind_validate_phase1(
                p1_db,
                session_id=session_id,
                message_id=message_id,
                current_user=current_user,
                thread_id=thread_id,
            )

    if session_factory is not None:
        session_owner_id, parsed_msg_id, effective_thread_id = await asyncio.to_thread(_run_phase1_factory)
    else:
        assert db is not None
        lock_cm1: ContextManager[Any] = get_static_pool_lock(db.get_bind()) or nullcontext()
        with lock_cm1:
            try:
                session_owner_id, parsed_msg_id, effective_thread_id = _rewind_validate_phase1(
                    db,
                    session_id=session_id,
                    message_id=message_id,
                    current_user=current_user,
                    thread_id=thread_id,
                )
            finally:
                # End Phase 1 read txn before any await to avoid pinned pool connections or SQLite contention
                db.rollback()

    # Phase 2 (async, zero DB lock or open transaction held)
    await _validate_rewind_checkpoint_ownership(
        session_id=session_id,
        session_owner_id=session_owner_id,
        effective_thread_id=effective_thread_id,
        current_user=current_user,
        graph_obj=graph_obj,
    )

    clean_skip_req = str(skip_request_id or "").strip() or None
    task_cancelled = False
    active_req = task_manager.get_request_id(effective_thread_id)
    if not (clean_skip_req and active_req == clean_skip_req):
        task_cancelled = await task_manager.aabort_task(effective_thread_id, timeout=0.5)
    if session_id != effective_thread_id:
        active_sess_req = task_manager.get_request_id(session_id)
        if not (clean_skip_req and active_sess_req == clean_skip_req):
            session_cancelled = await task_manager.aabort_task(session_id, timeout=0.5)
            task_cancelled = task_cancelled or session_cancelled

    # Phase 3 (sync DB, commits and releases txn/lock before Phase 4 await)
    def _run_phase3_factory() -> Tuple[int, int, str]:
        with session_scope(session_factory) as p3_db:
            return _rewind_truncate_phase3(
                p3_db,
                session_id=session_id,
                parsed_msg_id=parsed_msg_id,
                current_user=current_user,
                new_content=new_content,
            )

    if session_factory is not None:
        deleted_count, remaining_count, new_title = await asyncio.to_thread(_run_phase3_factory)
    else:
        assert db is not None
        lock_cm3: ContextManager[Any] = get_static_pool_lock(db.get_bind()) or nullcontext()
        with lock_cm3:
            deleted_count, remaining_count, new_title = _rewind_truncate_phase3(
                db,
                session_id=session_id,
                parsed_msg_id=parsed_msg_id,
                current_user=current_user,
                new_content=new_content,
            )

    # Phase 4 (async, zero DB lock or open transaction held)
    checkpoint_cleared = await _delete_thread_checkpoint(effective_thread_id, graph_obj=graph_obj)

    return {
        "status": "SUCCESS",
        "session_id": session_id,
        "thread_id": effective_thread_id,
        "rewound_from_message_id": f"db_msg_{parsed_msg_id}",
        "deleted_count": int(deleted_count),
        "remaining_count": int(remaining_count),
        "title": new_title,
        "task_cancelled": bool(task_cancelled),
        "checkpoint_cleared": bool(checkpoint_cleared),
    }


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
        .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
        .all()
    )
    return messages


@router.post("/sessions/{session_id}/rewind", response_model=ChatRewindResponse, tags=["Chat Sessions"])
async def rewind_chat_session_endpoint(
    session_id: str,
    req: ChatRewindRequest,
    db: Session = Depends(get_db),
    current_user: Optional[UserPayload] = Depends(get_optional_current_user),
) -> ChatRewindResponse:
    """Rewinds a chat session to a prior user message, aborting active tasks and clearing checkpoints."""
    result = await rewind_chat_session(
        db,
        session_id=session_id,
        message_id=req.message_id,
        current_user=current_user,
        thread_id=req.thread_id,
        new_content=req.new_content,
    )
    return ChatRewindResponse(**result)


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

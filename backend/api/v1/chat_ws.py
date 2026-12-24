"""WebSocket Duplex Streaming Route for Enterprise AI Digital Assistant with DB Persistence."""

import asyncio
from datetime import datetime
import hashlib
import json
import logging
import re
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple
import uuid
from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.errors import GraphInterrupt
from langgraph.types import Command

from backend.core.context_window import strip_internal_answer_tags, strip_tool_receipt_noise
from backend.core.exceptions import AuthenticationError, PermissionDeniedError
from backend.core.guardrails import StreamingSanitizer, sanitize_text, validate_input
from backend.core.metrics import record_ttft, set_active_ws_connections
from backend.core.rbac import UserPayload, resolve_user_from_token
from backend.core.runtime_config import get_runtime_config
from backend.core.task_manager import task_manager
from backend.core.telemetry import (
    EnterpriseTraceCallbackHandler,
    clear_trace_context,
    schedule_post_stream_faithfulness,
    set_trace_context,
    update_turn_trace_message_id,
)
from backend.api.v1.chat import cleanup_aborted_thread_checkpoint, rewind_chat_session
from backend.api.v1.workflow import dispatch_webhook_async
from backend.db.session import SessionLocal, session_scope
from backend.graph.nodes.generate_node import (
    _is_low_confidence_context,
    _safe_float,
    resolve_effective_min_score,
)
from backend.graph.workflow import build_trace_run_config, graph
from backend.models.chat import ChatMessage, ChatSession
from backend.models.checkpoint import LangGraphCheckpoint, LangGraphCheckpointWrite
from backend.tools.impl.ticket_tools import build_ticket_draft_confirm_payload

logger = logging.getLogger(__name__)

router = APIRouter(prefix="", tags=["WebSocket Chat"])
_mock_pending_interrupts: Dict[str, Dict[str, Any]] = {}
_INTERNAL_WS_METADATA_KEYS = frozenset(
    {
        "semantic_top3",
        "semantic_shadow",
        "semantic_decision",
        "semantic_scorer",
        "head_version",
        "semantic_head_label",
        "clarify_route",
        "clarify_candidates",
        "retrieved_tool_names",
        "tool_retrieval_mode",
        "tool_retrieval_domain",
        "tool_retrieval_count",
        "tool_policy_decision",
    }
)


def strip_internal_ws_metadata(raw_meta: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Removes internal routing and clarification metadata keys from WS-facing dicts."""
    if not raw_meta or not isinstance(raw_meta, Mapping):
        return {}
    return {k: v for k, v in raw_meta.items() if k not in _INTERNAL_WS_METADATA_KEYS}


class ConnectionManager:
    """Manages active WebSocket connections with thread_id and user_id bindings."""

    def __init__(self):
        self.active_connections: Dict[str, WebSocket] = {}
        self.connection_users: Dict[str, str] = {}
        self.user_connections: Dict[str, set[str]] = {}
        self.thread_connections: Dict[str, set[str]] = {}
        self.connection_threads: Dict[str, set[str]] = {}

    async def connect(self, client_id: str, websocket: WebSocket):
        await websocket.accept()
        self.active_connections[client_id] = websocket
        set_active_ws_connections(len(self.active_connections))

    def bind_connection(
        self,
        client_id: str,
        *,
        user_id: Optional[str] = None,
        thread_id: Optional[str] = None,
    ) -> None:
        if client_id not in self.active_connections:
            return
        clean_uid = str(user_id or "").strip()
        if clean_uid and clean_uid != "u_ws_default":
            prev_uid = self.connection_users.get(client_id)
            if prev_uid and prev_uid != clean_uid:
                prev_set = self.user_connections.get(prev_uid)
                if prev_set:
                    prev_set.discard(client_id)
                    if not prev_set:
                        self.user_connections.pop(prev_uid, None)
            self.connection_users[client_id] = clean_uid
            self.user_connections.setdefault(clean_uid, set()).add(client_id)

        clean_tid = str(thread_id or "").strip()
        if clean_tid:
            self.thread_connections.setdefault(clean_tid, set()).add(client_id)
            self.connection_threads.setdefault(client_id, set()).add(clean_tid)

    def disconnect(self, client_id: str, websocket: Optional[WebSocket] = None):
        if client_id in self.active_connections:
            if websocket is None or self.active_connections.get(client_id) is websocket:
                del self.active_connections[client_id]
                uid = self.connection_users.pop(client_id, None)
                if uid and uid in self.user_connections:
                    self.user_connections[uid].discard(client_id)
                    if not self.user_connections[uid]:
                        self.user_connections.pop(uid, None)
                for tid in self.connection_threads.pop(client_id, set()):
                    t_set = self.thread_connections.get(tid)
                    if t_set:
                        t_set.discard(client_id)
                        if not t_set:
                            self.thread_connections.pop(tid, None)
                set_active_ws_connections(len(self.active_connections))

    async def send_json(self, client_id: str, message: dict):
        if client_id in self.active_connections:
            await self.active_connections[client_id].send_text(json.dumps(message, ensure_ascii=False))

    async def send_to_clients(self, client_ids: List[str], message: dict) -> int:
        sent_count = 0
        for cid in client_ids:
            ws = self.active_connections.get(cid)
            if ws is None:
                continue
            if await safe_send_json(ws, message):
                sent_count += 1
        return sent_count


manager = ConnectionManager()


async def notify_ticket_created_realtime(
    *,
    thread_id: str,
    session_id: str,
    tickets: List[Dict[str, Any]],
    message: str,
    user_id: Optional[str] = None,
    request_id: Optional[str] = None,
) -> bool:
    """Broadcasts a sanitized `ticket_created` event to active WS clients for the thread/user."""
    clean_msg = strip_tool_receipt_noise(
        strip_internal_answer_tags(sanitize_text(str(message or ""))),
        include_sla_priority=True,
    )
    if not clean_msg:
        clean_msg = "已为您提交工单申请，您可以在「工单中心」随时查看进展。"

    payload: Dict[str, Any] = {
        "type": "ticket_created",
        "thread_id": str(thread_id or ""),
        "session_id": str(session_id or ""),
        "count": len(tickets),
        "tickets": list(tickets),
        "message": clean_msg,
    }
    if request_id:
        payload["request_id"] = request_id
    target_cids: set[str] = set()
    clean_tid = str(thread_id or "").strip()
    if clean_tid:
        target_cids.update(manager.thread_connections.get(clean_tid, set()))
    clean_uid = str(user_id or "").strip()
    if clean_uid and clean_uid != "u_ws_default":
        target_cids.update(manager.user_connections.get(clean_uid, set()))
    if not target_cids:
        return False
    return (await manager.send_to_clients(sorted(target_cids), payload)) > 0


def _normalize_direct_write_ticket(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    tid = str(raw.get("ticket_id") or "").strip()
    if not tid or str(raw.get("status") or "").upper() != "SUCCESS":
        return None
    title = str(raw.get("title") or "").strip()
    if not title:
        if raw.get("system_name"):
            title = f"系统权限申请：{raw['system_name']} ({raw.get('permission_level', 'read')})"
        elif raw.get("category"):
            title = f"费用报销申请：{raw['category']}"
        else:
            title = str(raw.get("ticket_type_label") or "协同工单")
    return {
        "ticket_id": tid,
        "title": title,
        "description": str(raw.get("description") or raw.get("reason") or raw.get("message") or title),
        "ticket_type": str(raw.get("ticket_type") or "GENERAL"),
        "ticket_type_label": str(raw.get("ticket_type_label") or ""),
        "department": str(raw.get("department") or "IT"),
        "department_name": str(raw.get("department_name") or ""),
        "priority": str(raw.get("priority") or "P3"),
        "status": str(raw.get("ticket_status") or "PENDING_APPROVAL"),
        "ticket_status": str(raw.get("ticket_status") or "PENDING_APPROVAL"),
        "status_label": str(raw.get("status_label") or ""),
        "requires_approval": bool(raw.get("requires_approval", True)),
        "applicant_username": raw.get("applicant_username"),
        "applicant_name": raw.get("applicant_name"),
        "response_sla": raw.get("response_sla"),
        "resolution_sla": raw.get("resolution_sla"),
        "created_at": raw.get("created_at"),
    }


def _extract_direct_write_tickets(
    final_values: Dict[str, Any],
    final_meta: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Extracts newly persisted direct-write Ticket records from non-resume tool turns."""
    if not final_meta.get("tool_executed"):
        return []
    messages = list(final_values.get("messages") or [])
    last_human_idx = -1
    for idx in range(len(messages) - 1, -1, -1):
        if isinstance(messages[idx], HumanMessage):
            last_human_idx = idx
            break
    turn_msgs = messages[last_human_idx + 1 :] if last_human_idx >= 0 else messages

    found: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    for msg in turn_msgs:
        if not isinstance(msg, ToolMessage):
            continue
        if str(getattr(msg, "name", "") or "") not in ("grant_system_permission", "submit_reimbursement", "create_ticket"):
            continue
        try:
            parsed = json.loads(str(getattr(msg, "content", "") or ""))
        except Exception:
            continue
        if isinstance(parsed, dict):
            norm = _normalize_direct_write_ticket(parsed)
            if norm and norm["ticket_id"] not in seen_ids:
                seen_ids.add(norm["ticket_id"])
                found.append(norm)

    if not found and final_meta.get("tool_output"):
        try:
            fb_parsed = json.loads(str(final_meta["tool_output"]))
            candidates = fb_parsed if isinstance(fb_parsed, list) else [fb_parsed]
            for item in candidates:
                payload = item.get("result") if isinstance(item, dict) and "result" in item else item
                if isinstance(payload, dict):
                    norm = _normalize_direct_write_ticket(payload)
                    if norm and norm["ticket_id"] not in seen_ids:
                        seen_ids.add(norm["ticket_id"])
                        found.append(norm)
        except Exception:
            pass
    return found


def _ensure_session_and_record_user_message_with_id(
    session_id: str,
    user_id: str,
    user_message: str,
    enforce_owner: bool = False,
) -> Tuple[List[BaseMessage], Optional[int]]:
    """Ensures ChatSession exists in DB, writes user ChatMessage,

    and returns prior conversation history along with the persisted user message ID.
    """
    history_messages: List[BaseMessage] = []
    user_msg_id: Optional[int] = None
    try:
        with session_scope(SessionLocal) as db:
            session = (
                db.query(ChatSession)
                .filter(ChatSession.session_id == session_id, ChatSession.is_deleted == False)  # noqa: E712
                .first()
            )
            if session and enforce_owner and session.user_id != user_id:
                raise PermissionError("无权访问或修改其他用户的对话会话")
            if not session:
                title = user_message[:30].strip() or "新对话"
                session = ChatSession(
                    session_id=session_id,
                    user_id=user_id,
                    title=title,
                )
                db.add(session)
                db.commit()

            # Load prior messages for multi-turn conversational context (limit 20)
            prior_records = (
                db.query(ChatMessage)
                .filter(ChatMessage.session_id == session_id)
                .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
                .limit(20)
                .all()
            )
            prior_records.reverse()

            for rec in prior_records:
                if rec.role == "user":
                    history_messages.append(HumanMessage(content=rec.content))
                elif rec.role == "assistant":
                    history_messages.append(AIMessage(content=rec.content))

            # Record current user turn
            user_msg_record = ChatMessage(
                session_id=session_id,
                role="user",
                content=user_message,
            )
            db.add(user_msg_record)
            session.updated_at = datetime.utcnow()
            db.commit()
            db.refresh(user_msg_record)
            if user_msg_record.id is not None:
                user_msg_id = int(user_msg_record.id)

    except PermissionError:
        raise
    except Exception as e:
        logger.warning(f"[ChatWS] Failed to persist user message to DB: {e}")

    # Append current message to state
    history_messages.append(HumanMessage(content=user_message))
    return history_messages, user_msg_id


def _ensure_session_and_record_user_message(
    session_id: str,
    user_id: str,
    user_message: str,
    enforce_owner: bool = False,
) -> List[BaseMessage]:
    """Backward-compatible wrapper returning only the conversation history list."""
    history_messages, _ = _ensure_session_and_record_user_message_with_id(
        session_id=session_id,
        user_id=user_id,
        user_message=user_message,
        enforce_owner=enforce_owner,
    )
    return history_messages


def _record_assistant_message(
    session_id: str,
    assistant_message: str,
    sources: Optional[str] = None,
    thought: Optional[str] = None,
    duration_seconds: Optional[float] = None,
    thought_steps: Optional[str] = None,
) -> Optional[int]:
    """Persists assistant completion message, full thought trace, and duration to database."""
    if not assistant_message:
        return None
    try:
        with session_scope(SessionLocal) as db:
            assistant_record = ChatMessage(
                session_id=session_id,
                role="assistant",
                content=assistant_message,
                sources=sources,
                thought=thought,
                duration_seconds=duration_seconds,
                thought_steps=thought_steps,
            )
            db.add(assistant_record)

            session = db.query(ChatSession).filter(ChatSession.session_id == session_id).first()
            if session:
                session.updated_at = datetime.utcnow()

            db.commit()
            db.refresh(assistant_record)
            return int(assistant_record.id)
    except Exception as e:
        logger.warning(f"[ChatWS] Failed to persist assistant response to DB: {e}")
        return None


_STREAM_BRACKET_TAG_CANDIDATES = (
    "[chat answer]",
    "[rag answer]",
    "[tool answer]",
    "[approval answer]",
    "[general answer]",
    "[人机协同审批结果]",
    "[人机协同审批异常]",
    "[系统自动审批]",
    "[系统自动审批失败]",
)
_STREAM_ANSWER_TAG_RE = re.compile(
    r"^\[(?:chat|rag|tool|approval|general)\s+answer\][ \t]*[:：]?[ \t]*",
    flags=re.I,
)
_STREAM_APPROVAL_TAG_RE = re.compile(
    r"^\[(?:人机协同审批结果|人机协同审批异常|系统自动审批|系统自动审批失败)\][ \t]*[:：]?[ \t]*"
)
_STREAM_BOILERPLATE_CANDIDATES = (
    "执行结果汇报",
    "系统操作记录",
    "审计流水记录",
    "执行结果",
    "**执行结果汇报**",
    "**系统操作记录**",
    "**审计流水记录**",
    "**执行结果**",
)
_STREAM_BOILERPLATE_RE = re.compile(
    r"^(?:\*{0,2})(?:执行结果汇报|系统操作记录|审计流水记录|执行结果)(?:\*{0,2})[ \t]*[:：][ \t]*(?:\r?\n)?",
)
_STREAM_LIST_PREFIX_RE = re.compile(r"^([ \t]*(?:\d+\.|[-*•])[ \t]*)")
_STREAM_CITATION_PREFIX = "【依据制度】"
_STREAM_LEGACY_HELLO_PREFIX = "hello! i have processed your message:"
_STREAM_LEGACY_HELLO_RE = re.compile(
    r"^Hello!\s*I have processed your message:\s*['\"].*?['\"]\.\s*",
    flags=re.I,
)


class StreamingAnswerTagFilter:
    """Zero-TTFT-overhead streaming filter that strips split-chunk internal tags and citation lines."""

    def __init__(self) -> None:
        self._buf: str = ""
        self._at_line_start: bool = True
        self._at_stream_start: bool = True
        self._suppress_until_newline: bool = False
        self._suppress_until_think_end: bool = False

    def reset(self) -> None:
        self._buf = ""
        self._at_line_start = True
        self._at_stream_start = True
        self._suppress_until_newline = False
        self._suppress_until_think_end = False

    def _emit_safe_chunk(self, text: str, out: List[str]) -> None:
        if not text:
            return
        out.append(text)
        self._at_line_start = text.endswith("\n")
        self._at_stream_start = False

    def _find_next_trigger_idx(self, text: str) -> int:
        best = len(text)
        for ch in ("[", "【", "<"):
            idx = text.find(ch)
            if idx != -1 and idx < best:
                best = idx
        nl = text.find("\n")
        if nl != -1 and nl + 1 < best:
            best = nl + 1
        return best

    def _try_match_bracket_head(self, buf: str) -> str:
        if "]" not in buf:
            norm = re.sub(r"[ \t]+", " ", buf.lower())
            if any(cand.startswith(norm) for cand in _STREAM_BRACKET_TAG_CANDIDATES):
                return "NEED_MORE"
            return "NO_MATCH"
        m = _STREAM_ANSWER_TAG_RE.match(buf) or _STREAM_APPROVAL_TAG_RE.match(buf)
        if m is None:
            return "NO_MATCH"
        if m.end() == len(buf):
            return "NEED_MORE"
        return f"STRIP:{m.end()}"

    def feed(self, chunk: str) -> str:
        """Processes an incoming token chunk and returns user-safe visible text immediately."""
        if not chunk:
            return ""
        self._buf += chunk
        out: List[str] = []

        while self._buf:
            if self._suppress_until_think_end:
                low = self._buf.lower()
                end_idx = low.find("</think>")
                if end_idx == -1:
                    self._buf = self._buf[-7:] if len(self._buf) > 7 else self._buf
                    break
                self._buf = self._buf[end_idx + 8 :]
                self._suppress_until_think_end = False
                continue

            if self._suppress_until_newline:
                nl_idx = self._buf.find("\n")
                if nl_idx == -1:
                    self._buf = ""
                    break
                self._buf = self._buf[nl_idx + 1 :]
                self._suppress_until_newline = False
                self._at_line_start = True
                continue

            head = self._buf[0]
            if head == "[":
                status = self._try_match_bracket_head(self._buf)
                if status == "NEED_MORE":
                    break
                if status.startswith("STRIP:"):
                    cut = int(status.split(":", 1)[1])
                    self._buf = self._buf[cut:]
                    self._at_stream_start = False
                    continue
                self._emit_safe_chunk("[", out)
                self._buf = self._buf[1:]
                continue

            if head == "【":
                if len(self._buf) < len(_STREAM_CITATION_PREFIX):
                    if _STREAM_CITATION_PREFIX.startswith(self._buf):
                        break
                elif self._buf.startswith(_STREAM_CITATION_PREFIX):
                    self._buf = self._buf[len(_STREAM_CITATION_PREFIX) :]
                    self._suppress_until_newline = True
                    continue
                self._emit_safe_chunk("【", out)
                self._buf = self._buf[1:]
                continue

            if head == "<":
                low = self._buf.lower()
                if len(low) < 7:
                    if "<think>".startswith(low):
                        break
                elif low.startswith("<think>"):
                    self._buf = self._buf[7:]
                    self._suppress_until_think_end = True
                    continue
                self._emit_safe_chunk("<", out)
                self._buf = self._buf[1:]
                continue

            if self._at_stream_start and head in ("H", "h"):
                low = self._buf.lower()
                if len(low) < len(_STREAM_LEGACY_HELLO_PREFIX):
                    if _STREAM_LEGACY_HELLO_PREFIX.startswith(low):
                        break
                else:
                    m_hello = _STREAM_LEGACY_HELLO_RE.match(self._buf)
                    if m_hello:
                        self._buf = self._buf[m_hello.end() :]
                        self._at_stream_start = False
                        continue
                    if low.startswith(_STREAM_LEGACY_HELLO_PREFIX) and len(self._buf) < 160 and "\n" not in self._buf:
                        break

            if self._at_line_start:
                if not self._buf.strip(" \t"):
                    break
                m_list = _STREAM_LIST_PREFIX_RE.match(self._buf)
                if m_list:
                    rest = self._buf[m_list.end() :]
                    if not rest:
                        break
                    if rest[0] in ("[", "【"):
                        if rest.startswith("【") and m_list.group(1).lstrip().startswith(("-", "*", "•")):
                            if len(rest) < len(_STREAM_CITATION_PREFIX) and _STREAM_CITATION_PREFIX.startswith(rest):
                                break
                            if rest.startswith(_STREAM_CITATION_PREFIX):
                                self._buf = rest[len(_STREAM_CITATION_PREFIX) :]
                                self._suppress_until_newline = True
                                continue
                        self._emit_safe_chunk(m_list.group(1), out)
                        self._buf = rest
                        continue
                elif re.match(r"^[ \t]*\d+$", self._buf):
                    break

                if any(cand.startswith(self._buf) for cand in _STREAM_BOILERPLATE_CANDIDATES) or any(
                    self._buf.startswith(cand) and len(self._buf) <= len(cand) + 3 for cand in _STREAM_BOILERPLATE_CANDIDATES
                ):
                    m_bp = _STREAM_BOILERPLATE_RE.match(self._buf)
                    if m_bp:
                        if m_bp.end() == len(self._buf) and not self._buf.endswith("\n"):
                            break
                        self._buf = self._buf[m_bp.end() :]
                        self._at_stream_start = False
                        continue
                    if len(self._buf) < 18 and "\n" not in self._buf and not re.search(r"[^* \t\u4e00-\u9fff:：]", self._buf):
                        break

            cut = self._find_next_trigger_idx(self._buf)
            if cut == 0:
                cut = 1
            safe_slice = self._buf[:cut]
            self._emit_safe_chunk(safe_slice, out)
            self._buf = self._buf[cut:]

        return "".join(out)

    def flush(self) -> str:
        """Flushes remaining buffered characters cleanly at stream completion."""
        if self._suppress_until_newline or self._suppress_until_think_end:
            self._buf = ""
            self._suppress_until_newline = False
            self._suppress_until_think_end = False
            return ""
        if not self._buf:
            return ""
        rem = self._buf
        self._buf = ""
        if rem.startswith("["):
            m = _STREAM_ANSWER_TAG_RE.match(rem) or _STREAM_APPROVAL_TAG_RE.match(rem)
            if m:
                return rem[m.end() :]
        if rem.startswith(_STREAM_CITATION_PREFIX):
            return ""
        m_bp = _STREAM_BOILERPLATE_RE.match(rem)
        if m_bp:
            return rem[m_bp.end() :]
        m_list = _STREAM_LIST_PREFIX_RE.match(rem)
        if m_list:
            rest = rem[m_list.end() :]
            if rest.startswith("["):
                m = _STREAM_ANSWER_TAG_RE.match(rest) or _STREAM_APPROVAL_TAG_RE.match(rest)
                if m:
                    return m_list.group(1) + rest[m.end() :]
            if rest.startswith(_STREAM_CITATION_PREFIX) and m_list.group(1).lstrip().startswith(("-", "*", "•")):
                return ""
        return rem


def build_traceable_sources(
    context: List[Dict[str, Any]],
    limit: int = 5,
) -> List[Dict[str, Any]]:
    """Builds deterministic, traceable citation payloads from retrieved chunk metadata."""
    if not context or limit <= 0:
        return []

    sources: List[Dict[str, Any]] = []
    seen_doc_ids: set[str] = set()

    for idx, doc in enumerate(context, 1):
        if not isinstance(doc, dict):
            continue
        meta = doc.get("metadata")
        if not isinstance(meta, dict):
            meta = {}
        content = str(doc.get("content") or "").strip()

        raw_source = (
            meta.get("source_file")
            or meta.get("filename")
            or meta.get("source")
            or meta.get("title")
            or f"kb_doc_{idx}"
        )
        source_file = str(raw_source).replace("\\", "/").split("/")[-1].strip() or f"kb_doc_{idx}"
        section_path = str(meta.get("section_path") or meta.get("section_header") or "").strip()

        raw_point_id = meta.get("point_id")
        point_id = (
            str(raw_point_id).strip()
            if raw_point_id is not None and str(raw_point_id).strip()
            else None
        )

        raw_chunk_id = meta.get("chunk_id")
        if raw_chunk_id is not None and str(raw_chunk_id).strip():
            chunk_id = str(raw_chunk_id).strip()
        elif point_id:
            chunk_id = point_id
        else:
            content_md5 = hashlib.md5(content.encode("utf-8")).hexdigest()[:8]
            chunk_idx = meta.get("chunk_index")
            if chunk_idx is not None and str(chunk_idx).strip() != "":
                chunk_id = f"{source_file}#chunk_{chunk_idx}_{content_md5}"
            else:
                chunk_id = f"{source_file}#{content_md5}"

        doc_id = (
            f"{source_file}::{section_path}::{chunk_id}"
            if section_path
            else f"{source_file}::{chunk_id}"
        )
        if doc_id in seen_doc_ids:
            continue
        seen_doc_ids.add(doc_id)

        title = f"《{source_file}》"
        tag = str(meta.get("category") or "制度条款")

        parsed_score = _safe_float(meta.get("score"))
        parsed_rerank = _safe_float(meta.get("rerank_score"))
        snippet_source = str(meta.get("matched_child_content") or content).strip()

        sources.append(
            {
                "doc_id": doc_id,
                "title": title,
                "source_file": source_file,
                "section_path": section_path,
                "chunk_id": chunk_id,
                "point_id": point_id,
                "snippet": snippet_source[:180],
                "tag": tag,
                "score": round(parsed_score, 4) if parsed_score is not None else None,
                "rerank_score": round(parsed_rerank, 4) if parsed_rerank is not None else None,
            }
        )
        if len(sources) >= limit:
            break

    return sources


async def safe_send_json(websocket: WebSocket, payload: dict) -> bool:
    """Safely transmits JSON over WebSocket, preventing RuntimeError if socket has already closed."""
    try:
        if websocket.client_state != WebSocketState.CONNECTED:
            return False
        await websocket.send_text(json.dumps(payload, ensure_ascii=False))
        return True
    except (RuntimeError, WebSocketDisconnect):
        return False
    except Exception as e:
        logger.debug(f"[ChatWS] safe_send_json failed: {e}")
        return False


async def _get_graph_state(config: Dict[str, Any]) -> Any:
    """Fetches LangGraph state snapshot without blocking the asyncio event loop."""
    if hasattr(graph, "aget_state"):
        return await graph.aget_state(config)
    return await asyncio.to_thread(graph.get_state, config)


def _has_existing_thread_checkpoint(thread_id: str) -> bool:
    """Fast checkpoint existence probe avoiding full state deserialization prior to streaming."""
    tid = str(thread_id or "").strip()
    if not tid:
        return False
    checkpointer = getattr(graph, "checkpointer", None)
    if checkpointer is None:
        return False
    if isinstance(checkpointer, MemorySaver):
        storage = getattr(checkpointer, "storage", None)
        if not isinstance(storage, dict):
            return False
        ns_map = storage.get(tid)
        return bool(ns_map and any(bool(ckpts) for ckpts in ns_map.values()))
    try:
        with session_scope(SessionLocal) as db:
            row = (
                db.query(LangGraphCheckpoint.thread_id)
                .filter(LangGraphCheckpoint.thread_id == tid)
                .first()
            )
            return row is not None
    except Exception as exc:
        logger.debug("[ChatWS] Fast checkpoint existence check skipped: %s", exc)
        return False


def _has_pending_interrupt_write(thread_id: str) -> bool:
    """Fast probe checking whether thread_id's latest checkpoint holds a pending __interrupt__ write.

    Avoids full graph state deserialization on normal non-interrupted turns.
    """
    tid = str(thread_id or "").strip()
    if not tid:
        return False
    checkpointer = getattr(graph, "checkpointer", None)
    if checkpointer is None:
        return tid in _mock_pending_interrupts
    if isinstance(checkpointer, MemorySaver):
        storage = getattr(checkpointer, "storage", None)
        writes = getattr(checkpointer, "writes", None)
        if not isinstance(storage, dict) or not isinstance(writes, dict):
            return False
        ns_map = storage.get(tid)
        if not isinstance(ns_map, dict) or not ns_map:
            return False
        for ns, ckpts in ns_map.items():
            if not isinstance(ckpts, dict) or not ckpts:
                continue
            try:
                latest_ckpt = max(ckpts.keys())
            except Exception:
                continue
            pending = writes.get((tid, ns, latest_ckpt))
            if not isinstance(pending, dict):
                continue
            for item in pending.values():
                if isinstance(item, (tuple, list)) and len(item) >= 2 and item[1] == "__interrupt__":
                    return True
        return False
    try:
        with session_scope(SessionLocal) as db:
            latest_row = (
                db.query(LangGraphCheckpoint.checkpoint_id, LangGraphCheckpoint.checkpoint_ns)
                .filter(
                    LangGraphCheckpoint.thread_id == tid,
                    LangGraphCheckpoint.checkpoint_ns == "",
                )
                .order_by(LangGraphCheckpoint.checkpoint_id.desc())
                .first()
            )
            if latest_row is None:
                return False
            latest_ckpt_id, latest_ns = latest_row[0], latest_row[1]
            interrupt_row = (
                db.query(LangGraphCheckpointWrite.channel)
                .filter(
                    LangGraphCheckpointWrite.thread_id == tid,
                    LangGraphCheckpointWrite.checkpoint_ns == latest_ns,
                    LangGraphCheckpointWrite.checkpoint_id == latest_ckpt_id,
                    LangGraphCheckpointWrite.channel == "__interrupt__",
                )
                .first()
            )
            return interrupt_row is not None
    except Exception as exc:
        logger.debug("[ChatWS] Fast pending interrupt write check skipped: %s", exc)
        return False


def _extract_draft_ids_from_payload(payload: Any) -> List[str]:
    if not isinstance(payload, dict):
        return []
    raw_drafts = payload.get("drafts")
    if not isinstance(raw_drafts, list):
        return []
    ids: List[str] = []
    for idx, item in enumerate(raw_drafts, 1):
        if isinstance(item, dict):
            did = str(item.get("draft_id") or f"draft_{idx}").strip()
            if did:
                ids.append(did)
    return ids


def _extract_draft_ids_from_snapshot(state_snapshot: Any, thread_id: str = "") -> List[str]:
    if state_snapshot is not None:
        tasks = getattr(state_snapshot, "tasks", None) or []
        for task_item in tasks:
            interrupts = getattr(task_item, "interrupts", None) or []
            for intr in interrupts:
                ids = _extract_draft_ids_from_payload(getattr(intr, "value", None))
                if ids:
                    return ids
        vals = getattr(state_snapshot, "values", None)
        if isinstance(vals, dict):
            raw_meta_dict = vals.get("metadata")
            meta_dict: Dict[str, Any] = raw_meta_dict if isinstance(raw_meta_dict, dict) else {}
            for candidate in (vals.get("ticket_drafts"), meta_dict.get("ticket_drafts")):
                if isinstance(candidate, list):
                    ids = _extract_draft_ids_from_payload({"drafts": candidate})
                    if ids:
                        return ids
    if thread_id and thread_id in _mock_pending_interrupts:
        cached = _mock_pending_interrupts[thread_id].get("draft_ids")
        if isinstance(cached, list):
            return [str(x) for x in cached if str(x).strip()]
    return []


async def _expire_stale_interrupt_if_needed(
    *,
    thread_id: str,
    current_session_id: str,
    current_request_id: str,
    config: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Expires a stale unconfirmed interrupt before executing a new non-resume turn."""
    has_pending = await asyncio.to_thread(_has_pending_interrupt_write, thread_id)
    if not has_pending:
        return None

    state_snapshot = await _get_graph_state(config)
    next_nodes = getattr(state_snapshot, "next", None) if state_snapshot else None
    if next_nodes not in (("ticket_confirm",), ("approval",)):
        _mock_pending_interrupts.pop(thread_id, None)
        return None

    raw_vals = getattr(state_snapshot, "values", None)
    snap_vals: Dict[str, Any] = raw_vals if isinstance(raw_vals, dict) else {}
    raw_meta = snap_vals.get("metadata")
    snap_meta: Dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    expired_session_id = (
        str(snap_vals.get("session_id") or snap_meta.get("session_id") or current_session_id).strip()
        or current_session_id
    )
    expired_request_id = str(snap_meta.get("request_id") or "").strip() or None
    if not expired_request_id and thread_id in _mock_pending_interrupts:
        expired_request_id = str(_mock_pending_interrupts[thread_id].get("request_id") or "").strip() or None

    is_ticket_confirm = next_nodes == ("ticket_confirm",)
    draft_ids = _extract_draft_ids_from_snapshot(state_snapshot, thread_id=thread_id) if is_ticket_confirm else []

    await cleanup_aborted_thread_checkpoint(
        thread_id,
        graph_obj=graph,
        extra_metadata={"ticket_confirm_expired": True} if is_ticket_confirm else None,
    )
    _mock_pending_interrupts.pop(thread_id, None)

    if not is_ticket_confirm:
        return None

    return {
        "type": "ticket_draft_expired",
        "thread_id": thread_id,
        "session_id": current_session_id,
        "request_id": current_request_id,
        "expired_thread_id": thread_id,
        "expired_session_id": expired_session_id,
        "expired_request_id": expired_request_id,
        "draft_ids": draft_ids,
        "reason": "superseded_by_new_turn",
        "message": "先前的工单确认草稿已过期失效。",
    }


def _check_ws_session_db_owner(*, thread_id: str, session_id: str, username: str) -> bool:
    """Checks DB ChatSession ownership for WS abort; returns True if owned or unassociated."""
    try:
        candidates = [c for c in (session_id, thread_id) if c]
        if not candidates:
            return True
        with session_scope(SessionLocal) as db:
            rows = (
                db.query(ChatSession.user_id)
                .filter(
                    ChatSession.session_id.in_(candidates),
                    ChatSession.is_deleted == False,  # noqa: E712
                )
                .all()
            )
            for (owner_uid,) in rows:
                uid = str(owner_uid or "").strip()
                if uid and uid != "u_ws_default" and uid != username:
                    return False
    except Exception as exc:
        logger.debug("[ChatWS] DB abort ownership lookup skipped: %s", exc)
    return True


async def _check_ws_abort_ownership(*, thread_id: str, session_id: str, username: str) -> bool:
    """Verifies non-admin WS abort ownership against DB ChatSession and LangGraph checkpoint."""
    db_ok = await asyncio.to_thread(
        _check_ws_session_db_owner,
        thread_id=thread_id,
        session_id=session_id,
        username=username,
    )
    if not db_ok:
        return False
    try:
        has_ckpt = await asyncio.to_thread(_has_existing_thread_checkpoint, thread_id)
        if has_ckpt or (
            getattr(graph, "checkpointer", None) is None and thread_id in _mock_pending_interrupts
        ):
            snap = await _get_graph_state({"configurable": {"thread_id": thread_id}})
            vals = snap.values if (snap and isinstance(getattr(snap, "values", None), dict)) else {}
            snap_uid = str(vals.get("user_id") or "").strip()
            if snap_uid and snap_uid != "u_ws_default" and snap_uid != username:
                return False
    except Exception as exc:
        logger.debug("[ChatWS] Checkpoint abort ownership check skipped: %s", exc)
    return True


async def _flush_streaming_buffers(
    *,
    websocket: WebSocket,
    tag_filter: StreamingAnswerTagFilter,
    sanitizer: StreamingSanitizer,
    thread_id: str,
    session_id: str,
    stream_start_time: float,
    first_token_time: Optional[float],
    ttft_recorded: bool,
    request_id: Optional[str] = None,
) -> Tuple[bool, Optional[float], bool]:
    """Flushes pending tag-filter and PII-sanitizer buffers immediately as WS token frames."""
    remaining_filtered = tag_filter.flush()
    if remaining_filtered:
        if first_token_time is None:
            first_token_time = time.time()
        if not ttft_recorded:
            record_ttft(max(0.0, first_token_time - stream_start_time))
            ttft_recorded = True
        extra_token = sanitizer.process_chunk(remaining_filtered)
        if extra_token:
            payload1: Dict[str, Any] = {
                "type": "token",
                "content": extra_token,
                "thread_id": thread_id,
                "session_id": session_id,
            }
            if request_id:
                payload1["request_id"] = request_id
            if not await safe_send_json(websocket, payload1):
                return False, first_token_time, ttft_recorded

    flush_token = sanitizer.flush()
    if flush_token:
        if first_token_time is None:
            first_token_time = time.time()
        if not ttft_recorded:
            record_ttft(max(0.0, first_token_time - stream_start_time))
            ttft_recorded = True
        payload2: Dict[str, Any] = {
            "type": "token",
            "content": flush_token,
            "thread_id": thread_id,
            "session_id": session_id,
        }
        if request_id:
            payload2["request_id"] = request_id
        if not await safe_send_json(websocket, payload2):
            return False, first_token_time, ttft_recorded

    return True, first_token_time, ttft_recorded


async def process_ws_chat_stream(
    websocket: WebSocket,
    client_id: str,
    data: dict,
    authenticated_user: Optional[UserPayload] = None,
):
    """Processes chat request over WebSocket and streams events in real-time."""
    user_message = data.get("message", "").strip()
    is_resume_request = data.get("type") == "resume" or data.get("resume") is not None
    thread_id = data.get("thread_id", f"ws_thread_{client_id}")
    user_id = authenticated_user.username if authenticated_user else data.get("user_id", "u_ws_default")
    session_id = data.get("session_id", f"s_ws_{client_id}")
    manager.bind_connection(client_id, user_id=user_id, thread_id=thread_id)
    trace_id = str(data.get("trace_id") or "").strip() or uuid.uuid4().hex
    request_id = str(data.get("request_id") or "").strip() or f"req_{trace_id[:12]}"
    set_trace_context(trace_id=trace_id)

    metadata = strip_internal_ws_metadata(data.get("metadata") or {})
    metadata["thread_id"] = thread_id
    metadata["session_id"] = session_id
    metadata["trace_id"] = trace_id
    metadata["request_id"] = request_id
    if authenticated_user is not None:
        metadata["user_role"] = authenticated_user.role.value
        metadata["department"] = authenticated_user.department
        metadata["display_name"] = authenticated_user.display_name

    try:
        # 0. Input Security & Guardrail Check (OWASP LLM01 Prompt Injection / Jailbreak)
        if not is_resume_request:
            guard_result = validate_input(user_message)
            if not guard_result.is_valid:
                await safe_send_json(
                    websocket,
                    {
                        "type": "error",
                        "status": 400,
                        "thread_id": thread_id,
                        "session_id": session_id,
                        "request_id": request_id,
                        "message": f"400 Bad Request: Policy Violation - {guard_result.reason} ({guard_result.category})",
                        "category": guard_result.category,
                    },
                )
                return

        config = build_trace_run_config(
            thread_id=thread_id,
            trace_id=trace_id,
            session_id=session_id,
            user_id=user_id,
            user_query=user_message,
            metadata={"request_id": request_id},
        )
        trace_handler: Optional[EnterpriseTraceCallbackHandler] = next(
            (cb for cb in (config.get("callbacks") or []) if isinstance(cb, EnterpriseTraceCallbackHandler)),
            None,
        )
        graph_input: Any
        full_conversation_messages: List[BaseMessage] = []
        user_db_id: Optional[int] = None
        if is_resume_request:
            if authenticated_user is not None and authenticated_user.role.value != "admin":
                snap_check = await _get_graph_state(config)
                snap_vals = snap_check.values if (snap_check and getattr(snap_check, "values", None)) else {}
                snap_uid = str(snap_vals.get("user_id") or "").strip()
                if snap_uid and snap_uid != "u_ws_default" and snap_uid != authenticated_user.username:
                    await safe_send_json(
                        websocket,
                        {
                            "type": "error",
                            "status": 403,
                            "thread_id": thread_id,
                            "session_id": session_id,
                            "request_id": request_id,
                            "message": "无权操作或确认其他用户的会话线程",
                        },
                    )
                    return
            resume_payload = data.get("resume")
            if resume_payload is None:
                resume_payload = {"action": str(data.get("action") or "approve")}
            graph_input = Command(resume=resume_payload)
        else:
            # Optional WS-only edit/rewind path: runs after validate_input so invalid prompts never truncate history
            edit_from_message_id = data.get("edit_from_message_id")
            if edit_from_message_id is not None and str(edit_from_message_id).strip() != "":
                try:
                    await rewind_chat_session(
                        None,
                        session_id=session_id,
                        message_id=edit_from_message_id,
                        current_user=authenticated_user,
                        thread_id=thread_id,
                        new_content=user_message,
                        graph_obj=graph,
                        skip_request_id=request_id,
                        session_factory=SessionLocal,
                    )
                    _mock_pending_interrupts.pop(thread_id, None)
                except PermissionDeniedError as perm_err:
                    await safe_send_json(
                        websocket,
                        {
                            "type": "error",
                            "status": 403,
                            "thread_id": thread_id,
                            "session_id": session_id,
                            "request_id": request_id,
                            "message": str(perm_err),
                        },
                    )
                    return
                except HTTPException as http_err:
                    await safe_send_json(
                        websocket,
                        {
                            "type": "error",
                            "status": http_err.status_code,
                            "thread_id": thread_id,
                            "session_id": session_id,
                            "request_id": request_id,
                            "message": str(http_err.detail),
                        },
                    )
                    return

            # 1. Database Persistence: Ensure session & enforce ownership before emitting start
            try:
                full_conversation_messages, user_db_id = await asyncio.to_thread(
                    _ensure_session_and_record_user_message_with_id,
                    session_id=session_id,
                    user_id=user_id,
                    user_message=user_message,
                    enforce_owner=authenticated_user is not None,
                )
            except PermissionError as perm_err:
                await safe_send_json(
                    websocket,
                    {
                        "type": "error",
                        "status": 403,
                        "thread_id": thread_id,
                        "session_id": session_id,
                        "request_id": request_id,
                        "message": str(perm_err),
                    },
                )
                return

        # Initialize streaming tag filter, PII sanitizer & timing telemetry
        tag_filter = StreamingAnswerTagFilter()
        sanitizer = StreamingSanitizer()
        stream_start_time = time.time()
        first_token_time: Optional[float] = None
        ttft_recorded = False
        streamed_thought_chunks: List[str] = []
        thought_steps_history: List[str] = []
        entered_nodes: set[str] = set()

        # Send Initial Handshake Response immediately after validation + ownership check
        start_payload: Dict[str, Any] = {
            "type": "start",
            "thread_id": thread_id,
            "session_id": session_id,
            "request_id": request_id,
            "status": "PROCESSING",
        }
        if user_db_id is not None:
            start_payload["user_message_id"] = f"db_msg_{user_db_id}"
        await safe_send_json(websocket, start_payload)

        try:
            if not is_resume_request:
                expired_notice = await _expire_stale_interrupt_if_needed(
                    thread_id=thread_id,
                    current_session_id=session_id,
                    current_request_id=request_id,
                    config=config,
                )
                if expired_notice is not None:
                    await safe_send_json(websocket, expired_notice)

                has_persisted_messages = False
                if len(full_conversation_messages) > 1:
                    has_persisted_messages = await asyncio.to_thread(
                        _has_existing_thread_checkpoint,
                        thread_id,
                    )

                turn_messages = (
                    [HumanMessage(content=user_message)]
                    if has_persisted_messages
                    else full_conversation_messages
                )
                graph_input = {
                    "messages": turn_messages,
                    "user_id": user_id,
                    "session_id": session_id,
                    "current_step": "init",
                    "intent": "",
                    "secondary_intent": "",
                    "context": [],
                    "ticket_drafts": [],
                    "metadata": metadata,
                }

            async for event in graph.astream_events(graph_input, config=config, version="v2"):
                kind = event.get("event")
                name = event.get("name", "")

                # 1. Node Execution Transition Events
                if kind == "on_chain_start" and name in ["router", "retrieve", "agent", "tool", "approval", "ticket_confirm", "generate"]:
                    entered_nodes.add(name)
                    step_mapping = {
                        "router": "理解问题",
                        "retrieve": "查阅制度",
                        "agent": "拆解任务",
                        "tool": "查询数据",
                        "approval": "准备审批",
                        "ticket_confirm": "整理工单",
                        "generate": "组织回复",
                    }
                    title = step_mapping.get(name, "处理中")
                    if title not in thought_steps_history:
                        thought_steps_history.append(title)
                    if not await safe_send_json(
                        websocket,
                        {
                            "type": "node_start",
                            "node": name,
                            "title": title,
                            "thread_id": thread_id,
                            "session_id": session_id,
                            "request_id": request_id,
                        },
                    ):
                        break

                # 1.1 Retrieval and Rerank Completion Trace
                elif kind == "on_chain_end" and name == "retrieve":
                    output = event.get("data", {}).get("output", {})
                    context = output.get("context", []) if isinstance(output, dict) else []
                    effective_min_score = resolve_effective_min_score(get_runtime_config())
                    output_meta = strip_internal_ws_metadata(output.get("metadata")) if isinstance(output, dict) else {}
                    if context and not _is_low_confidence_context(context, min_score=effective_min_score):
                        if isinstance(output_meta, dict) and output_meta.get("retrieval_retried"):
                            retry_title = "补充查阅"
                            if retry_title not in thought_steps_history:
                                thought_steps_history.append(retry_title)
                                await safe_send_json(
                                    websocket,
                                    {
                                        "type": "thought_step",
                                        "step": "rerank_retry",
                                        "title": retry_title,
                                        "thread_id": thread_id,
                                        "session_id": session_id,
                                        "request_id": request_id,
                                    },
                                )
                        top_doc = context[0] if isinstance(context[0], dict) else {}
                        raw_meta = top_doc.get("metadata")
                        meta: Dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
                        doc_name = (
                            meta.get("source_file")
                            or meta.get("filename")
                            or meta.get("source")
                            or meta.get("title")
                            or "企业制度"
                        )
                        doc_name = str(doc_name).replace("\\", "/").split("/")[-1].strip() or "企业制度"
                        rerank_step_title = f"参考《{doc_name}》"
                        if rerank_step_title not in thought_steps_history:
                            thought_steps_history.append(rerank_step_title)
                        await safe_send_json(
                            websocket,
                            {
                                "type": "thought_step",
                                "step": "rerank",
                                "title": rerank_step_title,
                                "thread_id": thread_id,
                                "session_id": session_id,
                                "request_id": request_id,
                            },
                        )
                        # Push confirmed traceable knowledge sources to frontend
                        sources_list = build_traceable_sources(context, limit=5)
                        if sources_list:
                            await safe_send_json(
                                websocket,
                                {
                                    "type": "sources",
                                    "sources": sources_list,
                                    "thread_id": thread_id,
                                    "session_id": session_id,
                                    "request_id": request_id,
                                },
                            )

                elif kind == "on_chain_end" and name == "generate":
                    flush_ok, first_token_time, ttft_recorded = await _flush_streaming_buffers(
                        websocket=websocket,
                        tag_filter=tag_filter,
                        sanitizer=sanitizer,
                        thread_id=thread_id,
                        session_id=session_id,
                        stream_start_time=stream_start_time,
                        first_token_time=first_token_time,
                        ttft_recorded=ttft_recorded,
                        request_id=request_id,
                    )
                    if not flush_ok:
                        break

                # 2. LLM Streaming Tokens
                elif kind == "on_chat_model_stream":
                    # Isolate internal router, query-rewriter, slot-extractor, and judge LLM calls so
                    # internal JSON never leaks into WS stream or skews TTFT metrics.
                    event_meta = event.get("metadata") or {}
                    event_tags = event.get("tags") or []
                    if (
                        event_meta.get("langgraph_node") in ("router", "retrieve", "tool", "approval")
                        or event_meta.get("langgraph_node") in ("agent", "ticket_confirm")
                        or "internal_router" in event_tags
                        or "internal_rewriter" in event_tags
                        or "internal_slot_extractor" in event_tags
                        or "internal_ticket_draft" in event_tags
                        or "internal_hyde" in event_tags
                        or "internal_agent" in event_tags
                        or "internal_summarizer" in event_tags
                        or "internal_faithfulness_judge" in event_tags
                    ):
                        continue
                    # Deduplicate nested ChatOpenAI / EnterpriseChatOpenAI / NativeOllamaChatModel stream events when wrapped in ResilientChatModel
                    if event.get("name") in ["ChatOpenAI", "EnterpriseChatOpenAI", "NativeOllamaChatModel"]:
                        continue
                    chunk = event.get("data", {}).get("chunk")

                    # Transmit reasoning/thought token if generated by thinking models (Ollama/DeepSeek)
                    if chunk and hasattr(chunk, "additional_kwargs"):
                        reasoning_token = chunk.additional_kwargs.get("reasoning_content") or chunk.additional_kwargs.get("reasoning")
                        if reasoning_token:
                            streamed_thought_chunks.append(reasoning_token)
                            await safe_send_json(
                                websocket,
                                {
                                    "type": "thought",
                                    "content": reasoning_token,
                                    "thread_id": thread_id,
                                    "session_id": session_id,
                                    "request_id": request_id,
                                },
                            )

                    if chunk and hasattr(chunk, "content") and chunk.content:
                        filtered_chunk = tag_filter.feed(chunk.content)
                        if not filtered_chunk:
                            continue
                        if first_token_time is None:
                            first_token_time = time.time()
                        if not ttft_recorded:
                            record_ttft(max(0.0, first_token_time - stream_start_time))
                            ttft_recorded = True
                        safe_token = sanitizer.process_chunk(filtered_chunk)
                        if safe_token:
                            if not await safe_send_json(
                                websocket,
                                {
                                    "type": "token",
                                    "content": safe_token,
                                    "thread_id": thread_id,
                                    "session_id": session_id,
                                    "request_id": request_id,
                                },
                            ):
                                break

                # 3. Tool Execution Logs
                elif kind == "on_tool_start":
                    tool_name = event.get("name")
                    tool_input = event.get("data", {}).get("input")
                    await safe_send_json(
                        websocket,
                        {
                            "type": "tool_log",
                            "status": "started",
                            "tool": tool_name,
                            "input": tool_input,
                            "thread_id": thread_id,
                            "session_id": session_id,
                            "request_id": request_id,
                        },
                    )

                elif kind == "on_tool_end":
                    tool_name = event.get("name")
                    tool_output = event.get("data", {}).get("output")
                    await safe_send_json(
                        websocket,
                        {
                            "type": "tool_log",
                            "status": "completed",
                            "tool": tool_name,
                            "output": sanitize_text(str(tool_output)),
                            "thread_id": thread_id,
                            "session_id": session_id,
                            "request_id": request_id,
                        },
                    )

            # Idempotent post-loop flush for any remaining tokens from tag filter & sanitizer buffer
            _, first_token_time, ttft_recorded = await _flush_streaming_buffers(
                websocket=websocket,
                tag_filter=tag_filter,
                sanitizer=sanitizer,
                thread_id=thread_id,
                session_id=session_id,
                stream_start_time=stream_start_time,
                first_token_time=first_token_time,
                ttft_recorded=ttft_recorded,
                request_id=request_id,
            )

        except GraphInterrupt:
            # LangGraph Interrupt Caught (e.g. High-value Purchase Approval required)
            pass
        except asyncio.CancelledError:
            if trace_handler is not None:
                trace_handler.finalize(prompt=user_message, status="CANCELLED")
            await cleanup_aborted_thread_checkpoint(thread_id, graph_obj=graph)
            _mock_pending_interrupts.pop(thread_id, None)
            await safe_send_json(
                websocket,
                {
                    "type": "cancelled",
                    "thread_id": thread_id,
                    "session_id": session_id,
                    "request_id": request_id,
                    "message": "Chat generation cancelled by user",
                },
            )
            return
        except Exception as e:
            if trace_handler is not None:
                trace_handler.finalize(prompt=user_message, status="ERROR", error=str(e))
            await safe_send_json(
                websocket,
                {
                    "type": "error",
                    "thread_id": thread_id,
                    "session_id": session_id,
                    "request_id": request_id,
                    "message": str(e),
                },
            )
            return

        # Check Graph State Post-Stream for Interrupt or Final Result (with current-turn execution guard)
        state_snapshot = await _get_graph_state(config)
        snap_vals = (
            state_snapshot.values
            if (state_snapshot and isinstance(getattr(state_snapshot, "values", None), dict))
            else {}
        )
        raw_snap_meta = snap_vals.get("metadata")
        snap_meta: Dict[str, Any] = raw_snap_meta if isinstance(raw_snap_meta, dict) else {}
        snap_trace = str(snap_meta.get("trace_id") or "").strip()
        snap_req = str(snap_meta.get("request_id") or "").strip()
        turn_meta_matches = (not snap_trace or snap_trace == trace_id) and (not snap_req or snap_req == request_id)
        snap_messages = snap_vals.get("messages") or []
        has_generated_ai_reply = "generate" in entered_nodes and bool(snap_messages) and isinstance(snap_messages[-1], AIMessage)

        handled_interrupt = False
        if state_snapshot and state_snapshot.next == ("approval",):
            if ("approval" in entered_nodes) and turn_meta_matches:
                # State paused at approval_node interrupt() in current turn
                interrupt_val = {}
                if state_snapshot.tasks and state_snapshot.tasks[0].interrupts:
                    interrupt_val = state_snapshot.tasks[0].interrupts[0].value

                if getattr(graph, "checkpointer", None) is None:
                    _mock_pending_interrupts[thread_id] = {
                        "next": ("approval",),
                        "session_id": session_id,
                        "request_id": request_id,
                    }

                if trace_handler is not None:
                    trace_handler.finalize(prompt=user_message, intent="approval", status="OK")

                await safe_send_json(
                    websocket,
                    {
                        "type": "interrupt",
                        "thread_id": thread_id,
                        "session_id": session_id,
                        "request_id": request_id,
                        "approval_data": interrupt_val,
                    },
                )
                handled_interrupt = True
            else:
                await cleanup_aborted_thread_checkpoint(thread_id, graph_obj=graph)
                _mock_pending_interrupts.pop(thread_id, None)
                if not has_generated_ai_reply:
                    handled_interrupt = True
        elif state_snapshot and state_snapshot.next == ("ticket_confirm",):
            if ("ticket_confirm" in entered_nodes) and turn_meta_matches:
                ticket_interrupt_val: Any = {}
                if state_snapshot.tasks and state_snapshot.tasks[0].interrupts:
                    ticket_interrupt_val = state_snapshot.tasks[0].interrupts[0].value
                if isinstance(ticket_interrupt_val, dict):
                    confirm_payload = dict(ticket_interrupt_val)
                else:
                    raw_drafts = list(snap_vals.get("ticket_drafts") or [])
                    confirm_payload = build_ticket_draft_confirm_payload(
                        drafts=raw_drafts,
                        thread_id=thread_id,
                        session_id=session_id,
                    )
                confirm_payload["type"] = "ticket_draft_confirm"
                confirm_payload["thread_id"] = thread_id
                confirm_payload["session_id"] = session_id
                confirm_payload["request_id"] = request_id

                if getattr(graph, "checkpointer", None) is None:
                    _mock_pending_interrupts[thread_id] = {
                        "next": ("ticket_confirm",),
                        "draft_ids": _extract_draft_ids_from_payload(confirm_payload),
                        "session_id": session_id,
                        "request_id": request_id,
                    }

                if trace_handler is not None:
                    trace_handler.finalize(prompt=user_message or "ticket_draft_confirm", intent="tool", status="OK")

                await safe_send_json(websocket, confirm_payload)
                handled_interrupt = True
            else:
                draft_ids = _extract_draft_ids_from_snapshot(state_snapshot, thread_id=thread_id)
                expired_session_id = (
                    str(snap_vals.get("session_id") or snap_meta.get("session_id") or session_id).strip()
                    or session_id
                )
                expired_request_id = snap_req or None
                await cleanup_aborted_thread_checkpoint(
                    thread_id,
                    graph_obj=graph,
                    extra_metadata={"ticket_confirm_expired": True},
                )
                _mock_pending_interrupts.pop(thread_id, None)
                await safe_send_json(
                    websocket,
                    {
                        "type": "ticket_draft_expired",
                        "thread_id": thread_id,
                        "session_id": session_id,
                        "request_id": request_id,
                        "expired_thread_id": thread_id,
                        "expired_session_id": expired_session_id,
                        "expired_request_id": expired_request_id,
                        "draft_ids": draft_ids,
                        "reason": "stale_interrupt_cleared",
                        "message": "先前的工单确认草稿已过期失效。",
                    },
                )
                if not has_generated_ai_reply:
                    handled_interrupt = True

        if not handled_interrupt:
            # State completed
            if getattr(graph, "checkpointer", None) is None:
                _mock_pending_interrupts.pop(thread_id, None)
            final_values = state_snapshot.values if state_snapshot else {}
            messages = final_values.get("messages", [])
            last_text = messages[-1].content if messages else ""
            sanitized_answer = strip_internal_answer_tags(sanitize_text(last_text))

            # Extract traceable sources from context only when confidence gate passes
            context_docs = final_values.get("context", [])
            sources_str = None
            traceable_sources: List[Dict[str, Any]] = []
            effective_min_score = resolve_effective_min_score(get_runtime_config())
            if context_docs and not _is_low_confidence_context(context_docs, min_score=effective_min_score):
                traceable_sources = build_traceable_sources(context_docs, limit=5)
                if traceable_sources:
                    sources_str = json.dumps(traceable_sources, ensure_ascii=False)

            # Calculate actual thinking duration & assemble thought trace for persistence
            elapsed_sec = round(first_token_time - stream_start_time, 1) if first_token_time else round(time.time() - stream_start_time, 1)
            if not ttft_recorded:
                record_ttft(max(0.0, (first_token_time or time.time()) - stream_start_time))
                ttft_recorded = True
            persisted_thought = "".join(streamed_thought_chunks).strip() if streamed_thought_chunks else None
            persisted_steps = json.dumps(thought_steps_history, ensure_ascii=False) if thought_steps_history else None

            # Persist assistant answer to database off the async event loop
            saved_db_id = await asyncio.to_thread(
                _record_assistant_message,
                session_id=session_id,
                assistant_message=sanitized_answer,
                sources=sources_str,
                thought=persisted_thought,
                duration_seconds=elapsed_sec,
                thought_steps=persisted_steps,
            )
            ws_message_id = f"db_msg_{saved_db_id}" if saved_db_id is not None else None
            final_intent = str(final_values.get("intent") or "")

            if trace_handler is not None:
                trace_handler.finalize(
                    final_answer=sanitized_answer,
                    contexts=context_docs if isinstance(context_docs, list) else [],
                    sources=traceable_sources,
                    prompt=user_message,
                    intent=final_intent,
                    message_id=ws_message_id,
                )
            update_turn_trace_message_id(trace_id, ws_message_id)

            raw_final_meta = final_values.get("metadata") if isinstance(final_values, dict) else {}
            final_meta: Dict[str, Any] = raw_final_meta if isinstance(raw_final_meta, dict) else {}
            public_final_meta = strip_internal_ws_metadata(final_meta)
            answer_kind = public_final_meta.get("answer_kind")
            complete_payload: Dict[str, Any] = {
                "type": "complete",
                "thread_id": thread_id,
                "session_id": session_id,
                "request_id": request_id,
                "final_answer": sanitized_answer,
                "current_step": final_values.get("current_step", "completed"),
                "message_id": ws_message_id,
            }
            if answer_kind:
                complete_payload["answer_kind"] = answer_kind
            await safe_send_json(websocket, complete_payload)

            confirm_res = final_meta.get("ticket_confirm_result")
            created_list: List[Dict[str, Any]] = []
            if (
                is_resume_request
                and isinstance(confirm_res, dict)
                and confirm_res.get("status") == "SUCCESS"
                and isinstance(confirm_res.get("tickets"), list)
                and confirm_res["tickets"]
            ):
                created_list = list(confirm_res["tickets"])
            elif not is_resume_request:
                created_list = _extract_direct_write_tickets(final_values, final_meta)

            if created_list:
                notified = await notify_ticket_created_realtime(
                    thread_id=thread_id,
                    session_id=session_id,
                    tickets=created_list,
                    message=sanitized_answer,
                    user_id=user_id,
                    request_id=request_id,
                )
                if not notified:
                    clean_ticket_msg = strip_tool_receipt_noise(sanitized_answer, include_sla_priority=True)
                    await safe_send_json(
                        websocket,
                        {
                            "type": "ticket_created",
                            "thread_id": thread_id,
                            "session_id": session_id,
                            "request_id": request_id,
                            "count": len(created_list),
                            "tickets": created_list,
                            "message": clean_ticket_msg or "已为您提交工单申请，您可以在「工单中心」随时查看进展。",
                        },
                    )
                try:
                    await dispatch_webhook_async(
                        event_type="ticket.created",
                        data={
                            "thread_id": thread_id,
                            "session_id": session_id,
                            "count": len(created_list),
                            "tickets": created_list,
                            "applicant_username": user_id,
                        },
                        notify_wecom=True,
                    )
                except Exception:
                    pass

            # Post-stream async reference-free faithfulness evaluation (zero TTFT impact)
            ctx_texts = [
                str(doc.get("content") or "")
                for doc in (context_docs if isinstance(context_docs, list) else [])
                if isinstance(doc, dict) and str(doc.get("content") or "").strip()
            ]
            schedule_post_stream_faithfulness(
                trace_id=trace_id,
                session_id=session_id,
                question=user_message,
                answer=sanitized_answer,
                contexts=ctx_texts,
                intent=final_intent,
            )
    finally:
        clear_trace_context()


def _resolve_ws_authenticated_user(websocket: WebSocket, token: Optional[str]) -> Optional[UserPayload]:
    """Resolves optional JWT user from query param (?token=) or Authorization header."""
    raw_token = token
    if not raw_token:
        auth_header = websocket.headers.get("authorization")
        if auth_header:
            parts = auth_header.split()
            if len(parts) == 2 and parts[0].lower() == "bearer":
                raw_token = parts[1]
            else:
                raise AuthenticationError("Invalid Authorization header format")

    if not raw_token:
        return None
    return resolve_user_from_token(raw_token)


@router.websocket("/ws/chat/{client_id}")
async def websocket_chat_endpoint(
    websocket: WebSocket,
    client_id: str,
    token: Optional[str] = Query(None),
):
    """WebSocket endpoint for duplex streaming chat."""
    authenticated_user: Optional[UserPayload] = None
    try:
        authenticated_user = _resolve_ws_authenticated_user(websocket, token)
    except AuthenticationError as auth_err:
        await websocket.accept()
        await safe_send_json(
            websocket,
            {
                "type": "error",
                "status": 401,
                "message": f"身份凭证无效或已过期，请重新登录 ({auth_err.message})",
            },
        )
        await websocket.close(code=4401)
        return

    await manager.connect(client_id, websocket)
    if authenticated_user is not None:
        manager.bind_connection(client_id, user_id=authenticated_user.username)
    active_stream_task: Optional[asyncio.Task[Any]] = None
    active_stream_thread_id: str = ""
    active_stream_request_id: str = ""
    try:
        while True:
            raw_data = await websocket.receive_text()
            try:
                data = json.loads(raw_data)
            except json.JSONDecodeError:
                await safe_send_json(websocket, {"type": "error", "message": "Invalid JSON format"})
                continue

            # 1. Heartbeat ping: instant pong response without invoking LLM
            msg_type = str(data.get("type") or "").strip().lower()
            if msg_type == "ping":
                if data.get("thread_id"):
                    manager.bind_connection(client_id, thread_id=str(data.get("thread_id")))
                await safe_send_json(websocket, {"type": "pong", "timestamp": data.get("timestamp")})
                continue

            # 1.5 Native WebSocket abort / cancel frame (processed BEFORE empty-message drop)
            if msg_type in ("abort", "cancel"):
                abort_tid = str(data.get("thread_id") or active_stream_thread_id or f"ws_thread_{client_id}").strip()
                abort_sid = str(data.get("session_id") or abort_tid).strip()
                abort_req_id = str(data.get("request_id") or "").strip()

                if authenticated_user is not None and authenticated_user.role.value != "admin":
                    is_owner = await _check_ws_abort_ownership(
                        thread_id=abort_tid,
                        session_id=abort_sid,
                        username=authenticated_user.username,
                    )
                    if not is_owner:
                        err_payload: Dict[str, Any] = {
                            "type": "error",
                            "status": 403,
                            "thread_id": abort_tid,
                            "session_id": abort_sid,
                            "message": "无权中止其他用户的会话线程",
                        }
                        if abort_req_id:
                            err_payload["request_id"] = abort_req_id
                        await safe_send_json(websocket, err_payload)
                        continue

                local_task_handled = False
                matched_local_task = False
                if active_stream_task and not active_stream_task.done():
                    same_thread = (not active_stream_thread_id) or (active_stream_thread_id == abort_tid)
                    same_req = (
                        (not abort_req_id)
                        or (not active_stream_request_id)
                        or (active_stream_request_id == abort_req_id)
                    )
                    if same_thread and same_req:
                        matched_local_task = True
                        active_stream_task.cancel()
                        try:
                            await asyncio.wait_for(asyncio.shield(active_stream_task), timeout=0.25)
                        except (asyncio.CancelledError, asyncio.TimeoutError):
                            pass
                        local_task_handled = active_stream_task.done()

                await task_manager.aabort_task(
                    abort_tid,
                    request_id=abort_req_id or None,
                    timeout=0.25,
                )
                if matched_local_task and not local_task_handled:
                    local_task_handled = active_stream_task.done() if active_stream_task else False

                if not local_task_handled:
                    active_reg_req = task_manager.get_request_id(abort_tid)
                    if not (abort_req_id and active_reg_req and active_reg_req != abort_req_id):
                        await cleanup_aborted_thread_checkpoint(
                            abort_tid,
                            graph_obj=graph,
                            expected_request_id=abort_req_id or None,
                        )
                        _mock_pending_interrupts.pop(abort_tid, None)
                        cancelled_payload: Dict[str, Any] = {
                            "type": "cancelled",
                            "thread_id": abort_tid,
                            "session_id": abort_sid,
                            "message": "Chat generation cancelled by user",
                        }
                        effective_req_id = abort_req_id or (
                            active_stream_request_id if active_stream_thread_id == abort_tid else ""
                        )
                        if effective_req_id:
                            cancelled_payload["request_id"] = effective_req_id
                        await safe_send_json(websocket, cancelled_payload)
                continue

            # 2. Ignore empty message payloads unless explicit HITL resume frame
            user_msg = str(data.get("message") or "").strip()
            is_resume = msg_type == "resume" or data.get("resume") is not None
            if not user_msg and not is_resume:
                continue

            thread_id = str(data.get("thread_id") or f"ws_thread_{client_id}")
            turn_trace_id = str(data.get("trace_id") or "").strip() or uuid.uuid4().hex
            turn_request_id = str(data.get("request_id") or "").strip() or f"req_{turn_trace_id[:12]}"
            stream_data = {**data, "trace_id": turn_trace_id, "request_id": turn_request_id}
            manager.bind_connection(client_id, thread_id=thread_id)

            # 3. If previous generation task is still running, safely cancel it before starting new one
            if active_stream_task and not active_stream_task.done():
                active_stream_task.cancel()
                try:
                    await asyncio.wait_for(asyncio.shield(active_stream_task), timeout=0.2)
                except (asyncio.CancelledError, asyncio.TimeoutError):
                    pass

            # 4. Spawn independent worker task so main receive loop stays active
            new_stream_task = asyncio.create_task(
                process_ws_chat_stream(websocket, client_id, stream_data, authenticated_user=authenticated_user)
            )
            active_stream_task = new_stream_task
            active_stream_thread_id = thread_id
            active_stream_request_id = turn_request_id
            if thread_id:
                task_manager.register_task(thread_id, new_stream_task, request_id=turn_request_id)

            # Cleanup task upon completion with identity verification
            def _cleanup_callback(
                fut: asyncio.Future,
                t_id: str = thread_id,
                expected_task: asyncio.Task[Any] = new_stream_task,
            ) -> None:
                if t_id:
                    task_manager.unregister_task(t_id, task=expected_task)

            new_stream_task.add_done_callback(_cleanup_callback)

    except WebSocketDisconnect:
        if active_stream_task and not active_stream_task.done():
            active_stream_task.cancel()
    except Exception as exc:
        logger.error(f"[ChatWS] Unexpected WebSocket error for client '{client_id}': {exc}", exc_info=True)
        if active_stream_task and not active_stream_task.done():
            active_stream_task.cancel()
    finally:
        manager.disconnect(client_id, websocket)

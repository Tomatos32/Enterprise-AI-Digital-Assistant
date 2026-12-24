"""Thread-Safe Persistent Ledger for Knowledge Document Uploads & Ingestion Tasks."""

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_DEFAULT_LEDGER_PATH = Path("logs/knowledge_tasks_ledger.json")
LEDGER_PATH = _DEFAULT_LEDGER_PATH
ALLOWED_KNOWLEDGE_EXTENSIONS = {".md", ".pdf", ".docx", ".xlsx", ".xls", ".txt"}
MAX_UPLOAD_SIZE_BYTES = 20 * 1024 * 1024  # 20 MB per file
MAX_TASKS_HISTORY = 80

PIPELINE_STAGES: List[Tuple[str, str]] = [
    ("QUEUED", "任务排队"),
    ("PARSING", "文档解析"),
    ("CHUNKING", "语义切片"),
    ("INDEXING", "向量入库"),
    ("COMPLETED", "完成入库"),
]

STAGE_LABEL_MAP: Dict[str, str] = {
    "QUEUED": "任务排队等待中",
    "PARSING": "正在解析文档版式与文本",
    "CHUNKING": "正在执行语义切片与分类标注",
    "INDEXING": "正在向量化并写入 Qdrant 索引",
    "COMPLETED": "向量入库与索引刷新完成",
    "FAILED": "任务执行失败",
}

_ledger_lock = threading.RLock()
_loaded_path: Optional[Path] = None
_ledger_cache: Dict[str, Any] = {"tasks": [], "documents": {}}


def _utc_now_iso() -> str:
    """Returns current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _get_db_session_factory() -> Optional[Callable[[], Any]]:
    """Returns active SQLAlchemy session factory when DB ledger mode is enabled."""
    if LEDGER_PATH != _DEFAULT_LEDGER_PATH:
        return None
    from backend.core.telemetry_store import get_active_session_factory

    return get_active_session_factory()


def _format_utc_naive_iso(dt: Optional[datetime]) -> str:
    if dt is None:
        return _utc_now_iso()
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).isoformat()
    return dt.replace(tzinfo=timezone.utc).isoformat()


def _row_to_task_dict(row: Any) -> Dict[str, Any]:
    status_val = str(row.status or "PENDING")
    stage_val = str(row.stage or "QUEUED")
    parsed_result: Any = None
    if row.result_json:
        try:
            parsed_result = json.loads(row.result_json)
        except (TypeError, ValueError):
            parsed_result = None
    return {
        "task_id": row.task_id,
        "task_type": row.task_type,
        "filename": row.filename,
        "filepath": row.filepath,
        "size_bytes": int(row.size_bytes or 0),
        "category": row.category,
        "execution_mode": row.execution_mode,
        "fallback_reason": row.fallback_reason,
        "uploader": row.uploader,
        "status": status_val,
        "stage": stage_val,
        "stage_label": row.stage_label or STAGE_LABEL_MAP.get(stage_val, row.message or ""),
        "progress": {"current": int(row.progress_current or 0), "total": 100},
        "message": row.message or "",
        "ready": status_val in ("SUCCESS", "FAILURE"),
        "successful": status_val == "SUCCESS",
        "result": parsed_result,
        "error": row.error,
        "failed_stage": row.failed_stage,
        "created_at": _format_utc_naive_iso(row.created_at),
        "updated_at": _format_utc_naive_iso(row.updated_at),
        "steps": build_pipeline_steps(stage_val, status_val, failed_stage=row.failed_stage),
    }


def _ensure_loaded_locked() -> None:
    """Loads persisted ledger JSON into memory if path changed or not yet loaded."""
    global _loaded_path, _ledger_cache
    if _loaded_path == LEDGER_PATH:
        return

    _loaded_path = LEDGER_PATH
    if not LEDGER_PATH.exists():
        _ledger_cache = {"tasks": [], "documents": {}}
        return

    try:
        raw = json.loads(LEDGER_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            tasks = raw.get("tasks")
            documents = raw.get("documents")
            _ledger_cache = {
                "tasks": tasks if isinstance(tasks, list) else [],
                "documents": documents if isinstance(documents, dict) else {},
            }
            return
    except Exception as exc:
        logger.warning("Failed to load knowledge tasks ledger from %s: %s", LEDGER_PATH, exc)

    _ledger_cache = {"tasks": [], "documents": {}}


def _persist_locked() -> None:
    """Atomically writes ledger cache to disk without crashing callers on I/O failure."""
    try:
        LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(_ledger_cache, ensure_ascii=False, indent=2)
        tmp_file = LEDGER_PATH.with_suffix(".tmp")
        tmp_file.write_text(payload, encoding="utf-8")
        tmp_file.replace(LEDGER_PATH)
    except OSError as exc:
        logger.warning("Failed to persist knowledge tasks ledger to %s: %s", LEDGER_PATH, exc)


def reset_ledger_cache() -> None:
    """Clears in-memory ledger cache (primarily for isolated unit test runs)."""
    global _loaded_path, _ledger_cache
    with _ledger_lock:
        _loaded_path = None
        _ledger_cache = {"tasks": [], "documents": {}}


def infer_stage_from_state(
    state: str,
    meta: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str, int]:
    """Maps Celery/task state and metadata into standardized (stage, stage_label, percentage)."""
    normalized = (state or "PENDING").upper()
    meta = meta if isinstance(meta, dict) else {}

    if normalized == "SUCCESS":
        return "COMPLETED", STAGE_LABEL_MAP["COMPLETED"], 100
    if normalized == "FAILURE":
        return "FAILED", STAGE_LABEL_MAP["FAILED"], int(meta.get("current", 0) or 0)
    if normalized == "PENDING":
        return "QUEUED", STAGE_LABEL_MAP["QUEUED"], 0

    explicit_stage = str(meta.get("stage", "")).upper()
    current_pct = int(meta.get("current", 50) or 50)

    if explicit_stage in STAGE_LABEL_MAP:
        return explicit_stage, STAGE_LABEL_MAP[explicit_stage], current_pct
    if current_pct >= 80:
        return "INDEXING", STAGE_LABEL_MAP["INDEXING"], current_pct
    if current_pct >= 50:
        return "CHUNKING", STAGE_LABEL_MAP["CHUNKING"], current_pct
    if current_pct >= 15:
        return "PARSING", STAGE_LABEL_MAP["PARSING"], current_pct
    return "QUEUED", STAGE_LABEL_MAP["QUEUED"], current_pct


def build_pipeline_steps(
    stage: str,
    status: str,
    failed_stage: Optional[str] = None,
) -> List[Dict[str, str]]:
    """Builds the 5-stage StatusMark pipeline representation for frontend tracking."""
    norm_status = (status or "PENDING").upper()
    norm_stage = (stage or "QUEUED").upper()
    stage_keys = [key for key, _ in PIPELINE_STAGES]

    if norm_status == "SUCCESS" or norm_stage == "COMPLETED":
        return [{"key": key, "label": label, "status": "success"} for key, label in PIPELINE_STAGES]

    if norm_status == "FAILURE" or norm_stage == "FAILED":
        fail_key = (failed_stage or "INDEXING").upper()
        fail_idx = stage_keys.index(fail_key) if fail_key in stage_keys else len(stage_keys) - 1
        steps: List[Dict[str, str]] = []
        for idx, (key, label) in enumerate(PIPELINE_STAGES):
            if idx < fail_idx:
                steps.append({"key": key, "label": label, "status": "success"})
            elif idx == fail_idx:
                steps.append(
                    {
                        "key": "FAILED" if key == "COMPLETED" else key,
                        "label": "失败中断" if key == "COMPLETED" else f"{label}失败",
                        "status": "danger",
                    }
                )
            else:
                steps.append(
                    {
                        "key": key,
                        "label": "失败中断" if key == "COMPLETED" else label,
                        "status": "idle",
                    }
                )
        return steps

    if norm_status == "PENDING" or norm_stage == "QUEUED":
        return [
            {"key": key, "label": label, "status": "running" if idx == 0 else "idle"}
            for idx, (key, label) in enumerate(PIPELINE_STAGES)
        ]

    active_idx = stage_keys.index(norm_stage) if norm_stage in stage_keys else 1
    return [
        {
            "key": key,
            "label": label,
            "status": "success" if idx < active_idx else ("running" if idx == active_idx else "idle"),
        }
        for idx, (key, label) in enumerate(PIPELINE_STAGES)
    ]


def record_task_created(
    *,
    task_id: str,
    task_type: str,
    filename: str,
    execution_mode: str,
    uploader: str,
    category: Optional[str] = None,
    filepath: Optional[str] = None,
    size_bytes: int = 0,
    fallback_reason: Optional[str] = None,
    status: str = "PENDING",
    stage: str = "QUEUED",
    message: str = "任务已加入调度队列",
    progress_current: int = 0,
) -> Dict[str, Any]:
    """Inserts a new task record at the head of the persistent ledger."""
    now = _utc_now_iso()
    record: Dict[str, Any] = {
        "task_id": task_id,
        "task_type": task_type,
        "filename": filename,
        "filepath": filepath,
        "size_bytes": size_bytes,
        "category": category,
        "execution_mode": execution_mode,
        "fallback_reason": fallback_reason,
        "uploader": uploader,
        "status": status,
        "stage": stage,
        "stage_label": STAGE_LABEL_MAP.get(stage, message),
        "progress": {"current": progress_current, "total": 100},
        "message": message,
        "ready": status in ("SUCCESS", "FAILURE"),
        "successful": status == "SUCCESS",
        "result": None,
        "error": None,
        "failed_stage": None,
        "created_at": now,
        "updated_at": now,
    }
    record["steps"] = build_pipeline_steps(stage, status)

    sf = _get_db_session_factory()
    if sf is not None:
        try:
            from sqlalchemy import select
            from backend.core.telemetry_store import to_naive_utc
            from backend.db.session import session_scope
            from backend.models.telemetry import KnowledgeTaskRecord

            with session_scope(sf) as db:
                existing = db.scalar(
                    select(KnowledgeTaskRecord).where(KnowledgeTaskRecord.task_id == task_id)
                )
                now_naive = to_naive_utc(now)
                if existing is not None:
                    existing.task_type = task_type
                    existing.filename = filename
                    existing.filepath = filepath
                    existing.size_bytes = size_bytes
                    existing.category = category
                    existing.execution_mode = execution_mode
                    existing.fallback_reason = fallback_reason
                    existing.uploader = uploader
                    existing.status = status
                    existing.stage = stage
                    existing.stage_label = record["stage_label"]
                    existing.progress_current = int(progress_current)
                    existing.message = message
                    existing.updated_at = now_naive
                    row = existing
                else:
                    row = KnowledgeTaskRecord(
                        task_id=task_id,
                        task_type=task_type[:32],
                        filename=filename[:255],
                        filepath=(filepath[:512] if filepath else None),
                        size_bytes=max(0, int(size_bytes)),
                        category=(category[:64] if category else None),
                        execution_mode=execution_mode[:32],
                        fallback_reason=(fallback_reason[:512] if fallback_reason else None),
                        uploader=uploader[:64],
                        status=status[:32],
                        stage=stage[:32],
                        stage_label=str(record["stage_label"])[:128],
                        progress_current=max(0, min(100, int(progress_current))),
                        message=str(message)[:512],
                        result_json=None,
                        error=None,
                        failed_stage=None,
                        created_at=now_naive,
                        updated_at=now_naive,
                    )
                    db.add(row)
                db.commit()
                db.refresh(row)
                return _row_to_task_dict(row)
        except Exception as exc:
            logger.warning("DB knowledge ledger insert failed, falling back to JSON: %s", exc)

    with _ledger_lock:
        _ensure_loaded_locked()
        tasks: List[Dict[str, Any]] = [
            item for item in _ledger_cache["tasks"] if item.get("task_id") != task_id
        ]
        tasks.insert(0, record)
        _ledger_cache["tasks"] = tasks[:MAX_TASKS_HISTORY]
        _persist_locked()

    return dict(record)


def update_task_record(
    task_id: str,
    *,
    status: Optional[str] = None,
    stage: Optional[str] = None,
    progress_current: Optional[int] = None,
    message: Optional[str] = None,
    result: Optional[Dict[str, Any]] = None,
    error: Optional[str] = None,
    failed_stage: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Updates an existing task record's stage, progress, and outcome."""
    sf = _get_db_session_factory()
    if sf is not None:
        try:
            from sqlalchemy import select
            from backend.core.telemetry_store import to_naive_utc
            from backend.db.session import session_scope
            from backend.models.telemetry import KnowledgeTaskRecord

            with session_scope(sf) as db:
                row = db.scalar(
                    select(KnowledgeTaskRecord).where(KnowledgeTaskRecord.task_id == task_id)
                )
                if row is None:
                    return None
                if status is not None:
                    row.status = status[:32]
                if stage is not None:
                    row.stage = stage[:32]
                    row.stage_label = STAGE_LABEL_MAP.get(stage, row.stage_label or "")[:128]
                if progress_current is not None:
                    row.progress_current = max(0, min(100, int(progress_current)))
                if message is not None:
                    row.message = str(message)[:512]
                if result is not None:
                    row.result_json = json.dumps(result, ensure_ascii=False)
                if error is not None:
                    row.error = str(error)
                if failed_stage is not None:
                    row.failed_stage = failed_stage[:32]
                row.updated_at = to_naive_utc()
                db.commit()
                db.refresh(row)
                return _row_to_task_dict(row)
        except Exception as exc:
            logger.warning("DB knowledge ledger update failed, falling back to JSON: %s", exc)

    with _ledger_lock:
        _ensure_loaded_locked()
        target: Optional[Dict[str, Any]] = None
        for item in _ledger_cache["tasks"]:
            if item.get("task_id") == task_id:
                target = item
                break

        if target is None:
            return None

        if status is not None:
            target["status"] = status
        if stage is not None:
            target["stage"] = stage
            target["stage_label"] = STAGE_LABEL_MAP.get(stage, target.get("stage_label", ""))
        if progress_current is not None:
            target["progress"] = {"current": int(progress_current), "total": 100}
        if message is not None:
            target["message"] = message
        if result is not None:
            target["result"] = result
        if error is not None:
            target["error"] = error
        if failed_stage is not None:
            target["failed_stage"] = failed_stage

        cur_status = str(target.get("status", "PENDING"))
        cur_stage = str(target.get("stage", "QUEUED"))
        target["ready"] = cur_status in ("SUCCESS", "FAILURE")
        target["successful"] = cur_status == "SUCCESS"
        target["steps"] = build_pipeline_steps(
            cur_stage,
            cur_status,
            failed_stage=target.get("failed_stage"),
        )
        target["updated_at"] = _utc_now_iso()
        _persist_locked()
        return dict(target)


def get_task_record(task_id: str) -> Optional[Dict[str, Any]]:
    """Returns a copy of a stored task record by task_id if present."""
    sf = _get_db_session_factory()
    if sf is not None:
        try:
            from sqlalchemy import select
            from backend.db.session import session_scope
            from backend.models.telemetry import KnowledgeTaskRecord

            with session_scope(sf) as db:
                row = db.scalar(
                    select(KnowledgeTaskRecord).where(KnowledgeTaskRecord.task_id == task_id)
                )
                return _row_to_task_dict(row) if row is not None else None
        except Exception as exc:
            logger.warning("DB knowledge ledger get failed, falling back to JSON: %s", exc)

    with _ledger_lock:
        _ensure_loaded_locked()
        for item in _ledger_cache["tasks"]:
            if item.get("task_id") == task_id:
                copy_item = dict(item)
                copy_item["steps"] = build_pipeline_steps(
                    str(copy_item.get("stage", "QUEUED")),
                    str(copy_item.get("status", "PENDING")),
                    failed_stage=copy_item.get("failed_stage"),
                )
                return copy_item
    return None


def list_task_records(limit: int = 30) -> List[Dict[str, Any]]:
    """Lists recent ingestion and synchronization tasks."""
    sf = _get_db_session_factory()
    if sf is not None:
        try:
            from sqlalchemy import select
            from backend.db.session import session_scope
            from backend.models.telemetry import KnowledgeTaskRecord

            with session_scope(sf) as db:
                rows = db.scalars(
                    select(KnowledgeTaskRecord)
                    .order_by(KnowledgeTaskRecord.created_at.desc(), KnowledgeTaskRecord.id.desc())
                    .limit(max(1, int(limit)))
                ).all()
                return [_row_to_task_dict(row) for row in rows]
        except Exception as exc:
            logger.warning("DB knowledge ledger list failed, falling back to JSON: %s", exc)

    with _ledger_lock:
        _ensure_loaded_locked()
        items: List[Dict[str, Any]] = []
        for item in _ledger_cache["tasks"][:limit]:
            copy_item = dict(item)
            copy_item["steps"] = build_pipeline_steps(
                str(copy_item.get("stage", "QUEUED")),
                str(copy_item.get("status", "PENDING")),
                failed_stage=copy_item.get("failed_stage"),
            )
            items.append(copy_item)
        return items


def record_uploaded_document(
    *,
    filename: str,
    category: str,
    file_format: str,
    size_bytes: int,
    chunks_indexed: int,
    last_task_id: str,
    execution_mode: str,
    uploader: str,
    status: str = "INDEXED",
) -> Dict[str, Any]:
    """Persists metadata for an admin-uploaded knowledge document."""
    entry = {
        "filename": filename,
        "category": category,
        "format": file_format,
        "size_bytes": size_bytes,
        "chunks_indexed": chunks_indexed,
        "last_task_id": last_task_id,
        "execution_mode": execution_mode,
        "uploader": uploader,
        "status": status,
        "updated_at": _utc_now_iso(),
    }
    sf = _get_db_session_factory()
    if sf is not None:
        try:
            from sqlalchemy import select
            from backend.db.session import session_scope
            from backend.models.telemetry import KnowledgeTaskRecord

            with session_scope(sf) as db:
                row = db.scalar(
                    select(KnowledgeTaskRecord).where(KnowledgeTaskRecord.task_id == last_task_id)
                )
                if row is not None:
                    merged_res: Dict[str, Any] = {}
                    if row.result_json:
                        try:
                            parsed = json.loads(row.result_json)
                            if isinstance(parsed, dict):
                                merged_res = parsed
                        except (TypeError, ValueError):
                            merged_res = {}
                    merged_res.setdefault("chunks_indexed", chunks_indexed)
                    merged_res["format"] = file_format
                    row.category = category[:64] if category else row.category
                    row.size_bytes = max(0, int(size_bytes))
                    row.result_json = json.dumps(merged_res, ensure_ascii=False)
                    db.commit()
        except Exception as exc:
            logger.warning("DB uploaded document metadata update skipped: %s", exc)

    with _ledger_lock:
        _ensure_loaded_locked()
        _ledger_cache["documents"][filename] = entry
        _persist_locked()
    return dict(entry)


def get_uploaded_documents_map() -> Dict[str, Dict[str, Any]]:
    """Returns a shallow copy map of recorded uploaded document metadata keyed by filename."""
    docs: Dict[str, Dict[str, Any]] = {}
    with _ledger_lock:
        _ensure_loaded_locked()
        docs = {k: dict(v) for k, v in _ledger_cache["documents"].items()}

    sf = _get_db_session_factory()
    if sf is not None:
        try:
            from sqlalchemy import select
            from backend.db.session import session_scope
            from backend.models.telemetry import KnowledgeTaskRecord

            with session_scope(sf) as db:
                rows = db.scalars(
                    select(KnowledgeTaskRecord)
                    .where(
                        KnowledgeTaskRecord.task_type == "upload",
                        KnowledgeTaskRecord.status == "SUCCESS",
                    )
                    .order_by(KnowledgeTaskRecord.updated_at.asc(), KnowledgeTaskRecord.id.asc())
                ).all()
                for row in rows:
                    chunks_indexed = 0
                    file_fmt = Path(row.filename).suffix.lower() or ""
                    if row.result_json:
                        try:
                            parsed = json.loads(row.result_json)
                            if isinstance(parsed, dict):
                                chunks_indexed = int(
                                    parsed.get("chunks_indexed")
                                    or parsed.get("indexed_chunks")
                                    or 0
                                )
                                if parsed.get("format"):
                                    file_fmt = str(parsed["format"])
                        except (TypeError, ValueError):
                            pass
                    docs[row.filename] = {
                        "filename": row.filename,
                        "category": row.category or "GENERAL",
                        "format": file_fmt,
                        "size_bytes": int(row.size_bytes or 0),
                        "chunks_indexed": chunks_indexed,
                        "last_task_id": row.task_id,
                        "execution_mode": row.execution_mode,
                        "uploader": row.uploader,
                        "status": "INDEXED",
                        "updated_at": _format_utc_naive_iso(row.updated_at),
                    }
        except Exception as exc:
            logger.warning("DB uploaded documents query failed, falling back to JSON: %s", exc)
    return docs

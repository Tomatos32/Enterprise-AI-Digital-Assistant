"""Persistent LangGraph Checkpointer backed by MySQL 8.4 (SQLAlchemy) & Optional Redis L1 Cache."""

from __future__ import annotations

import asyncio
import base64
from contextlib import contextmanager, nullcontext, suppress
import json
import logging
import random
import threading
from typing import Any, AsyncIterator, ContextManager, Dict, Iterator, List, Optional, Sequence, Set, Tuple

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    SerializerProtocol,
    get_checkpoint_id,
    get_checkpoint_metadata,
)
from langgraph.checkpoint.memory import MemorySaver
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session

from backend.core.config import settings
import backend.db.session as db_session
from backend.db.session import Base, get_static_pool_lock, is_testing_mode
from backend.models.checkpoint import (
    LangGraphCheckpoint,
    LangGraphCheckpointBlob,
    LangGraphCheckpointWrite,
)

logger = logging.getLogger(__name__)

_CHECKPOINTER_TASKS_LOCK = threading.Lock()
_PENDING_CHECKPOINTER_TASKS: Set[asyncio.Task[Any]] = set()


async def aclose_checkpointer_tasks(timeout_sec: float = 1.0) -> None:
    """Awaits or cancels pending background Redis L1 checkpointer tasks cleanly on shutdown."""
    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        running_loop = None

    with _CHECKPOINTER_TASKS_LOCK:
        all_tasks = list(_PENDING_CHECKPOINTER_TASKS)
        _PENDING_CHECKPOINTER_TASKS.clear()

    pending: List[asyncio.Task[Any]] = []
    for t in all_tasks:
        if t.done():
            if not t.cancelled():
                with suppress(Exception):
                    t.exception()
            continue
        if running_loop is None or t.get_loop() is running_loop:
            pending.append(t)

    if not pending:
        return

    done, still_pending = await asyncio.wait(pending, timeout=max(0.05, float(timeout_sec)))
    for task in done:
        if not task.cancelled():
            with suppress(Exception):
                task.exception()
    for task in still_pending:
        task.cancel()
    if still_pending:
        await asyncio.gather(*still_pending, return_exceptions=True)


def _encode_type_pair(ckpt_type: str, meta_type: str) -> str:
    if ckpt_type == meta_type:
        return ckpt_type
    return f"{ckpt_type}|{meta_type}"


def _decode_type_pair(raw_type: Optional[str]) -> Tuple[str, str]:
    val = (raw_type or "msgpack").strip()
    if "|" in val:
        left, right = val.split("|", 1)
        return left or "msgpack", right or "msgpack"
    return val, val


def _escape_redis_glob(val: str) -> str:
    """Escapes Redis glob metacharacters so SCAN MATCH targets a literal prefix."""
    out: List[str] = []
    for ch in val:
        if ch in ("\\", "*", "?", "[", "]"):
            out.append(f"\\{ch}")
        else:
            out.append(ch)
    return "".join(out)


class SQLAlchemyCheckpointSaver(BaseCheckpointSaver[str]):
    """Durable LangGraph Checkpointer persisting checkpoints, blobs, and pending writes via SQLAlchemy.

    Dynamically resolves `backend.db.session.SessionLocal()` on every operation so `TESTING=1`
    in-memory SQLite overrides remain strictly isolated while production runs against MySQL 8.4.
    Optionally layers a non-fatal Redis L1 hot cache for low-latency `aget_tuple` lookups.
    """

    def __init__(
        self,
        *,
        serde: Optional[SerializerProtocol] = None,
        redis_cache_enabled: Optional[bool] = None,
        redis_ttl_seconds: Optional[int] = None,
        redis_client_override: Any = None,
        async_redis_writes: Optional[bool] = None,
    ) -> None:
        super().__init__(serde=serde)
        self._lock = threading.RLock()
        self._redis_cache_enabled = redis_cache_enabled
        self._redis_ttl_seconds = redis_ttl_seconds
        self._redis_client_override = redis_client_override
        self._async_redis_writes: bool = (
            bool(async_redis_writes)
            if async_redis_writes is not None
            else (redis_client_override is None)
        )
        self._dirty_cache_scopes: Set[Tuple[str, str]] = set()
        self._scope_gen: Dict[Tuple[str, str], int] = {}
        self._pending_redis_tasks: Set[asyncio.Task[Any]] = set()

    def get_next_version(self, current: Optional[str], channel: None) -> str:
        if current is None:
            current_v = 0
        elif isinstance(current, int):
            current_v = current
        else:
            current_v = int(str(current).split(".")[0])
        next_v = current_v + 1
        next_h = random.random()
        return f"{next_v:032}.{next_h:016}"

    def _is_redis_l1_enabled(self) -> bool:
        if self._redis_client_override is not None:
            return True if self._redis_cache_enabled is None else bool(self._redis_cache_enabled)
        if self._redis_cache_enabled is not None:
            return bool(self._redis_cache_enabled)
        return bool(getattr(settings, "CHECKPOINT_REDIS_CACHE_ENABLED", True)) and not is_testing_mode()

    def _effective_ttl(self) -> int:
        raw = (
            self._redis_ttl_seconds
            if self._redis_ttl_seconds is not None
            else getattr(settings, "CHECKPOINT_REDIS_TTL_SECONDS", 1800)
        )
        return max(10, int(raw))

    def _using_shared_redis(self) -> bool:
        return self._redis_client_override is None

    def _mark_scope_dirty_locked(self, thread_id: str, checkpoint_ns: str) -> int:
        scope = (thread_id, checkpoint_ns)
        self._dirty_cache_scopes.add(scope)
        next_gen = self._scope_gen.get(scope, 0) + 1
        self._scope_gen[scope] = next_gen
        return next_gen

    def _schedule_redis_task(self, coro: Any) -> Optional[asyncio.Task[Any]]:
        if self._using_shared_redis():
            from backend.core.redis import is_redis_circuit_open

            if is_redis_circuit_open():
                coro.close()
                return None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            coro.close()
            return None
        task = loop.create_task(coro)
        with _CHECKPOINTER_TASKS_LOCK:
            self._pending_redis_tasks.add(task)
            _PENDING_CHECKPOINTER_TASKS.add(task)

        def _cleanup(done_task: asyncio.Task[Any]) -> None:
            with _CHECKPOINTER_TASKS_LOCK:
                self._pending_redis_tasks.discard(done_task)
                _PENDING_CHECKPOINTER_TASKS.discard(done_task)
            if not done_task.cancelled():
                with suppress(Exception):
                    done_task.exception()

        task.add_done_callback(_cleanup)
        return task

    async def _get_redis(self) -> Any:
        if self._redis_client_override is not None:
            return self._redis_client_override
        from backend.core.redis import get_optional_redis_client

        return await get_optional_redis_client()

    @staticmethod
    def _redis_latest_key(thread_id: str, checkpoint_ns: str) -> str:
        ns_seg = checkpoint_ns if checkpoint_ns else "_root"
        return f"lg:ckpt:v1:{thread_id}:{ns_seg}:latest"

    @staticmethod
    def _redis_item_key(thread_id: str, checkpoint_ns: str, checkpoint_id: str) -> str:
        ns_seg = checkpoint_ns if checkpoint_ns else "_root"
        return f"lg:ckpt:v1:{thread_id}:{ns_seg}:{checkpoint_id}"

    @contextmanager
    def _session_ctx(self) -> Iterator[Session]:
        session = db_session.SessionLocal()
        bind = session.get_bind()
        static_lock = get_static_pool_lock(bind)
        pool_lock: ContextManager[Any] = static_lock if static_lock is not None else nullcontext()
        # Only serialize DB I/O when backed by SQLite StaticPool; MySQL QueuePool uses independent connections.
        with pool_lock:
            try:
                if bind is not None and getattr(getattr(bind, "dialect", None), "name", "") == "sqlite":
                    with self._lock:
                        if not sa_inspect(bind).has_table(LangGraphCheckpoint.__tablename__):
                            Base.metadata.create_all(
                                bind=bind,
                                tables=[
                                    LangGraphCheckpoint.__table__,
                                    LangGraphCheckpointBlob.__table__,
                                    LangGraphCheckpointWrite.__table__,
                                ],
                                checkfirst=True,
                            )
                yield session
            finally:
                session.close()

    def _load_blobs_locked(
        self,
        session: Session,
        thread_id: str,
        checkpoint_ns: str,
        versions: ChannelVersions,
    ) -> Dict[str, Any]:
        if not versions:
            return {}
        channels = [str(ch) for ch in versions.keys()]
        rows = (
            session.query(LangGraphCheckpointBlob)
            .filter(
                LangGraphCheckpointBlob.thread_id == thread_id,
                LangGraphCheckpointBlob.checkpoint_ns == checkpoint_ns,
                LangGraphCheckpointBlob.channel.in_(channels),
            )
            .all()
        )
        expected = {str(ch): str(ver) for ch, ver in versions.items()}
        result: Dict[str, Any] = {}
        for row in rows:
            if expected.get(row.channel) != row.version:
                continue
            if row.type == "empty" or row.blob is None:
                continue
            result[row.channel] = self.serde.loads_typed((row.type, row.blob))
        return result

    def _load_writes_locked(
        self,
        session: Session,
        thread_id: str,
        checkpoint_ns: str,
        checkpoint_id: str,
    ) -> List[Tuple[str, str, Any]]:
        rows = (
            session.query(LangGraphCheckpointWrite)
            .filter(
                LangGraphCheckpointWrite.thread_id == thread_id,
                LangGraphCheckpointWrite.checkpoint_ns == checkpoint_ns,
                LangGraphCheckpointWrite.checkpoint_id == checkpoint_id,
            )
            .order_by(LangGraphCheckpointWrite.idx.asc(), LangGraphCheckpointWrite.task_id.asc())
            .all()
        )
        return [
            (row.task_id, row.channel, self.serde.loads_typed((row.type or "msgpack", row.blob)))
            for row in rows
        ]

    def _row_to_tuple_locked(
        self,
        session: Session,
        row: LangGraphCheckpoint,
        config: Optional[RunnableConfig] = None,
    ) -> CheckpointTuple:
        ckpt_type, meta_type = _decode_type_pair(row.type)
        checkpoint_: Checkpoint = self.serde.loads_typed((ckpt_type, row.checkpoint))
        metadata: CheckpointMetadata = self.serde.loads_typed((meta_type, row.metadata_blob))
        channel_values = self._load_blobs_locked(
            session,
            row.thread_id,
            row.checkpoint_ns,
            checkpoint_.get("channel_versions") or {},
        )
        pending_writes = self._load_writes_locked(
            session,
            row.thread_id,
            row.checkpoint_ns,
            row.checkpoint_id,
        )
        resolved_config: RunnableConfig = (
            config
            if config is not None and get_checkpoint_id(config)
            else {
                "configurable": {
                    "thread_id": row.thread_id,
                    "checkpoint_ns": row.checkpoint_ns,
                    "checkpoint_id": row.checkpoint_id,
                }
            }
        )
        parent_config: Optional[RunnableConfig] = (
            {
                "configurable": {
                    "thread_id": row.thread_id,
                    "checkpoint_ns": row.checkpoint_ns,
                    "checkpoint_id": row.parent_checkpoint_id,
                }
            }
            if row.parent_checkpoint_id
            else None
        )
        return CheckpointTuple(
            config=resolved_config,
            checkpoint={
                **checkpoint_,
                "channel_values": channel_values,
            },
            metadata=metadata,
            pending_writes=pending_writes,
            parent_config=parent_config,
        )

    def get_tuple(self, config: RunnableConfig) -> Optional[CheckpointTuple]:
        thread_id = str(config["configurable"]["thread_id"])
        checkpoint_ns = str(config["configurable"].get("checkpoint_ns", ""))
        checkpoint_id = get_checkpoint_id(config)

        with self._session_ctx() as session:
            query = session.query(LangGraphCheckpoint).filter(
                LangGraphCheckpoint.thread_id == thread_id,
                LangGraphCheckpoint.checkpoint_ns == checkpoint_ns,
            )
            if checkpoint_id:
                row = query.filter(LangGraphCheckpoint.checkpoint_id == str(checkpoint_id)).first()
            else:
                row = query.order_by(LangGraphCheckpoint.checkpoint_id.desc()).first()
            if row is None:
                return None
            return self._row_to_tuple_locked(session, row, config=config)

    def list(
        self,
        config: Optional[RunnableConfig],
        *,
        filter: Optional[Dict[str, Any]] = None,
        before: Optional[RunnableConfig] = None,
        limit: Optional[int] = None,
    ) -> Iterator[CheckpointTuple]:
        with self._session_ctx() as session:
            query = session.query(LangGraphCheckpoint)
            if config:
                cfg_map = config["configurable"]
                thread_id = str(cfg_map["thread_id"])
                query = query.filter(LangGraphCheckpoint.thread_id == thread_id)
                if "checkpoint_ns" in cfg_map:
                    query = query.filter(
                        LangGraphCheckpoint.checkpoint_ns == str(cfg_map.get("checkpoint_ns", ""))
                    )
                cfg_ckpt_id = get_checkpoint_id(config)
                if cfg_ckpt_id:
                    query = query.filter(LangGraphCheckpoint.checkpoint_id == str(cfg_ckpt_id))

            if before and (before_id := get_checkpoint_id(before)):
                query = query.filter(LangGraphCheckpoint.checkpoint_id < str(before_id))

            rows = query.order_by(LangGraphCheckpoint.checkpoint_id.desc()).all()
            results: List[CheckpointTuple] = []
            remaining = limit
            for row in rows:
                _, meta_type = _decode_type_pair(row.type)
                metadata: CheckpointMetadata = self.serde.loads_typed((meta_type, row.metadata_blob))
                if filter and not all(
                    query_value == metadata.get(query_key)
                    for query_key, query_value in filter.items()
                ):
                    continue
                if remaining is not None and remaining <= 0:
                    break
                if remaining is not None:
                    remaining -= 1
                results.append(self._row_to_tuple_locked(session, row))

        for item in results:
            yield item

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        c = checkpoint.copy()
        thread_id = str(config["configurable"]["thread_id"])
        checkpoint_ns = str(config["configurable"].get("checkpoint_ns", ""))
        checkpoint_id = str(checkpoint["id"])
        parent_checkpoint_id = config["configurable"].get("checkpoint_id")
        values: Dict[str, Any] = dict(c.pop("channel_values", {}) or {})

        ckpt_type, ckpt_bytes = self.serde.dumps_typed(c)
        meta_type, meta_bytes = self.serde.dumps_typed(get_checkpoint_metadata(config, metadata))
        combined_type = _encode_type_pair(ckpt_type, meta_type)

        with self._lock:
            self._mark_scope_dirty_locked(thread_id, checkpoint_ns)
        with self._session_ctx() as session:
            try:
                for ch, ver in new_versions.items():
                    ch_str = str(ch)
                    ver_str = str(ver)
                    if ch in values:
                        b_type, b_bytes = self.serde.dumps_typed(values[ch])
                    else:
                        b_type, b_bytes = "empty", b""

                    existing_blob = (
                        session.query(LangGraphCheckpointBlob)
                        .filter(
                            LangGraphCheckpointBlob.thread_id == thread_id,
                            LangGraphCheckpointBlob.checkpoint_ns == checkpoint_ns,
                            LangGraphCheckpointBlob.channel == ch_str,
                            LangGraphCheckpointBlob.version == ver_str,
                        )
                        .first()
                    )
                    if existing_blob is not None:
                        existing_blob.type = b_type
                        existing_blob.blob = b_bytes
                    else:
                        session.add(
                            LangGraphCheckpointBlob(
                                thread_id=thread_id,
                                checkpoint_ns=checkpoint_ns,
                                channel=ch_str,
                                version=ver_str,
                                type=b_type,
                                blob=b_bytes,
                            )
                        )

                existing_ckpt = (
                    session.query(LangGraphCheckpoint)
                    .filter(
                        LangGraphCheckpoint.thread_id == thread_id,
                        LangGraphCheckpoint.checkpoint_ns == checkpoint_ns,
                        LangGraphCheckpoint.checkpoint_id == checkpoint_id,
                    )
                    .first()
                )
                if existing_ckpt is not None:
                    existing_ckpt.parent_checkpoint_id = (
                        str(parent_checkpoint_id) if parent_checkpoint_id else None
                    )
                    existing_ckpt.type = combined_type
                    existing_ckpt.checkpoint = ckpt_bytes
                    existing_ckpt.metadata_blob = meta_bytes
                else:
                    session.add(
                        LangGraphCheckpoint(
                            thread_id=thread_id,
                            checkpoint_ns=checkpoint_ns,
                            checkpoint_id=checkpoint_id,
                            parent_checkpoint_id=str(parent_checkpoint_id) if parent_checkpoint_id else None,
                            type=combined_type,
                            checkpoint=ckpt_bytes,
                            metadata_blob=meta_bytes,
                        )
                    )
                session.commit()
            except Exception:
                session.rollback()
                raise

        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint_id,
            }
        }

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[Tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        thread_id = str(config["configurable"]["thread_id"])
        checkpoint_ns = str(config["configurable"].get("checkpoint_ns", ""))
        checkpoint_id = str(config["configurable"]["checkpoint_id"])

        with self._lock:
            self._mark_scope_dirty_locked(thread_id, checkpoint_ns)
        with self._session_ctx() as session:
            try:
                existing_rows = (
                    session.query(LangGraphCheckpointWrite)
                    .filter(
                        LangGraphCheckpointWrite.thread_id == thread_id,
                        LangGraphCheckpointWrite.checkpoint_ns == checkpoint_ns,
                        LangGraphCheckpointWrite.checkpoint_id == checkpoint_id,
                        LangGraphCheckpointWrite.task_id == str(task_id),
                    )
                    .all()
                )
                existing_by_idx = {row.idx: row for row in existing_rows}

                for idx, (channel, value) in enumerate(writes):
                    mapped_idx = int(WRITES_IDX_MAP.get(channel, idx))
                    if mapped_idx >= 0 and mapped_idx in existing_by_idx:
                        continue
                    w_type, w_bytes = self.serde.dumps_typed(value)
                    existing_row = existing_by_idx.get(mapped_idx)
                    if existing_row is not None:
                        existing_row.channel = str(channel)
                        existing_row.type = w_type
                        existing_row.blob = w_bytes
                        existing_row.task_path = str(task_path or "")
                    else:
                        new_row = LangGraphCheckpointWrite(
                            thread_id=thread_id,
                            checkpoint_ns=checkpoint_ns,
                            checkpoint_id=checkpoint_id,
                            task_id=str(task_id),
                            idx=mapped_idx,
                            channel=str(channel),
                            type=w_type,
                            blob=w_bytes,
                            task_path=str(task_path or ""),
                        )
                        session.add(new_row)
                        existing_by_idx[mapped_idx] = new_row
                session.commit()
            except Exception:
                session.rollback()
                raise

    def _delete_thread_and_collect(self, thread_id: str) -> Tuple[Set[str], Set[str], Dict[str, int]]:
        tid = str(thread_id)
        namespaces: Set[str] = {""}
        item_keys: Set[str] = set()
        with self._lock:
            for scope_tid, scope_ns in list(self._scope_gen.keys()):
                if scope_tid == tid:
                    namespaces.add(scope_ns)
            for scope_tid, scope_ns in list(self._dirty_cache_scopes):
                if scope_tid == tid:
                    namespaces.add(scope_ns)
            for ns in namespaces:
                self._mark_scope_dirty_locked(tid, ns)

        with self._session_ctx() as session:
            try:
                ckpt_rows = (
                    session.query(
                        LangGraphCheckpoint.checkpoint_ns,
                        LangGraphCheckpoint.checkpoint_id,
                    )
                    .filter(LangGraphCheckpoint.thread_id == tid)
                    .distinct()
                    .all()
                )
                blob_ns_rows = (
                    session.query(LangGraphCheckpointBlob.checkpoint_ns)
                    .filter(LangGraphCheckpointBlob.thread_id == tid)
                    .distinct()
                    .all()
                )
                write_rows = (
                    session.query(
                        LangGraphCheckpointWrite.checkpoint_ns,
                        LangGraphCheckpointWrite.checkpoint_id,
                    )
                    .filter(LangGraphCheckpointWrite.thread_id == tid)
                    .distinct()
                    .all()
                )
                for ns_val, ckpt_id in ckpt_rows:
                    ns = str(ns_val or "")
                    namespaces.add(ns)
                    if ckpt_id:
                        item_keys.add(self._redis_item_key(tid, ns, str(ckpt_id)))
                for (ns_val,) in blob_ns_rows:
                    namespaces.add(str(ns_val or ""))
                for ns_val, ckpt_id in write_rows:
                    ns = str(ns_val or "")
                    namespaces.add(ns)
                    if ckpt_id:
                        item_keys.add(self._redis_item_key(tid, ns, str(ckpt_id)))

                with self._lock:
                    for ns in namespaces:
                        self._mark_scope_dirty_locked(tid, ns)
                    expected_gens = {ns: self._scope_gen.get((tid, ns), 0) for ns in namespaces}

                session.query(LangGraphCheckpointWrite).filter(
                    LangGraphCheckpointWrite.thread_id == tid
                ).delete(synchronize_session=False)
                session.query(LangGraphCheckpointBlob).filter(
                    LangGraphCheckpointBlob.thread_id == tid
                ).delete(synchronize_session=False)
                session.query(LangGraphCheckpoint).filter(
                    LangGraphCheckpoint.thread_id == tid
                ).delete(synchronize_session=False)
                session.commit()
                return namespaces, item_keys, expected_gens
            except Exception:
                session.rollback()
                raise

    def delete_thread(self, thread_id: str) -> None:
        self._delete_thread_and_collect(thread_id)

    def _serialize_tuple_for_redis(self, tup: CheckpointTuple) -> str:
        ckpt = dict(tup.checkpoint)
        values = dict(ckpt.pop("channel_values", {}) or {})
        ckpt_type, ckpt_bytes = self.serde.dumps_typed(ckpt)
        meta_type, meta_bytes = self.serde.dumps_typed(tup.metadata)
        encoded_values: Dict[str, List[str]] = {}
        for ch, val in values.items():
            v_type, v_bytes = self.serde.dumps_typed(val)
            encoded_values[str(ch)] = [v_type, base64.b64encode(v_bytes).decode("ascii")]
        encoded_writes: List[List[str]] = []
        for t_id, ch, val in tup.pending_writes or []:
            w_type, w_bytes = self.serde.dumps_typed(val)
            encoded_writes.append([str(t_id), str(ch), w_type, base64.b64encode(w_bytes).decode("ascii")])
        parent_id = (
            get_checkpoint_id(tup.parent_config) if tup.parent_config is not None else None
        )
        payload = {
            "checkpoint_id": str(tup.checkpoint["id"]),
            "parent_checkpoint_id": parent_id,
            "ckpt": [ckpt_type, base64.b64encode(ckpt_bytes).decode("ascii")],
            "meta": [meta_type, base64.b64encode(meta_bytes).decode("ascii")],
            "values": encoded_values,
            "writes": encoded_writes,
        }
        return json.dumps(payload, separators=(",", ":"))

    def _deserialize_tuple_from_redis(
        self,
        raw: str,
        *,
        thread_id: str,
        checkpoint_ns: str,
        input_config: RunnableConfig,
    ) -> CheckpointTuple:
        payload = json.loads(raw)
        ckpt_type, ckpt_b64 = payload["ckpt"]
        meta_type, meta_b64 = payload["meta"]
        ckpt_dict: Checkpoint = self.serde.loads_typed((ckpt_type, base64.b64decode(ckpt_b64)))
        metadata: CheckpointMetadata = self.serde.loads_typed((meta_type, base64.b64decode(meta_b64)))
        channel_values: Dict[str, Any] = {}
        for ch, pair in (payload.get("values") or {}).items():
            v_type, v_b64 = pair
            channel_values[ch] = self.serde.loads_typed((v_type, base64.b64decode(v_b64)))
        pending_writes: List[Tuple[str, str, Any]] = []
        for item in payload.get("writes") or []:
            t_id, ch, w_type, w_b64 = item
            pending_writes.append((t_id, ch, self.serde.loads_typed((w_type, base64.b64decode(w_b64)))))
        ckpt_id = str(payload["checkpoint_id"])
        parent_id = payload.get("parent_checkpoint_id")
        resolved_config: RunnableConfig = (
            input_config
            if get_checkpoint_id(input_config)
            else {
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": ckpt_id,
                }
            }
        )
        parent_config: Optional[RunnableConfig] = (
            {
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": parent_id,
                }
            }
            if parent_id
            else None
        )
        return CheckpointTuple(
            config=resolved_config,
            checkpoint={**ckpt_dict, "channel_values": channel_values},
            metadata=metadata,
            pending_writes=pending_writes,
            parent_config=parent_config,
        )

    async def _cache_tuple_in_redis(
        self,
        thread_id: str,
        checkpoint_ns: str,
        tup: CheckpointTuple,
        *,
        expected_gen: Optional[int] = None,
    ) -> None:
        if not self._is_redis_l1_enabled():
            return
        scope = (thread_id, checkpoint_ns)
        with self._lock:
            if expected_gen is not None and self._scope_gen.get(scope, 0) != expected_gen:
                return
        try:
            r = await self._get_redis()
            if r is None:
                return
            ttl = self._effective_ttl()
            ckpt_id = str(tup.checkpoint["id"])
            serialized = self._serialize_tuple_for_redis(tup)
            with self._lock:
                if expected_gen is not None and self._scope_gen.get(scope, 0) != expected_gen:
                    return
            await r.set(self._redis_item_key(thread_id, checkpoint_ns, ckpt_id), serialized, ex=ttl)
            with self._lock:
                if expected_gen is not None and self._scope_gen.get(scope, 0) != expected_gen:
                    return
            await r.set(self._redis_latest_key(thread_id, checkpoint_ns), ckpt_id, ex=ttl)
            with self._lock:
                if expected_gen is None or self._scope_gen.get(scope, 0) == expected_gen:
                    self._dirty_cache_scopes.discard(scope)
        except Exception as exc:
            if self._using_shared_redis():
                from backend.core.redis import mark_redis_unavailable

                mark_redis_unavailable(str(exc))
            logger.debug("[Checkpointer] Redis L1 write skipped: %s", exc)

    async def _invalidate_redis_scope(
        self,
        thread_id: str,
        checkpoint_ns: str,
        checkpoint_id: Optional[str] = None,
        *,
        expected_gen: Optional[int] = None,
    ) -> None:
        scope = (thread_id, checkpoint_ns)
        if not self._is_redis_l1_enabled():
            with self._lock:
                if expected_gen is None or self._scope_gen.get(scope, 0) == expected_gen:
                    self._dirty_cache_scopes.discard(scope)
            return
        try:
            r = await self._get_redis()
            if r is None:
                return
            keys = [self._redis_latest_key(thread_id, checkpoint_ns)]
            if checkpoint_id:
                keys.append(self._redis_item_key(thread_id, checkpoint_ns, checkpoint_id))
            await r.delete(*keys)
            with self._lock:
                if expected_gen is None or self._scope_gen.get(scope, 0) == expected_gen:
                    self._dirty_cache_scopes.discard(scope)
        except Exception as exc:
            if self._using_shared_redis():
                from backend.core.redis import mark_redis_unavailable

                mark_redis_unavailable(str(exc))
            logger.debug("[Checkpointer] Redis L1 invalidation skipped: %s", exc)

    async def _delete_redis_thread(
        self,
        thread_id: str,
        *,
        expected_gen: Optional[int] = None,
        expected_gens: Optional[Dict[str, int]] = None,
        known_namespaces: Optional[Set[str]] = None,
        known_item_keys: Optional[Set[str]] = None,
    ) -> None:
        tid = str(thread_id)
        namespaces: Set[str] = set(known_namespaces) if known_namespaces else set()
        namespaces.add("")
        if expected_gens:
            namespaces.update(expected_gens.keys())

        if not self._is_redis_l1_enabled():
            return
        try:
            r = await self._get_redis()
            if r is None:
                return
            prefix = f"lg:ckpt:v1:{tid}:"
            pattern = f"lg:ckpt:v1:{_escape_redis_glob(tid)}:*"
            keys_to_delete: List[str] = []
            seen_keys: Set[str] = set()

            def _add_key(k: Any) -> None:
                if isinstance(k, (bytes, bytearray)):
                    try:
                        k_str = k.decode("utf-8")
                    except UnicodeDecodeError:
                        return
                else:
                    k_str = str(k)
                if k_str.startswith(prefix) and k_str not in seen_keys:
                    seen_keys.add(k_str)
                    keys_to_delete.append(k_str)

            for ns in namespaces:
                _add_key(self._redis_latest_key(tid, ns))
            for item_key in known_item_keys or ():
                _add_key(item_key)

            if hasattr(r, "scan_iter") and callable(r.scan_iter):
                async for k in r.scan_iter(match=pattern, count=200):
                    _add_key(k)
            elif hasattr(r, "scan") and callable(r.scan):
                cursor: Any = 0
                seen_cursors: Set[str] = set()
                while True:
                    scan_res = await r.scan(cursor=cursor, match=pattern, count=200)
                    if not isinstance(scan_res, (tuple, list)) or len(scan_res) < 2:
                        break
                    next_cursor, batch = scan_res[0], scan_res[1]
                    for k in batch or ():
                        _add_key(k)
                    if isinstance(next_cursor, (bytes, bytearray)):
                        cursor_str = next_cursor.decode("utf-8", errors="ignore")
                    else:
                        cursor_str = str(next_cursor)
                    if cursor_str in ("0", "") or cursor_str in seen_cursors:
                        break
                    seen_cursors.add(cursor_str)
                    cursor = next_cursor

            batch_size = 200
            for i in range(0, len(keys_to_delete), batch_size):
                chunk = keys_to_delete[i : i + batch_size]
                if chunk:
                    await r.delete(*chunk)

            with self._lock:
                for ns in namespaces:
                    scope = (tid, ns)
                    if expected_gens is not None and ns in expected_gens:
                        if self._scope_gen.get(scope, 0) == expected_gens[ns]:
                            self._dirty_cache_scopes.discard(scope)
                    elif expected_gen is not None and ns == "":
                        if self._scope_gen.get(scope, 0) == expected_gen:
                            self._dirty_cache_scopes.discard(scope)
                    elif expected_gens is None and expected_gen is None:
                        self._dirty_cache_scopes.discard(scope)
        except Exception as exc:
            if self._using_shared_redis():
                from backend.core.redis import mark_redis_unavailable

                mark_redis_unavailable(str(exc))
            logger.debug("[Checkpointer] Redis L1 thread delete skipped: %s", exc)

    async def aget_tuple(self, config: RunnableConfig) -> Optional[CheckpointTuple]:
        thread_id = str(config["configurable"]["thread_id"])
        checkpoint_ns = str(config["configurable"].get("checkpoint_ns", ""))
        requested_ckpt_id = get_checkpoint_id(config)
        scope = (thread_id, checkpoint_ns)

        with self._lock:
            is_dirty = scope in self._dirty_cache_scopes

        if self._is_redis_l1_enabled() and not is_dirty:
            try:
                r = await self._get_redis()
                if r is not None:
                    target_ckpt_id = (
                        str(requested_ckpt_id)
                        if requested_ckpt_id
                        else await r.get(self._redis_latest_key(thread_id, checkpoint_ns))
                    )
                    if target_ckpt_id:
                        raw = await r.get(self._redis_item_key(thread_id, checkpoint_ns, str(target_ckpt_id)))
                        if raw:
                            return self._deserialize_tuple_from_redis(
                                raw,
                                thread_id=thread_id,
                                checkpoint_ns=checkpoint_ns,
                                input_config=config,
                            )
            except Exception as exc:
                if self._using_shared_redis():
                    from backend.core.redis import mark_redis_unavailable

                    mark_redis_unavailable(str(exc))
                logger.debug("[Checkpointer] Redis L1 read degraded to SQLAlchemy: %s", exc)

        with self._lock:
            gen_before = self._scope_gen.get(scope, 0)
        tup = await asyncio.to_thread(self.get_tuple, config)
        if tup is not None and self._is_redis_l1_enabled():
            if self._async_redis_writes:
                self._schedule_redis_task(
                    self._cache_tuple_in_redis(
                        thread_id,
                        checkpoint_ns,
                        tup,
                        expected_gen=gen_before,
                    )
                )
            else:
                await self._cache_tuple_in_redis(
                    thread_id,
                    checkpoint_ns,
                    tup,
                    expected_gen=gen_before,
                )
        return tup

    async def alist(
        self,
        config: Optional[RunnableConfig],
        *,
        filter: Optional[Dict[str, Any]] = None,
        before: Optional[RunnableConfig] = None,
        limit: Optional[int] = None,
    ) -> AsyncIterator[CheckpointTuple]:
        items = await asyncio.to_thread(
            lambda: list(self.list(config, filter=filter, before=before, limit=limit))
        )
        for item in items:
            yield item

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        updated_cfg = await asyncio.to_thread(self.put, config, checkpoint, metadata, new_versions)
        thread_id = str(updated_cfg["configurable"]["thread_id"])
        checkpoint_ns = str(updated_cfg["configurable"].get("checkpoint_ns", ""))
        checkpoint_id = str(updated_cfg["configurable"]["checkpoint_id"])
        with self._lock:
            expected_gen = self._scope_gen.get((thread_id, checkpoint_ns), 0)
        if self._async_redis_writes:
            self._schedule_redis_task(
                self._invalidate_redis_scope(
                    thread_id,
                    checkpoint_ns,
                    checkpoint_id,
                    expected_gen=expected_gen,
                )
            )
        else:
            await self._invalidate_redis_scope(
                thread_id,
                checkpoint_ns,
                checkpoint_id,
                expected_gen=expected_gen,
            )
        return updated_cfg

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[Tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        await asyncio.to_thread(self.put_writes, config, writes, task_id, task_path)
        thread_id = str(config["configurable"]["thread_id"])
        checkpoint_ns = str(config["configurable"].get("checkpoint_ns", ""))
        checkpoint_id = str(config["configurable"]["checkpoint_id"])
        with self._lock:
            expected_gen = self._scope_gen.get((thread_id, checkpoint_ns), 0)
        if self._async_redis_writes:
            self._schedule_redis_task(
                self._invalidate_redis_scope(
                    thread_id,
                    checkpoint_ns,
                    checkpoint_id,
                    expected_gen=expected_gen,
                )
            )
        else:
            await self._invalidate_redis_scope(
                thread_id,
                checkpoint_ns,
                checkpoint_id,
                expected_gen=expected_gen,
            )

    async def adelete_thread(self, thread_id: str) -> None:
        tid = str(thread_id)
        namespaces, item_keys, expected_gens = await asyncio.to_thread(
            self._delete_thread_and_collect,
            tid,
        )
        if not self._is_redis_l1_enabled():
            return
        if self._using_shared_redis():
            from backend.core.redis import is_redis_circuit_open

            if is_redis_circuit_open():
                return
        coro = self._delete_redis_thread(
            tid,
            expected_gens=expected_gens,
            known_namespaces=namespaces,
            known_item_keys=item_keys,
        )
        if self._async_redis_writes:
            try:
                await asyncio.wait_for(coro, timeout=1.0)
            except asyncio.TimeoutError:
                logger.debug("[Checkpointer] Redis L1 thread delete timed out for %s; scope remains dirty", tid)
        else:
            await coro


def get_checkpointer() -> BaseCheckpointSaver[Any]:
    """Returns persistent SQLAlchemyCheckpointSaver (or MemorySaver when explicitly configured)."""
    backend = (getattr(settings, "CHECKPOINTER_BACKEND", "auto") or "auto").strip().lower()
    if backend == "memory":
        return MemorySaver()
    return SQLAlchemyCheckpointSaver()

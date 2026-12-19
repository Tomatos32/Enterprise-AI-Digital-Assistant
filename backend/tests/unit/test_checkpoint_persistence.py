"""Unit tests for persistent SQLAlchemy LangGraph Checkpointer, Redis L1 cache & HITL resume."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

import pytest
from langchain_core.messages import HumanMessage
from langgraph.types import Command
from sqlalchemy import String, create_engine
from sqlalchemy.orm import sessionmaker

import backend.db.session as db_session_module
from backend.db.session import Base
from backend.graph.checkpointer import SQLAlchemyCheckpointSaver, get_checkpointer
from backend.graph.state import AgentState
from backend.graph.workflow import build_graph
from backend.models.approval import Approval
from backend.models.checkpoint import (
    LangGraphCheckpoint,
    LangGraphCheckpointBlob,
    LangGraphCheckpointWrite,
)


class _InMemoryAsyncRedis:
    def __init__(self, fail_mode: bool = False) -> None:
        self.store: Dict[str, str] = {}
        self.gets: List[str] = []
        self.sets: List[str] = []
        self.deletes: List[tuple[str, ...]] = []
        self.fail_mode = fail_mode

    async def get(self, key: str) -> Optional[str]:
        self.gets.append(key)
        if self.fail_mode:
            raise ConnectionError("Redis offline")
        return self.store.get(key)

    async def set(self, key: str, val: str, ex: Optional[int] = None) -> bool:
        self.sets.append(key)
        if self.fail_mode:
            raise ConnectionError("Redis offline")
        self.store[key] = val
        return True

    async def delete(self, *keys: str) -> int:
        self.deletes.append(tuple(keys))
        if self.fail_mode:
            raise ConnectionError("Redis offline")
        removed = 0
        for k in keys:
            if k in self.store:
                del self.store[k]
                removed += 1
        return removed


@pytest.mark.asyncio
async def test_sqlalchemy_checkpointer_cross_graph_rebuild_hitl_resume(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Interrupts an approval flow on Graph A, rebuilds Graph B, and resumes by thread_id."""
    db_file = tmp_path / "persisted_ckpt.db"
    eng = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    FileSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    Base.metadata.create_all(bind=eng)
    monkeypatch.setattr(db_session_module, "SessionLocal", FileSessionLocal)

    thread_id = "thread_cross_rebuild_001"
    config = {"configurable": {"thread_id": thread_id}}
    try:
        # Graph Instance A: run until HITL interrupt
        graph_a = build_graph(checkpointer=SQLAlchemyCheckpointSaver(redis_cache_enabled=False))
        initial_state: AgentState = {
            "messages": [HumanMessage(content="申请大额采购：MacBook Pro 16 1台，单价 22999 元")],
            "intent": "approval",
            "metadata": {
                "thread_id": thread_id,
                "purchase_args": {
                    "item_name": "MacBook Pro 16",
                    "quantity": 1,
                    "unit_price": 22999.0,
                    "department": "研发部",
                    "reason": "AI 模型开发工作站",
                },
            },
        }
        await graph_a.ainvoke(initial_state, config=config)

        snap_a = await graph_a.aget_state(config)
        assert snap_a is not None
        assert snap_a.next == ("approval",)

        with FileSessionLocal() as db:
            ckpt_count = db.query(LangGraphCheckpoint).filter(
                LangGraphCheckpoint.thread_id == thread_id
            ).count()
            assert ckpt_count >= 1
            pending_app = db.query(Approval).filter(Approval.thread_id == thread_id).first()
            assert pending_app is not None
            assert pending_app.status == "PENDING"

        # Graph Instance B (simulates fresh process restart with new CompiledStateGraph + Checkpointer)
        graph_b = build_graph(checkpointer=SQLAlchemyCheckpointSaver(redis_cache_enabled=False))
        snap_b = await graph_b.aget_state(config)
        assert snap_b is not None
        assert snap_b.next == ("approval",)

        resumed = await graph_b.ainvoke(Command(resume={"action": "approve"}), config=config)
        assert resumed["current_step"] == "completed"
        assert resumed["metadata"]["approval_executed"] is True
        assert resumed["metadata"]["approval_result"]["approval_status"] == "APPROVED_BY_SUPERVISOR"
        assert resumed["metadata"]["approval_result"]["purchase_id"].startswith("PO-")

        final_snap = await graph_b.aget_state(config)
        assert final_snap.next == ()
    finally:
        eng.dispose()


def test_checkpointer_writes_idx_map_write_once_and_special_overwrite(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies WRITES_IDX_MAP semantics: idx >= 0 write-once vs negative special writes overwrite."""
    db_file = tmp_path / "writes_idx.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    LocalSess = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    Base.metadata.create_all(bind=eng)
    monkeypatch.setattr(db_session_module, "SessionLocal", LocalSess)

    try:
        saver = SQLAlchemyCheckpointSaver(redis_cache_enabled=False)
        cfg = {"configurable": {"thread_id": "t_writes_1", "checkpoint_ns": ""}}
        ckpt = {
            "v": 1,
            "id": "ckpt_001",
            "ts": "2026-12-06T00:00:00Z",
            "channel_values": {"intent": "retrieve"},
            "channel_versions": {"intent": saver.get_next_version(None, None)},
            "versions_seen": {},
        }
        saved_cfg = saver.put(cfg, ckpt, {"source": "loop", "step": 1}, ckpt["channel_versions"])

        # First normal write (idx=0) + special __interrupt__ write (idx=-3)
        saver.put_writes(
            saved_cfg,
            [("intent", "retrieve"), ("__interrupt__", {"id": "first"})],
            task_id="task_1",
            task_path="approval",
        )
        # Second call with same task_id: normal idx=0 must NOT overwrite, __interrupt__ (idx=-3) MUST overwrite
        saver.put_writes(
            saved_cfg,
            [("intent", "tool_overwritten_attempt"), ("__interrupt__", {"id": "second"})],
            task_id="task_1",
            task_path="approval",
        )

        loaded = saver.get_tuple(saved_cfg)
        assert loaded is not None
        writes_map = {(tid, ch): val for tid, ch, val in loaded.pending_writes}
        assert writes_map[("task_1", "intent")] == "retrieve"
        assert writes_map[("task_1", "__interrupt__")] == {"id": "second"}
    finally:
        eng.dispose()


@pytest.mark.asyncio
async def test_checkpointer_redis_l1_cache_hit_invalidation_and_graceful_degradation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies Redis L1 hot cache population, hit, invalidation on write, and offline MySQL fallback."""
    db_file = tmp_path / "redis_l1.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    LocalSess = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    Base.metadata.create_all(bind=eng)
    monkeypatch.setattr(db_session_module, "SessionLocal", LocalSess)

    try:
        fake_redis = _InMemoryAsyncRedis(fail_mode=False)
        saver = SQLAlchemyCheckpointSaver(
            redis_cache_enabled=True,
            redis_ttl_seconds=120,
            redis_client_override=fake_redis,
        )
        cfg = {"configurable": {"thread_id": "t_redis_1", "checkpoint_ns": ""}}
        v1 = saver.get_next_version(None, None)
        ckpt1 = {
            "v": 1,
            "id": "0001",
            "ts": "2026-12-06T00:00:01Z",
            "channel_values": {"intent": "chat"},
            "channel_versions": {"intent": v1},
            "versions_seen": {},
        }
        saved1 = await saver.aput(cfg, ckpt1, {"source": "loop", "step": 1}, {"intent": v1})
        assert len(fake_redis.deletes) == 1

        # Miss on first aget_tuple -> reads SQLite and warms Redis L1
        tup1 = await saver.aget_tuple({"configurable": {"thread_id": "t_redis_1"}})
        assert tup1 is not None
        assert tup1.checkpoint["channel_values"]["intent"] == "chat"
        assert len(fake_redis.sets) == 2  # item key + latest key

        # Second aget_tuple -> hits Redis L1 even if SQLite row is temporarily queried
        prev_gets = len(fake_redis.gets)
        tup2 = await saver.aget_tuple({"configurable": {"thread_id": "t_redis_1"}})
        assert tup2 is not None
        assert tup2.checkpoint["id"] == "0001"
        assert len(fake_redis.gets) > prev_gets

        # aput_writes invalidates Redis L1 key
        await saver.aput_writes(saved1, [("intent", "retrieve")], task_id="task_a")
        assert len(fake_redis.deletes) == 2

        # Degrade gracefully when Redis goes offline
        fake_redis.fail_mode = True
        tup3 = await saver.aget_tuple({"configurable": {"thread_id": "t_redis_1"}})
        assert tup3 is not None
        assert tup3.checkpoint["id"] == "0001"
    finally:
        eng.dispose()


@pytest.mark.asyncio
async def test_checkpointer_list_allowlist_and_delete_thread(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies alist(filter, before, limit), with_allowlist(), and adelete_thread cleanup."""
    db_file = tmp_path / "list_delete.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    LocalSess = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    Base.metadata.create_all(bind=eng)
    monkeypatch.setattr(db_session_module, "SessionLocal", LocalSess)

    try:
        saver = SQLAlchemyCheckpointSaver(redis_cache_enabled=False)
        cloned = saver.with_allowlist([("backend", "graph")])
        assert isinstance(cloned, SQLAlchemyCheckpointSaver)

        cfg = {"configurable": {"thread_id": "t_list_1", "checkpoint_ns": ""}}
        for step in (1, 2, 3):
            ver = saver.get_next_version(None if step == 1 else f"{step - 1:032}.0", None)
            ckpt = {
                "v": 1,
                "id": f"ckpt_{step:04d}",
                "ts": f"2026-12-06T00:00:0{step}Z",
                "channel_values": {"agent_steps": step},
                "channel_versions": {"agent_steps": ver},
                "versions_seen": {},
            }
            await saver.aput(cfg, ckpt, {"source": "loop", "step": step}, {"agent_steps": ver})

        items = [item async for item in saver.alist(cfg, limit=2)]
        assert [i.checkpoint["id"] for i in items] == ["ckpt_0003", "ckpt_0002"]

        before_items = [
            item
            async for item in saver.alist(
                cfg,
                before={"configurable": {"thread_id": "t_list_1", "checkpoint_id": "ckpt_0003"}},
                filter={"step": 2},
            )
        ]
        assert len(before_items) == 1
        assert before_items[0].checkpoint["id"] == "ckpt_0002"

        await saver.adelete_thread("t_list_1")
        assert await saver.aget_tuple(cfg) is None
        with LocalSess() as db:
            assert db.query(LangGraphCheckpoint).count() == 0
            assert db.query(LangGraphCheckpointBlob).count() == 0
            assert db.query(LangGraphCheckpointWrite).count() == 0
    finally:
        eng.dispose()


def test_checkpoint_orm_longblob_and_utf8mb4_index_budget() -> None:
    """Verifies LONGBLOB MySQL variant and InnoDB utf8mb4 PK/index width <= 3072 bytes."""
    from sqlalchemy.dialects import mysql

    assert isinstance(
        LangGraphCheckpoint.__table__.c.checkpoint.type.dialect_impl(mysql.dialect()),
        mysql.LONGBLOB,
    )
    assert isinstance(
        LangGraphCheckpoint.__table__.c.metadata.type.dialect_impl(mysql.dialect()),
        mysql.LONGBLOB,
    )
    assert isinstance(
        LangGraphCheckpointBlob.__table__.c.blob.type.dialect_impl(mysql.dialect()),
        mysql.LONGBLOB,
    )
    assert isinstance(
        LangGraphCheckpointWrite.__table__.c.blob.type.dialect_impl(mysql.dialect()),
        mysql.LONGBLOB,
    )

    for tbl in (
        LangGraphCheckpoint.__table__,
        LangGraphCheckpointBlob.__table__,
        LangGraphCheckpointWrite.__table__,
    ):
        pk_bytes = sum(
            (col.type.length * 4 if isinstance(col.type, String) and col.type.length else 8)
            for col in tbl.primary_key.columns
        )
        assert pk_bytes <= 3072
        for idx in tbl.indexes:
            idx_bytes = sum(
                (col.type.length * 4 if isinstance(col.type, String) and col.type.length else 8)
                for col in idx.columns
            )
            assert idx_bytes <= 3072

    assert isinstance(get_checkpointer(), SQLAlchemyCheckpointSaver)


@pytest.mark.asyncio
async def test_checkpointer_circuit_breaker_bypass_and_async_redis_offload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies Redis circuit-breaker 0ms bypass, non-blocking async Redis L1 offload, and _scope_gen race guard."""
    import asyncio
    import time
    from backend.core.redis import mark_redis_unavailable, reset_redis_circuit_breaker
    from backend.graph.checkpointer import aclose_checkpointer_tasks

    db_file = tmp_path / "ckpt_async_cb.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    LocalSess = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    Base.metadata.create_all(bind=eng)
    monkeypatch.setattr(db_session_module, "SessionLocal", LocalSess)

    try:
        # 1. Shared-Redis circuit breaker open -> 0ms bypass without calling get_redis_client
        async def _unexpected_redis():
            raise AssertionError("get_redis_client should be bypassed when Redis circuit is open")

        monkeypatch.setattr("backend.core.redis.get_redis_client", _unexpected_redis)
        mark_redis_unavailable("test_offline", cooldown_seconds=30.0)

        cb_saver = SQLAlchemyCheckpointSaver(redis_cache_enabled=True)
        cfg_cb = {"configurable": {"thread_id": "t_cb_1", "checkpoint_ns": ""}}
        v1 = cb_saver.get_next_version(None, None)
        ckpt_cb = {
            "v": 1,
            "id": "ckpt_cb_001",
            "ts": "2026-12-15T00:00:01Z",
            "channel_values": {"intent": "retrieve"},
            "channel_versions": {"intent": v1},
            "versions_seen": {},
        }
        t0 = time.perf_counter()
        await cb_saver.aput(cfg_cb, ckpt_cb, {"source": "loop", "step": 1}, {"intent": v1})
        tup_cb = await cb_saver.aget_tuple({"configurable": {"thread_id": "t_cb_1"}})
        assert (time.perf_counter() - t0) < 0.2
        assert tup_cb is not None
        assert tup_cb.checkpoint["id"] == "ckpt_cb_001"
        reset_redis_circuit_breaker()

        # 2. Slow Redis + async_redis_writes=True -> aput/aget_tuple never stall + _scope_gen blocks stale write
        class _SlowAsyncRedis(_InMemoryAsyncRedis):
            async def set(self, key: str, val: str, ex: Optional[int] = None) -> bool:
                await asyncio.sleep(0.25)
                return await super().set(key, val, ex=ex)

            async def delete(self, *keys: str) -> int:
                await asyncio.sleep(0.25)
                return await super().delete(*keys)

        slow_redis = _SlowAsyncRedis()
        async_saver = SQLAlchemyCheckpointSaver(
            redis_cache_enabled=True,
            redis_ttl_seconds=120,
            redis_client_override=slow_redis,
            async_redis_writes=True,
        )
        cfg_a = {"configurable": {"thread_id": "t_async_1", "checkpoint_ns": ""}}
        va1 = async_saver.get_next_version(None, None)
        ckpt_a1 = {
            "v": 1,
            "id": "ckpt_0001",
            "ts": "2026-12-15T00:00:01Z",
            "channel_values": {"intent": "chat"},
            "channel_versions": {"intent": va1},
            "versions_seen": {},
        }
        async_saver.put(cfg_a, ckpt_a1, {"source": "loop", "step": 1}, {"intent": va1})
        # Clear dirty scope so aget_tuple hits SQLite once and schedules background warm-up
        with async_saver._lock:
            async_saver._dirty_cache_scopes.clear()

        t_get = time.perf_counter()
        got1 = await async_saver.aget_tuple({"configurable": {"thread_id": "t_async_1"}})
        assert (time.perf_counter() - t_get) < 0.15
        assert got1 is not None and got1.checkpoint["id"] == "ckpt_0001"

        # Bump scope generation via aput before slow warm-up completes; aput also returns without waiting 0.25s
        va2 = async_saver.get_next_version(va1, None)
        ckpt_a2 = {
            "v": 1,
            "id": "ckpt_0002",
            "ts": "2026-12-15T00:00:02Z",
            "channel_values": {"intent": "retrieve"},
            "channel_versions": {"intent": va2},
            "versions_seen": {},
        }
        t_put = time.perf_counter()
        await async_saver.aput(cfg_a, ckpt_a2, {"source": "loop", "step": 2}, {"intent": va2})
        assert (time.perf_counter() - t_put) < 0.15

        await aclose_checkpointer_tasks(timeout_sec=1.0)
        latest_key = async_saver._redis_latest_key("t_async_1", "")
        assert slow_redis.store.get(latest_key) != "ckpt_0001"
    finally:
        reset_redis_circuit_breaker()
        await aclose_checkpointer_tasks(timeout_sec=0.5)
        eng.dispose()


@pytest.mark.asyncio
async def test_adelete_thread_multi_ns_scan_glob_escape_and_offline_degradation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies multi-ns Redis cleanup (scan_iter, scan, DB-key fallback), glob escape, _scope_gen bump & offline safety."""
    import asyncio
    import fnmatch

    from langchain_core.runnables import RunnableConfig
    from langgraph.checkpoint.base import Checkpoint, CheckpointTuple

    from backend.core.redis import reset_redis_circuit_breaker
    from backend.graph.checkpointer import _escape_redis_glob, aclose_checkpointer_tasks

    def _redis_glob_match(key: str, pattern: str) -> bool:
        # Translate Redis backslash-escaped glob syntax into a literal-aware regex
        import re

        regex_parts: List[str] = ["^"]
        idx = 0
        while idx < len(pattern):
            ch = pattern[idx]
            if ch == "\\" and idx + 1 < len(pattern):
                regex_parts.append(re.escape(pattern[idx + 1]))
                idx += 2
            elif ch == "*":
                regex_parts.append(".*")
                idx += 1
            elif ch == "?":
                regex_parts.append(".")
                idx += 1
            else:
                regex_parts.append(re.escape(ch))
                idx += 1
        regex_parts.append(r"\Z")
        return re.match("".join(regex_parts), key) is not None

    assert _escape_redis_glob("thread*?[a]\\b") == r"thread\*\?\[a\]\\b"
    assert not fnmatch.fnmatchcase("lg:ckpt:v1:thread_other:_root:latest", "lg:ckpt:v1:thread_x:*")

    db_file = tmp_path / "multi_ns_delete.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    LocalSess = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    Base.metadata.create_all(bind=eng)
    monkeypatch.setattr(db_session_module, "SessionLocal", LocalSess)

    try:
        # 1. scan_iter multi-namespace + glob metacharacter isolation + all 3 DB tables cleared
        class _ScanIterRedis(_InMemoryAsyncRedis):
            async def scan_iter(self, match: str = "*", count: int = 200):
                for k in list(self.store.keys()):
                    if _redis_glob_match(k, match):
                        yield k

        redis_iter = _ScanIterRedis()
        saver_iter = SQLAlchemyCheckpointSaver(
            redis_cache_enabled=True,
            redis_client_override=redis_iter,
            async_redis_writes=True,
        )
        tid = "thread*"
        other_tid = "thread_other"
        for ns, cid in (("", "ckpt_root"), ("sub:1", "ckpt_s1"), ("sub:2", "ckpt_s2")):
            cfg: RunnableConfig = {"configurable": {"thread_id": tid, "checkpoint_ns": ns}}
            ver = saver_iter.get_next_version(None, None)
            ckpt: Checkpoint = {
                "v": 1,
                "id": cid,
                "ts": "2026-12-19T00:00:01Z",
                "channel_values": {"intent": f"ns_{ns}"},
                "channel_versions": {"intent": ver},
                "versions_seen": {},
                "updated_channels": None,
            }
            saved_cfg = await saver_iter.aput(cfg, ckpt, {"source": "loop", "step": 1}, {"intent": ver})
            saver_iter.put_writes(saved_cfg, [("intent", f"w_{ns}")], task_id="task_1")
            redis_iter.store[saver_iter._redis_latest_key(tid, ns)] = cid
            redis_iter.store[saver_iter._redis_item_key(tid, ns, cid)] = '{"cached": true}'

        # Seed unrelated neighbor thread that a raw unescaped glob "thread*:*" would wipe
        neighbor_latest = saver_iter._redis_latest_key(other_tid, "")
        neighbor_item = saver_iter._redis_item_key(other_tid, "", "ckpt_keep")
        redis_iter.store[neighbor_latest] = "ckpt_keep"
        redis_iter.store[neighbor_item] = '{"keep": true}'
        # Also seed a Redis-only stale namespace key
        redis_iter.store[saver_iter._redis_latest_key(tid, "sub:stale")] = "ckpt_old"

        gens_before = {ns: saver_iter._scope_gen.get((tid, ns), 0) for ns in ("", "sub:1", "sub:2")}
        await saver_iter.adelete_thread(tid)

        assert all(not k.startswith(f"lg:ckpt:v1:{tid}:") for k in redis_iter.store.keys())
        assert redis_iter.store[neighbor_latest] == "ckpt_keep"
        assert redis_iter.store[neighbor_item] == '{"keep": true}'
        for ns in ("", "sub:1", "sub:2"):
            assert saver_iter._scope_gen.get((tid, ns), 0) > gens_before[ns]

        # Ensure stale background cache write with old generation is ignored
        ver_dummy = saver_iter.get_next_version(None, None)
        cfg_s1: RunnableConfig = {"configurable": {"thread_id": tid, "checkpoint_ns": "sub:1"}}

        stale_tup = CheckpointTuple(
            config=cfg_s1,
            checkpoint={
                "v": 1,
                "id": "ckpt_s1",
                "ts": "2026-12-19T00:00:01Z",
                "channel_values": {},
                "channel_versions": {"intent": ver_dummy},
                "versions_seen": {},
                "updated_channels": None,
            },
            metadata={"source": "loop", "step": 1},
            pending_writes=[],
        )
        await saver_iter._cache_tuple_in_redis(tid, "sub:1", stale_tup, expected_gen=gens_before["sub:1"])
        assert saver_iter._redis_latest_key(tid, "sub:1") not in redis_iter.store

        with LocalSess() as db:
            assert db.query(LangGraphCheckpoint).filter(LangGraphCheckpoint.thread_id == tid).count() == 0
            assert db.query(LangGraphCheckpointBlob).filter(LangGraphCheckpointBlob.thread_id == tid).count() == 0
            assert db.query(LangGraphCheckpointWrite).filter(LangGraphCheckpointWrite.thread_id == tid).count() == 0

        # 2. scan cursor loop fallback (no scan_iter)
        class _ScanCursorRedis(_InMemoryAsyncRedis):
            def __init__(self) -> None:
                super().__init__()
                self.scan_calls = 0

            async def scan(self, cursor: int = 0, match: str = "*", count: int = 200):
                self.scan_calls += 1
                matched = sorted(k for k in self.store.keys() if _redis_glob_match(k, match))
                if cursor == 0 and len(matched) > 1:
                    return (1, matched[:1])
                return (0, matched[1:] if cursor == 1 else matched)

        redis_scan = _ScanCursorRedis()
        saver_scan = SQLAlchemyCheckpointSaver(
            redis_cache_enabled=True,
            redis_client_override=redis_scan,
            async_redis_writes=False,
        )
        scan_tid = "thread_scan_cursor"
        redis_scan.store[saver_scan._redis_latest_key(scan_tid, "")] = "c1"
        redis_scan.store[saver_scan._redis_latest_key(scan_tid, "sub:a")] = "c2"
        redis_scan.store[saver_scan._redis_item_key(scan_tid, "sub:a", "c2")] = "{}"
        await saver_scan.adelete_thread(scan_tid)
        assert redis_scan.scan_calls >= 2
        assert not any(k.startswith(f"lg:ckpt:v1:{scan_tid}:") for k in redis_scan.store.keys())

        # 3. Minimal Redis fake (no scan / no scan_iter) uses DB-collected (ns, ckpt_id) keys
        redis_minimal = _InMemoryAsyncRedis()
        saver_minimal = SQLAlchemyCheckpointSaver(
            redis_cache_enabled=True,
            redis_client_override=redis_minimal,
            async_redis_writes=False,
        )
        min_tid = "thread_minimal_db_keys"
        for ns, cid in (("", "mc_root"), ("sub:db", "mc_sub")):
            ver = saver_minimal.get_next_version(None, None)
            await saver_minimal.aput(
                {"configurable": {"thread_id": min_tid, "checkpoint_ns": ns}},
                {
                    "v": 1,
                    "id": cid,
                    "ts": "2026-12-19T00:00:02Z",
                    "channel_values": {"intent": "chat"},
                    "channel_versions": {"intent": ver},
                    "versions_seen": {},
                    "updated_channels": None,
                },
                {"source": "loop", "step": 1},
                {"intent": ver},
            )
            redis_minimal.store[saver_minimal._redis_latest_key(min_tid, ns)] = cid
            redis_minimal.store[saver_minimal._redis_item_key(min_tid, ns, cid)] = '{"ok": true}'

        await saver_minimal.adelete_thread(min_tid)
        assert not any(k.startswith(f"lg:ckpt:v1:{min_tid}:") for k in redis_minimal.store.keys())

        # 4. Offline Redis degradation never raises and keeps scopes dirty
        offline_redis = _InMemoryAsyncRedis(fail_mode=True)
        saver_offline = SQLAlchemyCheckpointSaver(
            redis_cache_enabled=True,
            redis_client_override=offline_redis,
            async_redis_writes=False,
        )
        off_tid = "thread_offline_del"
        ver_off = saver_offline.get_next_version(None, None)
        saver_offline.put(
            {"configurable": {"thread_id": off_tid, "checkpoint_ns": "sub:off"}},
            {
                "v": 1,
                "id": "off_1",
                "ts": "2026-12-19T00:00:03Z",
                "channel_values": {"intent": "chat"},
                "channel_versions": {"intent": ver_off},
                "versions_seen": {},
                "updated_channels": None,
            },
            {"source": "loop", "step": 1},
            {"intent": ver_off},
        )
        await saver_offline.adelete_thread(off_tid)
        assert (off_tid, "") in saver_offline._dirty_cache_scopes
        assert (off_tid, "sub:off") in saver_offline._dirty_cache_scopes
        await asyncio.sleep(0)
    finally:
        reset_redis_circuit_breaker()
        await aclose_checkpointer_tasks(timeout_sec=0.5)
        eng.dispose()

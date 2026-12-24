"""Unit tests for route_hard_cases ORM, all 4 hard-case signals, PII redaction, and export CLI."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from backend.api.v1.feedback import FeedbackCreateRequest, submit_feedback
from backend.core.config import settings
import backend.core.telemetry_store as ts_mod
from backend.db.session import Base
from backend.graph.routing.semantic_router import SemanticDecision
from backend.models.route_hard_case import RouteHardCase
from scripts.route_distill.export_hard_cases import export_hard_cases

rn = importlib.import_module("backend.graph.nodes.router_node")


def _make_sqlite_session_factory(tmp_path: Path):
    db_path = tmp_path / "hard_cases_test.db"
    engine = create_engine(f"sqlite:///{db_path}", future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    return engine, factory


def test_offline_testing_noop_safety() -> None:
    ts_mod.reset_test_persistence()
    queued = ts_mod.enqueue_hard_case(
        query="测试离线安全写入",
        signal_type="semantic_ambiguous_or_miss",
    )
    assert queued is False


@pytest.mark.asyncio
async def test_all_four_signals_persist_redacted_and_zero_user_id(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert not hasattr(RouteHardCase, "user_id")
    engine, factory = _make_sqlite_session_factory(tmp_path)
    ts_mod.configure_test_persistence(factory)
    monkeypatch.setattr(settings, "ROUTER_HARD_CASE_CAPTURE_ENABLED", True)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_ENABLED", True)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_SHADOW", True)
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", True)

    try:
        # Signal 1 + Signal 2: ambiguous semantic decision with head_label != Tier 2 LLM label
        ambiguous_dec = SemanticDecision(
            status="ambiguous",
            label="retrieve",
            intent="retrieve",
            tool_hint=None,
            s1=0.45,
            s2=0.40,
            margin=0.05,
            calibrated_confidence=0.45,
            top3_labels=("retrieve", "chat", "tool:create_ticket"),
            top3_zh_labels=("查询企业制度与规章", "日常对话与通用咨询", "提交报修或运维工单"),
            engine_fingerprint="fake:model:4",
            latency_ms=1.2,
            scorer="head",
            head_label="retrieve",
            head_intent="retrieve",
            head_tool_hint=None,
            head_confidence=0.45,
            head_version="v1",
        )

        async def _fake_aroute(*args: Any, **kwargs: Any) -> SemanticDecision:
            del args, kwargs
            return ambiguous_dec

        async def _fake_llm(*args: Any, **kwargs: Any) -> tuple[dict[str, Any], str]:
            del args, kwargs
            return (
                {
                    "intent": "chat",
                    "secondary_intent": "",
                    "tool_hint": None,
                    "confidence": 0.88,
                    "reason": "llm_chose_chat",
                },
                "ok",
            )

        monkeypatch.setattr(rn, "aroute_semantic", _fake_aroute)
        monkeypatch.setattr(rn, "_classify_with_llm_outcome", _fake_llm)

        pii_query = "我的手机是13812345678，邮箱alice@example.com，密钥sk-secret1234567890，帮我看看这个问题"
        out = await rn._router_node_core(
            {
                "messages": [HumanMessage(content=pii_query)],
                "metadata": {"session_id": "sess-1", "message_id": "msg-1"},
            }
        )
        assert "_hard_case_events" not in out["metadata"]

        # Signal 3: slot_clarification_cancelled
        await rn._router_node_core(
            {
                "messages": [
                    HumanMessage(content="帮我创建工单"),
                    AIMessage(content="请问故障位置是哪里？"),
                    HumanMessage(content="算了取消吧"),
                ],
                "metadata": {
                    "session_id": "sess-2",
                    "message_id": "msg-2",
                    "pending_slot_tool": "create_ticket",
                    "pending_slots": ["location"],
                    "slot_clarification_needed": True,
                },
            }
        )

        assert ts_mod.flush_telemetry_queue(timeout_sec=5.0) is True

        # Signal 4: user_thumbs_down via feedback endpoint
        with factory() as db:
            resp = await submit_feedback(
                FeedbackCreateRequest(
                    thread_id="t-fb-1",
                    message_id="msg-fb-1",
                    score=-1,
                    user_correction="应该走报销流程",
                    context_snapshot={
                        "session_id": "sess-3",
                        "intent": "chat",
                        "prompt": "联系13900001111查我的报销单sk-abcd12345678",
                    },
                ),
                db=db,
            )
            assert resp.status == "success"

        with factory() as db:
            rows = list(db.scalars(select(RouteHardCase).order_by(RouteHardCase.id)).all())

        signals = {row.signal_type for row in rows}
        assert signals == {
            "semantic_ambiguous_or_miss",
            "llm_head_disagreement",
            "slot_clarification_escape_or_cancelled",
            "user_thumbs_down",
        }
        for row in rows:
            assert "13812345678" not in row.query_redacted
            assert "alice@example.com" not in row.query_redacted
            assert "sk-secret1234567890" not in row.query_redacted
            assert "13900001111" not in row.query_redacted
            assert "sk-abcd12345678" not in row.query_redacted

        # Verify export_hard_cases exports pending records without user_id and can mark exported.
        exported = export_hard_cases(status="pending", mark_exported=True, session_factory=factory)
        assert len(exported) == 4
        assert all("user_id" not in item for item in exported)
        assert json.dumps(exported, ensure_ascii=False)
        assert export_hard_cases(status="pending", session_factory=factory) == []
        assert len(export_hard_cases(status="exported", session_factory=factory)) == 4
    finally:
        ts_mod.reset_test_persistence()
        engine.dispose()


@pytest.mark.asyncio
async def test_feedback_succeeds_when_hard_case_write_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.api.v1.feedback as fb_mod

    engine, factory = _make_sqlite_session_factory(tmp_path)
    try:
        def _boom(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("simulated hard_case DB failure")

        monkeypatch.setattr(fb_mod, "write_hard_case_sync", _boom)

        with factory() as db:
            resp = await submit_feedback(
                FeedbackCreateRequest(
                    thread_id="t-err-1",
                    message_id="msg-err-1",
                    score=-1,
                    user_correction="bad answer",
                    context_snapshot={"prompt": "需要查制度", "intent": "chat"},
                ),
                db=db,
            )
            assert resp.id >= 1
            assert resp.status == "success"
    finally:
        engine.dispose()
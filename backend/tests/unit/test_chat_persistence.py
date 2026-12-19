"""Unit tests for Chat Session and Message Persistence, REST API & WebSocket Pipeline."""

import asyncio
from datetime import datetime
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.main import app
from backend.core.security import create_access_token
from backend.core.task_manager import task_manager
from backend.db.session import Base, get_db
import backend.api.v1.chat as chat_api_module
import backend.api.v1.chat_ws as chat_ws_module
from backend.api.v1.chat_ws import (
    _ensure_session_and_record_user_message,
    _ensure_session_and_record_user_message_with_id,
    _record_assistant_message,
)
from backend.models.approval import Approval
from backend.models.chat import ChatMessage, ChatSession
from backend.models.ticket import Ticket

# Setup In-Memory SQLite Test Engine
TEST_DATABASE_URL = "sqlite:///:memory:"
test_engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


def override_get_db():
    """Dependency override for test DB session."""
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def setup_test_db(monkeypatch):
    """Create all tables in memory before each test and drop after."""
    Base.metadata.create_all(bind=test_engine)
    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(chat_ws_module, "SessionLocal", TestingSessionLocal)
    yield
    Base.metadata.drop_all(bind=test_engine)
    app.dependency_overrides.clear()


@pytest.fixture
def client():
    return TestClient(app)


def test_chat_session_and_message_orm():
    """Test ChatSession and ChatMessage ORM model creation and querying."""
    db = TestingSessionLocal()
    try:
        session = ChatSession(
            session_id="sess_test_001",
            user_id="u_emp_001",
            title="年假与差旅政策咨询",
        )
        db.add(session)
        db.commit()
        db.refresh(session)

        assert session.id is not None
        assert session.session_id == "sess_test_001"
        assert session.is_deleted is False

        msg1 = ChatMessage(
            session_id="sess_test_001",
            role="user",
            content="请问年假一年有几天？",
        )
        msg2 = ChatMessage(
            session_id="sess_test_001",
            role="assistant",
            content="根据公司规章，工作满1年享有5天带薪年假。",
            sources='["考勤休假管理办法.md"]',
        )
        db.add_all([msg1, msg2])
        db.commit()

        messages = (
            db.query(ChatMessage)
            .filter(ChatMessage.session_id == "sess_test_001")
            .order_by(ChatMessage.created_at.asc())
            .all()
        )
        assert len(messages) == 2
        assert messages[0].role == "user"
        assert messages[1].role == "assistant"
        assert "考勤休假管理办法" in messages[1].sources
    finally:
        db.close()


def test_create_session_api(client):
    """Test POST /api/v1/chat/sessions endpoint."""
    payload = {"title": "采购审批新咨询", "user_id": "u_test_user"}
    resp = client.post("/api/v1/chat/sessions", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["title"] == "采购审批新咨询"
    assert data["user_id"] == "u_test_user"
    assert data["session_id"].startswith("sess_")
    assert data["is_deleted"] is False


def test_list_and_manage_sessions_api(client):
    """Test listing, updating title and deleting chat sessions."""
    # 1. Create 2 sessions
    client.post("/api/v1/chat/sessions", json={"title": "会话A", "user_id": "u_test_list"})
    r2 = client.post("/api/v1/chat/sessions", json={"title": "会话B", "user_id": "u_test_list"})
    sess_b_id = r2.json()["session_id"]

    # 2. List sessions
    list_resp = client.get("/api/v1/chat/sessions?user_id=u_test_list")
    assert list_resp.status_code == 200
    sessions = list_resp.json()
    assert len(sessions) == 2

    # 3. Update title of Session B
    upd_resp = client.put(f"/api/v1/chat/sessions/{sess_b_id}/title", json={"title": "重命名后的会话B"})
    assert upd_resp.status_code == 200
    assert upd_resp.json()["title"] == "重命名后的会话B"

    # 4. Soft delete Session B
    del_resp = client.delete(f"/api/v1/chat/sessions/{sess_b_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["status"] == "SUCCESS"

    # 5. List again - only Session A remains
    list_resp_after = client.get("/api/v1/chat/sessions?user_id=u_test_list")
    assert len(list_resp_after.json()) == 1
    assert list_resp_after.json()[0]["title"] == "会话A"


def test_session_messages_api(client):
    """Test GET /api/v1/chat/sessions/{session_id}/messages endpoint."""
    r = client.post("/api/v1/chat/sessions", json={"title": "消息历史测试", "user_id": "u_msg_test"})
    sess_id = r.json()["session_id"]

    # Insert messages via direct DB
    db = TestingSessionLocal()
    try:
        db.add(ChatMessage(session_id=sess_id, role="user", content="问题1"))
        db.add(ChatMessage(session_id=sess_id, role="assistant", content="回答1"))
        db.commit()
    finally:
        db.close()

    # Query messages
    resp = client.get(f"/api/v1/chat/sessions/{sess_id}/messages")
    assert resp.status_code == 200
    msgs = resp.json()
    assert len(msgs) == 2
    assert msgs[0]["content"] == "问题1"
    assert msgs[1]["content"] == "回答1"

    # 404 for non-existent session
    resp_404 = client.get("/api/v1/chat/sessions/non_existent_sess/messages")
    assert resp_404.status_code == 404


def test_websocket_persistence_helper_multi_turn():
    """Test multi-turn dialog context loading and message recording helpers."""
    sess_id = "sess_ws_turn_001"
    user_id = "u_ws_tester"

    # Turn 1: User asks first question
    msgs_round1 = _ensure_session_and_record_user_message(
        session_id=sess_id,
        user_id=user_id,
        user_message="我想了解采购电脑的预算上限",
    )
    assert len(msgs_round1) == 1
    assert msgs_round1[0].content == "我想了解采购电脑的预算上限"

    # Turn 1: Assistant replies
    _record_assistant_message(
        session_id=sess_id,
        assistant_message="标准办公笔记本限额为 8000 元，大额采购需主管审批。",
        sources='["采购审批管理制度.md"]',
    )

    # Turn 2: User follows up
    msgs_round2 = _ensure_session_and_record_user_message(
        session_id=sess_id,
        user_id=user_id,
        user_message="如果是程序员申请的高配呢？",
    )
    # msgs_round2 should contain: [HumanMessage(Turn1), AIMessage(Turn1), HumanMessage(Turn2)]
    assert len(msgs_round2) == 3
    assert msgs_round2[0].content == "我想了解采购电脑的预算上限"
    assert "限额为 8000 元" in msgs_round2[1].content
    assert msgs_round2[2].content == "如果是程序员申请的高配呢？"

    # Check DB session title was auto-generated from first question
    db = TestingSessionLocal()
    try:
        session = db.query(ChatSession).filter(ChatSession.session_id == sess_id).first()
        assert session is not None
        assert "采购电脑" in session.title
        assert session.is_deleted is False
    finally:
        db.close()


def test_session_messages_same_second_stable_order(client):
    """Messages written in the same timestamp second must stay strictly ordered by (created_at, id)."""
    r = client.post("/api/v1/chat/sessions", json={"title": "排序测试", "user_id": "u_order_test"})
    sess_id = r.json()["session_id"]
    same_ts = datetime(2026, 12, 19, 10, 0, 0)

    db = TestingSessionLocal()
    try:
        for i in range(1, 6):
            role = "user" if i % 2 == 1 else "assistant"
            db.add(ChatMessage(session_id=sess_id, role=role, content=f"msg_{i}", created_at=same_ts))
        db.commit()
    finally:
        db.close()

    resp = client.get(f"/api/v1/chat/sessions/{sess_id}/messages")
    assert resp.status_code == 200
    contents = [m["content"] for m in resp.json()]
    assert contents == ["msg_1", "msg_2", "msg_3", "msg_4", "msg_5"]


def test_ensure_session_and_record_user_message_with_id_matches_db():
    """New helper returns (history, db_id) while wrapper keeps List[BaseMessage] contract."""
    sess_id = "sess_ws_id_match"
    history, db_id = _ensure_session_and_record_user_message_with_id(
        session_id=sess_id,
        user_id="u_id_test",
        user_message="第一条测试消息",
    )
    assert len(history) == 1
    assert isinstance(db_id, int) and db_id > 0

    with TestingSessionLocal() as db:
        row = db.query(ChatMessage).filter(ChatMessage.id == db_id).first()
        assert row is not None
        assert row.session_id == sess_id
        assert row.role == "user"
        assert row.content == "第一条测试消息"

    compat_history = _ensure_session_and_record_user_message(
        session_id=sess_id,
        user_id="u_id_test",
        user_message="第二条测试消息",
    )
    assert isinstance(compat_history, list)
    assert len(compat_history) == 2


def test_rewind_mid_conversation_truncates_preserves_audit_and_clears_checkpoint(client, monkeypatch):
    """Mid-conversation rewind keeps earlier title/messages, preserves Ticket/Approval, and clears checkpoint."""
    deleted_threads: list[str] = []

    class _FakeCheckpointer:
        async def adelete_thread(self, thread_id: str) -> None:
            deleted_threads.append(thread_id)

    class _FakeGraph:
        checkpointer = _FakeCheckpointer()

        def get_state(self, config):
            return SimpleNamespace(values={})

    monkeypatch.setattr(chat_api_module, "graph", _FakeGraph())

    alice_token = create_access_token({"sub": "alice_rewind", "role": "employee"})
    headers = {"Authorization": f"Bearer {alice_token}"}
    sess_resp = client.post("/api/v1/chat/sessions", json={"title": "初始首问标题"}, headers=headers)
    assert sess_resp.status_code == 200
    sess_id = sess_resp.json()["session_id"]

    db = TestingSessionLocal()
    try:
        m1 = ChatMessage(session_id=sess_id, role="user", content="问题1")
        m2 = ChatMessage(session_id=sess_id, role="assistant", content="回答1")
        m3 = ChatMessage(session_id=sess_id, role="user", content="错误的问题2")
        m4 = ChatMessage(session_id=sess_id, role="assistant", content="错误的回答2")
        db.add_all([m1, m2, m3, m4])
        db.add(
            Ticket(
                ticket_id="TK-REWIND-001",
                title="保留工单",
                description="审计表不能被会话回滚删除",
                applicant_username="alice_rewind",
            )
        )
        db.add(
            Approval(
                approval_id="AP-REWIND-001",
                thread_id=sess_id,
                item_name="MacBook Pro",
                quantity=1,
                unit_price=19999.0,
                total_price=19999.0,
                department="研发部",
                status="PENDING",
                applicant_username="alice_rewind",
            )
        )
        db.commit()
        m3_id = m3.id
    finally:
        db.close()

    resp = client.post(
        f"/api/v1/chat/sessions/{sess_id}/rewind",
        json={"message_id": f"db_msg_{m3_id}", "new_content": "改写后的第二轮问题"},
        headers=headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "SUCCESS"
    assert body["session_id"] == sess_id
    assert body["thread_id"] == sess_id
    assert body["rewound_from_message_id"] == f"db_msg_{m3_id}"
    assert body["deleted_count"] == 2
    assert body["remaining_count"] == 2
    assert body["title"] == "初始首问标题"
    assert body["checkpoint_cleared"] is True
    assert deleted_threads == [sess_id]

    with TestingSessionLocal() as db:
        remaining = (
            db.query(ChatMessage)
            .filter(ChatMessage.session_id == sess_id)
            .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
            .all()
        )
        assert [m.content for m in remaining] == ["问题1", "回答1"]
        assert db.query(Ticket).filter(Ticket.ticket_id == "TK-REWIND-001").count() == 1
        assert db.query(Approval).filter(Approval.approval_id == "AP-REWIND-001").count() == 1


def test_rewind_first_message_refreshes_title_and_defaults_when_empty(client, monkeypatch):
    """Rewinding the earliest user message updates title from new_content or resets to '新对话'."""
    class _FakeCheckpointer:
        async def adelete_thread(self, thread_id: str) -> None:
            return None

    class _FakeGraph:
        checkpointer = _FakeCheckpointer()

    monkeypatch.setattr(chat_api_module, "graph", _FakeGraph())

    sess_id = client.post("/api/v1/chat/sessions", json={"title": "旧首问", "user_id": "u_title"}).json()["session_id"]
    with TestingSessionLocal() as db:
        m1 = ChatMessage(session_id=sess_id, role="user", content="旧首问内容")
        m2 = ChatMessage(session_id=sess_id, role="assistant", content="旧回答")
        db.add_all([m1, m2])
        db.commit()
        m1_id = m1.id

    long_new = "  " + "新的首问标题内容" * 6
    resp1 = client.post(
        f"/api/v1/chat/sessions/{sess_id}/rewind",
        json={"message_id": m1_id, "new_content": long_new},
    )
    assert resp1.status_code == 200
    assert resp1.json()["title"] == long_new.strip()[:30]
    assert resp1.json()["deleted_count"] == 2
    assert resp1.json()["remaining_count"] == 0

    with TestingSessionLocal() as db:
        m3 = ChatMessage(session_id=sess_id, role="user", content="再次首问")
        db.add(m3)
        db.commit()
        m3_id = m3.id

    resp2 = client.post(
        f"/api/v1/chat/sessions/{sess_id}/rewind",
        json={"message_id": f"db_msg_{m3_id}"},
    )
    assert resp2.status_code == 200
    assert resp2.json()["title"] == "新对话"
    assert resp2.json()["deleted_count"] == 1
    assert resp2.json()["remaining_count"] == 0


@pytest.mark.asyncio
async def test_rewind_cancels_active_task_and_awaits_exit(monkeypatch):
    """rewind_chat_session cancels an active task registered in task_manager before deleting rows."""
    events: list[str] = []

    class _FakeCheckpointer:
        async def adelete_thread(self, thread_id: str) -> None:
            events.append(f"ckpt_deleted:{thread_id}")

    class _FakeGraph:
        checkpointer = _FakeCheckpointer()

    monkeypatch.setattr(chat_api_module, "graph", _FakeGraph())

    sess_id = "sess_active_abort"
    with TestingSessionLocal() as db:
        db.add(ChatSession(session_id=sess_id, user_id="u_abort", title="运行中任务"))
        msg = ChatMessage(session_id=sess_id, role="user", content="问题")
        db.add(msg)
        db.commit()
        msg_id = msg.id

    async def _slow_worker() -> None:
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            events.append("task_cancelled")
            raise

    task = asyncio.create_task(_slow_worker())
    await asyncio.sleep(0)
    task_manager.register_task(sess_id, task, request_id="req_running_01")

    try:
        with TestingSessionLocal() as db:
            res = await chat_api_module.rewind_chat_session(
                db,
                session_id=sess_id,
                message_id=f"db_msg_{msg_id}",
                new_content="修正后的问题",
            )
        assert res["task_cancelled"] is True
        assert res["checkpoint_cleared"] is True
        assert task.done()
        assert events == ["task_cancelled", f"ckpt_deleted:{sess_id}"]
    finally:
        task_manager.unregister_task(sess_id, task=task)
        if not task.done():
            task.cancel()


def test_rewind_validation_errors_and_idor_guards(client, monkeypatch):
    """Verifies 400 invalid/non-user IDs, 403 cross-user & IDOR thread mismatch, and 404 missing/cross-session."""
    class _FakeCheckpointer:
        async def adelete_thread(self, thread_id: str) -> None:
            return None

    class _FakeGraph:
        checkpointer = _FakeCheckpointer()

        def get_state(self, config):
            tid = config["configurable"]["thread_id"]
            if tid == "thread_bob_ckpt":
                return SimpleNamespace(values={"user_id": "bob", "session_id": "sess_bob"})
            if tid == "thread_other_sess":
                return SimpleNamespace(values={"user_id": "alice", "session_id": "sess_alice_2"})
            return SimpleNamespace(values={})

    monkeypatch.setattr(chat_api_module, "graph", _FakeGraph())

    alice_headers = {"Authorization": f"Bearer {create_access_token({'sub': 'alice', 'role': 'employee'})}"}
    bob_headers = {"Authorization": f"Bearer {create_access_token({'sub': 'bob', 'role': 'employee'})}"}

    alice_sess = client.post("/api/v1/chat/sessions", json={"title": "Alice"}, headers=alice_headers).json()["session_id"]
    bob_sess = client.post("/api/v1/chat/sessions", json={"title": "Bob"}, headers=bob_headers).json()["session_id"]
    deleted_sess = client.post("/api/v1/chat/sessions", json={"title": "Deleted"}, headers=alice_headers).json()["session_id"]
    client.delete(f"/api/v1/chat/sessions/{deleted_sess}", headers=alice_headers)

    with TestingSessionLocal() as db:
        a_u = ChatMessage(session_id=alice_sess, role="user", content="Alice Q")
        a_a = ChatMessage(session_id=alice_sess, role="assistant", content="Alice A")
        b_u = ChatMessage(session_id=bob_sess, role="user", content="Bob Q")
        db.add_all([a_u, a_a, b_u])
        db.commit()
        a_u_id, a_a_id, b_u_id = a_u.id, a_a.id, b_u.id

    # 400: invalid message IDs and assistant role message
    for bad_id in ("msg_u_1", 0, -1, "db_msg_01", True):
        r = client.post(
            f"/api/v1/chat/sessions/{alice_sess}/rewind",
            json={"message_id": bad_id},
            headers=alice_headers,
        )
        assert r.status_code == 400, f"expected 400 for {bad_id!r}, got {r.status_code}"

    assert (
        client.post(
            f"/api/v1/chat/sessions/{alice_sess}/rewind",
            json={"message_id": f"db_msg_{a_a_id}"},
            headers=alice_headers,
        ).status_code
        == 400
    )

    # 404: missing session, soft-deleted session, cross-session message_id
    assert (
        client.post(
            "/api/v1/chat/sessions/sess_missing/rewind",
            json={"message_id": f"db_msg_{a_u_id}"},
            headers=alice_headers,
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/chat/sessions/{deleted_sess}/rewind",
            json={"message_id": f"db_msg_{a_u_id}"},
            headers=alice_headers,
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/chat/sessions/{alice_sess}/rewind",
            json={"message_id": f"db_msg_{b_u_id}"},
            headers=alice_headers,
        ).status_code
        == 404
    )

    # 403: cross-user session rewind
    assert (
        client.post(
            f"/api/v1/chat/sessions/{alice_sess}/rewind",
            json={"message_id": f"db_msg_{a_u_id}"},
            headers=bob_headers,
        ).status_code
        == 403
    )

    # 403: IDOR thread_id pointing to Bob's DB session, Bob's checkpoint, or another session's checkpoint
    for bad_tid in (bob_sess, "thread_bob_ckpt", "thread_other_sess"):
        assert (
            client.post(
                f"/api/v1/chat/sessions/{alice_sess}/rewind",
                json={"message_id": f"db_msg_{a_u_id}", "thread_id": bad_tid},
                headers=alice_headers,
            ).status_code
            == 403
        )

    # Confirm zero messages were truncated after all rejected requests
    with TestingSessionLocal() as db:
        assert db.query(ChatMessage).filter(ChatMessage.session_id == alice_sess).count() == 2
        assert db.query(ChatMessage).filter(ChatMessage.session_id == bob_sess).count() == 1


@pytest.mark.asyncio
async def test_rewind_rest_with_real_sqlalchemy_checkpointer_no_deadlock(client, monkeypatch):
    """REST /rewind with real SQLAlchemyCheckpointSaver on StaticPool finishes cleanly and wipes all 3 LG tables."""
    from langchain_core.runnables import RunnableConfig
    from langgraph.checkpoint.base import Checkpoint

    import backend.db.session as db_session_module
    from backend.graph.checkpointer import SQLAlchemyCheckpointSaver
    from backend.models.checkpoint import (
        LangGraphCheckpoint,
        LangGraphCheckpointBlob,
        LangGraphCheckpointWrite,
    )

    monkeypatch.setattr(db_session_module, "SessionLocal", TestingSessionLocal)
    saver = SQLAlchemyCheckpointSaver(redis_cache_enabled=False)

    class _RealSaverGraph:
        checkpointer = saver

        def get_state(self, config):
            tup = saver.get_tuple(config)
            if tup is None:
                return SimpleNamespace(values={})
            return SimpleNamespace(values=tup.checkpoint.get("channel_values", {}))

    monkeypatch.setattr(chat_api_module, "graph", _RealSaverGraph())

    alice_headers = {"Authorization": f"Bearer {create_access_token({'sub': 'alice_real', 'role': 'employee'})}"}
    sess_id = client.post(
        "/api/v1/chat/sessions", json={"title": "真实检查点回滚"}, headers=alice_headers
    ).json()["session_id"]
    thread_id = f"thread_separate_{sess_id}"

    with TestingSessionLocal() as db:
        m1 = ChatMessage(session_id=sess_id, role="user", content="第一问")
        m2 = ChatMessage(session_id=sess_id, role="assistant", content="第一答")
        db.add_all([m1, m2])
        db.commit()
        m1_id = m1.id

    for ns, cid in (("", "ckpt_rest_root"), ("sub:1", "ckpt_rest_sub")):
        ver = saver.get_next_version(None, None)
        cfg: RunnableConfig = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ns}}
        ckpt: Checkpoint = {
            "v": 1,
            "id": cid,
            "ts": "2026-12-19T12:00:00Z",
            "channel_values": {
                "intent": "chat",
                "user_id": "alice_real",
                "session_id": sess_id,
            },
            "channel_versions": {"intent": ver},
            "versions_seen": {},
            "updated_channels": None,
        }
        saved_cfg = await saver.aput(cfg, ckpt, {"source": "loop", "step": 1}, {"intent": ver})
        saver.put_writes(saved_cfg, [("intent", "draft")], task_id="task_rest")

    def _call_rest():
        return client.post(
            f"/api/v1/chat/sessions/{sess_id}/rewind",
            json={
                "message_id": f"db_msg_{m1_id}",
                "thread_id": thread_id,
                "new_content": "修改后的首问",
            },
            headers=alice_headers,
        )

    resp = await asyncio.wait_for(asyncio.to_thread(_call_rest), timeout=2.0)
    assert resp.status_code == 200
    body = resp.json()
    assert body["checkpoint_cleared"] is True
    assert body["deleted_count"] == 2
    assert body["remaining_count"] == 0
    assert body["title"] == "修改后的首问"

    with TestingSessionLocal() as db:
        assert db.query(LangGraphCheckpoint).filter(LangGraphCheckpoint.thread_id == thread_id).count() == 0
        assert db.query(LangGraphCheckpointBlob).filter(LangGraphCheckpointBlob.thread_id == thread_id).count() == 0
        assert db.query(LangGraphCheckpointWrite).filter(LangGraphCheckpointWrite.thread_id == thread_id).count() == 0

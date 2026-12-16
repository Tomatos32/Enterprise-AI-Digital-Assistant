"""Unit Tests for WebSocket Duplex Streaming Channel & Real-time Event Push."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.main import app
from backend.db.session import Base, get_db
import backend.db.session as db_session_module
import backend.graph.nodes.approval_node as approval_node_module
import backend.api.v1.approval as approval_api_module
import backend.tools.impl.purchase_tools as purchase_tools_module

# Setup In-Memory SQLite Test Engine with StaticPool
SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"
engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def override_get_db():
    """Dependency override for test DB session."""
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def setup_test_database():
    """Creates database tables before each test and monkeypatches SessionLocal across modules."""
    Base.metadata.create_all(bind=engine)
    db_session_module.SessionLocal = TestingSessionLocal
    approval_node_module.SessionLocal = TestingSessionLocal
    approval_api_module.SessionLocal = TestingSessionLocal
    purchase_tools_module.SessionLocal = TestingSessionLocal
    app.dependency_overrides[get_db] = override_get_db
    db = TestingSessionLocal()
    yield db
    db.close()
    Base.metadata.drop_all(bind=engine)


client = TestClient(app)


def test_websocket_connect_and_handshake():
    """Tests WebSocket connection handshake and invalid JSON handling."""
    with client.websocket_connect("/api/v1/ws/chat/client_test_001") as websocket:
        # Send invalid JSON string
        websocket.send_text("Invalid Raw String")
        data = websocket.receive_json()
        assert data["type"] == "error"
        assert data["message"] == "Invalid JSON format"


def test_websocket_chat_streaming_flow():
    """Tests WebSocket duplex chat streaming flow (start -> node_start -> complete)."""
    with client.websocket_connect("/api/v1/ws/chat/client_test_002") as websocket:
        payload = {
            "message": "查询报销SOP标准操作流程与流程门禁",
            "thread_id": "thread_ws_test_002",
            "user_id": "u_ws_test",
            "session_id": "s_ws_test"
        }
        websocket.send_json(payload)

        # 1. Receive Start Handshake Response
        start_frame = websocket.receive_json()
        assert start_frame["type"] == "start"
        assert start_frame["thread_id"] == "thread_ws_test_002"
        assert start_frame["status"] == "PROCESSING"

        received_types = []
        tokens = []
        complete_frame = None

        # Read frames until 'complete' or timeout (streaming tokens can be thousands of frames with deep reasoning)
        for _ in range(10000):
            try:
                frame = websocket.receive_json()
                frame_type = frame.get("type")
                received_types.append(frame_type)

                if frame_type == "token":
                    tokens.append(frame.get("content", ""))
                elif frame_type == "complete":
                    complete_frame = frame
                    break
            except Exception:
                break

        assert "node_start" in received_types
        assert "complete" in received_types
        assert complete_frame is not None
        assert len(tokens) > 0 or len(complete_frame.get("final_answer", "")) > 0


def test_websocket_approval_interrupt_event():
    """Tests WebSocket streaming pushing 'interrupt' frame when high-value purchase triggers approval."""
    with client.websocket_connect("/api/v1/ws/chat/client_test_003") as websocket:
        payload = {
            "message": "申请大额设备采购：MacBook Pro 16 1台，单价 22999 元",
            "thread_id": "thread_ws_test_003",
            "user_id": "u_ws_test",
            "session_id": "s_ws_test",
            "metadata": {
                "override_intent": "approval",
                "purchase_args": {
                    "item_name": "MacBook Pro 16",
                    "quantity": 1,
                    "unit_price": 22999.0,
                    "department": "研发部",
                    "reason": "AI 高配置开发"
                }
            }
        }
        websocket.send_json(payload)

        start_frame = websocket.receive_json()
        assert start_frame["type"] == "start"

        received_types = []
        interrupt_frame = None

        for _ in range(30):
            try:
                frame = websocket.receive_json()
                frame_type = frame.get("type")
                received_types.append(frame_type)

                if frame_type == "interrupt":
                    interrupt_frame = frame
                    break
                elif frame_type == "complete":
                    break
            except Exception:
                break

        assert "interrupt" in received_types
        assert interrupt_frame is not None
        assert interrupt_frame["approval_data"]["total_price"] == 22999.0
        assert interrupt_frame["approval_data"]["item_name"] == "MacBook Pro 16"


def test_streaming_answer_tag_filter_split_chunks_and_zero_ttft_delay():
    """Verifies split-chunk tag removal, zero buffering on normal tokens, and bracket preservation."""
    from backend.api.v1.chat_ws import StreamingAnswerTagFilter

    f = StreamingAnswerTagFilter()
    # Zero extra delay on ordinary text
    assert f.feed("一线") == "一线"
    assert f.feed("城市住宿上限 600 元。") == "城市住宿上限 600 元。"
    assert f.flush() == ""

    # Split [RAG Answer]: + trailing 【依据制度】 line
    f.reset()
    parts = [f.feed(c) for c in ["[", "RAG ", "Ans", "wer]: ", "差旅标准为 600 元。", "\n\n【依据", "制度】：《04.md》"]]
    parts.append(f.flush())
    assert "".join(parts).strip() == "差旅标准为 600 元。"

    # Numbered prefix before [Tool Answer]:
    f.reset()
    num_parts = [f.feed(c) for c in ["2.", " [Tool ", "Answer]: ", "已为您提交申请，", "请在「工单中心」查看进度。"]]
    num_parts.append(f.flush())
    assert "".join(num_parts) == "2. 已为您提交申请，请在「工单中心」查看进度。"

    # Non-tag bracketed values and '< 4小时' remain intact
    f.reset()
    safe_parts = [f.feed(c) for c in ["报销金额 ", "[", "100元]", " 与 [重要] 提示，响应 < 4小时。"]]
    safe_parts.append(f.flush())
    assert "".join(safe_parts) == "报销金额 [100元] 与 [重要] 提示，响应 < 4小时。"


@pytest.mark.asyncio
async def test_ws_process_stream_strips_split_tags_and_forwards_answer_kind(monkeypatch):
    """Verifies process_ws_chat_stream filters split tags from tokens and emits clean complete frame."""
    import json
    from types import SimpleNamespace
    from langchain_core.messages import AIMessage, AIMessageChunk
    from starlette.websockets import WebSocketState
    import backend.api.v1.chat_ws as chat_ws_module
    from backend.api.v1.chat_ws import process_ws_chat_stream

    class _FakeWS:
        def __init__(self) -> None:
            self.client_state = WebSocketState.CONNECTED
            self.sent: list[dict] = []

        async def send_text(self, text: str) -> None:
            self.sent.append(json.loads(text))

    class _SplitTagGraph:
        async def astream_events(self, initial_state, config, version="v2"):
            for tok in ["[", "RAG ", "Answer]: ", "一线城市", "住宿上限 600 元。", "\n【依据", "制度】：《04.md》"]:
                yield {
                    "event": "on_chat_model_stream",
                    "name": "LocalEnterpriseChatModel",
                    "metadata": {"langgraph_node": "generate"},
                    "tags": [],
                    "data": {"chunk": AIMessageChunk(content=tok)},
                }

        def get_state(self, config):
            return SimpleNamespace(
                next=(),
                tasks=[],
                values={
                    "messages": [AIMessage(content="[RAG Answer]: 一线城市住宿上限 600 元。\n【依据制度】：《04.md》")],
                    "context": [],
                    "intent": "retrieve",
                    "current_step": "completed",
                    "metadata": {"answer_kind": "rag"},
                },
            )

    monkeypatch.setattr(chat_ws_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(chat_ws_module, "graph", _SplitTagGraph())
    ws = _FakeWS()
    await process_ws_chat_stream(
        ws,  # type: ignore[arg-type]
        "client_tag_strip",
        {"message": "一线城市住宿标准", "session_id": "sess_tag_strip", "thread_id": "t_tag_strip"},
    )

    streamed = "".join(p["content"] for p in ws.sent if p.get("type") == "token")
    completes = [p for p in ws.sent if p.get("type") == "complete"]
    assert len(completes) == 1
    assert "[RAG Answer]" not in streamed
    assert "【依据制度】" not in streamed
    assert "一线城市住宿上限 600 元。" in streamed
    assert completes[0]["final_answer"] == "一线城市住宿上限 600 元。"
    assert completes[0]["answer_kind"] == "rag"


@pytest.mark.asyncio
async def test_ws_early_start_skips_pre_stream_get_state_and_flushes_on_generate_end(monkeypatch):
    """Verifies zero pre-stream _get_graph_state(), early start, and immediate flush on generate on_chain_end."""
    import asyncio
    import json
    import time
    from types import SimpleNamespace
    from langchain_core.messages import AIMessage, AIMessageChunk
    from langgraph.checkpoint.memory import MemorySaver
    from starlette.websockets import WebSocketState
    import backend.api.v1.chat_ws as chat_ws_module
    from backend.api.v1.chat_ws import process_ws_chat_stream

    class _FakeWS:
        def __init__(self) -> None:
            self.client_state = WebSocketState.CONNECTED
            self.sent: list[tuple[float, dict]] = []

        async def send_text(self, text: str) -> None:
            self.sent.append((time.perf_counter(), json.loads(text)))

    stream_started_at = 0.0
    post_generate_sleep_done_at = 0.0

    class _TimingGraph:
        def __init__(self) -> None:
            self.checkpointer = MemorySaver()
            self.seen_messages_count: list[int] = []
            self.get_state_calls = 0

        async def astream_events(self, initial_state, config, version="v2"):
            nonlocal stream_started_at, post_generate_sleep_done_at
            stream_started_at = time.perf_counter()
            self.seen_messages_count.append(len(initial_state.get("messages", [])))
            yield {"event": "on_chain_start", "name": "generate", "metadata": {}, "tags": [], "data": {}}
            for tok in ["您好，", "联系 13812345678，", "标准为 600 元。"]:
                yield {
                    "event": "on_chat_model_stream",
                    "name": "LocalEnterpriseChatModel",
                    "metadata": {"langgraph_node": "generate"},
                    "tags": [],
                    "data": {"chunk": AIMessageChunk(content=tok)},
                }
            yield {"event": "on_chain_end", "name": "generate", "metadata": {}, "tags": [], "data": {}}
            # Simulate post-generate checkpointer / persistence delay
            await asyncio.sleep(0.25)
            post_generate_sleep_done_at = time.perf_counter()

        def get_state(self, config):
            self.get_state_calls += 1
            return SimpleNamespace(
                next=(),
                tasks=[],
                values={
                    "messages": [AIMessage(content="您好，联系 13812345678，标准为 600 元。")],
                    "context": [],
                    "intent": "retrieve",
                    "current_step": "completed",
                    "metadata": {"answer_kind": "rag"},
                },
            )

    timing_graph = _TimingGraph()
    monkeypatch.setattr(chat_ws_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(chat_ws_module, "graph", timing_graph)

    # Turn 1: zero _get_graph_state calls before astream_events; tokens flush BEFORE post-generate 0.25s delay
    ws1 = _FakeWS()
    await process_ws_chat_stream(
        ws1,  # type: ignore[arg-type]
        "client_early_1",
        {"message": "差旅住宿标准", "session_id": "sess_early_1", "thread_id": "t_early_1"},
    )
    assert timing_graph.get_state_calls == 1  # Post-stream snapshot ONLY
    assert timing_graph.seen_messages_count == [1]

    frames1 = [p for _, p in ws1.sent]
    assert frames1[0]["type"] == "start"
    assert frames1[-1]["type"] == "complete"
    token_entries = [(ts, p["content"]) for ts, p in ws1.sent if p.get("type") == "token"]
    combined_tokens = "".join(txt for _, txt in token_entries)
    assert combined_tokens == "您好，联系 138****5678，标准为 600 元。"
    assert "13812345678" not in combined_tokens
    # All tokens (including trailing "600 元。") flushed at on_chain_end("generate") BEFORE post-generate sleep finished
    assert all(ts < post_generate_sleep_done_at - 0.1 for ts, _ in token_entries)

    # Turn 2 with populated MemorySaver checkpoint -> _has_existing_thread_checkpoint passes only current turn message
    timing_graph.checkpointer.storage["t_early_1"][""]["ckpt_1"] = {}  # type: ignore[index]
    ws2 = _FakeWS()
    await process_ws_chat_stream(
        ws2,  # type: ignore[arg-type]
        "client_early_2",
        {"message": "二线城市呢", "session_id": "sess_early_1", "thread_id": "t_early_1"},
    )
    assert timing_graph.get_state_calls == 2  # Still 0 pre-stream + 1 post-stream
    assert timing_graph.seen_messages_count[-1] == 1


@pytest.mark.asyncio
async def test_ws_thought_steps_concise_copy_and_no_confidence_leak(monkeypatch):
    """Verifies WS thought steps use concise natural copy with zero confidence/jargon leaks."""
    import json
    from types import SimpleNamespace
    from langchain_core.messages import AIMessage, AIMessageChunk
    from starlette.websockets import WebSocketState
    import backend.api.v1.chat_ws as chat_ws_module
    from backend.api.v1.chat_ws import process_ws_chat_stream
    from backend.models.chat import ChatMessage

    class _FakeWS:
        def __init__(self) -> None:
            self.client_state = WebSocketState.CONNECTED
            self.sent: list[dict] = []

        async def send_text(self, text: str) -> None:
            self.sent.append(json.loads(text))

    retrieve_context = [
        {
            "content": "一线城市差旅住宿标准上限为 600 元/晚。",
            "metadata": {
                "source_file": "04_FINANCE_TRAVEL.md",
                "rerank_score": 0.9231,
                "score": 0.8842,
            },
        }
    ]

    class _ConciseStepsGraph:
        async def astream_events(self, initial_state, config, version="v2"):
            yield {"event": "on_chain_start", "name": "router", "metadata": {}, "tags": [], "data": {}}
            yield {"event": "on_chain_start", "name": "retrieve", "metadata": {}, "tags": [], "data": {}}
            yield {
                "event": "on_chain_end",
                "name": "retrieve",
                "metadata": {},
                "tags": [],
                "data": {
                    "output": {
                        "context": retrieve_context,
                        "metadata": {"retrieval_retried": True},
                    }
                },
            }
            yield {"event": "on_chain_start", "name": "generate", "metadata": {}, "tags": [], "data": {}}
            yield {
                "event": "on_chat_model_stream",
                "name": "LocalEnterpriseChatModel",
                "metadata": {"langgraph_node": "generate"},
                "tags": [],
                "data": {"chunk": AIMessageChunk(content="一线城市住宿上限为 600 元。")},
            }
            yield {"event": "on_chain_end", "name": "generate", "metadata": {}, "tags": [], "data": {}}

        def get_state(self, config):
            return SimpleNamespace(
                next=(),
                tasks=[],
                values={
                    "messages": [AIMessage(content="一线城市住宿上限为 600 元。")],
                    "context": retrieve_context,
                    "intent": "retrieve",
                    "current_step": "completed",
                    "metadata": {"answer_kind": "rag"},
                },
            )

    class _FallbackAndActionNodesGraph:
        async def astream_events(self, initial_state, config, version="v2"):
            for node_name in ("agent", "tool", "approval", "ticket_confirm"):
                yield {"event": "on_chain_start", "name": node_name, "metadata": {}, "tags": [], "data": {}}
            yield {
                "event": "on_chain_end",
                "name": "retrieve",
                "metadata": {},
                "tags": [],
                "data": {
                    "output": {
                        "context": [{"content": "通用制度条款。", "metadata": {"rerank_score": 0.9125}}],
                        "metadata": {},
                    }
                },
            }
            yield {"event": "on_chain_start", "name": "generate", "metadata": {}, "tags": [], "data": {}}
            yield {
                "event": "on_chat_model_stream",
                "name": "LocalEnterpriseChatModel",
                "metadata": {"langgraph_node": "generate"},
                "tags": [],
                "data": {"chunk": AIMessageChunk(content="已为您办理。")},
            }
            yield {"event": "on_chain_end", "name": "generate", "metadata": {}, "tags": [], "data": {}}

        def get_state(self, config):
            return SimpleNamespace(
                next=(),
                tasks=[],
                values={
                    "messages": [AIMessage(content="已为您办理。")],
                    "context": [],
                    "intent": "tool",
                    "current_step": "completed",
                    "metadata": {"answer_kind": "tool"},
                },
            )

    monkeypatch.setattr(chat_ws_module, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(chat_ws_module, "graph", _ConciseStepsGraph())

    ws1 = _FakeWS()
    await process_ws_chat_stream(
        ws1,  # type: ignore[arg-type]
        "client_concise_1",
        {"message": "一线城市出差住宿标准是多少？", "session_id": "sess_concise_1", "thread_id": "t_concise_1"},
    )

    node_titles = {p["node"]: p["title"] for p in ws1.sent if p.get("type") == "node_start"}
    assert node_titles == {
        "router": "理解问题",
        "retrieve": "查阅制度",
        "generate": "组织回复",
    }
    thought_steps = [p for p in ws1.sent if p.get("type") == "thought_step"]
    assert [(p["step"], p["title"]) for p in thought_steps] == [
        ("rerank_retry", "补充查阅"),
        ("rerank", "参考《04_FINANCE_TRAVEL.md》"),
    ]

    non_source_frames_text = json.dumps(
        [p for p in ws1.sent if p.get("type") != "sources"],
        ensure_ascii=False,
    )
    all_frames_text = json.dumps(ws1.sent, ensure_ascii=False)
    forbidden_tokens = [
        "0.9231",
        "0.8842",
        "置信度",
        "意图理解与业务范畴分析",
        "调取企业规章与制度知识库",
        "语义重排并匹配核心条款",
        "扩展检索关键词并再次核验制度条款",
        "规划多步协同与工具调度",
        "核验业务系统实时数据",
        "生成人机协同审批确认单据",
        "依据核验条款组织回复建议",
        "正在执行",
        "节点",
    ]
    for token in forbidden_tokens:
        if token in ("0.9231", "0.8842"):
            assert token not in non_source_frames_text
        else:
            assert token not in all_frames_text

    with TestingSessionLocal() as db:
        saved_msg = (
            db.query(ChatMessage)
            .filter(ChatMessage.session_id == "sess_concise_1", ChatMessage.role == "assistant")
            .order_by(ChatMessage.id.desc())
            .first()
        )
        assert saved_msg is not None
        assert saved_msg.thought_steps is not None
        persisted_steps = json.loads(saved_msg.thought_steps)
        assert persisted_steps == [
            "理解问题",
            "查阅制度",
            "补充查阅",
            "参考《04_FINANCE_TRAVEL.md》",
            "组织回复",
        ]
        for token in forbidden_tokens:
            assert token not in saved_msg.thought_steps

    monkeypatch.setattr(chat_ws_module, "graph", _FallbackAndActionNodesGraph())
    ws2 = _FakeWS()
    await process_ws_chat_stream(
        ws2,  # type: ignore[arg-type]
        "client_concise_2",
        {"message": "帮我提交设备采购并走审批", "session_id": "sess_concise_2", "thread_id": "t_concise_2"},
    )
    node_titles_2 = {p["node"]: p["title"] for p in ws2.sent if p.get("type") == "node_start"}
    assert node_titles_2 == {
        "agent": "拆解任务",
        "tool": "查询数据",
        "approval": "准备审批",
        "ticket_confirm": "整理工单",
        "generate": "组织回复",
    }
    rerank_steps_2 = [p for p in ws2.sent if p.get("type") == "thought_step" and p.get("step") == "rerank"]
    assert len(rerank_steps_2) == 1
    assert rerank_steps_2[0]["title"] == "参考《企业制度》"
    non_source_frames_text_2 = json.dumps(
        [p for p in ws2.sent if p.get("type") != "sources"],
        ensure_ascii=False,
    )
    assert "0.9125" not in non_source_frames_text_2
    assert "置信度" not in non_source_frames_text_2

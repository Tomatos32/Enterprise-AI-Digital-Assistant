"""Unit & Integration Tests for Issue-0104 (Two-Level Tool Retrieval & Binding)."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any, Dict, List, Sequence

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

import backend.api.v1.chat_ws as chat_ws_module
import backend.rag.embeddings as embeddings_mod
import backend.tools.tool_index as tool_index_mod
from backend.graph.routing.embedding_index import clear_embedding_index_cache
from backend.tools.registry import VALID_RISK_LEVELS, registry
from backend.tools.tool_index import aretrieve_tools

agent_node_module = importlib.import_module("backend.graph.nodes.agent_node")

_DATASET_PATH = Path(__file__).resolve().parents[3] / "benchmark" / "agent-eval-dataset.json"
_CAT_TO_DOMAIN = {
    "HR": "hr",
    "IT_Ops": "it",
    "Finance": "finance",
    "Procurement": "procurement",
    "Security": "security",
    "CS": "cs",
}


def test_registry_all_16_tools_annotated_and_sorted() -> None:
    names = registry.list_tool_names()
    assert len(names) == 16
    assert names == sorted(names)

    risk_counts = {"read": 0, "write": 0, "destructive": 0}
    for name in names:
        meta = registry.get_tool_meta(name)
        assert meta is not None
        assert meta["domain"]
        assert meta["risk_level"] in VALID_RISK_LEVELS
        risk_counts[meta["risk_level"]] += 1
        assert 3 <= len(meta["examples"]) <= 5

    assert risk_counts == {"read": 3, "write": 10, "destructive": 3}
    p_meta = registry.get_tool_meta("create_purchase")
    assert p_meta is not None and p_meta["approval_policy"] is not None
    assert p_meta["approval_policy"].field == "total_price"
    assert p_meta["approval_policy"].op == ">"
    assert p_meta["approval_policy"].threshold == 5000.0
    assert p_meta["approval_policy"].route == "approval"


def test_registry_get_openai_tools_names_filter_and_stable_order() -> None:
    all_tools = registry.get_openai_tools()
    all_names = [t["function"]["name"] for t in all_tools]
    assert len(all_names) == 16
    assert all_names == sorted(all_names)

    subset = registry.get_openai_tools(names=["send_email", "apply_leave", "nonexistent", "apply_leave"])
    subset_names = [t["function"]["name"] for t in subset]
    assert subset_names == ["apply_leave", "send_email"]

    empty = registry.get_openai_tools(names=[])
    assert empty == []


@pytest.mark.asyncio
async def test_retrieve_disabled_and_min_tools_bypass_zero_embedding_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: List[str] = []

    async def _spy_build(*args: Any, **kwargs: Any) -> Any:
        calls.append("build")
        raise AssertionError("Embedding index should not be called")

    async def _spy_embed(*args: Any, **kwargs: Any) -> Any:
        calls.append("embed")
        raise AssertionError("Embedding call should not be triggered")

    monkeypatch.setattr(tool_index_mod, "abuild_or_get_embedding_index", _spy_build)
    monkeypatch.setattr(embeddings_mod, "aget_embedding", _spy_embed)

    res_disabled = await aretrieve_tools("查库存", enabled=False)
    assert res_disabled.mode == "disabled"
    assert res_disabled.used_level2 is False
    assert res_disabled.total_registered == 16
    assert len(res_disabled.tool_names) == 16
    assert list(res_disabled.tool_names) == sorted(res_disabled.tool_names)
    assert calls == []

    # MIN_TOOLS bypass when min_tools > total_registered
    res_bypass = await aretrieve_tools("查库存", enabled=True, k=6, min_tools=20)
    assert res_bypass.mode == "fallback_all"
    assert res_bypass.used_level2 is False
    assert len(res_bypass.tool_names) == 16
    assert calls == []

    # Domain subset <= K also bypasses Level-2 with zero embedding calls
    res_domain = await aretrieve_tools(
        "请年假",
        domain="hr",
        tool_hint="create_purchase",
        called_tools=["query_inventory", "unknown_tool"],
        enabled=True,
        k=6,
        min_tools=12,
    )
    assert res_domain.mode == "domain"
    assert res_domain.used_level2 is False
    assert res_domain.domain == "hr"
    assert "apply_leave" in res_domain.tool_names
    assert "query_employee" in res_domain.tool_names
    assert "search_knowledge_base" in res_domain.tool_names
    assert "send_email" in res_domain.tool_names
    # Pinned hint + called_tools retained, unknown excluded, sorted
    assert "create_purchase" in res_domain.tool_names
    assert "query_inventory" in res_domain.tool_names
    assert "unknown_tool" not in res_domain.tool_names
    assert list(res_domain.tool_names) == sorted(res_domain.tool_names)
    assert calls == []


@pytest.mark.asyncio
async def test_retrieve_level2_embedding_stable_order_pinning_and_distinct_cache_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_embedding_index_cache()
    captured_shas: List[str] = []

    def _deterministic_vec(text: str) -> List[float]:
        # Simple 4-dim orthogonal projection for deterministic offline testing
        t = (text or "").lower()
        v0 = 1.0 if any(w in t for w in ("采购", "purchase", "机械键盘", "显示器", "下单")) else 0.05
        v1 = 1.0 if any(w in t for w in ("报销", "reimbursement", "高铁", "发票")) else 0.05
        v2 = 1.0 if any(w in t for w in ("库存", "inventory", "MacBook".lower())) else 0.05
        v3 = 1.0 if any(w in t for w in ("请假", "年假", "leave")) else 0.05
        return [v0, v1, v2, v3]

    async def _fake_batch(texts: Sequence[str], dim: Any = None) -> List[List[float]]:
        return [_deterministic_vec(t) for t in texts]

    async def _fake_single(text: str, dim: Any = None) -> List[float]:
        return _deterministic_vec(text)

    monkeypatch.setattr(
        embeddings_mod,
        "get_embedding_engine_info",
        lambda: {"provider": "test_stub", "model": "stub-4d", "dimension": 4, "fingerprint": "test_stub:stub-4d:4"},
    )
    monkeypatch.setattr(embeddings_mod, "aget_embeddings_batch", _fake_batch)
    monkeypatch.setattr(embeddings_mod, "aget_embedding", _fake_single)

    orig_build = tool_index_mod.abuild_or_get_embedding_index

    async def _spy_build(label_texts: Any, *, content_sha256: str, **kwargs: Any) -> Any:
        captured_shas.append(content_sha256)
        return await orig_build(label_texts, content_sha256=content_sha256, **kwargs)

    monkeypatch.setattr(tool_index_mod, "abuild_or_get_embedding_index", _spy_build)

    res = await aretrieve_tools(
        "帮我采购2台机械键盘",
        prev_user_turn="部门预算充足",
        called_tools=["query_employee"],
        tool_hint="send_email",
        enabled=True,
        k=4,
        min_tools=12,
    )
    assert res.mode == "embedding"
    assert res.used_level2 is True
    assert "create_purchase" in res.tool_names
    assert "query_employee" in res.tool_names
    assert "send_email" in res.tool_names
    assert list(res.tool_names) == sorted(res.tool_names)
    assert len(captured_shas) == 1

    # Confirm cache key differs from raw sha without tool_index_v1 prefix
    import hashlib

    raw_sha = hashlib.sha256(
        json.dumps(tool_index_mod._build_label_texts(registry.list_tool_names()), sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    assert captured_shas[0] != raw_sha
    clear_embedding_index_cache()


@pytest.mark.asyncio
async def test_retrieve_level2_fail_open_on_none_or_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _return_none(*args: Any, **kwargs: Any) -> Any:
        return None

    monkeypatch.setattr(tool_index_mod, "abuild_or_get_embedding_index", _return_none)
    res_none = await aretrieve_tools("查库存", enabled=True, k=4, min_tools=12)
    assert res_none.mode == "fallback_all"
    assert res_none.used_level2 is False
    assert len(res_none.tool_names) == 16

    async def _raise_err(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("embedding service unreachable")

    monkeypatch.setattr(tool_index_mod, "abuild_or_get_embedding_index", _raise_err)
    res_err = await aretrieve_tools("请年假", domain="hr", enabled=True, k=3, min_tools=12)
    assert res_err.mode == "domain"
    assert res_err.used_level2 is False
    assert "apply_leave" in res_err.tool_names
    assert "search_knowledge_base" in res_err.tool_names


@pytest.mark.asyncio
async def test_dev_split_gold_recall_with_domain_and_hint() -> None:
    raw = json.loads(_DATASET_PATH.read_text(encoding="utf-8"))
    dev_samples = [s for s in raw["samples"] if s.get("split") == "dev"]
    assert dev_samples, "Expected dev split samples"

    total = 0
    hits = 0
    for sample in dev_samples:
        assert sample.get("split") == "dev"
        domain = _CAT_TO_DOMAIN.get(str(sample.get("category") or ""), "")
        prev = ""
        for turn in sample.get("turns") or []:
            user_text = str(turn.get("user") or "")
            exp = turn.get("expect") or {}
            gold = str(exp.get("tool_hint") or "").strip()
            if gold:
                total += 1
                res = await aretrieve_tools(
                    user_text,
                    prev_user_turn=prev,
                    domain=domain,
                    tool_hint=gold,
                    enabled=True,
                    k=6,
                    min_tools=12,
                )
                if gold in res.tool_names:
                    hits += 1
                assert list(res.tool_names) == sorted(res.tool_names)
            prev = user_text

    assert total > 0
    assert hits / total >= 0.99


@pytest.mark.asyncio
async def test_agent_node_binds_retrieved_subset_and_strips_ws_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bound_tool_lists: List[List[str]] = []

    class _FakeLLM:
        def bind_tools(self, tools: List[Dict[str, Any]]) -> "_FakeLLM":
            bound_tool_lists.append([t["function"]["name"] for t in tools])
            return self

        async def ainvoke(self, messages: Any, config: Any = None) -> AIMessage:
            return AIMessage(content="已完成查询。")

    monkeypatch.setattr(agent_node_module, "get_agent_llm", lambda **_: _FakeLLM())

    captured_kwargs: Dict[str, Any] = {}

    async def _fake_retrieve(query: str, **kwargs: Any) -> Any:
        captured_kwargs["query"] = query
        captured_kwargs.update(kwargs)
        return tool_index_mod.ToolRetrievalResult(
            tool_names=("apply_leave", "query_employee", "search_knowledge_base"),
            mode="domain",
            domain="hr",
            used_level2=False,
            total_registered=16,
        )

    monkeypatch.setattr(agent_node_module, "aretrieve_tools", _fake_retrieve)

    state = {
        "messages": [
            HumanMessage(content="我先查一下张伟邮箱"),
            AIMessage(content="", tool_calls=[{"name": "query_employee", "args": {"name": "张伟"}, "id": "c1", "type": "tool_call"}]),
            ToolMessage(content='{"status":"SUCCESS"}', tool_call_id="c1", name="query_employee"),
            HumanMessage(content="顺便请2天年假"),
        ],
        "user_id": "emp_1",
        "intent": "agent",
        "metadata": {"tool_domain": "hr", "tool_hint": "apply_leave"},
    }
    out = await agent_node_module.agent_node(state)
    assert captured_kwargs["query"] == "顺便请2天年假"
    assert captured_kwargs["prev_user_turn"] == "我先查一下张伟邮箱"
    assert captured_kwargs["domain"] == "hr"
    assert captured_kwargs["tool_hint"] == "apply_leave"
    assert "query_employee" in captured_kwargs["called_tools"]

    assert bound_tool_lists == [["apply_leave", "query_employee", "search_knowledge_base"]]
    meta = out["metadata"]
    assert meta["retrieved_tool_names"] == ["apply_leave", "query_employee", "search_knowledge_base"]
    assert meta["tool_retrieval_mode"] == "domain"
    assert meta["tool_retrieval_domain"] == "hr"
    assert meta["tool_retrieval_count"] == 3

    stripped = chat_ws_module.strip_internal_ws_metadata(
        {
            **meta,
            "tool_policy_decision": {"allow": True},
            "public_key": "visible",
        }
    )
    assert stripped["public_key"] == "visible"
    for secret_key in (
        "retrieved_tool_names",
        "tool_retrieval_mode",
        "tool_retrieval_domain",
        "tool_retrieval_count",
        "tool_policy_decision",
    ):
        assert secret_key not in stripped
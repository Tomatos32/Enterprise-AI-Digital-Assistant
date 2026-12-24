"""Unit tests for Tier 1B rule registry, protected-path immunity, rule audit, and leakage guards."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
import pytest
from langchain_core.messages import HumanMessage

from backend.core.config import settings
from backend.graph.routing.semantic_router import reset_semantic_router_cache
from scripts.route_distill.audit_rules import run_rule_audit
from scripts.route_distill.collect_utterances import (
    _DEFAULT_DATASET,
    assert_records_no_test_leakage,
    collect_utterances,
)

rn = importlib.import_module("backend.graph.nodes.router_node")


def test_auditable_registry_and_protected_rule_immunity() -> None:
    assert len(rn.AUDITABLE_TIER1B_RULES) == 24
    assert not (set(rn.AUDITABLE_TIER1B_RULES) & set(rn.PROTECTED_RULE_NAMES))

    # Attempting to disable every protected rule + unknown rule must yield empty set.
    raw = ",".join(sorted(rn.PROTECTED_RULE_NAMES)) + ",unknown_fake_rule"
    assert rn.parse_disabled_rules(raw) == frozenset()

    # Valid auditable rules are retained; protected ones are stripped cleanly.
    mixed = "pure_chitchat,input_guard,approval_threshold_veto,tool_send_email"
    assert rn.parse_disabled_rules(mixed) == frozenset({"pure_chitchat", "tool_send_email"})


@pytest.mark.asyncio
async def test_disabled_rule_skips_tier1b_while_protected_paths_hold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_ENABLED", False)
    monkeypatch.setattr(settings, "ROUTER_HARD_CASE_CAPTURE_ENABLED", False)
    monkeypatch.setattr(
        settings,
        "ROUTER_RULES_DISABLED",
        "pure_chitchat,approval_intent,approval_threshold_veto,slash_command,data_source_directive,tier0_override,input_guard",
    )

    # Disabled Tier 1B rule does not return pure_chitchat_guard.
    out_chat = await rn._router_node_core({"messages": [HumanMessage(content="你好")], "metadata": {}})
    assert out_chat["metadata"]["routing_reason"] != "pure_chitchat_guard"

    # Protected slash command still enforces 100%.
    out_slash = await rn._router_node_core(
        {"messages": [HumanMessage(content="/kb 病假规定是什么")], "metadata": {}}
    )
    assert out_slash["metadata"]["routing_method"] == "slash_command"

    # Protected >5000 RMB purchase approval still enforces 100%.
    out_app = await rn._router_node_core(
        {"messages": [HumanMessage(content="我要申请采购一台价格12000元的笔记本电脑")], "metadata": {}}
    )
    assert out_app["intent"] == "approval"

    # Protected Tier 0 override still enforces 100%.
    out_t0 = await rn._router_node_core(
        {"messages": [HumanMessage(content="你好")], "metadata": {"override_intent": "retrieve"}}
    )
    assert out_t0["intent"] == "retrieve"
    assert out_t0["metadata"]["routing_method"] == "metadata_override"


@pytest.mark.asyncio
async def test_rule_audit_dev_only_and_drop_gate() -> None:
    report = await run_rule_audit(
        dataset_path=_DEFAULT_DATASET,
        embedding_provider="local_semantic",
        head_version="v1",
        semantic_scorer="head",
        verify_drop=True,
    )
    assert report["split_audited"] == "dev"
    assert report["total_auditable_rules"] == 24
    assert len(report["rules"]) == 24
    assert not (set(report["recommended_disabled_rules"]) & set(rn.PROTECTED_RULE_NAMES))

    for row in report["rules"]:
        expected_keep = (
            row["trigger_count"] >= 30
            and row["precision"] is not None
            and row["precision"] >= 0.99
        )
        assert row["keep"] is expected_keep
        assert row["recommended_action"] == ("keep" if expected_keep else "disable_candidate")

    dv = report["drop_verification"]
    assert dv["pass_drop_gate"] is True
    assert dv["accuracy_delta"] >= -0.005
    assert dv["worst_intent_recall_delta"] >= -0.005


@pytest.mark.asyncio
async def test_core_routing_matrix_passes_under_disabled_rules_with_head(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ROUTER_LLM_ENABLED", False)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_ENABLED", True)
    monkeypatch.setattr(settings, "SEMANTIC_ROUTER_SHADOW", False)
    monkeypatch.setattr(settings, "ROUTER_SEMANTIC_SCORER", "head")
    monkeypatch.setattr(settings, "ROUTER_HEAD_VERSION", "v1")
    monkeypatch.setattr(settings, "EMBEDDING_PROVIDER", "local_semantic")
    monkeypatch.setattr(settings, "ROUTER_HARD_CASE_CAPTURE_ENABLED", False)
    monkeypatch.setattr(
        settings,
        "ROUTER_RULES_DISABLED",
        "pure_chitchat,general_chat_utility,compound_intent,tool_send_email,tool_query_inventory",
    )
    reset_semantic_router_cache()
    try:
        cases = [
            ("/kb 差旅报销标准", "retrieve", None),
            ("@db_mysql 查一下MacBook库存", "tool", "query_inventory"),
            ("申请采购一台8000元的显示器", "approval", None),
            ("帮我申请采购一台2000元的显示器", "tool", "create_purchase"),
        ]
        for query, exp_intent, exp_tool in cases:
            out = await rn._router_node_core(
                {"messages": [HumanMessage(content=query)], "metadata": {}}
            )
            assert out["intent"] == exp_intent, f"Failed for {query}: {out}"
            if exp_tool is not None:
                assert out["metadata"].get("tool_hint") == exp_tool
    finally:
        reset_semantic_router_cache()


def test_collect_utterances_and_test_leakage_assertion() -> None:
    records, stats = collect_utterances(dataset_path=_DEFAULT_DATASET, skip_db=True)
    assert len(records) > 100
    assert stats["test_overlaps_dropped"] >= 1
    assert all("user_id" not in rec for rec in records)

    # Pull one real test utterance and confirm leakage assertion rejects it.
    raw = json.loads(Path(_DEFAULT_DATASET).read_text(encoding="utf-8"))
    sample_test_text = next(
        turn["user"]
        for s in raw["samples"]
        if s.get("split") == "test"
        for turn in s.get("turns", [])
        if turn.get("user")
    )
    with pytest.raises(ValueError, match="leakage"):
        assert_records_no_test_leakage(
            [{"text": sample_test_text, "source": "bad"}],
            _DEFAULT_DATASET,
        )
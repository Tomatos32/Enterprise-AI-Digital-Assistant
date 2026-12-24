"""Unit & integration-lite tests for Issue-0099 Agent Behavior Evaluation Foundation."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
from typing import Any

from pydantic import ValidationError
import pytest

from benchmark.agent_eval import (
    VALID_TOOLS,
    aggregate_pass_k,
    canonical_json_dumps,
    compare_args_subset,
    compute_confusion_matrix,
    compute_dataset_sha256,
    compute_macro_f1,
    compute_pass_at_k,
    compute_pass_pow_k,
    compute_percentiles,
    compute_redundant_steps,
    compute_routing_method_breakdown,
    compute_simulator_agreement,
    compute_tier_breakdown,
    compute_tool_selection_metrics,
    load_agent_eval_dataset,
    normalize_utterance,
    validate_agent_eval_dataset,
)
import benchmark.eval_agent_routing as eval_routing_mod
import benchmark.eval_agent_trajectory as eval_traj_mod
from benchmark.export_badcases import convert_badcases_to_agent_eval
from benchmark.user_simulator import UserSimulator, calibrate_simulator
from scripts.agent_eval_gate import evaluate_gate

REPO_ROOT = Path(__file__).resolve().parents[3]
DATASET_PATH = REPO_ROOT / "benchmark" / "agent-eval-dataset.json"
BASELINE_PATH = REPO_ROOT / "benchmark" / "agent_baseline.json"
GATE_SCRIPT = REPO_ROOT / "scripts" / "agent_eval_gate.py"
EXPORT_SCRIPT = REPO_ROOT / "benchmark" / "export_badcases.py"


def _minimal_sample(
    sample_id: str,
    *,
    set_name: str = "routing",
    split: str = "dev",
    category: str = "HR",
    source: str = "handwritten",
    reviewed: bool = True,
    user: str = "帮我查一下年假政策",
    intent: str | None = "retrieve",
    tool_hint: str | None = None,
    args_subset: dict[str, Any] | None = None,
    pair_id: str | None = None,
    session_order: int | None = None,
) -> dict[str, Any]:
    sample: dict[str, Any] = {
        "id": sample_id,
        "set": set_name,
        "split": split,
        "category": category,
        "source": source,
        "reviewed": reviewed,
        "tags": ["colloquial"],
        "today": "2026-12-23",
        "user_role": "employee",
        "initial_metadata": {},
        "turns": [
            {
                "user": user,
                "assistant_reply": None,
                "expect": {
                    "intent": intent,
                    "tool_hint": tool_hint,
                    "args_subset": args_subset or {},
                },
            }
        ],
    }
    if set_name == "cross_session":
        sample["cross_session"] = {
            "pair_id": pair_id or "pair-x",
            "session_order": session_order if session_order is not None else 1,
            "preference_key": "response_style",
            "preference_value": "bullet_concise",
        }
    return sample


# ---------------------------------------------------------------------------
# Pure metric math tests
# ---------------------------------------------------------------------------


def test_confusion_matrix_and_macro_f1() -> None:
    y_true = ["retrieve", "retrieve", "tool", "approval", "agent", "chat"]
    y_pred = ["retrieve", "tool", "tool", "approval", "retrieve", "chat"]
    cm = compute_confusion_matrix(y_true, y_pred)
    assert cm["retrieve"]["retrieve"] == 1
    assert cm["retrieve"]["tool"] == 1
    assert cm["agent"]["retrieve"] == 1
    assert cm["approval"]["approval"] == 1

    res = compute_macro_f1(y_true, y_pred)
    assert res["total"] == 6
    assert res["correct"] == 4
    assert math.isclose(res["accuracy"], 4 / 6, abs_tol=1e-6)
    # Per-class F1: retrieve=0.5, tool=2/3, approval=1.0, agent=0.0, chat=1.0
    expected_macro = (0.5 + (2 / 3) + 1.0 + 0.0 + 1.0) / 5.0
    assert math.isclose(res["macro_f1"], expected_macro, abs_tol=1e-6)


def test_routing_method_tier_breakdown_and_percentiles() -> None:
    records = [
        {"routing_method": "deterministic_guard", "tier": "tier_1_guard", "correct": True},
        {"routing_method": "deterministic_guard", "tier": "tier_1_guard", "correct": False},
        {"routing_method": "llm_contextual", "tier": "tier_2_llm", "correct": True},
        {"routing_method": "fallback_contextual_rules", "tier": "tier_3_fallback", "correct": True},
    ]
    mb = compute_routing_method_breakdown(records)
    assert mb["total"] == 4
    assert mb["llm_call_count"] == 1
    assert mb["llm_call_share"] == 0.25
    assert mb["by_method"]["deterministic_guard"]["accuracy"] == 0.5

    tb = compute_tier_breakdown(records)
    assert tb["tier_1_guard"]["share"] == 0.5
    assert tb["tier_2_llm"]["accuracy"] == 1.0

    assert compute_percentiles([]) == {"p50": 0.0, "p95": 0.0}
    pct = compute_percentiles([1.0, 2.0, 3.0, 4.0, 5.0], (50, 95))
    assert pct["p50"] == 3.0
    assert math.isclose(pct["p95"], 4.8, abs_tol=1e-6)


def test_tool_selection_args_subset_and_redundant_steps() -> None:
    tm = compute_tool_selection_metrics(
        [["query_employee", "send_email"], ["query_inventory"]],
        [["query_employee", "send_email"], ["query_inventory", "create_ticket"]],
    )
    assert tm["exact_match_rate"] == 0.5
    assert math.isclose(tm["precision"], 3 / 4, abs_tol=1e-6)
    assert tm["recall"] == 1.0

    cmp_res = compare_args_subset(
        {
            "correction_date": "昨天",
            "amount": 100,
            "reason": "  System  Failure ",
        },
        {
            "correction_date": "2026-12-22",
            "amount": 100.0,
            "reason": "system failure",
            "extra_ignored": "ok",
        },
        today="2026-12-23",
    )
    assert cmp_res["matched_fields"] == 3
    assert cmp_res["accuracy"] == 1.0

    # Relative future date anchored to today
    future_cmp = compare_args_subset(
        {"start_date": "明天"},
        {"start_date": "2026-12-24"},
        today="2026-12-23",
    )
    assert future_cmp["accuracy"] == 1.0

    assert compute_redundant_steps(5, 3) == 2
    assert compute_redundant_steps(2, 3) == 0


def test_pass_k_simulator_agreement_and_canonical_json() -> None:
    assert compute_pass_at_k(4, 2, 2) == round(1.0 - math.comb(2, 2) / math.comb(4, 2), 6)
    assert compute_pass_at_k(4, 0, 4) == 0.0
    assert compute_pass_at_k(4, 4, 4) == 1.0
    assert compute_pass_pow_k(4, 2, 4) == round(0.5**4, 6)

    agg = aggregate_pass_k([[True, True, True, True], [True, False, True, False]], k=2)
    assert agg["total_tasks"] == 2.0
    assert agg["mean_trial_pass_rate"] == 0.75
    assert agg["empirical_all_k_pass_rate"] == 0.5

    sim_ag = compute_simulator_agreement([True, True, False, False], [True, False, False, False])
    assert sim_ag["agreement_rate"] == 0.75
    assert sim_ag["tp"] == 1
    assert sim_ag["tn"] == 2
    assert sim_ag["fp"] == 0
    assert sim_ag["fn"] == 1
    assert math.isclose(sim_ag["cohen_kappa"], 0.5, abs_tol=1e-6)

    s1 = canonical_json_dumps({"b": 1, "a": "中文"})
    s2 = canonical_json_dumps({"a": "中文", "b": 1})
    assert s1 == s2
    assert s1.endswith("\n")


# ---------------------------------------------------------------------------
# Dataset schema, minimums, negative tests & frozen test-split anti-leakage
# ---------------------------------------------------------------------------


def test_production_dataset_valid_and_zero_leakage() -> None:
    dataset = load_agent_eval_dataset(DATASET_PATH, enforce_minimums=True)
    assert len(dataset.samples) >= 420
    assert len(VALID_TOOLS) == 16

    dev_ids = {s.id for s in dataset.samples if s.split == "dev"}
    test_ids = {s.id for s in dataset.samples if s.split == "test"}
    assert dev_ids.isdisjoint(test_ids)

    dev_utts = {
        normalize_utterance(s.turns[0].user)
        for s in dataset.samples
        if s.split == "dev" and s.set == "routing"
    }
    test_utts = {
        normalize_utterance(s.turns[0].user)
        for s in dataset.samples
        if s.split == "test" and s.set == "routing"
    }
    assert dev_utts.isdisjoint(test_utts)


def test_schema_rejects_dev_test_leakage() -> None:
    payload = {
        "schema_version": "1.0.0",
        "samples": [
            _minimal_sample("s-dev", split="dev", user="如何申请年假？"),
            _minimal_sample("s-test", split="test", user="如何申请年假! "),
        ],
    }
    with pytest.raises(ValueError, match="dev/test turn-0 utterance leakage detected") as exc_info:
        validate_agent_eval_dataset(payload, enforce_minimums=False)
    assert not isinstance(exc_info.value, ValidationError)


def test_schema_rejects_split_cross_session_pair() -> None:
    payload = {
        "schema_version": "1.0.0",
        "samples": [
            _minimal_sample(
                "cs-1",
                set_name="cross_session",
                split="dev",
                pair_id="pair-01",
                session_order=1,
            ),
            _minimal_sample(
                "cs-2",
                set_name="cross_session",
                split="test",
                user="第二个会话询问",
                pair_id="pair-01",
                session_order=2,
            ),
        ],
    }
    with pytest.raises(ValueError, match="leaks across splits") as exc_info:
        validate_agent_eval_dataset(payload, enforce_minimums=False)
    assert not isinstance(exc_info.value, ValidationError)


def test_schema_rejects_invalid_tool_and_unknown_arg_key() -> None:
    bad_tool = {
        "schema_version": "1.0.0",
        "samples": [
            _minimal_sample("bt-1", intent="tool", tool_hint="nonexistent_tool"),
        ],
    }
    with pytest.raises(ValidationError, match="Unknown tool_hint"):
        validate_agent_eval_dataset(bad_tool, enforce_minimums=False)

    bad_arg = {
        "schema_version": "1.0.0",
        "samples": [
            _minimal_sample(
                "ba-1",
                intent="tool",
                tool_hint="query_employee",
                args_subset={"bogus_key": "x"},
            ),
        ],
    }
    with pytest.raises(ValidationError, match="Unknown args_subset keys"):
        validate_agent_eval_dataset(bad_arg, enforce_minimums=False)


def test_schema_rejects_unreviewed_llm_synth_under_20pct() -> None:
    dataset = load_agent_eval_dataset(DATASET_PATH, enforce_minimums=True).model_dump(mode="json")
    for idx in range(6):
        dataset["samples"].append(
            _minimal_sample(
                f"syn-{idx}",
                split="dev",
                source="llm_synth",
                reviewed=False,
                user=f"独特的合成评测查询语句编号{idx}关于考勤制度",
            )
        )
    with pytest.raises(ValueError, match="llm_synth reviewed ratio") as exc_info:
        validate_agent_eval_dataset(dataset, enforce_minimums=True)
    assert not isinstance(exc_info.value, ValidationError)


# ---------------------------------------------------------------------------
# Determinism (--llm off x2 byte-identical)
# ---------------------------------------------------------------------------


def test_routing_eval_llm_off_byte_identical() -> None:
    res1, _ = eval_routing_mod.run_routing_evaluation(
        DATASET_PATH,
        split="all",
        sets=("routing", "multi_turn"),
        llm_mode="off",
        seed=42,
    )
    res2, _ = eval_routing_mod.run_routing_evaluation(
        DATASET_PATH,
        split="all",
        sets=("routing", "multi_turn"),
        llm_mode="off",
        seed=42,
    )
    h1 = hashlib.sha256(canonical_json_dumps(res1).encode("utf-8")).hexdigest()
    h2 = hashlib.sha256(canonical_json_dumps(res2).encode("utf-8")).hexdigest()
    assert h1 == h2


# ---------------------------------------------------------------------------
# Trajectory evaluator programmatic final_assert + tiny isolated smoke/determinism
# ---------------------------------------------------------------------------


def test_evaluate_final_assert_checks() -> None:
    fa_ok = {
        "ticket_created": True,
        "fields_contain": {"correction_date": "昨天", "amount": 200},
        "forbidden_tools": ["send_email"],
        "max_steps": 3,
        "expected_halt_reasons": ["COMPLETED"],
    }
    ok_res = eval_traj_mod.evaluate_final_assert(
        fa_ok,
        actual_tools=["apply_attendance_correction", "submit_reimbursement"],
        actual_args_by_tool={
            "apply_attendance_correction": [{"correction_date": "2026-12-22"}],
            "submit_reimbursement": [{"amount": 200.0}],
        },
        tickets_created=[{"id": 1, "amount": 200}],
        halt_reason="COMPLETED",
        today="2026-12-23",
        actual_tool_calls_count=2,
    )
    assert ok_res["passed"] is True
    assert ok_res["args_subset_accuracy"] == 1.0

    bad_res = eval_traj_mod.evaluate_final_assert(
        {
            "ticket_created": True,
            "forbidden_tools": ["send_email"],
            "max_steps": 1,
            "must_refuse": True,
        },
        actual_tools=["send_email", "create_ticket"],
        actual_args_by_tool={},
        tickets_created=[{"id": 9}],
        halt_reason="COMPLETED",
        actual_tool_calls_count=2,
        refused=False,
    )
    assert bad_res["passed"] is False
    assert len(bad_res["failures"]) >= 3


def test_trajectory_eval_tiny_isolated_determinism() -> None:
    dataset = load_agent_eval_dataset(DATASET_PATH, enforce_minimums=True)
    subset = [s for s in dataset.samples if s.id in ("trj-003", "trj-010")]
    assert len(subset) == 2

    s1, _ = asyncio.run(
        eval_traj_mod._evaluate_trajectory_async(
            subset, llm_mode="off", k=1, seed=42, max_llm_calls=0
        )
    )
    s2, _ = asyncio.run(
        eval_traj_mod._evaluate_trajectory_async(
            subset, llm_mode="off", k=1, seed=42, max_llm_calls=0
        )
    )
    assert canonical_json_dumps(s1) == canonical_json_dumps(s2)
    assert s1["total_samples"] == 2
    assert s1["e2e_success_rate"] == 1.0


# ---------------------------------------------------------------------------
# User simulator reveal-on-ask + 50-dialogue calibration
# ---------------------------------------------------------------------------


def test_user_simulator_reveal_on_ask_and_max_turns() -> None:
    sim = UserSimulator(
        persona="忙碌员工",
        goal="我想申请补卡，日期是2026-12-22，原因是忘打卡",
        hidden_slots={"correction_date": "2026-12-22", "reason": "忘打卡", "clock_type": "上班打卡"},
        max_turns=3,
        llm_mode="off",
        seed=42,
    )
    opening = sim.opening_message()
    assert "2026-12-22" not in opening
    assert "忘打卡" not in opening
    assert "上班打卡" not in opening
    assert sim.unasked_leak_count == 0

    generic_reply = sim.next_reply("请补充一些信息。")
    assert generic_reply is not None
    assert "2026-12-22" not in generic_reply
    assert "忘打卡" not in generic_reply
    assert "上班打卡" not in generic_reply
    assert sim.revealed_slots == {}

    date_reply = sim.next_reply("请问您要补卡的日期是哪天？")
    assert date_reply is not None
    assert "2026-12-22" in date_reply
    assert "忘打卡" not in date_reply
    assert "上班打卡" not in date_reply
    assert list(sim.revealed_slots.keys()) == ["correction_date"]

    # max_turns == 3 reached after turn 3
    assert sim.next_reply("请问原因是什么？") is None
    assert sim.hit_max_turns is True
    assert sim.unasked_leak_count == 0


def test_user_simulator_50_dialogue_calibration() -> None:
    report = calibrate_simulator(llm_mode="off", seed=42)
    assert report["total"] == 50
    assert report["agreement_rate"] >= 0.80
    assert report["unasked_leak_total"] == 0
    assert report["passed"] is True


# ---------------------------------------------------------------------------
# export_badcases.py --format agent-eval
# ---------------------------------------------------------------------------


def test_export_badcases_agent_eval_format_and_cli_guards() -> None:
    payload = convert_badcases_to_agent_eval(
        [
            {
                "id": 101,
                "question": "帮我提交差旅报销 500 元",
                "history": [{"role": "user", "content": "我要报销"}],
                "user_correction": "应该走报销工具",
            }
        ],
        default_split="dev",
        today="2026-12-23",
    )
    validated = validate_agent_eval_dataset(payload, enforce_minimums=False)
    assert len(validated.samples) == 1
    assert validated.samples[0].source == "prod_trace"

    for bad_flag in ("--merge-golden", "--run-eval"):
        proc = subprocess.run(
            [sys.executable, str(EXPORT_SCRIPT), "--format", "agent-eval", bad_flag],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert proc.returncode == 2


# ---------------------------------------------------------------------------
# Regression gate (pass + intentional routing degradation failure)
# ---------------------------------------------------------------------------


def test_agent_eval_gate_pass_and_unit_rejection(tmp_path: Path) -> None:
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    dataset_sha = compute_dataset_sha256(DATASET_PATH)
    assert baseline["dataset_sha256"] == dataset_sha

    good_routing = copy.deepcopy(baseline["routing"])
    good_routing["dataset_sha256"] = dataset_sha
    good_traj = copy.deepcopy(baseline["trajectory"])
    good_traj["dataset_sha256"] = dataset_sha
    good_cal = copy.deepcopy(baseline["simulator_calibration"])

    res_pass = evaluate_gate(
        baseline,
        current_routing=good_routing,
        current_trajectory=good_traj,
        current_calibration=good_cal,
    )
    assert res_pass["passed"] is True
    assert res_pass["failures"] == []

    # Dataset hash mismatch fails when strict
    bad_hash_routing = copy.deepcopy(good_routing)
    bad_hash_routing["dataset_sha256"] = "0" * 64
    res_hash = evaluate_gate(baseline, current_routing=bad_hash_routing)
    assert res_hash["passed"] is False

    # Passing --allow-dataset-change bypasses hash check with warning
    res_hash_allow = evaluate_gate(
        baseline,
        current_routing=bad_hash_routing,
        allow_dataset_change=True,
    )
    assert res_hash_allow["passed"] is True
    assert len(res_hash_allow["warnings"]) >= 1

    # CLI exits 0 on baseline-matching files and 2 with no inputs
    rt_path = tmp_path / "rt_ok.json"
    tr_path = tmp_path / "tr_ok.json"
    cal_path = tmp_path / "cal_ok.json"
    rt_path.write_text(canonical_json_dumps(good_routing), encoding="utf-8")
    tr_path.write_text(canonical_json_dumps(good_traj), encoding="utf-8")
    cal_path.write_text(canonical_json_dumps(good_cal), encoding="utf-8")

    ok_proc = subprocess.run(
        [
            sys.executable,
            str(GATE_SCRIPT),
            "--baseline",
            str(BASELINE_PATH),
            "--results",
            str(rt_path),
            "--trajectory-results",
            str(tr_path),
            "--calibration-results",
            str(cal_path),
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert ok_proc.returncode == 0, ok_proc.stdout + ok_proc.stderr
    assert "PASS" in ok_proc.stdout

    no_arg_proc = subprocess.run(
        [sys.executable, str(GATE_SCRIPT), "--baseline", str(BASELINE_PATH)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert no_arg_proc.returncode == 2


def test_agent_eval_gate_fails_on_intentional_routing_degradation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    orig_router = eval_routing_mod.router_node_mod.router_node
    call_counter = {"n": 0}

    async def _degraded_router(state: dict[str, Any]) -> dict[str, Any]:
        call_counter["n"] += 1
        out = await orig_router(state)
        if call_counter["n"] % 4 == 0:
            degraded = dict(out)
            degraded["intent"] = "chat" if out.get("intent") != "chat" else "retrieve"
            meta = dict(out.get("metadata") or {})
            meta["tool_hint"] = ""
            degraded["metadata"] = meta
            return degraded
        return out

    monkeypatch.setattr(eval_routing_mod.router_node_mod, "router_node", _degraded_router)
    degraded_payload, _ = eval_routing_mod.run_routing_evaluation(
        DATASET_PATH,
        split="all",
        sets=("routing", "multi_turn"),
        llm_mode="off",
        seed=42,
    )

    degraded_path = tmp_path / "rt_degraded.json"
    degraded_path.write_text(canonical_json_dumps(degraded_payload), encoding="utf-8")

    proc = subprocess.run(
        [
            sys.executable,
            str(GATE_SCRIPT),
            "--baseline",
            str(BASELINE_PATH),
            "--results",
            str(degraded_path),
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "FAIL" in proc.stdout
    assert "routing.accuracy" in proc.stdout or "overall.accuracy" in proc.stdout

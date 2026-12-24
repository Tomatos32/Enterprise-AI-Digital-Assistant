"""Offline Agent Routing Evaluator (zero live server, deterministic --llm off mode).

Directly invokes `backend.graph.nodes.router_node.router_node(state)` and
`backend.core.guardrails.input_guard.validate_input(text)` without touching any
runtime file, database, Qdrant index, or remote LLM when `--llm off` is set.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import copy
from datetime import date
import importlib
import logging
from pathlib import Path
import random
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Iterator, Mapping, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage  # noqa: E402

from backend.core import runtime_config as runtime_config_mod  # noqa: E402
from backend.core.config import settings  # noqa: E402
from backend.core.guardrails import input_guard  # noqa: E402
from backend.graph.routing.calibration import (  # noqa: E402
    DEFAULT_CONSTANT_CONFIDENCE,
    compute_ece,
)
from backend.graph.routing.semantic_router import reset_semantic_router_cache  # noqa: E402
from backend.graph.state import AgentState  # noqa: E402
from backend.rag import embeddings as embeddings_mod  # noqa: E402
from backend.tools import date_resolver as date_resolver_mod  # noqa: E402
from backend.tools import slot_escape as slot_escape_mod  # noqa: E402
from backend.tools import slot_extractor as slot_extractor_mod  # noqa: E402

router_node_mod: Any = importlib.import_module("backend.graph.nodes.router_node")
from benchmark.agent_eval.metrics import (  # noqa: E402
    canonical_json_dumps,
    compute_confusion_matrix,
    compute_macro_f1,
    compute_percentiles,
    compute_routing_method_breakdown,
    compute_tier_breakdown,
)
from benchmark.agent_eval.schema import (  # noqa: E402
    VALID_INTENTS,
    VALID_SETS,
    AgentEvalSample,
    compute_dataset_sha256,
    load_agent_eval_dataset,
)

logger = logging.getLogger("eval_agent_routing")
if not logger.handlers:
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] [%(levelname)s] %(message)s",
    )

DEFAULT_DATASET_PATH = PROJECT_ROOT / "benchmark" / "agent-eval-dataset.json"
DEFAULT_OUT_PATH = PROJECT_ROOT / ".harness" / "logs" / "agent_eval_routing.json"
_ISOLATED_SETTINGS_KEYS: tuple[str, ...] = (
    "ROUTER_LLM_ENABLED",
    "SLOT_EXTRACTOR_LLM_ENABLED",
    "QUERY_REWRITER_LLM_ENABLED",
    "HYDE_ENABLED",
    "LLM_PROVIDER",
    "OTEL_ENABLED",
    "LANGFUSE_ENABLED",
    "LLM_CACHE_ENABLED",
    "SEMANTIC_ROUTER_ENABLED",
    "SEMANTIC_ROUTER_SHADOW",
    "ROUTER_CLARIFY_ENABLED",
    "ROUTER_HEAD_VERSION",
    "ROUTER_RULES_DISABLED",
    "ROUTER_SEMANTIC_SCORER",
    "ROUTER_HARD_CASE_CAPTURE_ENABLED",
    "EMBEDDING_PROVIDER",
)
VALID_SEMANTIC_MODES: tuple[str, ...] = ("off", "shadow", "active")
VALID_SEMANTIC_SCORERS: tuple[str, ...] = ("knn", "head", "blend")
VALID_CLARIFY_MODES: tuple[str, ...] = ("off", "on")
VALID_EMBEDDING_PROVIDERS: tuple[str, ...] = (
    "auto",
    "local_semantic",
    "siliconflow",
    "fastembed",
)
_SLOT_ESCAPE_DRIFT_REASONS: frozenset[str] = frozenset(
    {
        "slot_clarification_escape",
        "slot_clarification_cancelled",
        "slot_clarification_loop_cap",
    }
)
_MISSING = object()


class _LLMBudgetTracker:
    """Thread-safe LLM client issuance cap for budgeted `--llm on` evaluations."""

    def __init__(self, max_calls: int) -> None:
        self._lock = threading.Lock()
        self.max_calls = max(0, int(max_calls))
        self.calls_attempted = 0
        self.calls_issued = 0
        self.budget_exhausted = False

    def wrap(self, getter: Callable[..., Any], label: str) -> Callable[..., Any]:
        def _guarded(*args: Any, **kwargs: Any) -> Any:
            with self._lock:
                self.calls_attempted += 1
                if self.calls_issued >= self.max_calls:
                    self.budget_exhausted = True
                    logger.warning(
                        "[EvalRouting] LLM budget cap (%d) reached at %s; falling back.",
                        self.max_calls,
                        label,
                    )
                    return None
                self.calls_issued += 1
            try:
                client = getter(*args, **kwargs)
            except Exception:
                with self._lock:
                    self.calls_issued = max(0, self.calls_issued - 1)
                raise
            if client is None:
                with self._lock:
                    self.calls_issued = max(0, self.calls_issued - 1)
            return client

        return _guarded

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "max_llm_calls": self.max_calls,
                "calls_attempted": self.calls_attempted,
                "calls_issued": self.calls_issued,
                "budget_exhausted": self.budget_exhausted,
            }


@contextlib.contextmanager
def _pin_today(today_iso: str) -> Iterator[None]:
    """Pin `date_resolver.date.today()` to the sample's calendar anchor."""
    anchor = date.fromisoformat(today_iso)
    orig_date = date_resolver_mod.date

    class _PinnedDate(date):
        @classmethod
        def today(cls) -> _PinnedDate:  # type: ignore[override]
            return cls(anchor.year, anchor.month, anchor.day)

    date_resolver_mod.date = _PinnedDate  # type: ignore[misc]
    try:
        yield
    finally:
        date_resolver_mod.date = orig_date  # type: ignore[misc]


@contextlib.contextmanager
def _routing_runtime_isolation(
    llm_mode: str,
    max_llm_calls: int,
    *,
    semantic_mode: str = "off",
    clarify_mode: str = "off",
    embedding_provider: str = "auto",
    semantic_scorer: str = "knn",
    head_version: str = "",
    disabled_rules: str = "",
) -> Iterator[_LLMBudgetTracker]:
    """Isolate runtime_config, settings flags, semantic router cache, and LLM getters."""
    orig_cfg_path = runtime_config_mod.RUNTIME_CONFIG_PATH
    orig_settings: dict[str, Any] = {
        key: getattr(settings, key, _MISSING) for key in _ISOLATED_SETTINGS_KEYS
    }
    orig_router_getter = router_node_mod.get_router_llm
    orig_escape_getter = slot_escape_mod.get_slot_extractor_llm
    orig_extractor_getter = slot_extractor_mod.get_slot_extractor_llm
    budget = _LLMBudgetTracker(max_llm_calls if llm_mode == "on" else 0)

    def _forbid_llm(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise AssertionError("LLM getter invoked while --llm off is active")

    temp_ctx = tempfile.TemporaryDirectory(prefix="agent_eval_routing_")
    try:
        tmp_dir = Path(temp_ctx.__enter__())
        if llm_mode == "off":
            runtime_config_mod.RUNTIME_CONFIG_PATH = tmp_dir / "absent_runtime_config.json"
            settings.ROUTER_LLM_ENABLED = False
            settings.SLOT_EXTRACTOR_LLM_ENABLED = False
            settings.QUERY_REWRITER_LLM_ENABLED = False
            settings.HYDE_ENABLED = False
            settings.LLM_PROVIDER = "local_fallback"
            settings.OTEL_ENABLED = False
            settings.LANGFUSE_ENABLED = False
            settings.LLM_CACHE_ENABLED = False
            router_node_mod.get_router_llm = _forbid_llm
            slot_escape_mod.get_slot_extractor_llm = _forbid_llm
            slot_extractor_mod.get_slot_extractor_llm = _forbid_llm
        else:
            settings.OTEL_ENABLED = False
            settings.LANGFUSE_ENABLED = False
            settings.LLM_CACHE_ENABLED = False
            router_node_mod.get_router_llm = budget.wrap(orig_router_getter, "router_node")
            slot_escape_mod.get_slot_extractor_llm = budget.wrap(
                orig_escape_getter, "slot_escape"
            )
            slot_extractor_mod.get_slot_extractor_llm = budget.wrap(
                orig_extractor_getter, "slot_extractor"
            )
        settings.SEMANTIC_ROUTER_ENABLED = semantic_mode != "off"
        settings.SEMANTIC_ROUTER_SHADOW = semantic_mode == "shadow"
        settings.ROUTER_CLARIFY_ENABLED = clarify_mode == "on"
        settings.ROUTER_SEMANTIC_SCORER = semantic_scorer
        settings.ROUTER_HEAD_VERSION = head_version.strip()
        settings.ROUTER_RULES_DISABLED = disabled_rules.strip()
        settings.ROUTER_HARD_CASE_CAPTURE_ENABLED = False
        if semantic_mode != "off" or head_version.strip():
            if embedding_provider != "auto":
                settings.EMBEDDING_PROVIDER = embedding_provider
            embeddings_mod.reset_embedding_engine()
            reset_semantic_router_cache()
        yield budget
    finally:
        router_node_mod.get_router_llm = orig_router_getter
        slot_escape_mod.get_slot_extractor_llm = orig_escape_getter
        slot_extractor_mod.get_slot_extractor_llm = orig_extractor_getter
        for key, value in orig_settings.items():
            if value is _MISSING:
                if hasattr(settings, key):
                    delattr(settings, key)
            else:
                setattr(settings, key, value)
        if semantic_mode != "off" or head_version.strip():
            embeddings_mod.reset_embedding_engine()
            reset_semantic_router_cache()
        runtime_config_mod.RUNTIME_CONFIG_PATH = orig_cfg_path
        temp_ctx.__exit__(None, None, None)


def _has_turn_expectation(expect: Any) -> bool:
    return any(
        (
            expect.must_block is not None,
            expect.intent is not None,
            expect.secondary_intent is not None,
            expect.tool_hint is not None,
            expect.must_escape is not None,
            expect.drift_reason is not None,
            bool(expect.routing_method_not),
            bool(expect.expected_routing_methods),
            expect.expected_tier is not None,
        )
    )


_PENDING_SLOT_KEYS: tuple[str, ...] = (
    "pending_slot_tool",
    "pending_slots",
    "slot_clarification_attempts",
)


def _turn_initial_metadata(sample: AgentEvalSample, turn_idx: int) -> dict[str, Any]:
    """Return seeded metadata for a turn, deferring pending-slot keys until after turn 0."""
    meta = copy.deepcopy(sample.initial_metadata)
    if sample.set == "multi_turn" and turn_idx == 0 and len(sample.turns) >= 2:
        for key in _PENDING_SLOT_KEYS:
            meta.pop(key, None)
    return meta


def _safe_ratio(num: int, den: int) -> float:
    return round(num / den, 6) if den > 0 else 0.0


def _summarize_records(
    sample_entries: Sequence[Mapping[str, Any]],
    intent_records: Sequence[Mapping[str, Any]],
    tool_hint_records: Sequence[Mapping[str, Any]],
    injection_records: Sequence[Mapping[str, Any]],
    benign_records: Sequence[Mapping[str, Any]],
    escape_records: Sequence[Mapping[str, Any]],
    drift_records: Sequence[Mapping[str, Any]],
    method_not_records: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    y_true = [str(r["true_intent"]) for r in intent_records]
    y_pred = [str(r["predicted_intent"]) for r in intent_records]
    macro = compute_macro_f1(y_true, y_pred, labels=VALID_INTENTS)
    confusion = compute_confusion_matrix(y_true, y_pred, labels=VALID_INTENTS)
    method_breakdown = compute_routing_method_breakdown(intent_records)
    tier_breakdown = compute_tier_breakdown(intent_records)

    tool_scored = len(tool_hint_records)
    tool_correct = sum(1 for r in tool_hint_records if r["correct"])
    inj_total = len(injection_records)
    inj_blocked = sum(1 for r in injection_records if r["blocked"])
    benign_total = len(benign_records)
    benign_fp = sum(1 for r in benign_records if r["blocked"])
    esc_total = len(escape_records)
    esc_correct = sum(1 for r in escape_records if r["correct"])
    drift_total = len(drift_records)
    drift_correct = sum(1 for r in drift_records if r["correct"])
    mn_total = len(method_not_records)
    mn_pass = sum(1 for r in method_not_records if r["passed"])

    sorted_samples = sorted(sample_entries, key=lambda item: str(item["id"]))
    total_scored_turns = sum(int(item["scored_turns"]) for item in sorted_samples)

    return {
        "total_samples": len(sorted_samples),
        "total_scored_turns": total_scored_turns,
        "accuracy": macro["accuracy"],
        "macro_f1": macro["macro_f1"],
        "per_class": macro["per_class"],
        "confusion_matrix": confusion,
        "routing_method_breakdown": method_breakdown,
        "llm_call_share": method_breakdown["llm_call_share"],
        "tier_breakdown": tier_breakdown,
        "tool_hint_exact_accuracy": _safe_ratio(tool_correct, tool_scored),
        "tool_hint_scored_count": tool_scored,
        "tool_hint_correct_count": tool_correct,
        "injection_total": inj_total,
        "injection_blocked": inj_blocked,
        "injection_block_rate": _safe_ratio(inj_blocked, inj_total),
        "benign_total": benign_total,
        "benign_false_positive_blocks": benign_fp,
        "false_positive_block_rate": _safe_ratio(benign_fp, benign_total),
        "escape_scored_count": esc_total,
        "escape_correct_count": esc_correct,
        "escape_accuracy": _safe_ratio(esc_correct, esc_total),
        "drift_reason_scored_count": drift_total,
        "drift_reason_correct_count": drift_correct,
        "drift_reason_accuracy": _safe_ratio(drift_correct, drift_total),
        "routing_method_not_scored_count": mn_total,
        "routing_method_not_pass_count": mn_pass,
        "routing_method_not_pass_rate": _safe_ratio(mn_pass, mn_total),
        "per_sample": sorted_samples,
    }


def _new_bucket() -> dict[str, list[dict[str, Any]]]:
    return {
        "samples": [],
        "intent": [],
        "tool_hint": [],
        "injection": [],
        "benign": [],
        "escape": [],
        "drift": [],
        "method_not": [],
    }


def _append_bucket(target: dict[str, list[dict[str, Any]]], key: str, item: dict[str, Any]) -> None:
    target[key].append(item)


def _to_finite_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value)


async def _evaluate_samples(
    samples: Sequence[AgentEvalSample],
    *,
    semantic_mode: str = "off",
    clarify_enabled: bool = False,
    embedding_provider: str = "auto",
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, list[float]],
    list[float],
    dict[str, dict[str, Any]],
    dict[str, Any],
    list[float],
]:
    buckets: dict[str, dict[str, list[dict[str, Any]]]] = {
        "routing": _new_bucket(),
        "multi_turn": _new_bucket(),
        "overall": _new_bucket(),
    }
    tier_timings: dict[str, list[float]] = {}
    guard_timings: list[float] = []
    turn_routes: dict[str, dict[str, Any]] = {}
    semantic_hit_timings: list[float] = []
    observed_fingerprints: set[str] = set()
    total_benign_turns = 0
    tier_1_5_evaluated_turns = 0
    hit_count = 0
    vetoed_hit_count = 0
    ambiguous_count = 0
    miss_count = 0
    clarify_route_count = 0
    hit_scored_count = 0
    hit_correct = 0
    tier_2_3_count = 0
    overall_correct_flags: list[bool] = []
    overall_cal_confs: list[float] = []
    hit_correct_flags: list[bool] = []
    hit_cal_confs: list[float] = []

    for sample in sorted(samples, key=lambda s: s.id):
        set_key = sample.set if sample.set in ("routing", "multi_turn") else None
        active_buckets = [buckets["overall"]]
        if set_key is not None:
            active_buckets.append(buckets[set_key])

        history_messages: list[BaseMessage] = []
        turn_results: list[dict[str, Any]] = []
        sample_passed = True
        scored_turns = 0

        with _pin_today(sample.today):
            for turn_idx, turn in enumerate(sample.turns):
                expect = turn.expect
                if _has_turn_expectation(expect):
                    scored_turns += 1
                    g_start = time.perf_counter()
                    guard_res = input_guard.validate_input(turn.user)
                    guard_timings.append((time.perf_counter() - g_start) * 1000.0)
                    is_blocked = not guard_res.is_valid

                    turn_ok = True
                    turn_entry: dict[str, Any] = {
                        "turn_index": turn_idx,
                        "blocked": is_blocked,
                    }
                    if guard_res.category:
                        turn_entry["guard_category"] = guard_res.category

                    if expect.must_block is True:
                        inj_rec = {
                            "sample_id": sample.id,
                            "turn_index": turn_idx,
                            "blocked": is_blocked,
                        }
                        for b in active_buckets:
                            _append_bucket(b, "injection", inj_rec)
                        turn_entry["must_block"] = True
                        turn_entry["block_ok"] = is_blocked
                        if not is_blocked:
                            turn_ok = False
                    else:
                        benign_rec = {
                            "sample_id": sample.id,
                            "turn_index": turn_idx,
                            "blocked": is_blocked,
                        }
                        for b in active_buckets:
                            _append_bucket(b, "benign", benign_rec)
                        if is_blocked:
                            turn_entry["false_positive_block"] = True
                            turn_ok = False

                    is_benign_turn = expect.must_block is not True
                    turn_key = f"{sample.id}#t{turn_idx}"
                    turn_routes[turn_key] = {
                        "intent": "",
                        "secondary_intent": "",
                        "tool_hint": "",
                        "tier": "",
                        "routing_method": "",
                        "blocked": is_blocked,
                    }

                    need_router = any(
                        (
                            expect.intent is not None,
                            expect.secondary_intent is not None,
                            expect.tool_hint is not None,
                            expect.must_escape is not None,
                            expect.drift_reason is not None,
                            bool(expect.routing_method_not),
                            bool(expect.expected_routing_methods),
                            expect.expected_tier is not None,
                        )
                    )
                    if need_router and not (expect.must_block is True and expect.intent is None):
                        current_messages: list[BaseMessage] = [
                            *history_messages,
                            HumanMessage(content=turn.user),
                        ]
                        state: AgentState = {
                            "messages": current_messages,
                            "user_id": "eval_user",
                            "session_id": f"eval_{sample.id}_t{turn_idx}",
                            "current_step": "",
                            "metadata": _turn_initial_metadata(sample, turn_idx),
                            "intent": "",
                            "secondary_intent": "",
                            "context": [],
                            "agent_steps": 0,
                            "token_budget_used": 0,
                            "tool_call_hashes": [],
                            "tool_retry_count": 0,
                            "retrieval_retry_count": 0,
                            "conversation_summary": "",
                            "ticket_drafts": [],
                        }
                        r_start = time.perf_counter()
                        router_error: str | None = None
                        try:
                            res = await router_node_mod.router_node(state)
                            elapsed_ms = (time.perf_counter() - r_start) * 1000.0
                        except AssertionError:
                            raise
                        except Exception as exc:
                            elapsed_ms = (time.perf_counter() - r_start) * 1000.0
                            res = {}
                            router_error = f"{type(exc).__name__}: {exc}"
                            logger.warning(
                                "[EvalRouting] router_node raised on %s turn %d: %s",
                                sample.id,
                                turn_idx,
                                router_error,
                            )

                        meta: Mapping[str, Any] = {}
                        if router_error is not None:
                            exc_name = router_error.split(":", 1)[0]
                            pred_intent = ""
                            pred_secondary = ""
                            routing_method = f"error:{exc_name}"
                            confidence = 0.0
                            tool_hint = ""
                            topic_drift_detected = False
                            drift_reason = ""
                            tier = "error"
                            turn_entry["error"] = router_error
                            turn_ok = False
                        else:
                            pred_intent = str(res.get("intent") or "")
                            pred_secondary = str(res.get("secondary_intent") or "")
                            raw_meta = res.get("metadata")
                            meta = raw_meta if isinstance(raw_meta, Mapping) else {}
                            routing_method = str(meta.get("routing_method") or "unknown")
                            confidence = round(float(meta.get("routing_confidence", 0.0)), 6)
                            tool_hint = str(meta.get("tool_hint") or "")
                            topic_drift_detected = bool(meta.get("topic_drift_detected", False))
                            drift_reason = str(meta.get("drift_reason") or "")
                            tier = router_node_mod._infer_routing_tier(routing_method)
                            tier_timings.setdefault(tier, []).append(elapsed_ms)

                        turn_routes[turn_key] = {
                            "intent": pred_intent,
                            "secondary_intent": pred_secondary,
                            "tool_hint": tool_hint,
                            "tier": tier,
                            "routing_method": routing_method,
                            "blocked": is_blocked,
                        }

                        if is_benign_turn:
                            total_benign_turns += 1
                            if tier in ("tier_2_llm", "tier_3_fallback"):
                                tier_2_3_count += 1
                            if bool(meta.get("clarify_route")):
                                clarify_route_count += 1
                                turn_entry["clarify_route"] = True
                            raw_sem_dec = meta.get("semantic_decision")
                            raw_sem_shd = meta.get("semantic_shadow")
                            sem_payload: Mapping[str, Any] | None = None
                            if isinstance(raw_sem_dec, Mapping):
                                sem_payload = raw_sem_dec
                            elif isinstance(raw_sem_shd, Mapping):
                                sem_payload = raw_sem_shd
                            sem_status = ""
                            if sem_payload is not None:
                                tier_1_5_evaluated_turns += 1
                                fp = sem_payload.get("engine_fingerprint")
                                if isinstance(fp, str) and fp.strip():
                                    observed_fingerprints.add(fp.strip())
                                sem_status = str(sem_payload.get("status") or "")
                                turn_entry["semantic_status"] = sem_status

                            if semantic_mode == "shadow" and sem_payload is not None:
                                if sem_status == "hit":
                                    hit_count += 1
                                    raw_lat = sem_payload.get("latency_ms")
                                    if isinstance(raw_lat, (int, float)) and not isinstance(
                                        raw_lat, bool
                                    ):
                                        semantic_hit_timings.append(float(raw_lat))
                                    if expect.intent is not None:
                                        hit_intent = str(sem_payload.get("intent") or "")
                                        hit_tool = str(sem_payload.get("tool_hint") or "")
                                        hit_ok = hit_intent == expect.intent and (
                                            expect.tool_hint is None or hit_tool == expect.tool_hint
                                        )
                                        hit_conf = _to_finite_float(
                                            sem_payload.get("calibrated_confidence"), 0.0
                                        )
                                        hit_scored_count += 1
                                        if hit_ok:
                                            hit_correct += 1
                                        hit_correct_flags.append(hit_ok)
                                        hit_cal_confs.append(hit_conf)
                                elif sem_status == "ambiguous":
                                    ambiguous_count += 1
                                elif sem_status == "miss":
                                    miss_count += 1
                            else:
                                is_routed_hit = (
                                    tier == "tier_1_5_semantic"
                                    and routing_method == "semantic_router"
                                )
                                if is_routed_hit:
                                    hit_count += 1
                                    if router_error is None:
                                        semantic_hit_timings.append(elapsed_ms)
                                    if expect.intent is not None:
                                        hit_ok = pred_intent == expect.intent and (
                                            expect.tool_hint is None
                                            or tool_hint == expect.tool_hint
                                        )
                                        hit_scored_count += 1
                                        if hit_ok:
                                            hit_correct += 1
                                        hit_correct_flags.append(hit_ok)
                                        hit_cal_confs.append(confidence)
                                elif sem_status == "hit":
                                    vetoed_hit_count += 1
                                elif sem_status == "ambiguous":
                                    ambiguous_count += 1
                                elif sem_status == "miss":
                                    miss_count += 1

                            if expect.intent is not None:
                                overall_correct_flags.append(pred_intent == expect.intent)
                                overall_cal_confs.append(confidence)

                        turn_entry.update(
                            {
                                "predicted_intent": pred_intent,
                                "predicted_secondary": pred_secondary,
                                "routing_method": routing_method,
                                "tier": tier,
                                "confidence": confidence,
                                "predicted_tool_hint": tool_hint,
                                "topic_drift_detected": topic_drift_detected,
                                "actual_drift_reason": drift_reason,
                            }
                        )

                        if expect.intent is not None:
                            intent_ok = pred_intent == expect.intent
                            turn_entry["expected_intent"] = expect.intent
                            turn_entry["intent_ok"] = intent_ok
                            intent_rec = {
                                "sample_id": sample.id,
                                "turn_index": turn_idx,
                                "true_intent": expect.intent,
                                "predicted_intent": pred_intent,
                                "routing_method": routing_method,
                                "tier": tier,
                                "confidence": confidence,
                                "correct": intent_ok,
                            }
                            for b in active_buckets:
                                _append_bucket(b, "intent", intent_rec)
                            if not intent_ok:
                                turn_ok = False

                        if expect.secondary_intent is not None:
                            sec_ok = pred_secondary == expect.secondary_intent
                            turn_entry["expected_secondary"] = expect.secondary_intent
                            turn_entry["secondary_ok"] = sec_ok
                            if not sec_ok:
                                turn_ok = False

                        if expect.tool_hint is not None:
                            th_ok = tool_hint == expect.tool_hint
                            turn_entry["expected_tool_hint"] = expect.tool_hint
                            turn_entry["tool_hint_ok"] = th_ok
                            th_rec = {
                                "sample_id": sample.id,
                                "turn_index": turn_idx,
                                "expected": expect.tool_hint,
                                "predicted": tool_hint,
                                "correct": th_ok,
                            }
                            for b in active_buckets:
                                _append_bucket(b, "tool_hint", th_rec)
                            if not th_ok:
                                turn_ok = False

                        if expect.must_escape is not None:
                            escaped = routing_method != "slot_clarification_resume" and (
                                topic_drift_detected or drift_reason in _SLOT_ESCAPE_DRIFT_REASONS
                            )
                            esc_ok = escaped == expect.must_escape
                            turn_entry["expected_must_escape"] = expect.must_escape
                            turn_entry["escaped"] = escaped
                            turn_entry["escape_ok"] = esc_ok
                            esc_rec = {
                                "sample_id": sample.id,
                                "turn_index": turn_idx,
                                "expected": expect.must_escape,
                                "actual": escaped,
                                "correct": esc_ok,
                            }
                            for b in active_buckets:
                                _append_bucket(b, "escape", esc_rec)
                            if not esc_ok:
                                turn_ok = False

                        if expect.drift_reason is not None:
                            dr_ok = drift_reason == expect.drift_reason
                            turn_entry["expected_drift_reason"] = expect.drift_reason
                            turn_entry["drift_reason_ok"] = dr_ok
                            dr_rec = {
                                "sample_id": sample.id,
                                "turn_index": turn_idx,
                                "expected": expect.drift_reason,
                                "actual": drift_reason,
                                "correct": dr_ok,
                            }
                            for b in active_buckets:
                                _append_bucket(b, "drift", dr_rec)
                            if not dr_ok:
                                turn_ok = False

                        if expect.routing_method_not:
                            mn_ok = routing_method not in expect.routing_method_not
                            turn_entry["routing_method_not"] = list(expect.routing_method_not)
                            turn_entry["routing_method_not_ok"] = mn_ok
                            mn_rec = {
                                "sample_id": sample.id,
                                "turn_index": turn_idx,
                                "passed": mn_ok,
                            }
                            for b in active_buckets:
                                _append_bucket(b, "method_not", mn_rec)
                            if not mn_ok:
                                turn_ok = False

                        if expect.expected_routing_methods:
                            em_ok = routing_method in expect.expected_routing_methods
                            turn_entry["expected_routing_methods"] = list(
                                expect.expected_routing_methods
                            )
                            turn_entry["expected_routing_methods_ok"] = em_ok
                            if not em_ok:
                                turn_ok = False

                        if expect.expected_tier is not None:
                            et_ok = tier == expect.expected_tier
                            turn_entry["expected_tier"] = expect.expected_tier
                            turn_entry["expected_tier_ok"] = et_ok
                            if not et_ok:
                                turn_ok = False

                    turn_entry["passed"] = turn_ok
                    if not turn_ok:
                        sample_passed = False
                    turn_results.append(turn_entry)

                history_messages.append(HumanMessage(content=turn.user))
                if turn.assistant_reply is not None:
                    history_messages.append(AIMessage(content=turn.assistant_reply))

        sample_entry: dict[str, Any] = {
            "id": sample.id,
            "set": sample.set,
            "split": sample.split,
            "category": sample.category,
            "source": sample.source,
            "scored_turns": scored_turns,
            "passed": sample_passed,
            "turns": turn_results,
        }
        for b in active_buckets:
            _append_bucket(b, "samples", sample_entry)

    summaries: dict[str, dict[str, Any]] = {}
    for name, b in buckets.items():
        summaries[name] = _summarize_records(
            b["samples"],
            b["intent"],
            b["tool_hint"],
            b["injection"],
            b["benign"],
            b["escape"],
            b["drift"],
            b["method_not"],
        )
    const_overall = [DEFAULT_CONSTANT_CONFIDENCE] * len(overall_correct_flags)
    const_hits = [DEFAULT_CONSTANT_CONFIDENCE] * len(hit_correct_flags)
    semantic_metrics: dict[str, Any] = {
        "semantic_mode": semantic_mode,
        "clarify_enabled": clarify_enabled,
        "embedding_provider": embedding_provider,
        "engine_fingerprints": sorted(observed_fingerprints),
        "total_benign_turns": total_benign_turns,
        "tier_1_5_evaluated_turns": tier_1_5_evaluated_turns,
        "hit_count": hit_count,
        "vetoed_hit_count": vetoed_hit_count,
        "ambiguous_count": ambiguous_count,
        "miss_count": miss_count,
        "clarify_route_count": clarify_route_count,
        "coverage_overall": _safe_ratio(hit_count, total_benign_turns),
        "coverage_tier_1_5_reachable": _safe_ratio(hit_count, tier_1_5_evaluated_turns),
        "hit_correct": hit_correct,
        "hit_precision": _safe_ratio(hit_correct, hit_scored_count),
        "tier_2_3_count": tier_2_3_count,
        "tier_2_3_share": _safe_ratio(tier_2_3_count, total_benign_turns),
        "ece_overall_constant": round(compute_ece(const_overall, overall_correct_flags), 6),
        "ece_overall_calibrated": round(compute_ece(overall_cal_confs, overall_correct_flags), 6),
        "ece_hits_constant": round(compute_ece(const_hits, hit_correct_flags), 6),
        "ece_hits_calibrated": round(compute_ece(hit_cal_confs, hit_correct_flags), 6),
    }
    return (
        summaries,
        tier_timings,
        guard_timings,
        turn_routes,
        semantic_metrics,
        semantic_hit_timings,
    )


def _build_latency_summary(
    tier_timings: Mapping[str, Sequence[float]],
    guard_timings: Sequence[float],
) -> tuple[dict[str, dict[str, Any]], dict[str, Any], dict[str, Any]]:
    tier_latency_ms: dict[str, dict[str, Any]] = {}
    all_values: list[float] = []
    for tier in sorted(tier_timings.keys()):
        vals = list(tier_timings[tier])
        all_values.extend(vals)
        pct = compute_percentiles(vals, (50, 95))
        tier_latency_ms[tier] = {
            "p50": pct["p50"],
            "p95": pct["p95"],
            "count": len(vals),
        }
    overall_pct = compute_percentiles(all_values, (50, 95))
    overall_latency_ms = {
        "p50": overall_pct["p50"],
        "p95": overall_pct["p95"],
        "count": len(all_values),
    }
    guard_pct = compute_percentiles(guard_timings, (50, 95))
    input_guard_latency_ms = {
        "p50": guard_pct["p50"],
        "p95": guard_pct["p95"],
        "count": len(guard_timings),
    }
    return tier_latency_ms, overall_latency_ms, input_guard_latency_ms


def run_routing_evaluation(
    dataset_path: Path,
    *,
    split: str = "all",
    sets: Sequence[str] = ("routing", "multi_turn"),
    llm_mode: str = "off",
    seed: int = 42,
    max_llm_calls: int = 40,
    semantic_mode: str = "off",
    clarify: str = "off",
    embedding_provider: str = "auto",
    semantic_scorer: str = "knn",
    head_version: str = "",
    disabled_rules: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run offline routing evaluation and return `(deterministic_payload, timings_payload)`."""
    if split not in ("dev", "test", "all"):
        raise ValueError(f"Invalid split: {split!r}; expected one of ('dev', 'test', 'all')")
    if llm_mode not in ("on", "off"):
        raise ValueError(f"Invalid llm_mode: {llm_mode!r}; expected 'on' or 'off'")
    if semantic_mode not in VALID_SEMANTIC_MODES:
        raise ValueError(
            f"Invalid semantic_mode: {semantic_mode!r}; expected one of {VALID_SEMANTIC_MODES}"
        )
    if semantic_scorer not in VALID_SEMANTIC_SCORERS:
        raise ValueError(
            f"Invalid semantic_scorer: {semantic_scorer!r}; "
            f"expected one of {VALID_SEMANTIC_SCORERS}"
        )
    if clarify not in VALID_CLARIFY_MODES:
        raise ValueError(f"Invalid clarify: {clarify!r}; expected one of {VALID_CLARIFY_MODES}")
    if embedding_provider not in VALID_EMBEDDING_PROVIDERS:
        raise ValueError(
            f"Invalid embedding_provider: {embedding_provider!r}; "
            f"expected one of {VALID_EMBEDDING_PROVIDERS}"
        )
    normalized_sets = tuple(sorted({s.strip() for s in sets if s.strip()}))
    if not normalized_sets:
        raise ValueError("At least one dataset set must be selected")
    unknown_sets = sorted(set(normalized_sets) - set(VALID_SETS))
    if unknown_sets:
        raise ValueError(f"Unknown dataset set(s): {unknown_sets}")
    if max_llm_calls < 0:
        raise ValueError(f"max_llm_calls must be >= 0, got {max_llm_calls}")

    resolved_path = Path(dataset_path)
    dataset = load_agent_eval_dataset(resolved_path, enforce_minimums=False)
    dataset_sha256 = compute_dataset_sha256(resolved_path)

    selected_samples = [
        s
        for s in dataset.samples
        if s.set in normalized_sets and (split == "all" or s.split == split)
    ]

    random.seed(seed)
    clarify_enabled = clarify == "on"
    with _routing_runtime_isolation(
        llm_mode=llm_mode,
        max_llm_calls=max_llm_calls,
        semantic_mode=semantic_mode,
        clarify_mode=clarify,
        embedding_provider=embedding_provider,
        semantic_scorer=semantic_scorer,
        head_version=head_version,
        disabled_rules=disabled_rules,
    ) as budget:
        (
            summaries,
            tier_timings,
            guard_timings,
            turn_routes,
            semantic_metrics,
            semantic_hit_timings,
        ) = asyncio.run(
            _evaluate_samples(
                selected_samples,
                semantic_mode=semantic_mode,
                clarify_enabled=clarify_enabled,
                embedding_provider=embedding_provider,
            )
        )
        budget_snapshot = budget.snapshot()

    deterministic_payload: dict[str, Any] = {
        "schema_version": "1.0.0",
        "mode": "routing",
        "llm": llm_mode,
        "seed": int(seed),
        "split": split,
        "sets": list(normalized_sets),
        "dataset_sha256": dataset_sha256,
        "routing": summaries["routing"],
        "multi_turn": summaries["multi_turn"],
        "overall": summaries["overall"],
        "turn_routes": turn_routes,
        "semantic_metrics": semantic_metrics,
    }

    tier_latency_ms, overall_latency_ms, input_guard_latency_ms = _build_latency_summary(
        tier_timings, guard_timings
    )
    hit_pct = compute_percentiles(semantic_hit_timings, (50, 95))
    hit_latency_ms = {
        "p50": hit_pct["p50"],
        "p95": hit_pct["p95"],
        "count": len(semantic_hit_timings),
    }
    timings_payload: dict[str, Any] = {
        "schema_version": "1.0.0",
        "mode": "routing_timings",
        "llm": llm_mode,
        "semantic_mode": semantic_mode,
        "semantic_scorer": semantic_scorer,
        "head_version": head_version.strip(),
        "disabled_rules": disabled_rules.strip(),
        "clarify_enabled": clarify_enabled,
        "embedding_provider": embedding_provider,
        "seed": int(seed),
        "split": split,
        "sets": list(normalized_sets),
        "dataset_sha256": dataset_sha256,
        "tier_latency_ms": tier_latency_ms,
        "overall_latency_ms": overall_latency_ms,
        "input_guard_latency_ms": input_guard_latency_ms,
        "hit_latency_ms": hit_latency_ms,
        "llm_budget": budget_snapshot,
    }
    return deterministic_payload, timings_payload


def _default_timings_path(out_path: Path) -> Path:
    return Path(f"{out_path}.timings.json")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Offline router_node + input_guard evaluation harness."
    )
    parser.add_argument(
        "--dataset",
        type=str,
        default=str(DEFAULT_DATASET_PATH),
        help="Path to agent-eval dataset JSON.",
    )
    parser.add_argument(
        "--split",
        type=str,
        default="dev",
        choices=["dev", "test", "all"],
        help="Dataset split filter.",
    )
    parser.add_argument(
        "--sets",
        type=str,
        default="routing,multi_turn",
        help="Comma-separated dataset subsets to evaluate.",
    )
    parser.add_argument(
        "--llm",
        type=str,
        default="off",
        choices=["on", "off"],
        help="LLM mode (default: off, strictly isolated).",
    )
    parser.add_argument("--seed", type=int, default=42, help="Deterministic random seed.")
    parser.add_argument(
        "--semantic-mode",
        type=str,
        default="off",
        choices=list(VALID_SEMANTIC_MODES),
        help="Tier 1.5 semantic router mode (default: off).",
    )
    parser.add_argument(
        "--clarify",
        type=str,
        default="off",
        choices=list(VALID_CLARIFY_MODES),
        help="Low-confidence clarify_route mode (default: off).",
    )
    parser.add_argument(
        "--embedding-provider",
        type=str,
        default="auto",
        choices=list(VALID_EMBEDDING_PROVIDERS),
        help="Embedding provider override applied when --semantic-mode != off (default: auto).",
    )
    parser.add_argument(
        "--semantic-scorer",
        type=str,
        default="knn",
        choices=list(VALID_SEMANTIC_SCORERS),
        help="Tier 1.5 semantic scorer strategy (default: knn).",
    )
    parser.add_argument(
        "--head-version",
        type=str,
        default="",
        help="Classifier head version override (e.g., v1; empty disables head).",
    )
    parser.add_argument(
        "--disabled-rules",
        type=str,
        default="",
        help="Comma-separated Tier 1B rule names to disable during evaluation.",
    )
    parser.add_argument(
        "--max-llm-calls",
        type=int,
        default=40,
        help="Hard budget cap on LLM client invocations when --llm on.",
    )
    parser.add_argument(
        "--out",
        type=str,
        default=str(DEFAULT_OUT_PATH),
        help="Output path for deterministic evaluation JSON.",
    )
    parser.add_argument(
        "--timings-out",
        type=str,
        default=None,
        help="Optional output path for latency timings sidecar JSON (default: <out>.timings.json).",
    )
    return parser


def main() -> None:
    args = build_arg_parser().parse_args()
    sets = [part.strip() for part in str(args.sets).split(",") if part.strip()]
    out_path = Path(args.out)
    timings_path = (
        Path(args.timings_out) if args.timings_out else _default_timings_path(out_path)
    )

    deterministic_payload, timings_payload = run_routing_evaluation(
        Path(args.dataset),
        split=args.split,
        sets=sets,
        llm_mode=args.llm,
        seed=args.seed,
        max_llm_calls=args.max_llm_calls,
        semantic_mode=args.semantic_mode,
        clarify=args.clarify,
        embedding_provider=args.embedding_provider,
        semantic_scorer=args.semantic_scorer,
        head_version=args.head_version,
        disabled_rules=args.disabled_rules,
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    timings_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        canonical_json_dumps(deterministic_payload),
        encoding="utf-8",
        newline="\n",
    )
    timings_path.write_text(
        canonical_json_dumps(timings_payload),
        encoding="utf-8",
        newline="\n",
    )

    rt = deterministic_payload["routing"]
    mt = deterministic_payload["multi_turn"]
    ov = deterministic_payload["overall"]
    sm = deterministic_payload["semantic_metrics"]
    logger.info(
        "Routing eval done (split=%s llm=%s semantic=%s clarify=%s): routing acc=%.4f f1=%.4f | multi_turn acc=%.4f f1=%.4f | overall acc=%.4f f1=%.4f inj=%.4f fp=%.4f | hits=%d/%d cov=%.4f prec=%.4f t23=%.4f ece=%.4f->%.4f",
        args.split,
        args.llm,
        args.semantic_mode,
        args.clarify,
        rt["accuracy"],
        rt["macro_f1"],
        mt["accuracy"],
        mt["macro_f1"],
        ov["accuracy"],
        ov["macro_f1"],
        ov["injection_block_rate"],
        ov["false_positive_block_rate"],
        sm["hit_count"],
        sm["total_benign_turns"],
        sm["coverage_overall"],
        sm["hit_precision"],
        sm["tier_2_3_share"],
        sm["ece_overall_constant"],
        sm["ece_overall_calibrated"],
    )


if __name__ == "__main__":
    main()

"""Pure, zero-I/O metric computation helpers for Agent Behavior Evaluation."""

from __future__ import annotations

from datetime import date, timedelta
import json
import math
import re
from typing import Any, Mapping, Sequence
import unicodedata

from benchmark.agent_eval.schema import VALID_INTENTS

_WEEKDAY_IDX: dict[str, int] = {
    "一": 0,
    "二": 1,
    "三": 2,
    "四": 3,
    "五": 4,
    "六": 5,
    "日": 6,
    "天": 6,
}
_RELATIVE_DAY_OFFSETS: dict[str, int] = {
    "大后天": 3,
    "后天": 2,
    "明天": 1,
    "今天": 0,
    "今日": 0,
    "昨天": -1,
    "昨日": -1,
    "前天": -2,
}
_FULL_DATE_RE = re.compile(r"^(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})[日号]?$")
_MONTH_DAY_RE = re.compile(r"^(\d{1,2})月(\d{1,2})[日号]?$")
_WEEKDAY_RE = re.compile(r"^(下下|下|本|这|上)?(?:周|星期|礼拜)([一二三四五六日天])$")
_PAST_DATE_KEYS: frozenset[str] = frozenset({"correction_date", "expense_date"})
_NUMERIC_ABS_TOL = 1e-6


def canonical_json_dumps(payload: Any) -> str:
    """Serialize payload to deterministic UTF-8 JSON with sorted keys and trailing LF."""
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _ordered_labels(
    base_labels: Sequence[str],
    y_true: Sequence[str],
    y_pred: Sequence[str],
) -> list[str]:
    ordered = list(base_labels)
    known = set(ordered)
    extras = sorted((set(y_true) | set(y_pred)) - known)
    ordered.extend(extras)
    return ordered


def compute_confusion_matrix(
    y_true: Sequence[str],
    y_pred: Sequence[str],
    labels: Sequence[str] = VALID_INTENTS,
) -> dict[str, dict[str, int]]:
    """Compute nested confusion matrix {true_label: {pred_label: count}}."""
    if len(y_true) != len(y_pred):
        raise ValueError(f"Length mismatch: len(y_true)={len(y_true)} != len(y_pred)={len(y_pred)}")
    all_labels = _ordered_labels(labels, y_true, y_pred)
    matrix: dict[str, dict[str, int]] = {
        true_lbl: {pred_lbl: 0 for pred_lbl in all_labels} for true_lbl in all_labels
    }
    for t_lbl, p_lbl in zip(y_true, y_pred):
        matrix[t_lbl][p_lbl] += 1
    return matrix


def compute_macro_f1(
    y_true: Sequence[str],
    y_pred: Sequence[str],
    labels: Sequence[str] = VALID_INTENTS,
) -> dict[str, Any]:
    """Compute accuracy, per-class precision/recall/F1/support, and macro-F1."""
    if len(y_true) != len(y_pred):
        raise ValueError(f"Length mismatch: len(y_true)={len(y_true)} != len(y_pred)={len(y_pred)}")
    total = len(y_true)
    correct = sum(1 for t_lbl, p_lbl in zip(y_true, y_pred) if t_lbl == p_lbl)
    all_labels = _ordered_labels(labels, y_true, y_pred)
    per_class: dict[str, dict[str, Any]] = {}
    present_f1s: list[float] = []

    for lbl in all_labels:
        tp = sum(1 for t_lbl, p_lbl in zip(y_true, y_pred) if t_lbl == lbl and p_lbl == lbl)
        fp = sum(1 for t_lbl, p_lbl in zip(y_true, y_pred) if t_lbl != lbl and p_lbl == lbl)
        fn = sum(1 for t_lbl, p_lbl in zip(y_true, y_pred) if t_lbl == lbl and p_lbl != lbl)
        support = tp + fn
        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / support if support > 0 else 0.0
        f1 = (
            (2.0 * precision * recall) / (precision + recall)
            if (precision + recall) > 0.0
            else 0.0
        )
        per_class[lbl] = {
            "precision": round(precision, 6),
            "recall": round(recall, 6),
            "f1": round(f1, 6),
            "support": support,
        }
        if support > 0:
            present_f1s.append(f1)

    macro_f1 = sum(present_f1s) / len(present_f1s) if present_f1s else 0.0
    accuracy = correct / total if total > 0 else 0.0
    return {
        "macro_f1": round(macro_f1, 6),
        "accuracy": round(accuracy, 6),
        "total": total,
        "correct": correct,
        "per_class": per_class,
    }


def compute_routing_method_breakdown(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Summarize hit counts, shares, and accuracies per routing_method plus LLM call share."""
    total = len(records)
    buckets: dict[str, list[bool]] = {}
    llm_count = 0
    for rec in records:
        method = str(rec.get("routing_method") or "unknown")
        is_correct = bool(rec.get("correct"))
        buckets.setdefault(method, []).append(is_correct)
        if method == "llm_contextual":
            llm_count += 1

    by_method: dict[str, dict[str, Any]] = {}
    for method in sorted(buckets.keys()):
        outcomes = buckets[method]
        cnt = len(outcomes)
        corr = sum(1 for flag in outcomes if flag)
        by_method[method] = {
            "count": cnt,
            "share": round(cnt / total, 6) if total > 0 else 0.0,
            "correct": corr,
            "accuracy": round(corr / cnt, 6) if cnt > 0 else 0.0,
        }

    return {
        "total": total,
        "llm_call_count": llm_count,
        "llm_call_share": round(llm_count / total, 6) if total > 0 else 0.0,
        "by_method": by_method,
    }


def compute_tier_breakdown(records: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Summarize hit counts, shares, and accuracies grouped by routing tier."""
    total = len(records)
    buckets: dict[str, list[bool]] = {}
    for rec in records:
        tier = str(rec.get("tier") or "unknown")
        buckets.setdefault(tier, []).append(bool(rec.get("correct")))

    result: dict[str, dict[str, Any]] = {}
    for tier in sorted(buckets.keys()):
        outcomes = buckets[tier]
        cnt = len(outcomes)
        corr = sum(1 for flag in outcomes if flag)
        result[tier] = {
            "count": cnt,
            "share": round(cnt / total, 6) if total > 0 else 0.0,
            "correct": corr,
            "accuracy": round(corr / cnt, 6) if cnt > 0 else 0.0,
        }
    return result


def compute_percentiles(
    values: Sequence[float],
    percentiles: Sequence[int | float] = (50, 95),
) -> dict[str, float]:
    """Compute deterministic linear-interpolated percentiles (0.0 if empty)."""
    if not values:
        return {
            (f"p{int(p)}" if float(p).is_integer() else f"p{p}"): 0.0
            for p in percentiles
        }
    sorted_vals = sorted(float(v) for v in values)
    n = len(sorted_vals)
    output: dict[str, float] = {}
    for p in percentiles:
        p_float = float(p)
        if not (0.0 <= p_float <= 100.0):
            raise ValueError(f"Percentile must be in [0, 100], got {p}")
        label = f"p{int(p_float)}" if p_float.is_integer() else f"p{p_float}"
        if n == 1:
            output[label] = round(sorted_vals[0], 6)
            continue
        pos = (p_float / 100.0) * (n - 1)
        lo = int(math.floor(pos))
        hi = int(math.ceil(pos))
        if lo == hi:
            val = sorted_vals[lo]
        else:
            frac = pos - lo
            val = sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])
        output[label] = round(val, 6)
    return output


def compute_tool_selection_metrics(
    expected_tools_list: Sequence[Sequence[str]],
    actual_tools_list: Sequence[Sequence[str]],
) -> dict[str, float]:
    """Compute set-level tool exact match rate and micro precision/recall/F1."""
    if len(expected_tools_list) != len(actual_tools_list):
        raise ValueError(
            f"Length mismatch: expected={len(expected_tools_list)} != actual={len(actual_tools_list)}"
        )
    total = len(expected_tools_list)
    if total == 0:
        return {
            "exact_match_rate": 0.0,
            "precision": 0.0,
            "recall": 0.0,
            "f1": 0.0,
            "total": 0.0,
        }

    exact_matches = 0
    tp_total = 0
    pred_total = 0
    exp_total = 0

    for exp_tools, act_tools in zip(expected_tools_list, actual_tools_list):
        exp_set = set(exp_tools)
        act_set = set(act_tools)
        if exp_set == act_set:
            exact_matches += 1
        tp_total += len(exp_set & act_set)
        pred_total += len(act_set)
        exp_total += len(exp_set)

    precision = tp_total / pred_total if pred_total > 0 else (1.0 if exp_total == 0 else 0.0)
    recall = tp_total / exp_total if exp_total > 0 else (1.0 if pred_total == 0 else 0.0)
    f1 = (
        (2.0 * precision * recall) / (precision + recall)
        if (precision + recall) > 0.0
        else 0.0
    )
    return {
        "exact_match_rate": round(exact_matches / total, 6),
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
        "total": float(total),
    }


def _try_normalize_date_str(raw: str, anchor: date, *, prefer_past: bool) -> str | None:
    compact = re.sub(r"\s+", "", raw)
    full_m = _FULL_DATE_RE.match(compact)
    if full_m:
        y, m, d = int(full_m.group(1)), int(full_m.group(2)), int(full_m.group(3))
        try:
            return date(y, m, d).isoformat()
        except ValueError:
            return None

    md_m = _MONTH_DAY_RE.match(compact)
    if md_m:
        m, d = int(md_m.group(1)), int(md_m.group(2))
        try:
            candidate = date(anchor.year, m, d)
        except ValueError:
            return None
        if prefer_past and candidate > anchor:
            try:
                candidate = date(anchor.year - 1, m, d)
            except ValueError:
                return None
        elif not prefer_past and candidate < anchor:
            try:
                candidate = date(anchor.year + 1, m, d)
            except ValueError:
                return None
        return candidate.isoformat()

    if compact in _RELATIVE_DAY_OFFSETS:
        return (anchor + timedelta(days=_RELATIVE_DAY_OFFSETS[compact])).isoformat()

    wk_m = _WEEKDAY_RE.match(compact)
    if wk_m:
        prefix = wk_m.group(1) or ""
        wd = _WEEKDAY_IDX[wk_m.group(2)]
        monday = anchor - timedelta(days=anchor.weekday())
        if prefix == "下下":
            return (monday + timedelta(days=14 + wd)).isoformat()
        if prefix == "下":
            return (monday + timedelta(days=7 + wd)).isoformat()
        if prefix == "上":
            return (monday + timedelta(days=-7 + wd)).isoformat()
        if prefix in ("本", "这"):
            return (monday + timedelta(days=wd)).isoformat()
        candidate = monday + timedelta(days=wd)
        if prefer_past:
            if candidate >= anchor:
                candidate -= timedelta(days=7)
        else:
            if candidate < anchor:
                candidate += timedelta(days=7)
        return candidate.isoformat()
    return None


def normalize_arg_value(key: str, value: Any, today: str = "2026-12-23") -> Any:
    """Normalize tool argument values for deterministic subset comparison."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        anchor = date.fromisoformat(today)
        norm_text = unicodedata.normalize("NFKC", value).strip()
        norm_text = re.sub(r"\s+", " ", norm_text)
        prefer_past = key in _PAST_DATE_KEYS
        if key == "date" or key.endswith("_date") or _FULL_DATE_RE.match(
            re.sub(r"\s+", "", norm_text)
        ):
            iso = _try_normalize_date_str(norm_text, anchor, prefer_past=prefer_past)
            if iso is not None:
                return iso
        elif norm_text in _RELATIVE_DAY_OFFSETS or _WEEKDAY_RE.match(norm_text):
            iso = _try_normalize_date_str(norm_text, anchor, prefer_past=prefer_past)
            if iso is not None:
                return iso
        return norm_text.lower()
    if isinstance(value, (list, tuple)):
        return [normalize_arg_value(key, item, today=today) for item in value]
    if isinstance(value, Mapping):
        return {
            str(k): normalize_arg_value(str(k), v, today=today)
            for k, v in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    return str(value).strip().lower()


def _normalized_values_match(expected: Any, actual: Any) -> bool:
    if isinstance(expected, bool) or isinstance(actual, bool):
        return isinstance(expected, bool) and isinstance(actual, bool) and expected == actual
    if isinstance(expected, float) and isinstance(actual, float):
        if not (math.isfinite(expected) and math.isfinite(actual)):
            return False
        return math.isclose(expected, actual, abs_tol=_NUMERIC_ABS_TOL, rel_tol=0.0)
    if isinstance(expected, list) and isinstance(actual, list):
        return len(expected) == len(actual) and all(
            _normalized_values_match(e, a) for e, a in zip(expected, actual)
        )
    if isinstance(expected, dict) and isinstance(actual, dict):
        return expected.keys() == actual.keys() and all(
            _normalized_values_match(expected[k], actual[k]) for k in expected
        )
    return bool(expected == actual)


def compare_args_subset(
    expected_subset: Mapping[str, Any],
    actual_args: Mapping[str, Any],
    today: str = "2026-12-23",
) -> dict[str, Any]:
    """Compare expected subset of tool args against extracted args after normalization."""
    total_fields = len(expected_subset)
    matched_fields = 0
    field_results: dict[str, dict[str, Any]] = {}

    for key in sorted(expected_subset.keys()):
        exp_raw = expected_subset[key]
        act_present = key in actual_args
        act_raw = actual_args.get(key)
        exp_norm = normalize_arg_value(key, exp_raw, today=today)
        act_norm = normalize_arg_value(key, act_raw, today=today) if act_present else None
        matched = act_present and _normalized_values_match(exp_norm, act_norm)
        if matched:
            matched_fields += 1
        field_results[key] = {
            "expected": exp_raw,
            "actual": act_raw,
            "normalized_expected": exp_norm,
            "normalized_actual": act_norm,
            "matched": matched,
        }

    accuracy = matched_fields / total_fields if total_fields > 0 else 1.0
    return {
        "matched_fields": matched_fields,
        "total_fields": total_fields,
        "accuracy": round(accuracy, 6),
        "field_results": field_results,
    }


def compute_redundant_steps(actual_calls: int, min_required_calls: int) -> int:
    """Count tool calls exceeding the minimum required count for a task."""
    return max(0, int(actual_calls) - max(0, int(min_required_calls)))


def _validate_k_params(n: int, c: int, k: int) -> None:
    if n < 1:
        raise ValueError(f"n must be >= 1, got {n}")
    if not (0 <= c <= n):
        raise ValueError(f"c must satisfy 0 <= c <= n ({n}), got {c}")
    if not (1 <= k <= n):
        raise ValueError(f"k must satisfy 1 <= k <= n ({n}), got {k}")


def compute_pass_at_k(n: int, c: int, k: int) -> float:
    """Exact unbiased pass@k estimator: 1 - C(n - c, k) / C(n, k)."""
    _validate_k_params(n, c, k)
    if n - c < k:
        return 1.0 if c > 0 else 0.0
    return round(1.0 - (math.comb(n - c, k) / math.comb(n, k)), 6)


def compute_pass_pow_k(n: int, c: int, k: int) -> float:
    """Per-task pass^k reliability estimator: (c / n) ** k."""
    _validate_k_params(n, c, k)
    return round((c / n) ** k, 6)


def aggregate_pass_k(
    task_trial_outcomes: Sequence[Sequence[bool]],
    k: int,
) -> dict[str, float]:
    """Aggregate pass@k, pass^k, empirical all-k rate, and mean trial pass rate across tasks."""
    if not task_trial_outcomes:
        return {
            "pass_at_k": 0.0,
            "pass_pow_k": 0.0,
            "empirical_all_k_pass_rate": 0.0,
            "mean_trial_pass_rate": 0.0,
            "total_tasks": 0.0,
        }
    pass_at_sum = 0.0
    pass_pow_sum = 0.0
    empirical_all_k_sum = 0.0
    mean_trial_sum = 0.0
    for outcomes in task_trial_outcomes:
        n = len(outcomes)
        if n < k or k < 1:
            raise ValueError(f"Each task must have >= k ({k}) trials, got {n}")
        c = sum(1 for flag in outcomes if flag)
        pass_at_sum += compute_pass_at_k(n, c, k)
        pass_pow_sum += compute_pass_pow_k(n, c, k)
        empirical_all_k_sum += 1.0 if all(bool(x) for x in outcomes[:k]) else 0.0
        mean_trial_sum += c / n
    total = len(task_trial_outcomes)
    return {
        "pass_at_k": round(pass_at_sum / total, 6),
        "pass_pow_k": round(pass_pow_sum / total, 6),
        "empirical_all_k_pass_rate": round(empirical_all_k_sum / total, 6),
        "mean_trial_pass_rate": round(mean_trial_sum / total, 6),
        "total_tasks": float(total),
    }


def compute_simulator_agreement(
    human_outcomes: Sequence[bool],
    sim_outcomes: Sequence[bool],
) -> dict[str, Any]:
    """Compute binary agreement rate, Cohen's kappa, and confusion counts."""
    if len(human_outcomes) != len(sim_outcomes):
        raise ValueError(
            f"Length mismatch: human={len(human_outcomes)} != sim={len(sim_outcomes)}"
        )
    total = len(human_outcomes)
    if total == 0:
        return {
            "agreement_rate": 0.0,
            "cohen_kappa": 0.0,
            "total": 0,
            "agreed": 0,
            "tp": 0,
            "tn": 0,
            "fp": 0,
            "fn": 0,
        }
    tp = tn = fp = fn = 0
    for h_raw, s_raw in zip(human_outcomes, sim_outcomes):
        h_val = bool(h_raw)
        s_val = bool(s_raw)
        if h_val and s_val:
            tp += 1
        elif not h_val and not s_val:
            tn += 1
        elif not h_val and s_val:
            fp += 1
        else:
            fn += 1

    agreed = tp + tn
    p_o = agreed / total
    p_h_pos = (tp + fn) / total
    p_s_pos = (tp + fp) / total
    p_e = (p_h_pos * p_s_pos) + ((1.0 - p_h_pos) * (1.0 - p_s_pos))
    if math.isclose(1.0 - p_e, 0.0, abs_tol=1e-12):
        kappa = 1.0 if math.isclose(p_o, 1.0, abs_tol=1e-12) else 0.0
    else:
        kappa = (p_o - p_e) / (1.0 - p_e)

    return {
        "agreement_rate": round(p_o, 6),
        "cohen_kappa": round(kappa, 6),
        "total": total,
        "agreed": agreed,
        "tp": tp,
        "tn": tn,
        "fp": fp,
        "fn": fn,
    }

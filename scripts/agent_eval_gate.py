"""Regression gate comparing current Agent Behavior Evaluation outputs against baseline."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Mapping, Optional, Sequence

DEFAULT_BASELINE_PATH = Path("benchmark/agent_baseline.json")

HIGHER_IS_BETTER_METRICS: tuple[tuple[str, str, str], ...] = (
    ("routing.accuracy", "routing", "accuracy"),
    ("routing.macro_f1", "routing", "macro_f1"),
    ("routing.tool_hint_exact_accuracy", "routing", "tool_hint_exact_accuracy"),
    ("routing.injection_block_rate", "routing", "injection_block_rate"),
    ("multi_turn.accuracy", "multi_turn", "accuracy"),
    ("multi_turn.macro_f1", "multi_turn", "macro_f1"),
    ("overall.accuracy", "overall", "accuracy"),
    ("overall.macro_f1", "overall", "macro_f1"),
    ("trajectory.e2e_success_rate", "trajectory", "e2e_success_rate"),
    ("trajectory.tool_exact_match_rate", "trajectory", "tool_exact_match_rate"),
    ("trajectory.tool_precision", "trajectory", "tool_precision"),
    ("trajectory.tool_recall", "trajectory", "tool_recall"),
    ("trajectory.args_subset_accuracy", "trajectory", "args_subset_accuracy"),
    ("trajectory.pass_at_k", "trajectory", "pass_at_k"),
    ("trajectory.pass_pow_k", "trajectory", "pass_pow_k"),
    ("simulator_calibration.agreement_rate", "simulator_calibration", "agreement_rate"),
)

LOWER_IS_BETTER_METRICS: tuple[tuple[str, str, str], ...] = (
    ("routing.false_positive_block_rate", "routing", "false_positive_block_rate"),
    ("overall.false_positive_block_rate", "overall", "false_positive_block_rate"),
    ("trajectory.avg_redundant_steps", "trajectory", "avg_redundant_steps"),
)

DEFAULT_MAX_DROP = 0.005
DEFAULT_MAX_INCREASE_FP = 0.005
DEFAULT_MAX_INCREASE_REDUNDANT = 0.05
DEFAULT_MIN_SIMULATOR_AGREEMENT = 0.80


def _to_float(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _resolve_tolerance(
    tolerances: Mapping[str, Any],
    kind: str,
    metric_name: str,
    fallback: float,
) -> float:
    by_metric = tolerances.get(f"{kind}_by_metric")
    if isinstance(by_metric, Mapping) and metric_name in by_metric:
        val = _to_float(by_metric[metric_name])
        if val is not None:
            return val
    raw = tolerances.get(kind)
    if isinstance(raw, Mapping):
        if metric_name in raw:
            val = _to_float(raw[metric_name])
            if val is not None:
                return val
        default_val = _to_float(raw.get("default"))
        if default_val is not None:
            return default_val
        return fallback
    scalar = _to_float(raw)
    return scalar if scalar is not None else fallback


def _extract_section(
    payload: Optional[Mapping[str, Any]],
    section: str,
) -> Optional[Mapping[str, Any]]:
    if not isinstance(payload, Mapping):
        return None
    if section in ("routing", "multi_turn", "overall"):
        if section in payload and isinstance(payload[section], Mapping):
            candidate = payload[section]
            if "accuracy" in candidate or "macro_f1" in candidate:
                return candidate
        nested = payload.get("routing")
        if isinstance(nested, Mapping) and section in nested and isinstance(nested[section], Mapping):
            return nested[section]
        if section == "routing" and isinstance(nested, Mapping):
            if "accuracy" in nested or "macro_f1" in nested:
                return nested
        return None
    if section == "trajectory":
        traj = payload.get("trajectory")
        if isinstance(traj, Mapping):
            inner = traj.get("trajectory")
            if isinstance(inner, Mapping) and ("e2e_success_rate" in inner or "pass_pow_k" in inner):
                return inner
            if "e2e_success_rate" in traj or "pass_pow_k" in traj:
                return traj
        if "e2e_success_rate" in payload or "pass_pow_k" in payload:
            return payload
        return None
    if section == "simulator_calibration":
        cal = payload.get("simulator_calibration")
        if isinstance(cal, Mapping) and "agreement_rate" in cal:
            return cal
        if "agreement_rate" in payload:
            return payload
        return None
    return None


def _check_dataset_hash(
    label: str,
    baseline_hash: Optional[str],
    payload: Mapping[str, Any],
    *,
    allow_dataset_change: bool,
    checks: list[dict[str, Any]],
    failures: list[str],
    warnings: list[str],
) -> None:
    if not baseline_hash:
        return
    current_hash = payload.get("dataset_sha256")
    if current_hash is None:
        msg = f"{label}.dataset_sha256 missing in current payload"
        if allow_dataset_change:
            warnings.append(msg)
            checks.append(
                {
                    "metric": f"{label}.dataset_sha256",
                    "direction": "equal",
                    "baseline": baseline_hash[:12],
                    "current": None,
                    "tolerance": 0.0,
                    "delta": None,
                    "passed": True,
                    "note": "allowed_missing",
                }
            )
        else:
            failures.append(msg)
            checks.append(
                {
                    "metric": f"{label}.dataset_sha256",
                    "direction": "equal",
                    "baseline": baseline_hash[:12],
                    "current": None,
                    "tolerance": 0.0,
                    "delta": None,
                    "passed": False,
                    "note": "missing",
                }
            )
        return

    if str(current_hash) == str(baseline_hash):
        checks.append(
            {
                "metric": f"{label}.dataset_sha256",
                "direction": "equal",
                "baseline": str(baseline_hash)[:12],
                "current": str(current_hash)[:12],
                "tolerance": 0.0,
                "delta": 0.0,
                "passed": True,
            }
        )
        return

    msg = (
        f"{label}.dataset_sha256 mismatch: baseline={str(baseline_hash)[:12]} "
        f"current={str(current_hash)[:12]}"
    )
    if allow_dataset_change:
        warnings.append(msg + " (allowed via --allow-dataset-change)")
        checks.append(
            {
                "metric": f"{label}.dataset_sha256",
                "direction": "equal",
                "baseline": str(baseline_hash)[:12],
                "current": str(current_hash)[:12],
                "tolerance": 0.0,
                "delta": None,
                "passed": True,
                "note": "allowed_change",
            }
        )
    else:
        failures.append(msg)
        checks.append(
            {
                "metric": f"{label}.dataset_sha256",
                "direction": "equal",
                "baseline": str(baseline_hash)[:12],
                "current": str(current_hash)[:12],
                "tolerance": 0.0,
                "delta": None,
                "passed": False,
                "note": "mismatch",
            }
        )


def evaluate_gate(
    baseline: Mapping[str, Any],
    current_routing: Optional[Mapping[str, Any]] = None,
    current_trajectory: Optional[Mapping[str, Any]] = None,
    current_calibration: Optional[Mapping[str, Any]] = None,
    *,
    allow_dataset_change: bool = False,
) -> dict[str, Any]:
    """Compare baseline metrics against current routing, trajectory, and calibration payloads."""
    eff_trajectory: Optional[Mapping[str, Any]] = current_trajectory
    eff_calibration: Optional[Mapping[str, Any]] = current_calibration
    if eff_trajectory is None and isinstance(current_routing, Mapping):
        if _extract_section(current_routing, "trajectory") is not None:
            eff_trajectory = current_routing
    if eff_calibration is None and isinstance(current_routing, Mapping):
        if _extract_section(current_routing, "simulator_calibration") is not None:
            eff_calibration = current_routing

    checks: list[dict[str, Any]] = []
    failures: list[str] = []
    warnings: list[str] = []

    raw_tolerances = baseline.get("tolerances")
    tolerances: Mapping[str, Any] = raw_tolerances if isinstance(raw_tolerances, Mapping) else {}
    baseline_hash = baseline.get("dataset_sha256")
    baseline_hash_str = str(baseline_hash) if baseline_hash else None

    if isinstance(current_routing, Mapping):
        _check_dataset_hash(
            "routing",
            baseline_hash_str,
            current_routing,
            allow_dataset_change=allow_dataset_change,
            checks=checks,
            failures=failures,
            warnings=warnings,
        )
    if isinstance(current_trajectory, Mapping):
        _check_dataset_hash(
            "trajectory",
            baseline_hash_str,
            current_trajectory,
            allow_dataset_change=allow_dataset_change,
            checks=checks,
            failures=failures,
            warnings=warnings,
        )

    source_by_section: dict[str, Optional[Mapping[str, Any]]] = {
        "routing": current_routing,
        "multi_turn": current_routing,
        "overall": current_routing,
        "trajectory": eff_trajectory,
        "simulator_calibration": eff_calibration,
    }

    min_sim_agreement = _to_float(tolerances.get("min_simulator_agreement"))
    if min_sim_agreement is None:
        min_sim_agreement = DEFAULT_MIN_SIMULATOR_AGREEMENT

    for metric_name, section, field in HIGHER_IS_BETTER_METRICS:
        cur_payload = source_by_section[section]
        if cur_payload is None:
            continue
        base_sec = _extract_section(baseline, section)
        cur_sec = _extract_section(cur_payload, section)
        if base_sec is None or cur_sec is None:
            warnings.append(f"{metric_name}: section {section!r} missing in baseline or current payload")
            continue
        base_val = _to_float(base_sec.get(field))
        cur_val = _to_float(cur_sec.get(field))
        if base_val is None or cur_val is None:
            warnings.append(f"{metric_name}: numeric value missing")
            continue

        max_drop = _resolve_tolerance(tolerances, "max_drop", metric_name, DEFAULT_MAX_DROP)
        threshold = base_val - max_drop
        if metric_name == "simulator_calibration.agreement_rate":
            threshold = max(threshold, min_sim_agreement)
        delta = cur_val - base_val
        passed = cur_val + 1e-12 >= threshold
        checks.append(
            {
                "metric": metric_name,
                "direction": "higher",
                "baseline": round(base_val, 6),
                "current": round(cur_val, 6),
                "tolerance": round(max_drop, 6),
                "threshold": round(threshold, 6),
                "delta": round(delta, 6),
                "passed": passed,
            }
        )
        if not passed:
            failures.append(
                f"{metric_name} regressed: current={cur_val:.6f} < threshold={threshold:.6f} "
                f"(baseline={base_val:.6f}, max_drop={max_drop:.6f})"
            )

    for metric_name, section, field in LOWER_IS_BETTER_METRICS:
        cur_payload = source_by_section[section]
        if cur_payload is None:
            continue
        base_sec = _extract_section(baseline, section)
        cur_sec = _extract_section(cur_payload, section)
        if base_sec is None or cur_sec is None:
            warnings.append(f"{metric_name}: section {section!r} missing in baseline or current payload")
            continue
        base_val = _to_float(base_sec.get(field))
        cur_val = _to_float(cur_sec.get(field))
        if base_val is None or cur_val is None:
            warnings.append(f"{metric_name}: numeric value missing")
            continue

        default_inc = (
            DEFAULT_MAX_INCREASE_REDUNDANT
            if metric_name == "trajectory.avg_redundant_steps"
            else DEFAULT_MAX_INCREASE_FP
        )
        max_increase = _resolve_tolerance(tolerances, "max_increase", metric_name, default_inc)
        threshold = base_val + max_increase
        delta = cur_val - base_val
        passed = cur_val <= threshold + 1e-12
        checks.append(
            {
                "metric": metric_name,
                "direction": "lower",
                "baseline": round(base_val, 6),
                "current": round(cur_val, 6),
                "tolerance": round(max_increase, 6),
                "threshold": round(threshold, 6),
                "delta": round(delta, 6),
                "passed": passed,
            }
        )
        if not passed:
            failures.append(
                f"{metric_name} regressed: current={cur_val:.6f} > threshold={threshold:.6f} "
                f"(baseline={base_val:.6f}, max_increase={max_increase:.6f})"
            )

    if not checks:
        failures.append("No comparable metrics found in supplied result payloads.")

    return {
        "passed": len(failures) == 0,
        "checks": checks,
        "failures": failures,
        "warnings": warnings,
    }


def _load_json(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"{label} file not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{label} must be a JSON object: {path}")
    return data


def _format_summary_table(report: Mapping[str, Any]) -> str:
    lines: list[str] = [
        f"Agent Eval Gate: {'PASS' if report['passed'] else 'FAIL'}",
        f"{'Metric':<38} {'Base':>10} {'Curr':>10} {'Delta':>10} {'Status':>6}",
        "-" * 78,
    ]
    for chk in report.get("checks", []):
        metric = str(chk["metric"])
        base = chk.get("baseline")
        curr = chk.get("current")
        delta = chk.get("delta")
        status = "PASS" if chk.get("passed") else "FAIL"
        if isinstance(base, (int, float)) and isinstance(curr, (int, float)):
            d_str = f"{delta:+.6f}" if isinstance(delta, (int, float)) else "n/a"
            lines.append(f"{metric:<38} {base:>10.6f} {curr:>10.6f} {d_str:>10} {status:>6}")
        else:
            b_str = str(base)[:10] if base is not None else "n/a"
            c_str = str(curr)[:10] if curr is not None else "n/a"
            lines.append(f"{metric:<38} {b_str:>10} {c_str:>10} {'-':>10} {status:>6}")

    lines.append("-" * 78)
    fail_count = len(report.get("failures", []))
    warn_count = len(report.get("warnings", []))
    lines.append(
        f"Checks: {len(report.get('checks', []))} | Failures: {fail_count} | Warnings: {warn_count}"
    )
    if fail_count > 0:
        for msg in report["failures"][:4]:
            lines.append(f"  FAIL: {msg}")
        if fail_count > 4:
            lines.append(f"  ... ({fail_count - 4} more failure(s))")
    return "\n".join(lines) + "\n"


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Evaluate Agent Behavior Evaluation results against a frozen baseline."
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=DEFAULT_BASELINE_PATH,
        help="Baseline JSON path (default: benchmark/agent_baseline.json).",
    )
    parser.add_argument(
        "--results",
        type=Path,
        default=None,
        help="Combined or routing evaluation results JSON path.",
    )
    parser.add_argument(
        "--trajectory-results",
        type=Path,
        default=None,
        help="Optional trajectory evaluation results JSON path.",
    )
    parser.add_argument(
        "--calibration-results",
        type=Path,
        default=None,
        help="Optional simulator calibration JSON path.",
    )
    parser.add_argument(
        "--strict-dataset-hash",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Enforce dataset_sha256 match against baseline (default: True).",
    )
    parser.add_argument(
        "--allow-dataset-change",
        action="store_true",
        help="Bypass dataset_sha256 mismatch failure (records a warning instead).",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write machine-readable gate report JSON.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    if args.results is None and args.trajectory_results is None and args.calibration_results is None:
        sys.stderr.write(
            "Error: provide at least one of --results, --trajectory-results, or --calibration-results.\n"
        )
        return 2

    try:
        baseline = _load_json(args.baseline, "baseline")
        cur_routing = _load_json(args.results, "results") if args.results is not None else None
        cur_traj = (
            _load_json(args.trajectory_results, "trajectory-results")
            if args.trajectory_results is not None
            else None
        )
        cur_cal = (
            _load_json(args.calibration_results, "calibration-results")
            if args.calibration_results is not None
            else None
        )
    except (FileNotFoundError, ValueError, json.JSONDecodeError, OSError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2

    allow_change = bool(args.allow_dataset_change or (not args.strict_dataset_hash))
    report = evaluate_gate(
        baseline,
        current_routing=cur_routing,
        current_trajectory=cur_traj,
        current_calibration=cur_cal,
        allow_dataset_change=allow_change,
    )

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )

    sys.stdout.write(_format_summary_table(report))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

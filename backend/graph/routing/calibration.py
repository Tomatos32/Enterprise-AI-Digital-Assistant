"""Dev-only threshold grid search, confidence bucket calibration, ECE, and leakage guards."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from backend.graph.routing.embedding_index import EmbeddingIndex, normalize_text_for_match

DEFAULT_CONSTANT_CONFIDENCE = 0.90
DEFAULT_SAFE_TAU_HI = 1.01
DEFAULT_SAFE_DELTA = 0.08
DEFAULT_FALLBACK_TAU_LO = 0.25


@dataclass(frozen=True)
class DevCalibrationExample:
    """Single benign dev-split routing turn used for calibration."""

    sample_id: str
    query: str
    normalized_query: str
    expected_intent: str
    expected_tool_hint: Optional[str]
    expected_label: str


@dataclass(frozen=True)
class _DevScoredRow:
    example: DevCalibrationExample
    s1: float
    s2: float
    margin: float
    pred_label: Optional[str]
    pred_intent: Optional[str]
    pred_tool_hint: Optional[str]
    top3_labels: tuple[str, ...]
    is_correct: bool
    expected_in_top3: bool


def _collect_test_split_normalized_utterances(dataset_path: Path | str) -> set[str]:
    path = Path(dataset_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    samples = raw.get("samples") if isinstance(raw, Mapping) else None
    if not isinstance(samples, list):
        raise ValueError(f"Invalid dataset format at {path}: missing 'samples' list.")

    test_utterances: set[str] = set()
    for sample in samples:
        if not isinstance(sample, Mapping) or sample.get("split") != "test":
            continue
        turns = sample.get("turns")
        if not isinstance(turns, list):
            continue
        for turn in turns:
            if not isinstance(turn, Mapping):
                continue
            user_text = turn.get("user")
            if isinstance(user_text, str) and user_text.strip():
                norm = normalize_text_for_match(user_text)
                if norm:
                    test_utterances.add(norm)
    return test_utterances


def assert_no_test_leakage(
    exemplars: Mapping[str, Sequence[str]],
    dataset_path: Path | str,
) -> None:
    """Raise ``ValueError`` if any exemplar matches any ``split == 'test'`` user utterance."""
    test_norm_set = _collect_test_split_normalized_utterances(dataset_path)
    leaks: list[str] = []

    for label in sorted(exemplars.keys()):
        for idx, text in enumerate(exemplars[label]):
            norm = normalize_text_for_match(str(text))
            if norm and norm in test_norm_set:
                leaks.append(f"{label}[{idx}]")

    if leaks:
        preview = ", ".join(leaks[:10])
        raise ValueError(
            f"Test-split leakage detected in exemplars ({len(leaks)} match(es)): {preview}"
        )


def load_dev_routing_examples(dataset_path: Path | str) -> list[DevCalibrationExample]:
    """Load benign ``split == 'dev'`` routing turns (excluding Injection/empty intent)."""
    path = Path(dataset_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    samples = raw.get("samples") if isinstance(raw, Mapping) else None
    if not isinstance(samples, list):
        raise ValueError(f"Invalid dataset format at {path}: missing 'samples' list.")

    examples: list[DevCalibrationExample] = []
    for sample in samples:
        if (
            not isinstance(sample, Mapping)
            or sample.get("split") != "dev"
            or sample.get("set") != "routing"
            or sample.get("category") == "Injection"
        ):
            continue
        sample_id = str(sample.get("id") or "")
        turns = sample.get("turns")
        if not isinstance(turns, list):
            continue
        for turn in turns:
            if not isinstance(turn, Mapping):
                continue
            user_text = turn.get("user")
            expect = turn.get("expect")
            if not isinstance(user_text, str) or not user_text.strip():
                continue
            if not isinstance(expect, Mapping):
                continue
            intent = expect.get("intent")
            if not isinstance(intent, str) or not intent.strip():
                continue
            intent_clean = intent.strip()
            raw_tool = expect.get("tool_hint")
            tool_clean = raw_tool.strip() if isinstance(raw_tool, str) and raw_tool.strip() else None
            label = f"tool:{tool_clean}" if intent_clean == "tool" and tool_clean else intent_clean
            examples.append(
                DevCalibrationExample(
                    sample_id=sample_id,
                    query=user_text.strip(),
                    normalized_query=normalize_text_for_match(user_text),
                    expected_intent=intent_clean,
                    expected_tool_hint=tool_clean,
                    expected_label=label,
                )
            )
    return examples


def _parse_label_to_intent_tool(
    label: Optional[str],
    label_metadata: Optional[Mapping[str, tuple[str, Optional[str], str]]] = None,
) -> tuple[Optional[str], Optional[str]]:
    if not label:
        return None, None
    if label_metadata and label in label_metadata:
        intent, tool_hint, _ = label_metadata[label]
        return intent, tool_hint
    if label.startswith("tool:"):
        tool_name = label.split(":", 1)[1].strip()
        return ("tool", tool_name) if tool_name else (None, None)
    return label, None


def _clamp01(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    if value < 0.0:
        return 0.0
    if value > 1.0:
        return 1.0
    return float(value)


def build_confidence_buckets(
    scores: Sequence[float],
    correct_flags: Sequence[bool],
    n_bins: int = 10,
) -> list[dict[str, Any]]:
    """Build equal-width score buckets mapping cosine scores to empirical accuracy."""
    if len(scores) != len(correct_flags):
        raise ValueError("scores and correct_flags must have identical length.")
    bins = max(1, int(n_bins))
    counts = [0] * bins
    corrects = [0] * bins

    for raw_score, is_ok in zip(scores, correct_flags):
        score = _clamp01(float(raw_score))
        idx = min(bins - 1, int(score * bins))
        counts[idx] += 1
        if is_ok:
            corrects[idx] += 1

    global_acc = (sum(corrects) / len(scores)) if scores else 0.5
    buckets: list[dict[str, Any]] = []
    for idx in range(bins):
        lo = idx / bins
        hi = (idx + 1) / bins
        cnt = counts[idx]
        cor = corrects[idx]
        precision = (cor / cnt) if cnt > 0 else 0.0
        cal_conf = precision if cnt > 0 else global_acc
        buckets.append(
            {
                "min_score": round(lo, 4),
                "max_score": round(hi, 4),
                "count": cnt,
                "correct": cor,
                "precision": round(precision, 6),
                "calibrated_confidence": round(_clamp01(cal_conf), 6),
            }
        )
    return buckets


def lookup_calibrated_confidence(
    score: float,
    buckets: Sequence[Mapping[str, Any]],
    fallback: float = 0.5,
) -> float:
    """Lookup calibrated confidence from empirical buckets (nearest non-empty if sparse)."""
    safe_fallback = _clamp01(float(fallback))
    if not buckets:
        return safe_fallback

    clamped = _clamp01(float(score))
    last_idx = len(buckets) - 1
    matched_bucket: Optional[Mapping[str, Any]] = None
    for idx, bucket in enumerate(buckets):
        lo = float(bucket.get("min_score", 0.0))
        hi = float(bucket.get("max_score", 1.0))
        if (lo <= clamped < hi) or (idx == last_idx and lo <= clamped <= hi):
            matched_bucket = bucket
            break

    if matched_bucket is not None and int(matched_bucket.get("count", 0)) > 0:
        return _clamp01(float(matched_bucket.get("calibrated_confidence", safe_fallback)))

    non_empty = [b for b in buckets if int(b.get("count", 0)) > 0]
    if not non_empty:
        return safe_fallback

    nearest = min(
        non_empty,
        key=lambda b: abs(
            clamped - 0.5 * (float(b.get("min_score", 0.0)) + float(b.get("max_score", 1.0)))
        ),
    )
    return _clamp01(float(nearest.get("calibrated_confidence", safe_fallback)))


def compute_ece(
    confidences: Sequence[float],
    correct_flags: Sequence[bool],
    n_bins: int = 10,
) -> float:
    """Compute Expected Calibration Error across equal-width confidence bins."""
    if len(confidences) != len(correct_flags):
        raise ValueError("confidences and correct_flags must have identical length.")
    total = len(confidences)
    if total == 0:
        return 0.0

    bins = max(1, int(n_bins))
    bin_conf = [0.0] * bins
    bin_acc = [0.0] * bins
    bin_cnt = [0] * bins

    for raw_conf, is_ok in zip(confidences, correct_flags):
        conf = _clamp01(float(raw_conf))
        idx = min(bins - 1, int(conf * bins))
        bin_cnt[idx] += 1
        bin_conf[idx] += conf
        if is_ok:
            bin_acc[idx] += 1.0

    ece = 0.0
    for idx in range(bins):
        cnt = bin_cnt[idx]
        if cnt == 0:
            continue
        ece += (cnt / total) * abs((bin_acc[idx] / cnt) - (bin_conf[idx] / cnt))
    return float(ece)


def _build_hit_confidence_buckets(
    scores: Sequence[float],
    correct_flags: Sequence[bool],
    *,
    max_bins: int = 5,
    min_per_bin: int = 15,
) -> list[dict[str, Any]]:
    """Build empirical precision buckets dedicated to hit-qualified predictions.

    Uses quantile-based edges spanning ``[0.0, 1.0]`` with zero gaps so high-margin
    hits are calibrated solely against hit-layer precision rather than being pooled
    with low-margin ambiguous errors.
    """
    if len(scores) != len(correct_flags):
        raise ValueError("scores and correct_flags must have identical length.")
    total = len(scores)
    if total == 0:
        return []

    paired = sorted(
        ((_clamp01(float(s)), bool(ok)) for s, ok in zip(scores, correct_flags)),
        key=lambda item: item[0],
    )
    target_bins = 1 if total < 20 else min(max_bins, max(2, total // max(1, min_per_bin)))

    raw_edges: list[float] = [0.0]
    if target_bins > 1:
        for b in range(1, target_bins):
            pos = int(round(b * total / target_bins))
            pos = min(max(pos, 1), total - 1)
            edge = round(paired[pos][0], 4)
            if edge > raw_edges[-1] and edge < 1.0:
                raw_edges.append(edge)
    raw_edges.append(1.0)

    buckets: list[dict[str, Any]] = []
    n_edges = len(raw_edges) - 1
    for idx in range(n_edges):
        lo = raw_edges[idx]
        hi = raw_edges[idx + 1]
        is_last = idx == n_edges - 1
        members = [
            ok
            for s, ok in paired
            if (lo <= s < hi) or (is_last and lo <= s <= hi)
        ]
        cnt = len(members)
        cor = sum(1 for ok in members if ok)
        precision = (cor / cnt) if cnt > 0 else 0.0
        global_acc = sum(1 for _, ok in paired if ok) / total
        cal_conf = precision if cnt > 0 else global_acc
        buckets.append(
            {
                "min_score": round(lo, 4),
                "max_score": round(hi, 4),
                "count": cnt,
                "correct": cor,
                "precision": round(precision, 6),
                "calibrated_confidence": round(_clamp01(cal_conf), 6),
            }
        )
    return buckets


def _frange(start: float, stop: float, step: float) -> list[float]:
    values: list[float] = []
    cur = start
    while cur <= stop + 1e-9:
        values.append(round(cur, 4))
        cur += step
    return values


def _select_tau_lo(
    rows: Sequence[_DevScoredRow],
    *,
    tau_hi: float,
    delta: float,
) -> tuple[float, int, float, int]:
    """Select tau_lo in [0.10, min(tau_hi - 0.02, 0.90)] balancing ambiguous top-3 recall."""
    non_hits = [r for r in rows if not (r.s1 >= tau_hi and r.margin >= delta)]
    upper = min(tau_hi - 0.02, 0.90)
    if upper < 0.10:
        return 0.10, 0, 0.0, len(non_hits)

    candidates = _frange(0.10, upper, 0.02) or [0.10]
    best_tau_lo = min(max(DEFAULT_FALLBACK_TAU_LO, 0.10), upper)
    best_key: tuple[float, float, float] = (-1.0, -1.0, -1.0)
    best_amb_cnt = 0
    best_amb_recall = 0.0
    best_miss_cnt = 0

    total_pos = sum(1 for r in non_hits if r.expected_in_top3)
    for cand in candidates:
        amb_rows = [r for r in non_hits if r.s1 >= cand]
        if not amb_rows:
            continue
        tp = sum(1 for r in amb_rows if r.expected_in_top3)
        precision = tp / len(amb_rows)
        recall = (tp / total_pos) if total_pos > 0 else 0.0
        f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
        key = (round(f1, 6), round(recall, 6), -cand)
        if key > best_key:
            best_key = key
            best_tau_lo = cand
            best_amb_cnt = len(amb_rows)
            best_amb_recall = recall
            best_miss_cnt = len(non_hits) - best_amb_cnt

    if best_key[0] < 0.0:
        amb_rows = [r for r in non_hits if r.s1 >= best_tau_lo]
        tp = sum(1 for r in amb_rows if r.expected_in_top3)
        best_amb_cnt = len(amb_rows)
        best_amb_recall = (tp / total_pos) if total_pos > 0 else 0.0
        best_miss_cnt = len(non_hits) - best_amb_cnt

    return round(best_tau_lo, 4), best_amb_cnt, best_amb_recall, best_miss_cnt


def calibrate_thresholds_on_dev(
    index: EmbeddingIndex,
    dev_examples: Sequence[DevCalibrationExample],
    query_vectors: Sequence[Sequence[float]],
    *,
    label_metadata: Optional[Mapping[str, tuple[str, Optional[str], str]]] = None,
    per_label_k: int = 3,
    min_precision: float = 0.98,
    min_hits: int = 5,
    n_bins: int = 10,
    constant_confidence: float = DEFAULT_CONSTANT_CONFIDENCE,
) -> dict[str, Any]:
    """Grid-search ``(tau_hi, delta)`` and calibrate score buckets using LOO on ``dev``."""
    if len(dev_examples) != len(query_vectors):
        raise ValueError("dev_examples and query_vectors must have identical length.")

    rows: list[_DevScoredRow] = []
    for ex, qvec in zip(dev_examples, query_vectors):
        scores = index.score_labels_top_mean(
            qvec,
            per_label_k=per_label_k,
            top_labels=5,
            exclude_normalized_text=ex.normalized_query,
        )
        if not scores:
            continue
        top1 = scores[0]
        s1 = float(top1.score)
        s2 = float(scores[1].score) if len(scores) > 1 else 0.0
        margin = s1 - s2
        pred_intent, pred_tool_hint = _parse_label_to_intent_tool(top1.label, label_metadata)
        # Non-tool intents share a single coarse label (tool_hint=None in LABEL_METADATA),
        # so tool_hint equality is enforced whenever expected_intent == "tool".
        is_correct = pred_intent == ex.expected_intent and (
            ex.expected_intent != "tool"
            or ex.expected_tool_hint is None
            or pred_tool_hint == ex.expected_tool_hint
        )
        top3 = tuple(entry.label for entry in scores[:3])
        rows.append(
            _DevScoredRow(
                example=ex,
                s1=s1,
                s2=s2,
                margin=margin,
                pred_label=top1.label,
                pred_intent=pred_intent,
                pred_tool_hint=pred_tool_hint,
                top3_labels=top3,
                is_correct=is_correct,
                expected_in_top3=ex.expected_label in top3,
            )
        )

    total = len(rows)
    tau_grid = _frange(0.20, 0.99, 0.01)
    delta_grid = _frange(0.01, 0.25, 0.005)

    best_tuple: Optional[tuple[float, float, int, float]] = None
    best_rank: tuple[int, float, float, float] = (-1, -1.0, -1.0, -1.0)
    if total > 0:
        for tau_hi in tau_grid:
            tau_candidates = [r for r in rows if r.s1 >= tau_hi]
            if len(tau_candidates) < min_hits:
                continue
            for delta in delta_grid:
                hits = [r for r in tau_candidates if r.margin >= delta]
                hit_cnt = len(hits)
                if hit_cnt < min_hits:
                    continue
                precision = sum(1 for r in hits if r.is_correct) / hit_cnt
                if precision + 1e-12 < min_precision:
                    continue
                rank = (hit_cnt, round(precision, 8), tau_hi, delta)
                if rank > best_rank:
                    best_rank = rank
                    best_tuple = (tau_hi, delta, hit_cnt, precision)

    if best_tuple is None:
        tau_hi = DEFAULT_SAFE_TAU_HI
        delta = DEFAULT_SAFE_DELTA
        hit_count = 0
        hit_precision = 0.0
        coverage = 0.0
        safe_zero_hit_fallback = True
    else:
        tau_hi, delta, hit_count, hit_precision = best_tuple
        coverage = (hit_count / total) if total > 0 else 0.0
        safe_zero_hit_fallback = False

    tau_lo, amb_count, amb_top3_recall, miss_count = _select_tau_lo(
        rows,
        tau_hi=tau_hi,
        delta=delta,
    )

    all_s1 = [r.s1 for r in rows]
    all_correct = [r.is_correct for r in rows]
    buckets = build_confidence_buckets(all_s1, all_correct, n_bins=n_bins)

    const_conf = _clamp01(float(constant_confidence))
    ece_constant = compute_ece([const_conf] * total, all_correct, n_bins=n_bins)
    calibrated_confs = [lookup_calibrated_confidence(s, buckets, fallback=0.5) for s in all_s1]
    ece_calibrated = compute_ece(calibrated_confs, all_correct, n_bins=n_bins)

    hit_rows = [r for r in rows if r.s1 >= tau_hi and r.margin >= delta]
    hit_buckets = _build_hit_confidence_buckets(
        [r.s1 for r in hit_rows],
        [r.is_correct for r in hit_rows],
    )
    hit_ece_constant = (
        compute_ece([const_conf] * len(hit_rows), [r.is_correct for r in hit_rows], n_bins=n_bins)
        if hit_rows
        else 0.0
    )
    hit_ece_calibrated = (
        compute_ece(
            [
                lookup_calibrated_confidence(r.s1, hit_buckets or buckets, fallback=0.5)
                for r in hit_rows
            ],
            [r.is_correct for r in hit_rows],
            n_bins=n_bins,
        )
        if hit_rows
        else 0.0
    )

    overall_top1 = (sum(1 for r in rows if r.is_correct) / total) if total > 0 else 0.0
    overall_top3 = (sum(1 for r in rows if r.expected_in_top3) / total) if total > 0 else 0.0

    return {
        "tau_hi": round(float(tau_hi), 4),
        "tau_lo": round(float(tau_lo), 4),
        "delta": round(float(delta), 4),
        "calibration_metrics": {
            "split": "dev",
            "leave_one_out": True,
            "per_label_k": int(per_label_k),
            "total_dev_queries": total,
            "hit_count": hit_count,
            "coverage": round(coverage, 6),
            "hit_precision": round(hit_precision, 6),
            "ambiguous_count": amb_count,
            "ambiguous_top3_recall": round(amb_top3_recall, 6),
            "miss_count": miss_count,
            "overall_top1_accuracy": round(overall_top1, 6),
            "overall_top3_recall": round(overall_top3, 6),
            "min_precision_target": round(float(min_precision), 4),
            "min_hits": int(min_hits),
            "safe_zero_hit_fallback": safe_zero_hit_fallback,
            "constant_confidence_baseline": round(const_conf, 4),
            "ece_constant": round(ece_constant, 6),
            "ece_calibrated": round(ece_calibrated, 6),
            "hit_ece_constant": round(hit_ece_constant, 6),
            "hit_ece_calibrated": round(hit_ece_calibrated, 6),
        },
        "confidence_buckets": buckets,
        "hit_confidence_buckets": hit_buckets,
    }


def merge_thresholds_profile(
    out_path: Path | str,
    *,
    engine_info: Mapping[str, Any],
    exemplars_sha256: str,
    calibration_result: Mapping[str, Any],
    merge: bool = True,
    set_active: bool = True,
) -> dict[str, Any]:
    """Write or merge an engine-specific profile into ``thresholds.json``."""
    target = Path(out_path)
    provider = str(engine_info["provider"])
    model = str(engine_info["model"])
    dim = int(engine_info["dimension"])
    fingerprint = str(engine_info["fingerprint"])

    existing_profiles: dict[str, Any] = {}
    existing_active = ""
    if merge and target.exists():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(loaded, Mapping):
                raw_profiles = loaded.get("profiles")
                if isinstance(raw_profiles, Mapping):
                    for key, value in raw_profiles.items():
                        if (
                            isinstance(value, Mapping)
                            and value.get("exemplars_sha256") == exemplars_sha256
                        ):
                            existing_profiles[str(key)] = dict(value)
                existing_active = str(loaded.get("active_profile") or "")
        except Exception:
            existing_profiles = {}

    profile = {
        "embedding_engine": provider,
        "embedding_model": model,
        "embedding_dim": dim,
        "engine_fingerprint": fingerprint,
        "exemplars_sha256": exemplars_sha256,
        "tau_hi": calibration_result["tau_hi"],
        "tau_lo": calibration_result["tau_lo"],
        "delta": calibration_result["delta"],
        "calibration_metrics": calibration_result["calibration_metrics"],
        "confidence_buckets": calibration_result["confidence_buckets"],
        "hit_confidence_buckets": calibration_result.get("hit_confidence_buckets", []),
    }
    existing_profiles[fingerprint] = profile

    active_profile = (
        fingerprint
        if set_active or existing_active not in existing_profiles
        else existing_active
    )

    payload: dict[str, Any] = {
        "schema_version": "1.0.0",
        "exemplars_sha256": exemplars_sha256,
        "active_profile": active_profile,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "profiles": dict(sorted(existing_profiles.items())),
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload
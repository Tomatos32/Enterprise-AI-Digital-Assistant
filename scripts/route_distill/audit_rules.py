"""Audit all 24 auditable Tier 1B routing rules strictly on split=='dev'.

Computes per-rule ``{rule_name, trigger_count, precision, agreement_with_head, keep,
recommended_action}`` where ``keep`` requires ``precision >= 0.99`` AND
``trigger_count >= 30``. Never uses ``split == "test"`` data for auditing or rule
selection. Optionally verifies accuracy and per-intent recall drop against the
baseline under the recommended ``ROUTER_RULES_DISABLED`` CSV.

Usage:
    PYTHONUTF8=1 backend/.venv/Scripts/python.exe scripts/route_distill/audit_rules.py \
        --embedding-provider local_semantic --head-version v1 \
        --out .harness/logs/rule_audit.json --md-out .harness/logs/rule_audit.md \
        --verify-drop
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sys
from typing import Any, Mapping, Optional, Sequence

from langchain_core.messages import HumanMessage

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import importlib  # noqa: E402

from backend.core.config import settings  # noqa: E402
rn = importlib.import_module("backend.graph.nodes.router_node")
from backend.graph.routing.calibration import (  # noqa: E402
    DevCalibrationExample,
    assert_no_test_leakage,
    load_dev_routing_examples,
)
from backend.graph.routing.classifier_head import (  # noqa: E402
    HEADS_ROOT_DIR,
    ClassifierHead,
    clear_classifier_head_cache,
    load_classifier_head,
)
from backend.graph.routing.embedding_index import normalize_text_for_match  # noqa: E402
from backend.graph.routing.semantic_router import (  # noqa: E402
    LABEL_METADATA,
    reset_semantic_router_cache,
)
from backend.rag import embeddings as embeddings_mod  # noqa: E402
from backend.tools.slot_extractor import parse_purchase_amount  # noqa: E402
from scripts.route_distill.collect_utterances import (  # noqa: E402
    _DEFAULT_DATASET,
    load_test_normalized_set,
)

logger = logging.getLogger("route_distill.audit_rules")
_TOOL_SUBRULES = tuple(name for name in rn.AUDITABLE_TIER1B_RULES if name.startswith("tool_"))


def _canonical_label(intent: Optional[str], tool_hint: Optional[str]) -> Optional[str]:
    if not intent:
        return None
    if intent == "tool" and tool_hint:
        return f"tool:{tool_hint}"
    return str(intent)


def _eval_single_rule(rule_name: str, ex: DevCalibrationExample) -> Optional[str]:
    """Evaluate a single auditable Tier 1B rule in isolation on one dev query."""
    query = ex.query.strip()
    q_lower = query.lower()
    amount = parse_purchase_amount(query)

    if rule_name == "pure_chitchat":
        return "chat" if rn._is_pure_chitchat(query) else None
    if rule_name == "general_chat_utility":
        return "chat" if rn._is_general_chat_utility(q_lower) else None
    if rule_name == "compound_intent":
        cp, cs, ct = rn._detect_compound_intent(q_lower, query, amount)
        return _canonical_label(cp, ct) if (cp and cs) else None
    if rule_name == "multi_tool_agent":
        return "agent" if rn._detect_multi_tool_agent_intent(q_lower, query) else None
    if rule_name in _TOOL_SUBRULES:
        disabled_others = frozenset(r for r in _TOOL_SUBRULES if r != rule_name)
        matched, hint, high_conf = rn._detect_tool_intent(
            q_lower,
            query,
            disabled_rules=disabled_others,
        )
        if matched and high_conf:
            return _canonical_label("tool", hint)
        return None
    if rule_name == "purchase_without_amount":
        if amount is None and rn._detect_purchase_without_amount(q_lower):
            return "tool:create_purchase"
        return None
    if rule_name == "symptom_only_fault":
        return "chat" if rn._is_symptom_only_hardware_fault(q_lower) else None
    if rule_name == "elliptical_borrow":
        return "tool:create_ticket" if rn._is_elliptical_borrow_request(q_lower, []) else None
    if rule_name == "explicit_policy_inquiry":
        if (
            rn._is_policy_inquiry(q_lower)
            and not rn._has_explicit_action_submission(q_lower)
            and any(kw in q_lower for kw in rn.ENTERPRISE_KNOWLEDGE_KEYWORDS)
        ):
            return "retrieve"
        return None
    raise ValueError(f"Unknown auditable rule name: {rule_name!r}")


def _load_filtered_dev_examples(dataset_path: Path) -> tuple[list[DevCalibrationExample], int]:
    test_norm_set = load_test_normalized_set(dataset_path)
    filtered: list[DevCalibrationExample] = []
    dropped = 0
    grouped: dict[str, list[str]] = {}
    for ex in load_dev_routing_examples(dataset_path):
        norm = normalize_text_for_match(ex.query)
        if norm in test_norm_set:
            dropped += 1
            logger.warning(
                "[AuditRules] Dropped dev example %s overlapping split=='test' turn.",
                ex.sample_id,
            )
            continue
        filtered.append(ex)
        grouped.setdefault(ex.expected_label, []).append(ex.query)
    assert_no_test_leakage(grouped, dataset_path)
    return filtered, dropped


async def _predict_head_labels(
    examples: Sequence[DevCalibrationExample],
    *,
    embedding_provider: str,
    head_version: str,
    heads_root: Path,
) -> tuple[Optional[ClassifierHead], dict[str, str], str]:
    orig_provider = settings.EMBEDDING_PROVIDER
    try:
        if embedding_provider != "auto":
            settings.EMBEDDING_PROVIDER = embedding_provider
        embeddings_mod.reset_embedding_engine()
        clear_classifier_head_cache()
        engine_info = embeddings_mod.get_embedding_engine_info()
        fp = str(engine_info.get("fingerprint") or "")
        head = (
            load_classifier_head(
                head_version,
                engine_info,
                base_dir=heads_root,
                label_metadata=LABEL_METADATA,
            )
            if head_version
            else None
        )
        if head is None:
            return None, {}, fp

        preds: dict[str, str] = {}
        texts = [ex.query for ex in examples]
        for start in range(0, len(texts), 32):
            chunk = texts[start : start + 32]
            vecs = await embeddings_mod.aget_embeddings_batch(chunk)
            for ex, vec in zip(examples[start : start + 32], vecs):
                pred = head.predict(vec)
                if pred is not None:
                    preds[ex.sample_id] = pred.label
        return head, preds, fp
    finally:
        settings.EMBEDDING_PROVIDER = orig_provider
        embeddings_mod.reset_embedding_engine()


async def _eval_router_on_dev(
    examples: Sequence[DevCalibrationExample],
    *,
    disabled_rules_csv: str,
    embedding_provider: str,
    head_version: str,
    semantic_scorer: str,
) -> dict[str, Any]:
    saved = {
        "ROUTER_LLM_ENABLED": settings.ROUTER_LLM_ENABLED,
        "SEMANTIC_ROUTER_ENABLED": settings.SEMANTIC_ROUTER_ENABLED,
        "SEMANTIC_ROUTER_SHADOW": settings.SEMANTIC_ROUTER_SHADOW,
        "ROUTER_HEAD_VERSION": settings.ROUTER_HEAD_VERSION,
        "ROUTER_RULES_DISABLED": settings.ROUTER_RULES_DISABLED,
        "ROUTER_SEMANTIC_SCORER": settings.ROUTER_SEMANTIC_SCORER,
        "ROUTER_HARD_CASE_CAPTURE_ENABLED": settings.ROUTER_HARD_CASE_CAPTURE_ENABLED,
        "EMBEDDING_PROVIDER": settings.EMBEDDING_PROVIDER,
    }
    try:
        settings.ROUTER_LLM_ENABLED = False
        settings.ROUTER_HARD_CASE_CAPTURE_ENABLED = False
        settings.ROUTER_RULES_DISABLED = disabled_rules_csv
        if head_version:
            settings.SEMANTIC_ROUTER_ENABLED = True
            settings.SEMANTIC_ROUTER_SHADOW = False
            settings.ROUTER_HEAD_VERSION = head_version
            settings.ROUTER_SEMANTIC_SCORER = semantic_scorer
            if embedding_provider != "auto":
                settings.EMBEDDING_PROVIDER = embedding_provider
        else:
            settings.SEMANTIC_ROUTER_ENABLED = False
            settings.SEMANTIC_ROUTER_SHADOW = True
            settings.ROUTER_HEAD_VERSION = ""
            settings.ROUTER_SEMANTIC_SCORER = "knn"
        embeddings_mod.reset_embedding_engine()
        reset_semantic_router_cache()

        correct = 0
        per_intent_total: Counter[str] = Counter()
        per_intent_correct: Counter[str] = Counter()
        for ex in examples:
            state = {"messages": [HumanMessage(content=ex.query)], "metadata": {}}
            out = await rn._router_node_core(state)  # type: ignore[arg-type]
            pred_intent = str(out.get("intent") or "")
            pred_tool = (out.get("metadata") or {}).get("tool_hint")
            is_ok = pred_intent == ex.expected_intent and (
                ex.expected_intent != "tool"
                or not ex.expected_tool_hint
                or pred_tool == ex.expected_tool_hint
            )
            if is_ok:
                correct += 1
                per_intent_correct[ex.expected_intent] += 1
            per_intent_total[ex.expected_intent] += 1

        total = len(examples) or 1
        recalls = {
            intent: round(per_intent_correct[intent] / count, 6)
            for intent, count in sorted(per_intent_total.items())
            if count > 0
        }
        return {
            "total": len(examples),
            "correct": correct,
            "accuracy": round(correct / total, 6),
            "per_intent_recall": recalls,
        }
    finally:
        for key, val in saved.items():
            setattr(settings, key, val)
        embeddings_mod.reset_embedding_engine()
        reset_semantic_router_cache()


async def run_rule_audit(
    *,
    dataset_path: Path = _DEFAULT_DATASET,
    embedding_provider: str = "local_semantic",
    head_version: str = "v1",
    semantic_scorer: str = "head",
    heads_root: Path = HEADS_ROOT_DIR,
    min_precision: float = 0.99,
    min_triggers: int = 30,
    verify_drop: bool = False,
) -> dict[str, Any]:
    """Audit all 24 Tier 1B rules on ``dev`` with zero ``test`` leakage."""
    dev_examples, dropped_overlaps = _load_filtered_dev_examples(dataset_path)
    head, head_preds, engine_fp = await _predict_head_labels(
        dev_examples,
        embedding_provider=embedding_provider,
        head_version=head_version,
        heads_root=heads_root,
    )

    rule_rows: list[dict[str, Any]] = []
    recommended_disabled: list[str] = []

    for rule_name in rn.AUDITABLE_TIER1B_RULES:
        assert rule_name not in rn.PROTECTED_RULE_NAMES
        triggers = 0
        correct = 0
        head_compared = 0
        head_agreed = 0

        for ex in dev_examples:
            pred_label = _eval_single_rule(rule_name, ex)
            if pred_label is None:
                continue
            triggers += 1
            if pred_label == ex.expected_label:
                correct += 1
            elif ex.expected_intent == "tool" and not ex.expected_tool_hint and pred_label.startswith("tool:"):
                correct += 1
            h_pred = head_preds.get(ex.sample_id)
            if h_pred is not None:
                head_compared += 1
                if pred_label == h_pred:
                    head_agreed += 1

        precision = round(correct / triggers, 6) if triggers > 0 else None
        agreement = round(head_agreed / head_compared, 6) if head_compared > 0 else None
        keep = bool(triggers >= min_triggers and precision is not None and precision >= min_precision)
        action = "keep" if keep else "disable_candidate"
        if not keep:
            recommended_disabled.append(rule_name)

        rule_rows.append(
            {
                "rule_name": rule_name,
                "trigger_count": triggers,
                "correct_count": correct,
                "precision": precision,
                "agreement_with_head": agreement,
                "head_compared": head_compared,
                "keep": keep,
                "recommended_action": action,
            }
        )

    assert not (set(recommended_disabled) & set(rn.PROTECTED_RULE_NAMES))
    disabled_csv = ",".join(recommended_disabled)

    report: dict[str, Any] = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "split_audited": "dev",
        "dev_total": len(dev_examples),
        "dropped_dev_test_overlaps": dropped_overlaps,
        "engine_fingerprint": engine_fp,
        "head_version": head.head_version if head is not None else "",
        "keep_policy": {"min_precision": min_precision, "min_triggers": min_triggers},
        "protected_rules": sorted(rn.PROTECTED_RULE_NAMES),
        "total_auditable_rules": len(rn.AUDITABLE_TIER1B_RULES),
        "keep_count": sum(1 for r in rule_rows if r["keep"]),
        "recommended_disable_count": len(recommended_disabled),
        "recommended_disabled_rules": recommended_disabled,
        "recommended_disabled_csv": disabled_csv,
        "rules": rule_rows,
    }

    if verify_drop:
        baseline = await _eval_router_on_dev(
            dev_examples,
            disabled_rules_csv="",
            embedding_provider=embedding_provider,
            head_version="",
            semantic_scorer="knn",
        )
        candidate = await _eval_router_on_dev(
            dev_examples,
            disabled_rules_csv=disabled_csv,
            embedding_provider=embedding_provider,
            head_version=head_version if head is not None else "",
            semantic_scorer=semantic_scorer,
        )
        acc_delta = round(candidate["accuracy"] - baseline["accuracy"], 6)
        recall_deltas = {
            intent: round(
                candidate["per_intent_recall"].get(intent, 0.0) - base_val,
                6,
            )
            for intent, base_val in baseline["per_intent_recall"].items()
        }
        worst_recall_delta = min(recall_deltas.values()) if recall_deltas else 0.0
        report["drop_verification"] = {
            "baseline": baseline,
            "candidate_with_disabled_rules": candidate,
            "accuracy_delta": acc_delta,
            "per_intent_recall_delta": recall_deltas,
            "worst_intent_recall_delta": round(worst_recall_delta, 6),
            "pass_drop_gate": bool(acc_delta >= -0.005 and worst_recall_delta >= -0.005),
        }

    return report


def render_markdown_report(report: Mapping[str, Any]) -> str:
    """Render a concise Markdown audit table (zero system emojis)."""
    lines = [
        "# Tier 1B Rule Audit Report (dev split only)",
        "",
        f"- **Generated At**: `{report['generated_at']}`",
        f"- **Engine Fingerprint**: `{report['engine_fingerprint']}`",
        f"- **Head Version**: `{report['head_version'] or 'none'}`",
        f"- **Audited Dev Turns**: `{report['dev_total']}` (dropped dev/test overlaps: `{report['dropped_dev_test_overlaps']}`)",
        f"- **Keep Policy**: `precision >= {report['keep_policy']['min_precision']}` AND `trigger_count >= {report['keep_policy']['min_triggers']}`",
        f"- **Keep / Recommended Disable**: `{report['keep_count']}` / `{report['recommended_disable_count']}` (out of `{report['total_auditable_rules']}`)",
        f"- **Protected Rules (immune)**: `{', '.join(report['protected_rules'])}`",
        "",
        "| Rule Name | Triggers | Precision | Head Agreement | Keep | Recommended Action |",
        "| :--- | ---: | ---: | ---: | :---: | :--- |",
    ]
    for row in report["rules"]:
        prec = f"{row['precision']:.4f}" if row["precision"] is not None else "n/a"
        agr = f"{row['agreement_with_head']:.4f}" if row["agreement_with_head"] is not None else "n/a"
        lines.append(
            f"| `{row['rule_name']}` | {row['trigger_count']} | {prec} | {agr} | "
            f"{'yes' if row['keep'] else 'no'} | `{row['recommended_action']}` |"
        )
    lines.extend(
        [
            "",
            "## Recommended `ROUTER_RULES_DISABLED`",
            "",
            f"`{report['recommended_disabled_csv']}`",
            "",
        ]
    )
    dv = report.get("drop_verification")
    if isinstance(dv, Mapping):
        lines.extend(
            [
                "## Dev Drop Verification",
                "",
                f"- Baseline Accuracy: `{dv['baseline']['accuracy']:.4f}`",
                f"- Candidate Accuracy (disabled rules + head): `{dv['candidate_with_disabled_rules']['accuracy']:.4f}`",
                f"- Accuracy Delta: `{dv['accuracy_delta']:+.4f}`",
                f"- Worst Intent Recall Delta: `{dv['worst_intent_recall_delta']:+.4f}`",
                f"- Pass Drop Gate (>= -0.5pt): `{dv['pass_drop_gate']}`",
                "",
            ]
        )
    return "\n".join(lines)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Audit 24 Tier 1B routing rules on dev split.")
    parser.add_argument("--dataset", type=Path, default=_DEFAULT_DATASET)
    parser.add_argument(
        "--embedding-provider",
        choices=("auto", "local_semantic", "siliconflow", "fastembed"),
        default="local_semantic",
    )
    parser.add_argument("--head-version", type=str, default="v1")
    parser.add_argument("--semantic-scorer", choices=("knn", "head", "blend"), default="head")
    parser.add_argument("--heads-root", type=Path, default=HEADS_ROOT_DIR)
    parser.add_argument("--min-precision", type=float, default=0.99)
    parser.add_argument("--min-triggers", type=int, default=30)
    parser.add_argument("--verify-drop", action="store_true", default=False)
    parser.add_argument("--out", type=Path, default=_REPO_ROOT / ".harness" / "logs" / "rule_audit.json")
    parser.add_argument("--md-out", type=Path, default=_REPO_ROOT / ".harness" / "logs" / "rule_audit.md")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    args = _parse_args(argv)
    report = asyncio.run(
        run_rule_audit(
            dataset_path=args.dataset,
            embedding_provider=args.embedding_provider,
            head_version=args.head_version,
            semantic_scorer=args.semantic_scorer,
            heads_root=args.heads_root,
            min_precision=float(args.min_precision),
            min_triggers=int(args.min_triggers),
            verify_drop=bool(args.verify_drop),
        )
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.md_out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    args.md_out.write_text(render_markdown_report(report), encoding="utf-8", newline="\n")
    logger.info(
        "Rule audit complete: keep=%d disable_candidates=%d out=%s md=%s",
        report["keep_count"],
        report["recommended_disable_count"],
        args.out,
        args.md_out,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
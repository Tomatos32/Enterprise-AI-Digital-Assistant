"""Offline/Real-Embedding Evaluation for Issue-0104 Two-Level Tool Retrieval (dev split ONLY)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import time
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import backend.tools  # noqa: F401,E402
from backend.core.config import settings  # noqa: E402
from backend.core.context_window import count_text_tokens  # noqa: E402
from backend.core.metrics import estimate_token_count  # noqa: E402
from backend.graph.nodes.tool_node import _resolve_target_tool  # noqa: E402
from backend.graph.routing.embedding_index import clear_embedding_index_cache  # noqa: E402
from backend.rag.embeddings import get_embedding_engine_info  # noqa: E402
from backend.tools.registry import registry  # noqa: E402
from backend.tools.slot_extractor import extract_slots_for_tool  # noqa: E402
from backend.tools.tool_index import aretrieve_tools  # noqa: E402

DATASET_PATH = ROOT / "benchmark" / "agent-eval-dataset.json"
OUT_JSON = ROOT / ".harness" / "runs" / "Issue-0104" / "eval_tool_retrieval.json"
OUT_MD = ROOT / ".harness" / "runs" / "Issue-0104" / "eval_tool_retrieval.md"

_CAT_TO_DOMAIN = {
    "HR": "hr",
    "IT_Ops": "it",
    "Finance": "finance",
    "Procurement": "procurement",
    "Security": "security",
    "CS": "cs",
}


def _schema_tokens(names: tuple[str, ...] | None) -> tuple[int, str]:
    payload = json.dumps(registry.get_openai_tools(names=names), ensure_ascii=False)
    tok = count_text_tokens(payload)
    if tok > 0:
        return tok, "tiktoken"
    return estimate_token_count(payload), "estimate"


def _args_match(expected_subset: Dict[str, Any], extracted_slots: Dict[str, Any]) -> bool:
    for key, exp_val in expected_subset.items():
        if key not in extracted_slots:
            return False
        got = extracted_slots[key]
        if isinstance(exp_val, (int, float)) and isinstance(got, (int, float)):
            if abs(float(exp_val) - float(got)) > 1e-6:
                return False
        elif str(exp_val).strip().lower() != str(got).strip().lower():
            return False
    return True


def _load_dev_cases() -> List[Dict[str, Any]]:
    raw = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    dev_samples = [s for s in raw["samples"] if s.get("split") == "dev"]
    cases: List[Dict[str, Any]] = []
    for sample in dev_samples:
        assert sample.get("split") == "dev", "NEVER read split != dev"
        domain = _CAT_TO_DOMAIN.get(str(sample.get("category") or ""), "")
        prev_user = ""
        for idx, turn in enumerate(sample.get("turns") or []):
            user_text = str(turn.get("user") or "")
            expect = turn.get("expect") or {}
            gold_tool = str(expect.get("tool_hint") or "").strip()
            if gold_tool:
                cases.append(
                    {
                        "sample_id": str(sample.get("id") or ""),
                        "turn_idx": idx,
                        "category": str(sample.get("category") or ""),
                        "domain": domain,
                        "prev_user_turn": prev_user,
                        "query": user_text,
                        "gold_tool": gold_tool,
                        "args_subset": dict(expect.get("args_subset") or {}),
                    }
                )
            prev_user = user_text
    return cases


async def _evaluate_mode(
    cases: List[Dict[str, Any]],
    *,
    label: str,
    enabled: bool,
    k: int,
    use_domain: bool,
    use_hint: bool,
) -> Dict[str, Any]:
    hits = 0
    total_tools_bound = 0
    total_tokens = 0
    tok_method = "tiktoken"
    sel_ok_off = 0
    sel_ok_on = 0
    param_total = 0
    param_ok_off = 0
    param_ok_on = 0
    misses: List[Dict[str, Any]] = []
    mode_counts: Dict[str, int] = {}

    t0 = time.perf_counter()
    for case in cases:
        res = await aretrieve_tools(
            case["query"],
            prev_user_turn=case["prev_user_turn"],
            domain=case["domain"] if use_domain else "",
            tool_hint=case["gold_tool"] if use_hint else "",
            enabled=enabled,
            k=k,
            min_tools=12,
        )
        mode_counts[res.mode] = mode_counts.get(res.mode, 0) + 1
        bound = res.tool_names
        total_tools_bound += len(bound)
        tok, tok_method = _schema_tokens(bound)
        total_tokens += tok

        gold = case["gold_tool"]
        in_bound = gold in bound
        if in_bound:
            hits += 1
        elif len(misses) < 10:
            misses.append(
                {
                    "sample_id": case["sample_id"],
                    "category": case["category"],
                    "gold": gold,
                    "bound": list(bound),
                    "query": case["query"],
                }
            )

        pred_tool = _resolve_target_tool(case["query"], case["gold_tool"] if use_hint else "")
        if pred_tool == gold:
            sel_ok_off += 1
            if in_bound:
                sel_ok_on += 1

        if case["args_subset"]:
            param_total += 1
            ext = await extract_slots_for_tool(
                tool_name=gold,
                query=case["query"],
                messages=[],
                metadata={},
            )
            matched = _args_match(case["args_subset"], ext.slots)
            if matched:
                param_ok_off += 1
                if in_bound:
                    param_ok_on += 1

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    n = len(cases)
    baseline_tok, _ = _schema_tokens(None)
    avg_tok = total_tokens / n if n else 0.0
    return {
        "label": label,
        "enabled": enabled,
        "k": k,
        "use_domain": use_domain,
        "use_hint": use_hint,
        "cases": n,
        "recall_at_k": round(hits / n, 4) if n else 0.0,
        "hits": hits,
        "avg_bound_tools": round(total_tools_bound / n, 2) if n else 0.0,
        "baseline_tools": len(registry.list_tool_names()),
        "avg_schema_tokens": round(avg_tok, 1),
        "baseline_schema_tokens": baseline_tok,
        "schema_token_reduction_pct": round((1.0 - avg_tok / baseline_tok) * 100.0, 2) if baseline_tok else 0.0,
        "tokenizer": tok_method,
        "selection_acc_off": round(sel_ok_off / n, 4) if n else 0.0,
        "selection_acc_on": round(sel_ok_on / n, 4) if n else 0.0,
        "param_cases": param_total,
        "param_acc_off": round(param_ok_off / param_total, 4) if param_total else None,
        "param_acc_on": round(param_ok_on / param_total, 4) if param_total else None,
        "mode_counts": mode_counts,
        "elapsed_ms": round(elapsed_ms, 1),
        "misses_sample": misses,
    }


async def main() -> int:
    # Ensure zero LLM slot extraction calls during deterministic eval
    settings.SLOT_EXTRACTOR_LLM_ENABLED = False
    clear_embedding_index_cache()

    engine_info = get_embedding_engine_info()
    cases = _load_dev_cases()
    print(f"Loaded {len(cases)} dev-split cases; embedding_engine={engine_info}")

    results = [
        await _evaluate_mode(cases, label="off_all_16", enabled=False, k=6, use_domain=False, use_hint=False),
        await _evaluate_mode(cases, label="on_embedding_only_k6", enabled=True, k=6, use_domain=False, use_hint=False),
        await _evaluate_mode(cases, label="on_embedding_only_k8", enabled=True, k=8, use_domain=False, use_hint=False),
        await _evaluate_mode(cases, label="on_embedding_only_k10", enabled=True, k=10, use_domain=False, use_hint=False),
        await _evaluate_mode(cases, label="on_domain_plus_emb_k6", enabled=True, k=6, use_domain=True, use_hint=False),
        await _evaluate_mode(cases, label="on_domain_plus_hint_k6", enabled=True, k=6, use_domain=True, use_hint=True),
    ]

    report = {
        "issue": "Issue-0104",
        "dataset": "benchmark/agent-eval-dataset.json (split == 'dev' ONLY)",
        "dev_tool_cases": len(cases),
        "embedding_engine": engine_info,
        "notes": (
            "Selection/param accuracy uses deterministic offline _resolve_target_tool and "
            "extract_slots_for_tool (SLOT_EXTRACTOR_LLM_ENABLED=False); retrieval ON accuracy "
            "gates credit on gold_tool remaining in retrieved_tool_names."
        ),
        "results": results,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    md_lines = [
        "# Issue-0104 Tool Retrieval Evaluation (dev split ONLY)",
        "",
        f"- **Dataset**: `benchmark/agent-eval-dataset.json` (`split == 'dev'`, {len(cases)} turns across 16 tools)",
        f"- **Embedding provider**: `{engine_info.get('fingerprint')}` (provider=`{engine_info.get('provider')}`, dim=`{engine_info.get('dimension')}`)",
        "- **Selection/Param eval**: deterministic offline (`_resolve_target_tool` + `extract_slots_for_tool`, `SLOT_EXTRACTOR_LLM_ENABLED=False`)",
        "",
        "| Mode | Recall@K | Hits/Total | Avg Bound Tools | Schema Tokens | Reduction | Sel Acc (Off -> On) | Param Acc (Off -> On) |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for r in results:
        p_off = f"{r['param_acc_off']*100:.1f}%" if r["param_acc_off"] is not None else "n/a"
        p_on = f"{r['param_acc_on']*100:.1f}%" if r["param_acc_on"] is not None else "n/a"
        md_lines.append(
            f"| `{r['label']}` | {r['recall_at_k']*100:.2f}% | {r['hits']}/{r['cases']} "
            f"| {r['avg_bound_tools']:.2f}/16 | {r['avg_schema_tokens']:.1f}/{r['baseline_schema_tokens']} "
            f"| {r['schema_token_reduction_pct']:.1f}% "
            f"| {r['selection_acc_off']*100:.2f}% -> {r['selection_acc_on']*100:.2f}% "
            f"| {p_off} -> {p_on} |"
        )
    md_lines.append("")
    OUT_MD.write_text("\n".join(md_lines), encoding="utf-8")

    for r in results:
        print(
            f"{r['label']}: recall={r['recall_at_k']*100:.2f}% avg_tools={r['avg_bound_tools']:.2f} "
            f"tokens={r['avg_schema_tokens']:.1f}/{r['baseline_schema_tokens']} (-{r['schema_token_reduction_pct']:.1f}%) "
            f"sel={r['selection_acc_off']*100:.2f}%->{r['selection_acc_on']*100:.2f}% modes={r['mode_counts']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
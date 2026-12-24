"""Offline dev-only calibration CLI for the Tier 1.5 semantic router.

Usage:
    PYTHONUTF8=1 backend/.venv/Scripts/python.exe scripts/calibrate_semantic_router.py \
        --embedding-provider local_semantic --merge
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import sys
from typing import Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.core.config import settings  # noqa: E402
from backend.graph.routing.calibration import (  # noqa: E402
    assert_no_test_leakage,
    calibrate_thresholds_on_dev,
    load_dev_routing_examples,
    merge_thresholds_profile,
)
from backend.graph.routing.embedding_index import (  # noqa: E402
    abuild_or_get_embedding_index,
    clear_embedding_index_cache,
)
from backend.graph.routing.semantic_router import (  # noqa: E402
    EXEMPLARS_PATH,
    LABEL_METADATA,
    THRESHOLDS_PATH,
    compute_exemplars_sha256,
    load_exemplars,
)
from backend.rag import embeddings as embeddings_mod  # noqa: E402

_DEFAULT_DATASET = _REPO_ROOT / "benchmark" / "agent-eval-dataset.json"
_EMBED_BATCH_SIZE = 32


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Calibrate Tier 1.5 semantic router thresholds on split=='dev' (LOO)."
    )
    parser.add_argument("--dataset", type=Path, default=_DEFAULT_DATASET)
    parser.add_argument("--exemplars", type=Path, default=EXEMPLARS_PATH)
    parser.add_argument("--out", type=Path, default=THRESHOLDS_PATH)
    parser.add_argument(
        "--embedding-provider",
        choices=("auto", "local_semantic", "siliconflow", "fastembed"),
        default="auto",
    )
    parser.add_argument("--min-precision", type=float, default=0.98)
    parser.add_argument("--min-hits", type=int, default=5)
    parser.add_argument("--n-bins", type=int, default=10)
    parser.add_argument("--per-label-k", type=int, default=3)
    parser.add_argument(
        "--merge",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Merge calibrated profile into existing thresholds.json (default: True).",
    )
    return parser.parse_args(argv)


async def _run_calibration(args: argparse.Namespace) -> int:
    exemplars = load_exemplars(args.exemplars)
    assert_no_test_leakage(exemplars, args.dataset)
    exemplars_sha = compute_exemplars_sha256(args.exemplars)

    dev_examples = load_dev_routing_examples(args.dataset)
    if not dev_examples:
        print("ERROR: No benign dev routing examples found.", file=sys.stderr)
        return 1

    original_provider = settings.EMBEDDING_PROVIDER
    try:
        if args.embedding_provider != "auto":
            settings.EMBEDDING_PROVIDER = args.embedding_provider
        embeddings_mod.reset_embedding_engine()
        clear_embedding_index_cache()

        engine_info = embeddings_mod.get_embedding_engine_info()
        index = await abuild_or_get_embedding_index(
            exemplars,
            content_sha256=exemplars_sha,
            force_rebuild=True,
            batch_size=_EMBED_BATCH_SIZE,
        )
        if index is None:
            print(
                f"ERROR: Failed to build EmbeddingIndex for provider={args.embedding_provider}.",
                file=sys.stderr,
            )
            return 2

        texts = [ex.query for ex in dev_examples]
        query_vectors: list[list[float]] = []
        for start in range(0, len(texts), _EMBED_BATCH_SIZE):
            batch = texts[start : start + _EMBED_BATCH_SIZE]
            batch_vecs = await embeddings_mod.aget_embeddings_batch(batch)
            if len(batch_vecs) != len(batch):
                print("ERROR: Dev query embedding count mismatch.", file=sys.stderr)
                return 2
            query_vectors.extend(batch_vecs)

        result = calibrate_thresholds_on_dev(
            index,
            dev_examples,
            query_vectors,
            label_metadata=LABEL_METADATA,
            per_label_k=args.per_label_k,
            min_precision=args.min_precision,
            min_hits=args.min_hits,
            n_bins=args.n_bins,
        )
        payload = merge_thresholds_profile(
            args.out,
            engine_info=engine_info,
            exemplars_sha256=exemplars_sha,
            calibration_result=result,
            merge=args.merge,
            set_active=True,
        )

        metrics = result["calibration_metrics"]
        summary = {
            "profile": engine_info["fingerprint"],
            "exemplars_sha256": exemplars_sha[:16],
            "total_profiles": len(payload["profiles"]),
            "tau_hi": result["tau_hi"],
            "tau_lo": result["tau_lo"],
            "delta": result["delta"],
            "hit_count": metrics["hit_count"],
            "total_dev_queries": metrics["total_dev_queries"],
            "coverage": metrics["coverage"],
            "hit_precision": metrics["hit_precision"],
            "ambiguous_count": metrics["ambiguous_count"],
            "ambiguous_top3_recall": metrics["ambiguous_top3_recall"],
            "miss_count": metrics["miss_count"],
            "overall_top1_accuracy": metrics["overall_top1_accuracy"],
            "overall_top3_recall": metrics["overall_top3_recall"],
            "ece_constant": metrics["ece_constant"],
            "ece_calibrated": metrics["ece_calibrated"],
            "hit_ece_constant": metrics["hit_ece_constant"],
            "hit_ece_calibrated": metrics["hit_ece_calibrated"],
            "safe_zero_hit_fallback": metrics["safe_zero_hit_fallback"],
            "out": str(args.out),
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    finally:
        settings.EMBEDDING_PROVIDER = original_provider
        embeddings_mod.reset_embedding_engine()
        clear_embedding_index_cache()


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        return asyncio.run(_run_calibration(args))
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
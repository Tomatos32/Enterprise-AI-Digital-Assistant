"""3-prompt consensus offline distiller using the configured non-thinking chat LLM.

Enforces strict internal LLM hygiene:
- ``get_router_llm(timeout_sec=...)`` (non-thinking, non-streaming)
- ``callbacks=[]`` and ``tags=["internal_distill"]``
- explicit ``asyncio.wait_for`` timeout + ``close_if_not_pooled`` cleanup
- ``--max-llm-calls`` hard call budget cap
- only 3/3 unanimous valid labels enter training JSONL; disagreements go to review queue.

Usage:
    PYTHONUTF8=1 backend/.venv/Scripts/python.exe scripts/route_distill/label_with_llm.py \
        --in logs/distill/utterances.jsonl \
        --train-out logs/distill/route_labeled_train.jsonl \
        --review-out logs/distill/route_review_queue.jsonl \
        --max-llm-calls 90 --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path
import re
import sys
from typing import Any, Awaitable, Callable, Mapping, Optional, Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from langchain_core.messages import HumanMessage, SystemMessage  # noqa: E402

from backend.core.http_pool import close_if_not_pooled  # noqa: E402
from backend.core.llm import get_router_llm  # noqa: E402
from backend.core.telemetry_store import redact_text  # noqa: E402
from backend.graph.routing.semantic_router import LABEL_METADATA  # noqa: E402
from scripts.route_distill.collect_utterances import (  # noqa: E402
    _DEFAULT_DATASET,
    assert_records_no_test_leakage,
    write_jsonl,
)

logger = logging.getLogger("route_distill.label")

LabelFn = Callable[[str, int, str], Awaitable[Optional[str]]]

_LABELS_LIST_TEXT = "\n".join(
    f"- {label}: {zh}" for label, (_, _, zh) in sorted(LABEL_METADATA.items())
)
_LABEL_KEYS_SORTED = sorted(LABEL_METADATA.keys(), key=len, reverse=True)
_JSON_OBJ_RE = re.compile(r"\{.*?\}", re.DOTALL)

PROMPT_TEMPLATES: tuple[str, str, str] = (
    (
        "你是企业AI助手的离线意图标注员。请仅从下列合法标签中选择最符合用户诉求的唯一标签，"
        '并仅输出 JSON 对象 {"label": "<标签名>"}，不要输出任何额外说明：\n'
        f"{_LABELS_LIST_TEXT}"
    ),
    (
        "请判断下面这条员工消息应当路由到哪个企业能力标签。"
        "注意：政策制度咨询选 retrieve；日常寒暄或通用文案选 chat；"
        "单一步骤业务办理选对应 tool:*；大额审批选 approval；跨多系统复杂编排选 agent。"
        '严格返回 JSON {"label": "<标签名>"}：\n'
        f"{_LABELS_LIST_TEXT}"
    ),
    (
        "从路由分类器监督数据构建角度，请为给定句子标注唯一准确标签。"
        "只允许使用以下枚举值之一，禁止创造新标签。"
        '输出格式仅限 {"label": "<标签名>"}：\n'
        f"{_LABELS_LIST_TEXT}"
    ),
)


def parse_label_response(raw_text: Any) -> Optional[str]:
    """Extract and validate a canonical label from raw LLM output."""
    if not isinstance(raw_text, str):
        return None
    cleaned = raw_text.strip()
    if not cleaned:
        return None
    if cleaned in LABEL_METADATA:
        return cleaned

    match = _JSON_OBJ_RE.search(cleaned)
    if match:
        try:
            obj = json.loads(match.group(0))
            if isinstance(obj, Mapping):
                candidate = str(obj.get("label") or "").strip()
                if candidate in LABEL_METADATA:
                    return candidate
        except Exception:
            pass

    for key in _LABEL_KEYS_SORTED:
        if key in cleaned:
            return key
    return None


async def _invoke_router_llm_once(
    utterance: str,
    prompt_idx: int,
    system_prompt: str,
    *,
    timeout_sec: float = 5.0,
) -> Optional[str]:
    del prompt_idx
    llm = get_router_llm(timeout_sec=timeout_sec)
    if llm is None:
        return None

    async_client = getattr(llm, "async_client", None)
    try:
        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=utterance),
        ]
        response = await asyncio.wait_for(
            llm.ainvoke(
                messages,
                config={"callbacks": [], "tags": ["internal_distill"]},
            ),
            timeout=timeout_sec,
        )
        content = getattr(response, "content", response)
        return parse_label_response(str(content or ""))
    except Exception as exc:
        logger.warning("[LabelWithLLM] LLM vote failed: %s", exc)
        return None
    finally:
        await close_if_not_pooled(async_client)


def load_jsonl(path: Path | str) -> list[dict[str, Any]]:
    file_path = Path(path)
    if not file_path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in file_path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text:
            continue
        obj = json.loads(text)
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


async def label_records_with_consensus(
    records: Sequence[Mapping[str, Any]],
    *,
    dataset_path: Path | str = _DEFAULT_DATASET,
    max_llm_calls: int = 90,
    timeout_sec: float = 5.0,
    dry_run: bool = False,
    label_fn: Optional[LabelFn] = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    """Run 3-prompt consensus labeling.

    Only records achieving 3/3 identical valid labels enter ``train_records``.
    Disagreements, invalid outputs, or budget-deferred rows enter ``review_records``.
    """
    assert_records_no_test_leakage(records, dataset_path)

    train_records: list[dict[str, Any]] = []
    review_records: list[dict[str, Any]] = []
    calls_used = 0
    budget_limit = max(0, int(max_llm_calls))
    stats: dict[str, int] = {
        "input_total": len(records),
        "consensus_3_of_3": 0,
        "review_disagreement": 0,
        "review_budget_deferred": 0,
        "dry_run_skipped": 0,
        "llm_calls_used": 0,
    }

    for rec in records:
        text = (redact_text(str(rec.get("text") or rec.get("query_redacted") or ""), max_len=500) or "").strip()
        if not text:
            continue
        rec_id = str(rec.get("id") or "")
        source = str(rec.get("source") or "unknown")

        if dry_run:
            stats["dry_run_skipped"] += 1
            continue

        if calls_used + len(PROMPT_TEMPLATES) > budget_limit:
            review_records.append(
                {
                    "id": rec_id,
                    "text": text,
                    "source": source,
                    "votes": [],
                    "reason": "budget_exceeded",
                }
            )
            stats["review_budget_deferred"] += 1
            continue

        votes: list[Optional[str]] = []
        for idx, sys_prompt in enumerate(PROMPT_TEMPLATES):
            calls_used += 1
            if label_fn is not None:
                raw_vote = await label_fn(text, idx, sys_prompt)
                vote = parse_label_response(raw_vote) if raw_vote is not None else None
            else:
                vote = await _invoke_router_llm_once(
                    text,
                    idx,
                    sys_prompt,
                    timeout_sec=timeout_sec,
                )
            votes.append(vote)

        if all(v is not None and v in LABEL_METADATA for v in votes) and len(set(votes)) == 1:
            consensus_label = str(votes[0])
            train_records.append(
                {
                    "id": rec_id,
                    "text": text,
                    "label": consensus_label,
                    "source": source,
                    "votes": list(votes),
                    "agreement": "3/3",
                }
            )
            stats["consensus_3_of_3"] += 1
        else:
            review_records.append(
                {
                    "id": rec_id,
                    "text": text,
                    "source": source,
                    "votes": votes,
                    "reason": "disagreement_or_invalid",
                }
            )
            stats["review_disagreement"] += 1

    stats["llm_calls_used"] = calls_used
    assert_records_no_test_leakage(train_records, dataset_path)
    return train_records, review_records, stats


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="3-prompt consensus LLM labeling for route distillation."
    )
    parser.add_argument("--in", dest="in_path", type=Path, required=True)
    parser.add_argument(
        "--train-out",
        type=Path,
        default=_REPO_ROOT / "logs" / "distill" / "route_labeled_train.jsonl",
    )
    parser.add_argument(
        "--review-out",
        type=Path,
        default=_REPO_ROOT / "logs" / "distill" / "route_review_queue.jsonl",
    )
    parser.add_argument("--dataset", type=Path, default=_DEFAULT_DATASET)
    parser.add_argument("--max-llm-calls", type=int, default=90)
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--dry-run", action="store_true", default=False)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    args = _parse_args(argv)
    records = load_jsonl(args.in_path)
    train_records, review_records, stats = asyncio.run(
        label_records_with_consensus(
            records,
            dataset_path=args.dataset,
            max_llm_calls=int(args.max_llm_calls),
            timeout_sec=float(args.timeout),
            dry_run=bool(args.dry_run),
        )
    )
    if not args.dry_run:
        write_jsonl(args.train_out, train_records)
        write_jsonl(args.review_out, review_records)
    logger.info("Labeling complete | stats=%s", json.dumps(stats))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""Collect PII-redacted routing utterances for offline distillation with zero test leakage.

Sources:
1. ``benchmark/agent-eval-dataset.json`` ``split == "dev"`` benign routing turns.
2. Optional MySQL/SQLite ``chat_messages`` (``role == "user"``) without ``user_id``.
3. Optional MySQL/SQLite ``telemetry_events`` (``category == "routing"``).

Usage:
    PYTHONUTF8=1 backend/.venv/Scripts/python.exe scripts/route_distill/collect_utterances.py \
        --skip-db --out .harness/logs/distill_utterances.jsonl
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
from pathlib import Path
import sys
from typing import Any, Iterable, Mapping, Optional, Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from sqlalchemy import select  # noqa: E402

from backend.core.telemetry_store import redact_text  # noqa: E402
from backend.db.session import SessionLocal  # noqa: E402
from backend.graph.routing.calibration import (  # noqa: E402
    assert_no_test_leakage,
    load_dev_routing_examples,
)
from backend.graph.routing.embedding_index import normalize_text_for_match  # noqa: E402
from backend.models.chat import ChatMessage  # noqa: E402
from backend.models.telemetry import TelemetryEvent  # noqa: E402

logger = logging.getLogger("route_distill.collect")
_DEFAULT_DATASET = _REPO_ROOT / "benchmark" / "agent-eval-dataset.json"
_DEFAULT_OUT = _REPO_ROOT / "logs" / "distill" / "utterances.jsonl"


def load_test_normalized_set(dataset_path: Path | str) -> set[str]:
    """Return normalized utterances from all ``split == 'test'`` turns."""
    raw = json.loads(Path(dataset_path).read_text(encoding="utf-8"))
    samples = raw.get("samples") if isinstance(raw, Mapping) else None
    if not isinstance(samples, list):
        raise ValueError(f"Invalid dataset format at {dataset_path}: missing 'samples'.")
    out: set[str] = set()
    for sample in samples:
        if not isinstance(sample, Mapping) or sample.get("split") != "test":
            continue
        for turn in sample.get("turns") or []:
            if not isinstance(turn, Mapping):
                continue
            user_text = turn.get("user")
            if isinstance(user_text, str) and user_text.strip():
                norm = normalize_text_for_match(user_text)
                if norm:
                    out.add(norm)
    return out


def assert_records_no_test_leakage(
    records: Iterable[Mapping[str, Any]],
    dataset_path: Path | str,
    *,
    text_key: str = "text",
) -> None:
    """Assert that zero records overlap any ``split == 'test'`` utterance."""
    grouped: dict[str, list[str]] = {}
    for rec in records:
        text = str(rec.get(text_key) or "").strip()
        if not text:
            continue
        label = str(rec.get("label") or rec.get("hint_label") or rec.get("source") or "unlabeled")
        grouped.setdefault(label, []).append(text)
    assert_no_test_leakage(grouped, dataset_path)


def _record_id(source: str, norm_text: str) -> str:
    digest = hashlib.sha256(f"{source}:{norm_text}".encode("utf-8")).hexdigest()[:16]
    return f"utt_{digest}"


def _extract_telemetry_query(event: TelemetryEvent) -> Optional[str]:
    if event.payload_json:
        try:
            payload = json.loads(event.payload_json)
            if isinstance(payload, Mapping):
                for key in ("query_redacted", "query", "user_query"):
                    val = payload.get(key)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
        except Exception:
            pass
    if event.summary and event.summary.strip():
        return event.summary.strip()
    return None


def collect_utterances(
    *,
    dataset_path: Path | str = _DEFAULT_DATASET,
    skip_db: bool = False,
    db_limit: int = 2000,
    drop_db_test_overlap: bool = True,
    max_text_len: int = 500,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Collect deduplicated, PII-redacted utterances with strict zero ``test`` leakage."""
    test_norm_set = load_test_normalized_set(dataset_path)
    seen_norms: set[str] = set()
    records: list[dict[str, Any]] = []
    stats: dict[str, int] = {
        "dev_added": 0,
        "chat_messages_added": 0,
        "telemetry_events_added": 0,
        "duplicates_skipped": 0,
        "test_overlaps_dropped": 0,
    }

    # 1. Dev split benign routing turns (drop any pre-existing overlap with split=="test").
    for ex in load_dev_routing_examples(dataset_path):
        redacted = (redact_text(ex.query, max_len=max_text_len) or "").strip()
        norm = normalize_text_for_match(redacted)
        if not norm:
            continue
        if norm in test_norm_set:
            stats["test_overlaps_dropped"] += 1
            logger.warning(
                "[Collect] Dropped dev utterance %s overlapping split=='test' turn.",
                ex.sample_id,
            )
            continue
        if norm in seen_norms:
            stats["duplicates_skipped"] += 1
            continue
        seen_norms.add(norm)
        records.append(
            {
                "id": _record_id("dev", norm),
                "text": redacted,
                "source": "dev",
                "hint_label": ex.expected_label,
                "sample_id": ex.sample_id,
            }
        )
        stats["dev_added"] += 1

    # 2. Optional DB sources (zero user_id selected or emitted).
    if not skip_db:
        try:
            with SessionLocal() as db:
                chat_rows = db.scalars(
                    select(ChatMessage.content)
                    .where(ChatMessage.role == "user")
                    .order_by(ChatMessage.id.desc())
                    .limit(max(0, int(db_limit)))
                ).all()
                for raw_text in chat_rows:
                    redacted = (redact_text(str(raw_text or ""), max_len=max_text_len) or "").strip()
                    norm = normalize_text_for_match(redacted)
                    if not norm:
                        continue
                    if norm in test_norm_set:
                        if drop_db_test_overlap:
                            stats["test_overlaps_dropped"] += 1
                            continue
                        raise ValueError("Test-split leakage detected in chat_messages.")
                    if norm in seen_norms:
                        stats["duplicates_skipped"] += 1
                        continue
                    seen_norms.add(norm)
                    records.append(
                        {
                            "id": _record_id("chat_messages", norm),
                            "text": redacted,
                            "source": "chat_messages",
                            "hint_label": None,
                        }
                    )
                    stats["chat_messages_added"] += 1

                ev_rows = db.scalars(
                    select(TelemetryEvent)
                    .where(TelemetryEvent.category == "routing")
                    .order_by(TelemetryEvent.id.desc())
                    .limit(max(0, int(db_limit)))
                ).all()
                for ev in ev_rows:
                    raw_q = _extract_telemetry_query(ev)
                    if not raw_q:
                        continue
                    redacted = (redact_text(raw_q, max_len=max_text_len) or "").strip()
                    norm = normalize_text_for_match(redacted)
                    if not norm:
                        continue
                    if norm in test_norm_set:
                        if drop_db_test_overlap:
                            stats["test_overlaps_dropped"] += 1
                            continue
                        raise ValueError("Test-split leakage detected in telemetry_events.")
                    if norm in seen_norms:
                        stats["duplicates_skipped"] += 1
                        continue
                    seen_norms.add(norm)
                    records.append(
                        {
                            "id": _record_id("telemetry_events", norm),
                            "text": redacted,
                            "source": "telemetry_events",
                            "hint_label": None,
                        }
                    )
                    stats["telemetry_events_added"] += 1
        except ValueError:
            raise
        except Exception as exc:
            logger.warning("[Collect] DB unavailable or skipped cleanly: %s", exc)
            stats["db_error"] = 1

    # Final hard assertion verifying zero leakage in emitted records.
    assert_records_no_test_leakage(records, dataset_path)
    stats["total"] = len(records)
    return records, stats


def write_jsonl(path: Path | str, records: Sequence[Mapping[str, Any]]) -> Path:
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(dict(rec), ensure_ascii=False, sort_keys=True) for rec in records]
    out_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8", newline="\n")
    return out_path


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Collect redacted routing utterances with strict zero test-split leakage."
    )
    parser.add_argument("--dataset", type=Path, default=_DEFAULT_DATASET)
    parser.add_argument("--out", type=Path, default=_DEFAULT_OUT)
    parser.add_argument("--skip-db", action="store_true", default=False)
    parser.add_argument("--db-limit", type=int, default=2000)
    parser.add_argument("--strict-db-leakage", action="store_true", default=False)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    args = _parse_args(argv)
    records, stats = collect_utterances(
        dataset_path=args.dataset,
        skip_db=bool(args.skip_db),
        db_limit=int(args.db_limit),
        drop_db_test_overlap=not bool(args.strict_db_leakage),
    )
    out_path = write_jsonl(args.out, records)
    logger.info("Collected %d utterances -> %s | stats=%s", len(records), out_path, json.dumps(stats))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
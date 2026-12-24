"""Export pending PII-redacted route hard cases into JSONL for offline distillation.

Usage:
    PYTHONUTF8=1 backend/.venv/Scripts/python.exe scripts/route_distill/export_hard_cases.py \
        --status pending --out logs/distill/hard_cases_pending.jsonl
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
import sys
from typing import Any, Callable, Optional, Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from backend.core.telemetry_store import redact_text  # noqa: E402
from backend.db.session import SessionLocal  # noqa: E402
from backend.models.route_hard_case import RouteHardCase  # noqa: E402
from scripts.route_distill.collect_utterances import write_jsonl  # noqa: E402

logger = logging.getLogger("route_distill.export_hard_cases")
_DEFAULT_OUT = _REPO_ROOT / "logs" / "distill" / "hard_cases_pending.jsonl"


def export_hard_cases(
    *,
    status: str = "pending",
    signal_type: Optional[str] = None,
    limit: int = 1000,
    mark_exported: bool = False,
    session_factory: Callable[[], Session] = SessionLocal,
) -> list[dict[str, Any]]:
    """Query ``route_hard_cases`` and return PII-rechecked JSONL-ready records (no ``user_id``)."""
    clean_status = str(status or "pending").strip()[:24]
    records: list[dict[str, Any]] = []
    with session_factory() as db:
        stmt = select(RouteHardCase).where(RouteHardCase.status == clean_status)
        if signal_type:
            stmt = stmt.where(RouteHardCase.signal_type == str(signal_type).strip()[:64])
        stmt = stmt.order_by(RouteHardCase.created_at.asc(), RouteHardCase.id.asc()).limit(
            max(1, int(limit))
        )
        rows = list(db.scalars(stmt).all())
        for row in rows:
            safe_text = (redact_text(row.query_redacted, max_len=500) or "").strip()
            if not safe_text:
                continue
            records.append(
                {
                    "id": f"hc_{row.id}",
                    "text": safe_text,
                    "source": "route_hard_cases",
                    "signal_type": row.signal_type,
                    "predicted_label": row.predicted_label,
                    "predicted_method": row.predicted_method,
                    "confidence": row.confidence,
                    "labeled_label": row.labeled_label,
                    "status": row.status,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                }
            )
            if mark_exported and row.status == "pending":
                row.status = "exported"
        if mark_exported and rows:
            db.commit()
    return records


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export pending PII-redacted route hard cases to JSONL."
    )
    parser.add_argument("--status", type=str, default="pending")
    parser.add_argument("--signal-type", type=str, default=None)
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--mark-exported", action="store_true", default=False)
    parser.add_argument("--out", type=Path, default=_DEFAULT_OUT)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    args = _parse_args(argv)
    records = export_hard_cases(
        status=args.status,
        signal_type=args.signal_type,
        limit=int(args.limit),
        mark_exported=bool(args.mark_exported),
    )
    out_path = write_jsonl(args.out, records)
    logger.info("Exported %d hard case(s) -> %s | meta=%s", len(records), out_path, json.dumps({"status": args.status, "signal_type": args.signal_type}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
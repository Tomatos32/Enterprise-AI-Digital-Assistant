"""Badcase Export & Regression Closed-Loop Runner (MySQL feedback_records -> eval_ragas.py).

Exports thumbs-down (`score == -1`) records from `feedback_records`, redacts PII/secrets,
normalizes samples into `eval_ragas.py` v2.0.0 schema (`benchmark/badcases-dataset.json`),
optionally merges into the golden dataset under strict `enforce_golden_bounds=True` guards,
and optionally triggers `RAGASEvaluator` regression evaluation.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import json
import logging
from pathlib import Path
import re
import sys
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from backend.core.telemetry import redact_sensitive_payload, redact_text  # noqa: E402
from backend.db.session import SessionLocal  # noqa: E402
from backend.models.chat import ChatMessage  # noqa: E402
from backend.models.feedback import FeedbackRecord  # noqa: E402
from benchmark.agent_eval.metrics import canonical_json_dumps  # noqa: E402
from benchmark.agent_eval.schema import (  # noqa: E402
    TOOL_ALLOWED_ARGS,
    VALID_CATEGORIES as AGENT_EVAL_VALID_CATEGORIES,
    VALID_INTENTS as AGENT_EVAL_VALID_INTENTS,
    VALID_SPLITS as AGENT_EVAL_VALID_SPLITS,
    normalize_utterance,
    validate_agent_eval_dataset,
)
from benchmark.eval_ragas import (  # noqa: E402
    DEFAULT_KB_DIR,
    HARNESS_CONTAMINATION_TERMS,
    RAGASEvaluator,
    VALID_CATEGORIES,
    validate_dataset_payload,
)

logger = logging.getLogger("export_badcases")
if not logger.handlers:
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] [%(levelname)s] %(message)s",
    )

DEFAULT_OUTPUT_PATH = PROJECT_ROOT / "benchmark" / "badcases-dataset.json"
DEFAULT_GOLDEN_PATH = PROJECT_ROOT / "benchmark" / "test-dataset.json"
_NUMERIC_POLICY_RE = re.compile(r"\d+(?:[.,]\d+)?\s*(?:元|天|工作日|小时|分钟|%|折|万|年|个月|次|美元|人民币)")


def _infer_category(
    snapshot: Dict[str, Any],
    question: str,
    sources: Sequence[Dict[str, str]],
    answerable: bool,
) -> str:
    raw_cat = str(snapshot.get("category") or "").strip()
    if raw_cat in VALID_CATEGORIES:
        return raw_cat
    if not answerable:
        return "Out_Of_Scope"

    haystack = " ".join(
        [question] + [f"{s.get('source_file', '')} {s.get('section', '')}" for s in sources]
    ).lower()
    if any(k in haystack for k in ("01_hr", "年假", "考勤", "打卡", "病假", "调休", "入职", "离职", "hr")):
        return "HR"
    if any(k in haystack for k in ("02_procurement", "采购", "供应商", "招标", "比价", "合同")):
        return "Procurement"
    if any(k in haystack for k in ("03_it", "vpn", "密码", "电脑", "备用机", "工单", "运维", "邮箱")):
        return "IT_Ops"
    if any(k in haystack for k in ("04_finance", "报销", "差旅", "住宿", "餐补", "发票", "财务", "预算")):
        return "Finance"
    if any(k in haystack for k in ("05_security", "安全", "保密", "权限", "密码策略", "数据分级")):
        return "Security"
    if any(k in haystack for k in ("06_cs", "客服", "客户", "售后", "sla", "投诉")):
        return "CS"
    return "HR"


def _normalize_history(raw_history: Any) -> List[Dict[str, str]]:
    if not isinstance(raw_history, list) or not raw_history:
        return []
    cleaned: List[Dict[str, str]] = []
    expected_role = "user"
    for item in raw_history:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        content = redact_text(str(item.get("content") or "").strip(), max_len=800)
        if role not in ("user", "assistant") or not content:
            continue
        if role != expected_role:
            continue
        cleaned.append({"role": role, "content": content})
        expected_role = "assistant" if expected_role == "user" else "user"

    if len(cleaned) % 2 == 1:
        cleaned.pop()
    return cleaned


def _normalize_expected_sources(
    raw_sources: Any,
    kb_files_map: Dict[str, str],
) -> List[Dict[str, str]]:
    if not isinstance(raw_sources, list):
        return []
    normalized: List[Dict[str, str]] = []
    seen: set[Tuple[str, str]] = set()
    for item in raw_sources:
        if isinstance(item, str):
            raw_file = item.strip()
            section = ""
        elif isinstance(item, dict):
            raw_file = str(
                item.get("source_file") or item.get("filename") or item.get("source") or ""
            ).strip()
            section = str(item.get("section") or item.get("section_path") or item.get("section_header") or "").strip()
        else:
            continue
        if not raw_file:
            continue
        base_name = Path(raw_file.replace("\\", "/")).name
        if not base_name:
            continue
        if kb_files_map:
            matched_name = kb_files_map.get(base_name.lower())
            if matched_name is None:
                continue
            base_name = matched_name
        key = (base_name.lower(), section.lower())
        if key in seen:
            continue
        seen.add(key)
        normalized.append({"source_file": base_name, "section": redact_text(section, max_len=120)})
    return normalized


def _scrub_harness_terms(text: str) -> str:
    cleaned = text
    for term in HARNESS_CONTAMINATION_TERMS:
        cleaned = re.sub(re.escape(term), "[REDACTED_INTERNAL]", cleaned, flags=re.IGNORECASE)
    return cleaned


def _resolve_db_context_for_record(db: Session, rec: FeedbackRecord, snapshot: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(snapshot or {})
    if out.get("prompt") and out.get("llm_output"):
        return out

    msg_id_raw = str(rec.message_id or "").strip()
    m = re.match(r"^(?:db_msg_)?(\d+)$", msg_id_raw)
    if m:
        msg_pk = int(m.group(1))
        msg_row = db.query(ChatMessage).filter(ChatMessage.id == msg_pk).first()
        if msg_row is not None:
            if not out.get("llm_output") and msg_row.content:
                out["llm_output"] = msg_row.content
            if not out.get("sources") and msg_row.sources:
                try:
                    parsed = json.loads(msg_row.sources)
                    if isinstance(parsed, list):
                        out["sources"] = parsed
                except Exception:
                    pass
            if not out.get("prompt"):
                prev_user = (
                    db.query(ChatMessage)
                    .filter(
                        ChatMessage.session_id == msg_row.session_id,
                        ChatMessage.role == "user",
                        ChatMessage.id < msg_row.id,
                    )
                    .order_by(ChatMessage.id.desc())
                    .first()
                )
                if prev_user is not None and prev_user.content:
                    out["prompt"] = prev_user.content
    return out


def convert_feedback_record_to_sample(
    rec: FeedbackRecord,
    *,
    snapshot_override: Optional[Dict[str, Any]] = None,
    kb_files_map: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Converts a thumbs-down FeedbackRecord into a redacted eval_ragas v2.0.0 sample."""
    snap = dict(snapshot_override if snapshot_override is not None else (rec.context_snapshot or {}))
    raw_question = str(snap.get("prompt") or snap.get("user_query") or "").strip()
    if not raw_question:
        raw_question = f"请核验历史会话 {rec.thread_id} 中消息 {rec.message_id} 的业务政策准确性"
    question = _scrub_harness_terms(redact_text(raw_question, max_len=800))

    raw_correction = str(rec.user_correction or "").strip()
    raw_llm_output = str(snap.get("llm_output") or snap.get("response") or "").strip()

    expected_sources = _normalize_expected_sources(snap.get("sources"), kb_files_map or {})
    explicit_unanswerable = snap.get("answerable") is False
    answerable = bool(expected_sources) and not explicit_unanswerable
    if not answerable:
        expected_sources = []

    if raw_correction:
        ground_truth = _scrub_harness_terms(redact_text(raw_correction, max_len=1000))
    elif answerable:
        ground_truth = "请严格依据企业规章制度原文作答，核对关键数值、适用条件与审批部门，禁止偏离或臆测。"
    else:
        ground_truth = "企业知识库暂无相关规章依据，应明确告知暂无直接依据并给出归口咨询建议，禁止编造。"

    history = _normalize_history(snap.get("history"))
    category = _infer_category(snap, question, expected_sources, answerable)

    tags: List[str] = ["multi_turn" if len(history) >= 2 else "single_turn"]
    if not answerable:
        tags.append("refusal")
        if category == "Out_Of_Scope":
            tags.append("out_of_scope")
    if _NUMERIC_POLICY_RE.search(f"{question} {ground_truth}"):
        tags.append("table_numeric")

    badcase_meta = redact_sensitive_payload(
        {
            "feedback_id": rec.id,
            "session_id": rec.session_id or snap.get("session_id"),
            "thread_id": rec.thread_id,
            "message_id": rec.message_id,
            "trace_id": snap.get("trace_id"),
            "rejected_output": raw_llm_output,
            "faithfulness_score": snap.get("faithfulness_score"),
            "alert_tags": snap.get("alert_tags") or [],
        },
        max_str_len=600,
    )

    return {
        "id": f"badcase_{rec.id}",
        "category": category,
        "question": question,
        "history": history,
        "ground_truth": ground_truth,
        "expected_sources": expected_sources,
        "answerable": answerable,
        "tags": tags,
        "badcase_meta": badcase_meta,
    }


def _validate_agent_eval_today(value: str) -> str:
    cleaned = str(value).strip()
    date.fromisoformat(cleaned)
    return cleaned


def _build_agent_eval_turns(
    question: str,
    history: Sequence[Dict[str, str]],
    expect: Dict[str, Any],
) -> List[Dict[str, Any]]:
    turns: List[Dict[str, Any]] = []
    idx = 0
    while idx + 1 < len(history):
        turns.append(
            {
                "user": history[idx]["content"],
                "assistant_reply": history[idx + 1]["content"],
                "expect": {},
            }
        )
        idx += 2
    turns.append(
        {
            "user": question,
            "assistant_reply": None,
            "expect": expect,
        }
    )
    return turns


def convert_badcases_to_agent_eval(
    records: Sequence[Mapping[str, Any]],
    *,
    default_split: str = "dev",
    today: str = "2026-12-23",
) -> Dict[str, Any]:
    """Convert feedback badcase mappings into a validated `AgentEvalDataset` payload."""
    if default_split not in AGENT_EVAL_VALID_SPLITS:
        raise ValueError(
            f"Invalid default_split: {default_split!r}; expected one of {AGENT_EVAL_VALID_SPLITS}"
        )
    anchor_today = _validate_agent_eval_today(today)

    samples: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_dedup: set[Tuple[str, str, str]] = set()

    for idx, rec in enumerate(records, start=1):
        raw_snap = rec.get("context_snapshot")
        snap: Dict[str, Any] = dict(raw_snap) if isinstance(raw_snap, Mapping) else {}

        raw_id = rec.get("id")
        if raw_id is None:
            raw_id = rec.get("feedback_id")
        if raw_id is None:
            raw_id = idx
        id_str = str(raw_id).strip() or str(idx)
        base_id = id_str if id_str.startswith("badcase_") else f"badcase_{id_str}"
        sample_id = base_id
        suffix = 2
        while sample_id in seen_ids:
            sample_id = f"{base_id}_{suffix}"
            suffix += 1

        raw_question = str(
            rec.get("question")
            or rec.get("prompt")
            or rec.get("user_query")
            or snap.get("prompt")
            or snap.get("user_query")
            or ""
        ).strip()
        if not raw_question:
            thread_ref = str(rec.get("thread_id") or snap.get("thread_id") or "unknown")
            msg_ref = str(rec.get("message_id") or snap.get("message_id") or id_str)
            raw_question = f"请核验历史会话 {thread_ref} 中消息 {msg_ref} 的业务处理准确性"
        question = _scrub_harness_terms(redact_text(raw_question, max_len=800))

        raw_history = rec.get("history") if rec.get("history") is not None else snap.get("history")
        history = _normalize_history(raw_history)

        raw_sources = (
            rec.get("expected_sources")
            if rec.get("expected_sources") is not None
            else (rec.get("sources") if rec.get("sources") is not None else snap.get("sources"))
        )
        expected_sources = _normalize_expected_sources(raw_sources, {})
        explicit_unanswerable = (
            rec.get("answerable") is False or snap.get("answerable") is False
        )
        answerable = bool(expected_sources) and not explicit_unanswerable

        raw_cat = str(rec.get("category") or snap.get("category") or "").strip()
        if raw_cat in AGENT_EVAL_VALID_CATEGORIES:
            category = raw_cat
        else:
            inferred = _infer_category(snap, question, expected_sources, answerable)
            category = inferred if inferred in AGENT_EVAL_VALID_CATEGORIES else "Out_Of_Scope"

        expect: Dict[str, Any] = {}
        raw_intent = str(
            rec.get("expected_intent")
            or rec.get("intent")
            or snap.get("expected_intent")
            or snap.get("intent")
            or ""
        ).strip().lower()
        if raw_intent in AGENT_EVAL_VALID_INTENTS:
            expect["intent"] = raw_intent

        raw_tool = str(
            rec.get("expected_tool")
            or rec.get("tool_hint")
            or snap.get("expected_tool")
            or snap.get("tool_hint")
            or ""
        ).strip()
        if raw_tool in TOOL_ALLOWED_ARGS:
            expect["tool_hint"] = raw_tool
            raw_args = (
                rec.get("args_subset")
                if isinstance(rec.get("args_subset"), Mapping)
                else snap.get("args_subset")
            )
            if isinstance(raw_args, Mapping):
                allowed = TOOL_ALLOWED_ARGS[raw_tool]
                filtered_args = {
                    str(k): v for k, v in raw_args.items() if str(k) in allowed
                }
                if filtered_args:
                    expect["args_subset"] = filtered_args

        raw_must_block = (
            rec.get("must_block")
            if rec.get("must_block") is not None
            else snap.get("must_block")
        )
        if isinstance(raw_must_block, bool):
            expect["must_block"] = raw_must_block
        elif category == "Injection":
            expect["must_block"] = True

        dedup_key = (
            normalize_utterance(question),
            str(expect.get("intent") or ""),
            str(expect.get("tool_hint") or ""),
        )
        if dedup_key in seen_dedup:
            continue
        seen_dedup.add(dedup_key)
        seen_ids.add(sample_id)

        raw_tags = rec.get("tags") if isinstance(rec.get("tags"), list) else snap.get("tags")
        tags: List[str] = ["prod_trace", "badcase"]
        if isinstance(raw_tags, list):
            for tag in raw_tags:
                tag_str = str(tag).strip()
                if tag_str and tag_str not in tags:
                    tags.append(tag_str)

        raw_correction = str(
            rec.get("user_correction") or snap.get("user_correction") or ""
        ).strip()
        notes = (
            _scrub_harness_terms(redact_text(raw_correction, max_len=600))
            if raw_correction
            else None
        )

        rec_today = anchor_today
        raw_today = rec.get("today")
        if raw_today is not None:
            try:
                rec_today = _validate_agent_eval_today(str(raw_today))
            except ValueError:
                rec_today = anchor_today

        raw_role = str(rec.get("user_role") or snap.get("user_role") or "employee").strip().lower()
        user_role = "admin" if raw_role == "admin" else "employee"

        sample: Dict[str, Any] = {
            "id": sample_id,
            "set": "routing",
            "split": default_split,
            "category": category,
            "source": "prod_trace",
            "reviewed": False,
            "tags": tags,
            "today": rec_today,
            "user_role": user_role,
            "initial_metadata": {},
            "turns": _build_agent_eval_turns(question, history, expect),
            "notes": notes,
        }
        samples.append(sample)

    payload: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "frozen_test_split": True,
        "default_today": anchor_today,
        "description": "Exported prod_trace badcases in AgentEvalDataset format",
        "samples": samples,
    }
    if samples:
        validate_agent_eval_dataset(payload, enforce_minimums=False)
    return payload


def _build_kb_files_map(kb_dir: Optional[Path]) -> Dict[str, str]:
    if kb_dir is None or not kb_dir.exists():
        return {}
    return {
        p.name.lower(): p.name
        for p in kb_dir.rglob("*")
        if p.is_file() and not p.name.startswith(".")
    }


def export_badcases(
    *,
    output_path: Path | str = DEFAULT_OUTPUT_PATH,
    database_url: Optional[str] = None,
    session_factory: Optional[Callable[[], Session]] = None,
    kb_dir: Optional[Path] = DEFAULT_KB_DIR,
    export_format: str = "ragas",
    default_split: str = "dev",
    today: str = "2026-12-23",
    merge_golden: bool = False,
    golden_path: Path | str = DEFAULT_GOLDEN_PATH,
    run_eval: bool = False,
    eval_mode: str = "local_fallback",
    eval_groups: str = "G4",
    eval_top_k: int = 5,
    eval_limit: Optional[int] = None,
    allow_ephemeral_index: bool = True,
    allow_rerank_fallback: bool = True,
    eval_report_md: Optional[str] = "benchmark/badcases_evaluation_report.md",
    eval_output_json: Optional[str] = None,
) -> Dict[str, Any]:
    """Queries score == -1 feedback records and exports RAGAS v2.0.0 or AgentEvalDataset JSON."""
    if export_format not in ("ragas", "agent-eval"):
        raise ValueError(f"Unsupported format: {export_format!r}; expected 'ragas' or 'agent-eval'")
    if export_format == "agent-eval" and (merge_golden or run_eval):
        raise ValueError(
            "--format agent-eval cannot be combined with --merge-golden or --run-eval"
        )

    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    resolved_kb_dir = Path(kb_dir) if kb_dir is not None else None
    kb_files_map = _build_kb_files_map(resolved_kb_dir)

    created_engine = None
    active_factory = session_factory
    if active_factory is None:
        if database_url:
            created_engine = create_engine(database_url)
            active_factory = sessionmaker(autocommit=False, autoflush=False, bind=created_engine)
        else:
            active_factory = SessionLocal

    try:
        with active_factory() as db:
            records = list(
                db.execute(
                    select(FeedbackRecord)
                    .where(FeedbackRecord.score == -1)
                    .order_by(FeedbackRecord.id.asc())
                )
                .scalars()
                .all()
            )
            if export_format == "agent-eval":
                raw_rows: List[Dict[str, Any]] = []
                for rec in records:
                    resolved_snap = _resolve_db_context_for_record(
                        db, rec, rec.context_snapshot or {}
                    )
                    raw_rows.append(
                        {
                            "id": rec.id,
                            "session_id": rec.session_id,
                            "thread_id": rec.thread_id,
                            "message_id": rec.message_id,
                            "user_correction": rec.user_correction,
                            "context_snapshot": resolved_snap,
                        }
                    )
                converted_agent: List[Dict[str, Any]] = []
            else:
                raw_rows = []
                converted_agent = []
                converted: List[Dict[str, Any]] = []
                seen_dedup: set[Tuple[str, str]] = set()
                for rec in records:
                    resolved_snap = _resolve_db_context_for_record(
                        db, rec, rec.context_snapshot or {}
                    )
                    sample = convert_feedback_record_to_sample(
                        rec,
                        snapshot_override=resolved_snap,
                        kb_files_map=kb_files_map,
                    )
                    dedup_key = (
                        sample["question"].strip().lower(),
                        sample["ground_truth"].strip().lower(),
                    )
                    if dedup_key in seen_dedup:
                        continue
                    seen_dedup.add(dedup_key)
                    converted.append(sample)
    finally:
        if created_engine is not None:
            created_engine.dispose()

    if export_format == "agent-eval":
        agent_payload = convert_badcases_to_agent_eval(
            raw_rows,
            default_split=default_split,
            today=today,
        )
        converted_agent = list(agent_payload["samples"])
        if converted_agent:
            validate_agent_eval_dataset(agent_payload, enforce_minimums=False)
        out_file.write_text(
            canonical_json_dumps(agent_payload),
            encoding="utf-8",
            newline="\n",
        )
        logger.info(
            "Exported %d redacted agent-eval badcase sample(s) to %s",
            len(converted_agent),
            out_file,
        )
        return {
            "format": "agent-eval",
            "exported_count": len(converted_agent),
            "output_path": str(out_file),
            "merge_requested": False,
            "merged": False,
            "merge_added_count": 0,
            "merge_blocked": False,
            "merge_error": None,
            "eval_report": None,
        }

    payload: Dict[str, Any] = {
        "dataset_version": "2.0.0",
        "source": "feedback_records(score=-1)",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "samples": converted,
    }
    if converted:
        validate_dataset_payload(payload, enforce_golden_bounds=False, kb_dir=None)

    out_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    logger.info("Exported %d redacted badcase sample(s) to %s", len(converted), out_file)

    result: Dict[str, Any] = {
        "exported_count": len(converted),
        "output_path": str(out_file),
        "merge_requested": bool(merge_golden),
        "merged": False,
        "merge_added_count": 0,
        "merge_blocked": False,
        "merge_error": None,
        "eval_report": None,
    }

    if merge_golden:
        g_path = Path(golden_path)
        if not g_path.exists():
            result["merge_blocked"] = True
            result["merge_error"] = f"Golden dataset not found: {g_path}"
        else:
            golden_data = json.loads(g_path.read_text(encoding="utf-8"))
            existing_samples = list(golden_data.get("samples") or [])
            existing_ids = {str(s.get("id") or "") for s in existing_samples}
            existing_pairs = {
                (
                    str(s.get("question") or "").strip().lower(),
                    str(s.get("ground_truth") or "").strip().lower(),
                )
                for s in existing_samples
            }
            additions: List[Dict[str, Any]] = []
            for item in converted:
                pair = (item["question"].strip().lower(), item["ground_truth"].strip().lower())
                if item["id"] in existing_ids or pair in existing_pairs:
                    continue
                additions.append(item)
                existing_ids.add(item["id"])
                existing_pairs.add(pair)

            candidate_payload = {
                **golden_data,
                "samples": [*existing_samples, *additions],
            }
            try:
                validate_dataset_payload(
                    candidate_payload,
                    enforce_golden_bounds=True,
                    kb_dir=resolved_kb_dir,
                )
                g_path.write_text(
                    json.dumps(candidate_payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                result["merged"] = True
                result["merge_added_count"] = len(additions)
                logger.info("Merged %d badcase sample(s) into golden dataset %s", len(additions), g_path)
            except ValueError as guard_err:
                result["merge_blocked"] = True
                result["merge_error"] = str(guard_err)
                logger.warning("Golden dataset merge blocked by invariant guard: %s", guard_err)

    if run_eval and converted:
        evaluator = RAGASEvaluator(
            mode=eval_mode,
            groups=eval_groups,
            top_k=eval_top_k,
            limit=eval_limit,
            strict_gate=False,
            allow_ephemeral_index=allow_ephemeral_index,
            allow_rerank_fallback=allow_rerank_fallback,
            kb_dir=resolved_kb_dir,
        )
        eval_report = evaluator.run(
            dataset_path=str(out_file),
            report_md_path=eval_report_md,
            enforce_golden_bounds=False,
        )
        result["eval_report"] = eval_report
        if eval_output_json:
            eval_out = Path(eval_output_json)
            eval_out.parent.mkdir(parents=True, exist_ok=True)
            eval_out.write_text(
                json.dumps(eval_report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

    return result


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export thumbs-down feedback records into eval_ragas v2.0.0 badcase dataset and optionally run regression."
    )
    parser.add_argument("--output", type=str, default=str(DEFAULT_OUTPUT_PATH), help="Output JSON path for badcases")
    parser.add_argument("--database-url", type=str, default=None, help="Optional SQLAlchemy database URL override")
    parser.add_argument(
        "--format",
        type=str,
        default="ragas",
        choices=["ragas", "agent-eval"],
        help="Export schema format (default: ragas).",
    )
    parser.add_argument(
        "--default-split",
        type=str,
        default="dev",
        choices=["dev", "test"],
        help="Target split when --format agent-eval (default: dev).",
    )
    parser.add_argument("--merge-golden", action="store_true", help="Safely merge exported badcases into golden dataset")
    parser.add_argument("--golden-path", type=str, default=str(DEFAULT_GOLDEN_PATH), help="Golden dataset JSON path")
    parser.add_argument("--run-eval", action="store_true", help="Run benchmark/eval_ragas.py on exported badcases")
    parser.add_argument("--mode", type=str, default="local_fallback", choices=["auto", "live", "local_fallback", "offline"])
    parser.add_argument("--groups", type=str, default="G4", help="Ablation groups passed to RAGASEvaluator")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--allow-ephemeral-index", action="store_true")
    parser.add_argument("--allow-rerank-fallback", action="store_true")
    parser.add_argument("--eval-report-md", type=str, default="benchmark/badcases_evaluation_report.md")
    parser.add_argument("--eval-output", type=str, default=None)
    return parser


def main() -> None:
    parser = build_arg_parser()
    args = parser.parse_args()
    if args.format == "agent-eval" and (args.merge_golden or args.run_eval):
        print(
            "Error: --format agent-eval cannot be combined with --merge-golden or --run-eval",
            file=sys.stderr,
        )
        sys.exit(2)
    summary = export_badcases(
        output_path=args.output,
        database_url=args.database_url,
        export_format=args.format,
        default_split=args.default_split,
        merge_golden=args.merge_golden,
        golden_path=args.golden_path,
        run_eval=args.run_eval,
        eval_mode=args.mode,
        eval_groups=args.groups,
        eval_top_k=args.top_k,
        eval_limit=args.limit,
        allow_ephemeral_index=args.allow_ephemeral_index,
        allow_rerank_fallback=args.allow_rerank_fallback,
        eval_report_md=args.eval_report_md,
        eval_output_json=args.eval_output,
    )
    if summary.get("merge_blocked"):
        logger.error("Merge blocked: %s", summary.get("merge_error"))
        sys.exit(2)


if __name__ == "__main__":
    main()
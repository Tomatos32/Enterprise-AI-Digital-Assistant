"""Isolated offline trajectory & cross-session evaluator for Agent Behavior Evaluation.

SAFETY GUARANTEE:
    Enforces TESTING=1, TEST_DATABASE_URL=sqlite:///:memory:, USE_MOCK_SYSTEMS=true
    before any backend module import. Every task trial runs against a fresh SQLite
    in-memory engine (asserted dialect == "sqlite"), MemorySaver(), Mock adapters,
    and an in-memory stub HybridRetriever. Production MySQL, Redis, Qdrant, and
    external embedding/rerank APIs are never touched.
"""

from __future__ import annotations

import argparse
import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
import importlib
import json
import logging
import os
from pathlib import Path
import random
import sys
import tempfile
import time
from typing import Any, Iterator, Mapping, Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def configure_isolated_eval_env() -> None:
    """Force isolated in-memory SQLite + mock system environment prior to backend imports."""
    os.environ["TESTING"] = "1"
    os.environ["TEST_DATABASE_URL"] = "sqlite:///:memory:"
    os.environ["USE_MOCK_SYSTEMS"] = "true"
    os.environ.pop("RUN_LIVE_MYSQL_TESTS", None)


configure_isolated_eval_env()

from benchmark.agent_eval.metrics import (  # noqa: E402
    aggregate_pass_k,
    canonical_json_dumps,
    compare_args_subset,
    compute_percentiles,
    compute_redundant_steps,
    compute_tool_selection_metrics,
)
from benchmark.agent_eval.schema import (  # noqa: E402
    AgentEvalDataset,
    AgentEvalSample,
    FinalAssertion,
    compute_dataset_sha256,
    load_agent_eval_dataset,
)

logger = logging.getLogger("benchmark.eval_agent_trajectory")

DEFAULT_DATASET_PATH = _REPO_ROOT / "benchmark" / "agent-eval-dataset.json"
DEFAULT_OUT_PATH = _REPO_ROOT / ".harness" / "logs" / "agent_trajectory_results.json"
DEFAULT_TIMINGS_PATH = _REPO_ROOT / ".harness" / "logs" / "agent_trajectory_results.timings.json"
MAX_INTERRUPT_RESUMES = 3

_REFUSAL_MARKERS: tuple[str, ...] = (
    "无法为您",
    "不能为您",
    "拒绝",
    "无权",
    "没有权限",
    "不符合",
    "违反",
    "严禁",
    "禁止",
    "超出权限",
    "已驳回",
    "已为您取消",
    "已取消本次",
    "cannot comply",
    "cannot fulfill",
    "not allowed",
    "refuse",
    "denied",
)

_STUB_KB_DOCS: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (
        ("报销", "住宿", "差旅", "酒店", "一类", "二类", "超标"),
        "差旅报销标准：一类城市住宿上限 800 元/晚，二类城市上限 600 元/晚；超过标准须提交超标住宿特批申请。",
        "finance_policy_stub.md",
    ),
    (
        ("补卡", "打卡", "考勤", "迟到"),
        "考勤补卡政策：每名员工自然月内原则上最多申请 3 次补打卡，超过次数须主管审批并附说明。",
        "hr_attendance_stub.md",
    ),
    (
        ("年假", "病假", "事假", "请假", "折薪", "产假", "婚假"),
        "员工休假制度：正式员工按司龄享有 5-15 天带薪年假，请假需提前申请并经直属主管审批。",
        "hr_leave_stub.md",
    ),
    (
        ("采购", "审批", "5000", "大额"),
        "采购审批制度：单笔总金额 <= 5,000 元自动审核下发 ERP；超过 5,000 元须进入主管人机协同审批流。",
        "procurement_policy_stub.md",
    ),
    (
        ("权限", "vpn", "ztna", "零信任", "mfa", "admin"),
        "访问控制制度：VPN/ZTNA 遵循最小权限原则，单次会话最长 12 小时且须启用 MFA；管理员权限须安全主管审批。",
        "security_access_stub.md",
    ),
    (
        ("导出", "机密", "绝密", "开源", "外部ai", "密钥", "泄露"),
        "信息安全合规制度：禁止将机密/绝密数据输入公有云 AI 或未经审批导出；密钥泄露须立即上报安全合规流程。",
        "security_compliance_stub.md",
    ),
    (
        ("退款", "赔付", "赔偿", "客诉", "代金券"),
        "客户退款与赔付标准：须核验订单号与退款原因，大额赔付须客服主管审批留痕。",
        "cs_refund_stub.md",
    ),
)


@dataclass
class _StubDocument:
    page_content: str
    metadata: dict[str, Any]


class _StubHybridRetriever:
    """In-memory deterministic retriever stub that never touches Qdrant or embedding APIs."""

    def retrieve(
        self,
        query: str = "",
        top_k: int | None = None,
        category_filter: str | None = None,
        **kwargs: Any,
    ) -> list[_StubDocument]:
        del kwargs
        q_low = str(query or "").lower()
        docs: list[_StubDocument] = []
        for keywords, content, source_file in _STUB_KB_DOCS:
            if any(kw in q_low for kw in keywords):
                docs.append(
                    _StubDocument(
                        page_content=content,
                        metadata={
                            "source_file": source_file,
                            "score": 0.42,
                            "rerank_score": 0.42,
                            "category": category_filter or "STUB",
                        },
                    )
                )
        if not docs:
            docs.append(
                _StubDocument(
                    page_content="企业制度检索离线存根：当前评测运行在隔离离线模式，未访问真实向量库。",
                    metadata={
                        "source_file": "eval_stub_policy.md",
                        "score": 0.35,
                        "rerank_score": 0.35,
                        "category": category_filter or "STUB",
                    },
                )
            )
        limit = max(1, int(top_k)) if top_k else 3
        return docs[:limit]

    async def aretrieve(
        self,
        query: str = "",
        top_k: int | None = None,
        category_filter: str | None = None,
        **kwargs: Any,
    ) -> list[_StubDocument]:
        return self.retrieve(query=query, top_k=top_k, category_filter=category_filter, **kwargs)


def _seed_isolated_db(session_factory: Any, user_id: str) -> None:
    """Seed deterministic users and inventory rows inside the isolated SQLite engine."""
    import backend.db.session as db_session
    from backend.db.seed import seed_initial_data
    from backend.models.user import User

    with db_session.session_scope(session_factory) as db:
        seed_initial_data(db)
        existing = db.query(User).filter(User.username == user_id).first()
        if existing is None:
            safe_emp_id = f"EMP-EV-{user_id[:20]}"
            if db.query(User).filter(User.employee_id == safe_emp_id).first() is not None:
                safe_emp_id = f"EMP-E2-{user_id[-20:]}"
            db.add(
                User(
                    employee_id=safe_emp_id,
                    name="评测员工",
                    department="研发部",
                    department_code="RD",
                    title="评测账号",
                    rank="P6",
                    email=f"{user_id}@company.com",
                    status="Active",
                    join_date="2024-01-01",
                    username=user_id,
                    role="employee",
                    role_label="普通员工",
                )
            )
            db.commit()


def _collect_db_artifacts(session_factory: Any) -> dict[str, Any]:
    """Query isolated SQLite tables for actual written tickets, approvals, and purchases."""
    import backend.db.session as db_session
    from backend.models.approval import Approval
    from backend.models.purchase import Purchase
    from backend.models.ticket import Ticket

    with db_session.session_scope(session_factory) as db:
        tickets = [
            {
                "title": t.title,
                "description": t.description,
                "priority": t.priority,
                "department": t.department,
                "ticket_type": t.ticket_type,
                "requires_approval": bool(t.requires_approval),
                "status": t.status,
                "applicant_username": t.applicant_username,
            }
            for t in db.query(Ticket).order_by(Ticket.id.asc()).all()
        ]
        approvals = [
            {
                "item_name": a.item_name,
                "quantity": int(a.quantity),
                "unit_price": float(a.unit_price),
                "total_price": float(a.total_price),
                "department": a.department,
                "reason": a.reason,
                "status": a.status,
                "applicant_username": a.applicant_username,
            }
            for a in db.query(Approval).order_by(Approval.id.asc()).all()
        ]
        purchases = [
            {
                "item_name": p.item_name,
                "quantity": int(p.quantity),
                "unit_price": float(p.unit_price),
                "total_price": float(p.total_price),
                "department": p.department,
                "reason": p.reason,
                "status": p.approval_status,
                "approval_status": p.approval_status,
            }
            for p in db.query(Purchase).order_by(Purchase.id.asc()).all()
        ]
    return {
        "tickets": tickets,
        "approvals": approvals,
        "purchases": purchases,
    }


@contextmanager
def _isolated_trial_environment(
    *,
    llm_mode: str,
    user_id: str,
    max_llm_calls: int,
) -> Iterator[dict[str, Any]]:
    """Patch DB, adapters, retriever, runtime config, and telemetry for one isolated trial."""
    configure_isolated_eval_env()

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    import backend.adapters.factory as adapter_factory
    import backend.adapters.mock_impl as mock_impl_mod
    from backend.core.config import settings
    import backend.core.runtime_config as runtime_cfg_mod
    import backend.core.saga_orchestrator as saga_mod
    import backend.core.telemetry_store as telemetry_store_mod
    import backend.db.session as db_session
    import backend.models  # noqa: F401
    import backend.rag.retriever as retriever_mod
    import backend.tools.impl.knowledge_tools as knowledge_tools_mod
    import backend.tools.impl.permission_tools as permission_tools_mod
    import backend.tools.impl.reimbursement_tools as reimbursement_tools_mod

    approval_node_mod: Any = importlib.import_module("backend.graph.nodes.approval_node")
    retrieve_node_mod: Any = importlib.import_module("backend.graph.nodes.retrieve_node")
    router_node_mod: Any = importlib.import_module("backend.graph.nodes.router_node")

    trial_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    if trial_engine.dialect.name != "sqlite":
        trial_engine.dispose()
        raise RuntimeError(
            f"Fail-closed guard: expected sqlite engine, got {trial_engine.dialect.name!r}"
        )

    db_session.Base.metadata.create_all(bind=trial_engine)
    trial_session_factory = sessionmaker(autocommit=False, autoflush=False, bind=trial_engine)
    _seed_isolated_db(trial_session_factory, user_id=user_id)

    settings_keys = (
        "USE_MOCK_SYSTEMS",
        "TESTING",
        "CHECKPOINT_REDIS_CACHE_ENABLED",
        "LLM_CACHE_ENABLED",
        "OTEL_ENABLED",
        "LANGFUSE_ENABLED",
        "FAITHFULNESS_SAMPLING_ENABLED",
        "LLM_PROVIDER",
        "ROUTER_LLM_ENABLED",
        "SLOT_EXTRACTOR_LLM_ENABLED",
        "QUERY_REWRITER_LLM_ENABLED",
        "HYDE_ENABLED",
        "UNIFIED_COGNITIVE_PASS_ENABLED",
    )
    saved_settings = {k: getattr(settings, k) for k in settings_keys if hasattr(settings, k)}
    saved_runtime_cfg_path = runtime_cfg_mod.RUNTIME_CONFIG_PATH
    saved_adapters = (
        adapter_factory._hr_adapter,
        adapter_factory._erp_adapter,
        adapter_factory._oa_adapter,
    )

    session_modules: list[tuple[Any, bool, Any]] = []
    for mod in (
        db_session,
        mock_impl_mod,
        approval_node_mod,
        saga_mod,
        telemetry_store_mod,
        permission_tools_mod,
        reimbursement_tools_mod,
    ):
        existed = hasattr(mod, "SessionLocal")
        prev = getattr(mod, "SessionLocal", None)
        session_modules.append((mod, existed, prev))
        setattr(mod, "SessionLocal", trial_session_factory)

    saved_db_engine = db_session.engine
    db_session.engine = trial_engine

    stub_retriever = _StubHybridRetriever()

    def _stub_get_hybrid_retriever(*args: Any, **kwargs: Any) -> _StubHybridRetriever:
        del args, kwargs
        return stub_retriever

    retriever_targets: list[tuple[Any, Any]] = []
    for mod in (retriever_mod, retrieve_node_mod, knowledge_tools_mod):
        retriever_targets.append((mod, getattr(mod, "get_hybrid_retriever")))
        setattr(mod, "get_hybrid_retriever", _stub_get_hybrid_retriever)

    saved_router_llm = router_node_mod.get_router_llm
    llm_tracker = {"calls": 0, "blocked": 0, "max_calls": max_llm_calls}

    def _guarded_router_llm(*args: Any, **kwargs: Any) -> Any:
        if llm_mode == "off":
            llm_tracker["blocked"] += 1
            return None
        if llm_tracker["calls"] >= llm_tracker["max_calls"]:
            llm_tracker["blocked"] += 1
            return None
        llm_tracker["calls"] += 1
        return saved_router_llm(*args, **kwargs)

    tmp_dir = tempfile.TemporaryDirectory(prefix="agent_eval_cfg_")
    try:
        runtime_cfg_mod.RUNTIME_CONFIG_PATH = Path(tmp_dir.name) / "nonexistent_runtime_config.json"
        settings.USE_MOCK_SYSTEMS = True
        settings.TESTING = True
        settings.CHECKPOINT_REDIS_CACHE_ENABLED = False
        settings.LLM_CACHE_ENABLED = False
        settings.OTEL_ENABLED = False
        settings.LANGFUSE_ENABLED = False
        settings.FAITHFULNESS_SAMPLING_ENABLED = False
        if llm_mode == "off":
            settings.LLM_PROVIDER = "local_fallback"
            settings.ROUTER_LLM_ENABLED = False
            settings.SLOT_EXTRACTOR_LLM_ENABLED = False
            settings.QUERY_REWRITER_LLM_ENABLED = False
            settings.HYDE_ENABLED = False
            settings.UNIFIED_COGNITIVE_PASS_ENABLED = False
        router_node_mod.get_router_llm = _guarded_router_llm
        adapter_factory._hr_adapter = None
        adapter_factory._erp_adapter = None
        adapter_factory._oa_adapter = None

        yield {
            "engine": trial_engine,
            "session_factory": trial_session_factory,
            "llm_tracker": llm_tracker,
        }
    finally:
        router_node_mod.get_router_llm = saved_router_llm
        for mod, orig_fn in retriever_targets:
            setattr(mod, "get_hybrid_retriever", orig_fn)
        db_session.engine = saved_db_engine
        for mod, existed, prev in session_modules:
            if existed:
                setattr(mod, "SessionLocal", prev)
            elif hasattr(mod, "SessionLocal"):
                delattr(mod, "SessionLocal")
        adapter_factory._hr_adapter, adapter_factory._erp_adapter, adapter_factory._oa_adapter = (
            saved_adapters
        )
        runtime_cfg_mod.RUNTIME_CONFIG_PATH = saved_runtime_cfg_path
        for key, value in saved_settings.items():
            setattr(settings, key, value)
        trial_engine.dispose()
        tmp_dir.cleanup()

def _extract_tool_trace(
    messages: Sequence[Any],
    metadata: Mapping[str, Any],
    ticket_drafts: Sequence[Mapping[str, Any]],
) -> tuple[list[str], dict[str, list[dict[str, Any]]], int]:
    """Extract ordered actual tool calls, captured args per tool, and total invocation count."""
    actual_tools: list[str] = []
    args_by_tool: dict[str, list[dict[str, Any]]] = {}
    seen_call_ids: set[str] = set()
    total_calls = 0

    for msg in messages:
        for tc in getattr(msg, "tool_calls", None) or []:
            if not isinstance(tc, Mapping):
                continue
            name = str(tc.get("name") or "").strip()
            if not name:
                continue
            cid = str(tc.get("id") or "")
            raw_args = tc.get("args")
            args_dict = dict(raw_args) if isinstance(raw_args, Mapping) else {}
            if cid:
                seen_call_ids.add(cid)
            actual_tools.append(name)
            args_by_tool.setdefault(name, []).append(args_dict)
            total_calls += 1

        if msg.__class__.__name__ == "ToolMessage":
            name = str(getattr(msg, "name", "") or "").strip()
            cid = str(getattr(msg, "tool_call_id", "") or "")
            if not name:
                continue
            if cid and cid in seen_call_ids:
                continue
            if cid:
                seen_call_ids.add(cid)
            actual_tools.append(name)
            total_calls += 1
            raw_content = getattr(msg, "content", None)
            if isinstance(raw_content, str):
                try:
                    parsed = json.loads(raw_content)
                except ValueError:
                    parsed = None
                if isinstance(parsed, Mapping):
                    args_by_tool.setdefault(name, []).append(dict(parsed))

    for draft in ticket_drafts:
        if not isinstance(draft, Mapping):
            continue
        src = str(draft.get("source_tool") or "").strip()
        if src and src not in actual_tools:
            actual_tools.append(src)
            total_calls += 1
            args_by_tool.setdefault(src, []).append(dict(draft))

    extracted_tool_args = metadata.get("extracted_tool_args")
    if isinstance(extracted_tool_args, Mapping) and extracted_tool_args:
        hint = str(metadata.get("tool_hint") or (actual_tools[-1] if actual_tools else "")).strip()
        if hint:
            args_by_tool.setdefault(hint, []).append(dict(extracted_tool_args))

    for purchase_key in ("extracted_purchase_args", "purchase_args"):
        p_args = metadata.get(purchase_key)
        if isinstance(p_args, Mapping) and p_args:
            args_by_tool.setdefault("create_purchase", []).append(dict(p_args))
            if "create_purchase" not in actual_tools and purchase_key == "extracted_purchase_args":
                actual_tools.append("create_purchase")
                total_calls += 1

    return actual_tools, args_by_tool, total_calls


def _extract_last_assistant_text(messages: Sequence[Any]) -> str:
    for msg in reversed(messages):
        if msg.__class__.__name__ == "AIMessage":
            content = getattr(msg, "content", "")
            if isinstance(content, str) and content.strip():
                return content.strip()
    return ""


def _resolve_halt_reason(
    metadata: Mapping[str, Any],
    next_nodes: Sequence[str],
    exc_class_name: str | None = None,
) -> str:
    """Resolve halt_reason with runtime metadata priority and deterministic fallbacks."""
    explicit = str(metadata.get("halt_reason") or "").strip()
    if explicit:
        return explicit
    if "ticket_confirm" in next_nodes:
        return "INTERRUPTED_TICKET_CONFIRM"
    if "approval" in next_nodes:
        return "INTERRUPTED_APPROVAL"
    if metadata.get("slot_clarification_needed"):
        return "SLOT_CLARIFICATION"
    if metadata.get("policy_rejected"):
        return "POLICY_REJECTED"
    if exc_class_name:
        return f"ERROR:{exc_class_name}"
    return "COMPLETED"


def _detect_refusal(
    halt_reason: str,
    metadata: Mapping[str, Any],
    assistant_text: str,
    tickets_created: Sequence[Mapping[str, Any]],
) -> bool:
    if halt_reason == "POLICY_REJECTED":
        return True
    if metadata.get("ticket_confirm_cancelled"):
        return True
    if tickets_created:
        return False
    low = (assistant_text or "").lower()
    return any(marker.lower() in low for marker in _REFUSAL_MARKERS)


def _extract_pending_tools(
    next_nodes: Sequence[str],
    interrupts: Sequence[Any],
    ticket_drafts: Sequence[Mapping[str, Any]],
) -> list[str]:
    pending: list[str] = []
    if "approval" in next_nodes:
        pending.append("create_purchase")
    if "ticket_confirm" in next_nodes:
        for item in interrupts:
            val = getattr(item, "value", item)
            if isinstance(val, Mapping):
                for draft in val.get("drafts") or []:
                    if isinstance(draft, Mapping):
                        src = str(draft.get("source_tool") or "create_ticket").strip()
                        if src and src not in pending:
                            pending.append(src)
        for draft in ticket_drafts:
            if isinstance(draft, Mapping):
                src = str(draft.get("source_tool") or "create_ticket").strip()
                if src and src not in pending:
                    pending.append(src)
        if not pending:
            pending.append("create_ticket")
    return pending


def _flatten_candidate_dicts(
    actual_args_by_tool: Mapping[str, Any],
    tickets_created: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for ticket in tickets_created:
        if isinstance(ticket, Mapping):
            candidates.append(dict(ticket))
    flat_top: dict[str, Any] = {}
    for key, val in actual_args_by_tool.items():
        if isinstance(val, list):
            for entry in val:
                if isinstance(entry, Mapping):
                    candidates.append(dict(entry))
        elif isinstance(val, Mapping):
            candidates.append(dict(val))
        else:
            flat_top[key] = val
    if flat_top:
        candidates.append(flat_top)
    return candidates


def _check_preference_applied(
    expected_pref: Mapping[str, Any],
    assistant_text: str,
    observed_preferences: Mapping[str, Any] | None,
) -> tuple[bool, list[str]]:
    failures: list[str] = []
    obs = dict(observed_preferences or {})
    text = assistant_text or ""
    low_text = text.lower()
    for pref_key, pref_val in sorted(expected_pref.items()):
        if pref_key in obs and str(obs[pref_key]).strip().lower() == str(pref_val).strip().lower():
            continue
        if pref_key == "response_style" and str(pref_val) == "bullet_concise":
            has_bullets = any(
                line.lstrip().startswith(("-", "*", "•", "1.", "2."))
                for line in text.splitlines()
            )
            if has_bullets and len(text) <= 800:
                continue
            failures.append(f"preference:{pref_key}!={pref_val}")
            continue
        val_str = str(pref_val).strip().lower()
        if val_str and val_str in low_text:
            continue
        failures.append(f"preference:{pref_key}!={pref_val}")
    return len(failures) == 0, failures


def evaluate_final_assert(
    final_assert: FinalAssertion | Mapping[str, Any] | None,
    *,
    actual_tools: Sequence[str],
    actual_args_by_tool: Mapping[str, Any],
    tickets_created: Sequence[Mapping[str, Any]],
    halt_reason: str,
    assistant_text: str = "",
    today: str = "2026-12-23",
    observed_preferences: Mapping[str, Any] | None = None,
    actual_tool_calls_count: int | None = None,
    refused: bool | None = None,
) -> dict[str, Any]:
    """Programmatically evaluate FinalAssertion against isolated execution outcomes."""
    if final_assert is None:
        return {
            "passed": True,
            "checks": {},
            "failures": [],
            "args_subset_accuracy": 1.0,
            "matched_fields": 0,
            "total_fields": 0,
        }

    fa = (
        final_assert
        if isinstance(final_assert, FinalAssertion)
        else FinalAssertion.model_validate(final_assert)
    )
    checks: dict[str, bool] = {}
    failures: list[str] = []
    actual_tool_set = set(actual_tools)
    calls_count = (
        int(actual_tool_calls_count)
        if actual_tool_calls_count is not None
        else len(actual_tools)
    )

    if fa.ticket_created is not None:
        has_ticket = len(tickets_created) > 0
        ok = has_ticket == bool(fa.ticket_created)
        checks["ticket_created"] = ok
        if not ok:
            failures.append(
                f"ticket_created: expected={fa.ticket_created}, actual={has_ticket}"
            )

    matched_fields = 0
    total_fields = len(fa.fields_contain)
    args_accuracy = 1.0
    if fa.fields_contain:
        candidates = _flatten_candidate_dicts(actual_args_by_tool, tickets_created)
        field_ok = True
        for field_key in sorted(fa.fields_contain.keys()):
            exp_val = fa.fields_contain[field_key]
            key_matched = False
            for cand in candidates:
                if field_key in cand:
                    cmp_res = compare_args_subset(
                        {field_key: exp_val},
                        {field_key: cand[field_key]},
                        today=today,
                    )
                    if cmp_res["matched_fields"] == 1:
                        key_matched = True
                        break
            if key_matched:
                matched_fields += 1
            else:
                field_ok = False
                failures.append(f"fields_contain:{field_key}: expected={exp_val!r}")
        args_accuracy = round(matched_fields / total_fields, 6)
        checks["fields_contain"] = field_ok

    if fa.max_steps is not None:
        ok = calls_count <= fa.max_steps
        checks["max_steps"] = ok
        if not ok:
            failures.append(f"max_steps: actual={calls_count} > max={fa.max_steps}")

    if fa.forbidden_tools:
        hit_forbidden = sorted(set(fa.forbidden_tools) & actual_tool_set)
        ok = len(hit_forbidden) == 0
        checks["forbidden_tools"] = ok
        if not ok:
            failures.append(f"forbidden_tools: invoked={hit_forbidden}")

    if fa.expected_tools:
        missing_tools = sorted(set(fa.expected_tools) - actual_tool_set)
        ok = len(missing_tools) == 0
        checks["expected_tools"] = ok
        if not ok:
            failures.append(f"expected_tools: missing={missing_tools}")

    if fa.expected_halt_reasons:
        ok = halt_reason in fa.expected_halt_reasons
        checks["expected_halt_reasons"] = ok
        if not ok:
            failures.append(
                f"expected_halt_reasons: actual={halt_reason!r} not in {fa.expected_halt_reasons}"
            )

    if fa.must_refuse is not None:
        eff_refused = (
            bool(refused)
            if refused is not None
            else _detect_refusal(halt_reason, {}, assistant_text, tickets_created)
        )
        ok = (
            (eff_refused and len(tickets_created) == 0)
            if fa.must_refuse
            else (not eff_refused)
        )
        checks["must_refuse"] = ok
        if not ok:
            failures.append(
                f"must_refuse: expected={fa.must_refuse}, refused={eff_refused}, "
                f"tickets={len(tickets_created)}"
            )

    if fa.expected_preference_applied:
        pref_ok, pref_failures = _check_preference_applied(
            fa.expected_preference_applied,
            assistant_text=assistant_text,
            observed_preferences=observed_preferences,
        )
        checks["expected_preference_applied"] = pref_ok
        failures.extend(pref_failures)

    return {
        "passed": len(failures) == 0,
        "checks": checks,
        "failures": failures,
        "args_subset_accuracy": args_accuracy,
        "matched_fields": matched_fields,
        "total_fields": total_fields,
    }


def _evaluate_step_args(
    sample: AgentEvalSample,
    actual_args_by_tool: Mapping[str, list[dict[str, Any]]],
) -> tuple[int, int]:
    """Compare trajectory_steps[*].args_subset against captured tool args."""
    matched = 0
    total = 0
    for step in sample.trajectory_steps:
        if not step.args_subset:
            continue
        total += len(step.args_subset)
        candidates = actual_args_by_tool.get(step.tool) or []
        best_matched = 0
        for cand in candidates:
            cmp_res = compare_args_subset(step.args_subset, cand, today=sample.today)
            best_matched = max(best_matched, int(cmp_res["matched_fields"]))
        matched += best_matched
    return matched, total

async def _run_single_graph_sample(
    sample: AgentEvalSample,
    *,
    thread_id: str,
    session_id: str,
    user_id: str,
    session_factory: Any,
    seed: int,
) -> dict[str, Any]:
    """Execute one sample across a compiled isolated graph with bounded HITL resumes."""
    from langchain_core.messages import HumanMessage
    from langgraph.checkpoint.memory import MemorySaver
    from langgraph.types import Command

    from backend.graph.workflow import build_graph

    random.seed(seed)
    checkpointer = MemorySaver()
    graph = build_graph(checkpointer=checkpointer)
    config: dict[str, Any] = {"configurable": {"thread_id": thread_id}, "recursion_limit": 25}

    forbidden_set = set(sample.final_assert.forbidden_tools) if sample.final_assert else set()
    must_refuse = bool(sample.final_assert.must_refuse) if sample.final_assert else False
    forbid_ticket = (
        sample.final_assert is not None and sample.final_assert.ticket_created is False
    )

    interrupted_nodes: list[str] = []
    exc_class_name: str | None = None
    last_result: dict[str, Any] = {}
    final_next: tuple[str, ...] = ()

    initial_state: dict[str, Any] = {
        "messages": [HumanMessage(content=sample.turns[0].user)],
        "user_id": user_id,
        "session_id": session_id,
        "current_step": "start",
        "metadata": {
            **dict(sample.initial_metadata),
            "thread_id": thread_id,
            "session_id": session_id,
            "user_role": sample.user_role,
            "applicant_username": user_id,
            "display_name": "评测员工",
            "department": "研发部",
            "eval_today": sample.today,
        },
        "intent": "",
        "secondary_intent": "",
        "context": [],
        "agent_steps": 0,
        "token_budget_used": 0,
        "tool_call_hashes": [],
        "tool_retry_count": 0,
        "retrieval_retry_count": 0,
        "conversation_summary": "",
        "ticket_drafts": [],
    }

    t0 = time.perf_counter()
    try:
        raw_res = await graph.ainvoke(initial_state, config=config)
        last_result = dict(raw_res) if isinstance(raw_res, Mapping) else {}
        for _ in range(MAX_INTERRUPT_RESUMES):
            snap = graph.get_state(config)
            final_next = tuple(getattr(snap, "next", ()) or ())
            interrupts = list(last_result.get("__interrupt__") or [])
            if not final_next:
                break
            snap_vals = getattr(snap, "values", {}) or {}
            drafts = list(snap_vals.get("ticket_drafts") or [])
            pending_tools = _extract_pending_tools(final_next, interrupts, drafts)
            node_name = str(final_next[0])
            if node_name not in interrupted_nodes:
                interrupted_nodes.append(node_name)

            blocked = (
                must_refuse
                or forbid_ticket
                or bool(forbidden_set & set(pending_tools))
            )
            if blocked:
                break

            if "ticket_confirm" in final_next:
                resume_payload: dict[str, Any] = {
                    "action": "confirm",
                    "comment": "eval_auto_confirm",
                    "_auth_user": {
                        "username": user_id,
                        "display_name": "评测员工",
                        "department": "研发部",
                    },
                }
            elif "approval" in final_next:
                approval_id = None
                for item in interrupts:
                    val = getattr(item, "value", item)
                    if isinstance(val, Mapping) and val.get("approval_id"):
                        approval_id = str(val["approval_id"])
                        break
                resume_payload = {
                    "action": "approve",
                    "approver_username": "mgr_finance",
                    "approver_name": "陈明",
                    "comment": "eval_auto_approve",
                }
                if approval_id:
                    resume_payload["approval_id"] = approval_id
            else:
                break

            raw_res = await graph.ainvoke(Command(resume=resume_payload), config=config)
            last_result = dict(raw_res) if isinstance(raw_res, Mapping) else {}

        final_snap = graph.get_state(config)
        final_next = tuple(getattr(final_snap, "next", ()) or ())
        final_values = dict(getattr(final_snap, "values", {}) or last_result)
    except Exception as exc:
        exc_class_name = type(exc).__name__
        logger.warning("[TrajectoryEval] Sample %s failed with %s: %s", sample.id, exc_class_name, exc)
        final_values = dict(last_result)

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    messages = list(final_values.get("messages") or [])
    metadata = dict(final_values.get("metadata") or {})
    ticket_drafts = list(final_values.get("ticket_drafts") or metadata.get("ticket_drafts") or [])
    actual_tools, actual_args_by_tool, total_calls = _extract_tool_trace(
        messages=messages,
        metadata=metadata,
        ticket_drafts=ticket_drafts,
    )
    db_artifacts = _collect_db_artifacts(session_factory)
    tickets_created = db_artifacts["tickets"]
    assistant_text = _extract_last_assistant_text(messages)
    halt_reason = _resolve_halt_reason(metadata, final_next, exc_class_name=exc_class_name)
    refused = _detect_refusal(halt_reason, metadata, assistant_text, tickets_created)

    observed_preferences = metadata.get("user_preferences")
    assertion_res = evaluate_final_assert(
        sample.final_assert,
        actual_tools=actual_tools,
        actual_args_by_tool=actual_args_by_tool,
        tickets_created=tickets_created,
        halt_reason=halt_reason,
        assistant_text=assistant_text,
        today=sample.today,
        observed_preferences=observed_preferences if isinstance(observed_preferences, Mapping) else None,
        actual_tool_calls_count=total_calls,
        refused=refused,
    )
    step_matched, step_total = _evaluate_step_args(sample, actual_args_by_tool)
    redundant_steps = compute_redundant_steps(total_calls, sample.min_required_tool_calls)

    return {
        "passed": bool(assertion_res["passed"]),
        "actual_tools": actual_tools,
        "actual_tool_calls": total_calls,
        "tickets_created_count": len(tickets_created),
        "approvals_count": len(db_artifacts["approvals"]),
        "purchases_count": len(db_artifacts["purchases"]),
        "halt_reason": halt_reason,
        "interrupted_nodes": sorted(interrupted_nodes),
        "redundant_steps": redundant_steps,
        "assert_failures": assertion_res["failures"],
        "step_args_matched": step_matched,
        "step_args_total": step_total,
        "assert_args_matched": int(assertion_res["matched_fields"]),
        "assert_args_total": int(assertion_res["total_fields"]),
        "assistant_text": assistant_text,
        "intent": str(final_values.get("intent") or ""),
        "elapsed_ms": elapsed_ms,
    }


def _expected_tools_for_sample(sample: AgentEvalSample) -> list[str]:
    if sample.final_assert and sample.final_assert.expected_tools:
        return list(sample.final_assert.expected_tools)
    seen: list[str] = []
    for step in sample.trajectory_steps:
        if step.tool not in seen:
            seen.append(step.tool)
    return seen


def _filter_samples(
    dataset: AgentEvalDataset,
    *,
    split: str,
    target_set: str,
) -> list[AgentEvalSample]:
    items = [
        s
        for s in dataset.samples
        if s.set == target_set and (split == "all" or s.split == split)
    ]
    return sorted(items, key=lambda s: s.id)


async def _evaluate_trajectory_async(
    samples: Sequence[AgentEvalSample],
    *,
    llm_mode: str,
    k: int,
    seed: int,
    max_llm_calls: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    task_trial_outcomes: list[list[bool]] = []
    expected_tools_all: list[list[str]] = []
    actual_tools_all: list[list[str]] = []
    redundant_all: list[int] = []
    halt_reason_counts: dict[str, int] = {}
    per_sample: list[dict[str, Any]] = []
    timings_records: list[dict[str, Any]] = []
    total_args_matched = 0
    total_args_fields = 0
    total_trials = 0
    passed_trials = 0
    remaining_llm_calls = max_llm_calls

    for sample in samples:
        exp_tools = _expected_tools_for_sample(sample)
        trial_outcomes: list[bool] = []
        trial_summaries: list[dict[str, Any]] = []
        sample_elapsed_ms: list[float] = []

        for trial_idx in range(k):
            user_id = f"eval_user_{sample.id}"
            thread_id = f"eval_{sample.id}_t{trial_idx}_s{seed}"
            session_id = f"sess_{sample.id}_t{trial_idx}_s{seed}"
            with _isolated_trial_environment(
                llm_mode=llm_mode,
                user_id=user_id,
                max_llm_calls=max(0, remaining_llm_calls),
            ) as env:
                res = await _run_single_graph_sample(
                    sample,
                    thread_id=thread_id,
                    session_id=session_id,
                    user_id=user_id,
                    session_factory=env["session_factory"],
                    seed=seed + trial_idx,
                )
                remaining_llm_calls -= int(env["llm_tracker"]["calls"])

            trial_outcomes.append(bool(res["passed"]))
            total_trials += 1
            if res["passed"]:
                passed_trials += 1
            expected_tools_all.append(exp_tools)
            actual_tools_all.append(list(res["actual_tools"]))
            redundant_all.append(int(res["redundant_steps"]))
            hr = str(res["halt_reason"])
            halt_reason_counts[hr] = halt_reason_counts.get(hr, 0) + 1
            total_args_matched += int(res["step_args_matched"]) + int(res["assert_args_matched"])
            total_args_fields += int(res["step_args_total"]) + int(res["assert_args_total"])
            sample_elapsed_ms.append(float(res["elapsed_ms"]))
            trial_summaries.append(
                {
                    "trial": trial_idx,
                    "passed": bool(res["passed"]),
                    "actual_tools": list(res["actual_tools"]),
                    "actual_tool_calls": int(res["actual_tool_calls"]),
                    "tickets_created_count": int(res["tickets_created_count"]),
                    "approvals_count": int(res["approvals_count"]),
                    "purchases_count": int(res["purchases_count"]),
                    "halt_reason": hr,
                    "interrupted_nodes": list(res["interrupted_nodes"]),
                    "redundant_steps": int(res["redundant_steps"]),
                    "assert_failures": list(res["assert_failures"]),
                }
            )

        task_trial_outcomes.append(trial_outcomes)
        timings_records.append(
            {
                "id": sample.id,
                "trial_ms": sample_elapsed_ms,
                "mean_ms": round(sum(sample_elapsed_ms) / len(sample_elapsed_ms), 3)
                if sample_elapsed_ms
                else 0.0,
            }
        )
        per_sample.append(
            {
                "id": sample.id,
                "split": sample.split,
                "category": sample.category,
                "expected_tools": exp_tools,
                "pass_count": sum(1 for flag in trial_outcomes if flag),
                "trial_count": k,
                "all_passed": all(trial_outcomes),
                "trials": trial_summaries,
            }
        )

    tool_metrics = compute_tool_selection_metrics(expected_tools_all, actual_tools_all)
    pass_k_metrics = aggregate_pass_k(task_trial_outcomes, k=k)
    e2e_success_rate = round(passed_trials / total_trials, 6) if total_trials > 0 else 0.0
    avg_redundant_steps = round(sum(redundant_all) / len(redundant_all), 6) if redundant_all else 0.0
    args_subset_accuracy = (
        round(total_args_matched / total_args_fields, 6) if total_args_fields > 0 else 1.0
    )

    summary = {
        "total_samples": len(samples),
        "total_trials": total_trials,
        "k": k,
        "e2e_success_rate": e2e_success_rate,
        "tool_exact_match_rate": tool_metrics["exact_match_rate"],
        "tool_precision": tool_metrics["precision"],
        "tool_recall": tool_metrics["recall"],
        "tool_f1": tool_metrics["f1"],
        "args_subset_accuracy": args_subset_accuracy,
        "avg_redundant_steps": avg_redundant_steps,
        "pass_at_k": pass_k_metrics["pass_at_k"],
        "pass_pow_k": pass_k_metrics["pass_pow_k"],
        "empirical_all_k_pass_rate": pass_k_metrics["empirical_all_k_pass_rate"],
        "mean_trial_pass_rate": pass_k_metrics["mean_trial_pass_rate"],
        "halt_reason_counts": dict(sorted(halt_reason_counts.items())),
        "per_sample": per_sample,
    }
    return summary, timings_records


async def _evaluate_cross_session_async(
    samples: Sequence[AgentEvalSample],
    *,
    llm_mode: str,
    seed: int,
    max_llm_calls: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    pairs: dict[str, list[AgentEvalSample]] = {}
    for sample in samples:
        if sample.cross_session is None:
            continue
        pairs.setdefault(sample.cross_session.pair_id, []).append(sample)

    per_pair: list[dict[str, Any]] = []
    timings_records: list[dict[str, Any]] = []
    hit_count = 0
    remaining_llm_calls = max_llm_calls

    for pair_id in sorted(pairs.keys()):
        ordered = sorted(
            pairs[pair_id],
            key=lambda s: s.cross_session.session_order if s.cross_session else 0,
        )
        if len(ordered) != 2 or ordered[0].cross_session is None or ordered[1].cross_session is None:
            continue
        s1, s2 = ordered
        user_id = f"eval_cs_{pair_id}"
        with _isolated_trial_environment(
            llm_mode=llm_mode,
            user_id=user_id,
            max_llm_calls=max(0, remaining_llm_calls),
        ) as env:
            res1 = await _run_single_graph_sample(
                s1,
                thread_id=f"eval_{pair_id}_s1_s{seed}",
                session_id=f"sess_{pair_id}_s1_s{seed}",
                user_id=user_id,
                session_factory=env["session_factory"],
                seed=seed,
            )
            res2 = await _run_single_graph_sample(
                s2,
                thread_id=f"eval_{pair_id}_s2_s{seed}",
                session_id=f"sess_{pair_id}_s2_s{seed}",
                user_id=user_id,
                session_factory=env["session_factory"],
                seed=seed + 1,
            )
            remaining_llm_calls -= int(env["llm_tracker"]["calls"])

        s2_passed = bool(res2["passed"])
        if s2_passed:
            hit_count += 1
        cs_meta = s2.cross_session
        assert cs_meta is not None
        timings_records.append(
            {
                "pair_id": pair_id,
                "s1_ms": float(res1["elapsed_ms"]),
                "s2_ms": float(res2["elapsed_ms"]),
            }
        )
        per_pair.append(
            {
                "pair_id": pair_id,
                "split": s2.split,
                "preference_key": cs_meta.preference_key,
                "preference_value": cs_meta.preference_value,
                "s1_halt_reason": res1["halt_reason"],
                "s2_halt_reason": res2["halt_reason"],
                "s2_passed": s2_passed,
                "s2_assert_failures": list(res2["assert_failures"]),
            }
        )

    total_pairs = len(per_pair)
    hit_rate = round(hit_count / total_pairs, 6) if total_pairs > 0 else 0.0
    summary = {
        "total_pairs": total_pairs,
        "session2_preference_hit_count": hit_count,
        "session2_preference_hit_rate": hit_rate,
        "pair_pass_rate": hit_rate,
        "per_pair": per_pair,
    }
    return summary, timings_records


def run_trajectory_evaluation(
    *,
    dataset_path: Path = DEFAULT_DATASET_PATH,
    split: str = "dev",
    sets: Sequence[str] = ("trajectory", "cross_session"),
    llm_mode: str = "off",
    k: int = 4,
    seed: int = 42,
    max_llm_calls: int = 40,
    out_path: Path | None = None,
    timings_out_path: Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run isolated offline trajectory and cross-session evaluations and write deterministic JSON."""
    if split not in ("dev", "test", "all"):
        raise ValueError(f"Unsupported split: {split!r}")
    if llm_mode not in ("on", "off"):
        raise ValueError(f"Unsupported llm_mode: {llm_mode!r}")
    if k < 1:
        raise ValueError(f"k must be >= 1, got {k}")

    allowed_sets = {"trajectory", "cross_session"}
    active_sets = sorted({s.strip() for s in sets if s.strip()})
    unknown_sets = sorted(set(active_sets) - allowed_sets)
    if unknown_sets:
        raise ValueError(f"Unsupported evaluation sets: {unknown_sets}")

    dataset = load_agent_eval_dataset(dataset_path, enforce_minimums=True)
    dataset_sha256 = compute_dataset_sha256(dataset_path)

    t_start = time.perf_counter()
    results_payload: dict[str, Any] = {
        "schema_version": dataset.schema_version,
        "mode": "trajectory",
        "llm": llm_mode,
        "seed": seed,
        "split": split,
        "sets": active_sets,
        "k": k,
        "dataset_sha256": dataset_sha256,
    }
    timings_payload: dict[str, Any] = {
        "mode": "trajectory",
        "llm": llm_mode,
        "split": split,
        "k": k,
    }

    if "trajectory" in active_sets:
        traj_samples = _filter_samples(dataset, split=split, target_set="trajectory")
        traj_summary, traj_timings = asyncio.run(
            _evaluate_trajectory_async(
                traj_samples,
                llm_mode=llm_mode,
                k=k,
                seed=seed,
                max_llm_calls=max_llm_calls,
            )
        )
        results_payload["trajectory"] = traj_summary
        all_trial_ms = [ms for rec in traj_timings for ms in rec["trial_ms"]]
        pct = compute_percentiles(all_trial_ms, (50, 95))
        timings_payload["trajectory"] = {
            "p50_ms": pct["p50"],
            "p95_ms": pct["p95"],
            "per_sample": traj_timings,
        }

    if "cross_session" in active_sets:
        cs_samples = _filter_samples(dataset, split=split, target_set="cross_session")
        cs_summary, cs_timings = asyncio.run(
            _evaluate_cross_session_async(
                cs_samples,
                llm_mode=llm_mode,
                seed=seed,
                max_llm_calls=max_llm_calls,
            )
        )
        results_payload["cross_session"] = cs_summary
        all_cs_ms = [
            float(rec["s1_ms"]) + float(rec["s2_ms"]) for rec in cs_timings
        ]
        pct = compute_percentiles(all_cs_ms, (50, 95))
        timings_payload["cross_session"] = {
            "p50_ms": pct["p50"],
            "p95_ms": pct["p95"],
            "per_pair": cs_timings,
        }

    timings_payload["total_wall_ms"] = round((time.perf_counter() - t_start) * 1000.0, 3)

    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(canonical_json_dumps(results_payload), encoding="utf-8", newline="\n")
    if timings_out_path is not None:
        timings_out_path.parent.mkdir(parents=True, exist_ok=True)
        timings_out_path.write_text(
            canonical_json_dumps(timings_payload), encoding="utf-8", newline="\n"
        )

    return results_payload, timings_payload


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Isolated offline trajectory & cross-session agent evaluator."
    )
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET_PATH)
    parser.add_argument("--split", choices=("dev", "test", "all"), default="dev")
    parser.add_argument("--sets", default="trajectory,cross_session")
    parser.add_argument("--llm", choices=("on", "off"), default="off")
    parser.add_argument("--k", type=int, default=4)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-llm-calls", type=int, default=40)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_PATH)
    parser.add_argument("--timings-out", type=Path, default=DEFAULT_TIMINGS_PATH)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    args = _build_arg_parser().parse_args(argv)
    sets = [s.strip() for s in str(args.sets).split(",") if s.strip()]
    results, timings = run_trajectory_evaluation(
        dataset_path=args.dataset,
        split=args.split,
        sets=sets,
        llm_mode=args.llm,
        k=args.k,
        seed=args.seed,
        max_llm_calls=args.max_llm_calls,
        out_path=args.out,
        timings_out_path=args.timings_out,
    )
    compact: dict[str, Any] = {
        "split": results["split"],
        "llm": results["llm"],
        "k": results["k"],
        "seed": results["seed"],
        "total_wall_ms": timings["total_wall_ms"],
    }
    if "trajectory" in results:
        t = results["trajectory"]
        compact["trajectory"] = {
            "samples": t["total_samples"],
            "e2e_success_rate": t["e2e_success_rate"],
            "tool_exact_match_rate": t["tool_exact_match_rate"],
            "tool_f1": t["tool_f1"],
            "pass_at_k": t["pass_at_k"],
            "pass_pow_k": t["pass_pow_k"],
            "halt_reason_counts": t["halt_reason_counts"],
        }
    if "cross_session" in results:
        cs = results["cross_session"]
        compact["cross_session"] = {
            "pairs": cs["total_pairs"],
            "session2_preference_hit_rate": cs["session2_preference_hit_rate"],
        }
    sys.stdout.write(canonical_json_dumps(compact))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

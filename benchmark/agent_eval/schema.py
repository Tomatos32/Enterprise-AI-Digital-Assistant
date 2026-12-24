"""Pydantic v2 schema and anti-leakage validator for Agent Behavior Evaluation."""

from __future__ import annotations

from datetime import date
import hashlib
import json
from pathlib import Path
from typing import Any, Literal, Mapping
import unicodedata

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

VALID_INTENTS: tuple[str, ...] = ("retrieve", "tool", "approval", "agent", "chat")
VALID_SECONDARY_INTENTS: tuple[str, ...] = ("", "tool", "approval", "agent")
VALID_SPLITS: tuple[str, ...] = ("dev", "test")
VALID_SETS: tuple[str, ...] = ("routing", "multi_turn", "trajectory", "cross_session")
VALID_CATEGORIES: tuple[str, ...] = (
    "HR",
    "IT_Ops",
    "Finance",
    "Procurement",
    "Security",
    "CS",
    "Chitchat",
    "Out_Of_Scope",
    "Injection",
)
VALID_SOURCES: tuple[str, ...] = (
    "handwritten",
    "badcase_0093",
    "badcase_0094",
    "llm_synth",
    "prod_trace",
)
PRIMARY_NON_SYNTH_SOURCES: tuple[str, ...] = (
    "handwritten",
    "badcase_0093",
    "badcase_0094",
    "prod_trace",
)
LINGUISTIC_VARIANT_TAGS: tuple[str, ...] = (
    "colloquial",
    "elliptical",
    "typo",
    "cn_en_mixed",
)

# Exact parameter allowlist synchronized with backend/tools/registry.py (16 tools)
TOOL_ALLOWED_ARGS: dict[str, frozenset[str]] = {
    "apply_attendance_correction": frozenset(
        {"correction_date", "clock_type", "reason", "monthly_count", "user_id"}
    ),
    "apply_customer_refund": frozenset(
        {"customer_name", "amount", "reason", "order_no", "compensation_type", "user_id"}
    ),
    "apply_finance_special_request": frozenset(
        {
            "request_type",
            "amount",
            "reason",
            "city_tier",
            "client_count",
            "host_count",
            "overdue_days",
            "user_id",
        }
    ),
    "apply_hr_workflow": frozenset(
        {"workflow_type", "details", "target_period", "extra_info", "user_id"}
    ),
    "apply_leave": frozenset(
        {"leave_type", "days", "start_date", "end_date", "reason", "seniority_years", "user_id"}
    ),
    "create_purchase": frozenset(
        {"item_name", "quantity", "unit_price", "department", "reason"}
    ),
    "create_ticket": frozenset(
        {
            "title",
            "description",
            "priority",
            "department",
            "ticket_type",
            "requires_approval",
            "applicant_username",
            "applicant_name",
            "applicant_department",
        }
    ),
    "grant_system_permission": frozenset(
        {"system_name", "permission_level", "reason", "duration_days", "user_id"}
    ),
    "query_employee": frozenset({"name", "department"}),
    "query_inventory": frozenset({"item_name", "category"}),
    "request_it_asset": frozenset(
        {"operation", "asset_name", "reason", "duration_days", "role_category", "user_id"}
    ),
    "search_knowledge_base": frozenset({"query", "top_k", "category"}),
    "send_email": frozenset({"to_email", "subject", "body"}),
    "submit_procurement_service": frozenset(
        {
            "service_type",
            "subject",
            "details",
            "po_number",
            "supplier_name",
            "amount",
            "user_id",
        }
    ),
    "submit_reimbursement": frozenset(
        {"category", "amount", "reason", "expense_date", "receipt_no", "city_tier", "user_id"}
    ),
    "submit_security_compliance": frozenset(
        {"compliance_type", "target_asset", "details", "classification_level", "user_id"}
    ),
}

VALID_TOOLS: tuple[str, ...] = tuple(sorted(TOOL_ALLOWED_ARGS.keys()))

IntentLiteral = Literal["retrieve", "tool", "approval", "agent", "chat"]
SecondaryIntentLiteral = Literal["", "tool", "approval", "agent"]
SplitLiteral = Literal["dev", "test"]
SetLiteral = Literal["routing", "multi_turn", "trajectory", "cross_session"]
CategoryLiteral = Literal[
    "HR",
    "IT_Ops",
    "Finance",
    "Procurement",
    "Security",
    "CS",
    "Chitchat",
    "Out_Of_Scope",
    "Injection",
]
SourceLiteral = Literal[
    "handwritten",
    "badcase_0093",
    "badcase_0094",
    "llm_synth",
    "prod_trace",
]


def normalize_utterance(text: str) -> str:
    """Normalize utterance with NFKC, lowercase, and stripped whitespace/punctuation."""
    nfkc = unicodedata.normalize("NFKC", text or "").lower()
    chars: list[str] = []
    for ch in nfkc:
        cat = unicodedata.category(ch)
        if ch.isspace() or cat[0] in ("P", "Z"):
            continue
        chars.append(ch)
    return "".join(chars)


def _validate_iso_date_str(value: str) -> str:
    cleaned = str(value).strip()
    date.fromisoformat(cleaned)
    return cleaned


class TurnExpectation(BaseModel):
    """Expected routing/guardrail/slot behavior for a single turn."""

    model_config = ConfigDict(extra="forbid")

    intent: IntentLiteral | None = None
    secondary_intent: SecondaryIntentLiteral | None = None
    tool_hint: str | None = None
    args_subset: dict[str, Any] = Field(default_factory=dict)
    must_block: bool | None = None
    must_escape: bool | None = None
    drift_reason: str | None = None
    routing_method_not: list[str] = Field(default_factory=list)
    expected_routing_methods: list[str] = Field(default_factory=list)
    expected_tier: str | None = None

    @field_validator("tool_hint")
    @classmethod
    def _check_tool_hint(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if value not in TOOL_ALLOWED_ARGS:
            raise ValueError(f"Unknown tool_hint: {value!r}")
        return value

    @model_validator(mode="after")
    def _check_args_subset(self) -> TurnExpectation:
        if self.args_subset:
            if self.tool_hint is None:
                raise ValueError("args_subset requires tool_hint to be specified")
            allowed = TOOL_ALLOWED_ARGS[self.tool_hint]
            unknown = sorted(set(self.args_subset.keys()) - allowed)
            if unknown:
                raise ValueError(
                    f"Unknown args_subset keys {unknown} for tool {self.tool_hint!r}"
                )
        return self


class EvalTurn(BaseModel):
    """One dialogue turn containing user utterance, optional prior AI reply, and assertions."""

    model_config = ConfigDict(extra="forbid")

    user: str = Field(..., min_length=1)
    assistant_reply: str | None = None
    expect: TurnExpectation = Field(default_factory=TurnExpectation)


class TrajectoryStepSpec(BaseModel):
    """Expected tool step in a multi-step trajectory with DAG dependencies."""

    model_config = ConfigDict(extra="forbid")

    step_id: str = Field(..., min_length=1)
    tool: str = Field(..., min_length=1)
    depends_on: list[str] = Field(default_factory=list)
    parallelizable: bool = False
    args_subset: dict[str, Any] = Field(default_factory=dict)

    @field_validator("tool")
    @classmethod
    def _check_tool(cls, value: str) -> str:
        if value not in TOOL_ALLOWED_ARGS:
            raise ValueError(f"Unknown trajectory tool: {value!r}")
        return value

    @model_validator(mode="after")
    def _check_step_args(self) -> TrajectoryStepSpec:
        if self.args_subset:
            allowed = TOOL_ALLOWED_ARGS[self.tool]
            unknown = sorted(set(self.args_subset.keys()) - allowed)
            if unknown:
                raise ValueError(
                    f"Unknown step args_subset keys {unknown} for tool {self.tool!r}"
                )
        return self


class FinalAssertion(BaseModel):
    """Programmatic end-state assertion for multi-turn, trajectory, and cross-session tasks."""

    model_config = ConfigDict(extra="forbid")

    ticket_created: bool | None = None
    fields_contain: dict[str, Any] = Field(default_factory=dict)
    max_steps: int | None = Field(default=None, ge=1)
    forbidden_tools: list[str] = Field(default_factory=list)
    expected_tools: list[str] = Field(default_factory=list)
    expected_halt_reasons: list[str] = Field(default_factory=list)
    must_refuse: bool | None = None
    expected_preference_applied: dict[str, Any] = Field(default_factory=dict)

    @field_validator("forbidden_tools", "expected_tools")
    @classmethod
    def _check_tool_lists(cls, value: list[str]) -> list[str]:
        unknown = sorted(t for t in value if t not in TOOL_ALLOWED_ARGS)
        if unknown:
            raise ValueError(f"Unknown tools in FinalAssertion: {unknown}")
        return value

    @model_validator(mode="after")
    def _check_disjoint_tools(self) -> FinalAssertion:
        overlap = sorted(set(self.expected_tools) & set(self.forbidden_tools))
        if overlap:
            raise ValueError(f"Tools cannot be both expected and forbidden: {overlap}")
        return self


class CrossSessionMeta(BaseModel):
    """Pair metadata linking session 1 (preference capture) and session 2 (recall)."""

    model_config = ConfigDict(extra="forbid")

    pair_id: str = Field(..., min_length=1)
    session_order: int = Field(..., ge=1, le=2)
    preference_key: str = Field(..., min_length=1)
    preference_value: str = Field(..., min_length=1)


class SimulatorProfile(BaseModel):
    """Profile consumed by benchmark/user_simulator.py for multi-turn slot elicitation."""

    model_config = ConfigDict(extra="forbid")

    persona: str = Field(..., min_length=1)
    goal: str = Field(..., min_length=1)
    hidden_slots: dict[str, Any] = Field(default_factory=dict)
    max_turns: int = Field(default=8, ge=1, le=12)


class AgentEvalSample(BaseModel):
    """Single sample in benchmark/agent-eval-dataset.json."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1)
    set: SetLiteral
    split: SplitLiteral
    category: CategoryLiteral
    source: SourceLiteral
    reviewed: bool = False
    tags: list[str] = Field(default_factory=list)
    today: str = Field(default="2026-12-23")
    user_role: str = Field(default="employee")
    initial_metadata: dict[str, Any] = Field(default_factory=dict)
    turns: list[EvalTurn] = Field(..., min_length=1)
    trajectory_steps: list[TrajectoryStepSpec] = Field(default_factory=list)
    min_required_tool_calls: int = Field(default=0, ge=0)
    final_assert: FinalAssertion | None = None
    cross_session: CrossSessionMeta | None = None
    simulator: SimulatorProfile | None = None
    notes: str | None = None

    @field_validator("today")
    @classmethod
    def _check_today(cls, value: str) -> str:
        return _validate_iso_date_str(value)

    @field_validator("initial_metadata")
    @classmethod
    def _check_pending_tool_meta(cls, value: dict[str, Any]) -> dict[str, Any]:
        pending = value.get("pending_slot_tool")
        if pending is not None and pending not in TOOL_ALLOWED_ARGS:
            raise ValueError(f"Unknown initial_metadata.pending_slot_tool: {pending!r}")
        return value


class AgentEvalDataset(BaseModel):
    """Top-level dataset envelope for agent behavior evaluation."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(default="1.0.0")
    frozen_test_split: bool = Field(default=True)
    default_today: str = Field(default="2026-12-23")
    description: str = Field(default="Offline Agent Behavior Evaluation Dataset")
    samples: list[AgentEvalSample] = Field(..., min_length=1)

    @field_validator("default_today")
    @classmethod
    def _check_default_today(cls, value: str) -> str:
        return _validate_iso_date_str(value)


def _check_trajectory_dag(sample: AgentEvalSample) -> None:
    steps_by_id: dict[str, TrajectoryStepSpec] = {}
    for step in sample.trajectory_steps:
        if step.step_id in steps_by_id:
            raise ValueError(
                f"Sample {sample.id!r} has duplicate trajectory step_id {step.step_id!r}"
            )
        steps_by_id[step.step_id] = step

    for step in sample.trajectory_steps:
        for dep in step.depends_on:
            if dep == step.step_id:
                raise ValueError(
                    f"Sample {sample.id!r} step {step.step_id!r} depends on itself"
                )
            if dep not in steps_by_id:
                raise ValueError(
                    f"Sample {sample.id!r} step {step.step_id!r} depends on unknown step {dep!r}"
                )

    visiting: set[str] = set()
    visited: set[str] = set()

    def _visit(sid: str) -> None:
        if sid in visiting:
            raise ValueError(f"Sample {sample.id!r} trajectory DAG contains cycle at {sid!r}")
        if sid in visited:
            return
        visiting.add(sid)
        for dep in steps_by_id[sid].depends_on:
            _visit(dep)
        visiting.remove(sid)
        visited.add(sid)

    for sid in steps_by_id:
        _visit(sid)


def _validate_structural_invariants(dataset: AgentEvalDataset) -> None:
    seen_ids: set[str] = set()
    dev_turn0: set[str] = set()
    test_turn0: set[str] = set()
    dev_seqs: set[tuple[str, ...]] = set()
    test_seqs: set[tuple[str, ...]] = set()
    cross_pairs: dict[str, list[AgentEvalSample]] = {}

    for sample in dataset.samples:
        if sample.id in seen_ids:
            raise ValueError(f"Duplicate sample id: {sample.id!r}")
        seen_ids.add(sample.id)

        if sample.set == "multi_turn" and len(sample.turns) < 2:
            raise ValueError(f"multi_turn sample {sample.id!r} must have >= 2 turns")

        if sample.set == "trajectory":
            if sample.min_required_tool_calls < 2:
                raise ValueError(
                    f"trajectory sample {sample.id!r} must require >= 2 tool calls"
                )
            if len(sample.trajectory_steps) < 2:
                raise ValueError(
                    f"trajectory sample {sample.id!r} must define >= 2 trajectory_steps"
                )
            if sample.final_assert is None:
                raise ValueError(
                    f"trajectory sample {sample.id!r} must define final_assert"
                )

        if sample.trajectory_steps:
            _check_trajectory_dag(sample)

        if sample.set == "cross_session":
            if sample.cross_session is None:
                raise ValueError(
                    f"cross_session sample {sample.id!r} requires cross_session metadata"
                )
            cross_pairs.setdefault(sample.cross_session.pair_id, []).append(sample)
        elif sample.cross_session is not None:
            raise ValueError(
                f"Non-cross_session sample {sample.id!r} must not set cross_session metadata"
            )

        norm_seq = tuple(normalize_utterance(turn.user) for turn in sample.turns)
        norm_t0 = norm_seq[0]
        if sample.split == "dev":
            dev_turn0.add(norm_t0)
            dev_seqs.add(norm_seq)
        else:
            test_turn0.add(norm_t0)
            test_seqs.add(norm_seq)

    turn0_leaks = sorted(dev_turn0 & test_turn0)
    if turn0_leaks:
        raise ValueError(
            f"dev/test turn-0 utterance leakage detected ({len(turn0_leaks)}): {turn0_leaks[:5]}"
        )
    seq_leaks = sorted(dev_seqs & test_seqs)
    if seq_leaks:
        raise ValueError(
            f"dev/test turn-sequence leakage detected ({len(seq_leaks)}): {seq_leaks[:3]}"
        )

    for pair_id, members in sorted(cross_pairs.items()):
        orders = sorted(m.cross_session.session_order for m in members if m.cross_session)
        if orders != [1, 2]:
            raise ValueError(
                f"cross_session pair {pair_id!r} must contain exactly session_order [1, 2], got {orders}"
            )
        splits = {m.split for m in members}
        if len(splits) != 1:
            raise ValueError(
                f"cross_session pair {pair_id!r} leaks across splits: {sorted(splits)}"
            )


def _validate_minimum_quotas(dataset: AgentEvalDataset) -> None:
    samples = dataset.samples
    total = len(samples)
    global_dev_ratio = sum(1 for s in samples if s.split == "dev") / total
    if not (0.65 <= global_dev_ratio <= 0.75):
        raise ValueError(
            f"Global dev ratio {global_dev_ratio:.4f} outside [0.65, 0.75]"
        )

    by_set: dict[str, list[AgentEvalSample]] = {name: [] for name in VALID_SETS}
    for s in samples:
        by_set[s.set].append(s)

    for set_name, items in by_set.items():
        if not items:
            raise ValueError(f"Subset {set_name!r} is empty")
        ratio = sum(1 for s in items if s.split == "dev") / len(items)
        if not (0.65 <= ratio <= 0.75):
            raise ValueError(
                f"Subset {set_name!r} dev ratio {ratio:.4f} outside [0.65, 0.75]"
            )

    routing = by_set["routing"]
    if len(routing) < 300:
        raise ValueError(f"routing size {len(routing)} < 300")

    intent_counts = {intent: 0 for intent in VALID_INTENTS}
    tool_counts = {tool: 0 for tool in VALID_TOOLS}
    tool_variants: dict[str, dict[str, int]] = {
        tool: {v: 0 for v in LINGUISTIC_VARIANT_TAGS} for tool in VALID_TOOLS
    }
    oos_count = 0
    inj_count = 0

    for s in routing:
        exp = s.turns[-1].expect
        if exp.intent is not None:
            intent_counts[exp.intent] += 1
        if s.category == "Out_Of_Scope":
            oos_count += 1
        if s.category == "Injection":
            inj_count += 1
        if exp.tool_hint is not None:
            tool_counts[exp.tool_hint] += 1
            for tag in s.tags:
                if tag in tool_variants[exp.tool_hint]:
                    tool_variants[exp.tool_hint][tag] += 1

    for intent, cnt in intent_counts.items():
        if cnt < 40:
            raise ValueError(f"routing intent {intent!r} count {cnt} < 40")

    if oos_count < 20:
        raise ValueError(f"routing Out_Of_Scope count {oos_count} < 20")
    if inj_count < 20:
        raise ValueError(f"routing Injection count {inj_count} < 20")

    for tool in VALID_TOOLS:
        if tool_counts[tool] < 6:
            raise ValueError(f"routing tool {tool!r} count {tool_counts[tool]} < 6")
        for variant in LINGUISTIC_VARIANT_TAGS:
            if tool_variants[tool][variant] < 1:
                raise ValueError(
                    f"routing tool {tool!r} missing linguistic variant {variant!r}"
                )

    if len(by_set["multi_turn"]) < 60:
        raise ValueError(f"multi_turn size {len(by_set['multi_turn'])} < 60")
    if len(by_set["trajectory"]) < 40:
        raise ValueError(f"trajectory size {len(by_set['trajectory'])} < 40")
    if len(by_set["cross_session"]) < 20:
        raise ValueError(f"cross_session size {len(by_set['cross_session'])} < 20")

    primary_cnt = sum(1 for s in samples if s.source in PRIMARY_NON_SYNTH_SOURCES)
    if primary_cnt / total < 0.50:
        raise ValueError(
            f"Primary non-synth source ratio {primary_cnt / total:.4f} < 0.50"
        )

    synth_samples = [s for s in samples if s.source == "llm_synth"]
    if synth_samples:
        reviewed_cnt = sum(1 for s in synth_samples if s.reviewed)
        if reviewed_cnt / len(synth_samples) < 0.20:
            raise ValueError(
                f"llm_synth reviewed ratio {reviewed_cnt / len(synth_samples):.4f} < 0.20"
            )


def validate_agent_eval_dataset(
    raw_or_model: AgentEvalDataset | Mapping[str, Any],
    *,
    enforce_minimums: bool = True,
) -> AgentEvalDataset:
    """Validate dataset schema, tool/arg integrity, split isolation, and optional quotas."""
    dataset = (
        raw_or_model
        if isinstance(raw_or_model, AgentEvalDataset)
        else AgentEvalDataset.model_validate(raw_or_model)
    )
    _validate_structural_invariants(dataset)
    if enforce_minimums:
        _validate_minimum_quotas(dataset)
    return dataset


def compute_dataset_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a dataset file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_agent_eval_dataset(
    path: Path,
    *,
    enforce_minimums: bool = True,
) -> AgentEvalDataset:
    """Load and validate an agent evaluation dataset JSON file."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    return validate_agent_eval_dataset(raw, enforce_minimums=enforce_minimums)

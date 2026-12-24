"""Declarative Tool Risk, RBAC & Approval Threshold Policy Engine."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Callable, Mapping

from backend.core.rbac import has_required_role
from backend.tools.domain_extractors import TICKET_DRAFT_TOOLS
from backend.tools.registry import ApprovalPolicy as ApprovalPolicy
from backend.tools.registry import registry


@dataclass(frozen=True)
class PolicyDecision:
    """Result of evaluating declarative RBAC and escalation policies for a tool call."""

    allow: bool
    needs_confirm: bool = False
    needs_approval: bool = False
    reason: str = ""


_OPS: dict[str, Callable[[float, float], bool]] = {
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
}


def _extract_policy_value(policy: ApprovalPolicy, args: Mapping[str, Any]) -> Any:
    """Extracts the target field value, deriving total_price from quantity * unit_price when absent."""
    raw_val = args.get(policy.field)
    if raw_val is not None:
        return raw_val
    if policy.field == "total_price" and args.get("quantity") is not None and args.get("unit_price") is not None:
        qty = float(args.get("quantity") or 0)
        unit_price = float(args.get("unit_price") or 0.0)
        return round(qty * unit_price, 2)
    return None


def evaluate(
    tool_name: str,
    args: Mapping[str, Any] | None,
    user: Any = None,
    *,
    already_approved: bool = False,
) -> PolicyDecision:
    """Evaluates whether a tool call is allowed, needs confirmation, or needs approval."""
    clean_name = str(tool_name or "").strip()
    meta = registry.get_tool_meta(clean_name)
    if meta is None:
        return PolicyDecision(
            allow=False,
            reason=f"工具 '{clean_name}' 未在注册表中登记，已拒绝执行。",
        )

    required_roles = meta.get("required_roles") or ()
    if not has_required_role(user, required_roles):
        roles_str = ", ".join(str(r) for r in required_roles)
        return PolicyDecision(
            allow=False,
            reason=f"当前用户角色无权调用工具 '{clean_name}'（需要角色: {roles_str}）。",
        )

    safe_args: Mapping[str, Any] = args if isinstance(args, Mapping) else {}
    approval_policy: ApprovalPolicy | None = meta.get("approval_policy")
    if approval_policy is not None and not already_approved:
        comparator = _OPS.get(approval_policy.op)
        if comparator is None:
            return PolicyDecision(
                allow=False,
                reason=f"工具 '{clean_name}' 配置了不支持的审批操作符 '{approval_policy.op}'，已按安全策略拦截。",
            )
        try:
            raw_value = _extract_policy_value(approval_policy, safe_args)
        except (TypeError, ValueError):
            return PolicyDecision(
                allow=False,
                reason=f"工具 '{clean_name}' 审批策略字段 '{approval_policy.field}' 数值无效。",
            )
        if raw_value is not None:
            try:
                num_value = float(raw_value)
                threshold = float(approval_policy.threshold)
            except (TypeError, ValueError):
                return PolicyDecision(
                    allow=False,
                    reason=f"工具 '{clean_name}' 审批策略字段 '{approval_policy.field}' 无法解析为数值。",
                )
            if not math.isfinite(num_value) or not math.isfinite(threshold):
                return PolicyDecision(
                    allow=False,
                    reason=f"工具 '{clean_name}' 审批策略字段 '{approval_policy.field}' 包含非有限数值。",
                )
            if comparator(num_value, threshold):
                if approval_policy.route == "confirm":
                    return PolicyDecision(
                        allow=True,
                        needs_confirm=True,
                        needs_approval=False,
                        reason=(
                            f"字段 {approval_policy.field}={num_value} 命中确认策略 "
                            f"({approval_policy.op} {threshold})。"
                        ),
                    )
                return PolicyDecision(
                    allow=True,
                    needs_confirm=False,
                    needs_approval=True,
                    reason=(
                        f"字段 {approval_policy.field}={num_value} 命中审批策略 "
                        f"({approval_policy.op} {threshold})。"
                    ),
                )

    if clean_name in TICKET_DRAFT_TOOLS:
        return PolicyDecision(
            allow=True,
            needs_confirm=True,
            needs_approval=False,
            reason=f"工具 '{clean_name}' 属于工单草稿类操作，需用户确认后提交。",
        )

    return PolicyDecision(allow=True, needs_confirm=False, needs_approval=False, reason="ok")
"""Global Function Calling Tool Registry with Pydantic Validation & JSON Repair."""

import asyncio
import inspect
import json
import math
import re
import time
from typing import Any, Callable, Dict, List, Optional, Type

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from backend.core.guardrails import sanitize_text
from backend.core.metrics import record_tool_execution

_json_repair: Optional[Callable[..., Any]] = None
try:
    from json_repair import repair_json as _repair_json_impl

    _json_repair = _repair_json_impl
except ImportError:  # pragma: no cover - deterministic fallback covered explicitly
    _json_repair = None


class ToolArgumentError(ValueError):
    """Structured tool argument parsing/validation error for Exception Grounding."""

    def __init__(
        self,
        tool_name: str,
        error_summary: str,
        expected_schema: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.tool_name = tool_name
        self.error_summary = error_summary
        self.expected_schema = expected_schema or {}
        super().__init__(f"[{tool_name}] {error_summary}")


class QueryEmployeeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, description="员工姓名或工号 (例如: 张伟, EMP-1001)")
    department: Optional[str] = Field(default=None, description="可选部门过滤")


class QueryInventoryArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_name: str = Field(..., min_length=1, description="设备或物料名称 (例如: MacBook, 显示器)")
    category: Optional[str] = Field(default=None, description="可选类别或保管部门")


class CreateTicketArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(..., min_length=1, description="工单简短标题")
    description: str = Field(..., min_length=1, description="工单详细故障或业务需求描述")
    priority: str = Field(default="P3", description="故障等级 (P0/P1/P2/P3/P4)")
    department: str = Field(default="IT", description="受理部门 (IT/HR/PROCUREMENT/FINANCE/SECURITY/CS)")
    ticket_type: str = Field(default="GENERAL", description="工单类型")
    requires_approval: Optional[bool] = Field(default=None, description="是否需要主管审批")
    applicant_username: Optional[str] = Field(default=None, description="申请人账号")
    applicant_name: Optional[str] = Field(default=None, description="申请人姓名")
    applicant_department: Optional[str] = Field(default=None, description="申请人部门")

    @field_validator("priority")
    @classmethod
    def _validate_priority(cls, v: str) -> str:
        norm = str(v).strip().upper()
        if norm not in ("P0", "P1", "P2", "P3", "P4"):
            raise ValueError("priority 必须为 P0/P1/P2/P3/P4 之一")
        return norm


class CreatePurchaseArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_name: str = Field(..., min_length=1, description="采购物品或服务名称")
    quantity: int = Field(..., gt=0, description="采购数量 (必须大于 0)")
    unit_price: float = Field(..., gt=0, description="预估单价 (单位: 元 RMB，必须大于 0)")
    department: str = Field(..., min_length=1, description="申请部门")
    reason: str = Field(default="办公设备采购", description="采购申请事由说明")


class SendEmailArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to_email: str = Field(..., min_length=3, description="收件人邮箱地址")
    subject: str = Field(..., min_length=1, description="邮件主题/标题")
    body: str = Field(..., min_length=1, description="邮件正文内容")

    @field_validator("to_email")
    @classmethod
    def _validate_email(cls, v: str) -> str:
        cleaned = str(v).strip()
        if "@" not in cleaned and not cleaned.startswith("{{EMAIL_"):
            raise ValueError("to_email 必须包含有效的 '@' 邮箱地址")
        return cleaned


class SearchKnowledgeBaseArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(..., min_length=1, description="检索问题或关键词")
    top_k: Optional[int] = Field(default=None, ge=1, le=20, description="返回片段数量")
    category: Optional[str] = Field(default=None, description="可选规章分类过滤")


class GrantSystemPermissionArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    system_name: str = Field(..., min_length=1, max_length=100, description="目标企业系统名称")
    permission_level: str = Field(..., min_length=1, description="权限等级 (read / write / admin)")
    reason: str = Field(..., min_length=1, max_length=300, description="权限申请业务事由说明")
    duration_days: int = Field(default=30, ge=1, le=365, description="权限有效期天数 (1-365 天)")
    user_id: Optional[str] = Field(default=None, description="申请人账号或工号")

    @field_validator("permission_level")
    @classmethod
    def _validate_permission_level(cls, v: str) -> str:
        alias_map = {
            "read": "read",
            "readonly": "read",
            "ro": "read",
            "只读": "read",
            "查看": "read",
            "write": "write",
            "rw": "write",
            "readwrite": "write",
            "读写": "write",
            "编辑": "write",
            "修改": "write",
            "admin": "admin",
            "administrator": "admin",
            "管理员": "admin",
            "管理": "admin",
        }
        norm = alias_map.get(str(v).strip().lower())
        if norm is None:
            raise ValueError("permission_level 必须为 read、write 或 admin 之一")
        return norm


class SubmitReimbursementArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    category: str = Field(..., min_length=1, max_length=80, description="报销费用类别")
    amount: float = Field(..., gt=0, description="报销总金额 (单位: 元 RMB，必须大于 0)")
    reason: str = Field(..., min_length=1, max_length=300, description="报销业务事由说明")
    expense_date: Optional[str] = Field(default=None, max_length=40, description="费用发生日期")
    receipt_no: Optional[str] = Field(default=None, max_length=64, description="电子发票或票据编号")
    user_id: Optional[str] = Field(default=None, description="申请人账号或工号")

    @field_validator("amount")
    @classmethod
    def _validate_amount(cls, v: float) -> float:
        val = float(v)
        if not math.isfinite(val) or val <= 0:
            raise ValueError("amount 必须为大于 0 的有限数值")
        return round(val, 2)


DEFAULT_TOOL_ARGS_SCHEMAS: Dict[str, Type[BaseModel]] = {
    "query_employee": QueryEmployeeArgs,
    "query_inventory": QueryInventoryArgs,
    "create_ticket": CreateTicketArgs,
    "create_purchase": CreatePurchaseArgs,
    "send_email": SendEmailArgs,
    "search_knowledge_base": SearchKnowledgeBaseArgs,
    "grant_system_permission": GrantSystemPermissionArgs,
    "submit_reimbursement": SubmitReimbursementArgs,
}


def _deterministic_json_repair_fallback(raw: str) -> Optional[Dict[str, Any]]:
    """Deterministic regex fallback for malformed JSON tool arguments when json_repair is unavailable."""
    text = raw.strip()
    if not text:
        return {}
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        text = text[start : end + 1]
    elif start != -1 and end == -1:
        text = text[start:] + "}"

    # Remove trailing commas before } or ]
    text = re.sub(r",\s*([}\]])", r"\1", text)
    # Quote unquoted object keys: {key: ...} or , key: ...
    text = re.sub(r'([\{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:', r'\1"\2":', text)
    # Replace Python boolean/None literals outside quotes
    text = re.sub(r":\s*True\b", ": true", text)
    text = re.sub(r":\s*False\b", ": false", text)
    text = re.sub(r":\s*None\b", ": null", text)
    # Convert single-quoted strings to double-quoted strings when double quotes absent around values
    text = re.sub(r"'([^'\\]*(?:\\.[^'\\]*)*)'", r'"\1"', text)

    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def repair_and_parse_json_args(raw_args: Any) -> Dict[str, Any]:
    """Parses and repairs tool argument payloads (dict or malformed LLM JSON string)."""
    if raw_args is None:
        return {}
    if isinstance(raw_args, dict):
        return dict(raw_args)
    if not isinstance(raw_args, str):
        raise ValueError(f"工具参数必须为 JSON 对象或字典，收到类型: {type(raw_args).__name__}")

    cleaned = re.sub(r"<think>.*?</think>", "", raw_args, flags=re.DOTALL | re.IGNORECASE).strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    if not cleaned:
        return {}

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    if _json_repair is not None:
        try:
            repaired = _json_repair(cleaned, return_objects=True)
            if isinstance(repaired, dict):
                return repaired
        except Exception:
            pass

    fallback = _deterministic_json_repair_fallback(cleaned)
    if isinstance(fallback, dict):
        return fallback

    raise ValueError(f"无法将工具参数解析为合法 JSON 对象: {cleaned[:120]}")


class ToolRegistry:
    """
    Global Tool Registry managing tool functions, parameter JSON schemas,
    Pydantic args validation, OpenAI/Qwen tool definitions, and execution dispatching.
    """

    def __init__(self) -> None:
        self._tools: Dict[str, Dict[str, Any]] = {}

    def register(
        self,
        func: Optional[Callable] = None,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
        parameters: Optional[Dict[str, Any]] = None,
        args_schema: Optional[Type[BaseModel]] = None,
        async_func: Optional[Callable] = None,
    ):
        """
        Registers a tool function into the registry.
        Can be used as a function or decorator `@registry.register`.
        """
        def decorator(fn: Callable) -> Callable:
            tool_name = name or fn.__name__
            docstring = description or (fn.__doc__.strip() if fn.__doc__ else f"Tool {tool_name}")
            effective_schema = args_schema or DEFAULT_TOOL_ARGS_SCHEMAS.get(tool_name)

            # Infer JSON Schema parameters if not provided
            if parameters is not None:
                param_schema = parameters
            elif effective_schema is not None:
                param_schema = effective_schema.model_json_schema()
            else:
                param_schema = self._infer_parameters_schema(fn)

            self._tools[tool_name] = {
                "func": fn,
                "async_func": async_func,
                "name": tool_name,
                "description": docstring,
                "parameters": param_schema,
                "args_schema": effective_schema,
            }
            return fn

        if func is not None:
            return decorator(func)
        return decorator

    def _infer_parameters_schema(self, fn: Callable) -> Dict[str, Any]:
        """Infers JSON Schema parameter definitions from function inspect signature."""
        sig = inspect.signature(fn)
        properties = {}
        required = []

        type_map = {
            str: "string",
            int: "integer",
            float: "number",
            bool: "boolean",
            list: "array",
            dict: "object",
        }

        for param_name, param in sig.parameters.items():
            if param_name in ("self", "cls"):
                continue

            param_type = param.annotation
            json_type = "string"
            if param_type in type_map:
                json_type = type_map[param_type]
            elif hasattr(param_type, "__origin__"):
                origin = param_type.__origin__
                if origin in type_map:
                    json_type = type_map[origin]

            properties[param_name] = {
                "type": json_type,
                "description": f"Parameter {param_name}",
            }

            if param.default == inspect.Parameter.empty:
                required.append(param_name)

        return {
            "type": "object",
            "properties": properties,
            "required": required,
        }

    def get_openai_tools(self) -> List[Dict[str, Any]]:
        """
        Exports registered tools in standard OpenAI / Qwen function calling format
        (deterministically sorted by tool_name for Prefix Cache byte-stability).
        """
        tools_list = []
        for tool_name in sorted(self._tools.keys()):
            info = self._tools[tool_name]
            tools_list.append({
                "type": "function",
                "function": {
                    "name": tool_name,
                    "description": info["description"],
                    "parameters": info["parameters"],
                },
            })
        return tools_list

    def get_tool_schema(self, name: str) -> Dict[str, Any]:
        """Returns expected parameter JSON schema for a registered tool."""
        info = self._tools.get(name)
        if not info:
            return {"available_tools": list(self._tools.keys())}
        return dict(info.get("parameters") or {})

    def validate_and_repair_args(self, name: str, raw_args: Any) -> Dict[str, Any]:
        """Repairs malformed JSON args and validates against Pydantic args_schema when configured."""
        if name not in self._tools:
            raise ToolArgumentError(
                name,
                f"工具 '{name}' 未在注册表中登记，可用工具: {', '.join(self._tools.keys())}",
                {"available_tools": list(self._tools.keys())},
            )

        expected_schema = self.get_tool_schema(name)
        try:
            parsed = repair_and_parse_json_args(raw_args)
        except Exception as exc:
            raise ToolArgumentError(name, f"参数 JSON 解析失败: {exc}", expected_schema) from exc

        args_schema: Optional[Type[BaseModel]] = self._tools[name].get("args_schema")
        if args_schema is not None:
            try:
                validated = args_schema.model_validate(parsed)
                return validated.model_dump(exclude_none=True)
            except ValidationError as exc:
                err_items = []
                for err in exc.errors()[:5]:
                    loc = ".".join(str(x) for x in err.get("loc", ())) or "root"
                    err_items.append(f"{loc}: {err.get('msg', 'invalid')}")
                raise ToolArgumentError(
                    name,
                    f"参数校验失败 ({'; '.join(err_items)})",
                    expected_schema,
                ) from exc

        return parsed

    def _summarize_tool_result(self, result: Any) -> str:
        """Builds a concise, sanitized summary string from a tool result."""
        if isinstance(result, dict):
            parts = []
            for key in (
                "status",
                "ticket_id",
                "approval_id",
                "purchase_id",
                "approval_status",
                "message_id",
                "system_name",
                "permission_level",
                "amount",
                "category",
                "count",
                "priority",
            ):
                if key in result and result[key] is not None:
                    parts.append(f"{key}={result[key]}")
            if not parts:
                parts.append(f"keys={list(result.keys())[:5]}")
            return sanitize_text(", ".join(parts))[:180]
        if isinstance(result, list):
            return f"items={len(result)}"
        return sanitize_text(str(result)[:120])

    async def execute_tool(self, name: str, args: Any) -> Any:
        """
        Executes a registered tool by name with repaired & validated arguments.
        Supports both async and sync tool functions and emits telemetry/audit records.
        """
        started = time.perf_counter()
        if name not in self._tools:
            record_tool_execution(
                tool_name=name,
                status="error",
                duration_seconds=0.0,
                summary="工具未在注册表中登记",
            )
            raise ValueError(f"Tool '{name}' is not registered in ToolRegistry.")

        tool_entry = self._tools[name]
        fn = tool_entry["func"]
        async_fn = tool_entry.get("async_func")
        try:
            validated_args = self.validate_and_repair_args(name, args)
            if callable(async_fn):
                result = await async_fn(**validated_args)
            elif asyncio.iscoroutinefunction(fn):
                result = await fn(**validated_args)
            else:
                result = await asyncio.to_thread(fn, **validated_args)

            elapsed = time.perf_counter() - started
            logical_status = "success"
            if isinstance(result, dict) and str(result.get("status", "")).upper() in ("ERROR", "FAILED", "FAILURE"):
                logical_status = "error"

            record_tool_execution(
                tool_name=name,
                status=logical_status,
                duration_seconds=elapsed,
                summary=self._summarize_tool_result(result),
            )
            return result
        except Exception as exc:
            elapsed = time.perf_counter() - started
            record_tool_execution(
                tool_name=name,
                status="error",
                duration_seconds=elapsed,
                summary=sanitize_text(f"{type(exc).__name__}: {str(exc)[:120]}"),
            )
            raise


# Singleton ToolRegistry instance
registry = ToolRegistry()


def register_tool(
    func: Optional[Callable] = None,
    *,
    name: Optional[str] = None,
    description: Optional[str] = None,
    parameters: Optional[Dict[str, Any]] = None,
    args_schema: Optional[Type[BaseModel]] = None,
    async_func: Optional[Callable] = None,
):
    """Global decorator for registering tool functions."""
    return registry.register(
        func,
        name=name,
        description=description,
        parameters=parameters,
        args_schema=args_schema,
        async_func=async_func,
    )

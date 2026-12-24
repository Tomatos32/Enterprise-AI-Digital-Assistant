"""Global Function Calling Tool Registry with Pydantic Validation & JSON Repair."""

import asyncio
from dataclasses import dataclass
import inspect
import json
import math
import re
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Type

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from backend.core.guardrails import sanitize_text
from backend.core.metrics import record_tool_execution

APPROVAL_THRESHOLD_RMB: float = 5000.0
VALID_RISK_LEVELS: Tuple[str, ...] = ("read", "write", "destructive")


@dataclass(frozen=True)
class ApprovalPolicy:
    """Declarative threshold-based escalation policy attached to a registered tool."""

    field: str
    op: str
    threshold: float
    route: str = "approval"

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
    city_tier: Optional[str] = Field(default=None, max_length=20, description="可选出差城市等级 (一类/二类/三类或一线/二线/三线)")
    user_id: Optional[str] = Field(default=None, description="申请人账号或工号")

    @field_validator("amount")
    @classmethod
    def _validate_amount(cls, v: float) -> float:
        val = float(v)
        if not math.isfinite(val) or val <= 0:
            raise ValueError("amount 必须为大于 0 的有限数值")
        return round(val, 2)


_LEAVE_TYPE_ALIASES: Dict[str, str] = {
    "年假": "年假",
    "带薪年假": "年假",
    "年休假": "年假",
    "annual": "年假",
    "病假": "病假",
    "全薪病假": "病假",
    "sick": "病假",
    "事假": "事假",
    "personal": "事假",
    "婚假": "婚假",
    "晚婚假": "婚假",
    "marriage": "婚假",
    "产假": "产假",
    "maternity": "产假",
    "陪产假": "陪产假",
    "护理假": "陪产假",
    "paternity": "陪产假",
    "育儿假": "育儿假",
    "parental": "育儿假",
    "调休": "调休",
    "倒休": "调休",
    "comp_off": "调休",
}


class ApplyLeaveArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    leave_type: str = Field(..., min_length=1, description="假期类型 (年假/病假/事假/婚假/产假/陪产假/育儿假/调休)")
    days: Optional[float] = Field(default=None, gt=0, le=365, description="请假天数 (必须大于 0)")
    start_date: Optional[str] = Field(default=None, max_length=40, description="可选开始日期")
    end_date: Optional[str] = Field(default=None, max_length=40, description="可选结束日期")
    reason: Optional[str] = Field(default=None, max_length=300, description="可选请假事由")
    seniority_years: Optional[float] = Field(default=None, ge=0, le=60, description="可选司龄/工龄年数")
    user_id: Optional[str] = Field(default=None, description="可选申请人账号或工号")

    @field_validator("leave_type")
    @classmethod
    def _validate_leave_type(cls, v: str) -> str:
        norm = _LEAVE_TYPE_ALIASES.get(str(v).strip().lower())
        if norm is None:
            raise ValueError("leave_type 必须为年假/病假/事假/婚假/产假/陪产假/育儿假/调休之一")
        return norm

    @field_validator("days")
    @classmethod
    def _validate_days(cls, v: Optional[float]) -> Optional[float]:
        if v is None:
            return None
        val = float(v)
        if not math.isfinite(val) or val <= 0:
            raise ValueError("days 必须为大于 0 的有限数值")
        return round(val, 2)

    @model_validator(mode="after")
    def _ensure_days_or_date(self) -> "ApplyLeaveArgs":
        if self.days is None:
            if self.start_date:
                self.days = 1.0
            else:
                raise ValueError("请至少提供请假天数(days)或开始日期(start_date)")
        return self


_CLOCK_TYPE_ALIASES: Dict[str, str] = {
    "上班打卡": "上班打卡",
    "上班": "上班打卡",
    "补上班卡": "上班打卡",
    "签到": "上班打卡",
    "下班打卡": "下班打卡",
    "下班": "下班打卡",
    "补下班卡": "下班打卡",
    "签退": "下班打卡",
    "全天补卡": "全天补卡",
    "全天": "全天补卡",
}


class ApplyAttendanceCorrectionArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    correction_date: str = Field(..., min_length=1, max_length=40, description="补卡日期")
    clock_type: str = Field(..., min_length=1, description="补卡时段 (上班打卡/下班打卡/全天补卡)")
    reason: str = Field(..., min_length=1, max_length=300, description="漏打卡原因说明")
    monthly_count: Optional[int] = Field(default=None, ge=1, le=31, description="可选本月累计补卡次数")
    user_id: Optional[str] = Field(default=None, description="可选申请人账号或工号")

    @field_validator("clock_type")
    @classmethod
    def _validate_clock_type(cls, v: str) -> str:
        norm = _CLOCK_TYPE_ALIASES.get(str(v).strip())
        if norm is None:
            raise ValueError("clock_type 必须为 上班打卡 / 下班打卡 / 全天补卡 之一")
        return norm


_HR_WORKFLOW_ALIASES: Dict[str, str] = {
    "leave_cashout": "leave_cashout",
    "年假折薪": "leave_cashout",
    "未休年假折薪": "leave_cashout",
    "pip_plan": "pip_plan",
    "pip": "pip_plan",
    "绩效改进": "pip_plan",
    "promotion_application": "promotion_application",
    "晋升申报": "promotion_application",
    "职级晋升": "promotion_application",
    "benefit_request": "benefit_request",
    "员工福利": "benefit_request",
    "福利申请": "benefit_request",
    "体检预约": "benefit_request",
    "团建费": "benefit_request",
}


class ApplyHrWorkflowArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    workflow_type: str = Field(..., min_length=1, description="HR流程类型 (leave_cashout/pip_plan/promotion_application/benefit_request)")
    details: str = Field(..., min_length=1, max_length=500, description="具体申请事项与说明")
    target_period: Optional[str] = Field(default=None, max_length=60, description="可选目标周期或申报窗口")
    extra_info: Optional[str] = Field(default=None, max_length=300, description="可选补充说明")
    user_id: Optional[str] = Field(default=None, description="可选申请人账号或工号")

    @field_validator("workflow_type")
    @classmethod
    def _validate_workflow_type(cls, v: str) -> str:
        raw = str(v).strip()
        norm = _HR_WORKFLOW_ALIASES.get(raw.lower()) or _HR_WORKFLOW_ALIASES.get(raw)
        if norm is None:
            raise ValueError("workflow_type 必须为 leave_cashout/pip_plan/promotion_application/benefit_request 之一")
        return norm


_IT_ASSET_OP_ALIASES: Dict[str, str] = {
    "borrow": "borrow",
    "借用": "borrow",
    "临时借用": "borrow",
    "renew": "renew",
    "续借": "renew",
    "return": "return",
    "归还": "return",
    "退还": "return",
    "onboarding_provision": "onboarding_provision",
    "入职配发": "onboarding_provision",
    "新员工配发": "onboarding_provision",
    "refresh": "refresh",
    "到期换新": "refresh",
    "换新": "refresh",
}


class RequestItAssetArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    operation: str = Field(..., min_length=1, description="资产操作类型 (borrow/renew/return/onboarding_provision/refresh)")
    asset_name: str = Field(..., min_length=1, max_length=100, description="设备名称或型号")
    reason: str = Field(..., min_length=1, max_length=300, description="申请或操作事由")
    duration_days: Optional[int] = Field(default=None, ge=1, le=365, description="借用或续借天数 (单次上限14天)")
    role_category: Optional[str] = Field(default=None, max_length=40, description="可选岗位类别 (研发/UI/商务/实习生)")
    user_id: Optional[str] = Field(default=None, description="可选申请人账号或工号")

    @field_validator("operation")
    @classmethod
    def _validate_operation(cls, v: str) -> str:
        raw = str(v).strip()
        norm = _IT_ASSET_OP_ALIASES.get(raw.lower()) or _IT_ASSET_OP_ALIASES.get(raw)
        if norm is None:
            raise ValueError("operation 必须为 borrow/renew/return/onboarding_provision/refresh 之一")
        return norm


_FIN_SPECIAL_ALIASES: Dict[str, str] = {
    "hospitality_pre_approval": "hospitality_pre_approval",
    "商务招待": "hospitality_pre_approval",
    "招待事前申请": "hospitality_pre_approval",
    "over_standard_hotel": "over_standard_hotel",
    "超标住宿": "over_standard_hotel",
    "超标住宿特批": "over_standard_hotel",
    "overdue_reimbursement": "overdue_reimbursement",
    "超期报销": "overdue_reimbursement",
    "逾期报销": "overdue_reimbursement",
}


class ApplyFinanceSpecialRequestArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_type: str = Field(..., min_length=1, description="财务特批类型 (hospitality_pre_approval/over_standard_hotel/overdue_reimbursement)")
    amount: float = Field(..., gt=0, description="申请或涉及金额 (元 RMB，必须大于 0)")
    reason: str = Field(..., min_length=1, max_length=400, description="特批事项及原因说明")
    city_tier: Optional[str] = Field(default=None, max_length=20, description="可选城市等级 (一类/二类/三类)")
    client_count: Optional[int] = Field(default=None, ge=1, le=500, description="可选客户人数")
    host_count: Optional[int] = Field(default=None, ge=1, le=500, description="可选我方陪餐人数")
    overdue_days: Optional[int] = Field(default=None, ge=1, le=3650, description="可选超期天数")
    user_id: Optional[str] = Field(default=None, description="可选申请人账号或工号")

    @field_validator("request_type")
    @classmethod
    def _validate_request_type(cls, v: str) -> str:
        raw = str(v).strip()
        norm = _FIN_SPECIAL_ALIASES.get(raw.lower()) or _FIN_SPECIAL_ALIASES.get(raw)
        if norm is None:
            raise ValueError("request_type 必须为 hospitality_pre_approval/over_standard_hotel/overdue_reimbursement 之一")
        return norm

    @field_validator("amount")
    @classmethod
    def _validate_fin_amount(cls, v: float) -> float:
        val = float(v)
        if not math.isfinite(val) or val <= 0:
            raise ValueError("amount 必须为大于 0 的有限数值")
        return round(val, 2)


_PROC_SERVICE_ALIASES: Dict[str, str] = {
    "supplier_vetting": "supplier_vetting",
    "供应商准入": "supplier_vetting",
    "contract_review": "contract_review",
    "非标合同审查": "contract_review",
    "合同审查": "contract_review",
    "goods_acceptance": "goods_acceptance",
    "到货验收": "goods_acceptance",
    "资产入库": "goods_acceptance",
    "three_way_matching": "three_way_matching",
    "三方对账": "three_way_matching",
    "三单匹配": "three_way_matching",
    "emergency_retroactive": "emergency_retroactive",
    "紧急采购补签": "emergency_retroactive",
    "integrity_report": "integrity_report",
    "廉洁举报": "integrity_report",
    "采购廉洁举报": "integrity_report",
}


class SubmitProcurementServiceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    service_type: str = Field(..., min_length=1, description="采购协同类型 (supplier_vetting/contract_review/goods_acceptance/three_way_matching/emergency_retroactive/integrity_report)")
    subject: str = Field(..., min_length=1, max_length=120, description="申请事项标题")
    details: str = Field(..., min_length=1, max_length=500, description="详细事项与核验信息")
    po_number: Optional[str] = Field(default=None, max_length=64, description="可选采购单号")
    supplier_name: Optional[str] = Field(default=None, max_length=120, description="可选供应商名称")
    amount: Optional[float] = Field(default=None, gt=0, description="可选涉及金额")
    user_id: Optional[str] = Field(default=None, description="可选申请人账号或工号")

    @field_validator("service_type")
    @classmethod
    def _validate_service_type(cls, v: str) -> str:
        raw = str(v).strip()
        norm = _PROC_SERVICE_ALIASES.get(raw.lower()) or _PROC_SERVICE_ALIASES.get(raw)
        if norm is None:
            raise ValueError("service_type 不合法")
        return norm


_SEC_TYPE_ALIASES: Dict[str, str] = {
    "data_export_access": "data_export_access",
    "数据导出": "data_export_access",
    "数据访问": "data_export_access",
    "external_ai_review": "external_ai_review",
    "外部ai评估": "external_ai_review",
    "外部ai使用": "external_ai_review",
    "security_incident": "security_incident",
    "安全事件": "security_incident",
    "opensource_license_review": "opensource_license_review",
    "开源协议审查": "opensource_license_review",
    "secret_leak_report": "secret_leak_report",
    "密钥泄露报备": "secret_leak_report",
}


class SubmitSecurityComplianceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    compliance_type: str = Field(..., min_length=1, description="安全合规类型 (data_export_access/external_ai_review/security_incident/opensource_license_review/secret_leak_report)")
    target_asset: str = Field(..., min_length=1, max_length=150, description="目标系统、数据集或组件名称")
    details: str = Field(..., min_length=1, max_length=500, description="详细申请或报备说明")
    classification_level: Optional[str] = Field(default=None, max_length=20, description="可选密级 (绝密/机密/内部/公开)")
    user_id: Optional[str] = Field(default=None, description="可选申请人账号或工号")

    @field_validator("compliance_type")
    @classmethod
    def _validate_compliance_type(cls, v: str) -> str:
        raw = str(v).strip()
        norm = _SEC_TYPE_ALIASES.get(raw.lower()) or _SEC_TYPE_ALIASES.get(raw)
        if norm is None:
            raise ValueError("compliance_type 不合法")
        return norm


_COMPENSATION_TYPE_ALIASES: Dict[str, str] = {
    "退款": "退款",
    "原路退款": "退款",
    "refund": "退款",
    "代金券": "代金券",
    "优惠券": "代金券",
    "voucher": "代金券",
    "现金赔偿": "现金赔偿",
    "赔偿": "现金赔偿",
    "赔付": "现金赔偿",
    "compensation": "现金赔偿",
}


class ApplyCustomerRefundArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    customer_name: str = Field(..., min_length=1, max_length=120, description="客户名称或企业名称")
    amount: float = Field(..., gt=0, description="退款或赔付金额 (元 RMB，必须大于 0)")
    reason: str = Field(..., min_length=1, max_length=400, description="退款或赔偿事由")
    order_no: Optional[str] = Field(default=None, max_length=64, description="可选关联订单号")
    compensation_type: str = Field(default="退款", max_length=30, description="补偿方式 (退款/代金券/现金赔偿)")
    user_id: Optional[str] = Field(default=None, description="可选申请人账号或工号")

    @field_validator("amount")
    @classmethod
    def _validate_refund_amount(cls, v: float) -> float:
        val = float(v)
        if not math.isfinite(val) or val <= 0:
            raise ValueError("amount 必须为大于 0 的有限数值")
        return round(val, 2)

    @field_validator("compensation_type")
    @classmethod
    def _validate_comp_type(cls, v: str) -> str:
        raw = str(v or "退款").strip()
        norm = _COMPENSATION_TYPE_ALIASES.get(raw.lower()) or _COMPENSATION_TYPE_ALIASES.get(raw)
        if norm is None:
            raise ValueError("compensation_type 必须为 退款 / 代金券 / 现金赔偿 之一")
        return norm


DEFAULT_TOOL_ARGS_SCHEMAS: Dict[str, Type[BaseModel]] = {
    "query_employee": QueryEmployeeArgs,
    "query_inventory": QueryInventoryArgs,
    "create_ticket": CreateTicketArgs,
    "create_purchase": CreatePurchaseArgs,
    "send_email": SendEmailArgs,
    "search_knowledge_base": SearchKnowledgeBaseArgs,
    "grant_system_permission": GrantSystemPermissionArgs,
    "submit_reimbursement": SubmitReimbursementArgs,
    "apply_leave": ApplyLeaveArgs,
    "apply_attendance_correction": ApplyAttendanceCorrectionArgs,
    "apply_hr_workflow": ApplyHrWorkflowArgs,
    "request_it_asset": RequestItAssetArgs,
    "apply_finance_special_request": ApplyFinanceSpecialRequestArgs,
    "submit_procurement_service": SubmitProcurementServiceArgs,
    "submit_security_compliance": SubmitSecurityComplianceArgs,
    "apply_customer_refund": ApplyCustomerRefundArgs,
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
        risk_level: str = "read",
        required_roles: Sequence[str] = (),
        approval_policy: Optional[ApprovalPolicy] = None,
        domain: str = "",
        examples: Sequence[str] = (),
    ):
        """
        Registers a tool function into the registry.
        Can be used as a function or decorator `@registry.register`.
        """
        norm_risk = str(risk_level or "read").strip().lower()
        if norm_risk not in VALID_RISK_LEVELS:
            raise ValueError(
                f"Invalid risk_level '{risk_level}'. Must be one of {VALID_RISK_LEVELS}."
            )
        if approval_policy is not None and not isinstance(approval_policy, ApprovalPolicy):
            raise TypeError("approval_policy must be an ApprovalPolicy instance or None.")
        roles_tuple: Tuple[str, ...] = tuple(
            str(r).strip().lower() for r in (required_roles or ()) if str(r).strip()
        )
        examples_tuple: Tuple[str, ...] = tuple(
            str(ex).strip() for ex in (examples or ()) if str(ex).strip()
        )
        norm_domain = str(domain or "").strip().lower()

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
                "risk_level": norm_risk,
                "required_roles": roles_tuple,
                "approval_policy": approval_policy,
                "domain": norm_domain,
                "examples": examples_tuple,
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

    def list_tool_names(self) -> List[str]:
        """Returns all registered tool names sorted alphabetically."""
        return sorted(self._tools.keys())

    def get_tool_meta(self, name: str) -> Optional[Dict[str, Any]]:
        """Returns declarative metadata for a registered tool, or None if missing."""
        info = self._tools.get(name)
        if not info:
            return None
        return {
            "name": info["name"],
            "description": info["description"],
            "parameters": dict(info.get("parameters") or {}),
            "risk_level": info.get("risk_level", "read"),
            "required_roles": tuple(info.get("required_roles") or ()),
            "approval_policy": info.get("approval_policy"),
            "domain": info.get("domain", ""),
            "examples": tuple(info.get("examples") or ()),
        }

    def get_openai_tools(self, names: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        """
        Exports registered tools in standard OpenAI / Qwen function calling format
        (deterministically sorted by tool_name for Prefix Cache byte-stability).
        When `names` is provided, only matching registered tools are exported.
        """
        if names is None:
            selected_names = sorted(self._tools.keys())
        else:
            allowed = {str(n).strip() for n in names if str(n).strip()}
            selected_names = sorted(t for t in self._tools.keys() if t in allowed)

        tools_list = []
        for tool_name in selected_names:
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
    risk_level: str = "read",
    required_roles: Sequence[str] = (),
    approval_policy: Optional[ApprovalPolicy] = None,
    domain: str = "",
    examples: Sequence[str] = (),
):
    """Global decorator for registering tool functions."""
    return registry.register(
        func,
        name=name,
        description=description,
        parameters=parameters,
        args_schema=args_schema,
        async_func=async_func,
        risk_level=risk_level,
        required_roles=required_roles,
        approval_policy=approval_policy,
        domain=domain,
        examples=examples,
    )

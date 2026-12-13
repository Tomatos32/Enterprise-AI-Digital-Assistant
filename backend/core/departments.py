"""Canonical 6-Department Registry, Ticket Types, Status Labels & SLA Metadata."""

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple, overload


CANONICAL_DEPARTMENTS: Dict[str, Dict[str, Any]] = {
    "IT": {
        "code": "IT",
        "name": "IT运维部",
        "regulation_domain": "03_IT",
        "regulation_title": "IT运维与资产借用指南",
        "default_manager_username": "mgr_it",
        "default_manager_name": "张伟",
    },
    "HR": {
        "code": "HR",
        "name": "行政人事部",
        "regulation_domain": "01_HR",
        "regulation_title": "员工手册与考勤休假制度",
        "default_manager_username": "mgr_hr",
        "default_manager_name": "赵敏",
    },
    "PROCUREMENT": {
        "code": "PROCUREMENT",
        "name": "采购管理部",
        "regulation_domain": "02_PROCUREMENT",
        "regulation_title": "企业采购与固定资产管理制度",
        "default_manager_username": "manager",
        "default_manager_name": "陈志远",
    },
    "FINANCE": {
        "code": "FINANCE",
        "name": "财务部",
        "regulation_domain": "04_FINANCE",
        "regulation_title": "差旅费用与财务报销标准",
        "default_manager_username": "mgr_finance",
        "default_manager_name": "陈明",
    },
    "SECURITY": {
        "code": "SECURITY",
        "name": "信息安全与合规部",
        "regulation_domain": "05_SECURITY",
        "regulation_title": "信息安全与保密合规管理制度",
        "default_manager_username": "mgr_security",
        "default_manager_name": "陆沉",
    },
    "CS": {
        "code": "CS",
        "name": "客户服务部",
        "regulation_domain": "06_CS",
        "regulation_title": "客户服务与售后升级规范",
        "default_manager_username": "mgr_cs",
        "default_manager_name": "苏晴",
    },
}


DEPARTMENT_ALIASES: Dict[str, str] = {
    # IT
    "IT": "IT",
    "IT运维部": "IT",
    "IT 系统管理部": "IT",
    "IT系统管理部": "IT",
    "运维部": "IT",
    "信息技术部": "IT",
    "信息部": "IT",
    "TECH": "IT",
    "OPS": "IT",
    "03_IT": "IT",
    # HR
    "HR": "HR",
    "HR部": "HR",
    "行政人事部": "HR",
    "人力资源部": "HR",
    "行政后勤部": "HR",
    "行政部": "HR",
    "人事部": "HR",
    "人力部": "HR",
    "01_HR": "HR",
    # PROCUREMENT
    "PROCUREMENT": "PROCUREMENT",
    "PROC": "PROCUREMENT",
    "采购部": "PROCUREMENT",
    "采购管理部": "PROCUREMENT",
    "供应链部": "PROCUREMENT",
    "资产管理部": "PROCUREMENT",
    "02_PROCUREMENT": "PROCUREMENT",
    # FINANCE
    "FINANCE": "FINANCE",
    "FIN": "FINANCE",
    "财务部": "FINANCE",
    "财务管理部": "FINANCE",
    "资金部": "FINANCE",
    "会计部": "FINANCE",
    "04_FINANCE": "FINANCE",
    # SECURITY
    "SECURITY": "SECURITY",
    "SEC": "SECURITY",
    "INFOSEC": "SECURITY",
    "安全部": "SECURITY",
    "信息安全部": "SECURITY",
    "安全合规部": "SECURITY",
    "信息安全与合规部": "SECURITY",
    "合规部": "SECURITY",
    "05_SECURITY": "SECURITY",
    # CS
    "CS": "CS",
    "CUSTOMER_SERVICE": "CS",
    "SUPPORT": "CS",
    "客服部": "CS",
    "客户服务部": "CS",
    "售后部": "CS",
    "客诉部": "CS",
    "06_CS": "CS",
}


USER_DEPARTMENT_ALIASES: Dict[str, str] = {
    "RD": "RD",
    "R&D": "RD",
    "研发部": "RD",
    "产品研发部": "RD",
    "ENGINEERING": "RD",
}


TICKET_TYPE_REGISTRY: Dict[str, Dict[str, Any]] = {
    "ASSET_LOAN": {
        "code": "ASSET_LOAN",
        "label": "设备借用",
        "default_department": "IT",
        "requires_approval": True,
        "description": "备用机、办公电脑及外设临时借用申请，需目标部门主管审批",
    },
    "REPAIR": {
        "code": "REPAIR",
        "label": "故障报修",
        "default_department": "IT",
        "requires_approval": False,
        "description": "网络故障、设备损坏、系统报错等技术报障受理",
    },
    "HR_SERVICE": {
        "code": "HR_SERVICE",
        "label": "行政人事",
        "default_department": "HR",
        "requires_approval": False,
        "description": "考勤修正、在职证明、工牌门禁及行政后勤服务",
    },
    "FINANCE_REQUEST": {
        "code": "FINANCE_REQUEST",
        "label": "财务特批",
        "default_department": "FINANCE",
        "requires_approval": True,
        "description": "差旅超标住宿、预算调整及专项付款特批，需财务主管审批",
    },
    "SECURITY_REVIEW": {
        "code": "SECURITY_REVIEW",
        "label": "安全合规",
        "default_department": "SECURITY",
        "requires_approval": True,
        "description": "数据导出、高危权限、开源商用审查及安全隐患报备，需安全主管审批",
    },
    "CS_SUPPORT": {
        "code": "CS_SUPPORT",
        "label": "客户售后",
        "default_department": "CS",
        "requires_approval": False,
        "description": "VIP客诉升级、退款补偿协同及客户交付保障",
    },
    "PROCUREMENT_SERVICE": {
        "code": "PROCUREMENT_SERVICE",
        "label": "采购验收",
        "default_department": "PROCUREMENT",
        "requires_approval": True,
        "description": "到货验收、供应商准入及固定资产入库协同，需采购主管审批",
    },
    "GENERAL": {
        "code": "GENERAL",
        "label": "通用工单",
        "default_department": "IT",
        "requires_approval": False,
        "description": "常规跨部门业务协同与支持工单",
    },
}


TICKET_STATUS_LABELS: Dict[str, str] = {
    "PENDING_APPROVAL": "待审批",
    "OPEN": "待受理",
    "APPROVED": "已批准",
    "REJECTED": "已驳回",
    "IN_PROGRESS": "处理中",
    "RESOLVED": "已解决",
    "CLOSED": "已关闭",
    "REOPENED": "已重开",
    "CANCELLED": "已取消",
    "DONE": "已完成",
    "COMPLETED": "已完成",
}


TICKET_SLA_METRICS: Dict[str, Dict[str, str]] = {
    "P0": {"response_sla": "< 5 分钟", "resolution_sla": "< 30 分钟", "action": "触发 PagerDuty 电话告警与 CTO 通报"},
    "P1": {"response_sla": "< 15 分钟", "resolution_sla": "< 2 小时", "action": "发送 P1 紧急邮件通报运维经理"},
    "P2": {"response_sla": "< 1 小时", "resolution_sla": "< 8 小时", "action": "分配至值班工程师工单池"},
    "P3": {"response_sla": "< 4 小时", "resolution_sla": "< 24 小时", "action": "标准工单队列处理"},
    "P4": {"response_sla": "< 8 小时", "resolution_sla": "< 48 小时", "action": "日常工单队列处理"},
}


TICKET_SLA_DURATIONS: Dict[str, Dict[str, int]] = {
    "P0": {"response": 300, "resolve": 1800},
    "P1": {"response": 900, "resolve": 7200},
    "P2": {"response": 3600, "resolve": 28800},
    "P3": {"response": 14400, "resolve": 86400},
    "P4": {"response": 28800, "resolve": 172800},
}

_SLA_COMPLETED_STATUSES = {"RESOLVED", "CLOSED", "REJECTED", "DONE", "COMPLETED"}
_SLA_RESOLVED_COMPLETION_STATUSES = {"RESOLVED", "CLOSED", "DONE", "COMPLETED"}
_SLA_RESOLVE_STAGE_STATUSES = {"IN_PROGRESS", "REOPENED"}


_DEPARTMENT_TO_DEFAULT_TYPE: Dict[str, str] = {
    "IT": "GENERAL",
    "HR": "HR_SERVICE",
    "PROCUREMENT": "PROCUREMENT_SERVICE",
    "FINANCE": "FINANCE_REQUEST",
    "SECURITY": "SECURITY_REVIEW",
    "CS": "CS_SUPPORT",
}


def normalize_department_code(raw: Optional[str], default: str = "IT") -> str:
    """Normalizes any department name, code, or regulation domain to one of the 6 canonical codes."""
    fallback = default.strip().upper() if default and default.strip().upper() in CANONICAL_DEPARTMENTS else "IT"
    if not raw:
        return fallback
    cleaned = str(raw).strip()
    if not cleaned:
        return fallback

    upper = cleaned.upper()
    if upper in CANONICAL_DEPARTMENTS:
        return upper
    if cleaned in DEPARTMENT_ALIASES:
        return DEPARTMENT_ALIASES[cleaned]
    if upper in DEPARTMENT_ALIASES:
        return DEPARTMENT_ALIASES[upper]

    # Substring fallback for longer department strings
    low = cleaned.lower()
    if any(k in low for k in ("安全", "合规", "security", "infosec", "05_security")):
        return "SECURITY"
    if any(k in low for k in ("财务", "报销", "预算", "finance", "04_finance")):
        return "FINANCE"
    if any(k in low for k in ("采购", "供应链", "procurement", "02_procurement")):
        return "PROCUREMENT"
    if any(k in low for k in ("客服", "客户服务", "售后", "客诉", "06_cs")):
        return "CS"
    if any(k in low for k in ("人事", "人力", "行政", "hr", "01_hr")):
        return "HR"
    if any(k in low for k in ("it", "运维", "系统管理", "03_it")):
        return "IT"

    return fallback


def resolve_user_department_code(raw: Optional[str], default: str = "IT") -> str:
    """Resolves user organization department code (supports RD alongside the 6 ticket departments)."""
    if not raw:
        return normalize_department_code(raw, default=default)
    cleaned = str(raw).strip()
    upper = cleaned.upper()
    if cleaned in USER_DEPARTMENT_ALIASES:
        return USER_DEPARTMENT_ALIASES[cleaned]
    if upper in USER_DEPARTMENT_ALIASES:
        return USER_DEPARTMENT_ALIASES[upper]
    if "研发" in cleaned or "engineering" in cleaned.lower():
        return "RD"
    return normalize_department_code(cleaned, default=default)


def get_department_meta(code: Optional[str]) -> Dict[str, Any]:
    """Returns canonical department metadata dictionary."""
    canonical = normalize_department_code(code)
    return dict(CANONICAL_DEPARTMENTS[canonical])


def get_department_name(code: Optional[str]) -> str:
    """Returns canonical Chinese department name for a department code or alias."""
    canonical = normalize_department_code(code)
    return str(CANONICAL_DEPARTMENTS[canonical]["name"])


def normalize_ticket_type(raw: Optional[str], department: Optional[str] = None) -> str:
    """Normalizes ticket type string or falls back cleanly to department default."""
    if raw:
        upper = str(raw).strip().upper()
        if upper in TICKET_TYPE_REGISTRY:
            return upper
    if department:
        dept = normalize_department_code(department)
        return _DEPARTMENT_TO_DEFAULT_TYPE.get(dept, "GENERAL")
    return "GENERAL"


def get_ticket_type_meta(ticket_type: Optional[str]) -> Dict[str, Any]:
    """Returns metadata dict for a canonical ticket type."""
    canonical = normalize_ticket_type(ticket_type)
    return dict(TICKET_TYPE_REGISTRY[canonical])


def default_requires_approval(ticket_type: Optional[str]) -> bool:
    """Returns whether the given ticket type requires supervisor approval by default."""
    meta = get_ticket_type_meta(ticket_type)
    return bool(meta.get("requires_approval", False))


def list_departments_meta() -> List[Dict[str, Any]]:
    """Returns ordered list of all 6 canonical departments with metadata."""
    return [dict(item) for item in CANONICAL_DEPARTMENTS.values()]


def list_ticket_types_meta() -> List[Dict[str, Any]]:
    """Returns ordered list of all canonical ticket types with metadata."""
    return [dict(item) for item in TICKET_TYPE_REGISTRY.values()]


def resolve_ticket_creation_fields(
    priority: Optional[str] = "P3",
    department: Optional[str] = "IT",
    ticket_type: Optional[str] = "GENERAL",
    requires_approval: Optional[bool] = None,
) -> Tuple[str, str, str, bool, str, Dict[str, str]]:
    """Computes normalized priority, department, ticket_type, requires_approval, initial status & SLA."""
    p_code = (priority or "P3").strip().upper()
    if p_code not in TICKET_SLA_METRICS:
        p_code = "P3"

    dept_code = normalize_department_code(department, default="IT")
    t_type = normalize_ticket_type(ticket_type, department=dept_code)
    req_app = bool(requires_approval) if requires_approval is not None else default_requires_approval(t_type)
    initial_status = "PENDING_APPROVAL" if req_app else "OPEN"
    sla = TICKET_SLA_METRICS[p_code]
    return p_code, dept_code, t_type, req_app, initial_status, sla


def build_initial_workflow_logs(
    initial_status: str,
    department_code: str,
    ticket_type: str,
    actor_username: Optional[str] = None,
    actor_name: Optional[str] = None,
    actor_role: str = "employee",
    created_at: Optional[datetime] = None,
) -> str:
    """Builds JSON-serialized initial workflow_logs array for newly created tickets."""
    ts = (created_at or datetime.utcnow()).strftime("%Y-%m-%d %H:%M:%S")
    type_label = get_ticket_type_meta(ticket_type)["label"]
    dept_name = get_department_name(department_code)
    logs = [
        {
            "action": "create",
            "from_status": None,
            "to_status": initial_status,
            "actor_username": actor_username or "system",
            "actor_name": actor_name or "企业员工",
            "actor_role": actor_role or "employee",
            "comment": f"发起{type_label}工单（归口：{dept_name}）",
            "timestamp": ts,
        }
    ]
    return json.dumps(logs, ensure_ascii=False)


def get_ticket_sla_durations(priority: Optional[str] = "P3") -> Dict[str, int]:
    """Returns SLA response and resolve durations in seconds for a priority (fallback P3)."""
    p_code = str(priority or "P3").strip().upper()
    if p_code not in TICKET_SLA_DURATIONS:
        p_code = "P3"
    return dict(TICKET_SLA_DURATIONS[p_code])


def _ensure_utc_datetime(dt: datetime) -> datetime:
    """Treats naive datetimes as UTC and converts aware datetimes to UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@overload
def format_utc_iso(dt: datetime) -> str: ...


@overload
def format_utc_iso(dt: None) -> None: ...


@overload
def format_utc_iso(dt: Optional[datetime]) -> Optional[str]: ...


def format_utc_iso(dt: Optional[datetime]) -> Optional[str]:
    """Formats a datetime as UTC ISO-8601 with trailing Z, eliminating local timezone skew."""
    if dt is None:
        return None
    return _ensure_utc_datetime(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def compute_ticket_sla_fields(
    priority: Optional[str],
    status: Optional[str],
    created_at: Optional[datetime],
    started_at: Optional[datetime] = None,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Computes standardized UTC Z SLA deadlines, active stage, total seconds, and overdue flag."""
    now_dt = _ensure_utc_datetime(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    created_dt = _ensure_utc_datetime(created_at) if created_at is not None else now_dt
    started_dt = _ensure_utc_datetime(started_at) if started_at is not None else None

    durations = get_ticket_sla_durations(priority)
    response_seconds = durations["response"]
    resolve_seconds = durations["resolve"]

    response_deadline_dt = created_dt + timedelta(seconds=response_seconds)
    resolve_base_dt = started_dt if started_dt is not None else created_dt
    resolve_deadline_dt = resolve_base_dt + timedelta(seconds=resolve_seconds)

    status_upper = str(status or "OPEN").strip().upper() or "OPEN"

    if status_upper == "CANCELLED":
        sla_stage = "cancelled"
        sla_is_overdue = False
        sla_total_seconds = resolve_seconds if started_dt is not None else response_seconds
    elif status_upper in _SLA_COMPLETED_STATUSES:
        sla_stage = "completed"
        sla_is_overdue = False
        sla_total_seconds = (
            resolve_seconds
            if (started_dt is not None or status_upper in _SLA_RESOLVED_COMPLETION_STATUSES)
            else response_seconds
        )
    elif status_upper in _SLA_RESOLVE_STAGE_STATUSES:
        sla_stage = "resolve"
        sla_total_seconds = resolve_seconds
        sla_is_overdue = now_dt > resolve_deadline_dt
    else:
        sla_stage = "response"
        sla_total_seconds = response_seconds
        sla_is_overdue = now_dt > response_deadline_dt

    return {
        "sla_response_deadline": format_utc_iso(response_deadline_dt),
        "sla_resolve_deadline": format_utc_iso(resolve_deadline_dt),
        "sla_server_now": format_utc_iso(now_dt),
        "sla_total_seconds": sla_total_seconds,
        "sla_response_total_seconds": response_seconds,
        "sla_resolve_total_seconds": resolve_seconds,
        "sla_stage": sla_stage,
        "sla_is_overdue": sla_is_overdue,
    }

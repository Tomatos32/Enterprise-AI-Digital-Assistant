"""Service Ticket Creation Tool Implementation with Unified Adapter Delegation."""

from typing import Any, Dict, Optional
from backend.tools.registry import register_tool
from backend.adapters.factory import get_oa_adapter


async def acreate_ticket(
    title: str,
    description: str,
    priority: str = "P3",
    department: str = "IT",
    ticket_type: str = "GENERAL",
    requires_approval: Optional[bool] = None,
    applicant_username: Optional[str] = None,
    applicant_name: Optional[str] = None,
    applicant_department: Optional[str] = None,
) -> Dict[str, Any]:
    """Asynchronously creates a new service ticket via Unified OA Adapter."""
    adapter = get_oa_adapter()
    return await adapter.acreate_ticket(
        title=title,
        description=description,
        priority=priority,
        department=department,
        ticket_type=ticket_type,
        requires_approval=requires_approval,
        applicant_username=applicant_username,
        applicant_name=applicant_name,
        applicant_department=applicant_department,
    )


@register_tool(
    name="create_ticket",
    description="提交企业服务与协同工单（支持 IT 运维报修/设备借用、行政人事、采购验收、财务特批、安全合规、客户售后六大部门），并返回工单编号、流转状态及 SLA 服务响应承诺",
    parameters={
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "工单简短标题 (例如: 核心网络瘫痪, 备用机借用申请)"},
            "description": {"type": "string", "description": "工单详细故障、借用或业务需求描述"},
            "priority": {"type": "string", "description": "故障等级 (P0 灾难, P1 紧急, P2 重要, P3 一般, P4 咨询), 默认为 P3"},
            "department": {"type": "string", "description": "受理部门 (IT/HR/PROCUREMENT/FINANCE/SECURITY/CS), 默认为 IT"},
            "ticket_type": {"type": "string", "description": "工单类型 (ASSET_LOAN/REPAIR/HR_SERVICE/FINANCE_REQUEST/SECURITY_REVIEW/CS_SUPPORT/PROCUREMENT_SERVICE/GENERAL)"},
            "requires_approval": {"type": "boolean", "description": "是否需部门主管审批流转"},
            "applicant_username": {"type": "string", "description": "申请人账号"},
            "applicant_name": {"type": "string", "description": "申请人姓名"},
            "applicant_department": {"type": "string", "description": "申请人所属部门"},
        },
        "required": ["title", "description"]
    },
    async_func=acreate_ticket,
)
def create_ticket(
    title: str,
    description: str,
    priority: str = "P3",
    department: str = "IT",
    ticket_type: str = "GENERAL",
    requires_approval: Optional[bool] = None,
    applicant_username: Optional[str] = None,
    applicant_name: Optional[str] = None,
    applicant_department: Optional[str] = None,
) -> Dict[str, Any]:
    """Creates a new service ticket via Unified OA Adapter."""
    adapter = get_oa_adapter()
    return adapter.create_ticket(
        title=title,
        description=description,
        priority=priority,
        department=department,
        ticket_type=ticket_type,
        requires_approval=requires_approval,
        applicant_username=applicant_username,
        applicant_name=applicant_name,
        applicant_department=applicant_department,
    )

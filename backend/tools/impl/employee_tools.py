"""Employee Query Tool Implementation with Unified Adapter Delegation."""

from typing import Optional, Dict, Any
from backend.tools.registry import register_tool
from backend.adapters.factory import get_hr_adapter


async def aquery_employee(name: str, department: Optional[str] = None) -> Dict[str, Any]:
    """Asynchronously queries employee records via Unified HR Adapter."""
    adapter = get_hr_adapter()
    return await adapter.aget_employee(id_or_name=name, department=department)


@register_tool(
    name="query_employee",
    description="查询企业员工基本信息、所属部门、职级及联系方式",
    parameters={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "员工姓名 (例如: 张伟, 李娜)"},
            "department": {"type": "string", "description": "可选部门过滤 (例如: IT运维部, 研发部)"}
        },
        "required": ["name"]
    },
    async_func=aquery_employee,
    risk_level="read",
    required_roles=(),
    domain="hr",
    examples=(
        "帮我查一下研发部李娜的邮箱和工号",
        "查询员工张伟的联系方式和所在部门",
        "请问公司叫王强的同事在哪个部门工作？",
        "帮我查一下财务部陈芳的分机号",
        "找一下产品组赵敏的手机号，我有急事沟通",
    ),
)
def query_employee(name: str, department: Optional[str] = None) -> Dict[str, Any]:
    """Queries employee records via Unified HR Adapter with seamless Mock/Prod switching."""
    adapter = get_hr_adapter()
    return adapter.get_employee(id_or_name=name, department=department)

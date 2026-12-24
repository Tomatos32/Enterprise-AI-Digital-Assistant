"""Purchase Request Tool Implementation with Unified Adapter Delegation."""

from typing import Dict, Any
from backend.tools.registry import APPROVAL_THRESHOLD_RMB, ApprovalPolicy, register_tool
from backend.adapters.factory import get_erp_adapter


async def acreate_purchase(
    item_name: str,
    quantity: int,
    unit_price: float,
    department: str,
    reason: str = "办公设备采购",
) -> Dict[str, Any]:
    """Asynchronously creates a procurement purchase order via Unified ERP Adapter."""
    adapter = get_erp_adapter()
    return await adapter.acreate_purchase(
        item_name=item_name,
        quantity=quantity,
        unit_price=unit_price,
        department=department,
        reason=reason,
    )


@register_tool(
    name="create_purchase",
    description="提交企业采购申请单，计算总金额并自动匹配四级金额审批门禁与比价/招投标合规要求",
    parameters={
        "type": "object",
        "properties": {
            "item_name": {"type": "string", "description": "采购物品/服务名称 (例如: MacBook Pro, 显示器)"},
            "quantity": {"type": "integer", "description": "采购数量 (必须大于 0)"},
            "unit_price": {"type": "number", "description": "预估单价 (单位: 元 RMB)"},
            "department": {"type": "string", "description": "申请部门 (例如: IT运维部, 研发部)"},
            "reason": {"type": "string", "description": "采购申请事由说明"}
        },
        "required": ["item_name", "quantity", "unit_price", "department"]
    },
    async_func=acreate_purchase,
    approval_policy=ApprovalPolicy(
        field="total_price",
        op=">",
        threshold=APPROVAL_THRESHOLD_RMB,
        route="approval",
    ),
    risk_level="write",
    required_roles=(),
    domain="procurement",
    examples=(
        "帮研发部申请采购2台机械键盘，单价450元，日常编码使用",
        "采购一台供暖器用于办公室，单价800元，行政部申请",
        "帮我买个无线鼠标垫和扩展坞，大概200元，研发部用",
        "采购白板笔3盒，单价35元，行政部",
        "研发部要采购3个HDMI转接线，单价60元",
    ),
)
def create_purchase(
    item_name: str,
    quantity: int,
    unit_price: float,
    department: str,
    reason: str = "办公设备采购"
) -> Dict[str, Any]:
    """Creates a procurement purchase order via Unified ERP Adapter."""
    adapter = get_erp_adapter()
    return adapter.create_purchase(
        item_name=item_name,
        quantity=quantity,
        unit_price=unit_price,
        department=department,
        reason=reason
    )

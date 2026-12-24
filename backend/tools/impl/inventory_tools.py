"""Equipment Inventory Query Tool Implementation with Unified Adapter Delegation."""

from typing import Optional, Dict, Any
from backend.tools.registry import register_tool
from backend.adapters.factory import get_erp_adapter


async def aquery_inventory(item_name: str, category: Optional[str] = None) -> Dict[str, Any]:
    """Asynchronously queries equipment inventory stock via Unified ERP Adapter."""
    adapter = get_erp_adapter()
    return await adapter.aget_inventory(item_name=item_name, category=category)


@register_tool(
    name="query_inventory",
    description="查询办公设备及 IT 资产的规格、单价、库存数量及保管部门",
    parameters={
        "type": "object",
        "properties": {
            "item_name": {"type": "string", "description": "设备名称 (例如: MacBook, 显示器, 办公椅)"},
            "category": {"type": "string", "description": "可选类别或保管部门"}
        },
        "required": ["item_name"]
    },
    async_func=aquery_inventory,
    risk_level="read",
    required_roles=(),
    domain="it",
    examples=(
        "帮我查一下库存里还有几台MacBook Pro笔记本电脑",
        "查询IT仓库中27寸显示器的当前库存数量",
        "仓库那边还有多余的无线键盘没？帮我查一下",
        "帮我查下办公椅的库存还剩多少把",
        "行政那儿还有备用的投影仪吗，帮我查下数量",
    ),
)
def query_inventory(item_name: str, category: Optional[str] = None) -> Dict[str, Any]:
    """Queries equipment inventory stock via Unified ERP Adapter."""
    adapter = get_erp_adapter()
    return adapter.get_inventory(item_name=item_name, category=category)

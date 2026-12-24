"""Email Notification Dispatch Tool Implementation."""

import asyncio
import random
from datetime import datetime
from typing import Dict, Any
from backend.tools.registry import register_tool


async def asend_email(to_email: str, subject: str, body: str) -> Dict[str, Any]:
    """Asynchronously simulates sending an email notification without blocking the event loop."""
    return await asyncio.to_thread(send_email, to_email=to_email, subject=subject, body=body)


@register_tool(
    name="send_email",
    description="发送电子邮件通知给员工、主管或外部供应商",
    parameters={
        "type": "object",
        "properties": {
            "to_email": {"type": "string", "description": "收件人邮箱地址 (例如: zhangwei@company.com)"},
            "subject": {"type": "string", "description": "邮件主题/标题"},
            "body": {"type": "string", "description": "邮件正文内容"}
        },
        "required": ["to_email", "subject", "body"]
    },
    async_func=asend_email,
    risk_level="destructive",
    required_roles=(),
    domain="common",
    examples=(
        "请给zhangwei@company.com发邮件，主题明天晨会通知，正文9点三楼开会",
        "帮我发送邮件给hr@company.com，主题入职资料确认，正文附件已上传",
        "给finance@company.com发封邮件，说明周五对账时间改成下午三点",
        "帮我发邮件给support@company.com，主题账户解锁，正文已提交工单",
        "请帮我发邮件通知张伟明天开会改到下午两点",
    ),
)
def send_email(to_email: str, subject: str, body: str) -> Dict[str, Any]:
    """Simulates sending an email notification."""
    if "@" not in to_email:
        return {
            "status": "ERROR",
            "message": f"无效的邮箱地址格式: '{to_email}'"
        }

    msg_num = random.randint(100000, 999999)
    message_id = f"MSG-EML-{msg_num}"

    return {
        "status": "SENT",
        "message_id": message_id,
        "to_email": to_email,
        "subject": subject,
        "body_preview": body[:100] + ("..." if len(body) > 100 else ""),
        "sent_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }

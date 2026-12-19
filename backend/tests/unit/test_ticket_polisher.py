"""Unit Tests for Non-Thinking LLM Ticket Polisher, Compliance Locks & POST /api/v1/tickets/polish."""

from __future__ import annotations

from datetime import date
import json
from typing import Any, Dict, List

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage
import pytest

from backend.core.config import settings
from backend.core.rbac import RoleEnum, UserPayload, get_current_user
from backend.main import app
from backend.tools.impl.cs_refund_tools import build_customer_refund_draft
from backend.tools.impl.finance_special_tools import build_finance_special_draft
from backend.tools.impl.hr_tools import (
    build_attendance_correction_draft,
    build_hr_workflow_draft,
    build_leave_ticket_draft,
)
from backend.tools.impl.it_asset_tools import build_it_asset_draft
from backend.tools.impl.procurement_service_tools import build_procurement_service_draft
from backend.tools.impl.security_compliance_tools import build_security_compliance_draft
from backend.tools.impl.ticket_tools import adistill_ticket_drafts
import backend.tools.impl.ticket_tools as ticket_tools_mod
import backend.tools.ticket_polisher as polisher_mod


class _DummyAsyncClient:
    def __init__(self) -> None:
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


class _MockPolisherLLM:
    def __init__(self, content: str, *, raise_exc: Exception | None = None) -> None:
        self.content = content
        self.raise_exc = raise_exc
        self.http_async_client = _DummyAsyncClient()
        self.calls: List[Dict[str, Any]] = []

    async def ainvoke(self, messages: Any, config: Dict[str, Any] | None = None) -> AIMessage:
        self.calls.append({"messages": messages, "config": config})
        if self.raise_exc is not None:
            raise self.raise_exc
        return AIMessage(content=self.content)


def _sample_all_8_domain_builders() -> Dict[str, Dict[str, Any]]:
    return {
        "apply_leave": build_leave_ticket_draft(
            leave_type="年假",
            days=2.0,
            start_date="2026-12-24",
            end_date="2026-12-25",
            reason="返乡探亲",
            today=date(2026, 12, 17),
        ),
        "apply_attendance_correction": build_attendance_correction_draft(
            correction_date="昨天",
            clock_type="上班打卡",
            reason="地铁故障",
            monthly_count=4,
            today=date(2026, 12, 17),
        ),
        "apply_hr_workflow": build_hr_workflow_draft(
            workflow_type="leave_cashout",
            details="未休年假3天折薪申报",
            target_period="2026年12月",
        ),
        "request_it_asset": build_it_asset_draft(
            operation="borrow",
            asset_name="测试机",
            reason="兼容测试",
            duration_days=7,
        ),
        "apply_finance_special_request": build_finance_special_draft(
            request_type="hospitality_pre_approval",
            amount=3200.0,
            reason="重点客户宴请",
            city_tier="二类",
            client_count=4,
            host_count=4,
        ),
        "submit_procurement_service": build_procurement_service_draft(
            service_type="three_way_matching",
            subject="PO-2026-01 付款",
            details="三单核验完成申请付款",
            po_number="PO-2026-01",
            amount=12000.0,
        ),
        "submit_security_compliance": build_security_compliance_draft(
            compliance_type="data_export_access",
            target_asset="核心财务库",
            details="季度审计数据核查",
            classification_level="绝密",
        ),
        "apply_customer_refund": build_customer_refund_draft(
            customer_name="星辰科技",
            amount=3000.0,
            reason="交付延迟补偿",
            order_no="ORD-2026-99",
        ),
    }


def test_all_8_domain_builders_structured_prose_and_dates():
    builders = _sample_all_8_domain_builders()
    assert len(builders) == 8
    for tool_name, built in builders.items():
        draft = built["draft"]
        assert draft["source_tool"] == tool_name
        assert "\n- " in draft["description"], tool_name
        assert "审批链路" in draft["description"] or "授权级别" in draft["description"]

    leave_desc = builders["apply_leave"]["draft"]["description"]
    assert "2026-12-24（下周四）至 2026-12-25（下周五），共 2 天" in leave_desc
    att_desc = builders["apply_attendance_correction"]["draft"]["description"]
    assert "2026-12-16（昨天）" in att_desc
    assert "超过每月 3 次上限" in att_desc


@pytest.mark.asyncio
async def test_apolish_domain_draft_happy_path_locks_metadata_and_cleans_client(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "openai")

    built = build_procurement_service_draft(
        service_type="three_way_matching",
        subject="PO-2026-01 付款",
        details="三单核验完成申请付款",
        po_number="PO-2026-01",
        amount=12000.0,
    )
    orig_draft = dict(built["draft"])
    polished_desc = (
        "申请人提交采购三方对账划款请求，关联单号 PO-2026-01，涉及金额 ￥12,000.00。\n"
        "- 审批链路：财务部三单核验 + 财务主管审批\n"
        "- 说明：已完成三单核验，请按制度安排划款。"
    )
    mock_llm = _MockPolisherLLM(
        json.dumps(
            {
                "title": "财务三方对账划款：PO-2026-01",
                "description": polished_desc,
                "department": "IT",
                "priority": "P0",
                "requires_approval": False,
            },
            ensure_ascii=False,
        )
    )
    monkeypatch.setattr(polisher_mod, "get_slot_extractor_llm", lambda **kwargs: mock_llm)

    out = await polisher_mod.apolish_domain_draft(
        built,
        source_tool="submit_procurement_service",
        raw_user_text="PO-2026-01 三单核验申请付款 12000元",
    )
    assert out["polish_source"] == "llm"
    assert out["draft"]["title"] == "财务三方对账划款：PO-2026-01"
    assert out["draft"]["description"] == polished_desc
    # Locked compliance metadata MUST ignore tampered department/priority/requires_approval
    for k in ("department", "ticket_type", "priority", "requires_approval", "source_tool", "draft_id"):
        assert out["draft"][k] == orig_draft[k], k
    assert mock_llm.http_async_client.closed is True
    cfg = mock_llm.calls[0]["config"]
    assert cfg["callbacks"] == []
    assert "internal_ticket_polish" in cfg["tags"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tamper_case, payload_str",
    [
        (
            "mutated_amount",
            json.dumps({"title": "商务招待事前申请（￥2,000.00）", "description": "申请金额 ￥2,000.00，审批链路：部门VP + 财务总监特批（超标/超比例复核），陪餐比例预警，200 元。"}, ensure_ascii=False),
        ),
        (
            "invented_date",
            json.dumps({"title": "商务招待事前申请（￥3,200.00）", "description": "申请金额 ￥3,200.00，日期 2026-12-30，审批链路：部门VP + 财务总监特批（超标/超比例复核），陪餐比例预警。"}, ensure_ascii=False),
        ),
        (
            "missing_approval_chain",
            json.dumps({"title": "商务招待事前申请（￥3,200.00）", "description": "申请金额 ￥3,200.00，陪餐比例预警。"}, ensure_ascii=False),
        ),
        (
            "think_tag",
            '<think>secret reasoning</think>{"title":"商务招待事前申请（￥3,200.00）","description":"申请金额 ￥3,200.00，陪餐比例预警，审批链路：部门VP + 财务总监特批（超标/超比例复核）。"}',
        ),
        (
            "emoji_injected",
            json.dumps({"title": "商务招待事前申请（￥3,200.00）", "description": "申请金额 ￥3,200.00，审批链路：部门VP + 财务总监特批（超标/超比例复核），陪餐比例预警。✅"}, ensure_ascii=False),
        ),
        (
            "prompt_leak",
            json.dumps({"title": "商务招待事前申请（￥3,200.00）", "description": "你是企业工单文字润色助手。申请金额 ￥3,200.00，审批链路：部门VP + 财务总监特批（超标/超比例复核），陪餐比例预警。"}, ensure_ascii=False),
        ),
        (
            "oversized_desc",
            json.dumps({"title": "商务招待事前申请（￥3,200.00）", "description": "测" * 2100}, ensure_ascii=False),
        ),
        ("malformed_json", "not json at all"),
    ],
)
async def test_apolish_domain_draft_rejects_tampering_and_falls_back(
    monkeypatch: pytest.MonkeyPatch,
    tamper_case: str,
    payload_str: str,
):
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "openai")
    built = build_finance_special_draft(
        request_type="hospitality_pre_approval",
        amount=3200.0,
        reason="重点客户宴请",
        city_tier="二类",
        client_count=4,
        host_count=4,
    )
    mock_llm = _MockPolisherLLM(payload_str)
    monkeypatch.setattr(polisher_mod, "get_slot_extractor_llm", lambda **kwargs: mock_llm)

    out = await polisher_mod.apolish_domain_draft(built, source_tool="apply_finance_special_request")
    assert out["polish_source"] == "local_fallback", tamper_case
    assert out["draft"]["description"] == built["draft"]["description"]
    assert mock_llm.http_async_client.closed is True


@pytest.mark.asyncio
async def test_polisher_compliance_missing_po_security_and_offline_fallback(monkeypatch: pytest.MonkeyPatch):
    # Offline mode skips LLM
    monkeypatch.setattr(settings, "LLM_PROVIDER", "local_fallback")
    sec_built = build_security_compliance_draft(
        compliance_type="data_export_access",
        target_asset="核心财务库",
        details="审计导出",
        classification_level="绝密",
    )
    out_off = await polisher_mod.apolish_domain_draft(sec_built, source_tool="submit_security_compliance")
    assert out_off["polish_source"] == "local_fallback"

    # Missing 绝密 / MFA / approval_chain rejected
    ok_sec, viol_sec = polisher_mod.verify_polished_compliance(
        sec_built["draft"]["title"],
        sec_built["draft"]["description"],
        "数据导出申请",
        "申请导出核心财务库。",
        built_meta=sec_built,
    )
    assert ok_sec is False
    assert any("绝密" in v for v in viol_sec)

    # Missing PO rejected
    proc_built = build_procurement_service_draft(
        service_type="three_way_matching",
        subject="PO-2026-01 付款",
        details="三单核验",
        po_number="PO-2026-01",
    )
    ok_po, viol_po = polisher_mod.verify_polished_compliance(
        proc_built["draft"]["title"],
        proc_built["draft"]["description"],
        "财务三方对账划款",
        "申请划款，审批链路：财务部三单核验 + 财务主管审批。",
        built_meta=proc_built,
    )
    assert ok_po is False
    assert any("PO-2026-01" in v for v in viol_po)

    # Mutated date rejected
    leave_built = build_leave_ticket_draft(
        leave_type="年假",
        days=2.0,
        start_date="2026-12-24",
        end_date="2026-12-25",
        today=date(2026, 12, 17),
    )
    ok_dt, viol_dt = polisher_mod.verify_polished_compliance(
        leave_built["draft"]["title"],
        leave_built["draft"]["description"],
        "年假申请（2天）",
        "申请于 2026-12-25 至 2026-12-26 休年假，共 2 天。",
        built_meta=leave_built,
    )
    assert ok_dt is False
    assert any("2026-12-24" in v or "invented_iso_date" in v for v in viol_dt)


@pytest.mark.asyncio
async def test_create_ticket_distiller_injects_calendar_anchor(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True)
    mock_llm = _MockPolisherLLM(
        json.dumps(
            {
                "drafts": [
                    {
                        "title": "工位网络故障报修",
                        "description": "工位无法连接内网，请 IT 运维排查处理。",
                        "department": "IT",
                        "ticket_type": "REPAIR",
                        "priority": "P2",
                    }
                ]
            },
            ensure_ascii=False,
        )
    )
    monkeypatch.setattr(ticket_tools_mod, "get_slot_extractor_llm", lambda **kwargs: mock_llm)
    res = await adistill_ticket_drafts(
        query="工位断网了，帮我建个报修工单",
        messages=[HumanMessage(content="工位断网了，帮我建个报修工单")],
    )
    assert res["extraction_method"] == "hybrid_llm"
    assert mock_llm.calls
    sys_content = str(mock_llm.calls[0]["messages"][0].content)
    assert "今日真实日历锚点：" in sys_content
    assert date.today().isoformat() in sys_content


def test_tickets_polish_rest_endpoint_auth_validation_and_modes(monkeypatch: pytest.MonkeyPatch):
    schema = app.openapi()
    assert "/api/v1/tickets/polish" in schema["paths"]
    assert "post" in schema["paths"]["/api/v1/tickets/polish"]
    assert len(schema["paths"]) >= 46

    client = TestClient(app)
    # 1. Unauthenticated -> 401
    r_unauth = client.post(
        "/api/v1/tickets/polish",
        json={"mode": "ticket_draft", "title": "测试", "description": "描述内容"},
    )
    assert r_unauth.status_code == 401

    def _fake_employee() -> UserPayload:
        return UserPayload(
            username="emp_rd",
            display_name="李娜",
            role=RoleEnum.EMPLOYEE,
            department="研发部",
            department_code="IT",
        )

    app.dependency_overrides[get_current_user] = _fake_employee
    try:
        # 2. Invalid mode -> 400
        r_bad_mode = client.post(
            "/api/v1/tickets/polish",
            json={"mode": "invalid_mode", "title": "t", "description": "d"},
        )
        assert r_bad_mode.status_code == 400

        # 3. Empty content -> 400
        r_empty_draft = client.post(
            "/api/v1/tickets/polish",
            json={"mode": "ticket_draft", "title": "   ", "description": ""},
        )
        assert r_empty_draft.status_code == 400

        r_empty_transfer = client.post(
            "/api/v1/tickets/polish",
            json={"mode": "transfer_reason", "reason": "  "},
        )
        assert r_empty_transfer.status_code == 400

        # 4. Offline local_fallback 200
        monkeypatch.setattr(settings, "LLM_PROVIDER", "local_fallback")
        r_fb = client.post(
            "/api/v1/tickets/polish",
            json={
                "mode": "ticket_draft",
                "title": "请下周四五年假",
                "description": "假期类型：年假；时段：2026-12-24 至 2026-12-25，共 2 天",
                "department": "HR",
                "ticket_type": "LEAVE_REQUEST",
                "priority": "P3",
            },
        )
        assert r_fb.status_code == 200
        d_fb = r_fb.json()
        assert d_fb["status"] == "SUCCESS"
        assert d_fb["polish_source"] == "local_fallback"
        assert d_fb["locked_facts_preserved"] is True
        assert "2026-12-24" in d_fb["description"] and "2026-12-25" in d_fb["description"]
        assert "department" not in d_fb and "requires_approval" not in d_fb

        # 5. Mocked LLM 200 for ticket_draft & transfer_reason
        monkeypatch.setattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True)
        monkeypatch.setattr(settings, "LLM_PROVIDER", "openai")
        llm_draft = _MockPolisherLLM(
            json.dumps(
                {
                    "title": "年假申请（2026-12-24 至 2026-12-25，共 2 天）",
                    "description": "申请于 2026-12-24 至 2026-12-25 休年假，共 2 天，请直属主管审批。",
                },
                ensure_ascii=False,
            )
        )
        monkeypatch.setattr(polisher_mod, "get_slot_extractor_llm", lambda **kwargs: llm_draft)
        r_llm = client.post(
            "/api/v1/tickets/polish",
            json={
                "mode": "ticket_draft",
                "title": "请下周四五年假",
                "description": "假期类型：年假；时段：2026-12-24 至 2026-12-25，共 2 天",
            },
        )
        assert r_llm.status_code == 200
        d_llm = r_llm.json()
        assert d_llm["polish_source"] == "llm"
        assert d_llm["changed"] is True
        assert d_llm["locked_facts_preserved"] is True

        llm_tr = _MockPolisherLLM(
            json.dumps({"reason": "该问题涉及办公网络故障，申请转交 IT 运维部跟进处理。"}, ensure_ascii=False)
        )
        monkeypatch.setattr(polisher_mod, "get_slot_extractor_llm", lambda **kwargs: llm_tr)
        r_tr = client.post(
            "/api/v1/tickets/polish",
            json={
                "mode": "transfer_reason",
                "reason": "转IT处理网络故障",
                "target_department": "IT",
            },
        )
        assert r_tr.status_code == 200
        d_tr = r_tr.json()
        assert d_tr["mode"] == "transfer_reason"
        assert d_tr["polish_source"] == "llm"
        assert "IT" in d_tr["reason"]
    finally:
        app.dependency_overrides.clear()
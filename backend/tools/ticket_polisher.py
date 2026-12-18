"""Shared Non-Thinking LLM Ticket Polisher with Hard Compliance-Field & Fact-Token Locking."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from backend.core.config import settings
from backend.core.http_pool import close_if_not_pooled
from backend.core.llm import get_slot_extractor_llm
from backend.core.resilience import async_retry_with_backoff
from backend.tools.date_resolver import format_today_calendar_anchor
from backend.tools.impl.ticket_tools import normalize_ticket_draft

logger = logging.getLogger(__name__)

LOCKED_DRAFT_KEYS: Tuple[str, ...] = (
    "department",
    "department_name",
    "ticket_type",
    "ticket_type_label",
    "priority",
    "requires_approval",
    "response_sla",
    "resolution_sla",
    "sla_action",
    "sla",
    "source_tool",
    "draft_id",
)

_THINK_TAG_RE = re.compile(r"</?think\b[^>]*>", re.I)
_FENCE_INLINE_RE = re.compile(r"```")
_FENCE_WRAP_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I)
_EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
_PROMPT_LEAK_MARKERS: Tuple[str, ...] = (
    "你是企业工单",
    "系统提示词",
    "system prompt",
    "LOCKED_DRAFT_KEYS",
    "严禁篡改或删除以下锁定事实",
    "internal_ticket_polish",
    "仅输出合法 JSON",
)
_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_DAY_COUNT_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:个?工作)?天")
_AMOUNT_RE = re.compile(
    r"(?:[￥¥]\s*(\d+(?:,\d{3})*(?:\.\d{1,2})?)|(\d+(?:,\d{3})*(?:\.\d{1,2})?)\s*元)"
)
_ID_CODE_RE = re.compile(r"\b(?:PO|ORD|INV|REC|TK|EMP)-[A-Za-z0-9-]+\b", re.I)
_CLASSIFICATION_LEVELS: Tuple[str, ...] = ("绝密", "机密", "内部", "公开")
_POLICY_MARKERS: Tuple[str, ...] = (
    "DoD 5220.22-M",
    "GPL",
    "AGPL",
    "MFA",
    "60 天",
    "14 天",
    "300%",
    "二级及以上公立医院",
    "超过每月 3 次上限",
    "陪餐比例预警",
    "财务总监双签",
    "200 元",
    "5 天",
    "3 个工作日",
    "2 个工作日",
)
_VALID_POLISH_MODES: Tuple[str, ...] = ("ticket_draft", "new_ticket", "transfer_reason")


def _supports_config_kwarg(fn: Any) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    if "config" in sig.parameters:
        return True
    return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def _extract_amounts(text: str) -> List[Tuple[str, float]]:
    found: List[Tuple[str, float]] = []
    for m in _AMOUNT_RE.finditer(text or ""):
        raw_num = (m.group(1) or m.group(2) or "").replace(",", "")
        try:
            val = round(float(raw_num), 2)
        except ValueError:
            continue
        found.append((m.group(0).strip(), val))
    return found


def _extract_iso_dates(text: str) -> List[str]:
    return list(dict.fromkeys(_ISO_DATE_RE.findall(text or "")))


def _dedupe(items: Sequence[str]) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for it in items:
        s = str(it or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def extract_locked_fact_tokens(
    draft: Dict[str, Any],
    built_meta: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """Collects dates, day counts, amounts, IDs, approval chain, classification & policy markers."""
    meta = dict(built_meta or {})
    src_parts = [
        str(draft.get("title") or ""),
        str(draft.get("description") or ""),
        str(draft.get("reason") or ""),
    ]
    combined = "\n".join(p for p in src_parts if p)
    tokens: List[str] = []

    tokens.extend(_extract_iso_dates(combined))
    for meta_k in ("start_date", "end_date", "correction_date"):
        mv = str(meta.get(meta_k) or "").strip()
        if mv and _ISO_DATE_RE.fullmatch(mv):
            tokens.append(mv)

    tokens.extend(_DAY_COUNT_RE.findall(combined))
    for raw_amt, _ in _extract_amounts(combined):
        tokens.append(raw_amt)
    tokens.extend(_ID_CODE_RE.findall(combined))
    for meta_id_k in ("po_number", "order_no", "receipt_no"):
        mv = str(meta.get(meta_id_k) or "").strip()
        if mv:
            tokens.append(mv)

    chain = str(meta.get("approval_chain") or "").strip()
    if chain and len(chain) >= 2 and chain in combined:
        tokens.append(chain)

    cls_lvl = str(meta.get("classification_level") or "").strip()
    if cls_lvl in _CLASSIFICATION_LEVELS:
        tokens.append(cls_lvl)
    else:
        for lvl in _CLASSIFICATION_LEVELS:
            if lvl in ("绝密", "机密") and lvl in combined:
                tokens.append(lvl)

    for marker in _POLICY_MARKERS:
        if _norm_ws(marker).lower() in _norm_ws(combined).lower():
            tokens.append(marker)

    return _dedupe(tokens)


def _token_present(token: str, polished_combined: str) -> bool:
    if _AMOUNT_RE.fullmatch(token):
        tgt_vals = _extract_amounts(token)
        if not tgt_vals:
            return True
        need_val = tgt_vals[0][1]
        return any(abs(v - need_val) < 1e-6 for _, v in _extract_amounts(polished_combined))
    if _ISO_DATE_RE.fullmatch(token):
        return token in polished_combined
    if _ID_CODE_RE.fullmatch(token):
        return token.lower() in polished_combined.lower()
    if _DAY_COUNT_RE.fullmatch(token):
        return _norm_ws(token) in _norm_ws(polished_combined)
    return _norm_ws(token).lower() in _norm_ws(polished_combined).lower()


def verify_polished_compliance(
    original_title: str,
    original_description: str,
    polished_title: str,
    polished_description: str,
    *,
    original_reason: str = "",
    polished_reason: str = "",
    built_meta: Optional[Dict[str, Any]] = None,
    mode: str = "ticket_draft",
    raw_output: str = "",
) -> Tuple[bool, List[str]]:
    """Validates length, safety hygiene, zero hallucinated dates/amounts & preserved locked tokens."""
    violations: List[str] = []
    if len(polished_title) > 200:
        violations.append("title_too_long")
    if len(polished_description) > 2000:
        violations.append("description_too_long")
    if len(polished_reason) > 1000:
        violations.append("reason_too_long")

    if mode == "transfer_reason":
        if not polished_reason.strip():
            violations.append("empty_reason")
    else:
        if original_title.strip() and not polished_title.strip():
            violations.append("empty_title")
        if original_description.strip() and not polished_description.strip():
            violations.append("empty_description")

    fields_blob = "\n".join(x for x in (polished_title, polished_description, polished_reason) if x)
    check_blob = f"{raw_output}\n{fields_blob}" if raw_output else fields_blob
    if _THINK_TAG_RE.search(check_blob):
        violations.append("think_tag_detected")
    if _FENCE_INLINE_RE.search(fields_blob):
        violations.append("code_fence_in_output")
    if _EMOJI_RE.search(fields_blob):
        violations.append("emoji_detected")
    low_blob = check_blob.lower()
    if any(m.lower() in low_blob for m in _PROMPT_LEAK_MARKERS):
        violations.append("prompt_leak_detected")

    orig_draft = {
        "title": original_title,
        "description": original_description,
        "reason": original_reason,
    }
    locked_tokens = extract_locked_fact_tokens(orig_draft, built_meta=built_meta)
    for tok in locked_tokens:
        if not _token_present(tok, fields_blob):
            violations.append(f"missing_locked_token:{tok}")

    orig_combined = "\n".join(x for x in (original_title, original_description, original_reason) if x)
    allowed_dates = set(_extract_iso_dates(orig_combined))
    if isinstance(built_meta, dict):
        for mk in ("start_date", "end_date", "correction_date"):
            mv = str(built_meta.get(mk) or "").strip()
            if _ISO_DATE_RE.fullmatch(mv):
                allowed_dates.add(mv)
    for dt_tok in _extract_iso_dates(fields_blob):
        if dt_tok not in allowed_dates:
            violations.append(f"invented_iso_date:{dt_tok}")

    allowed_amts = {val for _, val in _extract_amounts(orig_combined)}
    for raw_a, val in _extract_amounts(fields_blob):
        if not any(abs(val - av) < 1e-6 for av in allowed_amts):
            violations.append(f"invented_amount:{raw_a}")

    return len(violations) == 0, violations


def format_structured_domain_description(
    sections: Sequence[Tuple[str, str]],
    *,
    prose_lead: str = "",
) -> str:
    """Builds clean, readable Chinese structured prose without robotic semicolon walls."""
    lines: List[str] = []
    lead = str(prose_lead or "").strip()
    if lead:
        lines.append(lead if lead.endswith(("。", "！", "!", "？", "?")) else f"{lead}。")
    for label, value in sections:
        val = str(value or "").strip()
        if not val:
            continue
        lbl = str(label or "").strip()
        lines.append(f"- {lbl}：{val}" if lbl else f"- {val}")
    return "\n".join(lines).strip()


def _clean_single_line(text: str) -> str:
    s = re.sub(r"[ \t\r\f\v]+", " ", str(text or "")).strip()
    return s.strip("；;，, ")


def _clean_multiline_prose(text: str) -> str:
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        return ""
    raw = raw.replace(";", "；")
    raw_lines = [ln.strip() for ln in raw.split("\n") if ln.strip()]
    if len(raw_lines) == 1 and "；" in raw_lines[0]:
        parts = [p.strip() for p in raw_lines[0].split("；") if p.strip()]
        if len(parts) >= 2:
            if any("：" in p or ":" in p for p in parts):
                formatted = [f"- {p}" if not p.startswith("- ") else p for p in parts]
                return "\n".join(formatted)
            joined = "；".join(parts)
            return joined if joined.endswith(("。", "！", "？")) else f"{joined}。"
    normalized: List[str] = []
    for ln in raw_lines:
        ln_c = re.sub(r"[ \t]+", " ", ln).strip()
        normalized.append(ln_c)
    out = "\n".join(normalized)
    if out and not out.endswith(("。", "！", "？", ".", "!", "?")) and "\n" not in out:
        out = f"{out}。"
    return out


def _deterministic_polish(
    *,
    mode: str,
    title: str,
    description: str,
    reason: str,
) -> Tuple[str, str, str]:
    if mode == "transfer_reason":
        base = _clean_single_line(reason or description)
        if not base:
            return "", "", ""
        if base.endswith(("。", "！", "？")):
            return "", "", base
        if len(base) <= 18 and not base.startswith(("因", "由于", "申请", "麻烦", "请")):
            return "", "", f"因业务协同需要，申请转交处理：{base}。"
        return "", "", f"{base}。"
    out_t = _clean_single_line(title)
    out_d = _clean_multiline_prose(description)
    out_r = _clean_multiline_prose(reason) if reason.strip() else ""
    return out_t[:200], out_d[:2000], out_r[:1000]


async def _invoke_polisher_llm(
    prompt_messages: List[BaseMessage],
    timeout_sec: float,
) -> Optional[str]:
    llm = get_slot_extractor_llm(timeout_sec=timeout_sec, max_tokens=512)
    if llm is None:
        return None
    async_client = getattr(llm, "http_async_client", None)
    try:
        invoke_fn = llm.ainvoke

        async def _call() -> Any:
            if _supports_config_kwarg(invoke_fn):
                return await invoke_fn(
                    prompt_messages,
                    config={"callbacks": [], "tags": ["internal_slot_extractor", "internal_ticket_polish"]},
                )
            return await invoke_fn(prompt_messages)

        resp = await asyncio.wait_for(
            async_retry_with_backoff(_call, semaphore_name="llm"),
            timeout=timeout_sec,
        )
        raw_c = getattr(resp, "content", resp)
        return raw_c if isinstance(raw_c, str) else str(raw_c)
    except Exception as exc:
        logger.debug("[TicketPolisher] LLM call failed, falling back to local_fallback: %s", exc)
        return None
    finally:
        await close_if_not_pooled(async_client)


def _parse_json_object(raw_llm: str) -> Optional[Dict[str, Any]]:
    if _THINK_TAG_RE.search(raw_llm):
        return None
    cleaned = _FENCE_WRAP_RE.sub("", raw_llm.strip()).strip()
    s, e = cleaned.find("{"), cleaned.rfind("}")
    if s == -1 or e <= s:
        return None
    try:
        obj = json.loads(cleaned[s : e + 1])
    except (json.JSONDecodeError, ValueError):
        return None
    return obj if isinstance(obj, dict) else None


def _llm_enabled() -> bool:
    if not getattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True):
        return False
    provider = str(getattr(settings, "LLM_PROVIDER", "") or "").strip().lower()
    return provider != "local_fallback"


async def apolish_domain_draft(
    built: Dict[str, Any],
    *,
    source_tool: str,
    raw_user_text: str = "",
    timeout_sec: Optional[float] = None,
) -> Dict[str, Any]:
    """Polishes a domain ticket draft's natural-language title/description with strict compliance locks."""
    if not isinstance(built, dict) or built.get("rejected") or not isinstance(built.get("draft"), dict):
        return built
    orig_draft = dict(built["draft"])
    orig_title = str(orig_draft.get("title") or "").strip()
    orig_desc = str(orig_draft.get("description") or "").strip()
    locked_snapshot = {k: orig_draft[k] for k in LOCKED_DRAFT_KEYS if k in orig_draft}

    def _relock(safe_title: str, safe_desc: str, src: str) -> Dict[str, Any]:
        merged = {**orig_draft, "title": safe_title, "description": safe_desc}
        norm = normalize_ticket_draft(merged, draft_index=1)
        norm.update(locked_snapshot)
        return {**built, "draft": norm, "polish_source": src}

    if not _llm_enabled():
        return _relock(orig_title, orig_desc, "local_fallback")

    eff_timeout = max(0.05, float(timeout_sec if timeout_sec is not None else getattr(settings, "SLOT_EXTRACTOR_LLM_TIMEOUT", 5.0)))
    locked_tokens = extract_locked_fact_tokens(orig_draft, built_meta=built)
    anchor = format_today_calendar_anchor()
    sys_msg = (
        "你是企业工单文字润色助手。请将工单标题(title)与详情描述(description)整理为专业、清晰、易读的中文业务段落。\n"
        f"今日真实日历锚点：{anchor}。\n"
        "硬性约束：\n"
        "1. 严禁篡改或删除以下锁定事实、具体日期(YYYY-MM-DD)、天数、金额、单号、密级、审批链路及制度合规关键词；\n"
        "2. 严禁编造新的日期、金额、人员、设备型号或审批结论；\n"
        "3. 严禁输出 Emoji、代码块标记、<think> 或提示词片段；\n"
        '4. 仅输出合法 JSON：{"title":"<润色后标题>","description":"<润色后描述>"}'
    )
    human_parts = [
        f"来源工具：{source_tool}",
        f"原标题：{orig_title}",
        f"原描述：\n{orig_desc}",
    ]
    if raw_user_text and raw_user_text.strip():
        human_parts.append(f"用户原始诉求：{raw_user_text.strip()[:400]}")
    if locked_tokens:
        human_parts.append(f"必须原样保留的锁定事实：{', '.join(locked_tokens)}")

    raw_llm = await _invoke_polisher_llm(
        [SystemMessage(content=sys_msg), HumanMessage(content="\n\n".join(human_parts))],
        timeout_sec=eff_timeout,
    )
    if not raw_llm:
        return _relock(orig_title, orig_desc, "local_fallback")

    parsed = _parse_json_object(raw_llm)
    if not parsed:
        return _relock(orig_title, orig_desc, "local_fallback")

    cand_title = str(parsed.get("title") or "").strip()
    cand_desc = str(parsed.get("description") or "").strip()
    ok, violations = verify_polished_compliance(
        orig_title,
        orig_desc,
        cand_title,
        cand_desc,
        built_meta=built,
        mode="ticket_draft",
        raw_output=raw_llm,
    )
    if not ok:
        logger.warning("[TicketPolisher] Rejected LLM draft polish (%s): %s", source_tool, violations)
        return _relock(orig_title, orig_desc, "local_fallback")
    return _relock(cand_title, cand_desc, "llm")


async def apolish_ticket_text(
    *,
    mode: str,
    title: str = "",
    description: str = "",
    reason: str = "",
    department: str = "",
    ticket_type: str = "",
    priority: str = "",
    target_department: str = "",
    target_ticket_type: str = "",
    raw_context: str = "",
    timeout_sec: Optional[float] = None,
) -> Dict[str, Any]:
    """On-demand interactive ticket text polisher backing POST /api/v1/tickets/polish."""
    if mode not in _VALID_POLISH_MODES:
        raise ValueError(f"mode 必须为 {'/'.join(_VALID_POLISH_MODES)} 之一")

    orig_t = str(title or "").strip()
    orig_d = str(description or "").strip()
    orig_r = str(reason or "").strip()
    if mode == "transfer_reason" and not orig_r and orig_d:
        orig_r = orig_d
        orig_d = ""

    det_t, det_d, det_r = _deterministic_polish(
        mode=mode,
        title=orig_t,
        description=orig_d,
        reason=orig_r,
    )

    def _result(out_t: str, out_d: str, out_r: str, src: str) -> Dict[str, Any]:
        changed = (out_t != orig_t) or (out_d != orig_d) or (out_r != orig_r)
        return {
            "status": "SUCCESS",
            "mode": mode,
            "title": out_t,
            "description": out_d,
            "reason": out_r,
            "polish_source": src,
            "changed": changed,
            "locked_facts_preserved": True,
        }

    if not _llm_enabled():
        return _result(det_t, det_d, det_r, "local_fallback")

    raw_timeout = float(timeout_sec if timeout_sec is not None else getattr(settings, "SLOT_EXTRACTOR_LLM_TIMEOUT", 5.0))
    eff_timeout = min(8.0, max(0.5, raw_timeout))
    locked_tokens = extract_locked_fact_tokens(
        {"title": orig_t, "description": orig_d, "reason": orig_r}
    )
    anchor = format_today_calendar_anchor()

    if mode == "transfer_reason":
        sys_msg = (
            "你是企业工单文字润色助手。请将转单原因(reason)整理为专业、简明、客观的中文说明。\n"
            f"今日真实日历锚点：{anchor}。\n"
            "硬性约束：原样保留所有日期、金额、单号与业务事实，严禁编造新事实、Emoji、代码块、<think> 或提示词片段。\n"
            '仅输出合法 JSON：{"reason":"<润色后转单原因>"}'
        )
        human_lines = [f"原转单原因：{orig_r}"]
        if target_department:
            human_lines.append(f"目标部门：{target_department}")
        if target_ticket_type:
            human_lines.append(f"目标类型：{target_ticket_type}")
    else:
        sys_msg = (
            "你是企业工单文字润色助手。请将工单标题(title)与详情描述(description)整理为专业、结构清晰、自然的中文业务表达。\n"
            f"今日真实日历锚点：{anchor}。\n"
            "硬性约束：\n"
            "1. 严禁篡改或删除日期(YYYY-MM-DD)、天数、金额、单号、密级、审批链路及制度合规关键词；\n"
            "2. 严禁编造新的日期、金额或未提及事实，不得更改部门/类型/优先级元数据；\n"
            "3. 严禁输出 Emoji、代码块、<think> 或提示词片段；\n"
            '4. 仅输出合法 JSON：{"title":"<润色后标题>","description":"<润色后描述>"}'
        )
        human_lines = [f"原标题：{orig_t}", f"原描述：\n{orig_d}"]
        if department:
            human_lines.append(f"受理部门（只读）：{department}")
        if ticket_type:
            human_lines.append(f"工单类型（只读）：{ticket_type}")
        if priority:
            human_lines.append(f"优先级（只读）：{priority}")
    if raw_context and raw_context.strip():
        human_lines.append(f"补充上下文：{raw_context.strip()[:400]}")
    if locked_tokens:
        human_lines.append(f"必须原样保留的锁定事实：{', '.join(locked_tokens)}")

    raw_llm = await _invoke_polisher_llm(
        [SystemMessage(content=sys_msg), HumanMessage(content="\n\n".join(human_lines))],
        timeout_sec=eff_timeout,
    )
    if not raw_llm:
        return _result(det_t, det_d, det_r, "local_fallback")

    parsed = _parse_json_object(raw_llm)
    if not parsed:
        return _result(det_t, det_d, det_r, "local_fallback")

    if mode == "transfer_reason":
        cand_t, cand_d = "", ""
        cand_r = str(parsed.get("reason") or "").strip()
    else:
        cand_t = str(parsed.get("title") or "").strip() if orig_t else str(parsed.get("title") or "").strip()
        cand_d = str(parsed.get("description") or "").strip()
        cand_r = orig_r

    ok, violations = verify_polished_compliance(
        orig_t,
        orig_d,
        cand_t,
        cand_d,
        original_reason=orig_r,
        polished_reason=cand_r,
        mode=mode,
        raw_output=raw_llm,
    )
    if not ok:
        logger.warning("[TicketPolisher] Rejected interactive polish (%s): %s", mode, violations)
        return _result(det_t, det_d, det_r, "local_fallback")
    return _result(cand_t, cand_d, cand_r, "llm")
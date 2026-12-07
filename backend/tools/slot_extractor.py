"""Hybrid Semantic Slot Extraction Engine & Shared Numeric/Amount Parser."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
import backend.db.session as db_session
from backend.adapters.factory import get_hr_adapter
from backend.core.config import settings
from backend.core.departments import DEPARTMENT_ALIASES, TICKET_TYPE_REGISTRY, USER_DEPARTMENT_ALIASES, default_requires_approval, normalize_department_code
from backend.core.http_pool import close_if_not_pooled
from backend.core.llm import get_slot_extractor_llm
from backend.core.metrics import record_slot_extraction_event
from backend.core.resilience import async_retry_with_backoff
from backend.models.inventory import Inventory
from backend.models.user import User

logger = logging.getLogger(__name__)
APPROVAL_THRESHOLD_RMB = 5000.0
_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}
_NUM_PAT = r"(?:\d+(?:,\d{3})*(?:\.\d+)?(?:\s*(?:万|w|千|k))?|[零〇一二两三四五六七八九十百千万]+)"
_UNIT_PRICE_RE = re.compile(rf"(?:单价|每[台个件套把张部只箱])\s*(?:为|是|约|大概)?\s*[￥¥]?\s*({_NUM_PAT})\s*(?:元|块钱|块|rmb|人民币)?", re.I)
_TOTAL_PRICE_RE = re.compile(rf"(?:总价|总额|总计|合计|总预算|预算|总共|一共)\s*(?:为|是|约|大概)?\s*[￥¥]?\s*({_NUM_PAT})\s*(?:元|块钱|块|rmb|人民币)?", re.I)
_CURRENCY_RE = re.compile(rf"(?:[￥¥]\s*({_NUM_PAT})|({_NUM_PAT})\s*(?:元|块钱|块|rmb|人民币))", re.I)
_QTY_RE = re.compile(r"(\d+|[一二两三四五六七八九十]+)\s*(?:台|个|件|套|把|张|部|批|只|箱)")
_MAG_RE = re.compile(r"(\d+(?:\.\d+)?|[一二两三四五六七八九十]+)\s*(万|w|千|k)", re.I)
_BARE_PRICE_RE = re.compile(r"(?:^|[\s,，:：是])([1-9]\d{1,6}(?:\.\d{1,2})?)(?:$|[\s,，。])")
_TOTAL_CUES = ("共", "总共", "合计", "总计", "总价", "预算")
def _pos_float(val: Any) -> Optional[float]:
    try:
        return float(val) if float(val) > 0 else None
    except (TypeError, ValueError):
        return None

def _cn_section_to_int(sec: str) -> Optional[int]:
    if not sec:
        return 0
    total, digit, last_u = 0, 0, 10000
    for i, ch in enumerate(sec):
        if ch in _CN_DIGITS:
            digit = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            u = _CN_UNITS[ch]
            total += (1 if digit == 0 and ch == "十" and i == 0 else digit) * u
            digit, last_u = 0, u
        else:
            return None
    return total + (digit * (last_u // 10) if digit > 0 and last_u in (1000, 100) and len(sec) >= 2 and sec[-2] in ("千", "百") else digit)
def parse_chinese_number(token: str) -> Optional[float]:
    """Converts a Chinese or Arabic numeric string (with optional 万/千/k/w) into a float."""
    c = token.replace(",", "").replace("，", "").strip().lower()
    if m := re.fullmatch(r"(\d+(?:\.\d+)?)\s*(万|w|千|k)?", c):
        return float(m.group(1)) * (10000.0 if m.group(2) in ("万", "w") else 1000.0 if m.group(2) in ("千", "k") else 1.0)
    if not c or not re.fullmatch(r"[零〇一二两三四五六七八九十百千万]+", c):
        return None
    if "万" not in c:
        return float(sec) if (sec := _cn_section_to_int(c)) is not None else None
    left, right = c.split("万", 1)
    lv, rv = (_cn_section_to_int(left) if left else 1), ((_CN_DIGITS[right] * 1000) if (len(right) == 1 and right in _CN_DIGITS) else _cn_section_to_int(right))
    return (lv * 10000.0 + rv) if (lv is not None and rv is not None) else None
def _apply_price_candidate(res: Dict[str, Any], val: float, qty: Optional[int], kind: str, prefix: str = "") -> Dict[str, Any]:
    eff, r = float(qty) if qty else 1.0, round(val, 2)
    if kind == "total" or (kind in ("currency", "magnitude") and any(w in prefix for w in _TOTAL_CUES)):
        res.update({"total_price": r, "unit_price": round(r / eff, 2), "price_kind": "total"})
    else:
        has_q = bool(qty and qty > 1)
        res.update({"unit_price": r, "total_price": round(eff * r, 2) if (kind == "unit" or has_q) else r, "price_kind": "unit" if (kind == "unit" or (has_q and kind in ("currency", "magnitude"))) else kind})
    return res
def extract_purchase_quantity_and_prices(text: str, *, allow_bare_price: bool = False) -> Dict[str, Any]:
    """Extracts structured quantity, unit_price, total_price, and price_kind from text."""
    res: Dict[str, Any] = {"quantity": None, "unit_price": None, "total_price": None, "price_kind": None}
    if not text:
        return res
    qty = res["quantity"] = int(round(pq)) if ((qm := _QTY_RE.search(text)) and (pq := parse_chinese_number(qm.group(1))) is not None and 1.0 <= pq <= 10000.0) else None
    for kind, regex in (("total", _TOTAL_PRICE_RE), ("unit", _UNIT_PRICE_RE), ("currency", _CURRENCY_RE)):
        if (m := regex.search(text)) and (raw := m.group(1) or (m.group(2) if m.lastindex and m.lastindex >= 2 else None)) and (val := parse_chinese_number(raw)) and val > 0:
            return _apply_price_candidate(res, val, qty, kind, text[max(0, m.start() - 6) : m.start()])
    if (allow_bare_price or any(w in text for w in ("采购", "购买", "买", "审批", "报销", "预算", "单价", "价格", "报价"))) and (mm := _MAG_RE.search(text)) and (val := parse_chinese_number(mm.group(1) + mm.group(2))) and val > 0:
        return _apply_price_candidate(res, val, qty, "magnitude", text[max(0, mm.start() - 6) : mm.start()])
    if allow_bare_price and (bm := _BARE_PRICE_RE.search(_QTY_RE.sub(" ", text))) and (val := parse_chinese_number(bm.group(1))) and val > 0:
        return _apply_price_candidate(res, val, qty, "bare")
    return res
def parse_purchase_amount(text: str) -> Optional[float]:
    total = extract_purchase_quantity_and_prices(text, allow_bare_price=False).get("total_price")
    return float(total) if isinstance(total, (int, float)) and total > 0 else None
def merge_purchase_amounts_across_turns(turns: Sequence[str]) -> Dict[str, Any]:
    """Merges quantity, unit_price, and total_price across multi-turn clarification inputs."""
    qty: Optional[int] = None
    unit_p: Optional[float] = None
    total_p: Optional[float] = None
    last_kind: Optional[str] = None
    for idx, text in enumerate(turns):
        if not text or not text.strip():
            continue
        p = extract_purchase_quantity_and_prices(text, allow_bare_price=idx > 0)
        qty = int(p["quantity"]) if p["quantity"] is not None else qty
        kind, tu, tt, eff = p["price_kind"], p["unit_price"], p["total_price"], qty or 1
        if kind == "total" and tt is not None:
            total_p, unit_p, last_kind = round(float(tt), 2), round(float(tt) / eff, 2), "total"
        elif kind == "unit" and tu is not None:
            unit_p, total_p, last_kind = round(float(tu), 2), round(float(tu) * eff, 2), "unit"
        elif tu is not None:
            val, is_tot = round(float(tu), 2), bool(qty and qty > 1 and any(w in text for w in _TOTAL_CUES))
            total_p, unit_p, last_kind = (val, round(val / qty, 2), "total") if (is_tot and qty) else (round(val * eff, 2), val, ("unit" if qty and qty > 1 else kind))
        elif p["quantity"] is not None and unit_p is not None:
            unit_p = round(total_p / eff, 2) if (last_kind == "total" and total_p is not None) else unit_p
            total_p = total_p if (last_kind == "total" and total_p is not None) else round(unit_p * eff, 2)
    return {"quantity": qty, "unit_price": unit_p, "total_price": total_p}
@dataclass
class SlotExtractionResult:
    tool_name: str
    slots: Dict[str, Any] = field(default_factory=dict)
    missing_slots: List[str] = field(default_factory=list)
    clarification_question: str = ""
    extraction_method: str = "deterministic"
    resolved_from_hr: bool = False
    hr_candidates: List[Dict[str, Any]] = field(default_factory=list)
    merged_from_history: bool = False
    @property
    def is_complete(self) -> bool:
        return len(self.missing_slots) == 0

_CLARIFICATION_MARKERS = {"create_purchase": ("为确保采购申请准确提交并核对审批额度，请补充以下信息：", "为确保采购审批单准确提交，请补充以下信息："), "approval": ("为确保采购申请准确提交并核对审批额度，请补充以下信息：", "为确保采购审批单准确提交，请补充以下信息："), "send_email": ("为确保邮件准确发送，请补充以下信息：", "企业通讯录中存在多位名为", "未在企业通讯录中查询到名为"), "create_ticket": ("为确保工单准确派发与处理，请补充以下信息：",), "query_employee": ("为准确查询员工档案信息，请补充以下信息：",), "query_inventory": ("为准确查询设备与物料库存，请补充以下信息：",), "search_knowledge_base": ("为准确检索企业规章制度，请补充以下信息：",), "grant_system_permission": ("为确保系统权限申请准确提交并进入审批流程，请补充以下信息：",), "submit_reimbursement": ("为确保报销申请准确提交并进入财务审批，请补充以下信息：",)}
_CANCEL_WORDS = {"取消", "算了", "不用了", "先不办了", "先不买了", "不发了", "不提了", "先算了", "放弃", "退出", "cancel"}
_SWITCH_KWS = ("怎么报销", "报销标准", "住宿标准", "差旅标准", "年假", "请假", "借用期限", "规章制度", "管理规定", "你是谁", "你好", "您好", "谢谢", "再见", "帮我翻译", "写一段代码")
_CROSS_SWITCH = {"create_purchase": ("发邮件", "发封邮件", "创建工单", "提个工单", "查库存", "查员工", "申请权限", "提交报销"), "approval": ("发邮件", "发封邮件", "创建工单", "提个工单", "查库存", "查员工", "申请权限", "提交报销"), "send_email": ("申请采购", "发起审批", "创建工单", "提个工单", "查库存", "申请权限", "提交报销"), "create_ticket": ("申请采购", "发起审批", "发邮件", "发封邮件", "提交报销"), "query_employee": ("申请采购", "发起审批", "发邮件", "创建工单"), "query_inventory": ("申请采购", "发起审批", "发邮件", "创建工单"), "grant_system_permission": ("申请采购", "发起审批", "发邮件", "创建工单", "查库存", "提交报销"), "submit_reimbursement": ("申请采购", "发起审批", "发邮件", "创建工单", "查库存", "申请权限")}
def _same_tool(a: Optional[str], b: Optional[str]) -> bool:
    return bool(a) and (a == b or {a, b} == {"create_purchase", "approval"})
def _id_clar_tool(txt: str) -> Optional[str]:
    return next((t for t, ms in _CLARIFICATION_MARKERS.items() if txt and any(m in txt for m in ms)), None)

def detect_pending_clarification_context(messages: Sequence[BaseMessage], metadata: Optional[Dict[str, Any]] = None, current_query: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Detects active missing-slot clarification loops from metadata or message history."""
    meta, prior = metadata or {}, list(messages[:-1]) if messages else []
    active_q = current_query if current_query is not None else (str(getattr(messages[-1], "content", "")).strip() if messages else "")
    pending_tool, pending_slots, idx = None, {}, -1
    for i in range(len(prior) - 1, -1, -1):
        if isinstance(prior[i], AIMessage):
            idx, pending_tool = i, _id_clar_tool(str(getattr(prior[i], "content", "")))
            break
        if isinstance(prior[i], HumanMessage):
            break
    if (mt := str(meta.get("pending_slot_tool") or "").strip()) and (pending_tool is None or _same_tool(mt, pending_tool)):
        pending_tool = mt
        pending_slots = dict(meta["pending_slots"]) if isinstance(meta.get("pending_slots"), dict) else {}
    qc = re.sub(r"[\s,，。！？!?.~～]+", "", active_q).lower()
    if not pending_tool or not qc or qc in _CANCEL_WORDS or active_q.strip().startswith("/") or any(k in qc for k in _CROSS_SWITCH.get(pending_tool, ())):
        return None
    if any(k in qc for k in _SWITCH_KWS) and not ((pending_tool in ("create_purchase", "approval") and parse_purchase_amount(active_q) is not None) or (pending_tool == "send_email" and ("@" in active_q or "{{EMAIL_" in active_q))):
        return None
    prior_turns: List[str] = []
    while idx >= 0:
        msg = prior[idx]
        if isinstance(msg, AIMessage) and _same_tool(_id_clar_tool(str(getattr(msg, "content", ""))), pending_tool):
            idx -= 1
        elif isinstance(msg, HumanMessage) and (txt := str(getattr(msg, "content", "")).strip()):
            if not prior_turns or prior_turns[-1] != txt:
                prior_turns.append(txt)
            idx -= 1
            if not (idx >= 0 and isinstance(prior[idx], AIMessage) and _same_tool(_id_clar_tool(str(getattr(msg := prior[idx], "content", ""))), pending_tool)):
                break
        else:
            break
    return {"pending_tool": pending_tool, "pending_slots": pending_slots, "prior_user_turns": prior_turns[::-1]}

_FALLBACK_ITEMS = ("MacBook Pro 16", "MacBook Pro 14", "MacBook Pro", "MacBook Air", "MacBook", "ThinkPad X1 Carbon", "ThinkPad", "Dell UltraSharp 显示器", "Dell UltraSharp", "Logitech MX Master 3S", "人体工学椅", "办公椅", "显示器", "笔记本", "无线鼠标", "机械键盘", "备用机")
_DEPT_TOKENS = tuple(sorted({k for k in (*DEPARTMENT_ALIASES, *USER_DEPARTMENT_ALIASES) if "部" in k}, key=lambda s: (-len(s), s)))
_NAME_STOP = {"员工", "同事", "人员", "大家", "所有人", "全部", "部门", "公司", "企业", "一下", "信息", "档案", "资料", "联系方式", "邮箱", "邮件", "电话", "职级", "职位", "工号", "个人", "这个", "那个", "他们", "我们", "你们", "请问", "帮我", "麻烦", "查询", "查找", "看看", "谁", "哪位", "主管", "经理", "总监", "老板", "领导", "通知", "汇报", "确认", "处理", "系统", "客服", "支持", "运维", "管理员"}
_ITEM_STOP = {"库存", "余量", "现货", "备货", "设备", "办公设备", "办公硬件设备", "硬件设备", "资产", "物资", "物料", "物品", "东西", "一下", "仓库", "公司", "全部", "所有", "采购", "购买", "申请", "审批", "大额", "大额采购", "大额设备", "商品", "产品", "货品", "一些", "一批", "几个", "几台"}
_EMAIL_RE = re.compile(r"(?:\{\{EMAIL_[a-zA-Z0-9_]+\}\}|[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})")
_EMP_ID_RE = re.compile(r"\bEMP-\d+\b", re.I)
_PERSON_PH_RE = re.compile(r"\{\{PERSON_[a-zA-Z0-9_]+\}\}")
def _load_db_entities() -> Tuple[List[str], List[str]]:
    items: set[str] = set(_FALLBACK_ITEMS)
    users: set[str] = set()
    try:
        with db_session.session_scope(db_session.SessionLocal) as db:
            items.update(str(n).strip() for (n,) in db.query(Inventory.item_name).all() if n and str(n).strip())
            users.update(str(u).strip() for (u,) in db.query(User.name).all() if u and str(u).strip())
    except Exception:
        pass
    return sorted(items, key=lambda s: (-len(s), s)), sorted(users, key=lambda s: (-len(s), s))
def _extract_department(text: str) -> Optional[str]:
    low = text.lower() if text else ""
    return next((d for d in _DEPT_TOKENS if d.lower() in low), None) or (m.group(1) if text and (m := re.search(r"([一-龥A-Za-z]{2,8}部)", text)) and m.group(1) not in ("全部", "内部", "外部", "总部", "底部", "顶部", "局部") else None)
def _is_valid_person(name: str) -> bool:
    c = name.strip()
    if _EMP_ID_RE.fullmatch(c) or _PERSON_PH_RE.fullmatch(c):
        return True
    if not c or c in _NAME_STOP or "的" in c or ("部" in c and not c.startswith("部")) or any(c.startswith(p) for p in ("一下", "帮我", "请问", "这个", "那个", "什么", "怎么", "如何", "查询", "看看", "所有", "全部", "各位", "明天", "今天", "下午", "上午")) or any(c.endswith(s) for s in ("部门", "公司", "系统", "邮箱", "邮件", "工单", "库存", "制度", "流程", "标准", "会议", "通知", "设备", "电脑", "采购")):
        return False
    return bool(re.fullmatch(r"[一-龥]{2,4}", c) or (re.fullmatch(r"[A-Za-z][A-Za-z .'-]{1,24}", c) and c.lower() not in {"email", "mail", "send", "query", "employee", "hr", "it", "oa", "erp"}))
def _is_valid_item(item: str) -> bool:
    c = item.strip(" \t\r\n,，。！？!?:：\"'「」《》()（）")
    return len(c) >= 2 and c not in _ITEM_STOP and c.lower() not in {"item", "inventory", "stock", "device", "equipment", "purchase"} and not re.fullmatch(r"[\d.,，\s]+(?:元|块|万|千|台|个|件|套|把|张)?", c)
def _find_person_in_turns(turns: Sequence[str], patterns: Tuple[str, ...], pre_re: str, suf_re: str, dept: Optional[str], is_followup: bool) -> Optional[str]:
    _, db_users = _load_db_entities()
    for idx, raw in enumerate(reversed(turns)):
        if not (text := raw.strip()):
            continue
        if m := _EMP_ID_RE.search(text):
            return m.group(0).upper()
        if m := _PERSON_PH_RE.search(text):
            return m.group(0)
        clean_t = re.sub(rf"{re.escape(dept)}(?:的)?", " ", text) if dept else text
        if hit := next((u for u in db_users if u in clean_t and _is_valid_person(u)), None):
            return hit
        if cand := next((c for pat in patterns for m in re.finditer(pat, clean_t) if _is_valid_person(c := re.sub(r"(?:发|写|寄|说|发封|发个|发邮件|邮件|的)$", "", m.group(1).strip()))), None):
            return cand
        if (is_followup or (idx == 0 and len(turns) > 1)) and _is_valid_person(s := re.sub(suf_re, "", re.sub(pre_re, "", text).replace(dept, "").lstrip("的那位 ") if dept else re.sub(pre_re, "", text)).strip()):
            return s
    return None
def _find_item_in_turns(turns: Sequence[str], pats: Tuple[str, ...], dept: Optional[str], *, stock_first: bool = False, is_followup: bool = False) -> Optional[str]:
    items, _ = _load_db_entities()
    for idx, raw in enumerate(reversed(turns)):
        if not (text := raw.strip()):
            continue
        clauses = [c.strip() for c in re.split(r"[，,。；;！？!?\n]+", text) if c.strip()] if stock_first else []
        targets = ([c for c in clauses if any(k in c.lower() for k in ("库存", "inventory", "余量", "现货", "备货", "还有", "还剩", "几台", "多少"))] + [text]) if stock_first else [text]
        if known := next((it for seg in targets for it in items if it.lower() in seg.lower()), None):
            return known
        for seg in targets:
            for pat in pats:
                if (m := re.search(pat, seg, re.I)) and _is_valid_item(cand := (lambda x: x[len(dept) :].lstrip("的 ") if dept and x.startswith(dept) else x)(re.sub(r"^(?:一下|下|公司|仓库|目前|现在|当前|一台|两台|几台|一个|一批|大额|办公用|用于|的)+", "", re.sub(r"(?:单价|每台|总价|预算|总共|共|约|大约|￥|¥|\d+\s*[台个件套把张元块]).*$", "", m.group(1).strip())).strip(" ，,。；;！？!?\t\n"))):
                    return cand
        if stock_first and (is_followup or (idx == 0 and len(turns) > 1)) and _is_valid_item(s := re.sub(r"(?:的)?(?:库存|余量|现货|备货)[。！？!?\s]*$", "", re.sub(r"^(?:请问|请|帮我|麻烦|查(?:询|一下|下)?|看看|我想查|设备|物料|物品|是|为|[:：\s])+", "", text)).strip()):
            return s
    return None
def _extract_employee_slots(turns: Sequence[str], *, is_followup: bool = False) -> Dict[str, Any]:
    dept = _extract_department("\n".join(t for t in turns if t))
    name = _find_person_in_turns(turns, (r"(?:查(?:询|一下|下)?|找(?:一下|下)?|看看)\s*(?:员工|同事)?\s*([一-龥]{2,4}?|[A-Za-z][A-Za-z .'-]{1,20})\s*(?:的)?(?:部门|职级|邮箱|联系方式|电话|职位|工号|信息|档案|资料)", r"(?:员工|同事|姓名(?:是|为|:|：)?|名字(?:是|为|:|：)?|叫)\s*([一-龥]{2,4}?|[A-Za-z][A-Za-z .'-]{1,20})(?=[的，,。！？!?\s]|$)", r"([一-龥]{2,4}?)\s*(?:的)?(?:部门|职级|邮箱|联系方式|电话|工号|职位|在哪个部门|是哪个部门)", r"(?:查(?:询|一下|下)?|找(?:一下|下)?|看看)\s*(?:员工|同事)?\s*([一-龥]{2,4}|[A-Za-z][A-Za-z .'-]{1,20})(?=[，,。！？!?\s]|$)"), r"^(?:请问|请|帮我|麻烦|我想|我要|查(?:询|一下|下)?|找(?:一下|下)?|员工|同事|姓名|名字|叫|是|为|[:：\s])+", r"[。！？!?，,\s]+$", dept, is_followup)
    return {**({"department": dept} if dept else {}), **({"name": name} if name else {})}
def _extract_inventory_slots(turns: Sequence[str], *, is_followup: bool = False) -> Dict[str, Any]:
    dept = _extract_department("\n".join(t for t in turns if t))
    item = _find_item_in_turns(turns, (r"(?:查(?:询|一下|下)?|看看|有没有|还剩(?:多少)?|还有(?:多少|几[台个把张套])?)\s*([A-Za-z0-9一-龥 ._-]{2,24}?)\s*(?:的)?(?:库存|余量|现货|备货|还有吗|还剩)",), dept, stock_first=True, is_followup=is_followup)
    return {**({"category": dept} if dept else {}), **({"item_name": item} if item else {})}
_TICKET_DEPT_CUES = {"SECURITY": (("信息安全与合规部", 3), ("信息安全", 2), ("安全合规", 2), ("安全审查", 2), ("数据导出", 2), ("脱敏", 2), ("高危权限", 2), ("开源商用", 2), ("安全漏洞", 2), ("弱口令", 2), ("安全报备", 2)), "FINANCE": (("财务部", 3), ("财务特批", 2), ("报销特批", 2), ("超标住宿", 2), ("超标报销", 2), ("住宿超标", 2), ("费用特批", 2), ("差旅特批", 2), ("预算调整", 2), ("报销", 1), ("超标", 1), ("发票", 1), ("财务", 1)), "PROCUREMENT": (("采购管理部", 3), ("到货验收", 2), ("采购验收", 2), ("资产入库", 2), ("固定资产入库", 2), ("供应商准入", 2), ("验收", 1), ("采购", 1)), "CS": (("客户服务部", 3), ("售后升级", 2), ("客户售后", 2), ("客户投诉", 2), ("客诉", 2), ("退款补偿", 2), ("vip客户", 2), ("赔偿", 1), ("客服", 1)), "HR": (("行政人事部", 3), ("人力资源部", 3), ("在职证明", 2), ("收入证明", 2), ("离职证明", 2), ("补打卡", 2), ("补卡", 2), ("考勤修正", 2), ("工牌补办", 2), ("人事工单", 2), ("行政工单", 2), ("门禁", 1), ("考勤", 1)), "IT": (("it运维部", 3), ("备用机", 2), ("设备借用", 2), ("故障报修", 2), ("网络", 1), ("vpn", 1), ("电脑", 1), ("wifi", 1), ("wi-fi", 1), ("蓝屏", 1), ("闪退", 1), ("卡顿", 1), ("很卡", 1), ("掉线", 1), ("it", 1))}
_PRIORITY_RULES = (("P0", ("全网瘫痪", "生产宕机", "全面中断", "核心崩溃", "灾难")), ("P1", ("紧急", "加急", "宕机", "瘫痪", "崩溃", "断网", "连不上", "无法登录", "核心网络", "502", "500")), ("P2", ("故障", "异常", "打不开", "报错", "卡顿", "很卡", "网络卡", "网速慢", "掉线", "丢包", "延迟", "无线网", "wifi", "wi-fi", "蓝屏", "坏了", "闪退", "死机", "排查")), ("P4", ("咨询", "建议")))
_REPAIR_CUES = ("报修", "报障", "故障", "蓝屏", "黑屏", "死机", "闪退", "卡顿", "很卡", "掉线", "断网", "连不上", "报错", "无法登录", "延迟")
_DEPT_DEFAULT_TICKET = {"FINANCE": "FINANCE_REQUEST", "SECURITY": "SECURITY_REVIEW", "PROCUREMENT": "PROCUREMENT_SERVICE", "HR": "HR_SERVICE", "CS": "CS_SUPPORT", "IT": "GENERAL"}
def _infer_ticket_type_and_approval(text: str, dept: str) -> Tuple[str, bool]:
    low = text.lower()
    if any(k in low for k in ("借用", "租借", "外借", "借一台", "借个", "备用机")) and not any(r in low for r in _REPAIR_CUES):
        return "ASSET_LOAN", True
    if dept == "IT" and any(r in low for r in _REPAIR_CUES):
        return "REPAIR", False
    tt = _DEPT_DEFAULT_TICKET.get(dept, "GENERAL")
    return tt, default_requires_approval(tt)
def _strip_ticket_boilerplate(text: str) -> str:
    c = re.sub(r"^(?:请帮我|麻烦帮我|帮我|请|麻烦|我要|我想|需要|给我|赶紧|立刻|马上)+", "", re.sub(r"^/ticket\b\s*", "", text.strip(), flags=re.I)).strip()
    c = re.sub(r"^(?:创建|新建|提交|发起|提个|提一个|开个|开一个|拉个|拉一个|建个|建一个|报一个|申请|登记|提)\s*(?:一个|一份|个|张)?\s*(?:IT|HR|运维|人事|行政|财务|安全|合规|客服|售后|采购|设备|借用|报修|故障|服务|支持|特批|验收)?\s*(?:工单|报修单|借用单|特批单|报修|ticket)\s*", "", c, flags=re.I).strip()
    c = re.sub(r"[，,、\s]*(?:(?:请|麻烦|帮我|帮忙|给\s*IT|找\s*IT|联系\s*IT|联系运维|提个工单|建个工单)\s*(?:报备|报修|报障|反馈|上报|登记|处理|排查|看)?|(?:报备|报障|反馈|上报|登记))(?:一下|下|吧|呢|啊|哦)*[。！？!?\s]*$", "", re.sub(r"^(?:报备|反馈|上报|登记)(?:一下|下|吧|呢|啊|哦)*", "", c).strip(), flags=re.I)
    return re.sub(r"^(?:一下|下|吧|呢|啊|哦)+$", "", c.strip(" ，,：:。!！\t\n")).strip()
def _extract_ticket_slots(turns: Sequence[str]) -> Dict[str, Any]:
    parts = [core for t in turns if len(core := _strip_ticket_boilerplate(t)) >= 2 and core not in {"工单", "报修", "报备", "报障", "反馈", "上报", "登记", "问题", "求助", "处理一下", "故障", "找IT", "联系IT"}]
    if not parts:
        return {}
    raw, low = "\n".join(turns), "\n".join(turns).lower()
    first = re.split(r"[。！？!?\n；;，,]+", parts[0])[0].strip()
    title = re.sub(r"^(?:申请|反馈|反映|报告|说明|情况是|问题是|标题[:：]?|主题[:：]?)", "", first).strip() or first
    priority = pm.group(1).upper() if (pm := re.search(r"\b(P[0-4])\b", raw, re.I)) else next((p for p, cues in _PRIORITY_RULES if any(k in low for k in cues)), "P3")
    scores = {d: sum(w for kw, w in cues if kw in low) for d, cues in _TICKET_DEPT_CUES.items()}
    dept = max(("SECURITY", "FINANCE", "PROCUREMENT", "CS", "HR", "IT"), key=lambda d: scores[d]) if any(scores.values()) else "IT"
    tt, req_app = _infer_ticket_type_and_approval(raw, dept)
    return {"title": title[:32], "description": "；".join(dict.fromkeys(parts)), "priority": priority, "department": dept, "ticket_type": tt, "requires_approval": req_app}

def _extract_email_slots(turns: Sequence[str], *, is_followup: bool = False) -> Dict[str, Any]:
    combined, slots = "\n".join(t for t in turns if t), {}
    if hit := next((em.group(0) for t in reversed(turns) if (em := _EMAIL_RE.search(t))), None):
        slots["to_email"] = hit
    if dept := _extract_department(combined):
        slots["_recipient_department"] = dept
    if "to_email" not in slots and (rec := _find_person_in_turns(turns, (r"(?:给|向|发给|发送给|转发给|通知|抄送给|收件人(?:是|为|:|：)?)\s*(?:一下|下)?\s*(?:[一-龥A-Za-z]{2,6}部(?:的)?)?\s*([一-龥]{2,4}|[A-Za-z][A-Za-z .'-]{1,20})(?=[发写寄说告诉通知，,。:：\s]|$)", r"(?:发|写)(?:一)?(?:封|个)?邮件给\s*(?:[一-龥A-Za-z]{2,6}部(?:的)?)?\s*([一-龥]{2,4})"), r"^(?:收件人|发给|给|是|为|[:：\s])+", r"(?:那位|这位|同事|员工|[。！？!?,，\s]+)$", dept, is_followup)):
        slots["_recipient_name"] = rec
    subject = m.group(1).strip() if (m := re.search(r"(?:主题|标题|题目)\s*(?:为|是|:|：)\s*[「\"'《]?([^，,。；;\n」\"'》]{2,60})[」\"'》]?", combined)) else None
    body = m.group(1).strip() if (m := re.search(r"(?:内容|正文|消息|邮件内容)\s*(?:为|是|:|：)\s*(.+)", combined, re.S)) else None
    if not body:
        nat = [c for t in turns if len(c := re.sub(r"^(?:通知(?:一下)?|告诉(?:一下)?|提醒(?:一下)?|说(?:一下)?|内容(?:为|是|:|：)?)\s*(?:他|她|对方)?[，,：:\s]*", "", re.sub(r"^(?:收件人(?:是|为|:|：)?|发给|给|转发给)\s*(?:\{\{PERSON_[^}]+\}\}|EMP-\d+|[一-龥]{2,4})?", "", re.sub(r"(?:主题|标题|题目)\s*(?:为|是|:|：)\s*[「\"'《]?[^，,。；;\n」\"'》]{2,60}[」\"'》]?", "", re.sub(r"(?:请帮我|麻烦帮我|帮我|请|麻烦|我要|我想)?\s*(?:给|向|发给|发送给)?\s*(?:[一-龥A-Za-z]{2,6}部(?:的)?)?\s*(?:\{\{PERSON_[^}]+\}\}|EMP-\d+|[一-龥]{2,4})?\s*(?:发(?:送)?|写|寄)(?:一)?(?:封|个)?(?:电子)?(?:邮件|email|mail)\s*(?:给)?\s*(?:\{\{PERSON_[^}]+\}\}|EMP-\d+|[一-龥]{2,4})?", "", _EMAIL_RE.sub("", t.strip()), flags=re.I))).strip(" ，,：:。;；!！\t\n")).strip()) >= 3 and c not in {slots.get("_recipient_name", ""), slots.get("_recipient_department", ""), "邮件", "一封邮件", "发邮件", "通知", "那位"} and not re.fullmatch(r"(?:[一-龥A-Za-z]{2,8}部)?(?:的)?(?:那位|这位|那个|同事|员工)?", c)]
        body = "；".join(dict.fromkeys(nat)) if nat else None
    if body and not subject:
        subject = fl[:24] if len(fl := re.split(r"[。！？!?\n；;，,]+", body)[0].strip()) >= 2 else body[:24]
    return {**slots, **({"subject": subject} if subject else {}), **({"body": body} if body else {})}

def _resolve_email_hr(name: str, department: Optional[str] = None) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    try:
        resp = get_hr_adapter().get_employee(id_or_name=name, department=department)
    except Exception:
        return None, []
    records = resp.get("data") or [] if isinstance(resp, dict) and resp.get("status") == "SUCCESS" else []
    eff = [r for r in records if isinstance(r, dict) and str(r.get("name", "")).strip() == name.strip()] or [r for r in records if isinstance(r, dict)]
    em = str(eff[0].get("email") or "").strip() if len(eff) == 1 else ""
    return (em if ("@" in em or "{{EMAIL_" in em) else None), eff

def _extract_purchase_slots(turns: Sequence[str], metadata: Dict[str, Any]) -> Dict[str, Any]:
    slots: Dict[str, Any] = {}
    if isinstance(exp := metadata.get("purchase_args"), dict):
        slots.update({k: str(exp[k]).strip() for k in ("item_name", "department", "reason") if exp.get(k)})
        if (q := _pos_float(exp.get("quantity"))) is not None:
            slots["quantity"] = int(q)
        if (up := _pos_float(exp.get("unit_price"))) is not None:
            slots["unit_price"] = round(up, 2)
    if not slots.get("item_name") and (item := _find_item_in_turns(turns, (r"(?:采购|购买|申购|买|下单)\s*(?:物品|设备|产品|品名)?\s*[:：]\s*([A-Za-z0-9一-龥 ._-]{2,32}?)(?=\s*(?:\d+|[一二两三四五六七八九十]+)\s*[台个件套把张部批只箱]|[，,。；;\n]|$)", r"(?:采购|购买|申购|帮我买|我要买|配备|配置|配|买)\s*(?:(?:\d+|[一二两三四五六七八九十]+)\s*[台个件套把张部批只箱])?\s*(?:单价|每台|总价|约|大概)?\s*(?:[￥¥]?\s*[\d,.一二两三四五六七八九十百千万]+\s*(?:元|块钱|块|万元|千元|rmb)?\s*(?:的)?)?\s*([A-Za-z0-9一-龥 _-]{2,28}?)(?=[，,。；;！？!?\n]|$)", r"(?:品名|物品|设备名称|采购项)\s*(?:为|是|:|：)\s*([A-Za-z0-9一-龥 ._-]{2,32})"), None)):
        slots["item_name"] = item
    pa, combined = merge_purchase_amounts_across_turns(turns), "\n".join(turns)
    for k, fn in (("quantity", int), ("unit_price", float)):
        if k not in slots and pa.get(k) is not None:
            slots[k] = fn(pa[k])
    if pa.get("total_price") is not None and "unit_price" in slots:
        slots["total_price"] = round(int(slots.get("quantity") or 1) * float(slots["unit_price"]), 2)
    if not slots.get("department") and (d := (_extract_department(combined) or (str(metadata["department"]).strip() if metadata.get("department") else None))):
        slots["department"] = d
    if not slots.get("reason") and (rm := re.search(r"(?:理由|原因|事由|用途|用于)\s*(?:为|是|:|：)?\s*([^，,。；;\n]{2,60})", combined)) and len(rm.group(1).strip()) >= 2:
        slots["reason"] = rm.group(1).strip()
    return slots
def _extract_kb_slots(turns: Sequence[str]) -> Dict[str, Any]:
    parts = [c for t in turns if len(c := re.sub(r"^(?:请帮我|帮我|请|麻烦)?(?:检索|搜索|查(?:询|一下|下)?)\s*(?:知识库|规章制度|企业制度|文档|手册|SOP)\s*", "", re.sub(r"^/(?:kb|search|rag)\b\s*", "", t.strip(), flags=re.I), flags=re.I).strip(" ，,。：:？?")) >= 2]
    low = "\n".join(turns).lower()
    cat = next((c for c, kws in (("FINANCE", ("报销", "差旅", "发票", "财务", "预算")), ("HR", ("考勤", "请假", "年假", "薪酬", "入职", "离职", "hr")), ("PROCUREMENT", ("采购", "供应商", "招标", "询价")), ("SECURITY", ("安全", "保密", "脱敏", "红线")), ("IT", ("备用机", "vpn", "电脑", "运维", "故障", "sla")), ("CS", ("售后", "投诉", "客服", "退换货"))) if any(k in low for k in kws)), None)
    return {**({"query": " ".join(dict.fromkeys(parts))} if parts else {}), **({"category": cat} if cat else {})}
_KNOWN_SYSTEMS = ("AWS 控制台", "AWS控制台", "生产日志平台", "生产环境控制台", "云控制台", "Kubernetes", "Jenkins", "GitLab", "GitHub", "Jira", "Confluence", "Grafana", "Kibana", "堡垒机", "跳板机", "VPN", "OA系统", "ERP系统", "CRM系统", "BI系统", "财务系统", "代码仓库", "数据库")
_PERM_LVL_RULES = (("admin", ("admin", "管理员", "超级权限", "最高权限", "管理权限")), ("write", ("write", "读写", "写入", "编辑", "修改")), ("read", ("read", "只读", "查看")))
_SYS_STOP = {"系统", "系统权限", "访问", "访问权限", "操作", "操作权限", "账号", "账号权限", "权限", "高危", "企业", "公司", "个人", "一下", "的"}
_REIMB_CATS = (("差旅交通费", ("差旅交通", "交通费", "打车", "网约车", "出租车", "高铁", "火车", "机票", "车费")), ("差旅住宿费", ("住宿", "酒店", "宾馆")), ("餐饮补贴", ("餐饮", "餐补", "加班餐", "工作餐", "误餐")), ("办公采购报销", ("办公用品", "耗材", "文具", "办公采购")), ("通讯补贴", ("通讯", "话费")), ("团建费", ("团建", "聚餐")), ("培训费", ("培训", "考试", "认证")), ("业务招待费", ("招待", "客户接待")), ("差旅费", ("差旅",)))
_DATE_RE = re.compile(r"(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?)")
_RECEIPT_RE = re.compile(r"(?:发票号|票号|单号|票据号|收据号|凭证号)\s*(?:为|是|:|：|#)?\s*([A-Za-z0-9_-]{4,40})")
def _norm_perm_level(raw: Any) -> Optional[str]:
    low = str(raw or "").strip().lower()
    return next((lv for lv, kws in _PERM_LVL_RULES if any(k in low for k in kws)), None)
def _extract_permission_slots(turns: Sequence[str], *, is_followup: bool = False) -> Dict[str, Any]:
    combined = "\n".join(t for t in turns if t)
    sys_name = next((s for t in reversed(turns) for s in _KNOWN_SYSTEMS if s.lower() in t.lower()), None) or next((c for t in reversed(turns) if (m := re.search(r"(?:系统(?:名称)?|目标系统)\s*(?:为|是|:|：)\s*([A-Za-z0-9一-龥 ._-]{2,36})", t) or re.search(r"(?:申请|开通|授予|授权|获取)\s*(?:访问)?([A-Za-z0-9一-龥 ._-]{2,28}?)\s*(?:的)?(?:只读|读写|编辑|管理员|管理|read|write|admin)?\s*(?:访问|操作|账号)?权限", t, re.I)) and len(c := m.group(1).strip(" ，,。；;！？!?:：的")) >= 2 and c not in _SYS_STOP), None)
    if not sys_name and is_followup and len(turns) > 1 and 2 <= len(c := turns[-1].strip(" ，,。；;！？!?:：")) <= 32 and c not in _SYS_STOP and not _norm_perm_level(c) and not any(w in c for w in ("原因", "事由", "用于", "天")):
        sys_name = c
    lvl = next((lv for t in reversed(turns) if (lv := _norm_perm_level(t))), None)
    days = int(dm.group(1)) * (30 if dm.group(2) == "月" else 1) if (dm := re.search(r"(?:有效期|期限|时长)?\s*(\d+)\s*(?:个)?(天|日|月)", combined)) else None
    rm = re.search(r"(?:事由|原因|理由|用途|用于|说明)\s*(?:为|是|:|：)?\s*([^，,。；;\n]{2,120})", combined)
    nat = [] if rm else [c for t in turns if len(c := re.sub(r"^(?:请问|请帮我|麻烦帮我|麻烦|帮我|请|我要|我想|需要|申请|开通|授予|授权|配置|因为|为了|用于)+", "", re.sub(r"(?:有效期|期限|时长)?\s*\d+\s*(?:个)?(?:天|日|月)", "", re.sub(r"(?:的)?(?:只读|读写|编辑|管理员|管理|read|write|admin)?\s*(?:访问|操作|账号|系统)?权限", "", t.replace(sys_name or "", "") if sys_name else t, flags=re.I))).strip(" ，,。；;！？!?:：的")) >= 3 and c not in _SYS_STOP]
    reason = rm.group(1).strip() if rm else ("；".join(dict.fromkeys(nat))[:200] if nat else None)
    return {k: v for k, v in (("system_name", sys_name), ("permission_level", lvl), ("duration_days", days if days and 1 <= days <= 365 else None), ("reason", reason)) if v is not None}
def _extract_reimbursement_slots(turns: Sequence[str], *, is_followup: bool = False) -> Dict[str, Any]:
    combined = "\n".join(t for t in turns if t)
    exp_date = dm.group(1).replace("年", "-").replace("月", "-").replace("/", "-").rstrip("日") if (dm := _DATE_RE.search(combined)) else None
    rec_no = rcm.group(1).strip() if (rcm := _RECEIPT_RE.search(combined)) else None
    amts = [round(float(val), 2) for idx, t in enumerate(turns) for tc in (_RECEIPT_RE.sub(" ", _DATE_RE.sub(" ", t or "")),) if isinstance((val := extract_purchase_quantity_and_prices(tc, allow_bare_price=(idx > 0 or is_followup)).get("total_price") or (float(am.group(1)) if (am := re.search(r"(?:金额|报销(?:金额)?|共|共计)\s*(?:为|是|:|：)?\s*[￥¥]?\s*(\d+(?:\.\d{1,2})?)", tc)) else None)), (int, float)) and float(val) > 0]
    cat = cm.group(1).strip() if (cm := re.search(r"(?:类别|类型|费用类型|报销类别|科目)\s*(?:为|是|:|：)\s*([^，,。；;\n]{2,24})", combined)) else next((c for c, kws in _REIMB_CATS if any(k in combined.lower() for k in kws)), None)
    cat_stops = {cat or "", "费用报销", "报销单", "差旅报销", "交通报销", "住宿报销", "餐饮报销"}
    rm = re.search(r"(?:事由|原因|理由|用途|说明|备注)\s*(?:为|是|:|：)?\s*([^，,。；;\n]{2,120})", combined)
    nat = [] if rm else [c for t in turns if len(c := re.sub(r"^(?:请问|请帮我|麻烦帮我|麻烦|帮我|请|我要|我想|需要|提交|申请|办理|登记|一笔|费用报销|报销单|报销|的)+", "", re.sub(r"(?:金额|报销(?:金额)?|共|共计)\s*(?:为|是|:|：)?\s*[￥¥]?\s*\d+(?:\.\d{1,2})?\s*(?:元|块钱|块|rmb)?|[￥¥]?\s*\d+(?:\.\d{1,2})?\s*(?:元|块钱|块|rmb)", "", _RECEIPT_RE.sub(" ", _DATE_RE.sub(" ", t)), flags=re.I)).strip(" ，,。；;！？!?:：的")) >= 3 and c not in cat_stops]
    reason = rm.group(1).strip() if rm else ("；".join(dict.fromkeys(nat))[:200] if nat else None)
    return {k: v for k, v in (("category", cat), ("amount", amts[-1] if amts else None), ("reason", reason), ("expense_date", exp_date), ("receipt_no", rec_no)) if v is not None}
_LLM_SCHEMAS = {"create_purchase": '{"item_name":string|null,"quantity":int|null,"unit_price":number|null,"total_price":number|null,"department":string|null,"reason":string|null}', "approval": '{"item_name":string|null,"quantity":int|null,"unit_price":number|null,"total_price":number|null,"department":string|null,"reason":string|null}', "create_ticket": '{"title":string|null,"description":string|null,"priority":"P0"|"P1"|"P2"|"P3"|"P4"|null,"department":"IT"|"HR"|"PROCUREMENT"|"FINANCE"|"SECURITY"|"CS"|null,"ticket_type":string|null}', "send_email": '{"to_email":string|null,"recipient_name":string|null,"recipient_department":string|null,"subject":string|null,"body":string|null}', "query_employee": '{"name":string|null,"department":string|null}', "query_inventory": '{"item_name":string|null,"category":string|null}', "search_knowledge_base": '{"query":string|null,"category":string|null}', "grant_system_permission": '{"system_name":string|null,"permission_level":"read"|"write"|"admin"|null,"reason":string|null,"duration_days":int|null}', "submit_reimbursement": '{"category":string|null,"amount":number|null,"reason":string|null,"expense_date":string|null,"receipt_no":string|null}'}
async def _invoke_slot_extractor_llm(prompt_messages: List[BaseMessage], timeout_sec: float) -> Optional[str]:
    if (llm := get_slot_extractor_llm(timeout_sec=timeout_sec, max_tokens=360)) is None:
        return None
    async_client = getattr(llm, "http_async_client", None)
    try:
        resp = await asyncio.wait_for(async_retry_with_backoff(lambda: llm.ainvoke(prompt_messages, config={"callbacks": [], "tags": ["internal_slot_extractor"]}), semaphore_name="llm"), timeout=timeout_sec)
        raw_c = getattr(resp, "content", resp)
        return raw_c if isinstance(raw_c, str) else str(raw_c)
    except Exception:
        return None
    finally:
        await close_if_not_pooled(async_client)
def _pick_valid(dst: Dict[str, Any], key: str, raw: Any, check: Callable[[str], bool], limit: Optional[int] = None) -> None:
    if not dst.get(key) and (v := str(raw or "").strip()) and check(v):
        dst[key] = v[:limit] if limit else v
def _require_slots(slots: Dict[str, Any], checks: Sequence[Tuple[str, bool]]) -> List[str]:
    missing: List[str] = []
    for key, ok in checks:
        if not ok:
            slots.pop(key, None)
            missing.append(key)
    return missing

def _merge_llm_slots_safely(tool_name: str, det: Dict[str, Any], llm_p: Dict[str, Any], turns: Sequence[str]) -> Dict[str, Any]:
    merged, combined = dict(det), "\n".join(turns)
    has_price = bool(_TOTAL_PRICE_RE.search(combined) or _UNIT_PRICE_RE.search(combined) or _CURRENCY_RE.search(combined) or _MAG_RE.search(combined))
    if tool_name in ("create_purchase", "approval"):
        _pick_valid(merged, "item_name", llm_p.get("item_name"), _is_valid_item)
        if "quantity" not in merged and (q := _pos_float(llm_p.get("quantity"))) is not None and 1 <= int(q) <= 10000 and (_QTY_RE.search(combined) or str(int(q)) in combined):
            merged["quantity"] = int(q)
        if "unit_price" not in merged and has_price and (val := _pos_float(llm_p.get("unit_price")) or ((rt / int(merged.get("quantity") or 1)) if (rt := _pos_float(llm_p.get("total_price"))) else None)) is not None:
            merged["unit_price"] = round(val, 2)
        for k in ("department", "reason"):
            if not merged.get(k) and (v := str(llm_p.get(k) or "").strip()) and (k != "department" or v in combined) and v not in ("硬件升级需求", "办公设备采购"):
                merged[k] = v
    elif tool_name == "create_ticket" and any(len(_strip_ticket_boilerplate(t)) >= 2 for t in turns):
        _pick_valid(merged, "title", llm_p.get("title"), lambda ct: len(ct) >= 2 and ct not in ("客服支持工单", "工单", "问题", "报修"), limit=32)
        _pick_valid(merged, "description", llm_p.get("description"), lambda cd: len(cd) >= 2)
        if "priority" not in merged and (cp := str(llm_p.get("priority") or "").strip().upper()) in ("P0", "P1", "P2", "P3", "P4"):
            merged["priority"] = cp
        if "department" not in merged and (cd2 := str(llm_p.get("department") or "").strip()):
            merged["department"] = normalize_department_code(cd2)
        if "ticket_type" not in merged and (ct2 := str(llm_p.get("ticket_type") or "").strip().upper()) in TICKET_TYPE_REGISTRY:
            merged["ticket_type"], merged["requires_approval"] = ct2, default_requires_approval(ct2)
    elif tool_name == "send_email":
        _pick_valid(merged, "to_email", llm_p.get("to_email"), lambda ce: bool(_EMAIL_RE.fullmatch(ce)) and ce in combined)
        if not merged.get("to_email"):
            _pick_valid(merged, "_recipient_name", llm_p.get("recipient_name"), lambda cn: _is_valid_person(cn) and cn in combined)
        _pick_valid(merged, "body", llm_p.get("body"), lambda cb: len(cb) >= 3 and cb not in ("系统自动化通知", "通知", "邮件内容"))
        if not merged.get("subject") and merged.get("body"):
            cs = str(llm_p.get("subject") or "").strip()
            merged["subject"] = cs[:48] if len(cs) >= 2 and cs != "系统自动化通知" else str(merged["body"])[:24]
    elif tool_name in ("query_employee", "query_inventory", "search_knowledge_base"):
        k, fn = {"query_employee": ("name", lambda s: _is_valid_person(s) and s in combined), "query_inventory": ("item_name", lambda s: _is_valid_item(s) and s.lower() in combined.lower()), "search_knowledge_base": ("query", lambda s: len(s) >= 2)}[tool_name]
        _pick_valid(merged, k, llm_p.get(k), fn)
    elif tool_name == "grant_system_permission":
        _pick_valid(merged, "system_name", llm_p.get("system_name"), lambda s: len(s) >= 2 and s not in _SYS_STOP)
        if not merged.get("permission_level") and (lv := _norm_perm_level(llm_p.get("permission_level"))) and _norm_perm_level(combined) == lv:
            merged["permission_level"] = lv
        _pick_valid(merged, "reason", llm_p.get("reason"), lambda s: len(s) >= 2 and s not in _SYS_STOP)
    elif tool_name == "submit_reimbursement":
        _pick_valid(merged, "category", llm_p.get("category"), lambda s: len(s) >= 2)
        if "amount" not in merged and has_price and (av := _pos_float(llm_p.get("amount"))) is not None:
            merged["amount"] = round(av, 2)
        _pick_valid(merged, "reason", llm_p.get("reason"), lambda s: len(s) >= 2)
        _pick_valid(merged, "expense_date", llm_p.get("expense_date"), lambda s: bool(_DATE_RE.search(s)))
        _pick_valid(merged, "receipt_no", llm_p.get("receipt_no"), lambda s: len(s) >= 4)
    return merged

_SIMPLE_CLARIFICATIONS: Dict[str, Tuple[str, str, Callable[[str], bool], str]] = {
    "query_employee": ("name", "department", _is_valid_person, "为准确查询员工档案信息，请补充以下信息：\n\n- **员工姓名或工号**：请提供待查询同事的姓名或工号（例如 EMP-1001）\n- **所属部门**（可选，用于同名员工快速筛选）"),
    "query_inventory": ("item_name", "category", _is_valid_item, "为准确查询设备与物料库存，请补充以下信息：\n\n- **设备或物料名称**：请说明需要查询的具体型号或品类（例如 MacBook Pro、显示器、办公椅或无线鼠标）"),
    "search_knowledge_base": ("query", "category", lambda s: len(s.strip()) >= 2, "为准确检索企业规章制度，请补充以下信息：\n\n- **检索主题或关键词**：请说明您希望查询的具体制度名称或业务问题（例如差旅报销标准、备用机借用期限、年假规定等）"),
}

def _fmt_clar(hdr: str, known: List[str], lines: List[str], tail: str) -> str:
    joined_known = "，".join(known)
    return f"{hdr}{f'{chr(10)}{chr(10)}当前已识别信息：{joined_known}。' if joined_known else ''}\n\n{chr(10).join(lines)}\n\n{tail}"

def _validate_and_build_clarification(tool_name: str, raw_slots: Dict[str, Any], metadata: Dict[str, Any], *, extraction_method: str, merged_from_history: bool) -> SlotExtractionResult:
    slots, missing, resolved_hr, clar = dict(raw_slots), [], False, ""
    hr_cands: List[Dict[str, Any]] = []
    if tool_name in ("create_purchase", "approval"):
        item, up = str(slots.get("item_name") or "").strip(), slots.get("unit_price")
        if not (missing := _require_slots(slots, (("item_name", _is_valid_item(item)), ("unit_price", isinstance(up, (int, float)) and float(up) > 0)))):
            qty, unit_p = int(slots.get("quantity") or 1), round(float(slots["unit_price"]), 2)
            return SlotExtractionResult(tool_name, {"item_name": item, "quantity": qty, "unit_price": unit_p, "total_price": round(qty * unit_p, 2), "department": str(slots.get("department") or metadata.get("department") or "未指定部门").strip(), "reason": str(slots.get("reason") or "办公设备采购").strip()}, [], "", extraction_method, False, [], merged_from_history)
        known = ([f"采购物品：{slots['item_name']}"] if slots.get("item_name") else []) + ([f"数量：{slots['quantity']}"] if slots.get("quantity") else [])
        req = (["- **采购物品名称**：请说明具体需要采购的设备、物料或服务名称"] if "item_name" in missing else []) + (["- **预估单价或总预算**：请明确填写预估单价（如「单价 8000 元」）或总预算（如「总价 16000 元」）；为严格遵循采购财务合规与 5,000 元审批门槛核验，系统不自动套用目录参考价"] if "unit_price" in missing else []) + ([] if slots.get("quantity") else ["- **采购数量**（可选，未说明时默认按 1 计）"])
        clar = _fmt_clar("为确保采购申请准确提交并核对审批额度，请补充以下信息：", known, req, "您可直接回复补充信息，我将立即为您继续办理。")
    elif tool_name == "send_email":
        rec_name, rec_dept, not_found = str(slots.get("_recipient_name") or "").strip(), str(slots.get("_recipient_department") or "").strip() or None, ""
        if not slots.get("to_email") and rec_name:
            email, hr_cands = _resolve_email_hr(rec_name, department=rec_dept)
            if email:
                slots["to_email"], resolved_hr = email, True
            else:
                not_found = "" if len(hr_cands) > 1 else rec_name
        if slots.get("body") and not slots.get("subject"):
            slots["subject"] = str(slots["body"])[:24]
        if not (missing := _require_slots(slots, (("to_email", bool(slots.get("to_email"))), ("body", bool(slots.get("body"))), ("subject", bool(slots.get("subject")))))):
            return SlotExtractionResult(tool_name, {k: str(slots[k]).strip() for k in ("to_email", "subject", "body")}, [], "", extraction_method, resolved_hr, hr_cands, merged_from_history)
        lines = [f"- 候选 {i}：{e.get('name', rec_name)}（{e.get('department', '未知部门')} / {e.get('title', '员工')}，邮箱：{e.get('email', '未登记')}）" for i, e in enumerate(hr_cands[:5], 1)] if len(hr_cands) > 1 and "to_email" in missing else (["- **收件人邮箱**：请提供对方的完整企业邮箱地址或核对姓名"] if not_found and "to_email" in missing else (["- **收件人**：请提供收件人邮箱地址或企业内部员工姓名"] if "to_email" in missing else []))
        hdr = f"企业通讯录中存在多位名为「{rec_name}」的同事，为避免误发，请确认具体收件人或直接提供邮箱地址：" if len(hr_cands) > 1 and "to_email" in missing else (f"未在企业通讯录中查询到名为「{not_found}」的员工，为确保邮件准确发送，请补充以下信息：" if not_found and "to_email" in missing else "为确保邮件准确发送，请补充以下信息：")
        if "body" in missing or "subject" in missing:
            lines.append("- **邮件主题与正文**：请说明本次邮件的主题及需要传达的具体内容")
        known_e = ([("收件人：" + (f"{rec_name} ({slots['to_email']})" if rec_name and resolved_hr else str(slots["to_email"])))] if slots.get("to_email") else []) + ([f"主题：{slots['subject']}"] if slots.get("subject") else [])
        clar = _fmt_clar(hdr, known_e, lines, "补充后我将立即为您发送。")
    elif tool_name == "create_ticket":
        title, desc = str(slots.get("title") or "").strip(), str(slots.get("description") or "").strip()
        if not (missing := [k for k, v in (("title", title), ("description", desc)) if not v]):
            dept, rt = normalize_department_code(slots.get("department"), default="IT"), str(slots.get("ticket_type") or "").strip().upper()
            tt, inf_req = (rt, default_requires_approval(rt)) if rt in TICKET_TYPE_REGISTRY else _infer_ticket_type_and_approval(f"{title} {desc}", dept)
            clean_t: Dict[str, Any] = {"title": title, "description": desc, "priority": str(slots.get("priority") or "P3").upper(), "department": dept, "ticket_type": tt, "requires_approval": bool(slots["requires_approval"]) if slots.get("requires_approval") is not None else inf_req}
            if uid := next((u for u in (str(metadata.get("_authenticated_user_id") or metadata.get("user_id") or "").strip(), str(slots.get("applicant_username") or metadata.get("applicant_username") or metadata.get("username") or "").strip()) if u and u != "u_ws_default"), ""):
                clean_t["applicant_username"] = uid
            for dst, keys in (("applicant_name", ("display_name", "applicant_name")), ("applicant_department", ("department", "applicant_department"))):
                if val := next((str(v).strip() for v in (metadata.get(keys[0]), slots.get(dst), metadata.get(keys[1])) if v and str(v).strip()), ""):
                    clean_t[dst] = val
            return SlotExtractionResult(tool_name, clean_t, [], "", extraction_method, False, [], merged_from_history)
        clar = "为确保工单准确派发与处理，请补充以下信息：\n\n- **问题主题与详细描述**：请简要说明具体故障现象、设备借用需求或业务办理事项\n- **紧急程度与受理部门**（可选，如 P1 紧急 / P2 重要 / P3 一般，支持 IT、行政人事、采购、财务、安全、客服六大部门，未说明时将按内容自动归口）\n\n回复后我将立即为您创建工单并返回流转状态与 SLA 承诺。"
    elif tool_name == "grant_system_permission":
        sys_n, lvl, rsn = str(slots.get("system_name") or "").strip(), _norm_perm_level(slots.get("permission_level")), str(slots.get("reason") or "").strip()
        if lvl:
            slots["permission_level"] = lvl
        if not (missing := _require_slots(slots, (("system_name", len(sys_n) >= 2 and sys_n not in _SYS_STOP), ("permission_level", bool(lvl)), ("reason", len(rsn) >= 2 and rsn not in _SYS_STOP)))):
            days = int(slots["duration_days"]) if isinstance(slots.get("duration_days"), (int, float)) and 1 <= int(slots["duration_days"]) <= 365 else 30
            return SlotExtractionResult(tool_name, {"system_name": sys_n, "permission_level": str(lvl), "reason": rsn, "duration_days": days}, [], "", extraction_method, False, [], merged_from_history)
        known = ([f"目标系统：{sys_n}"] if "system_name" not in missing else []) + ([f"权限等级：{lvl}"] if "permission_level" not in missing else [])
        req = (["- **目标系统名称**：请说明需开通权限的系统（如 VPN、GitLab、AWS 控制台等）"] if "system_name" in missing else []) + (["- **权限等级**：请明确为只读（read）、读写（write）或管理员（admin）"] if "permission_level" in missing else []) + (["- **申请事由**：请简要说明申请该权限的业务用途"] if "reason" in missing else [])
        clar = _fmt_clar("为确保系统权限申请准确提交并进入审批流程，请补充以下信息：", known, req, "您可直接回复补充信息，我将立即为您提交权限审批单。")
    elif tool_name == "submit_reimbursement":
        cat, amt_val, rsn = str(slots.get("category") or "").strip(), _pos_float(slots.get("amount")), str(slots.get("reason") or "").strip()
        if not (missing := _require_slots(slots, (("category", len(cat) >= 2), ("amount", amt_val is not None), ("reason", len(rsn) >= 2)))) and amt_val is not None:
            clean_r: Dict[str, Any] = {"category": cat, "amount": round(amt_val, 2), "reason": rsn, **{k: str(slots[k]).strip() for k in ("expense_date", "receipt_no") if slots.get(k)}}
            return SlotExtractionResult(tool_name, clean_r, [], "", extraction_method, False, [], merged_from_history)
        known = ([f"报销类别：{cat}"] if "category" not in missing else []) + ([f"报销金额：￥{amt_val:,.2f}"] if amt_val is not None and "amount" not in missing else [])
        req = (["- **报销类别**：请说明费用类别（如差旅交通费、差旅住宿费、餐饮补贴、办公采购等）"] if "category" in missing else []) + (["- **报销金额**：请明确填写报销金额（如「680 元」），系统不自动预填或编造报销数额"] if "amount" in missing else []) + (["- **报销事由**：请简要说明业务事由或出差行程"] if "reason" in missing else [])
        clar = _fmt_clar("为确保报销申请准确提交并进入财务审批，请补充以下信息：", known, req, "您可直接回复补充信息，我将立即为您提交报销申请。")
    elif tool_name in _SIMPLE_CLARIFICATIONS:
        req_k, opt_k, validator, clar = _SIMPLE_CLARIFICATIONS[tool_name]
        if validator(val := str(slots.get(req_k) or "").strip()):
            return SlotExtractionResult(tool_name, {req_k: val, **({opt_k: (str(slots[opt_k]).strip().upper() if tool_name == "search_knowledge_base" else str(slots[opt_k]).strip())} if slots.get(opt_k) else {})}, [], "", extraction_method, False, [], merged_from_history)
        slots.pop(req_k, None)
        missing.append(req_k)
    pub = {k: v for k, v in slots.items() if not k.startswith("_") and v is not None}
    if tool_name == "send_email":
        pub.update({k: slots[k] for k in ("_recipient_name", "_recipient_department") if slots.get(k)})
    return SlotExtractionResult(tool_name, pub, missing, clar, extraction_method, resolved_hr, hr_cands, merged_from_history)

async def extract_slots_for_tool(tool_name: str, query: str, messages: Sequence[BaseMessage], metadata: Optional[Dict[str, Any]] = None) -> SlotExtractionResult:
    """Extracts and validates semantic slots for a business tool or approval node."""
    meta = dict(metadata or {})
    ctx = detect_pending_clarification_context(messages, meta, current_query=query)
    same = bool(ctx and _same_tool(str(ctx["pending_tool"]), tool_name))
    prior_turns = list(ctx.get("prior_user_turns") or []) if same and ctx else []
    pending_slots = dict(ctx.get("pending_slots") or {}) if same and ctx else {}
    merged = bool(prior_turns or pending_slots)
    turns = [t for t in prior_turns if t and t.strip()]
    if query and query.strip() and (not turns or turns[-1] != query.strip()):
        turns.append(query.strip())
    turns = turns or [query]
    extractors = {"create_purchase": lambda: _extract_purchase_slots(turns, meta), "approval": lambda: _extract_purchase_slots(turns, meta), "create_ticket": lambda: _extract_ticket_slots(turns), "send_email": lambda: _extract_email_slots(turns, is_followup=merged), "query_employee": lambda: _extract_employee_slots(turns, is_followup=merged), "query_inventory": lambda: _extract_inventory_slots(turns, is_followup=merged), "search_knowledge_base": lambda: _extract_kb_slots(turns), "grant_system_permission": lambda: _extract_permission_slots(turns, is_followup=merged), "submit_reimbursement": lambda: _extract_reimbursement_slots(turns, is_followup=merged)}
    det_slots = extractors[tool_name]() if tool_name in extractors else {}
    for k, v in pending_slots.items():
        if v is not None:
            det_slots.setdefault(k, v)
    res = _validate_and_build_clarification(tool_name, det_slots, meta, extraction_method="deterministic", merged_from_history=merged)
    if not res.is_complete and getattr(settings, "SLOT_EXTRACTOR_LLM_ENABLED", True):
        t_sec = max(0.05, float(getattr(settings, "SLOT_EXTRACTOR_LLM_TIMEOUT", 2.5)))
        msgs = [SystemMessage(content=f"你是企业语义槽位提取器。目标工具：{tool_name}。仅输出合法 JSON：{_LLM_SCHEMAS.get(tool_name, '{}')}。严禁编造或套用目录价格(unit_price/total_price)，未提及填 null。"), HumanMessage(content="\n".join(f"用户第 {i + 1} 轮：{t}" for i, t in enumerate(turns)))]
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", re.sub(r"<think>.*?</think>", "", (await _invoke_slot_extractor_llm(msgs, timeout_sec=t_sec)) or "", flags=re.S | re.I).strip(), flags=re.I)
        s, e = cleaned.find("{"), cleaned.rfind("}")
        try:
            parsed = obj if s != -1 and e > s and isinstance(obj := json.loads(cleaned[s : e + 1]), dict) else None
        except (json.JSONDecodeError, ValueError):
            parsed = None
        if parsed:
            res = _validate_and_build_clarification(tool_name, _merge_llm_slots_safely(tool_name, det_slots, parsed, turns), meta, extraction_method="hybrid_llm", merged_from_history=merged)
    try:
        record_slot_extraction_event(is_complete=res.is_complete, extraction_method=res.extraction_method, merged_from_history=res.merged_from_history)
    except Exception:
        pass
    return res
"""HyDE (Hypothetical Document Embeddings) Generator for Enterprise Policy Retrieval.

Bridges the semantic and lexical gap between colloquial employee questions
and formal SOP prose/Markdown tables by synthesizing an ephemeral hypothetical
policy passage used ONLY for retrieval (dense vector blending, weighted BM25
expansion, and HyDE-aware reranking). NEVER injected into LLM generation context.
"""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
import logging
import re
import threading
import time
from typing import Dict, List, Optional, Sequence, Tuple

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from backend.core.http_pool import close_if_not_pooled
from backend.core.llm import get_hyde_llm
from backend.core.metrics import record_hyde_event
from backend.core.resilience import async_retry_with_backoff
from backend.core.runtime_config import get_runtime_config

logger = logging.getLogger(__name__)

_VALID_DOMAINS: Tuple[str, ...] = (
    "IT",
    "PROCUREMENT",
    "HR",
    "FINANCE",
    "SECURITY",
    "CS",
)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
_THINK_OPEN_RE = re.compile(r"<think>.*$", flags=re.DOTALL | re.IGNORECASE)

_DOMAIN_DETECTION_TERMS: Dict[str, Tuple[str, ...]] = {
    "IT": (
        "设备",
        "分配",
        "配备",
        "配发",
        "标配",
        "标准配置",
        "电脑",
        "笔记本",
        "显示器",
        "macbook",
        "thinkpad",
        "备用机",
        "借用",
        "ux",
        "ui/ux",
        "开发机",
        "vpn",
        "ztna",
        "mfa",
        "域账号",
        "密码",
        "故障",
        "sla",
        "开源",
        "密钥",
        "换新",
        "外设",
        "硬件",
        "办公硬件",
        "网络",
        "运维",
    ),
    "PROCUREMENT": (
        "采购",
        "供应商",
        "比价",
        "三方比价",
        "招标",
        "招投标",
        "rfp",
        "合同",
        "验收",
        "固定资产",
        "对账",
        "cfo",
        "vp",
        "紧急采购",
        "违约金",
        "首付款",
        "回扣",
        "反腐败",
        "买一批",
        "购买",
        "批准",
        "审批",
        "领导",
    ),
    "HR": (
        "考勤",
        "打卡",
        "年假",
        "年休假",
        "病假",
        "婚假",
        "产假",
        "陪产假",
        "育儿假",
        "事假",
        "请假",
        "迟到",
        "早退",
        "旷工",
        "绩效",
        "pip",
        "okr",
        "职级",
        "晋升",
        "答辩",
        "体检",
        "医疗险",
        "团建",
        "试用期",
        "离职",
        "社保",
        "公积金",
        "福利",
    ),
    "FINANCE": (
        "报销",
        "差旅",
        "住宿",
        "酒店",
        "一类城市",
        "一线城市",
        "二类城市",
        "二线城市",
        "三类城市",
        "三线城市",
        "机票",
        "高铁",
        "餐补",
        "打车",
        "市内交通",
        "商务招待",
        "宴请",
        "发票",
        "税号",
        "纳税人识别号",
        "开户银行",
    ),
    "SECURITY": (
        "数据安全",
        "安全分级",
        "密级",
        "绝密",
        "机密",
        "加密",
        "脱敏",
        "公有云大模型",
        "外部大模型",
        "chatgpt",
        "llm",
        "pii",
        "保密",
        "泄密",
        "审计日志",
        "dlp",
        "aes-256",
    ),
    "CS": (
        "客服",
        "售后",
        "客户投诉",
        "投诉",
        "客户退款",
        "退款",
        "赔偿",
        "赔付",
        "代金券",
        "critical",
        "major",
        "minor",
        "工单分级",
        "升级矩阵",
    ),
}

_HYDE_SYSTEM_PROMPT = (
    "你是企业内部规章制度文档助手。请根据员工提问，撰写一段80至160字的规范企业制度或SOP摘要段落"
    "（使用正式制度术语、章节标题与表格字段名，仅用于辅助向量检索召回）。\n"
    "要求：\n"
    "1. 直接输出制度摘要正文，禁止输出思考过程、Markdown代码块或多余寒暄。\n"
    "2. 严禁编造具体虚假数字或虚假工号，重点还原制度章节语义、岗位/角色与事项分类、标准配置矩阵及流程名词。"
)


@dataclass
class HyDEResult:
    """Ephemeral output produced by HyDEGenerator for retrieval assistance only."""

    original_query: str
    hyde_document: str
    method: str
    domain: str
    cache_hit: bool = False
    latency_ms: float = 0.0
    fallback_triggered: bool = False
    unified_pass: bool = False


class HyDEGenerator:
    """Thread-safe HyDE generator with bounded LRU cache, non-thinking LLM path, and 6-domain fallback."""

    def __init__(self, max_cache_size: int = 128) -> None:
        self._max_cache_size = max(1, int(max_cache_size))
        self._cache: OrderedDict[Tuple[str, str, Tuple[str, ...]], HyDEResult] = OrderedDict()
        self._lock = threading.RLock()

    def clear_cache(self) -> None:
        """Clears the bounded HyDE LRU cache (useful for test isolation or config reset)."""
        with self._lock:
            self._cache.clear()

    def _normalize_domain(self, domain: Optional[str]) -> str:
        cleaned = (domain or "").strip().upper()
        if cleaned in _VALID_DOMAINS:
            return cleaned
        return "GENERAL"

    def _resolve_domain(
        self,
        query: str,
        primary_domain: Optional[str] = None,
        domains: Optional[Sequence[str]] = None,
    ) -> str:
        """Resolves primary enterprise domain from explicit hints or lightweight keyword matching."""
        norm_primary = self._normalize_domain(primary_domain)
        if norm_primary != "GENERAL":
            return norm_primary

        if domains:
            for dom in domains:
                candidate = self._normalize_domain(dom)
                if candidate != "GENERAL":
                    return candidate

        q_lower = (query or "").lower()
        best_domain = "GENERAL"
        best_hits = 0
        for dom in _VALID_DOMAINS:
            hits = 0
            for kw in _DOMAIN_DETECTION_TERMS[dom]:
                if kw.isascii():
                    if re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", q_lower):
                        hits += 1
                elif kw in q_lower:
                    hits += 1
            if hits > best_hits:
                best_hits = hits
                best_domain = dom
        return best_domain

    def _build_cache_key(
        self,
        query: str,
        resolved_domain: str,
        domains: Optional[Sequence[str]] = None,
    ) -> Tuple[str, str, Tuple[str, ...]]:
        norm_query = re.sub(r"\s+", " ", (query or "").strip()).lower()
        norm_domains = tuple(
            sorted(
                {
                    self._normalize_domain(d)
                    for d in (domains or [])
                    if self._normalize_domain(d) != "GENERAL"
                }
            )
        )
        return (norm_query, resolved_domain, norm_domains)

    def _get_cached(
        self,
        cache_key: Tuple[str, str, Tuple[str, ...]],
    ) -> Optional[HyDEResult]:
        with self._lock:
            cached = self._cache.get(cache_key)
            if cached is None:
                return None
            self._cache.move_to_end(cache_key)
            return HyDEResult(
                original_query=cached.original_query,
                hyde_document=cached.hyde_document,
                method=cached.method,
                domain=cached.domain,
                cache_hit=True,
                latency_ms=0.0,
                fallback_triggered=False,
                unified_pass=cached.unified_pass,
            )

    def _put_cached(
        self,
        cache_key: Tuple[str, str, Tuple[str, ...]],
        result: HyDEResult,
    ) -> None:
        if not result.hyde_document:
            return
        with self._lock:
            self._cache[cache_key] = HyDEResult(
                original_query=result.original_query,
                hyde_document=result.hyde_document,
                method=result.method,
                domain=result.domain,
                cache_hit=False,
                latency_ms=result.latency_ms,
                fallback_triggered=result.fallback_triggered,
                unified_pass=result.unified_pass,
            )
            self._cache.move_to_end(cache_key)
            while len(self._cache) > self._max_cache_size:
                self._cache.popitem(last=False)

    @staticmethod
    def _clean_llm_output(raw_text: str) -> str:
        """Strips residual <think> reasoning tags and collapses excessive whitespace."""
        cleaned = _THINK_BLOCK_RE.sub("", raw_text or "")
        cleaned = _THINK_OPEN_RE.sub("", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned[:480]

    @staticmethod
    def _extract_focus_terms(query: str) -> str:
        terms = re.findall(r"[A-Za-z0-9/_-]+|[\u4e00-\u9fff]{2,8}", query or "")
        deduped: List[str] = []
        seen = set()
        for t in terms:
            tl = t.lower()
            if tl not in seen and len(t) >= 2:
                seen.add(tl)
                deduped.append(t)
        return " ".join(deduped[:10])

    def _synthesize_domain_passage(
        self,
        query: str,
        domain: str,
        sub_queries: Optional[Sequence[str]] = None,
    ) -> str:
        """Synthesizes domain-adaptive formal enterprise SOP prose without hardcoding Q&A answers."""
        q_lower = (query or "").lower()
        focus_terms = self._extract_focus_terms(query)
        sub_hint = " ".join(str(sq).strip() for sq in (sub_queries or [])[:2] if str(sq).strip())

        if domain == "IT":
            if any(k in q_lower for k in ("备用机", "借备用机", "借机", "临时设备", "借用", "外借", "续借", "归还", "超期", "押金")):
                return (
                    "IT运维与临时办公设备借用规范：员工因出差、维修申请临时备用机或外借设备，须遵守最长借用期限、续借审批、"
                    "免押金管理、超期未归还权限冻结与绩效扣减规则，归还时需完成数据安全擦除与资产核验。"
                    f" {focus_terms}".strip()
                )
            if any(k in q_lower for k in ("配备", "配发", "分配", "标配", "配置", "入职", "设备", "ux", "设计师", "开发", "电脑", "显示器", "外设", "硬件", "岗位", "角色", "换新")):
                return (
                    "IT运维与资产借用指南（2.1 新员工入职设备标准配置矩阵）：办公硬件设备全生命周期领用与归还 SOP 按岗位类别与角色"
                    "为新员工配发标准配置电脑、外接显示器及配套外设与办公物资，涵盖研发/算法工程师、UI/UX设计师、商务/市场/HR及实习生/临时人员等"
                    "岗位类别的标准配置（MacBook Pro/Air、ThinkPad、Dell 4K显示器、键鼠外设）与资产换新周期。"
                    f" {focus_terms}".strip()
                )
            if any(k in q_lower for k in ("vpn", "ztna", "零信任", "密码", "域账号", "mfa", "开源", "密钥")):
                return (
                    "企业信息安全与系统权限规范：远程办公须通过零信任ZTNA或VPN认证并开启MFA多因素认证，遵守域账号密码复杂度与定期更换策略、"
                    "会话超时及DLP审计要求；研发软件须严守开源协议合规与代码密钥安全扫描红线。"
                    f" {focus_terms}".strip()
                )
            return (
                "IT运维服务与故障分级响应SLA规范：IT服务支持涵盖硬件设备配置与领用、VPN及账号权限管理、P0至P4故障分级响应SLA、"
                "工单报修流转与信息安全合规要求。"
                f" {focus_terms}".strip()
            )

        if domain == "PROCUREMENT":
            return (
                "企业采购与审批管理SOP：涵盖采购立项申请、多级审批权限矩阵（部门主管、部门总监、财务总监、CFO及VP会签权限上限）、"
                "供应商准入资质审查、三方比价与招投标RFP流程、采购合同法务审查（违约金、首付款与账期）、到货固定资产验收、"
                "财务三方对账划款以及紧急采购绿色通道合规条款。"
                f" {focus_terms}".strip()
            )

        if domain == "HR":
            return (
                "企业行政与人事规章制度：涵盖员工考勤弹性打卡与补卡豁免、带薪年休假（按工龄/司龄计提）、带薪病假（医疗证明）、"
                "婚假/产假/陪产假/育儿假及事假审批流、P/M双通道职级晋升答辩评审周期、OKR与360度绩效考核及PIP改进计划、"
                "商业医疗险、健康体检、团建费与试用期转正离职交接规范。"
                f" {focus_terms}".strip()
            )

        if domain == "FINANCE":
            return (
                "企业财务制度与员工差旅报销标准：明确一类、二类、三类城市差旅住宿上限及职级标准、飞机经济舱/公务舱与高铁席别、"
                "伙食包干与交通补贴、夜间加班打车与市内交通报销、商务招待宴请事前申请与陪餐标准、"
                "增值税发票抬头与纳税人识别号开票规范以及报销提交时限与超期处罚规定。"
                f" {focus_terms}".strip()
            )

        if domain == "SECURITY":
            return (
                "企业数据安全与保密合规制度：建立绝密、机密、内部、公开四级数据资产分类分级体系，明确AES-256存储加密与TLS传输、"
                "权限最小化与涉密外发审批、严禁向外部公有云大模型LLM输入敏感PII与业务数据、内部AI助手Agent高危操作人工审批中断"
                "及审计日志合规留存期限要求。"
                f" {focus_terms}".strip()
            )

        if domain == "CS":
            return (
                "企业客户服务与售后支持SOP：定义客服工单Critical、Major、Minor三级故障响应与解决SLA矩阵，明确L1/L2/L3分级升级流转机制、"
                "客户退款与赔偿分级授权限额、投诉升级处理、回访满意度跟踪及对外合规服务话术规范。"
                f" {focus_terms}".strip()
            )

        extra = f" {sub_hint}" if sub_hint and sub_hint != query else ""
        return (
            "企业标准操作规程(SOP)与内部管理制度汇编：明确适用对象、岗位类别、审批权限矩阵、业务办理流程、合规标准及责任部门。"
            f" {focus_terms}{extra}".strip()
        )

    def _record_telemetry(
        self,
        result: HyDEResult,
        started: float,
        override_latency_ms: Optional[float] = None,
    ) -> HyDEResult:
        elapsed_ms = (
            round(max(0.0, float(override_latency_ms)), 2)
            if override_latency_ms is not None and override_latency_ms > 0
            else round(max(0.0, (time.perf_counter() - started) * 1000.0), 2)
        )
        result.latency_ms = elapsed_ms
        try:
            record_hyde_event(
                query=result.original_query,
                hyde_excerpt=result.hyde_document or result.original_query,
                method=result.method,
                domain=result.domain,
                cache_hit=result.cache_hit,
                fallback_triggered=result.fallback_triggered,
                latency_ms=elapsed_ms,
                unified_pass=result.unified_pass,
            )
        except Exception as exc:
            logger.debug("[HyDE] Telemetry recording skipped: %s", exc)
        return result

    def adopt_unified_result(
        self,
        query: str,
        hyde_document: str,
        primary_domain: Optional[str] = None,
        domains: Optional[Sequence[str]] = None,
        latency_ms: float = 0.0,
        _record_telemetry: bool = True,
    ) -> HyDEResult:
        """Adopts a HyDE passage produced in the unified Rewriter+HyDE pass with zero extra LLM calls."""
        started = time.perf_counter()
        cleaned_query = (query or "").strip()
        resolved_domain = self._resolve_domain(cleaned_query, primary_domain, domains)
        runtime_cfg = get_runtime_config()

        if not runtime_cfg.hyde_enabled or not cleaned_query:
            res = HyDEResult(
                original_query=cleaned_query,
                hyde_document="",
                method="disabled",
                domain=resolved_domain,
                cache_hit=False,
                fallback_triggered=False,
                unified_pass=False,
            )
            return self._record_telemetry(res, started) if _record_telemetry else res

        cleaned_doc = self._clean_llm_output(hyde_document or "")
        if len(cleaned_doc) < 12:
            return self.generate_fallback(
                query=cleaned_query,
                primary_domain=resolved_domain,
                domains=domains,
                fallback_triggered=True,
                _record_telemetry=_record_telemetry,
            )

        result = HyDEResult(
            original_query=cleaned_query,
            hyde_document=cleaned_doc,
            method="llm",
            domain=resolved_domain,
            cache_hit=False,
            latency_ms=round(max(0.0, float(latency_ms)), 2),
            fallback_triggered=False,
            unified_pass=True,
        )
        cache_key = self._build_cache_key(cleaned_query, resolved_domain, domains)
        self._put_cached(cache_key, result)
        return (
            self._record_telemetry(
                result,
                started,
                override_latency_ms=latency_ms if latency_ms > 0 else None,
            )
            if _record_telemetry
            else result
        )

    def generate_fallback(
        self,
        query: str,
        primary_domain: Optional[str] = None,
        domains: Optional[Sequence[str]] = None,
        sub_queries: Optional[Sequence[str]] = None,
        fallback_triggered: bool = True,
        _record_telemetry: bool = True,
    ) -> HyDEResult:
        """Synthesizes deterministic 6-domain/general fallback HyDE passage with zero LLM calls."""
        started = time.perf_counter()
        det_res = self.generate(
            query=query,
            primary_domain=primary_domain,
            domains=domains,
            sub_queries=sub_queries,
            _record_telemetry=False,
        )
        det_res.fallback_triggered = bool(fallback_triggered) if det_res.method != "disabled" else False
        det_res.unified_pass = False
        return self._record_telemetry(det_res, started) if _record_telemetry else det_res

    def generate(
        self,
        query: str,
        primary_domain: Optional[str] = None,
        domains: Optional[Sequence[str]] = None,
        sub_queries: Optional[Sequence[str]] = None,
        _record_telemetry: bool = True,
    ) -> HyDEResult:
        """Generates a hypothetical policy passage synchronously via the deterministic SOP engine."""
        started = time.perf_counter()
        cleaned_query = (query or "").strip()
        resolved_domain = self._resolve_domain(cleaned_query, primary_domain, domains)
        runtime_cfg = get_runtime_config()

        if not runtime_cfg.hyde_enabled or not cleaned_query:
            res = HyDEResult(
                original_query=cleaned_query,
                hyde_document="",
                method="disabled",
                domain=resolved_domain,
                cache_hit=False,
                fallback_triggered=False,
            )
            return self._record_telemetry(res, started) if _record_telemetry else res

        cache_key = self._build_cache_key(cleaned_query, resolved_domain, domains)
        cached = self._get_cached(cache_key)
        if cached is not None:
            return self._record_telemetry(cached, started) if _record_telemetry else cached

        passage = self._synthesize_domain_passage(cleaned_query, resolved_domain, sub_queries)
        if domains and len(domains) >= 2:
            secondary_dom = self._normalize_domain(domains[1])
            if secondary_dom not in ("GENERAL", resolved_domain):
                sec_passage = self._synthesize_domain_passage(cleaned_query, secondary_dom, sub_queries)
                passage = f"{passage} {sec_passage[:160]}".strip()

        result = HyDEResult(
            original_query=cleaned_query,
            hyde_document=passage,
            method="deterministic",
            domain=resolved_domain,
            cache_hit=False,
            fallback_triggered=False,
        )
        self._put_cached(cache_key, result)
        return self._record_telemetry(result, started) if _record_telemetry else result

    def _build_llm_messages(
        self,
        query: str,
        resolved_domain: str,
        sub_queries: Optional[Sequence[str]] = None,
    ) -> List[BaseMessage]:
        lines = [
            f"【推断业务域】: {resolved_domain}",
            f"【员工提问】: {query}",
        ]
        if sub_queries:
            compact_subs = " | ".join(str(sq).strip() for sq in sub_queries[:3] if str(sq).strip())
            if compact_subs:
                lines.append(f"【检索子线索】: {compact_subs}")
        return [
            SystemMessage(content=_HYDE_SYSTEM_PROMPT),
            HumanMessage(content="\n".join(lines)),
        ]

    async def agenerate(
        self,
        query: str,
        primary_domain: Optional[str] = None,
        domains: Optional[Sequence[str]] = None,
        sub_queries: Optional[Sequence[str]] = None,
        _record_telemetry: bool = True,
    ) -> HyDEResult:
        """Generates a hypothetical policy passage asynchronously using non-thinking LLM with deterministic fallback."""
        started = time.perf_counter()
        cleaned_query = (query or "").strip()
        resolved_domain = self._resolve_domain(cleaned_query, primary_domain, domains)
        runtime_cfg = get_runtime_config()

        if not runtime_cfg.hyde_enabled or not cleaned_query:
            res = HyDEResult(
                original_query=cleaned_query,
                hyde_document="",
                method="disabled",
                domain=resolved_domain,
                cache_hit=False,
                fallback_triggered=False,
            )
            return self._record_telemetry(res, started) if _record_telemetry else res

        cache_key = self._build_cache_key(cleaned_query, resolved_domain, domains)
        cached = self._get_cached(cache_key)
        if cached is not None:
            return self._record_telemetry(cached, started) if _record_telemetry else cached

        timeout_sec = max(0.2, float(getattr(runtime_cfg, "hyde_llm_timeout", 5.0)))
        hyde_llm = get_hyde_llm(timeout_sec=timeout_sec, max_tokens=220)
        if hyde_llm is None:
            det_res = self.generate(
                query=cleaned_query,
                primary_domain=resolved_domain,
                domains=domains,
                sub_queries=sub_queries,
                _record_telemetry=False,
            )
            return self._record_telemetry(det_res, started) if _record_telemetry else det_res

        prompt_messages = self._build_llm_messages(cleaned_query, resolved_domain, sub_queries)
        async_client = getattr(hyde_llm, "http_async_client", None)
        fallback_triggered = False
        llm_passage = ""

        try:
            response = await asyncio.wait_for(
                async_retry_with_backoff(
                    lambda: hyde_llm.ainvoke(
                        prompt_messages,
                        config={"callbacks": [], "tags": ["internal_hyde"]},
                    ),
                    semaphore_name="llm",
                ),
                timeout=timeout_sec,
            )
            raw_content = response.content if hasattr(response, "content") else response
            llm_passage = self._clean_llm_output(
                raw_content if isinstance(raw_content, str) else str(raw_content)
            )
            if len(llm_passage) < 12:
                fallback_triggered = True
                llm_passage = ""
        except asyncio.TimeoutError:
            logger.warning(
                "[HyDE] Lightweight HyDE LLM timed out after %.2fs; falling back to deterministic SOP synthesizer.",
                timeout_sec,
            )
            fallback_triggered = True
        except Exception as exc:
            logger.debug(
                "[HyDE] Lightweight HyDE LLM unavailable (%s); falling back to deterministic SOP synthesizer.",
                exc,
            )
            fallback_triggered = True
        finally:
            await close_if_not_pooled(async_client)

        if llm_passage:
            result = HyDEResult(
                original_query=cleaned_query,
                hyde_document=llm_passage,
                method="llm",
                domain=resolved_domain,
                cache_hit=False,
                fallback_triggered=False,
            )
            self._put_cached(cache_key, result)
            return self._record_telemetry(result, started) if _record_telemetry else result

        det_res = self.generate(
            query=cleaned_query,
            primary_domain=resolved_domain,
            domains=domains,
            sub_queries=sub_queries,
            _record_telemetry=False,
        )
        det_res.fallback_triggered = fallback_triggered
        return self._record_telemetry(det_res, started) if _record_telemetry else det_res


_global_hyde_generator: Optional[HyDEGenerator] = None


def get_hyde_generator() -> HyDEGenerator:
    """Returns process-wide singleton HyDEGenerator with shared bounded LRU cache."""
    global _global_hyde_generator
    if _global_hyde_generator is None:
        _global_hyde_generator = HyDEGenerator()
    return _global_hyde_generator

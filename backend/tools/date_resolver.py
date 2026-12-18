"""Deterministic Chinese Colloquial & Calendar Date Resolver anchored on server date.today()."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
import math
import re
from typing import Any, List, Optional, Tuple

_WEEKDAY_IDX = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
_IDX_TO_CN = ("一", "二", "三", "四", "五", "六", "日")
_CN_NUM_MAP = {
    "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HALF_DAY_PAT = r"(上午|下午|早上|傍晚|中午)"
_WEEK_PREFIX = r"(?:下下|下|本|这|上)?"
_WEEK_WORD = r"(?:周|星期|礼拜)"
_SINGLE_TOKEN_PAT = (
    r"(?:\d{4}[-/年]\d{1,2}[-/月]\d{1,2}[日号]?"
    r"|\d{1,2}月\d{1,2}[日号]?"
    r"|大后天|后天|明天|今天|今日|昨天|昨日|前天"
    rf"|{_WEEK_PREFIX}{_WEEK_WORD}[一二三四五六日天])"
)
_INVALID_EXPLICIT_ISO_RE = re.compile(r"(?<!\d)(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})[日号]?")
_INVALID_EXPLICIT_MD_RE = re.compile(r"(?<!\d)(\d{1,2})月(\d{1,2})[日号]?")

_EXPLICIT_FULL_RANGE_RE = re.compile(
    rf"({_SINGLE_TOKEN_PAT})\s*(?:到|至|-|~|—)\s*({_SINGLE_TOKEN_PAT})"
)
_SHARED_MONTH_RANGE_RE = re.compile(
    r"(?<!\d)(?:(\d{4})[-/年])?(\d{1,2})月(\d{1,2})[日号]?\s*(?:到|至|-|~|—)\s*(\d{1,2})[日号]?(?!\d|月)"
)
_SHARED_MONTH_LIST_RE = re.compile(
    r"(?<!\d)(?:(\d{4})[-/年])?(\d{1,2})月(\d{1,2})[日号]?(?:\s*[、,，和与及]\s*(\d{1,2})[日号]?(?!\d|月)){1,6}"
)
_SHARED_MONTH_LIST_ITEM_RE = re.compile(r"(\d{1,2})")
_MULTI_WEEKDAY_RE = re.compile(
    rf"({_WEEK_PREFIX})({_WEEK_WORD})([一二三四五六日天])"
    rf"((?:\s*[、,，和与及]?\s*(?:(?:{_WEEK_PREFIX}{_WEEK_WORD})[一二三四五六日天]|[一二三四五六日]|(?<=六)天)){{1,6}})"
    r"(?:\s*(?:这)?([一二两三四五六七]|\d+)\s*天)?"
)
_MULTI_WEEKDAY_PART_RE = re.compile(
    rf"((?:{_WEEK_PREFIX})?{_WEEK_WORD})?([一二三四五六日天])"
)
_REL_MULTI_RULES: Tuple[Tuple[re.Pattern[str], int, int, str, str], ...] = (
    (re.compile(r"(?:明\s*[、,，和与及]?\s*后\s*(?:两|2)?\s*天|明天\s*[、,，和与及]?\s*后天)"), 1, 2, "明天", "后天"),
    (re.compile(r"(?:今\s*[、,，和与及]?\s*明\s*(?:两|2)?\s*天|今天\s*[、,，和与及]?\s*明天)"), 0, 1, "今天", "明天"),
    (re.compile(r"(?:后天\s*[、,，和与及]?\s*大后天)"), 2, 3, "后天", "大后天"),
    (re.compile(r"(?:昨\s*[、,，和与及]?\s*前\s*(?:两|2)?\s*天|前天\s*[、,，和与及]?\s*昨天|昨天\s*[、,，和与及]?\s*前天)"), -2, -1, "前天", "昨天"),
)
_OFFSET_DURATION_RE = re.compile(
    rf"({_SINGLE_TOKEN_PAT})\s*(起|开始)?\s*(?:请|休|连休|连续|共)?\s*(\d+(?:\.\d+)?|[一二两三四五六七八九十]+)\s*(?:个?工作)?天(半)?"
)
_SINGLE_WITH_HALF_RE = re.compile(rf"({_SINGLE_TOKEN_PAT})\s*{_HALF_DAY_PAT}?")
_COLLOQUIAL_CUE_RE = re.compile(
    r"(?:(?:下下|下|本|这|上)?(?:周|星期|礼拜)[一二三四五六日天]\s*[、,，和与及]?\s*(?:(?:下下|下|本|这|上)?(?:周|星期|礼拜))?[一二三四五六日]"
    r"|(?:明\s*[、,，和与及]?\s*后\s*(?:两|2)?\s*天|明天\s*[、,，和与及]?\s*后天)"
    r"|(?:今\s*[、,，和与及]?\s*明\s*(?:两|2)?\s*天|今天\s*[、,，和与及]?\s*明天)"
    r"|(?:后天\s*[、,，和与及]?\s*大后天)"
    r"|(?:昨\s*[、,，和与及]?\s*前\s*(?:两|2)?\s*天|前天\s*[、,，和与及]?\s*昨天|昨天\s*[、,，和与及]?\s*前天)"
    r"|(?:大后天|明天|后天|今天|下周[一二三四五六日天]|本周[一二三四五六日天])\s*(?:起|开始)"
    r"|\d{1,2}月\d{1,2}[日号]?\s*[、,，和与及]\s*\d{1,2}[日号]?"
    r"|(?:下|本|这|上)礼拜[一二三四五六日天]|星期[一二三四五六日天])"
)


def _fmt_num(val: float) -> str:
    return str(int(val)) if float(val).is_integer() else f"{val:.1f}"


def _parse_small_cn_or_float(tok: str) -> Optional[float]:
    s = tok.strip()
    try:
        v = float(s)
        return v if v > 0 else None
    except ValueError:
        pass
    if s in _CN_NUM_MAP:
        return float(_CN_NUM_MAP[s])
    if s.startswith("十") and len(s) == 2 and s[1] in _CN_NUM_MAP:
        return float(10 + _CN_NUM_MAP[s[1]])
    return None


def is_iso_date(val: Any) -> bool:
    """Returns True strictly when val is a valid YYYY-MM-DD calendar date."""
    s = str(val or "").strip()
    if not _ISO_DATE_RE.fullmatch(s):
        return False
    try:
        date.fromisoformat(s)
        return True
    except ValueError:
        return False


def format_today_calendar_anchor(today: Optional[date] = None) -> str:
    """Formats server calendar anchor as 'YYYY-MM-DD（周X）' for LLM prompts."""
    ref = today or date.today()
    return f"{ref.isoformat()}（周{_IDX_TO_CN[ref.weekday()]}）"


def _count_workdays(start: date, end: date) -> int:
    if end < start:
        return 0
    total = 0
    cur = start
    while cur <= end:
        if cur.weekday() < 5:
            total += 1
        cur += timedelta(days=1)
    return total


def _relative_weekday_label(target: date, ref: date) -> str:
    delta = (target - ref).days
    if delta == 0:
        return "今天"
    if delta == 1:
        return "明天"
    if delta == 2:
        return "后天"
    if delta == 3:
        return "大后天"
    if delta == -1:
        return "昨天"
    if delta == -2:
        return "前天"
    ref_mon = ref - timedelta(days=ref.weekday())
    tgt_mon = target - timedelta(days=target.weekday())
    week_diff = (tgt_mon - ref_mon).days // 7
    wd_cn = _IDX_TO_CN[target.weekday()]
    if week_diff == 0:
        return f"本周{wd_cn}"
    if week_diff == 1:
        return f"下周{wd_cn}"
    if week_diff == -1:
        return f"上周{wd_cn}"
    return f"周{wd_cn}"


def _build_range(
    dt1: date,
    dt2: date,
    ref: date,
    *,
    days: Optional[float] = None,
    start_label: str = "",
    end_label: str = "",
    half_day: Optional[str] = None,
    is_colloquial: bool = False,
    raw_start: str = "",
    raw_end: str = "",
    raw_text: str = "",
) -> ResolvedDateRange:
    cal_days = max(1, (dt2 - dt1).days + 1)
    if days is not None:
        eff_days = round(float(days), 2)
    elif dt1 == dt2 and half_day:
        eff_days = 0.5
    else:
        eff_days = float(cal_days)
    s_lbl = start_label or _relative_weekday_label(dt1, ref)
    e_lbl = end_label or _relative_weekday_label(dt2, ref)
    return ResolvedDateRange(
        start_date=dt1.isoformat(),
        end_date=dt2.isoformat(),
        days=eff_days,
        calendar_days=cal_days,
        workdays=_count_workdays(dt1, dt2),
        start_label=s_lbl,
        end_label=e_lbl,
        half_day=half_day,
        is_colloquial=is_colloquial,
        raw_start=raw_start,
        raw_end=raw_end,
        raw_text=raw_text,
    )


@dataclass(frozen=True)
class ResolvedDateRange:
    start_date: str
    end_date: str
    days: float
    calendar_days: int
    workdays: int
    start_label: str = ""
    end_label: str = ""
    half_day: Optional[str] = None
    is_colloquial: bool = False
    raw_start: str = ""
    raw_end: str = ""
    raw_text: str = ""

    def format_display(self) -> str:
        """Formats readable Chinese date range with concrete ISO dates and weekday labels."""
        d_str = _fmt_num(self.days)
        if self.start_date == self.end_date:
            lbl = self.start_label
            if self.half_day and self.half_day not in lbl:
                lbl = f"{lbl}{self.half_day}" if lbl else self.half_day
            part = f"{self.start_date}（{lbl}）" if lbl else self.start_date
            return f"{part}，共 {d_str} 天"
        s_part = f"{self.start_date}（{self.start_label}）" if self.start_label else self.start_date
        e_part = f"{self.end_date}（{self.end_label}）" if self.end_label else self.end_date
        return f"{s_part}至 {e_part}，共 {d_str} 天"

    def format_single_display(self) -> str:
        """Formats a single concrete ISO date with readable weekday/relative annotation."""
        return f"{self.start_date}（{self.start_label}）" if self.start_label else self.start_date


def _rollover_month_day(month: int, day: int, ref: date, *, prefer_past: bool) -> Optional[date]:
    try:
        cand = date(ref.year, month, day)
    except ValueError:
        if month == 2 and day == 29:
            for y in (ref.year + 1, ref.year - 1):
                try:
                    c2 = date(y, month, day)
                    if (not prefer_past and c2 >= ref) or (prefer_past and c2 <= ref):
                        return c2
                except ValueError:
                    continue
        return None
    if prefer_past and (cand - ref).days > 180:
        try:
            return date(ref.year - 1, month, day)
        except ValueError:
            return cand
    if not prefer_past and (cand - ref).days < -180:
        try:
            return date(ref.year + 1, month, day)
        except ValueError:
            return cand
    return cand


def _week_offset_for_prefix(prefix: str, wd_idx: int, ref: date, *, prefer_past: bool) -> int:
    if prefix == "下下":
        return 14 + wd_idx
    if prefix == "下":
        return 7 + wd_idx
    if prefix in ("本", "这"):
        return wd_idx
    if prefix == "上":
        return wd_idx - 7
    if prefer_past:
        return wd_idx if wd_idx <= ref.weekday() else wd_idx - 7
    return wd_idx if wd_idx >= ref.weekday() else 7 + wd_idx


def _parse_single_token(
    token: str,
    ref: date,
    *,
    prefer_past: bool = False,
    inherited_week_mon: Optional[date] = None,
    min_date: Optional[date] = None,
) -> Optional[Tuple[date, str]]:
    s = token.strip()
    if s in ("今天", "今日"):
        return ref, "今天"
    if s == "明天":
        return ref + timedelta(days=1), "明天"
    if s == "后天":
        return ref + timedelta(days=2), "后天"
    if s == "大后天":
        return ref + timedelta(days=3), "大后天"
    if s in ("昨天", "昨日"):
        return ref - timedelta(days=1), "昨天"
    if s == "前天":
        return ref - timedelta(days=2), "前天"

    if m_iso := re.fullmatch(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})[日号]?", s):
        try:
            dt = date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            return dt, f"周{_IDX_TO_CN[dt.weekday()]}"
        except ValueError:
            return None

    if m_md := re.fullmatch(r"(\d{1,2})月(\d{1,2})[日号]?", s):
        dt_opt = _rollover_month_day(int(m_md.group(1)), int(m_md.group(2)), ref, prefer_past=prefer_past)
        if dt_opt is None:
            return None
        return dt_opt, f"周{_IDX_TO_CN[dt_opt.weekday()]}"

    if m_wd := re.fullmatch(rf"({_WEEK_PREFIX}){_WEEK_WORD}([一二三四五六日天])", s):
        prefix, wd_ch = m_wd.group(1), m_wd.group(2)
        wd_idx = _WEEKDAY_IDX[wd_ch]
        ref_mon = ref - timedelta(days=ref.weekday())
        if not prefix and inherited_week_mon is not None:
            dt = inherited_week_mon + timedelta(days=wd_idx)
            if min_date is not None and dt < min_date:
                dt += timedelta(days=7)
        else:
            dt = ref_mon + timedelta(days=_week_offset_for_prefix(prefix, wd_idx, ref, prefer_past=prefer_past))
        return dt, _relative_weekday_label(dt, ref)

    return None


def _has_invalid_explicit_date(text: str) -> bool:
    for m in _INVALID_EXPLICIT_ISO_RE.finditer(text):
        try:
            date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return True
    cleaned = _INVALID_EXPLICIT_ISO_RE.sub(" ", text)
    for m in _INVALID_EXPLICIT_MD_RE.finditer(cleaned):
        month, day = int(m.group(1)), int(m.group(2))
        if not (1 <= month <= 12 and 1 <= day <= 31):
            return True
        if month in (4, 6, 9, 11) and day > 30:
            return True
        if month == 2 and day > 29:
            return True
    return False


def detect_colloquial_date_cue(text: str) -> bool:
    """Returns True when text carries omitted-conjunction or colloquial compound date cues."""
    if not text:
        return False
    return bool(_COLLOQUIAL_CUE_RE.search(text))


def resolve_chinese_date_range(
    text: str,
    *,
    today: Optional[date] = None,
    prefer_past: bool = False,
    default_duration_days: Optional[float] = None,
) -> Optional[ResolvedDateRange]:
    """Deterministically resolves Chinese colloquial and standard date expressions to ISO YYYY-MM-DD."""
    src = str(text or "").strip()
    if not src:
        return None
    if _has_invalid_explicit_date(src):
        return None
    ref = today or date.today()
    ref_mon = ref - timedelta(days=ref.weekday())

    # 1a. Shared-month explicit range (e.g. 12月24日到26日, 12月24-26日)
    if m_sm := _SHARED_MONTH_RANGE_RE.search(src):
        yr_s, mo_s, d1_s, d2_s = m_sm.groups()
        mo, d1, d2 = int(mo_s), int(d1_s), int(d2_s)
        if yr_s:
            try:
                dt1, dt2 = date(int(yr_s), mo, d1), date(int(yr_s), mo, d2)
            except ValueError:
                return None
        else:
            dt1_opt = _rollover_month_day(mo, d1, ref, prefer_past=prefer_past)
            if dt1_opt is None:
                return None
            try:
                dt1, dt2 = dt1_opt, date(dt1_opt.year, mo, d2)
            except ValueError:
                return None
        if dt2 < dt1:
            return None
        return _build_range(
            dt1, dt2, ref,
            start_label=f"周{_IDX_TO_CN[dt1.weekday()]}",
            end_label=f"周{_IDX_TO_CN[dt2.weekday()]}",
            is_colloquial=False,
            raw_start=m_sm.group(0),
            raw_text=m_sm.group(0),
        )

    # 1b. Full explicit range (ISO, CN dates, or weekday endpoints like 下周一到周三)
    if m_rng := _EXPLICIT_FULL_RANGE_RE.search(src):
        raw_s, raw_e = m_rng.group(1), m_rng.group(2)
        p1 = _parse_single_token(raw_s, ref, prefer_past=prefer_past)
        if p1 is None:
            return None
        dt1, lbl1 = p1
        inh_mon = dt1 - timedelta(days=dt1.weekday()) if re.search(_WEEK_WORD, raw_s) else None
        p2 = _parse_single_token(
            raw_e, ref, prefer_past=prefer_past, inherited_week_mon=inh_mon, min_date=dt1 if inh_mon else None
        )
        if p2 is None:
            return None
        dt2, lbl2 = p2
        if re.fullmatch(r"\d{1,2}月\d{1,2}[日号]?", raw_s) and re.fullmatch(r"\d{1,2}月\d{1,2}[日号]?", raw_e) and dt2 < dt1:
            try:
                dt2 = date(dt1.year + 1, dt2.month, dt2.day)
                lbl2 = f"周{_IDX_TO_CN[dt2.weekday()]}"
            except ValueError:
                return None
        if dt2 < dt1:
            return None
        return _build_range(
            dt1, dt2, ref,
            start_label=lbl1, end_label=lbl2,
            is_colloquial=False, raw_start=raw_s, raw_end=raw_e, raw_text=m_rng.group(0),
        )

    # 1c. Shared-month enumerated list (e.g. 12月24、25日)
    if m_sl := _SHARED_MONTH_LIST_RE.search(src):
        yr_s, mo_s = m_sl.group(1), m_sl.group(2)
        mo = int(mo_s)
        tail_days = [int(x) for x in _SHARED_MONTH_LIST_ITEM_RE.findall(m_sl.group(0).split("月", 1)[1])]
        if len(tail_days) >= 2:
            d1, d2 = tail_days[0], tail_days[-1]
            if yr_s:
                try:
                    dt1, dt2 = date(int(yr_s), mo, d1), date(int(yr_s), mo, d2)
                except ValueError:
                    return None
            else:
                dt1_opt = _rollover_month_day(mo, d1, ref, prefer_past=prefer_past)
                if dt1_opt is None:
                    return None
                try:
                    dt1, dt2 = dt1_opt, date(dt1_opt.year, mo, d2)
                except ValueError:
                    return None
            if dt2 >= dt1:
                return _build_range(
                    dt1, dt2, ref,
                    start_label=f"周{_IDX_TO_CN[dt1.weekday()]}",
                    end_label=f"周{_IDX_TO_CN[dt2.weekday()]}",
                    is_colloquial=True, raw_text=m_sl.group(0),
                )

    # 2. Omitted-conjunction / enumerated multi-weekdays (e.g. 请下周四五, 下周四、五, 本周三四五, 周三四)
    if m_mw := _MULTI_WEEKDAY_RE.search(src):
        prefix, first_wd, rest_str, opt_dur = m_mw.group(1), m_mw.group(3), m_mw.group(4), m_mw.group(5)
        wd_first_idx = _WEEKDAY_IDX[first_wd]
        base_dt = ref_mon + timedelta(days=_week_offset_for_prefix(prefix, wd_first_idx, ref, prefer_past=prefer_past))
        cur_mon = base_dt - timedelta(days=base_dt.weekday())
        dates_list: List[date] = [base_dt]
        prev_dt = base_dt
        for pm in _MULTI_WEEKDAY_PART_RE.finditer(rest_str):
            p_pfx_word, p_wd = pm.group(1), pm.group(2)
            p_idx = _WEEKDAY_IDX[p_wd]
            if p_pfx_word:
                p_pfx = re.sub(rf"{_WEEK_WORD}$", "", p_pfx_word)
                if p_pfx:
                    nxt = ref_mon + timedelta(days=_week_offset_for_prefix(p_pfx, p_idx, ref, prefer_past=prefer_past))
                    cur_mon = nxt - timedelta(days=nxt.weekday())
                else:
                    nxt = cur_mon + timedelta(days=p_idx)
                    if nxt < prev_dt:
                        nxt += timedelta(days=7)
                        cur_mon = nxt - timedelta(days=nxt.weekday())
            else:
                nxt = cur_mon + timedelta(days=p_idx)
                if nxt < prev_dt:
                    nxt += timedelta(days=7)
                    cur_mon = nxt - timedelta(days=nxt.weekday())
            dates_list.append(nxt)
            prev_dt = nxt
        if len(dates_list) >= 2 and dates_list[-1] >= dates_list[0]:
            explicit_days = _parse_small_cn_or_float(opt_dur) if opt_dur else None
            return _build_range(
                dates_list[0], dates_list[-1], ref,
                days=explicit_days,
                is_colloquial=True,
                raw_text=m_mw.group(0),
            )

    # 3. Relative colloquial multi-day (e.g. 明后两天, 今天明天, 明天后天)
    for pat, off1, off2, lbl1, lbl2 in _REL_MULTI_RULES:
        if rm := pat.search(src):
            dt1 = ref + timedelta(days=off1)
            dt2 = ref + timedelta(days=off2)
            return _build_range(
                dt1, dt2, ref,
                start_label=lbl1, end_label=lbl2,
                is_colloquial=True, raw_text=rm.group(0),
            )

    # 4. Offset + duration (e.g. 后天起请3天, 明天起请2天, 下周一起请3天, 下周四请2天)
    if m_od := _OFFSET_DURATION_RE.search(src):
        raw_tok, start_kw, dur_tok, half_tok = m_od.groups()
        dur_base = _parse_small_cn_or_float(dur_tok)
        p_s = _parse_single_token(raw_tok, ref, prefer_past=prefer_past)
        if p_s is not None and dur_base is not None:
            dt1, lbl1 = p_s
            eff_days = round(dur_base + (0.5 if half_tok else 0.0), 2)
            span = max(1, math.ceil(eff_days))
            dt2 = dt1 + timedelta(days=span - 1)
            is_coll = bool(start_kw) or ("连休" in m_od.group(0)) or ("礼拜" in raw_tok) or ("星期" in raw_tok)
            return _build_range(
                dt1, dt2, ref,
                days=eff_days,
                start_label=lbl1,
                is_colloquial=is_coll,
                raw_start=raw_tok,
                raw_text=m_od.group(0),
            )

    # 5. Single day token + optional half day (上午 / 下午)
    if m_sg := _SINGLE_WITH_HALF_RE.search(src):
        raw_tok, half_tok = m_sg.group(1), m_sg.group(2)
        p_s = _parse_single_token(raw_tok, ref, prefer_past=prefer_past)
        if p_s is not None:
            dt1, lbl1 = p_s
            eff_half = "上午" if half_tok in ("上午", "早上") else ("下午" if half_tok in ("下午", "傍晚", "中午") else None)
            if default_duration_days is not None and default_duration_days > 0:
                span = max(1, math.ceil(float(default_duration_days)))
                dt2 = dt1 + timedelta(days=span - 1)
                return _build_range(
                    dt1, dt2, ref,
                    days=float(default_duration_days),
                    start_label=lbl1,
                    half_day=eff_half if span == 1 else None,
                    is_colloquial=("礼拜" in raw_tok or "星期" in raw_tok),
                    raw_start=raw_tok,
                    raw_text=m_sg.group(0),
                )
            return _build_range(
                dt1, dt1, ref,
                days=0.5 if eff_half else 1.0,
                start_label=lbl1,
                end_label=lbl1,
                half_day=eff_half,
                is_colloquial=("礼拜" in raw_tok or "星期" in raw_tok),
                raw_start=raw_tok,
                raw_text=m_sg.group(0),
            )

    return None


def resolve_date_span_endpoints(
    start_date: Optional[str],
    end_date: Optional[str] = None,
    days: Optional[float] = None,
    *,
    today: Optional[date] = None,
    prefer_past: bool = False,
) -> Optional[ResolvedDateRange]:
    """Resolves explicit start/end tokens (raw Chinese or ISO YYYY-MM-DD) plus optional days."""
    s = str(start_date or "").strip()
    e = str(end_date or "").strip()
    if not s:
        return None
    ref = today or date.today()
    if s and e:
        if is_iso_date(s) and is_iso_date(e):
            dt1, dt2 = date.fromisoformat(s), date.fromisoformat(e)
            if dt2 < dt1:
                return None
            return _build_range(dt1, dt2, ref, days=days, raw_start=s, raw_end=e, raw_text=f"{s}至{e}")
        return resolve_chinese_date_range(
            f"{s}至{e}", today=ref, prefer_past=prefer_past, default_duration_days=days
        )
    if is_iso_date(s):
        dt1 = date.fromisoformat(s)
        eff_days = round(float(days), 2) if (days is not None and float(days) > 0) else 1.0
        span = max(1, math.ceil(eff_days))
        dt2 = dt1 + timedelta(days=span - 1)
        return _build_range(dt1, dt2, ref, days=eff_days, raw_start=s, raw_text=s)
    return resolve_chinese_date_range(s, today=ref, prefer_past=prefer_past, default_duration_days=days)
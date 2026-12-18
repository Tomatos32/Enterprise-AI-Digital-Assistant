"""Unit Test Matrix for Deterministic Chinese Colloquial & Calendar Date Resolver."""

from __future__ import annotations

from datetime import date
import pytest

from backend.tools.date_resolver import (
    detect_colloquial_date_cue,
    format_today_calendar_anchor,
    is_iso_date,
    resolve_chinese_date_range,
    resolve_date_span_endpoints,
)


@pytest.mark.parametrize(
    "anchor_today",
    [date(2026, 12, 17), date(2026, 12, 19)],
)
@pytest.mark.parametrize(
    "query",
    ["请下周四五", "下周四、五", "下周四和周五", "下周四与周五"],
)
def test_anchored_next_thu_fri_colloquial_matrix(anchor_today: date, query: str):
    """Anchoring on 2026-12-17 (Thu) or 2026-12-19 (Sat) resolves 下周四五 -> 2026-12-24..25."""
    res = resolve_chinese_date_range(query, today=anchor_today)
    assert res is not None
    assert res.start_date == "2026-12-24"
    assert res.end_date == "2026-12-25"
    assert res.days == 2.0
    assert res.calendar_days == 2
    assert res.workdays == 2
    assert res.is_colloquial is True
    assert res.format_display() == "2026-12-24（下周四）至 2026-12-25（下周五），共 2 天"


@pytest.mark.parametrize(
    "query, anchor, exp_start, exp_end, exp_days, exp_colloquial",
    [
        ("本周三四五", date(2026, 12, 14), "2026-12-16", "2026-12-18", 3.0, True),
        ("周三四", date(2026, 12, 14), "2026-12-16", "2026-12-17", 2.0, True),
        ("周三四", date(2026, 12, 17), "2026-12-23", "2026-12-24", 2.0, True),
        ("下周一二三", date(2026, 12, 17), "2026-12-21", "2026-12-23", 3.0, True),
        ("下周六天", date(2026, 12, 17), "2026-12-26", "2026-12-27", 2.0, True),
        ("下周一到下周三", date(2026, 12, 17), "2026-12-21", "2026-12-23", 3.0, False),
        ("下周一到周三", date(2026, 12, 17), "2026-12-21", "2026-12-23", 3.0, False),
        ("本周四至周五", date(2026, 12, 17), "2026-12-17", "2026-12-18", 2.0, False),
        ("12月24日到26日", date(2026, 12, 17), "2026-12-24", "2026-12-26", 3.0, False),
        ("12月24、25日", date(2026, 12, 17), "2026-12-24", "2026-12-25", 2.0, True),
        ("2026-12-24至2026-12-26", date(2026, 12, 17), "2026-12-24", "2026-12-26", 3.0, False),
        ("明后两天", date(2026, 12, 17), "2026-12-18", "2026-12-19", 2.0, True),
        ("明天后天", date(2026, 12, 17), "2026-12-18", "2026-12-19", 2.0, True),
        ("今天明天", date(2026, 12, 17), "2026-12-17", "2026-12-18", 2.0, True),
        ("后天起请3天", date(2026, 12, 17), "2026-12-19", "2026-12-21", 3.0, True),
        ("明天起请2天", date(2026, 12, 17), "2026-12-18", "2026-12-19", 2.0, True),
        ("下周一起请3天", date(2026, 12, 17), "2026-12-21", "2026-12-23", 3.0, True),
        ("下周四请2天", date(2026, 12, 17), "2026-12-24", "2026-12-25", 2.0, False),
        ("明天请两天半", date(2026, 12, 17), "2026-12-18", "2026-12-20", 2.5, False),
    ],
)
def test_date_range_matrix(
    query: str,
    anchor: date,
    exp_start: str,
    exp_end: str,
    exp_days: float,
    exp_colloquial: bool,
):
    res = resolve_chinese_date_range(query, today=anchor)
    assert res is not None, query
    assert res.start_date == exp_start
    assert res.end_date == exp_end
    assert res.days == exp_days
    assert res.is_colloquial is exp_colloquial


def test_single_day_half_day_and_weekend_guard():
    ref = date(2026, 12, 17)
    r_today = resolve_chinese_date_range("今天", today=ref)
    r_tmr = resolve_chinese_date_range("明天", today=ref)
    r_dat = resolve_chinese_date_range("大后天", today=ref)
    r_yd = resolve_chinese_date_range("昨天", today=ref)
    r_byd = resolve_chinese_date_range("前天", today=ref)
    assert r_today and r_today.start_date == "2026-12-17" and r_today.days == 1.0
    assert r_tmr and r_tmr.start_date == "2026-12-18" and r_tmr.days == 1.0
    assert r_dat and r_dat.start_date == "2026-12-20" and r_dat.days == 1.0
    assert r_yd and r_yd.start_date == "2026-12-16"
    assert r_byd and r_byd.start_date == "2026-12-15"

    r_am = resolve_chinese_date_range("明天上午", today=ref)
    r_pm = resolve_chinese_date_range("下周四下午", today=ref)
    assert r_am and r_am.start_date == "2026-12-18" and r_am.days == 0.5 and r_am.half_day == "上午"
    assert "上午" in r_am.format_display()
    assert r_pm and r_pm.start_date == "2026-12-24" and r_pm.days == 0.5 and r_pm.half_day == "下午"

    # Guard: 下周一天 MUST NOT be read as Monday+Sunday
    r_guard = resolve_chinese_date_range("请下周一天假", today=ref)
    assert r_guard is not None
    assert r_guard.start_date == "2026-12-21"
    assert r_guard.end_date == "2026-12-21"
    assert r_guard.days == 1.0

    # Cross-weekend workdays vs calendar days
    r_wk = resolve_chinese_date_range("2026-12-25至2026-12-28", today=ref)
    assert r_wk is not None
    assert r_wk.calendar_days == 4
    assert r_wk.workdays == 2


def test_past_mode_year_rollover_and_invalid_dates():
    # Past mode: Thu 2026-12-17, bare 周五 resolves to last Friday 2026-12-11
    r_past = resolve_chinese_date_range("周五忘打卡", today=date(2026, 12, 17), prefer_past=True)
    assert r_past is not None and r_past.start_date == "2026-12-11"

    # Year rollover backward in past mode
    r_back = resolve_chinese_date_range("12月24日漏打卡", today=date(2027, 1, 5), prefer_past=True)
    assert r_back is not None and r_back.start_date == "2026-12-24"

    # Year rollover forward in leave mode
    r_fwd = resolve_chinese_date_range("1月3日请年假", today=date(2026, 12, 20), prefer_past=False)
    assert r_fwd is not None and r_fwd.start_date == "2027-01-03"

    # Cross-year explicit CN range
    r_xy = resolve_chinese_date_range("12月31日到1月2日", today=date(2026, 12, 20))
    assert r_xy is not None and r_xy.start_date == "2026-12-31" and r_xy.end_date == "2027-01-02" and r_xy.days == 3.0

    # Invalid calendar dates strictly return None
    for bad in ("2月30日", "2026-02-30", "2026年2月29日", "13月1日", "2月29日"):
        assert resolve_chinese_date_range(bad, today=date(2026, 12, 17)) is None, bad

    assert is_iso_date("2026-12-24") is True
    assert is_iso_date("2026-02-30") is False
    assert is_iso_date("下周四") is False
    assert format_today_calendar_anchor(date(2026, 12, 17)) == "2026-12-17（周四）"

    assert detect_colloquial_date_cue("请下周四五") is True
    assert detect_colloquial_date_cue("明后两天请假") is True
    assert detect_colloquial_date_cue("后天起请3天") is True
    assert detect_colloquial_date_cue("12月24、25日") is True
    assert detect_colloquial_date_cue("明天") is False
    assert detect_colloquial_date_cue("下周一到周三") is False

    ep = resolve_date_span_endpoints("下周一", "周三", days=3.0, today=date(2026, 12, 17))
    assert ep is not None and ep.start_date == "2026-12-21" and ep.end_date == "2026-12-23" and ep.days == 3.0
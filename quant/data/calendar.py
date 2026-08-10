"""A 股交易日历工具。"""
from __future__ import annotations

from datetime import date, datetime
from functools import lru_cache
from typing import Optional

import pandas as pd


@lru_cache(maxsize=4)
def _calendar():
    try:
        import exchange_calendars as xcals

        return xcals.get_calendar("XSHG")
    except Exception:
        return None


def is_trading_day(d: date | pd.Timestamp | str) -> bool:
    dt = pd.Timestamp(d).date()
    cal = _calendar()
    if cal is not None:
        return bool(cal.is_session(pd.Timestamp(dt)))
    # 兜底：工作日
    return pd.Timestamp(dt).weekday() < 5


def latest_trading_day(on_or_before: Optional[date | str] = None) -> pd.Timestamp:
    ref = pd.Timestamp(on_or_before or datetime.now().date()).normalize()
    cal = _calendar()
    if cal is not None:
        sessions = cal.sessions_in_range(ref - pd.Timedelta(days=30), ref)
        if len(sessions):
            return pd.Timestamp(sessions[-1])
    while ref.weekday() >= 5:
        ref -= pd.Timedelta(days=1)
    return ref


def trading_days_between(start: str, end: str) -> pd.DatetimeIndex:
    s, e = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    cal = _calendar()
    if cal is not None:
        return cal.sessions_in_range(s, e)
    return pd.bdate_range(s, e)


def next_trading_day_after(d: date | pd.Timestamp | str) -> pd.Timestamp:
    """严格晚于 d 的下一个交易日。"""
    dt = pd.Timestamp(d).normalize() + pd.Timedelta(days=1)
    cal = _calendar()
    if cal is not None:
        end = dt + pd.Timedelta(days=30)
        sessions = cal.sessions_in_range(dt, end)
        if len(sessions):
            return pd.Timestamp(sessions[0])
    while dt.weekday() >= 5:
        dt += pd.Timedelta(days=1)
    return dt


def previous_trading_day_before(d: date | pd.Timestamp | str) -> pd.Timestamp:
    """严格早于 d 的最近一个交易日。"""
    dt = pd.Timestamp(d).normalize()
    cal = _calendar()
    if cal is not None:
        sessions = cal.sessions_in_range(dt - pd.Timedelta(days=60), dt - pd.Timedelta(days=1))
        if len(sessions):
            return pd.Timestamp(sessions[-1])
    prev = dt - pd.Timedelta(days=1)
    while prev.weekday() >= 5:
        prev -= pd.Timedelta(days=1)
    return prev


def decision_trading_day(on_or_before: Optional[date | str] = None) -> pd.Timestamp:
    """盘前决策与开盘调仓的交易日（当天为交易日时即当天）。"""
    return latest_trading_day(on_or_before)


def signal_reference_trading_day(on_or_before: Optional[date | str] = None) -> pd.Timestamp:
    """盘前信号/增量补数使用的最近已收盘交易日。

    若 on_or_before 为交易日，则返回其上一交易日（不含当日盘中 bar）；
    否则返回 latest_trading_day(on_or_before)。
    """
    ref = pd.Timestamp(on_or_before or datetime.now().date())
    session = decision_trading_day(ref)
    if ref.normalize() == session.normalize() and is_trading_day(ref):
        return previous_trading_day_before(session)
    return session

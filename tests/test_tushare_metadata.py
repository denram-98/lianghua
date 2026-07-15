"""Tushare 元数据工具测试（不调用真实 API）。"""
from __future__ import annotations

import pandas as pd

from quant.data.tushare_metadata import (
    apply_st_periods,
    apply_suspend_events,
    merge_adj_factor,
)


def test_apply_st_periods_by_date_range():
    df = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02", "2024-06-01", "2024-12-01"]),
            "code": ["600519"] * 3,
            "volume": [100, 100, 100],
            "close": [10.0, 11.0, 12.0],
            "open": [10.0, 11.0, 12.0],
            "high": [10.0, 11.0, 12.0],
            "low": [10.0, 11.0, 12.0],
        }
    )
    periods = pd.DataFrame(
        {
            "code": ["600519"],
            "entry_date": [pd.Timestamp("2024-05-01")],
            "exit_date": [pd.Timestamp("2024-08-01")],
        }
    )
    out = apply_st_periods(df, periods)
    assert not out.iloc[0]["is_st"]
    assert out.iloc[1]["is_st"]
    assert not out.iloc[2]["is_st"]


def test_apply_suspend_events_merges():
    df = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02", "2024-01-03"]),
            "code": ["600519", "600519"],
            "volume": [100, 100],
            "close": [10.0, 10.0],
            "open": [10.0, 10.0],
            "high": [10.0, 10.0],
            "low": [10.0, 10.0],
            "is_suspended": [False, False],
        }
    )
    events = pd.DataFrame(
        {"date": pd.to_datetime(["2024-01-03"]), "code": ["600519"]}
    )
    out = apply_suspend_events(df, events)
    assert not out.iloc[0]["is_suspended"]
    assert out.iloc[1]["is_suspended"]


def test_merge_adj_factor():
    df = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02", "2024-01-03"]),
            "adj_factor": [1.0, 1.0],
        }
    )
    adj = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02", "2024-01-03"]),
            "adj_factor": [1.0, 1.05],
        }
    )
    out = merge_adj_factor(df, adj)
    assert out.iloc[1]["adj_factor"] == 1.05

"""分钟线聚合测试。"""
from __future__ import annotations

import pandas as pd

from quant.data.resample import aggregate_intraday_to_daily, is_intraday_prices


def test_is_intraday_prices_detects_multiple_bars():
    df = pd.DataFrame(
        {
            "date": pd.to_datetime(
                ["2024-01-02 09:35", "2024-01-02 09:40", "2024-01-03 09:35"]
            ),
            "code": ["600519", "600519", "600519"],
            "close": [1.0, 1.1, 1.2],
        }
    )
    assert is_intraday_prices(df)


def test_aggregate_intraday_to_daily_ohlcv():
    df = pd.DataFrame(
        {
            "date": pd.to_datetime(
                [
                    "2024-01-02 09:35",
                    "2024-01-02 09:40",
                    "2024-01-02 09:45",
                ]
            ),
            "code": ["600519", "600519", "600519"],
            "open": [10.0, 10.2, 10.1],
            "high": [10.3, 10.4, 10.5],
            "low": [9.9, 10.0, 10.0],
            "close": [10.2, 10.3, 10.4],
            "volume": [100.0, 200.0, 300.0],
            "amount": [1000.0, 2000.0, 3000.0],
            "adj_factor": [1.0, 1.0, 1.0],
            "is_st": [False, False, False],
            "is_suspended": [False, False, False],
            "industry": ["FOOD", "FOOD", "FOOD"],
            "price_source": ["baostock", "baostock", "akshare"],
            "status_source": ["baostock", "baostock", "akshare"],
            "fallback_sources": ["", "akshare", ""],
        }
    )
    daily = aggregate_intraday_to_daily(df)
    assert len(daily) == 1
    row = daily.iloc[0]
    assert row["open"] == 10.0
    assert row["high"] == 10.5
    assert row["low"] == 9.9
    assert row["close"] == 10.4
    assert row["volume"] == 600.0
    assert row["amount"] == 6000.0
    assert row["price_source"] == "baostock,akshare"
    assert row["status_source"] == "baostock,akshare"
    assert row["fallback_sources"] == "akshare"

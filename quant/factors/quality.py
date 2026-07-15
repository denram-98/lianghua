"""质量因子（合成数据下使用低波代理）。

真实环境下应替换为：ROE、ROA、毛利率稳定性、现金流质量。
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def volatility_quality(prices: pd.DataFrame, lookback: int = 60) -> pd.DataFrame:
    """低波代理：过去 N 日年化波动率取负。"""
    df = prices.sort_values(["code", "date"]).copy()
    df["ret"] = df.groupby("code")["close"].pct_change()
    df["vol"] = df.groupby("code")["ret"].transform(
        lambda s: s.rolling(lookback, min_periods=lookback // 2).std()
    )
    df["value"] = -df["vol"] * np.sqrt(252)
    return df[["date", "code", "value"]]

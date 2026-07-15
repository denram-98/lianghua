"""动量与反转因子。"""
from __future__ import annotations

import pandas as pd


def momentum(prices: pd.DataFrame, lookback: int = 120, skip: int = 20) -> pd.DataFrame:
    """N-skip M 动量因子：过去 lookback 期的收益，但跳过最近 skip 期（避免短期反转）。

    返回 [date, code, value]，value 为对数收益。
    """
    df = prices.sort_values(["code", "date"]).copy()
    df["log_close"] = (df["close"]).apply(lambda x: x if x > 0 else 1e-9)
    df["log_close"] = df["log_close"].pipe(_safe_log)

    g = df.groupby("code")["log_close"]
    df["mom"] = g.shift(skip) - g.shift(skip + lookback)
    return df[["date", "code", "mom"]].rename(columns={"mom": "value"})


def reversal(prices: pd.DataFrame, lookback: int = 20) -> pd.DataFrame:
    """短期反转因子：过去 N 期收益取负。"""
    df = prices.sort_values(["code", "date"]).copy()
    df["ret"] = df.groupby("code")["close"].pct_change(lookback)
    df["value"] = -df["ret"]
    return df[["date", "code", "value"]]


def _safe_log(s: pd.Series) -> pd.Series:
    import numpy as np

    return pd.Series(np.log(s.values), index=s.index)

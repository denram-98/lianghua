"""流动性过滤。"""
from __future__ import annotations

import pandas as pd


def liquidity_filter(
    prices: pd.DataFrame,
    *,
    min_amount: float = 1e7,
    window: int = 20,
) -> pd.DataFrame:
    """计算每只股票滚动 N 日均成交额，标记是否达到流动性下限。

    返回 prices + 新列 `is_liquid`。
    """
    df = prices.sort_values(["code", "date"]).copy()
    df["amount_ma"] = (
        df.groupby("code")["amount"].transform(
            lambda s: s.rolling(window, min_periods=window // 2).mean()
        )
    )
    df["is_liquid"] = df["amount_ma"] >= min_amount
    return df

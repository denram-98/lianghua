"""股票池（universe）构建。

工程要点：
- universe 必须按"每日历史快照"维护，避免生存者偏差。
- 默认过滤：停牌、ST、流动性下限、上市天数下限。
"""
from __future__ import annotations

import pandas as pd


def build_universe(
    prices: pd.DataFrame,
    *,
    min_amount: float = 1e7,
    min_amount_window: int = 20,
    exclude_st: bool = True,
    exclude_suspended: bool = True,
    min_history_days: int = 60,
) -> pd.DataFrame:
    """根据 prices 构建逐日可交易股票池。

    返回与 prices 等长的 DataFrame，新增 `tradeable` 布尔列：
        True 表示该 (date, code) 当日可被买入或卖出（不考虑涨跌停，由执行层处理）。
    """
    df = prices.copy().sort_values(["code", "date"]).reset_index(drop=True)

    df["amount_ma"] = (
        df.groupby("code")["amount"].transform(
            lambda s: s.rolling(min_amount_window, min_periods=min_amount_window // 2).mean()
        )
    )
    df["days_since_listed"] = df.groupby("code").cumcount() + 1

    cond = pd.Series(True, index=df.index)
    if exclude_suspended:
        cond &= ~df["is_suspended"]
    if exclude_st:
        cond &= ~df["is_st"]
    cond &= df["amount_ma"] >= min_amount
    cond &= df["days_since_listed"] >= min_history_days

    df["tradeable"] = cond.fillna(False)
    return df

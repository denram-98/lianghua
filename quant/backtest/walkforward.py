"""Walk-forward 验证：滚动训练 + 验证。

研究阶段最重要的工具：把同一个策略在多个不重叠的时间段上重复评估，
看 Sharpe / 收益分布的稳定性。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

import pandas as pd


@dataclass
class WalkForwardSplit:
    train_start: pd.Timestamp
    train_end: pd.Timestamp
    test_start: pd.Timestamp
    test_end: pd.Timestamp


def make_splits(
    dates: Iterable[pd.Timestamp],
    train_years: float = 3.0,
    test_months: int = 6,
    step_months: int = 6,
) -> list[WalkForwardSplit]:
    dates = sorted(pd.DatetimeIndex(dates))
    if not dates:
        return []
    start = dates[0]
    end = dates[-1]

    splits: list[WalkForwardSplit] = []
    cur_train_end = start + pd.DateOffset(years=train_years)
    while cur_train_end + pd.DateOffset(months=test_months) <= end:
        splits.append(WalkForwardSplit(
            train_start=start,
            train_end=cur_train_end,
            test_start=cur_train_end + pd.Timedelta(days=1),
            test_end=cur_train_end + pd.DateOffset(months=test_months),
        ))
        cur_train_end = cur_train_end + pd.DateOffset(months=step_months)
    return splits


def walk_forward(
    prices: pd.DataFrame,
    *,
    fit_predict: Callable[[pd.DataFrame, WalkForwardSplit], pd.DataFrame],
    backtest_fn: Callable[[pd.DataFrame, pd.DataFrame], pd.Series],
    train_years: float = 3.0,
    test_months: int = 6,
    step_months: int = 6,
) -> pd.DataFrame:
    """对每个 split：
        1. 用 train 段调参 / 拟合（fit_predict 返回该 split 的 target_weights）
        2. 在 test 段用 backtest_fn 得到日收益序列
        3. 拼成 OOS 收益序列

    返回每个 split 的概要 DataFrame。
    """
    splits = make_splits(
        dates=prices["date"].unique(),
        train_years=train_years,
        test_months=test_months,
        step_months=step_months,
    )
    records = []
    for sp in splits:
        train_prices = prices[(prices["date"] >= sp.train_start) & (prices["date"] <= sp.train_end)]
        test_prices = prices[(prices["date"] >= sp.test_start) & (prices["date"] <= sp.test_end)]
        target_weights = fit_predict(train_prices, sp)
        oos_returns = backtest_fn(test_prices, target_weights)
        if oos_returns is None or oos_returns.empty:
            continue
        annual = oos_returns.mean() * 252
        vol = oos_returns.std() * (252 ** 0.5)
        sharpe = annual / vol if vol > 1e-9 else 0.0
        mdd = (oos_returns.cumsum().expanding().max() - oos_returns.cumsum()).max()
        records.append({
            "train_start": sp.train_start,
            "train_end": sp.train_end,
            "test_start": sp.test_start,
            "test_end": sp.test_end,
            "annual_ret": annual,
            "vol": vol,
            "sharpe": sharpe,
            "max_drawdown_approx": mdd,
            "n_days": len(oos_returns),
        })
    return pd.DataFrame(records)

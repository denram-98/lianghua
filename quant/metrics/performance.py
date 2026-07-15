"""标准绩效指标。

输入：daily_returns（按交易日的简单收益率序列）
"""
from __future__ import annotations

import numpy as np
import pandas as pd

TRADING_DAYS = 252


def annualized_return(returns: pd.Series) -> float:
    if returns.empty:
        return 0.0
    return float(returns.mean() * TRADING_DAYS)


def annualized_volatility(returns: pd.Series) -> float:
    if returns.empty:
        return 0.0
    return float(returns.std() * np.sqrt(TRADING_DAYS))


def sharpe_ratio(returns: pd.Series, rf: float = 0.0) -> float:
    if returns.empty:
        return 0.0
    excess = returns - rf / TRADING_DAYS
    vol = excess.std()
    if vol < 1e-12:
        return 0.0
    return float(excess.mean() / vol * np.sqrt(TRADING_DAYS))


def sortino_ratio(returns: pd.Series, rf: float = 0.0) -> float:
    if returns.empty:
        return 0.0
    excess = returns - rf / TRADING_DAYS
    downside = excess[excess < 0].std()
    if downside < 1e-12:
        return 0.0
    return float(excess.mean() / downside * np.sqrt(TRADING_DAYS))


def max_drawdown(returns: pd.Series) -> float:
    """输入为日收益率序列，返回最大回撤（负数）。"""
    if returns.empty:
        return 0.0
    nav = (1.0 + returns).cumprod()
    peak = nav.cummax()
    dd = nav / peak - 1.0
    val = dd.min()
    if pd.isna(val):
        return 0.0
    return float(val)


def calmar_ratio(returns: pd.Series) -> float:
    mdd = abs(max_drawdown(returns))
    if mdd < 1e-9:
        return 0.0
    return annualized_return(returns) / mdd


def performance_summary(returns: pd.Series, name: str = "strategy") -> pd.Series:
    summary = {
        "annual_return": annualized_return(returns),
        "annual_volatility": annualized_volatility(returns),
        "sharpe": sharpe_ratio(returns),
        "sortino": sortino_ratio(returns),
        "max_drawdown": max_drawdown(returns),
        "calmar": calmar_ratio(returns),
        "win_rate": float((returns > 0).mean()) if len(returns) else 0.0,
        "n_days": int(len(returns)),
    }
    return pd.Series(summary, name=name)


def compute_ic(
    factor: pd.DataFrame,
    forward_return: pd.DataFrame,
    *,
    factor_col: str,
    return_col: str = "forward_return",
    date_col: str = "date",
    code_col: str = "code",
    method: str = "spearman",
) -> pd.Series:
    """逐日截面 IC：因子值与下一期收益的相关性。"""
    merged = factor.merge(
        forward_return, on=[date_col, code_col], how="inner"
    )
    ic = (
        merged.groupby(date_col)
        .apply(lambda g: g[[factor_col, return_col]].corr(method=method).iloc[0, 1])
        .rename("ic")
    )
    return ic

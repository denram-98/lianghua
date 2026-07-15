"""因子中性化与截面标准化。

通用流程：
    raw_factor -> winsorize -> cross_section_zscore -> industry_neutral -> size_neutral
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..data.cleaner import winsorize, zscore


def cross_section_zscore(
    df: pd.DataFrame, value_col: str, date_col: str = "date"
) -> pd.DataFrame:
    """对每个截面（同一日期）做 winsorize + zscore。"""
    out = df.copy()
    out[value_col] = (
        out.groupby(date_col)[value_col]
        .transform(lambda s: zscore(winsorize(s)))
    )
    return out


def industry_neutral(
    df: pd.DataFrame,
    value_col: str,
    *,
    date_col: str = "date",
    industry_col: str = "industry",
) -> pd.DataFrame:
    """行业内 zscore 中性化：在同一日期 + 同一行业内做 zscore。"""
    out = df.copy()
    out[value_col] = (
        out.groupby([date_col, industry_col])[value_col]
        .transform(lambda s: zscore(winsorize(s)))
    )
    return out


def size_neutral(
    df: pd.DataFrame,
    value_col: str,
    size_col: str = "log_size",
    date_col: str = "date",
) -> pd.DataFrame:
    """市值中性化：对每个截面，按 log_size 对 value 做回归并取残差。

    df 必须包含 size_col；如果没有，可以用 log(close*shares) 或其他代理。
    """
    if size_col not in df.columns:
        # 合成数据没有真实市值，用 log(close) 代替
        df = df.copy()
        df[size_col] = np.log(df.get("close", pd.Series(1.0, index=df.index)).clip(lower=1e-9))

    def _resid(group: pd.DataFrame) -> pd.Series:
        x = group[size_col].values
        y = group[value_col].values
        mask = ~(np.isnan(x) | np.isnan(y))
        if mask.sum() < 5:
            return pd.Series(y, index=group.index)
        xm = x[mask] - x[mask].mean()
        ym = y[mask] - y[mask].mean()
        denom = (xm ** 2).sum()
        if denom < 1e-12:
            return pd.Series(y, index=group.index)
        beta = (xm * ym).sum() / denom
        alpha = y[mask].mean() - beta * x[mask].mean()
        pred = alpha + beta * x
        resid = y - pred
        resid[~mask] = np.nan
        return pd.Series(resid, index=group.index)

    out = df.copy()
    out[value_col] = out.groupby(date_col, group_keys=False).apply(_resid)
    return out

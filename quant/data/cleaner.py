"""数据清洗与基础变换。"""
from __future__ import annotations

import numpy as np
import pandas as pd


def clean_prices(df: pd.DataFrame) -> pd.DataFrame:
    """基础清洗：去重、按 (code,date) 排序、缺失值标准化。"""
    out = df.copy()
    out = out.drop_duplicates(subset=["code", "date"])
    out = out.sort_values(["code", "date"]).reset_index(drop=True)
    out["is_suspended"] = out["is_suspended"].fillna(False).astype(bool)
    out["is_st"] = out["is_st"].fillna(False).astype(bool)
    return out


def winsorize(s: pd.Series, lower: float = 0.01, upper: float = 0.99) -> pd.Series:
    """按分位数缩尾。常用于因子去极值。"""
    if s.dropna().empty:
        return s
    lo = s.quantile(lower)
    hi = s.quantile(upper)
    return s.clip(lower=lo, upper=hi)


def zscore(s: pd.Series, ddof: int = 0) -> pd.Series:
    """按截面 z-score 标准化。"""
    mu = s.mean()
    sd = s.std(ddof=ddof)
    if sd == 0 or np.isnan(sd):
        return s * 0.0
    return (s - mu) / sd


def cross_section_apply(df: pd.DataFrame, by: str, col: str, func) -> pd.Series:
    """便利函数：按横截面（每个 date）对 col 执行 func。"""
    return df.groupby(by, group_keys=False)[col].apply(func)

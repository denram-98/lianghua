"""行业 / 风格暴露分析。"""
from __future__ import annotations

import pandas as pd


def compute_industry_exposure(
    weights: pd.DataFrame,
    industry_map: pd.Series,
) -> pd.DataFrame:
    """输入：weights 是 date × code 的 wide 持仓矩阵。
    输出：date × industry 的暴露矩阵。
    """
    long = (
        weights.reset_index()
        .melt(id_vars=weights.index.name or "date", var_name="code", value_name="w")
    )
    long = long.rename(columns={weights.index.name or "date": "date"})
    long["industry"] = long["code"].map(industry_map)
    out = long.groupby(["date", "industry"])["w"].sum().unstack(fill_value=0.0)
    return out


def compute_style_exposure(
    weights: pd.DataFrame,
    style_factors: pd.DataFrame,
    style_col: str,
) -> pd.Series:
    """输入：weights wide、style_factors long [date, code, style_col]。
    输出：组合每日的加权风格暴露。
    """
    w_long = (
        weights.reset_index()
        .melt(id_vars=weights.index.name or "date", var_name="code", value_name="w")
    )
    w_long = w_long.rename(columns={weights.index.name or "date": "date"})
    merged = w_long.merge(style_factors, on=["date", "code"], how="left")
    merged["contrib"] = merged["w"] * merged[style_col]
    return merged.groupby("date")["contrib"].sum()

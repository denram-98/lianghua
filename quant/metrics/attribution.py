"""收益归因（简化版）。

实战中可扩展为 Barra-like 多因子归因。这里提供：
    - 行业归因：把每日组合收益按行业拆分
"""
from __future__ import annotations

import pandas as pd


def simple_attribution(
    weights: pd.DataFrame,
    returns: pd.DataFrame,
    industry_map: pd.Series,
) -> pd.DataFrame:
    """
    Args:
        weights: date × code 持仓权重（行索引为 date）
        returns: 与 weights 对齐的 date × code 日收益矩阵
        industry_map: code → industry 的 Series

    Returns:
        date × industry，每日各行业对组合的收益贡献
    """
    if weights.empty:
        return pd.DataFrame()

    contrib = weights.shift(0) * returns
    # 把列按行业聚合
    industries = industry_map.reindex(contrib.columns)
    out = contrib.groupby(industries, axis=1).sum()
    return out

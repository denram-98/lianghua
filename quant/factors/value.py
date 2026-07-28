"""价值/盈利因子（基于 prices.parquet 已 PIT 对齐的财务列）。

财务列由 enrich_financials / fina_indicator 写入，按公告日滞后对齐，
可直接用于截面打分（无需在因子内再做滞后）。
"""
from __future__ import annotations

import logging

import pandas as pd

from .neutralize import cross_section_zscore

logger = logging.getLogger(__name__)

# 默认：盈利能力 + 成长（越高越好）
DEFAULT_VALUE_FINANCIAL_WEIGHTS: dict[str, float] = {
    "roe": 0.30,
    "net_margin": 0.25,
    "roa": 0.15,
    "profit_yoy": 0.15,
    "revenue_yoy": 0.15,
}

VALUE_FINANCIAL_COLUMNS = tuple(DEFAULT_VALUE_FINANCIAL_WEIGHTS.keys())


def _normalize_weights(weights: dict[str, float], available: list[str]) -> dict[str, float]:
    w = {c: float(weights[c]) for c in available if weights.get(c, 0) > 0}
    total = sum(w.values())
    if total <= 0:
        return {c: 1.0 / len(available) for c in available}
    return {c: v / total for c, v in w.items()}


def financial_value(
    prices: pd.DataFrame,
    metric_weights: dict[str, float] | None = None,
    *,
    fallback_to_proxy: bool = True,
    min_metrics_per_stock: int = 3,
) -> pd.DataFrame:
    """合成财务价值因子：各指标截面 z-score 后加权求和。

    缺失某指标时自动跳过；若没有任何财务列则降级为 inverse_pe_proxy。
    """
    weights = dict(metric_weights or DEFAULT_VALUE_FINANCIAL_WEIGHTS)
    available = [c for c in weights if c in prices.columns]
    if not available:
        if fallback_to_proxy:
            logger.warning("无财务列，value 因子降级为价格波动代理 inverse_pe_proxy")
            return inverse_pe_proxy(prices)
        return prices[["date", "code"]].assign(value=pd.NA)

    w = _normalize_weights(weights, available)
    merged = prices[["date", "code"]].copy()
    for col in available:
        z = cross_section_zscore(
            prices[["date", "code", col]].rename(columns={col: "metric"}),
            "metric",
        )[["date", "code", "metric"]].rename(columns={"metric": col})
        merged = merged.merge(z, on=["date", "code"], how="left")

    numerator = sum(merged[col].fillna(0.0) * w[col] for col in available)
    denominator = sum(merged[col].notna().astype(float) * w[col] for col in available)
    valid_count = merged[available].notna().sum(axis=1)
    required = max(1, min(int(min_metrics_per_stock), len(available)))
    merged["value"] = (numerator / denominator.where(denominator > 0)).where(
        valid_count >= required
    )
    return merged[["date", "code", "value"]]


def inverse_pe_proxy(prices: pd.DataFrame, lookback: int = 60) -> pd.DataFrame:
    """价格波动代理（仅作财务缺失时的兜底，非真实价值因子）。"""
    df = prices.sort_values(["code", "date"]).copy()
    df["ret"] = df.groupby("code")["close"].pct_change()
    df["vol"] = df.groupby("code")["ret"].transform(
        lambda s: s.rolling(lookback, min_periods=lookback // 2).std()
    )
    df["value"] = -df["vol"]
    return df[["date", "code", "value"]]

"""策略 A：低频多因子选股（月频）。

流程：
    动量 + 低波 + 财务价值 → 行业中性 → 截面 z-score → 合成 → Top N 等权
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from ..factors import (
    momentum,
    volatility_quality,
    financial_value,
    industry_neutral,
    cross_section_zscore,
    compose_factors,
)


@dataclass
class MultiFactorStrategy:
    n_holdings: int = 50
    rebalance_freq: str = "M"               # 月末调仓
    factor_weights: dict | None = None      # 因子加权
    value_financial_weights: dict | None = None  # 财务子指标权重
    financial_fallback_to_proxy: bool = False
    financial_min_metrics_per_stock: int = 3
    require_complete_factor: bool = True

    def _build_composite(self, prices: pd.DataFrame) -> pd.DataFrame:
        f_mom = momentum(prices, lookback=120, skip=20)
        f_low_vol = volatility_quality(prices, lookback=60)
        f_value = financial_value(
            prices,
            metric_weights=self.value_financial_weights,
            fallback_to_proxy=self.financial_fallback_to_proxy,
            min_metrics_per_stock=self.financial_min_metrics_per_stock,
        )

        ind = prices[["date", "code", "industry"]]
        f_mom = f_mom.merge(ind, on=["date", "code"], how="left").rename(columns={"value": "mom"})
        f_low_vol = f_low_vol.merge(ind, on=["date", "code"], how="left").rename(columns={"value": "low_vol"})
        f_value = f_value.merge(ind, on=["date", "code"], how="left").rename(columns={"value": "value"})

        f_mom = industry_neutral(f_mom, "mom")
        f_low_vol = industry_neutral(f_low_vol, "low_vol")
        f_value = industry_neutral(f_value, "value")

        f_mom = cross_section_zscore(f_mom, "mom")
        f_low_vol = cross_section_zscore(f_low_vol, "low_vol")
        f_value = cross_section_zscore(f_value, "value")

        return compose_factors(
            [f_mom[["date", "code", "mom"]],
             f_low_vol[["date", "code", "low_vol"]],
             f_value[["date", "code", "value"]]],
            weights=self.factor_weights,
            require_complete=self.require_complete_factor,
        )

    def generate_daily_scores(self, prices: pd.DataFrame) -> pd.DataFrame:
        """每个交易日输出合成得分（持有审查模式用）。"""
        composite = self._build_composite(prices)
        composite["date"] = pd.to_datetime(composite["date"])
        score_col = "score" if "score" in composite.columns else "final_score"
        return composite.dropna(subset=[score_col])

    def generate_signals(self, prices: pd.DataFrame) -> pd.DataFrame:
        composite = self._build_composite(prices)

        # 仅在调仓日取分数；其他日期丢弃
        composite["date"] = pd.to_datetime(composite["date"])
        composite["period"] = composite["date"].dt.to_period(self.rebalance_freq)
        last_day = composite.groupby("period")["date"].transform("max")
        composite["rebal"] = composite["date"] == last_day
        return composite[composite["rebal"]].drop(columns=["period", "rebal"])
